"""Pydantic schemas for collaborative goals, task DAG, plan change proposals, and space light chat.

Field names and enums strictly follow contracts/collab-contracts-spec.md.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.platform_limits import default_limit

MAX_CHAT_PAYLOAD_BYTES = 16 * 1024
MAX_TASK_ASSIGNEES = default_limit('max_task_assignees')
KANBAN_ORDER_MIN = -1_000_000
KANBAN_ORDER_MAX = 1_000_000

GoalStatus = Literal['draft', 'active', 'completed', 'archived']
GoalType = Literal['completion', 'milestone', 'ongoing']
CollabTaskStatus = Literal['todo', 'in_progress', 'waiting_approval', 'done', 'blocked']
CollabTaskPriority = Literal['low', 'medium', 'high', 'urgent']
CollabTaskSourceKind = Literal['manual', 'ai_breakdown']
CollabTaskExecutorKind = Literal['cloud_ai', 'ai_assist', 'human']
CollabTaskOutputFormat = Literal['txt', 'md', 'html', 'svg', 'png', 'docx', 'xlsx', 'pdf', 'xmind', 'pptx']
TaskReviewAction = Literal['approve', 'reject']
FlowTemplateOrigin = Literal['builtin', 'saved', 'manual']
ProposalStatus = Literal['pending', 'approved', 'counter_proposed', 'rejected', 'expired']
ProposalOp = Literal['create_task', 'update_task', 'delete_task', 'add_edge', 'remove_edge']
ProposalDecisionAction = Literal['approve', 'counter_propose', 'reject']
SpaceChatSenderType = Literal['user', 'agent', 'system']
SpaceChatMsgType = Literal[
    'text', 'asset_ref', 'ai_command', 'proposal_card', 'report_card', 'system_event', 'action_gate_card'
]


class AcceptanceCriterion(BaseModel):
    id: str = Field(..., min_length=1, max_length=64)
    text: str = Field(..., min_length=1, max_length=400)
    done: bool = False


def _require_non_blank(value: str | None, label: str) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    if not stripped:
        raise ValueError(f'{label}不能为空')
    return stripped


def _dedupe_assignee_ids(ids: list[uuid.UUID] | None) -> list[uuid.UUID] | None:
    if ids is None:
        return None
    deduped = list(dict.fromkeys(ids))
    if len(deduped) > MAX_TASK_ASSIGNEES:
        raise ValueError(f'单个任务最多指派 {MAX_TASK_ASSIGNEES} 位负责人')
    return deduped


class CollabGoalCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    description: str = Field(default='', max_length=10000)
    goal_type: GoalType = 'completion'
    acceptance_criteria: list[AcceptanceCriterion] = Field(default_factory=list, max_length=30)
    auto_relay_enabled: bool = False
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
    goal_type: GoalType | None = None
    acceptance_criteria: list[AcceptanceCriterion] | None = Field(default=None, max_length=30)
    auto_relay_enabled: bool | None = None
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
    goal_type: GoalType = 'completion'
    acceptance_criteria: list[dict[str, Any]] = Field(default_factory=list)
    auto_relay_enabled: bool = False
    owner_user_id: uuid.UUID
    due_at: datetime | None
    status: GoalStatus
    origin_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime

    @field_validator('auto_relay_enabled', mode='before')
    @classmethod
    def _default_auto_relay(cls, v: Any) -> bool:
        return bool(v) if v is not None else False


class CollabMemberOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    username: str
    display_name: str
    department_id: uuid.UUID | None = None


class CollabTaskCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=240)
    description: str = Field(default='', max_length=10000)
    assignee_user_id: uuid.UUID | None = None
    assignee_user_ids: list[uuid.UUID] | None = None
    status: CollabTaskStatus = 'todo'
    priority: CollabTaskPriority = 'medium'
    due_at: datetime | None = None
    kanban_order: int = Field(default=0, ge=KANBAN_ORDER_MIN, le=KANBAN_ORDER_MAX)
    step_code: str | None = Field(default=None, max_length=24)
    skill_package_id: uuid.UUID | None = None
    executor_kind: CollabTaskExecutorKind = 'human'
    output_format: CollabTaskOutputFormat = 'html'
    source_kind: CollabTaskSourceKind = 'manual'
    origin_id: uuid.UUID | None = None
    parent_asset_id: uuid.UUID | None = None

    @field_validator('title')
    @classmethod
    def _clean_title(cls, v: str) -> str:
        return _require_non_blank(v, '任务标题') or ''

    @field_validator('assignee_user_ids')
    @classmethod
    def _clean_assignees(cls, v: list[uuid.UUID] | None) -> list[uuid.UUID] | None:
        return _dedupe_assignee_ids(v)


class CollabTaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=240)
    description: str | None = Field(default=None, max_length=10000)
    assignee_user_id: uuid.UUID | None = None
    assignee_user_ids: list[uuid.UUID] | None = None
    status: CollabTaskStatus | None = None
    priority: CollabTaskPriority | None = None
    due_at: datetime | None = None
    kanban_order: int | None = Field(default=None, ge=KANBAN_ORDER_MIN, le=KANBAN_ORDER_MAX)
    step_code: str | None = Field(default=None, max_length=24)
    skill_package_id: uuid.UUID | None = None
    executor_kind: CollabTaskExecutorKind | None = None
    output_format: CollabTaskOutputFormat | None = None
    deliverable_note: str | None = Field(default=None, max_length=10000)
    deliverable_asset_id: uuid.UUID | None = None
    deliverable_link: str | None = Field(default=None, max_length=500)
    execution_run_id: str | None = Field(default=None, max_length=64)
    progress_note: str | None = Field(default=None, max_length=500)
    canvas_x: float | None = Field(default=None, ge=-100000, le=100000)
    canvas_y: float | None = Field(default=None, ge=-100000, le=100000)
    expected_version: int | None = Field(default=None, ge=1)

    @field_validator('title')
    @classmethod
    def _clean_title(cls, v: str | None) -> str | None:
        return _require_non_blank(v, '任务标题')

    @field_validator('assignee_user_ids')
    @classmethod
    def _clean_assignees(cls, v: list[uuid.UUID] | None) -> list[uuid.UUID] | None:
        return _dedupe_assignee_ids(v)


class CollabTaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    tenant_id: uuid.UUID
    drawer_id: uuid.UUID
    goal_id: uuid.UUID
    title: str
    description: str
    assignee_user_id: uuid.UUID | None
    assignee_user_ids: list[uuid.UUID] = Field(default_factory=list)
    status: CollabTaskStatus
    priority: CollabTaskPriority
    due_at: datetime | None
    kanban_order: int
    step_code: str | None = None
    skill_package_id: uuid.UUID | None = None
    skill_name: str | None = None
    executor_kind: CollabTaskExecutorKind = 'human'
    output_format: CollabTaskOutputFormat = 'html'
    deliverable_note: str = ''
    deliverable_asset_id: uuid.UUID | None = None
    deliverable_asset_title: str | None = None
    deliverable_link: str | None = None
    review_note: str = ''
    execution_run_id: str | None = None
    progress_note: str = ''
    canvas_x: float | None = None
    canvas_y: float | None = None
    source_kind: CollabTaskSourceKind
    origin_id: uuid.UUID | None
    parent_asset_id: uuid.UUID | None
    version: int
    created_by_user_id: uuid.UUID
    created_by_agent_token_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime

    @field_validator('deliverable_note', 'review_note', 'progress_note', mode='before')
    @classmethod
    def _default_empty_note(cls, v: Any) -> str:
        return '' if v is None else str(v)

    @field_validator('executor_kind', mode='before')
    @classmethod
    def _default_executor_kind(cls, v: Any) -> Any:
        return 'human' if v is None else v

    @field_validator('output_format', mode='before')
    @classmethod
    def _default_output_format(cls, v: Any) -> Any:
        return 'html' if v is None else v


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
        if (
            len(json.dumps(self.payload_json, ensure_ascii=False).encode('utf-8'))
            > MAX_CHAT_PAYLOAD_BYTES
        ):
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


class CollabToolItemOut(BaseModel):
    name: str
    label: str
    risk: Literal['read', 'write', 'high_risk']
    allowed: bool
    reason: str = ''


class CollabToolsOut(BaseModel):
    drawer_id: uuid.UUID
    privacy_mode: str
    capabilities: list[str]
    tool_count: int
    tools: list[CollabToolItemOut]


class TeamProgressTaskOut(BaseModel):
    id: uuid.UUID
    goal_id: uuid.UUID
    goal_title: str
    step_code: str | None = None
    title: str
    status: CollabTaskStatus
    priority: CollabTaskPriority
    due_at: datetime | None = None
    overdue: bool = False
    skill_package_id: uuid.UUID | None = None
    skill_name: str | None = None
    executor_kind: CollabTaskExecutorKind = 'human'
    output_format: CollabTaskOutputFormat = 'html'
    execution_run_id: str | None = None
    deliverable_asset_id: uuid.UUID | None = None
    progress_note: str = ''
    blocked_by_titles: list[str] = Field(default_factory=list)


class TeamProgressMemberOut(BaseModel):
    user_id: uuid.UUID
    username: str
    display_name: str
    department_id: uuid.UUID | None = None
    counts: dict[str, int] = Field(default_factory=dict)
    overdue_count: int = 0
    tasks: list[TeamProgressTaskOut] = Field(default_factory=list)


class TeamProgressOut(BaseModel):
    drawer_id: uuid.UUID
    drawer_name: str
    members: list[TeamProgressMemberOut]
    unassigned_tasks: list[TeamProgressTaskOut] = Field(default_factory=list)
    total_tasks: int = 0
    done_tasks: int = 0


class ActionGateExecuteIn(BaseModel):
    gate_id: str = Field(..., min_length=1, max_length=64)
    action_type: Literal['space_chat_broadcast', 'task_batch_notify'] = 'space_chat_broadcast'
    title: str = Field(..., min_length=1, max_length=160)
    summary: str = Field(default='', max_length=1000)
    target_label: str = Field(default='当前协作空间', max_length=160)
    message: str = Field(default='', max_length=2000)
    recipient_user_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    report_asset_id: uuid.UUID | None = None
    run_id: str | None = Field(default=None, max_length=128)


class ActionGateExecuteOut(BaseModel):
    gate_id: str
    action_type: str
    executed: bool
    detail: str
    message_id: uuid.UUID | None = None
    notified_count: int = 0


class TaskDeliverableSubmitIn(BaseModel):
    deliverable_note: str = Field(default='', max_length=10000)
    deliverable_asset_id: uuid.UUID | None = None
    deliverable_link: str | None = Field(default=None, max_length=500)
    keep_status: bool = False


class TaskReviewIn(BaseModel):
    action: TaskReviewAction
    note: str = Field(default='', max_length=4000)


class TaskReviewOut(BaseModel):
    task: CollabTaskOut
    unblocked_task_ids: list[uuid.UUID] = Field(default_factory=list)
    auto_triggered_run_ids: list[str] = Field(default_factory=list)


class TaskAiRunIn(BaseModel):
    prompt: str = Field(default='', max_length=4000)
    output_format: CollabTaskOutputFormat | None = None


class TaskAiRunOut(BaseModel):
    task: CollabTaskOut
    run_id: str
    status: str


class GoalBatchRunOut(BaseModel):
    goal_id: uuid.UUID
    started: list[dict[str, Any]] = Field(default_factory=list)
    skipped: list[dict[str, Any]] = Field(default_factory=list)


class FlowTemplateStepIn(BaseModel):
    step_code: str | None = Field(default=None, max_length=24)
    title: str = Field(..., min_length=1, max_length=240)
    description: str = Field(default='', max_length=4000)
    executor_kind: CollabTaskExecutorKind = 'cloud_ai'
    output_format: CollabTaskOutputFormat = 'html'
    depends_on_steps: list[str] = Field(default_factory=list, max_length=20)


class FlowTemplateCreateIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    note: str = Field(default='', max_length=2000)
    deliverable_shape: str = Field(default='', max_length=160)
    task_steps: list[FlowTemplateStepIn] = Field(default_factory=list, max_length=30)
    kickoff_prompt: str = Field(default='', max_length=4000)
    acceptance_checklist: list[str] = Field(default_factory=list, max_length=30)
    source_goal_id: uuid.UUID | None = None

    @field_validator('name')
    @classmethod
    def _clean_name(cls, v: str) -> str:
        return _require_non_blank(v, '模板名称') or ''


class FlowTemplateUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    note: str | None = Field(default=None, max_length=2000)
    deliverable_shape: str | None = Field(default=None, max_length=160)
    task_steps: list[FlowTemplateStepIn] | None = Field(default=None, max_length=30)
    kickoff_prompt: str | None = Field(default=None, max_length=4000)
    acceptance_checklist: list[str] | None = Field(default=None, max_length=30)

    @field_validator('name')
    @classmethod
    def _clean_name(cls, v: str | None) -> str | None:
        return _require_non_blank(v, '模板名称')


class FlowTemplateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    tenant_id: uuid.UUID
    drawer_id: uuid.UUID
    name: str
    note: str
    deliverable_shape: str
    task_steps: list[dict[str, Any]] = Field(default_factory=list)
    kickoff_prompt: str
    acceptance_checklist: list[str] = Field(default_factory=list)
    origin: FlowTemplateOrigin
    usage_count: int
    created_by_user_id: uuid.UUID
    created_at: datetime
    updated_at: datetime


class FlowTemplateApplyIn(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10000)
    auto_relay_enabled: bool = False
    acceptance_checklist: list[str] | None = Field(default=None, max_length=30)
    task_steps: list[FlowTemplateStepIn] | None = Field(default=None, max_length=30)


class ExternalCallbackIn(BaseModel):
    callback_token: str = Field(..., min_length=16, max_length=2048)
    counter_note: str = Field(default='', max_length=2000)
    channel: str = Field(default='external', max_length=32)


class ExternalCallbackOut(BaseModel):
    kind: str
    target_id: str
    action: str
    applied: bool
    detail: str
