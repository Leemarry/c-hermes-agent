"""Add nullable canvas_x / canvas_y columns to collab_tasks for persistent node coordinates."""

from alembic import op
from sqlalchemy.schema import DDL

revision = '20270103_collab_task_canvas_pos'
down_revision = '20270102_collab_task_assignees'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(DDL('ALTER TABLE collab_tasks ADD COLUMN IF NOT EXISTS canvas_x double precision'))
    op.execute(DDL('ALTER TABLE collab_tasks ADD COLUMN IF NOT EXISTS canvas_y double precision'))


def downgrade() -> None:
    op.execute(DDL('ALTER TABLE collab_tasks DROP COLUMN IF EXISTS canvas_y'))
    op.execute(DDL('ALTER TABLE collab_tasks DROP COLUMN IF EXISTS canvas_x'))
