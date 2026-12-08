"""Make every upload one document and keep processing state only on its job.

``document_revisions`` is removed: its file columns move to ``documents``. A legacy
document with several revisions keeps its latest revision; each older revision
becomes its own document whose ID is the old revision ID, so no chunk or embedding
is lost. ``ingestion_jobs`` points at the document and its state is the only status
(``completed`` becomes ``ready``). Chunks lose the revision and copied metadata
columns and gain PDF page numbers. Chat source tables drop ``revision_id``.

A document without any revision has no file to show or index; it is removed.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0020_document_single_revision"
down_revision = "0019_document_access_simplify"
branch_labels = None
depends_on = None


MAX_DOCUMENT_BYTES = 26_214_400
CHAT_SOURCE_TABLES = (
    # (table, primary key name, primary key columns without revision_id or None to keep the key)
    ("chat_attempt_sources", None, None),
    ("chat_attempt_context_sources", "chat_attempt_context_sources_pkey",
     ["attempt_id", "document_id", "chunk_id"]),
    ("chat_context_checkpoint_sources", "chat_context_checkpoint_sources_pkey",
     ["checkpoint_id", "document_id", "chunk_id"]),
)
FILE_COLUMNS = (
    ("original_filename", sa.String(length=255), True),
    ("mime_type", sa.String(length=255), False),
    ("size_bytes", sa.Integer(), False),
    ("content_hash", sa.String(length=64), False),
    ("blob_uri", sa.String(length=2048), False),
    ("uploaded_by_user_id", sa.String(length=36), True),
    ("upload_request_id", sa.String(length=64), True),
    ("embedding_model_id", sa.String(length=255), False),
)


def upgrade() -> None:
    # The chunk key (revision, document) would block moving revisions to new documents.
    op.drop_constraint("fk_document_chunks_revision_document", "document_chunks", type_="foreignkey")

    # Older revisions of a legacy document become separate documents with the revision ID.
    op.execute("""
CREATE TEMPORARY TABLE split_revisions ON COMMIT DROP AS
SELECT r.id AS revision_id, r.document_id AS old_document_id
FROM document_revisions r
WHERE EXISTS (
    SELECT 1 FROM document_revisions newer
    WHERE newer.document_id = r.document_id AND newer.revision_number > r.revision_number
)
""")
    op.execute("""
INSERT INTO documents (id, project_id, scope, title, created_at)
SELECT r.id, d.project_id, d.scope, d.title, r.created_at
FROM document_revisions r
JOIN split_revisions s ON s.revision_id = r.id
JOIN documents d ON d.id = r.document_id
""")
    op.execute("UPDATE document_revisions r SET document_id = r.id FROM split_revisions s WHERE s.revision_id = r.id")
    op.execute("""
UPDATE document_chunks c SET document_id = c.document_revision_id
FROM split_revisions s WHERE s.revision_id = c.document_revision_id
""")
    for table, _, _ in CHAT_SOURCE_TABLES:
        op.execute(f"""
UPDATE {table} t SET document_id = t.revision_id
FROM split_revisions s WHERE s.revision_id = t.revision_id
""")
    op.execute("DELETE FROM documents d WHERE NOT EXISTS (SELECT 1 FROM document_revisions r WHERE r.document_id = d.id)")

    # File columns move to documents; each document now has exactly one revision.
    for name, column_type, _ in FILE_COLUMNS:
        op.add_column("documents", sa.Column(name, column_type, nullable=True))
    op.execute("""
UPDATE documents d SET
    original_filename = r.original_filename, mime_type = r.mime_type, size_bytes = r.size_bytes,
    content_hash = r.content_hash, blob_uri = r.blob_uri, uploaded_by_user_id = r.uploaded_by_user_id,
    upload_request_id = r.upload_request_id, embedding_model_id = r.embedding_model_id
