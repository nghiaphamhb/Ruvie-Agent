"""Verify F027 documents with the real browser, API, worker and disposable PostgreSQL."""

from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
from tempfile import TemporaryDirectory
import threading
import time
import unittest

from docx import Document as WordDocument
from pptx import Presentation
from pptx.util import Inches
from sqlalchemy import func, select
import uvicorn

import test_f005_007_e2e as fixtures
from ruvie.models import BlobDeletion, Document, DocumentChunk, IngestionJob, User
from ruvie.services.documents.formats import DOCX_MIME_TYPE, PPTX_MIME_TYPE

PROJECT_ID = "project-beta"
FORMATS = (("docx", DOCX_MIME_TYPE), ("pptx", PPTX_MIME_TYPE), ("csv", "text/csv"))


class DocumentsEndToEndTests(unittest.TestCase):
    """Exercise viewing, upload validation and admin deletion across both libraries."""

    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[2]
        if (not shutil.which("node") or not os.environ.get("RUVIE_PLAYWRIGHT_PATH")
                or not (root / "frontend/dist/index.html").is_file()):
            raise unittest.SkipTest("Build frontend and configure Playwright/browser; see README")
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
            db.get(User, "alpha").system_role = "admin"
            db.commit()

    def _write_documents(self, directory: Path) -> None:
        """Create Office and UTF-8 fixtures for the browser's real file chooser."""
        document = WordDocument()
        document.add_paragraph("F027 Word guide: install the company application.")
        document.save(directory / "guide.docx")
        presentation = Presentation()
        for number in (1, 2):
            slide = presentation.slides.add_slide(presentation.slide_layouts[6])
            textbox = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(1))
            textbox.text_frame.text = f"F027 slide {number}: application setup instructions."
        presentation.save(directory / "guide.pptx")
        (directory / "guide.csv").write_bytes(b"name,count\nWidget,12\nGadget,7\n")
        (directory / "unsupported.docm").write_bytes(b"F027 unsupported macro extension")

    def _drain_worker(self, stop: threading.Event, errors: list) -> None:
        """Process ingestion jobs with the fixture's fake embedding provider until stopped."""
        try:
            while not stop.is_set():
                if self.fixture._run_worker_once() is None:
                    stop.wait(0.2)
        except Exception as error:
            errors.append(repr(error))

    def test_browser_uploads_views_and_deletes_documents(self):
        """Verify UI behavior and persisted deletion without application database access."""
        root = Path(__file__).resolve().parents[2]
        with TemporaryDirectory() as directory:
            files = Path(directory)
            self._write_documents(files)
            result_path = files / "browser-result.json"
            with socket.socket() as reserved:
                reserved.bind(("127.0.0.1", 0))
                frontend_port = reserved.getsockname()[1]
            origin = f"http://127.0.0.1:{frontend_port}"
            self.fixture.client.app.state.settings = replace(
                self.fixture.settings, auth_allowed_origins=(origin,)
            )
            backend_socket = socket.socket()
            backend_socket.bind(("127.0.0.1", 0))
            backend_url = f"http://127.0.0.1:{backend_socket.getsockname()[1]}"
            server = uvicorn.Server(uvicorn.Config(
                self.fixture.client.app, lifespan="off", log_level="warning", access_log=False
            ))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [backend_socket]}, daemon=True)
            stop, worker_errors = threading.Event(), []
            worker = threading.Thread(target=self._drain_worker, args=(stop, worker_errors), daemon=True)
            thread.start()
            worker.start()
            try:
                deadline = time.monotonic() + 10
                while not server.started and thread.is_alive() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(server.started)
                env = {
                    **os.environ,
                    "RUVIE_E2E_BACKEND_URL": backend_url,
                    "RUVIE_E2E_FRONTEND_PORT": str(frontend_port),
                    "RUVIE_E2E_PASSWORD": fixtures.TEST_PASSWORD,
                    "RUVIE_E2E_FILES_DIR": str(files),
                    "RUVIE_E2E_RESULT_PATH": str(result_path),
                }
                try:
                    result = subprocess.run(
                        [shutil.which("node"), "tests/f027-documents-e2e.mjs"],
                        cwd=root / "frontend", env=env, capture_output=True, text=True,
                        encoding="utf-8", errors="replace", timeout=360,
                    )
                except subprocess.TimeoutExpired as error:
                    self.fail(f"browser script timed out:\n{error.stdout or ''}\n{error.stderr or ''}")
                if result.returncode != 0:
                    with self.factory() as db:
                        jobs = [(job.document_id, job.state.value, job.error_code)
                                for job in db.scalars(select(IngestionJob))]
                    self.fail(f"{result.stdout}{result.stderr}\nworker errors: {worker_errors}\njobs: {jobs}")
                self.assertIn("F027 E2E:", result.stdout)
                print(result.stdout.strip())
            finally:
                stop.set()
                worker.join(timeout=30)
                server.should_exit = True
                thread.join(timeout=10)
                backend_socket.close()
            self.assertFalse(worker.is_alive(), "ingestion worker did not stop")
            self.assertEqual(worker_errors, [])
            receipts = json.loads(result_path.read_text(encoding="utf-8"))
            deleted_id = receipts["deletedDocumentId"]
            self.assertEqual(deleted_id, receipts["project"][0]["document_id"])
            self.assertEqual(len({item["document_id"] for scope in ("company", "project")
                                  for item in receipts[scope]}), 6)
            with self.factory() as db:
                self.assertIsNone(db.get(Document, deleted_id))
                for model in (IngestionJob, DocumentChunk):
                    self.assertEqual(db.scalar(select(func.count()).select_from(model).where(
                        model.document_id == deleted_id)), 0)
                expected_uri = (Path(self.fixture.blob_directory.name) / "projects" / PROJECT_ID
                                / "documents" / f"{deleted_id}.docx").resolve().as_uri()
                deletions = list(db.scalars(select(BlobDeletion)))
                self.assertEqual([item.blob_uri for item in deletions], [expected_uri])
                self.assertEqual(self.fixture.client.app.state.blob_store.get(expected_uri),
                                 (files / "guide.docx").read_bytes())
                self.assertEqual(db.scalar(select(func.count()).select_from(Document)), 5)
                self.assertEqual(db.scalar(select(func.count()).select_from(IngestionJob)), 5)
                for scope in ("company", "project"):
                    self.assertEqual(len(receipts[scope]), 3)
                    for receipt, (extension, mime) in zip(receipts[scope], FORMATS, strict=True):
                        document_id = receipt["document_id"]
                        if document_id == deleted_id:
                            continue
                        document = db.get(Document, document_id)
                        self.assertIsNotNone(document)
                        self.assertEqual((document.scope, document.project_id, document.mime_type,
                                          document.uploaded_by_user_id),
                                         (scope, PROJECT_ID if scope == "project" else None, mime, "alpha"))
                        self.assertEqual(self.fixture.client.app.state.blob_store.get(document.blob_uri),
                                         (files / f"guide.{extension}").read_bytes())
                        job = db.scalar(select(IngestionJob).where(IngestionJob.document_id == document_id))
                        self.assertEqual((job.state.value, job.error_code, job.attempt_count), ("ready", None, 1))
                        chunks = list(db.scalars(select(DocumentChunk).where(
                            DocumentChunk.document_id == document_id).order_by(DocumentChunk.ordinal)))
                        self.assertTrue(chunks)
                        if extension == "pptx":
                            self.assertEqual((chunks[0].page_start, chunks[-1].page_end), (1, 2))


if __name__ == "__main__":
    unittest.main()
