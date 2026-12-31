"""Business logic for collab goals, task DAG, plan change proposals, and space light chat.

Security invariants enforced here:
- Tenant isolation + single collab-drawer scoping (drawer_type == 'personal' and non-collab rejected).
- Real-time ACL via resolve_drawer_access (kick / dept transfer / disabled user immediate 403).
- Authoritative AI privacy exit gate (disabled > local_only > cloud_allowed).
- Web-confirmed AgentDelegationGrant triple check for Agent Tokens.
- Append-only dual-signed audit_logs + transactional idempotent EventDelivery emission.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import and_, delete, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.asset import AssetNode
from app.models.audit import EventDelivery
from app.models.collab import (
    CollabGoal,
    CollabTask,
    CollabTaskEdge,
    PlanChangeProposal,
    SpaceChatMessage,
    SpaceChatRoom,
    TASK_PRIORITIES,
    TASK_SOURCE_KINDS,
    TASK_STATUSES,
    utcnow,
)
from app.models.drawer import Drawer
from app.models.org import User
from app.models.wiki_and_ai import AgentDelegationGrant, AiModelProvider
from app.services.audit_service import record_audit
from app.services.event_service import POST_COMMIT_KEY, _run_event_side_effects, publish_event, resolve_related_recipients
from app.services.permission_service import (
    AuthPrincipal,
    ResolvedCapabilities,
    require_agent_delegation,
    resolve_asset_access,
    resolve_drawer_access,
)

PRIVACY_RANK: dict[str, int] = {
    'cloud_allowed': 0,
    'local_only': 1,
    'disabled': 2,
}
EXTERNAL_AGENT_TYPES = frozenset({'external', 'byo', 'cloud'})
DEFAULT_PROPOSAL_TTL = timedelta(hours=24)


@dataclass
class AuthorizedCollabContext:
    drawer: Drawer
    access: ResolvedCapabilities
    delegation_grant: AgentDelegationGrant | None = None
    is_service_call: bool = False


def ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def strictest_privacy_mode(modes: Iterable[str]) -> str:
    """Return the strictest AI privacy mode across one or more drawers (fail-closed)."""
    strictest = 'cloud_allowed'
    strictest_rank = PRIVACY_RANK[strictest]
    for mode in modes:
        rank = PRIVACY_RANK.get(mode, PRIVACY_RANK['disabled'])
        if rank > strictest_rank:
            strictest_rank = rank
            strictest = mode if mode in PRIVACY_RANK else 'disabled'
    return strictest


def would_create_cycle(
    edges: Iterable[tuple[uuid.UUID, uuid.UUID]],
    from_task_id: uuid.UUID,
    to_task_id: uuid.UUID,
) -> bool:
    """Return True if adding directed edge from_task_id -> to_task_id creates a cycle."""
    if from_task_id == to_task_id:
        return True
    adjacency: dict[uuid.UUID, list[uuid.UUID]] = {}
    for src, dst in edges:
        adjacency.setdefault(src, []).append(dst)
    visited: set[uuid.UUID] = {to_task_id}
    queue: deque[uuid.UUID] = deque([to_task_id])
    while queue:
        current = queue.popleft()
        for nxt in adjacency.get(current, ()):
            if nxt == from_task_id:
                return True
            if nxt not in visited:
                visited.add(nxt)
                queue.append(nxt)
    return False


def unblock_idempotency_key(to_task_id: uuid.UUID, from_task_id: uuid.UUID) -> str:
    """Contract-defined idempotency key for downstream task unblock events."""
    return f'unblock:{to_task_id}:{from_task_id}'


def unblock_event_id(idempotency_key: str) -> str:
    """Deterministic <= 64-char event_id derived from the unblock idempotency key."""
    digest = hashlib.sha256(idempotency_key.encode('utf-8')).hexdigest()[:32]
    return f'unblk_{digest}'


def verify_optional_service_token(x_service_token: str | None) -> bool:
    """Validate optional X-Service-Token; return True if valid, False if absent, raise 401 if invalid."""
    if not x_service_token:
        return False
    expected = get_settings().internal_service_token or ''
    if not expected or not secrets.compare_digest(x_service_token, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='无效的内部服务凭证')
    return True


async def _default_tenant_text_provider(db: AsyncSession, tenant_id: uuid.UUID) -> AiModelProvider | None:
    providers = (await db.execute(
        select(AiModelProvider).where(
            AiModelProvider.tenant_id == tenant_id,
            AiModelProvider.capability_slot == 'text_llm',
        ).order_by(AiModelProvider.is_default.desc(), AiModelProvider.created_at.desc())
    )).scalars().all()
    if not providers:
        return None
    return next((p for p in providers if p.is_default), providers[0])


async def enforce_collab_privacy_gate(
    db: AsyncSession,
    *,
    principal: AuthPrincipal,
    drawer: Drawer,
    action: str,
    target_type: str,
    target_id: uuid.UUID | None = None,
    delegation_grant_id: uuid.UUID | None = None,
    model_source: str | None = None,
    extra_drawer_modes: Iterable[str] = (),
) -> None:
    """Authoritatively enforce Kernel's AI privacy exit gate (disabled > local_only > cloud_allowed)."""
    effective_mode = strictest_privacy_mode((drawer.ai_privacy_mode, *extra_drawer_modes))
    if effective_mode == 'cloud_allowed':
        return
    if effective_mode == 'disabled':
        await record_audit(
            db,
            action=action,
            target_type=target_type,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user.id,
            auth_mode=principal.auth_mode,
            agent_token_id=principal.agent_token.id if principal.agent_token else None,
            delegation_grant_id=delegation_grant_id,
            target_id=target_id,
            drawer_id=drawer.id,
            result='denied_privacy',
            detail_json={'ai_privacy_mode': effective_mode, 'reason': 'privacy_disabled'},
            ip_address=principal.ip_address,
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='当前协作空间已开启「禁止 AI 读取」，禁止向 AI 返回或处理正文。',
        )

    # local_only: Kernel DB provider must authoritatively be is_local_private=True
    # and caller must not use an external/cloud model source or BYO external agent.
    provider = await _default_tenant_text_provider(db, principal.tenant_id)
    is_external_source = (model_source or '').strip().lower() == 'external'
    is_external_agent = bool(
        principal.agent_token is not None
        and (principal.agent_token.agent_type or '').strip().lower() in EXTERNAL_AGENT_TYPES
    )
    allowed_local = (
        not is_external_source
        and not is_external_agent
        and provider is not None
        and bool(provider.is_local_private)
    )
    if not allowed_local:
        await record_audit(
            db,
            action=action,
            target_type=target_type,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user.id,
            auth_mode=principal.auth_mode,
            agent_token_id=principal.agent_token.id if principal.agent_token else None,
            delegation_grant_id=delegation_grant_id,
            target_id=target_id,
            drawer_id=drawer.id,
            result='denied_privacy',
            detail_json={
                'ai_privacy_mode': effective_mode,
                'reason': 'local_only_requires_private_model',
                'model_source': model_source or 'kernel_default',
            },
            ip_address=principal.ip_address,
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='当前协作空间仅允许内网私有模型读取，外部/云端模型访问已拦截。',
        )


