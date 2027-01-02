"""Business logic for collab goals, task DAG, plan change proposals, and space light chat."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from fastapi import HTTPException, status
from sqlalchemy import and_, delete, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth_modes import AuthMode
from app.core.config import get_settings
from app.core.platform_limits import default_limit
from app.core.security import service_token_matches
from app.models.asset import AssetNode
from app.models.audit import EventDelivery
from app.models.collab import (
    CollabGoal,
    CollabTask,
    CollabTaskAssignee,
    CollabTaskEdge,
    PlanChangeProposal,
    SpaceChatMessage,
    SpaceChatRoom,
    TASK_EXECUTOR_KINDS,
    TASK_OUTPUT_FORMATS,
    TASK_PRIORITIES,
    TASK_SOURCE_KINDS,
    TASK_STATUSES,
    utcnow,
)
from app.models.drawer import Drawer
from app.models.enterprise import SkillPackage
from app.models.org import User
from app.models.wiki_and_ai import AgentDelegationGrant, AiModelProvider
from app.schemas.collab import (
    MAX_TASK_ASSIGNEES,
    CollabTaskOut,
    CollabToolItemOut,
    CollabToolsOut,
    TeamProgressMemberOut,
    TeamProgressOut,
    TeamProgressTaskOut,
)
from app.services.audit_service import record_audit
from app.services.event_service import (
    POST_COMMIT_KEY,
    _run_event_side_effects,
    publish_event,
    resolve_related_recipients,
)
from app.services.permission_service import (
    AuthPrincipal,
    ResolvedCapabilities,
    require_agent_delegation,
    resolve_asset_access,
    resolve_drawer_access,
)

PRIVACY_RANK = {'cloud_allowed': 0, 'local_only': 1, 'disabled': 2}
EXTERNAL_AGENT_TYPES = frozenset({'external', 'byo', 'cloud'})
logger = logging.getLogger(__name__)


def normalize_deliverable_link(link: str | None) -> str | None:
    if link is None:
        return None
    cleaned = link.strip()
    if not cleaned:
        return None
    lower = cleaned.lower()
    if not (lower.startswith('http://') or lower.startswith('https://')):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail='交付物链接仅支持 http:// 或 https:// 地址',
        )
    return cleaned[:500]


async def validate_drawer_asset_id(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    drawer_id: uuid.UUID,
    asset_id: uuid.UUID | None,
) -> AssetNode | None:
    if asset_id is None:
        return None
    asset = await db.scalar(
        select(AssetNode).where(
            AssetNode.tenant_id == tenant_id,
            AssetNode.drawer_id == drawer_id,
            AssetNode.id == asset_id,
            AssetNode.is_deleted.is_(False),
        )
    )
    if asset is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='交付物文件不存在、已删除或不属于当前协作空间',
        )
    return asset


async def get_asset_title_map(
    db: AsyncSession, *, tenant_id: uuid.UUID, asset_ids: Iterable[uuid.UUID | None]
) -> dict[uuid.UUID, str]:
    ids = list(dict.fromkeys(aid for aid in asset_ids if aid is not None))
    if not ids:
        return {}
    rows = (
        await db.execute(
            select(AssetNode.id, AssetNode.title).where(
                AssetNode.tenant_id == tenant_id,
                AssetNode.id.in_(ids),
                AssetNode.is_deleted.is_(False),
            )
        )
    ).all()
    return {aid: str(title) for aid, title in rows}


async def trigger_harness_task_run(
    *,
    bearer_token: str,
    drawer_id: uuid.UUID,
    goal_id: uuid.UUID,
    task: CollabTask,
    prompt: str = '',
    output_format: str | None = None,
    assignee_user_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Trigger Harness ``mode='task_execute'`` over HTTP (strict three-layer isolation)."""
    settings = get_settings()
    base = (settings.harness_base_url or '').strip().rstrip('/')
    if not base:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail='未配置 Harness 服务地址（HARNESS_BASE_URL）',
        )
    headers = {
        'Authorization': f'Bearer {bearer_token}',
        'X-Service-Token': settings.internal_service_token or '',
    }
    effective_assignee = assignee_user_id or getattr(task, 'assignee_user_id', None)
    payload = {
        'drawer_id': str(drawer_id),
        'goal_id': str(goal_id),
        'mode': 'task_execute',
        'task_id': str(task.id),
        'executor_kind': getattr(task, 'executor_kind', 'cloud_ai') or 'cloud_ai',
        'output_format': output_format or getattr(task, 'output_format', 'html') or 'html',
        'skill_ids': [str(task.skill_package_id)] if getattr(task, 'skill_package_id', None) else [],
        'prompt': (prompt or f'执行任务：{task.title}').strip()[:4000],
        **({'assignee_user_id': str(effective_assignee)} if effective_assignee is not None else {}),
    }
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(f'{base}/api/harness/runs', headers=headers, json=payload)
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f'无法连接 Harness 执行服务：{type(exc).__name__}',
        ) from exc
    if resp.status_code == 409:
        detail = '该任务已有进行中的 AI 执行，请先等待或停止'
        try:
            body = resp.json()
            if isinstance(body, dict) and body.get('detail'):
                detail = str(body['detail'])
        except ValueError:
            pass
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)
    if resp.status_code in (401, 403, 422):
        detail = resp.text[:300]
        try:
            body = resp.json()
            if isinstance(body, dict) and body.get('detail'):
                detail = str(body['detail'])
        except ValueError:
            pass
        raise HTTPException(status_code=resp.status_code, detail=detail)
    if resp.status_code >= 400:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f'Harness 执行服务返回异常（HTTP {resp.status_code}）',
        )
    data = resp.json()
    return data if isinstance(data, dict) else {}
