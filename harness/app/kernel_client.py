"""HTTP-only client to Kernel. Harness never imports Kernel code or connects to Kernel DB."""
from __future__ import annotations

import json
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
                       internal: bool = False, params: dict[str, Any] | None = None,
                       headers: dict[str, str] | None = None) -> dict[str, Any]:
        request_headers = {'Authorization': f'Bearer {token}'}
        if internal:
            request_headers['X-Service-Token'] = self.internal_token
        if headers:
            request_headers.update(headers)
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.request(method, f'{self.base_url}{path}', headers=request_headers, json=json, params=params)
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

    async def list_drawers(self, token: str) -> dict[str, Any]:
        """List drawers visible to the caller with their real-time capabilities (used for ACL checks)."""
        return await self._request('GET', '/api/v1/drawers', token=token)

    @staticmethod
    def _act_as_headers(
        act_as_user_id: str | None,
        headers: dict[str, str] | None = None,
        *,
        internal: bool = False,
    ) -> tuple[dict[str, str] | None, bool]:
        merged = dict(headers) if headers else {}
        clean = (act_as_user_id or '').strip()
        if clean:
            merged['X-Act-As-User-Id'] = clean
            internal = True
        return (merged or None), internal

    async def search(
        self,
        token: str,
        query: str,
        *,
        limit: int = 8,
        drawer_id: str | None = None,
        model_source: str = 'kernel_default',
        fallback_recent: bool = False,
        harness_key: str | None = None,
        act_as_user_id: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {'query': query, 'limit': limit, 'model_source': model_source}
        if drawer_id:
            body['drawer_id'] = drawer_id
        if fallback_recent:
            body['fallback_recent'] = True
        base_headers = {'X-Harness-Key': harness_key} if harness_key else None
        extra_headers, use_internal = self._act_as_headers(act_as_user_id, base_headers, internal=True)
        return await self._request(
            'POST',
            '/api/v1/internal/harness/search',
            token=token,
            json=body,
            internal=use_internal,
            headers=extra_headers,
        )

    async def model_config(self, token: str) -> dict[str, Any]:
        return await self._request('GET', '/api/v1/internal/harness/model-config', token=token, internal=True)

    async def validate_refs(
        self,
        token: str,
        refs: list[dict[str, Any]],
        *,
        model_source: str = 'kernel_default',
        harness_key: str | None = None,
        act_as_user_id: str | None = None,
    ) -> dict[str, Any]:
        base_headers = {'X-Harness-Key': harness_key} if harness_key else None
        extra_headers, use_internal = self._act_as_headers(act_as_user_id, base_headers, internal=True)
        return await self._request(
            'POST',
            '/api/v1/internal/harness/validate-refs',
            token=token,
            json={'refs': list(refs or []), 'model_source': model_source},
            internal=use_internal,
            headers=extra_headers,
        )

    async def mount_context(
        self,
        token: str,
        *,
        mount_id: str | None = None,
        drawer_id: str | None = None,
        act_as_user_id: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if mount_id:
            body['mount_id'] = mount_id
        if drawer_id:
            body['drawer_id'] = drawer_id
        extra_headers, use_internal = self._act_as_headers(act_as_user_id, internal=True)
        return await self._request(
            'POST', '/api/v1/internal/harness/mount-context', token=token, json=body, internal=use_internal, headers=extra_headers
        )

    async def tool_list_catalog(
        self,
        token: str,
        *,
        drawer_id: str | None = None,
        query: str | None = None,
        limit: int = 30,
        model_source: str = 'kernel_default',
        act_as_user_id: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {'limit': limit, 'model_source': model_source}
        if drawer_id:
            body['drawer_id'] = drawer_id
        if query:
            body['query'] = query
        extra_headers, use_internal = self._act_as_headers(act_as_user_id, internal=True)
        return await self._request('POST', '/api/v1/internal/harness/tools/list_catalog', token=token, json=body, internal=use_internal, headers=extra_headers)

    async def tool_search_hybrid(
        self,
        token: str,
        query: str,
        *,
        drawer_id: str | None = None,
        limit: int = 12,
        model_source: str = 'kernel_default',
        act_as_user_id: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {'query': query, 'limit': limit, 'model_source': model_source}
        if drawer_id:
            body['drawer_id'] = drawer_id
        extra_headers, use_internal = self._act_as_headers(act_as_user_id, internal=True)
        return await self._request('POST', '/api/v1/internal/harness/tools/search_hybrid', token=token, json=body, internal=use_internal, headers=extra_headers)

    async def tool_search_exact(
        self,
        token: str,
        pattern: str,
        *,
        is_regex: bool = False,
        drawer_id: str | None = None,
        limit: int = 20,
        model_source: str = 'kernel_default',
        act_as_user_id: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {'pattern': pattern, 'is_regex': is_regex, 'limit': limit, 'model_source': model_source}
        if drawer_id:
            body['drawer_id'] = drawer_id
        extra_headers, use_internal = self._act_as_headers(act_as_user_id, internal=True)
        return await self._request('POST', '/api/v1/internal/harness/tools/search_exact', token=token, json=body, internal=use_internal, headers=extra_headers)

    async def tool_get_asset_outline(
        self,
        token: str,
        asset_id: str,
        *,
        model_source: str = 'kernel_default',
        act_as_user_id: str | None = None,
    ) -> dict[str, Any]:
        extra_headers, use_internal = self._act_as_headers(act_as_user_id, internal=True)
        return await self._request(
            'POST',
            '/api/v1/internal/harness/tools/get_asset_outline',
            token=token,
            json={'asset_id': asset_id, 'model_source': model_source},
            internal=use_internal,
            headers=extra_headers,
        )

    async def tool_read_asset_slice(
        self,
        token: str,
        asset_id: str,
        *,
        chunk_start: int = 0,
        chunk_end: int = 2,
        line_start: int | None = None,
        line_end: int | None = None,
        model_source: str = 'kernel_default',
        act_as_user_id: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            'asset_id': asset_id,
            'chunk_start': chunk_start,
            'chunk_end': chunk_end,
            'model_source': model_source,
        }
        if line_start is not None:
            body['line_start'] = line_start
        if line_end is not None:
            body['line_end'] = line_end
        extra_headers, use_internal = self._act_as_headers(act_as_user_id, internal=True)
        return await self._request('POST', '/api/v1/internal/harness/tools/read_asset_slice', token=token, json=body, internal=use_internal, headers=extra_headers)

    # --- Collaboration endpoints (frozen contract: 01-contracts-spec.md) ---

    async def get_collab_goal_graph(
        self, token: str, drawer_id: str, goal_id: str, *, act_as_user_id: str | None = None
    ) -> dict[str, Any]:
        headers, use_internal = self._act_as_headers(act_as_user_id, internal=False)
        path = f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/graph'
        return await self._request('GET', path, token=token, internal=use_internal, headers=headers)

    async def create_proposal(self, token: str, drawer_id: str, *, payload: dict[str, Any],
                              idempotency_key: str) -> dict[str, Any]:
        body = dict(payload)
        body.setdefault('idempotency_key', idempotency_key)
        path = f'/api/v1/drawers/{drawer_id}/collab/proposals'
        return await self._request('POST', path, token=token, json=body,
                                   headers={'Idempotency-Key': idempotency_key})

    async def list_proposals(self, token: str, drawer_id: str, *, goal_id: str | None = None,
                             status: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {}
        if goal_id:
            params['goal_id'] = goal_id
        if status:
            params['status'] = status
        path = f'/api/v1/drawers/{drawer_id}/collab/proposals'
        payload = await self._request('GET', path, token=token, params=params or None)
        if isinstance(payload, list):
            return payload
        if isinstance(payload, dict):
            items = payload.get('items') or payload.get('proposals') or []
            return list(items) if isinstance(items, list) else []
        return []

    async def decide_proposal(self, token: str, drawer_id: str, proposal_id: str, *, action: str,
                              counter_note: str | None = None,
                              idempotency_key: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {'action': action}
        if counter_note is not None:
            body['counter_note'] = counter_note
        headers = {'Idempotency-Key': idempotency_key} if idempotency_key else None
        path = f'/api/v1/drawers/{drawer_id}/collab/proposals/{proposal_id}/decide'
        return await self._request('POST', path, token=token, json=body, headers=headers)

    async def post_chat_message(self, token: str, drawer_id: str, *, msg_type: str, content_text: str,
                                payload_json: dict[str, Any] | None = None,
                                reply_to_message_id: str | None = None,
                                idempotency_key: str | None = None,
                                act_as_user_id: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {
            'msg_type': msg_type,
            'content_text': content_text,
            'payload_json': dict(payload_json or {}),
            # Harness writes progress/artifact cards as agent messages; Kernel allows this only with a valid service token.
            'sender_type': 'agent',
        }
        if reply_to_message_id:
            body['reply_to_message_id'] = reply_to_message_id
        base_headers = {'Idempotency-Key': idempotency_key} if idempotency_key else None
        headers, use_internal = self._act_as_headers(act_as_user_id, base_headers, internal=True)
        path = f'/api/v1/drawers/{drawer_id}/chat/messages'
        return await self._request('POST', path, token=token, json=body, headers=headers, internal=use_internal)

    async def list_authorized_tools(
        self, token: str, drawer_id: str, *, act_as_user_id: str | None = None
    ) -> dict[str, Any]:
        """Fetch real ACL/privacy/delegation-filtered tools callable on a collab drawer."""
        headers, use_internal = self._act_as_headers(act_as_user_id, internal=False)
        path = f'/api/v1/drawers/{drawer_id}/collab/tools'
        return await self._request('GET', path, token=token, internal=use_internal, headers=headers)

    async def list_authorized_external_mcp_tools(
        self,
        token: str,
        *,
        mount_id: str | None = None,
        drawer_id: str | None = None,
        act_as_user_id: str | None = None,
    ) -> dict[str, Any]:
        """Fetch grant-pruned external MCP tools for the effective user/mount with Harness-side defense-in-depth pruning."""
        from app.mcp_governance import prune_external_tools_by_delegation

        body: dict[str, Any] = {}
        if mount_id:
            body['mount_id'] = mount_id
        if drawer_id:
            body['drawer_id'] = drawer_id
        headers, _ = self._act_as_headers(act_as_user_id, internal=True)
        resp = await self._request(
            'POST', '/api/v1/internal/harness/tools/authorized-mcp',
            token=token, json=body, internal=True, headers=headers,
        )
        if isinstance(resp, dict) and isinstance(resp.get('tools'), list):
            pruned = prune_external_tools_by_delegation(
                resp['tools'],
                granted_scopes=resp.get('granted_scopes') if isinstance(resp.get('granted_scopes'), list) else ['mcp:external:call'],
                allowed_server_ids=resp.get('allowed_server_ids') if isinstance(resp.get('allowed_server_ids'), list) else None,
                privacy_mode=str(resp.get('privacy_mode') or 'cloud_allowed'),
            )
            resp = {
                **resp,
                'tools': pruned['tools'],
                'pruned_count': int(resp.get('pruned_count') or 0) + int(pruned['pruned_count']),
                'privacy_blocked': bool(resp.get('privacy_blocked') or pruned['privacy_blocked']),
            }
        return resp

    async def execute_action_gate(self, token: str, drawer_id: str, *, gate_id: str, action_type: str,
                                  title: str, summary: str, target_label: str, message: str = '',
                                  recipient_user_ids: list[str] | None = None,
                                  report_asset_id: str | None = None,
                                  run_id: str | None = None,
                                  idempotency_key: str | None = None) -> dict[str, Any]:
        """Execute a human-confirmed high-risk external action through Kernel (audited)."""
        body: dict[str, Any] = {
            'gate_id': gate_id,
            'action_type': action_type,
            'title': title,
            'summary': summary,
            'target_label': target_label,
            'message': message,
            'recipient_user_ids': list(recipient_user_ids or []),
            'report_asset_id': report_asset_id,
            'run_id': run_id,
        }
        headers = {'Idempotency-Key': idempotency_key} if idempotency_key else None
        path = f'/api/v1/drawers/{drawer_id}/collab/action-gates/execute'
        return await self._request('POST', path, token=token, json=body, headers=headers, internal=True)

    async def upload_asset(self, token: str, drawer_id: str, *, filename: str, content: bytes,
                           mime_type: str = 'application/octet-stream',
                           commit_message: str = '上传文件', tags: list[str] | None = None,
                           idempotency_key: str | None = None,
                           act_as_user_id: str | None = None) -> dict[str, Any]:
        """Upload an asset through Kernel's existing ACL-checked asset API (never bypasses ACL)."""
        headers = {'Authorization': f'Bearer {token}'}
        if idempotency_key:
            headers['Idempotency-Key'] = idempotency_key
        clean_act_as = (act_as_user_id or '').strip()
        if clean_act_as:
            headers['X-Service-Token'] = self.internal_token
            headers['X-Act-As-User-Id'] = clean_act_as
        data = {
            'commit_message': commit_message,
            'tags_json': json.dumps(list(tags or []), ensure_ascii=False),
        }
        files = {'file': (filename, content, mime_type)}
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(
                    f'{self.base_url}/api/v1/drawers/{drawer_id}/assets',
                    headers=headers, data=data, files=files,
                )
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

    async def submit_task_deliverable(
        self,
        token: str,
        drawer_id: str,
        task_id: str,
        *,
        deliverable_note: str,
        deliverable_asset_id: str | None = None,
        deliverable_link: str | None = None,
        keep_status: bool = False,
        act_as_user_id: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            'deliverable_note': deliverable_note,
            'deliverable_asset_id': deliverable_asset_id,
            'deliverable_link': deliverable_link,
            'keep_status': keep_status,
        }
        headers, use_internal = self._act_as_headers(act_as_user_id, internal=True)
        path = f'/api/v1/drawers/{drawer_id}/collab/tasks/{task_id}/submit-deliverable'
        return await self._request('POST', path, token=token, json=body, internal=use_internal, headers=headers)

    async def update_task_progress(
        self, token: str, drawer_id: str, task_id: str, *, progress_note: str,
        act_as_user_id: str | None = None,
    ) -> dict[str, Any]:
        headers, use_internal = self._act_as_headers(act_as_user_id, internal=True)
        path = f'/api/v1/drawers/{drawer_id}/collab/tasks/{task_id}'
        return await self._request(
            'PATCH', path, token=token, json={'progress_note': progress_note[:500]}, internal=use_internal, headers=headers
        )

    async def _internal_post(self, path: str, *, json: dict[str, Any]) -> dict[str, Any]:
        headers = {'X-Service-Token': self.internal_token}
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(f'{self.base_url}{path}', headers=headers, json=json)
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

    async def verify_desktop_device(self, *, device_token: str) -> dict[str, Any]:
        return await self._internal_post(
            '/api/v1/internal/harness/desktop/verify-device',
            json={'device_token': device_token},
        )

    async def record_desktop_bridge_audit(
        self,
        *,
        device_id: str,
        user_id: str,
        tool_name: str,
        decision: str,
        result: str = 'success',
        target_path: str = '',
        command_summary: str = '',
        working_dir_label: str = '',
        approval_confirmed: bool = False,
        triggered_by_user_id: str | None = None,
    ) -> dict[str, Any]:
        return await self._internal_post(
            '/api/v1/internal/harness/desktop/audit',
            json={
                'device_id': device_id,
                'user_id': user_id,
                'tool_name': tool_name,
                'decision': decision,
                'result': result,
                'target_path': target_path[:512],
                'command_summary': command_summary[:256],
                'working_dir_label': working_dir_label[:255],
                'approval_confirmed': bool(approval_confirmed),
                'triggered_by_user_id': triggered_by_user_id or user_id,
            },
        )


def http_client_factory(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """Test helper allowing MockTransport injection without network."""
    return httpx.AsyncClient(transport=transport)