async def authorize_collab_drawer(
    db: AsyncSession,
    principal: AuthPrincipal,
    *,
    drawer_id: uuid.UUID,
    required_capability: str,
    agent_scope: str,
    audit_action: str,
    audit_target_type: str,
    target_id: uuid.UUID | None = None,
    x_service_token: str | None = None,
    x_model_source: str | None = None,
    require_ai_privacy_check: bool = False,
) -> AuthorizedCollabContext:
    """Enforce single collab-space boundary, real-time ACL, AI delegation, and privacy exit gate."""
    is_service_call = verify_optional_service_token(x_service_token)

    drawer = await db.scalar(
        select(Drawer).where(
            Drawer.tenant_id == principal.tenant_id,
            Drawer.id == drawer_id,
            Drawer.status == 'active',
        )
    )
    if drawer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='协作空间不存在或已停用')
    if drawer.drawer_type == 'personal':
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='隐私红线：个人私有空间禁止使用协作任务图与站内轻群聊。',
        )
    if drawer.drawer_type != 'collab':
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='协作任务图与站内轻群聊仅支持 collab 协作空间。',
        )

    access = await resolve_drawer_access(db, principal.user, drawer)
    if not access.allows(required_capability):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权访问或操作此协作空间')
    if principal.agent_token is not None and access.via_audit_ticket:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='审计穿透票据不可供 Agent 使用')

    grant: AgentDelegationGrant | None = None
    if principal.agent_token is not None:
        grant = await require_agent_delegation(
            db,
            principal,
            scope_key=agent_scope,
            action=audit_action,
            target_type=audit_target_type,
            drawer_id=drawer.id,
            target_id=target_id,
        )

    if principal.agent_token is not None or is_service_call or require_ai_privacy_check:
        await enforce_collab_privacy_gate(
            db,
            principal=principal,
            drawer=drawer,
            action=audit_action,
            target_type=audit_target_type,
            target_id=target_id,
            delegation_grant_id=grant.id if grant else None,
            model_source=x_model_source,
        )

    return AuthorizedCollabContext(
        drawer=drawer,
        access=access,
        delegation_grant=grant,
        is_service_call=is_service_call,
    )


async def resolve_parent_asset_origin(
    db: AsyncSession,
    *,
    drawer: Drawer,
    principal: AuthPrincipal,
    parent_asset_id: uuid.UUID,
    explicit_origin_id: uuid.UUID | None,
) -> uuid.UUID | None:
    """Verify parent_asset_id exists in the same collab drawer and is readable; inherit origin_id."""
    asset = await db.scalar(
        select(AssetNode).where(
            AssetNode.tenant_id == drawer.tenant_id,
            AssetNode.drawer_id == drawer.id,
            AssetNode.id == parent_asset_id,
            AssetNode.is_deleted.is_(False),
        )
    )
    if asset is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='指定的来源文件 parent_asset_id 不在当前协作空间中')
    asset_acc = await resolve_asset_access(db, principal.user, drawer, asset)
    if not asset_acc.allows('view_meta'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权关联该来源文件')
    return explicit_origin_id or asset.origin_id


async def ensure_active_tenant_user(db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, label: str = '用户') -> User:
    user = await db.scalar(
        select(User).where(User.tenant_id == tenant_id, User.id == user_id, User.status == 'active')
    )
    if user is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'指定的{label}不存在或已停用')
    return user


