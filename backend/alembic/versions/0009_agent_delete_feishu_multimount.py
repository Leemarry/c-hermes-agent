"""Assistant soft delete + encrypted runtime token for multi-mount Feishu routing."""

import sqlalchemy as sa
from alembic import op

revision = "0009_feishu_multimount"
down_revision = "0008_multitenant_agents"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "agent_tokens",
        sa.Column("token_secret_encrypted", sa.Text(), nullable=True),
    )
    op.add_column(
        "steward_mounts",
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("steward_mounts", "deleted_at")
    op.drop_column("agent_tokens", "token_secret_encrypted")