"""Multi-tenant isolation, independent agent ownership and web chat tables."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008_multitenant_agents"
down_revision = "0007_persona_lifecycle"
branch_labels = None
depends_on = None

DEFAULT_TENANT_ID = "00000000-0000-0000-0000-000000000001"

SCOPED_TABLES = [
    "departments",
    "users",
    "user_groups",
    "user_group_members",
    "sub_admin_scopes",
    "audit_penetration_tickets",
    "quota_pools",
    "drawers",
    "drawer_grants",
    "collection_grants",
    "access_requests",
    "collections",
    "origin_records",
    "asset_nodes",
    "asset_versions",
    "asset_shares",
    "promotion_requests",
    "audit_logs",
    "notification_subscriptions",
    "user_notification_endpoints",
    "event_deliveries",
    "ai_model_providers",
    "agent_tokens",
    "agent_delegation_grants",
    "wiki_pages",
    "wiki_revisions",
    "wiki_citations",
    "document_chunks",
    "agent_personas",
    "external_identity_links",
    "steward_mounts",
    "channel_bindings",
    "channel_delivery_logs",
    "external_identity_auth_sessions",
]


def _tenant_column() -> sa.Column:
    return sa.Column(
        "tenant_id",
        postgresql.UUID(as_uuid=True),
        server_default=sa.text(f"'{DEFAULT_TENANT_ID}'::uuid"),
        nullable=True,
    )


def _create_tenant_fk(table: str) -> None:
    op.create_foreign_key(
        f"fk_{table}_tenant_id",
        table,
        "tenants",
        ["tenant_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("slug", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="active", nullable=False),
        sa.Column("max_agents", sa.Integer(), server_default="50", nullable=False),
        sa.Column("max_channel_accounts", sa.Integer(), server_default="20", nullable=False),
        sa.Column(
            "allow_employee_create_agent", sa.Boolean(), server_default="true", nullable=False
        ),
        sa.Column("allow_private_model_key", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "settings_json", postgresql.JSONB(), server_default="{}", nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("slug", name="uq_tenants_slug"),
        sa.CheckConstraint("status IN ('active','disabled')", name="ck_tenant_status"),
        sa.CheckConstraint("max_agents >= 0", name="ck_tenant_max_agents"),
        sa.CheckConstraint(
            "max_channel_accounts >= 0", name="ck_tenant_max_channel_accounts"
        ),
    )
    op.execute(
        f"""
        INSERT INTO tenants
            (id, slug, name, status, max_agents, max_channel_accounts,
             allow_employee_create_agent, allow_private_model_key, settings_json, created_at)
        VALUES
            ('{DEFAULT_TENANT_ID}'::uuid, 'default', '默认租户', 'active', 50, 20,
             true, true, '{{}}'::jsonb, now())
        ON CONFLICT DO NOTHING
        """
    )

    for table in SCOPED_TABLES:
        op.add_column(table, _tenant_column())
        if table == "audit_logs":
            # audit_logs is append-only; bypass only this schema backfill and restore immediately.
            op.execute("DROP TRIGGER IF EXISTS audit_append_only ON audit_logs")
        op.execute(
            f"UPDATE {table} SET tenant_id = '{DEFAULT_TENANT_ID}'::uuid WHERE tenant_id IS NULL"
        )
        if table == "audit_logs":
            op.execute(
                """
                CREATE TRIGGER audit_append_only
                BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_logs
                FOR EACH STATEMENT EXECUTE FUNCTION reject_audit_mutation()
                """
            )
        op.alter_column(
            table,
            "tenant_id",
            existing_type=postgresql.UUID(as_uuid=True),
            nullable=False,
            server_default=sa.text(f"'{DEFAULT_TENANT_ID}'::uuid"),
        )
        _create_tenant_fk(table)
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"], unique=False)

    op.drop_constraint("departments_name_key", "departments", type_="unique")
    op.create_unique_constraint(
        "uq_department_tenant_name", "departments", ["tenant_id", "name"]
    )
    op.drop_constraint("users_username_key", "users", type_="unique")
    op.create_unique_constraint("uq_user_tenant_username", "users", ["tenant_id", "username"])
    op.drop_constraint("users_email_key", "users", type_="unique")
    op.create_unique_constraint("uq_user_tenant_email", "users", ["tenant_id", "email"])
    op.drop_constraint("user_groups_name_key", "user_groups", type_="unique")
    op.create_unique_constraint("uq_group_tenant_name", "user_groups", ["tenant_id", "name"])
    op.drop_constraint(
        "ai_model_providers_provider_key_key", "ai_model_providers", type_="unique"
    )
    op.create_unique_constraint(
        "uq_model_tenant_key", "ai_model_providers", ["tenant_id", "provider_key"]
    )
    op.drop_constraint("uq_external_identity", "external_identity_links", type_="unique")
    op.create_unique_constraint(
        "uq_external_identity",
        "external_identity_links",
        ["tenant_id", "platform", "external_user_id"],
    )
    op.drop_constraint("uq_channel_chat", "channel_bindings", type_="unique")
    op.create_unique_constraint(
        "uq_channel_chat",
        "channel_bindings",
        ["tenant_id", "platform", "external_chat_id"],
    )

    op.add_column(
        "steward_mounts", sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=True)
    )
    op.add_column(
        "steward_mounts",
        sa.Column("model_provider_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "steward_mounts",
        sa.Column(
            "model_override_json",
            postgresql.JSONB(),
            server_default="{}",
            nullable=False,
        ),
    )
    op.add_column(
        "steward_mounts",
        sa.Column(
            "entry_modes_json",
            postgresql.JSONB(),
            server_default='["dm", "group"]',
            nullable=False,
        ),
    )
    op.create_foreign_key(
        "fk_steward_mounts_owner_user_id",
        "steward_mounts",
        "users",
        ["owner_user_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_steward_mounts_model_provider_id",
        "steward_mounts",
        "ai_model_providers",
        ["model_provider_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_steward_mounts_owner_user_id", "steward_mounts", ["owner_user_id"])
    op.create_index(
        "ix_steward_mounts_model_provider_id", "steward_mounts", ["model_provider_id"]
    )
    op.execute(
        """
        UPDATE steward_mounts AS m
        SET owner_user_id = p.owner_user_id
        FROM agent_personas AS p
        WHERE p.id = m.persona_id
          AND p.tenant_id = m.tenant_id
          AND m.mount_scope <> 'org_group'
          AND m.owner_user_id IS NULL
        """
    )

    op.create_table(
        "agent_assignments",
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text(f"'{DEFAULT_TENANT_ID}'::uuid"),
            nullable=False,
        ),
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "mount_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("steward_mounts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(length=32), server_default="member", nullable=False),
        sa.Column(
            "assigned_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_agent_assignments_tenant_id", ondelete="RESTRICT"
        ),
        sa.UniqueConstraint("mount_id", "user_id", name="uq_agent_assignment"),
    )
    op.create_index("ix_agent_assignments_tenant_id", "agent_assignments", ["tenant_id"])
    op.create_index("ix_agent_assignments_mount_id", "agent_assignments", ["mount_id"])
    op.create_index("ix_agent_assignments_user_id", "agent_assignments", ["user_id"])
    op.create_index(
        "ix_agent_assignment_tenant_mount",
        "agent_assignments",
        ["tenant_id", "mount_id"],
    )

    op.create_table(
        "agent_channel_accounts",
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text(f"'{DEFAULT_TENANT_ID}'::uuid"),
            nullable=False,
        ),
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "mount_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("steward_mounts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("platform", sa.String(length=32), nullable=False),
        sa.Column("account_label", sa.String(length=120), server_default="", nullable=False),
        sa.Column("external_app_id", sa.String(length=255), nullable=True),
        sa.Column("bot_open_id", sa.String(length=255), nullable=True),
        sa.Column("credentials_encrypted", sa.Text(), server_default="", nullable=False),
        sa.Column("status", sa.String(length=32), server_default="unconfigured", nullable=False),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_agent_channel_accounts_tenant_id",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "mount_id", "platform", name="uq_agent_channel_mount_platform"
        ),
        sa.UniqueConstraint(
            "tenant_id", "platform", "external_app_id", name="uq_agent_channel_app"
        ),
    )
    op.create_index(
        "ix_agent_channel_accounts_tenant_id", "agent_channel_accounts", ["tenant_id"]
    )
    op.create_index(
        "ix_agent_channel_accounts_mount_id", "agent_channel_accounts", ["mount_id"]
    )

    op.create_table(
        "web_chat_sessions",
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text(f"'{DEFAULT_TENANT_ID}'::uuid"),
            nullable=False,
        ),
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "mount_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("steward_mounts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=200), server_default="新对话", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_web_chat_sessions_tenant_id", ondelete="RESTRICT"
        ),
    )
    op.create_index("ix_web_chat_sessions_tenant_id", "web_chat_sessions", ["tenant_id"])
    op.create_index("ix_web_chat_sessions_user_id", "web_chat_sessions", ["user_id"])
    op.create_index("ix_web_chat_sessions_mount_id", "web_chat_sessions", ["mount_id"])

    op.create_table(
        "web_chat_messages",
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text(f"'{DEFAULT_TENANT_ID}'::uuid"),
            nullable=False,
        ),
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "session_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("web_chat_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("content", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "citations_json", postgresql.JSONB(), server_default="[]", nullable=False
        ),
        sa.Column(
            "tool_calls_json", postgresql.JSONB(), server_default="[]", nullable=False
        ),
        sa.Column(
            "audit_log_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_web_chat_messages_tenant_id", ondelete="RESTRICT"
        ),
    )
    op.create_index("ix_web_chat_messages_tenant_id", "web_chat_messages", ["tenant_id"])
    op.create_index("ix_web_chat_messages_session_id", "web_chat_messages", ["session_id"])

    # Existing mounts keep working for the employee who owns their dedicated token.
    op.execute(
        """
        INSERT INTO agent_assignments
            (tenant_id, id, mount_id, user_id, role, assigned_by, created_at)
        SELECT m.tenant_id, gen_random_uuid(), m.id, t.user_id, 'owner', t.user_id, now()
        FROM steward_mounts AS m
        JOIN agent_tokens AS t ON t.id = m.service_agent_token_id
        WHERE t.tenant_id = m.tenant_id
        ON CONFLICT (mount_id, user_id) DO NOTHING
        """
    )


def downgrade() -> None:
    op.drop_table("web_chat_messages")
    op.drop_table("web_chat_sessions")
    op.drop_table("agent_channel_accounts")
    op.drop_table("agent_assignments")

    op.drop_index("ix_steward_mounts_model_provider_id", table_name="steward_mounts")
    op.drop_index("ix_steward_mounts_owner_user_id", table_name="steward_mounts")
    op.drop_constraint(
        "fk_steward_mounts_model_provider_id", "steward_mounts", type_="foreignkey"
    )
    op.drop_constraint("fk_steward_mounts_owner_user_id", "steward_mounts", type_="foreignkey")
    op.drop_column("steward_mounts", "entry_modes_json")
    op.drop_column("steward_mounts", "model_override_json")
    op.drop_column("steward_mounts", "model_provider_id")
    op.drop_column("steward_mounts", "owner_user_id")

    op.drop_constraint("uq_channel_chat", "channel_bindings", type_="unique")
    op.create_unique_constraint(
        "uq_channel_chat", "channel_bindings", ["platform", "external_chat_id"]
    )
    op.drop_constraint("uq_external_identity", "external_identity_links", type_="unique")
    op.create_unique_constraint(
        "uq_external_identity",
        "external_identity_links",
        ["platform", "external_user_id"],
    )
    op.drop_constraint("uq_model_tenant_key", "ai_model_providers", type_="unique")
    op.create_unique_constraint(
        "ai_model_providers_provider_key_key", "ai_model_providers", ["provider_key"]
    )
    op.drop_constraint("uq_group_tenant_name", "user_groups", type_="unique")
    op.create_unique_constraint("user_groups_name_key", "user_groups", ["name"])
    op.drop_constraint("uq_user_tenant_email", "users", type_="unique")
    op.create_unique_constraint("users_email_key", "users", ["email"])
    op.drop_constraint("uq_user_tenant_username", "users", type_="unique")
    op.create_unique_constraint("users_username_key", "users", ["username"])
    op.drop_constraint("uq_department_tenant_name", "departments", type_="unique")
    op.create_unique_constraint("departments_name_key", "departments", ["name"])

    for table in reversed(SCOPED_TABLES):
        op.drop_index(f"ix_{table}_tenant_id", table_name=table)
        op.drop_constraint(f"fk_{table}_tenant_id", table, type_="foreignkey")
        op.drop_column(table, "tenant_id")
    op.drop_table("tenants")
