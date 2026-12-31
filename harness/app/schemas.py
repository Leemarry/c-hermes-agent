from __future__ import annotations

from pydantic import BaseModel, Field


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
