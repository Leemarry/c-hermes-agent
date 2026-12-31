"""HTTP-only client to Kernel. Harness never imports Kernel code or connects to Kernel DB."""
from __future__ import annotations

from typing import Any

import httpx

from app.config import get_harness_settings


class KernelClientError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class KernelClient:
    def __init__(self, base_url: str | None = None, *, internal_token: str | None = None, timeout: float | None = None) -> None:
        settings = get_harness_settings()
        self.base_url = (base_url or settings.kernel_base_url).rstrip('/')
        self.internal_token = internal_token or settings.internal_service_token
        self.timeout = timeout or settings.request_timeout_seconds

    async def _request(self, method: str, path: str, *, token: str, json: dict[str, Any] | None = None,
                       internal: bool = False, params: dict[str, Any] | None = None) -> dict[str, Any]:
        headers = {'Authorization': f'Bearer {token}'}
        if internal:
            headers['X-Service-Token'] = self.internal_token
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.request(method, f'{self.base_url}{path}', headers=headers, json=json, params=params)
        except httpx.HTTPError as exc:
            raise KernelClientError(f'Kernel 服务连接失败：{type(exc).__name__}') from exc
        if resp.status_code >= 400:
            detail = ''
            try:
                detail = str(resp.json().get('detail') or '')
            except Exception:
                detail = resp.text[:200]
            raise KernelClientError(detail or f'Kernel HTTP {resp.status_code}', status_code=resp.status_code)
        return resp.json()

    async def me(self, token: str) -> dict[str, Any]:
        return await self._request('GET', '/api/v1/auth/me', token=token)

    async def search(
        self,
        token: str,
        query: str,
        *,
        limit: int = 8,
        drawer_id: str | None = None,
        model_source: str = 'kernel_default',
    ) -> dict[str, Any]:
        body: dict[str, Any] = {'query': query, 'limit': limit, 'model_source': model_source}
        if drawer_id:
            body['drawer_id'] = drawer_id
        return await self._request('POST', '/api/v1/internal/harness/search', token=token, json=body, internal=True)

    async def model_config(self, token: str) -> dict[str, Any]:
        return await self._request('GET', '/api/v1/internal/harness/model-config', token=token, internal=True)


def http_client_factory(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """Test helper allowing MockTransport injection without network."""
    return httpx.AsyncClient(transport=transport)
