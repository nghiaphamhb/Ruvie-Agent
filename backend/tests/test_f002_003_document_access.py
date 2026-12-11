from datetime import datetime, timezone
import sys
from pathlib import Path
import unittest

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from ruvie.services.documents.access import DocumentAccessService
from ruvie.models import Base, Document, Membership, Project, User
from document_fixtures import make_document


class DocumentAccessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        event.listen(self.engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
        Base.metadata.create_all(self.engine)
        self.now = datetime(2026, 9, 22, 12, tzinfo=timezone.utc)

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
                    make_document("alpha-readable", "project-alpha", "Alpha guide"),
                    make_document("alpha-second", "project-alpha", "Second Alpha guide"),
                    make_document("beta-first", "project-beta", "First Beta guide"),
                    make_document("beta-second", "project-beta", "Second Beta guide"),
                )
            )
            session.commit()

    def tearDown(self) -> None:
        self.engine.dispose()

    def readable_document_ids(self, session: Session) -> list[str]:
        statement = DocumentAccessService.readable_documents_statement(session, "user-alpha", at=self.now)
        return [document.id for document in session.scalars(statement.order_by(Document.id))]

    def test_membership_reads_every_document_of_its_project(self) -> None:
        with Session(self.engine) as session:
            self.assertEqual(self.readable_document_ids(session), ["alpha-readable", "alpha-second"])
            self.assertFalse(DocumentAccessService.can_read_document(session, "user-alpha", "beta-second", at=self.now))

    def test_membership_revocation_immediately_removes_project_access(self) -> None:
        with Session(self.engine) as session:
            self.assertEqual(self.readable_document_ids(session), ["alpha-readable", "alpha-second"])
            session.delete(session.get(Membership, "membership-alpha"))
            session.commit()
            self.assertEqual(self.readable_document_ids(session), [])


if __name__ == "__main__":
    unittest.main()
