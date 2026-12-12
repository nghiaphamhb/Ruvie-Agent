"""Verify BE023-007: GET /documents/{document_id}/content behind read access."""
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select, text

import test_f005_007_e2e as fixtures
from test_be023_c_single_document import make_pdf
from ruvie import main
from ruvie.models import IngestionJob, IngestionJobState, User
from ruvie.services.documents.upload import DocumentUploadRequest, DocumentUploadService, UploadTarget

NOT_FOUND = {"detail": {"code": "document_not_found"}}
SECURITY_HEADERS = {
    "cache-control": "private, no-store",
    "x-content-type-options": "nosniff",
    "content-security-policy": "sandbox",
}
PDF = make_pdf(["Alpha page"])
TEXT = "Hướng dẫn cài đặt".encode()


class DocumentContentTests(unittest.TestCase):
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
        self.pdf = self.upload(UploadTarget.project("project-alpha"), "manual.pdf", PDF)
        self.text = self.upload(UploadTarget.company(), "Hướng dẫn #1.txt", TEXT)

    def upload(self, target, filename, content):
        """Upload as a temporary admin, then restore alpha's role; return the document ID."""
        with self.factory() as db:
            alpha = db.get(User, "alpha")
            alpha.system_role = "admin"
            db.commit()
            view = DocumentUploadService(db, self.client.app.state.blob_store,
                                         self.fixture.settings.embedding_profile).upload(
                DocumentUploadRequest("alpha", target, str(uuid4()), "Guide", filename, content))
            db.get(User, "alpha").system_role = "user"
            db.commit()
            return view.document_id

    def get(self, document_id, client=None, **params):
        return (client or self.client).get(f"/documents/{document_id}/content", params=params)


    def assert_not_found(self, response):
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(response.json(), NOT_FOUND)
        for name, value in SECURITY_HEADERS.items():
            self.assertEqual(response.headers[name], value)

    def test_pdf_inline_and_download_headers_and_bytes(self):
        self.fixture._login("alpha@example.test")
        inline = self.get(self.pdf)
        self.assertEqual(inline.status_code, 200, inline.text)
        self.assertEqual(inline.content, PDF)
        self.assertEqual(inline.headers["content-type"], "application/pdf")
        self.assertEqual(inline.headers["content-disposition"], "inline; filename*=UTF-8''manual.pdf")
        for name, value in SECURITY_HEADERS.items():
            self.assertEqual(inline.headers[name], value)
        attachment = self.get(self.pdf, download="1")
        self.assertEqual(attachment.status_code, 200, attachment.text)
        self.assertEqual(attachment.content, PDF)
        self.assertEqual(attachment.headers["content-disposition"], "attachment; filename*=UTF-8''manual.pdf")

    def test_text_uses_utf8_and_encodes_unicode_filename(self):
        self.fixture._login("beta@example.test")
        response = self.get(self.text, download="true")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.content, TEXT)
        self.assertEqual(response.headers["content-type"], "text/plain; charset=utf-8")
        self.assertEqual(response.headers["content-disposition"],
                         "attachment; filename*=UTF-8''H%C6%B0%E1%BB%9Bng%20d%E1%BA%ABn%20%231.txt")

    def test_missing_unreadable_and_odd_ids_give_identical_404(self):
        self.fixture._login("beta@example.test")
        for document_id in ("missing", self.pdf, "x" * 37):
            with self.subTest(document_id=document_id):
                self.assert_not_found(self.get(document_id))

    def test_admin_reads_project_document_without_membership(self):
        with self.factory() as db:
            db.get(User, "beta").system_role = "admin"
            db.commit()
        self.fixture._login("beta@example.test")
        self.assertEqual(self.get(self.pdf).content, PDF)

    def test_pending_and_failed_documents_can_still_be_opened(self):
        self.fixture._login("alpha@example.test")
        for state in (IngestionJobState.PENDING, IngestionJobState.FAILED):
            with self.subTest(state=state), self.factory() as db:
                job = db.scalar(select(IngestionJob).where(IngestionJob.document_id == self.pdf))
                job.state = state
                db.commit()
                self.assertEqual(self.get(self.pdf).status_code, 200)

    def test_signed_out_and_deactivated_users_are_rejected(self):
        with TestClient(main.app, base_url=fixtures.ORIGIN) as anonymous:
            response = self.get(self.text, client=anonymous)
        self.assertEqual(response.status_code, 401)
        self.assertNotIn(TEXT, response.content)
        self.fixture._login("alpha@example.test")
        with self.factory() as db:
            db.execute(text("UPDATE users SET is_active = false WHERE id = 'alpha'"))
            db.commit()
        response = self.get(self.pdf)
        self.assertIn(response.status_code, (401, 404), response.text)
        self.assertNotIn(PDF, response.content)

    def test_storage_failure_is_503_without_location(self):
        self.fixture._login("alpha@example.test")
        with self.factory() as db:
            blob_uri = db.execute(text("SELECT blob_uri FROM documents WHERE id = :id"), {"id": self.pdf}).scalar()
        store = self.client.app.state.blob_store
        with patch.object(type(store), "get", side_effect=OSError(f"cannot open {blob_uri}")):
            response = self.get(self.pdf)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.json(), {"detail": {"code": "service_unavailable"}})
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        self.assertNotIn("file:", response.text)

    def test_responses_never_expose_the_storage_uri(self):
        self.fixture._login("alpha@example.test")
        with self.factory() as db:
            blob_uri = db.execute(text("SELECT blob_uri FROM documents WHERE id = :id"), {"id": self.pdf}).scalar()
        response = self.get(self.pdf, download="1")
        self.assertNotIn(blob_uri, str(response.headers))
        self.assertNotIn(blob_uri.encode(), response.content)

    def test_invalid_download_value_is_rejected(self):
        self.fixture._login("alpha@example.test")
        self.assertEqual(self.get(self.pdf, download="maybe").status_code, 422)


if __name__ == "__main__":
    unittest.main()
