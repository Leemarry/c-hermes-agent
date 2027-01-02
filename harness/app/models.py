from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class HarnessChatSession(Base):
    __tablename__ = 'harness_chat_sessions'

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False, default='新对话')
    mode: Mapped[str] = mapped_column(String(24), nullable=False, default='quick', server_default='quick')
    mount_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    drawer_ids_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    state_card_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    compacted_through_message_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    compacted_turns_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    context_tokens_estimate: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=text('now()'))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=text('now()'))


class HarnessToolPayload(Base):
    """Offloaded tool outputs older than 2 turns so 200-turn sessions stay compact."""

    __tablename__ = 'harness_tool_payloads'

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(64), ForeignKey('harness_chat_sessions.id', ondelete='CASCADE'), nullable=False, index=True)
    turn_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    ref_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False, default='read_asset_slice')
    asset_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    version_num: Mapped[int | None] = mapped_column(Integer, nullable=True)
    summary_line: Mapped[str] = mapped_column(Text, nullable=False, default='')
    payload_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=text('now()'))


class HarnessChatMessage(Base):
    __tablename__ = 'harness_chat_messages'

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(64), ForeignKey('harness_chat_sessions.id', ondelete='CASCADE'), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    citations_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=text('now()'))


class HarnessRun(Base):
    """A single AI collaboration run (LangGraph thread) owned by the Harness service."""

    __tablename__ = 'harness_runs'
    __table_args__ = (
        # At most one active run per thread (drawer:goal:room); finished runs never block a new one.
        Index(
            'uq_harness_runs_active_thread', 'thread_id', unique=True,
            postgresql_where=text("status IN ('queued', 'running', 'awaiting_approval')"),
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    thread_id: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    drawer_id: Mapped[str] = mapped_column(String(64), nullable=False)
    goal_id: Mapped[str] = mapped_column(String(64), nullable=False)
    room_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    prompt: Mapped[str] = mapped_column(Text, nullable=False, default='')
    mode: Mapped[str] = mapped_column(String(24), nullable=False, default='breakdown', server_default='breakdown')
    task_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    executor_kind: Mapped[str | None] = mapped_column(String(24), nullable=True)
    output_format: Mapped[str | None] = mapped_column(String(16), nullable=True)
    deliverable_asset_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default='1')
    hosting_tier: Mapped[str] = mapped_column(String(24), nullable=False, default='cloud_confirm', server_default='cloud_confirm')
    tokens_in: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    tokens_out: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    cost_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tool_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    pending_action_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    parent_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default='running', index=True)
    proposal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decision: Mapped[str | None] = mapped_column(String(24), nullable=True)
    report_asset_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=text('now()'))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=text('now()'))


class HarnessRunEvent(Base):
    """Append-only SSE event log for a run (replay + live waterfall)."""

    __tablename__ = 'harness_run_events'
    __table_args__ = (UniqueConstraint('run_id', 'seq', name='uq_harness_run_events_run_seq'),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), ForeignKey('harness_runs.id', ondelete='CASCADE'), nullable=False, index=True)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=text('now()'))


class RunInboxItem(Base):
    """Queued follow-up message for a run (contract table name: ``run_inbox``)."""

    __tablename__ = 'run_inbox'

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), ForeignKey('harness_runs.id', ondelete='CASCADE'), nullable=False, index=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(String(16), nullable=False, default='queue')
    status: Mapped[str] = mapped_column(String(16), nullable=False, default='queued', index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=text('now()'))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=text('now()'))
