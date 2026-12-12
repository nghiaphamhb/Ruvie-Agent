"""Drop the audit_events table, its append-only triggers and their function.

No API, UI or service ever read the table. Downgrade recreates the empty table as it
stood after 0007; events written before the upgrade are not restored.
"""

from alembic import op
import sqlalchemy as sa


revision = "0023_drop_audit_events"
down_revision = "0022_conversation_project"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP TRIGGER trg_audit_events_no_truncate ON audit_events")
    op.execute("DROP TRIGGER trg_audit_events_immutable ON audit_events")
    op.execute("DROP FUNCTION ruvie_reject_audit_event_mutation()")
    op.drop_table("audit_events")


def downgrade() -> None:
    op.create_table(
        "audit_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("actor_user_id", sa.String(length=36), nullable=False),
        sa.Column("action", sa.String(length=100), nullable=False),
        sa.Column("resource_type", sa.String(length=50), nullable=False),
        sa.Column("resource_id", sa.String(length=36), nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=True),
        sa.Column("outcome", sa.String(length=10), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("outcome IN ('allow', 'deny')", name="ck_audit_event_outcome"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="RESTRICT",
                                name="fk_audit_events_project_id_projects"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_audit_events_actor_created", "audit_events", ["actor_user_id", "created_at"])
    op.create_index(
        "ix_audit_events_resource_created",
        "audit_events",
        ["resource_type", "resource_id", "created_at"],
    )
    op.execute(
        """CREATE FUNCTION ruvie_reject_audit_event_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit events are append-only';
        END;
        $$"""
    )
    op.execute(
        """CREATE TRIGGER trg_audit_events_immutable
        BEFORE UPDATE OR DELETE ON audit_events
        FOR EACH ROW EXECUTE FUNCTION ruvie_reject_audit_event_mutation()"""
    )
    op.execute(
        """CREATE TRIGGER trg_audit_events_no_truncate
        BEFORE TRUNCATE ON audit_events
        FOR EACH STATEMENT EXECUTE FUNCTION ruvie_reject_audit_event_mutation()"""
    )
