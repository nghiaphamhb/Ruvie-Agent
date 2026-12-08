"""BE022-007: company library UI -> real API -> worker -> disposable PostgreSQL."""
from dataclasses import replace
import os
from pathlib import Path
import shutil
import socket
import subprocess
from tempfile import TemporaryDirectory
import threading
import time
import unittest

from sqlalchemy import select, text
import uvicorn

import test_f005_007_e2e as fixtures
from ruvie.models import AuditEvent, Document, DocumentChunk, IngestionJob


class CompanyDocumentsEndToEndTests(unittest.TestCase):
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
            db.execute(text("UPDATE users SET system_role = 'admin' WHERE id = 'alpha'"))
            db.commit()

    def _worker_after_signal(self, signal: Path, stop: threading.Event, errors: list) -> None:
        """Wait until the browser asks for processing, then drain the job queue."""
        while not stop.is_set() and not signal.exists():
            time.sleep(0.1)
        try:
            while not stop.is_set():
                if self.fixture._run_worker_once() is None:
                    time.sleep(0.2)
        except Exception as error:  # Reported by the test, never swallowed.
            errors.append(repr(error))

    def test_browser_admin_uploads_and_users_see_ready_company_document(self):
        """Production browser build talks to this disposable API; providers stay local fakes."""
        root = Path(__file__).resolve().parents[1]
        node = shutil.which("node")
        if not node or not os.environ.get("RUVIE_PLAYWRIGHT_PATH") or not (root / "frontend/dist/index.html").is_file():
            self.skipTest("Build frontend and configure Playwright/browser; see README")
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            frontend_port = reserved.getsockname()[1]
        origin = f"http://127.0.0.1:{frontend_port}"
        self.fixture.client.app.state.settings = replace(self.fixture.settings, auth_allowed_origins=(origin,))
        backend_socket = socket.socket()
        backend_socket.bind(("127.0.0.1", 0))
        backend_url = f"http://127.0.0.1:{backend_socket.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(self.fixture.client.app, lifespan="off", log_level="warning", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [backend_socket]}, daemon=True)
        signals = TemporaryDirectory()
        self.addCleanup(signals.cleanup)
        signal = Path(signals.name) / "run-worker"
        stop, worker_errors = threading.Event(), []
        worker = threading.Thread(target=self._worker_after_signal, args=(signal, stop, worker_errors), daemon=True)
        thread.start()
        worker.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(server.started)
            env = {**os.environ, "RUVIE_E2E_BACKEND_URL": backend_url,
                   "RUVIE_E2E_FRONTEND_PORT": str(frontend_port),
                   "RUVIE_E2E_PASSWORD": fixtures.TEST_PASSWORD,
                   "RUVIE_E2E_WORKER_SIGNAL": str(signal)}
            result = subprocess.run([node, "tests/be022-company-documents-e2e.mjs"], cwd=root / "frontend", env=env,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("BE022 E2E:", result.stdout)
            print(result.stdout.strip())
        finally:
            stop.set()
            worker.join(timeout=30)
            server.should_exit = True
            thread.join(timeout=10)
            backend_socket.close()
        self.assertEqual(worker_errors, [])
        with self.factory() as db:
            documents = list(db.scalars(select(Document)))
            self.assertEqual([(d.scope, d.project_id) for d in documents], [("company", None)])
            job = db.scalar(select(IngestionJob).where(IngestionJob.document_id == documents[0].id))
            self.assertEqual((job.state.value, documents[0].uploaded_by_user_id), ("ready", "alpha"))
            self.assertTrue(db.scalar(select(DocumentChunk.id).where(DocumentChunk.document_id == documents[0].id)))
            audit = db.scalar(select(AuditEvent).where(AuditEvent.action == "document.upload"))
            self.assertEqual((audit.actor_user_id, audit.outcome, audit.project_id), ("alpha", "allow", None))


if __name__ == "__main__":
    unittest.main()
