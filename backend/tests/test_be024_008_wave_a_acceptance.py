"""BE024-008 (AC-10): no wave (a) response leaks storage, provider data or a member's email."""
import unittest

from sqlalchemy import text

import test_f005_007_e2e as fixtures
from ruvie.models import User

# Any URI (blob://, file://, s3://, provider http(s)://) or internal field name is a leak.
FORBIDDEN = ("://", "blob_uri", "embedding_model_id", "content_hash", "password", "api_key")


class WaveAResponseLeakTests(unittest.TestCase):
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
        factory = self.client.app.state.session_factory
        with factory() as db:
            db.add(User(id="chief", email="chief@example.test", display_name="Chief",
                        password_hash=fixtures.hash_password(fixtures.TEST_PASSWORD), system_role="admin"))
            db.commit()
        # Real project uploads (blob on disk, job, chunks) and one company document row.
        self.fixture._login("alpha@example.test")
        self.alpha_doc = self.fixture._upload("", "project-alpha", "Alpha guide", b"ALPHA_TEXT").json()["document_id"]
        self.fixture._login("beta@example.test")
        self.beta_doc = self.fixture._upload("", "project-beta", "Beta guide", b"BETA_TEXT").json()["document_id"]
        self.client.cookies.clear()
        while self.fixture._run_worker_once():
            pass
        with factory() as db:
            db.execute(text(
                "INSERT INTO documents (id, scope, title, original_filename, mime_type, size_bytes, content_hash, "
                "blob_uri, uploaded_by_user_id, embedding_model_id) VALUES ('c1', 'company', 'Handbook', 'h.txt', "
                "'text/plain', 1, :hash, 'blob://private/company', 'chief', :model)"
            ), {"hash": "b" * 64, "model": self.fixture.settings.embedding_profile.model_id})
            db.execute(text("UPDATE projects SET archived_at = now() WHERE id = 'project-beta'"))
            db.commit()
        self.model_id = self.fixture.settings.embedding_profile.model_id
        self.member = self.headers("alpha@example.test")
        self.admin = self.headers("chief@example.test")

    def headers(self, email):
        csrf, token = self.fixture._login(email)
        self.client.cookies.clear()
        return {"Origin": fixtures.ORIGIN, "X-CSRF-Token": csrf, "Cookie": "ruvie_session=" + token}

    def assert_clean(self, response, *, email_allowed):
        """Check one response body for leaks; return True when it carries an email."""
        self.assertLess(response.status_code, 300, response.text)
        body = response.text
        for marker in FORBIDDEN + (self.model_id,):
            self.assertNotIn(marker, body)
        has_email = "@example.test" in body
        if not email_allowed:
            self.assertFalse(has_email, "member response exposes an email")
        return has_email

    def test_member_responses_have_no_storage_provider_or_email_data(self):
        urls = [
            "/projects", "/projects/project-alpha", "/projects/project-alpha/members",
            "/documents", "/documents?library=company", "/documents?library=project&project_id=project-alpha",
            # The status route serves company documents only (BE022); project ones get 404.
            "/documents/c1/status",
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assert_clean(self.client.get(url, headers=self.member), email_allowed=False)

    def test_admin_responses_expose_email_only_in_member_lists(self):
        created = self.client.post("/admin/projects", headers=self.admin,
                                   json={"code": "gamma", "name": "Gamma", "description": "New"})
        self.assertEqual(created.status_code, 201, created.text)
        responses = {
            "create": created,
            "update": self.client.patch("/admin/projects/project-alpha", headers=self.admin,
                                        json={"description": "Updated"}),
            "admin list": self.client.get("/admin/projects", headers=self.admin),
            "admin archived": self.client.get("/admin/projects?state=archived", headers=self.admin),
            "projects": self.client.get("/projects", headers=self.admin),
            "overview": self.client.get("/projects/project-beta", headers=self.admin),
            "documents": self.client.get("/documents", headers=self.admin),
            "archived library": self.client.get("/documents?library=project&project_id=project-beta",
                                                headers=self.admin),
            "status": self.client.get("/documents/c1/status", headers=self.admin),
        }
        for name, response in responses.items():
            with self.subTest(name=name):
                self.assertFalse(self.assert_clean(response, email_allowed=True), f"{name} exposes an email")
        for url in ("/admin/projects/project-alpha/members", "/projects/project-alpha/members"):
            with self.subTest(url=url):
                self.assertTrue(self.assert_clean(self.client.get(url, headers=self.admin), email_allowed=True))

    def test_unreadable_project_404_is_identical_and_not_cached(self):
        bodies = set()
        for url in ("/projects/project-beta", "/projects/project-beta/members",
                    "/projects/project-missing", "/projects/project-missing/members"):
            with self.subTest(url=url):
                response = self.client.get(url, headers=self.member)
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.headers["cache-control"], "no-store")
                bodies.add(response.text)
        self.assertEqual(bodies, {'{"detail":{"code":"project_not_found"}}'})


if __name__ == "__main__":
    unittest.main()
