"""Persistence for Harness collaboration runs, SSE event replay and run_inbox.

SQL store runs strictly inside the Harness-owned database (never Kernel DB).
Memory store is used by unit tests without PostgreSQL.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Protocol

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from app.db import AsyncSessionLocal
from app.models import HarnessRun, HarnessRunEvent, RunInboxItem

RUN_UPDATABLE_FIELDS = {
    'status', 'proposal_id', 'decision', 'report_asset_id', 'error', 'prompt', 'room_id',
}
ACTIVE_STATUSES = ('running', 'awaiting_approval')


class ActiveRunConflictError(RuntimeError):
    """A thread (drawer/goal/room) already has a running or awaiting-approval run."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id(prefix: str) -> str:
    return f'{prefix}_{uuid.uuid4().hex[:24]}'


def _run_dict(row: HarnessRun) -> dict[str, Any]:
    return {
        'id': row.id,
        'run_id': row.id,
        'thread_id': row.thread_id,
        'user_id': row.user_id,
        'tenant_id': row.tenant_id,
        'drawer_id': row.drawer_id,
        'goal_id': row.goal_id,
        'room_id': row.room_id,
        'prompt': row.prompt,
        'status': row.status,
        'proposal_id': row.proposal_id,
        'decision': row.decision,
        'report_asset_id': row.report_asset_id,
        'error': row.error,
        'created_at': row.created_at.isoformat() if row.created_at else None,
        'updated_at': row.updated_at.isoformat() if row.updated_at else None,
    }


def _inbox_dict(row: RunInboxItem) -> dict[str, Any]:
    # Strict projection matching contracts/run-inbox.schema.json (additionalProperties: false).
    return {
        'id': row.id,
        'run_id': row.run_id,
        'content': row.content,
        'mode': row.mode,
        'status': row.status,
        'created_at': row.created_at.isoformat() if row.created_at else None,
        'updated_at': row.updated_at.isoformat() if row.updated_at else None,
    }


def _public_inbox(row: dict[str, Any]) -> dict[str, Any]:
    return {
        'id': row['id'],
        'run_id': row['run_id'],
        'content': row['content'],
        'mode': row['mode'],
        'status': row['status'],
        'created_at': row.get('created_at'),
        'updated_at': row.get('updated_at'),
    }


class RunStore(Protocol):
    async def create_run(self, *, thread_id: str, user_id: str, tenant_id: str, drawer_id: str,
                         goal_id: str, room_id: str | None, prompt: str) -> dict[str, Any]: ...
    async def get_run(self, *, run_id: str, user_id: str) -> dict[str, Any] | None: ...
    async def list_runs_by_status(self, statuses: tuple[str, ...]) -> list[dict[str, Any]]: ...
    async def update_run(self, run_id: str, **fields: Any) -> dict[str, Any] | None: ...
    async def transition_run_status(self, *, run_id: str, expected: str | tuple[str, ...], new: str, **fields: Any) -> bool: ...
    async def append_event(self, run_id: str, envelope: dict[str, Any]) -> None: ...
    async def list_events(self, run_id: str, after_seq: int = 0) -> list[dict[str, Any]]: ...
    async def max_event_seq(self, run_id: str) -> int: ...
    async def create_inbox_item(self, *, run_id: str, tenant_id: str, user_id: str, content: str, mode: str = 'queue') -> dict[str, Any]: ...
    async def list_inbox_items(self, run_id: str, status: str | None = None) -> list[dict[str, Any]]: ...
    async def get_inbox_item(self, *, run_id: str, item_id: str) -> dict[str, Any] | None: ...
    async def transition_inbox_item(self, *, run_id: str, item_id: str, expected: tuple[str, ...], new: str) -> dict[str, Any] | None: ...
    async def consume_inbox_items(self, *, run_id: str, item_ids: list[str]) -> list[str]: ...


