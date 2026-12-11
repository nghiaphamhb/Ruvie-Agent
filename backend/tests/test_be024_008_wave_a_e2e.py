"""BE024-008 / FE024-006: project workspace wave (a), browser -> real API -> disposable PostgreSQL."""
from dataclasses import replace
import os
from pathlib import Path
import shutil
import socket
import subprocess
import threading
import time
import unittest

from sqlalchemy import select
import uvicorn

import test_f005_007_e2e as fixtures
from ruvie.models import AuditEvent, Document, Membership, Project, User


class ProjectWorkspaceWaveAEndToEndTests(unittest.TestCase):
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
        # Beta's project gets one ready document; project uploads have no UI before F025.
        self.fixture._login("beta@example.test")
        self.fixture._upload("", "project-beta", "Beta guide", b"BETA_WAVE_A_TEXT")
        self.fixture.client.cookies.clear()
        while self.fixture._run_worker_once():
            pass
        with self.factory() as db:
            # Alpha administers projects but is a member of project-alpha only.
            db.get(User, "alpha").system_role = "admin"
            db.commit()

    def test_browser_admin_manages_project_and_member_loses_access(self):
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
            result = subprocess.run([node, "tests/be024-wave-a-e2e.mjs"], cwd=root / "frontend", env=env,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("BE024 wave (a) E2E:", result.stdout)
            print(result.stdout.strip())
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            backend_socket.close()

        with self.factory() as db:
            project = db.scalar(select(Project).where(Project.code == "wave-a"))
            # Purge keeps the row for audit_events.project_id (RESTRICT) and marks it deleted.
            self.assertIsNotNone(project.archived_at)
            self.assertIsNotNone(project.deleted_at)
            self.assertEqual(db.scalar(select(Membership.id).where(Membership.project_id == project.id)), None)
            self.assertEqual(db.scalar(select(Document.id).where(Document.project_id == project.id)), None)
            actions = sorted(db.scalars(select(AuditEvent.action).where(
                AuditEvent.project_id == project.id, AuditEvent.actor_user_id == "alpha")))
            self.assertEqual(actions, ["project.archive", "project.create", "project.member.add", "project.purge"])
            # Other projects and their documents are untouched.
            beta_docs = list(db.scalars(select(Document.title).where(Document.project_id == "project-beta")))
            self.assertEqual(beta_docs, ["Beta guide"])


if __name__ == "__main__":
    unittest.main()
