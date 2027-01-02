"""Collab task DAG edges and downstream unblock orchestration."""

from __future__ import annotations

import json
import sys
import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import EventDelivery
from app.models.collab import (
    CollabGoal,
    CollabTask,
    CollabTaskEdge,
    utcnow,
)
from app.models.drawer import Drawer
from app.models.org import User
from app.services.event_service import (
    POST_COMMIT_KEY,
    _run_event_side_effects,
)
from app.services.permission_service import (
    resolve_drawer_access,
)

from app.services.collab_auth_service import (
    resolve_task_assignee_ids,
    unblock_event_id,
    unblock_idempotency_key,
    would_create_cycle,
)


async def create_edge_validated(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    drawer_id: uuid.UUID,
    goal_id: uuid.UUID,
    from_task_id: uuid.UUID,
    to_task_id: uuid.UUID,
) -> CollabTaskEdge:
    if from_task_id == to_task_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail='不能创建指向任务自身的自环依赖'
        )
    if (
        await db.scalar(
            select(CollabGoal.id)
            .where(
                CollabGoal.tenant_id == tenant_id,
                CollabGoal.drawer_id == drawer_id,
                CollabGoal.id == goal_id,
            )
            .with_for_update()
        )
        is None
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='协作目标不存在')
    tasks = (
        (
            await db.execute(
                select(CollabTask).where(
                    CollabTask.tenant_id == tenant_id, CollabTask.id.in_((from_task_id, to_task_id))
                )
            )
        )
        .scalars()
        .all()
    )
    by_id = {t.id: t for t in tasks}
    src, dst = by_id.get(from_task_id), by_id.get(to_task_id)
    if src is None or dst is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='依赖两端任务不存在')
    if src.drawer_id != drawer_id or dst.drawer_id != drawer_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail='禁止跨协作空间建立任务依赖边'
        )
    if src.goal_id != goal_id or dst.goal_id != goal_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail='禁止跨协作目标建立任务依赖边'
        )
    existing_pairs = [
        (r[0], r[1])
        for r in (
            await db.execute(
                select(CollabTaskEdge.from_task_id, CollabTaskEdge.to_task_id).where(
                    CollabTaskEdge.tenant_id == tenant_id,
                    CollabTaskEdge.drawer_id == drawer_id,
                    CollabTaskEdge.goal_id == goal_id,
                )
            )
        ).all()
    ]
    if (from_task_id, to_task_id) in existing_pairs:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该任务依赖关系已存在')
    if would_create_cycle(existing_pairs, from_task_id, to_task_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='任务依赖存在环路（DAG 校验未通过），已拒绝建立该依赖边',
        )
    edge = CollabTaskEdge(
        tenant_id=tenant_id,
        drawer_id=drawer_id,
        goal_id=goal_id,
        from_task_id=from_task_id,
        to_task_id=to_task_id,
    )
    try:
        async with db.begin_nested():
            db.add(edge)
            await db.flush()
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail='该任务依赖关系已存在'
        ) from exc
    return edge


async def _active_acl_user_ids(
    db: AsyncSession, *, drawer: Drawer, candidate_ids: Iterable[uuid.UUID | None]
) -> list[uuid.UUID]:
    resolved: list[uuid.UUID] = []
    for uid in dict.fromkeys(u for u in candidate_ids if u is not None):
        user = await db.scalar(
            select(User).where(
                User.tenant_id == drawer.tenant_id, User.id == uid, User.status == 'active'
            )
        )
        resolver = getattr(sys.modules.get('app.services.collab_service'), 'resolve_drawer_access', resolve_drawer_access)
        if user is not None and (await resolver(db, user, drawer)).allows('view_meta'):
            resolved.append(user.id)
    return resolved


async def _resolve_unblock_recipients(
    db: AsyncSession, *, drawer: Drawer, goal: CollabGoal | None, assignee_ids: list[uuid.UUID]
) -> list[uuid.UUID]:
    recipients = await _active_acl_user_ids(db, drawer=drawer, candidate_ids=assignee_ids)
    if recipients:
        return recipients
    return (
        await _active_acl_user_ids(
            db,
            drawer=drawer,
            candidate_ids=[goal.owner_user_id if goal else None, drawer.owner_user_id],
        )
    )[:1]