class SqlRunStore:
    async def create_run(self, *, thread_id: str, user_id: str, tenant_id: str, drawer_id: str,
                         goal_id: str, room_id: str | None, prompt: str) -> dict[str, Any]:
        # The partial unique index uq_harness_runs_active_thread enforces at most one active
        # (running / awaiting_approval) run per thread at the database level.
        try:
            async with AsyncSessionLocal() as db:
                row = HarnessRun(
                    id=_new_id('run'), thread_id=thread_id, user_id=user_id, tenant_id=tenant_id,
                    drawer_id=drawer_id, goal_id=goal_id, room_id=room_id, prompt=prompt,
                    status='running',
                )
                db.add(row)
                await db.commit()
                await db.refresh(row)
                return _run_dict(row)
        except IntegrityError as exc:
            raise ActiveRunConflictError('该目标已有进行中的协作运行，请先完成或等待其结束') from exc

    async def get_run(self, *, run_id: str, user_id: str) -> dict[str, Any] | None:
        async with AsyncSessionLocal() as db:
            row = await db.scalar(select(HarnessRun).where(
                HarnessRun.id == run_id, HarnessRun.user_id == user_id))
            return _run_dict(row) if row else None

    async def list_runs_by_status(self, statuses: tuple[str, ...]) -> list[dict[str, Any]]:
        wanted = tuple(statuses)
        if not wanted:
            return []
        async with AsyncSessionLocal() as db:
            rows = (await db.execute(
                select(HarnessRun).where(HarnessRun.status.in_(wanted))
                .order_by(HarnessRun.created_at.asc(), HarnessRun.id.asc())
            )).scalars().all()
            return [_run_dict(r) for r in rows]

    async def update_run(self, run_id: str, **fields: Any) -> dict[str, Any] | None:
        clean = {k: v for k, v in fields.items() if k in RUN_UPDATABLE_FIELDS}
        async with AsyncSessionLocal() as db:
            row = await db.scalar(select(HarnessRun).where(HarnessRun.id == run_id))
            if row is None:
                return None
            for key, value in clean.items():
                setattr(row, key, value)
            row.updated_at = datetime.now(timezone.utc)
            await db.commit()
            await db.refresh(row)
            return _run_dict(row)

    async def transition_run_status(self, *, run_id: str, expected: str | tuple[str, ...],
                                    new: str, **fields: Any) -> bool:
        expected_statuses = (expected,) if isinstance(expected, str) else tuple(expected)
        clean = {k: v for k, v in fields.items() if k in RUN_UPDATABLE_FIELDS and k != 'status'}
        clean['status'] = new
        clean['updated_at'] = datetime.now(timezone.utc)
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                update(HarnessRun)
                .where(HarnessRun.id == run_id, HarnessRun.status.in_(expected_statuses))
                .values(**clean)
            )
            await db.commit()
            return int(result.rowcount or 0) > 0

    async def append_event(self, run_id: str, envelope: dict[str, Any]) -> None:
        async with AsyncSessionLocal() as db:
            db.add(HarnessRunEvent(
                id=str(envelope['event_id']),
                run_id=run_id,
                seq=int(envelope['seq']),
                type=str(envelope['type']),
                payload_json=envelope,
            ))
            await db.commit()

    async def list_events(self, run_id: str, after_seq: int = 0) -> list[dict[str, Any]]:
        async with AsyncSessionLocal() as db:
            rows = (await db.execute(
                select(HarnessRunEvent)
                .where(HarnessRunEvent.run_id == run_id, HarnessRunEvent.seq > int(after_seq or 0))
                .order_by(HarnessRunEvent.seq.asc())
            )).scalars().all()
            return [dict(r.payload_json or {}) for r in rows]

    async def max_event_seq(self, run_id: str) -> int:
        async with AsyncSessionLocal() as db:
            value = await db.scalar(
                select(func.max(HarnessRunEvent.seq)).where(HarnessRunEvent.run_id == run_id))
            return int(value or 0)

    async def create_inbox_item(self, *, run_id: str, tenant_id: str, user_id: str,
                                content: str, mode: str = 'queue') -> dict[str, Any]:
        async with AsyncSessionLocal() as db:
            row = RunInboxItem(
                id=_new_id('inbox'), run_id=run_id, tenant_id=tenant_id, user_id=user_id,
                content=content, mode=mode, status='queued',
            )
            db.add(row)
            await db.commit()
            await db.refresh(row)
            return _inbox_dict(row)

    async def list_inbox_items(self, run_id: str, status: str | None = None) -> list[dict[str, Any]]:
        async with AsyncSessionLocal() as db:
            stmt = select(RunInboxItem).where(RunInboxItem.run_id == run_id)
            if status:
                stmt = stmt.where(RunInboxItem.status == status)
            rows = (await db.execute(stmt.order_by(RunInboxItem.created_at.asc(), RunInboxItem.id.asc()))).scalars().all()
            return [_inbox_dict(r) for r in rows]

    async def get_inbox_item(self, *, run_id: str, item_id: str) -> dict[str, Any] | None:
        async with AsyncSessionLocal() as db:
            row = await db.scalar(select(RunInboxItem).where(
                RunInboxItem.run_id == run_id, RunInboxItem.id == item_id))
            return _inbox_dict(row) if row else None

    async def transition_inbox_item(self, *, run_id: str, item_id: str,
                                    expected: tuple[str, ...], new: str) -> dict[str, Any] | None:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                update(RunInboxItem)
                .where(RunInboxItem.run_id == run_id, RunInboxItem.id == item_id,
                       RunInboxItem.status.in_(tuple(expected)))
                .values(status=new, updated_at=datetime.now(timezone.utc))
            )
            await db.commit()
            if int(result.rowcount or 0) == 0:
                return None
            row = await db.scalar(select(RunInboxItem).where(RunInboxItem.id == item_id))
            return _inbox_dict(row) if row else None

    async def consume_inbox_items(self, *, run_id: str, item_ids: list[str]) -> list[str]:
        if not item_ids:
            return []
        async with AsyncSessionLocal() as db:
            rows = (await db.execute(
                select(RunInboxItem).where(
                    RunInboxItem.run_id == run_id,
                    RunInboxItem.id.in_(list(item_ids)),
                    RunInboxItem.status == 'promoted',
                ).order_by(RunInboxItem.created_at.asc())
            )).scalars().all()
            consumed: list[str] = []
            now = datetime.now(timezone.utc)
            for row in rows:
                row.status = 'consumed'
                row.updated_at = now
                consumed.append(row.id)
            if consumed:
                await db.commit()
            return consumed


