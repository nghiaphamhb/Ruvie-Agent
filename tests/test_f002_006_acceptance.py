import sys
from pathlib import Path
import unittest

from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from ruvie.services.documents.access import DocumentAccessService
from ruvie.services.documents.retrieval import AuthorizedRetrievalService
from test_f002_005_audit_events import seed_ready_chunks
from ruvie.models import AccessGrant, AuditEvent, Base, Document, Membership, Project, Role, RoleCode, User


class F002AcceptanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        event.listen(self.engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
        Base.metadata.create_all(self.engine)

        with Session(self.engine) as session:
            session.add_all(
                (
                    User(id="user-alpha", email="alpha@example.com", display_name="Alpha user"),
                    Role(id="role-bim", code=RoleCode.BIM_CAD_SPECIALIST),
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
                    role_id="role-bim",
                )
            )
            session.add_all(
                (
                    Document(
                        id="document-alpha",
                        project_id="project-alpha",
                        title="Alpha document",
                        allowed_role_codes=[RoleCode.BIM_CAD_SPECIALIST.value],
                    ),
                    Document(
                        id="document-beta-grant",
                        project_id="project-beta",
                        title="Beta grant document",
                        allowed_role_codes=[RoleCode.BIM_CAD_SPECIALIST.value],
                    ),
                    Document(
                        id="document-beta-private",
                        project_id="project-beta",
                        title="Beta private document",
                        allowed_role_codes=[RoleCode.BIM_CAD_SPECIALIST.value],
                    ),
                )
            )
            session.commit()

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_schema_rejects_duplicate_memberships_and_orphan_documents(self) -> None:
        with Session(self.engine) as session:
            session.add(
                Membership(
                    id="duplicate-membership",
                    user_id="user-alpha",
                    project_id="project-alpha",
                    role_id="role-bim",
                )
            )
            with self.assertRaises(IntegrityError):
                session.commit()
            session.rollback()

            session.add(Document(id="orphan-document", project_id="missing", title="Orphan"))
            with self.assertRaises(IntegrityError):
                session.commit()

    def test_default_deny_keeps_project_beta_out_of_retrieval_results(self) -> None:
        with Session(self.engine) as session:
            documents = list(session.scalars(DocumentAccessService.readable_documents_statement(session, "user-alpha")))
            denied = DocumentAccessService.can_read_document(session, "user-alpha", "document-beta-private")

        self.assertEqual([document.id for document in documents], ["document-alpha"])
        self.assertFalse(denied)

    def test_direct_grant_is_limited_to_the_granted_beta_document(self) -> None:
        with Session(self.engine) as session:
            session.add(
                AccessGrant(
                    id="grant-beta-document",
                    resource_type="document",
                    resource_id="document-beta-grant",
                    principal_type="user",
                    principal_id="user-alpha",
                    permission="read",
                )
            )
            session.commit()

            documents = list(session.scalars(DocumentAccessService.readable_documents_statement(session, "user-alpha")))
            still_denied = DocumentAccessService.can_read_document(session, "user-alpha", "document-beta-private")

        self.assertEqual([document.id for document in documents], ["document-alpha", "document-beta-grant"])
        self.assertFalse(still_denied)

    def test_allow_and_deny_retrievals_append_audit_events(self) -> None:
        with Session(self.engine) as session:
            seed_ready_chunks(session)
            hits = AuthorizedRetrievalService(session).retrieve("user-alpha", [0.1] * 1024)
            self.assertEqual([hit.document_id for hit in hits], ["document-alpha"])
            session.delete(session.get(Membership, "membership-alpha"))
            session.commit()
            self.assertEqual(AuthorizedRetrievalService(session).retrieve("user-alpha", [0.1] * 1024), [])
            events = list(session.scalars(select(AuditEvent)))
        self.assertEqual(sorted(event.outcome for event in events), ["allow", "deny"])
        self.assertEqual(next(event.resource_id for event in events if event.outcome == "allow"),
                         "document-alpha")
        denied = next(event for event in events if event.outcome == "deny")
        self.assertIsNone(denied.project_id)
        self.assertNotIn(denied.resource_id, {"document-alpha", "document-beta-private"})



if __name__ == "__main__":
    unittest.main()
