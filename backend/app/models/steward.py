import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    func,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AgentPersona(Base):
    __tablename__ = "agent_personas"
    __table_args__ = (
        CheckConstraint(
            "(owner_scope = 'org_shared' AND owner_user_id IS NULL) OR "
            "(owner_scope = 'user_personal' AND owner_user_id IS NOT NULL)",
            name="ck_persona_owner",
        ),
        CheckConstraint(
            "role_preset IN ('default','pm','developer','designer','analyst','research','custom')",
            name="ck_persona_preset",
        ),
        CheckConstraint("status IN ('active','disabled')", name="ck_persona_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_scope: Mapped[str] = mapped_column(String(32))
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    avatar: Mapped[str] = mapped_column(String(512), server_default="")
    role_preset: Mapped[str] = mapped_column(String(32), server_default="default")
    system_prompt: Mapped[str] = mapped_column(Text, server_default="")
    bound_skill_ids_json: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    preferred_model_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai_model_providers.id", ondelete="SET NULL")
    )
    default_drawer_ids_json: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    allowed_extension_slots_json: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    status: Mapped[str] = mapped_column(String(16), default="active", server_default="active")
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StewardMount(Base):
    __tablename__ = "steward_mounts"
    __table_args__ = (
        CheckConstraint(
            "mount_scope IN ('org_group','user_personal_hosted','user_personal_byo')",
            name="ck_mount_scope",
        ),
        CheckConstraint(
            "runtime_type IN ('hermes','muse','custom','self_runtime') AND "
            "(mount_scope = 'org_group' OR "
            "(mount_scope = 'user_personal_hosted') = (runtime_type = 'self_runtime'))",
            name="ck_mount_runtime",
        ),
        CheckConstraint("status IN ('active','disabled')", name="ck_mount_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120))
    mount_scope: Mapped[str] = mapped_column(String(32))
    runtime_type: Mapped[str] = mapped_column(String(32))
    persona_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_personas.id"), index=True)
    service_agent_token_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_tokens.id"), unique=True
    )
    allowed_scopes_json: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    allowed_extension_slots_json: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    status: Mapped[str] = mapped_column(String(16), server_default="disabled")
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ExternalIdentityLink(Base):
    __tablename__ = "external_identity_links"
    __table_args__ = (
        UniqueConstraint("platform", "external_user_id", name="uq_external_identity"),
        CheckConstraint(
            "platform IN ('feishu_group','feishu_dm','wecom_group','weixin_dm','email')",
            name="ck_identity_platform",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    platform: Mapped[str] = mapped_column(String(32))
    external_user_id: Mapped[str] = mapped_column(String(255))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ChannelBinding(Base):
    __tablename__ = "channel_bindings"
    __table_args__ = (
        UniqueConstraint("platform", "external_chat_id", name="uq_channel_chat"),
        CheckConstraint(
            "(platform IN ('feishu_group','wecom_group') AND external_identity_link_id IS NULL) OR "
            "(platform IN ('feishu_dm','weixin_dm','email') AND external_identity_link_id IS NOT NULL)",
            name="ck_channel_identity",
        ),
        CheckConstraint(
            "owner_mode IN ('external_steward','self_runtime')", name="ck_channel_owner"
        ),
        CheckConstraint("max_agent_hops BETWEEN 1 AND 8", name="ck_channel_hops"),
        CheckConstraint(
            "NOT realtime_broadcast_enabled OR primary_broadcaster_mount_id IS NOT NULL",
            name="ck_channel_broadcaster",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    platform: Mapped[str] = mapped_column(String(32))
    external_chat_id: Mapped[str] = mapped_column(String(255))
    external_identity_link_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("external_identity_links.id")
    )
    display_name: Mapped[str] = mapped_column(String(120))
    bound_drawer_ids_json: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    owner_mode: Mapped[str] = mapped_column(String(32), server_default="external_steward")
    primary_broadcaster_mount_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("steward_mounts.id")
    )
    responder_mount_ids_json: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    max_agent_hops: Mapped[int] = mapped_column(Integer, server_default="2")
    realtime_broadcast_enabled: Mapped[bool] = mapped_column(Boolean, server_default="false")
    cron_digest_expr: Mapped[str | None] = mapped_column(String(120))
    allow_ingest_files: Mapped[bool] = mapped_column(Boolean, server_default="false")
    enabled: Mapped[bool] = mapped_column(Boolean, server_default="false")


class ChannelDeliveryLog(Base):
    __tablename__ = "channel_delivery_logs"
    __table_args__ = (
        UniqueConstraint("binding_id", "dedupe_key", name="uq_channel_delivery"),
        Index("ix_delivery_binding_created", "binding_id", "created_at"),
        CheckConstraint(
            "kind IN ('broadcast','cron','interaction','ingest')", name="ck_delivery_kind"
        ),
        CheckConstraint(
            "status IN ('claimed','sent','failed','skipped')", name="ck_delivery_status"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    binding_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("channel_bindings.id"))
    mount_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("steward_mounts.id"))
    platform: Mapped[str] = mapped_column(String(32))
    external_chat_id: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(16))
    event_id: Mapped[str | None] = mapped_column(String(128))
    dedupe_key: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16), server_default="claimed")
    summary: Mapped[str] = mapped_column(String(500), server_default="")
    error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ExternalIdentityAuthSession(Base):
    __tablename__ = "external_identity_auth_sessions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    platform: Mapped[str] = mapped_column(String(32))
    state_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
