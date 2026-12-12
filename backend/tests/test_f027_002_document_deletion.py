"""Verify F027-002 deletion, read isolation and races using disposable PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from threading import Event
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import func, select, text

import test_f005_007_e2e as fixtures
from test_f003_003_ingestion_worker import FakeEmbedder
from ruvie.models import (
    BlobDeletion, ChatAttemptSource, Document, DocumentChunk, IngestionJob,
    IngestionJobState, Membership, Project, User,
)
from ruvie.services.accounts import AdminRequired, AuthenticationRequired
from ruvie.services.chat.conversations import ConversationService
from ruvie.services.documents.blob_deletion import BlobDeletionWorker
from ruvie.services.documents.deletion import DocumentDeletionService, DocumentNotFoundError
from ruvie.services.documents.ingestion import DocumentIngestionWorker, EMBED_BATCH_SIZE
from ruvie.services.documents.library import CompanyDocumentListService, LibraryDocumentListService
from ruvie.services.documents.retrieval import AuthorizedRetrievalService
from ruvie.services.documents.upload import DocumentUploadRequest, DocumentUploadService, UploadTarget
from ruvie.services.projects import AdminProjectService

CONTENT = b"DELETED_SOURCE_TEXT: installation guide"
VECTOR = [1.0] + [0.0] * 1023


class DocumentDeletionPostgresTests(unittest.TestCase):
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
        self.profile = self.fixture.settings.embedding_profile
        with self.factory() as db:
            db.get(User, "alpha").system_role = "admin"
            db.add_all((
                User(id="other-admin", email="other-admin@example.test",
                     display_name="Other admin", system_role="admin"),
                User(id="inactive-admin", email="inactive-admin@example.test",
                     display_name="Inactive admin", system_role="admin", is_active=False),
            ))
            db.commit()

    def request(self, target=None, *, request_id=None, content=CONTENT):
        """Build an upload request for one immutable text document."""
        return DocumentUploadRequest(
            "alpha", target or UploadTarget.company(), request_id or str(uuid4()),
            "Deletion guide", "guide.txt", content,
        )

    def upload(self, target=None, *, request=None, content=CONTENT):
        """Upload through the real service in an independent session."""
        with self.factory() as db:
            return DocumentUploadService(db, self.store, self.profile).upload(
                request or self.request(target, content=content),
            ).document_id

    def delete(self, document_id, actor="alpha"):
        """Delete through the real service in an independent session."""
        with self.factory() as db:
            return DocumentDeletionService(db).delete(actor, document_id)

    def run_worker(self, *, embedder=None, chunk_size=800, chunk_overlap=120):
        """Run one ingestion job with local fake embeddings and real database writes."""
        with self.factory() as db:
            return DocumentIngestionWorker(
                db, self.store, embedder or FakeEmbedder(), self.profile,
                chunk_size=chunk_size, chunk_overlap=chunk_overlap, session_factory=self.factory,
            ).run_next()

    def snapshot(self):
        """Capture all document-owned rows, including vectors, for mutation checks."""
        result = {}
        with self.factory() as db:
            for model in (Document, IngestionJob, DocumentChunk, BlobDeletion):
                rows = db.scalars(text(f"SELECT to_jsonb(t) FROM {model.__tablename__} AS t ORDER BY t.id"))
                result[model.__tablename__] = {row["id"]: row for row in rows}
        return result

    def blob_uri(self, document_id):
        """Read the private blob reference for assertions inside this test only."""
        with self.factory() as db:
            return db.scalar(select(Document.blob_uri).where(Document.id == document_id))

    def count(self, model, *conditions):
        """Count matching rows in this test's disposable database."""
        with self.factory() as db:
            return db.scalar(select(func.count()).select_from(model).where(*conditions))

    def assert_deleted(self, document_id, uri):
        """Require cascaded removal and exactly one queued reference to the blob."""
        self.assertEqual(self.count(Document, Document.id == document_id), 0)
        for model in (IngestionJob, DocumentChunk):
            self.assertEqual(self.count(model, model.document_id == document_id), 0, model.__name__)
        self.assertEqual(self.count(BlobDeletion, BlobDeletion.blob_uri == uri), 1)

    def assert_document_unchanged(self, before, document_id):
        """Require surviving metadata, jobs and chunks to remain byte-for-byte equal."""
        after = self.snapshot()
        self.assertEqual(before["documents"][document_id], after["documents"][document_id])
        for table in ("ingestion_jobs", "document_chunks"):
            expected = {key: row for key, row in before[table].items() if row["document_id"] == document_id}
            actual = {key: row for key, row in after[table].items() if row["document_id"] == document_id}
            self.assertEqual(expected, actual, table)

    def test_admin_deletes_company_and_project_documents_without_touching_storage(self):
        documents = [self.upload(), self.upload(UploadTarget.project("project-alpha"))]
        survivor = self.upload(UploadTarget.project("project-beta"), content=b"SURVIVING_SOURCE")
        for _ in range(3):
            self.assertIsNotNone(self.run_worker())
        before = self.snapshot()
        for index, document_id in enumerate(documents):
            with self.subTest(document_id=document_id):
                self.assertGreater(self.count(DocumentChunk, DocumentChunk.document_id == document_id), 0)
                uri = self.blob_uri(document_id)
                with patch.object(self.store, "get") as get, patch.object(self.store, "put") as put, \
                        patch.object(self.store, "delete") as delete:
                    self.assertIsNone(self.delete(document_id))
                    for operation in (get, put, delete):
                        operation.assert_not_called()
                self.assert_deleted(document_id, uri)
                self.assertEqual(self.store.get(uri), CONTENT)
                for remaining in documents[index + 1:] + [survivor]:
                    self.assert_document_unchanged(before, remaining)
        self.assertEqual(self.count(BlobDeletion), 2)
        self.assertEqual(self.count(Document), 1)

    def test_document_of_archived_project_can_be_deleted(self):
        document_id = self.upload(UploadTarget.project("project-alpha"))
        self.assertIsNotNone(self.run_worker())
        uri = self.blob_uri(document_id)
        with self.factory() as db:
            AdminProjectService(db).set_archived("other-admin", "project-alpha", True)
        self.delete(document_id)
        self.assert_deleted(document_id, uri)
        with self.factory() as db:
            project = db.get(Project, "project-alpha")
            self.assertIsNotNone(project.archived_at)
            self.assertIsNone(project.deleted_at)

    def test_unknown_and_overlong_ids_roll_back_without_writes(self):
        self.upload()
        before = self.snapshot()
        for document_id in ("missing", "x" * 200):
            with self.subTest(document_id=document_id), self.factory() as db:
                with self.assertRaises(DocumentNotFoundError):
                    DocumentDeletionService(db).delete("alpha", document_id)
                self.assertFalse(db.in_transaction())
                self.assertEqual(self.snapshot(), before)

    def test_second_delete_does_not_change_the_existing_queue(self):
        document_id = self.upload()
        self.delete(document_id)
        before = self.snapshot()
        with self.assertRaises(DocumentNotFoundError):
            self.delete(document_id)
        self.assertEqual(self.snapshot(), before)

    def test_non_admin_inactive_and_missing_actors_cannot_delete_any_library(self):
        documents = [self.upload(), self.upload(UploadTarget.project("project-beta"))]
        before = self.snapshot()
        for actor, error in (("beta", AdminRequired), ("inactive-admin", AuthenticationRequired),
                             ("missing-actor", AuthenticationRequired)):
            for document_id in documents:
                with self.subTest(actor=actor, document_id=document_id), self.factory() as db:
                    with self.assertRaises(error):
                        DocumentDeletionService(db).delete(actor, document_id)
                    self.assertFalse(db.in_transaction())
                    self.assertEqual(self.snapshot(), before)

    def test_existing_blob_queue_entry_is_preserved_without_duplicate(self):
        document_id = self.upload()
        uri = self.blob_uri(document_id)
        with self.factory() as db:
            db.add(BlobDeletion(id="existing-deletion", blob_uri=uri, attempt_count=2))
            db.commit()
        queued = self.snapshot()["blob_deletions"]
        self.delete(document_id)
        self.assert_deleted(document_id, uri)
        self.assertEqual(self.snapshot()["blob_deletions"], queued)

    def test_commit_failure_rolls_back_document_cascades_and_blob_queue(self):
        document_id = self.upload()
        self.assertIsNotNone(self.run_worker())
        before = self.snapshot()
        with self.factory() as db:
            with patch.object(db, "commit", side_effect=RuntimeError("injected commit failure")):
                with self.assertRaisesRegex(RuntimeError, "injected commit failure"):
                    DocumentDeletionService(db).delete("alpha", document_id)
            self.assertFalse(db.in_transaction())
        self.assertEqual(self.snapshot(), before)

    def race(self, first_action, second_action, lock_table):
        """Hold the first real transaction at commit and observe the second SQL lock wait."""
        ready, release = Event(), Event()
        first_pid, second_pid = Queue(), Queue()

        def run(action, pids, hold):
            with self.factory() as db:
                db.execute(text("SET LOCAL statement_timeout = '15s'"))
                pids.put(db.scalar(text("SELECT pg_backend_pid()")))
                if not hold:
                    return action(db)
                commit = db.commit

                def held_commit():
                    ready.set()
                    if not release.wait(20):
                        raise TimeoutError("test did not release the first transaction")
                    return commit()

                with patch.object(db, "commit", side_effect=held_commit):
                    return action(db)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(run, first_action, first_pid, True)
            try:
                blocker = first_pid.get(timeout=5)
                if not ready.wait(5):
                    if first.done():
                        first.result()
                    self.fail("first operation did not reach commit")
                second = pool.submit(run, second_action, second_pid, False)
                pid = second_pid.get(timeout=5)
                deadline, blocked = time.monotonic() + 5, False
                while time.monotonic() < deadline and not second.done():
                    with self.factory() as observer:
                        blocked = observer.scalar(text(
                            "SELECT EXISTS (SELECT 1 FROM pg_stat_activity "
                            "WHERE pid = :pid AND wait_event_type = 'Lock' "
                            "AND :blocker = ANY(pg_blocking_pids(pid)) "
                            "AND query ILIKE :table AND query ILIKE '%FOR UPDATE%')"
                        ), {"pid": pid, "blocker": blocker, "table": f"%{lock_table}%"})
                    if blocked:
                        break
                    time.sleep(0.02)
                if second.done():
                    second.result()
                self.assertTrue(blocked, f"second operation must wait on the first {lock_table} lock")
            finally:
                release.set()
            return first.result(timeout=20), second.result(timeout=20)

    def delete_result(self, db, actor, document_id):
        """Return only the two allowed outcomes of a competing document deletion."""
        try:
            DocumentDeletionService(db).delete(actor, document_id)
        except DocumentNotFoundError:
            return "document_not_found"
        return "deleted"

    def assert_concurrent_deletes(self, target, lock_table):
        """Require two different administrators to serialize on the same document."""
        document_id = self.upload(target)
        self.assertIsNotNone(self.run_worker())
        uri = self.blob_uri(document_id)
        results = self.race(
            lambda db: self.delete_result(db, "alpha", document_id),
            lambda db: self.delete_result(db, "other-admin", document_id),
            lock_table,
        )
        self.assertEqual(results, ("deleted", "document_not_found"))
        self.assert_deleted(document_id, uri)
        self.assertEqual(self.count(BlobDeletion), 1)

    def test_concurrent_company_deletes_have_one_success_and_one_not_found(self):
        self.assert_concurrent_deletes(UploadTarget.company(), "documents")

    def test_concurrent_project_deletes_have_one_success_and_one_not_found(self):
        self.assert_concurrent_deletes(UploadTarget.project("project-alpha"), "projects")

    def assert_delete_purge_race(self, *, purge_first):
        """Exercise both lock acquisition orders with separate administrator rows."""
        documents = [self.upload(UploadTarget.project("project-alpha")) for _ in range(2)]
        survivor = self.upload(UploadTarget.project("project-beta"))
        for _ in range(3):
            self.assertIsNotNone(self.run_worker())
        uris = {document: self.blob_uri(document) for document in documents}
        before = self.snapshot()
        with self.factory() as db:
            AdminProjectService(db).set_archived("alpha", "project-alpha", True)

        def delete(db):
            return self.delete_result(db, "alpha", documents[0])

        def purge(db):
            AdminProjectService(db).purge("other-admin", "project-alpha", "alpha")
            return "purged"

        actions = (purge, delete) if purge_first else (delete, purge)
        results = self.race(*actions, lock_table="projects")
        self.assertEqual(results, ("purged", "document_not_found") if purge_first else ("deleted", "purged"))
        for document, uri in uris.items():
            self.assert_deleted(document, uri)
        self.assertEqual(self.count(BlobDeletion), 2)
        self.assertEqual(self.count(Membership, Membership.project_id == "project-alpha"), 0)
        with self.factory() as db:
            self.assertIsNotNone(db.get(Project, "project-alpha").deleted_at)
        self.assert_document_unchanged(before, survivor)

    def test_delete_concurrent_with_purge_when_delete_commits_first(self):
        self.assert_delete_purge_race(purge_first=False)

    def test_delete_concurrent_with_purge_when_purge_commits_first(self):
        self.assert_delete_purge_race(purge_first=True)

    def assert_read_surfaces(self, target):
        """Require deletion to remove an indexed document from every read surface."""
        document_id = self.upload(target)
        survivor = self.upload(content=b"SURVIVING_SOURCE")
        for _ in range(2):
            self.assertIsNotNone(self.run_worker())
        with self.factory() as db:
            self.assertIsNotNone(CompanyDocumentListService(db).get("alpha", document_id))
            page = LibraryDocumentListService(db).list("alpha")
            self.assertEqual({item.document.document_id for item in page.items}, {document_id, survivor})
            hits = AuthorizedRetrievalService(db).retrieve("alpha", VECTOR)
            self.assertEqual({hit.document_id for hit in hits}, {document_id, survivor})
        self.fixture._login("alpha@example.test")
        self.assertEqual(self.client.get(f"/documents/{document_id}/status").status_code, 200)
        self.delete(document_id)
        for actor in ("alpha", "beta"):
            with self.subTest(actor=actor), self.factory() as db:
                self.assertIsNone(CompanyDocumentListService(db).get(actor, document_id))
                page = LibraryDocumentListService(db).list(actor)
                self.assertEqual({item.document.document_id for item in page.items}, {survivor})
                hits = AuthorizedRetrievalService(db).retrieve(actor, VECTOR)
                self.assertEqual({hit.document_id for hit in hits}, {survivor})
                self.assertTrue(all("DELETED_SOURCE_TEXT" not in hit.text for hit in hits))
        response = self.client.get(f"/documents/{document_id}/status")
        self.assertEqual((response.status_code, response.json()),
                         (404, {"detail": {"code": "document_not_found"}}))
        listed = self.client.get("/documents")
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual({item["document_id"] for item in listed.json()["items"]}, {survivor})
        content = self.client.get(f"/documents/{document_id}/content")
        self.assertEqual((content.status_code, content.json()),
                         (404, {"detail": {"code": "document_not_found"}}))

    def test_deleted_company_document_disappears_from_list_status_content_and_retrieval(self):
        self.assert_read_surfaces(UploadTarget.company())

    def test_deleted_project_document_disappears_from_list_status_content_and_retrieval(self):
        self.assert_read_surfaces(UploadTarget.project("project-alpha"))

    def assert_history_redacted(self, *, complete_after_delete):
        """Retain citation provenance while hiding answers whose document was removed."""
        document_id = self.upload()
        self.assertIsNotNone(self.run_worker())
        with self.factory() as db:
            hit, = AuthorizedRetrievalService(db).retrieve("beta", VECTOR)
            service = ConversationService(db)
            accepted = service.accept("beta", str(uuid4()), "Where is the guide?", "a")
            self.assertTrue(service.persist(
                "beta", accepted["attempt_id"], text="ANSWER_FROM_DELETED_SOURCE",
                citations=[hit.citation.to_dict()], state=None if complete_after_delete else "completed",
            ))
            visible = service.detail("beta", accepted["conversation_id"])["turns"][0]
            self.assertFalse(visible["content_unavailable"])
            self.assertEqual(visible["answer"], "ANSWER_FROM_DELETED_SOURCE")
            self.assertEqual(visible["citations"][0]["document_id"], document_id)
        self.delete(document_id)
        with self.factory() as db:
            service = ConversationService(db)
            if complete_after_delete:
                self.assertTrue(service.persist("beta", accepted["attempt_id"], text=" final", state="completed"))
            source = db.get(ChatAttemptSource, (accepted["attempt_id"], 1))
            self.assertIsNotNone(source)
            self.assertEqual((source.document_id, source.chunk_id), (document_id, hit.chunk_id))
            self.assertEqual(source.citation, hit.citation.to_dict())
            hidden = service.detail("beta", accepted["conversation_id"])["turns"][0]
            self.assertTrue(hidden["content_unavailable"])
            self.assertEqual((hidden["answer"], hidden["citations"], hidden["status"]), ("", [], "completed"))
            self.assertEqual(hidden["question"], "Where is the guide?")
            self.assertNotIn("DELETED_SOURCE_TEXT", str(hidden))

    def test_completed_history_shows_content_unavailable_after_deletion(self):
        self.assert_history_redacted(complete_after_delete=False)

    def test_inflight_answer_completes_but_history_shows_content_unavailable(self):
        self.assert_history_redacted(complete_after_delete=True)

    def test_ingestion_survives_deletion_between_embedding_batches(self):
        document_id = self.upload(content=b"abcdefgh" * (EMBED_BATCH_SIZE + 1))
        uri = self.blob_uri(document_id)
        with self.factory() as db:
            job_id = db.scalar(select(IngestionJob.id).where(IngestionJob.document_id == document_id))
        batches, committed_chunks = [], []

        def embed(texts):
            batches.append(len(texts))
            if len(batches) == 2:
                committed_chunks.append(self.count(DocumentChunk, DocumentChunk.document_id == document_id))
                self.delete(document_id)
            return FakeEmbedder().embed(texts)

        embedder = FakeEmbedder()
        with patch.object(embedder, "embed", side_effect=embed):
            self.assertEqual(self.run_worker(embedder=embedder, chunk_size=8, chunk_overlap=0), job_id)
        self.assertEqual(batches, [EMBED_BATCH_SIZE, 1])
        self.assertEqual(committed_chunks, [EMBED_BATCH_SIZE])
        self.assert_deleted(document_id, uri)
        self.assertEqual(self.count(IngestionJob), 0)
        self.assertEqual(self.count(DocumentChunk), 0)
        survivor = self.upload(content=b"NEXT_JOB_SUCCEEDS")
        self.assertIsNotNone(self.run_worker())
        with self.factory() as db:
            state = db.scalar(select(IngestionJob.state).where(IngestionJob.document_id == survivor))
            self.assertEqual(state, IngestionJobState.READY)
        self.assertIsNone(self.run_worker())

    def test_repeated_upload_request_after_deletion_creates_a_new_document_in_each_library(self):
        for target in (UploadTarget.company(), UploadTarget.project("project-alpha")):
            with self.subTest(target=target):
                request = self.request(target)
                first = self.upload(request=request)
                first_uri = self.blob_uri(first)
                self.delete(first)
                second = self.upload(request=request)
                self.assertNotEqual(first, second)
                self.assert_deleted(first, first_uri)
                self.assertNotEqual(first_uri, self.blob_uri(second))
                self.assertEqual(self.store.get(self.blob_uri(second)), CONTENT)
                self.assertEqual(self.upload(request=request), second)
                self.assertEqual(self.count(Document, Document.upload_request_id == request.request_id), 1)
                self.assertEqual(self.count(IngestionJob, IngestionJob.document_id == second), 1)

    def test_blob_worker_removes_deleted_document_bytes_and_clears_queue(self):
        document_id, survivor = self.upload(), self.upload(content=b"SURVIVING_BYTES")
        uri, survivor_uri = self.blob_uri(document_id), self.blob_uri(survivor)
        self.delete(document_id)
        self.assertEqual(self.store.get(uri), CONTENT)
        with self.factory() as db:
            queue_id = db.scalar(select(BlobDeletion.id).where(BlobDeletion.blob_uri == uri))
            self.assertEqual(BlobDeletionWorker(db, self.store).run_next(), queue_id)
            self.assertIsNone(BlobDeletionWorker(db, self.store).run_next())
        self.assertEqual(self.count(BlobDeletion), 0)
        with self.assertRaises(FileNotFoundError):
            self.store.get(uri)
        self.assertEqual(self.store.get(survivor_uri), b"SURVIVING_BYTES")
        self.assertEqual(self.count(Document, Document.id == survivor), 1)


if __name__ == "__main__":
    unittest.main()
