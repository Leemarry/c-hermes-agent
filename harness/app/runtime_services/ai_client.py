"""Provider-agnostic OpenAI-compatible LLM & embedding client owned by Harness."""
from __future__ import annotations

from typing import Any

import httpx


def _build_headers(api_key: str | None) -> dict[str, str]:
    headers = {'Content-Type': 'application/json'}
    cleaned = (api_key or '').strip()
    if cleaned:
        headers['Authorization'] = f'Bearer {cleaned}'
    return headers


def extract_text_content(message_obj: dict[str, Any]) -> str:
    content = message_obj.get('content')
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get('type') == 'text' and item.get('text'):
                parts.append(str(item['text']))
        return '\n'.join(parts).strip()
    return ''


async def complete_chat(
    *,
    base_url: str,
    api_key: str,
    model_id: str,
    messages: list[dict[str, Any]],
    max_tokens: int = 1800,
    temperature: float = 0.2,
    timeout_seconds: float = 60.0,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Execute an OpenAI-compatible /chat/completions request."""
    url = f"{base_url.rstrip('/')}/chat/completions"
    payload = {
        'model': model_id,
        'messages': messages,
        'max_tokens': max_tokens,
        'temperature': temperature,
    }
    headers = _build_headers(api_key)
    if http_client is not None:
        resp = await http_client.post(url, headers=headers, json=payload)
    else:
        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            resp = await client.post(url, headers=headers, json=payload)
    resp.raise_for_status()
    data: dict[str, Any] = resp.json()
    choices = data.get('choices') or []
    msg = choices[0].get('message', {}) if choices else {}
    return {
        'content': extract_text_content(msg),
        'usage': data.get('usage') or {},
        'finish_reason': (choices[0].get('finish_reason') if choices else None) or '',
    }


async def create_embeddings(
    *,
    base_url: str,
    api_key: str,
    model_id: str,
    texts: list[str],
    timeout_seconds: float = 30.0,
    http_client: httpx.AsyncClient | None = None,
) -> list[list[float]]:
    """Execute an OpenAI-compatible /embeddings request."""
    if not texts:
        return []
    url = f"{base_url.rstrip('/')}/embeddings"
    payload = {'model': model_id, 'input': texts}
    headers = _build_headers(api_key)
    if http_client is not None:
        resp = await http_client.post(url, headers=headers, json=payload)
    else:
        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            resp = await client.post(url, headers=headers, json=payload)
    resp.raise_for_status()
    data: dict[str, Any] = resp.json()
    rows = sorted(data.get('data') or [], key=lambda r: int(r.get('index', 0)))
    return [list(r.get('embedding') or []) for r in rows]