FROM document_revisions r WHERE r.document_id = d.id
""")
    for name, column_type, nullable in FILE_COLUMNS:
        if not nullable:
            op.alter_column("documents", name, existing_type=column_type, nullable=False)
    op.drop_constraint("uq_document_id_project", "documents", type_="unique")
    op.create_foreign_key(
        "fk_documents_uploaded_by_user_id", "documents", "users",
        ["uploaded_by_user_id"], ["id"], ondelete="SET NULL",
    )
    op.create_unique_constraint(
        "uq_documents_upload_request", "documents", ["uploaded_by_user_id", "upload_request_id"]
    )
    op.create_check_constraint(
        "ck_documents_mime_type", "documents", "mime_type IN ('application/pdf', 'text/plain')"
    )
    op.create_check_constraint(
        "ck_documents_size", "documents", f"size_bytes >= 0 AND size_bytes <= {MAX_DOCUMENT_BYTES}"
    )

    # Jobs: one per document; the job state is the only status.
    op.add_column("ingestion_jobs", sa.Column("document_id", sa.String(length=36), nullable=True))
    op.execute("""
UPDATE ingestion_jobs j SET document_id = r.document_id
FROM document_revisions r WHERE r.id = j.document_revision_id
""")
    op.execute("ALTER TYPE ingestion_job_state RENAME VALUE 'completed' TO 'ready'")
    op.execute("""
UPDATE ingestion_jobs j SET state = CASE
    WHEN r.ingestion_state = 'ready' THEN 'ready'::ingestion_job_state
    WHEN r.ingestion_state = 'failed' THEN 'failed'::ingestion_job_state
    WHEN j.state IN ('ready', 'failed') THEN 'pending'::ingestion_job_state
    ELSE j.state END
FROM document_revisions r WHERE r.id = j.document_revision_id
""")
    op.execute("""
INSERT INTO ingestion_jobs (id, document_revision_id, document_id, state, created_at, updated_at)
SELECT gen_random_uuid()::text, r.id, r.document_id,
       CASE r.ingestion_state WHEN 'ready' THEN 'ready' WHEN 'failed' THEN 'failed' ELSE 'pending' END::ingestion_job_state,
       r.created_at, r.created_at
