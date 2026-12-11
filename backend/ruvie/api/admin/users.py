"""Protected account administration HTTP boundary; account rules stay in the service."""
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from sqlalchemy.orm import Session

from ruvie.api.errors import SafeRoute
from ruvie.api.security import account_validation_detail, require_admin_write_access
from ruvie.contracts.admin import (
    AccountLookupRequest, AccountLookupResponse, CreateAccountRequest, CreateAccountResponse,
    AccountListRequest, AccountListResponse, AdminAccountSummary, UpdateAccountRequest,
    SetAccountActivityRequest,
)
from ruvie.dependencies import get_admin_user_id, get_session
from ruvie.services.accounts import (
    AccountNotFound, AdminAccountService, AdminRequired, AuthenticationRequired, EmailTaken,
    LastActiveAdmin, SelfDeactivationForbidden,
)


def _admin_fallback(request: Request) -> tuple[int, str]:
    """Pick the code for an unexpected failure from the operation being attempted."""
    if request.method == "POST":
        return (500, "account_creation_failed")
    if request.method == "PATCH":
        if request.scope.get("route").path.endswith("/activity"):
            return (503, "account_activity_unavailable")
        return (503, "account_update_unavailable")
    return (503, "account_lookup_unavailable")


class AdminRoute(SafeRoute):
    """Redact every admin error and forbid caching account metadata, including failed requests."""

    origin_code = "origin_not_allowed"
    origin_methods = frozenset({"POST", "PATCH"})
    validation_types = (RequestValidationError, ValidationError)
    errors = (
        (AuthenticationRequired, 401, "authentication_required"),
        (AdminRequired, 403, "admin_required"),
        (EmailTaken, 409, lambda error, request: {"code": "email_taken", "fields": {"email": "email_taken"}}),
        (AccountNotFound, 404, "account_not_found"),
        (LastActiveAdmin, 409, "last_active_admin"),
        (SelfDeactivationForbidden, 409, "self_deactivation_forbidden"),
    )

    def validation_detail(self, error, request):
        # Only allowlisted field names and error codes, never the submitted values.
        return account_validation_detail(error.errors())

    def fallback(self, request):
        # No SQL parameters, credentials or exception text may leave this boundary.
        return _admin_fallback(request)


router = APIRouter(prefix="/admin", tags=["admin"], route_class=AdminRoute)


@router.post("/users", response_model=CreateAccountResponse, status_code=201)
def create_account(
    body: CreateAccountRequest,
    actor_user_id: str = Depends(require_admin_write_access),
    db: Session = Depends(get_session),
) -> CreateAccountResponse:
    """POST /admin/users: identity/password/role -> safe recipient metadata; no session cookie."""
    result = AdminAccountService(db).create_account(actor_user_id, body)
    return CreateAccountResponse(user=result.user)


@router.get("/users", response_model=AccountLookupResponse)
def lookup_account(
    query: Annotated[AccountLookupRequest, Query()],
    actor_user_id: str = Depends(get_admin_user_id),
    db: Session = Depends(get_session),
) -> AccountLookupResponse:
    """GET /admin/users?email=...: exact normalized email -> zero or one safe summary."""
    return AdminAccountService(db).lookup_account(actor_user_id, query.email)


@router.get("/users/list", response_model=AccountListResponse)
def list_accounts(
    query: Annotated[AccountListRequest, Query()],
    actor_user_id: str = Depends(get_admin_user_id),
    db: Session = Depends(get_session),
) -> AccountListResponse:
    """GET /admin/users/list?q=an&page=1&page_size=20 -> users/total/page/page_size."""
    return AdminAccountService(db).list_accounts(actor_user_id, query)


@router.get("/users/{account_id}", response_model=CreateAccountResponse)
def get_account(
    account_id: str,
    actor_user_id: str = Depends(get_admin_user_id),
    db: Session = Depends(get_session),
) -> CreateAccountResponse:
    """GET /admin/users/{id}: read one safe account summary for reconciliation."""
    return CreateAccountResponse(user=AdminAccountService(db).get_account(actor_user_id, account_id))


@router.patch("/users/{account_id}", response_model=CreateAccountResponse)
def update_account(
    account_id: str,
    body: UpdateAccountRequest,
    actor_user_id: str = Depends(require_admin_write_access),
    db: Session = Depends(get_session),
) -> CreateAccountResponse:
    """PATCH /admin/users/{id}: update identity fields with Origin, CSRF and DB-backed admin."""
    result = AdminAccountService(db).update_account(actor_user_id, account_id, body)
    return CreateAccountResponse(user=result)


@router.patch("/users/{account_id}/activity", response_model=CreateAccountResponse)
def set_account_activity(
    account_id: str,
    body: SetAccountActivityRequest,
    actor_user_id: str = Depends(require_admin_write_access),
    db: Session = Depends(get_session),
) -> CreateAccountResponse:
    """PATCH /admin/users/{id}/activity: set an account's enabled state."""
    return CreateAccountResponse(
        user=AdminAccountService(db).set_account_activity(actor_user_id, account_id, body),
    )
