"""Verify BE022-003: POST /admin/documents/company upload contract."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

import test_f005_007_e2e as fixtures
from ruvie import main
from ruvie.models import AuditEvent, Document, DocumentRevision, IngestionJob
from ruvie.services.documents.company_upload import (
    CompanyDocumentUploadService,
    company_document_status,
)
from ruvie.models import IngestionJobState, RevisionIngestionState

URL = "/admin/documents/company"
PDF = b"%PDF-1.4\nCompany handbook\n%%EOF"
TEXT = "Quy trình nội bộ\n".encode("utf-8")


class CompanyUploadStatusMappingTests(unittest.TestCase):
    def test_status_mapping_matches_contract(self):
        R, J = RevisionIngestionState, IngestionJobState
        self.assertEqual(company_document_status(R.READY, J.COMPLETED), "ready")
        self.assertEqual(company_document_status(R.FAILED, J.FAILED), "failed")
        self.assertEqual(company_document_status(R.PENDING, J.RUNNING), "running")
        self.assertEqual(company_document_status(R.PENDING, J.PENDING), "pending")
        self.assertEqual(company_document_status(R.PENDING, None), "pending")


class CompanyUploadApiTests(unittest.TestCase):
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
        self.blob_root = Path(self.fixture.blob_directory.name)
        with self.factory() as db:
            db.execute(text("UPDATE users SET system_role = 'admin' WHERE id = 'alpha'"))
            db.commit()
        self.csrf, _ = self.fixture._login("alpha@example.test")

    def upload(self, *, title="Sổ tay công ty", content=PDF, filename="handbook.pdf",
               request_id=None, csrf=None, origin=fixtures.ORIGIN, include_file=True, client=None):
        data = {"title": title, "request_id": request_id or str(uuid4())}
        files = {"file": (filename, content, "application/octet-stream")} if include_file else None
        headers = {"X-CSRF-Token": self.csrf if csrf is None else csrf}
        if origin:
            headers["Origin"] = origin
        return (client or self.client).post(URL, data=data, files=files, headers=headers)

    def count(self, model):
        with self.factory() as db:
            return db.scalar(select(func.count()).select_from(model))

    def blob_files(self):
        return [path for path in self.blob_root.rglob("*") if path.is_file()]

    def assert_code(self, response, status, code):
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.json(), {"detail": {"code": code}})
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_admin_upload_returns_pending_receipt_without_private_fields(self):
        request_id = str(uuid4())
        response = self.upload(request_id=request_id, title="  Sổ tay công ty  ")
        self.assertEqual(response.status_code, 202, response.text)
        body = response.json()
        self.assertEqual(body["request_id"], request_id)
        document = body["document"]
        self.assertEqual(
            {k: document[k] for k in ("title", "original_filename", "mime_type", "size_bytes",
                                      "status", "uploader", "error_code")},
            {"title": "Sổ tay công ty", "original_filename": "handbook.pdf",
             "mime_type": "application/pdf", "size_bytes": len(PDF), "status": "pending",
             "uploader": {"id": "alpha", "display_name": "Alpha"}, "error_code": None},
        )
        datetime.fromisoformat(document["uploaded_at"])
        for secret in ("blob", "file://", "project", "embedding", "@example.test", "hash"):
            self.assertNotIn(secret, response.text)
        with self.factory() as db:
            stored = db.get(Document, document["document_id"])
            self.assertEqual((stored.scope, stored.project_id), ("company", None))
            revision = db.scalar(select(DocumentRevision).where(DocumentRevision.document_id == stored.id))
            self.assertEqual((revision.upload_request_id, revision.software, revision.project_id),
                             (request_id, None, None))
            self.assertIn("/company/documents/", revision.blob_uri)
            self.assertIsNotNone(db.scalar(select(IngestionJob).where(
                IngestionJob.document_revision_id == revision.id)))
            audit = db.scalar(select(AuditEvent).where(AuditEvent.action == "document.upload"))
            self.assertEqual((audit.resource_id, audit.project_id, audit.outcome),
                             (stored.id, None, "allow"))
        self.assertEqual(len(self.blob_files()), 1)

    def test_plain_utf8_text_is_accepted(self):
        response = self.upload(content=TEXT, filename=r"C:\fakepath\quy-trinh.txt")
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json()["document"]["mime_type"], "text/plain")
        self.assertEqual(response.json()["document"]["original_filename"], "quy-trinh.txt")

    def test_repeated_request_id_returns_first_receipt_without_new_document(self):
        request_id = str(uuid4())
        first = self.upload(request_id=request_id)
        second = self.upload(request_id=request_id, title="Other", content=TEXT, filename="other.txt")
        self.assertEqual(second.status_code, 202, second.text)
        self.assertEqual(second.json(), first.json())
        self.assertEqual(self.count(Document), 1)
        self.assertEqual(len(self.blob_files()), 1)

    def test_concurrent_requests_with_same_request_id_create_one_document(self):
        request_id = str(uuid4())
        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(lambda _: self.upload(request_id=request_id), range(4)))
        self.assertEqual([r.status_code for r in responses], [202] * 4, [r.text for r in responses])
        self.assertEqual(len({r.json()["document"]["document_id"] for r in responses}), 1)
        self.assertEqual(self.count(Document), 1)
        self.assertEqual(len(self.blob_files()), 1)

    def test_same_request_id_from_another_admin_is_a_new_document(self):
        with self.factory() as db:
            db.execute(text("UPDATE users SET system_role = 'admin' WHERE id = 'beta'"))
            db.commit()
        request_id = str(uuid4())
        self.assertEqual(self.upload(request_id=request_id).status_code, 202)
        with TestClient(main.app, base_url=fixtures.ORIGIN) as beta_client:
            login = beta_client.post("/auth/login", headers={"Origin": fixtures.ORIGIN},
                                     json={"email": "beta@example.test", "password": fixtures.TEST_PASSWORD})
            response = self.upload(request_id=request_id, csrf=login.json()["csrf_token"], client=beta_client)
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(self.count(Document), 2)

    def test_validation_codes(self):
        cases = [
            (dict(title="   "), "title_required"),
            (dict(title="x" * 501), "title_too_long"),
            (dict(include_file=False), "file_required"),
            (dict(content=b""), "file_empty"),
            (dict(content=b"\xff\xfe binary"), "file_type_unsupported"),
            (dict(content=b"not a pdf \x00", filename="fake.pdf"), "file_type_unsupported"),
            (dict(request_id="bad id!"), "validation_error"),
            (dict(request_id="x" * 65), "validation_error"),
        ]
        for kwargs, code in cases:
            with self.subTest(code=code, kwargs=list(kwargs)):
                self.assert_code(self.upload(**kwargs), 422, code)
        self.assertEqual(self.upload(title="ộ" * 500).status_code, 202)
        self.assertEqual(self.count(Document), 1)
        self.assertEqual(len(self.blob_files()), 1)

    def test_file_too_large(self):
        with patch("ruvie.services.documents.company_upload.MAX_COMPANY_DOCUMENT_BYTES", 10), \
                patch("ruvie.api.company_documents.MAX_COMPANY_DOCUMENT_BYTES", 10):
            self.assert_code(self.upload(content=b"%PDF-" + b"x" * 20), 422, "file_too_large")
        response = self.client.post(URL, headers={"Origin": fixtures.ORIGIN, "X-CSRF-Token": self.csrf,
                                                  "Content-Length": str(30 * 1024 * 1024),
                                                  "Content-Type": "multipart/form-data; boundary=x"},
                                    content=b"--x--\r\n")
        # A declared body over the limit is refused before the form is read.
        self.assert_code(response, 422, "file_too_large")
        self.assertEqual(self.count(Document), 0)

    def test_security_failures_use_contract_codes(self):
        self.assert_code(self.upload(origin="https://evil.test"), 403, "origin_not_allowed")
        self.assert_code(self.upload(csrf="wrong"), 403, "csrf_invalid")
        with TestClient(main.app, base_url=fixtures.ORIGIN) as anonymous:
            self.assert_code(self.upload(client=anonymous), 401, "authentication_required")
        with self.factory() as db:
            db.execute(text("UPDATE users SET system_role = 'user' WHERE id = 'alpha'"))
            db.commit()
        self.assert_code(self.upload(), 403, "admin_required")
        with self.factory() as db:
            db.execute(text("UPDATE users SET system_role = 'admin', is_active = false WHERE id = 'alpha'"))
            db.commit()
        self.assertEqual(self.upload().status_code, 401)
        self.assertEqual(self.count(Document), 0)
        self.assertEqual(self.blob_files(), [])

    def test_regular_user_gets_admin_required(self):
        with TestClient(main.app, base_url=fixtures.ORIGIN) as beta_client:
            login = beta_client.post("/auth/login", headers={"Origin": fixtures.ORIGIN},
                                     json={"email": "beta@example.test", "password": fixtures.TEST_PASSWORD})
            response = self.upload(csrf=login.json()["csrf_token"], client=beta_client)
        self.assert_code(response, 403, "admin_required")

    def test_database_failure_rolls_back_and_removes_blob(self):
        with patch.object(CompanyDocumentUploadService, "_persist", side_effect=RuntimeError("private-db-error")):
            response = self.upload()
        self.assert_code(response, 500, "upload_failed")
        self.assertNotIn("private-db-error", response.text)
        self.assertEqual(self.count(Document), 0)
        self.assertEqual(self.blob_files(), [])


if __name__ == "__main__":
    unittest.main()