FROM document_revisions r
WHERE NOT EXISTS (SELECT 1 FROM ingestion_jobs j WHERE j.document_revision_id = r.id)
""")
    op.execute("UPDATE ingestion_jobs SET error_code = NULL WHERE error_code !~ '^[a-z0-9_]{1,64}$'")
    op.drop_constraint("uq_ingestion_job_revision", "ingestion_jobs", type_="unique")
    op.drop_constraint("ingestion_jobs_document_revision_id_fkey", "ingestion_jobs", type_="foreignkey")
    op.drop_column("ingestion_jobs", "document_revision_id")
    op.alter_column("ingestion_jobs", "document_id", existing_type=sa.String(length=36), nullable=False)
    op.create_foreign_key(
        "fk_ingestion_jobs_document_id", "ingestion_jobs", "documents",
        ["document_id"], ["id"], ondelete="CASCADE",
    )
    op.create_unique_constraint("uq_ingestion_job_document", "ingestion_jobs", ["document_id"])
    op.create_check_constraint(
        "ck_ingestion_job_error_code", "ingestion_jobs", "error_code ~ '^[a-z0-9_]{1,64}$'"
    )

    # Chunks belong to the document only and carry PDF page numbers.
    op.drop_constraint("uq_document_chunk_revision_ordinal", "document_chunks", type_="unique")
    op.drop_index("ix_document_chunks_project_revision", table_name="document_chunks")
    for column in ("document_revision_id", "project_id", "content_hash", "software", "software_version", "created_at"):
        op.drop_column("document_chunks", column)
    op.add_column("document_chunks", sa.Column("page_start", sa.Integer(), nullable=True))
    op.add_column("document_chunks", sa.Column("page_end", sa.Integer(), nullable=True))
    op.create_check_constraint(
        "ck_document_chunk_pages", "document_chunks",
        # Both NULL (text) or both set; a NULL comparison alone would pass a CHECK.
        "(page_start IS NULL AND page_end IS NULL) OR "
        "(page_start IS NOT NULL AND page_end IS NOT NULL AND page_start >= 1 AND page_end >= page_start)",
    )
    op.create_unique_constraint(
        "uq_document_chunk_document_ordinal", "document_chunks", ["document_id", "ordinal"]
    )
    op.create_foreign_key(
        "fk_document_chunks_document_id", "document_chunks", "documents",
        ["document_id"], ["id"], ondelete="CASCADE",
    )

    # Chat sources are identified by (document, chunk); a chunk ID is already unique.
    for table, key_name, key_columns in CHAT_SOURCE_TABLES:
        if key_name:
            op.drop_constraint(key_name, table, type_="primary")
        op.drop_column(table, "revision_id")
        if key_name:
            op.create_primary_key(key_name, table, key_columns)

    op.drop_table("document_revisions")
    op.execute("DROP TYPE revision_ingestion_state")


def downgrade() -> None:
    """Restore the 0019 schema with one revision per document.

    Each restored revision reuses its document ID, so chunks, jobs and chat sources
    stay consistent, but the original revision IDs cannot be recovered. Project
    revisions and chunks get empty software metadata, which the 0018 schema accepts.
    """
    state = postgresql.ENUM("pending", "ready", "failed", name="revision_ingestion_state", create_type=False)
    op.execute("CREATE TYPE revision_ingestion_state AS ENUM ('pending', 'ready', 'failed')")
    op.create_table(
        "document_revisions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("document_id", sa.String(length=36), nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=True),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("blob_uri", sa.String(length=2048), nullable=False),
        sa.Column("mime_type", sa.String(length=255), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("software", sa.String(length=255), nullable=True),
        sa.Column("software_version", sa.String(length=255), nullable=True),
        sa.Column("ingestion_state", state, server_default=sa.text("'pending'"), nullable=False),
        sa.Column("embedding_model_id", sa.String(length=255), nullable=False),
        sa.Column("embedding_dimension", sa.Integer(), nullable=False),
        sa.Column("embedding_distance_metric", sa.String(length=32), server_default=sa.text("'cosine'"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("uploaded_by_user_id", sa.String(length=36), nullable=True),
        sa.Column("original_filename", sa.String(length=255), nullable=True),
        sa.Column("upload_request_id", sa.String(length=64), nullable=True),
        sa.CheckConstraint("embedding_distance_metric = 'cosine'", name="ck_document_revision_distance_metric"),
        sa.CheckConstraint("embedding_dimension > 0", name="ck_document_revision_embedding_dimension"),
        sa.CheckConstraint("revision_number > 0", name="ck_document_revision_number"),
        sa.CheckConstraint("size_bytes >= 0", name="ck_document_revision_size"),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE",
                                name="fk_document_revisions_document_id"),
        sa.ForeignKeyConstraint(["uploaded_by_user_id"], ["users.id"], ondelete="SET NULL",
                                name="fk_document_revisions_uploaded_by_user_id_users"),
        sa.PrimaryKeyConstraint("id", name="document_revisions_pkey"),
        sa.UniqueConstraint("id", "document_id", name="uq_document_revision_id_document"),
        sa.UniqueConstraint("id", "document_id", "project_id", name="uq_document_revision_id_document_project"),
        sa.UniqueConstraint("document_id", "revision_number", name="uq_document_revision_number"),
        sa.UniqueConstraint("uploaded_by_user_id", "upload_request_id", name="uq_document_revision_upload_request"),
    )
    op.execute("""
INSERT INTO document_revisions (
    id, document_id, project_id, revision_number, content_hash, blob_uri, mime_type, size_bytes,
    software, software_version, ingestion_state, embedding_model_id, embedding_dimension,
    embedding_distance_metric, created_at, uploaded_by_user_id, original_filename, upload_request_id)
SELECT d.id, d.id, d.project_id, 1, d.content_hash, d.blob_uri, d.mime_type, d.size_bytes,
       CASE WHEN d.scope = 'project' THEN '' END, CASE WHEN d.scope = 'project' THEN '' END,
       CASE j.state WHEN 'ready' THEN 'ready' WHEN 'failed' THEN 'failed' ELSE 'pending' END::revision_ingestion_state,
       d.embedding_model_id, 1024, 'cosine', d.created_at, d.uploaded_by_user_id,
       d.original_filename, d.upload_request_id
