from __future__ import annotations

from typing import Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field


class AskRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=2000)
    session_id: str | None = None
    drawer_id: str | None = None
    mode: Literal['quick', 'assistant'] = 'quick'
    mount_id: str | None = None


class CompactRequest(BaseModel):
    focus: str = Field(default='', max_length=300)


class AskResponse(BaseModel):
    session_id: str
    content: str
    status: str = 'ok'
    citations: list[dict] = Field(default_factory=list)
    expanded_terms: list[str] = Field(default_factory=list)
    model_used: str = 'search-only'
    model_error: str | None = None
    message: dict | None = None
    engine: str = 'fast_lane'
    compacted: bool = False
    context_usage: dict | None = None
    artifacts: list[dict] = Field(default_factory=list)


class ActionGateSpec(BaseModel):
    model_config = ConfigDict(extra='forbid')

    action_type: Literal['space_chat_broadcast', 'task_batch_notify'] = 'space_chat_broadcast'
    title: str = Field(default='高危外部动作确认', min_length=1, max_length=160)
    summary: str = Field(min_length=1, max_length=1000)
    target_label: str = Field(default='当前协作空间', min_length=1, max_length=160)
    message: str = Field(default='', max_length=2000)
    recipient_user_ids: list[str] = Field(default_factory=list, max_length=50)
    report_asset_id: str | None = Field(default=None, max_length=64)


class RunCreateRequest(BaseModel):
    drawer_id: str = Field(min_length=1, max_length=64)
    goal_id: str = Field(min_length=1, max_length=64)
    room_id: str | None = Field(default=None, max_length=64)
    mode: Literal['breakdown', 'progress_report', 'action_gate', 'task_execute'] = 'breakdown'
    task_id: str | None = Field(default=None, max_length=64)
    assignee_user_id: str | None = Field(default=None, max_length=64)
    executor_kind: Literal['cloud_ai', 'ai_assist', 'human'] | None = None
    output_format: Literal['txt', 'md', 'html', 'svg', 'png', 'docx', 'xlsx', 'pdf', 'xmind', 'pptx'] | None = None
    permission_tier: Literal['read_only', 'ask_before_write', 'auto_write'] = 'ask_before_write'
    skill_ids: list[str] = Field(default_factory=list, max_length=20)
    prompt: str = Field(
        default='',
        max_length=4000,
        validation_alias=AliasChoices('prompt', 'instruction'),
    )
    action_request: ActionGateSpec | None = None


class RunResumeRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    proposal_id: str = Field(min_length=1, max_length=64)
    action: Literal['approve', 'counter_propose', 'reject']
    counter_note: str | None = Field(default=None, max_length=2000)


class ActionGateResumeRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    gate_id: str = Field(min_length=1, max_length=64)
    action: Literal['approve', 'reject']
    note: str | None = Field(default=None, max_length=1000)


class InboxCreateRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    content: str = Field(min_length=1, max_length=4000)
    mode: Literal['queue', 'steer'] = 'queue'


class InboxModeUpdateRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    mode: Literal['queue', 'steer']