async def get_collab_goal_or_404(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    drawer_id: uuid.UUID,
    goal_id: uuid.UUID,
) -> CollabGoal:
    goal = await db.scalar(
        select(CollabGoal).where(
            CollabGoal.tenant_id == tenant_id,
            CollabGoal.drawer_id == drawer_id,
            CollabGoal.id == goal_id,
        )
    )
    if goal is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='协作目标不存在')
    return goal


async def create_edge_validated(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    drawer_id: uuid.UUID,
    goal_id: uuid.UUID,
    from_task_id: uuid.UUID,
    to_task_id: uuid.UUID,
) -> CollabTaskEdge:
    """Validate same-tenant/same-drawer/same-goal, uniqueness, and DAG acyclicity, then create edge."""
    if from_task_id == to_task_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='不能创建指向任务自身的自环依赖')

    # Serialize concurrent edge mutations on the same goal to prevent concurrent A->B & B->A cycle races.
    locked_goal = await db.scalar(
        select(CollabGoal.id).where(
            CollabGoal.tenant_id == tenant_id,
            CollabGoal.drawer_id == drawer_id,
            CollabGoal.id == goal_id,
        ).with_for_update()
    )
    if locked_goal is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='协作目标不存在')

    tasks = (await db.execute(
        select(CollabTask).where(
            CollabTask.tenant_id == tenant_id,
            CollabTask.id.in_((from_task_id, to_task_id)),
        )
    )).scalars().all()
    by_id = {t.id: t for t in tasks}
    src = by_id.get(from_task_id)
    dst = by_id.get(to_task_id)
    if src is None or dst is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='依赖两端任务不存在')
    if src.drawer_id != drawer_id or dst.drawer_id != drawer_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='禁止跨协作空间建立任务依赖边')
    if src.goal_id != goal_id or dst.goal_id != goal_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='禁止跨协作目标建立任务依赖边')

    existing_edges = (await db.execute(
        select(CollabTaskEdge.from_task_id, CollabTaskEdge.to_task_id).where(
            CollabTaskEdge.tenant_id == tenant_id,
            CollabTaskEdge.drawer_id == drawer_id,
            CollabTaskEdge.goal_id == goal_id,
        )
    )).all()
    existing_pairs = [(row[0], row[1]) for row in existing_edges]
    if (from_task_id, to_task_id) in existing_pairs:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该任务依赖关系已存在')
    if would_create_cycle(existing_pairs, from_task_id, to_task_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='任务依赖存在环路（DAG 校验未通过），已拒绝建立该依赖边',
        )

    edge = CollabTaskEdge(
        tenant_id=tenant_id,
        drawer_id=drawer_id,
        goal_id=goal_id,
        from_task_id=from_task_id,
        to_task_id=to_task_id,
    )
    try:
        async with db.begin_nested():
            db.add(edge)
            await db.flush()
    except IntegrityError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该任务依赖关系已存在') from exc
    return edge


async def _resolve_unblock_recipient(
    db: AsyncSession,
    *,
    drawer: Drawer,
    goal: CollabGoal | None,
    downstream_task: CollabTask,
) -> uuid.UUID | None:
    """Pick an active, ACL-verified recipient for collab.task.unblocked."""
    candidates: list[uuid.UUID] = []
    if downstream_task.assignee_user_id is not None:
        candidates.append(downstream_task.assignee_user_id)
    if goal is not None:
        candidates.append(goal.owner_user_id)
    candidates.append(drawer.owner_user_id)

    seen: set[uuid.UUID] = set()
    for uid in candidates:
        if uid in seen:
            continue
        seen.add(uid)
        user = await db.scalar(
            select(User).where(User.tenant_id == drawer.tenant_id, User.id == uid, User.status == 'active')
        )
        if user is None:
            continue
        acc = await resolve_drawer_access(db, user, drawer)
        if acc.allows('view_meta'):
            return user.id
    return None


