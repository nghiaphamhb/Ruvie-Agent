"""Verify BE024-011: create project conversations, filter history and return the project."""
import json
import unittest
from uuid import uuid4

from sqlalchemy import func, select, text

import test_f005_007_e2e as fixtures
from ruvie.models import ChatConversation, ChatTurn, User

ORIGIN = fixtures.ORIGIN
SECRET = "PROJECT_CONVERSATION_GUIDE"


def accepted(response):
    """Return the data of the SSE ``accepted`` event."""
    for block in response.text.split("\n\n"):
        if block.startswith("event: accepted"):
            return json.loads(block.split("data: ", 1)[1])
    raise AssertionError(response.text)


class ProjectConversationTests(unittest.TestCase):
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
        csrf, _ = self.fixture._login("alpha@example.test")
        uploaded = self.fixture._upload(csrf, "project-alpha", "Alpha guide", SECRET.encode())
        self.assertEqual(uploaded.status_code, 202, uploaded.text)
        self.fixture._run_worker_once()
        self.document = uploaded.json()["document_id"]
        self.alpha = self.headers("alpha@example.test")
        self.beta = self.headers("beta@example.test")
        self.chief = self.headers("chief@example.test")

    # ----- helpers -----------------------------------------------------------

    def headers(self, email):
        csrf, token = self.fixture._login(email)
        self.client.cookies.clear()
        return {"Origin": ORIGIN, "X-CSRF-Token": csrf, "Cookie": "ruvie_session=" + token}

    def chat(self, headers, request_id=None, **body):
        return self.client.post("/chat", headers=headers, json={
            "request_id": request_id or str(uuid4()), "message": SECRET, **body})

    def counts(self):
        with self.factory() as db:
            return (db.scalar(select(func.count()).select_from(ChatConversation)),
                    db.scalar(select(func.count()).select_from(ChatTurn)))

    def set_archived(self, archived):
        with self.factory() as db:
            db.execute(text("UPDATE projects SET archived_at = {} WHERE id = 'project-alpha'".format(
                "now()" if archived else "NULL")))
            db.commit()

    def listed(self, headers, **query):
        response = self.client.get("/conversations", headers=headers, params=query)
        self.assertEqual(response.status_code, 200, response.text)
        return {item["id"]: item["project"] for item in response.json()["items"]}

    def assert_error(self, response, status, code):
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.json(), {"detail": {"code": code}})

    # ----- create --------------------------------------------------------------

    def test_member_creates_a_project_conversation_whose_first_turn_uses_the_project(self):
        response = self.chat(self.alpha, project_id="project-alpha")
        self.assertEqual(response.status_code, 200, response.text)
        conversation = accepted(response)["conversation_id"]
        with self.factory() as db:
            self.assertEqual(db.get(ChatConversation, conversation).project_id, "project-alpha")
        self.assertIn(self.document, response.text)
        self.assertIn(SECRET, str(self.fixture.provider_state.prompts[-1]))
        # Without project_id the new conversation stays general (company library only).
        general = self.chat(self.alpha)
        with self.factory() as db:
            self.assertIsNone(db.get(ChatConversation, accepted(general)["conversation_id"]).project_id)
        self.assertNotIn(self.document, general.text)

    def test_unreadable_or_archived_projects_are_refused_before_anything_is_recorded(self):
        before = self.counts()
        self.assert_error(self.chat(self.beta, project_id="project-alpha"), 404, "project_not_found")
        self.assert_error(self.chat(self.alpha, project_id="no-such-project"), 404, "project_not_found")
        self.set_archived(True)
        self.assert_error(self.chat(self.alpha, project_id="project-alpha"), 404, "project_not_found")
        self.assert_error(self.chat(self.chief, project_id="project-alpha"), 409, "project_archived")
        self.assertEqual(self.counts(), before)
        self.set_archived(False)
        self.assertEqual(self.chat(self.chief, project_id="project-alpha").status_code, 200,
                         "an administrator starts a conversation without membership")

    def test_project_cannot_be_given_for_an_existing_conversation(self):
        conversation = accepted(self.chat(self.alpha, project_id="project-alpha"))["conversation_id"]
        response = self.chat(self.alpha, conversation_id=conversation, project_id="project-beta")
        self.assert_error(response, 422, "invalid_chat_request")
        for invalid in ("", "x" * 37):
            with self.subTest(project_id=invalid):
                self.assert_error(self.chat(self.alpha, project_id=invalid), 422, "invalid_chat_request")

    def test_same_request_id_with_another_project_is_a_conflict(self):
        with self.factory() as db:
            db.execute(text("INSERT INTO memberships (id, user_id, project_id) "
                            "VALUES ('alpha-in-beta', 'alpha', 'project-beta')"))
            db.commit()
        request_id = str(uuid4())
        self.assertEqual(self.chat(self.alpha, request_id, project_id="project-alpha").status_code, 200)
        before = self.counts()
        self.assert_error(self.chat(self.alpha, request_id, project_id="project-beta"), 409, "request_conflict")
        self.assert_error(self.chat(self.alpha, request_id), 409, "request_conflict")
        self.assertEqual(self.counts(), before)

    # ----- list, detail, rename ---------------------------------------------------

    def test_history_filters_by_project_and_returns_the_project(self):
        project = accepted(self.chat(self.alpha, project_id="project-alpha"))["conversation_id"]
        general = accepted(self.chat(self.alpha))["conversation_id"]
        with self.factory() as db:
            name = db.scalar(text("SELECT name FROM projects WHERE id = 'project-alpha'"))
        alpha_project = {"id": "project-alpha", "name": name, "archived": False}
        self.assertEqual(self.listed(self.alpha), {project: alpha_project, general: None})
        self.assertEqual(self.listed(self.alpha, project_id="project-alpha"), {project: alpha_project})
        self.assertEqual(self.listed(self.alpha, project_id="project-beta"), {})
        self.assertEqual(self.listed(self.beta, project_id="project-alpha"), {}, "only the caller's history")
        detail = self.client.get(f"/conversations/{project}", headers=self.alpha)
        self.assertEqual(detail.json()["conversation"]["project"], alpha_project)
        renamed = self.client.patch(f"/conversations/{project}", headers=self.alpha,
                                    json={"title": "Renamed", "expected_version": 1})
        self.assertEqual(renamed.status_code, 200, renamed.text)
        self.assertEqual(renamed.json()["project"], alpha_project)
        self.assertEqual(self.client.get(f"/conversations/{general}", headers=self.alpha)
                         .json()["conversation"]["project"], None)

    def test_history_filters_general_conversations_and_marks_them(self):
        project = accepted(self.chat(self.alpha, project_id="project-alpha"))["conversation_id"]
        general = accepted(self.chat(self.alpha))["conversation_id"]
        accepted(self.chat(self.beta))
        response = self.client.get("/conversations", headers=self.alpha)
        flags = {item["id"]: item["general"] for item in response.json()["items"]}
        self.assertEqual(flags, {project: False, general: True})
        # Only the caller's general conversations; never another user's.
        self.assertEqual(self.listed(self.alpha, scope="general"), {general: None})
        detail = self.client.get(f"/conversations/{general}", headers=self.alpha)
        self.assertIs(detail.json()["conversation"]["general"], True)
        # A project conversation whose project is hidden is still not general.
        self.set_archived(True)
        hidden = {item["id"]: item for item in self.client.get(
            "/conversations", headers=self.alpha).json()["items"]}
        self.assertEqual((hidden[project]["project"], hidden[project]["general"]), (None, False))
        self.assertEqual(self.listed(self.alpha, scope="general"), {general: None})
        for query, code in (({"scope": "project"}, "invalid_chat_request"),
                            ({"scope": ""}, "invalid_chat_request"),
                            ({"scope": "general", "project_id": "project-alpha"}, "invalid_filter")):
            with self.subTest(query=query):
                response = self.client.get("/conversations", headers=self.alpha, params=query)
                self.assert_error(response, 422, code)

    def test_project_is_null_once_the_owner_can_no_longer_open_it(self):
        member = accepted(self.chat(self.alpha, project_id="project-alpha"))["conversation_id"]
        admin = accepted(self.chat(self.chief, project_id="project-alpha"))["conversation_id"]
        self.set_archived(True)
        # The filter still finds the member's own conversation; only the project is hidden.
        self.assertEqual(self.listed(self.alpha, project_id="project-alpha"), {member: None})
        self.assertEqual(self.client.get(f"/conversations/{member}", headers=self.alpha)
                         .json()["conversation"]["project"], None)
        self.assertTrue(self.listed(self.chief)[admin]["archived"])
        self.set_archived(False)
        with self.factory() as db:
            db.execute(text("DELETE FROM memberships WHERE user_id = 'alpha' AND project_id = 'project-alpha'"))
            db.commit()
        self.assertEqual(self.listed(self.alpha), {member: None})

    def test_invalid_filter_is_rejected(self):
        response = self.client.get("/conversations", headers=self.alpha, params={"project_id": "x" * 37})
        self.assert_error(response, 422, "invalid_chat_request")


if __name__ == "__main__":
    unittest.main()
