"""Collab member, goal CRUD, graph, and DAG edge routes."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal, resolve_act_as_principal
from app.db.session import get_db
from app.models.collab import (
    CollabGoal,
    CollabTask,
    CollabTaskEdge,
    PlanChangeProposal,
    utcnow,
)
from app.models.org import User
from app.schemas.collab import (
    CollabGoalCreate,
    CollabGoalGraphOut,
    CollabGoalOut,
    CollabGoalUpdate,
    CollabMemberOut,
    CollabTaskEdgeCreate,
    CollabTaskEdgeOut,
    GoalStatus,
    PlanChangeProposalOut,
)
from app.services.collab_service import (
    build_task_out,
    create_edge_validated,
    ensure_active_tenant_user,
    ensure_goal_mutable,
    ensure_utc,
    expire_overdue_proposals,
    get_asset_title_map,
    get_collab_goal_or_404,
    get_skill_name_map,
    get_task_assignee_map,
    release_unblocked_tasks,
)
from app.services.event_service import resolve_related_recipients
from app.services.permission_service import AuthPrincipal

from app.api.routes.collab_route_helpers import (
    _audit,
    _auth,
    _collab_route_fn,
)

router = APIRouter(tags=['Collab Tasks'])
logger = logging.getLogger(__name__)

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
    goal = await _collab_route_fn('get_collab_goal_or_404', get_collab_goal_or_404)(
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
    goal = await _collab_route_fn('get_collab_goal_or_404', get_collab_goal_or_404)(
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
    goal = await _collab_route_fn('get_collab_goal_or_404', get_collab_goal_or_404)(
        db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, goal_id=goal_id
    )
    await ensure_goal_mutable(goal)
    edge = await _collab_route_fn('create_edge_validated', create_edge_validated)(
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
    goal = await _collab_route_fn('get_collab_goal_or_404', get_collab_goal_or_404)(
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


