"""Verify F025-002 project upload HTTP contracts using disposable PostgreSQL."""

from datetime import datetime, timezone
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import func, select

import test_f005_007_e2e as fixtures
from ruvie.models import AuditEvent, Document, IngestionJob, Membership, Project, User
from ruvie.services.documents.upload import DocumentUploadService

PROJECT_ID = "route-upload-project"
URL = f"/admin/documents/projects/{PROJECT_ID}"
COMPANY_URL = "/admin/documents/company"
PDF = b"%PDF-1.4\nProject handbook\n%%EOF"


class ProjectUploadRouteTests(unittest.TestCase):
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
            db.get(User, "alpha").system_role = "admin"
            db.add(Project(id=PROJECT_ID, code="route-upload", name="Route upload project"))
            db.flush()
            db.add(Membership(id=str(uuid4()), user_id="beta", project_id=PROJECT_ID))
            db.commit()
        self.csrf, _ = self.fixture._login("alpha@example.test")

    def upload(self, *, title="Project handbook", content=PDF, filename="handbook.pdf",
               request_id=None, csrf=None, origin=fixtures.ORIGIN, include_file=True, url=URL):
        """Send the upload form and verify privacy on every upload response."""
        data = {"request_id": request_id or str(uuid4())}
        if title is not None:
            data["title"] = title
        files = {"file": (filename, content, "application/octet-stream")} if include_file else None
        headers = {}
        token = self.csrf if csrf is None else csrf
        if token:
            headers["X-CSRF-Token"] = token
        if origin:
            headers["Origin"] = origin
        response = self.client.post(url, data=data, files=files, headers=headers)
        self.assert_private_response(response)
        return response

    def count(self, model):
        """Count rows in this test's disposable database."""
        with self.factory() as db:
            return db.scalar(select(func.count()).select_from(model))

    def blob_files(self):
        """Return private files under this test's temporary blob root."""
        return [path for path in self.blob_root.rglob("*") if path.is_file()]

    def assert_private_response(self, response):
        """Require no caching or private storage details in an upload response."""
        self.assertIn("no-store", response.headers.get("cache-control", ""))
        for secret in ("blob_uri", "file://", str(self.blob_root), self.blob_root.as_posix(),
                       "projects/", "company/documents/", self.blob_root.name):
            self.assertNotIn(secret, response.text)

    def assert_code(self, response, status, code):
        """Require the exact HTTP error contract."""
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.json(), {"detail": {"code": code}})
        self.assert_private_response(response)

    def assert_no_upload_data(self):
        """Require rejected requests to leave no upload rows or blobs."""
        for model in (Document, IngestionJob):
            self.assertEqual(self.count(model), 0, model.__name__)
        with self.factory() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(AuditEvent).where(
                AuditEvent.action == "document.upload")), 0)
        self.assertEqual(self.blob_files(), [])

    def upload_before_body_read(self, **kwargs):
        """Make premature multipart parsing produce a different HTTP result."""
        with patch("starlette.requests.Request.form", side_effect=RuntimeError("body read before authorization")):
            return self.upload(**kwargs)

    def test_admin_upload_returns_project_receipt_and_private_blob(self):
        request_id = str(uuid4())
        response = self.upload(request_id=request_id, title="  Project handbook  ")
        self.assertEqual(response.status_code, 202, response.text)
        body = response.json()
        self.assertEqual(set(body), {"request_id", "document"})
        self.assertEqual(body["request_id"], request_id)
        document = body["document"]
        self.assertEqual(document, {
            "document_id": document["document_id"], "title": "Project handbook",
            "original_filename": "handbook.pdf", "mime_type": "application/pdf",
            "size_bytes": len(PDF), "status": "pending", "uploaded_at": document["uploaded_at"],
            "uploader": {"id": "alpha", "display_name": "Alpha"}, "error_code": None,
        })
        datetime.fromisoformat(document["uploaded_at"])
        with self.factory() as db:
            stored = db.scalars(select(Document)).one()
            self.assertEqual(stored.id, document["document_id"])
            self.assertEqual((stored.scope, stored.project_id), ("project", PROJECT_ID))
            self.assertEqual((stored.uploaded_by_user_id, stored.upload_request_id), ("alpha", request_id))
            self.assertEqual(self.client.app.state.blob_store.get(stored.blob_uri), PDF)
            self.assertNotIn(stored.blob_uri, response.text)
            job = db.scalars(select(IngestionJob)).one()
            self.assertEqual((job.document_id, job.state.value), (stored.id, "pending"))
            audit = db.scalars(select(AuditEvent).where(AuditEvent.action == "document.upload")).one()
            self.assertEqual((audit.resource_id, audit.project_id, audit.outcome), (stored.id, PROJECT_ID, "allow"))
        self.assertEqual(
            {path.relative_to(self.blob_root).as_posix() for path in self.blob_files()},
            {f"projects/{PROJECT_ID}/documents/{document['document_id']}.pdf"},
        )

    def test_repeated_request_id_returns_same_receipt_without_duplicate_upload(self):
        request_id = str(uuid4())
        first = self.upload(request_id=request_id)
        second = self.upload(request_id=request_id, title="Changed", content=b"Different", filename="other.txt")
        self.assertEqual(first.status_code, 202, first.text)
        self.assertEqual(second.status_code, 202, second.text)
        self.assertEqual(second.json(), first.json())
        self.assertEqual(self.count(Document), 1)
        self.assertEqual(self.count(IngestionJob), 1)
        self.assertEqual(len(self.blob_files()), 1)

    def test_unknown_project_returns_not_found_without_upload_data(self):
        self.assert_code(self.upload(url="/admin/documents/projects/unknown-project"), 404, "project_not_found")
        self.assert_no_upload_data()

    def test_purged_project_returns_not_found_without_upload_data(self):
        with self.factory() as db:
            project = db.get(Project, PROJECT_ID)
            project.archived_at = project.deleted_at = datetime.now(timezone.utc)
            db.commit()
        self.assert_code(self.upload(), 404, "project_not_found")
        self.assert_no_upload_data()

    def test_archived_project_returns_conflict_without_upload_data(self):
        with self.factory() as db:
            db.get(Project, PROJECT_ID).archived_at = datetime.now(timezone.utc)
            db.commit()
        self.assert_code(self.upload(), 409, "project_archived")
        self.assert_no_upload_data()

    def test_non_admin_member_is_rejected_before_body_read(self):
        self.csrf, _ = self.fixture._login("beta@example.test")
        self.assert_code(self.upload_before_body_read(), 403, "admin_required")
        self.assert_no_upload_data()

    def test_no_session_is_rejected_before_body_read(self):
        self.client.cookies.clear()
        self.assert_code(self.upload_before_body_read(), 401, "authentication_required")
        self.assert_no_upload_data()

    def test_inactive_admin_is_rejected_before_body_read(self):
        with self.factory() as db:
            db.get(User, "alpha").is_active = False
            db.commit()
        self.assert_code(self.upload_before_body_read(), 401, "authentication_required")
        self.assert_no_upload_data()

    def test_wrong_and_missing_csrf_are_rejected_before_body_read(self):
        for csrf in ("wrong", ""):
            with self.subTest(csrf=csrf):
                self.assert_code(self.upload_before_body_read(csrf=csrf), 403, "csrf_invalid")
                self.assert_no_upload_data()

    def test_wrong_and_missing_origin_are_rejected_before_body_read(self):
        for origin in ("https://evil.test", None):
            with self.subTest(origin=origin):
                self.assert_code(self.upload_before_body_read(origin=origin), 403, "origin_not_allowed")
                self.assert_no_upload_data()

    def test_missing_title_returns_title_required(self):
        self.assert_code(self.upload(title=None), 422, "title_required")
        self.assert_no_upload_data()

    def test_long_title_returns_title_too_long(self):
        self.assert_code(self.upload(title="x" * 501), 422, "title_too_long")
        self.assert_no_upload_data()

    def test_missing_file_returns_file_required(self):
        self.assert_code(self.upload(include_file=False), 422, "file_required")
        self.assert_no_upload_data()

    def test_empty_file_returns_file_empty(self):
        self.assert_code(self.upload(content=b""), 422, "file_empty")
        self.assert_no_upload_data()

    def test_unsupported_file_returns_file_type_unsupported(self):
        for content in (b"\xff\xfe binary", b"not a pdf \x00"):
            with self.subTest(content=content):
                self.assert_code(self.upload(content=content), 422, "file_type_unsupported")
                self.assert_no_upload_data()

    def test_oversized_file_returns_file_too_large(self):
        with patch("ruvie.services.documents.upload.MAX_DOCUMENT_BYTES", 10), \
                patch("ruvie.api.admin.documents.MAX_DOCUMENT_BYTES", 10):
            self.assert_code(self.upload(content=b"%PDF-" + b"x" * 20), 422, "file_too_large")
        self.assert_no_upload_data()

    def test_invalid_request_id_returns_validation_error(self):
        self.assert_code(self.upload(request_id="bad id!"), 422, "validation_error")
        self.assert_no_upload_data()

    def test_unexpected_service_failure_returns_redacted_upload_failed(self):
        secret = f"private-service-error {self.blob_root} file://internal-provider"
        with patch.object(DocumentUploadService, "upload", side_effect=RuntimeError(secret)):
            response = self.upload()
        self.assert_code(response, 500, "upload_failed")
        self.assertNotIn("private-service-error", response.text)
        self.assertNotIn("internal-provider", response.text)
        self.assert_no_upload_data()

    def test_company_upload_still_returns_accepted_and_stores_company_scope(self):
        response = self.upload(url=COMPANY_URL)
        self.assertEqual(response.status_code, 202, response.text)
        with self.factory() as db:
            document = db.scalars(select(Document)).one()
            self.assertEqual(document.id, response.json()["document"]["document_id"])
            self.assertEqual((document.scope, document.project_id), ("company", None))
        self.assertEqual(
            {path.relative_to(self.blob_root).as_posix() for path in self.blob_files()},
            {f"company/documents/{document.id}.pdf"},
        )


if __name__ == "__main__":
    unittest.main()
