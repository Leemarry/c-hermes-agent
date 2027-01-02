"""Scheduled due-soon and overdue reminder scanner for collaboration tasks (Round 1 W4)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import EventDelivery
from app.models.collab import CollabGoal, CollabTask
from app.models.drawer import Drawer
from app.services.collab_service import ensure_utc, get_task_assignee_map
from app.services.event_service import publish_event

from app.core.platform_limits import default_limit

DUE_SOON_WINDOW_HOURS = default_limit('due_soon_window_hours')


def due_reminder_dedupe_key(task_id: uuid.UUID, *, day_iso: str, kind: str) -> str:
    return f'collab_due:{task_id}:{day_iso}:{kind}'


async def run_due_collab_task_reminders(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    due_soon_hours: int = DUE_SOON_WINDOW_HOURS,
) -> int:
    """Emit idempotent per-day notifications for overdue or soon-due tasks in active collab drawers."""
    current = ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    assert current is not None
    cutoff = current + timedelta(hours=max(1, int(due_soon_hours)))
    day_iso = current.strftime('%Y-%m-%d')

    rows = (
        await db.execute(
            select(CollabTask, CollabGoal, Drawer)
            .join(CollabGoal, CollabGoal.id == CollabTask.goal_id)
            .join(Drawer, Drawer.id == CollabTask.drawer_id)
            .where(
                Drawer.drawer_type == 'collab',
                Drawer.status == 'active',
                CollabGoal.status != 'archived',
                CollabTask.status != 'done',
                CollabTask.due_at.is_not(None),
                CollabTask.due_at <= cutoff,
            )
            .order_by(CollabTask.due_at.asc(), CollabTask.id.asc())
        )
    ).all()
    if not rows:
        return 0

    tenant_ids = list({t.tenant_id for t, _, _ in rows})
    assignee_map: dict[uuid.UUID, list[uuid.UUID]] = {}
    for tid in tenant_ids:
        tid_task_ids = [t.id for t, _, _ in rows if t.tenant_id == tid]
        assignee_map.update(await get_task_assignee_map(db, tenant_id=tid, task_ids=tid_task_ids))

    existing_rows = (
        (
            await db.execute(
                select(EventDelivery.payload_json).where(
                    EventDelivery.tenant_id.in_(tenant_ids),
                    EventDelivery.event_type == 'collab.task.due_reminder',
                )
            )
        )
        .scalars()
        .all()
    )
    existing_keys: set[str] = set()
    for p in existing_rows:
        if not isinstance(p, dict):
            continue
        ctx = p.get('context') if isinstance(p.get('context'), dict) else {}
        key = p.get('dedupe_key') or ctx.get('dedupe_key')
        if key:
            existing_keys.add(str(key))

    sent_count = 0
    for task, goal, drawer in rows:
        due_utc = ensure_utc(task.due_at)
        if due_utc is None:
            continue
        kind = 'overdue' if due_utc < current else 'soon'
        dedupe_key = due_reminder_dedupe_key(task.id, day_iso=day_iso, kind=kind)
        if dedupe_key in existing_keys:
            continue
        assignees = assignee_map.get(task.id) or (
            [task.assignee_user_id] if task.assignee_user_id is not None else []
        )
        recipients = list(dict.fromkeys([*assignees, goal.owner_user_id]))
        if not recipients:
            continue
        prefix = '已逾期' if kind == 'overdue' else '24 小时内即将到期'
        summary = f'任务「{task.title}」{prefix}（目标：{goal.title}）'
        await publish_event(
            db,
            event_type='collab.task.due_reminder',
            summary=summary[:240],
            recipient_user_ids=recipients,
            drawer_id=drawer.id,
            context={
                'dedupe_key': dedupe_key,
                'kind': kind,
                'task_id': str(task.id),
                'goal_id': str(goal.id),
                'drawer_id': str(drawer.id),
                'due_at': due_utc.isoformat(),
            },
            urgency='high' if kind == 'overdue' else 'normal',
            notify_mode='members',
        )
        existing_keys.add(dedupe_key)
        sent_count += 1
    return sent_count
