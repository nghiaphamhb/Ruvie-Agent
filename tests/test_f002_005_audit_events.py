import sys
from pathlib import Path
import unittest

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from ruvie.services.documents.retrieval import AuthorizedRetrievalService
from ruvie.models import AuditEvent, Base, Membership, Project, User
from document_fixtures import make_document, seed_ready_chunks  # noqa: F401 - re-exported for other tests


class DocumentRetrievalAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        event.listen(self.engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
        Base.metadata.create_all(self.engine)

        with Session(self.engine) as session:
            session.add_all(
                (
                    User(id="user-alpha", email="alpha@example.com", display_name="Alpha user"),
                    Project(id="project-alpha", code="alpha", name="Project Alpha"),
                    Project(id="project-beta", code="beta", name="Project Beta"),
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
            session.add_all(
                (
                    make_document("document-alpha", "project-alpha", "Alpha document"),
                    make_document("document-beta", "project-beta", "Beta document"),
                )
            )
            session.commit()

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_retrieval_appends_allow_and_deny_audit_events_without_leaking_denied_document(self) -> None:
        with Session(self.engine) as session:
            seed_ready_chunks(session)
            allowed = AuthorizedRetrievalService(session).retrieve("user-alpha", [0.1] * 1024)
            self.assertEqual([hit.document_id for hit in allowed], ["document-alpha"])
            session.delete(session.get(Membership, "membership-alpha"))
            session.commit()
            self.assertEqual(AuthorizedRetrievalService(session).retrieve("user-alpha", [0.1] * 1024), [])
            events = list(session.scalars(select(AuditEvent)))
            self.assertEqual(sorted(event.outcome for event in events), ["allow", "deny"])
            allowed_audit = next(event for event in events if event.outcome == "allow")
            denied_audit = next(event for event in events if event.outcome == "deny")
            self.assertEqual((allowed_audit.resource_id, allowed_audit.project_id),
                             ("document-alpha", "project-alpha"))
            self.assertIsNone(denied_audit.project_id)
            self.assertNotIn(denied_audit.resource_id, {"document-alpha", "document-beta"})



if __name__ == "__main__":
    unittest.main()
