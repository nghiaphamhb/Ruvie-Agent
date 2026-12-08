"""Public document view and the four-state status shared by upload and library reads."""
from dataclasses import dataclass
from datetime import datetime
import re

from sqlalchemy import Select, func, select

from ruvie.models import Document, IngestionJob, IngestionJobState, User

_SAFE_ERROR_CODE = re.compile(r"^[a-z0-9_]{1,64}$")


@dataclass(frozen=True)
class CompanyDocumentView:
    """Public fields of one document; never holds the blob URI or project."""
    document_id: str
    title: str
    original_filename: str
    mime_type: str
    size_bytes: int
    status: str
    uploaded_at: datetime
    uploader_id: str | None
    uploader_display_name: str | None
    error_code: str | None


def company_document_status(job_state: IngestionJobState | None) -> str:
    """Return the job state as one of the four frontend states; no job reads as ``pending``."""
    return job_state.value if job_state is not None else "pending"


def company_document_status_sql():
    """Return a SQL expression equal to ``company_document_status`` for filtering.

    Use it on a statement built from ``document_rows`` or ``company_document_rows``.
    """
    return func.coalesce(IngestionJob.state, IngestionJobState.PENDING)


def safe_error_code(value: str | None) -> str | None:
    """Return a job error code only when it matches the safe pattern."""
    return value if value is not None and _SAFE_ERROR_CODE.fullmatch(value) else None


def document_rows() -> Select:
    """Select documents of any scope with their job and uploader.

    This applies no read authorization; callers add the readable-document predicate
    or an uploader condition before running it.
    """
    return (
        select(Document, IngestionJob, User)
        .outerjoin(IngestionJob, IngestionJob.document_id == Document.id)
        .outerjoin(User, User.id == Document.uploaded_by_user_id)
    )


def company_document_rows() -> Select:
    """Select company-library documents only; see ``document_rows``."""
    return document_rows().where(Document.scope == "company")


def company_document_view(row) -> CompanyDocumentView:
    """Build the public view from one ``document_rows`` result row."""
    document, job, uploader = row
    return CompanyDocumentView(
        document_id=document.id,
        title=document.title,
        original_filename=document.original_filename or "",
        mime_type=document.mime_type,
        size_bytes=document.size_bytes,
        status=company_document_status(job.state if job else None),
        uploaded_at=document.created_at,
        uploader_id=uploader.id if uploader else None,
        uploader_display_name=uploader.display_name if uploader else None,
        error_code=safe_error_code(job.error_code) if job else None,
    )
