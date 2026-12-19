import uuid
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_access_token, hash_agent_token
from app.db.session import get_db
from app.models.org import User
from app.models.steward import StewardMount
from app.models.wiki_and_ai import AgentToken
from app.services.audit_service import record_audit
from app.services.permission_service import AuthPrincipal

bearer_scheme = HTTPBearer(auto_error=False)


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else ""


async def _resolve_principal(
    request: Request,
    token: str,
    creds: HTTPAuthorizationCredentials | None,
    db: AsyncSession,
) -> AuthPrincipal:
    ip = _client_ip(request)
    if token.startswith("dh_ag_"):
        token_hash = hash_agent_token(token)
        row = (
            await db.execute(
                select(AgentToken, StewardMount.id)
                .outerjoin(StewardMount, StewardMount.service_agent_token_id == AgentToken.id).where(
                    AgentToken.token_hash == token_hash,
                    AgentToken.is_active.is_(True),
                )
            )
        ).one_or_none()
        if row is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="无效或已吊销的 Agent Token")
        ag_token, mount_id = row
        if ag_token.expires_at and ag_token.expires_at <= datetime.now(timezone.utc):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Agent Token 已过期")

        user = (await db.execute(select(User).where(User.id == ag_token.user_id))).scalar_one_or_none()
        if user is None or user.status != "active":
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="关联员工账号不可用")

        endpoint = request.scope["endpoint"].__name__
        if mount_id and (
            not creds
            or endpoint
            not in {
                "mcp_streamable_http_endpoint",
                "stream_user_events",
                "claim_delivery",
                "report_delivery",
                "list_authorized_personas",
            }
        ):
            await record_audit(
                db, action="steward.restricted_route", target_type="steward_mount",
                actor_user_id=user.id, agent_token_id=ag_token.id, auth_mode="agent_api",
                target_id=mount_id, result="denied_delegation", ip_address=ip,
            )
            await db.commit()
            raise HTTPException(403, "挂载凭证仅允许使用受限 MCP、事件流和通道投递接口")
        ag_token.last_used_at = datetime.now(timezone.utc)
        await db.flush()
        auth_mode = "agent_mcp" if endpoint == "mcp_streamable_http_endpoint" else "agent_api"
        return AuthPrincipal(user=user, auth_mode=auth_mode, agent_token=ag_token, ip_address=ip, mount_id=mount_id)

    try:
        payload = decode_access_token(token)
        user_id = uuid.UUID(payload["sub"])
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="登录令牌无效或已过期") from exc

    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None or user.status != "active":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="账号不存在或已停用")

    return AuthPrincipal(user=user, auth_mode="web_session", agent_token=None, ip_address=ip)


async def get_current_principal(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> AuthPrincipal:
    """Authenticate either a Web JWT session OR a user-bound Agent Token (`dh_ag_*`)."""
    token = creds.credentials if creds else request.query_params.get("token")
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="未提供登录凭证")
    return await _resolve_principal(request, token, creds, db)


async def get_stream_principal(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> AuthPrincipal:
    """SSE accepts credentials only in the Authorization header, never in URL query parameters."""
    if "token" in request.query_params:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="SSE 仅支持通过 Authorization: Bearer 请求头认证，禁止在 URL 查询参数中传递凭证",
        )
    if not creds or not creds.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="SSE 仅支持通过 Authorization: Bearer 请求头认证",
        )
    return await _resolve_principal(request, creds.credentials, creds, db)


def require_web_session(principal: AuthPrincipal = Depends(get_current_principal)) -> AuthPrincipal:
    """Strictly forbid AI Agents from self-modifying Web consent grants or admin model keys."""
    if principal.auth_mode != "web_session":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="安全红线：AI 授权开关与系统密钥配置仅允许本人在 Web 页面手动确认操作。",
        )
    return principal


def require_super_admin(principal: AuthPrincipal = Depends(get_current_principal)) -> AuthPrincipal:
    if principal.user.global_role != "super_admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅总监管（SuperAdmin）可执行此操作")
    return principal


def require_admin_or_sub_admin(principal: AuthPrincipal = Depends(get_current_principal)) -> AuthPrincipal:
    if principal.user.global_role not in ("super_admin", "sub_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="需要分监管或总监管权限")
    return principal
