import sys
from pathlib import Path
import unittest

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from ruvie.models import AuditEvent, Base, Membership, Project, User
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

    def test_retrieves_only_authorized_chunks_with_citations_and_allow_audit(self) -> None:
        with Session(self.engine) as session:
            hits = AuthorizedRetrievalService(session).retrieve("alpha", [0.0] * 1024)
        with Session(self.engine) as session:
            audits = list(session.scalars(select(AuditEvent)))

        self.assertEqual({hit.chunk_id for hit in hits}, {"chunk-alpha"})
        alpha_hit = next(hit for hit in hits if hit.chunk_id == "chunk-alpha")
        self.assertEqual(alpha_hit.citation.citation_id, "document-alpha:chunk-alpha")
        self.assertEqual(alpha_hit.citation.source_hash, "1" * 64)
        self.assertEqual((alpha_hit.citation.page_start, alpha_hit.citation.page_end), (2, 3))
        self.assertEqual([(audit.outcome, audit.reason) for audit in audits], [("allow", "authorized results")])

    def test_records_safe_deny_audit_when_no_authorized_chunk_exists(self) -> None:
        with Session(self.engine) as session:
            hits = AuthorizedRetrievalService(session).retrieve("beta", [0.0] * 1024)
        with Session(self.engine) as session:
            audit = session.scalar(select(AuditEvent))

        self.assertEqual(hits, [])
        self.assertEqual((audit.outcome, audit.reason, audit.project_id), ("deny", "no authorized results", None))
        self.assertNotIn("private", audit.resource_id)


if __name__ == "__main__":
    unittest.main()
