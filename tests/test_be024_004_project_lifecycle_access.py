"""Verify BE024-004: reading and chat rules follow the project lifecycle."""
import unittest
from uuid import uuid4

from sqlalchemy import select, text

import test_f005_007_e2e as fixtures
from ruvie.models import ChatConversation, Document, DocumentChunk, User
from ruvie.services.chat.conversations import ConversationService
from ruvie.services.documents.access import DocumentAccessService

SECRET = "LIFECYCLE_PRIVATE_GUIDE"


class ProjectLifecycleAccessTests(unittest.TestCase):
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
            db.add(User(id="chief", email="chief@example.test", display_name="Chief",
                        password_hash=fixtures.hash_password(fixtures.TEST_PASSWORD), system_role="admin"))
            db.commit()
        # A ready project document for alpha's project, ingested by the real worker.
        csrf, _ = self.fixture._login("alpha@example.test")
        uploaded = self.fixture._upload(csrf, "project-alpha", "Lifecycle guide", SECRET.encode())
        self.assertEqual(uploaded.status_code, 202, uploaded.text)
        self.fixture._run_worker_once()
        self.document = uploaded.json()["document_id"]
        with self.factory() as db:
            self.chunk = db.scalar(select(DocumentChunk.id).where(DocumentChunk.document_id == self.document))
        self.assertIsNotNone(self.chunk)
        self.alpha = self.headers("alpha@example.test")
        self.chief = self.headers("chief@example.test")

    def headers(self, email):
        csrf, token = self.fixture._login(email)
        self.client.cookies.clear()
        return {"Origin": fixtures.ORIGIN, "X-CSRF-Token": csrf, "Cookie": "ruvie_session=" + token}

    def set_archived(self, archived):
        value = "now()" if archived else "NULL"
        with self.factory() as db:
            db.execute(text(f"UPDATE projects SET archived_at = {value} WHERE id = 'project-alpha'"))
            db.commit()

    def content_status(self, headers):
        return self.client.get(f"/documents/{self.document}/content", headers=headers).status_code

    def retrieved_documents(self, headers):
        response = self.client.post("/documents/retrieve", headers=headers, json={"query": SECRET})
        self.assertEqual(response.status_code, 200, response.text)
        return {hit["document_id"] for hit in response.json()}

    def project_conversation(self, user_id):
        """Create an empty conversation of project-alpha (BE024-010 scopes chat to it)."""
        conversation_id = str(uuid4())
        with self.factory() as db:
            db.add(ChatConversation(id=conversation_id, owner_user_id=user_id, title="Chat",
                                    project_id="project-alpha"))
            db.commit()
        return conversation_id

    def usable_in_chat(self, user_id):
        conversation_id = self.project_conversation(user_id)
        with self.factory() as db:
            source = (self.document, self.chunk)
            return ConversationService(db).verified_context_sources(
                user_id, {source}, conversation_id) == {source}

    def statements(self, user_id):
        with self.factory() as db:
            readable = set(db.scalars(DocumentAccessService.readable_documents_statement(db, user_id)
                                      .with_only_columns(Document.id)))
            chat = set(db.scalars(DocumentAccessService.chat_documents_statement(db, user_id)
                                  .with_only_columns(Document.id)))
        return readable, chat

    def test_member_loses_read_and_chat_on_archive_and_regains_on_restore(self):
        self.assertEqual(self.content_status(self.alpha), 200)
        self.assertIn(self.document, self.retrieved_documents(self.alpha))
        self.assertTrue(self.usable_in_chat("alpha"))

        self.set_archived(True)
        self.assertEqual(self.content_status(self.alpha), 404)
        self.assertNotIn(self.document, self.retrieved_documents(self.alpha))
        self.assertFalse(self.usable_in_chat("alpha"))
        with self.factory() as db:
            self.assertFalse(DocumentAccessService.can_read_document(db, "alpha", self.document))

        self.set_archived(False)
        self.assertEqual(self.content_status(self.alpha), 200)
        self.assertIn(self.document, self.retrieved_documents(self.alpha))
        self.assertTrue(self.usable_in_chat("alpha"))

    def test_admin_reads_archived_documents_but_never_uses_them_in_chat(self):
        self.assertIn(self.document, self.retrieved_documents(self.chief))
        self.set_archived(True)
        self.assertEqual(self.content_status(self.chief), 200)
        self.assertNotIn(self.document, self.retrieved_documents(self.chief))
        self.assertFalse(self.usable_in_chat("chief"))

    def test_company_documents_are_unaffected_and_chat_is_a_subset_of_read(self):
        with self.factory() as db:
            db.execute(text(
                "INSERT INTO documents (id, scope, project_id, title, original_filename, mime_type, size_bytes, "
                "content_hash, blob_uri, embedding_model_id) VALUES ('company-doc', 'company', NULL, 'Policy', "
                "'p.txt', 'text/plain', 1, :hash, 'blob://private', 'model')"), {"hash": "c" * 64})
            db.commit()
        self.set_archived(True)
        for user_id in ("alpha", "beta", "chief"):
            readable, chat = self.statements(user_id)
            with self.subTest(user=user_id):
                self.assertLessEqual(chat, readable)
                self.assertIn("company-doc", chat)
                self.assertNotIn(self.document, chat)
        self.assertIn(self.document, self.statements("chief")[0])
        self.assertNotIn(self.document, self.statements("alpha")[0])

    def test_member_history_hides_answers_from_archived_sources(self):
        conversation = self.project_conversation("alpha")
        answer = self.client.post("/chat", headers=self.alpha, json={
            "request_id": str(uuid4()), "message": SECRET, "conversation_id": conversation})
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertIn("event: completed", answer.text)

        def turn():
            with self.factory() as db:
                return ConversationService(db).detail("alpha", conversation)["turns"][0]

        self.assertFalse(turn()["content_unavailable"])
        self.assertTrue(turn()["citations"])
        self.set_archived(True)
        hidden = turn()
        self.assertTrue(hidden["content_unavailable"])
        self.assertEqual((hidden["answer"], hidden["citations"]), ("", []))
        self.assertEqual(hidden["question"], SECRET)
        self.set_archived(False)
        self.assertFalse(turn()["content_unavailable"])


if __name__ == "__main__":
    unittest.main()
