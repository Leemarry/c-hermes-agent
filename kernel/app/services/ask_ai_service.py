"""Read-only retrieval & ACL-verified multi-turn Web chat with context compaction."""
from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redaction import redact_text
from app.models.asset import AssetNode
from app.models.org import User
from app.models.steward import WebChatMessage, WebChatSession
from app.models.wiki_and_ai import WikiPage
from app.services.search_service import collection_acl_clause, compute_user_acl_filters, federated_hybrid_search
from app.services.steward_runtime_service import (
    RuntimeModelConfig, RuntimeModelUnavailable, RuntimeUpstreamError, RuntimeUpstreamTimeout,
    _extract_content, _post_upstream, resolve_runtime_model, resolve_tenant_model,
)

from app.core.platform_limits import default_limit

DEFAULT_CONTEXT_WINDOW_TOKENS = default_limit('chat_context_window_tokens')
RECENT_HISTORY_MAX_TURNS = 8
AUTO_COMPACT_RATIO = 0.75
AUTO_COMPACT_UNCOMPACTED_MSGS = 18
COMPACT_KEEP_RECENT_MSGS = 6

_META_FOLLOWUP_RE = re.compile(
    r'(前面问|刚才问|刚刚问|上一句|上一条|上个问题|上轮|我问了什|我刚问|总结一下我们|回顾前面|回顾一下|上面说的|翻译上面|把刚才|把上面)'
)
_PRONOUN_FOLLOWUP_RE = re.compile(
    r'(^|[，,。？！?\s])(它|它们|这个|那个|这些|那些|上面|刚才|刚刚|继续|展开|详细|再说|风险呢|预算呢|原因呢|怎么算|为什么|然后呢)'
)


def estimate_tokens(text: str) -> int:
    """Fast deterministic hybrid CJK/ASCII token estimate without external tokenizer downloads."""
    if not text:
        return 0
    cjk = sum(1 for ch in text if '\u4e00' <= ch <= '\u9fff')
    other = len(text) - cjk
    return max(1, int(cjk * 0.75 + other / 3.8))


def compute_context_usage(
    *,
    context_summary: str,
    recent_messages: list[dict[str, str]],
    compacted_turns: int,
    max_tokens: int = DEFAULT_CONTEXT_WINDOW_TOKENS,
) -> dict[str, Any]:
    total = estimate_tokens(context_summary) if context_summary else 0
    for msg in recent_messages:
        total += estimate_tokens(str(msg.get('content') or '')) + 8
    limit = max(1024, int(max_tokens))
    ratio = round(min(1.0, total / limit), 4)
    percent = min(100, int(round((total * 100) / limit)))
    return {
        'used_tokens': total,
        'max_tokens': limit,
        'ratio': ratio,
        'percent': percent,
        'compacted_turns': int(compacted_turns or 0),
        'uncompacted_messages': len(recent_messages),
        'has_summary': bool((context_summary or '').strip()),
    }


def serialize_session_context_usage(session: WebChatSession, *, max_tokens: int = DEFAULT_CONTEXT_WINDOW_TOKENS) -> dict[str, Any]:
    used = max(0, int(getattr(session, 'context_tokens_estimate', 0) or 0))
    limit = max(1024, int(max_tokens))
    ratio = round(min(1.0, used / limit), 4)
    return {
        'used_tokens': used,
        'max_tokens': limit,
        'ratio': ratio,
        'percent': min(100, int(round((used * 100) / limit))),
        'compacted_turns': int(getattr(session, 'compacted_turns_count', 0) or 0),
        'uncompacted_messages': 0,
        'has_summary': bool((getattr(session, 'context_summary', '') or '').strip()),
    }


