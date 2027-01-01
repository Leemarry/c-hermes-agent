"""Add context summary and compaction tracking columns to web_chat_sessions."""

from alembic import op
from sqlalchemy.schema import DDL

revision = '20270111_chat_context_compact'
down_revision = '20270110_p4_harness_reg'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        DDL(
            """
            ALTER TABLE web_chat_sessions
            ADD COLUMN IF NOT EXISTS context_summary text NOT NULL DEFAULT ''
            """
        )
    )
    op.execute(
        DDL(
            """
            ALTER TABLE web_chat_sessions
            ADD COLUMN IF NOT EXISTS compacted_through_message_id uuid
            """
        )
    )
    op.execute(
        DDL(
            """
            ALTER TABLE web_chat_sessions
            ADD COLUMN IF NOT EXISTS compacted_turns_count integer NOT NULL DEFAULT 0
            """
        )
    )
    op.execute(
        DDL(
            """
            ALTER TABLE web_chat_sessions
            ADD COLUMN IF NOT EXISTS context_tokens_estimate integer NOT NULL DEFAULT 0
            """
        )
    )


def downgrade() -> None:
    op.execute(DDL('ALTER TABLE web_chat_sessions DROP COLUMN IF EXISTS context_tokens_estimate'))
    op.execute(DDL('ALTER TABLE web_chat_sessions DROP COLUMN IF EXISTS compacted_turns_count'))
    op.execute(DDL('ALTER TABLE web_chat_sessions DROP COLUMN IF EXISTS compacted_through_message_id'))
    op.execute(DDL('ALTER TABLE web_chat_sessions DROP COLUMN IF EXISTS context_summary'))
