"""Steward runtime model execution and message conversion owned by Harness."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

from app.runtime_services.ai_client import complete_chat


@dataclass(frozen=True)
class RuntimeModelConfig:
    base_url: str
    api_key: str
    model_id: str
    api_protocol: str = 'chat_completions'
    max_tokens: int = 2048
    temperature: float = 0.2
    is_local_private: bool = False


@dataclass(frozen=True)
class RuntimeModelReply:
    content: str
    usage: dict[str, Any] = field(default_factory=dict)
    finish_reason: str = ''
    tool_calls: list[dict[str, Any]] = field(default_factory=list)


def normalize_messages(
    messages: list[dict[str, Any]], *, system_prompt: str | None = None
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if system_prompt and system_prompt.strip():
        out.append({'role': 'system', 'content': system_prompt.strip()})
    for item in messages:
        role = str(item.get('role') or 'user').strip()
        if role not in ('system', 'user', 'assistant', 'tool'):
            continue
        out.append({'role': role, 'content': item.get('content', '')})
    return out


async def call_runtime_model(
    config: RuntimeModelConfig,
    *,
    messages: list[dict[str, Any]],
    system_prompt: str | None = None,
    timeout_seconds: float = 90.0,
    http_client: httpx.AsyncClient | None = None,
) -> RuntimeModelReply:
    formatted = normalize_messages(messages, system_prompt=system_prompt)
    result = await complete_chat(
        base_url=config.base_url,
        api_key=config.api_key,
        model_id=config.model_id,
        messages=formatted,
        max_tokens=config.max_tokens,
        temperature=config.temperature,
        timeout_seconds=timeout_seconds,
        http_client=http_client,
    )
    return RuntimeModelReply(
        content=result['content'],
        usage=result.get('usage') or {},
        finish_reason=result.get('finish_reason') or '',
    )
