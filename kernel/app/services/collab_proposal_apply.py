"""Collab plan-change proposal execution and approval decision application."""

from __future__ import annotations

import sys
import uuid
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import and_, delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth_modes import AuthMode
from app.models.collab import (
    CollabTask,
    CollabTaskEdge,
    PlanChangeProposal,
    TASK_EXECUTOR_KINDS,
    TASK_OUTPUT_FORMATS,
    TASK_PRIORITIES,
    TASK_SOURCE_KINDS,
    TASK_STATUSES,
    utcnow,
)
from app.models.drawer import Drawer
from app.services.audit_service import record_audit
from app.services.event_service import (
    publish_event,
    resolve_related_recipients,
)
from app.services.permission_service import (
    AuthPrincipal,
)

from app.services.collab_auth_service import (
    AuthorizedCollabContext,
    ensure_active_tenant_user,
    ensure_goal_mutable,
    ensure_utc,
    get_collab_goal_or_404,
    parse_user_id_list,
    resolve_parent_asset_origin,
    sync_task_assignees,
    validate_assignee_ids,
    validate_published_skill_id,
)
from app.services.collab_graph_service import (
    create_edge_validated,
    release_unblocked_tasks,
    unlock_downstream_tasks,
)
from app.services.collab_proposal_validation import (
    _parse_kanban_order,
    _parse_optional_datetime,
    _parse_optional_uuid,
    _require_str_field,
    sync_proposal_card_status,
    validate_proposal_changes,
)

def _facade(name: str, fallback: Any) -> Any:
    mod = sys.modules.get('app.services.collab_service')
    return getattr(mod, name, fallback) if mod is not None else fallback


