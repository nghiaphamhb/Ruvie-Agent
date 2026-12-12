"""Delete one whole document for administrators."""
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from ruvie.models import BlobDeletion, Document, Project
from ruvie.services.accounts import AdminAccountService


class DocumentNotFoundError(LookupError):
    """The document does not exist or was already deleted."""


class DocumentDeletionService:
    """Remove a document, its ingestion job and chunks, and queue its stored file."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def delete(self, actor_user_id: str, document_id: str) -> None:
        """Delete one document of any library, archived projects included.

        In one transaction: queue the blob URI in ``blob_deletions`` and delete the
        document row; its job and chunks go with it by cascade. Stored bytes are
        never edited here; the blob deletion worker removes the file later, so a
        storage failure never blocks the deletion. Chat history keeps its source
        rows and shows them as content that is no longer available.

        Locks are taken in the same order as upload and project purge (admin, then
        project, then document), so a concurrent purge or second deletion waits and
        then finds the document gone.

        Raises:
            AuthenticationRequired: The actor no longer exists or is inactive.
            AdminRequired: The actor is not an administrator.
            DocumentNotFoundError: The document does not exist or is already deleted.
        """
        try:
            AdminAccountService(self.session).require_admin(actor_user_id, lock=True)
            project_id = self.session.scalar(select(Document.project_id).where(Document.id == document_id))
            if project_id is not None:
                self.session.scalar(select(Project.id).where(Project.id == project_id).with_for_update())
            blob_uri = self.session.scalar(
                select(Document.blob_uri).where(Document.id == document_id).with_for_update()
            )
            if blob_uri is None:
                raise DocumentNotFoundError(document_id)
            self.session.execute(
                pg_insert(BlobDeletion)
                .values(id=str(uuid4()), blob_uri=blob_uri)
                .on_conflict_do_nothing(index_elements=["blob_uri"])
            )
            self.session.execute(delete(Document).where(Document.id == document_id))
            self.session.commit()
        except Exception:
            self.session.rollback()
            raise
