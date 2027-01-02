"""Collab task CRUD, auto-relay helper, and deletion routes."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal, resolve_act_as_principal
from app.db.session import get_db
from app.models.collab import (
    CollabGoal,
    CollabTask,
    CollabTaskAssignee,
    CollabTaskEdge,
    utcnow,
)
from app.schemas.collab import (
    CollabTaskCreate,
    CollabTaskOut,
    CollabTaskUpdate,
)
from app.services.collab_service import (
    build_task_out,
    ensure_goal_mutable,
    ensure_utc,
    get_asset_title_map,
    get_collab_goal_or_404,
    get_skill_name_map,
    normalize_deliverable_link,
    release_unblocked_tasks,
    resolve_parent_asset_origin,
    resolve_task_assignee_ids,
    sync_task_assignees,
    unlock_downstream_tasks,
    validate_assignee_ids,
    validate_drawer_asset_id,
    validate_published_skill_id,
)
from app.services.permission_service import AuthPrincipal

from app.api.routes.collab_route_helpers import (
    _audit,
    _auth,
    _collab_route_fn,
    _extract_bearer_token,
    _resolve_and_authorize_task_assignee,
)

router = APIRouter(tags=['Collab Tasks'])
logger = logging.getLogger(__name__)

async def _trigger_harness_task_run(*args: Any, **kwargs: Any) -> dict[str, Any]:
    import app.api.routes.collab as _collab_mod
    return await _collab_mod.trigger_harness_task_run(*args, **kwargs)

@router.post(
    '/goals/{goal_id}/tasks', response_model=CollabTaskOut, status_code=status.HTTP_201_CREATED
)
async def create_collab_task(
    drawer_id: uuid.UUID,
    goal_id: uuid.UUID,
    body: CollabTaskCreate,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    ctx = await _auth(
        db,
        principal,
        drawer_id,
        'edit_own',
        'collab:write',
        'collab.task.create',
        'collab_task',
        goal_id,
        x_service_token,
        x_model_source,
    )
    goal = await _collab_route_fn('get_collab_goal_or_404', get_collab_goal_or_404)(
        db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, goal_id=goal_id
    )
    await ensure_goal_mutable(goal)
    raw_ids = (
        body.assignee_user_ids
        if body.assignee_user_ids is not None
        else ([body.assignee_user_id] if body.assignee_user_id is not None else [])
    )
    if not raw_ids and body.executor_kind in ('cloud_ai', 'ai_assist'):
        raw_ids = [principal.user.id]
    assignee_ids = await validate_assignee_ids(db, principal.tenant_id, raw_ids) if raw_ids else []
    origin_id = (
        await resolve_parent_asset_origin(
            db,
            drawer=ctx.drawer,
            principal=principal,
            parent_asset_id=body.parent_asset_id,
            explicit_origin_id=body.origin_id,
        )
        if body.parent_asset_id is not None
        else body.origin_id
    )
    skill_pkg = await validate_published_skill_id(db, principal.tenant_id, body.skill_package_id)
    task = CollabTask(
        tenant_id=principal.tenant_id,
        drawer_id=ctx.drawer.id,
        goal_id=goal.id,
        title=body.title.strip(),
        description=body.description,
        assignee_user_id=assignee_ids[0] if assignee_ids else None,
        status=body.status,
        priority=body.priority,
        due_at=ensure_utc(body.due_at) if body.due_at is not None else None,
        kanban_order=body.kanban_order,
        step_code=(body.step_code.strip()[:24] or None) if body.step_code is not None else None,
        skill_package_id=skill_pkg.id if skill_pkg is not None else None,
        executor_kind=body.executor_kind,
        output_format=body.output_format,
        source_kind=body.source_kind,
        origin_id=origin_id,
        parent_asset_id=body.parent_asset_id,
        version=1,
        created_by_user_id=principal.user.id,
        created_by_agent_token_id=principal.agent_token.id if principal.agent_token else None,
    )
    db.add(task)
    await db.flush()
    if assignee_ids:
        await sync_task_assignees(
            db, task=task, user_ids=assignee_ids, actor_user_id=principal.user.id
        )
    await _audit(
        db,
        principal,
        ctx,
        action='collab.task.create',
        target_type='collab_task',
        target_id=task.id,
        origin_id=task.origin_id,
        detail={
            'goal_id': str(goal.id),
            'title': task.title,
            'status': task.status,
            'source_kind': task.source_kind,
            'assignee_user_ids': [str(uid) for uid in assignee_ids],
        },
    )
    await db.commit()
    await db.refresh(task)
    return build_task_out(task, assignee_ids, skill_name=skill_pkg.name if skill_pkg else None)


@router.patch('/tasks/{task_id}', response_model=CollabTaskOut)
async def update_collab_task(
    drawer_id: uuid.UUID,
    task_id: uuid.UUID,
    body: CollabTaskUpdate,
    request: Request,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
    x_act_as_user_id: str | None = Header(default=None, alias='X-Act-As-User-Id'),
):
    principal = await resolve_act_as_principal(
        db, principal=principal, x_service_token=x_service_token, x_act_as_user_id=x_act_as_user_id
    )
    ctx = await _auth(
        db,
        principal,
        drawer_id,
        'edit_own',
        'collab:write',
        'collab.task.update',
        'collab_task',
        task_id,
        x_service_token,
        x_model_source,
    )
    task = await db.scalar(
        select(CollabTask)
        .where(
            CollabTask.tenant_id == principal.tenant_id,
            CollabTask.drawer_id == ctx.drawer.id,
            CollabTask.id == task_id,
        )
        .with_for_update()
    )
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='协作任务不存在')
    goal = await _collab_route_fn('get_collab_goal_or_404', get_collab_goal_or_404)(
        db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, goal_id=task.goal_id
    )
    await ensure_goal_mutable(goal)
    if body.expected_version is not None and task.version != body.expected_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f'任务版本冲突（期望版本 {body.expected_version}，当前版本 {task.version}），请刷新后重试。',
        )
    fields, previous_status = body.model_fields_set, task.status
    if 'title' in fields and body.title is not None:
        task.title = body.title.strip()
    if 'description' in fields and body.description is not None:
        task.description = body.description
    if 'assignee_user_ids' in fields and body.assignee_user_ids is not None:
        await sync_task_assignees(
            db,
            task=task,
            user_ids=await validate_assignee_ids(db, principal.tenant_id, body.assignee_user_ids),
            actor_user_id=principal.user.id,
        )
    elif 'assignee_user_id' in fields:
        single = [body.assignee_user_id] if body.assignee_user_id is not None else []
        if single:
            await validate_assignee_ids(db, principal.tenant_id, single)
        await sync_task_assignees(db, task=task, user_ids=single, actor_user_id=principal.user.id)
    if 'status' in fields and body.status is not None:
        task.status = body.status
    if 'priority' in fields and body.priority is not None:
        task.priority = body.priority
    if 'due_at' in fields:
        task.due_at = ensure_utc(body.due_at) if body.due_at is not None else None
    if 'kanban_order' in fields and body.kanban_order is not None:
        task.kanban_order = body.kanban_order
    if 'step_code' in fields:
        task.step_code = (
            (body.step_code.strip()[:24] or None) if body.step_code is not None else None
        )
    if 'skill_package_id' in fields:
        if body.skill_package_id is not None:
            await validate_published_skill_id(db, principal.tenant_id, body.skill_package_id)
        task.skill_package_id = body.skill_package_id
    if 'executor_kind' in fields and body.executor_kind is not None:
        task.executor_kind = body.executor_kind
    if 'output_format' in fields and body.output_format is not None:
        task.output_format = body.output_format
    if 'deliverable_note' in fields and body.deliverable_note is not None:
        task.deliverable_note = body.deliverable_note.strip()
    if 'deliverable_asset_id' in fields:
        if body.deliverable_asset_id is not None:
            await validate_drawer_asset_id(
                db,
                tenant_id=principal.tenant_id,
                drawer_id=ctx.drawer.id,
                asset_id=body.deliverable_asset_id,
            )
        task.deliverable_asset_id = body.deliverable_asset_id
    if 'deliverable_link' in fields:
        task.deliverable_link = normalize_deliverable_link(body.deliverable_link)
    if 'execution_run_id' in fields:
        task.execution_run_id = (
            body.execution_run_id.strip()[:64] or None if body.execution_run_id is not None else None
        )
    if 'progress_note' in fields and body.progress_note is not None:
        task.progress_note = body.progress_note.strip()[:500]
    if 'canvas_x' in fields:
        task.canvas_x = body.canvas_x
    if 'canvas_y' in fields:
        task.canvas_y = body.canvas_y
    task.version += 1
    task.updated_at = utcnow()
    await db.flush()
    unblocked_ids = (
        await unlock_downstream_tasks(
            db, drawer=ctx.drawer, completed_task=task, actor_user_id=principal.user.id
        )
        if ('status' in fields and task.status == 'done')
        else []
    )
    await _audit(
        db,
        principal,
        ctx,
        action='collab.task.update',
        target_type='collab_task',
        target_id=task.id,
        origin_id=task.origin_id,
        detail={
            'goal_id': str(task.goal_id),
            'previous_status': previous_status,
            'status': task.status,
            'version': task.version,
            'updated_fields': sorted(fields - {'expected_version'}),
            'unblocked_task_ids': [str(tid) for tid in unblocked_ids],
        },
    )
    await db.commit()
    await db.refresh(task)
    if (
        'status' in fields
        and previous_status != 'done'
        and task.status == 'done'
        and unblocked_ids
    ):
        await _try_auto_relay_downstream(
            db,
            request=request,
            principal=principal,
            ctx=ctx,
            goal=goal,
            unblocked_ids=unblocked_ids,
        )
    skill_id = getattr(task, 'skill_package_id', None)
    skill_map = await get_skill_name_map(
        db, tenant_id=principal.tenant_id, skill_ids=[skill_id]
    )
    deliv_asset_id = getattr(task, 'deliverable_asset_id', None)
    asset_map = await get_asset_title_map(
        db, tenant_id=principal.tenant_id, asset_ids=[deliv_asset_id]
    )
    return build_task_out(
        task,
        await resolve_task_assignee_ids(db, tenant_id=principal.tenant_id, task=task),
        skill_name=skill_map.get(skill_id) if skill_id else None,
        asset_title=asset_map.get(deliv_asset_id) if deliv_asset_id else None,
    )


async def _try_auto_relay_downstream(
    db: AsyncSession,
    *,
    request: Request,
    principal: AuthPrincipal,
    ctx: Any,
    goal: CollabGoal,
    unblocked_ids: list[uuid.UUID],
) -> list[str]:
    """Non-blocking auto-relay for newly unblocked cloud_ai downstream tasks (never breaks completion/approval)."""
    auto_triggered_run_ids: list[str] = []
    if (
        not getattr(goal, 'auto_relay_enabled', False)
        or not unblocked_ids
        or ctx.drawer.ai_privacy_mode == 'disabled'
    ):
        return auto_triggered_run_ids
    bearer = _extract_bearer_token(request)
    if not bearer:
        return auto_triggered_run_ids
    downstream_ai = (
        (
            await db.execute(
                select(CollabTask).where(
                    CollabTask.tenant_id == principal.tenant_id,
                    CollabTask.drawer_id == ctx.drawer.id,
                    CollabTask.id.in_(unblocked_ids),
                    CollabTask.executor_kind == 'cloud_ai',
                    CollabTask.status == 'todo',
                )
            )
        )
        .scalars()
        .all()
    )
    changed = False
    for d_task in downstream_ai:
        try:
            assignee_id = await _resolve_and_authorize_task_assignee(
                db,
                drawer=ctx.drawer,
                goal=goal,
                task=d_task,
                caller_principal=principal,
                caller_access=ctx.access,
                enforce_peer_guard=False,
            )
            run_info = await _trigger_harness_task_run(
                bearer_token=bearer,
                drawer_id=ctx.drawer.id,
                goal_id=goal.id,
                task=d_task,
                assignee_user_id=assignee_id,
            )
            run_id = str(run_info.get('run_id') or run_info.get('id') or '')
            if run_id:
                d_task.execution_run_id = run_id
                d_task.status = 'in_progress'
                d_task.updated_at = utcnow()
                auto_triggered_run_ids.append(run_id)
                changed = True
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                'Auto-relay downstream task %s skipped (%s)', d_task.id, type(exc).__name__
            )
    if changed:
        await db.commit()
    return auto_triggered_run_ids


async def _task_dto(db: AsyncSession, *, tenant_id: uuid.UUID, task: CollabTask) -> CollabTaskOut:
    skill_id = getattr(task, 'skill_package_id', None)
    deliv_asset_id = getattr(task, 'deliverable_asset_id', None)
    skill_map = await get_skill_name_map(db, tenant_id=tenant_id, skill_ids=[skill_id])
    asset_map = await get_asset_title_map(db, tenant_id=tenant_id, asset_ids=[deliv_asset_id])
    return build_task_out(
        task,
        await resolve_task_assignee_ids(db, tenant_id=tenant_id, task=task),
        skill_name=skill_map.get(skill_id) if skill_id else None,
        asset_title=asset_map.get(deliv_asset_id) if deliv_asset_id else None,
    )


async def _has_incomplete_upstream(
    db: AsyncSession, *, tenant_id: uuid.UUID, drawer_id: uuid.UUID, goal_id: uuid.UUID, task_id: uuid.UUID
) -> bool:
    upstream_ids = list(
        (
            await db.execute(
                select(CollabTaskEdge.from_task_id).where(
                    CollabTaskEdge.tenant_id == tenant_id,
                    CollabTaskEdge.drawer_id == drawer_id,
                    CollabTaskEdge.goal_id == goal_id,
                    CollabTaskEdge.to_task_id == task_id,
                )
            )
        )
        .scalars()
        .all()
    )
    if not upstream_ids:
        return False
    incomplete = await db.scalar(
        select(CollabTask.id)
        .where(
            CollabTask.tenant_id == tenant_id,
            CollabTask.drawer_id == drawer_id,
            CollabTask.id.in_(upstream_ids),
            CollabTask.status != 'done',
        )
        .limit(1)
    )
    return incomplete is not None



@router.delete('/tasks/{task_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_collab_task(
    drawer_id: uuid.UUID,
    task_id: uuid.UUID,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    ctx = await _auth(
        db,
        principal,
        drawer_id,
        'edit_own',
        'collab:write',
        'collab.task.delete',
        'collab_task',
        task_id,
        x_service_token,
        x_model_source,
    )
    task = await db.scalar(
        select(CollabTask)
        .where(
            CollabTask.tenant_id == principal.tenant_id,
            CollabTask.drawer_id == ctx.drawer.id,
            CollabTask.id == task_id,
        )
        .with_for_update()
    )
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='协作任务不存在')
    goal = await _collab_route_fn('get_collab_goal_or_404', get_collab_goal_or_404)(
        db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, goal_id=task.goal_id
    )
    await ensure_goal_mutable(goal)
    downstream_ids = list(
        (
            await db.execute(
                select(CollabTaskEdge.to_task_id).where(
                    CollabTaskEdge.tenant_id == principal.tenant_id,
                    CollabTaskEdge.drawer_id == ctx.drawer.id,
                    CollabTaskEdge.goal_id == task.goal_id,
                    CollabTaskEdge.from_task_id == task.id,
                )
            )
        )
        .scalars()
        .all()
    )
    task_title, goal_id, deleted_id = task.title, task.goal_id, task.id
    await db.execute(
        delete(CollabTaskEdge).where(
            CollabTaskEdge.tenant_id == principal.tenant_id,
            or_(CollabTaskEdge.from_task_id == task.id, CollabTaskEdge.to_task_id == task.id),
        )
    )
    await db.execute(
        delete(CollabTaskAssignee).where(
            CollabTaskAssignee.tenant_id == principal.tenant_id,
            CollabTaskAssignee.task_id == task.id,
        )
    )
    await _audit(
        db,
        principal,
        ctx,
        action='collab.task.delete',
        target_type='collab_task',
        target_id=task.id,
        origin_id=task.origin_id,
        detail={'goal_id': str(task.goal_id), 'title': task.title},
    )
    await db.delete(task)
    await db.flush()
    await release_unblocked_tasks(
        db,
        drawer=ctx.drawer,
        goal_id=goal_id,
        candidate_task_ids=downstream_ids,
        trigger_id=deleted_id,
        trigger_label=f'前置任务「{task_title}」已删除',
        actor_user_id=principal.user.id,
    )
    await db.commit()


