from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    column,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base



class Project(Base):
    """Store one project; membership controls project listing and document reads.

    Lifecycle: active (``archived_at`` empty) → archived (can be restored) → purged
    (``deleted_at`` set, final). A purged row stays because audit events reference it.
    """
    __tablename__ = "projects"
    __table_args__ = (
        # A project can be purged only after it was archived.
        CheckConstraint(
            "deleted_at IS NULL OR (archived_at IS NOT NULL AND deleted_at >= archived_at)",
            name="ck_projects_lifecycle",
        ),
        # Codes are unique without regard to letter case ("ABC" and "abc" collide).
        Index("uq_projects_code_lower", func.lower(column("code")), unique=True),
        # Names are unique among projects that are not purged; a purged project
        # frees its name. Its code stays reserved (audit history refers to it).
        Index(
            "uq_projects_name_active",
            "name",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
            sqlite_where=text("deleted_at IS NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    code: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    # Empty string means "no description"; the column is never NULL.
    description: Mapped[str] = mapped_column(String(1000), nullable=False, server_default="")
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class Membership(Base):
    """One user's membership of one project; every member reads the project's documents."""
    __tablename__ = "memberships"
    __table_args__ = (
        UniqueConstraint("user_id", "project_id", name="uq_membership_user_project"),
        Index("ix_memberships_project_user", "project_id", "user_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class BlobDeletion(Base):
    """Queue one stored file for deletion after its documents were purged.

    A worker deletes the blob, then removes the row; on failure it increases
    ``attempt_count`` and moves ``next_attempt_at`` later. ``blob_uri`` is internal
    storage data and must never appear in an API response.
    """
    __tablename__ = "blob_deletions"
    __table_args__ = (
        UniqueConstraint("blob_uri", name="uq_blob_deletions_blob_uri"),
        CheckConstraint("attempt_count >= 0", name="ck_blob_deletions_attempt_count"),
        # PostgreSQL regex; skipped on the SQLite schema used by unit tests.
        CheckConstraint(
            "last_error_code ~ '^[a-z0-9_]{1,64}$'", name="ck_blob_deletions_error_code"
        ).ddl_if(dialect="postgresql"),
        Index("ix_blob_deletions_next_attempt", "next_attempt_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    blob_uri: Mapped[str] = mapped_column(String(2048), nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
