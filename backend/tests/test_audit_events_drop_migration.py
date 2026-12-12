"""Verify removal and restoration of the historical append-only audit schema."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError

import test_f005_007_e2e as fixtures
from test_be024_001_project_lifecycle_schema import run_offline

ROOT = Path(__file__).resolve().parents[2]


class AuditEventsDropMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.F005007EndToEndTests.setUpClass()

    def setUp(self):
        self.fixture = fixtures.F005007EndToEndTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.engine = self.fixture.client.app.state.engine

    def schema_objects(self):
        """Return the audit function and noninternal trigger names in the test schema."""
        with self.engine.connect() as db:
            function = db.scalar(text(
                "SELECT to_regprocedure('public.ruvie_reject_audit_event_mutation()')"))
            triggers = set(db.scalars(text(
                "SELECT tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'public' AND NOT t.tgisinternal "
                "AND tgname LIKE 'trg_audit_events_%'")))
        return function, triggers

    def assert_dropped(self):
        """Assert that head retains none of the audit schema objects."""
        self.assertNotIn("audit_events", inspect(self.engine).get_table_names())
        self.assertEqual(self.schema_objects(), (None, set()))

    def test_head_downgrade_restores_immutable_schema_and_upgrade_drops_it_again(self):
        self.assert_dropped()
        config = Config(str(ROOT / "backend/alembic.ini"))
        with patch.dict(os.environ, {**fixtures.MIGRATION_ENV, "DATABASE_URL": self.fixture.database_url}):
            command.downgrade(config, "0022_conversation_project")
            inspector = inspect(self.engine)
            self.assertIn("audit_events", inspector.get_table_names())
            columns = {c["name"]: c for c in inspector.get_columns("audit_events")}
            self.assertEqual(set(columns), {"id", "actor_user_id", "action", "resource_type",
                                           "resource_id", "project_id", "outcome", "reason", "created_at"})
            self.assertEqual({name for name, c in columns.items() if c["nullable"]}, {"project_id"})
            self.assertIsNotNone(columns["created_at"]["default"])
            self.assertEqual(inspector.get_pk_constraint("audit_events")["constrained_columns"], ["id"])
            indexes = {i["name"]: i["column_names"] for i in inspector.get_indexes("audit_events")}
            self.assertEqual(indexes, {
                "ix_audit_events_actor_created": ["actor_user_id", "created_at"],
                "ix_audit_events_resource_created": ["resource_type", "resource_id", "created_at"],
            })
            foreign_keys = inspector.get_foreign_keys("audit_events")
            self.assertEqual({(tuple(f["constrained_columns"]), f["referred_table"],
                               tuple(f["referred_columns"]), f["options"].get("ondelete"))
                              for f in foreign_keys}, {
                                  (("actor_user_id",), "users", ("id",), "RESTRICT"),
                                  (("project_id",), "projects", ("id",), "RESTRICT"),
                              })
            self.assertIn("fk_audit_events_project_id_projects", {f["name"] for f in foreign_keys})
            self.assertIn("ck_audit_event_outcome", {
                c["name"] for c in inspector.get_check_constraints("audit_events")})
            function, triggers = self.schema_objects()
            self.assertIsNotNone(function)
            self.assertEqual(triggers, {"trg_audit_events_immutable", "trg_audit_events_no_truncate"})
            with self.engine.begin() as db:
                self.assertEqual(db.scalar(text("SELECT count(*) FROM audit_events")), 0)
                db.execute(text(
                    "INSERT INTO audit_events (id, actor_user_id, action, resource_type, resource_id, "
                    "project_id, outcome, reason) VALUES "
                    "('restored-event', 'alpha', 'test', 'project', 'project-alpha', "
                    "'project-alpha', 'allow', 'migration test')"))
            for statement in (
                "UPDATE audit_events SET reason = 'changed'",
                "DELETE FROM audit_events",
                "TRUNCATE audit_events",
            ):
                with self.subTest(statement=statement):
                    with self.assertRaisesRegex(DBAPIError, "audit events are append-only"):
                        with self.engine.begin() as db:
                            db.execute(text(statement))
            command.upgrade(config, "head")
        self.assert_dropped()


class AuditEventsDropMigrationSqlTests(unittest.TestCase):
    def test_offline_upgrade_emits_all_drop_statements(self):
        result = run_offline("upgrade", "0022_conversation_project:0023_drop_audit_events")
        self.assertEqual(result.returncode, 0, result.stderr)
        sql = " ".join(result.stdout.split())
        for statement in (
            "DROP TRIGGER trg_audit_events_no_truncate ON audit_events;",
            "DROP TRIGGER trg_audit_events_immutable ON audit_events;",
            "DROP FUNCTION ruvie_reject_audit_event_mutation();",
            "DROP TABLE audit_events;",
        ):
            self.assertIn(statement, sql)