DEFAULT_PROPOSAL_TTL = timedelta(hours=default_limit('proposal_ttl_hours'))


@dataclass
class AuthorizedCollabContext:
    drawer: Drawer
    access: ResolvedCapabilities
    delegation_grant: AgentDelegationGrant | None = None
    is_service_call: bool = False


def ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def strictest_privacy_mode(modes: Iterable[str]) -> str:
    strictest, rank = 'cloud_allowed', PRIVACY_RANK['cloud_allowed']
    for mode in modes:
        r = PRIVACY_RANK.get(mode, PRIVACY_RANK['disabled'])
        if r > rank:
            rank, strictest = r, (mode if mode in PRIVACY_RANK else 'disabled')
    return strictest


def would_create_cycle(
    edges: Iterable[tuple[uuid.UUID, uuid.UUID]], from_task_id: uuid.UUID, to_task_id: uuid.UUID
) -> bool:
    if from_task_id == to_task_id:
        return True
    adj: dict[uuid.UUID, list[uuid.UUID]] = {}
    for src, dst in edges:
        adj.setdefault(src, []).append(dst)
    visited, queue = {to_task_id}, deque([to_task_id])
    while queue:
        cur = queue.popleft()
        for nxt in adj.get(cur, ()):
            if nxt == from_task_id:
                return True
            if nxt not in visited:
                visited.add(nxt)
                queue.append(nxt)
    return False


def unblock_idempotency_key(to_task_id: uuid.UUID, from_task_id: uuid.UUID) -> str:
    return f'unblock:{to_task_id}:{from_task_id}'


def unblock_event_id(idempotency_key: str) -> str:
    return f'unblk_{hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()[:32]}'


def verify_optional_service_token(x_service_token: str | None) -> bool:
    if not x_service_token:
        return False
    if not service_token_matches(x_service_token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='无效的内部服务凭证')
    return True