class MemoryRunStore:
    """In-memory RunStore for tests; mirrors SQL behaviour including atomic transitions."""

    def __init__(self) -> None:
        self.runs: dict[str, dict[str, Any]] = {}
        self.events: dict[str, list[dict[str, Any]]] = {}
        self.inbox: dict[str, dict[str, Any]] = {}

    async def create_run(self, *, thread_id: str, user_id: str, tenant_id: str, drawer_id: str,
                         goal_id: str, room_id: str | None, prompt: str) -> dict[str, Any]:
        if any(r['thread_id'] == thread_id and r['status'] in ACTIVE_STATUSES for r in self.runs.values()):
            raise ActiveRunConflictError('该目标已有进行中的协作运行，请先完成或等待其结束')
        run_id = _new_id('run')
        now = _now_iso()
        row = {
            'id': run_id, 'run_id': run_id, 'thread_id': thread_id, 'user_id': user_id,
            'tenant_id': tenant_id, 'drawer_id': drawer_id, 'goal_id': goal_id,
            'room_id': room_id, 'prompt': prompt, 'status': 'running', 'proposal_id': None,
            'decision': None, 'report_asset_id': None, 'error': None,
            'created_at': now, 'updated_at': now,
        }
        self.runs[run_id] = row
        self.events[run_id] = []
        return dict(row)

    async def get_run(self, *, run_id: str, user_id: str) -> dict[str, Any] | None:
        row = self.runs.get(run_id)
        if row is None or row['user_id'] != user_id:
            return None
        return dict(row)

    async def list_runs_by_status(self, statuses: tuple[str, ...]) -> list[dict[str, Any]]:
        wanted = tuple(statuses)
        rows = [dict(r) for r in self.runs.values() if r['status'] in wanted]
        return sorted(rows, key=lambda r: (str(r.get('created_at') or ''), str(r.get('id') or '')))

    async def update_run(self, run_id: str, **fields: Any) -> dict[str, Any] | None:
        row = self.runs.get(run_id)
        if row is None:
            return None
        for key, value in fields.items():
            if key in RUN_UPDATABLE_FIELDS:
                row[key] = value
        row['updated_at'] = _now_iso()
        return dict(row)

    async def transition_run_status(self, *, run_id: str, expected: str | tuple[str, ...],
                                    new: str, **fields: Any) -> bool:
        row = self.runs.get(run_id)
        expected_statuses = (expected,) if isinstance(expected, str) else tuple(expected)
        if row is None or row['status'] not in expected_statuses:
            return False
        for key, value in fields.items():
            if key in RUN_UPDATABLE_FIELDS and key != 'status':
                row[key] = value
        row['status'] = new
        row['updated_at'] = _now_iso()
        return True

    async def append_event(self, run_id: str, envelope: dict[str, Any]) -> None:
        self.events.setdefault(run_id, []).append(dict(envelope))

    async def list_events(self, run_id: str, after_seq: int = 0) -> list[dict[str, Any]]:
        rows = [dict(e) for e in self.events.get(run_id, []) if int(e.get('seq') or 0) > int(after_seq or 0)]
        return sorted(rows, key=lambda e: int(e.get('seq') or 0))

    async def max_event_seq(self, run_id: str) -> int:
        rows = self.events.get(run_id, [])
        return max((int(e.get('seq') or 0) for e in rows), default=0)

    async def create_inbox_item(self, *, run_id: str, tenant_id: str, user_id: str,
                                content: str, mode: str = 'queue') -> dict[str, Any]:
        item_id = _new_id('inbox')
        now = _now_iso()
        row = {
            'id': item_id, 'run_id': run_id, 'tenant_id': tenant_id, 'user_id': user_id,
            'content': content, 'mode': mode, 'status': 'queued',
            'created_at': now, 'updated_at': now,
        }
        self.inbox[item_id] = row
        return _public_inbox(row)

    async def list_inbox_items(self, run_id: str, status: str | None = None) -> list[dict[str, Any]]:
        rows = [dict(i) for i in self.inbox.values() if i['run_id'] == run_id]
        if status:
            rows = [i for i in rows if i['status'] == status]
        ordered = sorted(rows, key=lambda i: (i['created_at'], i['id']))
        return [_public_inbox(i) for i in ordered]

    async def get_inbox_item(self, *, run_id: str, item_id: str) -> dict[str, Any] | None:
        row = self.inbox.get(item_id)
        if row is None or row['run_id'] != run_id:
            return None
        return _public_inbox(row)

    async def transition_inbox_item(self, *, run_id: str, item_id: str,
                                    expected: tuple[str, ...], new: str) -> dict[str, Any] | None:
        row = self.inbox.get(item_id)
        if row is None or row['run_id'] != run_id or row['status'] not in tuple(expected):
            return None
        row['status'] = new
        row['updated_at'] = _now_iso()
        return _public_inbox(row)

    async def consume_inbox_items(self, *, run_id: str, item_ids: list[str]) -> list[str]:
        consumed: list[str] = []
        for item_id in item_ids:
            row = self.inbox.get(item_id)
            if row and row['run_id'] == run_id and row['status'] == 'promoted':
                row['status'] = 'consumed'
                row['updated_at'] = _now_iso()
                consumed.append(item_id)
        return consumed
