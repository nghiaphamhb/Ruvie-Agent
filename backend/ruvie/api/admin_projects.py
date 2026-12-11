"""Project administration HTTP boundary; project rules live in ``AdminProjectService``.

Every route needs an active administrator in the database. Writes also check, in
this order: Origin (before the body is read), session cookie, then CSRF token.
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import ValidationError
from sqlalchemy.orm import Session

from ruvie.api.admin import require_admin_write_access
from ruvie.api.security import check_origin
from ruvie.contracts.projects import (
    AddProjectMemberRequest,
    AdminProject,
    AdminProjectMember,
    AdminProjectMembers,
    AdminProjectsPage,
    CreateProjectRequest,
    PurgeProjectRequest,
    UpdateProjectRequest,
)
from ruvie.dependencies import get_admin_user_id, get_session
from ruvie.services.accounts import AdminRequired, AuthenticationRequired
from ruvie.services.projects import DEFAULT_PAGE_SIZE, AdminProjectService, ProjectError


def _error(status_code: int, code: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"detail": {"code": code}})


class ProjectAdminRoute(APIRoute):
    """Turn every failure into one ``{detail: {code}}`` body and forbid caching."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def safe_handler(request: Request):
            try:
                if request.method != "GET":
                    # Checked before the body is read.
                    check_origin(request, request.app.state.settings)
                response = await handler(request)
            except AuthenticationRequired:
                response = _error(401, "authentication_required")
            except AdminRequired:
                response = _error(403, "admin_required")
            except ProjectError as error:
                response = _error(error.status_code, error.code)
            except (RequestValidationError, ValidationError):
                # Input values are never echoed back.
                response = _error(422, "validation_error")
            except HTTPException as error:
                response = JSONResponse(status_code=error.status_code, content={"detail": error.detail})
            except Exception:
                # No SQL or exception text may leave this boundary.
                response = (_error(503, "service_unavailable") if request.method == "GET"
                            else _error(500, "project_update_failed"))
            response.headers["Cache-Control"] = "no-store"
            return response

        return safe_handler


router = APIRouter(prefix="/admin/projects", tags=["admin-projects"], route_class=ProjectAdminRoute)


@router.get("", response_model=AdminProjectsPage)
def list_projects(
    query: str | None = Query(None),
    state: str = Query("all"),
    cursor: str | None = Query(None),
    limit: int = Query(DEFAULT_PAGE_SIZE),
    actor_user_id: str = Depends(get_admin_user_id),
    db: Session = Depends(get_session),
) -> AdminProjectsPage:
    """GET /admin/projects?query=&state=active|archived|all&cursor=&limit= -> {items, next_cursor}."""
    return AdminProjectService(db).list(actor_user_id, query=query, state=state, cursor=cursor, limit=limit)


@router.post("", response_model=AdminProject, status_code=201)
def create_project(
    body: CreateProjectRequest,
    actor_user_id: str = Depends(require_admin_write_access),
    db: Session = Depends(get_session),
) -> AdminProject:
    """POST /admin/projects {code, name, description?} -> 201 AdminProject."""
    return AdminProjectService(db).create(actor_user_id, body)


@router.patch("/{project_id}", response_model=AdminProject)
def update_project(
    project_id: str,
    body: UpdateProjectRequest,
    actor_user_id: str = Depends(require_admin_write_access),
    db: Session = Depends(get_session),
) -> AdminProject:
    """PATCH /admin/projects/{id} {name?, description?} -> AdminProject; ``code`` cannot change."""
    return AdminProjectService(db).update(actor_user_id, project_id, body)


@router.post("/{project_id}/archive", response_model=AdminProject)
def archive_project(
    project_id: str,
    actor_user_id: str = Depends(require_admin_write_access),
    db: Session = Depends(get_session),
) -> AdminProject:
    """POST /admin/projects/{id}/archive -> AdminProject; already archived also returns 200."""
    return AdminProjectService(db).set_archived(actor_user_id, project_id, archived=True)


@router.post("/{project_id}/restore", response_model=AdminProject)
def restore_project(
    project_id: str,
    actor_user_id: str = Depends(require_admin_write_access),
    db: Session = Depends(get_session),
) -> AdminProject:
    """POST /admin/projects/{id}/restore -> AdminProject; already active also returns 200."""
    return AdminProjectService(db).set_archived(actor_user_id, project_id, archived=False)


@router.post("/{project_id}/purge", status_code=202)
def purge_project(
    project_id: str,
    body: PurgeProjectRequest,
    actor_user_id: str = Depends(require_admin_write_access),
    db: Session = Depends(get_session),
) -> Response:
    """POST /admin/projects/{id}/purge {confirm_code} -> 202 with no body; cannot be undone.

    The project must be archived and ``confirm_code`` must equal its code. Stored
    files are deleted later by the worker.
    """
    AdminProjectService(db).purge(actor_user_id, project_id, body.confirm_code)
    return Response(status_code=202)


@router.get("/{project_id}/members", response_model=AdminProjectMembers)
def list_members(
    project_id: str,
    actor_user_id: str = Depends(get_admin_user_id),
    db: Session = Depends(get_session),
) -> AdminProjectMembers:
    """GET /admin/projects/{id}/members -> {items: [{id, display_name, email, is_active, added_at}]}."""
    return AdminProjectService(db).list_members(actor_user_id, project_id)


@router.post("/{project_id}/members", response_model=AdminProjectMember, status_code=201)
def add_member(
    project_id: str,
    body: AddProjectMemberRequest,
    response: Response,
    actor_user_id: str = Depends(require_admin_write_access),
    db: Session = Depends(get_session),
) -> AdminProjectMember:
    """POST /admin/projects/{id}/members {user_id} -> 201 new member, 200 already a member."""
    member, created = AdminProjectService(db).add_member(actor_user_id, project_id, body.user_id)
    if not created:
        response.status_code = 200
    return member


@router.delete("/{project_id}/members/{user_id}", status_code=204)
def remove_member(
    project_id: str,
    user_id: str,
    actor_user_id: str = Depends(require_admin_write_access),
    db: Session = Depends(get_session),
) -> Response:
    """DELETE /admin/projects/{id}/members/{user_id} -> 204, also when the user was not a member."""
    AdminProjectService(db).remove_member(actor_user_id, project_id, user_id)
    return Response(status_code=204)
