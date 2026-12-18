"""Steward personas, dedicated mounts, channel bindings and verified identities."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005_steward_mounts"
down_revision = "0004_enterprise_notif_perf"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_personas",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_scope", sa.String(length=32), nullable=False),
        sa.Column("owner_user_id", sa.UUID(), nullable=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("avatar", sa.String(length=512), server_default="", nullable=False),
        sa.Column("role_preset", sa.String(length=32), server_default="default", nullable=False),
        sa.Column("system_prompt", sa.Text(), server_default="", nullable=False),
        sa.Column("bound_skill_ids_json", postgresql.JSONB(), server_default="[]", nullable=False),
        sa.Column("preferred_model_id", sa.UUID(), nullable=True),
        sa.Column(
            "default_drawer_ids_json", postgresql.JSONB(), server_default="[]", nullable=False
        ),
        sa.Column(
            "allowed_extension_slots_json", postgresql.JSONB(), server_default="[]", nullable=False
        ),
        sa.CheckConstraint(
            "(owner_scope = 'org_shared' AND owner_user_id IS NULL) OR (owner_scope = 'user_personal' AND owner_user_id IS NOT NULL)",
            name="ck_persona_owner",
        ),
        sa.CheckConstraint(
            "role_preset IN ('default','pm','developer','designer','analyst','research','custom')",
            name="ck_persona_preset",
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
        ),
        sa.ForeignKeyConstraint(
            ["preferred_model_id"], ["ai_model_providers.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_agent_personas_owner_user_id"), "agent_personas", ["owner_user_id"], unique=False
    )
    op.create_table(
        "external_identity_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("platform", sa.String(length=32), nullable=False),
        sa.Column("external_user_id", sa.String(length=255), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "platform IN ('feishu_group','feishu_dm','wecom_group','weixin_dm','email')",
            name="ck_identity_platform",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("platform", "external_user_id", name="uq_external_identity"),
    )
    op.create_index(
        op.f("ix_external_identity_links_user_id"),
        "external_identity_links",
        ["user_id"],
        unique=False,
    )
    op.create_table(
        "steward_mounts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("mount_scope", sa.String(length=32), nullable=False),
        sa.Column("runtime_type", sa.String(length=32), nullable=False),
        sa.Column("persona_id", sa.Uuid(), nullable=False),
        sa.Column("service_agent_token_id", sa.UUID(), nullable=False),
        sa.Column("allowed_scopes_json", postgresql.JSONB(), server_default="[]", nullable=False),
        sa.Column(
            "allowed_extension_slots_json", postgresql.JSONB(), server_default="[]", nullable=False
        ),
        sa.Column("status", sa.String(length=16), server_default="disabled", nullable=False),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "mount_scope IN ('org_group','user_personal_hosted','user_personal_byo')",
            name="ck_mount_scope",
        ),
        sa.CheckConstraint(
            "runtime_type IN ('hermes','muse','custom','self_runtime') AND (mount_scope = 'org_group' OR (mount_scope = 'user_personal_hosted') = (runtime_type = 'self_runtime'))",
            name="ck_mount_runtime",
        ),
        sa.CheckConstraint("status IN ('active','disabled')", name="ck_mount_status"),
        sa.ForeignKeyConstraint(
            ["persona_id"],
            ["agent_personas.id"],
        ),
        sa.ForeignKeyConstraint(
            ["service_agent_token_id"],
            ["agent_tokens.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("service_agent_token_id"),
    )
    op.create_index(
        op.f("ix_steward_mounts_persona_id"), "steward_mounts", ["persona_id"], unique=False
    )
    op.create_table(
        "channel_bindings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("platform", sa.String(length=32), nullable=False),
        sa.Column("external_chat_id", sa.String(length=255), nullable=False),
        sa.Column("external_identity_link_id", sa.Uuid(), nullable=True),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column("bound_drawer_ids_json", postgresql.JSONB(), server_default="[]", nullable=False),
        sa.Column(
            "owner_mode", sa.String(length=32), server_default="external_steward", nullable=False
        ),
        sa.Column("primary_broadcaster_mount_id", sa.Uuid(), nullable=True),
        sa.Column(
            "responder_mount_ids_json", postgresql.JSONB(), server_default="[]", nullable=False
        ),
        sa.Column("max_agent_hops", sa.Integer(), server_default="2", nullable=False),
        sa.Column(
            "realtime_broadcast_enabled", sa.Boolean(), server_default="false", nullable=False
        ),
        sa.Column("cron_digest_expr", sa.String(length=120), nullable=True),
        sa.Column("allow_ingest_files", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="false", nullable=False),
        sa.CheckConstraint(
            "(platform IN ('feishu_group','wecom_group') AND external_identity_link_id IS NULL) OR (platform IN ('feishu_dm','weixin_dm','email') AND external_identity_link_id IS NOT NULL)",
            name="ck_channel_identity",
        ),
        sa.CheckConstraint(
            "owner_mode IN ('external_steward','self_runtime')", name="ck_channel_owner"
        ),
        sa.CheckConstraint(
            "NOT realtime_broadcast_enabled OR primary_broadcaster_mount_id IS NOT NULL",
            name="ck_channel_broadcaster",
        ),
        sa.CheckConstraint("max_agent_hops BETWEEN 1 AND 8", name="ck_channel_hops"),
        sa.ForeignKeyConstraint(
            ["external_identity_link_id"],
            ["external_identity_links.id"],
        ),
        sa.ForeignKeyConstraint(
            ["primary_broadcaster_mount_id"],
            ["steward_mounts.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("platform", "external_chat_id", name="uq_channel_chat"),
    )
    op.execute("""
        CREATE FUNCTION reject_audit_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit_logs is append-only';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER audit_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_logs
        FOR EACH STATEMENT EXECUTE FUNCTION reject_audit_mutation()
    """)


def downgrade() -> None:
    # Dropping the mount must never turn a service credential into an unrestricted user token.
    op.execute(
        "UPDATE agent_tokens SET is_active = false WHERE id IN (SELECT service_agent_token_id FROM steward_mounts)"
    )
    op.execute("DROP TRIGGER audit_append_only ON audit_logs")
    op.execute("DROP FUNCTION reject_audit_mutation()")
    op.drop_table("channel_bindings")
    op.drop_table("steward_mounts")
    op.drop_table("external_identity_links")
    op.drop_table("agent_personas")