async def _default_tenant_text_provider(
    db: AsyncSession, tenant_id: uuid.UUID
) -> AiModelProvider | None:
    rows = (
        (
            await db.execute(
                select(AiModelProvider)
                .where(
                    AiModelProvider.tenant_id == tenant_id,
                    AiModelProvider.capability_slot == 'text_llm',
                )
                .order_by(AiModelProvider.is_default.desc(), AiModelProvider.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return next((p for p in rows if p.is_default), rows[0] if rows else None)


async def _deny_privacy(
    db: AsyncSession,
    principal: AuthPrincipal,
    drawer: Drawer,
    action: str,
    target_type: str,
    target_id: uuid.UUID | None,
    delegation_grant_id: uuid.UUID | None,
    detail: dict,
    msg: str,
) -> None:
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
        detail_json=detail,
        ip_address=principal.ip_address,
    )
    await db.commit()
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=msg)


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
    mode = strictest_privacy_mode((drawer.ai_privacy_mode, *extra_drawer_modes))
    if mode == 'cloud_allowed':
        return
    if mode == 'disabled':
        await _deny_privacy(
            db,
            principal,
            drawer,
            action,
            target_type,
            target_id,
            delegation_grant_id,
            {'ai_privacy_mode': mode, 'reason': 'privacy_disabled'},
            '当前协作空间已开启「禁止 AI 读取」，禁止向 AI 返回或处理正文。',
        )
    provider = await _default_tenant_text_provider(db, principal.tenant_id)
    ext_source = (model_source or '').strip().lower() == 'external'
    ext_agent = bool(
        principal.agent_token is not None
        and (principal.agent_token.agent_type or '').strip().lower() in EXTERNAL_AGENT_TYPES
    )
    if ext_source or ext_agent or provider is None or not bool(provider.is_local_private):
        await _deny_privacy(
            db,
            principal,
            drawer,
            action,
            target_type,
            target_id,
            delegation_grant_id,
            {
                'ai_privacy_mode': mode,
                'reason': 'local_only_requires_private_model',
                'model_source': model_source or 'kernel_default',
            },
            '当前协作空间仅允许内网私有模型读取，外部/云端模型访问已拦截。',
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
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail='无权访问或操作此协作空间'
        )
    if principal.agent_token is not None and access.via_audit_ticket:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail='审计穿透票据不可供 Agent 使用'
        )
    grant = (
        await require_agent_delegation(
            db,
            principal,
            scope_key=agent_scope,
            action=audit_action,
            target_type=audit_target_type,
            drawer_id=drawer.id,
            target_id=target_id,
        )
        if principal.agent_token is not None
        else None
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
        drawer=drawer, access=access, delegation_grant=grant, is_service_call=is_service_call
    )


async def resolve_parent_asset_origin(
    db: AsyncSession,
    *,
    drawer: Drawer,
    principal: AuthPrincipal,
    parent_asset_id: uuid.UUID,
    explicit_origin_id: uuid.UUID | None,
) -> uuid.UUID | None:
    asset = await db.scalar(
        select(AssetNode).where(
            AssetNode.tenant_id == drawer.tenant_id,
            AssetNode.drawer_id == drawer.id,
            AssetNode.id == parent_asset_id,
            AssetNode.is_deleted.is_(False),
        )
    )
    if asset is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='指定的来源文件 parent_asset_id 不在当前协作空间中',
        )
    if not (await resolve_asset_access(db, principal.user, drawer, asset)).allows('view_meta'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权关联该来源文件')
    return explicit_origin_id or asset.origin_id


async def ensure_active_tenant_user(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, label: str = '用户'
) -> User:
    user = await db.scalar(
        select(User).where(User.tenant_id == tenant_id, User.id == user_id, User.status == 'active')
    )
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f'指定的{label}不存在或已停用'
        )
    return user


async def ensure_goal_mutable(goal: CollabGoal) -> None:
    if goal.status == 'archived':
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail='该协作目标已归档（只读），请先恢复为进行中再修改任务、依赖或提案。',
        )


def parse_user_id_list(raw: Any, field_name: str = 'assignee_user_ids') -> list[uuid.UUID]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f'{field_name} 必须为用户 ID 数组'
        )
    ids: list[uuid.UUID] = []
    for item in raw:
        parsed = _parse_optional_uuid(item, field_name)
        if parsed is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=f'{field_name} 不能包含空用户 ID'
            )
        if parsed not in ids:
            ids.append(parsed)
    if len(ids) > MAX_TASK_ASSIGNEES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f'单个任务最多指派 {MAX_TASK_ASSIGNEES} 位负责人',
        )
    return ids


async def validate_assignee_ids(
    db: AsyncSession, tenant_id: uuid.UUID, user_ids: list[uuid.UUID], *, label: str = '负责人'
) -> list[uuid.UUID]:
    for uid in user_ids:
        await ensure_active_tenant_user(db, tenant_id, uid, label=label)
    return user_ids


