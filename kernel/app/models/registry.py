"""Registry rows reported by independent business services (no cross-layer FK)."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.tenant import TenantScopedMixin
from app.db.base import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class RegisteredService(TenantScopedMixin, Base):
    __tablename__ = 'registered_services'

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    service_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False, default='0.1.0')
    api_base_url: Mapped[str] = mapped_column(String(512), nullable=False, default='')
    web_entry_url: Mapped[str] = mapped_column(String(512), nullable=False, default='')
    status: Mapped[str] = mapped_column(String(16), nullable=False, default='active', server_default='active')
    manifest_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=text('now()'))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=text('now()'))


class ExternalEventSubscription(TenantScopedMixin, Base):
    """External business service event subscription (Webhook with HMAC-SHA256 or SSE stream)."""

    __tablename__ = 'external_event_subscriptions'
    __table_args__ = (
        CheckConstraint("delivery_mode IN ('webhook', 'sse')", name='ck_ext_ev_sub_mode'),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    service_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    event_types_json: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    drawer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey('drawers.id', ondelete='CASCADE'), nullable=True, index=True
    )
    delivery_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default='webhook', server_default='webhook'
    )
    webhook_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    signing_secret_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default='true')
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id'), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=text('now()')
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=text('now()')
    )


class ExternalEventDelivery(TenantScopedMixin, Base):
    """Outbound delivery log & retry queue for external service event subscriptions."""

    __tablename__ = 'external_event_deliveries'
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'delivered', 'retrying', 'failed')",
            name='ck_ext_ev_deliv_status',
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    subscription_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey('external_event_subscriptions.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    event_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    drawer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    payload_json: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default='pending', server_default='pending', index=True
    )
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3, server_default='3')
    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error: Mapped[str] = mapped_column(Text, nullable=False, default='', server_default='')
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=text('now()')
    )


class HarnessRegistration(TenantScopedMixin, Base):
    """Registered Harness runtimes (platform, local_private, hermes, byo) for authoritative privacy exit gating."""

    __tablename__ = 'harness_registrations'
    __table_args__ = (
        CheckConstraint(
            "harness_type IN ('platform','local_private','hermes','byo')",
            name='ck_harness_reg_type',
        ),
        CheckConstraint(
            "max_privacy_mode IN ('cloud_allowed','local_only')",
            name='ck_harness_reg_privacy',
        ),
        CheckConstraint("status IN ('active','disabled')", name='ck_harness_reg_status'),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    harness_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    endpoint_url: Mapped[str] = mapped_column(String(512), nullable=False, default='', server_default='')
    api_key_hash: Mapped[str] = mapped_column(String(128), nullable=False, unique=True, index=True)
    is_local_private: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default='false'
    )
    max_privacy_mode: Mapped[str] = mapped_column(
        String(24), nullable=False, default='cloud_allowed', server_default='cloud_allowed'
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default='active', server_default='active'
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id'), nullable=False
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=text('now()')
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=text('now()')
    )
