"""Add task_execute metadata columns and queued status to harness_runs."""

from alembic import op
from sqlalchemy.schema import DDL

revision = '0004_harness_task_runs'
down_revision = '0003_harness_run_meta_usage'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(DDL('ALTER TABLE harness_runs ADD COLUMN IF NOT EXISTS task_id varchar(64)'))
    op.execute(DDL('ALTER TABLE harness_runs ADD COLUMN IF NOT EXISTS executor_kind varchar(24)'))
    op.execute(DDL('ALTER TABLE harness_runs ADD COLUMN IF NOT EXISTS output_format varchar(16)'))
    op.execute(DDL('ALTER TABLE harness_runs ADD COLUMN IF NOT EXISTS deliverable_asset_id varchar(64)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_harness_runs_task_id ON harness_runs (task_id)'))
    op.execute(DDL('DROP INDEX IF EXISTS uq_harness_runs_active_thread'))
    op.execute(
        DDL(
            'CREATE UNIQUE INDEX IF NOT EXISTS uq_harness_runs_active_thread '
            "ON harness_runs (thread_id) WHERE status IN ('queued', 'running', 'awaiting_approval')"
        )
    )


def downgrade() -> None:
    op.execute(DDL('DROP INDEX IF EXISTS uq_harness_runs_active_thread'))
    op.execute(
        DDL(
            'CREATE UNIQUE INDEX IF NOT EXISTS uq_harness_runs_active_thread '
            "ON harness_runs (thread_id) WHERE status IN ('running', 'awaiting_approval')"
        )
    )
    op.execute(DDL('DROP INDEX IF EXISTS ix_harness_runs_task_id'))
    op.execute(DDL('ALTER TABLE harness_runs DROP COLUMN IF EXISTS deliverable_asset_id'))
    op.execute(DDL('ALTER TABLE harness_runs DROP COLUMN IF EXISTS output_format'))
    op.execute(DDL('ALTER TABLE harness_runs DROP COLUMN IF EXISTS executor_kind'))
    op.execute(DDL('ALTER TABLE harness_runs DROP COLUMN IF EXISTS task_id'))
