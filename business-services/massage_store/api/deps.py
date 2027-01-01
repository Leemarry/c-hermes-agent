"""Request dependencies for the standalone massage_store business service."""
from __future__ import annotations

from fastapi import Depends, Header, HTTPException, status

from .kernel_client import KernelClient
from .principal import AuthPrincipal


def get_kernel_client() -> KernelClient:
    """Default factory kept as a dependency for test/host injection."""
    from . import service

    return service._kc()


async def get_current_principal(
    authorization: str | None = Header(default=None),
    client: KernelClient = Depends(get_kernel_client),
) -> AuthPrincipal:
    """Extract the caller's user bearer token; Kernel /internal/biz/context validates it once per request."""
    if not authorization or not authorization.lower().startswith('bearer '):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='缺少用户凭证')
    token = authorization[7:].strip()
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='缺少用户凭证')
    return AuthPrincipal(token=token)
