"""Collaborative space goals, task DAG, plan change proposals, and space light chat models.

All tables are tenant-scoped (TenantScopedMixin) and bound to a single collab drawer.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, CheckConstraint, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.tenant import TenantScopedMixin


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


GOAL_STATUSES = ('draft', 'active', 'completed', 'archived')
GOAL_TYPES = ('completion', 'milestone', 'ongoing')
TASK_STATUSES = ('todo', 'in_progress', 'waiting_approval', 'done', 'blocked')
TASK_PRIORITIES = ('low', 'medium', 'high', 'urgent')
TASK_SOURCE_KINDS = ('manual', 'ai_breakdown')
TASK_EXECUTOR_KINDS = ('cloud_ai', 'ai_assist', 'human')
TASK_OUTPUT_FORMATS = ('txt', 'md', 'html', 'svg', 'png', 'docx', 'xlsx', 'pdf', 'xmind', 'pptx')
PROPOSAL_STATUSES = ('pending', 'approved', 'counter_proposed', 'rejected', 'expired')
PROPOSAL_OPS = ('create_task', 'update_task', 'delete_task', 'add_edge', 'remove_edge')
SPACE_CHAT_SENDER_TYPES = ('user', 'agent', 'system')
SPACE_CHAT_MSG_TYPES = (
    'text', 'asset_ref', 'ai_command', 'proposal_card', 'report_card', 'system_event', 'action_gate_card'
)
FLOW_TEMPLATE_ORIGINS = ('builtin', 'saved', 'manual')


class CollabGoal(TenantScopedMixin, Base):
    __tablename__ = 'collab_goals'
    __table_args__ = (
        CheckConstraint("status IN ('draft','active','completed','archived')", name='ck_collab_goals_status'),
        CheckConstraint("goal_type IN ('completion','milestone','ongoing')", name='ck_collab_goals_goal_type'),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    drawer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('drawers.id', ondelete='CASCADE'), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default='')
    goal_type: Mapped[str] = mapped_column(String(32), nullable=False, default='completion', server_default='completion')
    acceptance_criteria: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default='[]')
    auto_relay_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default='false')
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False, index=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default='active')
    origin_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class CollabTask(TenantScopedMixin, Base):
    __tablename__ = 'collab_tasks'
    __table_args__ = (
        CheckConstraint("status IN ('todo','in_progress','waiting_approval','done','blocked')", name='ck_collab_tasks_status'),
        CheckConstraint("priority IN ('low','medium','high','urgent')", name='ck_collab_tasks_priority'),
        CheckConstraint("source_kind IN ('manual','ai_breakdown')", name='ck_collab_tasks_source_kind'),
        CheckConstraint("executor_kind IN ('cloud_ai','ai_assist','human')", name='ck_collab_tasks_executor_kind'),
        CheckConstraint(
            "output_format IN ('txt','md','html','svg','png','docx','xlsx','pdf','xmind','pptx')",
            name='ck_collab_tasks_output_format',
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    drawer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('drawers.id', ondelete='CASCADE'), nullable=False, index=True)
    goal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('collab_goals.id', ondelete='CASCADE'), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default='')
    assignee_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default='todo')
    priority: Mapped[str] = mapped_column(String(16), nullable=False, default='medium')
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    kanban_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    step_code: Mapped[str | None] = mapped_column(String(24), nullable=True)
    skill_package_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey('skill_packages.id', ondelete='SET NULL'), nullable=True, index=True
    )
    executor_kind: Mapped[str] = mapped_column(String(24), nullable=False, default='human', server_default='human')
    output_format: Mapped[str] = mapped_column(String(16), nullable=False, default='html', server_default='html')
    deliverable_note: Mapped[str] = mapped_column(Text, nullable=False, default='', server_default='')
    deliverable_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey('asset_nodes.id', ondelete='SET NULL'), nullable=True, index=True
    )
    deliverable_link: Mapped[str | None] = mapped_column(String(500), nullable=True)
    review_note: Mapped[str] = mapped_column(Text, nullable=False, default='', server_default='')
    execution_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    progress_note: Mapped[str] = mapped_column(String(500), nullable=False, default='', server_default='')
    canvas_x: Mapped[float | None] = mapped_column(Float, nullable=True)
    canvas_y: Mapped[float | None] = mapped_column(Float, nullable=True)
    source_kind: Mapped[str] = mapped_column(String(24), nullable=False, default='manual')
    origin_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    parent_asset_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False, index=True)
    created_by_agent_token_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class CollabTaskAssignee(TenantScopedMixin, Base):
    """Multi-assignee join table for collab tasks (one row per task/user pair).

    ``collab_tasks.assignee_user_id`` is kept as the primary (first) assignee for
    backward compatibility; this table is the authoritative full assignee set.
    """
    __tablename__ = 'collab_task_assignees'
    __table_args__ = (
        UniqueConstraint('task_id', 'user_id', name='uq_collab_task_assignees_task_user'),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    drawer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('drawers.id', ondelete='CASCADE'), nullable=False, index=True)
    task_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('collab_tasks.id', ondelete='CASCADE'), nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class CollabTaskEdge(TenantScopedMixin, Base):
    __tablename__ = 'collab_task_edges'
    __table_args__ = (
        UniqueConstraint('from_task_id', 'to_task_id', name='uq_collab_task_edges_from_to'),
        CheckConstraint('from_task_id <> to_task_id', name='ck_collab_task_edges_no_self_loop'),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    drawer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('drawers.id', ondelete='CASCADE'), nullable=False, index=True)
    goal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('collab_goals.id', ondelete='CASCADE'), nullable=False, index=True)
    from_task_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('collab_tasks.id', ondelete='CASCADE'), nullable=False, index=True)
    to_task_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('collab_tasks.id', ondelete='CASCADE'), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class PlanChangeProposal(TenantScopedMixin, Base):
    __tablename__ = 'plan_change_proposals'
    __table_args__ = (
        UniqueConstraint('tenant_id', 'idempotency_key', name='uq_plan_change_proposals_tenant_idempotency_key'),
        CheckConstraint(
            "status IN ('pending','approved','counter_proposed','rejected','expired')",
            name='ck_plan_change_proposals_status',
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    drawer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('drawers.id', ondelete='CASCADE'), nullable=False, index=True)
    goal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('collab_goals.id', ondelete='CASCADE'), nullable=False, index=True)
    run_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    changes_json: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default='pending', index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    counter_note: Mapped[str] = mapped_column(Text, nullable=False, default='')
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False, index=True)
    created_by_agent_token_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    delegation_grant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class SpaceChatRoom(TenantScopedMixin, Base):
    __tablename__ = 'space_chat_rooms'
    __table_args__ = (
        UniqueConstraint('drawer_id', name='uq_space_chat_rooms_drawer_id'),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    drawer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('drawers.id', ondelete='CASCADE'), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class SpaceChatMessage(TenantScopedMixin, Base):
    __tablename__ = 'space_chat_messages'
    __table_args__ = (
        CheckConstraint("sender_type IN ('user','agent','system')", name='ck_space_chat_messages_sender_type'),
        CheckConstraint(
            "msg_type IN ('text','asset_ref','ai_command','proposal_card','report_card','system_event','action_gate_card')",
            name='ck_space_chat_messages_msg_type',
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    room_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('space_chat_rooms.id', ondelete='CASCADE'), nullable=False, index=True)
    drawer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('drawers.id', ondelete='CASCADE'), nullable=False, index=True)
    sender_type: Mapped[str] = mapped_column(String(16), nullable=False)
    sender_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=True)
    sender_agent_token_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    msg_type: Mapped[str] = mapped_column(String(24), nullable=False, default='text')
    content_text: Mapped[str] = mapped_column(Text, nullable=False, default='')
    reply_to_message_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey('space_chat_messages.id', ondelete='SET NULL'), nullable=True)
    payload_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)


class CollabFlowTemplate(TenantScopedMixin, Base):
    __tablename__ = 'collab_flow_templates'
    __table_args__ = (
        CheckConstraint("origin IN ('builtin','saved','manual')", name='ck_collab_flow_templates_origin'),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    drawer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey('drawers.id', ondelete='CASCADE'), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default='', server_default='')
    deliverable_shape: Mapped[str] = mapped_column(String(160), nullable=False, default='', server_default='')
    task_steps: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default='[]')
    kickoff_prompt: Mapped[str] = mapped_column(Text, nullable=False, default='', server_default='')
    acceptance_checklist: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default='[]')
    origin: Mapped[str] = mapped_column(String(24), nullable=False, default='manual', server_default='manual')
    usage_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey('users.id'), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
