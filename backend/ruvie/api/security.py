"""Origin and CSRF checks for state-changing requests, plus account validation details."""
from fastapi import Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session

from ruvie.config import Settings
from ruvie.dependencies import get_admin_user_id, get_authenticated_user_id, get_session
from ruvie.services.auth import AuthService


def account_validation_detail(errors) -> dict:
    """Reduce body/query/contract validation issues to allowlisted field and error codes."""
    fields = {}
    for issue in errors:
        location = issue.get("loc", ())
        field = None
        if len(location) == 2 and location[0] in ("body", "query"):
            field = location[1]
        elif len(location) == 1:
            field = location[0]
        if field not in ("display_name", "email", "password", "system_role"):
            continue
        kind = issue["type"]
        code = "invalid_type"
        if kind == "missing":
            code = "required"
        elif kind in ("string_too_short", "string_too_long"):
            code = {"display_name": "name_length", "email": "email_length",
                    "password": "password_length"}.get(field, "invalid_type")
        elif kind == "value_error" and field == "email":
            code = "invalid_email"
        elif kind == "literal_error" and field == "system_role":
            code = "invalid_role"
        elif kind == "extra_forbidden":
            code = "unexpected_field"
        fields[field] = code
    # Never serialize input, context, arbitrary field names or exception text.
    detail = {"code": "validation_error"}
    if fields:
        detail["fields"] = fields
    return detail


class AccountCreationRoute(APIRoute):
    """Protect account writes from untrusted origins and reflected validation input."""
    def get_route_handler(self):
        """Check Origin before parsing; return only allowlisted field/error codes."""
        handler = super().get_route_handler()
        if not self.methods.intersection({"POST", "PATCH"}):
            return handler

        async def safe_account_creation(request: Request):
            try:
                check_origin(request, request.app.state.settings)
            except HTTPException:
                return JSONResponse(status_code=403, content={"detail": {"code": "origin_not_allowed"}})
            try:
                return await handler(request)
            except RequestValidationError as error:
                return JSONResponse(status_code=422, content={"detail": account_validation_detail(error.errors())})

        return safe_account_creation


def check_origin(request: Request, settings: Settings) -> None:
    """Allow writes only from configured browser origins.

    Raises:
        HTTPException: 403 with ``{"code": "origin_not_allowed"}`` when Origin is
            missing or not configured.
    """
    origin = request.headers.get("origin", "").rstrip("/")
    if not origin or origin not in settings.auth_allowed_origins:
        raise HTTPException(status_code=403, detail={"code": "origin_not_allowed"})


def verify_csrf(request: Request, user_id: str, session: Session) -> None:
    """Match the session cookie user and the X-CSRF-Token header.

    Raises:
        HTTPException: 401 with ``{"code": "authentication_required"}`` when the
            cookie session is missing, invalid or belongs to another user; 403 with
            ``{"code": "csrf_invalid"}`` when the token does not match.
    """
    token = request.cookies.get("ruvie_session")
    resolved = AuthService(session).resolve_session(token) if token else None
    if resolved is None or resolved.user.id != user_id:
        raise HTTPException(status_code=401, detail={"code": "authentication_required"})
    if not AuthService.verify_csrf(resolved.csrf_token, request.headers.get("x-csrf-token")):
        raise HTTPException(status_code=403, detail={"code": "csrf_invalid"})


def require_write_access(
    request: Request,
    user_id: str = Depends(get_authenticated_user_id),
    db: Session = Depends(get_session),
) -> str:
    """Return the signed-in user after checking the CSRF token for this cookie identity.

    The route class checks Origin before the body is parsed.
    """
    verify_csrf(request, user_id, db)
    return user_id


def require_admin_write_access(
    request: Request,
    actor_user_id: str = Depends(get_admin_user_id),
    db: Session = Depends(get_session),
) -> str:
    """Return the current administrator after checking the CSRF token for this cookie identity.

    Raises:
        AdminRequired: The signed-in user is not an active administrator.
        HTTPException: 401 ``authentication_required`` or 403 ``csrf_invalid``.
    """
    verify_csrf(request, actor_user_id, db)
    return actor_user_id
