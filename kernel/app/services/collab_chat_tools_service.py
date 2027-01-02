"""Collab space light-chat helpers, authorized tool catalog, and team progress aggregation."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import AssetNode
from app.models.collab import (
    CollabGoal,
    CollabTask,
    CollabTaskEdge,
    PlanChangeProposal,
    SpaceChatMessage,
    SpaceChatRoom,
    TASK_STATUSES,
    utcnow,
)
from app.models.drawer import Drawer
from app.models.org import User
from app.models.wiki_and_ai import AgentDelegationGrant
from app.schemas.collab import (
    CollabToolItemOut,
    CollabToolsOut,
    TeamProgressMemberOut,
    TeamProgressOut,
    TeamProgressTaskOut,
)
from app.services.event_service import (
    resolve_related_recipients,
)
from app.services.permission_service import (
    AuthPrincipal,
    resolve_asset_access,
)

from app.services.collab_auth_service import (
    AuthorizedCollabContext,
    _default_tenant_text_provider,
    _parse_optional_datetime,
    _parse_optional_uuid,
    ensure_utc,
    get_skill_name_map,
    get_task_assignee_map,
)

async def get_or_create_space_chat_room(db: AsyncSession, *, drawer: Drawer) -> SpaceChatRoom:
    if drawer.drawer_type == 'personal':
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail='个人私有空间禁止创建轻群聊房间'
        )
    if drawer.drawer_type != 'collab':
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail='仅 collab 协作空间支持轻群聊房间'
        )
    room = await db.scalar(
        select(SpaceChatRoom).where(
            SpaceChatRoom.tenant_id == drawer.tenant_id, SpaceChatRoom.drawer_id == drawer.id
        )
    )
    if room is not None:
        return room
    room = SpaceChatRoom(tenant_id=drawer.tenant_id, drawer_id=drawer.id)
    try:
        async with db.begin_nested():
            db.add(room)
            await db.flush()
    except IntegrityError:
        room = await db.scalar(
            select(SpaceChatRoom).where(
                SpaceChatRoom.tenant_id == drawer.tenant_id, SpaceChatRoom.drawer_id == drawer.id
            )
        )
        if room is None:
            raise
    return room


async def list_space_chat_messages(
    db: AsyncSession, *, room: SpaceChatRoom, cursor: str | None = None, limit: int = 50
) -> tuple[list[SpaceChatMessage], str | None, bool]:
    stmt = select(SpaceChatMessage).where(
        SpaceChatMessage.tenant_id == room.tenant_id,
        SpaceChatMessage.room_id == room.id,
        SpaceChatMessage.drawer_id == room.drawer_id,
    )
    if cursor:
        cursor_str = cursor.strip()
        try:
            cursor_uuid: uuid.UUID | None = uuid.UUID(cursor_str)
        except ValueError:
            cursor_uuid = None
        if cursor_uuid is not None:
            anchor = await db.scalar(
                select(SpaceChatMessage).where(
                    SpaceChatMessage.tenant_id == room.tenant_id,
                    SpaceChatMessage.room_id == room.id,
                    SpaceChatMessage.id == cursor_uuid,
                )
            )
            if anchor is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST, detail='无效的消息分页 cursor'
                )
            stmt = stmt.where(
                or_(
                    SpaceChatMessage.created_at < anchor.created_at,
                    and_(
                        SpaceChatMessage.created_at == anchor.created_at,
                        SpaceChatMessage.id < anchor.id,
                    ),
                )
            )
        else:
            stmt = stmt.where(
                SpaceChatMessage.created_at < _parse_optional_datetime(cursor_str, 'cursor')
            )
    rows = (
        (
            await db.execute(
                stmt.order_by(SpaceChatMessage.created_at.desc(), SpaceChatMessage.id.desc()).limit(
                    limit + 1
                )
            )
        )
        .scalars()
        .all()
    )
    has_more, page = len(rows) > limit, list(rows[:limit])
    next_cursor = str(page[-1].id) if has_more and page else None
    page.reverse()
    return page, next_cursor, has_more


async def validate_space_chat_payload(
    db: AsyncSession,
    *,
    drawer: Drawer,
    principal: AuthPrincipal,
    room: SpaceChatRoom,
    reply_to_message_id: uuid.UUID | None,
    payload_json: dict[str, Any],
) -> dict[str, Any]:
    if reply_to_message_id is not None:
        if (
            await db.scalar(
                select(SpaceChatMessage.id).where(
                    SpaceChatMessage.tenant_id == drawer.tenant_id,
                    SpaceChatMessage.room_id == room.id,
                    SpaceChatMessage.drawer_id == drawer.id,
                    SpaceChatMessage.id == reply_to_message_id,
                )
            )
            is None
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail='引用的原消息不在当前协作空间轻群聊中',
            )
    cleaned = dict(payload_json or {})
    for asset_key in ('asset_id', 'report_asset_id'):
        if cleaned.get(asset_key) is not None:
            asset_id = _parse_optional_uuid(cleaned[asset_key], asset_key)
            asset = await db.scalar(
                select(AssetNode).where(
                    AssetNode.tenant_id == drawer.tenant_id,
                    AssetNode.drawer_id == drawer.id,
                    AssetNode.id == asset_id,
                    AssetNode.is_deleted.is_(False),
                )
            )
            if asset is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f'引用文件 {asset_key} 不在当前协作空间中',
                )
            if not (await resolve_asset_access(db, principal.user, drawer, asset)).allows(
                'view_meta'
            ):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权引用该文件')
            cleaned[asset_key] = str(asset.id)
    if cleaned.get('proposal_id') is not None:
        prop_id = _parse_optional_uuid(cleaned['proposal_id'], 'proposal_id')
        if (
            await db.scalar(
                select(PlanChangeProposal.id).where(
                    PlanChangeProposal.tenant_id == drawer.tenant_id,
                    PlanChangeProposal.drawer_id == drawer.id,
                    PlanChangeProposal.id == prop_id,
                )
            )
            is None
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail='引用的计划提案不在当前协作空间中'
            )
        cleaned['proposal_id'] = str(prop_id)
    if cleaned.get('run_id') is not None:
        cleaned['run_id'] = str(cleaned['run_id'])[:128]
    return cleaned


async def build_authorized_collab_tools(
    db: AsyncSession,
    *,
    ctx: AuthorizedCollabContext,
    principal: AuthPrincipal,
) -> CollabToolsOut:
    """List collab tools cropped by live drawer capabilities, delegation scopes and privacy mode."""
    drawer = ctx.drawer
    caps = set(ctx.access.capabilities)
    can_view = 'view_meta' in caps
    can_edit = 'edit_own' in caps
    privacy_mode = str(drawer.ai_privacy_mode or 'cloud_allowed')
    provider = await _default_tenant_text_provider(db, principal.tenant_id)
    is_local_private = bool(provider is not None and provider.is_local_private)
    ai_read_allowed = (
        privacy_mode != 'disabled' and (privacy_mode != 'local_only' or is_local_private)
    )
    delegation_scopes: set[str] | None = None
    if principal.agent_token is not None:
        scope_rows = (
            (
                await db.execute(
                    select(AgentDelegationGrant.scope_key).where(
                        AgentDelegationGrant.tenant_id == principal.tenant_id,
                        AgentDelegationGrant.agent_token_id == principal.agent_token.id,
                        AgentDelegationGrant.is_enabled.is_(True),
                        AgentDelegationGrant.revoked_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        delegation_scopes = {str(s) for s in scope_rows}

    def _scope_ok(scope: str) -> bool:
        return delegation_scopes is None or scope in delegation_scopes

    def _item(
        name: str, label: str, risk: str, allowed: bool, reason: str = ''
    ) -> CollabToolItemOut:
        return CollabToolItemOut(
            name=name, label=label, risk=risk, allowed=allowed, reason=reason  # type: ignore[arg-type]
        )

    candidates = [
        _item(
            'collab.goal.graph.read',
            '读取目标与任务图',
            'read',
            can_view and _scope_ok('collab:read'),
            '' if (can_view and _scope_ok('collab:read')) else '缺少查看或读取委托权限',
        ),
        _item(
            'collab.members.read',
            '读取空间成员名单',
            'read',
            can_view and _scope_ok('collab:read'),
            '' if (can_view and _scope_ok('collab:read')) else '缺少查看或读取委托权限',
        ),
        _item(
            'collab.search',
            '权限内资料检索',
            'read',
            can_view and ai_read_allowed and _scope_ok('collab:read'),
            ''
            if ai_read_allowed
            else (
                '当前空间禁止 AI 读取'
                if privacy_mode == 'disabled'
                else '当前空间仅允许本地私有模型读取'
            ),
        ),
        _item(
            'collab.progress_report',
            '生成只读进度汇报',
            'read',
            can_view and ai_read_allowed and _scope_ok('collab:read'),
            '' if ai_read_allowed else '受空间隐私模式限制',
        ),
        _item(
            'collab.proposal.create',
            '起草计划变更提案',
            'write',
            can_edit and ai_read_allowed and _scope_ok('collab:propose'),
            '' if (can_edit and ai_read_allowed) else '需要编辑权限且允许 AI 读取',
        ),
        _item(
            'collab.report.upload',
            '回存 HTML 协作报告',
            'write',
            can_edit and _scope_ok('collab:write'),
            '' if can_edit else '当前账号仅有只读权限',
        ),
        _item(
            'collab.action_gate.chat_broadcast',
            '群内公告推送（需人工确认）',
            'high_risk',
            can_edit and _scope_ok('collab:write'),
            '执行前必须经过人工确认闸门' if can_edit else '当前账号仅有只读权限',
        ),
        _item(
            'collab.action_gate.task_notify',
            '批量提醒任务负责人（需人工确认）',
            'high_risk',
            can_edit and _scope_ok('collab:write'),
            '执行前必须经过人工确认闸门' if can_edit else '当前账号仅有只读权限',
        ),
    ]
    if ai_read_allowed:
        from app.api.routes.external_mcp import resolve_authorized_external_mcp_tools

        ext_res = await resolve_authorized_external_mcp_tools(
            db, principal=principal, drawer_id=drawer.id
        )
        for ext_tool in ext_res.get('tools') or []:
            candidates.append(
                _item(
                    str(ext_tool.get('qualified_name') or ext_tool.get('name')),
                    f"外部 MCP · {ext_tool.get('server_name')}: {ext_tool.get('name')}",
                    'high_risk',
                    True,
                    '已通过外部 MCP 委托与安全策略校验',
                )
            )
    allowed_count = sum(1 for item in candidates if item.allowed)
    return CollabToolsOut(
        drawer_id=drawer.id,
        privacy_mode=privacy_mode,
        capabilities=sorted(caps),
        tool_count=allowed_count,
        tools=candidates,
    )


async def build_team_progress(
    db: AsyncSession, *, drawer: Drawer, tenant_id: uuid.UUID
) -> TeamProgressOut:
    """Aggregate member task progress inside a single collab drawer (never reads personal drawers)."""
    now = utcnow()
    member_ids = await resolve_related_recipients(db, drawer=drawer, exclude_actor=False)
    users = (
        (
            await db.execute(
                select(User)
                .where(
                    User.tenant_id == tenant_id,
                    User.id.in_(member_ids),
                    User.status == 'active',
                )
                .order_by(User.display_name.asc(), User.username.asc())
            )
        )
        .scalars()
        .all()
        if member_ids
        else []
    )
    goals = (
        (
            await db.execute(
                select(CollabGoal).where(
                    CollabGoal.tenant_id == tenant_id,
                    CollabGoal.drawer_id == drawer.id,
                    CollabGoal.status != 'archived',
                )
            )
        )
        .scalars()
        .all()
    )
    goal_titles = {g.id: g.title for g in goals}
    goal_ids = list(goal_titles.keys())
    tasks = (
        (
            await db.execute(
                select(CollabTask)
                .where(
                    CollabTask.tenant_id == tenant_id,
                    CollabTask.drawer_id == drawer.id,
                    CollabTask.goal_id.in_(goal_ids),
                )
                .order_by(CollabTask.kanban_order.asc(), CollabTask.created_at.asc())
            )
        )
        .scalars()
        .all()
        if goal_ids
        else []
    )
    edges = (
        (
            await db.execute(
                select(CollabTaskEdge).where(
                    CollabTaskEdge.tenant_id == tenant_id,
                    CollabTaskEdge.drawer_id == drawer.id,
                    CollabTaskEdge.goal_id.in_(goal_ids),
                )
            )
        )
        .scalars()
        .all()
        if goal_ids
        else []
    )
    assignee_map = await get_task_assignee_map(
        db, tenant_id=tenant_id, task_ids=[t.id for t in tasks]
    )
    skill_map = await get_skill_name_map(
        db,
        tenant_id=tenant_id,
        skill_ids=[getattr(t, 'skill_package_id', None) for t in tasks],
    )
    task_by_id = {t.id: t for t in tasks}
    blockers_by_task: dict[uuid.UUID, list[str]] = {}
    for edge in edges:
        src = task_by_id.get(edge.from_task_id)
        if src is not None and src.status != 'done':
            blockers_by_task.setdefault(edge.to_task_id, []).append(src.title)

    def _to_out(task: CollabTask) -> TeamProgressTaskOut:
        due = ensure_utc(task.due_at) if task.due_at is not None else None
        overdue = bool(due is not None and due < now and task.status != 'done')
        return TeamProgressTaskOut(
            id=task.id,
            goal_id=task.goal_id,
            goal_title=goal_titles.get(task.goal_id, ''),
            step_code=task.step_code,
            title=task.title,
            status=task.status,  # type: ignore[arg-type]
            priority=task.priority,  # type: ignore[arg-type]
            due_at=task.due_at,
            overdue=overdue,
            skill_package_id=getattr(task, 'skill_package_id', None),
            skill_name=skill_map.get(getattr(task, 'skill_package_id', None))
            if getattr(task, 'skill_package_id', None)
            else None,
            executor_kind=getattr(task, 'executor_kind', 'human') or 'human',  # type: ignore[arg-type]
            output_format=getattr(task, 'output_format', 'html') or 'html',  # type: ignore[arg-type]
            execution_run_id=getattr(task, 'execution_run_id', None),
            deliverable_asset_id=getattr(task, 'deliverable_asset_id', None),
            progress_note=getattr(task, 'progress_note', '') or '',
            blocked_by_titles=blockers_by_task.get(task.id, [])[:5],
        )

    tasks_by_user: dict[uuid.UUID, list[TeamProgressTaskOut]] = {u.id: [] for u in users}
    unassigned_tasks: list[TeamProgressTaskOut] = []
    done_tasks = 0
    for task in tasks:
        if task.status == 'done':
            done_tasks += 1
        dto = _to_out(task)
        assigned_ids = assignee_map.get(task.id) or (
            [task.assignee_user_id] if task.assignee_user_id is not None else []
        )
        matched = [uid for uid in assigned_ids if uid in tasks_by_user]
        if not matched:
            unassigned_tasks.append(dto)
        else:
            for uid in dict.fromkeys(matched):
                tasks_by_user[uid].append(dto)

    members_out: list[TeamProgressMemberOut] = []
    for user in users:
        member_tasks = tasks_by_user.get(user.id, [])
        counts = {st: 0 for st in TASK_STATUSES}
        overdue_count = 0
        for item in member_tasks:
            counts[item.status] = counts.get(item.status, 0) + 1
            if item.overdue:
                overdue_count += 1
        members_out.append(
            TeamProgressMemberOut(
                user_id=user.id,
                username=user.username,
                display_name=user.display_name,
                department_id=user.department_id,
                counts=counts,
                overdue_count=overdue_count,
                tasks=member_tasks,
            )
        )
    return TeamProgressOut(
        drawer_id=drawer.id,
        drawer_name=drawer.name,
        members=members_out,
        unassigned_tasks=unassigned_tasks,
        total_tasks=len(tasks),
        done_tasks=done_tasks,
    )
