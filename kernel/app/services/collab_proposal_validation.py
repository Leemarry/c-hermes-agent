"""Collab plan-change proposal validation, card payloads, expiry, and idempotent creation."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.collab import (
    CollabGoal,
    PlanChangeProposal,
    SpaceChatMessage,
    TASK_EXECUTOR_KINDS,
    TASK_OUTPUT_FORMATS,
    TASK_PRIORITIES,
    TASK_SOURCE_KINDS,
    TASK_STATUSES,
    utcnow,
)
from app.services.audit_service import record_audit
from app.services.permission_service import (
    AuthPrincipal,
)

from app.services.collab_auth_service import (
    AuthorizedCollabContext,
    DEFAULT_PROPOSAL_TTL,
    _parse_kanban_order,
    _parse_optional_datetime,
    _parse_optional_uuid,
    ensure_utc,
    parse_user_id_list,
)
from app.services.collab_chat_tools_service import get_or_create_space_chat_room

def _require_str_field(
    raw: Any, *, field_name: str, max_length: int, allow_empty: bool = False
) -> str:
    if not isinstance(raw, str):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f'{field_name} 必须为字符串'
        )
    value = raw if allow_empty else raw.strip()
    if not allow_empty and not value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f'{field_name} 不能为空'
        )
    if len(value) > max_length:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f'{field_name} 长度不能超过 {max_length}',
        )
    return value


def _validate_task_fields(op: str, after: dict[str, Any], *, require_title: bool) -> None:
    if require_title or ('title' in after and after['title'] is not None):
        _require_str_field(after.get('title'), field_name=f'{op}.after.title', max_length=240)
    if after.get('description') is not None:
        _require_str_field(
            after['description'],
            field_name=f'{op}.after.description',
            max_length=10000,
            allow_empty=True,
        )
    for field, allowed, label in (
        ('status', TASK_STATUSES, '任务状态'),
        ('priority', TASK_PRIORITIES, '任务优先级'),
        ('source_kind', TASK_SOURCE_KINDS, '任务来源'),
        ('executor_kind', TASK_EXECUTOR_KINDS, '执行方式'),
        ('output_format', TASK_OUTPUT_FORMATS, '产物格式'),
    ):
        if (
            after.get(field) is not None
            and (require_title or field != 'source_kind')
            and after[field] not in allowed
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=f'非法{label}: {after[field]}'
            )
    if 'kanban_order' in after and (require_title or after['kanban_order'] is not None):
        _parse_kanban_order(after['kanban_order'])
    if after.get('step_code') is not None:
        _require_str_field(
            after['step_code'], field_name=f'{op}.after.step_code', max_length=24, allow_empty=True
        )
    if after.get('skill_package_id') is not None:
        _parse_optional_uuid(after['skill_package_id'], 'skill_package_id')
    if 'due_at' in after:
        _parse_optional_datetime(after['due_at'], 'due_at')
    if after.get('assignee_user_ids') is not None:
        parse_user_id_list(after['assignee_user_ids'], field_name=f'{op}.after.assignee_user_ids')


def validate_proposal_changes(changes_json: list[dict[str, Any]]) -> None:
    if not changes_json:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='提案变更列表不能为空')
    for idx, item in enumerate(changes_json):
        if not isinstance(item, dict):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=f'提案第 {idx + 1} 项格式无效'
            )
        op = item.get('op')
        before = item.get('before') if isinstance(item.get('before'), dict) else {}
        after = item.get('after') if isinstance(item.get('after'), dict) else {}
        if op == 'create_task':
            _validate_task_fields(op, after, require_title=True)
        elif op == 'update_task':
            if not (item.get('task_id') or after.get('id')):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST, detail='update_task 缺少 task_id'
                )
            _validate_task_fields(op, after, require_title=False)
        elif op == 'delete_task':
            if not (item.get('task_id') or before.get('id')):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST, detail='delete_task 缺少 task_id'
                )
        elif op == 'add_edge':
            if not after.get('from_task_id') or not after.get('to_task_id'):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail='add_edge 缺少 from_task_id 或 to_task_id',
                )
        elif op == 'remove_edge':
            has_id = bool(after.get('edge_id') or before.get('edge_id') or item.get('edge_id'))
            has_pair = bool(
                (before.get('from_task_id') or after.get('from_task_id'))
                and (before.get('to_task_id') or after.get('to_task_id'))
            )
            if not has_id and not has_pair:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail='remove_edge 需指定 edge_id 或起止任务 ID',
                )
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=f'不支持的提案操作: {op}'
            )


def _iso_utc_z(dt: datetime) -> str:
    return ensure_utc(dt).strftime('%Y-%m-%dT%H:%M:%SZ')


def build_proposal_card_payload(
    *, proposal: PlanChangeProposal, change_count: int
) -> dict[str, Any]:
    return {
        'proposal_id': str(proposal.id),
        'proposal_summary': proposal.summary,
        'proposal_status': proposal.status,
        'goal_id': str(proposal.goal_id),
        'run_id': proposal.run_id,
        'expires_at': _iso_utc_z(proposal.expires_at),
        'changes_count': change_count,
    }


async def sync_proposal_card_status(db: AsyncSession, *, proposal: PlanChangeProposal) -> None:
    card = await db.scalar(
        select(SpaceChatMessage)
        .where(
            SpaceChatMessage.tenant_id == proposal.tenant_id,
            SpaceChatMessage.drawer_id == proposal.drawer_id,
            SpaceChatMessage.msg_type == 'proposal_card',
            SpaceChatMessage.payload_json['proposal_id'].astext == str(proposal.id),
        )
        .limit(1)
    )
    if card is None:
        return
    payload = {
        **dict(card.payload_json or {}),
        'proposal_status': proposal.status,
        'counter_note': proposal.counter_note or '',
    }
    if proposal.decided_at is not None:
        payload['decided_at'] = _iso_utc_z(proposal.decided_at)
    card.payload_json = payload
    await db.flush()


async def expire_overdue_proposals(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    drawer_id: uuid.UUID,
    goal_id: uuid.UUID | None = None,
) -> int:
    stmt = select(PlanChangeProposal).where(
        PlanChangeProposal.tenant_id == tenant_id,
        PlanChangeProposal.drawer_id == drawer_id,
        PlanChangeProposal.status == 'pending',
        PlanChangeProposal.expires_at <= utcnow(),
    )
    if goal_id is not None:
        stmt = stmt.where(PlanChangeProposal.goal_id == goal_id)
    expired = 0
    for proposal in (await db.execute(stmt.with_for_update())).scalars().all():
        if proposal.status == 'pending':
            proposal.status = 'expired'
            await sync_proposal_card_status(db, proposal=proposal)
            expired += 1
    if expired:
        await db.flush()
    return expired


async def create_proposal_idempotent(
    db: AsyncSession,
    *,
    ctx: AuthorizedCollabContext,
    principal: AuthPrincipal,
    goal: CollabGoal,
    run_id: str | None,
    idempotency_key: str,
    summary: str,
    changes_json: list[dict[str, Any]],
    expires_at: datetime | None,
) -> tuple[PlanChangeProposal, bool]:
    key = idempotency_key.strip()
    if not key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail='idempotency_key 不能为空'
        )
    validate_proposal_changes(changes_json)
    existing = (
        await db.execute(
            select(PlanChangeProposal).where(
                PlanChangeProposal.tenant_id == principal.tenant_id,
                PlanChangeProposal.idempotency_key == key,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        if existing.drawer_id != ctx.drawer.id or existing.goal_id != goal.id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail='idempotency_key 已被其他空间或目标占用',
            )
        return existing, False
    effective_expires_at = (
        ensure_utc(expires_at) if expires_at is not None else (utcnow() + DEFAULT_PROPOSAL_TTL)
    )
    proposal = PlanChangeProposal(
        tenant_id=principal.tenant_id,
        drawer_id=ctx.drawer.id,
        goal_id=goal.id,
        run_id=run_id.strip() if isinstance(run_id, str) and run_id.strip() else None,
        idempotency_key=key,
        summary=summary.strip(),
        changes_json=changes_json,
        status='pending',
        expires_at=effective_expires_at,
        counter_note='',
        created_by_user_id=principal.user.id,
        created_by_agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=ctx.delegation_grant.id if ctx.delegation_grant else None,
    )
    try:
        async with db.begin_nested():
            db.add(proposal)
            await db.flush()
    except IntegrityError as exc:
        existing = (
            await db.execute(
                select(PlanChangeProposal).where(
                    PlanChangeProposal.tenant_id == principal.tenant_id,
                    PlanChangeProposal.idempotency_key == key,
                )
            )
        ).scalar_one_or_none()
        if (
            existing is not None
            and existing.drawer_id == ctx.drawer.id
            and existing.goal_id == goal.id
        ):
            return existing, False
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='提案幂等键冲突') from exc
    # Atomic card in same transaction as proposal creation.
    room = await get_or_create_space_chat_room(db, drawer=ctx.drawer)
    card_message = SpaceChatMessage(
        tenant_id=principal.tenant_id,
        room_id=room.id,
        drawer_id=ctx.drawer.id,
        sender_type='agent',
        sender_user_id=principal.user.id,
        sender_agent_token_id=principal.agent_token.id if principal.agent_token else None,
        msg_type='proposal_card',
        content_text=proposal.summary[:2000],
        payload_json=build_proposal_card_payload(proposal=proposal, change_count=len(changes_json)),
    )
    db.add(card_message)
    await db.flush()
    await record_audit(
        db,
        action='collab.proposal.create',
        target_type='plan_change_proposal',
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=ctx.delegation_grant.id if ctx.delegation_grant else None,
        target_id=proposal.id,
        drawer_id=ctx.drawer.id,
        ip_address=principal.ip_address,
        detail_json={
            'goal_id': str(goal.id),
            'idempotency_key': key,
            'change_count': len(changes_json),
            'expires_at': effective_expires_at.isoformat(),
            'chat_message_id': str(card_message.id),
        },
    )
    return proposal, True


