"""Verify BE023 C single-document schema using disposable PostgreSQL."""

import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

import test_f005_007_e2e as fixtures
from document_fixtures import add_chunk, add_job, make_document
from ruvie.models import (
    ChatAttemptSource, ChatConversation, ChatGenerationAttempt, ChatTurn, Document, DocumentChunk,
    IngestionJob, IngestionJobState, MAX_DOCUMENT_BYTES, User,
)
from ruvie.services.ai.embedding import EmbeddingConnectionService
from ruvie.services.chat.conversations import ConversationService
from ruvie.services.documents.ingestion import DocumentIngestionWorker, TextExtractor, chunk_pages
from ruvie.services.documents.retrieval import AuthorizedRetrievalService
from ruvie.services.documents.upload import DocumentUploadRequest, DocumentUploadService, UploadTarget


class SingleDocumentSchemaTests(unittest.TestCase):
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
            db.add(Document(
                id="document", scope="project", project_id="project-alpha", title="Guide",
                original_filename="guide.pdf", mime_type="application/pdf", size_bytes=10,
                content_hash="a" * 64, blob_uri="file:///private/guide.pdf",
                uploaded_by_user_id="alpha", upload_request_id="request",
                embedding_model_id="baai/bge-m3",
            ))
            db.commit()
            db.add(IngestionJob(id="job", document_id="document", state=IngestionJobState.PENDING))
            db.commit()

    def insert_chunk(self, db, page_start, page_end, *, ordinal=0, document_id="document"):
        """Insert a chunk with independently supplied page bounds."""
        chunk = DocumentChunk(
            id=str(uuid4()), document_id=document_id, ordinal=ordinal, text="Guide",
            start_offset=0, end_offset=5, page_start=page_start, page_end=page_end,
            embedding=[0.1] * 1024,
        )
        db.add(chunk)
        db.flush()
        return chunk

    def test_page_bounds_accept_text_and_valid_pdf_ranges(self):
        for start, end in ((None, None), (1, 1), (2, 4)):
            with self.subTest(page_start=start, page_end=end), self.factory() as db:
                self.insert_chunk(db, start, end)
                db.rollback()

    def test_page_bounds_reject_zero_negative_and_reversed_ranges(self):
        for start, end in ((0, 1), (-1, 2), (2, 1)):
            with self.subTest(page_start=start, page_end=end), self.factory() as db:
                with self.assertRaises(IntegrityError) as caught:
                    self.insert_chunk(db, start, end)
                self.assertEqual(caught.exception.orig.sqlstate, "23514")
                db.rollback()

    def test_page_bounds_reject_partial_null_ranges(self):
        for start, end in ((None, 1), (1, None)):
            with self.subTest(page_start=start, page_end=end), self.factory() as db:
                with self.assertRaises(IntegrityError):
                    self.insert_chunk(db, start, end)
                db.rollback()

    def test_chunk_requires_an_existing_document_and_unique_ordinal(self):
        with self.factory() as db:
            with self.assertRaises(IntegrityError) as caught:
                self.insert_chunk(db, None, None, document_id="missing")
            self.assertEqual(caught.exception.orig.sqlstate, "23503")
            db.rollback()
            self.insert_chunk(db, None, None)
            db.commit()
            with self.assertRaises(IntegrityError) as caught:
                self.insert_chunk(db, None, None)
            self.assertEqual(caught.exception.orig.sqlstate, "23505")
            db.rollback()

    def test_document_mime_and_size_constraints(self):
        for field, value in (("mime_type", "image/png"), ("size_bytes", -1),
                             ("size_bytes", MAX_DOCUMENT_BYTES + 1)):
            with self.subTest(field=field, value=value), self.factory() as db:
                setattr(db.get(Document, "document"), field, value)
                with self.assertRaises(IntegrityError) as caught:
                    db.flush()
                self.assertEqual(caught.exception.orig.sqlstate, "23514")
                db.rollback()


def make_pdf(pages: list[str]) -> bytes:
    """Build a minimal PDF with one line of Helvetica text per page."""
    count = len(pages)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [" + b" ".join(f"{4 + 2 * i} 0 R".encode() for i in range(count))
        + b"] /Count " + str(count).encode() + b" >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for index, text in enumerate(pages):
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
        objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >>"
                       b" /Contents " + str(5 + 2 * index).encode() + b" 0 R >>")
        objects.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    output, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(output)
    output += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    output += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    output += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(output)


