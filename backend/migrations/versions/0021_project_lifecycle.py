"""Add the project lifecycle and the blob deletion queue.

``projects`` gains a description and two lifecycle times: ``archived_at`` (archived,
can be restored) and ``deleted_at`` (purged, final). A project can be purged only
after it was archived. Project codes become unique without regard to letter case.

``blob_deletions`` queues the storage URIs of purged documents. A worker deletes
each blob and removes its row; the database rows of the documents are already gone,
so the table has no foreign keys.
"""

from alembic import op
import sqlalchemy as sa


revision = "0021_project_lifecycle"
down_revision = "0020_document_single_revision"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # One meaning for "no description": an empty string, never NULL.
    op.add_column(
        "projects",
        sa.Column("description", sa.String(length=1000), nullable=False, server_default=""),
    )
    op.add_column("projects", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("projects", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "ck_projects_lifecycle",
        "projects",
        "deleted_at IS NULL OR (archived_at IS NOT NULL AND deleted_at >= archived_at)",
    )

    # Checked inside the database so offline ``--sql`` output keeps the same guard.
    # Existing codes are not changed automatically; an administrator must rename them.
    op.execute("""
DO $$
DECLARE duplicate_code text;
BEGIN
    SELECT lower(code) INTO duplicate_code
    FROM projects GROUP BY lower(code) HAVING count(*) > 1 LIMIT 1;
    IF duplicate_code IS NOT NULL THEN
        RAISE EXCEPTION 'cannot upgrade: project codes differ only by letter case: %', duplicate_code;
    END IF;
END $$;
""")
    # The original case-sensitive unique constraint from 0002 stays; this index adds
    # the case-insensitive rule so concurrent creates cannot both succeed.
    op.create_index("uq_projects_code_lower", "projects", [sa.text("lower(code)")], unique=True)

    op.create_table(
        "blob_deletions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("blob_uri", sa.String(length=2048), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("attempt_count >= 0", name="ck_blob_deletions_attempt_count"),
        sa.CheckConstraint("last_error_code ~ '^[a-z0-9_]{1,64}$'", name="ck_blob_deletions_error_code"),
        sa.PrimaryKeyConstraint("id", name="blob_deletions_pkey"),
        sa.UniqueConstraint("blob_uri", name="uq_blob_deletions_blob_uri"),
    )
    op.create_index("ix_blob_deletions_next_attempt", "blob_deletions", ["next_attempt_at"])


def downgrade() -> None:
    # Without lifecycle columns an archived project would become active again and its
    # members would regain read access; queued blobs would never be deleted.
    op.execute("""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM projects WHERE archived_at IS NOT NULL OR deleted_at IS NOT NULL) THEN
        RAISE EXCEPTION 'cannot downgrade: archived or purged projects exist';
    END IF;
    IF EXISTS (SELECT 1 FROM blob_deletions) THEN
        RAISE EXCEPTION 'cannot downgrade: blob deletions are still queued';
    END IF;
END $$;
""")

    op.drop_index("ix_blob_deletions_next_attempt", table_name="blob_deletions")
    op.drop_table("blob_deletions")
    op.drop_index("uq_projects_code_lower", table_name="projects")
    op.drop_constraint("ck_projects_lifecycle", "projects", type_="check")
    op.drop_column("projects", "deleted_at")
    op.drop_column("projects", "archived_at")
    op.drop_column("projects", "description")
