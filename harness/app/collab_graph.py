"""LangGraph collaboration run flow (Harness-only).

Graph (AI work plan):
    research -> breakdown -> draft proposal -> [PURE interrupt() wait] -> apply decision
             -> delivery_check -> (approve only) report -> END

Hard rule: the node containing ``interrupt()`` has ZERO side effects (no DB, no kernel
HTTP, no SSE event persistence). LangGraph re-executes that node from the top on resume,
so every write happens in upstream nodes (idempotent via ``idempotency_key``) or in the
downstream node after the interrupt (also carrying ``idempotency_key``).
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, TypedDict

from app.collab_report import build_report_html, summarize_evidence_tiers
from app.config import HarnessSettings, get_harness_settings
from app.kernel_client import KernelClientError
from app.llm import complete_text, resolve_model_config
from app.run_events import RunEmitter

STEP_RESEARCH = 'step_research'
STEP_BREAKDOWN = 'step_breakdown'
STEP_DRAFT_PROPOSAL = 'step_draft_proposal'
STEP_AWAIT_APPROVAL = 'step_await_approval'
STEP_APPLY_DECISION = 'step_apply_decision'
STEP_DELIVERY_CHECK = 'step_delivery_check'
STEP_REPORT = 'step_report'

PRIORITIES = ('low', 'medium', 'high', 'urgent')
DECISION_ACTIONS = ('approve', 'counter_propose', 'reject')
EXPECTED_PROPOSAL_STATUS = {
    'approve': 'approved',
    'counter_propose': 'counter_proposed',
    'reject': 'rejected',
}


class CollabRunError(RuntimeError):
    """Expected business failure surfaced in run_failed SSE payload."""


class PrivacyGateError(CollabRunError):
    """Kernel privacy gate blocked AI reading for this drawer."""


class CollabRunState(TypedDict, total=False):
    run_id: str
    thread_id: str
    tenant_id: str
    user_id: str
    drawer_id: str
    goal_id: str
    room_id: str | None
    instruction: str
    goal: dict[str, Any]
    existing_tasks: list[dict[str, Any]]
    existing_edges: list[dict[str, Any]]
    research_hits: list[dict[str, Any]]
    breakdown_tasks: list[dict[str, Any]]
    breakdown_edges: list[dict[str, Any]]
    breakdown_fallback: bool
    changes_json: list[dict[str, Any]]
    summary: str
    proposal_id: str
    proposal_expires_at: str
    decision: dict[str, Any]
    decision_applied: dict[str, Any]
    delivery_checks: list[dict[str, Any]]
    delivery_passed: bool
    report: dict[str, Any]
    report_asset_id: str
    extra_instructions: list[str]
    consumed_inbox_ids: list[str]
    evidence: list[dict[str, Any]]
    model_used: str


@dataclass
class RunContext:
    """Runtime-only dependencies (never persisted into LangGraph checkpoints)."""

    token: str
    kernel: Any
    emitter: RunEmitter
    store: Any
    settings: HarnessSettings


def _iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S') + 'Z'


def _iso_now_z() -> str:
    return _iso_z(datetime.now(timezone.utc))


def is_acyclic(node_ids: set[str] | list[str], edges: list[dict[str, Any]]) -> bool:
    """Kahn topological sort for {from_task_id -> to_task_id} edges."""
    nodes = set(node_ids)
    indegree = {n: 0 for n in nodes}
    adjacency: dict[str, list[str]] = {n: [] for n in nodes}
    for edge in edges:
        src = str(edge.get('from_task_id') or '')
        dst = str(edge.get('to_task_id') or '')
        if src not in nodes or dst not in nodes or src == dst:
            return False
        adjacency[src].append(dst)
        indegree[dst] += 1
    queue = [n for n, deg in indegree.items() if deg == 0]
    visited = 0
    while queue:
        current = queue.pop()
        visited += 1
        for nxt in adjacency[current]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    return visited == len(nodes)


def _filter_acyclic_edges(node_ids: set[str], edges: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for edge in edges:
        src = str(edge.get('from_task_id') or '')
        dst = str(edge.get('to_task_id') or '')
        if src not in node_ids or dst not in node_ids or src == dst or (src, dst) in seen:
            dropped.append(edge)
            continue
        if not is_acyclic(node_ids, kept + [edge]):
            dropped.append(edge)
            continue
        seen.add((src, dst))
        kept.append(edge)
    return kept, dropped


def _sanitize_hits(hits: list[dict[str, Any]], *, can_read_local: bool, limit: int) -> list[dict[str, Any]]:
    sanitized: list[dict[str, Any]] = []
    for hit in hits:
        mode = hit.get('ai_privacy_mode')
        if mode == 'disabled':
            continue
        if mode == 'local_only' and not can_read_local:
            continue
        snippet = str(hit.get('snippet') or hit.get('content') or hit.get('text') or '')
        sanitized.append({
            'title': str(hit.get('title') or hit.get('asset_name') or hit.get('name') or '来源')[:160],
            'asset_id': hit.get('asset_id') or hit.get('id'),
            'drawer_id': hit.get('drawer_id'),
            'snippet': snippet[:300],
            'evidence_tier': 'verified',
        })
        if len(sanitized) >= max(1, int(limit)):
            break
    return sanitized


# ---------------------------------------------------------------- pure helpers

def _extract_json_payload(text: str) -> Any | None:
    stripped = (text or '').strip()
    if not stripped:
        return None
    if stripped.startswith('```'):
        lines = stripped.splitlines()
        if lines and lines[0].strip().startswith('```'):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith('```'):
            lines = lines[:-1]
        stripped = '\n'.join(lines).strip()
    try:
        return json.loads(stripped)
    except Exception:
        pass
    for open_ch, close_ch in (('{', '}'), ('[', ']')):
        start = stripped.find(open_ch)
        end = stripped.rfind(close_ch)
        if start != -1 and end > start:
            try:
                return json.loads(stripped[start:end + 1])
            except Exception:
                continue
    return None


def _clean_uuid_or_none(value: Any) -> str | None:
    """Kernel's apply step parses UUID columns strictly; never let LLM output break apply."""
    if value is None:
        return None
    try:
        return str(uuid.UUID(str(value).strip()))
    except (ValueError, AttributeError, TypeError):
        return None


