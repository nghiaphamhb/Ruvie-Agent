"""F025-006: project document upload, browser -> real API -> worker -> disposable PostgreSQL."""
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import threading
import time
import unittest

from sqlalchemy import func, select
import uvicorn

import test_f005_007_e2e as fixtures
from ruvie.models import AuditEvent, Document, IngestionJob, Project, User

# Each uploaded file carries one marker; the provider prompt shows which documents a chat used.
MARKERS = ("F025_MARKER_TREE", "F025_MARKER_ALL", "F025_MARKER_PAGE")
PROJECT_A = "project-beta"
PROJECT_B = "project-old"


class ProjectUploadEndToEndTests(unittest.TestCase):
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
            # alpha administers; beta is the only member of project A; gamma is an outsider.
            db.get(User, "alpha").system_role = "admin"
            db.add(User(id="gamma", email="gamma@example.test", display_name="Gamma",
                        password_hash=fixtures.hash_password(fixtures.TEST_PASSWORD)))
            db.add(Project(id=PROJECT_B, code="old", name="Old project", archived_at=func.now()))
            db.commit()

    def _drain_worker(self, stop: threading.Event, errors: list) -> None:
        """Process ingestion jobs until the test stops; uploads become ready without a reload."""
        try:
            while not stop.is_set():
                if self.fixture._run_worker_once() is None:
                    time.sleep(0.2)
        except Exception as error:  # Reported by the test, never swallowed.
            errors.append(repr(error))

    def test_browser_admin_uploads_into_project_and_only_members_use_it(self):
        """Production browser build talks to this disposable API; providers stay local fakes."""
        root = Path(__file__).resolve().parents[2]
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
        stop, worker_errors = threading.Event(), []
        worker = threading.Thread(target=self._drain_worker, args=(stop, worker_errors), daemon=True)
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
                   "RUVIE_E2E_MARKERS": ",".join(MARKERS)}
            try:
                result = subprocess.run([node, "tests/f025-project-upload-e2e.mjs"], cwd=root / "frontend", env=env,
                                        capture_output=True, text=True, encoding="utf-8", errors="replace",
                                        timeout=300)
            except subprocess.TimeoutExpired as error:
                # Show how far the script got; it logs one line per finished step.
                self.fail(f"browser script timed out:\n{error.stdout or ''}\n{error.stderr or ''}")
            if result.returncode != 0:
                with self.factory() as db:
                    jobs = [(job.state.value, job.attempt_count, job.error_code)
                            for job in db.scalars(select(IngestionJob))]
                self.fail(f"{result.stdout}{result.stderr}\nworker errors: {worker_errors}\njobs: {jobs}")
            self.assertIn("F025 E2E:", result.stdout)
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
            self.assertEqual(len(documents), 3)
            for document in documents:
                self.assertEqual((document.scope, document.project_id, document.uploaded_by_user_id),
                                 ("project", PROJECT_A, "alpha"))
                self.assertTrue(document.blob_uri.replace("\\", "/").find(f"projects/{PROJECT_A}/documents/") >= 0)
                job = db.scalar(select(IngestionJob).where(IngestionJob.document_id == document.id))
                self.assertEqual(job.state.value, "ready")
            self.assertIsNone(db.scalar(select(Document.id).where(Document.project_id == PROJECT_B)))
            # Archived by the browser while its upload was being sent: refused, nothing stored.
            self.assertIsNotNone(db.get(Project, "project-alpha").archived_at)
            self.assertIsNone(db.scalar(select(Document.id).where(Document.project_id == "project-alpha")))
            audits = list(db.scalars(select(AuditEvent).where(AuditEvent.action == "document.upload")))
            self.assertEqual(len(audits), 3)
            self.assertTrue(all((a.actor_user_id, a.outcome, a.project_id) == ("alpha", "allow", PROJECT_A)
                                for a in audits))

        # Retrieval scope, seen by the provider: the project chat used the project documents;
        # the general chat used none of them.
        prompts = [json.dumps(messages, ensure_ascii=False) for messages in self.fixture.provider_state.prompts]
        project_prompts = [p for p in prompts if any(marker in p for marker in MARKERS)]
        self.assertEqual(len(project_prompts), 1, "only beta's project chat may see the markers")
        self.assertEqual(len(prompts), 2, "beta asked once in the project and once in a general chat")


if __name__ == "__main__":
    unittest.main()
