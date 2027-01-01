"""Add collab_task_assignees (multi-assignee join table) and backfill from collab_tasks.assignee_user_id."""

from alembic import op
from sqlalchemy.schema import DDL

revision = '20270102_collab_task_assignees'
down_revision = '20270101_collab_tasks_chat'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(DDL("""
        CREATE TABLE IF NOT EXISTS collab_task_assignees (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL DEFAULT '00000000-0000-0000-0000-000000000001'::uuid REFERENCES tenants(id) ON DELETE RESTRICT,
            drawer_id uuid NOT NULL REFERENCES drawers(id) ON DELETE CASCADE,
            task_id uuid NOT NULL REFERENCES collab_tasks(id) ON DELETE CASCADE,
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_by_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at timestamp with time zone NOT NULL DEFAULT now(),
            CONSTRAINT uq_collab_task_assignees_task_user UNIQUE (task_id, user_id)
        )
    """))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_collab_task_assignees_tenant_id ON collab_task_assignees (tenant_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_collab_task_assignees_drawer_id ON collab_task_assignees (drawer_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_collab_task_assignees_task_id ON collab_task_assignees (task_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_collab_task_assignees_user_id ON collab_task_assignees (user_id)'))
    # Backfill: every legacy single assignee becomes the first row of the multi-assignee set.
    op.execute(DDL("""
        INSERT INTO collab_task_assignees (id, tenant_id, drawer_id, task_id, user_id, created_by_user_id, created_at)
        SELECT gen_random_uuid(), t.tenant_id, t.drawer_id, t.id, t.assignee_user_id, t.created_by_user_id, t.created_at
        FROM collab_tasks t
        WHERE t.assignee_user_id IS NOT NULL
        ON CONFLICT (task_id, user_id) DO NOTHING
    """))


def downgrade() -> None:
    op.execute(DDL('DROP TABLE IF EXISTS collab_task_assignees'))