async def get_task_assignee_map(
    db: AsyncSession, *, tenant_id: uuid.UUID, task_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, list[uuid.UUID]]:
    ids = list(dict.fromkeys(task_ids))
    if not ids:
        return {}
    rows = (
        await db.execute(
            select(CollabTaskAssignee.task_id, CollabTaskAssignee.user_id)
            .where(CollabTaskAssignee.tenant_id == tenant_id, CollabTaskAssignee.task_id.in_(ids))
            .order_by(CollabTaskAssignee.created_at.asc(), CollabTaskAssignee.id.asc())
        )
    ).all()
    mapping: dict[uuid.UUID, list[uuid.UUID]] = {}
    for task_id, user_id in rows:
        mapping.setdefault(task_id, []).append(user_id)
    return mapping


async def validate_published_skill_id(
    db: AsyncSession, tenant_id: uuid.UUID, skill_package_id: uuid.UUID | None
) -> SkillPackage | None:
    """Verify an optional skill package belongs to this tenant and is published."""
    if skill_package_id is None:
        return None
    pkg = await db.scalar(
        select(SkillPackage).where(
            SkillPackage.tenant_id == tenant_id,
            SkillPackage.id == skill_package_id,
            SkillPackage.status == 'published',
        )
    )
    if pkg is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='所选技能不存在、未发布或不属于当前租户',
        )
    return pkg


async def get_skill_name_map(
    db: AsyncSession, *, tenant_id: uuid.UUID, skill_ids: Iterable[uuid.UUID | None]
) -> dict[uuid.UUID, str]:
    ids = list(dict.fromkeys(sid for sid in skill_ids if sid is not None))
    if not ids:
        return {}
    rows = (
        await db.execute(
            select(SkillPackage.id, SkillPackage.name).where(
                SkillPackage.tenant_id == tenant_id, SkillPackage.id.in_(ids)
            )
        )
    ).all()
    return {sid: str(name) for sid, name in rows}


def build_task_out(
    task: CollabTask,
    assignee_ids: Iterable[uuid.UUID] | None,
    *,
    skill_name: str | None = None,
    asset_title: str | None = None,
) -> CollabTaskOut:
    ids = list(assignee_ids or [])
    primary = getattr(task, 'assignee_user_id', None)
    ordered = ([primary] + [u for u in ids if u != primary]) if primary is not None else ids
    return CollabTaskOut.model_validate(task).model_copy(
        update={
            'assignee_user_ids': ordered,
            'skill_name': skill_name,
            'executor_kind': getattr(task, 'executor_kind', 'human') or 'human',
            'output_format': getattr(task, 'output_format', 'html') or 'html',
            'deliverable_note': getattr(task, 'deliverable_note', '') or '',
            'deliverable_asset_id': getattr(task, 'deliverable_asset_id', None),
            'deliverable_asset_title': asset_title,
            'deliverable_link': getattr(task, 'deliverable_link', None),
            'review_note': getattr(task, 'review_note', '') or '',
            'execution_run_id': getattr(task, 'execution_run_id', None),
            'progress_note': getattr(task, 'progress_note', '') or '',
        }
    )


async def sync_task_assignees(
    db: AsyncSession,
    *,
    task: CollabTask,
    user_ids: list[uuid.UUID],
    actor_user_id: uuid.UUID | None,
) -> None:
    wanted = list(dict.fromkeys(user_ids))
    existing = (
        (
            await db.execute(
                select(CollabTaskAssignee).where(
                    CollabTaskAssignee.tenant_id == task.tenant_id,
                    CollabTaskAssignee.task_id == task.id,
                )
            )
        )
        .scalars()
        .all()
    )
    by_user = {row.user_id: row for row in existing}
    for uid, row in by_user.items():
        if uid not in wanted:
            await db.delete(row)
    for uid in wanted:
        if uid not in by_user:
            db.add(
                CollabTaskAssignee(
                    tenant_id=task.tenant_id,
                    drawer_id=task.drawer_id,
                    task_id=task.id,
                    user_id=uid,
                    created_by_user_id=actor_user_id,
                )
            )
    task.assignee_user_id = wanted[0] if wanted else None
    await db.flush()


