from datetime import datetime

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.orm import Session

from ruvie.models import Document, Membership, Project, User


def open_project_condition():
    """Build a SQL condition on ``projects``: the project is neither archived nor purged.

    This is the only definition of an open project; project and document access
    both use it.
    """
    return and_(Project.archived_at.is_(None), Project.deleted_at.is_(None))


def _document_project_is_open():
    """Build a SQL condition: the document belongs to an open project."""
    return exists(select(1).where(Project.id == Document.project_id, open_project_condition()))


def _active_user(user_id: str, *conditions):
    """Build a SQL condition: this user exists, is active and meets ``conditions``.

    The account is read from the database, so a deactivated account loses access
    even while an old session is still open.
    """
    return exists(select(1).where(User.id == user_id, User.is_active.is_(True), *conditions))


class ProjectReadAccess:
    @staticmethod
    def readable_project_predicate(user_id: str):
        """Build a SQL condition on ``projects``: this user may open the project.

        A project is readable when it is not purged and the user is active and either
        an administrator, or a member of an open project. Both the role and the
        membership are read from the database on every query.
        """
        administrator = _active_user(user_id, User.system_role == "admin")
        member = exists(select(1).where(Membership.user_id == user_id, Membership.project_id == Project.id))
        return and_(
            Project.deleted_at.is_(None),
            _active_user(user_id),
            or_(administrator, and_(member, open_project_condition())),
        )


class CompanyLibraryAccess:
    @staticmethod
    def company_document_predicate(user_id: str):
        """Build a SQL condition: company documents are readable by any active user."""
        return and_(Document.scope == "company", _active_user(user_id))


class ProjectMemberAccess:
    @staticmethod
    def project_document_predicate(user_id: str):
        """Build a SQL condition: documents of an open project are readable by its active members.

        Archiving a project removes this access; restoring it gives it back.
        """
        membership = exists(select(1).select_from(Membership).join(
            Project, Project.id == Membership.project_id,
        ).where(
            Membership.user_id == user_id,
            Membership.project_id == Document.project_id,
            open_project_condition(),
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
    def chat_documents_statement(session: Session, user_id: str):
        """Return a query restricted to documents whose content may be given to a model.

        A document qualifies when this user may read it and it is in the company
        library or in an open project. Documents of an archived project are excluded
        for everyone, administrators included, although administrators can still read
        them. Use this for retrieval and for any reuse of earlier answers in a prompt.

        Returns:
            A ``select(Document)`` statement; always a subset of the readable documents.
        """
        return DocumentAccessService.readable_documents_statement(session, user_id).where(
            or_(Document.scope == "company", _document_project_is_open())
        )

    @staticmethod
    def conversation_documents_statement(session: Session, user_id: str, project_id: str | None):
        """Return the documents one conversation may give to a model.

        The conversation scope is an extra filter on the chat rules, never a grant:
        a project conversation uses the company library and its own project; a
        general conversation (``project_id`` None) uses the company library only.

        Args:
            session: Database session; kept so callers share one signature.
            user_id: Trusted identity from the authenticated session.
            project_id: The conversation's project as stored by the server, never a
                value sent by the client.

        Returns:
            A ``select(Document)`` statement; always a subset of ``chat_documents_statement``.
        """
        library = Document.scope == "company"
        if project_id is not None:
            library = or_(library, Document.project_id == project_id)
        return DocumentAccessService.chat_documents_statement(session, user_id).where(library)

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
