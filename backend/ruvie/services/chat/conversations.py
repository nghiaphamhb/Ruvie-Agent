"""Private history use cases. Every resource lookup is scoped to the trusted owner."""
from __future__ import annotations

import base64
import json
from datetime import datetime, timezone
from sqlalchemy import select, update, func, or_, and_
from sqlalchemy.orm import Session
from ruvie.models import Document, DocumentChunk, Project
from ruvie.models.chat import ChatConversation, ChatTurn, ChatGenerationAttempt, ChatAttemptSource, ChatAttemptContextSource
from ruvie.services.documents.access import DocumentAccessService, ProjectReadAccess, open_project_condition
from ruvie.services.documents.citation import public_citation


class ConversationError(Exception):
    """Safe service failure; HTTP encoding belongs to the API."""
    def __init__(self, status: int, code: str, **resources):
        super().__init__(code)
        self.status, self.code, self.resources = status, code, resources


def encode_cursor(value: list) -> str:
    return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip('=')


def decode_cursor(value: str) -> list:
    try:
        if len(value) > 1024:
            raise ValueError
        result = json.loads(base64.b64decode(value + '=' * (-len(value) % 4), altchars=b'-_', validate=True))
        if not isinstance(result, list):
            raise ValueError
        return result
    except (ValueError, TypeError, UnicodeError):
        raise ConversationError(422, 'invalid_cursor') from None