async def _apply_proposal_changes(
    db: AsyncSession, *, drawer: Drawer, proposal: PlanChangeProposal, decider: AuthPrincipal
) -> list[uuid.UUID]:
    temp_id_map: dict[str, uuid.UUID] = {}
    completed_tasks: list[CollabTask] = []
    deleted_task_ids: set[uuid.UUID] = set()
    release_candidates: list[tuple[uuid.UUID, uuid.UUID, str]] = []
    now = utcnow()
    validate_proposal_changes(proposal.changes_json or [])

    def _ref(raw_ref: Any, field_name: str) -> uuid.UUID:
        if raw_ref is None or str(raw_ref).strip() == '':
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=f'提案变更缺少 {field_name}'
            )
        key = str(raw_ref).strip()
        if key in temp_id_map:
            return temp_id_map[key]
        parsed = _parse_optional_uuid(key, field_name)
        assert parsed is not None
        return parsed

    def _enum(raw: Any, allowed: tuple[str, ...] | set[str], label: str) -> str:
        val = str(raw)
        if val not in allowed:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=f'非法{label}: {val}'
            )
        return val

    async def _lock(target_id: uuid.UUID, verb: str) -> CollabTask:
        found = await db.scalar(
            select(CollabTask)
            .where(
                CollabTask.tenant_id == drawer.tenant_id,
                CollabTask.drawer_id == drawer.id,
                CollabTask.goal_id == proposal.goal_id,
                CollabTask.id == target_id,
            )
            .with_for_update()
        )
        if found is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=f'待{verb}任务不存在: {target_id}'
            )
        return found

    async def _assignees(after: dict[str, Any]) -> list[uuid.UUID]:
        if after.get('assignee_user_ids') is not None:
            return await validate_assignee_ids(
                db, drawer.tenant_id, parse_user_id_list(after['assignee_user_ids'])
            )
        single = _parse_optional_uuid(after.get('assignee_user_id'), 'assignee_user_id')
        if single is None:
            return []
        await ensure_active_tenant_user(db, drawer.tenant_id, single, label='负责人')
        return [single]

    for idx, item in enumerate(proposal.changes_json or []):
        if not isinstance(item, dict):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=f'提案第 {idx + 1} 项格式无效'
            )
        op, before = (
            item.get('op'),
            (item.get('before') if isinstance(item.get('before'), dict) else {}),
        )
        after = item.get('after') if isinstance(item.get('after'), dict) else {}
        if op == 'create_task':
            title = _require_str_field(
                after.get('title'), field_name='create_task.after.title', max_length=240
            )
            description = (
                _require_str_field(
                    after['description'],
                    field_name='create_task.after.description',
                    max_length=10000,
                    allow_empty=True,
                )
                if after.get('description') is not None
                else ''
            )
            assignee_ids = await _assignees(after)
            skill_package_id = _parse_optional_uuid(after.get('skill_package_id'), 'skill_package_id')
            if skill_package_id is not None:
                await validate_published_skill_id(db, drawer.tenant_id, skill_package_id)
            raw_step_code = (
                str(after['step_code']).strip()[:24] or None
                if after.get('step_code') is not None
                else None
            )
            origin_id = _parse_optional_uuid(after.get('origin_id'), 'origin_id')
            parent_asset_id = _parse_optional_uuid(after.get('parent_asset_id'), 'parent_asset_id')
            if parent_asset_id is not None:
                origin_id = await resolve_parent_asset_origin(
                    db,
                    drawer=drawer,
                    principal=decider,
                    parent_asset_id=parent_asset_id,
                    explicit_origin_id=origin_id,
                )
            raw_alias = item.get('task_id') or after.get('temp_id') or after.get('id')
            new_task = CollabTask(
                id=uuid.uuid4(),
                tenant_id=drawer.tenant_id,
                drawer_id=drawer.id,
                goal_id=proposal.goal_id,
                title=title,
                description=description,
                assignee_user_id=assignee_ids[0] if assignee_ids else None,
                status=_enum(after.get('status') or 'todo', TASK_STATUSES, '任务状态'),
                priority=_enum(after.get('priority') or 'medium', TASK_PRIORITIES, '任务优先级'),
                due_at=_parse_optional_datetime(after.get('due_at'), 'due_at'),
                kanban_order=_parse_kanban_order(after.get('kanban_order')),
                step_code=raw_step_code,
                skill_package_id=skill_package_id,
                executor_kind=_enum(
                    after.get('executor_kind') or 'human', TASK_EXECUTOR_KINDS, '执行方式'
                ),
                output_format=_enum(
                    after.get('output_format') or 'html', TASK_OUTPUT_FORMATS, '产物格式'
                ),
                source_kind=_enum(
                    after.get('source_kind')
                    or ('ai_breakdown' if proposal.created_by_agent_token_id else 'manual'),
                    TASK_SOURCE_KINDS,
                    '任务来源',
                ),
                origin_id=origin_id,
                parent_asset_id=parent_asset_id,
                version=1,
                created_by_user_id=proposal.created_by_user_id,
                created_by_agent_token_id=proposal.created_by_agent_token_id,
            )
            db.add(new_task)
            await db.flush()
            if assignee_ids:
                await sync_task_assignees(
                    db, task=new_task, user_ids=assignee_ids, actor_user_id=decider.user.id
                )
            if raw_alias is not None:
                temp_id_map[str(raw_alias).strip()] = new_task.id
            if new_task.status == 'done':
                completed_tasks.append(new_task)
        elif op == 'update_task':
            task = await _lock(_ref(item.get('task_id') or after.get('id'), 'task_id'), '更新')
            prev_status = task.status
            if after.get('title') is not None:
                task.title = _require_str_field(
                    after['title'], field_name='update_task.after.title', max_length=240
                )
            if after.get('description') is not None:
                task.description = _require_str_field(
                    after['description'],
                    field_name='update_task.after.description',
                    max_length=10000,
                    allow_empty=True,
                )
            if (
                'assignee_user_ids' in after and after['assignee_user_ids'] is not None
            ) or 'assignee_user_id' in after:
                await sync_task_assignees(
                    db, task=task, user_ids=await _assignees(after), actor_user_id=decider.user.id
                )
            if after.get('status') is not None:
                task.status = _enum(after['status'], TASK_STATUSES, '任务状态')
            if after.get('priority') is not None:
                task.priority = _enum(after['priority'], TASK_PRIORITIES, '任务优先级')
            if 'due_at' in after:
                task.due_at = _parse_optional_datetime(after['due_at'], 'due_at')
            if after.get('kanban_order') is not None:
                task.kanban_order = _parse_kanban_order(after['kanban_order'])
            if 'step_code' in after:
                task.step_code = (
                    str(after['step_code']).strip()[:24] or None
                    if after.get('step_code') is not None
                    else None
                )
            if 'skill_package_id' in after:
                next_skill_id = _parse_optional_uuid(
                    after.get('skill_package_id'), 'skill_package_id'
                )
                if next_skill_id is not None:
                    await validate_published_skill_id(db, drawer.tenant_id, next_skill_id)
                task.skill_package_id = next_skill_id
            if after.get('executor_kind') is not None:
                task.executor_kind = _enum(
                    after['executor_kind'], TASK_EXECUTOR_KINDS, '执行方式'
                )
            if after.get('output_format') is not None:
                task.output_format = _enum(
                    after['output_format'], TASK_OUTPUT_FORMATS, '产物格式'
                )
            task.version += 1
            task.updated_at = now
            await db.flush()
            if task.status == 'done' and prev_status != 'done':
                completed_tasks.append(task)
        elif op == 'delete_task':
            task = await _lock(_ref(item.get('task_id') or before.get('id'), 'task_id'), '删除')
            out_rows = await db.execute(
                select(CollabTaskEdge.to_task_id).where(
                    CollabTaskEdge.tenant_id == drawer.tenant_id,
                    CollabTaskEdge.drawer_id == drawer.id,
                    CollabTaskEdge.goal_id == proposal.goal_id,
                    CollabTaskEdge.from_task_id == task.id,
                )
            )
            if out_rows is not None:
                release_candidates.extend(
                    (d, task.id, f'前置任务「{task.title}」已移除')
                    for d in out_rows.scalars().all()
                )
            await db.execute(
                delete(CollabTaskEdge).where(
                    CollabTaskEdge.tenant_id == drawer.tenant_id,
                    or_(
                        CollabTaskEdge.from_task_id == task.id, CollabTaskEdge.to_task_id == task.id
                    ),
                )
            )
            deleted_task_ids.add(task.id)
            await db.delete(task)
            await db.flush()
        elif op == 'add_edge':
            await _facade('create_edge_validated', create_edge_validated)(
                db,
                tenant_id=drawer.tenant_id,
                drawer_id=drawer.id,
                goal_id=proposal.goal_id,
                from_task_id=_ref(after.get('from_task_id'), 'from_task_id'),
                to_task_id=_ref(after.get('to_task_id'), 'to_task_id'),
            )
        elif op == 'remove_edge':
            raw_edge_id = after.get('edge_id') or before.get('edge_id') or item.get('edge_id')
            filters = [
                CollabTaskEdge.tenant_id == drawer.tenant_id,
                CollabTaskEdge.drawer_id == drawer.id,
                CollabTaskEdge.goal_id == proposal.goal_id,
            ]
            filters.append(
                CollabTaskEdge.id == _parse_optional_uuid(raw_edge_id, 'edge_id')
                if raw_edge_id is not None
                else and_(
                    CollabTaskEdge.from_task_id
                    == _ref(
                        before.get('from_task_id') or after.get('from_task_id'), 'from_task_id'
                    ),
                    CollabTaskEdge.to_task_id
                    == _ref(before.get('to_task_id') or after.get('to_task_id'), 'to_task_id'),
                )
            )
            edge = await db.scalar(select(CollabTaskEdge).where(*filters))
            if edge is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT, detail='待移除的任务依赖边不存在'
                )
            release_candidates.append((edge.to_task_id, edge.id, '前置依赖已移除'))
            await db.delete(edge)
            await db.flush()
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=f'不支持的提案操作: {op}'
            )

    unblocked_ids: list[uuid.UUID] = []
    for completed in completed_tasks:
        if completed.id not in deleted_task_ids:
            unblocked_ids.extend(
                await _facade('unlock_downstream_tasks', unlock_downstream_tasks)(
                    db, drawer=drawer, completed_task=completed, actor_user_id=decider.user.id
                )
            )
    seen = set(unblocked_ids)
    for down_id, trigger_id, trigger_label in release_candidates:
        if down_id in deleted_task_ids or down_id in seen:
            continue
        for rid in await release_unblocked_tasks(
            db,
            drawer=drawer,
            goal_id=proposal.goal_id,
            candidate_task_ids=[down_id],
            trigger_id=trigger_id,
            trigger_label=trigger_label,
            actor_user_id=decider.user.id,
        ):
            if rid not in seen:
                seen.add(rid)
                unblocked_ids.append(rid)
    return unblocked_ids


