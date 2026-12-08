from datetime import datetime, timezone

from sqlalchemy import Text, and_, cast, exists, false, func, or_, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from ruvie.models import AccessGrant, Document, Membership, Role, User


class MembershipRepository:

    @staticmethod
    def allowed_document_predicate(user_id: str, dialect_name: str):
        """Build a SQL role/membership condition; unsupported dialects deny access."""
        membership = select(1).select_from(Membership).join(Role, Role.id == Membership.role_id)
        if dialect_name == "postgresql":
            membership = membership.where(
                cast(Document.allowed_role_codes, postgresql.JSONB).op("@>")(
                    func.jsonb_build_array(cast(Role.code, Text))
                )
            )
        elif dialect_name == "sqlite":
            allowed_roles = func.json_each(Document.allowed_role_codes).table_valued("value").alias("allowed_roles")
            membership = membership.join(allowed_roles, allowed_roles.c.value == Role.code)
        else:
            # An unknown database dialect must deny access rather than weaken the ACL.
            return false()
        return exists(membership.where(
            Membership.user_id == user_id,
            Membership.project_id == Document.project_id,
        ))


class AccessGrantRepository:
    @staticmethod
    def active_document_read_predicate(user_id: str, at: datetime):
        """Build a SQL condition for direct read grants that have not expired."""
        return exists(
            select(1).where(
                AccessGrant.resource_type == "document",
                AccessGrant.resource_id == Document.id,
                AccessGrant.principal_type == "user",
                AccessGrant.principal_id == user_id,
                AccessGrant.permission == "read",
                or_(AccessGrant.expires_at.is_(None), AccessGrant.expires_at > at),
            )
        )


class CompanyLibraryAccess:
    @staticmethod
    def company_document_predicate(user_id: str):
        """Build a SQL condition: company documents are readable by any active user.

        The active flag is read from the database, so a deactivated account loses
        access even while an old session is still open.
        """
        return and_(
            Document.scope == "company",
            exists(select(1).where(User.id == user_id, User.is_active.is_(True))),
        )


class DocumentAccessService:
    @staticmethod
    def readable_documents_statement(session: Session, user_id: str, *, at: datetime | None = None):
        """Return a query restricted to documents this user may read.

        A document is readable through a membership role, an active direct grant,
        or, for the company library, an active account.
        """
        now = at or datetime.now(timezone.utc)
        return select(Document).where(
            or_(
                MembershipRepository.allowed_document_predicate(user_id, session.get_bind().dialect.name),
                AccessGrantRepository.active_document_read_predicate(user_id, now),
                CompanyLibraryAccess.company_document_predicate(user_id),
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
