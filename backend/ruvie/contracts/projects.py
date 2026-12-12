"""Project administration contracts.

Request models only check types; the service checks values so each failure gets
the error code the API contract names (for example ``name_required``).
"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class CreateProjectRequest(BaseModel):
    """Fields of a new project; empty ``code`` or ``name`` are rejected by the service."""
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    code: str = ""
    name: str = ""
    description: str = ""


class UpdateProjectRequest(BaseModel):
    """Partial project change; only fields present in the body are applied.

    ``code`` is accepted by the model only so the service can reject it with
    ``code_immutable``: a project code never changes after creation.
    """
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    code: str | None = None
    name: str | None = None
    description: str | None = None


class PurgeProjectRequest(BaseModel):
    """Confirmation for a purge: the administrator types the project code again."""
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    confirm_code: str = Field(max_length=200)


class AddProjectMemberRequest(BaseModel):
    """The account to add to a project."""
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    user_id: str = Field(min_length=1, max_length=36)


class AdminProject(BaseModel):
    """Project as an administrator sees it, including archived state and counts."""
    id: str
    code: str
    name: str
    description: str
    archived_at: datetime | None
    member_count: int
    document_count: int
    created_at: datetime


class AdminProjectsPage(BaseModel):
    """One page of the admin project list; ``next_cursor`` is None on the last page."""
    items: list[AdminProject]
    next_cursor: str | None


class AdminProjectMember(BaseModel):
    """Project member as an administrator sees it; email is admin-only data."""
    id: str
    display_name: str
    email: str
    is_active: bool
    added_at: datetime


class AdminProjectMembers(BaseModel):
    """Every member of one project, ordered by display name."""
    items: list[AdminProjectMember]


class ProjectListItem(BaseModel):
    """One project the user may open, with the counts its list card shows.

    ``archived`` can be true only for an admin. ``document_count`` counts only the
    project documents this user may read.
    """
    id: str
    code: str
    name: str
    archived: bool
    description: str
    member_count: int
    document_count: int


class ProjectsResponse(BaseModel):
    """Projects the user may open, ordered by name."""
    items: list[ProjectListItem]


class ProjectDocumentCounts(BaseModel):
    """Number of readable project documents in each processing state."""
    pending: int
    running: int
    ready: int
    failed: int


class ProjectOverview(BaseModel):
    """Overview of one project for its members and administrators."""
    id: str
    code: str
    name: str
    description: str
    archived: bool
    member_count: int
    documents: ProjectDocumentCounts


class ProjectMember(BaseModel):
    """One project member; ``email`` is set only for an administrator and omitted otherwise."""
    id: str
    display_name: str
    email: str | None = None


class ProjectMembersResponse(BaseModel):
    """Members of one project, ordered by display name."""
    items: list[ProjectMember]
