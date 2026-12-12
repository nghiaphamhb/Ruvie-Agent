"""Verify F027-004 document constraints, guarded rollback and upload size limits."""

from datetime import datetime, timezone
import os
from pathlib import Path
import re
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import CheckConstraint, inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

import test_f005_007_e2e as fixtures
from document_fixtures import make_document
from test_be024_001_project_lifecycle_schema import run_offline
from ruvie.api.admin import documents as upload_route
from ruvie.models import MAX_DOCUMENT_BYTES, Document
from ruvie.models.documents import DOCUMENT_MIME_TYPES
from ruvie.services.documents import upload as upload_service
from ruvie.services.documents.library_view import DocumentView

ROOT = Path(__file__).resolve().parents[2]
PREVIOUS_REVISION = "0023_drop_audit_events"
REVISION = "0024_document_formats_and_size"
OLD_LIMIT = 26_214_400
NEW_LIMIT = 104_857_600
OLD_TYPES = ("application/pdf", "text/plain")
ADDED_TYPES = (
    "text/csv",
    "text/markdown",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
)
EXPECTED_TYPES = OLD_TYPES + ADDED_TYPES
FORMAT_GUARD = "cannot downgrade: documents use formats added in 0024"
SIZE_GUARD = "cannot downgrade: documents larger than 25 MiB exist"
ORIGIN = "https://document-limits.test"
URLS = ("/admin/documents/company", "/admin/documents/projects/project-alpha")


def constraint_statements(mime_types, limit):
    """Return the expected replacement DDL independently of the migration helpers."""
    values = ", ".join(f"'{mime_type}'" for mime_type in mime_types)
    return (
        "ALTER TABLE documents DROP CONSTRAINT ck_documents_size;",
        "ALTER TABLE documents DROP CONSTRAINT ck_documents_mime_type;",
        f"ALTER TABLE documents ADD CONSTRAINT ck_documents_mime_type CHECK (mime_type IN ({values}));",
        "ALTER TABLE documents ADD CONSTRAINT ck_documents_size "
        f"CHECK (size_bytes >= 0 AND size_bytes <= {limit});",
    )


class DocumentLimitsMigrationSqlTests(unittest.TestCase):
    def test_offline_upgrade_replaces_both_constraints(self):
        result = run_offline("upgrade", f"{PREVIOUS_REVISION}:{REVISION}")
        self.assertEqual(result.returncode, 0, result.stderr)
        sql = " ".join(result.stdout.split())
        statements = constraint_statements(EXPECTED_TYPES, NEW_LIMIT)
        for statement in statements:
            self.assertEqual(sql.count(statement), 1, sql)
        self.assertEqual([sql.index(statement) for statement in statements],
                         sorted(sql.index(statement) for statement in statements))
        self.assertIn(f"SET version_num='{REVISION}'", sql)
        self.assertNotIn("UPDATE documents", sql)

    def test_offline_downgrade_checks_both_guards_before_replacing_constraints(self):
        result = run_offline("downgrade", f"{REVISION}:{PREVIOUS_REVISION}")
        self.assertEqual(result.returncode, 0, result.stderr)
        sql = " ".join(result.stdout.split())
        self.assertIn("DO $$ BEGIN", sql)
        self.assertIn("IF EXISTS (SELECT 1 FROM documents WHERE NOT "
                      "(mime_type IN ('application/pdf', 'text/plain'))) THEN", sql)
        self.assertIn(f"IF EXISTS (SELECT 1 FROM documents WHERE size_bytes > {OLD_LIMIT}) THEN", sql)
        for message in (FORMAT_GUARD, SIZE_GUARD):
            self.assertIn(f"RAISE EXCEPTION '{message}';", sql)
            self.assertLess(sql.index(message), sql.index("ALTER TABLE documents"))
        self.assertLess(sql.index(FORMAT_GUARD), sql.index(SIZE_GUARD))
        statements = constraint_statements(OLD_TYPES, OLD_LIMIT)
        for statement in statements:
            self.assertEqual(sql.count(statement), 1, sql)
        self.assertEqual([sql.index(statement) for statement in statements],
                         sorted(sql.index(statement) for statement in statements))
        self.assertIn(f"SET version_num='{PREVIOUS_REVISION}'", sql)


