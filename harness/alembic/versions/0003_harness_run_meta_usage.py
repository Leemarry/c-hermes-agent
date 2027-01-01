"""Add run attempt/hosting/usage/action-gate metadata columns to harness_runs."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0003_harness_run_meta_usage'
down_revision = '0002_harness_collab_runs'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('harness_runs', sa.Column('mode', sa.String(length=24), nullable=False, server_default='breakdown'))
    op.add_column('harness_runs', sa.Column('attempt_number', sa.Integer(), nullable=False, server_default='1'))
    op.add_column('harness_runs', sa.Column('hosting_tier', sa.String(length=24), nullable=False, server_default='cloud_confirm'))
    op.add_column('harness_runs', sa.Column('tokens_in', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('harness_runs', sa.Column('tokens_out', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('harness_runs', sa.Column('cost_cents', sa.Integer(), nullable=True))
    op.add_column('harness_runs', sa.Column('tool_count', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('harness_runs', sa.Column('pending_action_json', postgresql.JSONB(), nullable=True))
    op.add_column('harness_runs', sa.Column('parent_run_id', sa.String(length=64), nullable=True))
    op.create_index('ix_harness_runs_drawer_updated', 'harness_runs', ['drawer_id', 'updated_at'])


def downgrade() -> None:
    op.drop_index('ix_harness_runs_drawer_updated', table_name='harness_runs')
    op.drop_column('harness_runs', 'parent_run_id')
    op.drop_column('harness_runs', 'pending_action_json')
    op.drop_column('harness_runs', 'tool_count')
    op.drop_column('harness_runs', 'cost_cents')
    op.drop_column('harness_runs', 'tokens_out')
    op.drop_column('harness_runs', 'tokens_in')
    op.drop_column('harness_runs', 'hosting_tier')
    op.drop_column('harness_runs', 'mode')
