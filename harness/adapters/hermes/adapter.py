"""HTTP-only Hermes execution engine adapter owned by Harness.

Implements the pluggable ``ExecutionEngineAdapter`` protocol:
- Dispatches full-capability turns (web_dm / collab_task / feishu / weixin) to the
  external open-source Hermes Agent runtime (``HERMES_AGENT_URL``) over HTTP +
  ``X-Service-Token`` + ``X-Token-Hash``.
- Preserves privacy-gated Feishu interactive reply card helpers for backward compatibility.
"""
from __future__ import annotations

from typing import Any, Protocol

import httpx

from app.config import get_harness_settings
from app.llm import answer_question


class ExecutionEngineAdapter(Protocol):
    async def check_capabilities(self) -> dict[str, bool]: ...

    async def execute_turn(
        self,
        *,
        tenant_id: str,
        context: dict[str, str],
        token_hash: str,
        prompt: str,
        reminder: bool = False,
    ) -> dict[str, Any]: ...

    async def fetch_artifact(
        self,
        *,
        tenant_id: str,
        mount_id: str,
        token_hash: str,
        rel_path: str,
    ) -> tuple[bytes, str]: ...


def build_feishu_reply_card(
    *,
    title: str,
    content: str,
    citations: list[dict[str, Any]] | None = None,
    privacy_blocked: bool = False,
) -> dict[str, Any]:
    elements: list[dict[str, Any]] = [
        {'tag': 'markdown', 'content': content.strip() or '已完成处理。'},
    ]
    if citations and not privacy_blocked:
        refs = '\n'.join(
            f"[{idx}] {c.get('title') or '未命名资料'}"
            for idx, c in enumerate(citations[:5], start=1)
        )
        elements.append({'tag': 'hr'})
        elements.append({'tag': 'markdown', 'content': f'**参考出处**\n{refs}'})
    return {
        'config': {'wide_screen_mode': True},
        'header': {
            'title': {'tag': 'plain_text', 'content': title[:80]},
            'template': 'orange' if privacy_blocked else 'blue',
        },
        'elements': elements,
    }


