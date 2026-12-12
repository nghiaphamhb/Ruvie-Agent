import base64
import binascii
from dataclasses import dataclass
import json
import re
from uuid import uuid4

from sqlalchemy import delete, exists, func, or_, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ruvie.contracts.projects import (
    AdminProject,
    AdminProjectMember,
    AdminProjectMembers,
    AdminProjectsPage,
    CreateProjectRequest,
    ProjectDocumentCounts,
    ProjectMember,
    ProjectOverview,
    UpdateProjectRequest,
)
from ruvie.models import BlobDeletion, ChatConversation, Document, IngestionJob, Membership, Project, User
from ruvie.services.accounts import AdminAccountService
from ruvie.services.audit import AuditEventWriter
from ruvie.services.documents.access import DocumentAccessService, ProjectReadAccess
from ruvie.services.documents.library import COMPANY_DOCUMENT_STATUSES
from ruvie.services.documents.library_view import company_document_status_sql


@dataclass(frozen=True)
class ProjectSummary:
    """Public project fields and list-card counts returned by the project-list API."""
    id: str
    code: str
    name: str
    archived: bool
    description: str
    member_count: int
    document_count: int


class ProjectListingService:
    """Project reads for any signed-in user, filtered by ``readable_project_predicate``.

    A project the user may not open is reported as ``None``, the same answer as a
    missing project, so the API cannot reveal that it exists.
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def list_for_user(self, user_id: str) -> list[ProjectSummary]:
        """Return readable projects ordered by name, with member and document counts.

        An admin sees archived projects too. Documents are counted through the
        readable-document predicate, so a count never includes a document this
        user may not read.
        """
        rows = self.session.execute(
            select(Project, _member_count(), _readable_document_count(user_id))
            .where(ProjectReadAccess.readable_project_predicate(user_id))
            .order_by(Project.name, Project.id)
        ).all()
        return [ProjectSummary(project.id, project.code, project.name, project.archived_at is not None,
                               project.description, member_count, document_count)
                for project, member_count, document_count in rows]

    def get_overview(self, user_id: str, project_id: str) -> ProjectOverview | None:
        """Return one readable project with its member count and document counts by state.

        Documents are counted through the readable-document predicate, so the counts
        never include a document this user may not read.
        """
        project = self._readable(user_id, project_id)
        if project is None:
            return None
        member_count = self.session.scalar(
            select(func.count()).select_from(Membership).where(Membership.project_id == project.id))
        readable = DocumentAccessService.readable_documents_statement(
            self.session, user_id).with_only_columns(Document.id)
        status = company_document_status_sql()
        rows = self.session.execute(
            select(status, func.count())
            .select_from(Document)
            .outerjoin(IngestionJob, IngestionJob.document_id == Document.id)
            .where(Document.project_id == project.id, Document.id.in_(readable))
            .group_by(status)
        ).all()
        counts = dict.fromkeys(COMPANY_DOCUMENT_STATUSES, 0)
        for state, count in rows:
            counts[state.value if hasattr(state, "value") else state] = count
        return ProjectOverview(
            id=project.id, code=project.code, name=project.name, description=project.description,
            archived=project.archived_at is not None, member_count=member_count,
            documents=ProjectDocumentCounts(**counts),
        )

    def list_members(self, user_id: str, project_id: str) -> list[ProjectMember] | None:
        """Return the members of a readable project ordered by display name.

        Email is included only when the caller is an active administrator in the
        database; members see each other's display names only.
        """
        if self._readable(user_id, project_id) is None:
            return None
        is_admin = self.session.scalar(select(exists().where(
            User.id == user_id, User.is_active.is_(True), User.system_role == "admin")))
        rows = self.session.execute(
            select(User.id, User.display_name, User.email)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.project_id == project_id)
            .order_by(User.display_name, User.id)
        ).all()
        return [ProjectMember(id=row[0], display_name=row[1], email=row[2] if is_admin else None)
                for row in rows]

    def _readable(self, user_id: str, project_id: str) -> Project | None:
        return self.session.scalar(select(Project).where(
            Project.id == project_id, ProjectReadAccess.readable_project_predicate(user_id)))


CODE_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,100}")
MAX_NAME_LENGTH = 255
MAX_DESCRIPTION_LENGTH = 1000
MAX_QUERY_LENGTH = 255
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100
PROJECT_STATES = ("active", "archived", "all")

# Unique constraints whose violation means another request took the code or name first.
# ``projects_code_key`` is PostgreSQL's name for the 0002 key. Since 0022 a name is
# unique only among projects that are not purged (``uq_projects_name_active``).
_CODE_CONSTRAINTS = ("uq_projects_code_lower", "projects_code_key")
_NAME_CONSTRAINTS = ("uq_projects_name_active",)


class ProjectError(Exception):
    """A project rule failed; the API returns ``status_code`` with ``{detail: {code}}``."""

    def __init__(self, status_code: int, code: str) -> None:
        super().__init__(code)
        self.status_code = status_code
        self.code = code


def _project_not_found() -> ProjectError:
    # Missing and purged projects look the same to every caller.
    return ProjectError(404, "project_not_found")


def _encode_cursor(name: str, project_id: str) -> str:
    """Encode the last row's sort key (name, id) as an opaque URL-safe string."""
    raw = json.dumps([name, project_id], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[str, str]:
    """Return the sort key inside a cursor.

    Raises:
        ProjectError: 422 ``validation_error`` when the cursor was not produced here.
    """
    try:
        if len(cursor) > 1000:
            raise ValueError
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        name, project_id = json.loads(raw)
        if not isinstance(name, str) or not isinstance(project_id, str) or not 0 < len(project_id) <= 36:
            raise ValueError
        return name, project_id
    except (ValueError, TypeError, binascii.Error, UnicodeDecodeError):
        raise ProjectError(422, "validation_error") from None


def _clean_name(value: str) -> str:
    """Trim a project name and check its length.

    Raises:
        ProjectError: 422 ``name_required`` or ``name_too_long``.
    """
    name = value.strip()
    if not name:
        raise ProjectError(422, "name_required")
    if len(name) > MAX_NAME_LENGTH:
        raise ProjectError(422, "name_too_long")
    return name


def _clean_description(value: str) -> str:
    """Trim a description; an empty string means "no description".

    Raises:
        ProjectError: 422 ``description_too_long``.
    """
    description = value.strip()
    if len(description) > MAX_DESCRIPTION_LENGTH:
        raise ProjectError(422, "description_too_long")
    return description


def _member_count():
    return (select(func.count()).select_from(Membership)
            .where(Membership.project_id == Project.id).correlate(Project).scalar_subquery())


def _document_count():
    return (select(func.count()).select_from(Document)
            .where(Document.project_id == Project.id).correlate(Project).scalar_subquery())


def _readable_document_count(user_id: str):
    """Count the documents of the enclosing ``Project`` row that this user may read.

    Args:
        user_id: Trusted identity whose readable-document predicate filters the count.

    Returns:
        A scalar subquery correlated to ``Project``.
    """
    return (DocumentAccessService.readable_documents_statement(None, user_id)
            .with_only_columns(func.count())
            .select_from(Document)
            .where(Document.project_id == Project.id)
            .correlate(Project)
            .scalar_subquery())


def _admin_project(project: Project, member_count: int, document_count: int) -> AdminProject:
    return AdminProject(
        id=project.id, code=project.code, name=project.name, description=project.description,
        archived_at=project.archived_at, member_count=member_count, document_count=document_count,
        created_at=project.created_at,
    )


class AdminProjectService:
    """Manage projects and memberships for an administrator.

    Every method takes the trusted session identity and rechecks administrator
    rights in the database. Write methods lock the admin row and the project row
    until commit, so a role change or a concurrent archive cannot slip between the
    check and the write. Every change writes one ``audit_events`` row.
    """

    def __init__(self, session: Session) -> None:
        self.session = session
        self.accounts = AdminAccountService(session)

    # ----- reads -------------------------------------------------------------

    def list(self, actor_user_id: str, *, query: str | None = None, state: str = "all",
             cursor: str | None = None, limit: int = DEFAULT_PAGE_SIZE) -> AdminProjectsPage:
        """Return one page of projects that are not purged, ordered by name.

        Args:
            actor_user_id: Trusted session identity; must be an active administrator.
            query: Case-insensitive text in the code or the name; ``%`` and ``_`` match literally.
            state: ``active``, ``archived`` or ``all``.
            cursor: ``next_cursor`` from the previous page.
            limit: Page size from 1 to 100.

        Raises:
            ProjectError: 422 ``validation_error`` for an unusable parameter.
        """
        self.accounts.require_admin(actor_user_id)
        query = (query or "").strip().lower()
        if state not in PROJECT_STATES or len(query) > MAX_QUERY_LENGTH or not 1 <= limit <= MAX_PAGE_SIZE:
            raise ProjectError(422, "validation_error")

        statement = select(Project, _member_count(), _document_count()).where(Project.deleted_at.is_(None))
        if state == "active":
            statement = statement.where(Project.archived_at.is_(None))
        elif state == "archived":
            statement = statement.where(Project.archived_at.is_not(None))
        if query:
            statement = statement.where(or_(
                func.lower(Project.code).contains(query, autoescape=True),
                func.lower(Project.name).contains(query, autoescape=True),
            ))
        if cursor:
            name, project_id = _decode_cursor(cursor)
            statement = statement.where(tuple_(Project.name, Project.id) > tuple_(name, project_id))
        rows = self.session.execute(statement.order_by(Project.name, Project.id).limit(limit + 1)).all()

        items = [_admin_project(*row) for row in rows[:limit]]
        next_cursor = None
        if len(rows) > limit:
            last = rows[limit - 1][0]
            next_cursor = _encode_cursor(last.name, last.id)
        return AdminProjectsPage(items=items, next_cursor=next_cursor)

    def list_members(self, actor_user_id: str, project_id: str) -> AdminProjectMembers:
        """Return every member of a project that is not purged, archived included.

        Raises:
            ProjectError: 404 ``project_not_found``.
        """
        self.accounts.require_admin(actor_user_id)
        if self._find(project_id) is None:
            raise _project_not_found()
        rows = self.session.execute(
            select(User.id, User.display_name, User.email, User.is_active, Membership.created_at)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.project_id == project_id)
            .order_by(User.display_name, User.id)
        ).all()
        return AdminProjectMembers(items=[
            AdminProjectMember(id=row[0], display_name=row[1], email=row[2], is_active=row[3], added_at=row[4])
            for row in rows
        ])

    # ----- project writes ----------------------------------------------------

    def create(self, actor_user_id: str, body: CreateProjectRequest) -> AdminProject:
        """Create an active project and audit ``project.create``.

        Raises:
            ProjectError: 422 ``code_invalid``, ``name_required``, ``name_too_long``,
                ``description_too_long``; 409 ``project_code_taken`` (letter case
                ignored) or ``project_name_taken``.
        """
        try:
            actor = self.accounts.require_admin(actor_user_id, lock=True)
            code = body.code.strip()
            if not CODE_PATTERN.fullmatch(code):
                raise ProjectError(422, "code_invalid")
            name = _clean_name(body.name)
            description = _clean_description(body.description)
            # Prechecks give the usual answer; the unique keys still decide concurrent requests.
            if self.session.scalar(select(Project.id).where(func.lower(Project.code) == code.lower())):
                raise ProjectError(409, "project_code_taken")
            # A purged project frees its name; its code stays reserved (checked above).
            if self.session.scalar(select(Project.id).where(Project.name == name, Project.deleted_at.is_(None))):
                raise ProjectError(409, "project_name_taken")

            project = Project(id=str(uuid4()), code=code, name=name, description=description)
            self.session.add(project)
            self.session.flush()
            self._audit(actor.id, "project.create", project.id, "created")
            return self._commit_view(project.id)
        except Exception as error:
            self._rollback(error)
            raise

    def update(self, actor_user_id: str, project_id: str, body: UpdateProjectRequest) -> AdminProject:
        """Change the name and/or description of an active project.

        Only fields present in the body are applied. A ``null`` description clears it.
        ``project.update`` is audited only when a value really changes.

        Raises:
            ProjectError: 422 ``code_immutable`` and the name/description codes of
                ``create``; 404 ``project_not_found``; 409 ``project_archived`` or
                ``project_name_taken``.
        """
        try:
            actor = self.accounts.require_admin(actor_user_id, lock=True)
            if "code" in body.model_fields_set:
                raise ProjectError(422, "code_immutable")
            project = self._lock(project_id)
            if project.archived_at is not None:
                raise ProjectError(409, "project_archived")

            changed = []
            if "name" in body.model_fields_set:
                name = _clean_name(body.name or "")
                if name != project.name:
                    taken = self.session.scalar(
                        select(Project.id).where(Project.name == name, Project.id != project.id,
                                                 Project.deleted_at.is_(None)))
                    if taken:
                        raise ProjectError(409, "project_name_taken")
                    project.name = name
                    changed.append("name")
            if "description" in body.model_fields_set:
                description = _clean_description(body.description or "")
                if description != project.description:
                    project.description = description
                    changed.append("description")
            if changed:
                self.session.flush()
                self._audit(actor.id, "project.update", project.id, "changed_" + "_".join(changed))
            return self._commit_view(project.id)
        except Exception as error:
            self._rollback(error)
            raise

    def set_archived(self, actor_user_id: str, project_id: str, archived: bool) -> AdminProject:
        """Archive (``archived=True``) or restore a project; repeating a call changes nothing.

        Audits ``project.archive`` or ``project.restore`` only when the state changes.

        Raises:
            ProjectError: 404 ``project_not_found``, also for a purged project.
        """
        try:
            actor = self.accounts.require_admin(actor_user_id, lock=True)
            project = self._lock(project_id)
            if (project.archived_at is not None) != archived:
                project.archived_at = func.now() if archived else None
                self.session.flush()
                action = "project.archive" if archived else "project.restore"
                self._audit(actor.id, action, project.id, "archived" if archived else "restored")
            return self._commit_view(project.id)
        except Exception as error:
            self._rollback(error)
            raise

    def purge(self, actor_user_id: str, project_id: str, confirm_code: str) -> None:
        """Delete an archived project's documents for good and keep only its row.

        In one transaction: queue every document blob in ``blob_deletions``, delete
        the documents (their jobs and chunks go with them), delete the project's
        conversations (turns, attempts, sources and checkpoints cascade), delete the
        memberships, set ``deleted_at`` and audit ``project.purge``. Storage is not touched here;
        the blob deletion worker removes the files later, so a storage failure never
        blocks the purge. The project row stays because audit events reference it.

        Raises:
            ProjectError: 404 ``project_not_found`` (also when already purged);
                409 ``project_not_archived``; 422 ``confirm_code_mismatch``.
        """
        try:
            actor = self.accounts.require_admin(actor_user_id, lock=True)
            # The lock makes a second, concurrent purge wait and then see deleted_at.
            project = self._lock(project_id)
            if project.archived_at is None:
                raise ProjectError(409, "project_not_archived")
            # Exact, case-sensitive match: this action cannot be undone.
            if confirm_code.strip() != project.code:
                raise ProjectError(422, "confirm_code_mismatch")

            blob_uris = list(self.session.scalars(
                select(Document.blob_uri).where(Document.project_id == project.id)))
            if blob_uris:
                self.session.execute(
                    pg_insert(BlobDeletion)
                    .values([{"id": str(uuid4()), "blob_uri": uri} for uri in blob_uris])
                    .on_conflict_do_nothing(index_elements=["blob_uri"])
                )
            self.session.execute(delete(Document).where(Document.project_id == project.id))
            # Every member's conversations in this project go, live generations included:
            # a running turn then finds its attempt gone and stops writing (persist -> False).
            conversations = self.session.execute(
                delete(ChatConversation).where(ChatConversation.project_id == project.id)).rowcount
            self.session.execute(delete(Membership).where(Membership.project_id == project.id))
            project.deleted_at = func.now()
            self.session.flush()
            self._audit(actor.id, "project.purge", project.id,
                        f"purged_documents_{len(blob_uris)}_conversations_{conversations}")
            self.session.commit()
        except Exception as error:
            self._rollback(error)
            raise

    # ----- membership writes -------------------------------------------------

    def add_member(self, actor_user_id: str, project_id: str, user_id: str) -> tuple[AdminProjectMember, bool]:
        """Add an account to a project; a disabled account may be added.

        Returns:
            The member and ``True`` when a membership was created, or ``False`` when
            the account was already a member (nothing changes, nothing is audited).

        Raises:
            ProjectError: 404 ``project_not_found`` or ``account_not_found``;
                409 ``project_archived``.
        """
        try:
            actor = self.accounts.require_admin(actor_user_id, lock=True)
            # The project lock also serializes concurrent adds of the same account.
            project = self._lock(project_id)
            if project.archived_at is not None:
                raise ProjectError(409, "project_archived")
            user = self.session.scalar(select(User).where(User.id == user_id))
            if user is None:
                raise ProjectError(404, "account_not_found")
            membership = self.session.scalar(select(Membership).where(
                Membership.project_id == project.id, Membership.user_id == user.id))
            created = membership is None
            if created:
                membership = Membership(id=str(uuid4()), user_id=user.id, project_id=project.id)
                self.session.add(membership)
                self.session.flush()
                self.session.refresh(membership)
                AuditEventWriter.append(
                    self.session, actor.id, action="project.member.add", resource_type="user",
                    resource_id=user.id, outcome="allow", reason="member_added", project_id=project.id,
                )
            member = AdminProjectMember(id=user.id, display_name=user.display_name, email=user.email,
                                        is_active=user.is_active, added_at=membership.created_at)
            self.session.commit()
            return member, created
        except Exception as error:
            self._rollback(error)
            raise

    def remove_member(self, actor_user_id: str, project_id: str, user_id: str) -> None:
        """Remove an account from a project; removing a non-member changes nothing.

        Audits ``project.member.remove`` only when a membership was deleted.

        Raises:
            ProjectError: 404 ``project_not_found``; 409 ``project_archived``.
        """
        try:
            actor = self.accounts.require_admin(actor_user_id, lock=True)
            project = self._lock(project_id)
            if project.archived_at is not None:
                raise ProjectError(409, "project_archived")
            removed = self.session.execute(
                Membership.__table__.delete().where(
                    Membership.project_id == project.id, Membership.user_id == user_id)
            ).rowcount
            if removed:
                AuditEventWriter.append(
                    self.session, actor.id, action="project.member.remove", resource_type="user",
                    resource_id=user_id, outcome="allow", reason="member_removed", project_id=project.id,
                )
            self.session.commit()
        except Exception as error:
            self._rollback(error)
            raise

    # ----- helpers -----------------------------------------------------------

    def _find(self, project_id: str) -> Project | None:
        """Return the project unless it is missing or purged."""
        return self.session.scalar(select(Project).where(Project.id == project_id, Project.deleted_at.is_(None)))

    def _lock(self, project_id: str) -> Project:
        """Lock and reload the project row until the transaction ends.

        Raises:
            ProjectError: 404 ``project_not_found`` when missing or purged.
        """
        project = self.session.scalar(
            select(Project).where(Project.id == project_id, Project.deleted_at.is_(None))
            .execution_options(populate_existing=True).with_for_update()
        )
        if project is None:
            raise _project_not_found()
        return project

    def _audit(self, actor_id: str, action: str, project_id: str, reason: str) -> None:
        AuditEventWriter.append(
            self.session, actor_id, action=action, resource_type="project",
            resource_id=project_id, outcome="allow", reason=reason, project_id=project_id,
        )

    def _commit_view(self, project_id: str) -> AdminProject:
        """Read the project with its counts, then commit; the view is built before commit."""
        row = self.session.execute(
            select(Project, _member_count(), _document_count())
            .where(Project.id == project_id).execution_options(populate_existing=True)
        ).one()
        view = _admin_project(*row)
        self.session.commit()
        return view

    def _rollback(self, error: Exception) -> None:
        """Roll back and turn a lost unique-key race into the contract's 409 code."""
        self.session.rollback()
        if isinstance(error, IntegrityError):
            constraint = getattr(getattr(error.orig, "diag", None), "constraint_name", None)
            if constraint in _CODE_CONSTRAINTS:
                raise ProjectError(409, "project_code_taken") from None
            if constraint in _NAME_CONSTRAINTS:
                raise ProjectError(409, "project_name_taken") from None
