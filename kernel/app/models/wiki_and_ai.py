import uuid
from datetime import datetime, timezone
from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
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


class AiModelProvider(TenantScopedMixin, Base):
    """Hermes-style multi-slot OpenAI-compatible AI model configuration."""

    __tablename__ = 'ai_model_providers'
    __table_args__ = (UniqueConstraint('tenant_id', 'provider_key', name='uq_model_tenant_key'),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    provider_key: Mapped[str] = mapped_column(String(120), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    api_key_encrypted: Mapped[str] = mapped_column(Text, nullable=False, default='')
    api_protocol: Mapped[str] = mapped_column(String(64), nullable=False, default='openai_chat')
    model_id: Mapped[str] = mapped_column(String(160), nullable=False)
    model_name: Mapped[str] = mapped_column(String(160), nullable=False)
    capability_slot: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    supports_vision: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_local_private: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_test_status: Mapped[str] = mapped_column(String(32), nullable=False, default='untested')
    last_test_message: Mapped[str] = mapped_column(Text, nullable=False, default='')
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    raw_config_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id'), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class UserModelProfile(TenantScopedMixin, Base):
    """Reusable per-user custom OpenAI-compatible model configuration for assistants."""

    __tablename__ = 'user_model_profiles'
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    api_key_encrypted: Mapped[str] = mapped_column(Text, nullable=False, default='')
    api_protocol: Mapped[str] = mapped_column(String(32), nullable=False, default='openai_chat')
    model_id: Mapped[str] = mapped_column(String(160), nullable=False)
    temperature: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class AgentToken(TenantScopedMixin, Base):
    __tablename__ = 'agent_tokens'
    __table_args__ = (
        CheckConstraint(
            "token_kind IN ('user_agent', 'mount_runtime')",
            name='ck_agent_tokens_token_kind',
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    agent_type: Mapped[str] = mapped_column(String(32), nullable=False, default='hermes')
    token_kind: Mapped[str] = mapped_column(
        String(32), nullable=False, default='user_agent', server_default='user_agent'
    )
    token_hash: Mapped[str] = mapped_column(String(128), nullable=False, unique=True, index=True)
    token_secret_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class AgentDelegationGrant(TenantScopedMixin, Base):
    """Web-confirmed capability scope grants exposed to a user's AI Agent token."""

    __tablename__ = 'agent_delegation_grants'
    __table_args__ = (UniqueConstraint('agent_token_id', 'scope_key', name='uq_token_scope'),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    agent_token_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey('agent_tokens.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True
    )
    scope_key: Mapped[str] = mapped_column(String(64), nullable=False)
    constraint_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    require_passphrase: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    confirmed_in_web_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WikiPage(TenantScopedMixin, Base):
    __tablename__ = 'wiki_pages'
    __table_args__ = (UniqueConstraint('drawer_id', 'slug', name='uq_drawer_wiki_slug'),)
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
    slug: Mapped[str] = mapped_column(String(160), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    page_type: Mapped[str] = mapped_column(String(32), nullable=False, default='entity')
    current_revision_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    content_md: Mapped[str] = mapped_column(Text, nullable=False, default='')
    locked_by_human: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class WikiRevision(TenantScopedMixin, Base):
    __tablename__ = 'wiki_revisions'
    __table_args__ = (
        UniqueConstraint('wiki_page_id', 'revision_num', name='uq_wiki_revision_page_num'),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    wiki_page_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey('wiki_pages.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    revision_num: Mapped[int] = mapped_column(Integer, nullable=False)
    base_revision_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    author_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey('users.id'), nullable=True
    )
    via_agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    is_ai_generated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    content_md: Mapped[str] = mapped_column(Text, nullable=False)
    diff_patch: Mapped[str] = mapped_column(Text, nullable=False, default='')
    change_summary: Mapped[str] = mapped_column(Text, nullable=False, default='')
    status: Mapped[str] = mapped_column(String(32), nullable=False, default='committed')
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class WikiCitation(TenantScopedMixin, Base):
    __tablename__ = 'wiki_citations'
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    wiki_page_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey('wiki_pages.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    wiki_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('wiki_revisions.id', ondelete='CASCADE'), nullable=False
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('asset_nodes.id'), nullable=False
    )
    asset_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('asset_versions.id'), nullable=False
    )
    origin_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('origin_records.id'), nullable=False
    )
    excerpt: Mapped[str] = mapped_column(Text, nullable=False, default='')


class DocumentChunk(TenantScopedMixin, Base):
    __tablename__ = 'document_chunks'
    __table_args__ = (
        Index(
            'uq_document_chunk_asset_idx',
            'asset_version_id',
            'chunk_index',
            unique=True,
            postgresql_where=text('asset_version_id IS NOT NULL AND wiki_page_id IS NULL'),
        ),
        Index(
            'uq_document_chunk_wiki_idx',
            'wiki_page_id',
            'chunk_index',
            unique=True,
            postgresql_where=text('wiki_page_id IS NOT NULL'),
        ),
    )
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
    asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey('asset_nodes.id', ondelete='CASCADE'),
        nullable=True,
        index=True,
    )
    asset_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    wiki_page_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey('wiki_pages.id', ondelete='CASCADE'), nullable=True
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    content_text: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(), nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
