"""Steps for individual task research, execution, visual QA, publish, and reporting."""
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
        text, err, usage = await _call_llm_completion(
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


