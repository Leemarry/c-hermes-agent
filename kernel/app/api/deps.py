import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.security import decode_access_token, hash_agent_token
from app.core.tenant import DEFAULT_TENANT_ID, tenant_scope
from app.db.session import get_db
from app.models.org import User
from app.models.steward import AgentAssignment, AgentPersona, StewardMount
from app.models.tenant import Tenant
from app.models.wiki_and_ai import AgentToken
from app.services.audit_service import record_audit
from app.services.permission_service import AuthPrincipal
from sqlalchemy.ext.asyncio import AsyncSession as _RbacAsyncSession

bearer_scheme = HTTPBearer(auto_error=False)
RESTRICTED_MOUNT_ENDPOINTS = {
    'mcp_streamable_http_endpoint',
    'stewards_runtime_chat',
    'enqueue_hermes_turn',
    'stream_user_events',
    'claim_delivery',
    'report_delivery',
    'list_authorized_personas',
}


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get('x-forwarded-for')
    if forwarded:
        return forwarded.split(',')[0].strip()
    return request.client.host if request.client else ''


async def _active_tenant(db: AsyncSession, tenant_id: uuid.UUID) -> Tenant | None:
    tenant = (
        await db.execute(
            select(Tenant).where(Tenant.id == tenant_id).execution_options(tenant_bypass=True)
        )
    ).scalar_one_or_none()
    if tenant is None or tenant.status != 'active':
        return None
    return tenant


async def _resolve_principal(
    request: Request, token: str, creds: HTTPAuthorizationCredentials | None, db: AsyncSession
) -> AuthPrincipal:
    ip = _client_ip(request)
    if token.startswith('dh_ag_'):
        token_hash = hash_agent_token(token)
        row = (
            await db.execute(
                select(AgentToken, StewardMount.id, StewardMount.tenant_id)
                .outerjoin(StewardMount, StewardMount.service_agent_token_id == AgentToken.id)
                .where(AgentToken.token_hash == token_hash, AgentToken.is_active.is_(True))
                .execution_options(tenant_bypass=True)
            )
        ).one_or_none()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail='无效或已吊销的 Agent Token'
            )
        ag_token, mount_id, mount_tenant_id = row
        if ag_token.expires_at and ag_token.expires_at <= datetime.now(timezone.utc):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail='Agent Token 已过期'
            )
        if mount_id is not None and mount_tenant_id != ag_token.tenant_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='挂载凭证租户不匹配')
        tenant = await _active_tenant(db, ag_token.tenant_id)
        if tenant is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='租户已停用或不存在')
        with tenant_scope(tenant.id):
            user = (
                await db.execute(
                    select(User).where(User.tenant_id == tenant.id, User.id == ag_token.user_id)
                )
            ).scalar_one_or_none()
            if user is None or user.status != 'active':
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED, detail='关联员工账号不可用'
                )
            endpoint = request.scope['endpoint'].__name__
            if mount_id and (not creds or endpoint not in RESTRICTED_MOUNT_ENDPOINTS):
                await record_audit(
                    db,
                    action='steward.restricted_route',
                    target_type='steward_mount',
                    tenant_id=tenant.id,
                    actor_user_id=user.id,
                    agent_token_id=ag_token.id,
                    auth_mode='agent_api',
                    target_id=mount_id,
                    result='denied_delegation',
                    ip_address=ip,
                )
                await db.commit()
                raise HTTPException(403, '挂载凭证仅允许使用受限 MCP、事件流和通道投递接口')
            if mount_id:
                mount = (
                    await db.execute(
                        select(StewardMount).where(
                            StewardMount.tenant_id == tenant.id, StewardMount.id == mount_id
                        )
                    )
                ).scalar_one_or_none()
                assignment_id = (
                    await db.execute(
                        select(AgentAssignment.id).where(
                            AgentAssignment.tenant_id == tenant.id,
                            AgentAssignment.mount_id == mount_id,
                            AgentAssignment.user_id == user.id,
                        )
                    )
                ).scalar_one_or_none()
                mount_valid = mount is not None and mount.tenant_id == tenant.id
                if mount_valid:
                    persona = (
                        await db.execute(
                            select(AgentPersona.id).where(
                                AgentPersona.tenant_id == tenant.id,
                                AgentPersona.id == mount.persona_id,
                            )
                        )
                    ).scalar_one_or_none()
                    mount_valid = persona is not None
                if not mount_valid or assignment_id is None:
                    await record_audit(
                        db,
                        action='steward.assignment_check',
                        target_type='steward_mount',
                        tenant_id=tenant.id,
                        actor_user_id=user.id,
                        auth_mode='agent_api',
                        agent_token_id=ag_token.id,
                        target_id=mount_id,
                        result='denied_assignment',
                        detail_json={'reason': 'mount_assignment_missing'},
                        ip_address=ip,
                    )
                    await db.commit()
                    raise HTTPException(403, 'Agent 尚未分配给当前员工或挂载已失效')
            ag_token.last_used_at = datetime.now(timezone.utc)
            await db.flush()
            auth_mode = 'agent_mcp' if endpoint == 'mcp_streamable_http_endpoint' else 'agent_api'
            return AuthPrincipal(
                user=user,
                auth_mode=auth_mode,
                agent_token=ag_token,
                ip_address=ip,
                mount_id=mount_id,
                tenant_id=tenant.id,
            )
    try:
        payload = decode_access_token(token)
        user_id = uuid.UUID(payload['sub'])
        tenant_id = uuid.UUID(payload['tid']) if payload.get('tid') else DEFAULT_TENANT_ID
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail='登录令牌无效或已过期'
        ) from exc
    tenant = await _active_tenant(db, tenant_id)
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='租户已停用或不存在')
    with tenant_scope(tenant.id):
        user = (
            await db.execute(select(User).where(User.tenant_id == tenant.id, User.id == user_id))
        ).scalar_one_or_none()
        if user is None or user.status != 'active':
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail='账号不存在或已停用'
            )
        return AuthPrincipal(
            user=user, auth_mode='web_session', agent_token=None, ip_address=ip, tenant_id=tenant.id
        )