class HermesAdapter:
    """Real ExecutionEngineAdapter connecting thin Harness to the open-source Hermes Agent pool."""

    def __init__(
        self,
        kernel: Any = None,
        *,
        harness_key: str | None = None,
        hermes_url: str | None = None,
        internal_token: str | None = None,
        timeout: float = 180.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        settings = get_harness_settings()
        self.kernel = kernel
        self.harness_key = (harness_key or '').strip() or None
        self.hermes_url = (hermes_url if hermes_url is not None else settings.hermes_agent_url).strip().rstrip('/')
        self.internal_token = internal_token if internal_token is not None else settings.internal_service_token
        self.timeout = timeout
        self._http_client = http_client

    def _service_headers(self, token_hash: str | None = None) -> dict[str, str]:
        headers = {'X-Service-Token': self.internal_token}
        if token_hash:
            headers['X-Token-Hash'] = token_hash
        return headers

    async def check_capabilities(self) -> dict[str, bool]:
        """Probe whether the external open-source Hermes runtime passed its bwrap isolation probe."""
        if not self.hermes_url or len(self.internal_token) < 32:
            return {}
        try:
            if self._http_client is not None:
                resp = await self._http_client.get(
                    f'{self.hermes_url}/internal/capabilities',
                    headers=self._service_headers(),
                    timeout=3.0,
                )
            else:
                async with httpx.AsyncClient(timeout=3.0, trust_env=False, follow_redirects=False) as client:
                    resp = await client.get(
                        f'{self.hermes_url}/internal/capabilities',
                        headers=self._service_headers(),
                    )
            if resp.status_code != 200:
                return {}
            raw = resp.json().get('features')
            return {str(k): bool(v) for k, v in raw.items()} if isinstance(raw, dict) else {}
        except Exception:
            return {}

    async def execute_turn(
        self,
        *,
        tenant_id: str,
        context: dict[str, str],
        token_hash: str,
        prompt: str,
        reminder: bool = False,
        idempotency_key: str = '',
    ) -> dict[str, Any]:
        """Dispatch a real turn to the open-source Hermes Agent sandbox (/internal/turn)."""
        if not self.hermes_url:
            raise RuntimeError('未配置 HERMES_AGENT_URL，无法调度满血 Hermes 沙盒')
        if len(self.internal_token) < 32:
            raise RuntimeError('未配置有效的 INTERNAL_SERVICE_TOKEN')
        payload = {
            'tenant_id': str(tenant_id),
            'context': dict(context),
            'prompt': prompt,
            'key': idempotency_key or 'harness-turn',
            'reminder': bool(reminder),
        }
        if self._http_client is not None:
            resp = await self._http_client.post(
                f'{self.hermes_url}/internal/turn',
                headers=self._service_headers(token_hash),
                json=payload,
                timeout=self.timeout,
            )
        else:
            async with httpx.AsyncClient(timeout=self.timeout, trust_env=False, follow_redirects=False) as client:
                resp = await client.post(
                    f'{self.hermes_url}/internal/turn',
                    headers=self._service_headers(token_hash),
                    json=payload,
                )
        if resp.status_code == 403:
            raise PermissionError('Hermes 沙盒上下文授权校验未通过')
        if resp.status_code == 503:
            raise RuntimeError('Hermes 沙盒未通过安全隔离探针，当前不可用')
        if resp.status_code >= 400:
            raise RuntimeError(f'Hermes 沙盒执行失败 (HTTP {resp.status_code})')
        data = resp.json()
        content = str(data.get('content') or '').strip()
        if not content:
            raise RuntimeError('Hermes 沙盒未返回有效回复')
        artifacts = data.get('artifacts') if isinstance(data.get('artifacts'), list) else []
        return {
            'content': content,
            'artifacts': artifacts[:3],
            'engine': 'hermes',
        }

    async def fetch_artifact(
        self,
        *,
        tenant_id: str,
        mount_id: str,
        token_hash: str,
        rel_path: str,
    ) -> tuple[bytes, str]:
        """Download a validated workspace artifact (<=10 MiB) produced by a Hermes sandbox turn."""
        if not self.hermes_url:
            raise RuntimeError('未配置 HERMES_AGENT_URL')
        params = {'tenant_id': str(tenant_id), 'mount_id': str(mount_id), 'path': rel_path}
        if self._http_client is not None:
            resp = await self._http_client.get(
                f'{self.hermes_url}/internal/artifact',
                headers=self._service_headers(token_hash),
                params=params,
                timeout=30.0,
            )
        else:
            async with httpx.AsyncClient(timeout=30.0, trust_env=False, follow_redirects=False) as client:
                resp = await client.get(
                    f'{self.hermes_url}/internal/artifact',
                    headers=self._service_headers(token_hash),
                    params=params,
                )
        if resp.status_code != 200 or not resp.content:
            raise RuntimeError(f'拉取 Hermes 沙盒产物失败 (HTTP {resp.status_code})')
        mime = resp.headers.get('content-type', 'application/octet-stream').split(';', 1)[0].strip()
        return resp.content, mime

    async def handle_turn(
        self,
        *,
        user_token: str,
        prompt: str,
        drawer_id: str | None = None,
        title: str = '企业知识助手',
    ) -> dict[str, Any]:
        """Privacy-gated read-only card turn helper (kept for Feishu card & W12 compatibility)."""
        cleaned = (prompt or '').strip()
        if not cleaned:
            card = build_feishu_reply_card(title=title, content='请输入具体问题。')
            return {'content': '请输入具体问题。', 'citations': [], 'privacy_blocked': False, 'card': card}

        search_kwargs: dict[str, Any] = {'drawer_id': drawer_id, 'limit': 6, 'model_source': 'external'}
        if self.harness_key:
            search_kwargs['harness_key'] = self.harness_key
        search_res = await self.kernel.search(user_token, cleaned, **search_kwargs)
        if search_res.get('privacy_blocked'):
            reason = str(search_res.get('blocked_reason') or '当前空间受隐私策略保护，无法通过外部通道读取正文。')
            card = build_feishu_reply_card(title=title, content=reason, privacy_blocked=True)
            return {'content': reason, 'citations': [], 'privacy_blocked': True, 'card': card}

        result = await answer_question(
            kernel=self.kernel,
            token=user_token,
            prompt=cleaned,
            drawer_id=drawer_id,
        )
        content = str(result.get('content') or '')
        citations = list(result.get('citations') or [])
        card = build_feishu_reply_card(title=title, content=content, citations=citations)
        return {
            'content': content,
            'citations': citations,
            'privacy_blocked': False,
            'card': card,
        }


HermesAgentAdapter = HermesAdapter
