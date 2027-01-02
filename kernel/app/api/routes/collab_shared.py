"""Shared authorization and double-signature audit helpers for collaboration sub-routers."""
from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.audit_service import record_audit
from app.services.collab_service import authorize_collab_drawer
from app.services.permission_service import AuthPrincipal


async def collab_auth(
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
    return await authorize_collab_drawer(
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


async def collab_audit(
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
    await record_audit(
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
