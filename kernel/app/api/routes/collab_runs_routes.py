"""Collab deliverable submission, human review, and AI task/goal execution routes."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal, resolve_act_as_principal
from app.db.session import get_db
from app.models.collab import (
    CollabTask,
    CollabTaskEdge,
    utcnow,
)
from app.schemas.collab import (
    CollabTaskOut,
    GoalBatchRunOut,
    TaskAiRunIn,
    TaskAiRunOut,
    TaskDeliverableSubmitIn,
    TaskReviewIn,
    TaskReviewOut,
)
from app.services.collab_service import (
    ensure_goal_mutable,
    get_collab_goal_or_404,
    normalize_deliverable_link,
    resolve_task_assignee_ids,
    unlock_downstream_tasks,
    validate_drawer_asset_id,
)
from app.services.event_service import publish_event
from app.services.permission_service import AuthPrincipal

from app.api.routes.collab_route_helpers import (
    _audit,
    _auth,
    _collab_route_fn,
    _extract_bearer_token,
    _resolve_and_authorize_task_assignee,
)

from app.api.routes.collab_tasks_routes import (
    _has_incomplete_upstream,
    _task_dto,
    _trigger_harness_task_run,
    _try_auto_relay_downstream,
)

router = APIRouter(tags=['Collab Tasks'])
logger = logging.getLogger(__name__)

@router.post('/tasks/{task_id}/submit-deliverable', response_model=CollabTaskOut)
async def submit_task_deliverable(
    drawer_id: uuid.UUID,
    task_id: uuid.UUID,
    body: TaskDeliverableSubmitIn,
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
        'collab.task.submit_deliverable',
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
    note = (body.deliverable_note or '').strip()
    link = normalize_deliverable_link(body.deliverable_link)
    if not note and body.deliverable_asset_id is None and link is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail='请至少提供交付说明、交付文件或交付链接之一',
        )
    if body.deliverable_asset_id is not None:
        await validate_drawer_asset_id(
            db,
            tenant_id=principal.tenant_id,
            drawer_id=ctx.drawer.id,
            asset_id=body.deliverable_asset_id,
        )
        task.deliverable_asset_id = body.deliverable_asset_id
    if note:
        task.deliverable_note = note
    if body.deliverable_link is not None:
        task.deliverable_link = link
    prev_status = task.status
    keep_unchanged = bool(body.keep_status and getattr(task, 'executor_kind', 'human') == 'ai_assist')
    if not keep_unchanged:
        task.status = 'waiting_approval'
    task.version += 1
    task.updated_at = utcnow()
    await _audit(
        db,
        principal,
        ctx,
        action='collab.task.submit_deliverable',
        target_type='collab_task',
        target_id=task.id,
        origin_id=task.origin_id,
        detail={
            'goal_id': str(task.goal_id),
            'previous_status': prev_status,
            'status': task.status,
            'keep_status': keep_unchanged,
            'deliverable_asset_id': str(task.deliverable_asset_id)
            if task.deliverable_asset_id
            else None,
            'has_link': bool(task.deliverable_link),
        },
    )
    recipients = list(
        dict.fromkeys(
            [goal.owner_user_id]
            + await resolve_task_assignee_ids(db, tenant_id=principal.tenant_id, task=task)
        )
    )
    if recipients:
        await publish_event(
            db,
            event_type='collab.task.deliverable_submitted',
            summary=f'任务「{task.title}」已提交交付物，待负责人验收',
            recipient_user_ids=recipients,
            drawer_id=ctx.drawer.id,
            context={
                'goal_id': str(goal.id),
                'task_id': str(task.id),
                'drawer_id': str(ctx.drawer.id),
                'deliverable_asset_id': str(task.deliverable_asset_id)
                if task.deliverable_asset_id
                else None,
            },
            urgency='normal',
            notify_mode='members',
        )
    await db.commit()
    await db.refresh(task)
    return await _task_dto(db, tenant_id=principal.tenant_id, task=task)


@router.post('/tasks/{task_id}/review', response_model=TaskReviewOut)
async def review_collab_task(
    drawer_id: uuid.UUID,
    task_id: uuid.UUID,
    body: TaskReviewIn,
    request: Request,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
    x_act_as_user_id: str | None = Header(default=None, alias='X-Act-As-User-Id'),
):
    if body.action == 'approve' and (
        principal.agent_token is not None
        or (isinstance(x_service_token, str) and bool(x_service_token.strip()))
        or (isinstance(x_act_as_user_id, str) and bool(x_act_as_user_id.strip()))
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='验收通过必须由真人登录网页端确认，禁止 AI 助手、外部令牌或内部服务自审通过',
        )
    ctx = await _auth(
        db,
        principal,
        drawer_id,
        'edit_own',
        'collab:write',
        f'collab.task.review_{body.action}',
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
    if task.status != 'waiting_approval':
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail='仅处于「待确认」状态的任务可执行验收操作',
        )
    note = (body.note or '').strip()
    if body.action == 'reject' and not note:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail='打回任务时请填写修改意见',
        )
    unblocked_ids: list[uuid.UUID] = []
    auto_triggered_run_ids: list[str] = []
    if body.action == 'approve':
        task.status = 'done'
        if note:
            task.review_note = note
        task.version += 1
        task.updated_at = utcnow()
        await db.flush()
        unblocked_ids = await unlock_downstream_tasks(
            db, drawer=ctx.drawer, completed_task=task, actor_user_id=principal.user.id
        )
    else:
        task.status = 'in_progress'
        task.review_note = note
        task.version += 1
        task.updated_at = utcnow()
        assignees = await resolve_task_assignee_ids(db, tenant_id=principal.tenant_id, task=task)
        if assignees:
            await publish_event(
                db,
                event_type='collab.task.review_rejected',
                summary=f'任务「{task.title}」验收被打回：{note[:100]}',
                recipient_user_ids=assignees,
                drawer_id=ctx.drawer.id,
                context={
                    'goal_id': str(goal.id),
                    'task_id': str(task.id),
                    'drawer_id': str(ctx.drawer.id),
                    'review_note': note[:500],
                },
                urgency='normal',
                notify_mode='members',
            )
    await _audit(
        db,
        principal,
        ctx,
        action=f'collab.task.review_{body.action}',
        target_type='collab_task',
        target_id=task.id,
        origin_id=task.origin_id,
        detail={
            'goal_id': str(goal.id),
            'action': body.action,
            'note': note[:500],
            'status': task.status,
            'unblocked_task_ids': [str(tid) for tid in unblocked_ids],
        },
    )
    await db.commit()
    await db.refresh(task)

    # Non-blocking auto-relay for newly unblocked cloud_ai downstream tasks (never breaks approval)
    if body.action == 'approve':
        auto_triggered_run_ids = await _try_auto_relay_downstream(
            db,
            request=request,
            principal=principal,
            ctx=ctx,
            goal=goal,
            unblocked_ids=unblocked_ids,
        )

    return TaskReviewOut(
        task=await _task_dto(db, tenant_id=principal.tenant_id, task=task),
        unblocked_task_ids=unblocked_ids,
        auto_triggered_run_ids=auto_triggered_run_ids,
    )


@router.post('/tasks/{task_id}/ai-run', response_model=TaskAiRunOut)
async def trigger_collab_task_ai_run(
    drawer_id: uuid.UUID,
    task_id: uuid.UUID,
    body: TaskAiRunIn,
    request: Request,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    # Doc 26 aligned: Web human sessions check real-time SQL ACL + privacy exit gate, no extra AgentDelegationGrant.
    ctx = await _auth(
        db,
        principal,
        drawer_id,
        'edit_own',
        'collab:write',
        'collab.task.ai_run',
        'collab_task',
        task_id,
        x_service_token,
        x_model_source,
        require_ai_privacy_check=True,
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
    if getattr(task, 'executor_kind', 'human') not in ('cloud_ai', 'ai_assist'):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail='该任务设为「我来做」，不能直接交给 AI 执行',
        )
    if await _has_incomplete_upstream(
        db,
        tenant_id=principal.tenant_id,
        drawer_id=ctx.drawer.id,
        goal_id=goal.id,
        task_id=task.id,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail='存在未完成的前置任务，暂不可启动 AI 执行',
        )
    bearer = _extract_bearer_token(request)
    if not bearer:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='缺少有效身份凭证')
    assignee_id = await _resolve_and_authorize_task_assignee(
        db,
        drawer=ctx.drawer,
        goal=goal,
        task=task,
        caller_principal=principal,
        caller_access=ctx.access,
        enforce_peer_guard=True,
    )
    run_info = await _trigger_harness_task_run(
        bearer_token=bearer,
        drawer_id=ctx.drawer.id,
        goal_id=goal.id,
        task=task,
        prompt=body.prompt,
        output_format=body.output_format,
        assignee_user_id=assignee_id,
    )
    run_id = str(run_info.get('run_id') or run_info.get('id') or '')
    run_status = str(run_info.get('status') or 'queued')
    if body.output_format is not None:
        task.output_format = body.output_format
    task.execution_run_id = run_id or task.execution_run_id
    if task.executor_kind == 'cloud_ai' and task.status in ('todo', 'blocked'):
        task.status = 'in_progress'
    task.version += 1
    task.updated_at = utcnow()
    await _audit(
        db,
        principal,
        ctx,
        action='collab.task.ai_run',
        target_type='collab_task',
        target_id=task.id,
        origin_id=task.origin_id,
        detail={
            'goal_id': str(goal.id),
            'executor_kind': task.executor_kind,
            'output_format': task.output_format,
            'assignee_user_id': str(assignee_id),
            'triggered_by_user_id': str(principal.user.id),
            'run_id': run_id,
            'run_status': run_status,
        },
    )
    await db.commit()
    await db.refresh(task)
    return TaskAiRunOut(
        task=await _task_dto(db, tenant_id=principal.tenant_id, task=task),
        run_id=run_id,
        status=run_status,
    )


@router.post('/goals/{goal_id}/ai-run-ready', response_model=GoalBatchRunOut)
async def trigger_goal_ready_ai_runs(
    drawer_id: uuid.UUID,
    goal_id: uuid.UUID,
    request: Request,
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
        'collab.goal.ai_run_ready',
        'collab_goal',
        goal_id,
        x_service_token,
        x_model_source,
        require_ai_privacy_check=True,
    )
    goal = await _collab_route_fn('get_collab_goal_or_404', get_collab_goal_or_404)(
        db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, goal_id=goal_id
    )
    await ensure_goal_mutable(goal)
    bearer = _extract_bearer_token(request)
    if not bearer:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='缺少有效身份凭证')
    tasks = (
        (
            await db.execute(
                select(CollabTask)
                .where(
                    CollabTask.tenant_id == principal.tenant_id,
                    CollabTask.drawer_id == ctx.drawer.id,
                    CollabTask.goal_id == goal.id,
                )
                .order_by(CollabTask.kanban_order.asc(), CollabTask.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    edges = (
        (
            await db.execute(
                select(CollabTaskEdge).where(
                    CollabTaskEdge.tenant_id == principal.tenant_id,
                    CollabTaskEdge.drawer_id == ctx.drawer.id,
                    CollabTaskEdge.goal_id == goal.id,
                )
            )
        )
        .scalars()
        .all()
    )
    task_by_id = {t.id: t for t in tasks}
    upstream_by_task: dict[uuid.UUID, list[uuid.UUID]] = {}
    for edge in edges:
        upstream_by_task.setdefault(edge.to_task_id, []).append(edge.from_task_id)

    started: list[dict] = []
    skipped: list[dict] = []
    for task in tasks:
        if getattr(task, 'executor_kind', 'human') != 'cloud_ai':
            continue
        if task.status != 'todo':
            skipped.append({'task_id': str(task.id), 'title': task.title, 'reason': f'状态为 {task.status}'})
            continue
        unmet = [
            uid for uid in upstream_by_task.get(task.id, [])
            if uid in task_by_id and task_by_id[uid].status != 'done'
        ]
        if unmet:
            skipped.append({'task_id': str(task.id), 'title': task.title, 'reason': '前置任务未完成'})
            continue
        try:
            assignee_id = await _resolve_and_authorize_task_assignee(
                db,
                drawer=ctx.drawer,
                goal=goal,
                task=task,
                caller_principal=principal,
                caller_access=ctx.access,
                enforce_peer_guard=True,
            )
            run_info = await _trigger_harness_task_run(
                bearer_token=bearer,
                drawer_id=ctx.drawer.id,
                goal_id=goal.id,
                task=task,
                assignee_user_id=assignee_id,
            )
            run_id = str(run_info.get('run_id') or run_info.get('id') or '')
            run_status = str(run_info.get('status') or 'queued')
            task.execution_run_id = run_id or task.execution_run_id
            task.status = 'in_progress'
            task.version += 1
            task.updated_at = utcnow()
            started.append({'task_id': str(task.id), 'title': task.title, 'run_id': run_id, 'status': run_status})
        except HTTPException as exc:
            skipped.append({'task_id': str(task.id), 'title': task.title, 'reason': str(exc.detail)})

    await _audit(
        db,
        principal,
        ctx,
        action='collab.goal.ai_run_ready',
        target_type='collab_goal',
        target_id=goal.id,
        origin_id=goal.origin_id,
        detail={'started_count': len(started), 'skipped_count': len(skipped)},
    )
    await db.commit()
    return GoalBatchRunOut(goal_id=goal.id, started=started, skipped=skipped)