class ConversationService:
    """Read and mutate history using short caller-owned database sessions."""
    def __init__(self, session: Session):
        self.db = session

    @staticmethod
    def metadata(chat: ChatConversation, project: dict | None = None) -> dict:
        """Serialize public conversation metadata; ``project`` comes from ``_projects``.

        ``general`` is true for a conversation that belongs to no project, which uses
        the company library only. It tells such a conversation apart from a project
        conversation whose ``project`` is null because the owner can no longer open it.
        """
        return dict(id=chat.id, title=chat.title, version=chat.version,
                    created_at=chat.created_at.isoformat(), updated_at=chat.updated_at.isoformat(),
                    project=project, general=chat.project_id is None)

    def _projects(self, owner: str, chats: list[ChatConversation]) -> dict[str, dict]:
        """Load the public project of each conversation with one query.

        Only projects the owner may still open are returned, so a removed member or a
        member of an archived project gets ``project: null``; an administrator sees
        ``archived: true``.

        Returns:
            Project ID mapped to ``{id, name, archived}``.
        """
        ids = {chat.project_id for chat in chats if chat.project_id is not None}
        if not ids:
            return {}
        rows = self.db.execute(select(Project.id, Project.name, Project.archived_at).where(
            Project.id.in_(ids), ProjectReadAccess.readable_project_predicate(owner)))
        return {id_: dict(id=id_, name=name, archived=archived_at is not None) for id_, name, archived_at in rows}

    def _metadata_page(self, owner: str, chats: list[ChatConversation]) -> list[dict]:
        """Serialize conversations with their readable project, if any."""
        projects = self._projects(owner, chats)
        return [self.metadata(chat, projects.get(chat.project_id)) for chat in chats]

    def require_project_for_new_chat(self, owner: str, project_id: str) -> None:
        """Check that the owner may start a new conversation in this project.

        The client's ``project_id`` only names the target. The owner must be able to
        open the project (active member of an open project, or active administrator)
        and the project must be open.

        Raises:
            ConversationError: 404 ``project_not_found`` when the project does not
                exist or is not readable (same code, so nothing leaks); 409
                ``project_archived`` when an administrator names an archived project.
        """
        archived_at = self.db.execute(select(Project.archived_at).where(
            Project.id == project_id, ProjectReadAccess.readable_project_predicate(owner))).first()
        if archived_at is None:
            raise ConversationError(404, 'project_not_found')
        if archived_at[0] is not None:
            raise ConversationError(409, 'project_archived')

    def owned(self, owner: str, conversation_id: str, *, lock=False) -> ChatConversation:
        statement = select(ChatConversation).where(ChatConversation.id == conversation_id,
                                                   ChatConversation.owner_user_id == owner)
        if lock:
            statement = statement.with_for_update()
        chat = self.db.scalar(statement)
        if chat is None:
            raise ConversationError(404, 'conversation_not_found')
        return chat

    def recover(self, owner: str, conversation_id: str):
        """Fence abandoned attempts; a read never calls a provider to recover work."""
        now = datetime.now(timezone.utc)
        self.db.execute(update(ChatGenerationAttempt).execution_options(synchronize_session='fetch').where(
            ChatGenerationAttempt.owner_user_id == owner,
            ChatGenerationAttempt.conversation_id == conversation_id,
            ChatGenerationAttempt.state == 'generating',
            ChatGenerationAttempt.lease_expires_at <= now,
        ).values(state='interrupted', finished_at=now, error_code='generation_interrupted'))

    def list(self, owner: str, *, limit=30, cursor=None, project_id: str | None = None,
             general: bool = False) -> dict:
        """Return metadata only, ordered by activity and ID with an owner-filtered cursor.

        Args:
            owner: Trusted session identity; only this user's conversations are listed.
            limit: Page size from 1 to 100.
            cursor: ``next_cursor`` from the previous page of the same filter.
            project_id: Keep only conversations of this project. It only narrows the
                owner's own history, so it needs no project access.
            general: Keep only general conversations (no project, company library only).

        Raises:
            ConversationError: 422 ``invalid_limit``, ``invalid_cursor``, or
                ``invalid_filter`` when both ``project_id`` and ``general`` are given.
        """
        if not 1 <= limit <= 100:
            raise ConversationError(422, 'invalid_limit')
        if general and project_id is not None:
            raise ConversationError(422, 'invalid_filter')
        statement = select(ChatConversation).where(ChatConversation.owner_user_id == owner)
        if project_id is not None:
            statement = statement.where(ChatConversation.project_id == project_id)
        elif general:
            statement = statement.where(ChatConversation.project_id.is_(None))
        if cursor:
            try:
                stamp, identity = decode_cursor(cursor)
                stamp = datetime.fromisoformat(stamp)
                if not isinstance(identity, str) or stamp.tzinfo is None:
                    raise ValueError
            except (ValueError, TypeError):
                raise ConversationError(422, 'invalid_cursor') from None
            statement = statement.where(or_(ChatConversation.updated_at < stamp, and_(ChatConversation.updated_at == stamp, ChatConversation.id < identity)))
        rows = list(self.db.scalars(statement.order_by(ChatConversation.updated_at.desc(), ChatConversation.id.desc()).limit(limit + 1)))
        page = rows[:limit]
        return dict(items=self._metadata_page(owner, page),
                    next_cursor=encode_cursor([page[-1].updated_at.replace(tzinfo=timezone.utc).isoformat(), page[-1].id]) if len(rows) > limit else None)

    def detail(self, owner: str, conversation_id: str, *, limit=50, before=None) -> dict:
        """Load one page and batch-check source access before exposing assistant content."""
        chat = self.owned(owner, conversation_id, lock=True)
        if not 1 <= limit <= 100:
            raise ConversationError(422, 'invalid_limit')
        self.recover(owner, conversation_id)
        statement = select(ChatTurn).where(ChatTurn.conversation_id == chat.id)
        if before:
            try:
                scope, ordinal = decode_cursor(before)
                if scope != chat.id or type(ordinal) is not int or ordinal < 1:
                    raise ValueError
            except (ValueError, TypeError):
                raise ConversationError(422, 'invalid_cursor') from None
            statement = statement.where(ChatTurn.ordinal < ordinal)
        rows = list(self.db.scalars(statement.order_by(ChatTurn.ordinal.desc()).limit(limit + 1)))
        page = list(reversed(rows[:limit]))
        turn_ids = [turn.id for turn in page]
        latest = select(func.max(ChatGenerationAttempt.ordinal)).where(
            ChatGenerationAttempt.turn_id == ChatTurn.id).correlate(ChatTurn).scalar_subquery()
        attempts = {attempt.turn_id: attempt for attempt in self.db.scalars(
            select(ChatGenerationAttempt).join(ChatTurn, ChatTurn.id == ChatGenerationAttempt.turn_id).where(
                ChatTurn.id.in_(turn_ids), ChatGenerationAttempt.ordinal == latest))}
        sources = list(self.db.scalars(select(ChatAttemptSource).where(
            ChatAttemptSource.attempt_id.in_([attempt.id for attempt in attempts.values()])).order_by(ChatAttemptSource.ordinal)))
        context_sources = list(self.db.scalars(select(ChatAttemptContextSource).where(
            ChatAttemptContextSource.attempt_id.in_([attempt.id for attempt in attempts.values()]))))
        readable = DocumentAccessService.readable_documents_statement(self.db, owner).with_only_columns(Document.id)
        # A retained ID is not proof that a source exists or is still readable.
        verified = set(self.db.execute(select(DocumentChunk.document_id, DocumentChunk.id).where(
                    DocumentChunk.id.in_([source.chunk_id for source in sources + context_sources]),
                    DocumentChunk.document_id.in_(readable))).all()) if sources or context_sources else set()
        by_attempt = {}
        for source in sources:
            by_attempt.setdefault(source.attempt_id, []).append(source)
        context_by_attempt = {}
        for source in context_sources:
            context_by_attempt.setdefault(source.attempt_id, []).append(source)
        turns = []
        for turn in page:
            attempt = attempts.get(turn.id)
            linked = by_attempt.get(attempt.id, []) if attempt else []
            unavailable = any((source.document_id, source.chunk_id) not in verified
                for source in linked + (context_by_attempt.get(attempt.id, []) if attempt else []))
            turns.append(dict(id=turn.id, ordinal=turn.ordinal, question=turn.question,
                created_at=turn.created_at.isoformat(), attempt_id=attempt.id if attempt else None,
                model_id=attempt.model_id if attempt else None, status=attempt.state if attempt else None,
                answer=attempt.answer if attempt and not unavailable else '',
                # Citations saved before BE023 are converted to the current shape.
                citations=[public_citation(source.citation) for source in linked] if not unavailable else [],
                context_flags=[flag for flag in (attempt.context_metadata or {}).get('flags', [])
                    if flag in {'truncated', 'history_filtered', 'summary_failed', 'query_fallback'}] if attempt else [],
                content_unavailable=unavailable, error_code=attempt.error_code if attempt else None,
                started_at=attempt.started_at.isoformat() if attempt else None,
                finished_at=attempt.finished_at.isoformat() if attempt and attempt.finished_at else None))
        result = dict(conversation=self._metadata_page(owner, [chat])[0], turns=turns,
                      next_cursor=encode_cursor([chat.id, page[0].ordinal]) if len(rows) > limit else None)
        self.db.commit()
        return result

    def require_chat_access(self, owner: str, conversation_id: str) -> str | None:
        """Check, for one new turn, that this conversation may still be used for chat.

        A general conversation always may. A project conversation may only while the
        project is open and the owner is an active member or an active administrator;
        both are read from the database for every turn. A turn already running is not
        stopped by a later change: retrieval still applies the read rules in SQL.

        Returns:
            The conversation's project ID, or None for a general conversation.

        Raises:
            ConversationError: 404 ``conversation_not_found``; 403
                ``project_access_required`` (removed member, archived project).
        """
        chat = self.owned(owner, conversation_id)
        if chat.project_id is None:
            return None
        allowed = self.db.scalar(select(Project.id).where(
            Project.id == chat.project_id,
            ProjectReadAccess.readable_project_predicate(owner),
            open_project_condition(),
        ))
        if allowed is None:
            raise ConversationError(403, 'project_access_required')
        return chat.project_id

    def verified_context_sources(self, owner: str, sources: set[tuple[str, str]],
                                 conversation_id: str) -> set:
        """Return the (document, chunk) sources that still exist and may still be used in chat.

        Earlier answers go back into the prompt, so this uses the chat rules narrowed
        to the conversation's libraries: a source from an archived project, or from a
        project other than the conversation's, is dropped, even for an administrator.
        The project is read from the stored conversation, never taken from a caller.
        """
        if not sources:
            return set()
        project_id = self.owned(owner, conversation_id).project_id
        readable = DocumentAccessService.conversation_documents_statement(
            self.db, owner, project_id).with_only_columns(Document.id)
        return set(self.db.execute(select(DocumentChunk.document_id, DocumentChunk.id).where(
            DocumentChunk.id.in_([source[1] for source in sources]),
            DocumentChunk.document_id.in_(readable))).all()) & sources

    def context_snapshot(self, owner: str, conversation_id: str, cutoff: int,
                         policy_version: int, *, recent_limit: int = 6):
        """Create an authorized snapshot of conversation history.

        Args:
            owner: ID of the conversation owner.
            conversation_id: ID of the conversation to read.
            cutoff: Include only turns with an ordinal less than this value.
            policy_version: Policy version used to compute the fingerprint.
            recent_limit: Maximum number of recent eligible exchanges whose text
                should be loaded. A value of 0 loads metadata only.

        Returns:
            A HistorySnapshot containing history metadata, recent question-and-
            answer pairs, a fingerprint, and the history-filtered status.

        Raises:
            ConversationError: If the owner does not own the conversation.
        """
        import hashlib
        from ruvie.services.chat.context import HistoryPair, HistorySnapshot
        self.owned(owner, conversation_id)
        entries, filtered, after = [], False, 0
        while True:
            latest = select(func.max(ChatGenerationAttempt.ordinal)).where(
                ChatGenerationAttempt.turn_id == ChatTurn.id).correlate(ChatTurn).scalar_subquery()
            rows = list(self.db.execute(select(ChatTurn.id, ChatTurn.ordinal,
                ChatGenerationAttempt.id.label('attempt_id'), ChatGenerationAttempt.state,
                ChatGenerationAttempt.context_metadata,
                (func.length(ChatGenerationAttempt.answer) > 0).label('has_answer')).outerjoin(ChatGenerationAttempt,
                and_(ChatGenerationAttempt.turn_id == ChatTurn.id, ChatGenerationAttempt.ordinal == latest)).where(
                ChatTurn.conversation_id == conversation_id, ChatTurn.ordinal > after,
                ChatTurn.ordinal < cutoff).order_by(ChatTurn.ordinal).limit(100)))
            if not rows:
                break
            ids = [row.attempt_id for row in rows if row.attempt_id]
            by_attempt = {}
            for model in (ChatAttemptSource, ChatAttemptContextSource):
                for source in self.db.scalars(select(model).where(model.attempt_id.in_(ids))):
                    by_attempt.setdefault(source.attempt_id, set()).add(
                        (source.document_id, source.chunk_id))
            all_sources = set().union(*by_attempt.values()) if by_attempt else set()
            verified = self.verified_context_sources(owner, all_sources, conversation_id)
            for row in rows:
                sources = by_attempt.get(row.attempt_id, set())
                denied = not sources.issubset(verified)
                incomplete = row.context_metadata is not None and row.context_metadata.get('prepared') is not True
                skipped = row.state != 'completed' or not row.has_answer or denied or incomplete
                filtered = filtered or denied
                entries.append(dict(ordinal=row.ordinal, turn_id=row.id, attempt_id=row.attempt_id,
                    state=row.state, skipped=skipped, sources=sorted(sources)))
            after = rows[-1].ordinal
        # A transcript can be large: only recent eligible exchanges load text here.
        recent = [entry for entry in entries if not entry['skipped']][-recent_limit:] if recent_limit else []
        pairs = []
        for entry in recent:
            text = self.db.execute(select(ChatTurn.question, ChatGenerationAttempt.answer).join(
                ChatGenerationAttempt, ChatGenerationAttempt.turn_id == ChatTurn.id).where(
                ChatTurn.id == entry['turn_id'], ChatGenerationAttempt.id == entry['attempt_id'])).one()
            if text.answer:
                pairs.append(HistoryPair(entry['ordinal'], entry['turn_id'], entry['attempt_id'],
                    text.question, text.answer, frozenset(map(tuple, entry['sources']))))
            else:
                entry['skipped'] = True
        fingerprint = hashlib.sha256(json.dumps([policy_version, cutoff, entries],
            sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        return HistorySnapshot(entries, pairs, fingerprint, filtered)

    def context_pair(self, owner: str, conversation_id: str, entry: dict):
        """Load and validate one question-and-answer pair from a snapshot.

        Args:
            owner: ID of the conversation owner.
            conversation_id: ID of the conversation to read.
            entry: Snapshot entry containing the ordinal, turn ID, attempt ID,
                and related document sources.

        Returns:
            A HistoryPair containing the question, answer, and verified sources.

        Raises:
            ConversationError: If the owner does not own the conversation.
            ContextError: If the sources, attempt, or exchange has changed or is
                no longer valid.
        """
        from ruvie.services.chat.context import HistoryPair, ContextError
        self.owned(owner, conversation_id)
        sources = set(map(tuple, entry['sources']))
        if self.verified_context_sources(owner, sources, conversation_id) != sources:
            raise ContextError('snapshot_changed')
        row = self.db.execute(select(ChatTurn.question, ChatGenerationAttempt.answer).join(
            ChatGenerationAttempt, ChatGenerationAttempt.turn_id == ChatTurn.id).where(
            ChatTurn.conversation_id == conversation_id, ChatTurn.id == entry['turn_id'],
            ChatGenerationAttempt.id == entry['attempt_id'], ChatGenerationAttempt.state == 'completed')).one_or_none()
        if row is None or not row.answer:
            raise ContextError('snapshot_changed')
        return HistoryPair(entry['ordinal'], entry['turn_id'], entry['attempt_id'],
            row.question, row.answer, frozenset(sources))

    def context_checkpoint(self, owner: str, conversation_id: str, prefix: list[dict], policy_version: int):
        """Return the latest fully verified checkpoint; never expose its summary publicly."""
        from sqlalchemy.orm import defer
        from ruvie.models.chat import ChatContextCheckpoint, ChatContextCheckpointInput, ChatContextCheckpointSource
        from ruvie.services.chat.context import prefix_fingerprint
        self.owned(owner, conversation_id)
        if not prefix:
            return None
        statement = select(ChatContextCheckpoint).options(defer(ChatContextCheckpoint.summary)).where(
            ChatContextCheckpoint.owner_user_id == owner, ChatContextCheckpoint.conversation_id == conversation_id,
            ChatContextCheckpoint.policy_version == policy_version,
            ChatContextCheckpoint.through_ordinal <= prefix[-1]['ordinal']).order_by(
            ChatContextCheckpoint.through_ordinal.desc(), ChatContextCheckpoint.created_at.desc())
        for checkpoint in self.db.scalars(statement).yield_per(50):
            covered = [e for e in prefix if e['ordinal'] <= checkpoint.through_ordinal]
            if checkpoint.input_fingerprint != prefix_fingerprint(covered, policy_version):
                continue
            inputs = list(self.db.scalars(select(ChatContextCheckpointInput).where(
                ChatContextCheckpointInput.checkpoint_id == checkpoint.id).order_by(ChatContextCheckpointInput.ordinal)))
            if [(i.ordinal, i.turn_id, i.attempt_id, i.skipped) for i in inputs] != [
                    (e['ordinal'], e['turn_id'], e['attempt_id'], e['skipped']) for e in covered]:
                continue
            sources = {(s.document_id, s.chunk_id) for s in self.db.scalars(
                select(ChatContextCheckpointSource).where(ChatContextCheckpointSource.checkpoint_id == checkpoint.id))}
            expected = {tuple(source) for e in covered if not e['skipped'] for source in e['sources']}
            if sources != expected or self.verified_context_sources(owner, sources, conversation_id) != sources:
                continue
            return dict(id=checkpoint.id, through_ordinal=checkpoint.through_ordinal,
                summary=checkpoint.summary, sources=sources)
        return None

    def save_context_checkpoint(self, owner: str, accepted: dict, prefix: list[dict],
                                summary: str, sources: set, policy_version: int, model_id: str, previous_id=None):
        """Revalidate and atomically persist an immutable checkpoint under the live-attempt fence."""
        from uuid import uuid4
        from ruvie.models.chat import ChatContextCheckpoint, ChatContextCheckpointInput, ChatContextCheckpointSource
        from ruvie.services.chat.context import prefix_fingerprint, ContextError
        self.owned(owner, accepted['conversation_id'], lock=True)
        self.recover(owner, accepted['conversation_id'])
        attempt = self.db.get(ChatGenerationAttempt, accepted['attempt_id'])
        if attempt is None or attempt.owner_user_id != owner or attempt.state != 'generating':
            self.db.commit()
            raise ContextError('context_stopped')
        current = self.context_snapshot(owner, accepted['conversation_id'], prefix[-1]['ordinal'] + 1,
            policy_version, recent_limit=0)
        fingerprint = prefix_fingerprint(prefix, policy_version)
        if fingerprint != prefix_fingerprint(current.entries, policy_version) or self.verified_context_sources(
                owner, sources, accepted['conversation_id']) != sources:
            raise ContextError('snapshot_changed')
        checkpoint_id = str(uuid4())
        self.db.add(ChatContextCheckpoint(id=checkpoint_id, conversation_id=accepted['conversation_id'],
            owner_user_id=owner, through_ordinal=prefix[-1]['ordinal'], summary=summary,
            input_fingerprint=fingerprint, policy_version=policy_version, model_id=model_id,
            previous_checkpoint_id=previous_id))
        self.db.flush()
        self.db.add_all([ChatContextCheckpointInput(checkpoint_id=checkpoint_id, ordinal=e['ordinal'],
            turn_id=e['turn_id'], attempt_id=e['attempt_id'], skipped=e['skipped']) for e in prefix])
        self.db.add_all([ChatContextCheckpointSource(checkpoint_id=checkpoint_id,
            document_id=d, chunk_id=c) for d, c in sorted(sources)])
        self.db.commit()
        return checkpoint_id

    def rename(self, owner: str, conversation_id: str, title: str, expected_version: int) -> dict:
        """Compare the version while holding the conversation lock, then commit the name."""
        title = title.strip()
        if not 1 <= len(title) <= 120:
            raise ConversationError(422, 'invalid_title')
        chat = self.owned(owner, conversation_id, lock=True)
        if chat.version != expected_version:
            raise ConversationError(409, 'version_conflict')
        chat.title, chat.version, chat.updated_at = title, chat.version + 1, datetime.now(timezone.utc)
        self.db.flush()
        result = self._metadata_page(owner, [chat])[0]
        self.db.commit()
        return result

    def delete(self, owner: str, conversation_id: str):
        """Delete the owned graph after recovering leases and rejecting live generation."""
        chat = self.owned(owner, conversation_id, lock=True)
        self.recover(owner, chat.id)
        active = self.db.scalar(select(ChatGenerationAttempt.id).where(
            ChatGenerationAttempt.conversation_id == chat.id, ChatGenerationAttempt.state == 'generating'))
        if active:
            raise ConversationError(409, 'generation_active')
        self.db.delete(chat)
        self.db.commit()



    def recorded(self, owner: str, request_id: str, fingerprint: str):
        """Reject duplicate operations without exposing resources owned by another user."""
        attempt = self.db.scalar(select(ChatGenerationAttempt).where(
            ChatGenerationAttempt.owner_user_id == owner, ChatGenerationAttempt.request_id == request_id))
        if attempt:
            if attempt.request_fingerprint != fingerprint:
                raise ConversationError(409, 'request_conflict')
            raise ConversationError(409, 'request_already_recorded', conversation_id=attempt.conversation_id,
                                    turn_id=attempt.turn_id, attempt_id=attempt.id)

    def accept(self, owner: str, request_id: str, message: str | None, model_id: str,
               conversation_id: str | None = None, turn_id: str | None = None, *, fingerprint: str | None = None,
               project_id: str | None = None) -> dict:
        """Atomically admit a question/retry before provider work; never hold this transaction during IO.

        A new conversation gets ``project_id``, already checked by the caller with
        ``require_project_for_new_chat``; it is fixed for the conversation's lifetime.
        """
        import hashlib
        from uuid import uuid4
        from datetime import timedelta
        from sqlalchemy import text
        fingerprint = fingerprint or hashlib.sha256(json.dumps([conversation_id, turn_id, message, model_id],
                                                ensure_ascii=False).encode()).hexdigest()
        if self.db.get_bind().dialect.name == 'postgresql':
            # Serialize the same owner's request key across processes, including new-chat requests.
            key = int.from_bytes(hashlib.sha256((owner + ':' + request_id).encode()).digest()[:8], 'big', signed=True)
            self.db.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': key})
        chat = self.owned(owner, conversation_id, lock=True) if conversation_id else None
        self.recorded(owner, request_id, fingerprint)
        now = datetime.now(timezone.utc)
        if chat:
            self.recover(owner, chat.id)
            if self.db.scalar(select(ChatGenerationAttempt.id).where(
                ChatGenerationAttempt.conversation_id == chat.id, ChatGenerationAttempt.state == 'generating')):
                raise ConversationError(409, 'generation_active')
        else:
            if turn_id or not message or not message.strip():
                raise ConversationError(422, 'invalid_chat_request')
            chat = ChatConversation(id=str(uuid4()), owner_user_id=owner, project_id=project_id,
                                    title=' '.join(message.split())[:80], created_at=now, updated_at=now)
            self.db.add(chat)
            self.db.flush()
        if turn_id:
            turn = self.db.scalar(select(ChatTurn).where(ChatTurn.id == turn_id, ChatTurn.conversation_id == chat.id))
            if turn is None:
                raise ConversationError(404, 'turn_not_found')
        else:
            if not message or not message.strip():
                raise ConversationError(422, 'invalid_chat_request')
            ordinal = (self.db.scalar(select(func.max(ChatTurn.ordinal)).where(ChatTurn.conversation_id == chat.id)) or 0) + 1
            turn = ChatTurn(id=str(uuid4()), conversation_id=chat.id, ordinal=ordinal, question=message.strip(), created_at=now)
            self.db.add(turn)
            self.db.flush()
        ordinal = (self.db.scalar(select(func.max(ChatGenerationAttempt.ordinal)).where(ChatGenerationAttempt.turn_id == turn.id)) or 0) + 1
        attempt = ChatGenerationAttempt(id=str(uuid4()), turn_id=turn.id, conversation_id=chat.id,
                    owner_user_id=owner, request_id=request_id, request_fingerprint=fingerprint,
                    ordinal=ordinal, model_id=model_id, lease_expires_at=now + timedelta(seconds=60))
        self.db.add(attempt)
        chat.updated_at = now
        result = dict(conversation_id=chat.id, turn_id=turn.id, attempt_id=attempt.id)
        self.db.commit()
        return result

    def persist(self, owner: str, attempt_id: str, *, text='', state=None, error_code=None, citations=None,
                context_metadata=None, context_sources=None) -> bool:
        """Commit a batch only while this exact attempt is live; terminal writes are fenced."""
        from datetime import timedelta
        attempt = self.db.scalar(select(ChatGenerationAttempt).where(
            ChatGenerationAttempt.id == attempt_id, ChatGenerationAttempt.owner_user_id == owner))
        if attempt is None:
            return False
        self.owned(owner, attempt.conversation_id, lock=True)
        self.recover(owner, attempt.conversation_id)
        self.db.refresh(attempt)
        if attempt.state != 'generating':
            self.db.commit()
            return False
        if (context_metadata is None) != (context_sources is None):
            raise ValueError('context metadata and sources must be committed together')
        if context_metadata is not None:
            if attempt.context_metadata is not None:
                raise ConversationError(409, 'context_already_recorded')
            if context_metadata.get('prepared') is not True:
                raise ValueError('incomplete context metadata')
            for document_id, chunk_id in sorted(set(context_sources)):
                self.db.add(ChatAttemptContextSource(attempt_id=attempt.id,
                    document_id=document_id, chunk_id=chunk_id))
            attempt.context_metadata = context_metadata
        if citations is not None:
            if self.db.scalar(select(ChatAttemptSource.attempt_id).where(ChatAttemptSource.attempt_id == attempt.id).limit(1)):
                raise ConversationError(409, 'sources_already_recorded')
            for ordinal, citation in enumerate(citations, 1):
                self.db.add(ChatAttemptSource(attempt_id=attempt.id, ordinal=ordinal,
                    document_id=citation['document_id'], chunk_id=citation['chunk_id'], citation=citation))
        attempt.answer += text
        now = datetime.now(timezone.utc)
        attempt.lease_expires_at = now + timedelta(seconds=60)
        if state:
            if state not in {'completed', 'stopped', 'error', 'interrupted'}:
                raise ValueError('invalid terminal state')
            attempt.state, attempt.finished_at, attempt.error_code = state, now, error_code
        self.db.commit()
        return True

    def stop(self, owner: str, conversation_id: str, turn_id: str, attempt_id: str) -> dict:
        """Stop only the identified attempt; repeated or late stops preserve the terminal result."""
        self.owned(owner, conversation_id, lock=True)
        self.recover(owner, conversation_id)
        attempt = self.db.scalar(select(ChatGenerationAttempt).where(
            ChatGenerationAttempt.id == attempt_id, ChatGenerationAttempt.turn_id == turn_id,
            ChatGenerationAttempt.conversation_id == conversation_id, ChatGenerationAttempt.owner_user_id == owner))
        if attempt is None:
            raise ConversationError(404, 'attempt_not_found')
        if attempt.state == 'generating':
            attempt.state, attempt.finished_at = 'stopped', datetime.now(timezone.utc)
        result = dict(attempt_id=attempt.id, status=attempt.state)
        self.db.commit()
        return result

