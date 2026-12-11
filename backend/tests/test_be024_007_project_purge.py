"""Verify BE024-007: project purge, the blob deletion worker and ingestion during a purge."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.parse import unquote, urlparse

from sqlalchemy import select, text

import test_f005_007_e2e as fixtures
from ruvie.models import BlobDeletion, Document, IngestionJob, User
from ruvie.services.documents.blob_deletion import BlobDeletionWorker, retry_delay
from ruvie.services.documents.ingestion import DocumentIngestionWorker
from ruvie.services.projects import AdminProjectService

ORIGIN = fixtures.ORIGIN


def blob_path(uri):
    """Return the local file behind a ``file://`` blob URI (test-only)."""
    path = unquote(urlparse(uri).path)
    return Path(path[1:] if path[:1] == "/" and path[2:3] == ":" else path)


class FailingStore:
    def delete(self, uri):
        raise OSError("storage offline")


class ProjectPurgeTests(unittest.TestCase):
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
        self.store = self.client.app.state.blob_store
        with self.factory() as db:
            db.get(User, "alpha").system_role = "admin"
            db.commit()
        self.admin = self.headers("alpha@example.test")
        self.user = self.headers("beta@example.test")

    # ----- helpers -----------------------------------------------------------

    def headers(self, email):
        csrf, token = self.fixture._login(email)
        self.client.cookies.clear()
        return {"Origin": ORIGIN, "X-CSRF-Token": csrf, "Cookie": "ruvie_session=" + token}

    def upload(self, project_id, content):
        """Upload a project document through the real service and return its ID."""
        _, token = self.fixture._login("alpha@example.test")
        response = self.fixture._upload("", project_id, "Guide", content)
        self.client.cookies.clear()
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()["document_id"]

    def count(self, statement):
        with self.factory() as db:
            return db.scalar(text(statement))

    def purge(self, project_id="project-alpha", code="alpha", headers=None):
        return self.client.post(f"/admin/projects/{project_id}/purge", headers=headers or self.admin,
                                json={"confirm_code": code})

    def archive(self, project_id="project-alpha"):
        response = self.client.post(f"/admin/projects/{project_id}/archive", headers=self.admin)
        self.assertEqual(response.status_code, 200, response.text)

    def assert_error(self, response, status_code, code):
        self.assertEqual((response.status_code, response.json()), (status_code, {"detail": {"code": code}}))

    # ----- purge API ---------------------------------------------------------

    def test_purge_requires_archive_exact_code_and_admin(self):
        self.upload("project-alpha", b"ALPHA_DOC")
        self.assert_error(self.purge(), 409, "project_not_archived")
        self.archive()
        for code in ("ALPHA", "alph", ""):
            with self.subTest(code=code):
                self.assert_error(self.purge(code=code), 422, "confirm_code_mismatch")
        self.assert_error(self.purge(project_id="project-missing"), 404, "project_not_found")
        self.assert_error(self.purge(headers=self.user), 403, "admin_required")
        no_origin = {key: value for key, value in self.admin.items() if key != "Origin"}
        self.assert_error(self.purge(headers=no_origin), 403, "origin_not_allowed")
        self.assert_error(self.client.post("/admin/projects/project-alpha/purge", headers=self.admin,
                                           json={"confirm_code": "alpha", "force": True}), 422, "validation_error")
        self.assertEqual(self.count("SELECT count(*) FROM documents WHERE project_id = 'project-alpha'"), 1)
        self.assertEqual(self.count("SELECT count(*) FROM blob_deletions"), 0)
        self.assertIsNone(self.count("SELECT deleted_at FROM projects WHERE id = 'project-alpha'"))

    def test_purge_deletes_project_data_and_queues_blobs(self):
        alpha_docs = [self.upload("project-alpha", b"ALPHA_ONE"), self.upload("project-alpha", b"ALPHA_TWO")]
        beta_doc = self.upload("project-beta", b"BETA_ONE")
        while self.fixture._run_worker_once():
            pass
        self.assertGreater(self.count("SELECT count(*) FROM document_chunks"), 0)
        with self.factory() as db:
            uris = set(db.scalars(select(Document.blob_uri).where(Document.id.in_(alpha_docs))))
        self.archive()

        response = self.purge(code="  alpha ")
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.content, b"")
        self.assertEqual(response.headers["cache-control"], "no-store")

        for table in ("documents", "ingestion_jobs", "document_chunks"):
            with self.subTest(table=table):
                self.assertEqual(self.count(
                    f"SELECT count(*) FROM {table} WHERE document_id IN ('{alpha_docs[0]}', '{alpha_docs[1]}')"
                    if table != "documents" else
                    "SELECT count(*) FROM documents WHERE project_id = 'project-alpha'"), 0)
        self.assertEqual(self.count(f"SELECT count(*) FROM documents WHERE id = '{beta_doc}'"), 1)
        self.assertEqual(self.count("SELECT count(*) FROM memberships WHERE project_id = 'project-alpha'"), 0)
        self.assertEqual(self.count("SELECT count(*) FROM memberships WHERE project_id = 'project-beta'"), 1)
        with self.factory() as db:
            self.assertEqual(set(db.scalars(select(BlobDeletion.blob_uri))), uris)
            row = db.execute(text("SELECT code, archived_at IS NOT NULL, deleted_at IS NOT NULL "
                                  "FROM projects WHERE id = 'project-alpha'")).one()
            self.assertEqual(tuple(row), ("alpha", True, True))
            audit = db.execute(text("SELECT actor_user_id, resource_id, project_id, reason FROM audit_events "
                                    "WHERE action = 'project.purge'")).all()
        self.assertEqual([tuple(a) for a in audit], [("alpha", "project-alpha", "project-alpha", "purged_documents_2_conversations_0")])
        self.assertGreater(self.count("SELECT count(*) FROM audit_events WHERE action = 'project.archive'"), 0)

        self.assert_error(self.purge(), 404, "project_not_found")
        self.assert_error(self.client.post("/admin/projects/project-alpha/restore", headers=self.admin),
                          404, "project_not_found")
        self.assertEqual(self.client.get("/projects/project-alpha", headers=self.admin).status_code, 404)
        codes = [item["code"] for item in self.client.get("/admin/projects", headers=self.admin).json()["items"]]
        self.assertEqual(codes, ["beta"])

    def test_purge_of_project_without_documents(self):
        self.archive("project-beta")
        self.assertEqual(self.purge("project-beta", "beta").status_code, 202)
        self.assertEqual(self.count("SELECT count(*) FROM blob_deletions"), 0)
        self.assertEqual(self.count("SELECT reason FROM audit_events WHERE action = 'project.purge'"),
                         "purged_documents_0_conversations_0")

    # ----- blob deletion worker ----------------------------------------------

    def test_worker_deletes_queued_files_and_tolerates_missing_ones(self):
        documents = [self.upload("project-alpha", b"A1"), self.upload("project-alpha", b"A2")]
        with self.factory() as db:
            uris = list(db.scalars(select(Document.blob_uri).where(Document.id.in_(documents))))
        files = [blob_path(uri) for uri in uris]
        self.assertTrue(all(path.exists() for path in files))
        files[0].unlink()  # Already gone: still counts as deleted.
        self.archive()
        self.assertEqual(self.purge().status_code, 202)

        handled = []
        while True:
            with self.factory() as db:
                row_id = BlobDeletionWorker(db, self.store).run_next()
            if row_id is None:
                break
            handled.append(row_id)
        self.assertEqual(len(handled), 2)
        self.assertFalse(any(path.exists() for path in files))
        self.assertEqual(self.count("SELECT count(*) FROM blob_deletions"), 0)

    def test_worker_retries_failures_later_and_never_drops_them(self):
        with self.factory() as db:
            db.add(BlobDeletion(id="b1", blob_uri="file:///nowhere/blob"))
            db.commit()
        before = datetime.now(timezone.utc)
        with self.factory() as db:
            self.assertEqual(BlobDeletionWorker(db, FailingStore()).run_next(), "b1")
        with self.factory() as db:
            row = db.get(BlobDeletion, "b1")
            self.assertEqual((row.attempt_count, row.last_error_code), (1, "blob_delete_failed"))
            self.assertGreaterEqual(row.next_attempt_at, before + timedelta(minutes=1) - timedelta(seconds=5))
        # Not due yet: nothing to do.
        with self.factory() as db:
            self.assertIsNone(BlobDeletionWorker(db, FailingStore()).run_next())
        self.assertEqual(self.count("SELECT count(*) FROM blob_deletions"), 1)
        self.assertEqual([retry_delay(n) for n in (1, 2, 3)],
                         [timedelta(minutes=1), timedelta(minutes=2), timedelta(minutes=4)])
        self.assertEqual(retry_delay(40), timedelta(hours=24))

    # ----- ingestion while a purge happens -----------------------------------

    def purge_in_other_session(self):
        with self.factory() as db:
            db.execute(text("UPDATE projects SET archived_at = now() WHERE id = 'project-alpha'"))
            db.commit()
            AdminProjectService(db).purge("alpha", "project-alpha", "alpha")

    def assert_worker_continues(self):
        """The next job still runs to ready after a document vanished mid-ingestion."""
        other = self.upload("project-beta", b"BETA_AFTER")
        self.assertIsNotNone(self.fixture._run_worker_once())
        with self.factory() as db:
            state = db.scalar(select(IngestionJob.state).where(IngestionJob.document_id == other))
        self.assertEqual(state.value, "ready")
        self.assertEqual(self.count("SELECT count(*) FROM document_chunks c LEFT JOIN documents d "
                                    "ON d.id = c.document_id WHERE d.id IS NULL"), 0)

    def test_ingestion_survives_purge_before_ingest(self):
        self.upload("project-alpha", b"ALPHA_GONE")
        original = DocumentIngestionWorker._ingest

        def purge_then_ingest(worker, job_id):
            self.purge_in_other_session()
            return original(worker, job_id)

        with patch.object(DocumentIngestionWorker, "_ingest", purge_then_ingest):
            self.assertIsNotNone(self.fixture._run_worker_once())
        self.assertEqual(self.count("SELECT count(*) FROM ingestion_jobs"), 0)
        self.assert_worker_continues()

    def test_ingestion_survives_purge_during_embedding(self):
        self.upload("project-alpha", b"ALPHA_GONE_DURING_EMBEDDING")
        purged = []

        def embed_after_purge(embedder_self, texts, _original=None):
            if not purged:
                purged.append(True)
                self.purge_in_other_session()
            return [[0.1] * 1024 for _ in texts]

        with patch.object(type(self.embedder()), "embed", embed_after_purge):
            self.assertIsNotNone(self.fixture._run_worker_once())
        self.assertEqual(purged, [True])
        self.assertEqual(self.count("SELECT count(*) FROM document_chunks"), 0)
        self.assert_worker_continues()

    def embedder(self):
        from ruvie.services.ai.embedding import EmbeddingConnectionService
        with self.factory() as db:
            return EmbeddingConnectionService(db, self.fixture.settings).resolve_embedder()


if __name__ == "__main__":
    unittest.main()
