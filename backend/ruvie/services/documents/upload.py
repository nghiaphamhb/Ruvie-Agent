"""Document upload: administrators only, idempotent, into the company library or a project."""
from contextlib import suppress
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ruvie.adapters.blob_storage import BlobStore
from ruvie.config import EmbeddingProfile
from ruvie.models import MAX_DOCUMENT_BYTES, Document, IngestionJob, Project
from ruvie.services.accounts import AdminAccountService
from ruvie.services.documents.formats import (
    DOCX_MIME_TYPE,
    PPTX_MIME_TYPE,
    XLSX_MIME_TYPE,
    UnsupportedDocumentError,
    inspect_office_package,
)
from ruvie.services.documents.library_view import (
    DocumentView,
    company_document_view,
    document_rows,
)

MAX_TITLE_LENGTH = 500
MAX_FILENAME_LENGTH = 255
_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# Extension of the blob key and of the file name used when the upload has none.
_EXTENSIONS = {
    "application/pdf": ".pdf",
    "text/plain": ".txt",
    "text/csv": ".csv",
    "text/markdown": ".md",
    DOCX_MIME_TYPE: ".docx",
    XLSX_MIME_TYPE: ".xlsx",
    PPTX_MIME_TYPE: ".pptx",
}
_TEXT_TYPES_BY_EXTENSION = {".csv": "text/csv", ".md": "text/markdown", ".markdown": "text/markdown"}


class UploadValidationError(ValueError):
    """The bytes are not a supported document type."""


def detect_mime_type(content: bytes, filename: str | None = None) -> str:
    """Detect a supported type from the bytes; the uploaded Content-Type is not trusted.

    The file name only tells apart kinds of UTF-8 text; binary formats are recognised
    from their bytes alone.

    Args:
        content: The uploaded bytes.
        filename: The uploaded file name, used only for ``.csv``, ``.md`` and
            ``.markdown`` text.

    Returns:
        ``application/pdf`` for PDF bytes; the DOCX, XLSX or PPTX type for a safe Office
        package; otherwise, for valid UTF-8 text without control characters other than
        tab and line breaks, ``text/csv`` or ``text/markdown`` by extension and
        ``text/plain`` for any other name.

    Raises:
        UploadValidationError: When the bytes are none of these, or an Office package
            is unsafe (see ``inspect_office_package``).
    """
    if content.startswith(b"%PDF-"):
        return "application/pdf"
    if content.startswith(b"PK\x03\x04"):
        try:
            return inspect_office_package(content)
        except UnsupportedDocumentError as error:
            raise UploadValidationError("unsupported Office package") from error
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as error:
        raise UploadValidationError("file must be a supported document or UTF-8 text") from error
    if not text or any((ord(char) < 32 and char not in "\t\n\r") or 127 <= ord(char) <= 159 for char in text):
        raise UploadValidationError("file must be a supported document or UTF-8 text")
    extension = Path((filename or "").replace("\\", "/")).suffix.lower()
    return _TEXT_TYPES_BY_EXTENSION.get(extension, "text/plain")


