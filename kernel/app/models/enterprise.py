"""Enterprise feature tables: skill library, insight rules/runs, and cross-department relays."""
import uuid
from datetime import datetime, timezone
from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base
from app.models.tenant import TenantScopedMixin


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SkillPackage(TenantScopedMixin, Base):
    __tablename__ = 'skill_packages'
    __table_args__ = (
        UniqueConstraint('tenant_id', 'slug', name='uq_skill_package_tenant_slug'),
        CheckConstraint("status IN ('draft','pending_review','published','rejected','archived')", name='ck_skill_package_status'),
        Index('ix_skill_packages_tenant_status', 'tenant_id', 'status'),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(120), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    category: Mapped[str] = mapped_column(String(40), nullable=False, default='general', server_default='general')
    summary: Mapped[str] = mapped_column(String(400), nullable=False, default='', server_default='')
    source_mount_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey('steward_mounts.id', ondelete='SET NULL'), nullable=True)
    author_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False, index=True)
    role_preset: Mapped[str] = mapped_column(String(32), nullable=False, default='default', server_default='default')
    role_md_template: Mapped[str] = mapped_column(Text, nullable=False, default='', server_default='')
    skills_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default='[]')
    quick_prompts_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default='[]')
    patrol_templates_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default='[]')
    recommended_model_slot: Mapped[str] = mapped_column(String(32), nullable=False, default='text_llm', server_default='text_llm')
    redaction_report_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default='{}')
    engineering_spec_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default='{}')
    status: Mapped[str] = mapped_column(String(24), nullable=False, default='draft', server_default='draft')
    reviewer_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    review_note: Mapped[str] = mapped_column(Text, nullable=False, default='', server_default='')
    version_num: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default='1')
    clone_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    tags_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default='[]')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class InsightRule(TenantScopedMixin, Base):
    __tablename__ = 'insight_rules'
    __table_args__ = (
        CheckConstraint("trigger_type IN ('event','cron')", name='ck_insight_rule_trigger'),
        CheckConstraint("severity_threshold IN ('info','warning','high')", name='ck_insight_rule_severity'),
        CheckConstraint("last_run_status IN ('never','silent','alerted','budget_capped','error')", name='ck_insight_rule_last_status'),
        Index('ix_insight_rules_owner_enabled', 'owner_user_id', 'is_enabled'),
        Index('ix_insight_rules_trigger_enabled', 'trigger_type', 'is_enabled'),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    mount_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('steward_mounts.id', ondelete='CASCADE'), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    trigger_type: Mapped[str] = mapped_column(String(16), nullable=False, default='event', server_default='event')
    event_types_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default='[]')
    cron_expr: Mapped[str | None] = mapped_column(String(64), nullable=True)
    drawer_ids_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default='[]')
    keywords_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default='[]')
    prompt_instruction: Mapped[str] = mapped_column(Text, nullable=False, default='', server_default='')
    skill_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    severity_threshold: Mapped[str] = mapped_column(String(16), nullable=False, default='warning', server_default='warning')
    skip_if_empty: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default='true')
    notify_channels_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=lambda: ['in_app'], server_default='["in_app"]')
    target_group_binding_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey('channel_bindings.id', ondelete='SET NULL'), nullable=True)
    cooldown_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=30, server_default='30')
    daily_max_runs: Mapped[int] = mapped_column(Integer, nullable=False, default=20, server_default='20')
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default='false')
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_finding_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_status: Mapped[str] = mapped_column(String(24), nullable=False, default='never', server_default='never')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class InsightRun(TenantScopedMixin, Base):
    __tablename__ = 'insight_runs'
    __table_args__ = (
        CheckConstraint("trigger_source IN ('event','cron','manual_test')", name='ck_insight_run_source'),
        CheckConstraint("status IN ('silent','alerted','budget_capped','acl_denied','skipped_privacy','error')", name='ck_insight_run_status'),
        CheckConstraint("severity IN ('none','info','warning','high')", name='ck_insight_run_severity'),
        Index('ix_insight_runs_rule_created', 'rule_id', 'created_at'),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    rule_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('insight_rules.id', ondelete='CASCADE'), nullable=False, index=True)
    mount_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('steward_mounts.id', ondelete='CASCADE'), nullable=False, index=True)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    trigger_source: Mapped[str] = mapped_column(String(16), nullable=False, default='event', server_default='event')
    asset_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey('asset_nodes.id', ondelete='SET NULL'), nullable=True)
    drawer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey('drawers.id', ondelete='SET NULL'), nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default='silent', server_default='silent')
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default='none', server_default='none')
    finding_summary: Mapped[str] = mapped_column(Text, nullable=False, default='', server_default='')
    estimated_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class AssetRelay(TenantScopedMixin, Base):
    __tablename__ = 'asset_relays'
    __table_args__ = (
        UniqueConstraint('tenant_id', 'short_code', name='uq_asset_relay_tenant_short_code'),
        CheckConstraint("relay_mode IN ('temp_share','public_promote','dept_handoff')", name='ck_asset_relay_mode'),
        CheckConstraint("risk_level IN ('low','medium','high')", name='ck_asset_relay_risk'),
        CheckConstraint("status IN ('sent','adopted','changes_requested','forwarded','retracted')", name='ck_asset_relay_status'),
        Index('ix_asset_relays_recipient_status', 'recipient_user_id', 'status'),
        Index('ix_asset_relays_sender_status', 'sender_user_id', 'status'),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    short_code: Mapped[str] = mapped_column(String(12), nullable=False)
    source_asset_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('asset_nodes.id', ondelete='CASCADE'), nullable=False, index=True)
    source_version_num: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    origin_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('origin_records.id'), nullable=False, index=True)
    source_drawer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('drawers.id'), nullable=False)
    sender_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False, index=True)
    recipient_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False, index=True)
    target_drawer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey('drawers.id', ondelete='SET NULL'), nullable=True)
    forwarded_asset_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey('asset_nodes.id', ondelete='SET NULL'), nullable=True)
    relay_mode: Mapped[str] = mapped_column(String(24), nullable=False, default='dept_handoff', server_default='dept_handoff')
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False, default='low', server_default='low')
    recommendation_note: Mapped[str] = mapped_column(Text, nullable=False, default='', server_default='')
    status: Mapped[str] = mapped_column(String(24), nullable=False, default='sent', server_default='sent')
    feedback_note: Mapped[str] = mapped_column(Text, nullable=False, default='', server_default='')
    share_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey('asset_shares.id', ondelete='SET NULL'), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retracted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
