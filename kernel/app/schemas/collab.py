"""Pydantic schemas for collaborative goals, task DAG, plan change proposals, and space light chat.

Field names and enums strictly follow docs/development/17-collab-tasks-execution/01-contracts-spec.md.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_CHAT_PAYLOAD_BYTES = 16 * 1024
KANBAN_ORDER_MIN = -1_000_000
KANBAN_ORDER_MAX = 1_000_000

GoalStatus = Literal['draft', 'active', 'completed', 'archived']
CollabTaskStatus = Literal['todo', 'in_progress', 'waiting_approval', 'done', 'blocked']
CollabTaskPriority = Literal['low', 'medium', 'high', 'urgent']
CollabTaskSourceKind = Literal['manual', 'ai_breakdown']
ProposalStatus = Literal['pending', 'approved', 'counter_proposed', 'rejected', 'expired']
ProposalOp = Literal['create_task', 'update_task', 'delete_task', 'add_edge', 'remove_edge']
ProposalDecisionAction = Literal['approve', 'counter_propose', 'reject']
SpaceChatSenderType = Literal['user', 'agent', 'system']
SpaceChatMsgType = Literal['text', 'asset_ref', 'ai_command', 'proposal_card', 'report_card', 'system_event']


def _require_non_blank(value: str | None, field_label: str) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    if not stripped:
        raise ValueError(f'{field_label}不能为空')
    return stripped


class CollabGoalCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    description: str = Field(default='', max_length=10000)
    owner_user_id: uuid.UUID | None = None
    due_at: datetime | None = None
    status: GoalStatus = 'active'
    origin_id: uuid.UUID | None = None

    @field_validator('title')
    @classmethod
    def _clean_title(cls, v: str) -> str:
        return _require_non_blank(v, '目标标题') or ''


class CollabGoalUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10000)
    owner_user_id: uuid.UUID | None = None
    due_at: datetime | None = None
    status: GoalStatus | None = None

    @field_validator('title')
    @classmethod
    def _clean_title(cls, v: str | None) -> str | None:
        return _require_non_blank(v, '目标标题')


class CollabGoalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    drawer_id: uuid.UUID
    title: str
    description: str
    owner_user_id: uuid.UUID
    due_at: datetime | None
    status: GoalStatus
    origin_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class CollabTaskCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=240)
    description: str = Field(default='', max_length=10000)
    assignee_user_id: uuid.UUID | None = None
    status: CollabTaskStatus = 'todo'
    priority: CollabTaskPriority = 'medium'
    due_at: datetime | None = None
    kanban_order: int = Field(default=0, ge=KANBAN_ORDER_MIN, le=KANBAN_ORDER_MAX)
    source_kind: CollabTaskSourceKind = 'manual'
    origin_id: uuid.UUID | None = None
    parent_asset_id: uuid.UUID | None = None

    @field_validator('title')
    @classmethod
    def _clean_title(cls, v: str) -> str:
        return _require_non_blank(v, '任务标题') or ''


class CollabTaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=240)
    description: str | None = Field(default=None, max_length=10000)
    assignee_user_id: uuid.UUID | None = None
    status: CollabTaskStatus | None = None
    priority: CollabTaskPriority | None = None
    due_at: datetime | None = None
    kanban_order: int | None = Field(default=None, ge=KANBAN_ORDER_MIN, le=KANBAN_ORDER_MAX)
    expected_version: int | None = Field(default=None, ge=1)

    @field_validator('title')
    @classmethod
    def _clean_title(cls, v: str | None) -> str | None:
        return _require_non_blank(v, '任务标题')


class CollabTaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    drawer_id: uuid.UUID
    goal_id: uuid.UUID
    title: str
    description: str
    assignee_user_id: uuid.UUID | None
    status: CollabTaskStatus
    priority: CollabTaskPriority
    due_at: datetime | None
    kanban_order: int
    source_kind: CollabTaskSourceKind
    origin_id: uuid.UUID | None
    parent_asset_id: uuid.UUID | None
    version: int
    created_by_user_id: uuid.UUID
    created_by_agent_token_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class CollabTaskEdgeCreate(BaseModel):
    from_task_id: uuid.UUID
    to_task_id: uuid.UUID


class CollabTaskEdgeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    drawer_id: uuid.UUID
    goal_id: uuid.UUID
    from_task_id: uuid.UUID
    to_task_id: uuid.UUID
    created_at: datetime | None = None


class PlanChangeItem(BaseModel):
    op: ProposalOp
    task_id: str | None = None
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None


class PlanChangeProposalCreate(BaseModel):
    goal_id: uuid.UUID
    run_id: str | None = Field(default=None, max_length=128)
    idempotency_key: str = Field(..., min_length=1, max_length=160)
    summary: str = Field(..., min_length=1, max_length=4000)
    changes_json: list[PlanChangeItem] = Field(..., min_length=1, max_length=200)
    expires_at: datetime | None = None

    @field_validator('idempotency_key')
    @classmethod
    def _clean_key(cls, v: str) -> str:
        return _require_non_blank(v, 'idempotency_key') or ''

    @field_validator('summary')
    @classmethod
    def _clean_summary(cls, v: str) -> str:
        return _require_non_blank(v, '提案摘要') or ''


class PlanChangeProposalDecide(BaseModel):
    action: ProposalDecisionAction
    counter_note: str = Field(default='', max_length=4000)


class PlanChangeProposalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    drawer_id: uuid.UUID
    goal_id: uuid.UUID
    run_id: str | None
    idempotency_key: str
    summary: str
    changes_json: list[dict[str, Any]]
    status: ProposalStatus
    expires_at: datetime
    counter_note: str
    created_by_user_id: uuid.UUID
    created_by_agent_token_id: uuid.UUID | None
    delegation_grant_id: uuid.UUID | None
    decided_by_user_id: uuid.UUID | None
    decided_at: datetime | None
    created_at: datetime


class CollabGoalGraphOut(BaseModel):
    goal: CollabGoalOut
    tasks: list[CollabTaskOut]
    edges: list[CollabTaskEdgeOut]
    proposals_pending: list[PlanChangeProposalOut]


class SpaceChatMessageCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')

    msg_type: SpaceChatMsgType = 'text'
    content_text: str = Field(default='', max_length=8000)
    reply_to_message_id: uuid.UUID | None = None
    mentions_assistant: bool = False
    payload_json: dict[str, Any] = Field(default_factory=dict)
    sender_type: SpaceChatSenderType | None = None

    @model_validator(mode='after')
    def _validate_content(self) -> 'SpaceChatMessageCreate':
        if self.msg_type in ('text', 'ai_command') and not self.content_text.strip():
            raise ValueError('消息内容不能为空')
        encoded_size = len(json.dumps(self.payload_json, ensure_ascii=False).encode('utf-8'))
        if encoded_size > MAX_CHAT_PAYLOAD_BYTES:
            raise ValueError(f'payload_json 体积超出上限（最大 {MAX_CHAT_PAYLOAD_BYTES} 字节）')
        return self


class SpaceChatMessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    room_id: uuid.UUID
    drawer_id: uuid.UUID
    sender_type: SpaceChatSenderType
    sender_user_id: uuid.UUID | None
    sender_agent_token_id: uuid.UUID | None
    msg_type: SpaceChatMsgType
    content_text: str
    reply_to_message_id: uuid.UUID | None
    payload_json: dict[str, Any]
    created_at: datetime


class SpaceChatMessageListOut(BaseModel):
    room_id: uuid.UUID
    drawer_id: uuid.UUID
    messages: list[SpaceChatMessageOut]
    next_cursor: str | None = None
    has_more: bool = False
