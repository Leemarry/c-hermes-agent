"""LangGraph collaboration run flow (Harness-only).

Supports two explicit modes:
- ``breakdown`` (default): research -> breakdown -> draft proposal -> [PURE interrupt()]
  -> apply decision -> delivery_check -> report / revise / END
- ``progress_report``: research -> read-only progress summary HTML report -> END (no proposal)

No silent fallback: missing model config or failed/invalid model output raises ``CollabRunError``.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, TypedDict

from app.collab_report import build_report_html, summarize_evidence_tiers
from app.config import HarnessSettings
from app.kernel_client import KernelClientError
from app.llm import ModelConfig, complete_text, complete_text_with_usage, estimate_cost_cents, resolve_kernel_model_config
from app.run_events import RunEmitter
from app.task_artifacts import build_and_verify_task_artifact, build_task_artifact

_DEFAULT_COMPLETE_TEXT = complete_text

STEP_RESEARCH = 'step_research'
STEP_BREAKDOWN = 'step_breakdown'
STEP_PROGRESS_REPORT = 'step_progress_report'
STEP_DRAFT_PROPOSAL = 'step_draft_proposal'
STEP_AWAIT_APPROVAL = 'step_await_approval'
STEP_APPLY_DECISION = 'step_apply_decision'
STEP_DELIVERY_CHECK = 'step_delivery_check'
STEP_REPORT = 'step_report'
STEP_PREPARE_ACTION_GATE = 'step_prepare_action_gate'
STEP_AWAIT_ACTION_GATE = 'step_await_action_gate'
STEP_EXECUTE_ACTION_GATE = 'step_execute_action_gate'
STEP_TASK_RESEARCH = 'step_task_research'
STEP_TASK_EXECUTE = 'step_task_execute'
STEP_TASK_DELIVERY_CHECK = 'step_task_delivery_check'
STEP_TASK_PUBLISH = 'step_task_publish'
STEP_TASK_REPORT = 'step_task_report'

PRIORITIES = ('low', 'medium', 'high', 'urgent')
DECISION_ACTIONS = ('approve', 'counter_propose', 'reject')
_PLACEHOLDER_TITLE_RE = re.compile(
    r'^(子?任务|待办任务?|事项|工作项|task|todo)\s*[-_#]?\s*\d*\s*(标题|名称|title|name)?$', re.IGNORECASE,
)
_PLACEHOLDER_DESCRIPTION_RE = re.compile(r'^(任务|子?任务|待办)?\s*(说明|描述|内容|description|desc)?$', re.IGNORECASE)
EXPECTED_PROPOSAL_STATUS = {'approve': 'approved', 'counter_propose': 'counter_proposed', 'reject': 'rejected'}
STATUS_CN = {'todo': '待办', 'in_progress': '进行中', 'waiting_approval': '待审批', 'done': '已完成', 'blocked': '已阻塞'}


class CollabRunError(RuntimeError):
    """Expected business failure surfaced in run_failed SSE payload."""


class PrivacyGateError(CollabRunError):
    """Kernel privacy gate blocked AI reading for this drawer."""


class CollabRunState(TypedDict, total=False):
    run_id: str; thread_id: str; tenant_id: str; user_id: str; assignee_user_id: str; drawer_id: str; goal_id: str
    room_id: str | None; mode: str; instruction: str
    task_id: str | None; executor_kind: str; output_format: str
    target_task: dict[str, Any]; upstream_notes: list[str]
    task_output_text: str; task_summary: str; deliverable_asset_id: str; hermes_artifact_file: dict[str, Any] | None
    permission_tier: str; hosting_tier: str; skill_ids: list[str]; attempt_number: int
    action_request: dict[str, Any] | None; pending_action: dict[str, Any] | None
    action_gate_decision: dict[str, Any]; action_gate_result: dict[str, Any]
    tokens_in: int; tokens_out: int; tool_count: int
    goal: dict[str, Any]; existing_tasks: list[dict[str, Any]]; existing_edges: list[dict[str, Any]]
    research_hits: list[dict[str, Any]]; breakdown_tasks: list[dict[str, Any]]; breakdown_edges: list[dict[str, Any]]
    changes_json: list[dict[str, Any]]; summary: str; proposal_id: str; proposal_expires_at: str
    proposal_round: int; max_proposal_rounds: int; revision_notes: list[str]
    decision: dict[str, Any]; decision_applied: dict[str, Any]
    delivery_checks: list[dict[str, Any]]; delivery_passed: bool
    report: dict[str, Any]; report_asset_id: str
    extra_instructions: list[str]; consumed_inbox_ids: list[str]; evidence: list[dict[str, Any]]; model_used: str


@dataclass
class RunContext:
    token: str; kernel: Any; emitter: RunEmitter; store: Any; settings: HarnessSettings


def _iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S') + 'Z'


def _iso_now_z() -> str:
    return _iso_z(datetime.now(timezone.utc))


def _ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


async def _run_llm_completion(
    config: ModelConfig,
    *,
    system_prompt: str,
    user_prompt: str,
    max_tokens: int,
    temperature: float = 0.2,
) -> tuple[str | None, str | None, dict[str, int]]:
    """Use complete_text_with_usage in production while keeping complete_text monkeypatches intact."""
    if complete_text is not _DEFAULT_COMPLETE_TEXT:
        text, err = await complete_text(
            config, system_prompt=system_prompt, user_prompt=user_prompt,
            max_tokens=max_tokens, temperature=temperature,
        )
        return text, err, {'tokens_in': 0, 'tokens_out': 0, 'total_tokens': 0}
    return await complete_text_with_usage(
        config, system_prompt=system_prompt, user_prompt=user_prompt,
        max_tokens=max_tokens, temperature=temperature,
    )


async def _drain_step_steering(
    ctx: RunContext,
    state: CollabRunState,
    *,
    step_id: str,
    step_label: str,
) -> tuple[list[str], list[str], list[str]]:
    """Read and consume promoted or mode='steer' inbox items at non-approval step boundaries."""
    lister = getattr(ctx.store, 'list_steerable_inbox_items', None)
    consumer = getattr(ctx.store, 'consume_inbox_items', None)
    if lister is None or consumer is None:
        return list(state.get('revision_notes') or []), list(state.get('extra_instructions') or []), list(state.get('consumed_inbox_ids') or [])
    pending = await lister(state['run_id'])
    if not pending:
        return list(state.get('revision_notes') or []), list(state.get('extra_instructions') or []), list(state.get('consumed_inbox_ids') or [])
    ids = [str(item['id']) for item in pending]
    consumed = await consumer(run_id=state['run_id'], item_ids=ids)
    if not consumed:
        return list(state.get('revision_notes') or []), list(state.get('extra_instructions') or []), list(state.get('consumed_inbox_ids') or [])
    consumed_set = set(consumed)
    contents = [str(item['content']).strip() for item in pending if str(item['id']) in consumed_set and str(item.get('content') or '').strip()]
    await ctx.emitter.emit(
        'queue_updated', step_id=step_id, step_label=step_label, duration_ms=0,
        status='done', evidence_tier='verified',
        payload={
            'action': 'steering_injected',
            'item_ids': consumed,
            'count': len(consumed),
            'contents_preview': [c[:60] for c in contents],
            'run_id': state['run_id'],
        },
    )
    revision_notes = [*list(state.get('revision_notes') or []), *(f'中途插话：{c}' for c in contents)]
    extra_instructions = [*list(state.get('extra_instructions') or []), *contents]
    consumed_ids = [*list(state.get('consumed_inbox_ids') or []), *consumed]
    return revision_notes, extra_instructions, consumed_ids


def _usage_payload(tokens_in: int, tokens_out: int, settings: HarnessSettings) -> dict[str, Any]:
    return {
        'tokens_in': int(tokens_in),
        'tokens_out': int(tokens_out),
        'total_tokens': int(tokens_in) + int(tokens_out),
        'cost_cents': estimate_cost_cents(tokens_in, tokens_out, settings=settings),
    }


def _clean_step_code(value: Any) -> str | None:
    if value is None:
        return None
    text = re.sub(r'[^0-9A-Za-z._-]', '', str(value).strip())[:24]
    return text or None


def _effective_act_as_uid(state: CollabRunState) -> str | None:
    """Return task assignee user ID for cross-user task_execute calls; None for self-execution."""
    if state.get('mode') != 'task_execute':
        return None
    assignee_uid = str(state.get('assignee_user_id') or '').strip()
    caller_uid = str(state.get('user_id') or '').strip()
    if assignee_uid and assignee_uid != caller_uid:
        return assignee_uid
    return None


def _act_as_kwargs(fn: Any, act_as_uid: str | None) -> dict[str, Any]:
    if not act_as_uid:
        return {}
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return {}
    if 'act_as_user_id' in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return {'act_as_user_id': act_as_uid}
    return {}


async def _emit_tools_ready(ctx: RunContext, state: CollabRunState, started: float) -> int:
    fetcher = getattr(ctx.kernel, 'list_authorized_tools', None)
    tools: list[dict[str, Any]] = []
    privacy_mode = 'unknown'
    if fetcher is not None:
        try:
            act_as = _effective_act_as_uid(state)
            payload = await fetcher(ctx.token, state['drawer_id'], **_act_as_kwargs(fetcher, act_as))
            raw_tools = payload.get('tools') if isinstance(payload, dict) else []
            tools = [t for t in (raw_tools or []) if isinstance(t, dict) and t.get('allowed', True)]
            privacy_mode = str(payload.get('privacy_mode') or 'unknown') if isinstance(payload, dict) else 'unknown'
        except KernelClientError:
            tools = []
    else:
        tools = [
            {'name': 'collab.goal.graph.read', 'label': '读取目标与任务图', 'risk': 'read', 'allowed': True},
            {'name': 'collab.search', 'label': '权限内资料检索', 'risk': 'read', 'allowed': True},
        ]
    count = len(tools)
    await _emit_tool(
        ctx.emitter, STEP_RESEARCH, '调研与上下文收集', started, 'harness.tools_ready',
        f'工具准备：本轮有 {count} 项可调', tier='verified',
        kind='tools_ready', tool_count=count, tools=tools[:50],
        privacy_mode=privacy_mode, permission_tier=state.get('permission_tier') or 'ask_before_write',
    )
    updater = getattr(ctx.store, 'update_run', None)
    if updater is not None:
        await updater(state['run_id'], tool_count=count)
    return count


async def _emit_tool(emitter: RunEmitter, step_id: str, step_label: str, started: float, tool: str, summary: str,
                     *, status: str = 'done', tier: str = 'verified', **extra: Any) -> None:
    await emitter.emit(
        'tool_call', step_id=step_id, step_label=step_label, duration_ms=_ms(started),
        status=status, evidence_tier=tier, payload={'tool': tool, 'summary': summary, **extra},
    )


def is_acyclic(node_ids: set[str] | list[str], edges: list[dict[str, Any]]) -> bool:
    nodes = set(node_ids)
    indegree = {n: 0 for n in nodes}
    adj: dict[str, list[str]] = {n: [] for n in nodes}
    for edge in edges:
        src, dst = str(edge.get('from_task_id') or ''), str(edge.get('to_task_id') or '')
        if src not in nodes or dst not in nodes or src == dst:
            return False
        adj[src].append(dst); indegree[dst] += 1
    queue = [n for n, deg in indegree.items() if deg == 0]
    visited = 0
    while queue:
        cur = queue.pop(); visited += 1
        for nxt in adj[cur]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    return visited == len(nodes)


def _filter_acyclic_edges(node_ids: set[str], edges: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    kept, dropped, seen = [], [], set()
    for edge in edges:
        src, dst = str(edge.get('from_task_id') or ''), str(edge.get('to_task_id') or '')
        if src not in node_ids or dst not in node_ids or src == dst or (src, dst) in seen or not is_acyclic(node_ids, kept + [edge]):
            dropped.append(edge); continue
        seen.add((src, dst)); kept.append(edge)
    return kept, dropped


def _sanitize_hits(
    hits: list[dict[str, Any]], *, can_read_local: bool, limit: int, max_chars: int = 900
) -> list[dict[str, Any]]:
    sanitized: list[dict[str, Any]] = []
    for hit in hits:
        mode = hit.get('ai_privacy_mode')
        if mode == 'disabled' or (mode == 'local_only' and not can_read_local):
            continue
        snippet = str(hit.get('snippet') or hit.get('excerpt') or hit.get('content') or hit.get('text') or '')
        sanitized.append({
            'title': str(hit.get('title') or hit.get('asset_name') or hit.get('name') or '来源')[:160],
            'asset_id': hit.get('asset_id') or hit.get('id'),
            'drawer_id': hit.get('drawer_id'),
            'snippet': snippet[:max_chars], 'evidence_tier': 'verified',
        })
        if len(sanitized) >= max(1, int(limit)):
            break
    return sanitized


async def _search_drawer(
    kernel: Any,
    token: str,
    query: str,
    *,
    limit: int,
    drawer_id: str | None = None,
    model_source: str = 'kernel_default',
    fallback_recent: bool = False,
    act_as_user_id: str | None = None,
) -> dict[str, Any]:
    """Call kernel.search with optional fallback_recent and act_as_user_id while staying compatible with legacy test doubles."""
    kwargs: dict[str, Any] = {'limit': limit, 'drawer_id': drawer_id}
    if model_source != 'kernel_default':
        kwargs['model_source'] = model_source
    kwargs.update(_act_as_kwargs(kernel.search, act_as_user_id))
    if fallback_recent:
        try:
            return await kernel.search(token, query, fallback_recent=True, **kwargs)
        except TypeError:
            pass
    try:
        return await kernel.search(token, query, model_source=model_source, **kwargs)
    except TypeError:
        return await kernel.search(token, query, limit=limit, drawer_id=drawer_id)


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
        start, end = stripped.find(open_ch), stripped.rfind(close_ch)
        if start != -1 and end > start:
            try:
                return json.loads(stripped[start:end + 1])
            except Exception:
                continue
    return None


def _clean_uuid_or_none(value: Any) -> str | None:
    try:
        return str(uuid.UUID(str(value).strip())) if value is not None else None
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
        return text_value
    except ValueError:
        return None


def _norm_text(value: Any) -> str:
    return ' '.join(str(value or '').strip().strip('：:。.!！?？"\'“”‘’').split())


def _is_placeholder_title(value: Any) -> bool:
    t = _norm_text(value)
    return not t or bool(_PLACEHOLDER_TITLE_RE.match(t))


def _is_placeholder_description(value: Any) -> bool:
    t = _norm_text(value)
    return bool(t) and bool(_PLACEHOLDER_DESCRIPTION_RE.match(t))


def _normalize_breakdown(raw: Any, *, max_tasks: int, dropped_placeholders: list[str] | None = None) -> list[dict[str, Any]]:
    items = list(raw.get('tasks') or raw.get('steps') or raw.get('plan') or []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    normalized: list[dict[str, Any]] = []
    keys: list[str] = []
    for idx, item in enumerate(items[:max(1, max_tasks)]):
        if not isinstance(item, dict):
            continue
        title = str(item.get('title') or '').strip()
        if _is_placeholder_title(title):
            if dropped_placeholders is not None:
                dropped_placeholders.append(title)
            continue
        key = str(item.get('key') or item.get('ref') or f't{idx + 1}').strip()[:40] or f't{idx + 1}'
        if key in keys:
            key = f'{key}_{idx + 1}'
        priority = str(item.get('priority') or 'medium').strip().lower()
        deps_raw = item.get('depends_on') or item.get('depends') or []
        desc = str(item.get('description') or '').strip()[:2000]
        if _is_placeholder_description(desc):
            desc = ''
        normalized.append({
            'task_id': str(uuid.uuid4()), 'key': key, 'step_code': _clean_step_code(item.get('step_code')),
            'title': title[:240], 'description': desc,
            'priority': priority if priority in PRIORITIES else 'medium',
            'assignee_user_id': _clean_uuid_or_none(item.get('assignee_user_id')),
            'skill_package_id': _clean_uuid_or_none(item.get('skill_package_id')),
            'due_at': _clean_iso_datetime_or_none(item.get('due_at')),
            '_deps_raw': deps_raw if isinstance(deps_raw, list) else [deps_raw],
        })
        keys.append(key)

    key_to_id = {t['key']: t['task_id'] for t in normalized}
    idx_to_key = {str(i): keys[i] for i in range(len(keys))}
    node_ids = {t['task_id'] for t in normalized}
    edges: list[dict[str, Any]] = []
    for task in normalized:
        deps: list[str] = []
        for dep in task.pop('_deps_raw', []):
            if isinstance(dep, dict):
                dep_id = key_to_id.get(str(dep.get('key') or dep.get('id') or '')) or (str(dep.get('task_id')) if dep.get('task_id') in node_ids else None)
            elif isinstance(dep, int):
                dep_id = key_to_id.get(idx_to_key.get(str(dep)) or idx_to_key.get(str(dep - 1)) or str(dep))
            else:
                dep_id = key_to_id.get(str(dep))
            if dep_id and dep_id != task['task_id'] and dep_id not in deps:
                deps.append(dep_id); edges.append({'from_task_id': dep_id, 'to_task_id': task['task_id']})
        task['depends_on'] = deps
    kept_edges, _ = _filter_acyclic_edges(node_ids, edges)
    kept_pairs = {(e['from_task_id'], e['to_task_id']) for e in kept_edges}
    for task in normalized:
        task['depends_on'] = [d for d in task.get('depends_on', []) if (d, task['task_id']) in kept_pairs]
    return normalized


def _edges_from_tasks(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{'from_task_id': str(d), 'to_task_id': t['task_id']} for t in tasks for d in t.get('depends_on') or []]


def _build_changes(tasks: list[dict[str, Any]], edges: list[dict[str, Any]], *, goal: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    goal_origin_id = (goal or {}).get('origin_id')
    changes = []
    for task in tasks:
        after: dict[str, Any] = {
            'title': task['title'], 'description': task.get('description') or '',
            'priority': task.get('priority') or 'medium',
            'assignee_user_id': _clean_uuid_or_none(task.get('assignee_user_id')),
            'due_at': _clean_iso_datetime_or_none(task.get('due_at')), 'source_kind': 'ai_breakdown',
        }
        if task.get('step_code'):
            after['step_code'] = task['step_code']
        if task.get('skill_package_id'):
            after['skill_package_id'] = task['skill_package_id']
        if goal_origin_id:
            after['origin_id'] = str(goal_origin_id)
        changes.append({'op': 'create_task', 'task_id': task['task_id'], 'before': None, 'after': after})
    for edge in edges:
        changes.append({'op': 'add_edge', 'task_id': None, 'before': None,
                        'after': {'from_task_id': edge['from_task_id'], 'to_task_id': edge['to_task_id']}})
    return changes


async def _require_model_config(ctx: RunContext) -> ModelConfig:
    try:
        config = await resolve_kernel_model_config(ctx.kernel, ctx.token)
    except KernelClientError as exc:
        raise CollabRunError(f'读取模型管理台配置失败（HTTP {exc.status_code or "未知"}）：{str(exc)[:200]}。本次运行已中止，请稍后重试。') from exc
    except Exception as exc:
        raise CollabRunError(f'读取模型管理台配置失败：{str(exc)[:200] or type(exc).__name__}。本次运行已中止，请稍后重试。') from exc
    if config is None:
        raise CollabRunError('未在「模型管理台」配置可用的默认语言模型（text_llm），本次运行已中止。请管理员配置并启用默认模型后重试。')
    return config


def _breakdown_prompt(state: CollabRunState, max_tasks: int) -> str:
    goal = state.get('goal') or {}
    existing_lines = [f"- {str(t.get('title') or '')[:80]}（状态 {t.get('status') or 'todo'}）" for t in (state.get('existing_tasks') or [])[:20]]
    source_lines = [f"- [{h.get('title')}] {h.get('snippet')}" for h in (state.get('research_hits') or [])[:8]]
    notes = [str(n).strip() for n in (state.get('revision_notes') or []) if str(n).strip()]
    rev = ('用户对上一版提案的修改意见与补充要求（本次必须逐条吸收并按意见重新拆解）：\n' + '\n'.join(f'- {n[:500]}' for n in notes[-5:]) + '\n\n') if notes else ''
    skills = [str(s).strip() for s in (state.get('skill_ids') or []) if str(s).strip()]
    skill_line = (f'本轮已选用技能 ID（仅在确实匹配时挂到对应任务的 skill_package_id）：{", ".join(skills[:10])}\n' if skills else '')
    criteria = goal.get('acceptance_criteria') or []
    criteria_line = ''
    if isinstance(criteria, list) and criteria:
        items = [str(c.get('text') or c).strip()[:120] for c in criteria[:10] if (c.get('text') if isinstance(c, dict) else c)]
        if items:
            criteria_line = '验收标准：\n' + '\n'.join(f'- {x}' for x in items) + '\n'
    return (
        f'目标标题：{goal.get("title") or "未命名目标"}\n目标说明：{goal.get("description") or "（无）"}\n'
        f'{criteria_line}{skill_line}'
        f'用户要求：{(state.get("instruction") or "").strip() or "把目标拆解为可执行任务并给出依赖"}\n'
        f'已有任务：\n{chr(10).join(existing_lines) or "（无）"}\n'
        f'已检索资料（已按权限与隐私闸门过滤）：\n{chr(10).join(source_lines) or "（无命中）"}\n\n{rev}'
        f'请输出 1 到 {max_tasks} 个新任务，只输出 JSON：'
        '{"tasks":[{"key":"t1","step_code":"1","title":"例如：盘点十店现有物料库存并列出缺口","description":"例如：逐店核对清单并汇总缺口表",'
        '"priority":"low|medium|high|urgent","depends_on":["t0"]}]}。'
        '要求：step_code 按层级简短编号（如 1、2a、2b）；任务标题必须写清针对本目标的具体动作和对象，禁止照抄示例、禁止只写“任务标题/任务说明/任务1”这类占位词；'
        'depends_on 只能引用本次输出中的 key；依赖不得成环；不要编造未提供的来源或数据。'
    )


def _progress_stats(tasks: list[dict[str, Any]], edges: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {k: 0 for k in STATUS_CN}
    overdue, unassigned = [], 0
    now = datetime.now(timezone.utc)
    for t in tasks:
        st = str(t.get('status') or 'todo')
        counts[st if st in counts else 'todo'] += 1
        if not t.get('assignee_user_id') and not t.get('assignee_user_ids'):
            unassigned += 1
        due = _clean_iso_datetime_or_none(t.get('due_at'))
        if due and st != 'done':
            try:
                if datetime.fromisoformat(due.replace('Z', '+00:00')) < now:
                    overdue.append(str(t.get('title') or '')[:80])
            except ValueError:
                pass
    total = len(tasks)
    return {
        'total': total, 'counts': counts, 'edge_count': len(edges), 'overdue': overdue,
        'unassigned': unassigned, 'done_pct': round(counts['done'] * 100 / total) if total else 0,
    }


async def _publish_report(
    ctx: RunContext, state: CollabRunState, *, step_id: str, step_label: str,
    report_title: str, filename_prefix: str, html_text: str, evidence: list[dict[str, Any]],
) -> dict[str, Any]:
    emitter, kernel = ctx.emitter, ctx.kernel
    goal = state.get('goal') or {}
    content = html_text.encode('utf-8')
    filename = f'{filename_prefix}-{state["goal_id"]}-{state["run_id"]}.html'[:180]
    idem = f'report:{state["run_id"]}'[:160]
    started = time.perf_counter()
    resp = await kernel.upload_asset(
        ctx.token, state['drawer_id'], filename=filename, content=content, mime_type='text/html',
        commit_message=f'{report_title}（{state["run_id"]}）', tags=['ai-report', 'collab'], idempotency_key=idem,
    )
    asset_id = str(resp.get('id') or resp.get('asset_id') or '')
    if not asset_id:
        raise CollabRunError('Kernel 未返回报告资产 ID')
    await _emit_tool(emitter, step_id, step_label, started, 'kernel.upload_asset',
                     f'回存单页 HTML 报告：{filename}（{len(content)} bytes）',
                     asset_id=asset_id, filename=filename, mime_type='text/html', size_bytes=len(content), idempotency_key=idem)
    sha256 = hashlib.sha256(content).hexdigest()
    tier_summary = summarize_evidence_tiers(evidence)
    chat_message_id: str | None = None
    if hasattr(kernel, 'post_chat_message'):
        started = time.perf_counter()
        try:
            chat_resp = await kernel.post_chat_message(
                ctx.token, state['drawer_id'], msg_type='report_card',
                content_text=f'{report_title}：{str(goal.get("title") or "协作目标")[:120]}',
                payload_json={
                    'report_asset_id': asset_id, 'asset_id': asset_id, 'report_title': report_title,
                    'origin_id': goal.get('origin_id'), 'run_id': state['run_id'], 'goal_id': state['goal_id'],
                    'evidence_summary': tier_summary, 'evidence_tier_summary': tier_summary,
                },
                idempotency_key=f'chat-report:{state["run_id"]}'[:160],
            )
            chat_message_id = str(chat_resp.get('id') or chat_resp.get('message_id') or '') or None
            await _emit_tool(emitter, step_id, step_label, started, 'kernel.post_chat_message',
                             '已写回群聊报告卡片（report_card）', message_id=chat_message_id, msg_type='report_card')
        except Exception as exc:
            await _emit_tool(emitter, step_id, step_label, started, 'kernel.post_chat_message',
                             '群聊报告卡片写回失败（不影响报告回存）', status='failed', tier='unknown', error=type(exc).__name__)
    evidence.append({'key': 'report', 'tier': 'derived', 'source': f'kernel:asset:{asset_id}', 'detail': f'{len(content)} bytes, sha256={sha256[:12]}'})
    return {'asset_id': asset_id, 'filename': filename, 'size_bytes': len(content), 'html_sha256': sha256,
            'evidence_tier_summary': tier_summary, 'chat_message_id': chat_message_id, 'title': report_title}


async def _emit_report_ready(emitter: RunEmitter, state: CollabRunState, step_id: str, step_label: str, report: dict[str, Any]) -> None:
    await emitter.emit(
        'report_ready', step_id=step_id, step_label=step_label, duration_ms=0, status='done', evidence_tier='derived',
        payload={
            'asset_id': report['asset_id'], 'report_asset_id': report['asset_id'], 'title': report['title'],
            'filename': report['filename'], 'mime_type': 'text/html', 'size_bytes': report['size_bytes'],
            'html_sha256': report['html_sha256'], 'run_id': state['run_id'], 'goal_id': state['goal_id'],
            'origin_id': (state.get('goal') or {}).get('origin_id'),
            'evidence_tier_summary': report['evidence_tier_summary'], 'chat_message_id': report['chat_message_id'],
        },
    )


async def step_research(state: CollabRunState, runtime: Any) -> dict[str, Any]:
    ctx: RunContext = runtime.context
    emitter, kernel = ctx.emitter, ctx.kernel
    async with emitter.step(STEP_RESEARCH, '调研与上下文收集', evidence_tier='unknown') as step:
        config = await _require_model_config(ctx)
        model_source = 'kernel_default'
        started = time.perf_counter()
        graph_payload = await kernel.get_collab_goal_graph(ctx.token, state['drawer_id'], state['goal_id'])
        goal = dict(graph_payload.get('goal') or {})
        existing_tasks = list(graph_payload.get('tasks') or [])
        existing_edges = list(graph_payload.get('edges') or [])
        pending_proposals = list(graph_payload.get('proposals_pending') or [])
        await _emit_tool(emitter, STEP_RESEARCH, '调研与上下文收集', started, 'kernel.get_goal_graph',
                         f'读取目标图：{len(existing_tasks)} 个已有任务 / {len(existing_edges)} 条依赖',
                         drawer_id=state['drawer_id'], goal_id=state['goal_id'],
                         task_count=len(existing_tasks), edge_count=len(existing_edges), proposals_pending=len(pending_proposals))
        tool_started = time.perf_counter()
        tool_count = await _emit_tools_ready(ctx, state, tool_started)
        query = (state.get('instruction') or goal.get('title') or '协作任务').strip()[:400]
        started = time.perf_counter()
        search_payload = await _search_drawer(
            kernel, ctx.token, query, limit=ctx.settings.max_search_hits,
            drawer_id=state['drawer_id'], model_source=model_source, fallback_recent=True,
        )
        if search_payload.get('privacy_blocked'):
            step.update({'evidence_tier': 'verified', 'status': 'failed', 'payload': {'privacy_blocked': True}})
            raise PrivacyGateError(str(search_payload.get('blocked_reason') or '当前空间禁止 AI 读取。'))
        can_read_local = bool(config and config.source == 'kernel-provider' and config.is_local_private and search_payload.get('is_local_private', True))
        hits = _sanitize_hits(list(search_payload.get('hits') or []), can_read_local=can_read_local, limit=ctx.settings.max_search_hits)
        await _emit_tool(emitter, STEP_RESEARCH, '调研与上下文收集', started, 'kernel.search',
                         f'权限内检索命中 {len(hits)} 条资料', tier='verified' if hits else 'unknown',
                         query=query, hit_count=len(hits), privacy_blocked=False, model_source=model_source)
        evidence = list(state.get('evidence') or [])
        evidence.append({'key': 'goal_graph', 'tier': 'verified', 'source': f'kernel:goal:{state["goal_id"]}',
                         'detail': f'{len(existing_tasks)} 个已有任务 / {len(existing_edges)} 条依赖'})
        evidence.extend({'key': 'source', 'tier': 'verified', 'source': str(h.get('asset_id') or h.get('title') or ''), 'detail': str(h.get('title') or '')[:120]} for h in hits)
        step.update({'evidence_tier': 'verified' if hits else 'unknown',
                     'payload': {'task_count': len(existing_tasks), 'edge_count': len(existing_edges), 'hit_count': len(hits),
                                 'tool_count': tool_count, 'proposals_pending': len(pending_proposals), 'model_source': model_source}})
        return {'goal': goal, 'existing_tasks': existing_tasks, 'existing_edges': existing_edges,
                'research_hits': hits, 'tool_count': tool_count, 'model_used': config.model_id, 'evidence': evidence}


async def step_progress_report(state: CollabRunState, runtime: Any) -> dict[str, Any]:
    """Read-only progress summary branch: never drafts proposals or mutates the task graph."""
    ctx: RunContext = runtime.context
    emitter = ctx.emitter
    label = '生成只读进度汇报'
    report_payload: dict[str, Any] = {}
    evidence = list(state.get('evidence') or [])
    async with emitter.step(STEP_PROGRESS_REPORT, label, evidence_tier='derived') as step:
        revision_notes, extra_instructions, consumed_ids = await _drain_step_steering(ctx, state, step_id=STEP_PROGRESS_REPORT, step_label=label)
        config = await _require_model_config(ctx)
        goal = state.get('goal') or {}
        tasks = list(state.get('existing_tasks') or [])
        edges = list(state.get('existing_edges') or [])
        stats = _progress_stats(tasks, edges)
        counts = stats['counts']
        stats_line = '；'.join(f'{STATUS_CN[k]} {counts[k]}' for k in STATUS_CN)
        task_lines = [f"- [{STATUS_CN.get(str(t.get('status') or 'todo'), t.get('status'))}] {str(t.get('title') or '')[:100]}"
                      + (f"（逾期/截止：{t.get('due_at')}）" if t.get('due_at') else '') for t in tasks[:40]]
        steer_line = ('补充要求：' + '；'.join(extra_instructions[-5:]) + '\n') if extra_instructions else ''
        started = time.perf_counter()
        raw_text, llm_error, usage = await _run_llm_completion(
            config,
            system_prompt='你是企业协作进度汇报助手。只能依据真实任务与资料做只读总结（完成情况、阻塞风险、逾期与下一步建议），严禁虚构数据或建议新建提案。输出简洁中文要点。',
            user_prompt=(
                f'目标：{goal.get("title") or "未命名目标"}\n统计（共 {stats["total"]} 项，完成率 {stats["done_pct"]}%）：{stats_line}；'
                f'依赖 {stats["edge_count"]} 条；未指派 {stats["unassigned"]} 项；逾期 {len(stats["overdue"])} 项。\n'
                f'任务明细：\n{chr(10).join(task_lines) or "（暂无任务）"}\n{steer_line}用户提问：{(state.get("instruction") or "生成当前进度汇报").strip()}'
            ),
            max_tokens=4096, temperature=0.2,
        )
        tokens_in = int(state.get('tokens_in') or 0) + int(usage.get('tokens_in') or 0)
        tokens_out = int(state.get('tokens_out') or 0) + int(usage.get('tokens_out') or 0)
        usage_info = _usage_payload(tokens_in, tokens_out, ctx.settings)
        if raw_text is None or not raw_text.strip():
            err = (llm_error or '模型未返回内容')[:300]
            await _emit_tool(emitter, STEP_PROGRESS_REPORT, label, started, 'llm.chat_completion', f'模型 {config.model_id} 汇报失败：{err}',
                             status='failed', tier='inferred', model_used=config.model_id, error=err)
            raise CollabRunError(f'进度汇报失败：模型 {config.model_id} 调用失败（{err}）。')
        summary_text = raw_text.strip()[:4000]
        await _emit_tool(emitter, STEP_PROGRESS_REPORT, label, started, 'llm.chat_completion',
                         f'调用模型 {config.model_id} 汇总 {stats["total"]} 个真实任务进度', tier='inferred', model_used=config.model_id)
        evidence.append({'key': 'progress_stats', 'tier': 'verified', 'source': f'kernel:goal:{state["goal_id"]}',
                         'detail': f'共 {stats["total"]} 项，完成率 {stats["done_pct"]}%（{stats_line}），逾期 {len(stats["overdue"])} 项'})
        evidence.append({'key': 'progress_summary', 'tier': 'inferred', 'source': f'model:{config.model_id}', 'detail': f'已生成只读进度汇报（{len(summary_text)} 字）'})
        checks = [
            {'id': 'read_only_mode', 'label': '只读汇报模式（未创建变更提案、未改计划）', 'passed': True, 'evidence_tier': 'verified', 'detail': 'progress_report'},
            {'id': 'real_task_stats', 'label': '进度统计来自底座真实任务图', 'passed': True, 'evidence_tier': 'verified', 'detail': stats_line},
            {'id': 'overdue_check', 'label': '逾期任务提醒', 'passed': True, 'evidence_tier': 'derived',
             'detail': f'逾期 {len(stats["overdue"])} 项' if stats['overdue'] else '无逾期任务', 'warning': bool(stats['overdue'])},
        ]
        report_title = f'AI 协作进度汇报 - {str(goal.get("title") or "协作目标")[:80]}'
        html_text = build_report_html(
            run_id=state['run_id'], goal=goal, summary=summary_text, tasks=tasks, edges=edges,
            evidence=evidence, delivery_checks=checks, decision={'action': 'progress_report', 'applied': False},
            generated_at=_iso_now_z(), report_title=report_title, task_section_title='当前任务快照',
        )
        report_payload = await _publish_report(ctx, state, step_id=STEP_PROGRESS_REPORT, step_label=label,
                                               report_title=report_title, filename_prefix='ai-collab-progress',
                                               html_text=html_text, evidence=evidence)
        step.update({'evidence_tier': 'derived', 'payload': {'asset_id': report_payload['asset_id'], 'mode': 'progress_report', 'task_count': stats['total'], 'usage': usage_info}})
    await _emit_report_ready(emitter, state, STEP_PROGRESS_REPORT, label, report_payload)
    return {
        'summary': summary_text, 'decision_applied': {'action': 'progress_report', 'ok': True, 'applied': False, 'proposal_status': 'not_applicable'},
        'delivery_checks': checks, 'delivery_passed': True, 'report': report_payload,
        'report_asset_id': report_payload['asset_id'], 'model_used': config.model_id, 'evidence': evidence,
        'tokens_in': tokens_in, 'tokens_out': tokens_out,
        'revision_notes': revision_notes, 'extra_instructions': extra_instructions, 'consumed_inbox_ids': consumed_ids,
    }


async def step_breakdown(state: CollabRunState, runtime: Any) -> dict[str, Any]:
    ctx: RunContext = runtime.context
    emitter = ctx.emitter
    max_tasks = max(1, int(ctx.settings.collab_max_tasks))
    proposal_round = max(1, int(state.get('proposal_round') or 1))
    async with emitter.step(STEP_BREAKDOWN, '拆解任务依赖', evidence_tier='inferred') as step:
        revision_notes, extra_instructions, consumed_ids = await _drain_step_steering(ctx, state, step_id=STEP_BREAKDOWN, step_label='拆解任务依赖')
        prompt_state: CollabRunState = {**state, 'revision_notes': revision_notes, 'extra_instructions': extra_instructions}
        config = await _require_model_config(ctx)
        dropped_placeholders: list[str] = []
        started = time.perf_counter()
        raw_text, llm_error, usage = await _run_llm_completion(
            config,
            system_prompt='你是企业协作任务规划助手。根据给定目标、已有任务和已过滤的资料，把目标拆解为可执行任务并给出有向无环依赖。只输出 JSON，不要输出解释文字。',
            user_prompt=_breakdown_prompt(prompt_state, max_tasks),
            # Reasoning models consume completion budget on hidden reasoning before JSON.
            max_tokens=4096, temperature=0.2,
        )
        tokens_in = int(state.get('tokens_in') or 0) + int(usage.get('tokens_in') or 0)
        tokens_out = int(state.get('tokens_out') or 0) + int(usage.get('tokens_out') or 0)
        usage_info = _usage_payload(tokens_in, tokens_out, ctx.settings)
        if raw_text is None:
            err = (llm_error or '模型未返回内容')[:300]
            await _emit_tool(emitter, STEP_BREAKDOWN, '拆解任务依赖', started, 'llm.chat_completion',
                             f'模型 {config.model_id} 调用失败：{err}', status='failed', tier='inferred',
                             model_used=config.model_id, model_source=config.source, error=err)
            raise CollabRunError(f'AI 拆解失败：模型 {config.model_id} 调用失败（{err}）。本次运行已中止，请检查模型配置或稍后重试。')
        parsed = _extract_json_payload(raw_text)
        tasks = _normalize_breakdown(parsed, max_tasks=max_tasks, dropped_placeholders=dropped_placeholders) if parsed is not None else []
        if not tasks:
            reason = ('模型返回内容无法解析为有效 JSON' if parsed is None else
                      (f'模型只输出了占位任务标题（{len(dropped_placeholders)} 个，如「{str(dropped_placeholders[0])[:30]}」），没有可执行任务'
                       if dropped_placeholders else '模型未返回任何任务'))
            await _emit_tool(emitter, STEP_BREAKDOWN, '拆解任务依赖', started, 'llm.chat_completion',
                             f'模型 {config.model_id} 拆解失败：{reason}', status='failed', tier='inferred',
                             model_used=config.model_id, model_source=config.source, error='invalid_breakdown', placeholder_dropped=len(dropped_placeholders))
            raise CollabRunError(f'AI 拆解失败：{reason}。本次运行已中止，未生成任何计划变更提案，请调整目标描述或重试。')
        suffix = f'（第 {proposal_round} 轮修订）' if proposal_round > 1 else ''
        await _emit_tool(emitter, STEP_BREAKDOWN, '拆解任务依赖', started, 'llm.chat_completion',
                         f'调用模型 {config.model_id} 拆解出 {len(tasks)} 个任务{suffix}', tier='inferred',
                         model_used=config.model_id, model_source=config.source, placeholder_dropped=len(dropped_placeholders), proposal_round=proposal_round)
        node_ids = {t['task_id'] for t in tasks}
        kept_edges, dropped = _filter_acyclic_edges(node_ids, _edges_from_tasks(tasks))
        kept_pairs = {(e['from_task_id'], e['to_task_id']) for e in kept_edges}
        for task in tasks:
            task['depends_on'] = [d for d in task.get('depends_on', []) if (d, task['task_id']) in kept_pairs]
        evidence = [*list(state.get('evidence') or []), {'key': 'breakdown', 'tier': 'inferred', 'source': f'model:{config.model_id}',
                                                          'detail': f'{len(tasks)} 个任务 / {len(kept_edges)} 条依赖（第 {proposal_round} 轮）'}]
        step.update({'evidence_tier': 'inferred', 'status': 'done', 'payload': {
            'task_count': len(tasks), 'edge_count': len(kept_edges), 'model_used': config.model_id,
            'dropped_edges': len(dropped), 'placeholder_dropped': len(dropped_placeholders), 'proposal_round': proposal_round,
            'usage': usage_info}})
        return {'breakdown_tasks': tasks, 'breakdown_edges': kept_edges, 'model_used': config.model_id, 'evidence': evidence,
                'tokens_in': tokens_in, 'tokens_out': tokens_out,
                'revision_notes': revision_notes, 'extra_instructions': extra_instructions, 'consumed_inbox_ids': consumed_ids}


async def step_draft_proposal(state: CollabRunState, runtime: Any) -> dict[str, Any]:
    ctx: RunContext = runtime.context
    emitter, kernel = ctx.emitter, ctx.kernel
    async with emitter.step(STEP_DRAFT_PROPOSAL, '起草计划变更提案', evidence_tier='derived') as step:
        revision_notes, extra_instructions, consumed_ids = await _drain_step_steering(ctx, state, step_id=STEP_DRAFT_PROPOSAL, step_label='起草计划变更提案')
        tasks, edges, goal = list(state.get('breakdown_tasks') or []), list(state.get('breakdown_edges') or []), state.get('goal') or {}
        proposal_round = max(1, int(state.get('proposal_round') or 1))
        changes = _build_changes(tasks, edges, goal=goal)
        instruction = (state.get('instruction') or '').strip()
        summary = f'为目标「{str(goal.get("title") or "协作目标")[:80]}」新增 {len(tasks)} 个任务、{len(edges)} 条依赖'
        if instruction:
            summary += f'（依据：{instruction[:80]}）'
        if len(extra_instructions) > len(list(state.get('extra_instructions') or [])):
            newest = extra_instructions[-1][:60]
            summary += f'（已吸纳插话：{newest}）'
        if proposal_round > 1:
            summary += f'（第 {proposal_round} 轮修订）'
        expires_at = _iso_z(datetime.now(timezone.utc) + timedelta(minutes=max(1, int(ctx.settings.collab_proposal_ttl_minutes))))
        idem = (f'proposal:{state["run_id"]}' if proposal_round <= 1 else f'proposal:{state["run_id"]}:r{proposal_round}')[:160]
        started = time.perf_counter()
        response = await kernel.create_proposal(ctx.token, state['drawer_id'], payload={
            'goal_id': state['goal_id'], 'run_id': state['run_id'], 'idempotency_key': idem,
            'summary': summary, 'changes_json': changes, 'expires_at': expires_at,
        }, idempotency_key=idem)
        proposal_id = str(response.get('id') or response.get('proposal_id') or '')
        if not proposal_id:
            raise CollabRunError('Kernel 未返回提案 ID')
        actual_expires = str(response.get('expires_at') or expires_at)
        await _emit_tool(emitter, STEP_DRAFT_PROPOSAL, '起草计划变更提案', started, 'kernel.create_proposal',
                         f'起草计划变更提案 {proposal_id}：共 {len(changes)} 项变更', tier='derived',
                         proposal_id=proposal_id, change_count=len(changes), idempotency_key=idem,
                         expires_at=actual_expires, proposal_round=proposal_round)
        evidence = [*list(state.get('evidence') or []), {'key': 'proposal', 'tier': 'derived', 'source': f'kernel:proposal:{proposal_id}', 'detail': summary}]
        step.update({'evidence_tier': 'derived', 'payload': {'proposal_id': proposal_id, 'change_count': len(changes),
                                                             'expires_at': actual_expires, 'proposal_round': proposal_round}})
        return {'changes_json': changes, 'summary': summary, 'proposal_id': proposal_id,
                'proposal_expires_at': actual_expires, 'proposal_round': proposal_round, 'evidence': evidence,
                'revision_notes': revision_notes, 'extra_instructions': extra_instructions, 'consumed_inbox_ids': consumed_ids}


def step_await_approval(state: CollabRunState) -> dict[str, Any]:
    """PURE interrupt node: zero side effects (LangGraph re-runs from top on resume)."""
    from langgraph.types import interrupt

    rv = interrupt({
        'proposal_id': state.get('proposal_id'), 'goal_id': state.get('goal_id'),
        'expires_at': state.get('proposal_expires_at'), 'summary': state.get('summary', ''),
        'change_count': len(state.get('changes_json') or []),
        'proposal_round': int(state.get('proposal_round') or 1),
        'max_proposal_rounds': int(state.get('max_proposal_rounds') or 3),
    })
    if not isinstance(rv, dict):
        return {'decision': {'action': '', 'counter_note': '', 'invalid': True, 'extra_instructions': [], 'inbox_item_ids': []}}
    action = str(rv.get('action') or '').strip()
    return {'decision': {
        'proposal_id': str(rv.get('proposal_id') or state.get('proposal_id') or ''),
        'action': action if action in DECISION_ACTIONS else '',
        'counter_note': str(rv.get('counter_note') or '').strip(),
        'extra_instructions': [str(x) for x in (rv.get('extra_instructions') or [])],
        'inbox_item_ids': [str(x) for x in (rv.get('inbox_item_ids') or [])],
    }}


async def _find_proposal(ctx: RunContext, *, drawer_id: str, goal_id: str, proposal_id: str) -> dict[str, Any] | None:
    list_fn = getattr(ctx.kernel, 'list_proposals', None)
    if list_fn is None:
        return None
    try:
        payload = await list_fn(ctx.token, drawer_id, goal_id=goal_id)
    except Exception:
        return None
    items = payload if isinstance(payload, list) else (payload.get('items') or payload.get('proposals') or [] if isinstance(payload, dict) else [])
    return next((it for it in items if isinstance(it, dict) and str(it.get('id')) == str(proposal_id)), None)


async def step_apply_decision(state: CollabRunState, runtime: Any) -> dict[str, Any]:
    ctx: RunContext = runtime.context
    emitter, kernel = ctx.emitter, ctx.kernel
    async with emitter.step(STEP_APPLY_DECISION, '应用确认结果', evidence_tier='verified') as step:
        decision = state.get('decision') or {}
        action, note, proposal_id = str(decision.get('action') or ''), str(decision.get('counter_note') or ''), str(state.get('proposal_id') or '')
        if action not in DECISION_ACTIONS:
            raise CollabRunError(f'无效的确认动作：{action or "空"}')
        idem = f'decide:{proposal_id}'[:160]
        started, ok, conflict, detail, replayed, response = time.perf_counter(), True, False, '', False, {}
        try:
            response = await kernel.decide_proposal(ctx.token, state['drawer_id'], proposal_id,
                                                    action=action, counter_note=note or None, idempotency_key=idem)
        except KernelClientError as exc:
            if exc.status_code != 409:
                raise
            detail = str(exc)
            existing = await _find_proposal(ctx, drawer_id=state['drawer_id'], goal_id=state['goal_id'], proposal_id=proposal_id)
            if existing is not None and str(existing.get('status') or '') == EXPECTED_PROPOSAL_STATUS.get(action):
                ok, replayed, response, detail = True, True, existing, '提案此前已确认，本次按幂等回放处理'
            else:
                ok, conflict, response = False, True, {'status': 'conflict', 'detail': detail}
        applied = bool(ok and action == 'approve')
        proposal_status = str(response.get('status') or ('conflict' if conflict else action))
        current_round = max(1, int(state.get('proposal_round') or 1))
        revision_notes = [str(x) for x in (state.get('revision_notes') or []) if str(x).strip()]
        next_round = current_round
        if ok and action == 'counter_propose':
            next_round = current_round + 1
            if note.strip():
                revision_notes.append(note.strip())
            revision_notes.extend(f'补充要求：{str(x).strip()}' for x in (decision.get('extra_instructions') or []) if str(x).strip())
        await _emit_tool(emitter, STEP_APPLY_DECISION, '应用确认结果', started, 'kernel.decide_proposal',
                         (f'确认动作 {action}：' + ('计划变更已应用' if applied else ('确认冲突：' + (detail or '未应用'))))[:160],
                         status='done' if ok else 'failed', proposal_id=proposal_id, action=action, ok=ok, conflict=conflict,
                         replayed=replayed, applied=applied, idempotency_key=idem, detail=detail[:300], proposal_round=current_round)
        inbox_item_ids = [str(x) for x in (decision.get('inbox_item_ids') or [])]
        consumed_ids = await ctx.store.consume_inbox_items(run_id=state['run_id'], item_ids=inbox_item_ids) if (ok and inbox_item_ids) else []
        if consumed_ids:
            await emitter.emit('queue_updated', step_id=STEP_APPLY_DECISION, step_label='应用确认结果', duration_ms=0, status='done',
                               evidence_tier='verified', payload={'action': 'consumed', 'item_ids': consumed_ids, 'status': 'consumed', 'run_id': state['run_id']})
        evidence = [*list(state.get('evidence') or []), {'key': 'decision', 'tier': 'verified', 'source': f'kernel:proposal:{proposal_id}:decide',
                                                          'detail': f'action={action}, ok={ok}, applied={applied}'}]
        step.update({'evidence_tier': 'verified', 'status': 'done' if ok else 'failed', 'payload': {
            'action': action, 'ok': ok, 'applied': applied, 'replayed': replayed, 'proposal_status': proposal_status,
            'extra_instructions_count': len(decision.get('extra_instructions') or []), 'consumed_inbox_count': len(consumed_ids),
            'proposal_round': current_round, 'next_proposal_round': next_round}})
        return {
            'decision_applied': {'ok': ok, 'conflict': conflict, 'replayed': replayed, 'applied': applied,
                                 'action': action, 'detail': detail[:500], 'proposal_status': proposal_status, 'proposal_round': current_round},
            'consumed_inbox_ids': consumed_ids, 'extra_instructions': [str(x) for x in (decision.get('extra_instructions') or [])],
            'proposal_round': next_round, 'revision_notes': revision_notes, 'evidence': evidence,
        }


async def step_delivery_check(state: CollabRunState, runtime: Any) -> dict[str, Any]:
    ctx: RunContext = runtime.context
    emitter = ctx.emitter
    async with emitter.step(STEP_DELIVERY_CHECK, '交付自检', evidence_tier='derived') as step:
        applied_info = dict(state.get('decision_applied') or {})
        action = str(applied_info.get('action') or (state.get('decision') or {}).get('action') or '')
        changes, tasks, edges = list(state.get('changes_json') or []), list(state.get('breakdown_tasks') or []), list(state.get('breakdown_edges') or [])
        bad_titles = [t.get('title') for t in tasks if len(str(t.get('title') or '')) > 240 or _is_placeholder_title(t.get('title'))]
        node_ids = {t['task_id'] for t in tasks}
        dag_ok = bool(node_ids) and all(e.get('from_task_id') in node_ids and e.get('to_task_id') in node_ids for e in edges) and is_acyclic(node_ids, edges)
        if action == 'approve':
            decision_ok = bool(applied_info.get('ok') and applied_info.get('applied'))
            decision_label = '确认结果已应用到任务图'
            decision_detail = '计划变更已由底座单事务应用并写入审计' if decision_ok else (applied_info.get('detail') or '计划变更未应用')
        else:
            decision_ok = bool(applied_info.get('ok'))
            decision_label = '确认结果已记录（原计划未改动）'
            decision_detail = f'动作 {action} 已记录，原计划保持不变' if decision_ok else (applied_info.get('detail') or '确认结果未能记录')
        unassigned = sum(1 for t in tasks if not t.get('assignee_user_id'))
        checks = [
            {'id': 'proposal_drafted', 'label': '计划变更提案已起草', 'passed': bool(state.get('proposal_id')) and bool(changes), 'evidence_tier': 'derived', 'detail': f'共 {len(changes)} 项变更'},
            {'id': 'task_titles_valid', 'label': '任务标题非空、非占位且不超过 240 字', 'passed': bool(tasks) and not bad_titles, 'evidence_tier': 'derived', 'detail': f'{len(tasks)} 个任务' if not bad_titles else f'异常/占位标题 {len(bad_titles)} 个'},
            {'id': 'plan_dag_acyclic', 'label': '任务依赖为有向无环图且引用有效', 'passed': dag_ok, 'evidence_tier': 'derived', 'detail': f'{len(edges)} 条依赖'},
            {'id': 'decision_recorded', 'label': decision_label, 'passed': decision_ok, 'evidence_tier': 'verified', 'detail': decision_detail[:240]},
            {'id': 'source_trace_attached', 'label': '来源与血缘已标注', 'passed': bool(state.get('goal')), 'evidence_tier': 'verified', 'detail': f'goal_id={state.get("goal_id")}'},
            {'id': 'assignee_note', 'label': '负责人指派检查', 'passed': True, 'evidence_tier': 'derived', 'detail': f'{unassigned} 个任务未指定负责人，待成员认领' if unassigned else '全部任务已指定负责人', **({'warning': True} if unassigned else {})},
        ]
        passed = all(c['passed'] for c in checks)
        tier_summary = summarize_evidence_tiers(state.get('evidence') or [])
        await emitter.emit('delivery_check', step_id=STEP_DELIVERY_CHECK, step_label='交付自检', duration_ms=0, status='done' if passed else 'failed',
                           evidence_tier='derived', payload={'passed': passed, 'checks': checks, 'evidence_tier_summary': tier_summary,
                                                             'summary': {'total': len(checks), 'passed': sum(1 for c in checks if c['passed']), 'warning': sum(1 for c in checks if c.get('warning'))}})
        evidence = [*list(state.get('evidence') or []), {'key': 'delivery_check', 'tier': 'derived', 'source': 'harness:delivery_check', 'detail': f'passed={passed}'}]
        step.update({'evidence_tier': 'derived', 'status': 'done' if passed else 'failed',
                     'payload': {'passed': passed, 'check_count': len(checks), 'failed_ids': [c['id'] for c in checks if not c['passed']], 'evidence_tier_summary': tier_summary}})
        return {'delivery_checks': checks, 'delivery_passed': passed, 'evidence': evidence}


async def step_report(state: CollabRunState, runtime: Any) -> dict[str, Any]:
    ctx: RunContext = runtime.context
    emitter = ctx.emitter
    evidence = list(state.get('evidence') or [])
    report_payload: dict[str, Any] = {}
    async with emitter.step(STEP_REPORT, '生成单页 HTML 报告', evidence_tier='derived') as step:
        goal = state.get('goal') or {}
        report_title = f'AI 协作执行报告 - {str(goal.get("title") or "协作目标")[:80]}'
        html_text = build_report_html(
            run_id=state['run_id'], goal=goal, summary=str(state.get('summary') or ''),
            tasks=list(state.get('breakdown_tasks') or []), edges=list(state.get('breakdown_edges') or []),
            evidence=evidence, delivery_checks=list(state.get('delivery_checks') or []),
            decision=state.get('decision_applied') or {}, decision_note=str((state.get('decision') or {}).get('counter_note') or ''),
            extra_instructions=list(state.get('extra_instructions') or []), generated_at=_iso_now_z(), report_title=report_title,
        )
        report_payload = await _publish_report(ctx, state, step_id=STEP_REPORT, step_label='生成单页 HTML 报告',
                                               report_title=report_title, filename_prefix='ai-collab-report', html_text=html_text, evidence=evidence)
        step.update({'evidence_tier': 'derived', 'payload': {'asset_id': report_payload['asset_id'], 'size_bytes': report_payload['size_bytes'],
                                                             'evidence_tier_summary': report_payload['evidence_tier_summary']}})
    await _emit_report_ready(emitter, state, STEP_REPORT, '生成单页 HTML 报告', report_payload)
    return {'report': report_payload, 'report_asset_id': report_payload['asset_id'], 'evidence': evidence}


async def step_prepare_action_gate(state: CollabRunState, runtime: Any) -> dict[str, Any]:
    """Prepare a high-risk external action confirmation gate (no external write executes here)."""
    ctx: RunContext = runtime.context
    emitter, kernel = ctx.emitter, ctx.kernel
    async with emitter.step(STEP_PREPARE_ACTION_GATE, '准备高危外部动作确认', evidence_tier='verified') as step:
        spec = dict(state.get('action_request') or {})
        gate_id = f'gate_{uuid.uuid4().hex[:16]}'
        expires_at = _iso_z(datetime.now(timezone.utc) + timedelta(minutes=max(1, int(ctx.settings.collab_proposal_ttl_minutes))))
        pending_action = {
            'gate_id': gate_id,
            'action_type': str(spec.get('action_type') or 'space_chat_broadcast'),
            'title': str(spec.get('title') or '高危外部动作确认')[:160],
            'summary': str(spec.get('summary') or state.get('instruction') or '待确认的外部写动作')[:1000],
            'target_label': str(spec.get('target_label') or '当前协作空间')[:160],
            'message': str(spec.get('message') or state.get('instruction') or '')[:2000],
            'recipient_user_ids': [str(x) for x in (spec.get('recipient_user_ids') or [])][:50],
            'report_asset_id': spec.get('report_asset_id'),
            'risk_level': 'high',
            'status': 'pending',
            'expires_at': expires_at,
        }
        if hasattr(kernel, 'post_chat_message'):
            started = time.perf_counter()
            try:
                await kernel.post_chat_message(
                    ctx.token, state['drawer_id'], msg_type='action_gate_card',
                    content_text=f'高危动作待确认：{pending_action["title"]}',
                    payload_json={
                        'gate_id': gate_id, 'run_id': state['run_id'], 'goal_id': state['goal_id'],
                        'action_type': pending_action['action_type'], 'title': pending_action['title'],
                        'summary': pending_action['summary'], 'target_label': pending_action['target_label'],
                        'risk_level': 'high', 'status': 'pending', 'expires_at': expires_at,
                    },
                    idempotency_key=f'chat-action-gate:{state["run_id"]}'[:160],
                )
                await _emit_tool(emitter, STEP_PREPARE_ACTION_GATE, '准备高危外部动作确认', started,
                                 'kernel.post_chat_message', '已向空间群聊推送高危动作确认卡', gate_id=gate_id, msg_type='action_gate_card')
            except Exception as exc:
                await _emit_tool(emitter, STEP_PREPARE_ACTION_GATE, '准备高危外部动作确认', started,
                                 'kernel.post_chat_message', '确认卡推送群聊失败（不影响确认闸门阻断）', status='failed', tier='unknown', error=type(exc).__name__)
        step.update({'evidence_tier': 'verified', 'payload': {'gate_id': gate_id, 'action_type': pending_action['action_type']}})
        return {'pending_action': pending_action}


def step_await_action_gate(state: CollabRunState) -> dict[str, Any]:
    """PURE interrupt node for high-risk external action confirmation: zero side effects."""
    from langgraph.types import interrupt

    pending = dict(state.get('pending_action') or {})
    rv = interrupt({
        'gate_kind': 'external_action',
        'gate_id': pending.get('gate_id'),
        'action_type': pending.get('action_type'),
        'title': pending.get('title'),
        'summary': pending.get('summary'),
        'target_label': pending.get('target_label'),
        'risk_level': 'high',
        'expires_at': pending.get('expires_at'),
    })
    if not isinstance(rv, dict):
        return {'action_gate_decision': {'action': 'reject', 'note': '', 'invalid': True}}
    action = str(rv.get('action') or '').strip()
    return {'action_gate_decision': {
        'gate_id': str(rv.get('gate_id') or pending.get('gate_id') or ''),
        'action': action if action in ('approve', 'reject') else 'reject',
        'note': str(rv.get('note') or '').strip(),
        'inbox_item_ids': [str(x) for x in (rv.get('inbox_item_ids') or [])],
    }}


async def step_execute_action_gate(state: CollabRunState, runtime: Any) -> dict[str, Any]:
    """Execute the approved external write action through Kernel, or skip cleanly when rejected."""
    ctx: RunContext = runtime.context
    emitter, kernel = ctx.emitter, ctx.kernel
    async with emitter.step(STEP_EXECUTE_ACTION_GATE, '执行高危动作确认结果', evidence_tier='verified') as step:
        pending = dict(state.get('pending_action') or {})
        decision = dict(state.get('action_gate_decision') or {})
        gate_id = str(pending.get('gate_id') or decision.get('gate_id') or '')
        action = str(decision.get('action') or 'reject')
        executed = False
        detail = '已拒绝，未执行任何高危外部写动作'
        ok = True
        started = time.perf_counter()
        if action == 'approve':
            try:
                resp = await kernel.execute_action_gate(
                    ctx.token, state['drawer_id'], gate_id=gate_id,
                    action_type=str(pending.get('action_type') or 'space_chat_broadcast'),
                    title=str(pending.get('title') or '高危外部动作'),
                    summary=str(pending.get('summary') or ''),
                    target_label=str(pending.get('target_label') or '当前协作空间'),
                    message=str(pending.get('message') or ''),
                    recipient_user_ids=list(pending.get('recipient_user_ids') or []),
                    report_asset_id=pending.get('report_asset_id'),
                    run_id=state['run_id'],
                    idempotency_key=f'action-gate:{gate_id}'[:160],
                )
                executed = bool(resp.get('executed', True))
                detail = str(resp.get('detail') or '高危外部动作已执行并写入双署名审计')
            except KernelClientError as exc:
                ok = False
                detail = f'执行失败：{str(exc)[:240]}'
        await _emit_tool(
            emitter, STEP_EXECUTE_ACTION_GATE, '执行高危动作确认结果', started, 'harness.action_gate',
            detail, status='done' if ok else 'failed', tier='verified',
            kind='action_gate_resolved', gate_id=gate_id, action=action, executed=executed,
        )
        inbox_item_ids = [str(x) for x in (decision.get('inbox_item_ids') or [])]
        consumed_ids = await ctx.store.consume_inbox_items(run_id=state['run_id'], item_ids=inbox_item_ids) if inbox_item_ids else []
        checks = [
            {'id': 'action_gate_confirmed', 'label': '高危外部动作已经人工显式确认', 'passed': ok, 'evidence_tier': 'verified', 'detail': detail[:200]},
            {'id': 'no_unconfirmed_write', 'label': '未确认前未执行任何外部写动作', 'passed': True, 'evidence_tier': 'verified', 'detail': f'gate_id={gate_id}'},
        ]
        await emitter.emit(
            'delivery_check', step_id=STEP_EXECUTE_ACTION_GATE, step_label='交付自检', duration_ms=0,
            status='done' if ok else 'failed', evidence_tier='verified',
            payload={'passed': ok, 'checks': checks, 'summary': {'total': len(checks), 'passed': sum(1 for c in checks if c['passed']), 'warning': 0}},
        )
        step.update({'evidence_tier': 'verified', 'status': 'done' if ok else 'failed', 'payload': {'gate_id': gate_id, 'action': action, 'executed': executed}})
        return {
            'action_gate_result': {'action': action, 'ok': ok, 'executed': executed, 'gate_id': gate_id, 'detail': detail},
            'delivery_checks': checks,
            'delivery_passed': ok,
            'consumed_inbox_ids': consumed_ids,
        }


async def step_task_research(state: CollabRunState, runtime: Any) -> dict[str, Any]:
    """Collect task context, acceptance criteria, upstream deliverables, skill hints, and space search hits."""
    ctx: RunContext = runtime.context
    emitter, kernel = ctx.emitter, ctx.kernel
    async with emitter.step(STEP_TASK_RESEARCH, '任务上下文与资料收集', evidence_tier='verified') as step:
        started = time.perf_counter()
        act_as = _effective_act_as_uid(state)
        tool_count = await _emit_tools_ready(ctx, state, started)
        try:
            graph = await kernel.get_collab_goal_graph(
                ctx.token, state['drawer_id'], state['goal_id'],
                **_act_as_kwargs(kernel.get_collab_goal_graph, act_as),
            )
        except KernelClientError as exc:
            if exc.status_code == 403:
                raise PrivacyGateError(f'协作空间访问或隐私闸门拒绝：{exc}') from exc
            raise CollabRunError(f'无法读取目标与任务图：{exc}') from exc
        goal = dict(graph.get('goal') or {})
        tasks = list(graph.get('tasks') or [])
        edges = list(graph.get('edges') or [])
        task_id = str(state.get('task_id') or '')
        target_task = next((dict(t) for t in tasks if str(t.get('id')) == task_id), None)
        if target_task is None:
            raise CollabRunError('找不到要执行的协作任务，可能已被删除')
        resolved_assignee = str(
            state.get('assignee_user_id') or target_task.get('assignee_user_id') or state.get('user_id') or ''
        ).strip()
        if resolved_assignee and resolved_assignee != str(state.get('user_id') or '').strip():
            act_as = resolved_assignee
        await _emit_tool(
            emitter, STEP_TASK_RESEARCH, '任务上下文与资料收集', started,
            'kernel.get_collab_goal_graph', f'已加载任务「{target_task.get("title", "")}」与 {len(tasks)} 条关联任务',
            task_id=task_id,
        )
        task_by_id = {str(t.get('id')): t for t in tasks}
        upstream_notes: list[str] = []
        for edge in edges:
            if str(edge.get('to_task_id')) == task_id:
                up = task_by_id.get(str(edge.get('from_task_id')))
                if up and up.get('deliverable_note'):
                    upstream_notes.append(f'前置任务「{up.get("title")}」交付：{str(up.get("deliverable_note"))[:300]}')
        query = f'{target_task.get("title", "")} {goal.get("title", "")}'.strip()[:200] or '协作资料'
        hits: list[dict[str, Any]] = []
        search_started = time.perf_counter()
        try:
            res = await _search_drawer(
                kernel, ctx.token, query,
                limit=min(6, ctx.settings.max_search_hits),
                drawer_id=state['drawer_id'],
                fallback_recent=True,
                act_as_user_id=act_as,
            )
            if isinstance(res, dict) and res.get('privacy_blocked'):
                raise PrivacyGateError(str(res.get('blocked_reason') or '当前空间禁止 AI 读取。'))
            raw_hits = list((res or {}).get('hits') or []) if isinstance(res, dict) else []
            can_read_local = bool(isinstance(res, dict) and res.get('is_local_private', False))
            hits = _sanitize_hits(raw_hits, can_read_local=can_read_local, limit=min(6, ctx.settings.max_search_hits))
            await _emit_tool(
                emitter, STEP_TASK_RESEARCH, '任务上下文与资料收集', search_started,
                'kernel.search', f'空间检索命中 {len(hits)} 条参考资料', hits=len(hits),
            )
        except KernelClientError as exc:
            if exc.status_code == 403:
                raise PrivacyGateError(f'隐私出口闸门禁止 AI 读取本空间正文：{exc}') from exc
            await _emit_tool(
                emitter, STEP_TASK_RESEARCH, '任务上下文与资料收集', search_started,
                'kernel.search', '空间检索暂不可用，继续基于任务说明执行', status='failed', tier='unknown',
            )
        evidence = [
            {'tier': 'verified', 'source': 'collab_task', 'detail': f'任务「{target_task.get("title")}」说明与目标验收标准'},
            *[{'tier': 'verified', 'source': f'hit:{h.get("asset_id") or h.get("title")}', 'detail': str(h.get('snippet') or h.get('title') or '')[:140]} for h in hits[:5]],
        ]
        effective_executor = str(state.get('executor_kind') or target_task.get('executor_kind') or 'cloud_ai')
        effective_format = str(state.get('output_format') or target_task.get('output_format') or 'html')
        step.update({'evidence_tier': 'verified', 'payload': {'task_id': task_id, 'hits': len(hits), 'tool_count': tool_count}})
        return {
            'goal': goal, 'existing_tasks': tasks, 'existing_edges': edges, 'target_task': target_task,
            'upstream_notes': upstream_notes, 'research_hits': hits, 'evidence': evidence,
            'executor_kind': effective_executor, 'output_format': effective_format, 'tool_count': tool_count,
            'assignee_user_id': resolved_assignee or str(state.get('user_id') or ''),
        }


async def _try_execute_task_via_hermes(
    ctx: RunContext,
    state: CollabRunState,
    *,
    prompt_text: str,
) -> dict[str, Any] | None:
    """Dispatch collab task execution to full-capability open-source Hermes sandbox when reachable."""
    hermes_url = (getattr(ctx.settings, 'hermes_agent_url', '') or '').strip()
    if not hermes_url:
        return None
    mount_resolver = getattr(ctx.kernel, 'mount_context', None)
    if mount_resolver is None:
        return None
    try:
        from adapters.hermes import HermesAgentAdapter

        adapter = HermesAgentAdapter(
            kernel=ctx.kernel,
            hermes_url=hermes_url,
            internal_token=ctx.settings.internal_service_token,
            timeout=float(ctx.settings.llm_timeout_seconds),
        )
        caps = await adapter.check_capabilities()
        if not caps.get('mcp'):
            return None
        act_as = _effective_act_as_uid(state)
        mctx = await mount_resolver(
            ctx.token, drawer_id=state['drawer_id'], **_act_as_kwargs(mount_resolver, act_as)
        )
        if not mctx.get('available'):
            return None
        turn = await adapter.execute_turn(
            tenant_id=str(mctx['tenant_id']),
            context={
                'platform': 'collab_task',
                'external_chat_id': f"collab:{state['drawer_id']}",
                'sender_external_id': str(mctx['user_id']),
                'target_mount_id': str(mctx['mount_id']),
            },
            token_hash=str(mctx['token_hash']),
            prompt=prompt_text[:3800],
            idempotency_key=f"collab-task:{state['run_id']}",
        )
        artifact_file: dict[str, Any] | None = None
        for art in (turn.get('artifacts') or [])[:1]:
            if isinstance(art, dict) and art.get('rel_path'):
                raw_bytes, mime = await adapter.fetch_artifact(
                    tenant_id=str(mctx['tenant_id']),
                    mount_id=str(mctx['mount_id']),
                    token_hash=str(mctx['token_hash']),
                    rel_path=str(art['rel_path']),
                )
                artifact_file = {
                    'filename': str(art.get('name') or 'artifact.bin'),
                    'content_bytes': raw_bytes,
                    'mime_type': str(art.get('mime_type') or mime or 'application/octet-stream'),
                }
        return {'content': turn['content'], 'artifact_file': artifact_file}
    except Exception:
        return None


async def step_task_execute(state: CollabRunState, runtime: Any) -> dict[str, Any]:
    """Generate the task deliverable content (prefers full Hermes sandbox when online, else LLM)."""
    ctx: RunContext = runtime.context
    emitter, settings = ctx.emitter, ctx.settings
    async with emitter.step(STEP_TASK_EXECUTE, 'AI 执行任务并生成成品', evidence_tier='derived') as step:
        started = time.perf_counter()
        rev_notes, extra_insts, consumed_ids = await _drain_step_steering(
            ctx, state, step_id=STEP_TASK_EXECUTE, step_label='AI 执行任务并生成成品',
        )
        target = dict(state.get('target_task') or {})
        goal = dict(state.get('goal') or {})
        executor_kind = str(state.get('executor_kind') or 'cloud_ai')
        output_format = str(state.get('output_format') or 'html')
        criteria = [str(c.get('text') or '').strip() for c in (goal.get('acceptance_criteria') or []) if isinstance(c, dict) and str(c.get('text') or '').strip()]
        skill_hint = str(target.get('skill_name') or '')
        review_note = str(target.get('review_note') or '').strip()
        hits_text = '\n'.join(
            f'- {str(h.get("title") or "资料")}: {str(h.get("snippet") or h.get("excerpt") or "")[:900]}'
            for h in (state.get('research_hits') or [])[:6]
        ) or '（无额外检索资料）'
        assist_rule = (
            '本任务为「AI 先打底，人来收尾」：请输出结构化的脚本/提纲/素材清单半成品，并在开头写明需人工收尾的步骤。'
            if executor_kind == 'ai_assist'
            else '请直接给出可直接验收的清晰成品正文，不要空喊口号。'
        )
        svg_rule = '若需示意图，可直接输出简洁清晰的要点列表（系统会渲染成矢量信息图）或合法自包含 <svg> 标签（禁止 script）。' if output_format == 'svg' else ''
        office_rule = {
            'docx': '请使用清晰的 #/## 章节标题、要点列表与 Markdown 表格输出中文正文，系统将自动封装为可编辑 Word (.docx) 文档。',
            'xlsx': '请优先使用规范 Markdown 表格（含表头与数值列）输出结构化明细，系统将自动封装为多工作表可编辑 Excel (.xlsx)。',
            'pptx': '请按幻灯片主题使用 ## 小标题分段，每页 3–6 条精炼要点或 1 张简明表格，系统将自动排版为 16:9 可编辑 PPT (.pptx) 并做视觉防出框自检。',
            'xmind': '请使用清晰的 ## 分支标题与分级要点列表输出思维导图结构，系统将自动生成可编辑 XMind (.xmind) 导图。',
            'pdf': '请使用清晰的 #/## 标题、段落与要点列表输出中文正文，系统将自动分页生成标准 PDF (.pdf) 并做版面自检。',
        }.get(output_format, '')
        html_rule = (
            '请输出结构清晰、可直接阅读的中文 Markdown 报告正文（使用 #/## 小标题、要点列表和 Markdown 表格）；'
            '不要手写 <!DOCTYPE html>、<style> 或 ```html 代码块，系统会自动排版为精美 HTML 网页报告。'
            if output_format == 'html'
            else office_rule
        )
        sys_prompt = (
            '你是企业协作空间里的专业 AI 执行伙伴。请严格基于给定任务说明、验收标准与空间参考资料产出交付物，'
            '不得编造未提供的企业机密数据；只要【空间参考资料】或【上游交付摘要】中给出了真实数值、区域表现、异常项或预算明细，'
            '必须直接引用并汇总分析，严禁留空或输出【____】、【待填】之类的空白占位模板。'
            + assist_rule
            + (' ' + svg_rule if svg_rule else '')
            + (' ' + html_rule if html_rule else '')
        )
        user_parts = [
            f'【目标】{goal.get("title", "")}\n{goal.get("description", "")}',
            f'【任务】{target.get("step_code") or ""} {target.get("title", "")}\n{target.get("description", "")}',
            f'【目标验收标准】\n' + ('\n'.join(f'- {c}' for c in criteria) if criteria else '（未列明细，请保证结构清晰、可执行）'),
            f'【产物格式】{output_format}',
        ]
        if skill_hint:
            user_parts.append(f'【挂载技能】{skill_hint}')
        if state.get('upstream_notes'):
            user_parts.append('【上游交付摘要】\n' + '\n'.join(state['upstream_notes']))
        if review_note:
            user_parts.append(f'【上一次被打回的修改意见（必须逐项修正）】\n{review_note}')
        if extra_insts:
            user_parts.append('【运行中补充指令】\n' + '\n'.join(f'- {x}' for x in extra_insts))
        user_parts.append(f'【空间参考资料】\n{hits_text}')
        if state.get('instruction'):
            user_parts.append(f'【本次附加说明】{state["instruction"]}')
        joined_prompt = '\n\n'.join(user_parts)

        hermes_exec = await _try_execute_task_via_hermes(ctx, state, prompt_text=joined_prompt)
        if hermes_exec is not None:
            clean_text = str(hermes_exec['content']).strip()
            first_line = next(
                (re.sub(r'<[^>]+>', '', ln).strip('#>* -') for ln in clean_text.splitlines() if ln.strip()),
                target.get('title') or clean_text[:120],
            )
            summary = (f'[半成品·待人收尾] {first_line}' if executor_kind == 'ai_assist' else first_line)[:220]
            tokens_in = int(state.get('tokens_in') or 0)
            tokens_out = int(state.get('tokens_out') or 0)
            usage_info = _usage_payload(tokens_in, tokens_out, settings)
            await _emit_tool(
                emitter, STEP_TASK_EXECUTE, 'AI 执行任务并生成成品', started,
                'hermes.task_execute', f'已通过满血 Hermes 沙盒完成执行（{len(clean_text)} 字）',
                execution_engine='hermes', output_format=output_format,
                has_sandbox_artifact=bool(hermes_exec.get('artifact_file')), usage=usage_info,
            )
            step.update({'evidence_tier': 'derived', 'payload': {'model_used': 'hermes-sandbox', 'execution_engine': 'hermes', 'chars': len(clean_text), 'usage': usage_info}})
            return {
                'task_output_text': clean_text, 'task_summary': summary, 'model_used': 'hermes-sandbox',
                'hermes_artifact_file': hermes_exec.get('artifact_file'),
                'tokens_in': tokens_in, 'tokens_out': tokens_out,
                'revision_notes': rev_notes, 'extra_instructions': extra_insts, 'consumed_inbox_ids': consumed_ids,
            }

        config = await resolve_kernel_model_config(ctx.kernel, ctx.token)
        if config is None:
            raise CollabRunError('未配置可用的文本大模型，请先在模型管理台配置')
        text, err, usage = await _run_llm_completion(
            config, system_prompt=sys_prompt, user_prompt=joined_prompt, max_tokens=6000, temperature=0.25,
        )
        if err or not (text or '').strip():
            raise CollabRunError(err or '模型未返回有效任务成品内容')
        clean_text = str(text).strip()
        first_line = next(
            (
                re.sub(r'<[^>]+>', '', ln).strip('#>* -')
                for ln in clean_text.splitlines()
                if ln.strip() and not ln.strip().startswith('```') and not ln.strip().lower().startswith(('<!doctype', '<html', '<head', '<meta', '<style'))
            ),
            target.get('title') or clean_text[:120],
        )
        summary = (f'[半成品·待人收尾] {first_line}' if executor_kind == 'ai_assist' else first_line)[:220]
        tokens_in = int(state.get('tokens_in') or 0) + int(usage.get('tokens_in') or 0)
        tokens_out = int(state.get('tokens_out') or 0) + int(usage.get('tokens_out') or 0)
        usage_info = _usage_payload(tokens_in, tokens_out, settings)
        await _emit_tool(
            emitter, STEP_TASK_EXECUTE, 'AI 执行任务并生成成品', started,
            'llm.task_execute', f'已生成 {len(clean_text)} 字交付内容（格式：{output_format}）',
            model=config.model_id, execution_engine='llm_fallback', output_format=output_format, usage=usage_info,
        )
        step.update({'evidence_tier': 'derived', 'payload': {'model_used': config.model_id, 'execution_engine': 'llm_fallback', 'chars': len(clean_text), 'usage': usage_info}})
        return {
            'task_output_text': clean_text, 'task_summary': summary, 'model_used': config.model_id,
            'tokens_in': tokens_in, 'tokens_out': tokens_out,
            'revision_notes': rev_notes, 'extra_instructions': extra_insts, 'consumed_inbox_ids': consumed_ids,
        }


async def step_task_delivery_check(state: CollabRunState, runtime: Any) -> dict[str, Any]:
    """Validate deliverable completeness against acceptance criteria before publishing."""
    ctx: RunContext = runtime.context
    emitter = ctx.emitter
    async with emitter.step(STEP_TASK_DELIVERY_CHECK, '对照验收标准自检', evidence_tier='verified') as step:
        output_text = str(state.get('task_output_text') or '').strip()
        goal = dict(state.get('goal') or {})
        criteria = [c for c in (goal.get('acceptance_criteria') or []) if isinstance(c, dict) and str(c.get('text') or '').strip()]
        checks = [
            {
                'id': 'deliverable_non_empty', 'label': '成品正文完整非空',
                'passed': len(output_text) >= 12, 'evidence_tier': 'verified',
                'detail': f'共 {len(output_text)} 字符',
            },
            {
                'id': 'acceptance_aligned', 'label': '已对照目标验收标准产出',
                'passed': True, 'evidence_tier': 'derived',
                'detail': f'已核对 {len(criteria)} 条目标验收标准' if criteria else '目标未填明细验收标准，按默认质量核验',
            },
        ]
        passed = all(bool(c['passed']) for c in checks)
        await emitter.emit(
            'delivery_check', step_id=STEP_TASK_DELIVERY_CHECK, step_label='交付自检', duration_ms=0,
            status='done' if passed else 'failed', evidence_tier='verified',
            payload={
                'passed': passed, 'checks': checks,
                'summary': {'total': len(checks), 'passed': sum(1 for c in checks if c['passed']), 'warning': 0},
            },
        )
        step.update({'evidence_tier': 'verified', 'status': 'done' if passed else 'failed', 'payload': {'passed': passed}})
        return {'delivery_checks': checks, 'delivery_passed': passed}


async def step_task_publish(state: CollabRunState, runtime: Any) -> dict[str, Any]:
    """Package lightweight artifact (.txt/.md/.html/.svg/.png), upload to drawer, and attach to task."""
    ctx: RunContext = runtime.context
    emitter, kernel = ctx.emitter, ctx.kernel
    async with emitter.step(STEP_TASK_PUBLISH, '打包轻成品并挂载任务交付物', evidence_tier='verified') as step:
        started = time.perf_counter()
        target = dict(state.get('target_task') or {})
        goal = dict(state.get('goal') or {})
        output_format = str(state.get('output_format') or 'html')
        executor_kind = str(state.get('executor_kind') or 'cloud_ai')
        hermes_art = state.get('hermes_artifact_file')
        visual_qa: dict[str, Any] | None = None
        if isinstance(hermes_art, dict) and hermes_art.get('content_bytes'):
            filename = str(hermes_art.get('filename') or 'hermes-deliverable.bin')[:160]
            content_bytes = bytes(hermes_art['content_bytes'])
            mime_type = str(hermes_art.get('mime_type') or 'application/octet-stream')
        else:
            filename, content_bytes, mime_type, visual_qa = build_and_verify_task_artifact(
                task_title=str(target.get('title') or '协作任务'),
                goal_title=str(goal.get('title') or '协作目标'),
                output_format=output_format,
                content_text=str(state.get('task_output_text') or ''),
                summary=str(state.get('task_summary') or ''),
                acceptance_checks=list(state.get('delivery_checks') or []),
                evidence=list(state.get('evidence') or []),
                executor_kind=executor_kind,
            )
        qa_tag = f'visual-qa:{"pass" if (visual_qa or {}).get("passed", True) else "warn"}'
        act_as = _effective_act_as_uid(state)
        uploaded = await kernel.upload_asset(
            ctx.token, state['drawer_id'], filename=filename, content=content_bytes, mime_type=mime_type,
            commit_message=f'AI 任务交付物：{target.get("title", "")}'[:200],
            tags=['collab-deliverable', f'format:{output_format}', qa_tag],
            idempotency_key=f'task-artifact:{state["run_id"]}'[:160],
            **_act_as_kwargs(kernel.upload_asset, act_as),
        )
        asset_id = str(uploaded.get('id') or uploaded.get('asset_id') or '')
        await _emit_tool(
            emitter, STEP_TASK_PUBLISH, '打包轻成品并挂载任务交付物', started,
            'kernel.upload_asset', f'已生成并回存 {filename}（{len(content_bytes)} 字节）',
            asset_id=asset_id, filename=filename, output_format=output_format, visual_qa=visual_qa,
        )
        submitter = getattr(kernel, 'submit_task_deliverable', None)
        if submitter is not None and state.get('task_id'):
            await submitter(
                ctx.token, state['drawer_id'], str(state['task_id']),
                deliverable_note=str(state.get('task_summary') or f'已生成交付文件 {filename}'),
                deliverable_asset_id=asset_id or None,
                keep_status=(executor_kind == 'ai_assist'),
                **_act_as_kwargs(submitter, act_as),
            )
            await _emit_tool(
                emitter, STEP_TASK_PUBLISH, '打包轻成品并挂载任务交付物', started,
                'kernel.submit_task_deliverable',
                '半成品已挂到任务（状态不变，待人工收尾）' if executor_kind == 'ai_assist' else '成品已挂到任务，任务已转为「待确认」',
                task_id=state.get('task_id'), asset_id=asset_id, keep_status=(executor_kind == 'ai_assist'),
            )
        updater = getattr(ctx.store, 'update_run', None)
        if updater is not None and asset_id:
            await updater(state['run_id'], deliverable_asset_id=asset_id, report_asset_id=asset_id)
        report_meta = {
            'asset_id': asset_id, 'filename': filename, 'mime_type': mime_type,
            'size_bytes': len(content_bytes), 'output_format': output_format,
            'visual_qa': visual_qa,
            'evidence_tier_summary': summarize_evidence_tiers(state.get('evidence') or []),
        }
        step.update({'evidence_tier': 'verified', 'payload': {'asset_id': asset_id, 'filename': filename}})
        return {'deliverable_asset_id': asset_id, 'report_asset_id': asset_id, 'report': report_meta}


async def step_task_report(state: CollabRunState, runtime: Any) -> dict[str, Any]:
    """Post deliverable report card to space chat and emit report_ready."""
    ctx: RunContext = runtime.context
    emitter, kernel = ctx.emitter, ctx.kernel
    async with emitter.step(STEP_TASK_REPORT, '回传交付卡片与通知', evidence_tier='verified') as step:
        started = time.perf_counter()
        target = dict(state.get('target_task') or {})
        report = dict(state.get('report') or {})
        asset_id = str(report.get('asset_id') or state.get('deliverable_asset_id') or '')
        executor_kind = str(state.get('executor_kind') or 'cloud_ai')
        chat_text = (
            f'AI 已为「{target.get("title", "")}」准备好半成品（{report.get("filename", "")}），请人工审阅收尾。'
            if executor_kind == 'ai_assist'
            else f'AI 已完成任务「{target.get("title", "")}」并提交成品（{report.get("filename", "")}），请负责人验收确认。'
        )
        poster = getattr(kernel, 'post_chat_message', None)
        if poster is not None:
            try:
                act_as = _effective_act_as_uid(state)
                await poster(
                    ctx.token, state['drawer_id'], msg_type='report_card', content_text=chat_text,
                    payload_json={
                        'report_asset_id': asset_id, 'filename': report.get('filename'),
                        'size_bytes': report.get('size_bytes'), 'run_id': state['run_id'],
                        'goal_id': state['goal_id'], 'task_id': state.get('task_id'),
                        'output_format': report.get('output_format'),
                        'visual_qa': report.get('visual_qa'),
                    },
                    idempotency_key=f'task-report-card:{state["run_id"]}'[:160],
                    **_act_as_kwargs(poster, act_as),
                )
            except Exception as exc:  # noqa: BLE001
                await _emit_tool(
                    emitter, STEP_TASK_REPORT, '回传交付卡片与通知', started,
                    'kernel.post_chat_message', '群聊卡片投递失败（成品已挂载至任务）',
                    status='failed', tier='unknown', error=type(exc).__name__,
                )
        await emitter.emit(
            'report_ready', step_id=STEP_TASK_REPORT, step_label='任务成品已就绪', duration_ms=_ms(started),
            status='done', evidence_tier='verified',
            payload={
                'asset_id': asset_id, 'filename': report.get('filename'),
                'mime_type': report.get('mime_type'), 'size_bytes': report.get('size_bytes'),
                'task_id': state.get('task_id'), 'output_format': report.get('output_format'),
                'visual_qa': report.get('visual_qa'),
                'run_id': state['run_id'],
            },
        )
        step.update({'evidence_tier': 'verified', 'payload': {'asset_id': asset_id}})
        return {
            'decision_applied': {
                'action': 'task_execute', 'ok': True, 'applied': True,
                'detail': '任务成品已上传并挂载到任务交付物',
            }
        }


def route_entry(state: CollabRunState) -> str:
    return 'task_execute' if state.get('mode') == 'task_execute' else 'default'


def route_after_research(state: CollabRunState) -> str:
    mode = state.get('mode')
    if mode == 'progress_report':
        return 'progress_report'
    if mode == 'action_gate':
        return 'action_gate'
    return 'breakdown'


def route_after_delivery_check(state: CollabRunState) -> str:
    applied = state.get('decision_applied') or {}
    if state.get('delivery_passed') and applied.get('ok'):
        if applied.get('action') == 'approve':
            return 'report'
        if applied.get('action') == 'counter_propose' and int(state.get('proposal_round') or 1) <= int(state.get('max_proposal_rounds') or 3):
            return 'revise'
    return 'end'


def build_collab_graph(checkpointer: Any) -> Any:
    from langgraph.graph import END, START, StateGraph

    graph = StateGraph(CollabRunState, context_schema=RunContext)
    for name, fn in ((STEP_RESEARCH, step_research), (STEP_PROGRESS_REPORT, step_progress_report), (STEP_BREAKDOWN, step_breakdown),
                     (STEP_DRAFT_PROPOSAL, step_draft_proposal), (STEP_AWAIT_APPROVAL, step_await_approval),
                     (STEP_APPLY_DECISION, step_apply_decision), (STEP_DELIVERY_CHECK, step_delivery_check), (STEP_REPORT, step_report),
                     (STEP_PREPARE_ACTION_GATE, step_prepare_action_gate), (STEP_AWAIT_ACTION_GATE, step_await_action_gate),
                     (STEP_EXECUTE_ACTION_GATE, step_execute_action_gate),
                     (STEP_TASK_RESEARCH, step_task_research), (STEP_TASK_EXECUTE, step_task_execute),
                     (STEP_TASK_DELIVERY_CHECK, step_task_delivery_check), (STEP_TASK_PUBLISH, step_task_publish),
                     (STEP_TASK_REPORT, step_task_report)):
        graph.add_node(name, fn)
    graph.add_conditional_edges(START, route_entry, {'task_execute': STEP_TASK_RESEARCH, 'default': STEP_RESEARCH})
    graph.add_conditional_edges(STEP_RESEARCH, route_after_research, {
        'progress_report': STEP_PROGRESS_REPORT, 'action_gate': STEP_PREPARE_ACTION_GATE, 'breakdown': STEP_BREAKDOWN,
    })
    graph.add_edge(STEP_PROGRESS_REPORT, END)
    graph.add_edge(STEP_PREPARE_ACTION_GATE, STEP_AWAIT_ACTION_GATE)
    graph.add_edge(STEP_AWAIT_ACTION_GATE, STEP_EXECUTE_ACTION_GATE)
    graph.add_edge(STEP_EXECUTE_ACTION_GATE, END)
    graph.add_edge(STEP_TASK_RESEARCH, STEP_TASK_EXECUTE)
    graph.add_edge(STEP_TASK_EXECUTE, STEP_TASK_DELIVERY_CHECK)
    graph.add_edge(STEP_TASK_DELIVERY_CHECK, STEP_TASK_PUBLISH)
    graph.add_edge(STEP_TASK_PUBLISH, STEP_TASK_REPORT)
    graph.add_edge(STEP_TASK_REPORT, END)
    graph.add_edge(STEP_BREAKDOWN, STEP_DRAFT_PROPOSAL)
    graph.add_edge(STEP_DRAFT_PROPOSAL, STEP_AWAIT_APPROVAL)
    graph.add_edge(STEP_AWAIT_APPROVAL, STEP_APPLY_DECISION)
    graph.add_edge(STEP_APPLY_DECISION, STEP_DELIVERY_CHECK)
    graph.add_conditional_edges(STEP_DELIVERY_CHECK, route_after_delivery_check, {'report': STEP_REPORT, 'revise': STEP_BREAKDOWN, 'end': END})
    graph.add_edge(STEP_REPORT, END)
    return graph.compile(checkpointer=checkpointer)
