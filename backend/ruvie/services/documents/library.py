"""Document library reads: the paged list of any library and one company document's status.

``LibraryDocumentListService`` serves ``GET /documents?library=…``;
``CompanyDocumentListService.get`` serves ``GET /documents/{id}/status`` for documents of
any library (company or project) since F025. The old
``GET /documents/company`` list was removed in FE024-001.
(Before BE024 this module was ``company_library.py``.)
"""
import base64
import binascii
from dataclasses import dataclass
from datetime import datetime
import json

from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import Session

from ruvie.models import Document, Project
from ruvie.services.documents.access import DocumentAccessService, ProjectReadAccess
from ruvie.services.documents.library_view import (
    CompanyDocumentView,
    LibraryDocumentView,
    document_rows,
    company_document_status_sql,
    company_document_view,
    library_document_rows,
    library_document_view,
)

MAX_PAGE_SIZE = 20
MAX_QUERY_LENGTH = 500
COMPANY_DOCUMENT_STATUSES = ("pending", "running", "ready", "failed")
LIBRARIES = ("all", "company", "project")


class CompanyLibraryRequestError(ValueError):
    """A list parameter is unusable; ``code`` is always ``validation_error``."""

    def __init__(self) -> None:
        super().__init__("validation_error")
        self.code = "validation_error"


class LibraryProjectNotFound(LookupError):
    """The requested project library is missing, purged or not open to this user."""


@dataclass(frozen=True)
class LibraryDocumentPage:
    """One page of readable documents of any library, newest first."""
    items: list[LibraryDocumentView]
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


class LibraryDocumentListService:
    """List documents of one library through the database-backed readable predicate."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def list(
        self,
        user_id: str,
        *,
        library: str = "all",
        project_id: str | None = None,
        query: str | None = None,
        status: str | None = None,
        cursor: str | None = None,
        limit: int = MAX_PAGE_SIZE,
    ) -> LibraryDocumentPage:
        """Return one page of documents this user may read, narrowed to one library.

        The library only narrows the result: every item still passes the readable
        predicate, so a member never sees documents of an archived project here.

        Args:
            user_id: Trusted session identity; access is checked in SQL.
            library: ``all``, ``company`` or ``project``.
            project_id: Required with ``library=project`` and refused otherwise. It
                selects the library; it is not authorization.
            query: Case-insensitive title text; ``%`` and ``_`` match literally.
            status: One of the four frontend states, filtered in SQL so pages stay exact.
            cursor: ``next_cursor`` from the previous page.
            limit: Page size from 1 to 20.

        Returns:
            Items newest first (ties by document ID) and the next cursor, or
            ``None`` on the last page.

        Raises:
            CompanyLibraryRequestError: A parameter is invalid or the cursor was altered.
            LibraryProjectNotFound: The project is missing, purged or not open to this user.
        """
        query = (query or "").strip()
        if library not in LIBRARIES or len(query) > MAX_QUERY_LENGTH or not 1 <= limit <= MAX_PAGE_SIZE:
            raise CompanyLibraryRequestError()
        if status is not None and status not in COMPANY_DOCUMENT_STATUSES:
            raise CompanyLibraryRequestError()
        # A project ID belongs to the project library only; anything else is a contradiction.
        if (library == "project") != (project_id is not None):
            raise CompanyLibraryRequestError()
        decoded_cursor = _decode_cursor(cursor) if cursor else None

        statement = library_document_rows()
        if library == "company":
            statement = statement.where(Document.scope == "company")
        elif library == "project":
            if not 0 < len(project_id) <= 36 or self.session.scalar(select(Project.id).where(
                    Project.id == project_id, ProjectReadAccess.readable_project_predicate(user_id))) is None:
                raise LibraryProjectNotFound()
            statement = statement.where(Document.scope == "project", Document.project_id == project_id)

        readable = DocumentAccessService.readable_documents_statement(
            self.session, user_id
        ).with_only_columns(Document.id)
        statement = statement.where(Document.id.in_(readable))
        if query:
            statement = statement.where(
                func.lower(Document.title).contains(query.lower(), autoescape=True)
            )
        if status is not None:
            statement = statement.where(company_document_status_sql() == status)
        if decoded_cursor:
            created_at, document_id = decoded_cursor
            statement = statement.where(
                tuple_(Document.created_at, Document.id) < tuple_(created_at, document_id)
            )
        rows = self.session.execute(
            statement.order_by(Document.created_at.desc(), Document.id.desc()).limit(limit + 1)
        ).all()
        items = [library_document_view(row) for row in rows[:limit]]
        next_cursor = None
        if len(rows) > limit:
            last = rows[limit - 1][0]
            next_cursor = _encode_cursor(last.created_at, last.id)
        return LibraryDocumentPage(items, next_cursor)


class CompanyDocumentListService:
    """Read one document's status through the database-backed readable predicate.

    The name predates project libraries; documents of any scope are served.
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, user_id: str, document_id: str) -> CompanyDocumentView | None:
        """Return one document of any library that this user may read, or ``None``.

        Readability comes only from the readable-document predicate: company documents
        for any active user, project documents for active members of an open project, and
        any document for an active administrator. A missing document, an unreadable one
        and a malformed ID all give ``None``, so callers cannot tell them apart.

        Args:
            user_id: Trusted session identity.
            document_id: Client-supplied ID; it selects a document, it never grants access.

        Returns:
            The document's public view with its processing status, or ``None``.
        """
        if not 0 < len(document_id) <= 36:
            return None
        readable = DocumentAccessService.readable_documents_statement(
            self.session, user_id
        ).with_only_columns(Document.id)
        row = self.session.execute(
            document_rows().where(Document.id == document_id, Document.id.in_(readable))
        ).first()
        return company_document_view(row) if row is not None else None
