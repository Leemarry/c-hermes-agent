"""HTTP-only delegation bridge from Kernel to the independent Agent Harness service.

Never imports harness code. When KERNEL_DELEGATE_LLM_TO_HARNESS=true and HARNESS_BASE_URL is set,
live LLM and embedding requests are delegated to Harness over HTTP + X-Service-Token.
When disabled (e.g. standalone Kernel tests without Harness running), callers use local fallback.
"""
from __future__ import annotations

import logging
from typing import Any

import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)


def should_delegate_to_harness() -> bool:
    settings = get_settings()
    return bool(
        settings.kernel_delegate_llm_to_harness
        and (settings.harness_base_url or '').strip()
    )


async def delegate_text_completion(
    *,
    base_url: str,
    api_key: str,
    model_id: str,
    messages: list[dict[str, Any]],
    max_tokens: int = 1800,
    temperature: float = 0.2,
    timeout_seconds: float = 60.0,
    http_client: httpx.AsyncClient | None = None,
) -> str | None:
    """Forward a text completion request to Harness /api/harness/internal/llm/complete."""
    settings = get_settings()
    harness_url = (settings.harness_base_url or '').rstrip('/')
    if not harness_url:
        return None
    headers = {
        'Content-Type': 'application/json',
        'X-Service-Token': settings.internal_service_token,
    }
    payload = {
        'base_url': base_url,
        'api_key': api_key,
        'model_id': model_id,
        'messages': messages,
        'max_tokens': max_tokens,
        'temperature': temperature,
        'timeout_seconds': timeout_seconds,
    }
    try:
        if http_client is not None:
            resp = await http_client.post(
                f'{harness_url}/api/harness/internal/llm/complete',
                headers=headers,
                json=payload,
            )
        else:
            async with httpx.AsyncClient(timeout=timeout_seconds + 10.0) as client:
                resp = await client.post(
                    f'{harness_url}/api/harness/internal/llm/complete',
                    headers=headers,
                    json=payload,
                )
        if resp.status_code >= 300:
            logger.warning('Harness LLM delegation returned HTTP %s', resp.status_code)
            return None
        data: dict[str, Any] = resp.json()
        content = data.get('content')
        return str(content) if content is not None else None
    except Exception as exc:  # noqa: BLE001
        logger.warning('Harness LLM delegation failed (%s)', type(exc).__name__)
        return None


async def delegate_embedding(
    *,
    base_url: str,
    api_key: str,
    model_id: str,
    texts: list[str],
    timeout_seconds: float = 30.0,
    http_client: httpx.AsyncClient | None = None,
) -> list[list[float]] | None:
    """Forward an embedding request to Harness /api/harness/internal/llm/embed."""
    if not texts:
        return []
    settings = get_settings()
    harness_url = (settings.harness_base_url or '').rstrip('/')
    if not harness_url:
        return None
    headers = {
        'Content-Type': 'application/json',
        'X-Service-Token': settings.internal_service_token,
    }
    payload = {
        'base_url': base_url,
        'api_key': api_key,
        'model_id': model_id,
        'texts': texts,
        'timeout_seconds': timeout_seconds,
    }
    try:
        if http_client is not None:
            resp = await http_client.post(
                f'{harness_url}/api/harness/internal/llm/embed',
                headers=headers,
                json=payload,
            )
        else:
            async with httpx.AsyncClient(timeout=timeout_seconds + 10.0) as client:
                resp = await client.post(
                    f'{harness_url}/api/harness/internal/llm/embed',
                    headers=headers,
                    json=payload,
                )
        if resp.status_code >= 300:
            logger.warning('Harness embedding delegation returned HTTP %s', resp.status_code)
            return None
        data: dict[str, Any] = resp.json()
        vectors = data.get('embeddings')
        return list(vectors) if isinstance(vectors, list) else None
    except Exception as exc:  # noqa: BLE001
        logger.warning('Harness embedding delegation failed (%s)', type(exc).__name__)
        return None