async def unlock_downstream_tasks(
    db: AsyncSession,
    *,
    drawer: Drawer,
    completed_task: CollabTask,
    actor_user_id: uuid.UUID,
) -> list[uuid.UUID]:
    """Within the active transaction, emit idempotent collab.task.unblocked events for ready downstream tasks."""
    if completed_task.status != 'done':
        return []

    outgoing_edges = (await db.execute(
        select(CollabTaskEdge).where(
            CollabTaskEdge.tenant_id == drawer.tenant_id,
            CollabTaskEdge.drawer_id == drawer.id,
            CollabTaskEdge.goal_id == completed_task.goal_id,
            CollabTaskEdge.from_task_id == completed_task.id,
        )
    )).scalars().all()
    if not outgoing_edges:
        return []

    downstream_ids = list(dict.fromkeys(e.to_task_id for e in outgoing_edges))
    downstream_tasks = (await db.execute(
        select(CollabTask).where(
            CollabTask.tenant_id == drawer.tenant_id,
            CollabTask.drawer_id == drawer.id,
            CollabTask.goal_id == completed_task.goal_id,
            CollabTask.id.in_(downstream_ids),
        ).with_for_update()
    )).scalars().all()
    if not downstream_tasks:
        return []

    goal = await db.scalar(
        select(CollabGoal).where(
            CollabGoal.tenant_id == drawer.tenant_id,
            CollabGoal.drawer_id == drawer.id,
            CollabGoal.id == completed_task.goal_id,
        )
    )
    now = utcnow()
    unblocked_ids: list[uuid.UUID] = []
    sse_messages: list[tuple[str, str]] = []

    for downstream in downstream_tasks:
        if downstream.status not in ('blocked', 'todo'):
            continue
        incoming_edges = (await db.execute(
            select(CollabTaskEdge.from_task_id).where(
                CollabTaskEdge.tenant_id == drawer.tenant_id,
                CollabTaskEdge.drawer_id == drawer.id,
                CollabTaskEdge.goal_id == completed_task.goal_id,
                CollabTaskEdge.to_task_id == downstream.id,
            )
        )).scalars().all()
        if not incoming_edges:
            continue
        pred_statuses = (await db.execute(
            select(CollabTask.status).where(
                CollabTask.tenant_id == drawer.tenant_id,
                CollabTask.drawer_id == drawer.id,
                CollabTask.goal_id == completed_task.goal_id,
                CollabTask.id.in_(incoming_edges),
            )
        )).scalars().all()
        if len(pred_statuses) != len(set(incoming_edges)) or not all(st == 'done' for st in pred_statuses):
            continue

        idem_key = unblock_idempotency_key(downstream.id, completed_task.id)
        evt_id = unblock_event_id(idem_key)

        already = await db.scalar(
            select(EventDelivery.id).where(
                EventDelivery.tenant_id == drawer.tenant_id,
                EventDelivery.event_type == 'collab.task.unblocked',
                EventDelivery.event_id == evt_id,
            ).limit(1)
        )
        if already is not None:
            continue

        prev_status = downstream.status
        if downstream.status == 'blocked':
            downstream.status = 'todo'
            downstream.version += 1
            downstream.updated_at = now

        recipient_id = await _resolve_unblock_recipient(
            db, drawer=drawer, goal=goal, downstream_task=downstream,
        )
        if recipient_id is None:
            continue

        payload: dict[str, Any] = {
            'event_id': evt_id,
            'idempotency_key': idem_key,
            'event_type': 'collab.task.unblocked',
            'summary': f'前置任务「{completed_task.title}」已完成，下游任务「{downstream.title}」已解锁',
            'urgency': 'normal',
            'drawer_id': str(drawer.id),
            'context': {
                'idempotency_key': idem_key,
                'goal_id': str(completed_task.goal_id),
                'from_task_id': str(completed_task.id),
                'to_task_id': str(downstream.id),
                'assignee_user_id': str(downstream.assignee_user_id) if downstream.assignee_user_id else None,
                'previous_status': prev_status,
                'current_status': downstream.status,
                'triggered_by_user_id': str(actor_user_id),
            },
            'suggested_actions': [],
            'occurred_at': now.isoformat(),
        }
        delivery = EventDelivery(
            tenant_id=drawer.tenant_id,
            event_id=evt_id,
            event_type='collab.task.unblocked',
            recipient_user_id=recipient_id,
            channel='sse',
            payload_json=payload,
            delivery_status='delivered',
            is_read=False,
            delivered_at=now,
        )
        db.add(delivery)
        sse_messages.append((f'user_events:{recipient_id}', json.dumps(payload, ensure_ascii=False)))
        unblocked_ids.append(downstream.id)

    if sse_messages:
        await db.flush()
        info = getattr(db, 'info', None)
        if isinstance(info, dict):
            effect_kwargs = {
                'tenant_id': str(drawer.tenant_id),
                'sse_messages': sse_messages,
                'queued_external': [],
                'dm_candidates': [],
                'group_bindings': [],
                'payload': {},
                'now_iso': now.isoformat(),
            }
            info.setdefault(POST_COMMIT_KEY, []).append((_run_event_side_effects, effect_kwargs))

    return unblocked_ids


def _parse_optional_uuid(raw: Any, field_name: str) -> uuid.UUID | None:
    if raw is None or raw == '':
        return None
    if isinstance(raw, uuid.UUID):
        return raw
    try:
        return uuid.UUID(str(raw))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'无效的 UUID 字段: {field_name}') from exc


def _parse_optional_datetime(raw: Any, field_name: str) -> datetime | None:
    if raw is None or raw == '':
        return None
    if isinstance(raw, datetime):
        return ensure_utc(raw)
    try:
        parsed = datetime.fromisoformat(str(raw).replace('Z', '+00:00'))
        return ensure_utc(parsed)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'无效的时间字段: {field_name}') from exc


def _parse_kanban_order(raw: Any) -> int:
    if raw is None:
        return 0
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='kanban_order 必须为整数')
    if raw < -1_000_000 or raw > 1_000_000:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='kanban_order 超出允许范围')
    return raw


