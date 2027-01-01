"""Classify AgentToken credentials as user_agent or mount_runtime and lock the value with a DB CHECK."""

from alembic import op
from sqlalchemy.schema import DDL

revision = '20270105_agent_token_kind'
down_revision = '20270104_drop_oauth_sessions'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        DDL(
            'ALTER TABLE agent_tokens ADD COLUMN IF NOT EXISTS token_kind '
            "varchar(32) NOT NULL DEFAULT 'user_agent'"
        )
    )
    op.execute(
        DDL(
            "UPDATE agent_tokens SET token_kind = 'mount_runtime' "
            'WHERE id IN (SELECT service_agent_token_id FROM steward_mounts)'
        )
    )
    op.execute(
        DDL(
            'ALTER TABLE agent_tokens DROP CONSTRAINT IF EXISTS ck_agent_tokens_token_kind'
        )
    )
    op.execute(
        DDL(
            'ALTER TABLE agent_tokens ADD CONSTRAINT ck_agent_tokens_token_kind '
            "CHECK (token_kind IN ('user_agent', 'mount_runtime'))"
        )
    )


def downgrade() -> None:
    op.execute(
        DDL('ALTER TABLE agent_tokens DROP CONSTRAINT IF EXISTS ck_agent_tokens_token_kind')
    )
    op.execute(DDL('ALTER TABLE agent_tokens DROP COLUMN IF EXISTS token_kind'))
