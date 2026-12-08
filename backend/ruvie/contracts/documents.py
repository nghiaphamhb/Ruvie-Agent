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


class CompanyDocumentsPage(BaseModel):
    """One list page, newest first; ``next_cursor`` is opaque and null on the last page."""
    items: list[CompanyDocument]
    next_cursor: str | None


class CompanyDocumentProcessingStatus(BaseModel):
    """Processing state of one readable company document."""
    document_id: str
    status: Literal["pending", "running", "ready", "failed"]
    error_code: str | None
