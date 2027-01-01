"""Run manager: launches/resumes the LangGraph collaboration flow and streams SSE events."""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any, AsyncIterator

from app.collab_graph import STEP_AWAIT_APPROVAL, RunContext, build_collab_graph
from app.config import HarnessSettings, get_harness_settings
from app.run_events import RunEmitter, RunEventBus
from app.run_store import ActiveRunConflictError

logger = logging.getLogger(__name__)

TERMINAL_RUN_STATUSES = ('completed', 'failed')
ACTIVE_RUN_STATUSES = ('running', 'awaiting_approval')


class RunNotFoundError(LookupError):
    pass


class RunConflictError(RuntimeError):
    pass


class RunValidationError(ValueError):
    pass


def build_thread_id(drawer_id: str, goal_id: str, room_id: str | None) -> str:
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
        self,
        *,
        token: str,
        user_id: str,
        tenant_id: str,
        drawer_id: str,
        goal_id: str,
        room_id: str | None,
        prompt: str,
    ) -> dict[str, Any]:
        thread_id = build_thread_id(drawer_id, goal_id, room_id)
        try:
            run = await self.store.create_run(
                thread_id=thread_id, user_id=user_id, tenant_id=tenant_id,
                drawer_id=drawer_id, goal_id=goal_id, room_id=room_id, prompt=prompt,
            )
        except ActiveRunConflictError as exc:
            raise RunConflictError('该目标已有进行中的协作运行，请先完成或等待其结束') from exc
        actual_run_id = str(run.get('id') or '')
        task = asyncio.create_task(self._run_graph(
            run=run,
            token=token,
            graph_input={
                'run_id': actual_run_id,
                'thread_id': thread_id,
                'tenant_id': tenant_id,
                'user_id': user_id,
                'drawer_id': drawer_id,
                'goal_id': goal_id,
                'room_id': room_id,
                'instruction': prompt,
                'evidence': [],
                # Every run-scoped key is reset explicitly: thread_id is shared by all runs of
                # the same drawer/goal/room and LangGraph merges new input into the previous
                # checkpoint state. Otherwise a later run (e.g. reject) could inherit a stale
                # ``report`` / ``report_asset_id`` from an earlier approved run on this thread.
                'goal': {},
                'existing_tasks': [],
                'existing_edges': [],
                'research_hits': [],
                'breakdown_tasks': [],
                'breakdown_edges': [],
                'breakdown_fallback': False,
                'changes_json': [],
                'summary': '',
                'proposal_id': '',
                'proposal_expires_at': '',
                'decision': {},
                'decision_applied': {},
                'delivery_checks': [],
                'delivery_passed': False,
                'report': {},
                'report_asset_id': '',
                'extra_instructions': [],
                'consumed_inbox_ids': [],
                'model_used': '',
            },
            resume_value=None,
            emit_started=True,
        ))
        self._track(actual_run_id, task)
        return run

    async def recover_orphaned_runs(self) -> int:
        """Fail closed runs left in ``running`` by a previous Harness process.

        Runs stuck in ``awaiting_approval`` are NOT touched: their LangGraph checkpoint lives in
        PostgreSQL and can be resumed after a restart. A ``running`` row has no in-flight task
        anymore, so it is marked failed and a terminal ``run_failed`` event is appended so any
        reconnecting SSE follower closes instead of waiting forever.
        """
        recovered = 0
        for run in await self.store.list_runs_by_status(('running',)):
            run_id = str(run['id'])
            message = 'Harness 服务在运行完成前中断，本次运行已终止，请重新发起协作运行'
            transitioned = await self.store.transition_run_status(
                run_id=run_id, expected='running', new='failed', error=message,
            )
            if not transitioned:
                continue
            emitter = RunEmitter(
                run_id=run_id, thread_id=str(run.get('thread_id') or ''), store=self.store, bus=self.bus,
                start_seq=await self.store.max_event_seq(run_id),
            )
            await emitter.emit(
                'run_failed',
                step_id='run',
                step_label='执行失败',
                duration_ms=0,
                status='failed',
                evidence_tier='unknown',
                payload={
                    'status': 'failed',
                    'run_id': run_id,
                    'error': message,
                    'error_type': 'OrphanedRunRecovered',
                },
            )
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
        run = await self.store.get_run(run_id=run_id, user_id=user_id)
        if run is None:
            raise RunNotFoundError('运行不存在')
        if run['status'] != 'awaiting_approval':
            raise RunConflictError('当前运行不在等待确认状态')
        if not proposal_id or proposal_id != str(run.get('proposal_id') or ''):
            raise RunConflictError('提案编号与当前运行不匹配')
        if action not in ('approve', 'counter_propose', 'reject'):
            raise RunValidationError('不支持的确认动作')
        note = (counter_note or '').strip()
        if action == 'counter_propose' and not note:
            raise RunValidationError('counter_propose 需要填写修改意见')
        promoted = await self.store.list_inbox_items(run_id, status='promoted')
        resume_value = {
            'proposal_id': proposal_id,
            'action': action,
            'counter_note': note,
            'extra_instructions': [str(item['content']) for item in promoted],
            'inbox_item_ids': [str(item['id']) for item in promoted],
        }
        transitioned = await self.store.transition_run_status(
            run_id=run_id, expected='awaiting_approval', new='running', decision=action,
        )
        if not transitioned:
            raise RunConflictError('当前运行已被其他请求恢复')
        task = asyncio.create_task(self._run_graph(
            run=run, token=token, graph_input=None, resume_value=resume_value, emit_started=False,
        ))
        self._track(run_id, task)
        return await self.store.get_run(run_id=run_id, user_id=user_id) or run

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
        try:
            if emit_started:
                await emitter.emit(
                    'run_started',
                    step_id='run',
                    step_label='开始执行',
                    duration_ms=0,
                    status='running',
                    evidence_tier='derived',
                    payload={
                        'run_id': run_id,
                        'thread_id': thread_id,
                        'drawer_id': run.get('drawer_id'),
                        'goal_id': run.get('goal_id'),
                        'room_id': run.get('room_id'),
                        'prompt_summary': str(run.get('prompt') or '')[:120],
                    },
                )
            config = {'configurable': {'thread_id': thread_id}}
            if graph_input is not None:
                result = await self.graph.ainvoke(graph_input, config=config, context=ctx)
            else:
                from langgraph.types import Command

                result = await self.graph.ainvoke(
                    Command(resume=dict(resume_value or {})), config=config, context=ctx,
                )
            values = result if isinstance(result, dict) else {}
            interrupts = values.get('__interrupt__')
            if interrupts:
                proposal_id = str(values.get('proposal_id') or (run.get('proposal_id') or ''))
                # Persist the status BEFORE announcing it: the frontend enables the approve
                # button on this event, so /resume must already see awaiting_approval.
                await self.store.update_run(run_id=run_id, status='awaiting_approval', proposal_id=proposal_id)
                await emitter.emit(
                    'awaiting_approval',
                    step_id=STEP_AWAIT_APPROVAL,
                    step_label='等待确认计划变更',
                    duration_ms=0,
                    status='waiting',
                    evidence_tier='derived',
                    payload={
                        'proposal_id': proposal_id,
                        'goal_id': run.get('goal_id'),
                        'drawer_id': run.get('drawer_id'),
                        'room_id': run.get('room_id'),
                        'summary': str(values.get('summary') or ''),
                        'change_count': len(values.get('changes_json') or []),
                        'expires_at': values.get('proposal_expires_at'),
                    },
                )
                return
            applied = dict(values.get('decision_applied') or {})
            report = dict(values.get('report') or {})
            delivery_passed = bool(values.get('delivery_passed'))
            duration_ms = int((time.perf_counter() - started) * 1000)
            if delivery_passed:
                await emitter.emit(
                    'run_finished',
                    step_id='run',
                    step_label='执行完成',
                    duration_ms=duration_ms,
                    status='done',
                    evidence_tier='derived',
                    payload={
                        'status': 'completed',
                        'run_id': run_id,
                        'action': applied.get('action'),
                        'applied': bool(applied.get('applied')),
                        'proposal_status': applied.get('proposal_status'),
                        'report_asset_id': report.get('asset_id'),
                        'delivery_passed': True,
                        'evidence_tier_summary': report.get('evidence_tier_summary'),
                    },
                )
                await self.store.update_run(
                    run_id=run_id, status='completed', decision=applied.get('action'),
                    report_asset_id=report.get('asset_id'), error=None,
                )
                self.bus.wake(run_id)
            else:
                failed_checks = [
                    f'{c.get("label")}: {c.get("detail")}'
                    for c in (values.get('delivery_checks') or []) if not c.get('passed')
                ]
                reason = '；'.join(failed_checks) or str(applied.get('detail') or '交付自检未通过')
                await emitter.emit(
                    'run_failed',
                    step_id='run',
                    step_label='执行失败',
                    duration_ms=duration_ms,
                    status='failed',
                    evidence_tier='derived',
                    payload={
                        'status': 'failed',
                        'run_id': run_id,
                        'error': reason[:500],
                        'failed_checks': [c.get('id') for c in (values.get('delivery_checks') or []) if not c.get('passed')],
                        'decision': applied,
                    },
                )
                await self.store.update_run(
                    run_id=run_id, status='failed', decision=applied.get('action'), error=reason[:1000],
                )
                self.bus.wake(run_id)
        except asyncio.CancelledError:
            # Graceful shutdown cancelled this in-flight task: persist a terminal state so
            # status and SSE followers converge immediately (crash cases are covered by
            # recover_orphaned_runs on the next startup).
            message = 'Harness 服务正在关闭，本次运行已中断，请重新发起协作运行'
            try:
                transitioned = await self.store.transition_run_status(
                    run_id=run_id, expected='running', new='failed', error=message,
                )
                if transitioned:
                    await emitter.emit(
                        'run_failed',
                        step_id='run',
                        step_label='执行失败',
                        duration_ms=int((time.perf_counter() - started) * 1000),
                        status='failed',
                        evidence_tier='unknown',
                        payload={
                            'status': 'failed',
                            'run_id': run_id,
                            'error': message,
                            'error_type': 'RunCancelledOnShutdown',
                        },
                    )
                    self.bus.wake(run_id)
            except Exception:  # pragma: no cover - best effort during shutdown
                logger.exception('failed to persist cancellation for run %s', run_id)
            raise
        except Exception as exc:
            duration_ms = int((time.perf_counter() - started) * 1000)
            message = (str(exc).strip() or type(exc).__name__)[:500]
            logger.warning('collab run %s failed: %s', run_id, type(exc).__name__)
            try:
                await emitter.emit(
                    'run_failed',
                    step_id='run',
                    step_label='执行失败',
                    duration_ms=duration_ms,
                    status='failed',
                    evidence_tier='unknown',
                    payload={
                        'status': 'failed',
                        'run_id': run_id,
                        'error': message,
                        'error_type': type(exc).__name__,
                    },
                )
                await self.store.update_run(run_id=run_id, status='failed', error=message)
                self.bus.wake(run_id)
            except Exception:  # pragma: no cover - last-resort logging
                logger.exception('failed to persist run_failed for %s', run_id)

    # --------------------------------------------------------------------- inbox

    async def _require_run(self, *, run_id: str, user_id: str) -> dict[str, Any]:
        run = await self.store.get_run(run_id=run_id, user_id=user_id)
        if run is None:
            raise RunNotFoundError('运行不存在')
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

    async def list_inbox(self, *, run_id: str, user_id: str) -> list[dict[str, Any]]:
        await self._require_run(run_id=run_id, user_id=user_id)
        return await self.store.list_inbox_items(run_id)

    async def queue_inbox_item(
        self, *, run_id: str, user_id: str, tenant_id: str, content: str, mode: str = 'queue',
    ) -> dict[str, Any]:
        run = await self._require_run(run_id=run_id, user_id=user_id)
        if run['status'] not in ACTIVE_RUN_STATUSES:
            raise RunConflictError('运行已结束，无法加入待发送队列')
        item = await self.store.create_inbox_item(
            run_id=run_id, tenant_id=tenant_id, user_id=user_id, content=content, mode=mode,
        )
        queued_count = len(await self.store.list_inbox_items(run_id, status='queued'))
        await self._emit_queue_event(run, {
            'action': 'queued',
            'item_id': item['id'],
            'status': 'queued',
            'run_id': run_id,
            'queued_count': queued_count,
            'content_preview': content[:80],
        })
        return item

    async def promote_inbox_item(self, *, run_id: str, user_id: str, item_id: str) -> dict[str, Any]:
        run = await self._require_run(run_id=run_id, user_id=user_id)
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

    async def cancel_inbox_item(self, *, run_id: str, user_id: str, item_id: str) -> dict[str, Any]:
        run = await self._require_run(run_id=run_id, user_id=user_id)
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
    ) -> AsyncIterator[dict[str, Any] | None]:
        """Replay persisted events then (optionally) follow live updates.

        The persisted ``harness_run_events`` table is the single source of truth. The in-process
        bus is only a low-latency wake-up signal, so events emitted by another worker (or missed
        while the bus was subscribed) are still delivered by polling on every wake-up / heartbeat.
        """
        await self._require_run(run_id=run_id, user_id=user_id)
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
                current = await self.store.get_run(run_id=run_id, user_id=user_id)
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