class DocumentLimitsModelTests(unittest.TestCase):
    def test_mime_types_are_the_seven_unique_supported_values(self):
        self.assertIsInstance(DOCUMENT_MIME_TYPES, tuple)
        self.assertEqual(len(DOCUMENT_MIME_TYPES), 7)
        self.assertEqual(len(set(DOCUMENT_MIME_TYPES)), 7)
        self.assertEqual(set(DOCUMENT_MIME_TYPES), set(EXPECTED_TYPES))

    def test_metadata_constraints_agree_with_migration_sql(self):
        checks = {
            constraint.name: str(constraint.sqltext)
            for constraint in Document.__table__.constraints
            if isinstance(constraint, CheckConstraint)
        }
        self.assertEqual(set(re.findall(r"'([^']+)'", checks["ck_documents_mime_type"])),
                         set(EXPECTED_TYPES))
        self.assertEqual(checks["ck_documents_size"],
                         f"size_bytes >= 0 AND size_bytes <= {NEW_LIMIT}")
        result = run_offline("upgrade", f"{PREVIOUS_REVISION}:{REVISION}")
        self.assertEqual(result.returncode, 0, result.stderr)
        sql = " ".join(result.stdout.split())
        for name in ("ck_documents_mime_type", "ck_documents_size"):
            self.assertIn(f"ADD CONSTRAINT {name} CHECK ({checks[name]});", sql)

    def test_route_and_service_share_the_model_100_mib_limit(self):
        self.assertEqual(MAX_DOCUMENT_BYTES, NEW_LIMIT)
        self.assertEqual(upload_service.MAX_DOCUMENT_BYTES, MAX_DOCUMENT_BYTES)
        self.assertEqual(upload_route.MAX_DOCUMENT_BYTES, MAX_DOCUMENT_BYTES)