def _clean_iso_datetime_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text_value = str(value).strip()
    if not text_value:
        return None
    try:
        datetime.fromisoformat(text_value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return text_value


def _normalize_breakdown(raw: Any, *, max_tasks: int) -> list[dict[str, Any]]:
    items: list[Any]
    if isinstance(raw, dict):
        items = list(raw.get('tasks') or raw.get('steps') or raw.get('plan') or [])
    elif isinstance(raw, list):
        items = raw
    else:
        return []
    items = items[:max(1, max_tasks)]
    normalized: list[dict[str, Any]] = []
    keys: list[str] = []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        title = str(item.get('title') or '').strip()
        if not title:
            continue
        title = title[:240]
        key = str(item.get('key') or item.get('ref') or f't{idx + 1}').strip()[:40] or f't{idx + 1}'
        if key in keys:
            key = f'{key}_{idx + 1}'
        priority = str(item.get('priority') or 'medium').strip().lower()
        if priority not in PRIORITIES:
            priority = 'medium'
        deps_raw = item.get('depends_on') or item.get('depends') or []
        if not isinstance(deps_raw, list):
            deps_raw = [deps_raw]
        normalized.append({
            'task_id': str(uuid.uuid4()),
            'key': key,
            'title': title,
            'description': str(item.get('description') or '').strip()[:2000],
            'priority': priority,
            'assignee_user_id': _clean_uuid_or_none(item.get('assignee_user_id')),
            'due_at': _clean_iso_datetime_or_none(item.get('due_at')),
            '_deps_raw': deps_raw,
        })
        keys.append(key)

    key_to_id = {t['key']: t['task_id'] for t in normalized}
    index_to_key = {str(i): keys[i] for i in range(len(keys))}
    node_ids = {t['task_id'] for t in normalized}
    edges: list[dict[str, Any]] = []
    for task in normalized:
        task_ids_dep: list[str] = []
        for dep in task.pop('_deps_raw', []):
            if isinstance(dep, dict):
                dep_key = str(dep.get('key') or dep.get('id') or '')
                dep_id = key_to_id.get(dep_key) or (str(dep.get('task_id')) if dep.get('task_id') in node_ids else None)
            elif isinstance(dep, int):
                dep_key = index_to_key.get(str(dep)) or index_to_key.get(str(dep - 1)) or str(dep)
                dep_id = key_to_id.get(dep_key)
            else:
                dep_key = str(dep)
                dep_id = key_to_id.get(dep_key)
            if not dep_id or dep_id == task['task_id'] or dep_id in task_ids_dep:
                continue
            task_ids_dep.append(dep_id)
            edges.append({'from_task_id': dep_id, 'to_task_id': task['task_id']})
        task['depends_on'] = task_ids_dep
    kept_edges, _dropped = _filter_acyclic_edges(node_ids, edges)
    kept_pairs = {(e['from_task_id'], e['to_task_id']) for e in kept_edges}
    for task in normalized:
        task['depends_on'] = [d for d in task.get('depends_on', []) if (d, task['task_id']) in kept_pairs]
    return normalized


def fallback_breakdown(goal: dict[str, Any], *, max_tasks: int = 12) -> list[dict[str, Any]]:
    title = str(goal.get('title') or '协作目标').strip()[:60] or '协作目标'
    tasks = [
        {
            'task_id': str(uuid.uuid4()),
            'key': 'fallback_1',
            'title': f'梳理「{title}」现状与验收标准'[:240],
            'description': '整理目标背景、已有资料与验收标准，明确范围边界与风险。',
            'priority': 'high',
            'assignee_user_id': None,
            'due_at': None,
            'depends_on': [],
        },
        {
            'task_id': str(uuid.uuid4()),
            'key': 'fallback_2',
            'title': '制定执行方案',
            'description': '基于现状梳理形成可执行方案，标注依赖关系与负责人建议。',
            'priority': 'medium',
            'assignee_user_id': None,
            'due_at': None,
            'depends_on': [],
        },
        {
            'task_id': str(uuid.uuid4()),
            'key': 'fallback_3',
            'title': '执行与交付验收',
            'description': '按方案推进执行，完成后对照验收标准开展交付自检。',
            'priority': 'medium',
            'assignee_user_id': None,
            'due_at': None,
            'depends_on': [],
        },
    ]
    limit = max(1, int(max_tasks))
    tasks = tasks[:limit]
    for prev, cur in zip(tasks, tasks[1:]):
        cur['depends_on'] = [prev['task_id']]
    return tasks


def _edges_from_tasks(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    edges: list[dict[str, Any]] = []
    for task in tasks:
        for dep in task.get('depends_on') or []:
            edges.append({'from_task_id': str(dep), 'to_task_id': task['task_id']})
    return edges


def _build_changes(tasks: list[dict[str, Any]], edges: list[dict[str, Any]],
                   *, goal: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    changes: list[dict[str, Any]] = []
    goal_origin_id = (goal or {}).get('origin_id')
    for task in tasks:
        after: dict[str, Any] = {
            'title': task['title'],
            'description': task.get('description') or '',
            'priority': task.get('priority') or 'medium',
            'assignee_user_id': _clean_uuid_or_none(task.get('assignee_user_id')),
            'due_at': _clean_iso_datetime_or_none(task.get('due_at')),
            # Contract enum: AI breakdown tasks must be tagged so the task graph can show provenance.
            'source_kind': 'ai_breakdown',
        }
        if goal_origin_id:
            # Lineage redline: derived collab tasks inherit the goal's immutable origin_id.
            after['origin_id'] = str(goal_origin_id)
        changes.append({
            'op': 'create_task',
            'task_id': task['task_id'],
            'before': None,
            'after': after,
        })
    for edge in edges:
        changes.append({
            'op': 'add_edge',
            'task_id': None,
            'before': None,
            'after': {
                'from_task_id': edge['from_task_id'],
                'to_task_id': edge['to_task_id'],
            },
        })
    return changes


def _breakdown_prompt(state: CollabRunState, max_tasks: int) -> str:
    goal = state.get('goal') or {}
    existing = state.get('existing_tasks') or []
    existing_lines = [
        f"- {str(t.get('title') or '')[:80]}（状态 {t.get('status') or 'todo'}）"
        for t in existing[:20]
    ]
    source_lines = [
        f"- [{hit.get('title')}] {hit.get('snippet')}"
        for hit in (state.get('research_hits') or [])[:8]
    ]
    instruction = (state.get('instruction') or '').strip()
    return (
        f'目标标题：{goal.get("title") or "未命名目标"}\n'
        f'目标说明：{goal.get("description") or "（无）"}\n'
        f'用户要求：{instruction or "把目标拆解为可执行任务并给出依赖"}\n'
        f'已有任务：\n{chr(10).join(existing_lines) or "（无）"}\n'
        f'已检索资料（已按权限与隐私闸门过滤）：\n{chr(10).join(source_lines) or "（无命中）"}\n\n'
        f'请输出 1 到 {max_tasks} 个新任务，只输出 JSON：'
        '{"tasks":[{"key":"t1","title":"任务标题","description":"任务说明",'
        '"priority":"low|medium|high|urgent","depends_on":["t0"]}]}。'
        '要求：任务标题简洁明确；depends_on 只能引用本次输出中的 key；依赖不得成环；'
        '不要编造未提供的来源或数据。'
    )


# ---------------------------------------------------------------------- nodes

async def step_research(state: CollabRunState, runtime: Any) -> dict[str, Any]:
    ctx: RunContext = runtime.context
    emitter = ctx.emitter
    kernel = ctx.kernel
    async with emitter.step(STEP_RESEARCH, '调研与上下文收集', evidence_tier='unknown') as step:
        config = await resolve_model_config(kernel, ctx.token, allow_environment=False)
        model_source = 'kernel_default' if (config is not None and config.source == 'kernel-provider') else 'external'

        started = time.perf_counter()
        graph_payload = await kernel.get_collab_goal_graph(ctx.token, state['drawer_id'], state['goal_id'])
        goal = dict(graph_payload.get('goal') or {})
        existing_tasks = list(graph_payload.get('tasks') or [])
        existing_edges = list(graph_payload.get('edges') or [])
        pending_proposals = list(graph_payload.get('proposals_pending') or [])
        await emitter.emit(
            'tool_call',
            step_id=STEP_RESEARCH,
            step_label='调研与上下文收集',
            duration_ms=int((time.perf_counter() - started) * 1000),
            status='done',
            evidence_tier='verified',
            payload={
                'tool': 'kernel.get_goal_graph',
                'summary': f'读取目标图：{len(existing_tasks)} 个已有任务 / {len(existing_edges)} 条依赖',
                'drawer_id': state['drawer_id'],
                'goal_id': state['goal_id'],
                'task_count': len(existing_tasks),
                'edge_count': len(existing_edges),
                'proposals_pending': len(pending_proposals),
            },
        )

        query = (state.get('instruction') or goal.get('title') or '协作任务').strip()[:400]
        started = time.perf_counter()
        search_payload = await kernel.search(
            ctx.token, query, limit=ctx.settings.max_search_hits,
            drawer_id=state['drawer_id'], model_source=model_source,
        )
        if search_payload.get('privacy_blocked'):
            reason = str(search_payload.get('blocked_reason') or '当前空间禁止 AI 读取。')
            step['evidence_tier'] = 'verified'
            step['status'] = 'failed'
            step['payload'] = {'privacy_blocked': True}
            raise PrivacyGateError(reason)

        raw_hits = list(search_payload.get('hits') or [])
        can_read_local = bool(
            config and config.source == 'kernel-provider' and config.is_local_private
            and search_payload.get('is_local_private', True)
        )
        hits = _sanitize_hits(raw_hits, can_read_local=can_read_local, limit=ctx.settings.max_search_hits)
        await emitter.emit(
            'tool_call',
            step_id=STEP_RESEARCH,
            step_label='调研与上下文收集',
            duration_ms=int((time.perf_counter() - started) * 1000),
            status='done',
            evidence_tier='verified' if hits else 'unknown',
            payload={'tool': 'kernel.search', 'summary': f'权限内检索命中 {len(hits)} 条资料',
                     'query': query, 'hit_count': len(hits),
                     'privacy_blocked': False, 'model_source': model_source},
        )

        evidence = list(state.get('evidence') or [])
        evidence.append({
            'key': 'goal_graph',
            'tier': 'verified',
            'source': f'kernel:goal:{state["goal_id"]}',
            'detail': f'{len(existing_tasks)} 个已有任务 / {len(existing_edges)} 条依赖',
        })
        for hit in hits:
            evidence.append({
                'key': 'source',
                'tier': 'verified',
                'source': str(hit.get('asset_id') or hit.get('title') or ''),
                'detail': str(hit.get('title') or '')[:120],
            })
        step['evidence_tier'] = 'verified' if hits else 'unknown'
        step['payload'] = {
            'task_count': len(existing_tasks),
            'edge_count': len(existing_edges),
            'hit_count': len(hits),
            'proposals_pending': len(pending_proposals),
            'model_source': model_source,
        }
        return {
            'goal': goal,
            'existing_tasks': existing_tasks,
            'existing_edges': existing_edges,
            'research_hits': hits,
            'model_used': config.model_id if config else 'unconfigured',
            'evidence': evidence,
        }


async def step_breakdown(state: CollabRunState, runtime: Any) -> dict[str, Any]:
    ctx: RunContext = runtime.context
    emitter = ctx.emitter
    kernel = ctx.kernel
    max_tasks = max(1, int(ctx.settings.collab_max_tasks))
    async with emitter.step(STEP_BREAKDOWN, '拆解任务依赖', evidence_tier='inferred') as step:
        config = await resolve_model_config(kernel, ctx.token, allow_environment=False)
        model_used = config.model_id if config else 'unconfigured'
        raw_text: str | None = None
        llm_error: str | None = None
        if config is not None:
            started = time.perf_counter()
            raw_text, llm_error = await complete_text(
                config,
                system_prompt=(
                    '你是企业协作任务规划助手。根据给定目标、已有任务和已过滤的资料，'
                    '把目标拆解为可执行任务并给出有向无环依赖。只输出 JSON，不要输出解释文字。'
                ),
                user_prompt=_breakdown_prompt(state, max_tasks),
                max_tokens=1200,
                temperature=0.2,
            )
            await emitter.emit(
                'tool_call',
                step_id=STEP_BREAKDOWN,
                step_label='拆解任务依赖',
                duration_ms=int((time.perf_counter() - started) * 1000),
                status='done' if raw_text else 'failed',
                evidence_tier='inferred',
                payload={
                    'tool': 'llm.chat_completion',
                    'summary': (f'调用模型 {config.model_id} 拆解任务' if raw_text
                                else f'模型 {config.model_id} 调用失败，改用确定性模板拆解'),
                    'model_used': config.model_id,
                    'model_source': config.source,
                    'error': llm_error,
                },
            )
        tasks: list[dict[str, Any]] = []
        parsed = _extract_json_payload(raw_text) if raw_text else None
        if parsed is not None:
            tasks = _normalize_breakdown(parsed, max_tasks=max_tasks)
        fallback = not tasks
        if fallback:
            tasks = fallback_breakdown(state.get('goal') or {}, max_tasks=max_tasks)
        edges = _edges_from_tasks(tasks)
        node_ids = {t['task_id'] for t in tasks}
        kept_edges, dropped = _filter_acyclic_edges(node_ids, edges)
        kept_pairs = {(e['from_task_id'], e['to_task_id']) for e in kept_edges}
        for task in tasks:
            task['depends_on'] = [d for d in task.get('depends_on', []) if (d, task['task_id']) in kept_pairs]

        evidence = list(state.get('evidence') or [])
        evidence.append({
            'key': 'breakdown',
            'tier': 'inferred',
            'source': 'harness:fallback-template' if fallback else f'model:{model_used}',
            'detail': f'{len(tasks)} 个任务 / {len(kept_edges)} 条依赖',
        })
        step['evidence_tier'] = 'inferred'
        step['status'] = 'done'
        step['payload'] = {
            'task_count': len(tasks),
            'edge_count': len(kept_edges),
            'fallback': fallback,
            'model_used': model_used,
            'dropped_edges': len(dropped),
        }
        return {
            'breakdown_tasks': tasks,
            'breakdown_edges': kept_edges,
            'breakdown_fallback': fallback,
            'model_used': model_used,
            'evidence': evidence,
        }


async def step_draft_proposal(state: CollabRunState, runtime: Any) -> dict[str, Any]:
    ctx: RunContext = runtime.context
    emitter = ctx.emitter
    kernel = ctx.kernel
    async with emitter.step(STEP_DRAFT_PROPOSAL, '起草计划变更提案', evidence_tier='derived') as step:
        tasks = list(state.get('breakdown_tasks') or [])
        edges = list(state.get('breakdown_edges') or [])
        goal = state.get('goal') or {}
        changes = _build_changes(tasks, edges, goal=goal)
        instruction = (state.get('instruction') or '').strip()
        summary = f'为目标「{str(goal.get("title") or "协作目标")[:80]}」新增 {len(tasks)} 个任务、{len(edges)} 条依赖'
        if instruction:
            summary += f'（依据：{instruction[:80]}）'
        expires_at = _iso_z(datetime.now(timezone.utc) + timedelta(minutes=max(1, int(ctx.settings.collab_proposal_ttl_minutes))))
        idempotency_key = f'proposal:{state["run_id"]}'[:160]
        payload = {
            'goal_id': state['goal_id'],
            'run_id': state['run_id'],
            'idempotency_key': idempotency_key,
            'summary': summary,
            'changes_json': changes,
            'expires_at': expires_at,
        }
        started = time.perf_counter()
        response = await kernel.create_proposal(
            ctx.token, state['drawer_id'], payload=payload, idempotency_key=idempotency_key,
        )
        proposal_id = str(response.get('id') or response.get('proposal_id') or '')
        if not proposal_id:
            raise CollabRunError('Kernel 未返回提案 ID')
        actual_expires = str(response.get('expires_at') or expires_at)
        await emitter.emit(
            'tool_call',
            step_id=STEP_DRAFT_PROPOSAL,
            step_label='起草计划变更提案',
            duration_ms=int((time.perf_counter() - started) * 1000),
            status='done',
            evidence_tier='derived',
            payload={
                'tool': 'kernel.create_proposal',
                'summary': f'起草计划变更提案 {proposal_id}：共 {len(changes)} 项变更',
                'proposal_id': proposal_id,
                'change_count': len(changes),
                'idempotency_key': idempotency_key,
                'expires_at': actual_expires,
            },
        )
        # NOTE: the ``awaiting_approval`` event is emitted by RunManager AFTER it persists
        # run.status='awaiting_approval'. Emitting it here would race with resume: frontends
        # enable the approve button on that event and could call /resume before the status
        # transition commits, getting a spurious 409.
        evidence = list(state.get('evidence') or [])
        evidence.append({
            'key': 'proposal',
            'tier': 'derived',
            'source': f'kernel:proposal:{proposal_id}',
            'detail': summary,
        })
        step['evidence_tier'] = 'derived'
        step['payload'] = {
            'proposal_id': proposal_id,
            'change_count': len(changes),
            'expires_at': actual_expires,
        }
        return {
            'changes_json': changes,
            'summary': summary,
            'proposal_id': proposal_id,
            'proposal_expires_at': actual_expires,
            'evidence': evidence,
        }


def step_await_approval(state: CollabRunState) -> dict[str, Any]:
    """PURE interrupt node: no DB, no kernel HTTP, no event emission, no logging side effects.

    LangGraph re-runs this node from the top when resuming, so it only calls ``interrupt()``
    and normalizes the resume value in memory.
    """
    from langgraph.types import interrupt

    resume_value = interrupt({
        'proposal_id': state.get('proposal_id'),
        'goal_id': state.get('goal_id'),
        'expires_at': state.get('proposal_expires_at'),
        'summary': state.get('summary', ''),
        'change_count': len(state.get('changes_json') or []),
    })
    if not isinstance(resume_value, dict):
        return {'decision': {'action': '', 'counter_note': '', 'invalid': True, 'extra_instructions': [], 'inbox_item_ids': []}}
    action = str(resume_value.get('action') or '').strip()
    return {
        'decision': {
            'proposal_id': str(resume_value.get('proposal_id') or state.get('proposal_id') or ''),
            'action': action if action in DECISION_ACTIONS else '',
            'counter_note': str(resume_value.get('counter_note') or '').strip(),
            'extra_instructions': [str(x) for x in (resume_value.get('extra_instructions') or [])],
            'inbox_item_ids': [str(x) for x in (resume_value.get('inbox_item_ids') or [])],
        }
    }


async def _find_proposal(ctx: RunContext, *, drawer_id: str, goal_id: str,
                         proposal_id: str) -> dict[str, Any] | None:
    """Best-effort read-only lookup used only to disambiguate a decide 409 as idempotent replay."""
    list_fn = getattr(ctx.kernel, 'list_proposals', None)
    if list_fn is None:
        return None
    try:
        payload = await list_fn(ctx.token, drawer_id, goal_id=goal_id)
    except Exception:
        return None
    items = payload if isinstance(payload, list) else (
        payload.get('items') or payload.get('proposals') or [] if isinstance(payload, dict) else []
    )
    for item in items:
        if isinstance(item, dict) and str(item.get('id')) == str(proposal_id):
            return item
    return None


async def step_apply_decision(state: CollabRunState, runtime: Any) -> dict[str, Any]:
    ctx: RunContext = runtime.context
    emitter = ctx.emitter
    kernel = ctx.kernel
    async with emitter.step(STEP_APPLY_DECISION, '应用确认结果', evidence_tier='verified') as step:
        decision = state.get('decision') or {}
        action = str(decision.get('action') or '')
        note = str(decision.get('counter_note') or '')
        proposal_id = str(state.get('proposal_id') or '')
        if action not in DECISION_ACTIONS:
            raise CollabRunError(f'无效的确认动作：{action or "空"}')
        idempotency_key = f'decide:{proposal_id}'[:160]
        started = time.perf_counter()
        ok = True
        conflict = False
        detail = ''
        replayed = False
        response: dict[str, Any] = {}
        try:
            response = await kernel.decide_proposal(
                ctx.token, state['drawer_id'], proposal_id,
                action=action, counter_note=note or None, idempotency_key=idempotency_key,
            )
        except KernelClientError as exc:
            if exc.status_code == 409:
                detail = str(exc)
                # Kernel returns 409 when the proposal is no longer pending. Distinguish a true
                # expiry/conflict from an idempotent replay of an already-decided proposal.
                existing = await _find_proposal(ctx, drawer_id=state['drawer_id'],
                                                goal_id=state['goal_id'], proposal_id=proposal_id)
                expected_status = EXPECTED_PROPOSAL_STATUS.get(action)
                if existing is not None and str(existing.get('status') or '') == expected_status:
                    ok = True
                    replayed = True
                    response = existing
                    detail = '提案此前已确认，本次按幂等回放处理'
                else:
                    ok = False
                    conflict = True
                    response = {'status': 'conflict', 'detail': detail}
            else:
                raise
        applied = bool(ok and action == 'approve')
        proposal_status = str(response.get('status') or ('conflict' if conflict else action))
        await emitter.emit(
            'tool_call',
            step_id=STEP_APPLY_DECISION,
            step_label='应用确认结果',
            duration_ms=int((time.perf_counter() - started) * 1000),
            status='done' if ok else 'failed',
            evidence_tier='verified',
            payload={
                'tool': 'kernel.decide_proposal',
                'summary': (f'确认动作 {action}：' + ('计划变更已应用' if applied else ('确认冲突：' + (detail or '未应用'))))[:160],
                'proposal_id': proposal_id,
                'action': action,
                'ok': ok,
                'conflict': conflict,
                'replayed': replayed,
                'applied': applied,
                'idempotency_key': idempotency_key,
                'detail': detail[:300],
            },
        )
        inbox_item_ids = [str(x) for x in (decision.get('inbox_item_ids') or [])]
        consumed_ids: list[str] = []
        if ok and inbox_item_ids:
            consumed_ids = await ctx.store.consume_inbox_items(run_id=state['run_id'], item_ids=inbox_item_ids)
            if consumed_ids:
                await emitter.emit(
                    'queue_updated',
                    step_id=STEP_APPLY_DECISION,
                    step_label='应用确认结果',
                    duration_ms=0,
                    status='done',
                    evidence_tier='verified',
                    payload={'action': 'consumed', 'item_ids': consumed_ids, 'status': 'consumed',
                             'run_id': state['run_id']},
                )
        evidence = list(state.get('evidence') or [])
        evidence.append({
            'key': 'decision',
            'tier': 'verified',
            'source': f'kernel:proposal:{proposal_id}:decide',
            'detail': f'action={action}, ok={ok}, applied={applied}',
        })
        step['evidence_tier'] = 'verified'
        step['status'] = 'done' if ok else 'failed'
        step['payload'] = {
            'action': action,
            'ok': ok,
            'applied': applied,
            'replayed': replayed,
            'proposal_status': proposal_status,
            'extra_instructions_count': len(decision.get('extra_instructions') or []),
            'consumed_inbox_count': len(consumed_ids),
        }
        return {
            'decision_applied': {
                'ok': ok,
                'conflict': conflict,
                'replayed': replayed,
                'applied': applied,
                'action': action,
                'detail': detail[:500],
                'proposal_status': proposal_status,
            },
            'consumed_inbox_ids': consumed_ids,
            'extra_instructions': [str(x) for x in (decision.get('extra_instructions') or [])],
            'evidence': evidence,
        }


async def step_delivery_check(state: CollabRunState, runtime: Any) -> dict[str, Any]:
    ctx: RunContext = runtime.context
    emitter = ctx.emitter
    async with emitter.step(STEP_DELIVERY_CHECK, '交付自检', evidence_tier='derived') as step:
        applied_info = dict(state.get('decision_applied') or {})
        action = str(applied_info.get('action') or (state.get('decision') or {}).get('action') or '')
        changes = list(state.get('changes_json') or [])
        tasks = list(state.get('breakdown_tasks') or [])
        edges = list(state.get('breakdown_edges') or [])
        checks: list[dict[str, Any]] = []

        checks.append({
            'id': 'proposal_drafted',
            'label': '计划变更提案已起草',
            'passed': bool(state.get('proposal_id')) and len(changes) > 0,
            'evidence_tier': 'derived',
            'detail': f'共 {len(changes)} 项变更',
        })
        bad_titles = [t.get('title') for t in tasks
                      if not str(t.get('title') or '').strip() or len(str(t.get('title') or '')) > 240]
        checks.append({
            'id': 'task_titles_valid',
            'label': '任务标题非空且不超过 240 字',
            'passed': bool(tasks) and not bad_titles,
            'evidence_tier': 'derived',
            'detail': f'{len(tasks)} 个任务' if not bad_titles else f'异常任务数 {len(bad_titles)}',
        })
        node_ids = {t['task_id'] for t in tasks}
        edges_valid = all(e.get('from_task_id') in node_ids and e.get('to_task_id') in node_ids for e in edges)
        dag_ok = is_acyclic(node_ids, edges) if node_ids else False
        checks.append({
            'id': 'plan_dag_acyclic',
            'label': '任务依赖为有向无环图且引用有效',
            'passed': bool(edges_valid and dag_ok),
            'evidence_tier': 'derived',
            'detail': f'{len(edges)} 条依赖',
        })
        if action == 'approve':
            decision_ok = bool(applied_info.get('ok') and applied_info.get('applied'))
            decision_label = '确认结果已应用到任务图'
            decision_detail = ('计划变更已由底座单事务应用并写入审计' if decision_ok
                               else (applied_info.get('detail') or '计划变更未应用'))
        else:
            decision_ok = bool(applied_info.get('ok'))
            decision_label = '确认结果已记录（原计划未改动）'
            decision_detail = (f'动作 {action} 已记录，原计划保持不变' if decision_ok
                               else (applied_info.get('detail') or '确认结果未能记录'))
        checks.append({
            'id': 'decision_recorded',
            'label': decision_label,
            'passed': decision_ok,
            'evidence_tier': 'verified',
            'detail': decision_detail[:240],
        })
        checks.append({
            'id': 'source_trace_attached',
            'label': '来源与血缘已标注',
            'passed': bool(state.get('goal')),
            'evidence_tier': 'verified',
            'detail': f'goal_id={state.get("goal_id")}',
        })
        unassigned = sum(1 for t in tasks if not t.get('assignee_user_id'))
        checks.append({
            'id': 'assignee_note',
            'label': '负责人指派检查',
            'passed': True,
            'evidence_tier': 'derived',
            'detail': (f'{unassigned} 个任务未指定负责人，待成员认领' if unassigned else '全部任务已指定负责人'),
            'warning': bool(unassigned),
        })
        passed = all(c['passed'] for c in checks)
        tier_summary = summarize_evidence_tiers(state.get('evidence') or [])
        await emitter.emit(
            'delivery_check',
            step_id=STEP_DELIVERY_CHECK,
            step_label='交付自检',
            duration_ms=0,
            status='done' if passed else 'failed',
            evidence_tier='derived',
            payload={
                'passed': passed,
                'checks': checks,
                'summary': {
                    'total': len(checks),
                    'passed': sum(1 for c in checks if c['passed']),
                    'warning': sum(1 for c in checks if c.get('warning')),
                },
                'evidence_tier_summary': tier_summary,
            },
        )
        evidence = list(state.get('evidence') or [])
        evidence.append({
            'key': 'delivery_check',
            'tier': 'derived',
            'source': 'harness:delivery_check',
            'detail': f'passed={passed}',
        })
        step['evidence_tier'] = 'derived'
        step['status'] = 'done' if passed else 'failed'
        step['payload'] = {
            'passed': passed,
            'check_count': len(checks),
            'failed_ids': [c['id'] for c in checks if not c['passed']],
            'evidence_tier_summary': tier_summary,
        }
        return {'delivery_checks': checks, 'delivery_passed': passed, 'evidence': evidence}


async def step_report(state: CollabRunState, runtime: Any) -> dict[str, Any]:
    ctx: RunContext = runtime.context
    emitter = ctx.emitter
    kernel = ctx.kernel
    report_payload: dict[str, Any] = {}
    async with emitter.step(STEP_REPORT, '生成单页 HTML 报告', evidence_tier='derived') as step:
        goal = state.get('goal') or {}
        evidence = list(state.get('evidence') or [])
        decision = state.get('decision_applied') or {}
        decision_note = str((state.get('decision') or {}).get('counter_note') or '')
        extra_instructions = list(state.get('extra_instructions') or [])
        generated_at = _iso_now_z()
        html_text = build_report_html(
            run_id=state['run_id'],
            goal=goal,
            summary=str(state.get('summary') or ''),
            tasks=list(state.get('breakdown_tasks') or []),
            edges=list(state.get('breakdown_edges') or []),
            evidence=evidence,
            delivery_checks=list(state.get('delivery_checks') or []),
            decision=decision,
            decision_note=decision_note,
            extra_instructions=extra_instructions,
            generated_at=generated_at,
        )
        content = html_text.encode('utf-8')
        filename = f'ai-collab-report-{state["goal_id"]}-{state["run_id"]}.html'[:180]
        idempotency_key = f'report:{state["run_id"]}'[:160]
        started = time.perf_counter()
        response = await kernel.upload_asset(
            ctx.token, state['drawer_id'],
            filename=filename, content=content, mime_type='text/html',
            commit_message=f'AI 协作执行报告（{state["run_id"]}）',
            tags=['ai-report', 'collab'],
            idempotency_key=idempotency_key,
        )
        asset_id = str(response.get('id') or response.get('asset_id') or '')
        if not asset_id:
            raise CollabRunError('Kernel 未返回报告资产 ID')
        await emitter.emit(
            'tool_call',
            step_id=STEP_REPORT,
            step_label='生成单页 HTML 报告',
            duration_ms=int((time.perf_counter() - started) * 1000),
            status='done',
            evidence_tier='verified',
            payload={
                'tool': 'kernel.upload_asset',
                'summary': f'回存单页 HTML 报告：{filename}（{len(content)} bytes）',
                'asset_id': asset_id,
                'filename': filename,
                'mime_type': 'text/html',
                'size_bytes': len(content),
                'idempotency_key': idempotency_key,
            },
        )
        import hashlib
        sha256 = hashlib.sha256(content).hexdigest()
        tier_summary = summarize_evidence_tiers(evidence)
        chat_message_id: str | None = None
        report_title = f'AI 协作执行报告 - {str(goal.get("title") or "协作目标")[:80]}'
        if state.get('room_id') and hasattr(kernel, 'post_chat_message'):
            started = time.perf_counter()
            try:
                chat_resp = await kernel.post_chat_message(
                    ctx.token, state['drawer_id'],
                    msg_type='report_card',
                    content_text=f'AI 协作报告已生成：{str(goal.get("title") or "协作目标")[:120]}',
                    payload_json={
                        'report_asset_id': asset_id,
                        'asset_id': asset_id,
                        'report_title': report_title,
                        'origin_id': goal.get('origin_id'),
                        'run_id': state['run_id'],
                        'goal_id': state['goal_id'],
                        'evidence_summary': tier_summary,
                        'evidence_tier_summary': tier_summary,
                    },
                    idempotency_key=f'chat-report:{state["run_id"]}'[:160],
                )
                chat_message_id = str(chat_resp.get('id') or chat_resp.get('message_id') or '') or None
                await emitter.emit(
                    'tool_call',
                    step_id=STEP_REPORT,
                    step_label='生成单页 HTML 报告',
                    duration_ms=int((time.perf_counter() - started) * 1000),
                    status='done',
                    evidence_tier='verified',
                    payload={'tool': 'kernel.post_chat_message',
                             'summary': '已写回群聊报告卡片（report_card）',
                             'message_id': chat_message_id, 'msg_type': 'report_card'},
                )
            except Exception as exc:  # chat card is best-effort; report itself is already persisted
                await emitter.emit(
                    'tool_call',
                    step_id=STEP_REPORT,
                    step_label='生成单页 HTML 报告',
                    duration_ms=int((time.perf_counter() - started) * 1000),
                    status='failed',
                    evidence_tier='unknown',
                    payload={'tool': 'kernel.post_chat_message',
                             'summary': '群聊报告卡片写回失败（不影响报告回存）',
                             'error': type(exc).__name__},
                )
        evidence.append({
            'key': 'report',
            'tier': 'derived',
            'source': f'kernel:asset:{asset_id}',
            'detail': f'{len(content)} bytes, sha256={sha256[:12]}',
        })
        report_payload = {
            'asset_id': asset_id,
            'filename': filename,
            'size_bytes': len(content),
            'html_sha256': sha256,
            'evidence_tier_summary': tier_summary,
            'chat_message_id': chat_message_id,
        }
        step['evidence_tier'] = 'derived'
        step['payload'] = {
            'asset_id': asset_id,
            'size_bytes': len(content),
            'evidence_tier_summary': tier_summary,
        }

    await emitter.emit(
        'report_ready',
        step_id=STEP_REPORT,
        step_label='生成单页 HTML 报告',
        duration_ms=0,
        status='done',
        evidence_tier='derived',
        payload={
            'asset_id': report_payload.get('asset_id'),
            'report_asset_id': report_payload.get('asset_id'),
            'title': report_title,
            'filename': report_payload.get('filename'),
            'mime_type': 'text/html',
            'size_bytes': report_payload.get('size_bytes'),
            'html_sha256': report_payload.get('html_sha256'),
            'run_id': state['run_id'],
            'goal_id': state['goal_id'],
            'origin_id': (state.get('goal') or {}).get('origin_id'),
            'evidence_tier_summary': report_payload.get('evidence_tier_summary'),
            'chat_message_id': report_payload.get('chat_message_id'),
        },
    )
    return {
        'report': report_payload,
        'report_asset_id': str(report_payload.get('asset_id') or ''),
        'evidence': evidence,
    }


def route_after_delivery_check(state: CollabRunState) -> str:
    applied = state.get('decision_applied') or {}
    if state.get('delivery_passed') and applied.get('action') == 'approve' and applied.get('ok'):
        return 'report'
    return 'end'


def build_collab_graph(checkpointer: Any) -> Any:
    """Compile the collaboration StateGraph bound to the given checkpointer."""
    from langgraph.graph import END, START, StateGraph

    graph = StateGraph(CollabRunState, context_schema=RunContext)
    graph.add_node(STEP_RESEARCH, step_research)
    graph.add_node(STEP_BREAKDOWN, step_breakdown)
    graph.add_node(STEP_DRAFT_PROPOSAL, step_draft_proposal)
    graph.add_node(STEP_AWAIT_APPROVAL, step_await_approval)
    graph.add_node(STEP_APPLY_DECISION, step_apply_decision)
    graph.add_node(STEP_DELIVERY_CHECK, step_delivery_check)
    graph.add_node(STEP_REPORT, step_report)
    graph.add_edge(START, STEP_RESEARCH)
    graph.add_edge(STEP_RESEARCH, STEP_BREAKDOWN)
    graph.add_edge(STEP_BREAKDOWN, STEP_DRAFT_PROPOSAL)
    graph.add_edge(STEP_DRAFT_PROPOSAL, STEP_AWAIT_APPROVAL)
    graph.add_edge(STEP_AWAIT_APPROVAL, STEP_APPLY_DECISION)
    graph.add_edge(STEP_APPLY_DECISION, STEP_DELIVERY_CHECK)
    graph.add_conditional_edges(
        STEP_DELIVERY_CHECK,
        route_after_delivery_check,
        {'report': STEP_REPORT, 'end': END},
    )
    graph.add_edge(STEP_REPORT, END)
    return graph.compile(checkpointer=checkpointer)