async def get_current_principal(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> AsyncIterator[AuthPrincipal]:
    """Authenticate either a Web JWT session OR a user-bound Agent Token (`dh_ag_*`)."""
    token = creds.credentials if creds else None
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='未提供登录凭证')
    principal = await _resolve_principal(request, token, creds, db)
    with tenant_scope(principal.tenant_id):
        yield principal


async def get_stream_principal(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> AsyncIterator[AuthPrincipal]:
    """SSE accepts credentials only in the Authorization header, never in URL query parameters."""
    if 'token' in request.query_params:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail='SSE 仅支持通过 Authorization: Bearer 请求头认证，禁止在 URL 查询参数中传递凭证',
        )
    if not creds or not creds.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail='SSE 仅支持通过 Authorization: Bearer 请求头认证',
        )
    principal = await _resolve_principal(request, creds.credentials, creds, db)
    with tenant_scope(principal.tenant_id):
        yield principal


async def get_mount_principal(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> AsyncIterator[AuthPrincipal]:
    """The runtime model proxy accepts only a mounted Agent Token in a Bearer header."""
    if 'token' in request.query_params:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail='运行时接口仅支持通过 Authorization: Bearer 请求头认证，禁止在 URL 查询参数中传递凭证',
        )
    if not creds or not creds.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail='运行时接口仅支持挂载专用 Bearer 凭证'
        )
    principal = await _resolve_principal(request, creds.credentials, creds, db)
    if (
        principal.auth_mode not in ('agent_api', 'agent_mcp')
        or principal.agent_token is None
        or principal.mount_id is None
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='运行时接口仅允许已分配的挂载专用 Agent Token 使用',
        )
    with tenant_scope(principal.tenant_id):
        yield principal


def require_web_session(principal: AuthPrincipal = Depends(get_current_principal)) -> AuthPrincipal:
    """Strictly forbid AI Agents from self-modifying Web consent grants or admin model keys."""
    if principal.auth_mode != 'web_session':
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='安全红线：AI 授权开关与系统密钥配置仅允许本人在 Web 页面手动确认操作。',
        )
    return principal


def require_super_admin(principal: AuthPrincipal = Depends(get_current_principal)) -> AuthPrincipal:
    if principal.user.global_role != 'super_admin':
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail='仅总监管（SuperAdmin）可执行此操作'
        )
    return principal


def require_admin_or_sub_admin(
    principal: AuthPrincipal = Depends(get_current_principal),
) -> AuthPrincipal:
    if principal.user.global_role not in ('super_admin', 'sub_admin'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='需要分监管或总监管权限')
    return principal


def require_permission(perm_key: str):
    """Dependency factory resolving RBAC feature permissions for Web sessions and Agent Tokens."""

    async def _checker(
        request: Request,
        principal: AuthPrincipal = Depends(get_current_principal),
        db: _RbacAsyncSession = Depends(get_db),
    ) -> AuthPrincipal:
        from app.services.admin_rbac_service import PERMISSION_LABELS, resolve_user_permissions

        perms = await resolve_user_permissions(db, principal.user)
        if perm_key not in perms:
            label = PERMISSION_LABELS.get(perm_key, perm_key)
            await record_audit(
                db,
                action='auth.permission_denied',
                target_type='permission',
                tenant_id=principal.tenant_id,
                actor_user_id=principal.user.id,
                auth_mode=principal.auth_mode,
                agent_token_id=principal.agent_token.id if principal.agent_token else None,
                result='denied_permission',
                detail_json={
                    'missing_permission': perm_key,
                    'required_label': label,
                    'endpoint': request.url.path,
                },
                ip_address=principal.ip_address,
            )
            await db.commit()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f'权限不足：缺少「{label}」({perm_key}) 功能权限，请联系总监管在角色与菜单权限中授权。',
            )
        return principal

    return _checker
