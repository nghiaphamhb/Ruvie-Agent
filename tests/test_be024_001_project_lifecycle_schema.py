"""Verify BE024-001: project lifecycle columns, blob deletion queue and migration 0021."""
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import DBAPIError, IntegrityError

import test_f005_007_e2e as fixtures
from ruvie.models import Base

ROOT = Path(__file__).resolve().parents[1]
PREVIOUS_REVISION = "0020_document_single_revision"


def run_offline(*arguments):
    """Run Alembic in offline ``--sql`` mode and return the completed process."""
    environment = {**os.environ, "DATABASE_URL": "postgresql+psycopg://test:test@localhost/test",
                   "EMBEDDING_MODEL_ID": "test", "EMBEDDING_DIMENSION": "1024",
                   "EMBEDDING_DISTANCE_METRIC": "cosine"}
    return subprocess.run([sys.executable, "-m", "alembic", "-c", "backend/alembic.ini", *arguments, "--sql"],
                          cwd=ROOT, env=environment, capture_output=True, text=True)


class ProjectLifecycleMigrationSqlTests(unittest.TestCase):
    def test_offline_upgrade_sql_adds_lifecycle_and_queue(self):
        result = run_offline("upgrade", f"{PREVIOUS_REVISION}:0021_project_lifecycle")
        self.assertEqual(result.returncode, 0, result.stderr)
        sql = result.stdout
        self.assertIn("ADD COLUMN description VARCHAR(1000) DEFAULT '' NOT NULL", sql)
        self.assertIn("ADD COLUMN archived_at TIMESTAMP WITH TIME ZONE", sql)
        self.assertIn("ADD COLUMN deleted_at TIMESTAMP WITH TIME ZONE", sql)
        self.assertIn("CONSTRAINT ck_projects_lifecycle CHECK", sql)
        self.assertIn("project codes differ only by letter case", sql)
        self.assertIn("CREATE UNIQUE INDEX uq_projects_code_lower ON projects (lower(code))", sql)
        self.assertIn("CREATE TABLE blob_deletions", sql)
        self.assertIn("CONSTRAINT uq_blob_deletions_blob_uri UNIQUE (blob_uri)", sql)
        self.assertIn("CREATE INDEX ix_blob_deletions_next_attempt", sql)
        # The duplicate check must run before the index it protects.
        self.assertLess(sql.index("differ only by letter case"), sql.index("uq_projects_code_lower"))

    def test_offline_downgrade_sql_guards_then_drops(self):
        result = run_offline("downgrade", f"0021_project_lifecycle:{PREVIOUS_REVISION}")
        self.assertEqual(result.returncode, 0, result.stderr)
        sql = result.stdout
        self.assertIn("cannot downgrade: archived or purged projects exist", sql)
        self.assertIn("cannot downgrade: blob deletions are still queued", sql)
        self.assertIn("DROP TABLE blob_deletions", sql)
        self.assertIn("ALTER TABLE projects DROP COLUMN description", sql)
        self.assertLess(sql.index("cannot downgrade"), sql.index("DROP TABLE blob_deletions"))


class ProjectLifecycleModelTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        event.listen(self.engine, "connect",
                     lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        with self.engine.begin() as connection:
            connection.execute(text("INSERT INTO projects (id, code, name) VALUES ('p1', 'ABC', 'One')"))

    def assert_rejected(self, sql, constraint):
        with self.assertRaisesRegex(IntegrityError, constraint), self.engine.begin() as connection:
            connection.execute(text(sql))

    def test_model_metadata_matches_migration(self):
        projects = Base.metadata.tables["projects"]
        self.assertFalse(projects.c.description.nullable)
        self.assertEqual(projects.c.description.type.length, 1000)
        self.assertTrue(projects.c.archived_at.nullable)
        self.assertTrue(projects.c.deleted_at.nullable)
        self.assertIn("uq_projects_code_lower", {index.name for index in projects.indexes})
        deletions = Base.metadata.tables["blob_deletions"]
        self.assertEqual(set(deletions.c.keys()), {
            "id", "blob_uri", "attempt_count", "next_attempt_at", "last_error_code", "created_at"})
        self.assertEqual(deletions.foreign_keys, set())

    def test_new_project_defaults_to_active_with_empty_description(self):
        with self.engine.begin() as connection:
            row = connection.execute(text(
                "SELECT description, archived_at, deleted_at FROM projects WHERE id = 'p1'")).one()
        self.assertEqual(tuple(row), ("", None, None))

    def test_code_is_unique_without_letter_case(self):
        self.assert_rejected("INSERT INTO projects (id, code, name) VALUES ('p2', 'abc', 'Two')",
                             "uq_projects_code_lower")

    def test_purge_requires_archive_first(self):
        self.assert_rejected(
            "INSERT INTO projects (id, code, name, deleted_at) VALUES ('p2', 'X', 'Two', '2026-01-02')",
            "ck_projects_lifecycle")
        self.assert_rejected(
            "INSERT INTO projects (id, code, name, archived_at, deleted_at) "
            "VALUES ('p3', 'Y', 'Three', '2026-01-02', '2026-01-01')",
            "ck_projects_lifecycle")
        with self.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO projects (id, code, name, archived_at, deleted_at) "
                "VALUES ('p4', 'Z', 'Four', '2026-01-01', '2026-01-02')"))

    def test_blob_deletion_constraints(self):
        with self.engine.begin() as connection:
            connection.execute(text("INSERT INTO blob_deletions (id, blob_uri) VALUES ('b1', 'blob://a')"))
            row = connection.execute(text(
                "SELECT attempt_count, next_attempt_at IS NOT NULL FROM blob_deletions")).one()
        self.assertEqual(tuple(row), (0, 1))
        self.assert_rejected("INSERT INTO blob_deletions (id, blob_uri) VALUES ('b2', 'blob://a')",
                             "blob_deletions.blob_uri")
        self.assert_rejected(
            "INSERT INTO blob_deletions (id, blob_uri, attempt_count) VALUES ('b3', 'blob://b', -1)",
            "ck_blob_deletions_attempt_count")


