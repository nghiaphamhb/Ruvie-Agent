"""BE024-012: project workspace wave (b) acceptance through the real chat and admin routes.

AC-10: chat and history responses leak no storage, provider data or email.
AC-09: purge after real project chats removes documents, jobs, chunks and conversations,
queues blobs for the worker, keeps the project row and the audit trail.
"""
import json
from pathlib import Path
import unittest
from urllib.parse import unquote, urlparse
from uuid import uuid4

from sqlalchemy import select, text

import test_f005_007_e2e as fixtures
from ruvie.models import Document, User
from ruvie.services.documents.blob_deletion import BlobDeletionWorker

ORIGIN = fixtures.ORIGIN
# Any URI (blob://, file://, provider http(s)://) or internal field name is a leak.
FORBIDDEN = ("://", "blob_uri", "embedding_model_id", "content_hash", "password", "api_key",
             "e2e-llm-key", "fake-chat-model")
# Every table that holds one conversation's rows, keyed by conversation id.
CONVERSATION_TABLES = ("chat_turns", "chat_generation_attempts", "chat_context_checkpoints")


def accepted(response):
    """Return the data of the SSE ``accepted`` event."""
    for block in response.text.split("\n\n"):
        if block.startswith("event: accepted"):
            return json.loads(block.split("data: ", 1)[1])
    raise AssertionError(response.text)


def blob_path(uri):
    """Return the local file behind a ``file://`` blob URI (test-only)."""
    path = unquote(urlparse(uri).path)
    return Path(path[1:] if path[:1] == "/" and path[2:3] == ":" else path)


