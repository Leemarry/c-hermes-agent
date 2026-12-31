"""Unify Web chat with mounted assistants (mount_id, module_agent_id, message status/model_label)."""

from alembic import op
from sqlalchemy.schema import DDL

revision = '20261230_unified_chat'
down_revision = '20261230_perm_reqs'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(DDL(
        'ALTER TABLE web_chat_sessions ADD COLUMN IF NOT EXISTS mount_id uuid '
        'REFERENCES steward_mounts(id) ON DELETE SET NULL'
    ))
    op.execute(DDL(
        'ALTER TABLE web_chat_sessions ADD COLUMN IF NOT EXISTS module_agent_id character varying(128)'
    ))
    op.execute(DDL(
        'CREATE INDEX IF NOT EXISTS ix_web_chat_sessions_mount_id ON web_chat_sessions (mount_id)'
    ))
    op.execute(DDL(
        'ALTER TABLE web_chat_messages ADD COLUMN IF NOT EXISTS status character varying(32)'
    ))
    op.execute(DDL(
        'ALTER TABLE web_chat_messages ADD COLUMN IF NOT EXISTS model_label character varying(160)'
    ))


def downgrade() -> None:
    op.execute(DDL('ALTER TABLE web_chat_messages DROP COLUMN IF EXISTS model_label'))
    op.execute(DDL('ALTER TABLE web_chat_messages DROP COLUMN IF EXISTS status'))
    op.execute(DDL('DROP INDEX IF EXISTS ix_web_chat_sessions_mount_id'))
    op.execute(DDL('ALTER TABLE web_chat_sessions DROP COLUMN IF EXISTS module_agent_id'))
    op.execute(DDL('ALTER TABLE web_chat_sessions DROP COLUMN IF EXISTS mount_id'))
