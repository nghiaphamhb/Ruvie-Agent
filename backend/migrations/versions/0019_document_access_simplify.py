"""Simplify document access to company, project member and administrator rules.

Project roles and direct read grants are removed: a project document is readable
by every member of its project, so ``memberships`` keeps one row per user and
project. ``documents`` loses the role list and two unused columns, and its project
key becomes ``RESTRICT`` so a project with documents cannot be deleted by accident.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0019_document_access_simplify"
down_revision = "0018_company_document_scope"
branch_labels = None
depends_on = None


ROLE_CODES = ("BIM_CAD_SPECIALIST", "DEVELOPER", "IT_SUPPORT")


def _drop_unnamed_foreign_key(table: str, columns: list[str]) -> None:
    """Drop the foreign key that uses exactly these columns, in column order.

    Keys created in 0002 were unnamed, so PostgreSQL chose their names. The lookup
    runs inside the database, so it also works in offline ``--sql`` mode, and the
    emitted SQL raises an error when no such foreign key exists.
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
    # Keep the earliest membership row of each (user, project); later rows only
    # differed by role, which no longer exists.
    op.execute("""
DELETE FROM memberships m
USING memberships kept
WHERE m.user_id = kept.user_id
  AND m.project_id = kept.project_id
  AND (kept.created_at, kept.id) < (m.created_at, m.id)
""")
    op.drop_constraint("uq_membership_user_project_role", "memberships", type_="unique")
    op.drop_column("memberships", "role_id")
    op.create_unique_constraint("uq_membership_user_project", "memberships", ["user_id", "project_id"])

    op.drop_index("ix_access_grants_principal_resource", table_name="access_grants")
    op.drop_table("access_grants")
    op.drop_table("roles")
    op.execute("DROP TYPE role_code")

    op.drop_index("ix_documents_project_status", table_name="documents")
    for column in ("allowed_role_codes", "document_type", "status"):
        op.drop_column("documents", column)
    op.create_index("ix_documents_project_created", "documents", ["project_id", "created_at", "id"])
    _drop_unnamed_foreign_key("documents", ["project_id"])
    op.create_foreign_key(
        "fk_documents_project_id", "documents", "projects", ["project_id"], ["id"], ondelete="RESTRICT"
    )


def downgrade() -> None:
    """Restore the 0018 schema with access equivalent to the simplified rules.

    The removed roles cannot be recovered. Every membership gets the first role,
    and every project document allows all roles, so members still read the same
    documents as before the downgrade. Direct grants come back empty.
    """
    op.drop_constraint("fk_documents_project_id", "documents", type_="foreignkey")
    op.create_foreign_key(None, "documents", "projects", ["project_id"], ["id"], ondelete="CASCADE")
    op.drop_index("ix_documents_project_created", table_name="documents")
    op.add_column(
        "documents",
        sa.Column("document_type", sa.String(length=100), server_default=sa.text("'document'"), nullable=False),
    )
    op.add_column(
        "documents",
        sa.Column("status", sa.String(length=50), server_default=sa.text("'active'"), nullable=False),
    )
    op.add_column(
        "documents",
        sa.Column("allowed_role_codes", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
    )
    all_roles = ", ".join(f'"{code}"' for code in ROLE_CODES)
    op.execute(f"UPDATE documents SET allowed_role_codes = '[{all_roles}]' WHERE scope = 'project'")
    op.alter_column("documents", "allowed_role_codes", existing_type=sa.JSON(), server_default=None)
    op.create_index("ix_documents_project_status", "documents", ["project_id", "status"])

    role_values = ", ".join(f"'{code}'" for code in ROLE_CODES)
    op.execute(f"CREATE TYPE role_code AS ENUM ({role_values})")
    op.create_table(
        "roles",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column(
            "code",
            postgresql.ENUM(*ROLE_CODES, name="role_code", create_type=False),
            nullable=False,
            unique=True,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.execute(
        "INSERT INTO roles (id, code) SELECT gen_random_uuid()::text, code "
        f"FROM unnest(ARRAY[{role_values}]::role_code[]) AS code"
    )
    op.create_table(
        "access_grants",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("resource_type", sa.String(length=50), server_default=sa.text("'document'"), nullable=False),
        sa.Column("resource_id", sa.String(length=36), nullable=False),
        sa.Column("principal_type", sa.String(length=50), server_default=sa.text("'user'"), nullable=False),
        sa.Column("principal_id", sa.String(length=36), nullable=False),
        sa.Column("permission", sa.String(length=50), server_default=sa.text("'read'"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("resource_type = 'document'", name="ck_access_grant_document_resource"),
        sa.CheckConstraint("principal_type = 'user'", name="ck_access_grant_user_principal"),
        sa.CheckConstraint("permission = 'read'", name="ck_access_grant_read_permission"),
        sa.ForeignKeyConstraint(["principal_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["resource_id"], ["documents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "resource_type",
            "resource_id",
            "principal_type",
            "principal_id",
            "permission",
            name="uq_access_grant_resource_principal_permission",
        ),
    )
    op.create_index(
        "ix_access_grants_principal_resource", "access_grants", ["principal_id", "resource_type", "resource_id"]
    )

    op.drop_constraint("uq_membership_user_project", "memberships", type_="unique")
    op.add_column("memberships", sa.Column("role_id", sa.String(length=36), nullable=True))
    op.execute(f"UPDATE memberships SET role_id = (SELECT id FROM roles WHERE code = '{ROLE_CODES[0]}')")
    op.alter_column("memberships", "role_id", existing_type=sa.String(length=36), nullable=False)
    op.create_foreign_key(None, "memberships", "roles", ["role_id"], ["id"], ondelete="RESTRICT")
    op.create_unique_constraint(
        "uq_membership_user_project_role", "memberships", ["user_id", "project_id", "role_id"]
    )
