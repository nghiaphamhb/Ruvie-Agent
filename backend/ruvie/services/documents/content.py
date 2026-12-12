"""Serve stored document bytes to readers, behind the readable-document predicate."""
from dataclasses import dataclass

from sqlalchemy.orm import Session

from ruvie.adapters.blob_storage import BlobStore
from ruvie.models import Document
from ruvie.services.documents.access import DocumentAccessService

# Stored document IDs are at most 36 characters; a longer ID cannot match and needs no query.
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

    def read(self, user_id: str, document_id: str) -> DocumentContent | None:
        """Return the document file when the user may read it.

        Any ingestion state is allowed, so a pending or failed upload can still be opened.
        Missing and unreadable documents give the same ``None`` so callers cannot tell
        them apart. The read transaction always ends before returning.

        Args:
            user_id: Trusted identity from the authenticated session.
            document_id: Client-supplied ID; never treated as authorization.

        Returns:
            The file name, MIME type and bytes, or ``None`` when the document does not
            exist or is not readable. IDs longer than any stored ID return ``None``
            without a query.

        Raises:
            DocumentContentUnavailable: The blob store failed.
        """
        if len(document_id) > _MAX_DOCUMENT_ID_LENGTH:
            return None
        document = self.session.scalar(
            DocumentAccessService.readable_documents_statement(self.session, user_id)
            .where(Document.id == document_id)
        )
        if document is None:
            self.session.rollback()
            return None
        try:
            data = self.blob_store.get(document.blob_uri)
        except Exception:
            self.session.rollback()
            raise DocumentContentUnavailable from None
        filename, mime_type = document.original_filename, document.mime_type
        self.session.rollback()
        return DocumentContent(filename or "document", mime_type, data)
