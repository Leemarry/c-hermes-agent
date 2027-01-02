"""Add structured compaction state card columns and tool payload offloading table."""

from alembic import op
from sqlalchemy.schema import DDL

revision = '0005_harness_compaction_payloads'
down_revision = '0004_harness_task_runs'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(DDL("ALTER TABLE harness_chat_sessions ADD COLUMN IF NOT EXISTS mode varchar(24) NOT NULL DEFAULT 'quick'"))
    op.execute(DDL('ALTER TABLE harness_chat_sessions ADD COLUMN IF NOT EXISTS mount_id varchar(64)'))
    op.execute(DDL("ALTER TABLE harness_chat_sessions ADD COLUMN IF NOT EXISTS drawer_ids_json jsonb NOT NULL DEFAULT '[]'::jsonb"))
    op.execute(DDL('ALTER TABLE harness_chat_sessions ADD COLUMN IF NOT EXISTS state_card_json jsonb'))
    op.execute(DDL('ALTER TABLE harness_chat_sessions ADD COLUMN IF NOT EXISTS compacted_through_message_id varchar(64)'))
    op.execute(DDL('ALTER TABLE harness_chat_sessions ADD COLUMN IF NOT EXISTS compacted_turns_count integer NOT NULL DEFAULT 0'))
    op.execute(DDL('ALTER TABLE harness_chat_sessions ADD COLUMN IF NOT EXISTS context_tokens_estimate integer NOT NULL DEFAULT 0'))
    op.execute(
        DDL(
            """
            CREATE TABLE IF NOT EXISTS harness_tool_payloads (
                id varchar(64) PRIMARY KEY,
                session_id varchar(64) NOT NULL REFERENCES harness_chat_sessions(id) ON DELETE CASCADE,
                turn_no integer NOT NULL DEFAULT 1,
                ref_id varchar(64) NOT NULL,
                tool_name varchar(64) NOT NULL DEFAULT 'read_asset_slice',
                asset_id varchar(64),
                version_num integer,
                summary_line text NOT NULL DEFAULT '',
                payload_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                created_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
    )
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_harness_tool_payloads_session ON harness_tool_payloads (session_id)'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_harness_tool_payloads_ref ON harness_tool_payloads (ref_id)'))


def downgrade() -> None:
    op.execute(DDL('DROP TABLE IF EXISTS harness_tool_payloads'))
    op.execute(DDL('ALTER TABLE harness_chat_sessions DROP COLUMN IF EXISTS context_tokens_estimate'))
    op.execute(DDL('ALTER TABLE harness_chat_sessions DROP COLUMN IF EXISTS compacted_turns_count'))
    op.execute(DDL('ALTER TABLE harness_chat_sessions DROP COLUMN IF EXISTS compacted_through_message_id'))
    op.execute(DDL('ALTER TABLE harness_chat_sessions DROP COLUMN IF EXISTS state_card_json'))
    op.execute(DDL('ALTER TABLE harness_chat_sessions DROP COLUMN IF EXISTS drawer_ids_json'))
    op.execute(DDL('ALTER TABLE harness_chat_sessions DROP COLUMN IF EXISTS mount_id'))
    op.execute(DDL('ALTER TABLE harness_chat_sessions DROP COLUMN IF EXISTS mode'))
