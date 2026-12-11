from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class RetrievalBody(BaseModel):
    """Retrieval JSON: {query, limit?}; identity/access are resolved by the server."""
    query: str
    limit: int = 10


class CompanyDocumentUploader(BaseModel):
    """Uploader shown in the library; no email or role."""
    id: str
    display_name: str


class CompanyDocument(BaseModel):
    """Company library document as the frontend sees it; no blob, project or embedding data."""
    document_id: str
    title: str
    original_filename: str
    mime_type: str
    size_bytes: int
    status: Literal["pending", "running", "ready", "failed"]
    uploaded_at: datetime
    uploader: CompanyDocumentUploader | None
    error_code: str | None


class CompanyDocumentUploadReceipt(BaseModel):
    """202 upload answer; the same request_id always returns the first document."""
    request_id: str
    document: CompanyDocument


class LibraryProject(BaseModel):
    """Project of a project-library document; sent only with a document the user may read."""
    id: str
    code: str
    name: str
    archived: bool


class LibraryRef(BaseModel):
    """Library a document belongs to; ``project`` is null for the company library."""
    type: Literal["company", "project"]
    project: LibraryProject | None


class LibraryDocument(CompanyDocument):
    """Document of any library: the company document fields plus its library."""
    library: LibraryRef


class LibraryDocumentsPage(BaseModel):
    """One page of ``GET /documents``, newest first; ``next_cursor`` is null on the last page."""
    items: list[LibraryDocument]
    next_cursor: str | None


class CompanyDocumentProcessingStatus(BaseModel):
    """Processing state of one readable company document."""
    document_id: str
    status: Literal["pending", "running", "ready", "failed"]
    error_code: str | None
