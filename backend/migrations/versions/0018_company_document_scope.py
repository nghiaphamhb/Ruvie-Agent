"""Store company-library documents that belong to no project.

Documents gain a ``scope`` (``project`` or ``company``); a company document has no
project. Revision and chunk foreign keys no longer include ``project_id``: PostgreSQL
skips a composite foreign key when any of its columns is NULL, so keeping the old keys
would silently stop checking company rows.
"""

from alembic import op
import sqlalchemy as sa


revision = "0018_company_document_scope"
down_revision = "0017_chat_context"
branch_labels = None
depends_on = None


def _drop_unnamed_foreign_key(table: str, columns: list[str]) -> None:
    """Drop the foreign key that uses exactly these columns, in column order.

    The keys created in 0003 were unnamed, so PostgreSQL chose their names. The
    lookup runs inside the database, so it also works in offline ``--sql`` mode.
    The emitted SQL raises an error when no such foreign key exists.
    """
    column_array = ", ".join(f"'{column}'" for column in columns)
    op.execute(f"""
DO $$
DECLARE key_name text;
BEGIN
    SELECT c.conname INTO key_name
    FROM pg_constraint c
    WHERE c.conrelid = '{table}'::regclass
      AND c.contype = 'f'
      AND ARRAY(
          SELECT a.attname::text
          FROM unnest(c.conkey) WITH ORDINALITY AS k(attnum, position)
          JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum
          ORDER BY k.position
      ) = ARRAY[{column_array}]::text[];
    IF key_name IS NULL THEN
        RAISE EXCEPTION 'foreign key on {table} ({", ".join(columns)}) not found';
    END IF;
    EXECUTE format('ALTER TABLE {table} DROP CONSTRAINT %I', key_name);
END $$;
""")


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column("scope", sa.String(length=20), nullable=False, server_default="project"),
    )
    op.create_check_constraint("ck_documents_scope", "documents", "scope IN ('project', 'company')")
    op.alter_column("documents", "project_id", existing_type=sa.String(length=36), nullable=True)
    op.create_check_constraint(
        "ck_documents_scope_project",
        "documents",
        "(scope = 'project' AND project_id IS NOT NULL) OR (scope = 'company' AND project_id IS NULL)",
    )
    op.create_index("ix_documents_scope_created", "documents", ["scope", "created_at", "id"])
    op.drop_column("documents", "updated_at")

    _drop_unnamed_foreign_key("document_revisions", ["document_id", "project_id"])
    op.create_foreign_key(
        "fk_document_revisions_document_id",
        "document_revisions",
        "documents",
        ["document_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_unique_constraint(
        "uq_document_revision_id_document", "document_revisions", ["id", "document_id"]
    )
    for column in ("project_id", "software", "software_version"):
        op.alter_column(
            "document_revisions",
            column,
            existing_type=sa.String(length=36 if column == "project_id" else 255),
            nullable=True,
        )
    op.add_column("document_revisions", sa.Column("original_filename", sa.String(length=255), nullable=True))
    op.add_column("document_revisions", sa.Column("upload_request_id", sa.String(length=64), nullable=True))
    op.create_unique_constraint(
        "uq_document_revision_upload_request",
        "document_revisions",
        ["uploaded_by_user_id", "upload_request_id"],
    )

    _drop_unnamed_foreign_key("document_chunks", ["document_revision_id", "document_id", "project_id"])
    op.create_foreign_key(
        "fk_document_chunks_revision_document",
        "document_chunks",
        "document_revisions",
        ["document_revision_id", "document_id"],
        ["id", "document_id"],
        ondelete="CASCADE",
    )
    for column in ("project_id", "software", "software_version"):
        op.alter_column(
            "document_chunks",
            column,
            existing_type=sa.String(length=36 if column == "project_id" else 255),
            nullable=True,
        )


def downgrade() -> None:
    # Checked inside the database so offline ``--sql`` output keeps the same guards.
    op.execute("""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM documents WHERE scope = 'company') THEN
        RAISE EXCEPTION 'cannot downgrade: company documents exist; remove them first';
    END IF;
    IF EXISTS (SELECT 1 FROM document_revisions WHERE software IS NULL OR software_version IS NULL)
       OR EXISTS (SELECT 1 FROM document_chunks WHERE software IS NULL OR software_version IS NULL) THEN
        RAISE EXCEPTION 'cannot downgrade: rows without software metadata exist';
    END IF;
END $$;
""")

    for column in ("project_id", "software", "software_version"):
        op.alter_column(
            "document_chunks",
            column,
            existing_type=sa.String(length=36 if column == "project_id" else 255),
            nullable=False,
        )
    op.drop_constraint("fk_document_chunks_revision_document", "document_chunks", type_="foreignkey")
    op.create_foreign_key(
        None,
        "document_chunks",
        "document_revisions",
        ["document_revision_id", "document_id", "project_id"],
        ["id", "document_id", "project_id"],
        ondelete="CASCADE",
    )

    op.drop_constraint("uq_document_revision_upload_request", "document_revisions", type_="unique")
    op.drop_column("document_revisions", "upload_request_id")
    op.drop_column("document_revisions", "original_filename")
    for column in ("project_id", "software", "software_version"):
        op.alter_column(
            "document_revisions",
            column,
            existing_type=sa.String(length=36 if column == "project_id" else 255),
            nullable=False,
        )
    op.drop_constraint("uq_document_revision_id_document", "document_revisions", type_="unique")
    op.drop_constraint("fk_document_revisions_document_id", "document_revisions", type_="foreignkey")
    op.create_foreign_key(
        None,
        "document_revisions",
        "documents",
        ["document_id", "project_id"],
        ["id", "project_id"],
        ondelete="CASCADE",
    )

    op.add_column(
        "documents",
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.drop_index("ix_documents_scope_created", table_name="documents")
    op.drop_constraint("ck_documents_scope_project", "documents", type_="check")
    op.alter_column("documents", "project_id", existing_type=sa.String(length=36), nullable=False)
    op.drop_constraint("ck_documents_scope", "documents", type_="check")
    op.drop_column("documents", "scope")
