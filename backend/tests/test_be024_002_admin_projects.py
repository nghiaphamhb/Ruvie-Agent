"""Verify BE024-002: admin project and membership API on a disposable PostgreSQL database."""
import unittest
from unittest.mock import patch

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

import test_f005_007_e2e as fixtures
from test_be022_001_company_document_scope import insert_document
from ruvie.contracts.projects import CreateProjectRequest
from ruvie.models import User
from ruvie.services.projects import AdminProjectService, ProjectError


ORIGIN = fixtures.ORIGIN


class AdminProjectApiTests(unittest.TestCase):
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
            db.get(User, "alpha").system_role = "admin"
            db.commit()
        self.admin = self.headers("alpha@example.test")
        self.user = self.headers("beta@example.test")

    # ----- helpers -----------------------------------------------------------

    def headers(self, email):
        """Log in and return explicit Origin, CSRF and cookie headers for that account."""
        csrf, token = self.fixture._login(email)
        self.client.cookies.clear()
        return {"Origin": ORIGIN, "X-CSRF-Token": csrf, "Cookie": "ruvie_session=" + token}

    def create(self, code, name, description="", expected=201):
        response = self.client.post("/admin/projects", headers=self.admin,
                                    json={"code": code, "name": name, "description": description})
        self.assertEqual(response.status_code, expected, response.text)
        return response.json()

    def assert_error(self, response, status_code, code):
        self.assertEqual(response.status_code, status_code, response.text)
        self.assertEqual(response.json(), {"detail": {"code": code}})
        self.assertEqual(response.headers["cache-control"], "no-store")

    def sql(self, statement, **params):
        with self.factory() as db:
            result = db.execute(text(statement), params)
            rows = result.all() if result.returns_rows else None
            db.commit()
            return rows

    def audit_count(self, action):
        return self.sql("SELECT count(*) FROM audit_events WHERE action = :action", action=action)[0][0]

    def list_all(self, **params):
        response = self.client.get("/admin/projects", headers=self.admin, params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    # ----- security ----------------------------------------------------------

    def test_routes_require_origin_session_csrf_and_admin(self):
        no_origin = {key: value for key, value in self.admin.items() if key != "Origin"}
        self.assert_error(self.client.post("/admin/projects", headers=no_origin,
                                           json={"code": "x", "name": "X"}), 403, "origin_not_allowed")
        self.assert_error(self.client.post("/admin/projects", headers={"Origin": ORIGIN},
                                           json={"code": "x", "name": "X"}), 401, "authentication_required")
        self.assert_error(self.client.get("/admin/projects"), 401, "authentication_required")
        bad_csrf = {**self.admin, "X-CSRF-Token": "wrong"}
        self.assert_error(self.client.post("/admin/projects", headers=bad_csrf,
                                           json={"code": "x", "name": "X"}), 403, "csrf_invalid")
        for method, path in (("GET", "/admin/projects"), ("POST", "/admin/projects"),
                             ("PATCH", "/admin/projects/project-beta"),
                             ("POST", "/admin/projects/project-beta/archive"),
                             ("GET", "/admin/projects/project-beta/members"),
                             ("POST", "/admin/projects/project-beta/members"),
                             ("DELETE", "/admin/projects/project-beta/members/beta")):
            body = {"user_id": "beta"} if path.endswith("members") and method == "POST" else {}
            response = self.client.request(method, path, headers=self.user,
                                           json=body if method != "GET" else None)
            self.assert_error(response, 403, "admin_required")
        self.assertEqual(self.sql("SELECT count(*) FROM projects")[0][0], 2)

    # ----- create ------------------------------------------------------------

    def test_create_validates_and_returns_admin_project(self):
        cases = [
            ({"code": "bad code", "name": "N"}, 422, "code_invalid"),
            ({"code": "", "name": "N"}, 422, "code_invalid"),
            ({"code": "x" * 101, "name": "N"}, 422, "code_invalid"),
            ({"name": "N"}, 422, "code_invalid"),
            ({"code": "ok", "name": "   "}, 422, "name_required"),
            ({"code": "ok"}, 422, "name_required"),
            ({"code": "ok", "name": "n" * 256}, 422, "name_too_long"),
            ({"code": "ok", "name": "N", "description": "d" * 1001}, 422, "description_too_long"),
            ({"code": "ok", "name": "N", "owner": "x"}, 422, "validation_error"),
            ({"code": 5, "name": "N"}, 422, "validation_error"),
            ({"code": "ALPHA", "name": "Other"}, 409, "project_code_taken"),
            ({"code": "other", "name": "Alpha project"}, 409, "project_name_taken"),
        ]
        for body, status_code, code in cases:
            with self.subTest(body=body):
                self.assert_error(self.client.post("/admin/projects", headers=self.admin, json=body),
                                  status_code, code)
        self.assertEqual(self.audit_count("project.create"), 0)

        project = self.create("  Site-01_a ", "  Site one ", "  Plans  ")
        self.assertEqual({key: project[key] for key in ("code", "name", "description", "archived_at",
                                                         "member_count", "document_count")},
                         {"code": "Site-01_a", "name": "Site one", "description": "Plans",
                          "archived_at": None, "member_count": 0, "document_count": 0})
        self.assertTrue(project["id"] and project["created_at"])
        self.assertEqual(self.sql("SELECT action, resource_type, resource_id, project_id, actor_user_id "
                                  "FROM audit_events WHERE action = 'project.create'"),
                         [("project.create", "project", project["id"], project["id"], "alpha")])
        self.create("x" * 100, "n" * 255, "d" * 1000)

    def test_lost_unique_race_maps_to_conflict_code(self):
        """A concurrent create passes the precheck; the database key must still give 409."""
        with self.factory() as db:
            service = AdminProjectService(db)
            real_scalar = db.scalar

            def scalar_without_prechecks(statement, *args, **kwargs):
                # Pretend the duplicate row did not exist yet when the precheck ran.
                sql = str(statement)
                if "lower(projects.code)" in sql or "projects.name =" in sql:
                    return None
                return real_scalar(statement, *args, **kwargs)

            db.scalar = scalar_without_prechecks
            with self.assertRaises(ProjectError) as raised:
                service.create("alpha", CreateProjectRequest(code="ALPHA", name="Fresh"))
            self.assertEqual(raised.exception.code, "project_code_taken")
            with self.assertRaises(ProjectError) as raised:
                service.create("alpha", CreateProjectRequest(code="fresh", name="Alpha project"))
            self.assertEqual(raised.exception.code, "project_name_taken")
        self.assertEqual(self.sql("SELECT count(*) FROM projects")[0][0], 2)
        self.assertEqual(self.audit_count("project.create"), 0)

    # ----- list --------------------------------------------------------------

    def test_list_orders_by_name_pages_filters_and_hides_purged(self):
        for code, name in (("c3", "Gamma"), ("c4", "Delta"), ("c5", "Epsilon 50%")):
            self.create(code, name)
        self.sql("UPDATE projects SET archived_at = now() WHERE code = 'c3'")
        self.sql("UPDATE projects SET archived_at = now() - interval '1 day', deleted_at = now() "
                 "WHERE code = 'c4'")

        names, cursor = [], None
        while True:
            page = self.list_all(limit=2, **({"cursor": cursor} if cursor else {}))
            self.assertLessEqual(len(page["items"]), 2)
            names += [item["name"] for item in page["items"]]
            cursor = page["next_cursor"]
            if cursor is None:
                break
        self.assertEqual(names, ["Alpha project", "Beta project", "Epsilon 50%", "Gamma"])
        self.assertEqual([i["name"] for i in self.list_all(state="active")["items"]],
                         ["Alpha project", "Beta project", "Epsilon 50%"])
        self.assertEqual([i["name"] for i in self.list_all(state="archived")["items"]], ["Gamma"])
        self.assertEqual([i["code"] for i in self.list_all(query="BET")["items"]], ["beta"])
        self.assertEqual([i["code"] for i in self.list_all(query="50%")["items"]], ["c5"])
        self.assertEqual(self.list_all(query="%")["items"][0]["code"], "c5")
        alpha = self.list_all(query="alpha")["items"][0]
        self.assertEqual((alpha["member_count"], alpha["document_count"]), (1, 0))

        for params in ({"state": "deleted"}, {"limit": 0}, {"limit": 101}, {"limit": "x"},
                       {"cursor": "not-a-cursor"}, {"query": "q" * 256}):
            with self.subTest(params=params):
                self.assert_error(self.client.get("/admin/projects", headers=self.admin, params=params),
                                  422, "validation_error")

    def test_counts_include_members_and_documents(self):
        with self.factory() as db:
            insert_document(db, "doc-1", "project", "project-alpha")
            insert_document(db, "doc-2", "project", "project-alpha", upload_request_id="r2")
            insert_document(db, "doc-company", "company", None)
            db.commit()
        alpha = self.list_all(query="alpha")["items"][0]
        self.assertEqual((alpha["member_count"], alpha["document_count"]), (1, 2))

    # ----- update ------------------------------------------------------------

    def test_update_changes_name_and_description_only(self):
        path = "/admin/projects/project-alpha"
        self.assert_error(self.client.patch(path, headers=self.admin, json={"code": "new"}), 422, "code_immutable")
        self.assert_error(self.client.patch(path, headers=self.admin, json={"name": " "}), 422, "name_required")
        self.assert_error(self.client.patch(path, headers=self.admin, json={"name": None}), 422, "name_required")
        self.assert_error(self.client.patch(path, headers=self.admin, json={"name": "Beta project"}),
                          409, "project_name_taken")
        self.assert_error(self.client.patch("/admin/projects/missing", headers=self.admin, json={}),
                          404, "project_not_found")

        same = self.client.patch(path, headers=self.admin, json={"name": "Alpha project"})
        self.assertEqual(same.status_code, 200, same.text)
        self.assertEqual(self.client.patch(path, headers=self.admin, json={}).status_code, 200)
        self.assertEqual(self.audit_count("project.update"), 0)

        changed = self.client.patch(path, headers=self.admin, json={"name": " Alpha renamed ", "description": "D"})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual((changed.json()["name"], changed.json()["description"], changed.json()["code"]),
                         ("Alpha renamed", "D", "alpha"))
        cleared = self.client.patch(path, headers=self.admin, json={"description": None})
        self.assertEqual(cleared.json()["description"], "")
        self.assertEqual(self.sql("SELECT reason FROM audit_events WHERE action = 'project.update' "
                                  "ORDER BY created_at, id"),
                         [("changed_name_description",), ("changed_description",)])

        self.sql("UPDATE projects SET archived_at = now() WHERE id = 'project-alpha'")
        self.assert_error(self.client.patch(path, headers=self.admin, json={"description": "x"}),
                          409, "project_archived")

    # ----- archive / restore -------------------------------------------------

    def test_archive_and_restore_are_repeatable_and_audited_once(self):
        for _ in range(2):
            archived = self.client.post("/admin/projects/project-alpha/archive", headers=self.admin)
            self.assertEqual(archived.status_code, 200, archived.text)
            self.assertIsNotNone(archived.json()["archived_at"])
        for _ in range(2):
            restored = self.client.post("/admin/projects/project-alpha/restore", headers=self.admin)
            self.assertEqual(restored.status_code, 200, restored.text)
            self.assertIsNone(restored.json()["archived_at"])
        self.assertEqual((self.audit_count("project.archive"), self.audit_count("project.restore")), (1, 1))

        self.sql("UPDATE projects SET archived_at = now() - interval '1 day', deleted_at = now() "
                 "WHERE id = 'project-beta'")
        for action in ("archive", "restore"):
            self.assert_error(self.client.post(f"/admin/projects/project-beta/{action}", headers=self.admin),
                              404, "project_not_found")
        self.assert_error(self.client.get("/admin/projects/project-beta/members", headers=self.admin),
                          404, "project_not_found")

    # ----- members -----------------------------------------------------------

    def test_members_add_list_remove(self):
        with self.factory() as db:
            db.add(User(id="gamma", email="gamma@example.test", display_name="Gamma",
                        password_hash="x", is_active=False))
            db.commit()
        path = "/admin/projects/project-alpha/members"
        members = self.client.get(path, headers=self.admin)
        self.assertEqual(members.status_code, 200, members.text)
        self.assertEqual([(m["id"], m["email"], m["is_active"]) for m in members.json()["items"]],
                         [("alpha", "alpha@example.test", True)])

        added = self.client.post(path, headers=self.admin, json={"user_id": "beta"})
        self.assertEqual(added.status_code, 201, added.text)
        self.assertEqual((added.json()["id"], added.json()["display_name"]), ("beta", "Beta"))
        again = self.client.post(path, headers=self.admin, json={"user_id": "beta"})
        self.assertEqual(again.status_code, 200, again.text)
        disabled = self.client.post(path, headers=self.admin, json={"user_id": "gamma"})
        self.assertEqual((disabled.status_code, disabled.json()["is_active"]), (201, False))
        self.assert_error(self.client.post(path, headers=self.admin, json={"user_id": "missing"}),
                          404, "account_not_found")
        self.assert_error(self.client.post(path, headers=self.admin, json={}), 422, "validation_error")
        self.assert_error(self.client.post("/admin/projects/missing/members", headers=self.admin,
                                           json={"user_id": "beta"}), 404, "project_not_found")
        self.assertEqual(self.sql("SELECT count(*) FROM memberships WHERE project_id = 'project-alpha'")[0][0], 3)
        self.assertEqual(self.audit_count("project.member.add"), 2)

        for _ in range(2):
            removed = self.client.delete(f"{path}/beta", headers=self.admin)
            self.assertEqual(removed.status_code, 204, removed.text)
            self.assertEqual(removed.headers["cache-control"], "no-store")
        self.assertEqual(self.audit_count("project.member.remove"), 1)
        self.assertEqual(self.sql("SELECT resource_type, resource_id, project_id FROM audit_events "
                                  "WHERE action = 'project.member.remove'"),
                         [("user", "beta", "project-alpha")])
        self.assertEqual([m["id"] for m in self.client.get(path, headers=self.admin).json()["items"]],
                         ["alpha", "gamma"])

        self.sql("UPDATE projects SET archived_at = now() WHERE id = 'project-alpha'")
        self.assert_error(self.client.post(path, headers=self.admin, json={"user_id": "beta"}),
                          409, "project_archived")
        self.assert_error(self.client.delete(f"{path}/gamma", headers=self.admin), 409, "project_archived")
        self.assertEqual(self.client.get(path, headers=self.admin).status_code, 200)

    # ----- failures ----------------------------------------------------------

    def test_unexpected_failure_is_redacted(self):
        with patch("sqlalchemy.orm.Session.commit", side_effect=SQLAlchemyError("private-db-error")):
            response = self.client.post("/admin/projects", headers=self.admin, json={"code": "z", "name": "Z"})
        self.assert_error(response, 500, "project_update_failed")
        self.assertNotIn("private", response.text)
        self.assertEqual(self.sql("SELECT count(*) FROM projects WHERE code = 'z'")[0][0], 0)


if __name__ == "__main__":
    unittest.main()
