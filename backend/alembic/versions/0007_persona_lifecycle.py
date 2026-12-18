import sqlalchemy as sa
from alembic import op

revision = "0007_persona_lifecycle"
down_revision = "0006_channel_runtime"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "agent_personas",
        sa.Column("status", sa.String(16), server_default="active", nullable=False),
    )
    op.create_check_constraint(
        "ck_persona_status", "agent_personas", "status IN ('active','disabled')"
    )
    op.add_column(
        "agent_personas",
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade():
    op.drop_column("agent_personas", "deleted_at")
    op.drop_constraint("ck_persona_status", "agent_personas", type_="check")
    op.drop_column("agent_personas", "status")
