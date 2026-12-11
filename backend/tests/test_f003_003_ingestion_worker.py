import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from ruvie.config import EmbeddingProfile
from ruvie.services.documents.ingestion import DocumentIngestionWorker
from ruvie.services.documents.upload import DocumentUploadService, DocumentUploadRequest, UploadTarget
from ruvie.adapters.blob_storage import LocalBlobStore
from ruvie.models import Base, DocumentChunk, IngestionJob, IngestionJobState, Membership, Project, User


class FakeEmbedder:
    def embed(self, texts: list[str]) -> list[list[float]]:
        return [[float(len(text))] + [0.0] * 1023 for text in texts]


class IngestionWorkerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        event.listen(self.engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
        Base.metadata.create_all(self.engine)
        with Session(self.engine) as session:
            session.add_all((User(id="user-1", email="member@example.com", display_name="Admin", system_role="admin"),  Project(id="project-1", code="alpha", name="Project Alpha")))
            session.commit()
            session.add(Membership(id="membership-1", user_id="user-1", project_id="project-1"))
            session.commit()

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_worker_creates_deterministic_chunks_and_marks_job_ready(self) -> None:
        profile = EmbeddingProfile("BAAI/bge-m3", 1024, "cosine")
        with TemporaryDirectory() as directory, Session(self.engine) as session:
            upload = DocumentUploadService(session, LocalBlobStore(Path(directory)), profile).upload(
                DocumentUploadRequest("user-1", UploadTarget.project("project-1"), "worker-test", "Alpha", "alpha.txt", b"alpha bravo charlie")
            )
            job = session.scalar(select(IngestionJob).where(IngestionJob.document_id == upload.document_id))
            worker = DocumentIngestionWorker(session, LocalBlobStore(Path(directory)), FakeEmbedder(), profile, chunk_size=8, chunk_overlap=2)

            self.assertEqual(worker.run_next(), job.id)
            self.assertIsNone(worker.run_next())

            job = session.get(IngestionJob, job.id)
            chunks = session.scalars(select(DocumentChunk).where(DocumentChunk.document_id == upload.document_id).order_by(DocumentChunk.ordinal)).all()
            self.assertEqual(job.state, IngestionJobState.READY)
            self.assertEqual([(chunk.text, chunk.start_offset, chunk.end_offset) for chunk in chunks], [("alpha br", 0, 8), ("bravo ch", 6, 14), ("charlie", 12, 19)])


if __name__ == "__main__":
    unittest.main()
