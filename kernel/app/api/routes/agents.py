from app.schemas.steward import get_steward_scope_keys
import uuid
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_current_principal, require_web_session
from app.core.auth_modes import AuthMode
from app.core.security import encrypt_secret, generate_agent_token
from app.db.session import get_db
from app.models.audit import AuditLog
from app.models.wiki_and_ai import AgentDelegationGrant, AgentToken
from app.schemas import AgentTokenCreate, AgentTokenCreatedOut, DelegationUpdateBatch
from app.services.audit_service import record_audit
from app.services.permission_service import AuthPrincipal, get_agent_capability_scopes

router = APIRouter(prefix='/agents', tags=['Agent Delegation'])


@router.get('/scopes')
async def list_available_scopes(
    principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)
):
    from app.models.tenant import Tenant

    tenant = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id))
    return {'scopes': get_agent_capability_scopes(tenant=tenant)}


@router.get('/tokens')
async def list_my_tokens(
    principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)
):
    tokens = (
        (
            await db.execute(
                select(AgentToken)
                .where(
                    AgentToken.tenant_id == principal.tenant_id,
                    AgentToken.user_id == principal.user.id,
                )
                .order_by(AgentToken.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    result = []
    for tok in tokens:
        grants = (
            (
                await db.execute(
                    select(AgentDelegationGrant).where(
                        AgentDelegationGrant.tenant_id == principal.tenant_id,
                        AgentDelegationGrant.agent_token_id == tok.id,
                        AgentDelegationGrant.revoked_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        result.append(
            {
                'id': tok.id,
                'name': tok.name,
                'agent_type': tok.agent_type,
                'token_kind': tok.token_kind,
                'is_active': tok.is_active,
                'last_used_at': tok.last_used_at,
                'expires_at': tok.expires_at,
                'created_at': tok.created_at,
                'grants': [
                    {
                        'scope_key': g.scope_key,
                        'is_enabled': g.is_enabled,
                        'constraint_json': g.constraint_json,
                        'require_passphrase': g.require_passphrase,
                        'confirmed_in_web_at': g.confirmed_in_web_at,
                    }
                    for g in grants
                ],
            }
        )
    return result


@router.post('/tokens', response_model=AgentTokenCreatedOut, status_code=status.HTTP_201_CREATED)
async def create_agent_token_endpoint(
    body: AgentTokenCreate,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    if body.token_kind == 'mount_runtime' and principal.user.global_role != 'super_admin':
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='仅总监管（SuperAdmin）可签发组织群挂载专用凭证',
        )
    raw_token, token_hash = generate_agent_token()
    expires_at = (
        datetime.now(timezone.utc) + timedelta(days=body.expires_days)
        if body.expires_days
        else None
    )
    tok = AgentToken(
        user_id=principal.user.id,
        name=body.name,
        agent_type=body.agent_type,
        token_kind=body.token_kind,
        token_hash=token_hash,
        token_secret_encrypted=encrypt_secret(raw_token),
        is_active=True,
        expires_at=expires_at,
    )
    db.add(tok)
    await db.flush()
    await record_audit(
        db,
        action='agent_token.create',
        target_type='agent_token',
        actor_user_id=principal.user.id,
        target_id=tok.id,
        detail_json={'name': tok.name, 'agent_type': tok.agent_type, 'token_kind': tok.token_kind},
        ip_address=principal.ip_address,
    )
    await db.commit()
    return AgentTokenCreatedOut(
        id=tok.id,
        name=tok.name,
        agent_type=tok.agent_type,
        token_kind=tok.token_kind,
        raw_token=raw_token,
        created_at=tok.created_at,
    )


@router.put('/tokens/{token_id}/delegations')
async def update_token_delegations(
    token_id: uuid.UUID,
    body: DelegationUpdateBatch,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    """Web-explicit confirmation required to expose or revoke AI Agent capability scopes."""
    if not body.confirmed_in_web:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail='必须在 Web 页面显式确认授权'
        )
    tok = (
        await db.execute(
            select(AgentToken).where(
                AgentToken.tenant_id == principal.tenant_id,
                AgentToken.id == token_id,
                AgentToken.user_id == principal.user.id,
            )
        )
    ).scalar_one_or_none()
    if tok is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Agent Token 不存在')
    from app.models.tenant import Tenant

    tenant = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id))
    valid_keys = {s['scope_key'] for s in get_agent_capability_scopes(tenant=tenant)}
    now = datetime.now(timezone.utc)
    updated_summary = []
    for item in body.grants:
        if item.scope_key not in valid_keys:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=f'未知权限标识: {item.scope_key}'
            )
        existing = (
            await db.execute(
                select(AgentDelegationGrant).where(
                    AgentDelegationGrant.tenant_id == principal.tenant_id,
                    AgentDelegationGrant.agent_token_id == tok.id,
                    AgentDelegationGrant.scope_key == item.scope_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            existing.is_enabled = item.is_enabled
            existing.constraint_json = item.constraint_json
            existing.require_passphrase = item.require_passphrase
            existing.confirmed_in_web_at = now
            existing.revoked_at = None if item.is_enabled else now
        else:
            db.add(
                AgentDelegationGrant(
                    agent_token_id=tok.id,
                    user_id=principal.user.id,
                    scope_key=item.scope_key,
                    constraint_json=item.constraint_json,
                    require_passphrase=item.require_passphrase,
                    confirmed_in_web_at=now,
                    is_enabled=item.is_enabled,
                    revoked_at=None if item.is_enabled else now,
                )
            )
        updated_summary.append({'scope': item.scope_key, 'enabled': item.is_enabled})
    await db.flush()
    steward_scope_set = get_steward_scope_keys()
    from app.models.steward import StewardMount

    linked_mounts = (
        (
            await db.execute(
                select(StewardMount).where(
                    StewardMount.tenant_id == principal.tenant_id,
                    StewardMount.service_agent_token_id == tok.id,
                    StewardMount.deleted_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    if linked_mounts:
        active_grants = (
            (
                await db.execute(
                    select(AgentDelegationGrant).where(
                        AgentDelegationGrant.tenant_id == principal.tenant_id,
                        AgentDelegationGrant.agent_token_id == tok.id,
                        AgentDelegationGrant.is_enabled.is_(True),
                        AgentDelegationGrant.revoked_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        enabled_now = {g.scope_key for g in active_grants if g.scope_key in steward_scope_set}
        read_grants = [g for g in active_grants if g.scope_key in ('file:read', 'kb:search')]
        explicit_drawers = {
            str(x)
            for g in read_grants
            if isinstance(g.constraint_json, dict)
            and isinstance(g.constraint_json.get('drawer_ids'), list)
            for x in g.constraint_json['drawer_ids']
        }
        for mount in linked_mounts:
            preserved = [s for s in (mount.allowed_scopes_json or []) if s not in steward_scope_set]
            mount.allowed_scopes_json = preserved + sorted(enabled_now)
            from app.models.steward import AgentPersona

            persona = await db.scalar(
                select(AgentPersona).where(
                    AgentPersona.tenant_id == principal.tenant_id,
                    AgentPersona.id == mount.persona_id,
                )
            )
            if persona is not None:
                persona.default_drawer_ids_json = sorted(explicit_drawers)
    await record_audit(
        db,
        action='delegation.grant_update',
        target_type='agent_token',
        actor_user_id=principal.user.id,
        target_id=tok.id,
        detail_json={'updated': updated_summary},
        ip_address=principal.ip_address,
    )
    await db.commit()
    return {'status': 'confirmed', 'token_id': str(tok.id), 'updated': updated_summary}


@router.delete('/tokens/{token_id}', status_code=status.HTTP_204_NO_CONTENT)
async def revoke_agent_token(
    token_id: uuid.UUID,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    tok = (
        await db.execute(
            select(AgentToken).where(
                AgentToken.tenant_id == principal.tenant_id,
                AgentToken.id == token_id,
                AgentToken.user_id == principal.user.id,
            )
        )
    ).scalar_one_or_none()
    if tok is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Agent Token 不存在')
    tok.is_active = False
    await record_audit(
        db,
        action='agent_token.revoke',
        target_type='agent_token',
        actor_user_id=principal.user.id,
        target_id=tok.id,
        ip_address=principal.ip_address,
    )
    await db.commit()


@router.get('/activity')
async def list_agent_activity(
    principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)
):
    rows = (
        (
            await db.execute(
                select(AuditLog)
                .where(
                    AuditLog.tenant_id == principal.tenant_id,
                    AuditLog.actor_user_id == principal.user.id,
                    AuditLog.auth_mode != AuthMode.WEB_SESSION.value,
                )
                .order_by(AuditLog.occurred_at.desc())
                .limit(100)
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            'id': str(r.id),
            'occurred_at': r.occurred_at,
            'auth_mode': r.auth_mode,
            'agent_token_id': str(r.agent_token_id) if r.agent_token_id else None,
            'delegation_grant_id': str(r.delegation_grant_id) if r.delegation_grant_id else None,
            'target_type': r.target_type,
            'target_id': str(r.target_id) if r.target_id else None,
            'actor_user_id': str(principal.user.id),
            'actor_name': principal.user.display_name,
            'origin_id': str(r.origin_id) if r.origin_id else None,
            'ip_address': r.ip_address,
            'action': r.action,
            'result': r.result,
            'drawer_id': str(r.drawer_id) if r.drawer_id else None,
            'detail_json': r.detail_json,
        }
        for r in rows
    ]
