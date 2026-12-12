"""Project reads for signed-in users; who may open a project is decided in the service."""
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from ruvie.api.errors import SafeRoute
from ruvie.contracts.projects import ProjectListItem, ProjectMembersResponse, ProjectOverview, ProjectsResponse
from ruvie.dependencies import get_authenticated_user_id, get_session
from ruvie.services.projects import ProjectListingService


router = APIRouter(prefix="/projects", tags=["projects"], route_class=SafeRoute)


def _not_found() -> HTTPException:
    # One answer for missing, not a member, archived (for members) and purged.
    # Not cacheable either: the same URL becomes readable when the user is added.
    return HTTPException(status_code=404, detail={"code": "project_not_found"},
                         headers={"Cache-Control": "no-store"})


@router.get("", response_model=ProjectsResponse)
def list_projects(
    response: Response,
    user_id: str = Depends(get_authenticated_user_id),
    session: Session = Depends(get_session),
) -> ProjectsResponse:
    """GET /projects -> {items: [{id, code, name, archived, description, member_count, document_count}]}.

    A member gets their active projects; an administrator gets every project that
    is not purged, archived ones included. ``document_count`` counts only documents
    the caller may read.
    """
    response.headers["Cache-Control"] = "no-store"
    projects = ProjectListingService(session).list_for_user(user_id)
    return ProjectsResponse(items=[
        ProjectListItem(id=p.id, code=p.code, name=p.name, archived=p.archived, description=p.description,
                        member_count=p.member_count, document_count=p.document_count)
        for p in projects
    ])


@router.get("/{project_id}", response_model=ProjectOverview)
def get_project(
    project_id: str,
    response: Response,
    user_id: str = Depends(get_authenticated_user_id),
    session: Session = Depends(get_session),
) -> ProjectOverview:
    """GET /projects/{id} -> overview with member count and document counts by state; 404 if not readable."""
    response.headers["Cache-Control"] = "no-store"
    overview = ProjectListingService(session).get_overview(user_id, project_id)
    if overview is None:
        raise _not_found()
    return overview


@router.get("/{project_id}/members", response_model=ProjectMembersResponse, response_model_exclude_none=True)
def list_project_members(
    project_id: str,
    response: Response,
    user_id: str = Depends(get_authenticated_user_id),
    session: Session = Depends(get_session),
) -> ProjectMembersResponse:
    """GET /projects/{id}/members -> {items: [{id, display_name}]}; an admin also gets ``email``."""
    response.headers["Cache-Control"] = "no-store"
    members = ProjectListingService(session).list_members(user_id, project_id)
    if members is None:
        raise _not_found()
    return ProjectMembersResponse(items=members)
