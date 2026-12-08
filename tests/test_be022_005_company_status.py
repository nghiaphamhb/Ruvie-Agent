"""Verify BE022-005: GET /documents/{document_id}/status contract."""
import unittest

from fastapi.testclient import TestClient
from sqlalchemy import text

import test_f005_007_e2e as fixtures
from test_be022_001_company_document_scope import insert_document, insert_revision
from test_be022_004_company_list import add_company_document
from ruvie import main
from ruvie.models import RoleCode

NOT_FOUND = {"detail": {"code": "document_not_found"}}


class CompanyStatusApiTests(unittest.TestCase):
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
        self.client = self.fixture.client
        self.factory = self.client.app.state.session_factory
        with self.factory() as db:
            add_company_document(db, "p", "P", 1)
            add_company_document(db, "r", "R", 2, job_state="running")
            add_company_document(db, "ok", "OK", 3, state="ready", job_state="completed")
            add_company_document(db, "f", "F", 4, state="failed", job_state="failed",
                                 error_code="pdf_unreadable")
            add_company_document(db, "x", "X", 5, state="failed", job_state="failed",
                                 error_code="Traceback at /srv/private")
            # A project document the user can read through membership must still be 404 here.
            insert_document(db, "project-doc", "project", "project-beta")
            insert_revision(db, "project-rev", "project-doc", "project-beta", "Revit")
            db.execute(text("UPDATE documents SET allowed_role_codes = CAST(:roles AS json) "
                            "WHERE id = 'project-doc'"), {"roles": f'["{RoleCode.BIM_CAD_SPECIALIST.value}"]'})
            db.commit()
        self.fixture._login("beta@example.test")

    def status(self, document_id, client=None):
        return (client or self.client).get(f"/documents/{document_id}/status")

    def test_each_status_matches_mapping(self):
        expected = {"p": ("pending", None), "r": ("running", None), "ok": ("ready", None),
                    "f": ("failed", "pdf_unreadable"), "x": ("failed", None)}
        for document_id, (status, error_code) in expected.items():
            with self.subTest(document_id=document_id):
                response = self.status(document_id)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json(),
                                 {"document_id": document_id, "status": status, "error_code": error_code})
                self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("Traceback", self.status("x").text)

    def test_status_matches_list_entry(self):
        listed = {item["document_id"]: item["status"] for item in self.client.get("/documents/company").json()["items"]}
        for document_id, status in listed.items():
            self.assertEqual(self.status(document_id).json()["status"], status)

    def test_missing_project_and_odd_ids_give_identical_404(self):
        with self.factory() as db:
            from ruvie.services.documents.access import DocumentAccessService
            self.assertTrue(DocumentAccessService.can_read_document(db, "beta", "project-doc"))
        for document_id in ("missing", "project-doc", "x" * 37):
            with self.subTest(document_id=document_id):
                response = self.status(document_id)
                self.assertEqual(response.status_code, 404, response.text)
                self.assertEqual(response.json(), NOT_FOUND)
                self.assertEqual(response.headers["cache-control"], "no-store")

    def test_signed_out_and_deactivated_users(self):
        with TestClient(main.app, base_url=fixtures.ORIGIN) as anonymous:
            response = self.status("ok", client=anonymous)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), {"detail": {"code": "authentication_required"}})
        with self.factory() as db:
            db.execute(text("UPDATE users SET is_active = false WHERE id = 'beta'"))
            db.commit()
        response = self.status("ok")
        self.assertIn(response.status_code, (401, 404), response.text)
        self.assertNotIn("ready", response.text)

    def test_status_follows_processing_progress(self):
        self.assertEqual(self.status("p").json()["status"], "pending")
        with self.factory() as db:
            db.execute(text("UPDATE ingestion_jobs SET state = 'running' WHERE id = 'job-p'"))
            db.commit()
        self.assertEqual(self.status("p").json()["status"], "running")
        with self.factory() as db:
            db.execute(text("UPDATE ingestion_jobs SET state = 'completed' WHERE id = 'job-p'"))
            db.execute(text("UPDATE document_revisions SET ingestion_state = 'ready' WHERE id = 'rev-p'"))
            db.commit()
        self.assertEqual(self.status("p").json()["status"], "ready")


if __name__ == "__main__":
    unittest.main()
