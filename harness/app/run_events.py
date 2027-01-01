"""AG-UI style SSE event envelope, per-run event bus and timed step emitter.

Every SSE frame emitted by ``/api/harness/runs/{run_id}/events`` is ``data: <json>\\n\\n``
whose JSON follows the frozen contract in 01-contracts-spec.md section 4.2.
"""
from __future__ import annotations

import asyncio
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, AsyncIterator

EVENT_TYPES = (
    'run_started',
    'step_started',
    'step_completed',
    'tool_call',
    'awaiting_approval',
    'delivery_check',
    'queue_updated',
    'report_ready',
    'run_finished',
    'run_failed',
)
EVENT_STATUSES = ('running', 'done', 'waiting', 'failed')
EVIDENCE_TIERS = ('verified', 'derived', 'inferred', 'unknown')


def iso_now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


def build_event(
    *,
    run_id: str,
    thread_id: str,
    seq: int,
    type: str,
    step_id: str | None = None,
    step_label: str | None = None,
    duration_ms: int = 0,
    status: str = 'running',
    evidence_tier: str = 'unknown',
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if type not in EVENT_TYPES:
        raise ValueError(f'unsupported SSE event type: {type}')
    if status not in EVENT_STATUSES:
        raise ValueError(f'unsupported SSE status: {status}')
    if evidence_tier not in EVIDENCE_TIERS:
        raise ValueError(f'unsupported evidence_tier: {evidence_tier}')
    try:
        duration = max(0, int(duration_ms or 0))
    except (TypeError, ValueError):
        duration = 0
    return {
        'event_id': f'evt_{uuid.uuid4().hex[:20]}',
        'run_id': run_id,
        'thread_id': thread_id,
        'seq': int(seq),
        'type': type,
        'ts': iso_now(),
        'step_id': step_id,
        'step_label': step_label,
        'duration_ms': duration,
        'status': status,
        'evidence_tier': evidence_tier,
        'payload': dict(payload or {}),
    }


class RunEventBus:
    """In-process pub/sub for live SSE streams; persisted replay lives in RunStore."""

    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def subscribe(self, run_id: str) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._subscribers.setdefault(run_id, set()).add(queue)
        return queue

    def unsubscribe(self, run_id: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        subs = self._subscribers.get(run_id)
        if subs is None:
            return
        subs.discard(queue)
        if not subs:
            self._subscribers.pop(run_id, None)

    def publish(self, run_id: str, envelope: dict[str, Any]) -> None:
        for queue in list(self._subscribers.get(run_id, set())):
            try:
                queue.put_nowait(envelope)
            except asyncio.QueueFull:  # pragma: no cover - unbounded queues
                pass

    def wake(self, run_id: str) -> None:
        """Wake live SSE followers to re-poll persisted status/events.

        Queue items are wake signals only (iter_events always reads the persisted event log),
        so an empty sentinel is enough after a status transition that has no new event.
        """
        for queue in list(self._subscribers.get(run_id, set())):
            try:
                queue.put_nowait({})
            except asyncio.QueueFull:  # pragma: no cover - unbounded queues
                pass

    def lock_for(self, run_id: str) -> asyncio.Lock:
        lock = self._locks.get(run_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[run_id] = lock
        return lock


class RunEmitter:
    """Creates, persists and publishes contract-shaped SSE events for one run."""

    def __init__(self, *, run_id: str, thread_id: str, store: Any, bus: RunEventBus, start_seq: int = 0) -> None:
        self.run_id = run_id
        self.thread_id = thread_id
        self.store = store
        self.bus = bus
        self._seq = int(start_seq or 0)

    async def emit(
        self,
        type: str,
        *,
        step_id: str | None = None,
        step_label: str | None = None,
        duration_ms: int = 0,
        status: str = 'running',
        evidence_tier: str = 'unknown',
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        # Serialize seq allocation per run so concurrent inbox routes and graph nodes never collide.
        async with self.bus.lock_for(self.run_id):
            persisted_max = await self.store.max_event_seq(self.run_id)
            seq = max(self._seq, int(persisted_max or 0)) + 1
            envelope = build_event(
                run_id=self.run_id,
                thread_id=self.thread_id,
                seq=seq,
                type=type,
                step_id=step_id,
                step_label=step_label,
                duration_ms=duration_ms,
                status=status,
                evidence_tier=evidence_tier,
                payload=payload,
            )
            await self.store.append_event(self.run_id, envelope)
            self._seq = seq
            self.bus.publish(self.run_id, envelope)
            return envelope

    @asynccontextmanager
    async def step(self, step_id: str, step_label: str, *, evidence_tier: str = 'unknown') -> AsyncIterator[dict[str, Any]]:
        started = time.perf_counter()
        await self.emit(
            'step_started',
            step_id=step_id,
            step_label=step_label,
            duration_ms=0,
            status='running',
            evidence_tier=evidence_tier,
        )
        box: dict[str, Any] = {'evidence_tier': evidence_tier, 'status': 'done', 'payload': {}}
        try:
            yield box
        except Exception as exc:
            duration_ms = int((time.perf_counter() - started) * 1000)
            failed_payload = {'error': str(exc)[:500], **dict(box.get('payload') or {})}
            await self.emit(
                'step_completed',
                step_id=step_id,
                step_label=step_label,
                duration_ms=duration_ms,
                status='failed',
                evidence_tier=str(box.get('evidence_tier') or evidence_tier),
                payload=failed_payload,
            )
            raise
        else:
            duration_ms = int((time.perf_counter() - started) * 1000)
            await self.emit(
                'step_completed',
                step_id=step_id,
                step_label=step_label,
                duration_ms=duration_ms,
                status=str(box.get('status') or 'done'),
                evidence_tier=str(box.get('evidence_tier') or evidence_tier),
                payload=dict(box.get('payload') or {}),
            )


def sse_frame(envelope: dict[str, Any]) -> str:
    """Render one contract SSE frame: ``data: <json>\\n\\n``."""
    import json

    return f'data: {json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))}\n\n'
