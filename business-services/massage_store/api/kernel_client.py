"""HTTP clients for the standalone massage_store service (Kernel REST only, no shared DB)."""
from __future__ import annotations

import uuid
from typing import Any

import httpx

from .config import get_business_settings


class KernelClientError(RuntimeError):
    def __init__(self, message: str, *, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


class KernelClient:
    """Thin async client for Kernel's internal business bridge."""

    def __init__(self, base_url: str | None = None, service_token: str | None = None):
        cfg = get_business_settings()
        self.base_url = (base_url or cfg.kernel_base_url).rstrip('/')
        self.service_token = service_token or cfg.internal_service_token

    async def _request(self, method: str, path: str, *, token: str, json: dict[str, Any] | None = None) -> dict[str, Any]:
        headers = {'X-Service-Token': self.service_token or '', 'Authorization': f'Bearer {token}'}
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.request(method, self.base_url + path, headers=headers, json=json)
        except httpx.HTTPError as exc:
            raise KernelClientError('Kernel 服务暂时不可用', status_code=502) from exc
        if resp.status_code >= 400:
            try:
                payload = resp.json()
                detail = payload.get('detail') if isinstance(payload, dict) else None
            except Exception:
                detail = None
            raise KernelClientError(str(detail or f'Kernel HTTP {resp.status_code}'), status_code=resp.status_code)
        try:
            return resp.json()
        except Exception as exc:
            raise KernelClientError('Kernel 返回了无效响应', status_code=502) from exc

    async def context(
        self,
        token: str,
        *,
        allowed_perms: list[str] | None = None,
        scope_key: str | None = None,
        action: str = '',
        target_type: str = 'business_service',
        drawer_id: uuid.UUID | None = None,
        target_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            'allowed_perms': list(allowed_perms or []),
            'scope_key': scope_key,
            'action': action,
            'target_type': target_type,
            'drawer_id': str(drawer_id) if drawer_id else None,
            'target_id': str(target_id) if target_id else None,
        }
        return await self._request('POST', '/api/v1/internal/biz/context', token=token, json=body)

    async def validate_user(self, token: str, user_id: uuid.UUID) -> None:
        await self._request('POST', '/api/v1/internal/biz/users/validate', token=token, json={'user_id': str(user_id)})

    async def validate_drawer(self, token: str, drawer_id: uuid.UUID) -> None:
        await self._request('POST', '/api/v1/internal/biz/drawers/validate', token=token, json={'drawer_id': str(drawer_id)})

    async def validate_assets(self, token: str, drawer_id: uuid.UUID, asset_ids: list[uuid.UUID]) -> list[str]:
        data = await self._request(
            'POST', '/api/v1/internal/biz/assets/validate', token=token,
            json={'drawer_id': str(drawer_id), 'asset_ids': [str(item) for item in asset_ids]},
        )
        return list(data.get('valid_ids') or [])

    async def provision_drawer(self, token: str, *, name: str, description: str = '') -> uuid.UUID:
        data = await self._request(
            'POST', '/api/v1/internal/biz/drawers/provision', token=token,
            json={'name': name, 'description': description},
        )
        return uuid.UUID(str(data['drawer_id']))

    async def audit(
        self,
        token: str,
        *,
        action: str,
        target_type: str,
        target_id: uuid.UUID | None = None,
        drawer_id: uuid.UUID | None = None,
        grant_id: uuid.UUID | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        await self._request(
            'POST', '/api/v1/internal/biz/audit', token=token,
            json={
                'action': action, 'target_type': target_type,
                'target_id': str(target_id) if target_id else None,
                'drawer_id': str(drawer_id) if drawer_id else None,
                'grant_id': str(grant_id) if grant_id else None,
                'detail': detail or {},
            },
        )

    async def publish_event(
        self,
        token: str,
        *,
        event_type: str,
        summary: str,
        recipient_user_ids: list[uuid.UUID] | None = None,
        drawer_id: uuid.UUID | None = None,
        context: dict[str, Any] | None = None,
        allow_feishu_dm: bool = False,
    ) -> str:
        data = await self._request(
            'POST', '/api/v1/internal/biz/events/publish', token=token,
            json={
                'event_type': event_type, 'summary': summary,
                'recipient_user_ids': [str(item) for item in (recipient_user_ids or [])],
                'drawer_id': str(drawer_id) if drawer_id else None,
                'context': context or {}, 'allow_feishu_dm': allow_feishu_dm,
            },
        )
        return str(data['event_id'])


class HarnessClient:
    """Thin client to the independent Harness service's read-only ask endpoint."""

    def __init__(self, base_url: str | None = None, ambient_token: str | None = None):
        cfg = get_business_settings()
        self.base_url = (base_url or cfg.harness_base_url).rstrip('/')
        self.ambient_token = ambient_token or ''

    async def ask(self, token: str, *, prompt: str, drawer_id: uuid.UUID | None = None) -> dict[str, Any]:
        use_token = token or self.ambient_token
        headers = {'Content-Type': 'application/json'}
        if use_token:
            headers['Authorization'] = f'Bearer {use_token}'
        body = {'prompt': prompt}
        if drawer_id is not None:
            body['drawer_id'] = str(drawer_id)
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(self.base_url + '/api/v1/chat/ask', headers=headers, json=body)
        except httpx.HTTPError as exc:
            raise KernelClientError('Harness 服务暂时不可用', status_code=502) from exc
        if resp.status_code >= 400:
            raise KernelClientError(f'Harness HTTP {resp.status_code}', status_code=resp.status_code)
        return resp.json()
