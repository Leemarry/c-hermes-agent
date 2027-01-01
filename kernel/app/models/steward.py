import uuid
from datetime import datetime
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base
from app.models.tenant import TenantScopedMixin


class AgentPersona(TenantScopedMixin, Base):
    __tablename__ = 'agent_personas'
    __table_args__ = (
        CheckConstraint(
            "(owner_scope = 'org_shared' AND owner_user_id IS NULL) OR (owner_scope = 'user_personal' AND owner_user_id IS NOT NULL)",
            name='ck_persona_owner',
        ),
        CheckConstraint(
            "role_preset IN ('default','pm','developer','designer','analyst','research','custom')",
            name='ck_persona_preset',
        ),
        CheckConstraint("status IN ('active','disabled')", name='ck_persona_status'),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_scope: Mapped[str] = mapped_column(String(32))
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey('users.id'), index=True)
    name: Mapped[str] = mapped_column(String(120))
    avatar: Mapped[str] = mapped_column(String(512), server_default='')
    role_preset: Mapped[str] = mapped_column(String(32), server_default='default')
    system_prompt: Mapped[str] = mapped_column(Text, server_default='')
    bound_skill_ids_json: Mapped[list[str]] = mapped_column(JSONB, server_default='[]')
    preferred_model_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey('ai_model_providers.id', ondelete='SET NULL')
    )
    default_drawer_ids_json: Mapped[list[str]] = mapped_column(JSONB, server_default='[]')
    allowed_extension_slots_json: Mapped[list[str]] = mapped_column(JSONB, server_default='[]')
    status: Mapped[str] = mapped_column(String(16), default='active', server_default='active')
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StewardMount(TenantScopedMixin, Base):
    __tablename__ = 'steward_mounts'
    __table_args__ = (
        CheckConstraint(
            "mount_scope IN ('org_group','user_personal_hosted','user_personal_byo')",
            name='ck_mount_scope',
        ),
        CheckConstraint(
            "runtime_type IN ('hermes','muse','custom','self_runtime') AND (mount_scope = 'org_group' OR (mount_scope = 'user_personal_hosted') = (runtime_type = 'self_runtime'))",
            name='ck_mount_runtime',
        ),
        CheckConstraint("status IN ('active','disabled')", name='ck_mount_status'),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120))
    mount_scope: Mapped[str] = mapped_column(String(32))
    runtime_type: Mapped[str] = mapped_column(String(32))
    persona_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('agent_personas.id'), index=True)
    service_agent_token_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey('agent_tokens.id'), unique=True
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey('users.id'), nullable=True, index=True
    )
    model_provider_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey('ai_model_providers.id', ondelete='SET NULL'), nullable=True, index=True
    )
    model_override_json: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default='{}'
    )
    entry_modes_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=lambda: ['dm', 'group'], server_default='["dm", "group"]'
    )
    allowed_scopes_json: Mapped[list[str]] = mapped_column(JSONB, server_default='[]')
    allowed_extension_slots_json: Mapped[list[str]] = mapped_column(JSONB, server_default='[]')
    status: Mapped[str] = mapped_column(String(16), server_default='disabled')
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AssistantSchedule(TenantScopedMixin, Base):
    __tablename__ = 'assistant_schedules'
    __table_args__ = (
        CheckConstraint("cron_expr <> ''", name='ck_assistant_schedule_cron'),
        CheckConstraint(
            "status IN ('active','paused','deleted')", name='ck_assistant_schedule_status'
        ),
        Index('ix_assistant_schedule_due', 'tenant_id', 'status', 'next_run_at'),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    assistant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey('steward_mounts.id', ondelete='CASCADE'), nullable=False, index=True
    )
    binding_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey('channel_bindings.id', ondelete='CASCADE'), nullable=True, index=True
    )
    cron_expr: Mapped[str] = mapped_column(String(120), nullable=False)
    timezone_name: Mapped[str] = mapped_column(
        String(64), nullable=False, server_default='Asia/Shanghai'
    )
    target_session: Mapped[str | None] = mapped_column(String(255), nullable=True)
    payload_json: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default='{}'
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default='active')
    next_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    last_triggered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey('users.id'), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text('now()')
    )


class AgentAssignment(TenantScopedMixin, Base):
    __tablename__ = 'agent_assignments'
    __table_args__ = (
        UniqueConstraint('mount_id', 'user_id', name='uq_agent_assignment'),
        Index('ix_agent_assignment_tenant_mount', 'tenant_id', 'mount_id'),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    mount_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey('steward_mounts.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(
        String(32), nullable=False, default='member', server_default='member'
    )
    assigned_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id'), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text('now()')
    )


class AgentChannelAccount(TenantScopedMixin, Base):
    __tablename__ = 'agent_channel_accounts'
    __table_args__ = (
        UniqueConstraint('mount_id', 'platform', name='uq_agent_channel_mount_platform'),
        UniqueConstraint('tenant_id', 'platform', 'external_app_id', name='uq_agent_channel_app'),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    mount_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey('steward_mounts.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    account_label: Mapped[str] = mapped_column(
        String(120), nullable=False, default='', server_default=''
    )
    external_app_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    bot_open_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    credentials_encrypted: Mapped[str] = mapped_column(
        Text, nullable=False, default='', server_default=''
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default='unconfigured', server_default='unconfigured'
    )
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text('now()')
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text('now()'), onupdate=func.now()
    )


