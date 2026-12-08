"""Verify BE022-001: company document scope schema and migration 0018."""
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
PREVIOUS_REVISION = "0017_chat_context"
EMBEDDING = "[" + ",".join(["0.1"] * 1024) + "]"


def insert_document(db, document_id, scope="project", project_id="project-alpha"):
    db.execute(text(
        "INSERT INTO documents (id, scope, project_id, title, allowed_role_codes) "
        "VALUES (:id, :scope, :project_id, 'Guide', '[]')"
    ), {"id": document_id, "scope": scope, "project_id": project_id})


def insert_revision(db, revision_id, document_id, project_id=None, software=None,
                    upload_request_id=None, uploader="alpha", number=1):
    db.execute(text(
        "INSERT INTO document_revisions (id, document_id, project_id, uploaded_by_user_id, "
        "revision_number, content_hash, blob_uri, original_filename, upload_request_id, "
        "mime_type, size_bytes, software, software_version, embedding_model_id, embedding_dimension) "
        "VALUES (:id, :document_id, :project_id, :uploader, :number, :hash, 'blob://private', "
        "'guide.pdf', :request_id, 'application/pdf', 10, :software, :software, 'model', 1024)"
    ), {"id": revision_id, "document_id": document_id, "project_id": project_id,
        "uploader": uploader, "number": number, "hash": "a" * 64,
        "request_id": upload_request_id, "software": software})


def insert_chunk(db, chunk_id, revision_id, document_id, project_id=None, software=None):
    db.execute(text(
        "INSERT INTO document_chunks (id, document_revision_id, document_id, project_id, ordinal, "
        "text, content_hash, start_offset, end_offset, software, software_version, embedding) "
        "VALUES (:id, :revision_id, :document_id, :project_id, 0, 'text', :hash, 0, 4, "
        ":software, :software, CAST(:embedding AS vector))"
    ), {"id": chunk_id, "revision_id": revision_id, "document_id": document_id,
        "project_id": project_id, "hash": "b" * 64, "software": software, "embedding": EMBEDDING})


