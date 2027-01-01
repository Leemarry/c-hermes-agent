import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base
from app.models.tenant import TenantScopedMixin


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class AuditLog(TenantScopedMixin, Base):
    """Append-only enterprise security & behavior ledger."""

    __tablename__ = 'audit_logs'
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id'), nullable=True, index=True
    )
    auth_mode: Mapped[str] = mapped_column(String(32), nullable=False, default='web_session')
    agent_token_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True
    )
    delegation_grant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True
    )
    drawer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True
    )
    origin_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True
    )
    result: Mapped[str] = mapped_column(String(32), nullable=False, default='success')
    detail_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    ip_address: Mapped[str] = mapped_column(String(64), nullable=False, default='')


class NotificationSubscription(TenantScopedMixin, Base):
    __tablename__ = 'notification_subscriptions'
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True
    )
    drawer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey('drawers.id', ondelete='CASCADE'), nullable=True
    )
    collection_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey('collections.id', ondelete='CASCADE'), nullable=True
    )
    keywords_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    urgency_threshold: Mapped[str] = mapped_column(String(32), nullable=False, default='normal')
    channels_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=lambda: ['sse'])
    digest_cron: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class UserNotificationEndpoint(TenantScopedMixin, Base):
    __tablename__ = 'user_notification_endpoints'
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True
    )
    channel_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_config_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    is_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class UserNotificationPreference(TenantScopedMixin, Base):
    __tablename__ = 'user_notification_preferences'
    __table_args__ = (
        UniqueConstraint('tenant_id', 'user_id', name='uq_user_notif_pref'),
        CheckConstraint(
            'throttle_window_minutes BETWEEN 0 AND 1440', name='ck_user_pref_throttle_window'
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True
    )
    receive_normal_events: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default='true'
    )
    forward_to_agent: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default='false'
    )
    forward_to_feishu_dm: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default='false'
    )
    muted_drawer_ids_json: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default='[]'
    )
    throttle_window_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=15, server_default='15'
    )
    quiet_hours_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class EventDelivery(TenantScopedMixin, Base):
    __tablename__ = 'event_deliveries'
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    recipient_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id'), nullable=False, index=True
    )
    channel: Mapped[str] = mapped_column(String(32), nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    delivery_status: Mapped[str] = mapped_column(String(32), nullable=False, default='pending')
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_read: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
