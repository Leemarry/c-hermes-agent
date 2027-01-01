"""Persistence for Harness collaboration runs, SSE event replay and run_inbox."""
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
    'mode', 'task_id', 'executor_kind', 'output_format', 'deliverable_asset_id',
    'hosting_tier', 'tokens_in', 'tokens_out', 'cost_cents', 'tool_count', 'pending_action_json',
}
ACTIVE_STATUSES = ('queued', 'running', 'awaiting_approval')


class ActiveRunConflictError(RuntimeError):
    """A thread (drawer/goal/room) already has a running or awaiting-approval run."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id(prefix: str) -> str:
    return f'{prefix}_{uuid.uuid4().hex[:24]}'


def _run_dict(row: HarnessRun) -> dict[str, Any]:
    tokens_in = int(getattr(row, 'tokens_in', 0) or 0)
    tokens_out = int(getattr(row, 'tokens_out', 0) or 0)
    return {
        'id': row.id, 'run_id': row.id, 'thread_id': row.thread_id, 'user_id': row.user_id,
        'tenant_id': row.tenant_id, 'drawer_id': row.drawer_id, 'goal_id': row.goal_id,
        'room_id': row.room_id, 'prompt': row.prompt, 'mode': getattr(row, 'mode', 'breakdown') or 'breakdown',
        'task_id': getattr(row, 'task_id', None),
        'executor_kind': getattr(row, 'executor_kind', None),
        'output_format': getattr(row, 'output_format', None),
        'deliverable_asset_id': getattr(row, 'deliverable_asset_id', None),
        'attempt_number': int(getattr(row, 'attempt_number', 1) or 1),
        'hosting_tier': getattr(row, 'hosting_tier', 'cloud_confirm') or 'cloud_confirm',
        'tokens_in': tokens_in, 'tokens_out': tokens_out, 'total_tokens': tokens_in + tokens_out,
        'cost_cents': getattr(row, 'cost_cents', None),
        'tool_count': int(getattr(row, 'tool_count', 0) or 0),
        'pending_action_json': getattr(row, 'pending_action_json', None),
        'parent_run_id': getattr(row, 'parent_run_id', None),
        'status': row.status, 'proposal_id': row.proposal_id,
        'decision': row.decision, 'report_asset_id': row.report_asset_id, 'error': row.error,
        'created_at': row.created_at.isoformat() if row.created_at else None,
        'updated_at': row.updated_at.isoformat() if row.updated_at else None,
    }


def _public_inbox(data: Any) -> dict[str, Any]:
    get = (lambda k: data.get(k)) if isinstance(data, dict) else (lambda k: getattr(data, k).isoformat() if getattr(data, k) and k.endswith('_at') else getattr(data, k))
    return {k: get(k) for k in ('id', 'run_id', 'content', 'mode', 'status', 'created_at', 'updated_at')}


class RunStore(Protocol):
    async def create_run(self, *, thread_id: str, user_id: str, tenant_id: str, drawer_id: str, goal_id: str, room_id: str | None, prompt: str, mode: str = 'breakdown', hosting_tier: str = 'cloud_confirm', parent_run_id: str | None = None, task_id: str | None = None, executor_kind: str | None = None, output_format: str | None = None, initial_status: str = 'running') -> dict[str, Any]: ...
    async def get_run(self, *, run_id: str, user_id: str | None = None) -> dict[str, Any] | None: ...
    async def get_active_run_by_thread(self, thread_id: str) -> dict[str, Any] | None: ...
    async def list_runs(self, *, drawer_id: str, goal_id: str | None = None, active_only: bool = False, limit: int = 50) -> list[dict[str, Any]]: ...
    async def list_runs_by_status(self, statuses: tuple[str, ...]) -> list[dict[str, Any]]: ...
    async def update_run(self, run_id: str, **fields: Any) -> dict[str, Any] | None: ...
    async def transition_run_status(self, *, run_id: str, expected: str | tuple[str, ...], new: str, **fields: Any) -> bool: ...
    async def append_event(self, run_id: str, envelope: dict[str, Any]) -> None: ...
    async def list_events(self, run_id: str, after_seq: int = 0) -> list[dict[str, Any]]: ...
    async def max_event_seq(self, run_id: str) -> int: ...
    async def create_inbox_item(self, *, run_id: str, tenant_id: str, user_id: str, content: str, mode: str = 'queue') -> dict[str, Any]: ...
    async def list_inbox_items(self, run_id: str, status: str | None = None) -> list[dict[str, Any]]: ...
    async def list_steerable_inbox_items(self, run_id: str) -> list[dict[str, Any]]: ...
    async def get_inbox_item(self, *, run_id: str, item_id: str) -> dict[str, Any] | None: ...
    async def update_inbox_mode(self, *, run_id: str, item_id: str, mode: str) -> dict[str, Any] | None: ...
    async def transition_inbox_item(self, *, run_id: str, item_id: str, expected: tuple[str, ...], new: str) -> dict[str, Any] | None: ...
    async def consume_inbox_items(self, *, run_id: str, item_ids: list[str]) -> list[str]: ...
    async def claim_next_queued_item(self, *, run_id: str) -> dict[str, Any] | None: ...
    async def count_auto_continue_depth(self, *, run_id: str, max_depth: int = 10) -> int: ...


class SqlRunStore:
    async def create_run(self, *, thread_id: str, user_id: str, tenant_id: str, drawer_id: str,
                         goal_id: str, room_id: str | None, prompt: str,
                         mode: str = 'breakdown', hosting_tier: str = 'cloud_confirm',
                         parent_run_id: str | None = None, task_id: str | None = None,
                         executor_kind: str | None = None, output_format: str | None = None,
                         initial_status: str = 'running') -> dict[str, Any]:
        try:
            async with AsyncSessionLocal() as db:
                prev_count = int((await db.scalar(select(func.count(HarnessRun.id)).where(HarnessRun.thread_id == thread_id))) or 0)
                row = HarnessRun(
                    id=_new_id('run'), thread_id=thread_id, user_id=user_id, tenant_id=tenant_id,
                    drawer_id=drawer_id, goal_id=goal_id, room_id=room_id, prompt=prompt,
                    mode=mode, task_id=task_id, executor_kind=executor_kind, output_format=output_format,
                    attempt_number=prev_count + 1, hosting_tier=hosting_tier,
                    parent_run_id=parent_run_id, status=initial_status,
                )
                db.add(row); await db.commit(); await db.refresh(row)
                return _run_dict(row)
        except IntegrityError as exc:
            raise ActiveRunConflictError('该目标已有进行中的协作运行，请先完成或等待其结束') from exc

    async def get_run(self, *, run_id: str, user_id: str | None = None) -> dict[str, Any] | None:
        async with AsyncSessionLocal() as db:
            stmt = select(HarnessRun).where(HarnessRun.id == run_id)
            if user_id is not None:
                stmt = stmt.where(HarnessRun.user_id == user_id)
            row = await db.scalar(stmt)
            return _run_dict(row) if row else None

    async def get_active_run_by_thread(self, thread_id: str) -> dict[str, Any] | None:
        async with AsyncSessionLocal() as db:
            row = await db.scalar(select(HarnessRun).where(HarnessRun.thread_id == thread_id, HarnessRun.status.in_(ACTIVE_STATUSES))
                                  .order_by(HarnessRun.created_at.desc(), HarnessRun.id.desc()).limit(1))
            return _run_dict(row) if row else None

    async def list_runs(self, *, drawer_id: str, goal_id: str | None = None,
                        active_only: bool = False, limit: int = 50) -> list[dict[str, Any]]:
        safe_limit = max(1, min(200, int(limit or 50)))
        async with AsyncSessionLocal() as db:
            stmt = select(HarnessRun).where(HarnessRun.drawer_id == drawer_id)
            if goal_id:
                stmt = stmt.where(HarnessRun.goal_id == goal_id)
            if active_only:
                stmt = stmt.where(HarnessRun.status.in_(ACTIVE_STATUSES))
            rows = (await db.execute(stmt.order_by(HarnessRun.updated_at.desc(), HarnessRun.id.desc()).limit(safe_limit))).scalars().all()
            return [_run_dict(r) for r in rows]

    async def list_runs_by_status(self, statuses: tuple[str, ...]) -> list[dict[str, Any]]:
        if not statuses:
            return []
        async with AsyncSessionLocal() as db:
            rows = (await db.execute(select(HarnessRun).where(HarnessRun.status.in_(tuple(statuses)))
                                     .order_by(HarnessRun.created_at.asc(), HarnessRun.id.asc()))).scalars().all()
            return [_run_dict(r) for r in rows]

    async def update_run(self, run_id: str, **fields: Any) -> dict[str, Any] | None:
        clean = {k: v for k, v in fields.items() if k in RUN_UPDATABLE_FIELDS}
        async with AsyncSessionLocal() as db:
            row = await db.scalar(select(HarnessRun).where(HarnessRun.id == run_id))
            if row is None:
                return None
            for k, v in clean.items():
                setattr(row, k, v)
            row.updated_at = datetime.now(timezone.utc)
            await db.commit(); await db.refresh(row)
            return _run_dict(row)

    async def transition_run_status(self, *, run_id: str, expected: str | tuple[str, ...], new: str, **fields: Any) -> bool:
        expected_statuses = (expected,) if isinstance(expected, str) else tuple(expected)
        clean = {k: v for k, v in fields.items() if k in RUN_UPDATABLE_FIELDS and k != 'status'}
        clean.update({'status': new, 'updated_at': datetime.now(timezone.utc)})
        async with AsyncSessionLocal() as db:
            res = await db.execute(update(HarnessRun).where(HarnessRun.id == run_id, HarnessRun.status.in_(expected_statuses)).values(**clean))
            await db.commit()
            return int(res.rowcount or 0) > 0

    async def append_event(self, run_id: str, envelope: dict[str, Any]) -> None:
        async with AsyncSessionLocal() as db:
            db.add(HarnessRunEvent(id=str(envelope['event_id']), run_id=run_id, seq=int(envelope['seq']),
                                   type=str(envelope['type']), payload_json=envelope))
            await db.commit()

    async def list_events(self, run_id: str, after_seq: int = 0) -> list[dict[str, Any]]:
        async with AsyncSessionLocal() as db:
            rows = (await db.execute(select(HarnessRunEvent).where(HarnessRunEvent.run_id == run_id, HarnessRunEvent.seq > int(after_seq or 0))
                                     .order_by(HarnessRunEvent.seq.asc()))).scalars().all()
            return [dict(r.payload_json or {}) for r in rows]

    async def max_event_seq(self, run_id: str) -> int:
        async with AsyncSessionLocal() as db:
            return int((await db.scalar(select(func.max(HarnessRunEvent.seq)).where(HarnessRunEvent.run_id == run_id))) or 0)

    async def create_inbox_item(self, *, run_id: str, tenant_id: str, user_id: str, content: str, mode: str = 'queue') -> dict[str, Any]:
        safe_mode = mode if mode in ('queue', 'steer') else 'queue'
        async with AsyncSessionLocal() as db:
            row = RunInboxItem(id=_new_id('inbox'), run_id=run_id, tenant_id=tenant_id, user_id=user_id, content=content, mode=safe_mode, status='queued')
            db.add(row); await db.commit(); await db.refresh(row)
            return _public_inbox(row)

    async def list_inbox_items(self, run_id: str, status: str | None = None) -> list[dict[str, Any]]:
        async with AsyncSessionLocal() as db:
            stmt = select(RunInboxItem).where(RunInboxItem.run_id == run_id)
            if status:
                stmt = stmt.where(RunInboxItem.status == status)
            rows = (await db.execute(stmt.order_by(RunInboxItem.created_at.asc(), RunInboxItem.id.asc()))).scalars().all()
            return [_public_inbox(r) for r in rows]

    async def list_steerable_inbox_items(self, run_id: str) -> list[dict[str, Any]]:
        from sqlalchemy import and_, or_

        async with AsyncSessionLocal() as db:
            stmt = select(RunInboxItem).where(
                RunInboxItem.run_id == run_id,
                or_(
                    RunInboxItem.status == 'promoted',
                    and_(RunInboxItem.status == 'queued', RunInboxItem.mode == 'steer'),
                ),
            ).order_by(RunInboxItem.created_at.asc(), RunInboxItem.id.asc())
            rows = (await db.execute(stmt)).scalars().all()
            return [_public_inbox(r) for r in rows]

    async def get_inbox_item(self, *, run_id: str, item_id: str) -> dict[str, Any] | None:
        async with AsyncSessionLocal() as db:
            row = await db.scalar(select(RunInboxItem).where(RunInboxItem.run_id == run_id, RunInboxItem.id == item_id))
            return _public_inbox(row) if row else None

    async def update_inbox_mode(self, *, run_id: str, item_id: str, mode: str) -> dict[str, Any] | None:
        safe_mode = mode if mode in ('queue', 'steer') else 'queue'
        async with AsyncSessionLocal() as db:
            res = await db.execute(
                update(RunInboxItem).where(
                    RunInboxItem.run_id == run_id,
                    RunInboxItem.id == item_id,
                    RunInboxItem.status == 'queued',
                ).values(mode=safe_mode, updated_at=datetime.now(timezone.utc))
            )
            await db.commit()
            if int(res.rowcount or 0) == 0:
                return None
            row = await db.scalar(select(RunInboxItem).where(RunInboxItem.id == item_id))
            return _public_inbox(row) if row else None

    async def transition_inbox_item(self, *, run_id: str, item_id: str, expected: tuple[str, ...], new: str) -> dict[str, Any] | None:
        async with AsyncSessionLocal() as db:
            res = await db.execute(update(RunInboxItem).where(RunInboxItem.run_id == run_id, RunInboxItem.id == item_id,
                                                              RunInboxItem.status.in_(tuple(expected))).values(status=new, updated_at=datetime.now(timezone.utc)))
            await db.commit()
            if int(res.rowcount or 0) == 0:
                return None
            row = await db.scalar(select(RunInboxItem).where(RunInboxItem.id == item_id))
            return _public_inbox(row) if row else None

    async def consume_inbox_items(self, *, run_id: str, item_ids: list[str]) -> list[str]:
        if not item_ids:
            return []
        from sqlalchemy import and_, or_

        async with AsyncSessionLocal() as db:
            rows = (await db.execute(
                select(RunInboxItem).where(
                    RunInboxItem.run_id == run_id,
                    RunInboxItem.id.in_(list(item_ids)),
                    or_(
                        RunInboxItem.status == 'promoted',
                        and_(RunInboxItem.status == 'queued', RunInboxItem.mode == 'steer'),
                    ),
                ).order_by(RunInboxItem.created_at.asc(), RunInboxItem.id.asc())
            )).scalars().all()
            now, consumed = datetime.now(timezone.utc), []
            for row in rows:
                row.status, row.updated_at = 'consumed', now
                consumed.append(row.id)
            if consumed:
                await db.commit()
            return consumed

    async def claim_next_queued_item(self, *, run_id: str) -> dict[str, Any] | None:
        async with AsyncSessionLocal() as db:
            row = await db.scalar(
                select(RunInboxItem).where(
                    RunInboxItem.run_id == run_id,
                    RunInboxItem.status == 'queued',
                    RunInboxItem.mode == 'queue',
                ).order_by(RunInboxItem.created_at.asc(), RunInboxItem.id.asc()).limit(1).with_for_update()
            )
            if row is None:
                return None
            row.status = 'consumed'
            row.updated_at = datetime.now(timezone.utc)
            await db.commit()
            await db.refresh(row)
            return _public_inbox(row)

    async def count_auto_continue_depth(self, *, run_id: str, max_depth: int = 10) -> int:
        depth = 0
        current_id: str | None = run_id
        seen: set[str] = set()
        async with AsyncSessionLocal() as db:
            while current_id and current_id not in seen and depth < max_depth:
                seen.add(current_id)
                parent_id = await db.scalar(select(HarnessRun.parent_run_id).where(HarnessRun.id == current_id))
                if not parent_id:
                    break
                depth += 1
                current_id = str(parent_id)
        return depth


class MemoryRunStore:
    """In-memory RunStore for unit tests; mirrors SQL behaviour."""

    def __init__(self) -> None:
        self.runs: dict[str, dict[str, Any]] = {}
        self.events: dict[str, list[dict[str, Any]]] = {}
        self.inbox: dict[str, dict[str, Any]] = {}

    async def create_run(self, *, thread_id: str, user_id: str, tenant_id: str, drawer_id: str,
                         goal_id: str, room_id: str | None, prompt: str,
                         mode: str = 'breakdown', hosting_tier: str = 'cloud_confirm',
                         parent_run_id: str | None = None, task_id: str | None = None,
                         executor_kind: str | None = None, output_format: str | None = None,
                         initial_status: str = 'running') -> dict[str, Any]:
        if any(r['thread_id'] == thread_id and r['status'] in ACTIVE_STATUSES for r in self.runs.values()):
            raise ActiveRunConflictError('该目标已有进行中的协作运行，请先完成或等待其结束')
        prev_count = sum(1 for r in self.runs.values() if r['thread_id'] == thread_id)
        run_id, now = _new_id('run'), _now_iso()
        row = {
            'id': run_id, 'run_id': run_id, 'thread_id': thread_id, 'user_id': user_id, 'tenant_id': tenant_id,
            'drawer_id': drawer_id, 'goal_id': goal_id, 'room_id': room_id, 'prompt': prompt,
            'mode': mode, 'task_id': task_id, 'executor_kind': executor_kind, 'output_format': output_format,
            'deliverable_asset_id': None, 'attempt_number': prev_count + 1, 'hosting_tier': hosting_tier,
            'tokens_in': 0, 'tokens_out': 0, 'total_tokens': 0, 'cost_cents': None, 'tool_count': 0,
            'pending_action_json': None, 'parent_run_id': parent_run_id,
            'status': initial_status, 'proposal_id': None, 'decision': None, 'report_asset_id': None, 'error': None,
            'created_at': now, 'updated_at': now,
        }
        self.runs[run_id], self.events[run_id] = row, []
        return dict(row)

    async def get_run(self, *, run_id: str, user_id: str | None = None) -> dict[str, Any] | None:
        row = self.runs.get(run_id)
        return dict(row) if (row and (user_id is None or row['user_id'] == user_id)) else None

    async def get_active_run_by_thread(self, thread_id: str) -> dict[str, Any] | None:
        active = [r for r in self.runs.values() if r['thread_id'] == thread_id and r['status'] in ACTIVE_STATUSES]
        active.sort(key=lambda r: (str(r.get('created_at') or ''), str(r.get('id') or '')), reverse=True)
        return dict(active[0]) if active else None

    async def list_runs(self, *, drawer_id: str, goal_id: str | None = None,
                        active_only: bool = False, limit: int = 50) -> list[dict[str, Any]]:
        safe_limit = max(1, min(200, int(limit or 50)))
        rows = [
            dict(r) for r in self.runs.values()
            if r['drawer_id'] == drawer_id
            and (not goal_id or r['goal_id'] == goal_id)
            and (not active_only or r['status'] in ACTIVE_STATUSES)
        ]
        rows.sort(key=lambda r: (str(r.get('updated_at') or ''), str(r.get('id') or '')), reverse=True)
        return rows[:safe_limit]

    async def list_runs_by_status(self, statuses: tuple[str, ...]) -> list[dict[str, Any]]:
        rows = [dict(r) for r in self.runs.values() if r['status'] in tuple(statuses)]
        return sorted(rows, key=lambda r: (str(r.get('created_at') or ''), str(r.get('id') or '')))

    async def update_run(self, run_id: str, **fields: Any) -> dict[str, Any] | None:
        row = self.runs.get(run_id)
        if row is None:
            return None
        row.update({k: v for k, v in fields.items() if k in RUN_UPDATABLE_FIELDS}, updated_at=_now_iso())
        row['total_tokens'] = int(row.get('tokens_in') or 0) + int(row.get('tokens_out') or 0)
        return dict(row)

    async def transition_run_status(self, *, run_id: str, expected: str | tuple[str, ...], new: str, **fields: Any) -> bool:
        row = self.runs.get(run_id)
        if row is None or row['status'] not in ((expected,) if isinstance(expected, str) else tuple(expected)):
            return False
        row.update({k: v for k, v in fields.items() if k in RUN_UPDATABLE_FIELDS and k != 'status'}, status=new, updated_at=_now_iso())
        row['total_tokens'] = int(row.get('tokens_in') or 0) + int(row.get('tokens_out') or 0)
        return True

    async def append_event(self, run_id: str, envelope: dict[str, Any]) -> None:
        self.events.setdefault(run_id, []).append(dict(envelope))

    async def list_events(self, run_id: str, after_seq: int = 0) -> list[dict[str, Any]]:
        return sorted([dict(e) for e in self.events.get(run_id, []) if int(e.get('seq') or 0) > int(after_seq or 0)],
                      key=lambda e: int(e.get('seq') or 0))

    async def max_event_seq(self, run_id: str) -> int:
        return max((int(e.get('seq') or 0) for e in self.events.get(run_id, [])), default=0)

    async def create_inbox_item(self, *, run_id: str, tenant_id: str, user_id: str, content: str, mode: str = 'queue') -> dict[str, Any]:
        safe_mode = mode if mode in ('queue', 'steer') else 'queue'
        item_id, now = _new_id('inbox'), _now_iso()
        row = {'id': item_id, 'run_id': run_id, 'tenant_id': tenant_id, 'user_id': user_id,
               'content': content, 'mode': safe_mode, 'status': 'queued', 'created_at': now, 'updated_at': now}
        self.inbox[item_id] = row
        return _public_inbox(row)

    async def list_inbox_items(self, run_id: str, status: str | None = None) -> list[dict[str, Any]]:
        rows = [i for i in self.inbox.values() if i['run_id'] == run_id and (not status or i['status'] == status)]
        return [_public_inbox(i) for i in sorted(rows, key=lambda i: (i['created_at'], i['id']))]

    async def list_steerable_inbox_items(self, run_id: str) -> list[dict[str, Any]]:
        rows = [
            i for i in self.inbox.values()
            if i['run_id'] == run_id and (i['status'] == 'promoted' or (i['status'] == 'queued' and i.get('mode') == 'steer'))
        ]
        return [_public_inbox(i) for i in sorted(rows, key=lambda i: (i['created_at'], i['id']))]

    async def get_inbox_item(self, *, run_id: str, item_id: str) -> dict[str, Any] | None:
        row = self.inbox.get(item_id)
        return _public_inbox(row) if (row and row['run_id'] == run_id) else None

    async def update_inbox_mode(self, *, run_id: str, item_id: str, mode: str) -> dict[str, Any] | None:
        row = self.inbox.get(item_id)
        if row is None or row['run_id'] != run_id or row['status'] != 'queued':
            return None
        row.update({'mode': mode if mode in ('queue', 'steer') else 'queue', 'updated_at': _now_iso()})
        return _public_inbox(row)

    async def transition_inbox_item(self, *, run_id: str, item_id: str, expected: tuple[str, ...], new: str) -> dict[str, Any] | None:
        row = self.inbox.get(item_id)
        if row is None or row['run_id'] != run_id or row['status'] not in tuple(expected):
            return None
        row.update({'status': new, 'updated_at': _now_iso()})
        return _public_inbox(row)

    async def consume_inbox_items(self, *, run_id: str, item_ids: list[str]) -> list[str]:
        consumed = []
        for item_id in item_ids:
            row = self.inbox.get(item_id)
            if row and row['run_id'] == run_id and (row['status'] == 'promoted' or (row['status'] == 'queued' and row.get('mode') == 'steer')):
                row.update({'status': 'consumed', 'updated_at': _now_iso()})
                consumed.append(item_id)
        return consumed

    async def claim_next_queued_item(self, *, run_id: str) -> dict[str, Any] | None:
        candidates = [i for i in self.inbox.values() if i['run_id'] == run_id and i['status'] == 'queued' and i.get('mode', 'queue') == 'queue']
        if not candidates:
            return None
        candidates.sort(key=lambda i: (i['created_at'], i['id']))
        row = candidates[0]
        row.update({'status': 'consumed', 'updated_at': _now_iso()})
        return _public_inbox(row)

    async def count_auto_continue_depth(self, *, run_id: str, max_depth: int = 10) -> int:
        depth = 0
        current_id: str | None = run_id
        seen: set[str] = set()
        while current_id and current_id not in seen and depth < max_depth:
            seen.add(current_id)
            row = self.runs.get(current_id)
            parent_id = row.get('parent_run_id') if row else None
            if not parent_id:
                break
            depth += 1
            current_id = str(parent_id)
        return depth