async def resolve_task_assignee_ids(
    db: AsyncSession, *, tenant_id: uuid.UUID, task: CollabTask
) -> list[uuid.UUID]:
    ids = list(
        (
            await db.execute(
                select(CollabTaskAssignee.user_id)
                .where(
                    CollabTaskAssignee.tenant_id == tenant_id, CollabTaskAssignee.task_id == task.id
                )
                .order_by(CollabTaskAssignee.created_at.asc(), CollabTaskAssignee.id.asc())
            )
        )
        .scalars()
        .all()
    )
    return (
        ([task.assignee_user_id] + [u for u in ids if u != task.assignee_user_id])
        if task.assignee_user_id is not None
        else ids
    )


async def get_collab_goal_or_404(
    db: AsyncSession, *, tenant_id: uuid.UUID, drawer_id: uuid.UUID, goal_id: uuid.UUID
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
    if from_task_id == to_task_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail='不能创建指向任务自身的自环依赖'
        )
    if (
        await db.scalar(
            select(CollabGoal.id)
            .where(
                CollabGoal.tenant_id == tenant_id,
                CollabGoal.drawer_id == drawer_id,
                CollabGoal.id == goal_id,
            )
            .with_for_update()
        )
        is None
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='协作目标不存在')
    tasks = (
        (
            await db.execute(
                select(CollabTask).where(
                    CollabTask.tenant_id == tenant_id, CollabTask.id.in_((from_task_id, to_task_id))
                )
            )
        )
        .scalars()
        .all()
    )
    by_id = {t.id: t for t in tasks}
    src, dst = by_id.get(from_task_id), by_id.get(to_task_id)
    if src is None or dst is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='依赖两端任务不存在')
    if src.drawer_id != drawer_id or dst.drawer_id != drawer_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail='禁止跨协作空间建立任务依赖边'
        )
    if src.goal_id != goal_id or dst.goal_id != goal_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail='禁止跨协作目标建立任务依赖边'
        )
    existing_pairs = [
        (r[0], r[1])
        for r in (
            await db.execute(
                select(CollabTaskEdge.from_task_id, CollabTaskEdge.to_task_id).where(
                    CollabTaskEdge.tenant_id == tenant_id,
                    CollabTaskEdge.drawer_id == drawer_id,
                    CollabTaskEdge.goal_id == goal_id,
                )
            )
        ).all()
    ]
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
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail='该任务依赖关系已存在'
        ) from exc
    return edge


async def _active_acl_user_ids(
    db: AsyncSession, *, drawer: Drawer, candidate_ids: Iterable[uuid.UUID | None]
) -> list[uuid.UUID]:
    resolved: list[uuid.UUID] = []
    for uid in dict.fromkeys(u for u in candidate_ids if u is not None):
        user = await db.scalar(
            select(User).where(
                User.tenant_id == drawer.tenant_id, User.id == uid, User.status == 'active'
            )
        )
        if user is not None and (await resolve_drawer_access(db, user, drawer)).allows('view_meta'):
            resolved.append(user.id)
    return resolved


async def _resolve_unblock_recipients(
    db: AsyncSession, *, drawer: Drawer, goal: CollabGoal | None, assignee_ids: list[uuid.UUID]
) -> list[uuid.UUID]:
    recipients = await _active_acl_user_ids(db, drawer=drawer, candidate_ids=assignee_ids)
    if recipients:
        return recipients
    return (
        await _active_acl_user_ids(
            db,
            drawer=drawer,
            candidate_ids=[goal.owner_user_id if goal else None, drawer.owner_user_id],
        )
    )[:1]


def _queue_unblocked_delivery(
    db: AsyncSession,
    drawer: Drawer,
    *,
    evt_id: str,
    idem_key: str,
    summary: str,
    context: dict[str, Any],
    recipients: list[uuid.UUID],
    now: datetime,
    sse_messages: list[tuple[str, str]],
) -> None:
    payload = {
        'event_id': evt_id,
        'idempotency_key': idem_key,
        'event_type': 'collab.task.unblocked',
        'summary': summary,
        'urgency': 'normal',
        'drawer_id': str(drawer.id),
        'context': context,
        'suggested_actions': [],
        'occurred_at': now.isoformat(),
    }
    for rid in recipients:
        db.add(
            EventDelivery(
                tenant_id=drawer.tenant_id,
                event_id=evt_id,
                event_type='collab.task.unblocked',
                recipient_user_id=rid,
                channel='sse',
                payload_json=payload,
                delivery_status='delivered',
                is_read=False,
                delivered_at=now,
            )
        )
        sse_messages.append((f'user_events:{rid}', json.dumps(payload, ensure_ascii=False)))


