"""Bounded multi-turn context checkpoints and retained transitive provenance."""
from alembic import op
import sqlalchemy as sa

revision = '0017_chat_context'
down_revision = '0016_chat_history'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('chat_generation_attempts', sa.Column('context_metadata', sa.JSON(), nullable=True))
    op.create_table('chat_attempt_context_sources',
        sa.Column('attempt_id', sa.String(36), sa.ForeignKey('chat_generation_attempts.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('document_id', sa.String(36), primary_key=True),
        sa.Column('revision_id', sa.String(36), primary_key=True),
        sa.Column('chunk_id', sa.String(36), primary_key=True))
    op.create_table('chat_context_checkpoints',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('conversation_id', sa.String(36), nullable=False),
        sa.Column('owner_user_id', sa.String(36), nullable=False),
        sa.Column('through_ordinal', sa.Integer(), nullable=False),
        sa.Column('summary', sa.Text(), nullable=False),
        sa.Column('input_fingerprint', sa.String(64), nullable=False),
        sa.Column('policy_version', sa.Integer(), nullable=False),
        sa.Column('model_id', sa.String(500), nullable=False),
        sa.Column('previous_checkpoint_id', sa.String(36)),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(['conversation_id', 'owner_user_id'],
            ['chat_conversations.id', 'chat_conversations.owner_user_id'], ondelete='CASCADE'),
        sa.CheckConstraint('through_ordinal > 0', name='ck_chat_checkpoint_order'),
        sa.CheckConstraint('policy_version > 0', name='ck_chat_checkpoint_policy'),
        sa.CheckConstraint('length(trim(summary)) > 0', name='ck_chat_checkpoint_summary'))
    op.create_index('ix_chat_checkpoint_prefix', 'chat_context_checkpoints', ['conversation_id', 'through_ordinal'])
    op.create_table('chat_context_checkpoint_inputs',
        sa.Column('checkpoint_id', sa.String(36), sa.ForeignKey('chat_context_checkpoints.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('ordinal', sa.Integer(), primary_key=True),
        sa.Column('turn_id', sa.String(36), nullable=False),
        sa.Column('attempt_id', sa.String(36)),
        sa.Column('skipped', sa.Boolean(), nullable=False))
    op.create_table('chat_context_checkpoint_sources',
        sa.Column('checkpoint_id', sa.String(36), sa.ForeignKey('chat_context_checkpoints.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('document_id', sa.String(36), primary_key=True),
        sa.Column('revision_id', sa.String(36), primary_key=True),
        sa.Column('chunk_id', sa.String(36), primary_key=True))


def downgrade():
    op.drop_table('chat_context_checkpoint_sources')
    op.drop_table('chat_context_checkpoint_inputs')
    op.drop_index('ix_chat_checkpoint_prefix', table_name='chat_context_checkpoints')
    op.drop_table('chat_context_checkpoints')
    op.drop_table('chat_attempt_context_sources')
    op.drop_column('chat_generation_attempts', 'context_metadata')
