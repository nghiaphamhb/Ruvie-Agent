"""Verify shared security error contracts without database resources."""

import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from ruvie.api.documents import router as documents_router
from ruvie.api.security import check_origin, verify_csrf
from ruvie.dependencies import get_authenticated_user_id


ORIGIN = "https://frontend.test"


def request_with(headers=None, app=None):
    """Build a real request with optional trusted application state and headers."""
    return Request({
        "type": "http", "http_version": "1.1", "method": "POST",
        "scheme": "https", "path": "/documents/retrieve", "query_string": b"",
        "headers": [(key.lower().encode(), value.encode())
                    for key, value in (headers or {}).items()],
        "app": app if app is not None else FastAPI(),
    })


class SharedSecurityErrorCodeTests(unittest.TestCase):
    """Exercise helper branches and their public HTTP serialization."""

    def assert_http_error(self, status, code, function, *args):
        """Assert an exact HTTP status and structured error detail."""
        with self.assertRaises(HTTPException) as raised:
            function(*args)
        self.assertEqual(raised.exception.status_code, status)
        self.assertIsInstance(raised.exception.detail, dict)
        self.assertEqual(raised.exception.detail, {"code": code})

    def test_missing_origin_is_forbidden(self):
        """Reject an absent Origin with its machine code."""
        self.assert_http_error(403, "origin_not_allowed", check_origin,
                               request_with(), SimpleNamespace(auth_allowed_origins=[ORIGIN]))

    def test_unlisted_origin_is_forbidden(self):
        """Reject empty and unconfigured origins with the same safe code."""
        for origin in ("", "https://untrusted.test"):
            with self.subTest(origin=origin):
                self.assert_http_error(403, "origin_not_allowed", check_origin,
                                       request_with({"Origin": origin}),
                                       SimpleNamespace(auth_allowed_origins=[ORIGIN]))

    def test_valid_origin_passes(self):
        """Accept configured origins with or without a trailing slash."""
        for origin in (ORIGIN, ORIGIN + "/"):
            with self.subTest(origin=origin):
                self.assertIsNone(check_origin(request_with({"Origin": origin}),
                                              SimpleNamespace(auth_allowed_origins=[ORIGIN])))

    def test_missing_csrf_cookie_is_unauthenticated_without_lookup(self):
        """Reject missing cookies before resolving a session."""
        with patch("ruvie.api.security.AuthService.resolve_session") as resolve:
            self.assert_http_error(401, "authentication_required", verify_csrf,
                                   request_with(), "actor", object())
            resolve.assert_not_called()

    def test_invalid_csrf_cookie_is_unauthenticated(self):
        """Reject an unresolvable cookie with a structured 401."""
        with patch("ruvie.api.security.AuthService.resolve_session", return_value=None) as resolve:
            self.assert_http_error(401, "authentication_required", verify_csrf,
                                   request_with({"Cookie": "ruvie_session=invalid"}),
                                   "actor", object())
            resolve.assert_called_once_with("invalid")

    def test_csrf_session_must_belong_to_actor(self):
        """Reject another user's session even when its CSRF token matches."""
        resolved = SimpleNamespace(user=SimpleNamespace(id="other"), csrf_token="secret")
        with patch("ruvie.api.security.AuthService.resolve_session", return_value=resolved):
            self.assert_http_error(401, "authentication_required", verify_csrf,
                                   request_with({"Cookie": "ruvie_session=valid",
                                                 "X-CSRF-Token": "secret"}), "actor", object())

    def test_missing_or_mismatched_csrf_is_forbidden(self):
        """Keep CSRF errors distinct from session authentication errors."""
        resolved = SimpleNamespace(user=SimpleNamespace(id="actor"), csrf_token="secret")
        with patch("ruvie.api.security.AuthService.resolve_session", return_value=resolved):
            for supplied in (None, "", "incorrect"):
                with self.subTest(supplied=supplied):
                    headers = {"Cookie": "ruvie_session=valid"}
                    if supplied is not None:
                        headers["X-CSRF-Token"] = supplied
                    self.assert_http_error(403, "csrf_invalid", verify_csrf,
                                           request_with(headers), "actor", object())

    def test_matching_session_and_csrf_pass(self):
        """Exercise the real token comparison for a valid actor session."""
        resolved = SimpleNamespace(user=SimpleNamespace(id="actor"), csrf_token="secret")
        with patch("ruvie.api.security.AuthService.resolve_session", return_value=resolved):
            self.assertIsNone(verify_csrf(request_with({"Cookie": "ruvie_session=valid",
                                                       "X-CSRF-Token": "secret"}),
                                          "actor", object()))

    def test_authenticated_dependency_rejects_missing_cookie_without_lookup(self):
        """Reject anonymous requests without opening a database session."""
        app = FastAPI()
        app.state.session_factory = Mock(side_effect=AssertionError("Unexpected database lookup"))
        with patch("ruvie.services.auth.AuthService.resolve_session") as resolve:
            self.assert_http_error(401, "authentication_required", get_authenticated_user_id,
                                   request_with(app=app))
            resolve.assert_not_called()
        app.state.session_factory.assert_not_called()

    def test_authenticated_dependency_rejects_cookie_without_factory(self):
        """Reject a cookie when no trusted session factory is available."""
        self.assert_http_error(401, "authentication_required", get_authenticated_user_id,
                               request_with({"Cookie": "ruvie_session=token"}))

    def test_authenticated_dependency_rejects_invalid_session(self):
        """Resolve an invalid token and return the exact authentication error."""
        app = FastAPI()
        app.state.session_factory = Mock(return_value=nullcontext(object()))
        with patch("ruvie.services.auth.AuthService.resolve_session", return_value=None) as resolve:
            self.assert_http_error(401, "authentication_required", get_authenticated_user_id,
                                   request_with({"Cookie": "ruvie_session=invalid"}, app))
            resolve.assert_called_once_with("invalid")

    def test_authenticated_dependency_caches_valid_identity(self):
        """Cache a resolved identity and bypass subsequent session lookups."""
        app = FastAPI()
        app.state.session_factory = Mock(return_value=nullcontext(object()))
        request = request_with({"Cookie": "ruvie_session=valid"}, app)
        resolved = SimpleNamespace(user=SimpleNamespace(id="actor"))
        with patch("ruvie.services.auth.AuthService.resolve_session", return_value=resolved) as resolve:
            self.assertEqual(get_authenticated_user_id(request), "actor")
            self.assertEqual(request.state.domain_user_id, "actor")
            self.assertEqual(get_authenticated_user_id(request), "actor")
            resolve.assert_called_once_with("valid")
        app.state.session_factory.assert_called_once_with()

    def test_trusted_cached_identity_needs_neither_cookie_nor_lookup(self):
        """Return server-cached identity before consulting the session factory."""
        app = FastAPI()
        app.state.session_factory = Mock(side_effect=AssertionError("Unexpected database lookup"))
        request = request_with(app=app)
        request.state.domain_user_id = "cached-actor"
        self.assertEqual(get_authenticated_user_id(request), "cached-actor")
        app.state.session_factory.assert_not_called()

    def test_real_retrieval_route_serializes_anonymous_error_without_database(self):
        """Serialize the real dependency's structured 401 through the retrieval router."""
        app = FastAPI()
        app.include_router(documents_router)
        app.state.session_factory = Mock(side_effect=AssertionError("Unexpected database lookup"))
        with TestClient(app) as client:
            response = client.post("/documents/retrieve", json={"query": "guide", "limit": 10})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), {"detail": {"code": "authentication_required"}})
        self.assertIsInstance(response.json()["detail"], dict)
        app.state.session_factory.assert_not_called()