class ChunkPagesTests(unittest.TestCase):
    def test_text_without_pages_has_no_page_numbers(self):
        self.assertEqual(chunk_pages(None, 0, 10), (None, None))
        self.assertEqual(chunk_pages([], 0, 10), (None, None))

    def test_ranges_map_to_one_based_pages_and_end_is_exclusive(self):
        starts = [0, 10, 20]
        self.assertEqual(chunk_pages(starts, 0, 10), (1, 1))
        self.assertEqual(chunk_pages(starts, 5, 15), (1, 2))
        self.assertEqual(chunk_pages(starts, 10, 11), (2, 2))
        self.assertEqual(chunk_pages(starts, 9, 25), (1, 3))


class SingleDocumentWorkflowTests(unittest.TestCase):
    """Run the worker, retrieval and chat history against a migrated PostgreSQL copy."""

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

    def upload_pdf(self, pages: list[str]) -> str:
        """Upload a PDF to project-alpha as admin and return the document ID."""
        with self.factory() as db:
            db.get(User, "alpha").system_role = "admin"
            db.commit()
            view = DocumentUploadService(
                db, self.fixture.client.app.state.blob_store, self.fixture.settings.embedding_profile,
            ).upload(DocumentUploadRequest(
                "alpha", UploadTarget.project("project-alpha"), str(uuid4()), "Paged", "paged.pdf", make_pdf(pages),
            ))
            return view.document_id

    def test_worker_records_pdf_pages_and_marks_the_job_ready(self):
        pages = ["Alpha page one text here", "Bravo page two text here", "Charlie page three text"]
        document_id = self.upload_pdf(pages)
        with self.factory() as db:
            worker = DocumentIngestionWorker(
                db, self.fixture.client.app.state.blob_store,
                EmbeddingConnectionService(db, self.fixture.settings).resolve_embedder(),
                self.fixture.settings.embedding_profile, chunk_size=30, chunk_overlap=0,
                session_factory=self.factory,
            )
            self.assertIsNotNone(worker.run_next())
        with self.factory() as db:
            job = db.scalar(select(IngestionJob).where(IngestionJob.document_id == document_id))
            self.assertEqual((job.state, job.error_code), (IngestionJobState.READY, None))
            chunks = list(db.scalars(select(DocumentChunk).where(DocumentChunk.document_id == document_id)
                                     .order_by(DocumentChunk.ordinal)))
        text, starts = TextExtractor().extract_with_pages(make_pdf(pages), "application/pdf")
        self.assertEqual(len(starts), 3)
        self.assertTrue(chunks)
        for chunk in chunks:
            self.assertEqual((chunk.page_start, chunk.page_end),
                             chunk_pages(starts, chunk.start_offset, chunk.end_offset))
            self.assertEqual(chunk.text, text[chunk.start_offset:chunk.end_offset])
        self.assertEqual((chunks[0].page_start, chunks[-1].page_end), (1, 3))
        self.assertTrue(any(chunk.page_start < chunk.page_end for chunk in chunks),
                        "a chunk crossing a page boundary must span two pages")

    def test_retrieval_returns_only_documents_whose_job_is_ready(self):
        with self.factory() as db:
            for state in IngestionJobState:
                document_id = f"doc-{state.value}"
                db.add(make_document(document_id, "project-alpha"))
                db.flush()
                add_job(db, document_id, state)
                add_chunk(db, document_id)
            db.add(make_document("doc-no-job", "project-alpha"))
            db.flush()
            add_chunk(db, "doc-no-job")
            db.commit()
            hits = AuthorizedRetrievalService(db).retrieve("alpha", [0.1] * 1024)
        self.assertEqual({hit.document_id for hit in hits}, {"doc-ready"})

    def test_history_converts_old_citations_without_marking_them_unavailable(self):
        old_citation = {
            "citation_id": "doc-old:revision-old:chunk-old", "document_id": "doc-old",
            "revision_id": "revision-old", "chunk_id": "chunk-old", "ordinal": 0, "start_offset": 0,
            "end_offset": 5, "title": "Old guide", "source_hash": "a" * 64,
            "software": "Revit", "software_version": "2024",
        }
        with self.factory() as db:
            db.add(make_document("doc-old", "project-alpha", "Old guide"))
            db.flush()
            add_job(db, "doc-old")
            add_chunk(db, "doc-old", chunk_id="chunk-old")
            db.add(ChatConversation(id="chat", owner_user_id="alpha", title="Old",
                                    updated_at=datetime.now(timezone.utc)))
            db.flush()
            db.add(ChatTurn(id="turn", conversation_id="chat", ordinal=1, question="Question"))
            db.flush()
            now = datetime.now(timezone.utc)
            db.add(ChatGenerationAttempt(
                id="attempt", turn_id="turn", conversation_id="chat", owner_user_id="alpha",
                request_id="request", request_fingerprint="a" * 64, model_id="model", state="completed",
                answer="Old answer", lease_expires_at=now + timedelta(seconds=60), finished_at=now,
            ))
            db.flush()
            db.add(ChatAttemptSource(attempt_id="attempt", ordinal=1, document_id="doc-old",
                                     chunk_id="chunk-old", citation=old_citation))
            db.commit()
            turn = ConversationService(db).detail("alpha", "chat")["turns"][0]
        self.assertFalse(turn["content_unavailable"])
        self.assertEqual(turn["answer"], "Old answer")
        self.assertEqual(turn["citations"], [{
            "citation_id": "doc-old:chunk-old", "document_id": "doc-old", "chunk_id": "chunk-old",
            "ordinal": 0, "start_offset": 0, "end_offset": 5, "page_start": None, "page_end": None,
            "title": "Old guide", "source_hash": "a" * 64,
        }])


