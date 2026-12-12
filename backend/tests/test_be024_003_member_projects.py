"""Verify BE024-003: project list, overview and members for members and administrators."""
import unittest

from sqlalchemy import text

import test_f005_007_e2e as fixtures
from test_be022_001_company_document_scope import insert_document, insert_job
from ruvie.models import Membership, User

NOT_FOUND = {"detail": {"code": "project_not_found"}}


class MemberProjectApiTests(unittest.TestCase):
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
        # "chief" is an administrator with no membership; alpha and beta are plain members.
        with self.factory() as db:
            db.add(User(id="chief", email="chief@example.test", display_name="Chief",
                        password_hash=fixtures.hash_password(fixtures.TEST_PASSWORD), system_role="admin"))
            db.commit()
        self.alpha = self.headers("alpha@example.test")
        self.beta = self.headers("beta@example.test")
        self.chief = self.headers("chief@example.test")

    def headers(self, email):
        _, token = self.fixture._login(email)
        self.client.cookies.clear()
        return {"Cookie": "ruvie_session=" + token}

    def sql(self, statement):
        with self.factory() as db:
            db.execute(text(statement))
            db.commit()

    def get(self, path, headers):
        return self.client.get(path, headers=headers)

    def codes(self, headers):
        response = self.get("/projects", headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return [(item["code"], item["archived"]) for item in response.json()["items"]]

    def test_list_follows_membership_role_and_lifecycle(self):
        self.assertEqual(self.codes(self.alpha), [("alpha", False)])
        self.assertEqual(self.codes(self.chief), [("alpha", False), ("beta", False)])
        self.assertEqual(self.get("/projects", {}).status_code, 401)

        self.sql("UPDATE projects SET archived_at = now() WHERE id = 'project-alpha'")
        self.assertEqual(self.codes(self.alpha), [])
        self.assertEqual(self.codes(self.chief), [("alpha", True), ("beta", False)])

        self.sql("UPDATE projects SET archived_at = now() - interval '1 day', deleted_at = now() "
                 "WHERE id = 'project-beta'")
        self.assertEqual(self.codes(self.beta), [])
        self.assertEqual(self.codes(self.chief), [("alpha", True)])

        # A demoted administrator keeps only their own memberships, read from the database.
        self.sql("UPDATE users SET system_role = 'user' WHERE id = 'chief'")
        self.assertEqual(self.codes(self.chief), [])

    def test_list_items_carry_description_and_readable_counts(self):
        self.sql("UPDATE projects SET description = 'Alpha docs' WHERE id = 'project-alpha'")
        self.sql("INSERT INTO projects (id, code, name) VALUES ('project-empty', 'empty', 'Empty')")
        with self.factory() as db:
            db.add(Membership(id="membership-beta-alpha", user_id="beta", project_id="project-alpha"))
            insert_document(db, "doc-alpha-1", "project", "project-alpha")
            insert_document(db, "doc-alpha-2", "project", "project-alpha", upload_request_id="alpha-2")
            insert_job(db, "doc-alpha-2", "ready")
            insert_document(db, "doc-company", "company", None, upload_request_id="company")
            insert_document(db, "doc-beta", "project", "project-beta", upload_request_id="beta")
            db.commit()

        alpha_item = {"id": "project-alpha", "code": "alpha", "name": "Alpha project", "archived": False,
                      "description": "Alpha docs", "member_count": 2, "document_count": 2}
        # Company documents and other projects' documents are never counted.
        member_view = self.get("/projects", self.alpha)
        self.assertEqual(member_view.status_code, 200, member_view.text)
        self.assertEqual(member_view.json(), {"items": [alpha_item]})

        admin_items = {item["id"]: item for item in self.get("/projects", self.chief).json()["items"]}
        self.assertEqual(admin_items["project-alpha"], alpha_item)
        self.assertEqual((admin_items["project-beta"]["member_count"],
                          admin_items["project-beta"]["document_count"]), (1, 1))
        self.assertEqual((admin_items["project-empty"]["description"], admin_items["project-empty"]["member_count"],
                          admin_items["project-empty"]["document_count"]), ("", 0, 0))

        # An archived project keeps its counts in the administrator's list.
        self.sql("UPDATE projects SET archived_at = now() WHERE id = 'project-alpha'")
        archived = {item["id"]: item for item in self.get("/projects", self.chief).json()["items"]}
        self.assertEqual(archived["project-alpha"], {**alpha_item, "archived": True})

    def test_inactive_user_gets_no_project_counts(self):
        self.sql("UPDATE users SET is_active = false WHERE id = 'alpha'")
        response = self.get("/projects", self.alpha)
        self.assertIn(response.status_code, (200, 401))
        if response.status_code == 200:
            self.assertEqual(response.json(), {"items": []})
        self.assertNotIn("document_count", response.text)

    def test_overview_counts_readable_documents_by_state(self):
        with self.factory() as db:
            db.add(Membership(id="membership-beta-alpha", user_id="beta", project_id="project-alpha"))
            insert_document(db, "doc-pending", "project", "project-alpha")
            for state in ("running", "ready", "failed"):
                insert_document(db, f"doc-{state}", "project", "project-alpha", upload_request_id=state)
                insert_job(db, f"doc-{state}", state)
            insert_document(db, "doc-ready-2", "project", "project-alpha", upload_request_id="ready-2")
            insert_job(db, "doc-ready-2", "ready")
            insert_document(db, "doc-company", "company", None, upload_request_id="company")
            insert_document(db, "doc-beta", "project", "project-beta", upload_request_id="beta")
            db.commit()

        response = self.get("/projects/project-alpha", self.alpha)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json(), {
            "id": "project-alpha", "code": "alpha", "name": "Alpha project", "description": "",
            "archived": False, "member_count": 2,
            "documents": {"pending": 1, "running": 1, "ready": 2, "failed": 1},
        })
        self.assertNotIn("blob", response.text)

        # Missing states are reported as 0; a document without a job counts as pending.
        beta = self.get("/projects/project-beta", self.beta).json()
        self.assertEqual(beta["documents"], {"pending": 1, "running": 0, "ready": 0, "failed": 0})

        self.sql("UPDATE projects SET archived_at = now() WHERE id = 'project-alpha'")
        archived = self.get("/projects/project-alpha", self.chief)
        self.assertEqual((archived.status_code, archived.json()["archived"]), (200, True))

    def test_unreadable_projects_get_the_same_404(self):
        self.sql("UPDATE projects SET archived_at = now() - interval '1 day', deleted_at = now() "
                 "WHERE id = 'project-beta'")
        self.sql("INSERT INTO projects (id, code, name, archived_at) VALUES ('project-old', 'old', 'Old', now())")
        self.sql("INSERT INTO memberships (id, user_id, project_id) VALUES ('m-old', 'alpha', 'project-old')")
        cases = [
            (self.alpha, "project-missing"),   # does not exist
            (self.beta, "project-alpha"),      # not a member
            (self.alpha, "project-old"),       # member of an archived project
            (self.beta, "project-beta"),       # member of a purged project
            (self.chief, "project-beta"),      # administrator, purged project
            (self.alpha, "x" * 500),           # unusual identifier
        ]
        for headers, project_id in cases:
            for suffix in ("", "/members"):
                with self.subTest(project_id=project_id[:20], suffix=suffix):
                    response = self.get(f"/projects/{project_id}{suffix}", headers)
                    self.assertEqual((response.status_code, response.json()), (404, NOT_FOUND))
        self.assertEqual(self.get("/projects/project-alpha", {}).status_code, 401)

    def test_members_show_email_only_to_administrators(self):
        with self.factory() as db:
            db.add(Membership(id="membership-beta-alpha", user_id="beta", project_id="project-alpha"))
            db.commit()
        member_view = self.get("/projects/project-alpha/members", self.alpha)
        self.assertEqual(member_view.status_code, 200, member_view.text)
        self.assertEqual(member_view.headers["cache-control"], "no-store")
        self.assertEqual(member_view.json(), {"items": [
            {"id": "alpha", "display_name": "Alpha"}, {"id": "beta", "display_name": "Beta"}]})
        self.assertNotIn("@example.test", member_view.text)

        admin_view = self.get("/projects/project-alpha/members", self.chief).json()
        self.assertEqual(admin_view, {"items": [
            {"id": "alpha", "display_name": "Alpha", "email": "alpha@example.test"},
            {"id": "beta", "display_name": "Beta", "email": "beta@example.test"}]})

        # Demotion takes effect on the next request: the email disappears.
        self.sql("UPDATE users SET system_role = 'user' WHERE id = 'chief'")
        self.sql("INSERT INTO memberships (id, user_id, project_id) VALUES ('m-chief', 'chief', 'project-alpha')")
        self.assertNotIn("email", self.get("/projects/project-alpha/members", self.chief).text)


if __name__ == "__main__":
    unittest.main()
