"""Verify BE023 B unified upload using disposable PostgreSQL and private local blobs."""

from pathlib import Path
import unittest
from uuid import uuid4

from sqlalchemy import func, select

import test_f005_007_e2e as fixtures
from ruvie.models import AuditEvent, Document, IngestionJob, User
from ruvie.services.accounts import AdminRequired, AuthenticationRequired
from ruvie.services.documents.access import DocumentAccessService
from ruvie.services.documents.upload import (
    DocumentUploadRequest,
    DocumentUploadService,
    ProjectNotFoundError,
    UploadTarget,
)


class UnifiedUploadPostgresTests(unittest.TestCase):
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
        self.blobs = self.fixture.client.app.state.blob_store
        self.blob_root = Path(self.fixture.blob_directory.name)
        with self.factory() as db:
            db.add(User(id="upload-admin", email="upload-admin@example.test",
                        display_name="Upload Admin", system_role="admin"))
            db.commit()

    def request(self, target, *, actor="upload-admin", request_id=None,
                title="Project guide", filename="guide.txt", content=b"Project guide"):
        """Build independent upload requests with valid default input."""
        return DocumentUploadRequest(actor, target, request_id or str(uuid4()), title, filename, content)

    def upload(self, request):
        """Call the real service with a fresh database session."""
        with self.factory() as db:
            return DocumentUploadService(db, self.blobs, self.fixture.settings.embedding_profile).upload(request)

    def blob_paths(self):
        """Return stored private keys relative to this test's temporary blob root."""
        return {p.relative_to(self.blob_root).as_posix() for p in self.blob_root.rglob("*") if p.is_file()}

    def assert_no_upload_data(self):
        """Require every upload-owned table and private blob store to remain empty."""
        with self.factory() as db:
            for model in (Document, IngestionJob):
                self.assertEqual(db.scalar(select(func.count()).select_from(model)), 0, model.__name__)
            self.assertEqual(db.scalar(select(func.count()).select_from(AuditEvent).where(
                AuditEvent.action == "document.upload")), 0)
        self.assertEqual(self.blob_paths(), set())

    def test_project_upload_stores_project_scope_revision_blob_job_and_audit(self):
        request = self.request(UploadTarget.project("project-alpha"))
        view = self.upload(request)
        self.assertEqual(view.status, "pending")
        with self.factory() as db:
            document = db.get(Document, view.document_id)
            self.assertEqual((document.scope, document.project_id), ("project", "project-alpha"))
            self.assertEqual((document.uploaded_by_user_id, document.upload_request_id),
                             ("upload-admin", request.request_id))
            job = db.scalars(select(IngestionJob).where(IngestionJob.document_id == document.id)).one()
            self.assertEqual(job.state.value, "pending")
            audit = db.scalars(select(AuditEvent).where(AuditEvent.action == "document.upload")).one()
            self.assertEqual((audit.actor_user_id, audit.resource_type, audit.resource_id, audit.project_id,
                              audit.outcome, audit.reason),
                             ("upload-admin", "document", view.document_id, "project-alpha",
                              "allow", "document_created"))
            self.assertEqual(self.blobs.get(document.blob_uri), b"Project guide")
            self.assertEqual(self.blob_paths(), {f"projects/project-alpha/documents/{document.id}.txt"})

    def test_company_upload_keeps_null_project_and_company_pdf_key(self):
        content = b"%PDF-1.4 company handbook"
        view = self.upload(self.request(UploadTarget.company(), filename="handbook.pdf", content=content))
        self.assertEqual((view.mime_type, view.status, view.size_bytes), ("application/pdf", "pending", len(content)))
        with self.factory() as db:
            document = db.get(Document, view.document_id)
            self.assertEqual((document.scope, document.project_id), ("company", None))
            audit = db.scalars(select(AuditEvent).where(AuditEvent.action == "document.upload")).one()
            self.assertEqual((audit.project_id, audit.reason), (None, "document_created"))
            self.assertEqual(self.blob_paths(), {f"company/documents/{document.id}.pdf"})
            self.assertEqual(self.blobs.get(document.blob_uri), content)

    def test_unknown_project_leaves_no_blob_or_upload_rows(self):
        with self.assertRaises(ProjectNotFoundError):
            self.upload(self.request(UploadTarget.project("missing-project")))
        self.assert_no_upload_data()

    def test_non_admin_members_and_non_members_are_rejected_for_both_targets(self):
        for actor in ("alpha", "beta"):
            for target in (UploadTarget.company(), UploadTarget.project("project-alpha")):
                with self.subTest(actor=actor, target=target.scope):
                    with self.assertRaises(AdminRequired):
                        self.upload(self.request(target, actor=actor))
                    self.assert_no_upload_data()

    def test_inactive_admin_is_rejected_for_both_targets(self):
        with self.factory() as db:
            db.get(User, "upload-admin").is_active = False
            db.commit()
        for target in (UploadTarget.company(), UploadTarget.project("project-alpha")):
            with self.subTest(target=target.scope):
                with self.assertRaises(AuthenticationRequired):
                    self.upload(self.request(target))
                self.assert_no_upload_data()

    def test_repeated_request_id_returns_first_receipt_even_when_target_changes(self):
        for first_target, second_target in (
            (UploadTarget.project("project-alpha"), UploadTarget.company()),
            (UploadTarget.company(), UploadTarget.project("project-beta")),
        ):
            with self.subTest(first_target=first_target.scope):
                request_id = str(uuid4())
                first = self.upload(self.request(first_target, request_id=request_id))
                second = self.upload(self.request(second_target, request_id=request_id,
                                                  title="Changed", content=b"Different bytes"))
                self.assertEqual(second, first)
                with self.factory() as db:
                    document = db.get(Document, first.document_id)
                    self.assertEqual((document.scope, document.project_id),
                                     (first_target.scope, first_target.project_id))
                    self.assertEqual(self.blobs.get(document.blob_uri), b"Project guide")
        with self.factory() as db:
            for model in (Document, IngestionJob):
                self.assertEqual(db.scalar(select(func.count()).select_from(model)), 2, model.__name__)
            self.assertEqual(db.scalar(select(func.count()).select_from(AuditEvent).where(
                AuditEvent.action == "document.upload")), 2)
        self.assertEqual(len(self.blob_paths()), 2)

    def test_removed_upload_and_revision_status_routes_return_not_found_or_method_not_allowed(self):
        view = self.upload(self.request(UploadTarget.project("project-alpha")))
        csrf, _ = self.fixture._login("alpha@example.test")
        response = self.fixture.client.post(
            "/documents/upload", headers={"Origin": fixtures.ORIGIN, "X-CSRF-Token": csrf},
            data={"project_id": "project-alpha", "title": "Old upload"},
            files={"file": ("guide.txt", b"Old route bytes", "text/plain")},
        )
        self.assertIn(response.status_code, (404, 405), response.text)
        response = self.fixture.client.get(f"/documents/revisions/{view.document_id}/status")
        self.assertIn(response.status_code, (404, 405), response.text)
        with self.factory() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(Document)), 1)

    def test_uploaded_project_document_is_readable_only_by_member_and_admin(self):
        view = self.upload(self.request(UploadTarget.project("project-alpha")))
        with self.factory() as db:
            for actor, expected in (("alpha", True), ("upload-admin", True), ("beta", False)):
                with self.subTest(actor=actor):
                    self.assertEqual(DocumentAccessService.can_read_document(db, actor, view.document_id), expected)


if __name__ == "__main__":
    unittest.main()
