"""Run manager: launches/resumes the LangGraph collaboration flow and streams SSE events."""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, AsyncIterator

from app.collab_graph import (
    STEP_AWAIT_ACTION_GATE,
    STEP_AWAIT_APPROVAL,
    RunContext,
    build_collab_graph,
)
from app.config import HarnessSettings, get_harness_settings
from app.kernel_client import KernelClientError
from app.llm import estimate_cost_cents
from app.run_events import RunEmitter, RunEventBus
from app.run_store import ActiveRunConflictError

logger = logging.getLogger(__name__)

TERMINAL_RUN_STATUSES = ('completed', 'failed', 'cancelled')
ACTIVE_RUN_STATUSES = ('queued', 'running', 'awaiting_approval')


class RunNotFoundError(LookupError):
    pass


class RunConflictError(RuntimeError):
    pass


class RunValidationError(ValueError):
    pass


class RunPermissionError(PermissionError):
    """Caller is a member of the run's drawer but lacks the capability this operation needs."""


class RunUpstreamError(RuntimeError):
    """Kernel could not answer an authorization / proposal-state probe; surfaced as 503, never masked."""


def _parse_iso_utc(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        try:
            dt = datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _hosting_tier_for(permission_tier: str) -> str:
    if permission_tier == 'read_only':
        return 'cloud_readonly'
    if permission_tier == 'auto_write':
        return 'cloud_auto'
    return 'cloud_confirm'


def build_thread_id(drawer_id: str, goal_id: str, room_id: str | None, task_id: str | None = None) -> str:
    if task_id:
        return f'drawer:{drawer_id}:goal:{goal_id}:task:{task_id}'
    return f'drawer:{drawer_id}:goal:{goal_id}:room:{room_id or "none"}'


class RunManager:
    """Owns the compiled graph, background run tasks, SSE streams and inbox mutations."""

    def __init__(
        self,
        *,
        store: Any,
        kernel: Any,
        checkpointer: Any,
        settings: HarnessSettings | None = None,
        bus: RunEventBus | None = None,
    ) -> None:
        self.store = store
        self.kernel = kernel
        self.checkpointer = checkpointer
        self.settings = settings or get_harness_settings()
        self.bus = bus or RunEventBus()
        self.graph = build_collab_graph(checkpointer)
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._task_semaphore = asyncio.Semaphore(max(1, int(self.settings.max_concurrent_task_runs)))

    def rebuild_graph(self) -> Any:
        """Recompile the StateGraph against the same checkpointer (simulates a service restart)."""
        self.graph = build_collab_graph(self.checkpointer)
        return self.graph

    async def shutdown(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()

    # ------------------------------------------------------------- run lifecycle

    async def start_run(
        self, *, token: str, user_id: str, tenant_id: str, drawer_id: str,
        goal_id: str, room_id: str | None, prompt: str, mode: str = 'breakdown',
        permission_tier: str = 'ask_before_write', skill_ids: list[str] | None = None,
        action_request: dict[str, Any] | None = None, parent_run_id: str | None = None,
        task_id: str | None = None, assignee_user_id: str | None = None,
        executor_kind: str | None = None, output_format: str | None = None,
    ) -> dict[str, Any]:
        if mode == 'action_gate' and not action_request:
            raise RunValidationError('高危外部动作确认模式需要提供 action_request')
        if mode == 'task_execute' and not (task_id or '').strip():
            raise RunValidationError('任务执行模式需要提供 task_id')
        hosting_tier = _hosting_tier_for(permission_tier)
        clean_task_id = str(task_id).strip() if task_id else None
        thread_id = build_thread_id(drawer_id, goal_id, room_id, task_id=clean_task_id if mode == 'task_execute' else None)
        initial_status = 'queued' if mode == 'task_execute' else 'running'
        try:
            run = await self.store.create_run(
                thread_id=thread_id, user_id=user_id, tenant_id=tenant_id,
                drawer_id=drawer_id, goal_id=goal_id, room_id=room_id, prompt=prompt,
                mode=mode, hosting_tier=hosting_tier, parent_run_id=parent_run_id,
                task_id=clean_task_id, executor_kind=executor_kind, output_format=output_format,
                initial_status=initial_status,
            )
        except ActiveRunConflictError:
            await self._reconcile_blocking_run(token=token, drawer_id=drawer_id, goal_id=goal_id, thread_id=thread_id)
            try:
                run = await self.store.create_run(
                    thread_id=thread_id, user_id=user_id, tenant_id=tenant_id,
                    drawer_id=drawer_id, goal_id=goal_id, room_id=room_id, prompt=prompt,
                    mode=mode, hosting_tier=hosting_tier, parent_run_id=parent_run_id,
                    task_id=clean_task_id, executor_kind=executor_kind, output_format=output_format,
                    initial_status=initial_status,
                )
            except ActiveRunConflictError as exc2:
                msg = '该任务已有进行中的 AI 执行，请先等待或停止' if mode == 'task_execute' else '该目标已有进行中的协作运行，请先完成或等待其结束'
                raise RunConflictError(msg) from exc2
        actual_run_id = str(run.get('id') or '')
        if initial_status == 'queued':
            await self._emit_queue_event(run, {'action': 'task_queued', 'task_id': clean_task_id, 'run_id': actual_run_id})
        graph_input = {
            'run_id': actual_run_id, 'thread_id': thread_id, 'tenant_id': tenant_id, 'user_id': user_id,
            'assignee_user_id': (str(assignee_user_id).strip() if assignee_user_id else user_id),
            'drawer_id': drawer_id, 'goal_id': goal_id, 'room_id': room_id, 'mode': mode,
            'task_id': clean_task_id, 'executor_kind': executor_kind or 'cloud_ai', 'output_format': output_format or 'html',
            'target_task': {}, 'upstream_notes': [], 'task_output_text': '', 'task_summary': '', 'deliverable_asset_id': '',
            'permission_tier': permission_tier, 'hosting_tier': hosting_tier,
            'skill_ids': [str(s) for s in (skill_ids or [])][:20],
            'attempt_number': int(run.get('attempt_number') or 1),
            'action_request': dict(action_request or {}) if action_request else None,
            'pending_action': None, 'action_gate_decision': {}, 'action_gate_result': {},
            'tokens_in': 0, 'tokens_out': 0, 'tool_count': 0,
            'instruction': prompt,
            'evidence': [], 'goal': {}, 'existing_tasks': [], 'existing_edges': [], 'research_hits': [],
            'breakdown_tasks': [], 'breakdown_edges': [], 'changes_json': [], 'summary': '', 'proposal_id': '',
            'proposal_expires_at': '', 'proposal_round': 1, 'max_proposal_rounds': max(1, int(self.settings.collab_max_proposal_rounds)),
            'revision_notes': [], 'decision': {}, 'decision_applied': {}, 'delivery_checks': [], 'delivery_passed': False,
            'report': {}, 'report_asset_id': '', 'extra_instructions': [], 'consumed_inbox_ids': [], 'model_used': '',
        }
        self._track(actual_run_id, asyncio.create_task(self._run_graph(run=run, token=token, graph_input=graph_input, resume_value=None, emit_started=True)))
        return run

    async def list_runs(
        self, *, token: str, user_id: str, drawer_id: str,
        goal_id: str | None = None, active_only: bool = False, limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List runs inside one collab drawer after live Kernel ACL verification (never cross-drawer)."""
        caps = await self._drawer_capabilities(token=token, drawer_id=drawer_id)
        if caps is not None and 'view_meta' not in caps:
            raise RunPermissionError('没有查看该协作空间运行进度的权限')
        rows = await self.store.list_runs(drawer_id=drawer_id, goal_id=goal_id, active_only=active_only, limit=limit)
        if caps is None:
            rows = [r for r in rows if str(r.get('user_id') or '') == user_id]
        enriched: list[dict[str, Any]] = []
        for row in rows:
            events = await self.store.list_events(str(row['id']), after_seq=0)
            last_label = next((str(e.get('step_label') or '') for e in reversed(events) if e.get('step_label')), '')
            enriched.append({**row, 'current_step_label': last_label})
        return enriched

    async def _drawer_capabilities(self, *, token: str, drawer_id: str) -> set[str] | None:
        """Ask Kernel which capabilities the caller really holds on the run's drawer.

        Returns None when the kernel adapter cannot answer (unit-test fakes): callers then keep the
        strict owner-only rule so access never silently widens without a verified Kernel check."""
        probe = getattr(self.kernel, 'list_drawers', None)
        if probe is None:
            return None
        try:
            payload = await probe(token)
        except KernelClientError as exc:
            if exc.status_code in (401, 403):
                return set()
            raise RunUpstreamError(f'无法向底座校验协作空间权限：{exc}') from exc
        accessible = payload.get('accessible') if isinstance(payload, dict) else None
        for item in accessible or []:
            if isinstance(item, dict) and str(item.get('id') or '') == drawer_id:
                return {str(cap) for cap in (item.get('capabilities') or [])}
        return set()

    async def _authorize_run(self, *, run: dict[str, Any], token: str, user_id: str, need: str) -> None:
        """Allow the run initiator always; other callers must be verified drawer members via Kernel ACL."""
        if str(run.get('user_id') or '') == user_id:
            return
        caps = await self._drawer_capabilities(token=token, drawer_id=str(run.get('drawer_id') or ''))
        if not caps:
            # Outsiders — and adapters that cannot verify membership — get the same 404 as an unknown
            # run id, so run existence never leaks across drawers.
            raise RunNotFoundError('运行不存在')
        if need == 'edit' and 'edit_own' not in caps:
            raise RunPermissionError('只有拥有该协作空间编辑权限的成员才能继续或控制这次 AI 运行')
        if need != 'edit' and 'view_meta' not in caps:
            raise RunPermissionError('没有查看该协作空间协作运行的权限')

    async def _reconcile_blocking_run(self, *, token: str, drawer_id: str, goal_id: str, thread_id: str) -> None:
        """Decide whether an active run on this thread must keep blocking a new AI run.

        - ``running``: genuinely in flight -> keep the 409 conflict.
        - ``awaiting_approval``: block only while its proposal is still pending and not expired. Once
          the proposal expired or was decided (e.g. by another member whose resume failed), the old
          run can never resume; retire it with a truthful ``run_failed`` event so the goal is not
          blocked forever by an invisible proposal.
        """
        getter = getattr(self.store, 'get_active_run_by_thread', None)
        active = await getter(thread_id) if getter is not None else None
        if active is None or active.get('status') != 'awaiting_approval':
            return
        list_proposals = getattr(self.kernel, 'list_proposals', None)
        if list_proposals is None:
            return  # adapter cannot verify proposal state -> keep the conservative conflict
        try:
            proposals = await list_proposals(token, drawer_id, goal_id=goal_id)
        except KernelClientError as exc:
            raise RunUpstreamError(f'无法确认上一轮 AI 提案的状态：{exc}') from exc
        proposal_id = str(active.get('proposal_id') or '')
        proposal = next((p for p in proposals if str(p.get('id')) == proposal_id), None) if proposal_id else None
        still_pending = False
        if proposal is not None and str(proposal.get('status') or '') == 'pending':
            expires_at = _parse_iso_utc(proposal.get('expires_at'))
            still_pending = expires_at is None or expires_at > datetime.now(timezone.utc)
        if still_pending:
            raise RunConflictError(
                '该目标有一份 AI 提案正在等待确认：请先在待确认卡片里处理（同意 / 修改 / 拒绝），或等它过期后再发起新的拆解'
            )
        old_run_id = str(active['id'])
        message = '上一轮 AI 提案已过期或已被处理，旧的协作运行已自动收尾，本次将重新发起拆解'
        if not await self.store.transition_run_status(run_id=old_run_id, expected='awaiting_approval', new='failed', error=message):
            raise RunConflictError('该目标已有进行中的协作运行，请先完成或等待其结束')
        emitter = RunEmitter(run_id=old_run_id, thread_id=thread_id, store=self.store, bus=self.bus, start_seq=await self.store.max_event_seq(old_run_id))
        await emitter.emit('run_failed', step_id='run', step_label='执行失败', duration_ms=0, status='failed', evidence_tier='derived',
                           payload={'status': 'failed', 'run_id': old_run_id, 'error': message, 'error_type': 'StaleAwaitingRunClosed'})
        self.bus.wake(old_run_id)

    async def recover_orphaned_runs(self) -> int:
        recovered = 0
        for run in await self.store.list_runs_by_status(('queued', 'running')):
            run_id, message = str(run['id']), 'Harness 服务在运行完成前中断，本次运行已终止，请重新发起协作运行'
            if not await self.store.transition_run_status(run_id=run_id, expected=('queued', 'running'), new='failed', error=message):
                continue
            emitter = RunEmitter(run_id=run_id, thread_id=str(run.get('thread_id') or ''), store=self.store, bus=self.bus, start_seq=await self.store.max_event_seq(run_id))
            await emitter.emit('run_failed', step_id='run', step_label='执行失败', duration_ms=0, status='failed', evidence_tier='unknown',
                               payload={'status': 'failed', 'run_id': run_id, 'error': message, 'error_type': 'OrphanedRunRecovered'})
            recovered += 1
        if recovered:
            logger.warning('recovered %d orphaned collab run(s) left running by a previous process', recovered)
        return recovered

    async def resume_run(
        self,
        *,
        run_id: str,
        token: str,
        user_id: str,
        proposal_id: str,
        action: str,
        counter_note: str | None = None,
    ) -> dict[str, Any]:
        run = await self._require_run(run_id=run_id, user_id=user_id, token=token, need='edit')
        if run['status'] != 'awaiting_approval':
            raise RunConflictError('当前运行不在等待确认状态')
        if not proposal_id or proposal_id != str(run.get('proposal_id') or ''):
            raise RunConflictError('提案编号与当前运行不匹配')
        if action not in ('approve', 'counter_propose', 'reject'):
            raise RunValidationError('不支持的确认动作')
        note = (counter_note or '').strip()
        if action == 'counter_propose' and not note:
            raise RunValidationError('counter_propose 需要填写修改意见')
        promoted = await self.store.list_steerable_inbox_items(run_id)
        resume_value = {'proposal_id': proposal_id, 'action': action, 'counter_note': note,
                        'extra_instructions': [str(i['content']) for i in promoted], 'inbox_item_ids': [str(i['id']) for i in promoted]}
        if not await self.store.transition_run_status(run_id=run_id, expected='awaiting_approval', new='running', decision=action):
            raise RunConflictError('当前运行已被其他请求恢复')
        self._track(run_id, asyncio.create_task(self._run_graph(run=run, token=token, graph_input=None, resume_value=resume_value, emit_started=False)))
        return await self.store.get_run(run_id=run_id) or run

    async def resume_action_gate(
        self,
        *,
        run_id: str,
        token: str,
        user_id: str,
        gate_id: str,
        action: str,
        note: str | None = None,
    ) -> dict[str, Any]:
        run = await self._require_run(run_id=run_id, user_id=user_id, token=token, need='edit')
        if run['status'] != 'awaiting_approval':
            raise RunConflictError('当前运行不在等待高危动作确认状态')
        pending_action = dict(run.get('pending_action_json') or {})
        if not gate_id or gate_id != str(pending_action.get('gate_id') or ''):
            raise RunConflictError('动作确认编号与当前运行不匹配')
        expires_at = _parse_iso_utc(pending_action.get('expires_at'))
        if expires_at is not None and expires_at <= datetime.now(timezone.utc):
            raise RunConflictError('该高危动作确认请求已过期，请重新发起')
        if action not in ('approve', 'reject'):
            raise RunValidationError('不支持的动作确认操作')
        promoted = await self.store.list_steerable_inbox_items(run_id)
        resume_value = {
            'gate_id': gate_id, 'action': action, 'note': (note or '').strip(),
            'extra_instructions': [str(i['content']) for i in promoted],
            'inbox_item_ids': [str(i['id']) for i in promoted],
        }
        if not await self.store.transition_run_status(run_id=run_id, expected='awaiting_approval', new='running', decision=action):
            raise RunConflictError('当前运行已被其他请求恢复')
        self._track(run_id, asyncio.create_task(self._run_graph(run=run, token=token, graph_input=None, resume_value=resume_value, emit_started=False)))
        return await self.store.get_run(run_id=run_id) or run

    async def get_run(self, *, run_id: str, user_id: str, token: str) -> dict[str, Any]:
        return await self._require_run(run_id=run_id, user_id=user_id, token=token, need='view')

    async def cancel_run(self, *, run_id: str, token: str, user_id: str) -> dict[str, Any]:
        run = await self._require_run(run_id=run_id, user_id=user_id, token=token, need='edit')
        if run['status'] in TERMINAL_RUN_STATUSES:
            return run
        message = '用户已停止本次任务执行'
        transitioned = await self.store.transition_run_status(
            run_id=run_id, expected=ACTIVE_RUN_STATUSES, new='cancelled', error=message,
        )
        task = self._tasks.get(run_id)
        if task is not None and not task.done():
            task.cancel()
        if transitioned:
            emitter = RunEmitter(
                run_id=run_id, thread_id=str(run.get('thread_id') or ''),
                store=self.store, bus=self.bus, start_seq=await self.store.max_event_seq(run_id),
            )
            await emitter.emit(
                'run_failed', step_id='run', step_label='已停止执行', duration_ms=0,
                status='failed', evidence_tier='verified',
                payload={'status': 'cancelled', 'run_id': run_id, 'error': message, 'cancelled': True},
            )
            self.bus.wake(run_id)
        return await self.store.get_run(run_id=run_id) or {**run, 'status': 'cancelled', 'error': message}

    def _track(self, run_id: str, task: asyncio.Task[Any]) -> None:
        self._tasks[run_id] = task

        def _cleanup(_task: asyncio.Task[Any]) -> None:
            if self._tasks.get(run_id) is _task:
                self._tasks.pop(run_id, None)

        task.add_done_callback(_cleanup)

    async def _run_graph(
        self,
        *,
        run: dict[str, Any],
        token: str,
        graph_input: dict[str, Any] | None,
        resume_value: dict[str, Any] | None,
        emit_started: bool,
    ) -> None:
        run_id = str(run['id'])
        thread_id = str(run['thread_id'])
        emitter = RunEmitter(
            run_id=run_id, thread_id=thread_id, store=self.store, bus=self.bus,
            start_seq=await self.store.max_event_seq(run_id),
        )
        ctx = RunContext(
            token=token, kernel=self.kernel, emitter=emitter, store=self.store, settings=self.settings,
        )
        started = time.perf_counter()
        use_task_pool = (run.get('mode') == 'task_execute' and graph_input is not None)
        try:
            if use_task_pool:
                await self._task_semaphore.acquire()
            try:
                if use_task_pool:
                    if not await self.store.transition_run_status(run_id=run_id, expected='queued', new='running'):
                        return
                if emit_started:
                    await emitter.emit(
                        'run_started', step_id='run', step_label='开始执行', duration_ms=0, status='running', evidence_tier='derived',
                        payload={
                            'run_id': run_id, 'thread_id': thread_id, 'drawer_id': run.get('drawer_id'),
                            'goal_id': run.get('goal_id'), 'room_id': run.get('room_id'),
                            'mode': run.get('mode') or 'breakdown',
                            'task_id': run.get('task_id'),
                            'attempt_number': int(run.get('attempt_number') or 1),
                            'hosting_tier': run.get('hosting_tier') or 'cloud_confirm',
                            'parent_run_id': run.get('parent_run_id'),
                            'prompt_summary': str(run.get('prompt') or '')[:120],
                        },
                    )
                config = {'configurable': {'thread_id': thread_id}}
                if graph_input is not None:
                    result = await self.graph.ainvoke(graph_input, config=config, context=ctx)
                else:
                    from langgraph.types import Command
                    result = await self.graph.ainvoke(Command(resume=dict(resume_value or {})), config=config, context=ctx)
            finally:
                if use_task_pool:
                    self._task_semaphore.release()
            values = result if isinstance(result, dict) else {}
            tokens_in = int(values.get('tokens_in') or 0)
            tokens_out = int(values.get('tokens_out') or 0)
            cost_cents = estimate_cost_cents(tokens_in, tokens_out, settings=self.settings)
            tool_count = int(values.get('tool_count') or 0)
            usage_payload = {'tokens_in': tokens_in, 'tokens_out': tokens_out, 'total_tokens': tokens_in + tokens_out, 'cost_cents': cost_cents}
            if values.get('__interrupt__'):
                pending_action = dict(values.get('pending_action') or {}) if values.get('pending_action') else None
                if pending_action and pending_action.get('gate_id'):
                    await self.store.update_run(
                        run_id=run_id, status='awaiting_approval', pending_action_json=pending_action,
                        tokens_in=tokens_in, tokens_out=tokens_out, cost_cents=cost_cents, tool_count=tool_count,
                    )
                    await emitter.emit(
                        'awaiting_approval', step_id=STEP_AWAIT_ACTION_GATE, step_label='等待高危外部动作确认',
                        duration_ms=0, status='waiting', evidence_tier='verified',
                        payload={
                            'gate_kind': 'external_action',
                            'gate_id': pending_action['gate_id'],
                            'action_type': pending_action.get('action_type'),
                            'title': pending_action.get('title'),
                            'summary': pending_action.get('summary') or '',
                            'target_label': pending_action.get('target_label') or '当前协作空间',
                            'risk_level': 'high',
                            'expires_at': pending_action.get('expires_at'),
                            'goal_id': run.get('goal_id'), 'drawer_id': run.get('drawer_id'),
                            'room_id': run.get('room_id'), 'usage': usage_payload,
                        },
                    )
                    return
                proposal_id = str(values.get('proposal_id') or (run.get('proposal_id') or ''))
                await self.store.update_run(
                    run_id=run_id, status='awaiting_approval', proposal_id=proposal_id,
                    tokens_in=tokens_in, tokens_out=tokens_out, cost_cents=cost_cents, tool_count=tool_count,
                )
                await emitter.emit('awaiting_approval', step_id=STEP_AWAIT_APPROVAL, step_label='等待确认计划变更', duration_ms=0, status='waiting', evidence_tier='derived',
                                   payload={'proposal_id': proposal_id, 'goal_id': run.get('goal_id'), 'drawer_id': run.get('drawer_id'),
                                            'room_id': run.get('room_id'), 'summary': str(values.get('summary') or ''),
                                            'change_count': len(values.get('changes_json') or []), 'expires_at': values.get('proposal_expires_at'),
                                            'proposal_round': int(values.get('proposal_round') or 1),
                                            'max_proposal_rounds': int(values.get('max_proposal_rounds') or self.settings.collab_max_proposal_rounds),
                                            'usage': usage_payload})
                return
            applied = dict(values.get('decision_applied') or values.get('action_gate_result') or {})
            report, delivery_passed = dict(values.get('report') or {}), bool(values.get('delivery_passed'))
            duration_ms = int((time.perf_counter() - started) * 1000)
            if delivery_passed:
                await emitter.emit('run_finished', step_id='run', step_label='执行完成', duration_ms=duration_ms, status='done', evidence_tier='derived',
                                   payload={'status': 'completed', 'run_id': run_id, 'action': applied.get('action'), 'applied': bool(applied.get('applied') or applied.get('executed')),
                                            'proposal_status': applied.get('proposal_status'), 'report_asset_id': report.get('asset_id'),
                                            'delivery_passed': True, 'evidence_tier_summary': report.get('evidence_tier_summary'),
                                            'usage': usage_payload, 'tool_count': tool_count,
                                            'attempt_number': int(run.get('attempt_number') or 1)})
                await self.store.update_run(
                    run_id=run_id, status='completed', decision=applied.get('action'),
                    report_asset_id=report.get('asset_id'), error=None,
                    tokens_in=tokens_in, tokens_out=tokens_out, cost_cents=cost_cents, tool_count=tool_count,
                    pending_action_json=None,
                )
                await self._maybe_auto_continue_queue(run=run, token=token, emitter=emitter)
            else:
                failed = [c for c in (values.get('delivery_checks') or []) if not c.get('passed')]
                reason = '；'.join(f'{c.get("label")}: {c.get("detail")}' for c in failed) or str(applied.get('detail') or '交付自检未通过')
                await emitter.emit('run_failed', step_id='run', step_label='执行失败', duration_ms=duration_ms, status='failed', evidence_tier='derived',
                                   payload={'status': 'failed', 'run_id': run_id, 'error': reason[:500], 'failed_checks': [c.get('id') for c in failed], 'decision': applied, 'usage': usage_payload})
                await self.store.update_run(
                    run_id=run_id, status='failed', decision=applied.get('action'), error=reason[:1000],
                    tokens_in=tokens_in, tokens_out=tokens_out, cost_cents=cost_cents, tool_count=tool_count,
                    pending_action_json=None,
                )
            self.bus.wake(run_id)
        except asyncio.CancelledError:
            message = 'Harness 服务正在关闭，本次运行已中断，请重新发起协作运行'
            try:
                if await self.store.transition_run_status(run_id=run_id, expected=('queued', 'running'), new='failed', error=message):
                    await emitter.emit('run_failed', step_id='run', step_label='执行失败', duration_ms=int((time.perf_counter() - started) * 1000),
                                       status='failed', evidence_tier='unknown', payload={'status': 'failed', 'run_id': run_id, 'error': message, 'error_type': 'RunCancelledOnShutdown'})
                    self.bus.wake(run_id)
            except Exception:  # pragma: no cover
                logger.exception('failed to persist cancellation for run %s', run_id)
            raise
        except Exception as exc:
            message = (str(exc).strip() or type(exc).__name__)[:500]
            logger.warning('collab run %s failed: %s', run_id, type(exc).__name__)
            try:
                await emitter.emit('run_failed', step_id='run', step_label='执行失败', duration_ms=int((time.perf_counter() - started) * 1000),
                                   status='failed', evidence_tier='unknown', payload={'status': 'failed', 'run_id': run_id, 'error': message, 'error_type': type(exc).__name__})
                await self.store.update_run(run_id=run_id, status='failed', error=message)
                self.bus.wake(run_id)
            except Exception:  # pragma: no cover
                logger.exception('failed to persist run_failed for %s', run_id)

    # --------------------------------------------------------------------- inbox

    async def _require_run(self, *, run_id: str, user_id: str, token: str | None = None,
                           need: str = 'view') -> dict[str, Any]:
        run = await self.store.get_run(run_id=run_id)
        if run is None:
            raise RunNotFoundError('运行不存在')
        if str(run.get('user_id') or '') != user_id:
            if not token:
                raise RunNotFoundError('运行不存在')
            await self._authorize_run(run=run, token=token, user_id=user_id, need=need)
        return run

    async def _emit_queue_event(self, run: dict[str, Any], payload: dict[str, Any]) -> None:
        emitter = RunEmitter(
            run_id=str(run['id']), thread_id=str(run['thread_id']), store=self.store, bus=self.bus,
            start_seq=await self.store.max_event_seq(str(run['id'])),
        )
        await emitter.emit(
            'queue_updated',
            step_id='run_inbox',
            step_label='待发送队列',
            duration_ms=0,
            status='done',
            evidence_tier='verified',
            payload=payload,
        )

    async def list_inbox(self, *, run_id: str, user_id: str, token: str | None = None) -> list[dict[str, Any]]:
        await self._require_run(run_id=run_id, user_id=user_id, token=token, need='view')
        return await self.store.list_inbox_items(run_id)

    async def queue_inbox_item(
        self, *, run_id: str, user_id: str, tenant_id: str, content: str, mode: str = 'queue',
        token: str | None = None,
    ) -> dict[str, Any]:
        run = await self._require_run(run_id=run_id, user_id=user_id, token=token, need='edit')
        if run['status'] not in ACTIVE_RUN_STATUSES:
            raise RunConflictError('运行已结束，无法加入待发送队列')
        # `user_id` only records who queued the item; it may be another drawer editor than the run initiator.
        item = await self.store.create_inbox_item(
            run_id=run_id, tenant_id=tenant_id, user_id=user_id, content=content, mode=mode,
        )
        queued_count = len(await self.store.list_inbox_items(run_id, status='queued'))
        await self._emit_queue_event(run, {
            'action': 'queued',
            'item_id': item['id'],
            'mode': item.get('mode', mode),
            'status': 'queued',
            'run_id': run_id,
            'queued_count': queued_count,
            'content_preview': content[:80],
        })
        return item

    async def update_inbox_mode(self, *, run_id: str, user_id: str, item_id: str, mode: str,
                                token: str | None = None) -> dict[str, Any]:
        run = await self._require_run(run_id=run_id, user_id=user_id, token=token, need='edit')
        if run['status'] not in ACTIVE_RUN_STATUSES:
            raise RunConflictError('运行已结束，无法切换消息模式')
        if mode not in ('queue', 'steer'):
            raise RunValidationError('模式仅支持 queue 或 steer')
        item = await self.store.get_inbox_item(run_id=run_id, item_id=item_id)
        if item is None:
            raise RunNotFoundError('待发送消息不存在')
        updated = await self.store.update_inbox_mode(run_id=run_id, item_id=item_id, mode=mode)
        if updated is None:
            raise RunConflictError('该消息当前状态不可切换模式')
        await self._emit_queue_event(run, {
            'action': 'mode_updated',
            'item_id': item_id,
            'mode': mode,
            'status': updated['status'],
            'run_id': run_id,
        })
        return updated

    async def _maybe_auto_continue_queue(self, *, run: dict[str, Any], token: str, emitter: RunEmitter) -> None:
        max_depth = max(0, int(getattr(self.settings, 'collab_max_auto_continue', 5) or 0))
        if max_depth <= 0:
            return
        run_id = str(run['id'])
        depth = await self.store.count_auto_continue_depth(run_id=run_id, max_depth=max_depth + 1)
        if depth >= max_depth:
            return
        next_item = await self.store.claim_next_queued_item(run_id=run_id)
        if next_item is None or not str(next_item.get('content') or '').strip():
            return
        try:
            next_run = await self.start_run(
                token=token,
                user_id=str(run['user_id']),
                tenant_id=str(run['tenant_id']),
                drawer_id=str(run['drawer_id']),
                goal_id=str(run['goal_id']),
                room_id=run.get('room_id'),
                prompt=str(next_item['content']).strip(),
                mode='breakdown',
                permission_tier='read_only' if run.get('hosting_tier') == 'cloud_readonly' else (
                    'auto_write' if run.get('hosting_tier') == 'cloud_auto' else 'ask_before_write'
                ),
                parent_run_id=run_id,
            )
            remaining = len(await self.store.list_inbox_items(run_id, status='queued'))
            await emitter.emit(
                'queue_updated', step_id='run_inbox', step_label='待发送队列', duration_ms=0,
                status='done', evidence_tier='verified',
                payload={
                    'action': 'auto_continued', 'item_id': next_item['id'],
                    'next_run_id': next_run['id'], 'queued_count': remaining, 'run_id': run_id,
                },
            )
        except Exception as exc:
            logger.warning('auto-continue queued inbox failed for run %s: %s', run_id, type(exc).__name__)

    async def promote_inbox_item(self, *, run_id: str, user_id: str, item_id: str,
                                 token: str | None = None) -> dict[str, Any]:
        run = await self._require_run(run_id=run_id, user_id=user_id, token=token, need='edit')
        if run['status'] not in ACTIVE_RUN_STATUSES:
            raise RunConflictError('运行已结束，无法追加到本次')
        item = await self.store.get_inbox_item(run_id=run_id, item_id=item_id)
        if item is None:
            raise RunNotFoundError('待发送消息不存在')
        updated = await self.store.transition_inbox_item(
            run_id=run_id, item_id=item_id, expected=('queued',), new='promoted',
        )
        if updated is None:
            raise RunConflictError('该消息当前状态不可追加到本次')
        await self._emit_queue_event(run, {
            'action': 'promoted',
            'item_id': item_id,
            'status': 'promoted',
            'run_id': run_id,
        })
        return updated

    async def cancel_inbox_item(self, *, run_id: str, user_id: str, item_id: str,
                                token: str | None = None) -> dict[str, Any]:
        run = await self._require_run(run_id=run_id, user_id=user_id, token=token, need='edit')
        item = await self.store.get_inbox_item(run_id=run_id, item_id=item_id)
        if item is None:
            raise RunNotFoundError('待发送消息不存在')
        updated = await self.store.transition_inbox_item(
            run_id=run_id, item_id=item_id, expected=('queued', 'promoted'), new='cancelled',
        )
        if updated is None:
            raise RunConflictError('该消息当前状态不可撤回')
        await self._emit_queue_event(run, {
            'action': 'cancelled',
            'item_id': item_id,
            'status': 'cancelled',
            'run_id': run_id,
        })
        return updated

    # ------------------------------------------------------------------- SSE

    async def iter_events(
        self, *, run_id: str, user_id: str, after_seq: int = 0, follow: bool = True,
        token: str | None = None,
    ) -> AsyncIterator[dict[str, Any] | None]:
        """Replay persisted events then (optionally) follow live updates.

        The persisted ``harness_run_events`` table is the single source of truth. The in-process
        bus is only a low-latency wake-up signal, so events emitted by another worker (or missed
        while the bus was subscribed) are still delivered by polling on every wake-up / heartbeat.
        """
        await self._require_run(run_id=run_id, user_id=user_id, token=token, need='view')
        queue = self.bus.subscribe(run_id)
        last_seq = int(after_seq or 0)
        heartbeat = max(0.01, float(getattr(self.settings, 'collab_sse_heartbeat_seconds', 15.0) or 15.0))
        try:
            while True:
                pending = await self.store.list_events(run_id, after_seq=last_seq)
                for envelope in pending:
                    seq = int(envelope.get('seq') or 0)
                    if seq > last_seq:
                        last_seq = seq
                        yield envelope
                current = await self.store.get_run(run_id=run_id)
                status = current['status'] if current else None
                if status is None or status in TERMINAL_RUN_STATUSES:
                    # Final drain after observing a terminal status so no trailing event is lost.
                    for envelope in await self.store.list_events(run_id, after_seq=last_seq):
                        seq = int(envelope.get('seq') or 0)
                        if seq > last_seq:
                            last_seq = seq
                            yield envelope
                    return
                if not follow:
                    return
                if pending:
                    continue
                try:
                    await asyncio.wait_for(queue.get(), timeout=heartbeat)
                except asyncio.TimeoutError:
                    yield None  # heartbeat sentinel handled by the route
        finally:
            self.bus.unsubscribe(run_id, queue)
