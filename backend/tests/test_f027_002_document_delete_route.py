"""Verify F027-002 document deletion HTTP contracts without a database."""

from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

from ruvie.api.admin.documents import router
from ruvie.services.accounts import AdminRequired, AuthenticationRequired
from ruvie.services.documents.deletion import DocumentNotFoundError

ORIGIN = "https://document-delete.test"
TOKEN = "document-delete-session"
CSRF = "document-delete-csrf"
DOCUMENT_ID = "document-to-delete"
URL = f"/admin/documents/{DOCUMENT_ID}"


class DocumentDeleteRouteTests(unittest.TestCase):
    def setUp(self):
        self.session = MagicMock(spec=Session)
        self.app = FastAPI()
        self.app.state.settings = SimpleNamespace(auth_allowed_origins=(ORIGIN,))
        self.app.state.session_factory = MagicMock()
        self.app.state.session_factory.return_value.__enter__.return_value = self.session
        self.app.include_router(router)
        self.client = TestClient(self.app, base_url=ORIGIN)
        self.addCleanup(self.client.close)
        self.client.cookies.set("ruvie_session", TOKEN)
        self.resolved = SimpleNamespace(user=SimpleNamespace(id="admin"), csrf_token=CSRF)
        resolver = patch(
            "ruvie.services.auth.AuthService.resolve_session",
            side_effect=lambda token: self.resolved if token == TOKEN else None,
        )
        self.resolve_session = resolver.start()
        self.addCleanup(resolver.stop)
        service = patch("ruvie.api.admin.documents.DocumentDeletionService", autospec=True)
        self.service_class = service.start()
        self.addCleanup(service.stop)
        self.delete = self.service_class.return_value.delete

    def request(self, *, url=URL, origin=ORIGIN, csrf=CSRF):
        """Send a deletion through the real Origin, session and CSRF checks."""
        headers = {}
        if origin is not None:
            headers["Origin"] = origin
        if csrf is not None:
            headers["X-CSRF-Token"] = csrf
        return self.client.delete(url, headers=headers)

    def assert_contract(self, response, status, code=None):
        """Require the exact response body and forbid cached or private details."""
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        if code is None:
            self.assertEqual(response.content, b"")
        else:
            self.assertEqual(response.json(), {"detail": {"code": code}})
        for secret in ("blob_uri", "file://", "DELETE FROM", "private-sql-error"):
            self.assertNotIn(secret, response.text)

    def test_success_returns_empty_204_and_passes_trusted_actor(self):
        self.assert_contract(self.request(), 204)
        self.service_class.assert_called_once_with(self.session)
        self.delete.assert_called_once_with("admin", DOCUMENT_ID)
        self.assertEqual(self.resolve_session.call_count, 2)

    def test_unknown_document_returns_document_not_found(self):
        self.delete.side_effect = DocumentNotFoundError("file:///private/blob_uri")
        self.assert_contract(self.request(), 404, "document_not_found")
        self.delete.assert_called_once_with("admin", DOCUMENT_ID)

    def test_second_delete_returns_document_not_found(self):
        self.delete.side_effect = [None, DocumentNotFoundError(DOCUMENT_ID)]
        self.assert_contract(self.request(), 204)
        self.assert_contract(self.request(), 404, "document_not_found")
        self.assertEqual(self.delete.call_count, 2)

    def test_overlong_id_uses_document_not_found_contract(self):
        document_id = "x" * 200
        self.delete.side_effect = DocumentNotFoundError(document_id)
        self.assert_contract(self.request(url=f"/admin/documents/{document_id}"), 404, "document_not_found")
        self.delete.assert_called_once_with("admin", document_id)

    def test_non_admin_returns_admin_required(self):
        self.resolved.user.id = "employee"
        self.delete.side_effect = AdminRequired()
        self.assert_contract(self.request(), 403, "admin_required")
        self.delete.assert_called_once_with("employee", DOCUMENT_ID)

    def test_actor_invalidated_in_service_returns_authentication_required(self):
        self.delete.side_effect = AuthenticationRequired()
        self.assert_contract(self.request(), 401, "authentication_required")
        self.delete.assert_called_once_with("admin", DOCUMENT_ID)

    def test_missing_session_never_calls_service(self):
        self.client.cookies.clear()
        self.assert_contract(self.request(csrf=None), 401, "authentication_required")
        self.resolve_session.assert_not_called()
        self.service_class.assert_not_called()

    def test_invalid_session_precedes_csrf_and_never_calls_service(self):
        self.client.cookies.set("ruvie_session", "invalid")
        self.assert_contract(self.request(csrf="invalid"), 401, "authentication_required")
        self.service_class.assert_not_called()

    def test_bad_and_missing_origin_precede_session_and_never_call_service(self):
        self.client.cookies.clear()
        for origin in ("https://evil.test", None):
            with self.subTest(origin=origin):
                self.assert_contract(self.request(origin=origin, csrf=None), 403, "origin_not_allowed")
        self.resolve_session.assert_not_called()
        self.service_class.assert_not_called()

    def test_bad_and_missing_csrf_never_call_service(self):
        for csrf in ("incorrect", None, ""):
            with self.subTest(csrf=csrf):
                self.assert_contract(self.request(csrf=csrf), 403, "csrf_invalid")
        self.assertGreater(self.resolve_session.call_count, 0)
        self.service_class.assert_not_called()

    def test_unexpected_database_error_returns_redacted_document_delete_failed(self):
        self.delete.side_effect = ProgrammingError(
            "DELETE FROM documents WHERE blob_uri = 'file:///private/document'",
            {"document_id": DOCUMENT_ID},
            RuntimeError("private-sql-error"),
        )
        self.assert_contract(self.request(), 500, "document_delete_failed")
        self.delete.assert_called_once_with("admin", DOCUMENT_ID)

    def test_unexpected_non_database_error_returns_document_delete_failed(self):
        self.delete.side_effect = RuntimeError("private-sql-error file:///private/blob_uri")
        self.assert_contract(self.request(), 500, "document_delete_failed")

    def test_openapi_exposes_delete_with_documents_tag(self):
        operation = self.app.openapi()["paths"]["/admin/documents/{document_id}"]["delete"]
        self.assertEqual(operation["tags"], ["documents"])
        self.assertIn("204", operation["responses"])
        self.assertNotIn("content", operation["responses"]["204"])


if __name__ == "__main__":
    unittest.main()