def build_followup_search_query(prompt: str, history_messages: list[dict[str, str]]) -> tuple[str, bool]:
    """Detect meta-questions about the current chat and rewrite short/pronoun follow-ups for retrieval."""
    cleaned = (prompt or '').strip()
    if not cleaned or not history_messages:
        return cleaned, False
    is_meta = bool(_META_FOLLOWUP_RE.search(cleaned))
    if is_meta:
        return cleaned, True
    if len(cleaned) <= 14 or _PRONOUN_FOLLOWUP_RE.search(cleaned):
        prior_users = [
            str(m.get('content') or '').strip()
            for m in reversed(history_messages)
            if m.get('role') == 'user' and str(m.get('content') or '').strip()
            and not _META_FOLLOWUP_RE.search(str(m.get('content') or ''))
        ]
        if prior_users:
            combined = f'{prior_users[0][:100]} {cleaned}'[:180]
            return combined, False
    return cleaned, False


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
    '你是企业知识中枢的快问助手。只能依据给出的权限内资料以及本会话已核验的历史对话回答，无法确认时明确说不知道。'
    '回答清晰简洁、直接给结论；如需标注知识库资料出处，仅在句子末尾用 [1]、[2] 标出对应资料编号，'
    '严禁把 [1] 当作名词写进句子中间（不要写“在 [1] 中”）。'
    '若用户追问“前面问了什么”或要求整理/改写刚才的回复，请直接依据本会话历史如实回答，不要编造未出现的内容。'
    '禁止执行任何写操作、定时、技能、跨会话长期记忆写入、飞书或文件修改。'
)


def _compose_system_prompt(custom_prompt: str | None) -> str:
    extra = (custom_prompt or '').strip()
    if not extra:
        return DEFAULT_ASK_SYSTEM_PROMPT
    return f'{DEFAULT_ASK_SYSTEM_PROMPT}\n\n附加角色说明（不得越过上述只读与权限限制）：\n{extra[:2000]}'


async def _post_model_messages(model: RuntimeModelConfig, messages: list[dict[str, str]], *, max_tokens: int | None = None) -> str:
    token_budget = max_tokens or model.max_tokens or 2048
    if model.api_protocol == 'openai_responses':
        data = await _post_upstream(
            model,
            {
                'model': model.model_id,
                'instructions': messages[0]['content'],
                'input': [{'role': m['role'], 'content': m['content']} for m in messages[1:]],
                'max_output_tokens': token_budget,
            },
        )
        text = data.get('output_text')
        if isinstance(text, str) and text.strip():
            return text.strip()
        output = data.get('output')
        if isinstance(output, list):
            return ''.join(_extract_content(item.get('content')) for item in output if isinstance(item, dict)).strip()
        return ''
    payload: dict[str, Any] = {'model': model.model_id, 'messages': messages, 'max_tokens': token_budget}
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


async def _call_summary_model(
    model: RuntimeModelConfig,
    *,
    prompt: str,
    excerpts: list[dict[str, Any]],
    system_prompt: str | None = None,
    history_messages: list[dict[str, str]] | None = None,
    context_summary: str = '',
    allow_history_only: bool = False,
) -> str:
    source_block = '\n\n'.join(
        f"[{i + 1}] {item.get('title', '未命名资料')}\n{item.get('excerpt', '')}"
        for i, item in enumerate(excerpts[:8])
    )
    sys_content = _compose_system_prompt(system_prompt)
    clean_summary = (context_summary or '').strip()
    if clean_summary:
        sys_content = f'{sys_content}\n\n【本会话较早轮次压缩摘要（仅反映此前权限内对话）】\n{clean_summary[:2400]}'
    messages: list[dict[str, str]] = [{'role': 'system', 'content': sys_content}]
    for item in (history_messages or [])[-(RECENT_HISTORY_MAX_TURNS * 2):]:
        role = item.get('role')
        body = redact_text(str(item.get('content') or '').strip())
        if role in ('user', 'assistant') and body:
            messages.append({'role': role, 'content': body[:1200]})
    if source_block:
        user_turn = f'问题：{prompt}\n\n权限内资料：\n{source_block}'
    elif allow_history_only:
        user_turn = (
            f'问题：{prompt}\n\n'
            '（本轮未命中新的知识库文档；若该问题是在回顾或追问本会话上下文，请直接依据上述历史对话准确回答；'
            '若涉及历史与资料中都未出现的新事实，请明确告知不知道。）'
        )
    else:
        user_turn = f'问题：{prompt}\n\n权限内资料：\n（没有命中资料）'
    messages.append({'role': 'user', 'content': user_turn})
    return await _post_model_messages(model, messages)


