import sys
from pathlib import Path
import unittest

from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from ruvie.models import AuditEvent, Base, Membership, Project, User
from document_fixtures import make_document


class DomainSchemaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        event.listen(self.engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
        Base.metadata.create_all(self.engine)

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_domain_schema_enforces_identity_membership_and_document_scope(self) -> None:
        with Session(self.engine) as session:
            user = User(id="user-1", email="member@example.com", display_name="Member")
            project = Project(id="project-1", code="alpha", name="Project Alpha")
            session.add_all((user, project))
            session.commit()

            session.add(Membership(id="membership-1", user_id=user.id, project_id=project.id))
            session.add(make_document("document-1", project.id, "Alpha guide"))
            session.commit()

            session.add(
                AuditEvent(
                    id="audit-1",
                    actor_user_id=user.id,
                    action="document.retrieve",
                    resource_type="document",
                    resource_id="document-1",
                    project_id=project.id,
                    outcome="allow",
                    reason="project membership",
                )
            )
            session.commit()

            session.add(User(id="user-2", email="member@example.com", display_name="Duplicate"))
            with self.assertRaises(IntegrityError):
                session.commit()
            session.rollback()

            session.add(Membership(id="membership-2", user_id=user.id, project_id=project.id))
            with self.assertRaises(IntegrityError):
                session.commit()
            session.rollback()

            session.add(make_document("document-2", "missing", "Orphan"))
            with self.assertRaises(IntegrityError):
                session.commit()

    def test_system_role_rejects_unknown_values(self) -> None:
        with Session(self.engine) as session:
            session.add(User(id="invalid", email="invalid@example.test", display_name="Invalid", system_role="superadmin"))
            with self.assertRaises(IntegrityError):
                session.commit()

    def test_membership_must_reference_an_existing_project(self) -> None:
        with Session(self.engine) as session:
            session.add(User(id="user-1", email="member@example.com", display_name="Member"))
            session.commit()
            session.add(Membership(id="orphan", user_id="user-1", project_id="missing"))
            with self.assertRaises(IntegrityError):
                session.commit()


if __name__ == "__main__":
    unittest.main()
