"""REST routes for collaborative space goals, task DAG, and plan change proposals.

Prefix: /api/v1/drawers/{drawer_id}/collab
Strictly aligned with docs/development/17-collab-tasks-execution/01-contracts-spec.md.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal
from app.db.session import get_db
from app.models.asset import AssetNode
from app.models.collab import CollabGoal, CollabTask, CollabTaskEdge, PlanChangeProposal, utcnow
from app.schemas.collab import (
    CollabGoalCreate,
    CollabGoalGraphOut,
    CollabGoalOut,
    CollabGoalUpdate,
    CollabTaskCreate,
    CollabTaskEdgeCreate,
    CollabTaskEdgeOut,
    CollabTaskOut,
    CollabTaskUpdate,
    GoalStatus,
    PlanChangeProposalCreate,
    PlanChangeProposalDecide,
    PlanChangeProposalOut,
    ProposalStatus,
)
from app.services.audit_service import record_audit
from app.services.collab_service import (
    authorize_collab_drawer,
    create_edge_validated,
    create_proposal_idempotent,
    decide_proposal,
    ensure_active_tenant_user,
    ensure_utc,
    get_collab_goal_or_404,
    unlock_downstream_tasks,
)
from app.services.permission_service import AuthPrincipal

router = APIRouter(prefix='/drawers/{drawer_id}/collab', tags=['Collab Tasks'])


@router.get('/goals', response_model=list[CollabGoalOut])
async def list_collab_goals(
    drawer_id: uuid.UUID,
    goal_status: GoalStatus | None = Query(default=None, alias='status'),
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    await authorize_collab_drawer(
        db,
        principal,
        drawer_id=drawer_id,
        required_capability='view_meta',
        agent_scope='collab:read',
        audit_action='collab.goal.list',
        audit_target_type='collab_goal',
        x_service_token=x_service_token,
        x_model_source=x_model_source,
    )
    stmt = select(CollabGoal).where(
        CollabGoal.tenant_id == principal.tenant_id,
        CollabGoal.drawer_id == drawer_id,
    )
    if goal_status is not None:
        stmt = stmt.where(CollabGoal.status == goal_status)
    rows = (await db.execute(stmt.order_by(CollabGoal.created_at.desc(), CollabGoal.id.desc()))).scalars().all()
    return [CollabGoalOut.model_validate(row) for row in rows]


@router.post('/goals', response_model=CollabGoalOut, status_code=status.HTTP_201_CREATED)
async def create_collab_goal(
    drawer_id: uuid.UUID,
    body: CollabGoalCreate,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    ctx = await authorize_collab_drawer(
        db,
        principal,
        drawer_id=drawer_id,
        required_capability='edit_own',
        agent_scope='collab:write',
        audit_action='collab.goal.create',
        audit_target_type='collab_goal',
        x_service_token=x_service_token,
        x_model_source=x_model_source,
    )
    owner_user_id = body.owner_user_id or principal.user.id
    if owner_user_id != principal.user.id:
        await ensure_active_tenant_user(db, principal.tenant_id, owner_user_id, label='目标负责人')

    goal = CollabGoal(
        tenant_id=principal.tenant_id,
        drawer_id=ctx.drawer.id,
        title=body.title.strip(),
        description=body.description,
        owner_user_id=owner_user_id,
        due_at=ensure_utc(body.due_at) if body.due_at is not None else None,
        status=body.status,
        origin_id=body.origin_id,
    )
    db.add(goal)
    await db.flush()
    await record_audit(
        db,
        action='collab.goal.create',
        target_type='collab_goal',
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=ctx.delegation_grant.id if ctx.delegation_grant else None,
        target_id=goal.id,
        drawer_id=ctx.drawer.id,
        origin_id=goal.origin_id,
        detail_json={'title': goal.title, 'status': goal.status},
        ip_address=principal.ip_address,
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
    ctx = await authorize_collab_drawer(
        db,
        principal,
        drawer_id=drawer_id,
        required_capability='edit_own',
        agent_scope='collab:write',
        audit_action='collab.goal.update',
        audit_target_type='collab_goal',
        target_id=goal_id,
        x_service_token=x_service_token,
        x_model_source=x_model_source,
    )
    goal = await get_collab_goal_or_404(db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, goal_id=goal_id)
    fields = body.model_fields_set
    if 'title' in fields and body.title is not None:
        goal.title = body.title.strip()
    if 'description' in fields and body.description is not None:
        goal.description = body.description
    if 'owner_user_id' in fields and body.owner_user_id is not None:
        await ensure_active_tenant_user(db, principal.tenant_id, body.owner_user_id, label='目标负责人')
        goal.owner_user_id = body.owner_user_id
    if 'due_at' in fields:
        goal.due_at = ensure_utc(body.due_at) if body.due_at is not None else None
    if 'status' in fields and body.status is not None:
        goal.status = body.status
    goal.updated_at = utcnow()
    await record_audit(
        db,
        action='collab.goal.update',
        target_type='collab_goal',
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=ctx.delegation_grant.id if ctx.delegation_grant else None,
        target_id=goal.id,
        drawer_id=ctx.drawer.id,
        origin_id=goal.origin_id,
        detail_json={'updated_fields': sorted(fields), 'status': goal.status},
        ip_address=principal.ip_address,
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
):
    ctx = await authorize_collab_drawer(
        db,
        principal,
        drawer_id=drawer_id,
        required_capability='view_meta',
        agent_scope='collab:read',
        audit_action='collab.goal.graph',
        audit_target_type='collab_goal',
        target_id=goal_id,
        x_service_token=x_service_token,
        x_model_source=x_model_source,
    )
    goal = await get_collab_goal_or_404(db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, goal_id=goal_id)
    tasks = (await db.execute(
        select(CollabTask).where(
            CollabTask.tenant_id == principal.tenant_id,
            CollabTask.drawer_id == ctx.drawer.id,
            CollabTask.goal_id == goal.id,
        ).order_by(CollabTask.kanban_order.asc(), CollabTask.created_at.asc(), CollabTask.id.asc())
    )).scalars().all()
    edges = (await db.execute(
        select(CollabTaskEdge).where(
            CollabTaskEdge.tenant_id == principal.tenant_id,
            CollabTaskEdge.drawer_id == ctx.drawer.id,
            CollabTaskEdge.goal_id == goal.id,
        ).order_by(CollabTaskEdge.created_at.asc(), CollabTaskEdge.id.asc())
    )).scalars().all()
    now = utcnow()
    proposals_pending = (await db.execute(
        select(PlanChangeProposal).where(
            PlanChangeProposal.tenant_id == principal.tenant_id,
            PlanChangeProposal.drawer_id == ctx.drawer.id,
            PlanChangeProposal.goal_id == goal.id,
            PlanChangeProposal.status == 'pending',
            PlanChangeProposal.expires_at > now,
        ).order_by(PlanChangeProposal.created_at.desc(), PlanChangeProposal.id.desc())
    )).scalars().all()

    return CollabGoalGraphOut(
        goal=CollabGoalOut.model_validate(goal),
        tasks=[CollabTaskOut.model_validate(t) for t in tasks],
        edges=[CollabTaskEdgeOut.model_validate(e) for e in edges],
        proposals_pending=[PlanChangeProposalOut.model_validate(p) for p in proposals_pending],
    )


@router.post('/goals/{goal_id}/tasks', response_model=CollabTaskOut, status_code=status.HTTP_201_CREATED)
async def create_collab_task(
    drawer_id: uuid.UUID,
    goal_id: uuid.UUID,
    body: CollabTaskCreate,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    ctx = await authorize_collab_drawer(
        db,
        principal,
        drawer_id=drawer_id,
        required_capability='edit_own',
        agent_scope='collab:write',
        audit_action='collab.task.create',
        audit_target_type='collab_task',
        target_id=goal_id,
        x_service_token=x_service_token,
        x_model_source=x_model_source,
    )
    goal = await get_collab_goal_or_404(db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, goal_id=goal_id)
    if body.assignee_user_id is not None:
        await ensure_active_tenant_user(db, principal.tenant_id, body.assignee_user_id, label='负责人')

    origin_id = body.origin_id
    if origin_id is None and body.parent_asset_id is not None:
        asset = await db.scalar(
            select(AssetNode).where(
                AssetNode.tenant_id == principal.tenant_id,
                AssetNode.drawer_id == ctx.drawer.id,
                AssetNode.id == body.parent_asset_id,
                AssetNode.is_deleted.is_(False),
            )
        )
        if asset is not None:
            origin_id = asset.origin_id

    task = CollabTask(
        tenant_id=principal.tenant_id,
        drawer_id=ctx.drawer.id,
        goal_id=goal.id,
        title=body.title.strip(),
        description=body.description,
        assignee_user_id=body.assignee_user_id,
        status=body.status,
        priority=body.priority,
        due_at=ensure_utc(body.due_at) if body.due_at is not None else None,
        kanban_order=body.kanban_order,
        source_kind=body.source_kind,
        origin_id=origin_id,
        parent_asset_id=body.parent_asset_id,
        version=1,
        created_by_user_id=principal.user.id,
        created_by_agent_token_id=principal.agent_token.id if principal.agent_token else None,
    )
    db.add(task)
    await db.flush()
    await record_audit(
        db,
        action='collab.task.create',
        target_type='collab_task',
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=ctx.delegation_grant.id if ctx.delegation_grant else None,
        target_id=task.id,
        drawer_id=ctx.drawer.id,
        origin_id=task.origin_id,
        detail_json={'goal_id': str(goal.id), 'title': task.title, 'status': task.status, 'source_kind': task.source_kind},
        ip_address=principal.ip_address,
    )
    await db.commit()
    await db.refresh(task)
    return CollabTaskOut.model_validate(task)


@router.patch('/tasks/{task_id}', response_model=CollabTaskOut)
async def update_collab_task(
    drawer_id: uuid.UUID,
    task_id: uuid.UUID,
    body: CollabTaskUpdate,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    ctx = await authorize_collab_drawer(
        db,
        principal,
        drawer_id=drawer_id,
        required_capability='edit_own',
        agent_scope='collab:write',
        audit_action='collab.task.update',
        audit_target_type='collab_task',
        target_id=task_id,
        x_service_token=x_service_token,
        x_model_source=x_model_source,
    )
    task = await db.scalar(
        select(CollabTask).where(
            CollabTask.tenant_id == principal.tenant_id,
            CollabTask.drawer_id == ctx.drawer.id,
            CollabTask.id == task_id,
        ).with_for_update()
    )
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='协作任务不存在')

    if body.expected_version is not None and task.version != body.expected_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f'任务版本冲突（期望版本 {body.expected_version}，当前版本 {task.version}），请刷新后重试。',
        )

    fields = body.model_fields_set
    previous_status = task.status
    if 'title' in fields and body.title is not None:
        task.title = body.title.strip()
    if 'description' in fields and body.description is not None:
        task.description = body.description
    if 'assignee_user_id' in fields:
        if body.assignee_user_id is not None:
            await ensure_active_tenant_user(db, principal.tenant_id, body.assignee_user_id, label='负责人')
        task.assignee_user_id = body.assignee_user_id
    if 'status' in fields and body.status is not None:
        task.status = body.status
    if 'priority' in fields and body.priority is not None:
        task.priority = body.priority
    if 'due_at' in fields:
        task.due_at = ensure_utc(body.due_at) if body.due_at is not None else None
    if 'kanban_order' in fields and body.kanban_order is not None:
        task.kanban_order = body.kanban_order

    task.version += 1
    task.updated_at = utcnow()
    await db.flush()

    unblocked_ids: list[uuid.UUID] = []
    if 'status' in fields and task.status == 'done':
        unblocked_ids = await unlock_downstream_tasks(
            db,
            drawer=ctx.drawer,
            completed_task=task,
            actor_user_id=principal.user.id,
        )

    await record_audit(
        db,
        action='collab.task.update',
        target_type='collab_task',
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=ctx.delegation_grant.id if ctx.delegation_grant else None,
        target_id=task.id,
        drawer_id=ctx.drawer.id,
        origin_id=task.origin_id,
        detail_json={
            'goal_id': str(task.goal_id),
            'previous_status': previous_status,
            'status': task.status,
            'version': task.version,
            'updated_fields': sorted(fields - {'expected_version'}),
            'unblocked_task_ids': [str(tid) for tid in unblocked_ids],
        },
        ip_address=principal.ip_address,
    )
    await db.commit()
    await db.refresh(task)
    return CollabTaskOut.model_validate(task)


@router.delete('/tasks/{task_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_collab_task(
    drawer_id: uuid.UUID,
    task_id: uuid.UUID,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    ctx = await authorize_collab_drawer(
        db,
        principal,
        drawer_id=drawer_id,
        required_capability='edit_own',
        agent_scope='collab:write',
        audit_action='collab.task.delete',
        audit_target_type='collab_task',
        target_id=task_id,
        x_service_token=x_service_token,
        x_model_source=x_model_source,
    )
    task = await db.scalar(
        select(CollabTask).where(
            CollabTask.tenant_id == principal.tenant_id,
            CollabTask.drawer_id == ctx.drawer.id,
            CollabTask.id == task_id,
        ).with_for_update()
    )
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='协作任务不存在')

    await db.execute(
        delete(CollabTaskEdge).where(
            CollabTaskEdge.tenant_id == principal.tenant_id,
            or_(CollabTaskEdge.from_task_id == task.id, CollabTaskEdge.to_task_id == task.id),
        )
    )
    await record_audit(
        db,
        action='collab.task.delete',
        target_type='collab_task',
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=ctx.delegation_grant.id if ctx.delegation_grant else None,
        target_id=task.id,
        drawer_id=ctx.drawer.id,
        origin_id=task.origin_id,
        detail_json={'goal_id': str(task.goal_id), 'title': task.title},
        ip_address=principal.ip_address,
    )
    await db.delete(task)
    await db.commit()


@router.post('/goals/{goal_id}/edges', response_model=CollabTaskEdgeOut, status_code=status.HTTP_201_CREATED)
async def create_collab_task_edge(
    drawer_id: uuid.UUID,
    goal_id: uuid.UUID,
    body: CollabTaskEdgeCreate,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    ctx = await authorize_collab_drawer(
        db,
        principal,
        drawer_id=drawer_id,
        required_capability='edit_own',
        agent_scope='collab:write',
        audit_action='collab.edge.create',
        audit_target_type='collab_task_edge',
        target_id=goal_id,
        x_service_token=x_service_token,
        x_model_source=x_model_source,
    )
    goal = await get_collab_goal_or_404(db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, goal_id=goal_id)
    edge = await create_edge_validated(
        db,
        tenant_id=principal.tenant_id,
        drawer_id=ctx.drawer.id,
        goal_id=goal.id,
        from_task_id=body.from_task_id,
        to_task_id=body.to_task_id,
    )
    await record_audit(
        db,
        action='collab.edge.create',
        target_type='collab_task_edge',
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=ctx.delegation_grant.id if ctx.delegation_grant else None,
        target_id=edge.id,
        drawer_id=ctx.drawer.id,
        detail_json={'goal_id': str(goal.id), 'from_task_id': str(edge.from_task_id), 'to_task_id': str(edge.to_task_id)},
        ip_address=principal.ip_address,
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
    ctx = await authorize_collab_drawer(
        db,
        principal,
        drawer_id=drawer_id,
        required_capability='edit_own',
        agent_scope='collab:write',
        audit_action='collab.edge.delete',
        audit_target_type='collab_task_edge',
        target_id=edge_id,
        x_service_token=x_service_token,
        x_model_source=x_model_source,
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

    await record_audit(
        db,
        action='collab.edge.delete',
        target_type='collab_task_edge',
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=ctx.delegation_grant.id if ctx.delegation_grant else None,
        target_id=edge.id,
        drawer_id=ctx.drawer.id,
        detail_json={'goal_id': str(edge.goal_id), 'from_task_id': str(edge.from_task_id), 'to_task_id': str(edge.to_task_id)},
        ip_address=principal.ip_address,
    )
    await db.delete(edge)
    await db.commit()


@router.get('/proposals', response_model=list[PlanChangeProposalOut])
async def list_plan_change_proposals(
    drawer_id: uuid.UUID,
    goal_id: uuid.UUID | None = Query(default=None),
    proposal_status: ProposalStatus | None = Query(default=None, alias='status'),
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    await authorize_collab_drawer(
        db,
        principal,
        drawer_id=drawer_id,
        required_capability='view_meta',
        agent_scope='collab:read',
        audit_action='collab.proposal.list',
        audit_target_type='plan_change_proposal',
        x_service_token=x_service_token,
        x_model_source=x_model_source,
    )
    stmt = select(PlanChangeProposal).where(
        PlanChangeProposal.tenant_id == principal.tenant_id,
        PlanChangeProposal.drawer_id == drawer_id,
    )
    if goal_id is not None:
        stmt = stmt.where(PlanChangeProposal.goal_id == goal_id)
    if proposal_status is not None:
        stmt = stmt.where(PlanChangeProposal.status == proposal_status)
    rows = (await db.execute(
        stmt.order_by(PlanChangeProposal.created_at.desc(), PlanChangeProposal.id.desc())
    )).scalars().all()
    return [PlanChangeProposalOut.model_validate(r) for r in rows]


@router.post('/proposals', response_model=PlanChangeProposalOut, status_code=status.HTTP_201_CREATED)
async def create_plan_change_proposal(
    drawer_id: uuid.UUID,
    body: PlanChangeProposalCreate,
    response: Response,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    ctx = await authorize_collab_drawer(
        db,
        principal,
        drawer_id=drawer_id,
        required_capability='edit_own',
        agent_scope='collab:propose',
        audit_action='collab.proposal.create',
        audit_target_type='plan_change_proposal',
        target_id=body.goal_id,
        x_service_token=x_service_token,
        x_model_source=x_model_source,
    )
    goal = await get_collab_goal_or_404(db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, goal_id=body.goal_id)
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
    ctx = await authorize_collab_drawer(
        db,
        principal,
        drawer_id=drawer_id,
        required_capability='edit_own',
        agent_scope='collab:write',
        audit_action=f'collab.proposal.{body.action}',
        audit_target_type='plan_change_proposal',
        target_id=proposal_id,
        x_service_token=x_service_token,
        x_model_source=x_model_source,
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
