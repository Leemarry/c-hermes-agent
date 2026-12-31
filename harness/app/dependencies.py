"""Request-scoped dependencies shared by Harness HTTP routes."""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, Request, status

from app.kernel_client import KernelClient, KernelClientError


@dataclass(frozen=True)
class Caller:
    token: str
    user_id: str
    tenant_id: str


def require_token(authorization: str = Header(default='')) -> str:
    if not authorization.startswith('Bearer '):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='缺少 Bearer 凭证')
    token = authorization[7:].strip()
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='缺少 Bearer 凭证')
    return token


async def get_caller(request: Request, token: str = Depends(require_token)) -> Caller:
    kernel: KernelClient = request.app.state.kernel
    try:
        me = await kernel.me(token)
    except KernelClientError as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc
    return Caller(
        token=token,
        user_id=str(me.get('id')),
        tenant_id=str(me.get('tenant_id') or me.get('tenant') or ''),
    )