class CompanyScopeMigrationSqlTests(unittest.TestCase):
    def test_offline_sql_contains_scope_constraints_and_simple_foreign_keys(self):
        environment = {**os.environ, "DATABASE_URL": "postgresql+psycopg://test:test@localhost/test",
                       "EMBEDDING_MODEL_ID": "test", "EMBEDDING_DIMENSION": "1024",
                       "EMBEDDING_DISTANCE_METRIC": "cosine"}
        result = subprocess.run([sys.executable, "-m", "alembic", "-c", "backend/alembic.ini",
                                 "upgrade", "0017_chat_context:head", "--sql"], cwd=ROOT,
                                env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        sql = result.stdout
        self.assertIn("ADD COLUMN scope VARCHAR(20) DEFAULT 'project' NOT NULL", sql)
        self.assertIn("CONSTRAINT ck_documents_scope CHECK", sql)
        self.assertIn("CONSTRAINT ck_documents_scope_project CHECK", sql)
        self.assertIn("ALTER TABLE documents DROP COLUMN updated_at", sql)
        self.assertIn("ADD CONSTRAINT fk_document_revisions_document_id FOREIGN KEY(document_id)", sql)
        self.assertIn("ADD CONSTRAINT fk_document_chunks_revision_document FOREIGN KEY"
                      "(document_revision_id, document_id)", sql)
        self.assertIn("ADD CONSTRAINT uq_document_revision_upload_request UNIQUE "
                      "(uploaded_by_user_id, upload_request_id)", sql)
        downgrade = subprocess.run([sys.executable, "-m", "alembic", "-c", "backend/alembic.ini",
                                    "downgrade", "head:0017_chat_context", "--sql"], cwd=ROOT,
                                   env=environment, capture_output=True, text=True)
        self.assertEqual(downgrade.returncode, 0, downgrade.stderr)
        self.assertIn("cannot downgrade: company documents exist", downgrade.stdout)
        self.assertIn("ALTER TABLE documents DROP COLUMN scope", downgrade.stdout)


class CompanyScopeModelTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        event.listen(self.engine, "connect",
                     lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
        self.addCleanup(self.engine.dispose)

    def test_model_metadata_matches_migration(self):
        documents = Base.metadata.tables["documents"]
        revisions = Base.metadata.tables["document_revisions"]
        chunks = Base.metadata.tables["document_chunks"]
        self.assertNotIn("updated_at", documents.c)
        self.assertFalse(documents.c.scope.nullable)
        self.assertTrue(documents.c.project_id.nullable)
        for table in (revisions, chunks):
            for column in ("project_id", "software", "software_version"):
                self.assertTrue(table.c[column].nullable, f"{table.name}.{column}")
        self.assertIn("original_filename", revisions.c)
        self.assertIn("upload_request_id", revisions.c)
        foreign_keys = {key.name: [element.parent.name for element in key.elements]
                        for table in (revisions, chunks) for key in table.foreign_key_constraints
                        if key.name}
        self.assertEqual(foreign_keys["fk_document_revisions_document_id"], ["document_id"])
        self.assertEqual(foreign_keys["fk_document_chunks_revision_document"],
                         ["document_revision_id", "document_id"])

    def test_sqlite_rejects_company_document_with_project(self):
        Base.metadata.create_all(self.engine)
        with self.engine.begin() as connection:
            connection.execute(text("INSERT INTO projects (id, code, name) VALUES ('p', 'p', 'P')"))
        with self.assertRaises(IntegrityError), self.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO documents (id, scope, project_id, title, document_type, status, "
                "allowed_role_codes) VALUES ('d', 'company', 'p', 'T', 'document', 'active', '[]')"
            ))


class CompanyScopePostgresTests(unittest.TestCase):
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

    def assert_rejected(self, statement):
        with self.factory() as db:
            with self.assertRaises(IntegrityError):
                statement(db)
                db.commit()
            db.rollback()

    def test_scope_and_project_must_agree(self):
        self.assert_rejected(lambda db: insert_document(db, "d1", "company", "project-alpha"))
        self.assert_rejected(lambda db: insert_document(db, "d2", "project", None))
        self.assert_rejected(lambda db: insert_document(db, "d3", "shared", None))

    def test_existing_style_project_document_defaults_to_project_scope(self):
        with self.factory() as db:
            db.execute(text(
                "INSERT INTO documents (id, project_id, title, allowed_role_codes) "
                "VALUES ('legacy', 'project-alpha', 'Guide', '[]')"
            ))
            db.commit()
            self.assertEqual(db.scalar(text("SELECT scope FROM documents WHERE id = 'legacy'")), "project")

    def test_company_document_revision_and_chunk_store_without_project(self):
        with self.factory() as db:
            insert_document(db, "company-doc", "company", None)
            insert_revision(db, "company-rev", "company-doc", upload_request_id="req-1")
            insert_chunk(db, "company-chunk", "company-rev", "company-doc")
            db.commit()
            row = db.execute(text(
                "SELECT original_filename, upload_request_id, project_id, software "
                "FROM document_revisions WHERE id = 'company-rev'"
            )).one()
            self.assertEqual(tuple(row), ("guide.pdf", "req-1", None, None))

    def test_upload_request_id_is_unique_per_uploader(self):
        with self.factory() as db:
            insert_document(db, "company-doc", "company", None)
            insert_document(db, "company-doc-2", "company", None)
            insert_revision(db, "rev-1", "company-doc", upload_request_id="req-1")
            insert_revision(db, "rev-beta", "company-doc-2", upload_request_id="req-1", uploader="beta")
            db.commit()
        self.assert_rejected(lambda db: insert_revision(
            db, "rev-2", "company-doc-2", upload_request_id="req-1", number=2))

    def test_foreign_keys_are_checked_for_company_rows(self):
        with self.factory() as db:
            insert_document(db, "doc-a", "company", None)
            insert_document(db, "doc-b", "company", None)
            insert_revision(db, "rev-a", "doc-a")
            db.commit()
        self.assert_rejected(lambda db: insert_revision(db, "rev-orphan", "missing-doc"))
        self.assert_rejected(lambda db: insert_chunk(db, "chunk-mismatch", "rev-a", "doc-b"))
        with self.factory() as db:
            db.execute(text("DELETE FROM documents WHERE id = 'doc-a'"))
            db.commit()
            self.assertIsNone(db.scalar(text("SELECT id FROM document_revisions WHERE id = 'rev-a'")))

    def test_documents_updated_at_is_removed(self):
        columns = {column["name"] for column in inspect(self.engine).get_columns("documents")}
        self.assertIn("scope", columns)
        self.assertNotIn("updated_at", columns)

    def test_downgrade_guard_and_round_trip_keep_project_data(self):
        config = Config(str(ROOT / "backend/alembic.ini"))
        with self.factory() as db:
            insert_document(db, "project-doc", "project", "project-alpha")
            insert_revision(db, "project-rev", "project-doc", "project-alpha", "Revit")
            insert_chunk(db, "project-chunk", "project-rev", "project-doc", "project-alpha", "Revit")
            insert_document(db, "company-doc", "company", None)
            db.commit()
        with patch.dict(os.environ, {"DATABASE_URL": self.fixture.database_url}):
            with self.assertRaisesRegex(DBAPIError, "company documents exist"):
                command.downgrade(config, PREVIOUS_REVISION)
            with self.factory() as db:
                db.execute(text("DELETE FROM documents WHERE id = 'company-doc'"))
                db.commit()
            command.downgrade(config, PREVIOUS_REVISION)
            inspector = inspect(self.engine)
            self.assertNotIn("scope", {c["name"] for c in inspector.get_columns("documents")})
            self.assertIn("updated_at", {c["name"] for c in inspector.get_columns("documents")})
            self.assertIn(["document_id", "project_id"], [
                key["constrained_columns"] for key in inspector.get_foreign_keys("document_revisions")])
            self.assertIn(["document_revision_id", "document_id", "project_id"], [
                key["constrained_columns"] for key in inspector.get_foreign_keys("document_chunks")])
            command.upgrade(config, "head")
        with self.factory() as db:
            self.assertEqual(db.scalar(text(
                "SELECT scope FROM documents WHERE id = 'project-doc'")), "project")
            self.assertEqual(db.scalar(text(
                "SELECT document_id FROM document_chunks WHERE id = 'project-chunk'")), "project-doc")

    def test_downgrade_refuses_rows_without_software(self):
        config = Config(str(ROOT / "backend/alembic.ini"))
        with self.factory() as db:
            insert_document(db, "project-doc", "project", "project-alpha")
            insert_revision(db, "project-rev", "project-doc", "project-alpha", None)
            db.commit()
        with patch.dict(os.environ, {"DATABASE_URL": self.fixture.database_url}):
            with self.assertRaisesRegex(DBAPIError, "software metadata"):
                command.downgrade(config, PREVIOUS_REVISION)


if __name__ == "__main__":
    unittest.main()
