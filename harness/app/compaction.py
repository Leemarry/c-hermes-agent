"""Enterprise 200-turn structured compaction shell, tool payload offloading & ACL/version gate.

Owned by thin ``harness/``:
- Adaptive window budget (10% system / 5% memory / 15% state card / 45% hot window / 25% reserve).
- 5-slot structured JSON State Card (goals_and_redlines, verified_decisions, active_doc_ledger,
  open_threads, stage_timeline) with incremental merge and ``/compact <focus>`` pinning.
- Automatic offloading of tool payloads older than 2 turns into ``harness_tool_payloads``.
- Mandatory pre-turn Kernel ``POST /api/v1/internal/harness/validate-refs`` check:
  revoked refs are immediately stripped (Fail-Closed); upgraded docs are flagged ``stale``.
- Cold archival recall across all 200+ persisted turns (``search_session_history``).
"""
from __future__ import annotations

import copy
import json
import uuid
from typing import Any

from app.platform_limits import default_limit

DEFAULT_MAX_CONTEXT_TOKENS = default_limit('chat_context_window_tokens', 64000)
BUDGET_RATIOS = {
    'system': 0.10,
    'memory': 0.05,
    'state_card': 0.15,
    'hot_window': 0.45,
    'output_reserve': 0.25,
}
AUTO_COMPACT_RATIO = 0.75
HOT_WINDOW_KEEP_MESSAGES = default_limit('chat_hot_window_messages', 12)


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    cjk = sum(1 for ch in text if '\u4e00' <= ch <= '\u9fff')
    other = len(text) - cjk
    return max(1, int(cjk * 0.75 + other / 3.8))


def empty_state_card() -> dict[str, Any]:
    return {
        'schema_version': 1,
        'compacted_through_message_id': None,
        'compacted_turns_count': 0,
        'goals_and_redlines': [],
        'verified_decisions': [],
        'active_doc_ledger': [],
        'open_threads': [],
        'stage_timeline': [],
    }


def compute_window_budget(max_tokens: int = DEFAULT_MAX_CONTEXT_TOKENS) -> dict[str, int]:
    total = max(4096, int(max_tokens))
    return {k: int(total * ratio) for k, ratio in BUDGET_RATIOS.items()}


def compute_context_usage(
    *,
    state_card: dict[str, Any] | None,
    recent_messages: list[dict[str, Any]],
    max_tokens: int = DEFAULT_MAX_CONTEXT_TOKENS,
) -> dict[str, Any]:
    card_tokens = estimate_tokens(json.dumps(state_card, ensure_ascii=False)) if state_card else 0
    msg_tokens = sum(estimate_tokens(str(m.get('content') or '')) + 8 for m in recent_messages)
    used = card_tokens + msg_tokens
    limit = max(4096, int(max_tokens))
    ratio = round(min(1.0, used / limit), 4)
    return {
        'used_tokens': used,
        'max_tokens': limit,
        'ratio': ratio,
        'percent': min(100, int(round((used * 100) / limit))),
        'compacted_turns': int((state_card or {}).get('compacted_turns_count') or 0),
        'uncompacted_messages': len(recent_messages),
        'has_summary': bool(state_card and (
            state_card.get('goals_and_redlines')
            or state_card.get('verified_decisions')
            or state_card.get('stage_timeline')
        )),
        'budget': compute_window_budget(limit),
    }


