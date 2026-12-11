"""Verify BE024-006: GET /documents?library=… lists readable documents of every library."""
import unittest

from sqlalchemy import text

import test_f005_007_e2e as fixtures
from test_be022_001_company_document_scope import insert_job
from ruvie.models import User

NOT_FOUND = {"detail": {"code": "project_not_found"}}
INVALID = {"detail": {"code": "validation_error"}}

# (document ID, scope, project, title, minutes before now); newest first by ID order below.
DOCUMENTS = (
    ("c1", "company", None, "Company handbook", 1),
    ("a1", "project", "project-alpha", "Alpha plan 50%", 2),
    ("b1", "project", "project-beta", "Beta plan", 3),
    ("c2", "company", None, "Company policy", 4),
    ("a2", "project", "project-alpha", "Alpha drawings", 5),
)


class DocumentLibraryApiTests(unittest.TestCase):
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
            for document_id, scope, project_id, title, minutes in DOCUMENTS:
                db.execute(text(
                    "INSERT INTO documents (id, scope, project_id, title, original_filename, mime_type, "
                    "size_bytes, content_hash, blob_uri, uploaded_by_user_id, embedding_model_id, created_at) "
                    "VALUES (:id, :scope, :project_id, :title, 'f.txt', 'text/plain', 1, :hash, "
                    "'blob://private/secret', 'alpha', 'model', now() - make_interval(mins => :minutes))"
                ), {"id": document_id, "scope": scope, "project_id": project_id, "title": title,
                    "hash": "a" * 64, "minutes": minutes})
            insert_job(db, "a1", "ready")
            insert_job(db, "c1", "failed", "parse_failed")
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

    def page(self, headers, **params):
        response = self.client.get("/documents", headers=headers, params=params)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("blob://", response.text)
        return response.json()

    def ids(self, headers, **params):
        return [item["document_id"] for item in self.page(headers, **params)["items"]]

    def test_all_lists_only_readable_documents_with_their_library(self):
        self.assertEqual(self.ids(self.alpha), ["c1", "a1", "c2", "a2"])
        self.assertEqual(self.ids(self.beta), ["c1", "b1", "c2"])
        self.assertEqual(self.ids(self.chief), ["c1", "a1", "b1", "c2", "a2"])
        self.assertEqual(self.ids(self.alpha, library="all"), ["c1", "a1", "c2", "a2"])

        items = {item["document_id"]: item for item in self.page(self.alpha)["items"]}
        self.assertEqual(items["c1"]["library"], {"type": "company", "project": None})
        self.assertEqual(items["a1"]["library"], {"type": "project", "project": {
            "id": "project-alpha", "code": "alpha", "name": "Alpha project", "archived": False}})
        self.assertEqual((items["a1"]["status"], items["c1"]["status"], items["c1"]["error_code"]),
                         ("ready", "failed", "parse_failed"))
        self.assertEqual(items["a1"]["uploader"], {"id": "alpha", "display_name": "Alpha"})
        self.assertNotIn("project_id", items["a1"])
        self.assertEqual(self.client.get("/documents").status_code, 401)

    def test_company_and_project_libraries(self):
        self.assertEqual(self.ids(self.alpha, library="company"), ["c1", "c2"])
        self.assertEqual(self.ids(self.alpha, library="project", project_id="project-alpha"), ["a1", "a2"])
        self.assertEqual(self.ids(self.chief, library="project", project_id="project-beta"), ["b1"])
        response = self.client.get("/documents", headers=self.alpha,
                                   params={"library": "project", "project_id": "project-beta"})
        self.assertEqual((response.status_code, response.json()), (404, NOT_FOUND))
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_archived_project_is_hidden_from_members_but_listed_for_admins(self):
        self.sql("UPDATE projects SET archived_at = now() WHERE id = 'project-alpha'")
        self.assertEqual(self.ids(self.alpha), ["c1", "c2"])
        response = self.client.get("/documents", headers=self.alpha,
                                   params={"library": "project", "project_id": "project-alpha"})
        self.assertEqual((response.status_code, response.json()), (404, NOT_FOUND))
        admin = self.page(self.chief, library="project", project_id="project-alpha")["items"]
        self.assertEqual([item["document_id"] for item in admin], ["a1", "a2"])
        self.assertTrue(all(item["library"]["project"]["archived"] for item in admin))

    def test_unreadable_projects_get_the_same_404(self):
        self.sql("UPDATE projects SET archived_at = now() - interval '1 day', deleted_at = now() "
                 "WHERE id = 'project-beta'")
        for headers, project_id in ((self.alpha, "project-missing"), (self.alpha, "project-beta"),
                                    (self.chief, "project-beta"), (self.alpha, "x" * 500)):
            with self.subTest(project_id=project_id[:20]):
                response = self.client.get("/documents", headers=headers,
                                           params={"library": "project", "project_id": project_id})
                self.assertEqual((response.status_code, response.json()), (404, NOT_FOUND))

    def test_invalid_parameters_are_rejected(self):
        cases = (
            {"library": "project"},
            {"library": "all", "project_id": "project-alpha"},
            {"library": "company", "project_id": "project-alpha"},
            {"library": "shared"},
            {"limit": 0}, {"limit": 21}, {"limit": "x"},
            {"status": "done"},
            {"cursor": "not-a-cursor"},
            {"query": "q" * 501},
        )
        for params in cases:
            with self.subTest(params=params):
                response = self.client.get("/documents", headers=self.alpha, params=params)
                self.assertEqual((response.status_code, response.json()), (422, INVALID))

    def test_cursor_pages_query_and_status(self):
        collected, cursor = [], None
        while True:
            page = self.page(self.chief, limit=2, **({"cursor": cursor} if cursor else {}))
            self.assertLessEqual(len(page["items"]), 2)
            collected += [item["document_id"] for item in page["items"]]
            cursor = page["next_cursor"]
            if cursor is None:
                break
        self.assertEqual(collected, ["c1", "a1", "b1", "c2", "a2"])

        self.assertEqual(self.ids(self.alpha, query="PLAN"), ["a1"])
        self.assertEqual(self.ids(self.alpha, query="50%"), ["a1"])
        self.assertEqual(self.ids(self.alpha, status="ready"), ["a1"])
        self.assertEqual(self.ids(self.alpha, status="pending"), ["c2", "a2"])
        self.assertEqual(self.ids(self.alpha, library="project", project_id="project-alpha", status="pending"),
                         ["a2"])

    def test_old_company_route_is_removed(self):
        # FE024-001 removed GET /documents/company; "company" is not a document ID either.
        response = self.client.get("/documents/company", headers=self.alpha)
        self.assertEqual(response.status_code, 404, response.text)
        self.assertNotIn("c1", response.text)


if __name__ == "__main__":
    unittest.main()
