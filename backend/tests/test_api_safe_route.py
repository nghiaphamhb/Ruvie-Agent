"""Shared API error boundary (SafeRoute) and the routes it newly protects."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import APIRouter, FastAPI, Query
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import BaseModel

from ruvie.api.admin.documents import router as admin_documents_router
from ruvie.api.documents import library_router, router as documents_router
from ruvie.api.errors import SafeRoute
from ruvie.api.projects import router as projects_router
from ruvie.dependencies import get_authenticated_user_id, get_blob_store, get_session
from ruvie.services.documents.content import DocumentContent

ORIGIN = "http://ok.test"


class Base(Exception):
    pass


class Specific(Base):
    pass


class Thing(BaseModel):
    name: str


class OrderedRoute(SafeRoute):
    origin_code = "origin_bad"
    errors = ((Specific, 409, "specific"), (Base, 400, "base"))


class PropagatingRoute(SafeRoute):
    def fallback(self, request):
        return None


def _client(route_class) -> TestClient:
    router = APIRouter(route_class=route_class)

    @router.get("/fail")
    def fail(kind: str = Query(...)):
        raise {"specific": Specific, "base": Base, "other": RuntimeError}[kind]("secret text")

    @router.get("/own-cache")
    def own_cache():
        return JSONResponse({"ok": True}, headers={"Cache-Control": "private, no-store"})

    @router.post("/thing")
    def thing(body: Thing):
        return {"ok": True}

    app = FastAPI()
    app.state.settings = SimpleNamespace(auth_allowed_origins=(ORIGIN,))
    app.include_router(router)
    return TestClient(app, raise_server_exceptions=False)


class SafeRouteTests(unittest.TestCase):
    def test_first_matching_row_wins(self):
        client = _client(OrderedRoute)
        for kind, status, code in (("specific", 409, "specific"), ("base", 400, "base")):
            response = client.get(f"/fail?kind={kind}")
            self.assertEqual((response.status_code, response.json()), (status, {"detail": {"code": code}}))
            self.assertEqual(response.headers["cache-control"], "no-store")

    def test_unexpected_error_uses_fallback_without_text(self):
        response = _client(OrderedRoute).get("/fail?kind=other")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": {"code": "service_unavailable"}})
        self.assertNotIn("secret", response.text)

    def test_no_fallback_lets_the_error_propagate(self):
        response = _client(PropagatingRoute).get("/fail?kind=other")
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("secret", response.text)

    def test_handler_cache_policy_is_kept(self):
        response = _client(OrderedRoute).get("/own-cache")
        self.assertEqual(response.headers["cache-control"], "private, no-store")

    def test_origin_is_checked_before_the_body_is_parsed(self):
        client = _client(OrderedRoute)
        response = client.post("/thing", json={}, headers={"Origin": "http://evil.test"})
        self.assertEqual((response.status_code, response.json()), (403, {"detail": {"code": "origin_bad"}}))
        response = client.post("/thing", json={"name": 5}, headers={"Origin": ORIGIN})
        self.assertEqual((response.status_code, response.json()), (422, {"detail": {"code": "validation_error"}}))


def _app(router) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_authenticated_user_id] = lambda: "employee"
    app.dependency_overrides[get_session] = lambda: None
    app.dependency_overrides[get_blob_store] = lambda: None
    return TestClient(app, raise_server_exceptions=False)


class DocumentRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = _app(documents_router)

    def test_openapi_uses_document_tags_and_schema_names(self):
        app = FastAPI()
        app.include_router(library_router)
        app.include_router(admin_documents_router)
        schema = app.openapi()
        for path, method in (
            ("/documents", "get"),
            ("/documents/{document_id}/status", "get"),
            ("/admin/documents/company", "post"),
            ("/admin/documents/projects/{project_id}", "post"),
        ):
            with self.subTest(path=path, method=method):
                tags = schema["paths"][path][method]["tags"]
                self.assertIn("documents", tags)
                self.assertNotIn("company-documents", tags)
        schemas = schema["components"]["schemas"]
        for current, previous in (
            ("DocumentSummary", "CompanyDocument"),
            ("DocumentUploadReceipt", "CompanyDocumentUploadReceipt"),
            ("DocumentProcessingStatus", "CompanyDocumentProcessingStatus"),
        ):
            with self.subTest(schema=current):
                self.assertIn(current, schemas)
                self.assertNotIn(previous, schemas)

    def test_unexpected_content_failure_is_redacted(self):
        with patch("ruvie.api.documents.DocumentContentService.read", side_effect=RuntimeError("sql secret")):
            response = self.client.get("/documents/d1/content")
        self.assertEqual((response.status_code, response.json()), (503, {"detail": {"code": "service_unavailable"}}))
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_content_keeps_its_own_headers(self):
        content = DocumentContent("a.txt", "text/plain", b"hello")
        with patch("ruvie.api.documents.DocumentContentService.read", return_value=content):
            response = self.client.get("/documents/d1/content")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        self.assertEqual(response.headers["content-security-policy"], "sandbox")

    def test_invalid_content_query_is_not_echoed(self):
        response = self.client.get("/documents/d1/content?download=maybe-secret")
        self.assertEqual((response.status_code, response.json()), (422, {"detail": {"code": "validation_error"}}))
        self.assertNotIn("maybe-secret", response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")


class ProjectRouteTests(unittest.TestCase):
    def test_unexpected_failure_is_redacted(self):
        client = _app(projects_router)
        with patch("ruvie.api.projects.ProjectListingService.list_for_user", side_effect=RuntimeError("sql secret")):
            response = client.get("/projects")
        self.assertEqual((response.status_code, response.json()), (503, {"detail": {"code": "service_unavailable"}}))
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_not_found_keeps_its_code(self):
        client = _app(projects_router)
        with patch("ruvie.api.projects.ProjectListingService.get_overview", return_value=None):
            response = client.get("/projects/p1")
        self.assertEqual((response.status_code, response.json()), (404, {"detail": {"code": "project_not_found"}}))
        self.assertEqual(response.headers["cache-control"], "no-store")


if __name__ == "__main__":
    unittest.main()
