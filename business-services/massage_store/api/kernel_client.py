"""HTTP-only clients for Kernel and Harness. Business service owns only its own database."""
from __future__ import annotations

import uuid
from typing import Any

import httpx

from .config import get_business_settings


class KernelClientError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class KernelClient:
    def __init__(self, *, base_url: str | None = None, internal_token: str | None = None, timeout: float | None = None,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        settings = get_business_settings()
        self.base_url = (base_url or settings.kernel_base_url).rstrip('/')
        self.internal_token = internal_token or settings.internal_service_token
        self.timeout = timeout or settings.request_timeout_seconds
        self.transport = transport

    async def _request(self, method: str, path: str, *, token: str, json: dict[str, Any] | None = None,
                       internal: bool = True) -> dict[str, Any]:
        headers = {'Authorization': f'Bearer {token}'}
        if internal:
            headers['X-Service-Token'] = self.internal_token
        async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as client:
            resp = await client.request(method, f'{self.base_url}{path}', headers=headers, json=json)
        if resp.status_code >= 400:
            try:
                detail = resp.json().get('detail')
            except Exception:
                detail = resp.text[:200]
            raise KernelClientError(str(detail or f'Kernel HTTP {resp.status_code}'), status_code=resp.status_code)
        return resp.json()

    async def me(self, token: str) -> dict[str, Any]:
        return await self._request('GET', '/api/v1/auth/me', token=token, internal=False)

    async def authorize(self, token: str, *, allowed_perms: list[str], scope_key: str | None,
                        action: str, target_type: str = 'biz:massage_store',
                        drawer_id: uuid.UUID | None = None, target_id: uuid.UUID | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {
            'allowed_perms': list(allowed_perms), 'scope_key': scope_key,
            'action': action, 'target_type': target_type,
        }
        if drawer_id:
            body['drawer_id'] = str(drawer_id)
        if target_id:
            body['target_id'] = str(target_id)
        return await self._request('POST', '/api/v1/internal/biz/authorize', token=token, json=body)

    async def accessible_drawer_ids(self, token: str) -> set[uuid.UUID]:
        data = await self._request('POST', '/api/v1/internal/biz/accessible-drawers', token=token, json={})
        return {uuid.UUID(item) for item in data.get('drawer_ids') or []}

    async def validate_user(self, token: str, user_id: uuid.UUID) -> bool:
        await self._request('POST', '/api/v1/internal/biz/users/validate', token=token, json={'user_id': str(user_id)})
        return True

    async def validate_drawer(self, token: str, drawer_id: uuid.UUID) -> bool:
        await self._request('POST', '/api/v1/internal/biz/drawers/validate', token=token, json={'drawer_id': str(drawer_id)})
        return True

    async def validate_assets(self, token: str, drawer_id: uuid.UUID, asset_ids: list[uuid.UUID]) -> list[str]:
        data = await self._request('POST', '/api/v1/internal/biz/assets/validate', token=token, json={
            'drawer_id': str(drawer_id), 'asset_ids': [str(item) for item in asset_ids],
        })
        return list(data.get('valid_ids') or [])

    async def provision_drawer(self, token: str, *, name: str, description: str) -> uuid.UUID:
        data = await self._request('POST', '/api/v1/internal/biz/drawers/provision', token=token, json={
            'name': name, 'description': description,
        })
        return uuid.UUID(data['drawer_id'])

    async def audit(self, token: str, *, action: str, target_type: str, target_id: uuid.UUID | None,
                    drawer_id: uuid.UUID | None, grant_id: uuid.UUID | None, detail: dict[str, Any]) -> None:
        await self._request('POST', '/api/v1/internal/biz/audit', token=token, json={
            'action': action, 'target_type': target_type,
            'target_id': str(target_id) if target_id else None,
            'drawer_id': str(drawer_id) if drawer_id else None,
            'grant_id': str(grant_id) if grant_id else None,
            'detail': detail,
        })

    async def publish_event(self, token: str, *, event_type: str, summary: str,
                            recipient_user_ids: list[uuid.UUID], drawer_id: uuid.UUID | None,
                            context: dict[str, Any], allow_feishu_dm: bool = False) -> dict[str, Any]:
        return await self._request('POST', '/api/v1/internal/biz/events/publish', token=token, json={
            'event_type': event_type, 'summary': summary,
            'recipient_user_ids': [str(item) for item in recipient_user_ids],
            'drawer_id': str(drawer_id) if drawer_id else None,
            'context': context, 'allow_feishu_dm': allow_feishu_dm,
        })


class HarnessClient:
    def __init__(self, *, base_url: str | None = None, timeout: float | None = None,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        settings = get_business_settings()
        self.base_url = (base_url or settings.harness_base_url).rstrip('/')
        self.timeout = timeout or settings.request_timeout_seconds
        self.transport = transport

    async def ask(self, token: str, *, prompt: str, drawer_id: uuid.UUID | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {'prompt': prompt}
        if drawer_id:
            body['drawer_id'] = str(drawer_id)
        async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as client:
            resp = await client.post(f'{self.base_url}/api/v1/chat/ask', headers={'Authorization': f'Bearer {token}'}, json=body)
        if resp.status_code >= 400:
            raise KernelClientError(f'Harness HTTP {resp.status_code}', status_code=resp.status_code)
        return resp.json()
