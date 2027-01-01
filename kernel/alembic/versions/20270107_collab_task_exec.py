"""Add task execution, deliverable, review, and goal auto-relay fields for Round 1 W1."""

from alembic import op
from sqlalchemy.schema import DDL

revision = '20270107_collab_task_exec'
down_revision = '20270106_collab_step_skill'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        DDL(
            'ALTER TABLE collab_goals ADD COLUMN IF NOT EXISTS '
            'auto_relay_enabled boolean NOT NULL DEFAULT false'
        )
    )
    op.execute(
        DDL(
            "ALTER TABLE collab_tasks ADD COLUMN IF NOT EXISTS "
            "executor_kind varchar(24) NOT NULL DEFAULT 'human'"
        )
    )
    op.execute(
        DDL('ALTER TABLE collab_tasks DROP CONSTRAINT IF EXISTS ck_collab_tasks_executor_kind')
    )
    op.execute(
        DDL(
            'ALTER TABLE collab_tasks ADD CONSTRAINT ck_collab_tasks_executor_kind '
            "CHECK (executor_kind IN ('cloud_ai','ai_assist','human'))"
        )
    )
    op.execute(
        DDL(
            "ALTER TABLE collab_tasks ADD COLUMN IF NOT EXISTS "
            "output_format varchar(16) NOT NULL DEFAULT 'html'"
        )
    )
    op.execute(
        DDL('ALTER TABLE collab_tasks DROP CONSTRAINT IF EXISTS ck_collab_tasks_output_format')
    )
    op.execute(
        DDL(
            'ALTER TABLE collab_tasks ADD CONSTRAINT ck_collab_tasks_output_format '
            "CHECK (output_format IN ('txt','md','html','svg','png'))"
        )
    )
    op.execute(
        DDL(
            "ALTER TABLE collab_tasks ADD COLUMN IF NOT EXISTS "
            "deliverable_note text NOT NULL DEFAULT ''"
        )
    )
    op.execute(
        DDL(
            'ALTER TABLE collab_tasks ADD COLUMN IF NOT EXISTS '
            'deliverable_asset_id uuid REFERENCES asset_nodes(id) ON DELETE SET NULL'
        )
    )
    op.execute(
        DDL(
            'CREATE INDEX IF NOT EXISTS ix_collab_tasks_deliverable_asset_id '
            'ON collab_tasks (deliverable_asset_id)'
        )
    )
    op.execute(
        DDL('ALTER TABLE collab_tasks ADD COLUMN IF NOT EXISTS deliverable_link varchar(500)')
    )
    op.execute(
        DDL(
            "ALTER TABLE collab_tasks ADD COLUMN IF NOT EXISTS "
            "review_note text NOT NULL DEFAULT ''"
        )
    )
    op.execute(
        DDL('ALTER TABLE collab_tasks ADD COLUMN IF NOT EXISTS execution_run_id varchar(64)')
    )
    op.execute(
        DDL(
            'CREATE INDEX IF NOT EXISTS ix_collab_tasks_execution_run_id '
            'ON collab_tasks (execution_run_id)'
        )
    )
    op.execute(
        DDL(
            "ALTER TABLE collab_tasks ADD COLUMN IF NOT EXISTS "
            "progress_note varchar(500) NOT NULL DEFAULT ''"
        )
    )


def downgrade() -> None:
    op.execute(DDL('ALTER TABLE collab_tasks DROP COLUMN IF EXISTS progress_note'))
    op.execute(DDL('DROP INDEX IF EXISTS ix_collab_tasks_execution_run_id'))
    op.execute(DDL('ALTER TABLE collab_tasks DROP COLUMN IF EXISTS execution_run_id'))
    op.execute(DDL('ALTER TABLE collab_tasks DROP COLUMN IF EXISTS review_note'))
    op.execute(DDL('ALTER TABLE collab_tasks DROP COLUMN IF EXISTS deliverable_link'))
    op.execute(DDL('DROP INDEX IF EXISTS ix_collab_tasks_deliverable_asset_id'))
    op.execute(DDL('ALTER TABLE collab_tasks DROP COLUMN IF EXISTS deliverable_asset_id'))
    op.execute(DDL('ALTER TABLE collab_tasks DROP COLUMN IF EXISTS deliverable_note'))
    op.execute(
        DDL('ALTER TABLE collab_tasks DROP CONSTRAINT IF EXISTS ck_collab_tasks_output_format')
    )
    op.execute(DDL('ALTER TABLE collab_tasks DROP COLUMN IF EXISTS output_format'))
    op.execute(
        DDL('ALTER TABLE collab_tasks DROP CONSTRAINT IF EXISTS ck_collab_tasks_executor_kind')
    )
    op.execute(DDL('ALTER TABLE collab_tasks DROP COLUMN IF EXISTS executor_kind'))
    op.execute(DDL('ALTER TABLE collab_goals DROP COLUMN IF EXISTS auto_relay_enabled'))
