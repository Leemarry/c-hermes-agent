"""Add collab_flow_templates table for Round 1 W7 flow templates."""

from alembic import op
from sqlalchemy.schema import DDL

revision = '20270108_collab_flow_tpl'
down_revision = '20270107_collab_task_exec'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        DDL(
            """
            CREATE TABLE IF NOT EXISTS collab_flow_templates (
                id uuid PRIMARY KEY,
                tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
                drawer_id uuid NOT NULL REFERENCES drawers(id) ON DELETE CASCADE,
                name varchar(120) NOT NULL,
                note text NOT NULL DEFAULT '',
                deliverable_shape varchar(160) NOT NULL DEFAULT '',
                task_steps jsonb NOT NULL DEFAULT '[]'::jsonb,
                kickoff_prompt text NOT NULL DEFAULT '',
                acceptance_checklist jsonb NOT NULL DEFAULT '[]'::jsonb,
                origin varchar(24) NOT NULL DEFAULT 'manual',
                usage_count integer NOT NULL DEFAULT 0,
                created_by_user_id uuid NOT NULL REFERENCES users(id),
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT ck_collab_flow_templates_origin CHECK (origin IN ('builtin','saved','manual'))
            )
            """
        )
    )
    op.execute(
        DDL(
            'CREATE INDEX IF NOT EXISTS ix_collab_flow_templates_tenant_id '
            'ON collab_flow_templates (tenant_id)'
        )
    )
    op.execute(
        DDL(
            'CREATE INDEX IF NOT EXISTS ix_collab_flow_templates_drawer_id '
            'ON collab_flow_templates (drawer_id)'
        )
    )


def downgrade() -> None:
    op.execute(DDL('DROP TABLE IF EXISTS collab_flow_templates'))