def _queue_unblocked_delivery(
    db: AsyncSession,
    drawer: Drawer,
    *,
    evt_id: str,
    idem_key: str,
    summary: str,
    context: dict[str, Any],
    recipients: list[uuid.UUID],
    now: datetime,
    sse_messages: list[tuple[str, str]],
) -> None:
    payload = {
        'event_id': evt_id,
        'idempotency_key': idem_key,
        'event_type': 'collab.task.unblocked',
        'summary': summary,
        'urgency': 'normal',
        'drawer_id': str(drawer.id),
        'context': context,
        'suggested_actions': [],
        'occurred_at': now.isoformat(),
    }
    for rid in recipients:
        db.add(
            EventDelivery(
                tenant_id=drawer.tenant_id,
                event_id=evt_id,
                event_type='collab.task.unblocked',
                recipient_user_id=rid,
                channel='sse',
                payload_json=payload,
                delivery_status='delivered',
                is_read=False,
                delivered_at=now,
            )
        )
        sse_messages.append((f'user_events:{rid}', json.dumps(payload, ensure_ascii=False)))


async def _flush_sse_post_commit(
    db: AsyncSession, drawer: Drawer, sse_messages: list[tuple[str, str]], now: datetime
) -> None:
    if not sse_messages:
        return
    await db.flush()
    info = getattr(db, 'info', None)
    if isinstance(info, dict):
        info.setdefault(POST_COMMIT_KEY, []).append(
            (
                _run_event_side_effects,
                {
                    'tenant_id': str(drawer.tenant_id),
                    'sse_messages': sse_messages,
                    'queued_external': [],
                    'dm_candidates': [],
                    'group_bindings': [],
                    'payload': {},
                    'now_iso': now.isoformat(),
                },
            )
        )