async def _flush_sse_post_commit(
    db: AsyncSession, drawer: Drawer, sse_messages: list[tuple[str, str]], now: datetime
) -> None:
    if not sse_messages:
        return
    await db.flush()
    info = getattr(db, 'info', None)
    if isinstance(info, dict):
        info.setdefault(POST_COMMIT_KEY, []).append(
            (
                _run_event_side_effects,
                {
                    'tenant_id': str(drawer.tenant_id),
                    'sse_messages': sse_messages,
                    'queued_external': [],
                    'dm_candidates': [],
                    'group_bindings': [],
                    'payload': {},
                    'now_iso': now.isoformat(),
                },
            )
        )


async def _unblock_ready_tasks(
    db: AsyncSession,
    *,
    drawer: Drawer,
    goal_id: uuid.UUID,
    downstream_tasks: list[CollabTask],
    trigger_id: uuid.UUID,
    trigger_key: str,
    summary_fn,
    actor_user_id: uuid.UUID,
    allow_empty_preds: bool,
) -> list[uuid.UUID]:
    goal = await db.scalar(
        select(CollabGoal).where(
            CollabGoal.tenant_id == drawer.tenant_id,
            CollabGoal.drawer_id == drawer.id,
            CollabGoal.id == goal_id,
        )
    )
    now, unblocked_ids, sse_messages = utcnow(), [], []
    for downstream in downstream_tasks:
        preds = (
            (
                await db.execute(
                    select(CollabTaskEdge.from_task_id).where(
                        CollabTaskEdge.tenant_id == drawer.tenant_id,
                        CollabTaskEdge.drawer_id == drawer.id,
                        CollabTaskEdge.goal_id == goal_id,
                        CollabTaskEdge.to_task_id == downstream.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        if not preds and not allow_empty_preds:
            continue
        if preds:
            statuses = (
                (
                    await db.execute(
                        select(CollabTask.status).where(
                            CollabTask.tenant_id == drawer.tenant_id,
                            CollabTask.drawer_id == drawer.id,
                            CollabTask.goal_id == goal_id,
                            CollabTask.id.in_(preds),
                        )
                    )
                )
                .scalars()
                .all()
            )
            if len(statuses) != len(set(preds)) or not all(st == 'done' for st in statuses):
                continue
        idem_key = unblock_idempotency_key(downstream.id, trigger_id)
        evt_id = unblock_event_id(idem_key)
        if (
            await db.scalar(
                select(EventDelivery.id)
                .where(
                    EventDelivery.tenant_id == drawer.tenant_id,
                    EventDelivery.event_type == 'collab.task.unblocked',
                    EventDelivery.event_id == evt_id,
                )
                .limit(1)
            )
            is not None
        ):
            continue
        prev_status = downstream.status
        if downstream.status == 'blocked':
            downstream.status, downstream.version, downstream.updated_at = (
                'todo',
                downstream.version + 1,
                now,
            )
        assignee_ids = await resolve_task_assignee_ids(
            db, tenant_id=drawer.tenant_id, task=downstream
        )
        recipients = await _resolve_unblock_recipients(
            db, drawer=drawer, goal=goal, assignee_ids=assignee_ids
        )
        if allow_empty_preds:
            unblocked_ids.append(downstream.id)
        if not recipients:
            continue
        _queue_unblocked_delivery(
            db,
            drawer,
            evt_id=evt_id,
            idem_key=idem_key,
            summary=summary_fn(downstream),
            recipients=recipients,
            now=now,
            sse_messages=sse_messages,
            context={
                'idempotency_key': idem_key,
                'goal_id': str(goal_id),
                trigger_key: str(trigger_id),
                'to_task_id': str(downstream.id),
                'assignee_user_id': str(downstream.assignee_user_id)
                if downstream.assignee_user_id
                else None,
                'assignee_user_ids': [str(u) for u in assignee_ids],
                'previous_status': prev_status,
                'current_status': downstream.status,
                'triggered_by_user_id': str(actor_user_id),
            },
        )
        if not allow_empty_preds:
            unblocked_ids.append(downstream.id)
    await _flush_sse_post_commit(db, drawer, sse_messages, now)
    return unblocked_ids


async def unlock_downstream_tasks(
    db: AsyncSession, *, drawer: Drawer, completed_task: CollabTask, actor_user_id: uuid.UUID
) -> list[uuid.UUID]:
    if completed_task.status != 'done':
        return []
    edges = (
        (
            await db.execute(
                select(CollabTaskEdge).where(
                    CollabTaskEdge.tenant_id == drawer.tenant_id,
                    CollabTaskEdge.drawer_id == drawer.id,
                    CollabTaskEdge.goal_id == completed_task.goal_id,
                    CollabTaskEdge.from_task_id == completed_task.id,
                )
            )
        )
        .scalars()
        .all()
    )
    if not edges:
        return []
    downstream_ids = list(dict.fromkeys(e.to_task_id for e in edges))
    tasks = [
        t
        for t in (
            await db.execute(
                select(CollabTask)
                .where(
                    CollabTask.tenant_id == drawer.tenant_id,
                    CollabTask.drawer_id == drawer.id,
                    CollabTask.goal_id == completed_task.goal_id,
                    CollabTask.id.in_(downstream_ids),
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
        if t.status in ('blocked', 'todo')
    ]
    if not tasks:
        return []
    return await _unblock_ready_tasks(
        db,
        drawer=drawer,
        goal_id=completed_task.goal_id,
        downstream_tasks=tasks,
        trigger_id=completed_task.id,
        trigger_key='from_task_id',
        summary_fn=lambda d: (
            f'前置任务「{completed_task.title}」已完成，下游任务「{d.title}」已解锁'
        ),
        actor_user_id=actor_user_id,
        allow_empty_preds=False,
    )


async def release_unblocked_tasks(
    db: AsyncSession,
    *,
    drawer: Drawer,
    goal_id: uuid.UUID,
    candidate_task_ids: list[uuid.UUID],
    trigger_id: uuid.UUID,
    trigger_label: str,
    actor_user_id: uuid.UUID,
) -> list[uuid.UUID]:
    unique_ids = list(dict.fromkeys(candidate_task_ids))
    if not unique_ids:
        return []
    tasks = (
        (
            await db.execute(
                select(CollabTask)
                .where(
                    CollabTask.tenant_id == drawer.tenant_id,
                    CollabTask.drawer_id == drawer.id,
                    CollabTask.goal_id == goal_id,
                    CollabTask.id.in_(unique_ids),
                    CollabTask.status == 'blocked',
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if not tasks:
        return []
    return await _unblock_ready_tasks(
        db,
        drawer=drawer,
        goal_id=goal_id,
        downstream_tasks=list(tasks),
        trigger_id=trigger_id,
        trigger_key='trigger_id',
        summary_fn=lambda d: f'{trigger_label}，下游任务「{d.title}」已解除阻塞',
        actor_user_id=actor_user_id,
        allow_empty_preds=True,
    )


def _parse_optional_uuid(raw: Any, field_name: str) -> uuid.UUID | None:
    if raw is None or raw == '':
        return None
    if isinstance(raw, uuid.UUID):
        return raw
    try:
        return uuid.UUID(str(raw))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f'无效的 UUID 字段: {field_name}'
        ) from exc


def _parse_optional_datetime(raw: Any, field_name: str) -> datetime | None:
    if raw is None or raw == '':
        return None
    if isinstance(raw, datetime):
        return ensure_utc(raw)
    try:
        return ensure_utc(datetime.fromisoformat(str(raw).replace('Z', '+00:00')))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f'无效的时间字段: {field_name}'
        ) from exc


def _parse_kanban_order(raw: Any) -> int:
    if raw is None:
        return 0
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail='kanban_order 必须为整数'
        )
    if raw < -1_000_000 or raw > 1_000_000:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail='kanban_order 超出允许范围'
        )
    return raw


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
            await create_edge_validated(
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
                await unlock_downstream_tasks(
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
            unblocked_ids = await _apply_proposal_changes(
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
