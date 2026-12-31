"""Add archived_at to web_chat_sessions for session archive."""

from alembic import op
from sqlalchemy.schema import DDL

revision = '20261231_chat_session_archive'
down_revision = '20261231_registered_services'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(DDL('ALTER TABLE web_chat_sessions ADD COLUMN IF NOT EXISTS archived_at timestamp with time zone'))
    op.execute(DDL('CREATE INDEX IF NOT EXISTS ix_web_chat_sessions_archived_at ON web_chat_sessions (archived_at)'))


def downgrade() -> None:
    op.execute(DDL('DROP INDEX IF EXISTS ix_web_chat_sessions_archived_at'))
    op.execute(DDL('ALTER TABLE web_chat_sessions DROP COLUMN IF EXISTS archived_at'))
