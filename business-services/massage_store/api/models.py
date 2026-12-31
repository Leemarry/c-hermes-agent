"""Data models for the massage_store business module (isolated metadata)."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, declared_attr

from .config import DEFAULT_TENANT_ID, DEFAULT_TENANT_ID_STR

BIZ_METADATA = MetaData()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class BizBase(DeclarativeBase):
    metadata = BIZ_METADATA


class BizTenantRowMixin:
    """UUID PK + tenant_id + created_at/updated_at for every business table."""

    @declared_attr
    def tenant_id(cls) -> Mapped[uuid.UUID]:
        return mapped_column(
            UUID(as_uuid=True),
            nullable=False,
            default=DEFAULT_TENANT_ID,
            server_default=text(f"'{DEFAULT_TENANT_ID_STR}'::uuid"),
            index=True,
        )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=text('now()'),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=text('now()'),
    )


class MassageStore(BizTenantRowMixin, BizBase):
    __tablename__ = 'biz_massage_store'
    __table_args__ = (
        UniqueConstraint('tenant_id', 'drawer_id', name='uq_biz_massage_store_drawer'),
        CheckConstraint("status IN ('active','inactive')", name='ck_biz_massage_store_status'),
    )

    name: Mapped[str] = mapped_column(String(160), nullable=False)
    address: Mapped[str] = mapped_column(Text, nullable=False, default='', server_default='')
    manager_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    drawer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default='active', server_default='active')


class MassageDevice(BizTenantRowMixin, BizBase):
    __tablename__ = 'biz_massage_device'
    __table_args__ = (
        UniqueConstraint('tenant_id', 'code', name='uq_biz_massage_device_code'),
        CheckConstraint("status IN ('normal','fault','repairing','disabled')", name='ck_biz_massage_device_status'),
    )

    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('biz_massage_store.id', ondelete='RESTRICT'), nullable=False, index=True,
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(120), nullable=False, default='', server_default='')
    serial_no: Mapped[str] = mapped_column(String(120), nullable=False, default='', server_default='')
    status: Mapped[str] = mapped_column(String(16), nullable=False, default='normal', server_default='normal')
    installed_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default='', server_default='')


class MassageRepairTicket(BizTenantRowMixin, BizBase):
    __tablename__ = 'biz_massage_repair_ticket'
    __table_args__ = (
        CheckConstraint(
            "status IN ('open','assigned','resolved','closed')",
            name='ck_biz_massage_repair_ticket_status',
        ),
    )

    device_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('biz_massage_device.id', ondelete='RESTRICT'), nullable=False, index=True,
    )
    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('biz_massage_store.id', ondelete='RESTRICT'), nullable=False, index=True,
    )
    reporter_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    assignee_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default='', server_default='')
    photo_asset_ids: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"),
    )
    ai_suggestion: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default='open', server_default='open')
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MassageInspection(BizTenantRowMixin, BizBase):
    __tablename__ = 'biz_massage_inspection'
    __table_args__ = (
        CheckConstraint("kind IN ('open','close','hygiene','device')", name='ck_biz_massage_inspection_kind'),
    )

    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('biz_massage_store.id', ondelete='RESTRICT'), nullable=False, index=True,
    )
    inspector_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    items_json: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"),
    )
    photo_asset_ids: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"),
    )
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default='false')


class MassageTherapist(BizTenantRowMixin, BizBase):
    __tablename__ = 'biz_massage_therapist'
    __table_args__ = ()

    store_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('biz_massage_store.id', ondelete='RESTRICT'), nullable=False, index=True,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    certificates_json: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"),
    )
    hired_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default='true')
