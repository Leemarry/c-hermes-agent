from __future__ import annotations

from fastapi import Depends, Header, HTTPException, Request, status

from . import service
from .kernel_client import KernelClientError
from .principal import AuthPrincipal, LocalUser


def get_kernel_client():
    return service.KERNEL_CLIENT


def get_harness_client():
    return service.HARNESS_CLIENT


async def get_current_principal(
    request: Request,
    authorization: str = Header(default=''),
    client=Depends(get_kernel_client),
) -> AuthPrincipal:
    if not authorization.startswith('Bearer '):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='缺少 Bearer 凭证')
    token = authorization[7:].strip()
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='缺少 Bearer 凭证')
    try:
        me = await client.me(token)
    except KernelClientError as exc:
        raise HTTPException(status_code=exc.status_code or status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    user = LocalUser(
        id=uuid_from(me.get('id')),
        tenant_id=uuid_from(me.get('tenant_id') or me.get('tenant')),
        username=str(me.get('username') or ''),
        display_name=str(me.get('display_name') or ''),
        global_role=str(me.get('global_role') or 'employee'),
        status=str(me.get('status') or 'active'),
    )
    if user.status != 'active':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='账号已停用')
    auth_mode = 'agent_token' if me.get('auth_mode') == 'agent_token' or me.get('token_type') == 'agent' else 'web_session'
    return AuthPrincipal(
        user=user, tenant_id=user.tenant_id, auth_mode=auth_mode, token=token,
        ip_address=request.client.host if request.client else None,
    )


def uuid_from(value) -> 'uuid.UUID':
    import uuid
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