async def decide_proposal(
    db: AsyncSession,
    *,
    ctx: AuthorizedCollabContext,
    principal: AuthPrincipal,
    proposal_id: uuid.UUID,
    action: str,
    counter_note: str = '',
) -> PlanChangeProposal:
    if principal.auth_mode != AuthMode.WEB_SESSION.value or principal.agent_token is not None:
        await _facade('record_audit', record_audit)(
            db,
            action=f'collab.proposal.{action}',
            target_type='plan_change_proposal',
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user.id,
            auth_mode=principal.auth_mode,
            agent_token_id=principal.agent_token.id if principal.agent_token else None,
            delegation_grant_id=ctx.delegation_grant.id if ctx.delegation_grant else None,
            target_id=proposal_id,
            drawer_id=ctx.drawer.id,
            result='denied_delegation',
            detail_json={'reason': 'human_web_confirmation_required'},
            ip_address=principal.ip_address,
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='计划变更提案必须由空间成员本人在工作台手动确认，禁止 Agent 代签。',
        )
    proposal = await db.scalar(
        select(PlanChangeProposal)
        .where(
            PlanChangeProposal.tenant_id == principal.tenant_id,
            PlanChangeProposal.drawer_id == ctx.drawer.id,
            PlanChangeProposal.id == proposal_id,
        )
        .with_for_update()
    )
    if proposal is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='计划变更提案不存在')
    await ensure_goal_mutable(
        await get_collab_goal_or_404(
            db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, goal_id=proposal.goal_id
        )
    )
    now = utcnow()
    if proposal.status != 'pending':
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f'该提案当前状态为 {proposal.status}，无法重复决策。',
        )
    if now > ensure_utc(proposal.expires_at):
        proposal.status = 'expired'
        await sync_proposal_card_status(db, proposal=proposal)
        await _facade('record_audit', record_audit)(
            db,
            action='collab.proposal.expired',
            target_type='plan_change_proposal',
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user.id,
            auth_mode=principal.auth_mode,
            agent_token_id=proposal.created_by_agent_token_id,
            delegation_grant_id=proposal.delegation_grant_id,
            target_id=proposal.id,
            drawer_id=ctx.drawer.id,
            result='denied_expired',
            ip_address=principal.ip_address,
            detail_json={
                'goal_id': str(proposal.goal_id),
                'attempted_action': action,
                'expires_at': ensure_utc(proposal.expires_at).isoformat(),
            },
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail='该计划变更提案已过期并自动作废，原任务计划未作任何改动。',
        )
    unblocked_ids: list[uuid.UUID] = []
    if action == 'approve':
        async with db.begin_nested():
            unblocked_ids = await _facade('_apply_proposal_changes', _apply_proposal_changes)(
                db, drawer=ctx.drawer, proposal=proposal, decider=principal
            )
        proposal.status = 'approved'
    elif action == 'counter_propose':
        proposal.status = 'counter_proposed'
    elif action == 'reject':
        proposal.status = 'rejected'
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f'不支持的决策动作: {action}'
        )
    proposal.counter_note, proposal.decided_by_user_id, proposal.decided_at = (
        (counter_note or '').strip(),
        principal.user.id,
        now,
    )
    await sync_proposal_card_status(db, proposal=proposal)
    await _facade('record_audit', record_audit)(
        db,
        action=f'collab.proposal.{action}',
        target_type='plan_change_proposal',
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=proposal.created_by_agent_token_id,
        delegation_grant_id=proposal.delegation_grant_id,
        target_id=proposal.id,
        drawer_id=ctx.drawer.id,
        ip_address=principal.ip_address,
        detail_json={
            'goal_id': str(proposal.goal_id),
            'action': action,
            'status': proposal.status,
            'counter_note': proposal.counter_note,
            'created_by_user_id': str(proposal.created_by_user_id),
            'created_by_agent_token_id': str(proposal.created_by_agent_token_id)
            if proposal.created_by_agent_token_id
            else None,
            'delegation_grant_id': str(proposal.delegation_grant_id)
            if proposal.delegation_grant_id
            else None,
            'change_count': len(proposal.changes_json or []),
            'unblocked_task_ids': [str(t) for t in unblocked_ids],
        },
    )
    recipients = await _facade('resolve_related_recipients', resolve_related_recipients)(
        db,
        drawer=ctx.drawer,
        actor_user_id=principal.user.id,
        extra_user_ids=[proposal.created_by_user_id],
        exclude_actor=False,
    )
    if recipients:
        await _facade('publish_event', publish_event)(
            db,
            event_type='collab.proposal.decided',
            summary=f'计划变更提案「{proposal.summary[:80]}」已处理：{proposal.status}',
            recipient_user_ids=recipients,
            drawer_id=ctx.drawer.id,
            urgency='normal',
            notify_mode='members',
            context={
                'proposal_id': str(proposal.id),
                'goal_id': str(proposal.goal_id),
                'run_id': proposal.run_id,
                'action': action,
                'status': proposal.status,
                'counter_note': proposal.counter_note,
                'decided_by_user_id': str(principal.user.id),
            },
        )
    return proposal


