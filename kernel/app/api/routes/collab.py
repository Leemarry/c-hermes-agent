"""REST routes for collaborative space goals, task DAG, and plan change proposals.

Prefix: /api/v1/drawers/{drawer_id}/collab
Strictly aligned with contracts/collab-contracts-spec.md.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal, resolve_act_as_principal
from app.db.session import get_db
from app.models.collab import (
    CollabGoal,
    CollabTask,
    CollabTaskAssignee,
    CollabTaskEdge,
    PlanChangeProposal,
    SpaceChatMessage,
    utcnow,
)
from app.models.org import User
from app.schemas.collab import (
    ActionGateExecuteIn,
    ActionGateExecuteOut,
    CollabGoalCreate,
    CollabGoalGraphOut,
    CollabGoalOut,
    CollabGoalUpdate,
    CollabMemberOut,
    CollabTaskCreate,
    CollabTaskEdgeCreate,
    CollabTaskEdgeOut,
    CollabTaskOut,
    CollabTaskUpdate,
    CollabToolsOut,
    GoalBatchRunOut,
    GoalStatus,
    PlanChangeProposalCreate,
    PlanChangeProposalDecide,
    PlanChangeProposalOut,
    ProposalStatus,
    TaskAiRunIn,
    TaskAiRunOut,
    TaskDeliverableSubmitIn,
    TaskReviewIn,
    TaskReviewOut,
    TeamProgressOut,
)
from app.services.audit_service import record_audit
from app.services.collab_service import (
    authorize_collab_drawer,
    build_authorized_collab_tools,
    build_task_out,
    build_team_progress,
    create_edge_validated,
    create_proposal_idempotent,
    decide_proposal,
    ensure_active_tenant_user,
    ensure_goal_mutable,
    ensure_utc,
    expire_overdue_proposals,
    get_asset_title_map,
    get_collab_goal_or_404,
    get_or_create_space_chat_room,
    get_skill_name_map,
    get_task_assignee_map,
    normalize_deliverable_link,
    release_unblocked_tasks,
    resolve_parent_asset_origin,
    resolve_task_assignee_ids,
    sync_task_assignees,
    trigger_harness_task_run,
    unlock_downstream_tasks,
    validate_assignee_ids,
    validate_drawer_asset_id,
    validate_published_skill_id,
)
from app.services.event_service import publish_event, resolve_related_recipients
from app.services.permission_service import AuthPrincipal, resolve_drawer_access

router = APIRouter(prefix='/drawers/{drawer_id}/collab', tags=['Collab Tasks'])
logger = logging.getLogger(__name__)


def _extract_bearer_token(request: Request) -> str:
    raw = (request.headers.get('authorization') or '').strip()
    if raw.lower().startswith('bearer '):
        return raw[7:].strip()
    return ''


async def _auth(
    db: AsyncSession,
    principal: AuthPrincipal,
    drawer_id: uuid.UUID,
    cap: str,
    scope: str,
    action: str,
    target_type: str,
    target_id: uuid.UUID | None = None,
    x_service_token: str | None = None,
    x_model_source: str | None = None,
    require_ai_privacy_check: bool = False,
):
    return await authorize_collab_drawer(
        db,
        principal,
        drawer_id=drawer_id,
        required_capability=cap,
        agent_scope=scope,
        audit_action=action,
        audit_target_type=target_type,
        target_id=target_id,
        x_service_token=x_service_token,
        x_model_source=x_model_source,
        require_ai_privacy_check=require_ai_privacy_check,
    )


async def _audit(
    db: AsyncSession,
    principal: AuthPrincipal,
    ctx,
    *,
    action: str,
    target_type: str,
    target_id: uuid.UUID,
    detail: dict,
    origin_id: uuid.UUID | None = None,
) -> None:
    triggered_by = getattr(principal, 'triggered_by_user_id', None)
    audit_detail = (
        {
            **detail,
            'triggered_by_user_id': str(triggered_by),
            'execution_identity': 'collab_task_assignee',
        }
        if triggered_by is not None
        else detail
    )
    await record_audit(
        db,
        action=action,
        target_type=target_type,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=ctx.delegation_grant.id if ctx.delegation_grant else None,
        target_id=target_id,
        drawer_id=ctx.drawer.id,
        origin_id=origin_id,
        detail_json=audit_detail,
        ip_address=principal.ip_address,
    )


async def _resolve_and_authorize_task_assignee(
    db: AsyncSession,
    *,
    drawer,
    goal: CollabGoal,
    task: CollabTask,
    caller_principal: AuthPrincipal,
    caller_access,
    enforce_peer_guard: bool = True,
) -> uuid.UUID:
    """Resolve a task's authoritative human assignee and verify live drawer access (no privilege escalation)."""
    assignee_ids = await resolve_task_assignee_ids(
        db, tenant_id=caller_principal.tenant_id, task=task
    )
    assignee_id = assignee_ids[0] if assignee_ids else None
    if assignee_id is None:
        assignee_id = task.created_by_user_id or goal.owner_user_id or caller_principal.user.id
        task.assignee_user_id = assignee_id
        await sync_task_assignees(
            db, task=task, user_ids=[assignee_id], actor_user_id=caller_principal.user.id
        )
        await db.flush()
    if enforce_peer_guard and caller_principal.user.id not in set(assignee_ids or [assignee_id]):
        can_manage_others = (
            goal.owner_user_id == caller_principal.user.id
            or drawer.owner_user_id == caller_principal.user.id
            or caller_principal.user.global_role == 'super_admin'
            or caller_access.allows('edit_any')
            or caller_access.allows('invite_member')
        )
        if not can_manage_others:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail='仅任务负责人、目标负责人或空间管理员可启动他人负责的 AI 任务',
            )
    assignee_user = await db.scalar(
        select(User).where(
            User.tenant_id == drawer.tenant_id,
            User.id == assignee_id,
            User.status == 'active',
        )
    )
    if assignee_user is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='任务负责人账号不存在或已停用，无法执行 AI 任务',
        )
    assignee_access = await resolve_drawer_access(db, assignee_user, drawer)
    if not assignee_access.allows('edit_own') or assignee_access.via_audit_ticket:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='任务负责人已不在协作空间或缺少编辑权限，无法执行 AI 任务',
        )
    return assignee_id


