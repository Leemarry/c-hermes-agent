import uuid
from typing import Any
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.auth_modes import AuthMode
from app.core.redaction import redact_secrets
from app.core.tenant import get_current_tenant_id
from app.models.audit import AuditLog


async def record_audit(
    db: AsyncSession,
    *,
    action: str,
    target_type: str,
    actor_user_id: uuid.UUID | None = None,
    tenant_id: uuid.UUID | None = None,
    auth_mode: str = AuthMode.WEB_SESSION.value,
    agent_token_id: uuid.UUID | None = None,
    delegation_grant_id: uuid.UUID | None = None,
    target_id: uuid.UUID | None = None,
    drawer_id: uuid.UUID | None = None,
    origin_id: uuid.UUID | None = None,
    result: str = 'success',
    detail_json: dict[str, Any] | None = None,
    ip_address: str = '',
) -> AuditLog:
    """Append an immutable audit log entry inside the active transaction."""
    if auth_mode in (AuthMode.AGENT_API.value, AuthMode.AGENT_MCP.value) and result == 'success':
        if actor_user_id is None or agent_token_id is None or delegation_grant_id is None:
            raise ValueError(
                'Successful Agent audit records require actor_user_id, agent_token_id, and delegation_grant_id'
            )
    entry = AuditLog(
        tenant_id=tenant_id or get_current_tenant_id(),
        actor_user_id=actor_user_id,
        auth_mode=auth_mode,
        agent_token_id=agent_token_id,
        delegation_grant_id=delegation_grant_id,
        action=action,
        target_type=target_type,
        target_id=target_id,
        drawer_id=drawer_id,
        origin_id=origin_id,
        result=result,
        detail_json=redact_secrets(detail_json or {}),
        ip_address=ip_address,
    )
    db.add(entry)
    await db.flush()
    return entry
