"""Company library reads: the paged document list and one document's status."""
import base64
import binascii
from dataclasses import dataclass
from datetime import datetime
import json

from sqlalchemy import func, tuple_
from sqlalchemy.orm import Session

from ruvie.models import Document
from ruvie.services.documents.access import DocumentAccessService
from ruvie.services.documents.company_upload import (
    CompanyDocumentView,
    company_document_rows,
    company_document_status_sql,
    company_document_view,
)

MAX_PAGE_SIZE = 20
MAX_QUERY_LENGTH = 500
COMPANY_DOCUMENT_STATUSES = ("pending", "running", "ready", "failed")


class CompanyLibraryRequestError(ValueError):
    """A list parameter is unusable; ``code`` is always ``validation_error``."""

    def __init__(self) -> None:
        super().__init__("validation_error")
        self.code = "validation_error"


@dataclass(frozen=True)
class CompanyDocumentPage:
    """One page of readable company documents, newest first."""
    items: list[CompanyDocumentView]
    next_cursor: str | None


def _encode_cursor(created_at: datetime, document_id: str) -> str:
    """Encode the last row's sort key as an opaque URL-safe string."""
    raw = json.dumps([created_at.isoformat(), document_id], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, str]:
    """Return the sort key inside a cursor.

    Raises:
        CompanyLibraryRequestError: The cursor is not one this service produced.
    """
    try:
        if len(cursor) > 200:
            raise ValueError
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        created_at, document_id = json.loads(raw)
        if not isinstance(created_at, str) or not isinstance(document_id, str):
            raise ValueError
        moment = datetime.fromisoformat(created_at)
        if moment.tzinfo is None or not 0 < len(document_id) <= 36:
            raise ValueError
        return moment, document_id
    except (ValueError, TypeError, binascii.Error, UnicodeDecodeError):
        raise CompanyLibraryRequestError() from None


class CompanyDocumentListService:
    """List company documents through the database-backed readable predicate."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def list(
        self,
        user_id: str,
        *,
        query: str | None = None,
        status: str | None = None,
        cursor: str | None = None,
        limit: int = MAX_PAGE_SIZE,
    ) -> CompanyDocumentPage:
        """Return one page of company documents this user may read.

        Args:
            user_id: Trusted session identity; access is checked in SQL.
            query: Case-insensitive title text; ``%`` and ``_`` match literally.
            status: One of the four frontend states, filtered in SQL so pages stay exact.
            cursor: ``next_cursor`` from the previous page.
            limit: Page size from 1 to 20.

        Returns:
            Items newest first (ties by document ID) and the next cursor, or
            ``None`` on the last page.

        Raises:
            CompanyLibraryRequestError: A parameter is invalid or the cursor was altered.
        """
        query = (query or "").strip()
        if len(query) > MAX_QUERY_LENGTH or not 1 <= limit <= MAX_PAGE_SIZE:
            raise CompanyLibraryRequestError()
        if status is not None and status not in COMPANY_DOCUMENT_STATUSES:
            raise CompanyLibraryRequestError()

        readable = DocumentAccessService.readable_documents_statement(
            self.session, user_id
        ).with_only_columns(Document.id)
        statement = company_document_rows().where(Document.id.in_(readable))
        if query:
            statement = statement.where(
                func.lower(Document.title).contains(query.lower(), autoescape=True)
            )
        if status is not None:
            statement = statement.where(company_document_status_sql() == status)
        if cursor:
            created_at, document_id = _decode_cursor(cursor)
            statement = statement.where(
                tuple_(Document.created_at, Document.id) < tuple_(created_at, document_id)
            )
        rows = self.session.execute(
            statement.order_by(Document.created_at.desc(), Document.id.desc()).limit(limit + 1)
        ).all()
        items = [company_document_view(row) for row in rows[:limit]]
        next_cursor = None
        if len(rows) > limit:
            last = rows[limit - 1][0]
            next_cursor = _encode_cursor(last.created_at, last.id)
        return CompanyDocumentPage(items, next_cursor)

    def get(self, user_id: str, document_id: str) -> CompanyDocumentView | None:
        """Return one company document this user may read, or ``None``.

        A missing document, a project document and an unreadable document all give
        ``None``, so callers cannot tell them apart.
        """
        if not 0 < len(document_id) <= 36:
            return None
        readable = DocumentAccessService.readable_documents_statement(
            self.session, user_id
        ).with_only_columns(Document.id)
        row = self.session.execute(
            company_document_rows().where(Document.id == document_id, Document.id.in_(readable))
        ).first()
        return company_document_view(row) if row is not None else None