class SingleDocumentMigrationTests(unittest.TestCase):
    """Upgrade 0019 legacy revisions to 0020 and back on a disposable database."""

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
        self.engine = self.fixture.client.app.state.engine
        self.config = Config(str(fixtures.BACKEND / "alembic.ini"))

    def migrate(self, direction: str, revision: str) -> None:
        """Run Alembic only against this test's disposable database."""
        with patch.dict(os.environ, {**fixtures.MIGRATION_ENV, "DATABASE_URL": self.fixture.database_url}):
            getattr(command, direction)(self.config, revision)

    def rows(self, sql: str) -> list[tuple]:
        with self.engine.connect() as db:
            return [tuple(row) for row in db.execute(text(sql))]

    def seed_legacy(self) -> None:
        """Seed a two-revision document, a failed company revision and a revision-less document."""
        vector = "[" + ",".join(["0.1"] * 1024) + "]"
        with self.engine.begin() as db:
            db.execute(text("INSERT INTO documents (id, project_id, scope, title) VALUES "
                            "('d1', 'project-alpha', 'project', 'Two revisions'), "
                            "('d2', NULL, 'company', 'Company'), "
                            "('d3', 'project-alpha', 'project', 'No revision')"))
            for revision, document, number, state, software, created in (
                    ("r1", "d1", 1, "ready", "Revit", "2026-01-01"),
                    ("r2", "d1", 2, "ready", "Revit", "2026-02-01"),
                    ("r3", "d2", 1, "failed", None, "2026-03-01")):
                db.execute(text(
                    "INSERT INTO document_revisions (id, document_id, project_id, revision_number, content_hash,"
                    " blob_uri, mime_type, size_bytes, software, software_version, ingestion_state,"
                    " embedding_model_id, embedding_dimension, uploaded_by_user_id, original_filename,"
                    " upload_request_id, created_at) VALUES (:id, :document, :project, :number, :hash,"
                    " :blob, 'text/plain', 10, :software, :software, :state, 'baai/bge-m3', 1024, 'alpha',"
                    " :filename, :request, :created)"
                ), {"id": revision, "document": document, "project": "project-alpha" if document == "d1" else None,
                    "number": number, "hash": revision * 32, "blob": f"file:///{revision}", "software": software,
                    "state": state, "filename": f"{revision}.txt", "request": f"req-{revision}", "created": created})
                db.execute(text(
                    "INSERT INTO ingestion_jobs (id, document_revision_id, state, error_code) "
                    "VALUES (:id, :revision, :state, :error)"
                ), {"id": f"j-{revision}", "revision": revision,
                    "state": "completed" if state == "ready" else state,
                    "error": "Traceback /srv" if state == "failed" else None})
            for chunk, revision in (("c1", "r1"), ("c2", "r2")):
                db.execute(text(
                    "INSERT INTO document_chunks (id, document_revision_id, document_id, project_id, ordinal, text,"
                    " content_hash, start_offset, end_offset, software, software_version, embedding) VALUES"
                    " (:id, :revision, 'd1', 'project-alpha', 0, :text, :hash, 0, 7, 'Revit', '2024',"
                    " CAST(:vector AS vector))"
                ), {"id": chunk, "revision": revision, "text": f"text {chunk}", "hash": "b" * 64, "vector": vector})
            db.execute(text("INSERT INTO chat_conversations (id, owner_user_id, title) VALUES ('conv', 'alpha', 'C')"))
            db.execute(text("INSERT INTO chat_turns (id, conversation_id, ordinal, question) "
                            "VALUES ('t1', 'conv', 1, 'Q')"))
            db.execute(text(
                "INSERT INTO chat_generation_attempts (id, turn_id, conversation_id, owner_user_id, request_id,"
                " request_fingerprint, model_id, state, lease_expires_at, finished_at) VALUES"
                " ('a1', 't1', 'conv', 'alpha', 'rq', 'fp', 'm', 'completed', now(), now())"))
            db.execute(text(
                "INSERT INTO chat_attempt_sources (attempt_id, ordinal, document_id, revision_id, chunk_id, citation)"
                " VALUES ('a1', 1, 'd1', 'r1', 'c1', '{}'), ('a1', 2, 'd1', 'r2', 'c2', '{}')"))
            db.execute(text(
                "INSERT INTO chat_attempt_context_sources (attempt_id, document_id, revision_id, chunk_id)"
                " VALUES ('a1', 'd1', 'r1', 'c1'), ('a1', 'd1', 'r2', 'c2')"))

    def test_upgrade_splits_revisions_and_round_trips(self):
        self.migrate("downgrade", "0019_document_access_simplify")
        self.seed_legacy()
        self.migrate("upgrade", "head")
        # The latest revision keeps the document ID; an older revision becomes its own document.
        self.assertEqual(self.rows(
            "SELECT id, scope, title, original_filename, blob_uri, content_hash, upload_request_id "
            "FROM documents WHERE id IN ('d1', 'd2', 'd3', 'r1') ORDER BY id"), [
            ("d1", "project", "Two revisions", "r2.txt", "file:///r2", "r2" * 32, "req-r2"),
            ("d2", "company", "Company", "r3.txt", "file:///r3", "r3" * 32, "req-r3"),
            ("r1", "project", "Two revisions", "r1.txt", "file:///r1", "r1" * 32, "req-r1"),
        ])
        self.assertEqual(self.rows("SELECT document_id, state::text, error_code FROM ingestion_jobs "
                                   "WHERE document_id IN ('d1', 'd2', 'r1') ORDER BY document_id"),
                         [("d1", "ready", None), ("d2", "failed", None), ("r1", "ready", None)])
        self.assertEqual(self.rows("SELECT id, document_id, page_start, page_end FROM document_chunks "
                                   "WHERE id IN ('c1', 'c2') ORDER BY id"),
                         [("c1", "r1", None, None), ("c2", "d1", None, None)])
        self.assertEqual(self.rows("SELECT document_id, chunk_id FROM chat_attempt_sources ORDER BY ordinal"),
                         [("r1", "c1"), ("d1", "c2")])
        self.assertEqual(self.rows("SELECT document_id, chunk_id FROM chat_attempt_context_sources "
                                   "ORDER BY chunk_id"), [("r1", "c1"), ("d1", "c2")])
        self.assertNotIn("document_revisions", inspect(self.engine).get_table_names())
        # Every chunk, job and chat source points at an existing document.
        for table in ("document_chunks", "ingestion_jobs", "chat_attempt_sources", "chat_attempt_context_sources"):
            self.assertEqual(self.rows(f"SELECT count(*) FROM {table} t "
                                       "LEFT JOIN documents d ON d.id = t.document_id WHERE d.id IS NULL"), [(0,)])
        self.migrate("downgrade", "0019_document_access_simplify")
        self.assertEqual(self.rows("SELECT id, document_id, revision_number, ingestion_state::text "
                                   "FROM document_revisions WHERE id IN ('d1', 'd2', 'r1') ORDER BY id"),
                         [("d1", "d1", 1, "ready"), ("d2", "d2", 1, "failed"), ("r1", "r1", 1, "ready")])
        self.assertEqual(self.rows("SELECT document_id, revision_id, chunk_id FROM chat_attempt_context_sources "
                                   "ORDER BY chunk_id"), [("r1", "r1", "c1"), ("d1", "d1", "c2")])
        self.migrate("upgrade", "head")
        self.assertEqual(self.rows("SELECT id, document_id FROM document_chunks WHERE id IN ('c1', 'c2') "
                                   "ORDER BY id"), [("c1", "r1"), ("c2", "d1")])


if __name__ == "__main__":
    unittest.main()
