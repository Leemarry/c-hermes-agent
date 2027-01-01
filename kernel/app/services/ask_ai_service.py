"""Read-only retrieval for a single Web question. Never replay prior messages."""
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redaction import redact_text
from app.models.asset import AssetNode
from app.models.org import User
from app.models.wiki_and_ai import WikiPage
from app.services.search_service import collection_acl_clause, compute_user_acl_filters, federated_hybrid_search
from app.services.steward_runtime_service import (
    RuntimeModelConfig, RuntimeModelUnavailable, RuntimeUpstreamError, RuntimeUpstreamTimeout,
    _extract_content, _post_upstream, resolve_runtime_model, resolve_tenant_model,
)


async def visible_history(db, user, drawer_ids, messages):
    try:
        requested = {uuid.UUID(str(value)) for value in drawer_ids}
    except (TypeError, ValueError):
        requested = set()
    acl = await compute_user_acl_filters(db, user, allowed_drawer_ids=requested) if requested else {}
    if len(acl) != len(requested):
        return [message for message in messages if message.role == 'user']
    visible = set()
    for model, field, conditions in (
        (AssetNode, 'asset_id', [AssetNode.is_deleted.is_(False), AssetNode.publish_status == 'published']),
        (WikiPage, 'wiki_page_id', [WikiPage.content_md != '', WikiPage.page_type.notin_(('index', 'log'))]),
    ):
        ids = set()
        for message in messages:
            for ref in message.citations_json or []:
                if isinstance(ref, dict) and ref.get(field):
                    try:
                        ids.add(uuid.UUID(str(ref[field])))
                    except ValueError:
                        continue
        if ids and acl:
            rows = await db.execute(select(model.id, model.drawer_id).where(
                model.tenant_id == user.tenant_id, model.id.in_(ids), collection_acl_clause(model, acl), *conditions))
            visible.update((field, str(key), str(drawer)) for key, drawer in rows)

    def valid(ref):
        return isinstance(ref, dict) and sum(bool(ref.get(f)) for f in ('asset_id', 'wiki_page_id')) == 1 and any(
            (field, ref.get(field), ref.get('drawer_id')) in visible for field in ('asset_id', 'wiki_page_id')
            if isinstance(ref.get(field), str) and isinstance(ref.get('drawer_id'), str))

    return [m for m in messages if m.role == 'user' or not m.citations_json
            or all(valid(ref) for ref in m.citations_json)]


def _dedupe_hits(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for h in hits[:8]:
        key = f"{h.get('hit_type')}:{h.get('wiki_page_id') or h.get('asset_id')}"
        if key in seen:
            continue
        seen.add(key)
        out.append(h)
    return out


def _format_citations(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            'title': redact_text(str(h.get('title') or '未命名资料')[:120]),
            'drawer_id': str(h.get('drawer_id') or ''),
            'drawer_name': str(h.get('drawer_name') or ''),
            'hit_type': str(h.get('hit_type') or 'asset'),
            'asset_id': h.get('asset_id'),
            'wiki_page_id': h.get('wiki_page_id'),
            'excerpt': redact_text(str(h.get('excerpt') or '')[:260]),
        }
        for h in _dedupe_hits(hits)
    ]


def _format_model_excerpts(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            'title': redact_text(str(h.get('title') or '未命名资料')[:120]),
            'excerpt': redact_text(str(h.get('excerpt') or '')[:1000]),
        }
        for h in _dedupe_hits(hits)
    ]


DEFAULT_ASK_SYSTEM_PROMPT = (
    '你是企业知识中枢的快问助手。只能依据给出的权限内资料回答，无法从资料确认时明确说不知道。'
    '回答清晰简洁、直接给结论；如需标注出处，仅在句子末尾用 [1]、[2] 标出对应资料编号，'
    '严禁把 [1] 当作名词写进句子中间（不要写“在 [1] 中”）。'
    '禁止执行任何写操作、定时、技能、记忆、飞书或文件修改。'
)


def _compose_system_prompt(custom_prompt: str | None) -> str:
    extra = (custom_prompt or '').strip()
    if not extra:
        return DEFAULT_ASK_SYSTEM_PROMPT
    return f'{DEFAULT_ASK_SYSTEM_PROMPT}\n\n附加角色说明（不得越过上述只读与权限限制）：\n{extra[:2000]}'