@router.get('/members', response_model=list[CollabMemberOut])
async def list_collab_members(
    drawer_id: uuid.UUID,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    ctx = await _auth(
        db,
        principal,
        drawer_id,
        'view_meta',
        'collab:read',
        'collab.member.list',
        'drawer',
        drawer_id,
        x_service_token,
        x_model_source,
    )
    member_ids = await resolve_related_recipients(db, drawer=ctx.drawer, exclude_actor=False)
    if not member_ids:
        return []
    users = (
        (
            await db.execute(
                select(User)
                .where(
                    User.tenant_id == principal.tenant_id,
                    User.id.in_(member_ids),
                    User.status == 'active',
                )
                .order_by(User.display_name.asc(), User.username.asc())
            )
        )
        .scalars()
        .all()
    )
    return [CollabMemberOut.model_validate(u) for u in users]


@router.get('/goals', response_model=list[CollabGoalOut])
async def list_collab_goals(
    drawer_id: uuid.UUID,
    goal_status: GoalStatus | None = Query(default=None, alias='status'),
    limit: int = Query(default=100, ge=1, le=500),
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    await _auth(
        db,
        principal,
        drawer_id,
        'view_meta',
        'collab:read',
        'collab.goal.list',
        'collab_goal',
        None,
        x_service_token,
        x_model_source,
    )
    stmt = select(CollabGoal).where(
        CollabGoal.tenant_id == principal.tenant_id, CollabGoal.drawer_id == drawer_id
    )
    if goal_status is not None:
        stmt = stmt.where(CollabGoal.status == goal_status)
    rows = (
        (
            await db.execute(
                stmt.order_by(CollabGoal.created_at.desc(), CollabGoal.id.desc()).limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [CollabGoalOut.model_validate(r) for r in rows]


@router.post('/goals', response_model=CollabGoalOut, status_code=status.HTTP_201_CREATED)
async def create_collab_goal(
    drawer_id: uuid.UUID,
    body: CollabGoalCreate,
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
        'collab.goal.create',
        'collab_goal',
        None,
        x_service_token,
        x_model_source,
    )
    owner_user_id = body.owner_user_id or principal.user.id
    if owner_user_id != principal.user.id:
        await ensure_active_tenant_user(db, principal.tenant_id, owner_user_id, label='目标负责人')
    goal = CollabGoal(
        tenant_id=principal.tenant_id,
        drawer_id=ctx.drawer.id,
        title=body.title.strip(),
        description=body.description,
        goal_type=body.goal_type,
        acceptance_criteria=[item.model_dump() for item in body.acceptance_criteria],
        auto_relay_enabled=body.auto_relay_enabled,
        owner_user_id=owner_user_id,
        due_at=ensure_utc(body.due_at) if body.due_at is not None else None,
        status=body.status,
        origin_id=body.origin_id,
    )
    db.add(goal)
    await db.flush()
    await _audit(
        db,
        principal,
        ctx,
        action='collab.goal.create',
        target_type='collab_goal',
        target_id=goal.id,
        origin_id=goal.origin_id,
        detail={'title': goal.title, 'status': goal.status},
    )
    await db.commit()
    await db.refresh(goal)
    return CollabGoalOut.model_validate(goal)


@router.patch('/goals/{goal_id}', response_model=CollabGoalOut)
async def update_collab_goal(
    drawer_id: uuid.UUID,
    goal_id: uuid.UUID,
    body: CollabGoalUpdate,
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
        'collab.goal.update',
        'collab_goal',
        goal_id,
        x_service_token,
        x_model_source,
    )
    goal = await get_collab_goal_or_404(
        db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, goal_id=goal_id
    )
    fields = body.model_fields_set
    if 'title' in fields and body.title is not None:
        goal.title = body.title.strip()
    if 'description' in fields and body.description is not None:
        goal.description = body.description
    if 'goal_type' in fields and body.goal_type is not None:
        goal.goal_type = body.goal_type
    if 'acceptance_criteria' in fields and body.acceptance_criteria is not None:
        goal.acceptance_criteria = [item.model_dump() for item in body.acceptance_criteria]
    if 'auto_relay_enabled' in fields and body.auto_relay_enabled is not None:
        goal.auto_relay_enabled = body.auto_relay_enabled
    if 'owner_user_id' in fields and body.owner_user_id is not None:
        await ensure_active_tenant_user(
            db, principal.tenant_id, body.owner_user_id, label='目标负责人'
        )
        goal.owner_user_id = body.owner_user_id
    if 'due_at' in fields:
        goal.due_at = ensure_utc(body.due_at) if body.due_at is not None else None
    if 'status' in fields and body.status is not None:
        goal.status = body.status
    goal.updated_at = utcnow()
    await _audit(
        db,
        principal,
        ctx,
        action='collab.goal.update',
        target_type='collab_goal',
        target_id=goal.id,
        origin_id=goal.origin_id,
        detail={'updated_fields': sorted(fields), 'status': goal.status},
    )
    await db.commit()
    await db.refresh(goal)
    return CollabGoalOut.model_validate(goal)


@router.get('/goals/{goal_id}/graph', response_model=CollabGoalGraphOut)
async def get_collab_goal_graph(
    drawer_id: uuid.UUID,
    goal_id: uuid.UUID,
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
        'view_meta',
        'collab:read',
        'collab.goal.graph',
        'collab_goal',
        goal_id,
        x_service_token,
        x_model_source,
    )
    goal = await get_collab_goal_or_404(
        db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, goal_id=goal_id
    )
    if await expire_overdue_proposals(
        db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, goal_id=goal.id
    ):
        await db.commit()
    tasks = (
        (
            await db.execute(
                select(CollabTask)
                .where(
                    CollabTask.tenant_id == principal.tenant_id,
                    CollabTask.drawer_id == ctx.drawer.id,
                    CollabTask.goal_id == goal.id,
                )
                .order_by(
                    CollabTask.kanban_order.asc(), CollabTask.created_at.asc(), CollabTask.id.asc()
                )
            )
        )
        .scalars()
        .all()
    )
    edges = (
        (
            await db.execute(
                select(CollabTaskEdge)
                .where(
                    CollabTaskEdge.tenant_id == principal.tenant_id,
                    CollabTaskEdge.drawer_id == ctx.drawer.id,
                    CollabTaskEdge.goal_id == goal.id,
                )
                .order_by(CollabTaskEdge.created_at.asc(), CollabTaskEdge.id.asc())
            )
        )
        .scalars()
        .all()
    )
    proposals_pending = (
        (
            await db.execute(
                select(PlanChangeProposal)
                .where(
                    PlanChangeProposal.tenant_id == principal.tenant_id,
                    PlanChangeProposal.drawer_id == ctx.drawer.id,
                    PlanChangeProposal.goal_id == goal.id,
                    PlanChangeProposal.status == 'pending',
                    PlanChangeProposal.expires_at > utcnow(),
                )
                .order_by(PlanChangeProposal.created_at.desc(), PlanChangeProposal.id.desc())
            )
        )
        .scalars()
        .all()
    )
    assignee_map = await get_task_assignee_map(
        db, tenant_id=principal.tenant_id, task_ids=[t.id for t in tasks]
    )
    skill_map = await get_skill_name_map(
        db,
        tenant_id=principal.tenant_id,
        skill_ids=[getattr(t, 'skill_package_id', None) for t in tasks],
    )
    asset_map = await get_asset_title_map(
        db,
        tenant_id=principal.tenant_id,
        asset_ids=[getattr(t, 'deliverable_asset_id', None) for t in tasks],
    )
    return CollabGoalGraphOut(
        goal=CollabGoalOut.model_validate(goal),
        tasks=[
            build_task_out(
                t,
                assignee_map.get(t.id),
                skill_name=skill_map.get(getattr(t, 'skill_package_id', None))
                if getattr(t, 'skill_package_id', None)
                else None,
                asset_title=asset_map.get(getattr(t, 'deliverable_asset_id', None))
                if getattr(t, 'deliverable_asset_id', None)
                else None,
            )
            for t in tasks
        ],
        edges=[CollabTaskEdgeOut.model_validate(e) for e in edges],
        proposals_pending=[PlanChangeProposalOut.model_validate(p) for p in proposals_pending],
    )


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
    goal = await get_collab_goal_or_404(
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
    goal = await get_collab_goal_or_404(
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
            run_info = await trigger_harness_task_run(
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
    goal = await get_collab_goal_or_404(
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
    goal = await get_collab_goal_or_404(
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
    goal = await get_collab_goal_or_404(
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
    run_info = await trigger_harness_task_run(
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
    goal = await get_collab_goal_or_404(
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
            run_info = await trigger_harness_task_run(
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
    goal = await get_collab_goal_or_404(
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


@router.post(
    '/goals/{goal_id}/edges', response_model=CollabTaskEdgeOut, status_code=status.HTTP_201_CREATED
)
async def create_collab_task_edge(
    drawer_id: uuid.UUID,
    goal_id: uuid.UUID,
    body: CollabTaskEdgeCreate,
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
        'collab.edge.create',
        'collab_task_edge',
        goal_id,
        x_service_token,
        x_model_source,
    )
    goal = await get_collab_goal_or_404(
        db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, goal_id=goal_id
    )
    await ensure_goal_mutable(goal)
    edge = await create_edge_validated(
        db,
        tenant_id=principal.tenant_id,
        drawer_id=ctx.drawer.id,
        goal_id=goal.id,
        from_task_id=body.from_task_id,
        to_task_id=body.to_task_id,
    )
    await _audit(
        db,
        principal,
        ctx,
        action='collab.edge.create',
        target_type='collab_task_edge',
        target_id=edge.id,
        detail={
            'goal_id': str(goal.id),
            'from_task_id': str(edge.from_task_id),
            'to_task_id': str(edge.to_task_id),
        },
    )
    await db.commit()
    await db.refresh(edge)
    return CollabTaskEdgeOut.model_validate(edge)


@router.delete('/edges/{edge_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_collab_task_edge(
    drawer_id: uuid.UUID,
    edge_id: uuid.UUID,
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
        'collab.edge.delete',
        'collab_task_edge',
        edge_id,
        x_service_token,
        x_model_source,
    )
    edge = await db.scalar(
        select(CollabTaskEdge).where(
            CollabTaskEdge.tenant_id == principal.tenant_id,
            CollabTaskEdge.drawer_id == ctx.drawer.id,
            CollabTaskEdge.id == edge_id,
        )
    )
    if edge is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='任务依赖边不存在')
    goal = await get_collab_goal_or_404(
        db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, goal_id=edge.goal_id
    )
    await ensure_goal_mutable(goal)
    await _audit(
        db,
        principal,
        ctx,
        action='collab.edge.delete',
        target_type='collab_task_edge',
        target_id=edge.id,
        detail={
            'goal_id': str(edge.goal_id),
            'from_task_id': str(edge.from_task_id),
            'to_task_id': str(edge.to_task_id),
        },
    )
    to_task_id, goal_id, deleted_edge_id = edge.to_task_id, edge.goal_id, edge.id
    await db.delete(edge)
    await db.flush()
    await release_unblocked_tasks(
        db,
        drawer=ctx.drawer,
        goal_id=goal_id,
        candidate_task_ids=[to_task_id],
        trigger_id=deleted_edge_id,
        trigger_label='前置依赖已移除',
        actor_user_id=principal.user.id,
    )
    await db.commit()


@router.get('/proposals', response_model=list[PlanChangeProposalOut])
async def list_plan_change_proposals(
    drawer_id: uuid.UUID,
    goal_id: uuid.UUID | None = Query(default=None),
    proposal_status: ProposalStatus | None = Query(default=None, alias='status'),
    limit: int = Query(default=100, ge=1, le=500),
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    await _auth(
        db,
        principal,
        drawer_id,
        'view_meta',
        'collab:read',
        'collab.proposal.list',
        'plan_change_proposal',
        None,
        x_service_token,
        x_model_source,
    )
    if await expire_overdue_proposals(
        db, tenant_id=principal.tenant_id, drawer_id=drawer_id, goal_id=goal_id
    ):
        await db.commit()
    stmt = select(PlanChangeProposal).where(
        PlanChangeProposal.tenant_id == principal.tenant_id,
        PlanChangeProposal.drawer_id == drawer_id,
    )
    if goal_id is not None:
        stmt = stmt.where(PlanChangeProposal.goal_id == goal_id)
    if proposal_status is not None:
        stmt = stmt.where(PlanChangeProposal.status == proposal_status)
    rows = (
        (
            await db.execute(
                stmt.order_by(
                    PlanChangeProposal.created_at.desc(), PlanChangeProposal.id.desc()
                ).limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [PlanChangeProposalOut.model_validate(r) for r in rows]


@router.post(
    '/proposals', response_model=PlanChangeProposalOut, status_code=status.HTTP_201_CREATED
)
async def create_plan_change_proposal(
    drawer_id: uuid.UUID,
    body: PlanChangeProposalCreate,
    response: Response,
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
        'collab:propose',
        'collab.proposal.create',
        'plan_change_proposal',
        body.goal_id,
        x_service_token,
        x_model_source,
    )
    goal = await get_collab_goal_or_404(
        db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, goal_id=body.goal_id
    )
    await ensure_goal_mutable(goal)
    proposal, created = await create_proposal_idempotent(
        db,
        ctx=ctx,
        principal=principal,
        goal=goal,
        run_id=body.run_id,
        idempotency_key=body.idempotency_key,
        summary=body.summary,
        changes_json=[item.model_dump(exclude_none=True) for item in body.changes_json],
        expires_at=body.expires_at,
    )
    if created:
        await db.commit()
        await db.refresh(proposal)
        response.status_code = status.HTTP_201_CREATED
    else:
        response.status_code = status.HTTP_200_OK
    return PlanChangeProposalOut.model_validate(proposal)


@router.post('/proposals/{proposal_id}/decide', response_model=PlanChangeProposalOut)
async def decide_plan_change_proposal(
    drawer_id: uuid.UUID,
    proposal_id: uuid.UUID,
    body: PlanChangeProposalDecide,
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
        f'collab.proposal.{body.action}',
        'plan_change_proposal',
        proposal_id,
        x_service_token,
        x_model_source,
    )
    proposal = await decide_proposal(
        db,
        ctx=ctx,
        principal=principal,
        proposal_id=proposal_id,
        action=body.action,
        counter_note=body.counter_note,
    )
    await db.commit()
    await db.refresh(proposal)
    return PlanChangeProposalOut.model_validate(proposal)


@router.get('/tools', response_model=CollabToolsOut)
async def list_authorized_collab_tools(
    drawer_id: uuid.UUID,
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
        'view_meta',
        'collab:read',
        'collab.tools.list',
        'drawer',
        drawer_id,
        x_service_token,
        x_model_source,
    )
    return await build_authorized_collab_tools(db, ctx=ctx, principal=principal)


@router.get('/team-progress', response_model=TeamProgressOut)
async def get_collab_team_progress(
    drawer_id: uuid.UUID,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    ctx = await _auth(
        db,
        principal,
        drawer_id,
        'view_meta',
        'collab:read',
        'collab.team_progress.read',
        'drawer',
        drawer_id,
        x_service_token,
        x_model_source,
    )
    return await build_team_progress(db, drawer=ctx.drawer, tenant_id=principal.tenant_id)


@router.post('/action-gates/execute', response_model=ActionGateExecuteOut)
async def execute_collab_action_gate(
    drawer_id: uuid.UUID,
    body: ActionGateExecuteIn,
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
        'collab.action_gate.execute',
        'drawer',
        drawer_id,
        x_service_token,
        x_model_source,
    )
    message_id: uuid.UUID | None = None
    notified_count = 0
    if body.action_type == 'space_chat_broadcast':
        room = await get_or_create_space_chat_room(db, drawer=ctx.drawer)
        content = (body.message or body.summary or body.title).strip()[:2000]
        msg = SpaceChatMessage(
            tenant_id=principal.tenant_id,
            room_id=room.id,
            drawer_id=ctx.drawer.id,
            sender_type='system',
            sender_user_id=None,
            sender_agent_token_id=principal.agent_token.id if principal.agent_token else None,
            msg_type='system_event',
            content_text=f'已确认执行「{body.title}」：{content}',
            payload_json={
                'gate_id': body.gate_id,
                'action_type': body.action_type,
                'target_label': body.target_label,
                'run_id': body.run_id,
                'report_asset_id': str(body.report_asset_id) if body.report_asset_id else None,
                'confirmed_by_user_id': str(principal.user.id),
            },
        )
        db.add(msg)
        await db.flush()
        message_id = msg.id
        detail = f'已向「{body.target_label}」发布确认公告'
    else:
        allowed_recipients = set(
            await resolve_related_recipients(db, drawer=ctx.drawer, exclude_actor=False)
        )
        targets = (
            [uid for uid in dict.fromkeys(body.recipient_user_ids) if uid in allowed_recipients]
            if body.recipient_user_ids
            else list(allowed_recipients)
        )
        if targets:
            await publish_event(
                db,
                event_type='collab.action_gate.notify',
                summary=f'{body.title}：{(body.message or body.summary)[:120]}',
                recipient_user_ids=targets,
                drawer_id=ctx.drawer.id,
                context={
                    'gate_id': body.gate_id,
                    'run_id': body.run_id,
                    'drawer_id': str(ctx.drawer.id),
                    'confirmed_by_user_id': str(principal.user.id),
                },
                urgency='normal',
                notify_mode='members',
            )
        notified_count = len(targets)
        detail = f'已向 {notified_count} 位空间成员发送确认提醒'

    await _audit(
        db,
        principal,
        ctx,
        action='collab.action_gate.execute',
        target_type='drawer',
        target_id=ctx.drawer.id,
        detail={
            'gate_id': body.gate_id,
            'action_type': body.action_type,
            'target_label': body.target_label,
            'message_id': str(message_id) if message_id else None,
            'notified_count': notified_count,
            'run_id': body.run_id,
        },
    )
    await db.commit()
    return ActionGateExecuteOut(
        gate_id=body.gate_id,
        action_type=body.action_type,
        executed=True,
        detail=detail,
        message_id=message_id,
        notified_count=notified_count,
    )

# Mount extracted sub-routers so every URL path and re-export stays 100% identical.
from app.api.routes.collab_templates import (  # noqa: E402
    MAX_TEMPLATES_PER_DRAWER,
    _BUILTIN_FLOW_TEMPLATES,
    router as _templates_router,
)
from app.api.routes.collab_todos_and_webhooks import (  # noqa: E402
    _claim_external_callback_once,
    _verify_external_callback_token,
    global_router,
    router as _callbacks_router,
)

router.include_router(_templates_router)
router.include_router(_callbacks_router)

__all__ = [
    'router',
    'global_router',
    'MAX_TEMPLATES_PER_DRAWER',
    '_BUILTIN_FLOW_TEMPLATES',
    '_verify_external_callback_token',
    '_claim_external_callback_once',
]