def _require_str_field(raw: Any, *, field_name: str, max_length: int, allow_empty: bool = False) -> str:
    if not isinstance(raw, str):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'{field_name} 必须为字符串')
    value = raw.strip() if not allow_empty else raw
    if not allow_empty and not value:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'{field_name} 不能为空')
    if len(value) > max_length:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'{field_name} 长度不能超过 {max_length}')
    return value


def validate_proposal_changes(changes_json: list[dict[str, Any]]) -> None:
    """Eagerly validate PlanChangeProposal changes_json structure before persisting."""
    if not changes_json:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='提案变更列表不能为空')
    for idx, item in enumerate(changes_json):
        if not isinstance(item, dict):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'提案第 {idx + 1} 项格式无效')
        op = item.get('op')
        before = item.get('before') if isinstance(item.get('before'), dict) else {}
        after = item.get('after') if isinstance(item.get('after'), dict) else {}

        if op == 'create_task':
            _require_str_field(after.get('title'), field_name='create_task.after.title', max_length=240)
            if 'description' in after and after['description'] is not None:
                _require_str_field(after['description'], field_name='create_task.after.description', max_length=10000, allow_empty=True)
            if 'status' in after and after['status'] is not None and after['status'] not in TASK_STATUSES:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"非法任务状态: {after['status']}")
            if 'priority' in after and after['priority'] is not None and after['priority'] not in TASK_PRIORITIES:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"非法任务优先级: {after['priority']}")
            if 'source_kind' in after and after['source_kind'] is not None and after['source_kind'] not in TASK_SOURCE_KINDS:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"非法任务来源: {after['source_kind']}")
            if 'kanban_order' in after:
                _parse_kanban_order(after['kanban_order'])
            if 'due_at' in after:
                _parse_optional_datetime(after['due_at'], 'due_at')
        elif op == 'update_task':
            if not (item.get('task_id') or after.get('id')):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='update_task 缺少 task_id')
            if 'title' in after and after['title'] is not None:
                _require_str_field(after['title'], field_name='update_task.after.title', max_length=240)
            if 'description' in after and after['description'] is not None:
                _require_str_field(after['description'], field_name='update_task.after.description', max_length=10000, allow_empty=True)
            if 'status' in after and after['status'] is not None and after['status'] not in TASK_STATUSES:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"非法任务状态: {after['status']}")
            if 'priority' in after and after['priority'] is not None and after['priority'] not in TASK_PRIORITIES:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"非法任务优先级: {after['priority']}")
            if 'kanban_order' in after and after['kanban_order'] is not None:
                _parse_kanban_order(after['kanban_order'])
            if 'due_at' in after:
                _parse_optional_datetime(after['due_at'], 'due_at')
        elif op == 'delete_task':
            if not (item.get('task_id') or before.get('id')):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='delete_task 缺少 task_id')
        elif op == 'add_edge':
            if not after.get('from_task_id') or not after.get('to_task_id'):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='add_edge 缺少 from_task_id 或 to_task_id')
        elif op == 'remove_edge':
            has_id = bool(after.get('edge_id') or before.get('edge_id') or item.get('edge_id'))
            has_pair = bool(
                (before.get('from_task_id') or after.get('from_task_id'))
                and (before.get('to_task_id') or after.get('to_task_id'))
            )
            if not has_id and not has_pair:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='remove_edge 需指定 edge_id 或起止任务 ID')
        else:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'不支持的提案操作: {op}')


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
    """Create a PlanChangeProposal or idempotently return an existing one for the same idempotency_key."""
    key = idempotency_key.strip()
    if not key:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='idempotency_key 不能为空')
    validate_proposal_changes(changes_json)

    existing = (await db.execute(
        select(PlanChangeProposal)
        .where(PlanChangeProposal.idempotency_key == key)
        .execution_options(tenant_bypass=True)
    )).scalar_one_or_none()
    if existing is not None:
        if (
            existing.tenant_id != principal.tenant_id
            or existing.drawer_id != ctx.drawer.id
            or existing.goal_id != goal.id
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail='idempotency_key 已被其他空间或目标占用',
            )
        return existing, False

    effective_expires_at = ensure_utc(expires_at) if expires_at is not None else (utcnow() + DEFAULT_PROPOSAL_TTL)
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
        existing = (await db.execute(
            select(PlanChangeProposal)
            .where(PlanChangeProposal.idempotency_key == key)
            .execution_options(tenant_bypass=True)
        )).scalar_one_or_none()
        if (
            existing is not None
            and existing.tenant_id == principal.tenant_id
            and existing.drawer_id == ctx.drawer.id
            and existing.goal_id == goal.id
        ):
            return existing, False
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='提案幂等键冲突') from exc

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
        detail_json={
            'goal_id': str(goal.id),
            'idempotency_key': key,
            'change_count': len(changes_json),
            'expires_at': effective_expires_at.isoformat(),
        },
        ip_address=principal.ip_address,
    )
    return proposal, True


