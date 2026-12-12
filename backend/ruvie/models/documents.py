from datetime import datetime
from enum import Enum

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum as SqlEnum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base

# Largest accepted upload (100 MiB); the database rejects larger documents too.
MAX_DOCUMENT_BYTES = 104_857_600

# File types the database accepts; upload detection decides which of them it produces.
DOCUMENT_MIME_TYPES = (
    "application/pdf",
    "text/plain",
    "text/csv",
    "text/markdown",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
)
_MIME_TYPE_SQL = ", ".join(f"'{mime_type}'" for mime_type in DOCUMENT_MIME_TYPES)


class IngestionJobState(str, Enum):
    """The only processing status of a document; only ``ready`` documents are searchable."""
    PENDING = "pending"
    RUNNING = "running"
    READY = "ready"
    FAILED = "failed"


class Document(Base):
    """One uploaded file in the company library or a project.

    Every upload creates a new document. The file columns never change after the
    upload; processing state lives on the document's ingestion job. A ``project``
    document is read by the project's members; a ``company`` document has no project.
    A project with documents cannot be deleted (``RESTRICT``).
    """
    __tablename__ = "documents"
    __table_args__ = (
        Index("ix_documents_project_created", "project_id", "created_at", "id"),
        Index("ix_documents_scope_created", "scope", "created_at", "id"),
        UniqueConstraint("uploaded_by_user_id", "upload_request_id", name="uq_documents_upload_request"),
        CheckConstraint("scope IN ('project', 'company')", name="ck_documents_scope"),
        CheckConstraint(
            "(scope = 'project' AND project_id IS NOT NULL) OR (scope = 'company' AND project_id IS NULL)",
            name="ck_documents_scope_project",
        ),
        CheckConstraint(f"mime_type IN ({_MIME_TYPE_SQL})", name="ck_documents_mime_type"),
        CheckConstraint(f"size_bytes >= 0 AND size_bytes <= {MAX_DOCUMENT_BYTES}", name="ck_documents_size"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    # Empty only for company documents (ck_documents_scope_project).
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT", name="fk_documents_project_id"), nullable=True
    )
    scope: Mapped[str] = mapped_column(
        String(20), nullable=False, default="project", server_default="project"
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    original_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Detected by the server from the bytes, never taken from the client.
    mime_type: Mapped[str] = mapped_column(String(255), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # Private storage reference; only backend services use it after authorization.
    blob_uri: Mapped[str] = mapped_column(String(2048), nullable=False)
    uploaded_by_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL", name="fk_documents_uploaded_by_user_id"), nullable=True
    )
    # A repeated upload request returns the first receipt instead of a new document.
    upload_request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embedding_model_id: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class IngestionJob(Base):
    """One job per document with bounded attempts and a heartbeat timestamp."""
    __tablename__ = "ingestion_jobs"
    __table_args__ = (
        UniqueConstraint("document_id", name="uq_ingestion_job_document"),
        CheckConstraint("attempt_count >= 0", name="ck_ingestion_job_attempt_count"),
        # PostgreSQL regex; skipped on the SQLite schema used by unit tests.
        CheckConstraint(
            "error_code ~ '^[a-z0-9_]{1,64}$'", name="ck_ingestion_job_error_code"
        ).ddl_if(dialect="postgresql"),
        Index("ix_ingestion_jobs_state_created", "state", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE", name="fk_ingestion_jobs_document_id"), nullable=False
    )
    state: Mapped[IngestionJobState] = mapped_column(
        SqlEnum(
            IngestionJobState,
            name="ingestion_job_state",
            create_constraint=True,
            values_callable=lambda enum_type: [member.value for member in enum_type],
        ),
        nullable=False,
        default=IngestionJobState.PENDING,
        server_default=IngestionJobState.PENDING.value,
    )
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # Safe code shown to users; never provider or exception text.
    error_code: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class DocumentChunk(Base):
    """Immutable text, vector, character offsets and PDF pages of one document."""
    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "ordinal", name="uq_document_chunk_document_ordinal"),
        CheckConstraint("ordinal >= 0", name="ck_document_chunk_ordinal"),
        CheckConstraint("start_offset >= 0 AND end_offset >= start_offset", name="ck_document_chunk_offsets"),
        CheckConstraint(
            # Both NULL (text) or both set; a NULL comparison alone would pass a CHECK.
            "(page_start IS NULL AND page_end IS NULL) OR "
            "(page_start IS NOT NULL AND page_end IS NOT NULL AND page_start >= 1 AND page_end >= page_start)",
            name="ck_document_chunk_pages",
        ),
        Index(
            "ix_document_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE", name="fk_document_chunks_document_id"), nullable=False
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    # Character positions in the extracted source text; end_offset is exclusive.
    start_offset: Mapped[int] = mapped_column(Integer, nullable=False)
    end_offset: Mapped[int] = mapped_column(Integer, nullable=False)
    # One-based PDF pages the chunk spans; empty for text files.
    page_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Pinned 1024-dimensional vectors match the cosine index and embedding profile.
    embedding: Mapped[list[float]] = mapped_column(Vector(1024), nullable=False)