async def _call_summary_model(model: RuntimeModelConfig, *, prompt: str, excerpts: list[dict[str, Any]], system_prompt: str | None = None) -> str:
    source_block = '\n\n'.join(
        f"[{i + 1}] {item.get('title', '未命名资料')}\n{item.get('excerpt', '')}"
        for i, item in enumerate(excerpts[:8])
    )
    messages: list[dict[str, str]] = [
        {'role': 'system', 'content': _compose_system_prompt(system_prompt)},
    ]
    messages.append({'role': 'user', 'content': f'问题：{prompt}\n\n权限内资料：\n{source_block or "（没有命中资料）"}'})
    if model.api_protocol == 'openai_responses':
        data = await _post_upstream(model, {'model': model.model_id, 'instructions': messages[0]['content'], 'input': [{'role': m['role'], 'content': m['content']} for m in messages[1:]], 'max_output_tokens': model.max_tokens or 2048})
        text = data.get('output_text')
        if isinstance(text, str) and text.strip():
            return text.strip()
        output = data.get('output')
        if isinstance(output, list):
            return ''.join(_extract_content(item.get('content')) for item in output if isinstance(item, dict)).strip()
        return ''
    payload: dict[str, Any] = {'model': model.model_id, 'messages': messages, 'max_tokens': model.max_tokens or 2048}
    if model.temperature is not None:
        payload['temperature'] = model.temperature
    if model.top_p is not None:
        payload['top_p'] = model.top_p
    data = await _post_upstream(model, payload)
    choices = data.get('choices')
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        message = choices[0].get('message')
        if isinstance(message, dict):
            return _extract_content(message.get('content')).strip()
    return ''

async def run_ask_turn(db: AsyncSession, *, user: User, drawer_ids: list[str], prompt: str, system_prompt: str | None = None):
    try:
        requested = {uuid.UUID(str(value)) for value in drawer_ids}
    except (TypeError, ValueError):
        requested = set()
    acl = await compute_user_acl_filters(db, user, allowed_drawer_ids=requested) if requested else {}
    if len(acl) != len(requested):
        return await answer_once(db, user=user, acl={}, prompt=prompt, system_prompt=system_prompt)
    return await answer_once(db, user=user, acl=acl, prompt=prompt, system_prompt=system_prompt)


async def answer_once(db, *, user, acl, prompt, mount=None, system_prompt: str | None = None):
    result = dict(citations=[], tool_calls=[], model_label='权限内检索')
    if not acl:
        return dict(result, status='denied_consent', content='请在「我的助手」确认知识库读取权限。')
    hits, _ = await federated_hybrid_search(db, user=user, query=prompt, limit=8,
                                            allowed_drawer_ids=set(acl), published_only=True)
    result['tool_calls'] = [{'tool': 'kb_federated_search', 'hits': len(hits)}]
    if not hits:
        return dict(result, status='no_hits', content='在当前授权的知识库中没有找到相关资料。')
    refs = result['citations'] = _format_citations(hits)
    model_excerpts = _format_model_excerpts(hits)
    modes = {f.drawer.ai_privacy_mode for f in acl.values()}
    try:
        model = None
        if 'disabled' not in modes:
            model = await resolve_runtime_model(db, mount) if mount else await resolve_tenant_model(db, user.tenant_id)
    except RuntimeModelUnavailable:
        model = None
    if not model or ('local_only' in modes and not model.is_local_private):
        lines = [f"• [{c['drawer_name']}] {c['title']}：{c['excerpt']}" for c in refs]
        return dict(result, status='fallback_search', content='仅展示权限内命中结果。\n' + '\n'.join(lines))
    result['model_label'] = model.display_name or model.model_id
    try:
        answer = await _call_summary_model(model, prompt=prompt, excerpts=model_excerpts, system_prompt=system_prompt)
    except RuntimeUpstreamTimeout:
        return dict(result, status='timeout', content='已找到资料，模型响应超时。')
    except RuntimeUpstreamError:
        return dict(result, status='model_error', content='已找到资料，模型暂时不可用。')
    return dict(result, status='ok' if answer else 'empty', content=redact_text(answer or '模型没有生成有效总结。'))
