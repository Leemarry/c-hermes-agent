import sqlalchemy as sa
from alembic import op

revision = "0006_channel_runtime"
down_revision = "0005_steward_mounts"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "channel_delivery_logs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("binding_id", sa.Uuid(), sa.ForeignKey("channel_bindings.id"), nullable=False),
        sa.Column("mount_id", sa.Uuid(), sa.ForeignKey("steward_mounts.id"), nullable=False),
        sa.Column("platform", sa.String(32), nullable=False),
        sa.Column("external_chat_id", sa.String(255), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("event_id", sa.String(128)),
        sa.Column("dedupe_key", sa.String(255), nullable=False),
        sa.Column("status", sa.String(16), server_default="claimed", nullable=False),
        sa.Column("summary", sa.String(500), server_default="", nullable=False),
        sa.Column("error", sa.String(500)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("delivered_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("binding_id", "dedupe_key", name="uq_channel_delivery"),
        sa.CheckConstraint(
            "kind IN ('broadcast','cron','interaction','ingest')", name="ck_delivery_kind"
        ),
        sa.CheckConstraint(
            "status IN ('claimed','sent','failed','skipped')", name="ck_delivery_status"
        ),
    )
    op.create_index(
        "ix_delivery_binding_created", "channel_delivery_logs", ["binding_id", "created_at"]
    )
    op.create_table(
        "external_identity_auth_sessions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("platform", sa.String(32), nullable=False),
        sa.Column("state_hash", sa.String(64), unique=True, nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index(
        "ix_external_identity_auth_sessions_user_id", "external_identity_auth_sessions", ["user_id"]
    )


def downgrade():
    op.drop_table("external_identity_auth_sessions")
    op.drop_table("channel_delivery_logs")
