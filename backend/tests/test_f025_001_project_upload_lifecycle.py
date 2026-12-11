"""Verify project upload lifecycle guards and locks using disposable PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from queue import Queue
import time
import unittest
from uuid import uuid4

from sqlalchemy import func, select, text

import test_f005_007_e2e as fixtures
from ruvie.models import AuditEvent, Document, IngestionJob, Project, User
from ruvie.services.accounts import AdminAccountService
from ruvie.services.documents.upload import (
    DocumentUploadRequest,
    DocumentUploadService,
    ProjectArchivedError,
    ProjectNotFoundError,
    UploadTarget,
)
from ruvie.services.projects import AdminProjectService


class ProjectUploadLifecyclePostgresTests(unittest.TestCase):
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
            db.add_all((
                User(id="upload-admin", email="upload-admin@example.test",
                     display_name="Upload Admin", system_role="admin"),
                User(id="archive-admin", email="archive-admin@example.test",
                     display_name="Archive Admin", system_role="admin"),
                Project(id="lifecycle-project", code="lifecycle", name="Lifecycle project"),
            ))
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

    def test_archived_project_rejects_upload_without_data(self):
        with self.factory() as db:
            db.get(Project, "lifecycle-project").archived_at = datetime.now(timezone.utc)
            db.commit()

        with self.assertRaises(ProjectArchivedError) as caught:
            self.upload(self.request(UploadTarget.project("lifecycle-project")))
        self.assertEqual(caught.exception.project_id, "lifecycle-project")
        self.assert_no_upload_data()

    def test_purged_project_is_not_found_without_upload_data(self):
        with self.factory() as db:
            project = db.get(Project, "lifecycle-project")
            project.archived_at = project.deleted_at = datetime.now(timezone.utc)
            db.commit()

        with self.assertRaises(ProjectNotFoundError):
            self.upload(self.request(UploadTarget.project("lifecycle-project")))
        self.assert_no_upload_data()

    def test_unknown_project_is_not_found_without_upload_data(self):
        with self.assertRaises(ProjectNotFoundError):
            self.upload(self.request(UploadTarget.project("unknown-project")))
        self.assert_no_upload_data()

    def test_empty_project_id_is_not_found_without_upload_data(self):
        with self.assertRaises(ProjectNotFoundError):
            self.upload(self.request(UploadTarget.project("")))
        self.assert_no_upload_data()

    def test_missing_project_id_is_not_found_without_upload_data(self):
        with self.assertRaises(ProjectNotFoundError):
            self.upload(self.request(UploadTarget("project")))
        self.assert_no_upload_data()

    def test_open_project_upload_succeeds_with_project_scope(self):
        view = self.upload(self.request(UploadTarget.project("lifecycle-project")))
        self.assertEqual(view.status, "pending")
        with self.factory() as db:
            document = db.scalars(select(Document)).one()
            self.assertEqual(document.id, view.document_id)
            self.assertEqual((document.scope, document.project_id), ("project", "lifecycle-project"))
            job = db.scalars(select(IngestionJob)).one()
            self.assertEqual((job.document_id, job.state.value), (view.document_id, "pending"))
            audit = db.scalars(select(AuditEvent).where(AuditEvent.action == "document.upload")).one()
            self.assertEqual((audit.resource_id, audit.project_id), (view.document_id, "lifecycle-project"))
            self.assertEqual(self.blobs.get(document.blob_uri), b"Project guide")
        self.assertEqual(self.blob_paths(), {f"projects/lifecycle-project/documents/{view.document_id}.txt"})

    def test_successful_request_repeated_after_archive_returns_original_receipt(self):
        request = self.request(UploadTarget.project("lifecycle-project"), request_id="R")
        first = self.upload(request)
        with self.factory() as db:
            AdminProjectService(db).set_archived("archive-admin", "lifecycle-project", True)
        second = self.upload(request)

        self.assertEqual(second.document_id, first.document_id)
        self.assertEqual(second, first)
        with self.factory() as db:
            for model in (Document, IngestionJob):
                self.assertEqual(db.scalar(select(func.count()).select_from(model)), 1, model.__name__)
            self.assertEqual(db.scalar(select(func.count()).select_from(AuditEvent).where(
                AuditEvent.action == "document.upload")), 1)
        self.assertEqual(self.blob_paths(), {f"projects/lifecycle-project/documents/{first.document_id}.txt"})

    def test_archive_waits_for_upload_project_lock_then_rejects_new_upload(self):
        archive_pid = Queue()

        def archive():
            """Archive in an independent session with a bounded SQL wait."""
            with self.factory() as db:
                db.execute(text("SET LOCAL statement_timeout = '15s'"))
                archive_pid.put(db.scalar(text("SELECT pg_backend_pid()")))
                return AdminProjectService(db).set_archived("archive-admin", "lifecycle-project", True)

        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.factory() as upload_db:
                upload_db.execute(text("SET LOCAL statement_timeout = '15s'"))
                upload_pid = upload_db.scalar(text("SELECT pg_backend_pid()"))
                # Follow the real upload's admin -> project lock order. Different
                # actors ensure the admin lock cannot make this test pass alone.
                AdminAccountService(upload_db).require_admin("upload-admin", lock=True)
                DocumentUploadService(
                    upload_db, self.blobs, self.fixture.settings.embedding_profile,
                )._require_open_project("lifecycle-project")
                pending = pool.submit(archive)
                try:
                    pid = archive_pid.get(timeout=5)
                    deadline = time.monotonic() + 5
                    blocked = False
                    while time.monotonic() < deadline and not pending.done():
                        with self.factory() as observer:
                            blocked = observer.scalar(text(
                                "SELECT EXISTS (SELECT 1 FROM pg_stat_activity "
                                "WHERE pid = :pid AND wait_event_type = 'Lock' "
                                "AND :blocker = ANY(pg_blocking_pids(pid)) "
                                "AND query ILIKE '%projects%' AND query ILIKE '%FOR UPDATE%')"
                            ), {"pid": pid, "blocker": upload_pid})
                        if blocked:
                            break
                        time.sleep(0.02)
                    self.assertTrue(blocked, "archive must wait on the upload's project row lock")
                    self.assertFalse(pending.done())
                    upload_db.commit()
                finally:
                    upload_db.rollback()
            pending.result(timeout=20)

        with self.factory() as db:
            self.assertIsNotNone(db.get(Project, "lifecycle-project").archived_at)
        with self.assertRaises(ProjectArchivedError):
            self.upload(self.request(UploadTarget.project("lifecycle-project")))
        self.assert_no_upload_data()


if __name__ == "__main__":
    unittest.main()
