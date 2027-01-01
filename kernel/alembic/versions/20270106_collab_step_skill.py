"""Add goal_type/acceptance_criteria to collab_goals, step_code/skill_package_id to collab_tasks, and action_gate_card msg_type."""

from alembic import op
from sqlalchemy.schema import DDL

revision = '20270106_collab_step_skill'
down_revision = '20270105_agent_token_kind'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        DDL(
            "ALTER TABLE collab_goals ADD COLUMN IF NOT EXISTS goal_type varchar(32) NOT NULL DEFAULT 'completion'"
        )
    )
    op.execute(
        DDL("ALTER TABLE collab_goals DROP CONSTRAINT IF EXISTS ck_collab_goals_goal_type")
    )
    op.execute(
        DDL(
            "ALTER TABLE collab_goals ADD CONSTRAINT ck_collab_goals_goal_type "
            "CHECK (goal_type IN ('completion','milestone','ongoing'))"
        )
    )
    op.execute(
        DDL(
            "ALTER TABLE collab_goals ADD COLUMN IF NOT EXISTS acceptance_criteria jsonb NOT NULL DEFAULT '[]'::jsonb"
        )
    )
    op.execute(DDL('ALTER TABLE collab_tasks ADD COLUMN IF NOT EXISTS step_code varchar(24)'))
    op.execute(
        DDL(
            'ALTER TABLE collab_tasks ADD COLUMN IF NOT EXISTS skill_package_id uuid '
            'REFERENCES skill_packages(id) ON DELETE SET NULL'
        )
    )
    op.execute(
        DDL(
            'CREATE INDEX IF NOT EXISTS ix_collab_tasks_skill_package_id ON collab_tasks (skill_package_id)'
        )
    )
    op.execute(
        DDL('ALTER TABLE space_chat_messages DROP CONSTRAINT IF EXISTS ck_space_chat_messages_msg_type')
    )
    op.execute(
        DDL(
            'ALTER TABLE space_chat_messages ADD CONSTRAINT ck_space_chat_messages_msg_type '
            "CHECK (msg_type IN ('text','asset_ref','ai_command','proposal_card','report_card','system_event','action_gate_card'))"
        )
    )


def downgrade() -> None:
    op.execute(
        DDL('ALTER TABLE space_chat_messages DROP CONSTRAINT IF EXISTS ck_space_chat_messages_msg_type')
    )
    op.execute(
        DDL(
            'ALTER TABLE space_chat_messages ADD CONSTRAINT ck_space_chat_messages_msg_type '
            "CHECK (msg_type IN ('text','asset_ref','ai_command','proposal_card','report_card','system_event'))"
        )
    )
    op.execute(DDL('DROP INDEX IF EXISTS ix_collab_tasks_skill_package_id'))
    op.execute(DDL('ALTER TABLE collab_tasks DROP COLUMN IF EXISTS skill_package_id'))
    op.execute(DDL('ALTER TABLE collab_tasks DROP COLUMN IF EXISTS step_code'))
    op.execute(DDL('ALTER TABLE collab_goals DROP COLUMN IF EXISTS acceptance_criteria'))
    op.execute(
        DDL('ALTER TABLE collab_goals DROP CONSTRAINT IF EXISTS ck_collab_goals_goal_type')
    )
    op.execute(DDL('ALTER TABLE collab_goals DROP COLUMN IF EXISTS goal_type'))
