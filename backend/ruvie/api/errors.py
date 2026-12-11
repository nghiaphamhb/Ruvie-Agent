"""Shared error boundary for API routes: safe ``{detail: {code}}`` bodies and no caching.

Every route class in ``ruvie.api`` derives from ``SafeRoute`` and only declares what differs:
which Origin code to answer, which exceptions map to which status and code, and what to
answer for an unexpected failure. No exception text, SQL or request input leaves this boundary.

Example: a router whose service raises ``ThingMissing``::

    class ThingRoute(SafeRoute):
        errors = ((ThingMissing, 404, "thing_not_found"),)

    router = APIRouter(route_class=ThingRoute)
"""
from collections.abc import Callable
from typing import Any

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute

from ruvie.api.security import check_origin

# One row of ``SafeRoute.errors``: (exception types, status, code). The status may be
# a function of the error; the code may be a function of (error, request) returning
# either a code string or a complete ``detail`` dict.
ErrorRow = tuple[type[BaseException] | tuple[type[BaseException], ...],
                 int | Callable[[Any], int],
                 str | Callable[[Any, Request], str | dict]]


def error_response(status_code: int, detail: Any, headers: dict | None = None) -> JSONResponse:
    """Build the JSON body ``{"detail": detail}``."""
    return JSONResponse(status_code=status_code, content={"detail": detail}, headers=headers)


def _code_detail(code: str | dict) -> dict:
    """Wrap a bare code as ``{"code": code}``; a complete detail dict passes unchanged."""
    return {"code": code} if isinstance(code, str) else code


class SafeRoute(APIRoute):
    """Run a route inside one error boundary and forbid caching of every answer.

    Order of checks for each request:

    1. Origin, before the body is read, when ``origin_code`` is set and the method is
       in ``origin_methods``. A wrong Origin gives 403 ``origin_code``.
    2. ``before(request)``: a class hook for checks that must run before the handler.
    3. The handler. Its exception is answered by, in order: ``validation_types`` (422
       with ``validation_detail``), the ``errors`` table (first matching row wins, like an
       ``except`` chain), ``HTTPException`` (``http_detail``), then ``fallback``.
       When ``fallback`` returns ``None`` the exception propagates unchanged.

    Finally ``Cache-Control: no-store`` is added unless the handler set its own value.
    """

    origin_code: str | None = None
    origin_methods: frozenset[str] = frozenset({"POST", "PUT", "PATCH", "DELETE"})
    validation_types: tuple[type[BaseException], ...] = (RequestValidationError,)
    errors: tuple[ErrorRow, ...] = ()

    def before(self, request: Request) -> None:
        """Run route-specific checks before the handler; raise to answer early."""

    def validation_detail(self, error: Exception, request: Request) -> str | dict:
        """Return the 422 detail for invalid input; never echo the input."""
        return "validation_error"

    def http_detail(self, error: HTTPException, request: Request) -> Any:
        """Return the full detail for an ``HTTPException``; by default it passes unchanged."""
        return error.detail

    def fallback(self, request: Request) -> tuple[int, str] | None:
        """Return (status, code) for an unexpected failure, or ``None`` to re-raise."""
        return (503, "service_unavailable")

    def answer(self, error: Exception, request: Request) -> Response:
        """Map one exception to a safe response, or re-raise it when nothing applies."""
        if isinstance(error, self.validation_types):
            return error_response(422, _code_detail(self.validation_detail(error, request)))
        for types, status, code in self.errors:
            if isinstance(error, types):
                status = status(error) if callable(status) else status
                return error_response(status, _code_detail(code(error, request) if callable(code) else code))
        if isinstance(error, HTTPException):
            return error_response(error.status_code, self.http_detail(error, request), error.headers)
        unexpected = self.fallback(request)
        if unexpected is None:
            raise error
        status, code = unexpected
        return error_response(status, {"code": code})

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def safe_handler(request: Request) -> Response:
            try:
                if self.origin_code is not None and request.method in self.origin_methods:
                    try:
                        check_origin(request, request.app.state.settings)
                    except HTTPException:
                        return no_store(error_response(403, {"code": self.origin_code}))
                self.before(request)
                response = await handler(request)
            except Exception as error:  # Answered by the table or re-raised in answer().
                response = self.answer(error, request)
            return no_store(response)

        return safe_handler


def no_store(response: Response) -> Response:
    """Forbid caching unless the handler chose its own policy (e.g. ``private, no-store``)."""
    response.headers.setdefault("Cache-Control", "no-store")
    return response