async def _apply_proposal_changes(
    db: AsyncSession,
    *,
    drawer: Drawer,
    proposal: PlanChangeProposal,
    decider: AuthPrincipal,
) -> list[uuid.UUID]:
    """Apply proposal.changes_json atomically within the caller's transaction; return newly completed task IDs."""
    temp_id_map: dict[str, uuid.UUID] = {}
    completed_tasks: list[CollabTask] = []
    deleted_task_ids: set[uuid.UUID] = set()
    now = utcnow()
    validate_proposal_changes(proposal.changes_json or [])

    def _resolve_task_ref(raw_ref: Any, field_name: str) -> uuid.UUID:
        if raw_ref is None or str(raw_ref).strip() == '':
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'提案变更缺少 {field_name}')
        key = str(raw_ref).strip()
        if key in temp_id_map:
            return temp_id_map[key]
        parsed = _parse_optional_uuid(key, field_name)
        assert parsed is not None
        return parsed

    for idx, item in enumerate(proposal.changes_json or []):
        if not isinstance(item, dict):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'提案第 {idx + 1} 项格式无效')
        op = item.get('op')
        before = item.get('before') if isinstance(item.get('before'), dict) else {}
        after = item.get('after') if isinstance(item.get('after'), dict) else {}

        if op == 'create_task':
            title = _require_str_field(after.get('title'), field_name='create_task.after.title', max_length=240)
            description = (
                _require_str_field(after['description'], field_name='create_task.after.description', max_length=10000, allow_empty=True)
                if after.get('description') is not None else ''
            )
            task_status = str(after.get('status') or 'todo')
            if task_status not in TASK_STATUSES:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'非法任务状态: {task_status}')
            priority = str(after.get('priority') or 'medium')
            if priority not in TASK_PRIORITIES:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'非法任务优先级: {priority}')
            default_source = 'ai_breakdown' if proposal.created_by_agent_token_id else 'manual'
            source_kind = str(after.get('source_kind') or default_source)
            if source_kind not in TASK_SOURCE_KINDS:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'非法任务来源: {source_kind}')
            assignee_id = _parse_optional_uuid(after.get('assignee_user_id'), 'assignee_user_id')
            if assignee_id is not None:
                await ensure_active_tenant_user(db, drawer.tenant_id, assignee_id, label='负责人')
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

            raw_id_alias = item.get('task_id') or after.get('temp_id') or after.get('id')
            new_task = CollabTask(
                id=uuid.uuid4(),
                tenant_id=drawer.tenant_id,
                drawer_id=drawer.id,
                goal_id=proposal.goal_id,
                title=title,
                description=description,
                assignee_user_id=assignee_id,
                status=task_status,
                priority=priority,
                due_at=_parse_optional_datetime(after.get('due_at'), 'due_at'),
                kanban_order=_parse_kanban_order(after.get('kanban_order')),
                source_kind=source_kind,
                origin_id=origin_id,
                parent_asset_id=parent_asset_id,
                version=1,
                created_by_user_id=proposal.created_by_user_id,
                created_by_agent_token_id=proposal.created_by_agent_token_id,
            )
            db.add(new_task)
            await db.flush()
            if raw_id_alias is not None:
                temp_id_map[str(raw_id_alias).strip()] = new_task.id
            if new_task.status == 'done':
                completed_tasks.append(new_task)

        elif op == 'update_task':
            target_id = _resolve_task_ref(item.get('task_id') or after.get('id'), 'task_id')
            task = await db.scalar(
                select(CollabTask).where(
                    CollabTask.tenant_id == drawer.tenant_id,
                    CollabTask.drawer_id == drawer.id,
                    CollabTask.goal_id == proposal.goal_id,
                    CollabTask.id == target_id,
                ).with_for_update()
            )
            if task is None:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f'待更新任务不存在: {target_id}')
            prev_status = task.status
            if 'title' in after and after['title'] is not None:
                task.title = _require_str_field(after['title'], field_name='update_task.after.title', max_length=240)
            if 'description' in after and after['description'] is not None:
                task.description = _require_str_field(
                    after['description'], field_name='update_task.after.description', max_length=10000, allow_empty=True,
                )
            if 'assignee_user_id' in after:
                assignee_id = _parse_optional_uuid(after['assignee_user_id'], 'assignee_user_id')
                if assignee_id is not None:
                    await ensure_active_tenant_user(db, drawer.tenant_id, assignee_id, label='负责人')
                task.assignee_user_id = assignee_id
            if 'status' in after and after['status'] is not None:
                new_status = str(after['status'])
                if new_status not in TASK_STATUSES:
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'非法任务状态: {new_status}')
                task.status = new_status
            if 'priority' in after and after['priority'] is not None:
                new_priority = str(after['priority'])
                if new_priority not in TASK_PRIORITIES:
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'非法任务优先级: {new_priority}')
                task.priority = new_priority
            if 'due_at' in after:
                task.due_at = _parse_optional_datetime(after['due_at'], 'due_at')
            if 'kanban_order' in after and after['kanban_order'] is not None:
                task.kanban_order = _parse_kanban_order(after['kanban_order'])
            task.version += 1
            task.updated_at = now
            await db.flush()
            if task.status == 'done' and prev_status != 'done':
                completed_tasks.append(task)

        elif op == 'delete_task':
            target_id = _resolve_task_ref(item.get('task_id') or before.get('id'), 'task_id')
            task = await db.scalar(
                select(CollabTask).where(
                    CollabTask.tenant_id == drawer.tenant_id,
                    CollabTask.drawer_id == drawer.id,
                    CollabTask.goal_id == proposal.goal_id,
                    CollabTask.id == target_id,
                ).with_for_update()
            )
            if task is None:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f'待删除任务不存在: {target_id}')
            await db.execute(
                delete(CollabTaskEdge).where(
                    CollabTaskEdge.tenant_id == drawer.tenant_id,
                    or_(CollabTaskEdge.from_task_id == task.id, CollabTaskEdge.to_task_id == task.id),
                )
            )
            deleted_task_ids.add(task.id)
            await db.delete(task)
            await db.flush()

        elif op == 'add_edge':
            from_id = _resolve_task_ref(after.get('from_task_id'), 'from_task_id')
            to_id = _resolve_task_ref(after.get('to_task_id'), 'to_task_id')
            await create_edge_validated(
                db,
                tenant_id=drawer.tenant_id,
                drawer_id=drawer.id,
                goal_id=proposal.goal_id,
                from_task_id=from_id,
                to_task_id=to_id,
            )

        elif op == 'remove_edge':
            raw_edge_id = after.get('edge_id') or before.get('edge_id') or item.get('edge_id')
            edge: CollabTaskEdge | None = None
            if raw_edge_id is not None:
                edge_id = _parse_optional_uuid(raw_edge_id, 'edge_id')
                edge = await db.scalar(
                    select(CollabTaskEdge).where(
                        CollabTaskEdge.tenant_id == drawer.tenant_id,
                        CollabTaskEdge.drawer_id == drawer.id,
                        CollabTaskEdge.goal_id == proposal.goal_id,
                        CollabTaskEdge.id == edge_id,
                    )
                )
            else:
                from_id = _resolve_task_ref(before.get('from_task_id') or after.get('from_task_id'), 'from_task_id')
                to_id = _resolve_task_ref(before.get('to_task_id') or after.get('to_task_id'), 'to_task_id')
                edge = await db.scalar(
                    select(CollabTaskEdge).where(
                        CollabTaskEdge.tenant_id == drawer.tenant_id,
                        CollabTaskEdge.drawer_id == drawer.id,
                        CollabTaskEdge.goal_id == proposal.goal_id,
                        CollabTaskEdge.from_task_id == from_id,
                        CollabTaskEdge.to_task_id == to_id,
                    )
                )
            if edge is None:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='待移除的任务依赖边不存在')
            await db.delete(edge)
            await db.flush()

        else:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'不支持的提案操作: {op}')

    unblocked_ids: list[uuid.UUID] = []
    for completed in completed_tasks:
        if completed.id in deleted_task_ids:
            continue
        unblocked_ids.extend(
            await unlock_downstream_tasks(
                db,
                drawer=drawer,
                completed_task=completed,
                actor_user_id=decider.user.id,
            )
        )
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
    """Decide a PlanChangeProposal: enforce human Web confirmation, expiry 409, single-txn apply, dual audit & event."""
    if principal.auth_mode != 'web_session' or principal.agent_token is not None:
        await record_audit(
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
        select(PlanChangeProposal).where(
            PlanChangeProposal.tenant_id == principal.tenant_id,
            PlanChangeProposal.drawer_id == ctx.drawer.id,
            PlanChangeProposal.id == proposal_id,
        ).with_for_update()
    )
    if proposal is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='计划变更提案不存在')

    now = utcnow()
    if proposal.status != 'pending':
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f'该提案当前状态为 {proposal.status}，无法重复决策。',
        )
    if now > ensure_utc(proposal.expires_at):
        proposal.status = 'expired'
        await record_audit(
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
            detail_json={
                'goal_id': str(proposal.goal_id),
                'attempted_action': action,
                'expires_at': ensure_utc(proposal.expires_at).isoformat(),
            },
            ip_address=principal.ip_address,
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail='该计划变更提案已过期并自动作废，原任务计划未作任何改动。',
        )

    unblocked_ids: list[uuid.UUID] = []
    if action == 'approve':
        async with db.begin_nested():
            unblocked_ids = await _apply_proposal_changes(
                db,
                drawer=ctx.drawer,
                proposal=proposal,
                decider=principal,
            )
        proposal.status = 'approved'
    elif action == 'counter_propose':
        proposal.status = 'counter_proposed'
    elif action == 'reject':
        proposal.status = 'rejected'
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'不支持的决策动作: {action}')

    proposal.counter_note = (counter_note or '').strip()
    proposal.decided_by_user_id = principal.user.id
    proposal.decided_at = now

    await record_audit(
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
        detail_json={
            'goal_id': str(proposal.goal_id),
            'action': action,
            'status': proposal.status,
            'counter_note': proposal.counter_note,
            'created_by_user_id': str(proposal.created_by_user_id),
            'created_by_agent_token_id': str(proposal.created_by_agent_token_id) if proposal.created_by_agent_token_id else None,
            'delegation_grant_id': str(proposal.delegation_grant_id) if proposal.delegation_grant_id else None,
            'change_count': len(proposal.changes_json or []),
            'unblocked_task_ids': [str(tid) for tid in unblocked_ids],
        },
        ip_address=principal.ip_address,
    )

    recipients = await resolve_related_recipients(
        db,
        drawer=ctx.drawer,
        actor_user_id=principal.user.id,
        extra_user_ids=[proposal.created_by_user_id],
        exclude_actor=False,
    )
    if recipients:
        await publish_event(
            db,
            event_type='collab.proposal.decided',
            summary=f'计划变更提案「{proposal.summary[:80]}」已处理：{proposal.status}',
            recipient_user_ids=recipients,
            drawer_id=ctx.drawer.id,
            context={
                'proposal_id': str(proposal.id),
                'goal_id': str(proposal.goal_id),
                'run_id': proposal.run_id,
                'action': action,
                'status': proposal.status,
                'counter_note': proposal.counter_note,
                'decided_by_user_id': str(principal.user.id),
            },
            urgency='normal',
            notify_mode='members',
        )
    return proposal


