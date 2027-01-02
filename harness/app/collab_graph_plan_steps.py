"""Steps for goal breakdown, progress reports, proposal approvals, and action gates."""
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
from app.collab_graph_helpers import *  # noqa: F401,F403
from app.collab_graph_helpers import (
    _act_as_kwargs,
    _breakdown_prompt,
    _build_changes,
    _clean_iso_datetime_or_none,
    _clean_step_code,
    _clean_uuid_or_none,
    _drain_step_steering,
    _edges_from_tasks,
    _effective_act_as_uid,
    _emit_report_ready,
    _emit_tool,
    _emit_tools_ready,
    _extract_json_payload,
    _filter_acyclic_edges,
    _is_placeholder_description,
    _is_placeholder_title,
    _iso_now_z,
    _iso_z,
    _ms,
    _norm_text,
    _normalize_breakdown,
    _progress_stats,
    _publish_report,
    _require_model_config,
    _sanitize_hits,
    _search_drawer,
    _usage_payload,
)

async def _call_llm_completion(*args: Any, **kwargs: Any):
    import app.collab_graph as _cg
    return await _cg._run_llm_completion(*args, **kwargs)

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
        raw_text, llm_error, usage = await _call_llm_completion(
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
        raw_text, llm_error, usage = await _call_llm_completion(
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


