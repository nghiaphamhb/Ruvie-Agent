import sys
from pathlib import Path
import unittest

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from ruvie.models import Base, Membership, Project, User
from document_fixtures import add_chunk, add_job, make_document
from ruvie.services.documents.retrieval import AuthorizedRetrievalService


class AuthorizedRetrievalServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        event.listen(self.engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
        Base.metadata.create_all(self.engine)
        with Session(self.engine) as session:
            session.add_all((
                User(id="alpha", email="alpha@example.com", display_name="Alpha"),
                User(id="beta", email="beta@example.com", display_name="Beta"),
                Project(id="project-alpha", code="alpha", name="Alpha"),
                Project(id="project-beta", code="beta", name="Beta"),
            ))
            session.commit()
            session.add_all((
                Membership(id="membership", user_id="alpha", project_id="project-alpha"),
                make_document("document-alpha", "project-alpha", "Alpha guide", content_hash="1" * 64),
                make_document("document-granted", "project-beta", "Granted guide", content_hash="2" * 64),
                make_document("document-private", "project-beta", "Private guide", content_hash="3" * 64),
            ))
            session.commit()
            for chunk_id, document_id in (
                ("chunk-alpha", "document-alpha"),
                ("chunk-granted", "document-granted"),
                ("chunk-private", "document-private"),
            ):
                add_job(session, document_id)
                add_chunk(session, document_id, chunk_id=chunk_id, text=chunk_id,
                          vector=[0.0] * 1024, page_start=2, page_end=3)
            session.commit()

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_retrieves_only_authorized_chunks_with_citations(self) -> None:
        with Session(self.engine) as session:
            hits = AuthorizedRetrievalService(session).retrieve("alpha", [0.0] * 1024)

        self.assertEqual({hit.chunk_id for hit in hits}, {"chunk-alpha"})
        alpha_hit = next(hit for hit in hits if hit.chunk_id == "chunk-alpha")
        self.assertEqual(alpha_hit.citation.citation_id, "document-alpha:chunk-alpha")
        self.assertEqual(alpha_hit.citation.source_hash, "1" * 64)
        self.assertEqual((alpha_hit.citation.page_start, alpha_hit.citation.page_end), (2, 3))

    def test_returns_no_hits_when_no_authorized_chunk_exists(self) -> None:
        with Session(self.engine) as session:
            hits = AuthorizedRetrievalService(session).retrieve("beta", [0.0] * 1024)

        self.assertEqual(hits, [])

    def test_membership_revocation_removes_previously_readable_hits(self) -> None:
        with Session(self.engine) as session:
            service = AuthorizedRetrievalService(session)
            self.assertEqual([hit.document_id for hit in service.retrieve("alpha", [0.1] * 1024)],
                             ["document-alpha"])
            session.delete(session.get(Membership, "membership"))
            session.commit()
            self.assertEqual(service.retrieve("alpha", [0.1] * 1024), [])


if __name__ == "__main__":
    unittest.main()