FROM documents d LEFT JOIN ingestion_jobs j ON j.document_id = d.id
""")
    op.create_index("ix_document_revisions_document_state", "document_revisions", ["document_id", "ingestion_state"])
    op.create_index("ix_document_revisions_project_state", "document_revisions", ["project_id", "ingestion_state"])

    for table, key_name, key_columns in CHAT_SOURCE_TABLES:
        op.add_column(table, sa.Column("revision_id", sa.String(length=36), nullable=True))
        op.execute(f"UPDATE {table} SET revision_id = document_id")
        op.alter_column(table, "revision_id", existing_type=sa.String(length=36), nullable=False)
        if key_name:
            op.drop_constraint(key_name, table, type_="primary")
            columns = key_columns[:2] + ["revision_id"] + key_columns[2:]
            op.create_primary_key(key_name, table, columns)

    op.drop_constraint("fk_document_chunks_document_id", "document_chunks", type_="foreignkey")
    op.drop_constraint("uq_document_chunk_document_ordinal", "document_chunks", type_="unique")
    op.drop_constraint("ck_document_chunk_pages", "document_chunks", type_="check")
    op.drop_column("document_chunks", "page_end")
    op.drop_column("document_chunks", "page_start")
    op.add_column("document_chunks", sa.Column("document_revision_id", sa.String(length=36), nullable=True))
    op.add_column("document_chunks", sa.Column("project_id", sa.String(length=36), nullable=True))
    op.add_column("document_chunks", sa.Column("content_hash", sa.String(length=64), nullable=True))
    op.add_column("document_chunks", sa.Column("software", sa.String(length=255), nullable=True))
    op.add_column("document_chunks", sa.Column("software_version", sa.String(length=255), nullable=True))
    op.add_column("document_chunks", sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False))
    op.execute("""
UPDATE document_chunks c SET
    document_revision_id = c.document_id, project_id = d.project_id,
    content_hash = encode(sha256(convert_to(c.text, 'UTF8')), 'hex'),
    software = CASE WHEN d.scope = 'project' THEN '' END,
    software_version = CASE WHEN d.scope = 'project' THEN '' END
FROM documents d WHERE d.id = c.document_id
""")
    op.alter_column("document_chunks", "document_revision_id", existing_type=sa.String(length=36), nullable=False)
    op.alter_column("document_chunks", "content_hash", existing_type=sa.String(length=64), nullable=False)
    op.create_unique_constraint(
        "uq_document_chunk_revision_ordinal", "document_chunks", ["document_revision_id", "ordinal"]
    )
    op.create_foreign_key(
        "fk_document_chunks_revision_document", "document_chunks", "document_revisions",
        ["document_revision_id", "document_id"], ["id", "document_id"], ondelete="CASCADE",
    )
    op.create_index("ix_document_chunks_project_revision", "document_chunks", ["project_id", "document_revision_id"])

    op.drop_constraint("ck_ingestion_job_error_code", "ingestion_jobs", type_="check")
    op.drop_constraint("uq_ingestion_job_document", "ingestion_jobs", type_="unique")
    op.drop_constraint("fk_ingestion_jobs_document_id", "ingestion_jobs", type_="foreignkey")
    op.alter_column("ingestion_jobs", "document_id", new_column_name="document_revision_id",
                    existing_type=sa.String(length=36))
    op.execute("ALTER TYPE ingestion_job_state RENAME VALUE 'ready' TO 'completed'")
    op.create_foreign_key(
        "ingestion_jobs_document_revision_id_fkey", "ingestion_jobs", "document_revisions",
        ["document_revision_id"], ["id"], ondelete="CASCADE",
    )
    op.create_unique_constraint("uq_ingestion_job_revision", "ingestion_jobs", ["document_revision_id"])

    op.drop_constraint("ck_documents_size", "documents", type_="check")
    op.drop_constraint("ck_documents_mime_type", "documents", type_="check")
    op.drop_constraint("uq_documents_upload_request", "documents", type_="unique")
    op.drop_constraint("fk_documents_uploaded_by_user_id", "documents", type_="foreignkey")
    for name, _, _ in reversed(FILE_COLUMNS):
        op.drop_column("documents", name)
    op.create_unique_constraint("uq_document_id_project", "documents", ["id", "project_id"])
