from datetime import datetime

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.orm import Session

from ruvie.models import Document, Membership, User


def _active_user(user_id: str, *conditions):
    """Build a SQL condition: this user exists, is active and meets ``conditions``.

    The account is read from the database, so a deactivated account loses access
    even while an old session is still open.
    """
    return exists(select(1).where(User.id == user_id, User.is_active.is_(True), *conditions))


class CompanyLibraryAccess:
    @staticmethod
    def company_document_predicate(user_id: str):
        """Build a SQL condition: company documents are readable by any active user."""
        return and_(Document.scope == "company", _active_user(user_id))


class ProjectMemberAccess:
    @staticmethod
    def project_document_predicate(user_id: str):
        """Build a SQL condition: project documents are readable by active project members."""
        membership = exists(select(1).where(
            Membership.user_id == user_id,
            Membership.project_id == Document.project_id,
        ))
        return and_(Document.scope == "project", membership, _active_user(user_id))


class AdministratorAccess:
    @staticmethod
    def administrator_predicate(user_id: str):
        """Build a SQL condition: an active administrator may read every document.

        The role is read from the database on every query, so a demoted
        administrator loses this access immediately.
        """
        return _active_user(user_id, User.system_role == "admin")


class DocumentAccessService:
    @staticmethod
    def readable_documents_statement(session: Session, user_id: str, *, at: datetime | None = None):
        """Return a query restricted to documents this user may read.

        A document is readable when it is in the company library, when the user is
        a member of its project, or when the user is an administrator; every branch
        requires an active account. Anything else is denied.

        Args:
            session: Database session; kept so callers share one signature.
            user_id: Trusted identity from the authenticated session.
            at: Unused since direct grants with an expiry were removed; kept so
                existing callers do not change.

        Returns:
            A ``select(Document)`` statement filtered by the readable predicate.
        """
        del session, at
        return select(Document).where(
            or_(
                CompanyLibraryAccess.company_document_predicate(user_id),
                ProjectMemberAccess.project_document_predicate(user_id),
                AdministratorAccess.administrator_predicate(user_id),
            )
        )

    @staticmethod
    def can_read_document(
        session: Session,
        user_id: str,
        document_id: str,
        *,
        at: datetime | None = None,
    ) -> bool:
        """Test one document against the same database-backed readable predicate."""
        statement = DocumentAccessService.readable_documents_statement(
            session, user_id, at=at
        ).where(Document.id == document_id)
        return session.scalar(statement) is not None
