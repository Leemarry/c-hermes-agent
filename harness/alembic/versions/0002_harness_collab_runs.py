"""Harness collaboration runs, SSE event log and run inbox."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0002_harness_collab_runs'
down_revision = '0001_harness_chat'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'harness_runs',
        sa.Column('id', sa.String(length=64), primary_key=True),
        sa.Column('thread_id', sa.String(length=200), nullable=False),
        sa.Column('user_id', sa.String(length=64), nullable=False),
        sa.Column('tenant_id', sa.String(length=64), nullable=False),
        sa.Column('drawer_id', sa.String(length=64), nullable=False),
        sa.Column('goal_id', sa.String(length=64), nullable=False),
        sa.Column('room_id', sa.String(length=64), nullable=True),
        sa.Column('prompt', sa.Text(), nullable=False, server_default=''),
        sa.Column('status', sa.String(length=24), nullable=False, server_default='running'),
        sa.Column('proposal_id', sa.String(length=64), nullable=True),
        sa.Column('decision', sa.String(length=24), nullable=True),
        sa.Column('report_asset_id', sa.String(length=64), nullable=True),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    )
    op.create_index('ix_harness_runs_thread_id', 'harness_runs', ['thread_id'])
    op.create_index('ix_harness_runs_user_id', 'harness_runs', ['user_id'])
    op.create_index('ix_harness_runs_tenant_id', 'harness_runs', ['tenant_id'])
    op.create_index('ix_harness_runs_status', 'harness_runs', ['status'])
    # One active run per thread (drawer/goal/room); terminal runs are excluded from the index.
    op.create_index(
        'uq_harness_runs_active_thread', 'harness_runs', ['thread_id'], unique=True,
        postgresql_where=sa.text("status IN ('running', 'awaiting_approval')"),
    )

    op.create_table(
        'harness_run_events',
        sa.Column('id', sa.String(length=64), primary_key=True),
        sa.Column('run_id', sa.String(length=64), sa.ForeignKey('harness_runs.id', ondelete='CASCADE'), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('type', sa.String(length=32), nullable=False),
        sa.Column('payload_json', postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.UniqueConstraint('run_id', 'seq', name='uq_harness_run_events_run_seq'),
    )
    op.create_index('ix_harness_run_events_run_id', 'harness_run_events', ['run_id'])

    op.create_table(
        'run_inbox',
        sa.Column('id', sa.String(length=64), primary_key=True),
        sa.Column('run_id', sa.String(length=64), sa.ForeignKey('harness_runs.id', ondelete='CASCADE'), nullable=False),
        sa.Column('tenant_id', sa.String(length=64), nullable=False),
        sa.Column('user_id', sa.String(length=64), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('mode', sa.String(length=16), nullable=False, server_default='queue'),
        sa.Column('status', sa.String(length=16), nullable=False, server_default='queued'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    )
    op.create_index('ix_run_inbox_run_id', 'run_inbox', ['run_id'])
    op.create_index('ix_run_inbox_status', 'run_inbox', ['status'])


def downgrade() -> None:
    op.drop_table('run_inbox')
    op.drop_table('harness_run_events')
    op.drop_table('harness_runs')
