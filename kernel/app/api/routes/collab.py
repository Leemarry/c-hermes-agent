"""REST routes for collaborative space goals, task DAG, and plan change proposals.

Prefix: /api/v1/drawers/{drawer_id}/collab
Strictly aligned with contracts/collab-contracts-spec.md.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal, require_internal_service, resolve_act_as_principal
from app.core.config import get_settings
from app.db.session import get_db
from app.models.collab import (
    CollabFlowTemplate,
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
    ExternalCallbackIn,
    ExternalCallbackOut,
    FlowTemplateApplyIn,
    FlowTemplateCreateIn,
    FlowTemplateOut,
    FlowTemplateUpdateIn,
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
from app.services.event_service import get_redis_client, publish_event, resolve_related_recipients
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


MAX_TEMPLATES_PER_DRAWER = 5

_BUILTIN_FLOW_TEMPLATES: tuple[dict, ...] = (
    {
        'name': '经营分析报告',
        'note': '通用周期经营数据汇集、指标分析与复盘报告标准起手式',
        'deliverable_shape': '交互式 HTML 复盘报告 + 关键指标简图',
        'kickoff_prompt': '请汇总本周期核心业务指标与异常项，生成结构化经营分析报告并给出下阶段行动建议。',
        'acceptance_checklist': [
            '核心指标与环比/同比口径清晰一致',
            '列出前 3 项异常波动原因及对应改进动作',
            '报告已存回当前协作空间并可供团队在线预览',
        ],
        'task_steps': [
            {
                'step_code': '1a',
                'title': '汇集本周期业务数据与原始材料',
                'description': '收集空间内原始数据表、台账与核心问题清单',
                'executor_kind': 'cloud_ai',
                'output_format': 'txt',
                'depends_on_steps': [],
            },
            {
                'step_code': '1b',
                'title': '梳理异常波动与重点风险项',
                'description': '识别关键指标偏差并给出初步归因',
                'executor_kind': 'cloud_ai',
                'output_format': 'md',
                'depends_on_steps': [],
            },
            {
                'step_code': '2',
                'title': '生成周期经营分析报告与行动方案',
                'description': '整合上游数据与风险分析，输出可汇报的单页 HTML 报告',
                'executor_kind': 'cloud_ai',
                'output_format': 'html',
                'depends_on_steps': ['1a', '1b'],
            },
        ],
    },
    {
        'name': '活动执行方案',
        'note': '通用企划方案起草、排期拆解与执行复盘标准模板',
        'deliverable_shape': '可执行活动方案文档 + 流程图 SVG',
        'kickoff_prompt': '请围绕活动目标、受众、节奏排期与预算边界起草可执行方案，并拆清各阶段交付物。',
        'acceptance_checklist': [
            '明确活动目标、核心排期节点与负责人分工',
            '包含物料准备清单与上线前自检项',
            '形成可视化流程简图或单页方案供负责人确认',
        ],
        'task_steps': [
            {
                'step_code': '1',
                'title': '起草活动目标、受众与核心玩法',
                'description': '形成首版企划说明与边界约束',
                'executor_kind': 'cloud_ai',
                'output_format': 'md',
                'depends_on_steps': [],
            },
            {
                'step_code': '2a',
                'title': '输出执行排期与流程简图',
                'description': '以矢量简图呈现关键里程碑和协作关系',
                'executor_kind': 'cloud_ai',
                'output_format': 'svg',
                'depends_on_steps': ['1'],
            },
            {
                'step_code': '2b',
                'title': '准备宣传素材提纲（AI 打底，人收尾）',
                'description': '由 AI 输出文案与素材清单半成品，由人工完成视觉定稿',
                'executor_kind': 'ai_assist',
                'output_format': 'txt',
                'depends_on_steps': ['1'],
            },
        ],
    },
)


async def _ensure_builtin_templates(
    db: AsyncSession, *, tenant_id: uuid.UUID, drawer_id: uuid.UUID, actor_user_id: uuid.UUID
) -> None:
    existing = await db.scalar(
        select(CollabFlowTemplate.id)
        .where(
            CollabFlowTemplate.tenant_id == tenant_id,
            CollabFlowTemplate.drawer_id == drawer_id,
        )
        .limit(1)
    )
    if existing is not None:
        return
    for spec in _BUILTIN_FLOW_TEMPLATES:
        db.add(
            CollabFlowTemplate(
                tenant_id=tenant_id,
                drawer_id=drawer_id,
                name=spec['name'],
                note=spec['note'],
                deliverable_shape=spec['deliverable_shape'],
                task_steps=list(spec['task_steps']),
                kickoff_prompt=spec['kickoff_prompt'],
                acceptance_checklist=list(spec['acceptance_checklist']),
                origin='builtin',
                usage_count=0,
                created_by_user_id=actor_user_id,
            )
        )
    await db.flush()


@router.get('/templates', response_model=list[FlowTemplateOut])
async def list_collab_flow_templates(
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
        'collab.template.list',
        'drawer',
        drawer_id,
        x_service_token,
        x_model_source,
    )
    await _ensure_builtin_templates(
        db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, actor_user_id=principal.user.id
    )
    await db.commit()
    rows = (
        (
            await db.execute(
                select(CollabFlowTemplate)
                .where(
                    CollabFlowTemplate.tenant_id == principal.tenant_id,
                    CollabFlowTemplate.drawer_id == ctx.drawer.id,
                )
                .order_by(CollabFlowTemplate.usage_count.desc(), CollabFlowTemplate.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    return [FlowTemplateOut.model_validate(r) for r in rows]


@router.post('/templates', response_model=FlowTemplateOut, status_code=status.HTTP_201_CREATED)
async def create_collab_flow_template(
    drawer_id: uuid.UUID,
    body: FlowTemplateCreateIn,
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
        'collab.template.create',
        'drawer',
        drawer_id,
        x_service_token,
        x_model_source,
    )
    await _ensure_builtin_templates(
        db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, actor_user_id=principal.user.id
    )
    existing_rows = (
        (
            await db.execute(
                select(CollabFlowTemplate.id).where(
                    CollabFlowTemplate.tenant_id == principal.tenant_id,
                    CollabFlowTemplate.drawer_id == ctx.drawer.id,
                )
            )
        )
        .scalars()
        .all()
    )
    if len(existing_rows) >= MAX_TEMPLATES_PER_DRAWER:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f'每个协作空间最多保存 {MAX_TEMPLATES_PER_DRAWER} 个流程模板，请先删除不用的模板',
        )
    task_steps = [s.model_dump() for s in body.task_steps]
    checklist = [c.strip()[:400] for c in body.acceptance_checklist if c and c.strip()]
    note = body.note.strip()
    kickoff_prompt = body.kickoff_prompt.strip()
    origin = 'manual'
    if body.source_goal_id is not None:
        origin = 'saved'
        src_goal = await get_collab_goal_or_404(
            db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, goal_id=body.source_goal_id
        )
        if not note:
            note = (src_goal.description or '')[:2000]
        if not checklist and isinstance(src_goal.acceptance_criteria, list):
            checklist = [
                str(item.get('text') or '').strip()[:400]
                for item in src_goal.acceptance_criteria
                if isinstance(item, dict) and str(item.get('text') or '').strip()
            ]
        if not task_steps:
            src_tasks = (
                (
                    await db.execute(
                        select(CollabTask)
                        .where(
                            CollabTask.tenant_id == principal.tenant_id,
                            CollabTask.drawer_id == ctx.drawer.id,
                            CollabTask.goal_id == src_goal.id,
                        )
                        .order_by(CollabTask.kanban_order.asc(), CollabTask.created_at.asc())
                    )
                )
                .scalars()
                .all()
            )
            src_edges = (
                (
                    await db.execute(
                        select(CollabTaskEdge).where(
                            CollabTaskEdge.tenant_id == principal.tenant_id,
                            CollabTaskEdge.drawer_id == ctx.drawer.id,
                            CollabTaskEdge.goal_id == src_goal.id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            code_by_id = {
                t.id: (t.step_code or str(idx + 1)) for idx, t in enumerate(src_tasks)
            }
            deps_by_task: dict[uuid.UUID, list[str]] = {}
            for e in src_edges:
                if e.from_task_id in code_by_id:
                    deps_by_task.setdefault(e.to_task_id, []).append(code_by_id[e.from_task_id])
            task_steps = [
                {
                    'step_code': code_by_id[t.id],
                    'title': t.title,
                    'description': t.description,
                    'executor_kind': getattr(t, 'executor_kind', 'human') or 'human',
                    'output_format': getattr(t, 'output_format', 'html') or 'html',
                    'depends_on_steps': deps_by_task.get(t.id, []),
                }
                for t in src_tasks[:30]
            ]
    tpl = CollabFlowTemplate(
        tenant_id=principal.tenant_id,
        drawer_id=ctx.drawer.id,
        name=body.name.strip(),
        note=note,
        deliverable_shape=body.deliverable_shape.strip(),
        task_steps=task_steps,
        kickoff_prompt=kickoff_prompt,
        acceptance_checklist=checklist,
        origin=origin,
        usage_count=0,
        created_by_user_id=principal.user.id,
    )
    db.add(tpl)
    await db.flush()
    await _audit(
        db,
        principal,
        ctx,
        action='collab.template.create',
        target_type='collab_flow_template',
        target_id=tpl.id,
        detail={'name': tpl.name, 'origin': tpl.origin, 'step_count': len(task_steps)},
    )
    await db.commit()
    await db.refresh(tpl)
    return FlowTemplateOut.model_validate(tpl)


@router.patch('/templates/{template_id}', response_model=FlowTemplateOut)
async def update_collab_flow_template(
    drawer_id: uuid.UUID,
    template_id: uuid.UUID,
    body: FlowTemplateUpdateIn,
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
        'collab.template.update',
        'collab_flow_template',
        template_id,
        x_service_token,
        x_model_source,
    )
    tpl = await db.scalar(
        select(CollabFlowTemplate).where(
            CollabFlowTemplate.tenant_id == principal.tenant_id,
            CollabFlowTemplate.drawer_id == ctx.drawer.id,
            CollabFlowTemplate.id == template_id,
        )
    )
    if tpl is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='流程模板不存在')
    fields = body.model_fields_set
    if 'name' in fields and body.name is not None:
        tpl.name = body.name.strip()
    if 'note' in fields and body.note is not None:
        tpl.note = body.note.strip()
    if 'deliverable_shape' in fields and body.deliverable_shape is not None:
        tpl.deliverable_shape = body.deliverable_shape.strip()
    if 'task_steps' in fields and body.task_steps is not None:
        tpl.task_steps = [s.model_dump() for s in body.task_steps]
    if 'kickoff_prompt' in fields and body.kickoff_prompt is not None:
        tpl.kickoff_prompt = body.kickoff_prompt.strip()
    if 'acceptance_checklist' in fields and body.acceptance_checklist is not None:
        tpl.acceptance_checklist = [
            c.strip()[:400] for c in body.acceptance_checklist if c and c.strip()
        ]
    tpl.updated_at = utcnow()
    await _audit(
        db,
        principal,
        ctx,
        action='collab.template.update',
        target_type='collab_flow_template',
        target_id=tpl.id,
        detail={'updated_fields': sorted(fields)},
    )
    await db.commit()
    await db.refresh(tpl)
    return FlowTemplateOut.model_validate(tpl)


@router.delete('/templates/{template_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_collab_flow_template(
    drawer_id: uuid.UUID,
    template_id: uuid.UUID,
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
        'collab.template.delete',
        'collab_flow_template',
        template_id,
        x_service_token,
        x_model_source,
    )
    tpl = await db.scalar(
        select(CollabFlowTemplate).where(
            CollabFlowTemplate.tenant_id == principal.tenant_id,
            CollabFlowTemplate.drawer_id == ctx.drawer.id,
            CollabFlowTemplate.id == template_id,
        )
    )
    if tpl is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='流程模板不存在')
    await _audit(
        db,
        principal,
        ctx,
        action='collab.template.delete',
        target_type='collab_flow_template',
        target_id=tpl.id,
        detail={'name': tpl.name},
    )
    await db.delete(tpl)
    await db.commit()


@router.post('/templates/{template_id}/apply', response_model=CollabGoalGraphOut, status_code=status.HTTP_201_CREATED)
async def apply_collab_flow_template(
    drawer_id: uuid.UUID,
    template_id: uuid.UUID,
    body: FlowTemplateApplyIn,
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
        'collab.template.apply',
        'collab_flow_template',
        template_id,
        x_service_token,
        x_model_source,
    )
    tpl = await db.scalar(
        select(CollabFlowTemplate)
        .where(
            CollabFlowTemplate.tenant_id == principal.tenant_id,
            CollabFlowTemplate.drawer_id == ctx.drawer.id,
            CollabFlowTemplate.id == template_id,
        )
        .with_for_update()
    )
    if tpl is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='流程模板不存在')
    raw_checklist = (
        body.acceptance_checklist
        if body.acceptance_checklist is not None
        else list(tpl.acceptance_checklist or [])
    )
    criteria = [
        {'id': f'tpl_{idx + 1}', 'text': str(text).strip()[:400], 'done': False}
        for idx, text in enumerate(raw_checklist)
        if str(text).strip()
    ]
    goal = CollabGoal(
        tenant_id=principal.tenant_id,
        drawer_id=ctx.drawer.id,
        title=(body.title or tpl.name).strip()[:200],
        description=(body.description if body.description is not None else tpl.note or ''),
        goal_type='completion',
        acceptance_criteria=criteria,
        auto_relay_enabled=body.auto_relay_enabled,
        owner_user_id=principal.user.id,
        status='active',
    )
    db.add(goal)
    await db.flush()
    raw_steps = (
        [s.model_dump() for s in body.task_steps]
        if body.task_steps is not None
        else list(tpl.task_steps or [])
    )
    created_tasks: list[CollabTask] = []
    task_by_code: dict[str, CollabTask] = {}
    for idx, step in enumerate(raw_steps[:30]):
        if not isinstance(step, dict):
            continue
        title = str(step.get('title') or '').strip()[:240]
        if not title:
            continue
        code = (str(step.get('step_code') or '').strip()[:24] or str(idx + 1))
        exec_kind = str(step.get('executor_kind') or 'cloud_ai')
        if exec_kind not in ('cloud_ai', 'ai_assist', 'human'):
            exec_kind = 'human'
        out_fmt = str(step.get('output_format') or 'html')
        if out_fmt not in ('txt', 'md', 'html', 'svg', 'png', 'docx', 'xlsx', 'pdf', 'xmind', 'pptx'):
            out_fmt = 'html'
        task = CollabTask(
            tenant_id=principal.tenant_id,
            drawer_id=ctx.drawer.id,
            goal_id=goal.id,
            title=title,
            description=str(step.get('description') or ''),
            status='todo',
            priority='medium',
            kanban_order=idx,
            step_code=code,
            executor_kind=exec_kind,
            output_format=out_fmt,
            source_kind='manual',
            version=1,
            created_by_user_id=principal.user.id,
            created_by_agent_token_id=principal.agent_token.id if principal.agent_token else None,
        )
        db.add(task)
        created_tasks.append(task)
        task_by_code[code] = task
    await db.flush()
    created_edges: list[CollabTaskEdge] = []
    for idx, step in enumerate(raw_steps[:30]):
        if not isinstance(step, dict):
            continue
        code = (str(step.get('step_code') or '').strip()[:24] or str(idx + 1))
        to_task = task_by_code.get(code)
        if to_task is None:
            continue
        for dep_code in step.get('depends_on_steps') or []:
            from_task = task_by_code.get(str(dep_code).strip())
            if from_task is None or from_task.id == to_task.id:
                continue
            edge = await create_edge_validated(
                db,
                tenant_id=principal.tenant_id,
                drawer_id=ctx.drawer.id,
                goal_id=goal.id,
                from_task_id=from_task.id,
                to_task_id=to_task.id,
            )
            created_edges.append(edge)
    tpl.usage_count = int(tpl.usage_count or 0) + 1
    tpl.updated_at = utcnow()
    await _audit(
        db,
        principal,
        ctx,
        action='collab.template.apply',
        target_type='collab_flow_template',
        target_id=tpl.id,
        detail={'goal_id': str(goal.id), 'task_count': len(created_tasks), 'edge_count': len(created_edges)},
    )
    await db.commit()
    await db.refresh(goal)
    return CollabGoalGraphOut(
        goal=CollabGoalOut.model_validate(goal),
        tasks=[build_task_out(t, []) for t in created_tasks],
        edges=[CollabTaskEdgeOut.model_validate(e) for e in created_edges],
        proposals_pending=[],
    )


_USED_EXTERNAL_CALLBACKS: dict[str, int] = {}


def _verify_external_callback_token(token: str, *, secret: str, expected_drawer_id: uuid.UUID) -> dict:
    if not token or '.' not in token:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无效的外部回调签名凭证')
    b64, sig = token.split('.', 1)
    expected_sig = hmac.new(secret.encode('utf-8'), b64.encode('ascii'), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='外部回调签名校验失败')
    padded = b64 + '=' * (-len(b64) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(padded.encode('ascii')).decode('utf-8'))
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='外部回调载荷无法解析') from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='外部回调载荷格式无效')
    now_ts = int(time.time())
    exp = int(payload.get('e') or 0)
    if exp <= now_ts:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='外部回调凭证已过期')
    if str(payload.get('d') or '') != str(expected_drawer_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='外部回调空间不匹配')
    kind = str(payload.get('k') or '')
    action = str(payload.get('a') or '')
    if kind not in ('proposal_card', 'action_gate_card') or action not in ('approve', 'counter_propose', 'reject'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='外部回调类型或动作不在白名单内')
    return {
        'drawer_id': str(expected_drawer_id),
        'target_id': str(payload.get('t') or ''),
        'kind': kind,
        'action': action,
        'expires_at': exp,
    }


async def _claim_external_callback_once(token: str, *, expires_at: int) -> bool:
    digest = hashlib.sha256(token.encode('utf-8')).hexdigest()
    ttl = max(60, min(86400, expires_at - int(time.time()) + 60))
    try:
        redis_conn = get_redis_client()
        claimed = await redis_conn.set(f'collab:extcb:{digest}', '1', nx=True, ex=ttl)
        return bool(claimed)
    except Exception:  # noqa: BLE001
        pass
    now_ts = int(time.time())
    for k, exp_v in list(_USED_EXTERNAL_CALLBACKS.items()):
        if exp_v <= now_ts:
            _USED_EXTERNAL_CALLBACKS.pop(k, None)
    if digest in _USED_EXTERNAL_CALLBACKS:
        return False
    _USED_EXTERNAL_CALLBACKS[digest] = expires_at
    return True


@router.post(
    '/external-callback',
    response_model=ExternalCallbackOut,
    dependencies=[Depends(require_internal_service)],
)
async def handle_external_collab_callback(
    drawer_id: uuid.UUID,
    body: ExternalCallbackIn,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    secret = (get_settings().collab_external_callback_secret or '').strip()
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail='未配置外部通道回调签名密钥（COLLAB_EXTERNAL_CALLBACK_SECRET）',
        )
    verified = _verify_external_callback_token(
        body.callback_token, secret=secret, expected_drawer_id=drawer_id
    )
    if not await _claim_external_callback_once(body.callback_token, expires_at=verified['expires_at']):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该外部回调已处理，禁止重放')
    ctx = await _auth(
        db,
        principal,
        drawer_id,
        'edit_own',
        'collab:write',
        f'collab.external_callback.{verified["kind"]}',
        'drawer',
        drawer_id,
        x_service_token,
        x_model_source,
    )
    kind = verified['kind']
    action = verified['action']
    target_id = verified['target_id']
    applied = False
    if kind == 'proposal_card':
        try:
            proposal_uuid = uuid.UUID(target_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail='提案编号格式无效') from exc
        proposal = await decide_proposal(
            db,
            ctx=ctx,
            principal=principal,
            proposal_id=proposal_uuid,
            action=action,  # type: ignore[arg-type]
            counter_note=body.counter_note,
        )
        applied = proposal.status == 'approved'
        detail = f'已通过外部通道（{body.channel}）处理计划变更提案：{proposal.status}'
    else:
        if action == 'approve':
            room = await get_or_create_space_chat_room(db, drawer=ctx.drawer)
            msg = SpaceChatMessage(
                tenant_id=principal.tenant_id,
                room_id=room.id,
                drawer_id=ctx.drawer.id,
                sender_type='system',
                sender_user_id=None,
                sender_agent_token_id=principal.agent_token.id if principal.agent_token else None,
                msg_type='system_event',
                content_text=f'已通过外部通道确认高危动作（gate={target_id}）',
                payload_json={
                    'gate_id': target_id,
                    'source': 'external_channel',
                    'channel': body.channel,
                    'confirmed_by_user_id': str(principal.user.id),
                },
            )
            db.add(msg)
            applied = True
            detail = f'已通过外部通道（{body.channel}）确认执行高危动作'
        else:
            detail = f'已通过外部通道（{body.channel}）拒绝高危动作，未执行外部写入'
    await _audit(
        db,
        principal,
        ctx,
        action='collab.external_callback',
        target_type='drawer',
        target_id=ctx.drawer.id,
        detail={
            'source': 'external_channel',
            'channel': body.channel,
            'kind': kind,
            'target_id': target_id,
            'action': action,
            'applied': applied,
        },
    )
    await db.commit()
    return ExternalCallbackOut(
        kind=kind, target_id=target_id, action=action, applied=applied, detail=detail
    )


global_router = APIRouter(prefix='/collab', tags=['Collaborative Todos'])


@global_router.get('/my-todos')
async def list_my_collab_todos(
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    """Real-time SQL-ACL 4-group Todo Center aggregation across all accessible collab projects."""
    from datetime import datetime, timezone
    from sqlalchemy import or_

    from app.models.drawer import Drawer
    from app.services.search_service import compute_user_acl_filters

    acl_map = await compute_user_acl_filters(
        db, principal.user, agent=bool(principal.agent_token)
    )
    collab_acl = {
        did: acc
        for did, acc in acl_map.items()
        if acc.drawer.drawer_type == 'collab' and acc.drawer.status == 'active'
    }
    if not collab_acl:
        return {
            'assigned_to_me': [],
            'ai_drafts_waiting_me': [],
            'pending_collab_approvals': [],
            'completed_recent': [],
            'counts': {
                'assigned_to_me': 0,
                'ai_drafts_waiting_me': 0,
                'pending_collab_approvals': 0,
                'completed_recent': 0,
                'total_actionable': 0,
            },
        }
    drawer_ids = list(collab_acl.keys())
    drawer_map: dict[uuid.UUID, Drawer] = {did: acc.drawer for did, acc in collab_acl.items()}
    access_map = {
        did: await resolve_drawer_access(db, principal.user, d)
        for did, d in drawer_map.items()
    }
    uid = principal.user.id
    now = datetime.now(timezone.utc)

    goals = (
        await db.scalars(
            select(CollabGoal).where(
                CollabGoal.tenant_id == principal.tenant_id,
                CollabGoal.drawer_id.in_(drawer_ids),
            )
        )
    ).all()
    goal_map = {g.id: g for g in goals}

    assigned_task_ids = set(
        (
            await db.scalars(
                select(CollabTaskAssignee.task_id).where(
                    CollabTaskAssignee.tenant_id == principal.tenant_id,
                    CollabTaskAssignee.drawer_id.in_(drawer_ids),
                    CollabTaskAssignee.user_id == uid,
                )
            )
        ).all()
    )

    all_tasks = (
        await db.scalars(
            select(CollabTask).where(
                CollabTask.tenant_id == principal.tenant_id,
                CollabTask.drawer_id.in_(drawer_ids),
                or_(
                    CollabTask.assignee_user_id == uid,
                    CollabTask.id.in_(assigned_task_ids) if assigned_task_ids else False,
                    CollabTask.status == 'waiting_approval',
                    CollabTask.status == 'done',
                ),
            )
        )
    ).all()

    priority_rank = {'urgent': 0, 'high': 1, 'medium': 2, 'low': 3}

    def _task_item(t: CollabTask) -> dict:
        g = goal_map.get(t.goal_id)
        d = drawer_map[t.drawer_id]
        overdue = bool(t.due_at and t.due_at < now and t.status != 'done')
        return {
            'id': str(t.id),
            'drawer_id': str(t.drawer_id),
            'drawer_name': d.name,
            'goal_id': str(t.goal_id),
            'goal_title': g.title if g else '',
            'title': t.title,
            'step_code': t.step_code,
            'status': t.status,
            'priority': t.priority,
            'executor_kind': t.executor_kind,
            'output_format': t.output_format,
            'due_at': t.due_at,
            'is_overdue': overdue,
            'deliverable_note': t.deliverable_note,
            'deliverable_asset_id': str(t.deliverable_asset_id) if t.deliverable_asset_id else None,
            'progress_note': t.progress_note,
            'updated_at': t.updated_at,
        }

    assigned_to_me: list[dict] = []
    ai_drafts_waiting_me: list[dict] = []
    completed_recent: list[dict] = []

    for t in all_tasks:
        is_mine = t.assignee_user_id == uid or t.id in assigned_task_ids
        g = goal_map.get(t.goal_id)
        d = drawer_map[t.drawer_id]
        acc = access_map[t.drawer_id]
        can_review = (
            is_mine
            or (g is not None and g.owner_user_id == uid)
            or d.owner_user_id == uid
            or acc.allows('edit_any')
        )
        if t.status in ('todo', 'in_progress', 'blocked') and is_mine:
            assigned_to_me.append(_task_item(t))
        elif t.status == 'waiting_approval' and can_review:
            ai_drafts_waiting_me.append(_task_item(t))
        elif t.status == 'done' and (is_mine or (g is not None and g.owner_user_id == uid)):
            completed_recent.append({'kind': 'task', **_task_item(t)})

    assigned_to_me.sort(
        key=lambda x: (
            0 if x['is_overdue'] else 1,
            x['due_at'] or datetime.max.replace(tzinfo=timezone.utc),
            priority_rank.get(x['priority'], 9),
        )
    )
    ai_drafts_waiting_me.sort(key=lambda x: x['updated_at'], reverse=True)

    # Pending PlanChangeProposals & high-risk action gates
    proposals = (
        await db.scalars(
            select(PlanChangeProposal)
            .where(
                PlanChangeProposal.tenant_id == principal.tenant_id,
                PlanChangeProposal.drawer_id.in_(drawer_ids),
                PlanChangeProposal.status == 'pending',
                PlanChangeProposal.expires_at > now,
            )
            .order_by(PlanChangeProposal.created_at.desc())
            .limit(40)
        )
    ).all()
    pending_collab_approvals: list[dict] = []
    for p in proposals:
        acc = access_map[p.drawer_id]
        d = drawer_map[p.drawer_id]
        g = goal_map.get(p.goal_id)
        if acc.allows('edit_own') or d.owner_user_id == uid or (g is not None and g.owner_user_id == uid):
            pending_collab_approvals.append(
                {
                    'kind': 'plan_proposal',
                    'id': str(p.id),
                    'drawer_id': str(p.drawer_id),
                    'drawer_name': d.name,
                    'goal_id': str(p.goal_id),
                    'goal_title': g.title if g else '',
                    'title': p.summary or '计划变更提案待审批',
                    'changes_count': len(p.changes_json or []),
                    'expires_at': p.expires_at,
                    'created_at': p.created_at,
                }
            )

    gate_msgs = (
        await db.scalars(
            select(SpaceChatMessage)
            .where(
                SpaceChatMessage.tenant_id == principal.tenant_id,
                SpaceChatMessage.drawer_id.in_(drawer_ids),
                SpaceChatMessage.msg_type == 'action_gate_card',
            )
            .order_by(SpaceChatMessage.created_at.desc())
            .limit(30)
        )
    ).all()
    for gm in gate_msgs:
        payload = gm.payload_json if isinstance(gm.payload_json, dict) else {}
        if str(payload.get('status') or 'pending') != 'pending':
            continue
        acc = access_map[gm.drawer_id]
        d = drawer_map[gm.drawer_id]
        if acc.allows('edit_own') or d.owner_user_id == uid:
            pending_collab_approvals.append(
                {
                    'kind': 'action_gate',
                    'id': str(gm.id),
                    'drawer_id': str(gm.drawer_id),
                    'drawer_name': d.name,
                    'goal_id': str(payload.get('goal_id') or ''),
                    'goal_title': str(payload.get('goal_title') or ''),
                    'title': gm.content_text or str(payload.get('action_summary') or '高危外部动作待确认'),
                    'gate_id': str(payload.get('gate_id') or gm.id),
                    'created_at': gm.created_at,
                }
            )

    completed_recent.sort(key=lambda x: x['updated_at'], reverse=True)
    completed_recent = completed_recent[:25]

    counts = {
        'assigned_to_me': len(assigned_to_me),
        'ai_drafts_waiting_me': len(ai_drafts_waiting_me),
        'pending_collab_approvals': len(pending_collab_approvals),
        'completed_recent': len(completed_recent),
        'total_actionable': (
            len(assigned_to_me) + len(ai_drafts_waiting_me) + len(pending_collab_approvals)
        ),
    }
    return {
        'assigned_to_me': assigned_to_me,
        'ai_drafts_waiting_me': ai_drafts_waiting_me,
        'pending_collab_approvals': pending_collab_approvals,
        'completed_recent': completed_recent,
        'counts': counts,
    }
