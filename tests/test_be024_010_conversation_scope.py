"""Verify BE024-010: chat retrieval and reused answers follow the conversation's libraries."""
import unittest
from uuid import uuid4

from sqlalchemy import select, text

import test_f005_007_e2e as fixtures
from ruvie.models import ChatConversation, ChatGenerationAttempt, ChatTurn, DocumentChunk, User
from ruvie.services.chat.conversations import ConversationService
from ruvie.services.documents.retrieval import AuthorizedRetrievalService, AuthorizedScope
from ruvie.services.documents.upload import DocumentUploadRequest, DocumentUploadService, UploadTarget

ORIGIN = fixtures.ORIGIN
# Each secret marks one library; a prompt or response may only contain the allowed ones.
COMPANY, ALPHA, BETA = "COMPANY_SCOPE_TEXT", "ALPHA_SCOPE_TEXT", "BETA_SCOPE_TEXT"


class ConversationScopeTests(unittest.TestCase):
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
            # alpha also joins Beta, so a wrong scope would leak Beta into an Alpha conversation.
            db.execute(text("INSERT INTO memberships (id, user_id, project_id) "
                            "VALUES ('alpha-in-beta', 'alpha', 'project-beta')"))
            db.commit()
        self.documents = {
            COMPANY: self.upload(UploadTarget.company(), COMPANY),
            ALPHA: self.upload(UploadTarget.project("project-alpha"), ALPHA),
            BETA: self.upload(UploadTarget.project("project-beta"), BETA),
        }
        while self.fixture._run_worker_once():
            pass
        self.alpha = self.headers("alpha@example.test")
        self.chief = self.headers("chief@example.test")

    # ----- helpers -----------------------------------------------------------

    def upload(self, target, secret):
        """Store one ready-to-ingest text document through the real upload service."""
        with self.factory() as db:
            view = DocumentUploadService(db, self.client.app.state.blob_store, self.fixture.settings.embedding_profile
                                         ).upload(DocumentUploadRequest("chief", target, str(uuid4()), secret,
                                                                        "guide.txt", secret.encode()))
        return view.document_id

    def headers(self, email):
        csrf, token = self.fixture._login(email)
        self.client.cookies.clear()
        return {"Origin": ORIGIN, "X-CSRF-Token": csrf, "Cookie": "ruvie_session=" + token}

    def conversation(self, owner, project_id):
        conversation_id = str(uuid4())
        with self.factory() as db:
            db.add(ChatConversation(id=conversation_id, owner_user_id=owner, title="Chat", project_id=project_id))
            db.commit()
        return conversation_id

    def chat(self, headers, conversation_id=None, message="Where is the guide?"):
        body = {"request_id": str(uuid4()), "message": message}
        if conversation_id:
            body["conversation_id"] = conversation_id
        return self.client.post("/chat", headers=headers, json=body)

    def retrieved(self, user_id, scope):
        """Document IDs one scoped retrieval returns, using a real chunk vector as the query."""
        with self.factory() as db:
            vector = list(db.scalar(select(DocumentChunk.embedding).limit(1)))
            hits = AuthorizedRetrievalService(db).retrieve(user_id, vector, limit=50, scope=scope)
        return {hit.document_id for hit in hits}

    def set_project(self, project_id, sql):
        with self.factory() as db:
            db.execute(text(f"UPDATE projects SET {sql} WHERE id = :p"), {"p": project_id})
            db.commit()

    def turns(self):
        with self.factory() as db:
            return db.scalar(select(text("count(*)")).select_from(ChatTurn))

    # ----- retrieval scope -----------------------------------------------------

    def test_project_conversation_uses_its_project_and_company_only(self):
        scope = AuthorizedScope.for_conversation("alpha", "project-alpha")
        self.assertEqual(self.retrieved("alpha", scope), {self.documents[COMPANY], self.documents[ALPHA]})
        response = self.chat(self.alpha, self.conversation("alpha", "project-alpha"))
        self.assertEqual(response.status_code, 200, response.text)
        prompt = str(self.fixture.provider_state.prompts[-1])
        self.assertIn(ALPHA, prompt)
        self.assertIn(COMPANY, prompt)
        self.assertNotIn(BETA, prompt)
        self.assertNotIn(self.documents[BETA], response.text)

    def test_general_conversation_uses_company_library_only(self):
        scope = AuthorizedScope.for_conversation("alpha", None)
        self.assertEqual(self.retrieved("alpha", scope), {self.documents[COMPANY]})
        response = self.chat(self.alpha)
        self.assertEqual(response.status_code, 200, response.text)
        prompt = str(self.fixture.provider_state.prompts[-1])
        self.assertIn(COMPANY, prompt)
        self.assertNotIn(ALPHA, prompt)
        self.assertNotIn(BETA, prompt)

    def test_scope_never_widens_read_or_ready_rules(self):
        # Beta (member of project-beta only) cannot gain Alpha documents by scope.
        self.assertEqual(self.retrieved("beta", AuthorizedScope.for_conversation("beta", "project-alpha")),
                         {self.documents[COMPANY]})
        with self.factory() as db:
            db.execute(text("UPDATE ingestion_jobs SET state = 'running' WHERE document_id = :d"),
                       {"d": self.documents[ALPHA]})
            db.commit()
        self.assertEqual(self.retrieved("alpha", AuthorizedScope.for_conversation("alpha", "project-alpha")),
                         {self.documents[COMPANY]})
        with self.assertRaises(ValueError):
            self.retrieved("alpha", AuthorizedScope.for_conversation("beta", "project-beta"))

    def test_document_search_outside_conversations_is_unchanged(self):
        response = self.client.post("/documents/retrieve", headers=self.alpha, json={"query": "guide", "limit": 50})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual({hit["document_id"] for hit in response.json()}, set(self.documents.values()))

    # ----- reused answers --------------------------------------------------------

    def test_earlier_answers_are_reused_only_inside_the_conversation_scope(self):
        with self.factory() as db:
            chunks = dict(db.execute(select(DocumentChunk.document_id, DocumentChunk.id)).all())
        sources = {(document, chunks[document]) for document in self.documents.values()}
        general = self.conversation("alpha", None)
        alpha = self.conversation("alpha", "project-alpha")
        with self.factory() as db:
            service = ConversationService(db)
            self.assertEqual({d for d, _ in service.verified_context_sources("alpha", sources, general)},
                             {self.documents[COMPANY]})
            self.assertEqual({d for d, _ in service.verified_context_sources("alpha", sources, alpha)},
                             {self.documents[COMPANY], self.documents[ALPHA]})

    # ----- per-turn access check ---------------------------------------------------

    def assert_denied(self, response):
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json(), {"detail": {"code": "project_access_required"}})

    def test_removed_member_cannot_send_but_still_reads_history(self):
        conversation = self.conversation("alpha", "project-alpha")
        first = self.chat(self.alpha, conversation)
        self.assertEqual(first.status_code, 200, first.text)
        with self.factory() as db:
            db.execute(text("DELETE FROM memberships WHERE user_id = 'alpha' AND project_id = 'project-alpha'"))
            db.commit()
        before = self.turns()
        self.assert_denied(self.chat(self.alpha, conversation))
        self.assertEqual(self.turns(), before, "a denied turn records nothing")
        history = self.client.get(f"/conversations/{conversation}", headers=self.alpha)
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(len(history.json()["turns"]), 1)

    def test_archived_project_blocks_members_and_administrators(self):
        member = self.conversation("alpha", "project-alpha")
        admin = self.conversation("chief", "project-alpha")
        self.assertEqual(self.chat(self.chief, admin).status_code, 200, "an admin chats without membership")
        self.set_project("project-alpha", "archived_at = now()")
        self.assert_denied(self.chat(self.alpha, member))
        self.assert_denied(self.chat(self.chief, admin))
        self.set_project("project-alpha", "archived_at = NULL")
        self.assertEqual(self.chat(self.alpha, member).status_code, 200)

    def test_retry_is_checked_like_a_new_turn(self):
        conversation = self.conversation("alpha", "project-alpha")
        self.assertEqual(self.chat(self.alpha, conversation).status_code, 200)
        with self.factory() as db:
            turn = db.scalar(select(ChatTurn.id).where(ChatTurn.conversation_id == conversation))
            attempts = db.scalar(select(text("count(*)")).select_from(ChatGenerationAttempt))
        self.set_project("project-alpha", "archived_at = now()")
        retried = self.client.post(f"/conversations/{conversation}/turns/{turn}/retry", headers=self.alpha,
                                   json={"request_id": str(uuid4())})
        self.assert_denied(retried)
        with self.factory() as db:
            self.assertEqual(db.scalar(select(text("count(*)")).select_from(ChatGenerationAttempt)), attempts)


if __name__ == "__main__":
    unittest.main()