async def _unblock_ready_tasks(
    db: AsyncSession,
    *,
    drawer: Drawer,
    goal_id: uuid.UUID,
    downstream_tasks: list[CollabTask],
    trigger_id: uuid.UUID,
    trigger_key: str,
    summary_fn,
    actor_user_id: uuid.UUID,
    allow_empty_preds: bool,
) -> list[uuid.UUID]:
    goal = await db.scalar(
        select(CollabGoal).where(
            CollabGoal.tenant_id == drawer.tenant_id,
            CollabGoal.drawer_id == drawer.id,
            CollabGoal.id == goal_id,
        )
    )
    now, unblocked_ids, sse_messages = utcnow(), [], []
    for downstream in downstream_tasks:
        preds = (
            (
                await db.execute(
                    select(CollabTaskEdge.from_task_id).where(
                        CollabTaskEdge.tenant_id == drawer.tenant_id,
                        CollabTaskEdge.drawer_id == drawer.id,
                        CollabTaskEdge.goal_id == goal_id,
                        CollabTaskEdge.to_task_id == downstream.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        if not preds and not allow_empty_preds:
            continue
        if preds:
            statuses = (
                (
                    await db.execute(
                        select(CollabTask.status).where(
                            CollabTask.tenant_id == drawer.tenant_id,
                            CollabTask.drawer_id == drawer.id,
                            CollabTask.goal_id == goal_id,
                            CollabTask.id.in_(preds),
                        )
                    )
                )
                .scalars()
                .all()
            )
            if len(statuses) != len(set(preds)) or not all(st == 'done' for st in statuses):
                continue
        idem_key = unblock_idempotency_key(downstream.id, trigger_id)
        evt_id = unblock_event_id(idem_key)
        if (
            await db.scalar(
                select(EventDelivery.id)
                .where(
                    EventDelivery.tenant_id == drawer.tenant_id,
                    EventDelivery.event_type == 'collab.task.unblocked',
                    EventDelivery.event_id == evt_id,
                )
                .limit(1)
            )
            is not None
        ):
            continue
        prev_status = downstream.status
        if downstream.status == 'blocked':
            downstream.status, downstream.version, downstream.updated_at = (
                'todo',
                downstream.version + 1,
                now,
            )
        assignee_ids = await resolve_task_assignee_ids(
            db, tenant_id=drawer.tenant_id, task=downstream
        )
        recipients = await _resolve_unblock_recipients(
            db, drawer=drawer, goal=goal, assignee_ids=assignee_ids
        )
        if allow_empty_preds:
            unblocked_ids.append(downstream.id)
        if not recipients:
            continue
        _queue_unblocked_delivery(
            db,
            drawer,
            evt_id=evt_id,
            idem_key=idem_key,
            summary=summary_fn(downstream),
            recipients=recipients,
            now=now,
            sse_messages=sse_messages,
            context={
                'idempotency_key': idem_key,
                'goal_id': str(goal_id),
                trigger_key: str(trigger_id),
                'to_task_id': str(downstream.id),
                'assignee_user_id': str(downstream.assignee_user_id)
                if downstream.assignee_user_id
                else None,
                'assignee_user_ids': [str(u) for u in assignee_ids],
                'previous_status': prev_status,
                'current_status': downstream.status,
                'triggered_by_user_id': str(actor_user_id),
            },
        )
        if not allow_empty_preds:
            unblocked_ids.append(downstream.id)
    await _flush_sse_post_commit(db, drawer, sse_messages, now)
    return unblocked_ids


async def unlock_downstream_tasks(
    db: AsyncSession, *, drawer: Drawer, completed_task: CollabTask, actor_user_id: uuid.UUID
) -> list[uuid.UUID]:
    if completed_task.status != 'done':
        return []
    edges = (
        (
            await db.execute(
                select(CollabTaskEdge).where(
                    CollabTaskEdge.tenant_id == drawer.tenant_id,
                    CollabTaskEdge.drawer_id == drawer.id,
                    CollabTaskEdge.goal_id == completed_task.goal_id,
                    CollabTaskEdge.from_task_id == completed_task.id,
                )
            )
        )
        .scalars()
        .all()
    )
    if not edges:
        return []
    downstream_ids = list(dict.fromkeys(e.to_task_id for e in edges))
    tasks = [
        t
        for t in (
            await db.execute(
                select(CollabTask)
                .where(
                    CollabTask.tenant_id == drawer.tenant_id,
                    CollabTask.drawer_id == drawer.id,
                    CollabTask.goal_id == completed_task.goal_id,
                    CollabTask.id.in_(downstream_ids),
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
        if t.status in ('blocked', 'todo')
    ]
    if not tasks:
        return []
    return await _unblock_ready_tasks(
        db,
        drawer=drawer,
        goal_id=completed_task.goal_id,
        downstream_tasks=tasks,
        trigger_id=completed_task.id,
        trigger_key='from_task_id',
        summary_fn=lambda d: (
            f'前置任务「{completed_task.title}」已完成，下游任务「{d.title}」已解锁'
        ),
        actor_user_id=actor_user_id,
        allow_empty_preds=False,
    )


async def release_unblocked_tasks(
    db: AsyncSession,
    *,
    drawer: Drawer,
    goal_id: uuid.UUID,
    candidate_task_ids: list[uuid.UUID],
    trigger_id: uuid.UUID,
    trigger_label: str,
    actor_user_id: uuid.UUID,
) -> list[uuid.UUID]:
    unique_ids = list(dict.fromkeys(candidate_task_ids))
    if not unique_ids:
        return []
    tasks = (
        (
            await db.execute(
                select(CollabTask)
                .where(
                    CollabTask.tenant_id == drawer.tenant_id,
                    CollabTask.drawer_id == drawer.id,
                    CollabTask.goal_id == goal_id,
                    CollabTask.id.in_(unique_ids),
                    CollabTask.status == 'blocked',
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if not tasks:
        return []
    return await _unblock_ready_tasks(
        db,
        drawer=drawer,
        goal_id=goal_id,
        downstream_tasks=list(tasks),
        trigger_id=trigger_id,
        trigger_key='trigger_id',
        summary_fn=lambda d: f'{trigger_label}，下游任务「{d.title}」已解除阻塞',
        actor_user_id=actor_user_id,
        allow_empty_preds=True,
    )


