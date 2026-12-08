"""Serve stored document bytes to readers, behind the readable-document predicate."""
from dataclasses import dataclass

from sqlalchemy.orm import Session

from ruvie.adapters.blob_storage import BlobStore
from ruvie.models import Document
from ruvie.services.audit import AuditEventWriter
from ruvie.services.documents.access import DocumentAccessService

# Document and audit resource IDs are at most 36 characters.
_MAX_DOCUMENT_ID_LENGTH = 36


@dataclass(frozen=True)
class DocumentContent:
    """Original bytes of one readable document; carries no storage location."""

    filename: str
    mime_type: str
    content: bytes


class DocumentContentUnavailable(Exception):
    """The document is readable but its stored bytes could not be read."""


class DocumentContentService:
    """Read a document's stored file for a user who may read the document."""

    def __init__(self, session: Session, blob_store: BlobStore) -> None:
        self.session, self.blob_store = session, blob_store

    def read(self, user_id: str, document_id: str, *, download: bool) -> DocumentContent | None:
        """Return the document file when the user may read it, and audit the decision.

        Any ingestion state is allowed, so a pending or failed upload can still be opened.
        Missing and unreadable documents give the same ``None`` so callers cannot tell
        them apart. The allow event is written only after the bytes were read.

        Args:
            user_id: Trusted identity from the authenticated session.
            document_id: Client-supplied ID; never treated as authorization.
            download: Whether the file is requested as an attachment; selects the
                ``document.download`` instead of the ``document.view`` audit action.

        Returns:
            The file name, MIME type and bytes, or ``None`` when the document does not
            exist or is not readable. IDs longer than any stored ID return ``None``
            without a query or audit event.

        Raises:
            DocumentContentUnavailable: The blob store failed; no allow event is kept.
        """
        if len(document_id) > _MAX_DOCUMENT_ID_LENGTH:
            return None
        action = "document.download" if download else "document.view"
        document = self.session.scalar(
            DocumentAccessService.readable_documents_statement(self.session, user_id)
            .where(Document.id == document_id)
        )
        if document is None:
            self._audit(user_id, action, document_id, "deny", "document_not_readable")
            return None
        try:
            data = self.blob_store.get(document.blob_uri)
        except Exception:
            self.session.rollback()
            raise DocumentContentUnavailable from None
        filename, mime_type, project_id = document.original_filename, document.mime_type, document.project_id
        self._audit(user_id, action, document_id, "allow", "document_readable", project_id)
        return DocumentContent(filename or "document", mime_type, data)

    def _audit(self, user_id: str, action: str, document_id: str, outcome: str, reason: str,
               project_id: str | None = None) -> None:
        """Commit one audit event for a content request."""
        AuditEventWriter.append(
            self.session, user_id, action=action, resource_type="document", resource_id=document_id,
            outcome=outcome, reason=reason, project_id=project_id,
        )
        self.session.commit()
