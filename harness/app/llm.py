"""Model loop: Kernel provides privacy-filtered search hits and model provider config."""
from __future__ import annotations

import json
from typing import Any

import httpx

from app.config import get_harness_settings
from app.kernel_client import KernelClient, KernelClientError


def _format_sources(hits: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for idx, hit in enumerate(hits, start=1):
        title = hit.get('title') or hit.get('asset_name') or hit.get('name') or f'来源 {idx}'
        snippet = hit.get('snippet') or hit.get('content') or hit.get('text') or ''
        if len(str(snippet)) > 300:
            snippet = str(snippet)[:300] + '…'
        lines.append(f'[{idx}] {title}: {snippet}')
    return '\n'.join(lines)


def _citations(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for hit in hits:
        results.append({
            'title': hit.get('title') or hit.get('asset_name') or hit.get('name') or '',
            'asset_id': hit.get('asset_id') or hit.get('id'),
            'drawer_id': hit.get('drawer_id'),
            'wiki_page_id': hit.get('wiki_page_id'),
            'snippet': hit.get('snippet') or hit.get('content') or hit.get('text') or '',
        })
    return results


async def _call_model(kernel: KernelClient, token: str, prompt: str, sources: str) -> str | None:
    config = await kernel.model_config(token)
    if not config.get('configured') or not config.get('base_url') or not config.get('model_id'):
        return None
    base = str(config['base_url']).rstrip('/')
    headers = {'Content-Type': 'application/json'}
    if config.get('api_key'):
        headers['Authorization'] = f"Bearer {config['api_key']}"
    body = {
        'model': config['model_id'],
        'messages': [
            {'role': 'system', 'content': '你是企业知识库快问助手。只依据给定来源回答，不确定时明确说明，并在句末用 [编号] 引用来源。'},
            {'role': 'user', 'content': f'问题：{prompt}\n\n来源：\n{sources or "（无命中）"}'},
        ],
        'max_tokens': 800,
    }
    async with httpx.AsyncClient(timeout=get_harness_settings().request_timeout_seconds) as client:
        resp = await client.post(f'{base}/chat/completions', headers=headers, json=body)
    if resp.status_code >= 400:
        return None
    data = resp.json()
    choices = data.get('choices') or []
    if not choices:
        return None
    message = choices[0].get('message') or {}
    content = message.get('content')
    if isinstance(content, list):
        content = ''.join(str(part.get('text') or '') for part in content if isinstance(part, dict))
    return str(content).strip() if content else None


async def answer_question(*, kernel: KernelClient, token: str, prompt: str, drawer_id: str | None = None) -> dict[str, Any]:
    client = kernel
    search_payload = await client.search(token, prompt, limit=get_harness_settings().max_search_hits, drawer_id=drawer_id)
    hits = list(search_payload.get('hits') or [])
    sources = _format_sources(hits)
    citations = _citations(hits)
    try:
        content = await _call_model(kernel, token, prompt, sources)
    except KernelClientError:
        content = None
    if content is None:
        if hits:
            content = '（未配置可用语言模型，以下为权限内检索结果摘要）\n' + sources
        else:
            content = '当前权限范围内没有检索到可用资料，且未配置语言模型。'
    return {
        'content': content,
        'status': 'ok',
        'citations': citations,
        'expanded_terms': search_payload.get('expanded_terms') or [],
        'model_used': 'kernel-provider' if content and not content.startswith('（未配置') else 'search-only',
    }