class WaveBAcceptanceTests(unittest.TestCase):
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
        with self.factory() as db:
            # chief: active administrator, member of no project.
            db.add(User(id="chief", email="chief@example.test", display_name="Chief",
                        password_hash=fixtures.hash_password(fixtures.TEST_PASSWORD), system_role="admin"))
            db.commit()
        self.fixture._login("alpha@example.test")
        self.alpha_doc = self.fixture._upload("", "project-alpha", "Alpha guide", b"ALPHA_WAVE_B").json()["document_id"]
        self.fixture._login("beta@example.test")
        self.beta_doc = self.fixture._upload("", "project-beta", "Beta guide", b"BETA_WAVE_B").json()["document_id"]
        self.client.cookies.clear()
        while self.fixture._run_worker_once():
            pass
        self.embedding_model = self.fixture.settings.embedding_profile.model_id
        self.alpha = self.headers("alpha@example.test")
        self.chief = self.headers("chief@example.test")

    # ----- helpers -----------------------------------------------------------

    def headers(self, email):
        csrf, token = self.fixture._login(email)
        self.client.cookies.clear()
        return {"Origin": ORIGIN, "X-CSRF-Token": csrf, "Cookie": "ruvie_session=" + token}

    def chat(self, headers, **body):
        """Run one chat turn and return the finished SSE response."""
        response = self.client.post("/chat", headers=headers, json={
            "request_id": str(uuid4()), "message": "What does the guide say?", **body})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("event: completed", response.text)
        return response

    def assert_clean(self, response):
        """Fail when a response carries storage, provider or email data."""
        self.assertLess(response.status_code, 300, response.text)
        for marker in FORBIDDEN + (self.embedding_model, "@example.test"):
            self.assertNotIn(marker, response.text)

    def count(self, sql, **params):
        with self.factory() as db:
            return db.scalar(text(sql), params)

    # ----- AC-10 -------------------------------------------------------------

    def test_chat_and_history_responses_leak_nothing(self):
        for name, headers, project, document in (("member", self.alpha, "project-alpha", self.alpha_doc),
                                                 ("admin", self.chief, "project-beta", self.beta_doc)):
            with self.subTest(caller=name):
                started = self.chat(headers, project_id=project)
                conversation = accepted(started)["conversation_id"]
                general = self.chat(headers)
                detail = self.client.get(f"/conversations/{conversation}", headers=headers)
                version = detail.json()["conversation"]["version"]
                responses = {
                    "project chat": started,
                    "follow-up": self.chat(headers, conversation_id=conversation),
                    "general chat": general,
                    "list": self.client.get("/conversations", headers=headers),
                    "filtered list": self.client.get("/conversations", headers=headers,
                                                     params={"project_id": project}),
                    "detail": detail,
                    "rename": self.client.patch(f"/conversations/{conversation}", headers=headers,
                                                json={"title": "Renamed", "expected_version": version}),
                }
                for label, response in responses.items():
                    with self.subTest(route=label):
                        self.assert_clean(response)
                # The conversation names its project and cites only that project's document.
                self.assertEqual(detail.json()["conversation"]["project"]["id"], project)
                cited = {c["document_id"] for turn in detail.json()["turns"] for c in turn["citations"]}
                self.assertEqual(cited, {document})

    # ----- AC-09 -------------------------------------------------------------

    def test_purge_after_real_chats_removes_project_data_and_keeps_the_audit(self):
        member_chat = accepted(self.chat(self.alpha, project_id="project-alpha"))["conversation_id"]
        admin_chat = accepted(self.chat(self.chief, project_id="project-alpha"))["conversation_id"]
        general_chat = accepted(self.chat(self.alpha))["conversation_id"]
        beta_chat = accepted(self.chat(self.chief, project_id="project-beta"))["conversation_id"]
        with self.factory() as db:
            uri = db.get(Document, self.alpha_doc).blob_uri
        self.assertTrue(blob_path(uri).exists())

        purge = "/admin/projects/project-alpha/purge"
        refused = self.client.post(purge, headers=self.chief, json={"confirm_code": "alpha"})
        self.assertEqual((refused.status_code, refused.json()), (409, {"detail": {"code": "project_not_archived"}}))
        self.assertEqual(self.client.post("/admin/projects/project-alpha/archive", headers=self.chief).status_code, 200)
        wrong = self.client.post(purge, headers=self.chief, json={"confirm_code": "ALPHA"})
        self.assertEqual((wrong.status_code, wrong.json()), (422, {"detail": {"code": "confirm_code_mismatch"}}))
        self.assertEqual(self.count("SELECT count(*) FROM chat_conversations WHERE project_id = 'project-alpha'"), 2)
        self.assertEqual(self.client.post(purge, headers=self.chief, json={"confirm_code": "alpha"}).status_code, 202)

        # Conversations of the project and every row under them are gone; others stay.
        remaining = self.count("SELECT string_agg(id, ',' ORDER BY id) FROM chat_conversations")
        self.assertEqual(set(remaining.split(",")), {general_chat, beta_chat})
        for gone in (member_chat, admin_chat):
            for table in CONVERSATION_TABLES:
                with self.subTest(conversation=gone, table=table):
                    self.assertEqual(self.count(f"SELECT count(*) FROM {table} WHERE conversation_id = :c", c=gone), 0)
            self.assertEqual(self.client.get(f"/conversations/{gone}", headers=self.alpha).status_code, 404)
        # Documents, jobs and chunks of the project are gone; the row stays, marked deleted.
        self.assertEqual(self.count("SELECT count(*) FROM documents WHERE project_id = 'project-alpha'"), 0)
        self.assertEqual(self.count("SELECT count(*) FROM ingestion_jobs WHERE document_id = :d", d=self.alpha_doc), 0)
        self.assertEqual(self.count("SELECT count(*) FROM document_chunks WHERE document_id = :d", d=self.alpha_doc), 0)
        self.assertEqual(self.count("SELECT count(*) FROM memberships WHERE project_id = 'project-alpha'"), 0)
        self.assertEqual(self.count("SELECT deleted_at IS NOT NULL AND archived_at IS NOT NULL "
                                    "FROM projects WHERE id = 'project-alpha'"), True)
        # The blob is queued, and the worker removes the file.
        self.assertEqual(self.count("SELECT count(*) FROM blob_deletions WHERE blob_uri = :u", u=uri), 1)
        while True:
            with self.factory() as db:
                if BlobDeletionWorker(db, self.client.app.state.blob_store).run_next() is None:
                    break
        self.assertFalse(blob_path(uri).exists())
        self.assertEqual(self.count("SELECT count(*) FROM blob_deletions"), 0)
        # The audit trail is intact: earlier upload and retrieval events stay next to archive and purge.
        actions = self.count(
            "SELECT string_agg(DISTINCT action, ',' ORDER BY action) FROM audit_events WHERE project_id = 'project-alpha'")
        self.assertEqual(actions, "document.retrieve,document.upload,project.archive,project.purge")
        self.assertEqual(self.count("SELECT reason FROM audit_events WHERE action = 'project.purge'"),
                         "purged_documents_1_conversations_2")
        # Project beta is untouched.
        self.assertEqual(self.count("SELECT count(*) FROM documents WHERE id = :d", d=self.beta_doc), 1)


if __name__ == "__main__":
    unittest.main()
