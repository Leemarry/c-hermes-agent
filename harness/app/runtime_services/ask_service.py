"""Read-only knowledge Q&A formatting and summarization service owned by Harness."""
from __future__ import annotations

from typing import Any

import httpx

from app.runtime_services.ai_client import complete_chat
from app.runtime_services.prompt_registry import compose_prompt


def dedupe_hits(hits: list[dict[str, Any]], *, max_items: int = 8) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for h in hits:
        key = str(h.get('asset_id') or h.get('wiki_page_id') or h.get('title') or '')
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(h)
        if len(out) >= max_items:
            break
    return out


def format_citations(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            'index': idx,
            'asset_id': h.get('asset_id'),
            'wiki_page_id': h.get('wiki_page_id'),
            'drawer_id': h.get('drawer_id'),
            'drawer_name': h.get('drawer_name', ''),
            'title': h.get('title', '未命名资料'),
            'excerpt': str(h.get('excerpt') or h.get('snippet') or '')[:300],
        }
        for idx, h in enumerate(hits, start=1)
    ]


def format_model_excerpts(hits: list[dict[str, Any]], *, max_chars: int = 1000) -> str:
    blocks: list[str] = []
    for idx, h in enumerate(hits, start=1):
        title = str(h.get('title') or '未命名资料')
        body = str(h.get('excerpt') or h.get('snippet') or '').strip()[:max_chars]
        blocks.append(f'[{idx}] 《{title}》\n{body}')
    return '\n\n'.join(blocks)


async def summarize_hits(
    *,
    prompt: str,
    hits: list[dict[str, Any]],
    base_url: str,
    api_key: str,
    model_id: str,
    custom_system_prompt: str | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    deduped = dedupe_hits(hits)
    citations = format_citations(deduped)
    if not deduped:
        return {'content': '在当前授权的知识库中没有找到相关资料。', 'citations': [], 'usage': {}}
    system = compose_prompt('quick_ask', drawer_override=custom_system_prompt)
    user_content = f'问题：{prompt}\n\n可核验资料摘录：\n{format_model_excerpts(deduped)}'
    reply = await complete_chat(
        base_url=base_url,
        api_key=api_key,
        model_id=model_id,
        messages=[
            {'role': 'system', 'content': system},
            {'role': 'user', 'content': user_content},
        ],
        max_tokens=2048,
        temperature=0.2,
        http_client=http_client,
    )
    return {
        'content': reply['content'] or '已完成资料检索，请查看下方引用摘录。',
        'citations': citations,
        'usage': reply.get('usage') or {},
    }
