import sys
from pathlib import Path
import unittest

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from ruvie.services.documents.retrieval import AuthorizedRetrievalService
from ruvie.models import (AuditEvent, Base, Document, DocumentRevision, DocumentChunk,
                          Membership, Project, RevisionIngestionState, Role, RoleCode, User)


def seed_ready_chunks(session: Session) -> None:
    """Create searchable revisions and chunks for the test documents."""
    documents = list(session.scalars(select(Document)))
    for document in documents:
        session.add(DocumentRevision(
            id=f"revision-{document.id}", document_id=document.id, project_id=document.project_id,
            revision_number=1, content_hash="a" * 64, blob_uri="file:///private",
            mime_type="text/plain", size_bytes=5, software="CAD", software_version="1",
            ingestion_state=RevisionIngestionState.READY, embedding_model_id="baai/bge-m3",
            embedding_dimension=1024, embedding_distance_metric="cosine",
        ))
    session.commit()
    for document in documents:
        session.add(DocumentChunk(
            id=f"chunk-{document.id}", document_revision_id=f"revision-{document.id}",
            document_id=document.id, project_id=document.project_id, ordinal=0,
            text="guide", content_hash="a" * 64, start_offset=0, end_offset=5,
            software="CAD", software_version="1", embedding=[0.1] * 1024,
        ))
    session.commit()


class DocumentRetrievalAuditTests(unittest.TestCase):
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
                        id="document-beta",
                        project_id="project-beta",
                        title="Beta document",
                        allowed_role_codes=[RoleCode.BIM_CAD_SPECIALIST.value],
                    ),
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
            session.get(Document, "document-alpha").allowed_role_codes = []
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
