"""Registry rows reported by independent business services (no cross-layer FK)."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, String, Text, text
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
