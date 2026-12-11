"""Verify BE022-002: company library documents are readable by active users only."""
import unittest

from sqlalchemy import select, text

import test_f005_007_e2e as fixtures
from test_be022_001_company_document_scope import insert_chunk, insert_document, insert_job
from ruvie.models import AuditEvent
from ruvie.services.documents.access import DocumentAccessService
from ruvie.services.documents.retrieval import AuthorizedRetrievalService

QUERY = [0.1] * 1024


class CompanyReadAccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.F005007EndToEndTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        fixtures.F005007EndToEndTests.tearDownClass()

    def setUp(self):
        self.fixture = fixtures.F005007EndToEndTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.factory = self.fixture.client.app.state.session_factory
        with self.factory() as db:
            insert_document(db, "company-doc", "company", None)
            insert_job(db, "company-doc")
            insert_chunk(db, "company-chunk", "company-doc")
            insert_document(db, "alpha-doc", "project", "project-alpha")
            insert_job(db, "alpha-doc")
            insert_chunk(db, "alpha-chunk", "alpha-doc")
            db.commit()

    def deactivate(self, user_id):
        with self.factory() as db:
            db.execute(text("UPDATE users SET is_active = false WHERE id = :id"), {"id": user_id})
            db.commit()

    def readable_ids(self, user_id):
        with self.factory() as db:
            statement = DocumentAccessService.readable_documents_statement(db, user_id)
            return {document.id for document in db.scalars(statement)}

    def test_active_users_read_company_documents(self):
        self.assertEqual(self.readable_ids("alpha"), {"company-doc", "alpha-doc"})
        self.assertEqual(self.readable_ids("beta"), {"company-doc"})
        with self.factory() as db:
            self.assertTrue(DocumentAccessService.can_read_document(db, "beta", "company-doc"))

    def test_deactivated_and_unknown_users_cannot_read_company_documents(self):
        self.deactivate("beta")
        self.assertEqual(self.readable_ids("beta"), set())
        self.assertEqual(self.readable_ids("missing-user"), set())
        with self.factory() as db:
            self.assertFalse(DocumentAccessService.can_read_document(db, "beta", "company-doc"))

    def test_project_documents_require_membership_for_regular_users(self):
        with self.factory() as db:
            db.execute(text("UPDATE users SET system_role = 'user' WHERE id = 'alpha'"))
            db.commit()
            self.assertFalse(DocumentAccessService.can_read_document(db, "beta", "alpha-doc"))
            self.assertTrue(DocumentAccessService.can_read_document(db, "alpha", "alpha-doc"))
            db.execute(text("DELETE FROM memberships WHERE user_id = 'alpha'"))
            db.commit()
            self.assertFalse(DocumentAccessService.can_read_document(db, "alpha", "alpha-doc"))

    def test_retrieval_returns_company_chunks_and_audits_without_project(self):
        with self.factory() as db:
            hits = AuthorizedRetrievalService(db).retrieve("beta", QUERY)
            self.assertEqual([hit.chunk_id for hit in hits], ["company-chunk"])
            audit = db.scalar(select(AuditEvent).where(AuditEvent.actor_user_id == "beta"))
            self.assertEqual((audit.outcome, audit.resource_id, audit.project_id),
                             ("allow", "company-doc", None))
            self.assertNotIn("blob://", repr(hits))

    def test_retrieval_denies_deactivated_user(self):
        self.deactivate("beta")
        with self.factory() as db:
            self.assertEqual(AuthorizedRetrievalService(db).retrieve("beta", QUERY), [])
            audit = db.scalar(select(AuditEvent).where(AuditEvent.actor_user_id == "beta"))
            self.assertEqual(audit.outcome, "deny")

    def test_retrieve_document_audits_company_document_without_project(self):
        with self.factory() as db:
            hits = AuthorizedRetrievalService(db).retrieve("beta", QUERY)
            db.commit()
            self.assertEqual([hit.document_id for hit in hits], ["company-doc"])
            audit = db.scalar(select(AuditEvent).where(AuditEvent.actor_user_id == "beta"))
            self.assertEqual((audit.outcome, audit.project_id), ("allow", None))
        self.deactivate("beta")
        with self.factory() as db:
            self.assertEqual(AuthorizedRetrievalService(db).retrieve("beta", QUERY), [])
            denied = db.scalar(select(AuditEvent).where(
                AuditEvent.actor_user_id == "beta", AuditEvent.outcome == "deny"))
            self.assertIsNone(denied.project_id)
            self.assertNotEqual(denied.resource_id, "company-doc")


if __name__ == "__main__":
    unittest.main()