class ProjectLifecyclePostgresTests(unittest.TestCase):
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
        self.config = Config(str(ROOT / "backend/alembic.ini"))

    def execute(self, sql):
        with self.factory() as db:
            db.execute(text(sql))
            db.commit()

    def assert_rejected(self, sql, constraint):
        with self.assertRaisesRegex(IntegrityError, constraint):
            self.execute(sql)

    def test_seeded_projects_are_active_with_empty_description(self):
        with self.factory() as db:
            rows = db.execute(text(
                "SELECT id, description, archived_at, deleted_at FROM projects ORDER BY id")).all()
        self.assertEqual([tuple(row) for row in rows], [
            ("project-alpha", "", None, None), ("project-beta", "", None, None)])

    def test_database_enforces_code_case_and_lifecycle(self):
        self.assert_rejected("INSERT INTO projects (id, code, name) VALUES ('p2', 'ALPHA', 'Other')",
                             "uq_projects_code_lower")
        self.assert_rejected("UPDATE projects SET deleted_at = now() WHERE id = 'project-alpha'",
                             "ck_projects_lifecycle")
        self.execute("UPDATE projects SET archived_at = now() - interval '1 day', deleted_at = now() "
                     "WHERE id = 'project-alpha'")

    def test_blob_deletion_error_code_format(self):
        self.execute("INSERT INTO blob_deletions (id, blob_uri, last_error_code) "
                     "VALUES ('b1', 'blob://a', 'storage_unavailable')")
        self.assert_rejected("INSERT INTO blob_deletions (id, blob_uri, last_error_code) "
                             "VALUES ('b2', 'blob://b', 'Bad Code')", "ck_blob_deletions_error_code")
        self.assert_rejected("INSERT INTO blob_deletions (id, blob_uri) VALUES ('b3', 'blob://a')",
                             "uq_blob_deletions_blob_uri")

    def test_downgrade_refuses_archived_projects(self):
        self.execute("UPDATE projects SET archived_at = now() WHERE id = 'project-beta'")
        with patch.dict(os.environ, {"DATABASE_URL": self.fixture.database_url}):
            with self.assertRaisesRegex(DBAPIError, "archived or purged projects exist"):
                command.downgrade(self.config, PREVIOUS_REVISION)

    def test_downgrade_refuses_queued_blob_deletions(self):
        self.execute("INSERT INTO blob_deletions (id, blob_uri) VALUES ('b1', 'blob://a')")
        with patch.dict(os.environ, {"DATABASE_URL": self.fixture.database_url}):
            with self.assertRaisesRegex(DBAPIError, "blob deletions are still queued"):
                command.downgrade(self.config, PREVIOUS_REVISION)

    def test_round_trip_keeps_projects_and_memberships(self):
        self.execute("UPDATE projects SET description = 'Lost on downgrade' WHERE id = 'project-alpha'")
        with self.factory() as db:
            memberships = db.execute(text(
                "SELECT user_id, project_id FROM memberships ORDER BY user_id, project_id")).all()
        with patch.dict(os.environ, {"DATABASE_URL": self.fixture.database_url}):
            command.downgrade(self.config, PREVIOUS_REVISION)
            inspector = inspect(self.engine)
            columns = {column["name"] for column in inspector.get_columns("projects")}
            self.assertFalse({"description", "archived_at", "deleted_at"} & columns)
            self.assertNotIn("blob_deletions", inspector.get_table_names())
            command.upgrade(self.config, "head")
        with self.factory() as db:
            rows = db.execute(text("SELECT id, code, name, description FROM projects ORDER BY id")).all()
            self.assertEqual([tuple(row) for row in rows], [
                ("project-alpha", "alpha", "Alpha project", ""),
                ("project-beta", "beta", "Beta project", "")])
            self.assertEqual(db.execute(text(
                "SELECT user_id, project_id FROM memberships ORDER BY user_id, project_id")).all(),
                memberships)

    def test_upgrade_refuses_codes_that_differ_only_by_case(self):
        with patch.dict(os.environ, {"DATABASE_URL": self.fixture.database_url}):
            command.downgrade(self.config, PREVIOUS_REVISION)
            # Before 0021 the 0002 unique constraint is case-sensitive, so this insert succeeds.
            self.execute("INSERT INTO projects (id, code, name) VALUES ('p2', 'ALPHA', 'Other')")
            with self.assertRaisesRegex(DBAPIError, "differ only by letter case: alpha"):
                command.upgrade(self.config, "head")


if __name__ == "__main__":
    unittest.main()