async def get_or_create_space_chat_room(
    db: AsyncSession,
    *,
    drawer: Drawer,
) -> SpaceChatRoom:
    """Strictly 1 room per collab drawer; never creates rooms for personal or non-collab drawers."""
    if drawer.drawer_type == 'personal':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='个人私有空间禁止创建轻群聊房间')
    if drawer.drawer_type != 'collab':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='仅 collab 协作空间支持轻群聊房间')

    room = await db.scalar(
        select(SpaceChatRoom).where(
            SpaceChatRoom.tenant_id == drawer.tenant_id,
            SpaceChatRoom.drawer_id == drawer.id,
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
                SpaceChatRoom.tenant_id == drawer.tenant_id,
                SpaceChatRoom.drawer_id == drawer.id,
            )
        )
        if room is None:
            raise
    return room


async def list_space_chat_messages(
    db: AsyncSession,
    *,
    room: SpaceChatRoom,
    cursor: str | None = None,
    limit: int = 50,
) -> tuple[list[SpaceChatMessage], str | None, bool]:
    """Cursor-paginated space chat history (returns messages ordered oldest->newest within page)."""
    stmt = select(SpaceChatMessage).where(
        SpaceChatMessage.tenant_id == room.tenant_id,
        SpaceChatMessage.room_id == room.id,
        SpaceChatMessage.drawer_id == room.drawer_id,
    )
    if cursor:
        cursor_str = cursor.strip()
        cursor_uuid: uuid.UUID | None = None
        try:
            cursor_uuid = uuid.UUID(cursor_str)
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
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='无效的消息分页 cursor')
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
            anchor_ts = _parse_optional_datetime(cursor_str, 'cursor')
            assert anchor_ts is not None
            stmt = stmt.where(SpaceChatMessage.created_at < anchor_ts)

    rows = (await db.execute(
        stmt.order_by(SpaceChatMessage.created_at.desc(), SpaceChatMessage.id.desc()).limit(limit + 1)
    )).scalars().all()
    has_more = len(rows) > limit
    page = list(rows[:limit])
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
    """Validate optional references (reply, asset_id, report_asset_id, proposal_id) within the same space."""
    if reply_to_message_id is not None:
        reply_msg = await db.scalar(
            select(SpaceChatMessage.id).where(
                SpaceChatMessage.tenant_id == drawer.tenant_id,
                SpaceChatMessage.room_id == room.id,
                SpaceChatMessage.drawer_id == drawer.id,
                SpaceChatMessage.id == reply_to_message_id,
            )
        )
        if reply_msg is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='引用的原消息不在当前协作空间轻群聊中')

    cleaned = dict(payload_json or {})
    for asset_key in ('asset_id', 'report_asset_id'):
        if cleaned.get(asset_key) is not None:
            asset_id = _parse_optional_uuid(cleaned[asset_key], asset_key)
            assert asset_id is not None
            asset = await db.scalar(
                select(AssetNode).where(
                    AssetNode.tenant_id == drawer.tenant_id,
                    AssetNode.drawer_id == drawer.id,
                    AssetNode.id == asset_id,
                    AssetNode.is_deleted.is_(False),
                )
            )
            if asset is None:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'引用文件 {asset_key} 不在当前协作空间中')
            asset_acc = await resolve_asset_access(db, principal.user, drawer, asset)
            if not asset_acc.allows('view_meta'):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权引用该文件')
            cleaned[asset_key] = str(asset.id)

    if cleaned.get('proposal_id') is not None:
        prop_id = _parse_optional_uuid(cleaned['proposal_id'], 'proposal_id')
        assert prop_id is not None
        prop = await db.scalar(
            select(PlanChangeProposal.id).where(
                PlanChangeProposal.tenant_id == drawer.tenant_id,
                PlanChangeProposal.drawer_id == drawer.id,
                PlanChangeProposal.id == prop_id,
            )
        )
        if prop is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='引用的计划提案不在当前协作空间中')
        cleaned['proposal_id'] = str(prop_id)

    if cleaned.get('run_id') is not None:
        cleaned['run_id'] = str(cleaned['run_id'])[:128]

    return cleaned
