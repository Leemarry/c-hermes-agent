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


class Collection(TenantScopedMixin, Base):
    __tablename__ = 'collections'
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    drawer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('drawers.id', ondelete='CASCADE'), nullable=False, index=True
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey('collections.id', ondelete='CASCADE'),
        nullable=True,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    collection_kind: Mapped[str] = mapped_column(String(32), nullable=False, default='general')
    custom_schema_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class OriginRecord(TenantScopedMixin, Base):
    """Immutable provenance root created the very first time an asset enters the hub."""

    __tablename__ = 'origin_records'
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    origin_uploader_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id'), nullable=False
    )
    origin_drawer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('drawers.id'), nullable=False
    )
    origin_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    origin_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    origin_channel: Mapped[str] = mapped_column(String(32), nullable=False, default='web')
    origin_agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class AssetNode(TenantScopedMixin, Base):
    __tablename__ = 'asset_nodes'
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    drawer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('drawers.id', ondelete='CASCADE'), nullable=False, index=True
    )
    collection_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey('collections.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    origin_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('origin_records.id'), nullable=False, index=True
    )
    parent_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey('asset_nodes.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    derivation_type: Mapped[str] = mapped_column(String(32), nullable=False, default='original')
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(
        String(120), nullable=False, default='application/octet-stream'
    )
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    current_version_num: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    tags_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    extracted_metadata_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    publish_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default='published', index=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id'), nullable=False
    )
    is_deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class AssetVersion(TenantScopedMixin, Base):
    __tablename__ = 'asset_versions'
    __table_args__ = (UniqueConstraint('asset_id', 'version_num', name='uq_asset_version_num'),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey('asset_nodes.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    version_num: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey('asset_versions.id', ondelete='SET NULL'), nullable=True
    )
    blob_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    minio_object_key: Mapped[str] = mapped_column(String(512), nullable=False)
    thumbnail_object_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    editor_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id'), nullable=False
    )
    via_agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    commit_message: Mapped[str] = mapped_column(Text, nullable=False, default='Initial upload')
    diff_summary: Mapped[str] = mapped_column(Text, nullable=False, default='')
    diff_patch: Mapped[str] = mapped_column(Text, nullable=False, default='')
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class AssetShare(TenantScopedMixin, Base):
    """Point-to-point temporary share of a single file to another employee."""

    __tablename__ = 'asset_shares'
    __table_args__ = (
        Index(
            'uq_asset_share_user_manual',
            'asset_id',
            'target_user_id',
            unique=True,
            postgresql_where=text('relay_id IS NULL'),
        ),
        Index(
            'uq_asset_share_relay',
            'relay_id',
            unique=True,
            postgresql_where=text('relay_id IS NOT NULL'),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey('asset_nodes.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    relay_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True
    )
    target_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True
    )
    allow_download: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    shared_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id'), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class PromotionRequest(TenantScopedMixin, Base):
    """Git PR-style snapshot push from private/collab drawer to a controlled public drawer."""

    __tablename__ = 'promotion_requests'
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source_asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('asset_nodes.id'), nullable=False
    )
    source_version_num: Mapped[int] = mapped_column(Integer, nullable=False)
    target_drawer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('drawers.id'), nullable=False
    )
    target_collection_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey('collections.id', ondelete='SET NULL'), nullable=True
    )
    target_existing_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey('asset_nodes.id', ondelete='SET NULL'), nullable=True
    )
    submitted_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id'), nullable=False
    )
    via_agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default='pending_stage1')
    review_note: Mapped[str] = mapped_column(Text, nullable=False, default='')
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
