"""Shared route-level auth, audit, and assignee authorization helpers for collab endpoints."""

from __future__ import annotations

import sys
import uuid
from typing import Any

from fastapi import HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.collab import (
    CollabGoal,
    CollabTask,
)
from app.models.org import User
from app.services.audit_service import record_audit
from app.services.collab_service import (
    authorize_collab_drawer,
    resolve_task_assignee_ids,
    sync_task_assignees,
)
from app.services.permission_service import AuthPrincipal, resolve_drawer_access


def _collab_route_fn(name: str, fallback: Any) -> Any:
    mod = sys.modules.get('app.api.routes.collab')
    return getattr(mod, name, fallback) if mod is not None else fallback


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
    return await _collab_route_fn('authorize_collab_drawer', authorize_collab_drawer)(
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
    await _collab_route_fn('record_audit', record_audit)(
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

