"""Shared state types, constants, DAG/JSON helpers, and emitters for collab runs."""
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
    import app.collab_graph as _cg
    if _cg.complete_text is not _cg._DEFAULT_COMPLETE_TEXT:
        text, err = await _cg.complete_text(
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


