"""Collab plan-change proposals, authorized tools, team progress, and action gate routes."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal, resolve_act_as_principal
from app.db.session import get_db
from app.models.collab import (
    PlanChangeProposal,
    SpaceChatMessage,
)
from app.schemas.collab import (
    ActionGateExecuteIn,
    ActionGateExecuteOut,
    CollabToolsOut,
    PlanChangeProposalCreate,
    PlanChangeProposalDecide,
    PlanChangeProposalOut,
    ProposalStatus,
    TeamProgressOut,
)
from app.services.collab_service import (
    build_authorized_collab_tools,
    build_team_progress,
    create_proposal_idempotent,
    decide_proposal,
    ensure_goal_mutable,
    expire_overdue_proposals,
    get_collab_goal_or_404,
    get_or_create_space_chat_room,
)
from app.services.event_service import publish_event, resolve_related_recipients
from app.services.permission_service import AuthPrincipal

from app.api.routes.collab_route_helpers import (
    _audit,
    _auth,
    _collab_route_fn,
)

router = APIRouter(tags=['Collab Tasks'])
logger = logging.getLogger(__name__)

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
    goal = await _collab_route_fn('get_collab_goal_or_404', get_collab_goal_or_404)(
        db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, goal_id=body.goal_id
    )
    await ensure_goal_mutable(goal)
    proposal, created = await _collab_route_fn('create_proposal_idempotent', create_proposal_idempotent)(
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
    proposal = await _collab_route_fn('decide_proposal', decide_proposal)(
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

