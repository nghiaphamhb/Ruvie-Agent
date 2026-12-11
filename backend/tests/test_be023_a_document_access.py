"""Verify BE023 A migration, immutable content and database-backed document access."""

import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

import test_f005_007_e2e as fixtures
from test_be022_001_company_document_scope import insert_chunk, insert_document, insert_job
from ruvie.models import Document, Membership, User
from ruvie.services.documents.access import DocumentAccessService
from ruvie.services.documents.retrieval import AuthorizedRetrievalService

PREVIOUS = "0018_company_document_scope"
CURRENT = "0019_document_access_simplify"
ROLE_CODES = {"BIM_CAD_SPECIALIST", "DEVELOPER", "IT_SUPPORT"}
QUERY = [0.1] * 1024


class DocumentAccessMigrationSqlTests(unittest.TestCase):
    def test_offline_upgrade_and_downgrade(self):
        environment = {**os.environ, **fixtures.MIGRATION_ENV,
                       "DATABASE_URL": "postgresql+psycopg://offline:offline@localhost/offline",
                       "PYTHONDONTWRITEBYTECODE": "1"}
        outputs = {}
        for direction, revisions in (("upgrade", f"{PREVIOUS}:{CURRENT}"),
                                     ("downgrade", f"{CURRENT}:{PREVIOUS}")):
            with self.subTest(direction=direction):
                result = subprocess.run(
                    [sys.executable, "-B", "-m", "alembic", "-c", "backend/alembic.ini",
                     direction, revisions, "--sql"], cwd=fixtures.ROOT, env=environment,
                    capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                outputs[direction] = " ".join(result.stdout.split())
        self.assertIn("DROP TYPE role_code", outputs["upgrade"])
        self.assertIn("ADD CONSTRAINT fk_documents_project_id", outputs["upgrade"])
        self.assertIn("ON DELETE RESTRICT", outputs["upgrade"])
        self.assertIn("DROP CONSTRAINT fk_documents_project_id", outputs["downgrade"])
        self.assertIn("CREATE TYPE role_code", outputs["downgrade"])
        self.assertIn("ON DELETE CASCADE", outputs["downgrade"])


class DocumentAccessPostgresTests(unittest.TestCase):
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
        self.engine = self.fixture.client.app.state.engine
        self.config = Config(str(fixtures.BACKEND / "alembic.ini"))
        with self.factory() as db:
            db.add_all([
                User(id="outsider", email="outsider@example.test", display_name="Outsider"),
                User(id="administrator", email="administrator@example.test", display_name="Admin",
                     system_role="admin"),
            ])
            db.commit()
            for document_id, scope, project_id in (
                ("company", "company", None),
                ("alpha-doc", "project", "project-alpha"),
                ("beta-doc", "project", "project-beta"),
            ):
                insert_document(db, document_id, scope, project_id)
                insert_job(db, document_id)
                insert_chunk(db, f"chunk-{document_id}", document_id)
            db.commit()

    def migrate(self, direction, revision):
        """Run Alembic only against this test's disposable database."""
        with patch.dict(os.environ, {**fixtures.MIGRATION_ENV,
                                   "DATABASE_URL": self.fixture.database_url}):
            getattr(command, direction)(self.config, revision)

    def readable(self, db, user_id):
        """Return document IDs allowed by the actual SQL predicate."""
        return set(db.scalars(DocumentAccessService.readable_documents_statement(
            db, user_id).with_only_columns(Document.id)))

    def snapshot(self):
        """Capture immutable document, revision and chunk values across migrations.

        Revisions exist only before BE023 0020, so only the tables present are captured.
        """
        present = set(inspect(self.engine).get_table_names())
        with self.engine.connect() as db:
            return {table: list(db.scalars(text(
                "SELECT to_jsonb(row) - 'allowed_role_codes' - 'document_type' - 'status' "
                f"FROM {table} AS row ORDER BY id"
            ))) for table in ("documents", "document_revisions", "document_chunks") if table in present}

    def test_upgrade_deduplicates_by_created_at_then_id_and_removes_old_schema(self):
        self.migrate("downgrade", PREVIOUS)
        with self.engine.begin() as db:
            db.execute(text("UPDATE memberships SET created_at = '2021-01-01'"))
            db.execute(text("UPDATE memberships SET id = '000-late' WHERE id = 'membership-alpha'"))
            for member_id, code in (("100-kept", "DEVELOPER"), ("zzz-tied", "IT_SUPPORT")):
                db.execute(text(
                    "INSERT INTO memberships (id, user_id, project_id, role_id, created_at) "
                    "SELECT :id, 'alpha', 'project-alpha', id, '2020-01-01' FROM roles "
                    "WHERE code = :code"
                ), {"id": member_id, "code": code})
            db.execute(text(
                "INSERT INTO access_grants (id, resource_id, principal_id) "
                "VALUES ('legacy-grant', 'beta-doc', 'alpha')"
            ))
        expected = self.snapshot()
        self.migrate("upgrade", CURRENT)
        with self.engine.connect() as db:
            self.assertEqual(list(db.scalars(text(
                "SELECT id FROM memberships WHERE user_id = 'alpha' AND project_id = 'project-alpha'"
            ))), ["100-kept"])
            self.assertIsNone(db.scalar(text("SELECT to_regtype('role_code')")))
        inspector = inspect(self.engine)
        self.assertTrue({"roles", "access_grants"}.isdisjoint(inspector.get_table_names()))
        self.assertTrue({"allowed_role_codes", "document_type", "status"}.isdisjoint(
            c["name"] for c in inspector.get_columns("documents")))
        self.assertNotIn("role_id", {c["name"] for c in inspector.get_columns("memberships")})
        constraints = {item["name"]: item["column_names"]
                       for item in inspector.get_unique_constraints("memberships")}
        self.assertEqual(constraints["uq_membership_user_project"], ["user_id", "project_id"])
        with self.assertRaises(IntegrityError) as caught, self.factory() as db:
            db.add(Membership(id="duplicate", user_id="alpha", project_id="project-alpha"))
            db.commit()
        self.assertEqual(caught.exception.orig.sqlstate, "23505")
        self.assertEqual(self.snapshot(), expected)
        # The current predicate needs the head schema (project lifecycle columns since 0021).
        self.migrate("upgrade", "head")
        with self.factory() as db:
            self.assertEqual(self.readable(db, "alpha"), {"company", "alpha-doc"})

    def test_project_delete_restricts_documents_and_allows_empty_project(self):
        with self.assertRaises(IntegrityError) as caught, self.engine.begin() as db:
            db.execute(text("DELETE FROM projects WHERE id = 'project-alpha'"))
        self.assertEqual(caught.exception.orig.sqlstate, "23503")
        self.assertEqual(caught.exception.orig.diag.constraint_name, "fk_documents_project_id")
        with self.engine.begin() as db:
            db.execute(text("INSERT INTO projects (id, code, name) VALUES ('empty', 'empty', 'Empty')"))
            db.execute(text("DELETE FROM projects WHERE id = 'empty'"))
            self.assertIsNone(db.scalar(text("SELECT id FROM projects WHERE id = 'empty'")))
            self.assertEqual(db.scalar(text("SELECT count(*) FROM documents")), 3)

    def test_downgrade_and_upgrade_preserve_member_reads_and_immutable_content(self):
        expected_head = self.snapshot()
        self.migrate("downgrade", PREVIOUS)
        expected = self.snapshot()
        inspector = inspect(self.engine)
        self.assertTrue({"roles", "access_grants"}.issubset(inspector.get_table_names()))
        with self.engine.connect() as db:
            self.assertEqual(set(db.scalars(text("SELECT code::text FROM roles"))), ROLE_CODES)
            self.assertEqual(db.scalar(text("SELECT count(*) FROM access_grants")), 0)
            self.assertEqual(set(db.scalars(text(
                "SELECT r.code::text FROM memberships m JOIN roles r ON r.id = m.role_id"
            ))), {"BIM_CAD_SPECIALIST"})
            self.assertEqual(db.scalar(text(
                "SELECT allowed_role_codes FROM documents WHERE id = 'company'"
            )), [])
            for codes in db.scalars(text("SELECT allowed_role_codes FROM documents WHERE scope = 'project'")):
                self.assertEqual(set(codes), ROLE_CODES)
            # Apply the 0018 role contract independently of the current ORM.
            self.assertEqual(set(db.scalars(text(
                "SELECT d.id FROM documents d JOIN memberships m ON m.project_id = d.project_id "
                "JOIN roles r ON r.id = m.role_id WHERE m.user_id = 'alpha' "
                "AND d.allowed_role_codes::jsonb ? r.code::text"
            ))), {"alpha-doc"})
        self.migrate("upgrade", CURRENT)
        self.assertEqual(self.snapshot(), expected)
        self.migrate("upgrade", "head")
        self.assertEqual(self.snapshot(), expected_head)
        with self.factory() as db:
            self.assertEqual(self.readable(db, "alpha"), {"company", "alpha-doc"})
            self.assertEqual({h.document_id for h in AuthorizedRetrievalService(db).retrieve("alpha", QUERY)},
                             {"company", "alpha-doc"})

    def test_regular_users_read_company_and_only_their_project(self):
        with self.factory() as db:
            for user_id, expected in (("alpha", {"company", "alpha-doc"}),
                                      ("beta", {"company", "beta-doc"}),
                                      ("outsider", {"company"}), ("missing", set())):
                with self.subTest(user_id=user_id):
                    self.assertEqual(self.readable(db, user_id), expected)
                    for doc_id in ("company", "alpha-doc", "beta-doc"):
                        self.assertEqual(DocumentAccessService.can_read_document(db, user_id, doc_id),
                                         doc_id in expected)

    def test_active_admin_reads_projects_without_membership_and_demotion_revokes_access(self):
        with self.factory() as db:
            self.assertEqual(self.readable(db, "administrator"), {"company", "alpha-doc", "beta-doc"})
            db.execute(text("UPDATE users SET system_role = 'user' WHERE id = 'administrator'"))
            db.commit()
            self.assertEqual(self.readable(db, "administrator"), {"company"})

    def test_inactive_member_and_admin_read_nothing(self):
        with self.factory() as db:
            for user_id in ("alpha", "administrator"):
                with self.subTest(user_id=user_id):
                    db.execute(text("UPDATE users SET is_active = false WHERE id = :id"), {"id": user_id})
                    db.commit()
                    self.assertEqual(self.readable(db, user_id), set())
                    for doc_id in ("company", "alpha-doc", "beta-doc"):
                        self.assertFalse(DocumentAccessService.can_read_document(db, user_id, doc_id))

    def test_retrieval_filters_chunks_for_members_outsiders_and_admin(self):
        with self.factory() as db:
            for user_id, expected in (("alpha", {"chunk-company", "chunk-alpha-doc"}),
                                      ("beta", {"chunk-company", "chunk-beta-doc"}),
                                      ("outsider", {"chunk-company"}),
                                      ("administrator", {"chunk-company", "chunk-alpha-doc", "chunk-beta-doc"})):
                with self.subTest(user_id=user_id):
                    hits = AuthorizedRetrievalService(db).retrieve(user_id, QUERY)
                    self.assertEqual({h.chunk_id for h in hits}, expected)
                    self.assertNotIn("blob://", repr(hits))
            db.execute(text("UPDATE users SET system_role = 'user' WHERE id = 'administrator'"))
            db.commit()
            self.assertEqual({h.chunk_id for h in AuthorizedRetrievalService(db).retrieve("administrator", QUERY)},
                             {"chunk-company"})
            db.execute(text("UPDATE users SET system_role = 'admin' WHERE id = 'administrator'"))
            db.commit()
            for user_id in ("alpha", "administrator"):
                db.execute(text("UPDATE users SET is_active = false WHERE id = :id"), {"id": user_id})
                db.commit()
                self.assertEqual(AuthorizedRetrievalService(db).retrieve(user_id, QUERY), [])


if __name__ == "__main__":
    unittest.main()
