"""Company library upload: admin-only, idempotent, no project."""
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import re
from uuid import uuid4

from sqlalchemy import Select, case, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ruvie.adapters.blob_storage import BlobStore
from ruvie.config import EmbeddingProfile
from ruvie.models import (
    Document,
    DocumentRevision,
    IngestionJob,
    IngestionJobState,
    RevisionIngestionState,
    User,
)
from ruvie.services.accounts import AdminAccountService
from ruvie.services.audit import AuditEventWriter
from ruvie.services.documents.upload import UploadValidationError, detect_mime_type

MAX_COMPANY_DOCUMENT_BYTES = 26_214_400
MAX_TITLE_LENGTH = 500
MAX_FILENAME_LENGTH = 255
_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SAFE_ERROR_CODE = re.compile(r"^[a-z0-9_]{1,64}$")


class CompanyUploadError(ValueError):
    """Rejected upload input; ``code`` is one safe 422 code from the contract."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class CompanyUploadRequest:
    """Upload input; the actor comes from the trusted session, never from the form."""
    actor_user_id: str
    request_id: str | None
    title: str | None
    filename: str | None
    content: bytes | None


@dataclass(frozen=True)
class CompanyDocumentView:
    """Public fields of one company document; never holds the blob URI or project."""
    document_id: str
    title: str
    original_filename: str
    mime_type: str
    size_bytes: int
    status: str
    uploaded_at: datetime
    uploader_id: str | None
    uploader_display_name: str | None
    error_code: str | None


def company_document_status(
    revision_state: RevisionIngestionState, job_state: IngestionJobState | None
) -> str:
    """Map revision and job state to the four frontend states.

    Revision ``ready``/``failed`` are final; a pending revision whose job runs is
    ``running``; anything else is ``pending``.
    """
    if revision_state == RevisionIngestionState.READY:
        return "ready"
    if revision_state == RevisionIngestionState.FAILED:
        return "failed"
    if job_state == IngestionJobState.RUNNING:
        return "running"
    return "pending"


def company_document_status_sql():
    """Return a SQL expression equal to ``company_document_status`` for filtering.

    Use it on a statement built from ``company_document_rows``.
    """
    return case(
        (DocumentRevision.ingestion_state == RevisionIngestionState.READY, "ready"),
        (DocumentRevision.ingestion_state == RevisionIngestionState.FAILED, "failed"),
        (IngestionJob.state == IngestionJobState.RUNNING, "running"),
        else_="pending",
    )


def safe_error_code(value: str | None) -> str | None:
    """Return a job error code only when it matches the safe pattern."""
    return value if value is not None and _SAFE_ERROR_CODE.fullmatch(value) else None


def company_document_rows() -> Select:
    """Select company documents with their only revision, job and uploader.

    This applies no read authorization; callers add the readable-document predicate
    or an uploader condition before running it.
    """
    return (
        select(Document, DocumentRevision, IngestionJob, User)
        .join(DocumentRevision, DocumentRevision.document_id == Document.id)
        .outerjoin(IngestionJob, IngestionJob.document_revision_id == DocumentRevision.id)
        .outerjoin(User, User.id == DocumentRevision.uploaded_by_user_id)
        .where(Document.scope == "company")
    )


def company_document_view(row) -> CompanyDocumentView:
    """Build the public view from one ``company_document_rows`` result row."""
    document, revision, job, uploader = row
    return CompanyDocumentView(
        document_id=document.id,
        title=document.title,
        original_filename=revision.original_filename or "",
        mime_type=revision.mime_type,
        size_bytes=revision.size_bytes,
        status=company_document_status(revision.ingestion_state, job.state if job else None),
        uploaded_at=document.created_at,
        uploader_id=uploader.id if uploader else None,
        uploader_display_name=uploader.display_name if uploader else None,
        error_code=safe_error_code(job.error_code) if job else None,
    )


class CompanyDocumentUploadService:
    """Create company documents for administrators, one per upload request."""

    def __init__(self, session: Session, blob_store: BlobStore, embedding_profile: EmbeddingProfile) -> None:
        self.session = session
        self.blob_store = blob_store
        self.embedding_profile = embedding_profile

    def upload(self, request: CompanyUploadRequest) -> CompanyDocumentView:
        """Store one company document, or return the earlier receipt for a repeated request.

        The administrator row is locked for the transaction, so concurrent requests
        from the same admin run one after another and a repeated ``request_id`` finds
        the first result instead of creating a second document.

        Args:
            request: Form values and the session actor. ``request_id`` repeats are
                answered with the first receipt even when the file differs.

        Returns:
            The public view of the new or earlier document.

        Raises:
            AuthenticationRequired: The actor no longer exists or is inactive.
            AdminRequired: The actor is not an administrator.
            CompanyUploadError: The input breaks one contract rule (422 code).
        """
        request_id = request.request_id or ""
        if not _REQUEST_ID.fullmatch(request_id):
            raise CompanyUploadError("validation_error")
        AdminAccountService(self.session).require_admin(request.actor_user_id, lock=True)
        earlier = self._receipt_for(request.actor_user_id, request_id)
        if earlier is not None:
            self.session.commit()
            return earlier

        title, filename, content, mime_type = self._validate(request)
        document_id, revision_id = str(uuid4()), str(uuid4())
        suffix = ".pdf" if mime_type == "application/pdf" else ".txt"
        # The key holds no project or user data; the URI never leaves the backend.
        blob_uri = self.blob_store.put(
            key=f"company/documents/{document_id}/{revision_id}{suffix}",
            content=content,
            mime_type=mime_type,
        )
        try:
            self._persist(request.actor_user_id, request_id, document_id, revision_id,
                          title, filename, content, mime_type, blob_uri)
            self.session.commit()
        except IntegrityError:
            self._discard(blob_uri)
            # Another transaction stored this request first; answer with its receipt.
            earlier = self._receipt_for(request.actor_user_id, request_id)
            if earlier is None:
                raise
            return earlier
        except Exception:
            self._discard(blob_uri)
            raise
        view = self._receipt_for(request.actor_user_id, request_id)
        if view is None:
            raise RuntimeError("stored company document is missing")
        return view

    def _validate(self, request: CompanyUploadRequest) -> tuple[str, str, bytes, str]:
        """Check title, then file presence, size and type; return cleaned values."""
        title = (request.title or "").strip()
        if not title:
            raise CompanyUploadError("title_required")
        if len(title) > MAX_TITLE_LENGTH:
            raise CompanyUploadError("title_too_long")
        if request.content is None:
            raise CompanyUploadError("file_required")
        if not request.content:
            raise CompanyUploadError("file_empty")
        if len(request.content) > MAX_COMPANY_DOCUMENT_BYTES:
            raise CompanyUploadError("file_too_large")
        try:
            mime_type = detect_mime_type(request.content)
        except UploadValidationError:
            raise CompanyUploadError("file_type_unsupported") from None
        return title, self._clean_filename(request.filename, mime_type), request.content, mime_type

    @staticmethod
    def _clean_filename(filename: str | None, mime_type: str) -> str:
        """Keep only the base name, shortened to the column size with its extension kept."""
        name = Path((filename or "").replace("\\", "/")).name.strip()
        if not name:
            name = "document.pdf" if mime_type == "application/pdf" else "document.txt"
        if len(name) > MAX_FILENAME_LENGTH:
            suffix = Path(name).suffix[:16]
            name = name[: MAX_FILENAME_LENGTH - len(suffix)] + suffix
        return name

    def _persist(self, actor_user_id: str, request_id: str, document_id: str, revision_id: str,
                 title: str, filename: str, content: bytes, mime_type: str, blob_uri: str) -> None:
        """Add the document, its only revision, the ingestion job and the audit event."""
        self.session.add(Document(
            id=document_id, scope="company", project_id=None, title=title, allowed_role_codes=[],
        ))
        self.session.flush()
        self.session.add(DocumentRevision(
            id=revision_id,
            document_id=document_id,
            project_id=None,
            uploaded_by_user_id=actor_user_id,
            revision_number=1,
            content_hash=sha256(content).hexdigest(),
            blob_uri=blob_uri,
            original_filename=filename,
            upload_request_id=request_id,
            mime_type=mime_type,
            size_bytes=len(content),
            ingestion_state=RevisionIngestionState.PENDING,
            embedding_model_id=self.embedding_profile.model_id,
            embedding_dimension=self.embedding_profile.dimension,
            embedding_distance_metric=self.embedding_profile.distance_metric,
        ))
        self.session.flush()
        self.session.add(IngestionJob(id=str(uuid4()), document_revision_id=revision_id))
        AuditEventWriter.append(
            self.session,
            actor_user_id,
            action="document.upload",
            resource_type="document",
            resource_id=document_id,
            outcome="allow",
            reason="company_document_created",
        )

    def _receipt_for(self, actor_user_id: str, request_id: str) -> CompanyDocumentView | None:
        """Load the document this actor created with this request ID, if any."""
        row = self.session.execute(
            company_document_rows()
            .where(
                DocumentRevision.uploaded_by_user_id == actor_user_id,
                DocumentRevision.upload_request_id == request_id,
            )
            .execution_options(populate_existing=True)
        ).first()
        return company_document_view(row) if row is not None else None

    def _discard(self, blob_uri: str) -> None:
        """Roll back and remove the blob written for a transaction that did not commit."""
        self.session.rollback()
        with suppress(Exception):
            self.blob_store.delete(blob_uri)
