"""BE024-012 / FE024-009: project chat wave (b), browser -> real API -> disposable PostgreSQL."""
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
from uuid import uuid4

from sqlalchemy import select, text
import uvicorn

import test_f005_007_e2e as fixtures
from ruvie.models import AuditEvent, ChatConversation, Document, IngestionJob, Project, User

# Each library holds one marker; the provider prompt shows which libraries a chat used.
ALPHA_TEXT = "ALPHA_WAVE_B_TEXT"
BETA_TEXT = "BETA_WAVE_B_TEXT"
COMPANY_TEXT = "COMPANY_WAVE_B_TEXT"


class ProjectWorkspaceWaveBEndToEndTests(unittest.TestCase):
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
        self.fixture._login("alpha@example.test")
        self.fixture._upload("", "project-alpha", "Alpha guide", ALPHA_TEXT.encode())
        self.fixture._login("beta@example.test")
        self.fixture._upload("", "project-beta", "Beta guide", BETA_TEXT.encode())
        self.fixture.client.cookies.clear()
        with self.factory() as db:
            # Alpha administers projects but is a member of project-alpha only.
            db.get(User, "alpha").system_role = "admin"
            db.commit()
            fixtures.DocumentUploadService(
                db, self.fixture.client.app.state.blob_store, self.fixture.settings.embedding_profile,
            ).upload(fixtures.DocumentUploadRequest(
                "alpha", fixtures.UploadTarget.company(), str(uuid4()), "Company handbook", "handbook.txt",
                COMPANY_TEXT.encode(),
            ))
        while self.fixture._run_worker_once():
            pass

    def test_browser_member_chats_in_project_and_loses_it_after_archive_and_purge(self):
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
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(server.started)
            env = {**os.environ, "RUVIE_E2E_BACKEND_URL": backend_url,
                   "RUVIE_E2E_FRONTEND_PORT": str(frontend_port),
                   "RUVIE_E2E_PASSWORD": fixtures.TEST_PASSWORD}
            try:
                result = subprocess.run([node, "tests/be024-wave-b-e2e.mjs"], cwd=root / "frontend", env=env,
                                        capture_output=True, text=True, encoding="utf-8", errors="replace",
                                        timeout=300)
            except subprocess.TimeoutExpired as error:
                # Show how far the script got; it logs one line per finished step.
                self.fail(f"browser script timed out:\n{error.stdout or ''}\n{error.stderr or ''}")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("BE024 wave (b) E2E:", result.stdout)
            print(result.stdout.strip())
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            backend_socket.close()

        # Retrieval scope, seen by the provider: a project chat gets its project and the
        # company library; a general chat gets the company library only; never project alpha.
        prompts = [json.dumps(messages, ensure_ascii=False) for messages in self.fixture.provider_state.prompts]
        project_prompts = [prompt for prompt in prompts if BETA_TEXT in prompt]
        general_prompts = [prompt for prompt in prompts if BETA_TEXT not in prompt]
        self.assertEqual(len(project_prompts), 2, "beta and the admin each asked once in project-beta")
        self.assertEqual(len(general_prompts), 1, "beta asked once in a general chat")
        for prompt in prompts:
            self.assertIn(COMPANY_TEXT, prompt)
            self.assertNotIn(ALPHA_TEXT, prompt)

        with self.factory() as db:
            project = db.get(Project, "project-beta")
            self.assertIsNotNone(project.archived_at)
            self.assertIsNotNone(project.deleted_at)
            # The two project conversations are gone; beta's general conversation stays.
            remaining = list(db.scalars(select(ChatConversation.project_id).where(ChatConversation.owner_user_id == "beta")))
            self.assertEqual(remaining, [None])
            self.assertEqual(db.scalar(select(ChatConversation.id).where(
                ChatConversation.project_id == "project-beta")), None)
            self.assertEqual(db.scalar(select(Document.id).where(Document.project_id == "project-beta")), None)
            self.assertEqual(db.scalar(text(
                "SELECT count(*) FROM ingestion_jobs j LEFT JOIN documents d ON d.id = j.document_id "
                "WHERE d.id IS NULL")), 0)
            reasons = list(db.scalars(select(AuditEvent.reason).where(
                AuditEvent.project_id == "project-beta", AuditEvent.action == "project.purge")))
            self.assertEqual(reasons, ["purged_documents_1_conversations_2"])
            # Project alpha and the company library are untouched.
            titles = set(db.scalars(select(Document.title).where(Document.project_id.is_(None))))
            self.assertEqual(titles, {"Company handbook"})
            self.assertEqual(db.scalar(select(IngestionJob.id).join(Document).where(
                Document.project_id == "project-alpha")) is not None, True)


if __name__ == "__main__":
    unittest.main()
