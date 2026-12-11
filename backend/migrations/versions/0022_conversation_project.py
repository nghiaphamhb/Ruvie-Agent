"""Attach conversations to projects and free the names of purged projects.

``chat_conversations.project_id`` records the one project a conversation belongs to.
It is set when the conversation is created and never changes; NULL means a general
conversation (company library only). Existing conversations stay general.

Project names were unique over every row, so a purged project (its row is kept for
audit events) blocked its name for ever. Names are now unique among projects that
are not purged. Codes stay reserved: they identify the project in audit history.
"""

from alembic import op
import sqlalchemy as sa


revision = "0022_conversation_project"
down_revision = "0021_project_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("chat_conversations", sa.Column("project_id", sa.String(length=36), nullable=True))
    # RESTRICT: project rows are never deleted (purge keeps them), so this only
    # stops an accidental delete from silently turning conversations general.
    op.create_foreign_key(
        "fk_chat_conversations_project_id",
        "chat_conversations",
        "projects",
        ["project_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    # Serves "my conversations in project X, newest first" (BE024-011).
    op.create_index(
        "ix_chat_owner_project_activity",
        "chat_conversations",
        ["owner_user_id", "project_id", sa.text("updated_at DESC"), sa.text("id DESC")],
    )

    op.drop_constraint("projects_name_key", "projects", type_="unique")
    op.create_index(
        "uq_projects_name_active",
        "projects",
        ["name"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )


def downgrade() -> None:
    # Checked inside the database so offline ``--sql`` output keeps the same guard.
    # A project conversation would silently become general; a reused name would
    # break the old unique key. An administrator must resolve both first.
    op.execute("""
DO $$
DECLARE duplicate_name text;
BEGIN
    IF EXISTS (SELECT 1 FROM chat_conversations WHERE project_id IS NOT NULL) THEN
        RAISE EXCEPTION 'cannot downgrade: project conversations exist';
    END IF;
    SELECT name INTO duplicate_name FROM projects GROUP BY name HAVING count(*) > 1 LIMIT 1;
    IF duplicate_name IS NOT NULL THEN
        RAISE EXCEPTION 'cannot downgrade: a purged project shares its name: %', duplicate_name;
    END IF;
END $$;
""")

    op.drop_index("uq_projects_name_active", table_name="projects")
    op.create_unique_constraint("projects_name_key", "projects", ["name"])
    op.drop_index("ix_chat_owner_project_activity", table_name="chat_conversations")
    op.drop_constraint("fk_chat_conversations_project_id", "chat_conversations", type_="foreignkey")
    op.drop_column("chat_conversations", "project_id")