class DocumentLimitsMigrationPostgresTests(unittest.TestCase):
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
        self.engine = self.fixture.client.app.state.engine
        self.factory = self.fixture.client.app.state.session_factory
        self.config = Config(str(ROOT / "backend/alembic.ini"))
        environment = patch.dict(os.environ, {
            **fixtures.MIGRATION_ENV, "DATABASE_URL": self.fixture.database_url,
        })
        environment.start()
        self.addCleanup(environment.stop)
        command.downgrade(self.config, PREVIOUS_REVISION)
        self.legacy_checks = self.document_checks()
        self.insert_document("legacy-pdf", "application/pdf", OLD_LIMIT)
        self.insert_document("legacy-text", "text/plain", 0)
        before = self.document_rows()
        command.upgrade(self.config, "head")
        self.assertEqual(self.current_revision(), REVISION)
        self.assertEqual(self.document_rows(), before)

    def document_checks(self):
        """Read both document check definitions with a fresh schema inspector."""
        return {constraint["name"]: constraint["sqltext"]
                for constraint in inspect(self.engine).get_check_constraints("documents")
                if constraint["name"] in ("ck_documents_mime_type", "ck_documents_size")}

    def document_rows(self):
        """Snapshot every document column to detect unintended migration changes."""
        with self.engine.connect() as db:
            return db.execute(select(Document.__table__).order_by(Document.id)).all()

    def current_revision(self):
        """Read the committed revision from the disposable database."""
        with self.engine.connect() as db:
            return db.scalar(text("SELECT version_num FROM alembic_version"))

    def insert_document(self, document_id, mime_type, size):
        """Commit a valid project document except for the supplied constraint inputs."""
        with self.factory() as db:
            db.add(make_document(
                document_id, "project-alpha", mime_type=mime_type, size_bytes=size,
                uploaded_by_user_id="alpha", upload_request_id=document_id,
            ))
            db.commit()

    def assert_rejected(self, mime_type, size, constraint):
        """Require the named PostgreSQL check to reject an otherwise valid insert."""
        before = self.document_rows()
        with self.assertRaises(IntegrityError) as caught:
            self.insert_document(str(uuid4()), mime_type, size)
        self.assertEqual(caught.exception.orig.sqlstate, "23514")
        self.assertEqual(caught.exception.orig.diag.constraint_name, constraint)
        self.assertEqual(self.document_rows(), before)

    def assert_guard_preserves_database(self, message):
        """Require failed rollback to retain the revision, checks and all stored columns."""
        before_checks, before_rows = self.document_checks(), self.document_rows()
        with self.assertRaisesRegex(DBAPIError, message):
            command.downgrade(self.config, PREVIOUS_REVISION)
        self.assertEqual(self.current_revision(), REVISION)
        self.assertEqual(self.document_checks(), before_checks)
        self.assertEqual(self.document_rows(), before_rows)

    def assert_clean_downgrade_and_reupgrade(self):
        """Verify restored legacy boundaries and a subsequent upgrade without data changes."""
        before = self.document_rows()
        command.downgrade(self.config, PREVIOUS_REVISION)
        self.assertEqual(self.current_revision(), PREVIOUS_REVISION)
        self.assertEqual(self.document_checks(), self.legacy_checks)
        self.assertEqual(set(re.findall(r"'([^']+)'", self.legacy_checks["ck_documents_mime_type"])),
                         set(OLD_TYPES))
        self.assertIn(str(OLD_LIMIT), self.legacy_checks["ck_documents_size"])
        self.assertEqual(self.document_rows(), before)
        for mime_type in ADDED_TYPES:
            self.assert_rejected(mime_type, 1, "ck_documents_mime_type")
        self.assert_rejected("application/pdf", OLD_LIMIT + 1, "ck_documents_size")
        self.assert_rejected("text/plain", -1, "ck_documents_size")
        self.insert_document("old-boundary", "text/plain", OLD_LIMIT)
        before = self.document_rows()
        command.upgrade(self.config, "head")
        self.assertEqual(self.current_revision(), REVISION)
        self.assertEqual(self.document_rows(), before)
        for index, mime_type in enumerate(EXPECTED_TYPES):
            self.insert_document(f"reupgraded-{index}", mime_type, NEW_LIMIT)
        self.assert_rejected("application/pdf", NEW_LIMIT + 1, "ck_documents_size")

    def test_upgrade_accepts_every_mime_type_at_exactly_100_mib(self):
        for index, mime_type in enumerate(EXPECTED_TYPES):
            with self.subTest(mime_type=mime_type):
                document_id = f"format-{index}"
                self.insert_document(document_id, mime_type, NEW_LIMIT)
                with self.factory() as db:
                    document = db.get(Document, document_id)
                    self.assertEqual((document.mime_type, document.size_bytes), (mime_type, NEW_LIMIT))

    def test_upgrade_rejects_unknown_mime_negative_size_and_100_mib_plus_one(self):
        for mime_type, size, constraint in (
            ("application/pdf", NEW_LIMIT + 1, "ck_documents_size"),
            ("text/plain", -1, "ck_documents_size"),
            ("application/x-unknown", 1, "ck_documents_mime_type"),
        ):
            with self.subTest(mime_type=mime_type, size=size):
                self.assert_rejected(mime_type, size, constraint)

    def test_downgrade_refuses_each_new_format_then_succeeds_after_deletion(self):
        for index, mime_type in enumerate(ADDED_TYPES):
            with self.subTest(mime_type=mime_type):
                document_id = f"new-format-{index}"
                self.insert_document(document_id, mime_type, 1)
                self.assert_guard_preserves_database(FORMAT_GUARD)
                with self.engine.begin() as db:
                    db.execute(text("DELETE FROM documents WHERE id = :id"), {"id": document_id})
        self.assert_clean_downgrade_and_reupgrade()

    def test_downgrade_refuses_pdf_over_25_mib_then_succeeds_after_deletion(self):
        self.insert_document("large-pdf", "application/pdf", OLD_LIMIT + 1)
        self.assert_guard_preserves_database(SIZE_GUARD)
        with self.engine.begin() as db:
            db.execute(text("DELETE FROM documents WHERE id = 'large-pdf'"))
        self.assert_clean_downgrade_and_reupgrade()


