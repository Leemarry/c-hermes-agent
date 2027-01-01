import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base
from app.models.tenant import TenantScopedMixin


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class QuotaPool(TenantScopedMixin, Base):
    __tablename__ = 'quota_pools'
    __table_args__ = (
        Index(
            'uq_quota_pool_org_public_active',
            'tenant_id',
            'pool_type',
            unique=True,
            postgresql_where=text("pool_type = 'org_public' AND status = 'active'"),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    pool_type: Mapped[str] = mapped_column(String(32), nullable=False)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=True
    )
    parent_pool_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey('quota_pools.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    quota_limit_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    allocated_to_children_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    used_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default='active')
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class Drawer(TenantScopedMixin, Base):
    __tablename__ = 'drawers'
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default='')
    drawer_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id'), nullable=False, index=True
    )
    quota_pool_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('quota_pools.id'), nullable=False, index=True
    )
    forked_from_drawer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey('drawers.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    visibility_mode: Mapped[str] = mapped_column(String(32), nullable=False, default='hidden')
    join_policy: Mapped[str] = mapped_column(String(32), nullable=False, default='private')
    governance_mode: Mapped[str] = mapped_column(String(32), nullable=False, default='none')
    publish_policy: Mapped[str] = mapped_column(String(32), nullable=False, default='auto_publish')
    ai_privacy_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default='cloud_allowed'
    )
    auto_compile_wiki: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    wiki_schema_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    acl_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default='active')
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class DrawerGrant(TenantScopedMixin, Base):
    __tablename__ = 'drawer_grants'
    __table_args__ = (
        UniqueConstraint('drawer_id', 'subject_type', 'subject_id', name='uq_drawer_subject'),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    drawer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('drawers.id', ondelete='CASCADE'), nullable=False, index=True
    )
    subject_type: Mapped[str] = mapped_column(String(24), nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    atomic_overrides_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    granted_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id'), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class CollectionGrant(TenantScopedMixin, Base):
    __tablename__ = 'collection_grants'
    __table_args__ = (
        UniqueConstraint(
            'collection_id', 'subject_type', 'subject_id', name='uq_collection_subject'
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    collection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey('collections.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    subject_type: Mapped[str] = mapped_column(String(24), nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    effect: Mapped[str] = mapped_column(String(16), nullable=False, default='allow')
    role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    atomic_overrides_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    granted_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id'), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class AccessRequest(TenantScopedMixin, Base):
    __tablename__ = 'access_requests'
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    drawer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('drawers.id', ondelete='CASCADE'), nullable=False, index=True
    )
    applicant_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True
    )
    requested_role: Mapped[str] = mapped_column(
        String(32), nullable=False, default='viewer_download'
    )
    requested_expires_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default='')
    status: Mapped[str] = mapped_column(String(32), nullable=False, default='pending', index=True)
    stage1_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id'), nullable=True
    )
    decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id'), nullable=True
    )
    decided_via_agent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    decision_note: Mapped[str] = mapped_column(Text, nullable=False, default='')
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
