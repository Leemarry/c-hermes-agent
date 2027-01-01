from __future__ import annotations

from typing import Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field


class AskRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=2000)
    session_id: str | None = None
    drawer_id: str | None = None


class AskResponse(BaseModel):
    session_id: str
    content: str
    status: str = 'ok'
    citations: list[dict] = Field(default_factory=list)
    expanded_terms: list[str] = Field(default_factory=list)
    model_used: str = 'search-only'
    model_error: str | None = None
    message: dict | None = None


class RunCreateRequest(BaseModel):
    drawer_id: str = Field(min_length=1, max_length=64)
    goal_id: str = Field(min_length=1, max_length=64)
    room_id: str | None = Field(default=None, max_length=64)
    mode: Literal['breakdown', 'progress_report'] = 'breakdown'
    prompt: str = Field(
        default='',
        max_length=4000,
        validation_alias=AliasChoices('prompt', 'instruction'),
    )


class RunResumeRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    proposal_id: str = Field(min_length=1, max_length=64)
    action: Literal['approve', 'counter_propose', 'reject']
    counter_note: str | None = Field(default=None, max_length=2000)


class InboxCreateRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    content: str = Field(min_length=1, max_length=4000)
    mode: Literal['queue'] = 'queue'