class ExternalIdentityLink(TenantScopedMixin, Base):
    __tablename__ = 'external_identity_links'
    __table_args__ = (
        UniqueConstraint('tenant_id', 'platform', 'external_user_id', name='uq_external_identity'),
        CheckConstraint(
            "platform IN ('feishu_group','feishu_dm','wecom_group','weixin_dm','email')",
            name='ck_identity_platform',
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('users.id'), index=True)
    platform: Mapped[str] = mapped_column(String(32))
    external_user_id: Mapped[str] = mapped_column(String(255))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ChannelBinding(TenantScopedMixin, Base):
    __tablename__ = 'channel_bindings'
    __table_args__ = (
        UniqueConstraint('tenant_id', 'platform', 'external_chat_id', name='uq_channel_chat'),
        CheckConstraint(
            "(platform IN ('feishu_group','wecom_group') AND external_identity_link_id IS NULL) OR (platform IN ('feishu_dm','weixin_dm','email') AND external_identity_link_id IS NOT NULL)",
            name='ck_channel_identity',
        ),
        CheckConstraint(
            "owner_mode IN ('external_steward','self_runtime')", name='ck_channel_owner'
        ),
        CheckConstraint('max_agent_hops BETWEEN 1 AND 8', name='ck_channel_hops'),
        CheckConstraint(
            'NOT realtime_broadcast_enabled OR primary_broadcaster_mount_id IS NOT NULL',
            name='ck_channel_broadcaster',
        ),
        CheckConstraint(
            'throttle_window_minutes BETWEEN 0 AND 1440', name='ck_channel_throttle_window'
        ),
        CheckConstraint(
            "overflow_policy IN ('coalesce_digest','drop_silent','allow_all')",
            name='ck_channel_overflow_policy',
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    platform: Mapped[str] = mapped_column(String(32))
    external_chat_id: Mapped[str] = mapped_column(String(255))
    external_identity_link_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey('external_identity_links.id')
    )
    display_name: Mapped[str] = mapped_column(String(120))
    bound_drawer_ids_json: Mapped[list[str]] = mapped_column(JSONB, server_default='[]')
    owner_mode: Mapped[str] = mapped_column(String(32), server_default='external_steward')
    primary_broadcaster_mount_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey('steward_mounts.id')
    )
    responder_mount_ids_json: Mapped[list[str]] = mapped_column(JSONB, server_default='[]')
    max_agent_hops: Mapped[int] = mapped_column(Integer, server_default='2')
    realtime_broadcast_enabled: Mapped[bool] = mapped_column(Boolean, server_default='false')
    allow_proactive_broadcast: Mapped[bool] = mapped_column(Boolean, server_default='false')
    throttle_window_minutes: Mapped[int] = mapped_column(Integer, server_default='30')
    overflow_policy: Mapped[str] = mapped_column(String(24), server_default='coalesce_digest')
    quiet_hours_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    urgent_bypass: Mapped[bool] = mapped_column(Boolean, server_default='true')
    allow_ingest_files: Mapped[bool] = mapped_column(Boolean, server_default='false')
    enabled: Mapped[bool] = mapped_column(Boolean, server_default='false')


class ChannelDeliveryLog(TenantScopedMixin, Base):
    __tablename__ = 'channel_delivery_logs'
    __table_args__ = (
        UniqueConstraint('binding_id', 'dedupe_key', name='uq_channel_delivery'),
        Index('ix_delivery_binding_created', 'binding_id', 'created_at'),
        CheckConstraint(
            "kind IN ('broadcast','cron','interaction','ingest')", name='ck_delivery_kind'
        ),
        CheckConstraint(
            "status IN ('claimed','sent','failed','skipped')", name='ck_delivery_status'
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    binding_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('channel_bindings.id'))
    mount_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('steward_mounts.id'))
    platform: Mapped[str] = mapped_column(String(32))
    external_chat_id: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(16))
    event_id: Mapped[str | None] = mapped_column(String(128))
    dedupe_key: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16), server_default='claimed')
    summary: Mapped[str] = mapped_column(String(500), server_default='')
    error: Mapped[str | None] = mapped_column(String(500))
    retry_payload_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    retry_text: Mapped[str | None] = mapped_column(String(3200), nullable=True)
    retry_idempotency_key: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ExternalIdentityAuthSession(TenantScopedMixin, Base):
    __tablename__ = 'external_identity_auth_sessions'
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey('users.id'), index=True)
    platform: Mapped[str] = mapped_column(String(32))
    state_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WebChatSession(TenantScopedMixin, Base):
    __tablename__ = 'web_chat_sessions'
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True
    )
    drawer_ids_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default='[]'
    )
    mount_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey('steward_mounts.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    module_agent_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    title: Mapped[str] = mapped_column(
        String(200), nullable=False, default='新对话', server_default='新对话'
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text('now()')
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text('now()'), onupdate=func.now()
    )


class WebChatMessage(TenantScopedMixin, Base):
    __tablename__ = 'web_chat_messages'
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey('web_chat_sessions.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False, default='', server_default='')
    citations_json: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default='[]'
    )
    tool_calls_json: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default='[]'
    )
    status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    model_label: Mapped[str | None] = mapped_column(String(160), nullable=True)
    audit_log_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text('now()')
    )