class DocumentLimitsUploadRouteTests(unittest.TestCase):
    def setUp(self):
        self.session = MagicMock(spec=Session)
        self.blob_store = MagicMock()
        self.blob_store.put.return_value = "file:///private/upload.txt"
        self.app = FastAPI()
        self.app.state.settings = SimpleNamespace(
            auth_allowed_origins=(ORIGIN,), embedding_profile=SimpleNamespace(model_id="baai/bge-m3"),
        )
        self.app.state.blob_store = self.blob_store
        self.app.state.session_factory = MagicMock()
        self.app.state.session_factory.return_value.__enter__.return_value = self.session
        self.app.include_router(upload_route.router)
        self.client = TestClient(self.app, base_url=ORIGIN)
        self.addCleanup(self.client.close)
        self.client.cookies.set("ruvie_session", "limits-session")
        for target, kwargs in (
            ("ruvie.services.auth.AuthService.resolve_session", {
                "return_value": SimpleNamespace(user=SimpleNamespace(id="alpha"), csrf_token="limits-csrf"),
            }),
            ("ruvie.services.accounts.AdminAccountService.require_admin", {"return_value": None}),
            ("ruvie.services.documents.upload.DocumentUploadService._require_open_project", {}),
        ):
            replacement = patch(target, **kwargs)
            replacement.start()
            self.addCleanup(replacement.stop)
        receipt = patch.object(upload_service.DocumentUploadService, "_receipt_for", return_value=None)
        self.receipt = receipt.start()
        self.addCleanup(receipt.stop)

    def upload(self, url, content=b"x" * 10, *, declared=None):
        """Post a real multipart upload through the route and service validation."""
        headers = {"Origin": ORIGIN, "X-CSRF-Token": "limits-csrf"}
        if declared is not None:
            headers["Content-Length"] = str(declared)
        return self.client.post(
            url, headers=headers, data={"request_id": str(uuid4()), "title": "Size boundary"},
            files={"file": ("boundary.txt", content, "text/plain")},
        )

    def accept_receipt(self, size):
        """Stub only receipt lookup while retaining the real upload and persistence code."""
        self.receipt.side_effect = [None, DocumentView(
            document_id="accepted", title="Size boundary", original_filename="boundary.txt",
            mime_type="text/plain", size_bytes=size, status="pending",
            uploaded_at=datetime.now(timezone.utc), uploader_id="alpha",
            uploader_display_name="Alpha", error_code=None,
        )]

    def assert_too_large(self, response):
        """Require the exact size error contract without upload side effects."""
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json(), {"detail": {"code": "file_too_large"}})
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        self.blob_store.put.assert_not_called()
        self.session.add.assert_not_called()
        self.session.commit.assert_not_called()

    def test_both_routes_reject_limit_plus_one_through_real_service_validation(self):
        with patch.object(upload_route, "MAX_DOCUMENT_BYTES", 10), \
                patch.object(upload_service, "MAX_DOCUMENT_BYTES", 10):
            for url in URLS:
                with self.subTest(url=url):
                    self.assert_too_large(self.upload(url, b"x" * 11))

    def test_both_routes_accept_exact_limit_through_real_service_validation(self):
        with patch.object(upload_route, "MAX_DOCUMENT_BYTES", 10), \
                patch.object(upload_service, "MAX_DOCUMENT_BYTES", 10):
            for url in URLS:
                with self.subTest(url=url):
                    self.accept_receipt(10)
                    self.session.reset_mock()
                    self.blob_store.reset_mock()
                    response = self.upload(url)
                    self.assertEqual(response.status_code, 202, response.text)
                    self.assertEqual(response.json()["document"]["size_bytes"], 10)
                    self.blob_store.put.assert_called_once()
                    self.assertEqual(self.blob_store.put.call_args.kwargs["content"], b"x" * 10)
                    documents = [call.args[0] for call in self.session.add.call_args_list
                                 if isinstance(call.args[0], Document)]
                    self.assertEqual(len(documents), 1)
                    self.assertEqual(documents[0].size_bytes, 10)
                    self.session.commit.assert_called_once()

    def test_both_routes_bound_file_read_to_limit_plus_one(self):
        with patch.object(upload_route, "MAX_DOCUMENT_BYTES", 10), \
                patch.object(upload_service, "MAX_DOCUMENT_BYTES", 10), \
                patch.object(UploadFile, "read", autospec=True, side_effect=UploadFile.read) as read:
            for url in URLS:
                with self.subTest(url=url):
                    read.reset_mock()
                    self.assert_too_large(self.upload(url, b"x" * 100))
                    self.assertEqual(read.call_count, 1)
                    self.assertEqual(read.call_args.args[1], 11)

    def test_unpatched_content_length_over_limit_and_overhead_never_reads_body(self):
        declared = MAX_DOCUMENT_BYTES + upload_route._MULTIPART_OVERHEAD_BYTES + 1
        with patch("starlette.requests.Request.form", side_effect=AssertionError("body parsed")) as form, \
                patch("starlette.requests.Request.stream", side_effect=AssertionError("body read")) as stream:
            for url in URLS:
                with self.subTest(url=url):
                    self.assert_too_large(self.upload(url, declared=declared))
        form.assert_not_called()
        stream.assert_not_called()
        self.receipt.assert_not_called()

    def test_content_length_equal_to_limit_and_overhead_is_not_rejected(self):
        declared = MAX_DOCUMENT_BYTES + upload_route._MULTIPART_OVERHEAD_BYTES
        for url in URLS:
            with self.subTest(url=url):
                self.accept_receipt(10)
                response = self.upload(url, declared=declared)
                self.assertEqual(response.status_code, 202, response.text)


if __name__ == "__main__":
    unittest.main()