class DocumentUploadError(ValueError):
    """Rejected upload input; ``code`` is one safe 422 code from the contract."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ProjectNotFoundError(LookupError):
    """The target project does not exist or has been purged."""


class ProjectArchivedError(Exception):
    """The target project is archived and accepts no new documents."""

    def __init__(self, project_id: str) -> None:
        super().__init__(project_id)
        self.project_id = project_id


@dataclass(frozen=True)
class UploadTarget:
    """Where an upload goes: the company library, or one project."""
    scope: str
    project_id: str | None = None

    @classmethod
    def company(cls) -> "UploadTarget":
        """Target the company library."""
        return cls("company")

    @classmethod
    def project(cls, project_id: str) -> "UploadTarget":
        """Target one project; the service checks that it exists."""
        return cls("project", project_id)


@dataclass(frozen=True)
class DocumentUploadRequest:
    """Upload input; the actor comes from the trusted session, never from the form."""
    actor_user_id: str
    target: UploadTarget
    request_id: str | None
    title: str | None
    filename: str | None
    content: bytes | None


class DocumentUploadService:
    """Create one document per upload request for administrators."""

    def __init__(self, session: Session, blob_store: BlobStore, embedding_profile: EmbeddingProfile) -> None:
        self.session = session
        self.blob_store = blob_store
        self.embedding_profile = embedding_profile

    def upload(self, request: DocumentUploadRequest) -> DocumentView:
        """Store one document, or return the earlier receipt for a repeated request.

        The administrator row is locked for the transaction, so concurrent requests
        from the same admin run one after another and a repeated ``request_id`` finds
        the first result instead of creating a second document. A target project row
        is locked too, so a concurrent archive or purge waits for this upload to end.

        Args:
            request: Target, form values and the session actor. ``request_id``
                repeats are answered with the first receipt even when the file or
                target differs.

        Returns:
            The public view of the new or earlier document.

        Raises:
            AuthenticationRequired: The actor no longer exists or is inactive.
            AdminRequired: The actor is not an administrator.
            ProjectNotFoundError: The target project does not exist or was purged.
            ProjectArchivedError: The target project is archived.
            DocumentUploadError: The input breaks one contract rule (422 code).
        """
        request_id = request.request_id or ""
        if not _REQUEST_ID.fullmatch(request_id):
            raise DocumentUploadError("validation_error")
        AdminAccountService(self.session).require_admin(request.actor_user_id, lock=True)
        earlier = self._receipt_for(request.actor_user_id, request_id)
        if earlier is not None:
            self.session.commit()
            return earlier
        target = request.target
        if target.scope == "project":
            self._require_open_project(target.project_id)
        elif target.scope != "company":
            raise DocumentUploadError("validation_error")

        title, filename, content, mime_type = self._validate(request)
        document_id = str(uuid4())
        suffix = _EXTENSIONS[mime_type]
        # The key holds no user data; the URI never leaves the backend.
        prefix = "company" if target.scope == "company" else f"projects/{target.project_id}"
        blob_uri = self.blob_store.put(
            key=f"{prefix}/documents/{document_id}{suffix}",
            content=content,
            mime_type=mime_type,
        )
        try:
            self._persist(request.actor_user_id, request_id, target, document_id,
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
            raise RuntimeError("stored document is missing")
        return view

    def _require_open_project(self, project_id: str | None) -> None:
        """Lock the target project row until the transaction ends and require it to be open.

        Archive and purge lock the same row after the administrator row, so they wait
        for this upload instead of changing the project between the check and the commit.

        Raises:
            ProjectNotFoundError: The project ID is missing, unknown or purged.
            ProjectArchivedError: The project is archived.
        """
        project = None
        if project_id:
            project = self.session.scalar(
                select(Project)
                .where(Project.id == project_id, Project.deleted_at.is_(None))
                .execution_options(populate_existing=True)
                .with_for_update()
            )
        if project is None:
            self.session.rollback()
            raise ProjectNotFoundError(project_id)
        if project.archived_at is not None:
            self.session.rollback()
            raise ProjectArchivedError(project.id)

    def _validate(self, request: DocumentUploadRequest) -> tuple[str, str, bytes, str]:
        """Check title, then file presence, size and type; return cleaned values."""
        title = (request.title or "").strip()
        if not title:
            raise DocumentUploadError("title_required")
        if len(title) > MAX_TITLE_LENGTH:
            raise DocumentUploadError("title_too_long")
        if request.content is None:
            raise DocumentUploadError("file_required")
        if not request.content:
            raise DocumentUploadError("file_empty")
        if len(request.content) > MAX_DOCUMENT_BYTES:
            raise DocumentUploadError("file_too_large")
        try:
            mime_type = detect_mime_type(request.content, request.filename)
        except UploadValidationError:
            raise DocumentUploadError("file_type_unsupported") from None
        return title, self._clean_filename(request.filename, mime_type), request.content, mime_type

    @staticmethod
    def _clean_filename(filename: str | None, mime_type: str) -> str:
        """Keep only the base name, shortened to the column size with its extension kept."""
        name = Path((filename or "").replace("\\", "/")).name.strip()
        if not name:
            name = f"document{_EXTENSIONS[mime_type]}"
        if len(name) > MAX_FILENAME_LENGTH:
            suffix = Path(name).suffix[:16]
            name = name[: MAX_FILENAME_LENGTH - len(suffix)] + suffix
        return name

    def _persist(self, actor_user_id: str, request_id: str, target: UploadTarget, document_id: str,
                 title: str, filename: str, content: bytes, mime_type: str, blob_uri: str) -> None:
        """Add the document and its ingestion job."""
        self.session.add(Document(
            id=document_id,
            scope=target.scope,
            project_id=target.project_id,
            title=title,
            original_filename=filename,
            mime_type=mime_type,
            size_bytes=len(content),
            content_hash=sha256(content).hexdigest(),
            blob_uri=blob_uri,
            uploaded_by_user_id=actor_user_id,
            upload_request_id=request_id,
            embedding_model_id=self.embedding_profile.model_id,
        ))
        self.session.flush()
        self.session.add(IngestionJob(id=str(uuid4()), document_id=document_id))

    def _receipt_for(self, actor_user_id: str, request_id: str) -> DocumentView | None:
        """Load the document this actor created with this request ID, if any."""
        row = self.session.execute(
            document_rows()
            .where(
                Document.uploaded_by_user_id == actor_user_id,
                Document.upload_request_id == request_id,
            )
            .execution_options(populate_existing=True)
        ).first()
        return company_document_view(row) if row is not None else None

    def _discard(self, blob_uri: str) -> None:
        """Roll back and remove the blob written for a transaction that did not commit."""
        self.session.rollback()
        with suppress(Exception):
            self.blob_store.delete(blob_uri)