def extract_refs_from_state_card(state_card: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(state_card, dict):
        return []
    seen: set[tuple[str, str | None, str | None]] = set()
    refs: list[dict[str, Any]] = []

    def _add(item: dict[str, Any]) -> None:
        d_id = str(item.get('drawer_id') or '').strip()
        if not d_id:
            return
        a_id = str(item.get('asset_id') or '').strip() or None
        w_id = str(item.get('wiki_page_id') or '').strip() or None
        key = (d_id, a_id, w_id)
        if key in seen:
            return
        seen.add(key)
        refs.append({
            'drawer_id': d_id,
            'asset_id': a_id,
            'wiki_page_id': w_id,
            'version_num': item.get('version_num'),
        })

    for entry in state_card.get('active_doc_ledger') or []:
        if isinstance(entry, dict):
            _add(entry)
    for dec in state_card.get('verified_decisions') or []:
        if isinstance(dec, dict):
            for ref in dec.get('source_refs') or []:
                if isinstance(ref, dict):
                    _add(ref)
    return refs


async def validate_and_prune_state_card(
    kernel: Any,
    *,
    token: str,
    state_card: dict[str, Any] | None,
    model_source: str = 'kernel_default',
    harness_key: str | None = None,
) -> tuple[dict[str, Any], dict[str, int]]:
    """Pre-turn authoritative Kernel ACL/privacy/version validation on a compacted state card.

    - Revoked refs are immediately stripped from ``verified_decisions`` & ``active_doc_ledger``.
    - Upgraded docs (``status == 'stale'``) are flagged ``freshness='stale'`` with upgrade notice.
    """
    card = copy.deepcopy(state_card) if isinstance(state_card, dict) else empty_state_card()
    refs = extract_refs_from_state_card(card)
    if not refs:
        return card, {'checked': 0, 'revoked': 0, 'stale': 0}

    validator = getattr(kernel, 'validate_refs', None)
    if validator is None:
        return card, {'checked': 0, 'revoked': 0, 'stale': 0}

    resp = await validator(token, refs, model_source=model_source, harness_key=harness_key)
    status_by_key: dict[tuple[str, str | None, str | None], dict[str, Any]] = {}
    for row in resp.get('results') or []:
        if not isinstance(row, dict):
            continue
        key = (
            str(row.get('drawer_id') or '').strip(),
            str(row.get('asset_id') or '').strip() or None,
            str(row.get('wiki_page_id') or '').strip() or None,
        )
        status_by_key[key] = row

    revoked_count = 0
    stale_count = 0

    new_ledger: list[dict[str, Any]] = []
    for entry in card.get('active_doc_ledger') or []:
        if not isinstance(entry, dict):
            continue
        key = (
            str(entry.get('drawer_id') or '').strip(),
            str(entry.get('asset_id') or '').strip() or None,
            str(entry.get('wiki_page_id') or '').strip() or None,
        )
        verdict = status_by_key.get(key)
        if verdict is None or verdict.get('status') == 'revoked':
            revoked_count += 1
            continue
        updated = dict(entry)
        if verdict.get('status') == 'stale':
            stale_count += 1
            cur_v = verdict.get('current_version_num')
            updated['freshness'] = 'stale'
            updated['current_version_num'] = cur_v
            updated['stale_notice'] = f'[文档已升级至 v{cur_v}，旧摘录已过期]'
        else:
            updated['freshness'] = 'valid'
            updated.pop('stale_notice', None)
        new_ledger.append(updated)
    card['active_doc_ledger'] = new_ledger

    new_decisions: list[dict[str, Any]] = []
    for dec in card.get('verified_decisions') or []:
        if not isinstance(dec, dict):
            continue
        src_refs = [r for r in (dec.get('source_refs') or []) if isinstance(r, dict)]
        if not src_refs:
            new_decisions.append(dec)
            continue
        kept_refs: list[dict[str, Any]] = []
        any_revoked = False
        stale_versions: list[int] = []
        for ref in src_refs:
            key = (
                str(ref.get('drawer_id') or '').strip(),
                str(ref.get('asset_id') or '').strip() or None,
                str(ref.get('wiki_page_id') or '').strip() or None,
            )
            verdict = status_by_key.get(key)
            if verdict is None or verdict.get('status') == 'revoked':
                any_revoked = True
                continue
            ref_copy = dict(ref)
            if verdict.get('status') == 'stale':
                ref_copy['freshness'] = 'stale'
                if verdict.get('current_version_num'):
                    stale_versions.append(int(verdict['current_version_num']))
            else:
                ref_copy['freshness'] = 'valid'
            kept_refs.append(ref_copy)
        # Fail-Closed: if any cited source of a decision was revoked, strip the decision.
        if any_revoked or not kept_refs:
            revoked_count += 1
            continue
        dec_copy = dict(dec)
        dec_copy['source_refs'] = kept_refs
        if stale_versions:
            dec_copy['freshness'] = 'stale'
            dec_copy['stale_notice'] = f'[关联文档已升级至 v{max(stale_versions)}，请用 read_asset_slice 重读新版]'
        else:
            dec_copy['freshness'] = 'valid'
            dec_copy.pop('stale_notice', None)
        new_decisions.append(dec_copy)
    card['verified_decisions'] = new_decisions
    return card, {'checked': len(refs), 'revoked': revoked_count, 'stale': stale_count}


async def offload_old_tool_payloads(
    store: Any,
    *,
    session_id: str,
    tool_events: list[dict[str, Any]],
    current_turn_no: int,
    keep_recent_turns: int = 2,
) -> list[dict[str, Any]]:
    """Persist large tool outputs older than ``keep_recent_turns`` and replace with compact 1-line refs."""
    out: list[dict[str, Any]] = []
    saver = getattr(store, 'save_tool_payload', None)
    for ev in tool_events:
        if not isinstance(ev, dict):
            continue
        ev_turn = int(ev.get('turn_no') or current_turn_no)
        raw_content = str(ev.get('content') or '')
        if current_turn_no - ev_turn <= keep_recent_turns or len(raw_content) <= 220:
            out.append(ev)
            continue
        ref_id = str(ev.get('ref_id') or f'tp_{uuid.uuid4().hex[:8]}')
        title = str(ev.get('title') or ev.get('tool_name') or '工具输出')[:80]
        ver = ev.get('version_num')
        chunk_range = ev.get('chunk_range') or ''
        ver_str = f' (v{ver})' if ver else ''
        range_str = f' 块#{chunk_range}' if chunk_range else ''
        summary_line = f'[外置载荷 ref={ref_id} | 文档: {title}{ver_str}{range_str} | 需原文可调 read_asset_slice]'
        if saver is not None:
            await saver(
                session_id=session_id,
                turn_no=ev_turn,
                ref_id=ref_id,
                tool_name=str(ev.get('tool_name') or 'read_asset_slice'),
                asset_id=ev.get('asset_id'),
                version_num=ver,
                summary_line=summary_line,
                payload_json={'content': raw_content, 'meta': ev.get('meta') or {}},
            )
        out.append({
            **{k: v for k, v in ev.items() if k != 'content'},
            'ref_id': ref_id,
            'offloaded': True,
            'content': summary_line,
        })
    return out


def merge_into_state_card(
    existing_card: dict[str, Any] | None,
    *,
    messages_to_compact: list[dict[str, Any]],
    focus: str = '',
    max_card_tokens: int = 9600,
) -> dict[str, Any]:
    """Incrementally fold compacted turns into the 5-slot JSON State Card while protecting goals_and_redlines."""
    card = copy.deepcopy(existing_card) if isinstance(existing_card, dict) else empty_state_card()
    for slot in ('goals_and_redlines', 'verified_decisions', 'active_doc_ledger', 'open_threads', 'stage_timeline'):
        if not isinstance(card.get(slot), list):
            card[slot] = []

    prior_turns = int(card.get('compacted_turns_count') or 0)
    added_turns = max(1, len(messages_to_compact) // 2)
    start_turn = prior_turns + 1
    end_turn = prior_turns + added_turns

    if focus.strip():
        clean_focus = focus.strip()[:240]
        if not any(isinstance(g, dict) and g.get('text') == clean_focus for g in card['goals_and_redlines']):
            card['goals_and_redlines'].append({
                'id': f'g_{len(card["goals_and_redlines"]) + 1}',
                'text': clean_focus,
                'pinned': True,
                'turn_no': end_turn,
            })

    if not card['goals_and_redlines']:
        first_user = next((m for m in messages_to_compact if m.get('role') == 'user' and str(m.get('content') or '').strip()), None)
        if first_user is not None:
            card['goals_and_redlines'].append({
                'id': 'g1',
                'text': ' '.join(str(first_user['content']).split())[:220],
                'pinned': True,
                'turn_no': start_turn,
            })

    ledger_by_key: dict[tuple[str, str | None], dict[str, Any]] = {}
    for item in card['active_doc_ledger']:
        if isinstance(item, dict) and item.get('drawer_id'):
            ledger_by_key[(str(item['drawer_id']), str(item.get('asset_id') or '') or None)] = item

    stage_snippets: list[str] = []
    for idx, msg in enumerate(messages_to_compact):
        role = str(msg.get('role') or 'user')
        text = ' '.join(str(msg.get('content') or '').split())
        turn_no = start_turn + (idx // 2)
        if role == 'user' and ('?' in text or '？' in text or '待' in text):
            if len(card['open_threads']) < 12:
                topic = text[:120]
                if not any(isinstance(o, dict) and o.get('topic') == topic for o in card['open_threads']):
                    card['open_threads'].append({'id': f'o_{len(card["open_threads"]) + 1}', 'topic': topic, 'owner_hint': '待确认'})
        citations = msg.get('citations') if isinstance(msg.get('citations'), list) else []
        source_refs: list[dict[str, Any]] = []
        for cit in citations:
            if not isinstance(cit, dict) or not cit.get('drawer_id'):
                continue
            d_id = str(cit['drawer_id'])
            a_id = str(cit.get('asset_id') or '') or None
            w_id = str(cit.get('wiki_page_id') or '') or None
            ver = int(cit.get('version_num') or 1)
            source_refs.append({
                'drawer_id': d_id,
                'asset_id': a_id,
                'wiki_page_id': w_id,
                'version_num': ver,
            })
            lkey = (d_id, a_id)
            if lkey not in ledger_by_key:
                entry = {
                    'drawer_id': d_id,
                    'asset_id': a_id,
                    'wiki_page_id': w_id,
                    'title': str(cit.get('title') or '未命名资料')[:120],
                    'version_num': ver,
                    'purpose': str(cit.get('snippet') or cit.get('excerpt') or '')[:140],
                    'last_used_turn': turn_no,
                    'freshness': 'valid',
                }
                ledger_by_key[lkey] = entry
                card['active_doc_ledger'].append(entry)
            else:
                ledger_by_key[lkey]['last_used_turn'] = turn_no

        if role == 'assistant' and text:
            fact = text[:200]
            if source_refs or len(card['verified_decisions']) < 20:
                card['verified_decisions'].append({
                    'id': f'd_{len(card["verified_decisions"]) + 1}',
                    'fact': fact,
                    'source_refs': source_refs,
                    'turn_no': turn_no,
                    'freshness': 'valid',
                })
            stage_snippets.append(fact[:100])
        elif role == 'user' and text:
            stage_snippets.append(f'问：{text[:80]}')

    if stage_snippets:
        card['stage_timeline'].append({
            'turn_range': [start_turn, end_turn],
            'summary': '；'.join(stage_snippets[:6])[:320],
        })

    if messages_to_compact:
        last_id = messages_to_compact[-1].get('id')
        if last_id:
            card['compacted_through_message_id'] = str(last_id)
    card['compacted_turns_count'] = end_turn
    card['open_threads'] = card['open_threads'][-10:]
    card['verified_decisions'] = card['verified_decisions'][-30:]
    card['active_doc_ledger'] = card['active_doc_ledger'][-40:]

    # Enforce budget ceiling: trim oldest stage_timeline first, NEVER trim goals_and_redlines.
    while len(card['stage_timeline']) > 1 and estimate_tokens(json.dumps(card, ensure_ascii=False)) > max_card_tokens:
        card['stage_timeline'].pop(0)

    return card


def render_state_card_prompt(state_card: dict[str, Any] | None) -> str:
    if not isinstance(state_card, dict):
        return ''
    lines: list[str] = []
    goals = state_card.get('goals_and_redlines') or []
    if goals:
        lines.append('【核心目标与红线】')
        for g in goals[:8]:
            if isinstance(g, dict) and g.get('text'):
                lines.append(f"- {g['text']}")
    decisions = state_card.get('verified_decisions') or []
    if decisions:
        lines.append('【已验证结论】')
        for d in decisions[-12:]:
            if isinstance(d, dict) and d.get('fact'):
                notice = f" {d['stale_notice']}" if d.get('stale_notice') else ''
                lines.append(f"- {d['fact']}{notice}")
    ledger = state_card.get('active_doc_ledger') or []
    if ledger:
        lines.append('【跨文档台账】')
        for doc in ledger[-12:]:
            if isinstance(doc, dict) and doc.get('title'):
                notice = f" {doc['stale_notice']}" if doc.get('stale_notice') else ''
                lines.append(f"- 《{doc['title']}》(v{doc.get('version_num', 1)}){notice}")
    timeline = state_card.get('stage_timeline') or []
    if timeline:
        lines.append('【阶段脉络】')
        for st in timeline[-6:]:
            if isinstance(st, dict) and st.get('summary'):
                tr = st.get('turn_range') or []
                span = f'第 {tr[0]}–{tr[1]} 轮' if len(tr) == 2 else '阶段'
                lines.append(f"- {span}：{st['summary']}")
    return '\n'.join(lines)


async def search_session_history(
    store: Any,
    *,
    session_id: str,
    user_id: str,
    query: str,
    turn_range: tuple[int, int] | None = None,
    limit: int = 6,
) -> list[dict[str, Any]]:
    """Cold archival recall across all 200+ persisted turns in a session."""
    all_msgs = await store.list_messages(session_id=session_id, user_id=user_id)
    if not all_msgs:
        return []
    q_terms = [t.strip().lower() for t in query.replace('，', ' ').replace(',', ' ').split() if t.strip()]
    if not q_terms:
        return []
    scored: list[tuple[int, int, dict[str, Any]]] = []
    for idx, msg in enumerate(all_msgs):
        turn_no = (idx // 2) + 1
        if turn_range is not None and not (turn_range[0] <= turn_no <= turn_range[1]):
            continue
        content = str(msg.get('content') or '')
        low = content.lower()
        hits = sum(2 if len(t) >= 3 else 1 for t in q_terms if t in low)
        if hits > 0:
            scored.append((hits, idx, {
                'turn_no': turn_no,
                'message_id': msg.get('id'),
                'role': msg.get('role'),
                'content': content[:500],
                'created_at': msg.get('created_at'),
            }))
    scored.sort(key=lambda item: (-item[0], -item[1]))
    return [row for _, _, row in scored[: max(1, min(20, int(limit or 6)))]]
