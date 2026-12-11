"""Verify BE024-009: conversation project, purge of project conversations, migration 0022."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import DBAPIError, IntegrityError

import test_f005_007_e2e as fixtures
from test_be024_001_project_lifecycle_schema import run_offline
from ruvie.models import Base, User
from ruvie.services.chat.conversations import ConversationService

ROOT = Path(__file__).resolve().parents[2]
ORIGIN = fixtures.ORIGIN
PREVIOUS_REVISION = "0021_project_lifecycle"
REVISION = "0022_conversation_project"
# Every table that holds one conversation's data; all must be empty after purge.
CHILD_TABLES = ("chat_turns", "chat_generation_attempts", "chat_attempt_sources",
                "chat_attempt_context_sources", "chat_context_checkpoints",
                "chat_context_checkpoint_inputs", "chat_context_checkpoint_sources")


class ConversationProjectMigrationSqlTests(unittest.TestCase):
    def test_offline_upgrade_sql_adds_column_index_and_active_name_key(self):
        result = run_offline("upgrade", f"{PREVIOUS_REVISION}:{REVISION}")
        self.assertEqual(result.returncode, 0, result.stderr)
        sql = result.stdout
        self.assertIn("ALTER TABLE chat_conversations ADD COLUMN project_id VARCHAR(36)", sql)
        self.assertIn("FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE RESTRICT", sql)
        self.assertIn("CREATE INDEX ix_chat_owner_project_activity ON chat_conversations "
                      "(owner_user_id, project_id, updated_at DESC, id DESC)", sql)
        self.assertIn("ALTER TABLE projects DROP CONSTRAINT projects_name_key", sql)
        self.assertIn("CREATE UNIQUE INDEX uq_projects_name_active ON projects (name) "
                      "WHERE deleted_at IS NULL", sql)

    def test_offline_downgrade_sql_guards_then_restores_name_key(self):
        result = run_offline("downgrade", f"{REVISION}:{PREVIOUS_REVISION}")
        self.assertEqual(result.returncode, 0, result.stderr)
        sql = result.stdout
        self.assertIn("cannot downgrade: project conversations exist", sql)
        self.assertIn("cannot downgrade: a purged project shares its name", sql)
        self.assertIn("ADD CONSTRAINT projects_name_key UNIQUE (name)", sql)
        self.assertIn("ALTER TABLE chat_conversations DROP COLUMN project_id", sql)
        self.assertLess(sql.index("cannot downgrade"), sql.index("projects_name_key UNIQUE"))


class ConversationProjectModelTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        event.listen(self.engine, "connect",
                     lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)

    def test_model_metadata_matches_migration(self):
        conversations = Base.metadata.tables["chat_conversations"]
        self.assertTrue(conversations.c.project_id.nullable)
        [key] = conversations.c.project_id.foreign_keys
        self.assertEqual((key.target_fullname, key.ondelete), ("projects.id", "RESTRICT"))
        self.assertIn("ix_chat_owner_project_activity", {index.name for index in conversations.indexes})
        projects = Base.metadata.tables["projects"]
        self.assertFalse(projects.c.name.unique)
        [name_index] = [index for index in projects.indexes if index.name == "uq_projects_name_active"]
        self.assertTrue(name_index.unique)

    def test_name_is_unique_only_among_projects_that_are_not_purged(self):
        with self.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO projects (id, code, name, archived_at, deleted_at) "
                "VALUES ('old', 'old', 'Shared', '2026-01-01', '2026-01-02')"))
            connection.execute(text("INSERT INTO projects (id, code, name) VALUES ('new', 'new', 'Shared')"))
        with self.assertRaisesRegex(IntegrityError, "projects.name"), self.engine.begin() as connection:
            connection.execute(text("INSERT INTO projects (id, code, name) VALUES ('dup', 'dup', 'Shared')"))


class ConversationProjectPostgresTests(unittest.TestCase):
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
        self.engine = self.client.app.state.engine
        self.config = Config(str(ROOT / "backend/alembic.ini"))
        with self.factory() as db:
            db.get(User, "alpha").system_role = "admin"
            db.commit()
        csrf, token = self.fixture._login("alpha@example.test")
        self.client.cookies.clear()
        self.admin = {"Origin": ORIGIN, "X-CSRF-Token": csrf, "Cookie": "ruvie_session=" + token}

    # ----- helpers -----------------------------------------------------------

    def execute(self, sql, **values):
        with self.factory() as db:
            db.execute(text(sql), values)
            db.commit()

    def count(self, sql, **values):
        with self.factory() as db:
            return db.scalar(text(sql), values)

    def seed_conversation(self, conversation_id, owner, project_id):
        """Insert one conversation with a row in every child table."""
        turn, attempt, checkpoint = (f"{conversation_id}-{kind}" for kind in ("turn", "attempt", "checkpoint"))
        statements = [
            ("INSERT INTO chat_conversations (id, owner_user_id, title, project_id) "
             "VALUES (:c, :o, 'Chat', :p)"),
            "INSERT INTO chat_turns (id, conversation_id, ordinal, question) VALUES (:t, :c, 1, 'Q?')",
            ("INSERT INTO chat_generation_attempts (id, turn_id, conversation_id, owner_user_id, request_id, "
             "request_fingerprint, model_id, answer, state, finished_at, lease_expires_at) VALUES "
             "(:a, :t, :c, :o, :r, :f, 'a', 'Answer', 'completed', now(), now())"),
            ("INSERT INTO chat_attempt_sources (attempt_id, ordinal, document_id, chunk_id, citation) "
             "VALUES (:a, 1, 'doc', 'chunk', '{}')"),
            "INSERT INTO chat_attempt_context_sources (attempt_id, document_id, chunk_id) VALUES (:a, 'doc', 'chunk')",
            ("INSERT INTO chat_context_checkpoints (id, conversation_id, owner_user_id, through_ordinal, summary, "
             "input_fingerprint, policy_version, model_id) VALUES (:k, :c, :o, 1, 'Summary', :f, 1, 'a')"),
            ("INSERT INTO chat_context_checkpoint_inputs (checkpoint_id, ordinal, turn_id, attempt_id, skipped) "
             "VALUES (:k, 1, :t, :a, false)"),
            ("INSERT INTO chat_context_checkpoint_sources (checkpoint_id, document_id, chunk_id) "
             "VALUES (:k, 'doc', 'chunk')"),
        ]
        with self.factory() as db:
            for statement in statements:
                db.execute(text(statement), {"c": conversation_id, "o": owner, "p": project_id, "t": turn,
                                             "a": attempt, "k": checkpoint, "r": str(uuid4()), "f": "f" * 64})
            db.commit()

    def child_rows(self, conversation_id):
        """Count the rows of one conversation in every child table."""
        attempt, checkpoint = f"{conversation_id}-attempt", f"{conversation_id}-checkpoint"
        return {
            "chat_turns": self.count("SELECT count(*) FROM chat_turns WHERE conversation_id = :c", c=conversation_id),
            "chat_generation_attempts": self.count(
                "SELECT count(*) FROM chat_generation_attempts WHERE conversation_id = :c", c=conversation_id),
            "chat_attempt_sources": self.count(
                "SELECT count(*) FROM chat_attempt_sources WHERE attempt_id = :a", a=attempt),
            "chat_attempt_context_sources": self.count(
                "SELECT count(*) FROM chat_attempt_context_sources WHERE attempt_id = :a", a=attempt),
            "chat_context_checkpoints": self.count(
                "SELECT count(*) FROM chat_context_checkpoints WHERE conversation_id = :c", c=conversation_id),
            "chat_context_checkpoint_inputs": self.count(
                "SELECT count(*) FROM chat_context_checkpoint_inputs WHERE checkpoint_id = :k", k=checkpoint),
            "chat_context_checkpoint_sources": self.count(
                "SELECT count(*) FROM chat_context_checkpoint_sources WHERE checkpoint_id = :k", k=checkpoint),
        }

    def archive_and_purge(self, project_id="project-alpha", code="alpha"):
        archived = self.client.post(f"/admin/projects/{project_id}/archive", headers=self.admin)
        self.assertEqual(archived.status_code, 200, archived.text)
        purged = self.client.post(f"/admin/projects/{project_id}/purge", headers=self.admin,
                                  json={"confirm_code": code})
        self.assertEqual(purged.status_code, 202, purged.text)

    def create(self, code, name):
        return self.client.post("/admin/projects", headers=self.admin, json={"code": code, "name": name})

    # ----- schema --------------------------------------------------------------

    def test_database_rejects_unknown_project_and_project_row_deletes(self):
        with self.assertRaisesRegex(IntegrityError, "fk_chat_conversations_project_id"):
            self.execute("INSERT INTO chat_conversations (id, owner_user_id, title, project_id) "
                         "VALUES ('c1', 'alpha', 'Chat', 'missing-project')")
        self.execute("INSERT INTO chat_conversations (id, owner_user_id, title, project_id) "
                     "VALUES ('c1', 'alpha', 'Chat', 'project-alpha')")
        self.execute("DELETE FROM memberships WHERE project_id = 'project-alpha'")
        with self.assertRaisesRegex(IntegrityError, "fk_chat_conversations_project_id"):
            self.execute("DELETE FROM projects WHERE id = 'project-alpha'")

    def test_upgrade_keeps_existing_conversations_general(self):
        with patch.dict(os.environ, {"DATABASE_URL": self.fixture.database_url}):
            command.downgrade(self.config, PREVIOUS_REVISION)
            self.assertNotIn("project_id", {c["name"] for c in inspect(self.engine).get_columns("chat_conversations")})
            self.execute("INSERT INTO chat_conversations (id, owner_user_id, title) VALUES ('old', 'beta', 'Old chat')")
            command.upgrade(self.config, "head")
        with self.factory() as db:
            row = db.execute(text("SELECT owner_user_id, title, project_id FROM chat_conversations")).one()
        self.assertEqual(tuple(row), ("beta", "Old chat", None))

    def test_downgrade_refuses_project_conversations(self):
        self.execute("INSERT INTO chat_conversations (id, owner_user_id, title, project_id) "
                     "VALUES ('c1', 'alpha', 'Chat', 'project-alpha')")
        with patch.dict(os.environ, {"DATABASE_URL": self.fixture.database_url}):
            with self.assertRaisesRegex(DBAPIError, "project conversations exist"):
                command.downgrade(self.config, PREVIOUS_REVISION)

    def test_downgrade_refuses_reused_names_and_round_trips_otherwise(self):
        self.archive_and_purge()
        self.assertEqual(self.create("alpha-2", "Alpha project").status_code, 201)
        with patch.dict(os.environ, {"DATABASE_URL": self.fixture.database_url}):
            with self.assertRaisesRegex(DBAPIError, "a purged project shares its name: Alpha project"):
                command.downgrade(self.config, PREVIOUS_REVISION)
            self.execute("UPDATE projects SET name = 'Alpha project 2' WHERE code = 'alpha-2'")
            command.downgrade(self.config, "0021_project_lifecycle")
            inspector = inspect(self.engine)
            self.assertIn("projects_name_key", {c["name"] for c in inspector.get_unique_constraints("projects")})
            self.assertNotIn("uq_projects_name_active", {i["name"] for i in inspector.get_indexes("projects")})
            command.upgrade(self.config, "head")
        self.assertEqual(self.count("SELECT count(*) FROM projects"), 3)

    # ----- purge ---------------------------------------------------------------

    def test_purge_deletes_only_the_project_conversations_and_their_rows(self):
        self.seed_conversation("alpha-chat", "alpha", "project-alpha")
        self.seed_conversation("beta-in-alpha", "beta", "project-alpha")
        self.seed_conversation("general", "alpha", None)
        self.seed_conversation("beta-chat", "beta", "project-beta")
        self.archive_and_purge()

        self.assertEqual(
            self.count("SELECT string_agg(id, ',' ORDER BY id) FROM chat_conversations"), "beta-chat,general")
        for gone in ("alpha-chat", "beta-in-alpha"):
            self.assertEqual(set(self.child_rows(gone).values()), {0}, gone)
        for kept in ("general", "beta-chat"):
            self.assertEqual(set(self.child_rows(kept).values()), {1}, kept)
        reason = self.count("SELECT reason FROM audit_events WHERE action = 'project.purge'")
        self.assertEqual(reason, "purged_documents_0_conversations_2")

    def test_running_generation_stops_writing_after_purge(self):
        with self.factory() as db:
            accepted = ConversationService(db).accept("alpha", str(uuid4()), "Question?", "a",
                                                      fingerprint="f" * 64)
        self.execute("UPDATE chat_conversations SET project_id = 'project-alpha' WHERE id = :c",
                     c=accepted["conversation_id"])
        self.assertEqual(self.count("SELECT state FROM chat_generation_attempts"), "generating")
        self.archive_and_purge()
        with self.factory() as db:
            written = ConversationService(db).persist("alpha", accepted["attempt_id"], text="late answer",
                                                      state="completed")
        self.assertFalse(written)
        self.assertEqual(self.count("SELECT count(*) FROM chat_generation_attempts"), 0)

    # ----- project names -------------------------------------------------------

    def test_purged_project_frees_its_name_but_not_its_code(self):
        self.assertEqual(self.create("alpha-2", "Alpha project").json()["detail"]["code"], "project_name_taken")
        self.archive_and_purge()
        self.assertEqual(self.create("ALPHA", "Alpha project").json()["detail"]["code"], "project_code_taken")
        self.assertEqual(self.create("alpha-2", "Beta project").json()["detail"]["code"], "project_name_taken")
        created = self.create("alpha-2", "Alpha project")
        self.assertEqual(created.status_code, 201, created.text)
        renamed = self.client.patch("/admin/projects/project-beta", headers=self.admin,
                                    json={"name": "Alpha project"})
        self.assertEqual(renamed.json(), {"detail": {"code": "project_name_taken"}})


if __name__ == "__main__":
    unittest.main()