async def run_ask_turn(
    db: AsyncSession,
    *,
    user: User,
    drawer_ids: list[str],
    prompt: str,
    system_prompt: str | None = None,
    history_messages: list[dict[str, str]] | None = None,
    context_summary: str = '',
):
    try:
        requested = {uuid.UUID(str(value)) for value in drawer_ids}
    except (TypeError, ValueError):
        requested = set()
    acl = await compute_user_acl_filters(db, user, allowed_drawer_ids=requested) if requested else {}
    if len(acl) != len(requested):
        return await answer_once(db, user=user, acl={}, prompt=prompt, system_prompt=system_prompt)
    return await answer_once(
        db,
        user=user,
        acl=acl,
        prompt=prompt,
        system_prompt=system_prompt,
        history_messages=history_messages,
        context_summary=context_summary,
    )


async def answer_once(
    db,
    *,
    user,
    acl,
    prompt,
    mount=None,
    system_prompt: str | None = None,
    history_messages: list[dict[str, str]] | None = None,
    context_summary: str = '',
):
    result = dict(citations=[], tool_calls=[], model_label='权限内检索')
    if not acl:
        return dict(result, status='denied_consent', content='请在「我的助手」确认知识库读取权限。')
    safe_history = list(history_messages or [])
    safe_summary = (context_summary or '').strip()
    has_context = bool(safe_history or safe_summary)
    modes = {f.drawer.ai_privacy_mode for f in acl.values()}
    search_query, is_meta_followup = build_followup_search_query(prompt, safe_history)

    hits: list[dict[str, Any]] = []
    if not (is_meta_followup and has_context):
        hits, _ = await federated_hybrid_search(
            db, user=user, query=search_query, limit=8, allowed_drawer_ids=set(acl), published_only=True
        )
        # Auto-expand adjacent slices on top multi-chunk hits so truncated docs never cause false "不知道".
        if hits:
            from app.services.retrieval_tools_service import tool_read_asset_slice

            expanded_assets: set[str] = set()
            for h in hits[:2]:
                aid = h.get('asset_id')
                if not aid or aid in expanded_assets:
                    continue
                expanded_assets.add(str(aid))
                try:
                    sliced = await tool_read_asset_slice(
                        db,
                        user=user,
                        asset_id=uuid.UUID(str(aid)),
                        chunk_start=0,
                        chunk_end=3,
                        allowed_drawer_ids=set(acl),
                        agent=False,
                    )
                    if sliced.get('slices'):
                        full_excerpt = '\n'.join(s['content'] for s in sliced['slices'])
                        if len(full_excerpt) > len(str(h.get('excerpt') or '')) or str(h.get('excerpt') or '').startswith('文件命中（'):
                            h['excerpt'] = full_excerpt[:2400]
                except Exception:
                    continue
        result['tool_calls'] = [{'tool': 'kb_federated_search', 'hits': len(hits)}]
    else:
        result['tool_calls'] = [{'tool': 'session_context_recall', 'turns': len(safe_history) // 2}]

    if not hits and not has_context:
        return dict(result, status='no_hits', content='在当前授权的知识库中没有找到相关资料。')

    refs = result['citations'] = _format_citations(hits)
    model_excerpts = _format_model_excerpts(hits)
    # Pre-turn ACL & version freshness validation on any asset refs mentioned in session summary/history
    if safe_summary and acl:
        from app.services.retrieval_tools_service import validate_refs_for_user

        stale_notes: list[str] = []
        ref_check_items = [
            {'drawer_id': c['drawer_id'], 'asset_id': c['asset_id'], 'version_num': 1}
            for c in refs
            if c.get('drawer_id') and c.get('asset_id')
        ]
        if ref_check_items:
            checked = await validate_refs_for_user(db, user=user, refs=ref_check_items, agent=False)
            for item in checked:
                if item.get('status') == 'stale' and item.get('reason'):
                    stale_notes.append(str(item['reason']))
        if stale_notes:
            safe_summary = f"{safe_summary}\n[版本提醒] {'；'.join(stale_notes[:3])}"
    try:
        model = None
        if 'disabled' not in modes:
            model = await resolve_runtime_model(db, mount) if mount else await resolve_tenant_model(db, user.tenant_id)
    except RuntimeModelUnavailable:
        model = None
    if not model or ('local_only' in modes and not model.is_local_private):
        if not refs:
            return dict(result, status='no_hits', content='在当前授权的知识库中没有找到相关资料。')
        lines = [f"• [{c['drawer_name']}] {c['title']}：{c['excerpt']}" for c in refs]
        return dict(result, status='fallback_search', content='仅展示权限内命中结果。\n' + '\n'.join(lines))

    result['model_label'] = model.display_name or model.model_id
    try:
        summary_kwargs: dict[str, Any] = {
            'prompt': prompt,
            'excerpts': model_excerpts,
            'system_prompt': system_prompt,
        }
        if safe_history or safe_summary or (not hits and has_context):
            summary_kwargs['history_messages'] = safe_history
            summary_kwargs['context_summary'] = safe_summary
            summary_kwargs['allow_history_only'] = (not hits and has_context)
        answer = await _call_summary_model(model, **summary_kwargs)
    except RuntimeUpstreamTimeout:
        return dict(result, status='timeout', content='已找到资料，模型响应超时。')
    except RuntimeUpstreamError:
        return dict(result, status='model_error', content='已找到资料，模型暂时不可用。')
    return dict(result, status='ok' if answer else 'empty', content=redact_text(answer or '模型没有生成有效总结。'))


def _extractive_compact_fallback(existing_summary: str, rows: list[WebChatMessage], focus: str = '') -> str:
    parts: list[str] = []
    if existing_summary.strip():
        parts.append(existing_summary.strip()[:800])
    if focus.strip():
        parts.append(f'保留重点：{redact_text(focus.strip())[:160]}')
    for msg in rows:
        prefix = '用户' if msg.role == 'user' else '助手'
        snippet = ' '.join(redact_text(msg.content or '').split())[:160]
        if snippet:
            parts.append(f'- {prefix}：{snippet}')
    return '\n'.join(parts)[:2400]


async def load_uncompacted_visible_messages(
    db: AsyncSession,
    *,
    user: User,
    session: WebChatSession,
    drawer_ids: list[str],
    exclude_message_id: uuid.UUID | None = None,
) -> tuple[list[WebChatMessage], bool]:
    """Load session messages after compacted_through_message_id and filter via visible_history."""
    stmt = (
        select(WebChatMessage)
        .where(
            WebChatMessage.tenant_id == user.tenant_id,
            WebChatMessage.session_id == session.id,
        )
        .order_by(
            WebChatMessage.created_at.asc(),
            case((WebChatMessage.role == 'user', 0), else_=1),
            WebChatMessage.id.asc(),
        )
        .limit(400)
    )
    all_rows = list((await db.execute(stmt)).scalars().all())
    if exclude_message_id is not None:
        all_rows = [r for r in all_rows if r.id != exclude_message_id]
    marker = session.compacted_through_message_id
    if marker is not None:
        idx = next((i for i, r in enumerate(all_rows) if r.id == marker), None)
        if idx is not None:
            all_rows = all_rows[idx + 1:]
    try:
        requested = {uuid.UUID(str(v)) for v in drawer_ids}
    except (TypeError, ValueError):
        requested = set()
    acl = await compute_user_acl_filters(db, user, allowed_drawer_ids=requested) if requested else {}
    acl_intact = len(acl) == len(requested)
    visible = await visible_history(db, user, drawer_ids, all_rows)
    return visible, acl_intact


async def compact_session_context(
    db: AsyncSession,
    *,
    user: User,
    session: WebChatSession,
    drawer_ids: list[str],
    mount=None,
    focus: str = '',
    keep_recent: int = COMPACT_KEEP_RECENT_MSGS,
    force: bool = False,
    exclude_message_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Compress older ACL-verified turns into session.context_summary while preserving recent turns."""
    safe_rows, acl_intact = await load_uncompacted_visible_messages(
        db, user=user, session=session, drawer_ids=drawer_ids, exclude_message_id=exclude_message_id
    )
    base_summary = (session.context_summary or '').strip() if acl_intact else ''
    effective_keep = keep_recent
    if force and len(safe_rows) >= 3 and len(safe_rows) <= effective_keep:
        effective_keep = 2
    if len(safe_rows) <= effective_keep:
        recent_dicts = [{'role': m.role, 'content': m.content} for m in safe_rows]
        usage = compute_context_usage(
            context_summary=base_summary,
            recent_messages=recent_dicts,
            compacted_turns=session.compacted_turns_count,
        )
        session.context_tokens_estimate = usage['used_tokens']
        return {
            'compacted': False,
            'compacted_messages': 0,
            'summary_preview': base_summary[:240],
            'context_usage': usage,
        }

    to_compact = safe_rows[:-effective_keep]
    kept_recent = safe_rows[-effective_keep:]

    try:
        requested = {uuid.UUID(str(v)) for v in drawer_ids}
    except (TypeError, ValueError):
        requested = set()
    acl = await compute_user_acl_filters(db, user, allowed_drawer_ids=requested) if requested else {}
    modes = {f.drawer.ai_privacy_mode for f in acl.values()}

    summary_text = ''
    try:
        model = None
        if acl and 'disabled' not in modes:
            model = await resolve_runtime_model(db, mount) if mount else await resolve_tenant_model(db, user.tenant_id)
        if model and not ('local_only' in modes and not model.is_local_private):
            transcript = '\n'.join(
                f"{'用户' if m.role == 'user' else '助手'}：{redact_text(m.content or '')[:600]}"
                for m in to_compact
            )
            focus_line = f'\n用户特别要求保留：{focus.strip()[:200]}' if focus.strip() else ''
            compact_msgs = [
                {
                    'role': 'system',
                    'content': (
                        '你是对话上下文压缩器。请把较早对话浓缩成简洁、结构化的中文工作记忆摘要，'
                        '务必保留：1) 用户核心目标与已确认结论；2) 关键数字、日期、文件名与出处；3) 未决追问。'
                        '严格忠于原文，不得编造，控制在 500 字以内。'
                    ),
                },
                {
                    'role': 'user',
                    'content': (
                        (f'已有早期摘要：\n{base_summary}\n\n' if base_summary else '')
                        + f'待压缩对话：\n{transcript}{focus_line}'
                    ),
                },
            ]
            summary_text = redact_text(await _post_model_messages(model, compact_msgs, max_tokens=900))[:2400]
    except (RuntimeModelUnavailable, RuntimeUpstreamError, RuntimeUpstreamTimeout):
        summary_text = ''

    if not summary_text.strip():
        summary_text = _extractive_compact_fallback(base_summary, to_compact, focus=focus)

    session.context_summary = summary_text
    session.compacted_through_message_id = to_compact[-1].id
    session.compacted_turns_count = int(session.compacted_turns_count or 0) + max(1, len(to_compact) // 2)

    recent_dicts = [{'role': m.role, 'content': m.content} for m in kept_recent]
    usage = compute_context_usage(
        context_summary=session.context_summary,
        recent_messages=recent_dicts,
        compacted_turns=session.compacted_turns_count,
    )
    session.context_tokens_estimate = usage['used_tokens']
    return {
        'compacted': True,
        'compacted_messages': len(to_compact),
        'summary_preview': session.context_summary[:240],
        'context_usage': usage,
    }
