"""Collab authorization, privacy gate, task DTO, and assignee/skill/asset validation."""

from __future__ import annotations

import hashlib
import logging
import sys
import uuid
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.platform_limits import default_limit
from app.core.security import service_token_matches
from app.models.asset import AssetNode
from app.models.collab import (
    CollabGoal,
    CollabTask,
    CollabTaskAssignee,
)
from app.models.drawer import Drawer
from app.models.enterprise import SkillPackage
from app.models.org import User
from app.models.wiki_and_ai import AgentDelegationGrant, AiModelProvider
from app.schemas.collab import (
    MAX_TASK_ASSIGNEES,
    CollabTaskOut,
)
from app.services.audit_service import record_audit
from app.services.permission_service import (
    AuthPrincipal,
    ResolvedCapabilities,
    require_agent_delegation,
    resolve_asset_access,
    resolve_drawer_access,
)


PRIVACY_RANK = {'cloud_allowed': 0, 'local_only': 1, 'disabled': 2}
EXTERNAL_AGENT_TYPES = frozenset({'external', 'byo', 'cloud'})
DEFAULT_PROPOSAL_TTL = timedelta(hours=default_limit('proposal_ttl_hours'))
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


def _facade(name: str, fallback: Any) -> Any:
    mod = sys.modules.get('app.services.collab_service')
    return getattr(mod, name, fallback) if mod is not None else fallback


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
    await _facade('record_audit', record_audit)(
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
    provider = await _facade('_default_tenant_text_provider', _default_tenant_text_provider)(db, principal.tenant_id)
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
    access = await _facade('resolve_drawer_access', resolve_drawer_access)(db, principal.user, drawer)
    if not access.allows(required_capability):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail='无权访问或操作此协作空间'
        )
    if principal.agent_token is not None and access.via_audit_ticket:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail='审计穿透票据不可供 Agent 使用'
        )
    grant = (
        await _facade('require_agent_delegation', require_agent_delegation)(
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
    if not (await _facade('resolve_asset_access', resolve_asset_access)(db, principal.user, drawer, asset)).allows('view_meta'):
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


