import uuid
from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import require_web_session
from app.core.redaction import redact_secrets, redact_text
from app.db.session import get_db
from app.models.audit import AuditLog
from app.models.drawer import Drawer
from app.models.org import SubAdminScope, User
from app.services.permission_service import AuthPrincipal

router = APIRouter(prefix='/audit', tags=['Audit Logs'])


@router.get('/logs')
async def list_audit_logs(
    drawer_id: uuid.UUID | None = Query(default=None),
    origin_id: uuid.UUID | None = Query(default=None),
    action: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(AuditLog)
        .where(AuditLog.tenant_id == principal.tenant_id)
        .order_by(AuditLog.occurred_at.desc())
        .limit(limit)
    )
    if drawer_id:
        stmt = stmt.where(AuditLog.drawer_id == drawer_id)
    if origin_id:
        stmt = stmt.where(AuditLog.origin_id == origin_id)
    if action:
        stmt = stmt.where(AuditLog.action.ilike(f'%{action}%'))
    from app.services.admin_rbac_service import resolve_user_permissions

    perms = set(await resolve_user_permissions(db, principal.user))
    role = principal.user.global_role
    if role == 'sub_admin':
        scoped = (
            (
                await db.execute(
                    select(SubAdminScope.target_id).where(
                        SubAdminScope.tenant_id == principal.tenant_id,
                        SubAdminScope.user_id == principal.user.id,
                        SubAdminScope.scope_type == 'drawer',
                    )
                )
            )
            .scalars()
            .all()
        )
        owned = (
            (
                await db.execute(
                    select(Drawer.id).where(
                        Drawer.tenant_id == principal.tenant_id,
                        Drawer.owner_user_id == principal.user.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        allowed_drawers = list(set(scoped) | set(owned))
        stmt = stmt.where(
            or_(
                AuditLog.actor_user_id == principal.user.id,
                AuditLog.drawer_id.in_(allowed_drawers) if allowed_drawers else False,
            )
        )
    elif role not in {'super_admin', 'tenant_admin', 'auditor'} or 'admin.audit.view' not in perms:
        owned = (
            (
                await db.execute(
                    select(Drawer.id).where(
                        Drawer.tenant_id == principal.tenant_id,
                        Drawer.owner_user_id == principal.user.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        stmt = stmt.where(
            or_(
                AuditLog.actor_user_id == principal.user.id,
                AuditLog.drawer_id.in_(list(owned)) if owned else False,
            )
        )
    rows = (await db.execute(stmt)).scalars().all()
    user_cache: dict[uuid.UUID, str] = {}
    out = []
    for r in rows:
        actor_name = 'System'
        if r.actor_user_id:
            if r.actor_user_id not in user_cache:
                u = (
                    await db.execute(
                        select(User).where(
                            User.tenant_id == principal.tenant_id, User.id == r.actor_user_id
                        )
                    )
                ).scalar_one_or_none()
                user_cache[r.actor_user_id] = redact_text(u.display_name) if u else 'Unknown'
            actor_name = user_cache[r.actor_user_id]
        out.append(
            {
                'id': str(r.id),
                'occurred_at': r.occurred_at,
                'actor_user_id': str(r.actor_user_id) if r.actor_user_id else None,
                'actor_name': actor_name,
                'auth_mode': r.auth_mode,
                'agent_token_id': str(r.agent_token_id) if r.agent_token_id else None,
                'delegation_grant_id': str(r.delegation_grant_id)
                if r.delegation_grant_id
                else None,
                'action': r.action,
                'target_type': r.target_type,
                'target_id': str(r.target_id) if r.target_id else None,
                'drawer_id': str(r.drawer_id) if r.drawer_id else None,
                'origin_id': str(r.origin_id) if r.origin_id else None,
                'result': r.result,
                'detail_json': redact_secrets(r.detail_json or {}),
                'ip_address': r.ip_address,
            }
        )
    return out
