import hashlib
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from ruvie.services.documents.upload import DocumentUploadService, DocumentUploadRequest, UploadTarget
from ruvie.adapters.blob_storage import LocalBlobStore, S3BlobStore
from ruvie.config import EmbeddingProfile
from ruvie.models import Base, Document, IngestionJob, IngestionJobState, Membership, Project, User


class InMemoryS3:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], dict[str, object]] = {}

    def put_object(self, **kwargs: object) -> None:
        self.objects[(kwargs["Bucket"], kwargs["Key"])] = kwargs


class DocumentUploadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        event.listen(self.engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
        Base.metadata.create_all(self.engine)

        with Session(self.engine) as session:
            session.add_all(
                (
                    User(id="user-alpha", email="alpha@example.com", display_name="Alpha admin", system_role="admin"),
                    Project(id="project-alpha", code="alpha", name="Project Alpha"),
                )
            )
            session.commit()
            session.add(
                Membership(
                    id="membership-alpha",
                    user_id="user-alpha",
                    project_id="project-alpha",
                )
            )
            session.commit()

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_admin_upload_creates_private_blob_document_and_pending_job(self) -> None:
        content = b"Project Alpha technical design"
        with TemporaryDirectory() as directory, Session(self.engine) as session:
            result = DocumentUploadService(session, LocalBlobStore(Path(directory)), EmbeddingProfile("BAAI/bge-m3", 1024, "cosine")).upload(
                DocumentUploadRequest(
                    actor_user_id="user-alpha",
                    target=UploadTarget.project("project-alpha"),
                    request_id="private-blob",
                    title="Alpha design",
                    filename="../../alpha.pdf",
                    content=content,
                )
            )

            stored_paths = [path for path in Path(directory).rglob("*") if path.is_file()]
            self.assertEqual(len(stored_paths), 1)
            self.assertEqual(stored_paths[0].read_bytes(), content)
            self.assertNotIn("..", stored_paths[0].relative_to(directory).parts)

            document = session.get(Document, result.document_id)
            job = session.scalar(select(IngestionJob).where(IngestionJob.document_id == result.document_id))
            self.assertEqual(document.content_hash, hashlib.sha256(content).hexdigest())
            self.assertEqual(document.project_id, "project-alpha")
            self.assertEqual(document.scope, "project")
            self.assertEqual(document.uploaded_by_user_id, "user-alpha")
            self.assertEqual(document.original_filename, "alpha.pdf")
            self.assertEqual(job.state, IngestionJobState.PENDING)

    def test_s3_adapter_stores_a_private_object_under_its_prefix(self) -> None:
        client = InMemoryS3()

        uri = S3BlobStore(client, bucket="ruvie-private", prefix="ingestion").put(
            key="projects/alpha/document.pdf", content=b"alpha", mime_type="application/pdf"
        )

        self.assertEqual(uri, "s3://ruvie-private/ingestion/projects/alpha/document.pdf")
        stored = client.objects[("ruvie-private", "ingestion/projects/alpha/document.pdf")]
        self.assertEqual(stored["Body"], b"alpha")
        self.assertEqual(stored["ACL"], "private")


if __name__ == "__main__":
    unittest.main()
