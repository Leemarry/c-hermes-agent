"""Minimal behavior locks for Round 2 Wave B (W12 — Harness 8 migrated services, internal API, Hermes adapter & BYO)."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import httpx

from adapters.hermes import HermesAdapter, build_feishu_reply_card
from app.config import get_harness_settings
from app.main import create_app
from app.runtime_services import MIGRATED_RUNTIME_MODULES
from app.runtime_services import (
    ai_client,
    ask_service,
    assistant_jobs,
    digest,
    prompt_registry,
    push_throttle,
    runtime_layers,
    steward_runtime,
)
from app.store import MemoryChatStore


class _FakeKernelForW12:
    def __init__(self, *, privacy_blocked: bool = False) -> None:
        self.privacy_blocked = privacy_blocked
        self.calls: list[dict] = []

    async def me(self, token: str):
        return {'id': 'u-w12', 'tenant_id': 't-w12'}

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
    ):
        self.calls.append(
            {
                'query': query,
                'drawer_id': drawer_id,
                'model_source': model_source,
                'harness_key': harness_key,
            }
        )
        if self.privacy_blocked:
            return {
                'query': query,
                'total': 0,
                'hits': [],
                'privacy_blocked': True,
                'blocked_reason': '当前空间仅允许内网私有模型读取',
            }
        return {
            'query': query,
            'total': 1,
            'hits': [
                {
                    'asset_id': 'asset-1',
                    'drawer_id': drawer_id or 'drawer-1',
                    'title': 'Q2经营简报',
                    'excerpt': '华东区 3 月复购率达 42%，Q2 预算 36 万元。',
                }
            ],
            'privacy_blocked': False,
        }

    async def model_config(self, token: str):
        return {'configured': False}


async def test_w12_1_eight_migrated_services_and_internal_runtime_routes(tmp_path: Path, monkeypatch):
    # Verify all 8 migrated modules are present and functional independently of Kernel
    assert len(MIGRATED_RUNTIME_MODULES) == 8
    assert 'quick_ask' in prompt_registry.PROMPT_SPECS
    assert '硬性约束' in prompt_registry.compose_prompt('quick_ask')
    assert len(ask_service.dedupe_hits([{'asset_id': 'a1', 'title': 't'}, {'asset_id': 'a1', 'title': 't'}])) == 1
    assert digest.validate_cron('30 9 * * 1-5') is True
    assert digest.validate_cron('bad cron') is False
    nxt = assistant_jobs.next_trigger('0 10 * * *', 'Asia/Shanghai', datetime(2027, 1, 1, 1, 0, tzinfo=timezone.utc))
    assert nxt > datetime(2027, 1, 1, 1, 0, tzinfo=timezone.utc)
    assert push_throttle.is_in_quiet_hours({'enabled': True, 'start': '22:00', 'end': '08:00'}, datetime(2027, 1, 1, 15, 0, tzinfo=timezone.utc)) is True
    assert len(push_throttle.compute_fingerprint('t', 'e', 's')) == 32
    state_store = runtime_layers.LocalDirStateStore(tmp_path)
    ensured = state_store.ensure('tenant_1', 'mount_1')
    assert ensured.is_dir()

    # Verify ai_client & steward_runtime via mock httpx transport
    def mock_llm(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith('/embeddings'):
            return httpx.Response(200, json={'data': [{'index': 0, 'embedding': [0.5, 0.5]}]})
        return httpx.Response(
            200,
            json={
                'choices': [{'message': {'content': 'Harness LLM OK'}, 'finish_reason': 'stop'}],
                'usage': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_llm)) as mock_http:
        res = await ai_client.complete_chat(
            base_url='https://mock.llm/v1',
            api_key='k',
            model_id='m1',
            messages=[{'role': 'user', 'content': 'hi'}],
            http_client=mock_http,
        )
        assert res['content'] == 'Harness LLM OK'
        vecs = await ai_client.create_embeddings(
            base_url='https://mock.llm/v1',
            api_key='k',
            model_id='e1',
            texts=['hello'],
            http_client=mock_http,
        )
        assert vecs == [[0.5, 0.5]]
        rt_reply = await steward_runtime.call_runtime_model(
            steward_runtime.RuntimeModelConfig(base_url='https://mock.llm/v1', api_key='k', model_id='m1'),
            messages=[{'role': 'user', 'content': 'hi'}],
            http_client=mock_http,
        )
        assert rt_reply.content == 'Harness LLM OK'

    # Verify /api/harness/internal/* requires X-Service-Token (Fail-Closed 403)
    app = create_app(store=MemoryChatStore(), kernel=_FakeKernelForW12())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        denied = await client.get('/api/harness/internal/capabilities')
        assert denied.status_code == 403

        tok = get_harness_settings().internal_service_token
        ok = await client.get('/api/harness/internal/capabilities', headers={'X-Service-Token': tok})
        assert ok.status_code == 200
        assert ok.json()['count'] == 8


async def test_w12_2_byo_endpoint_forces_external_and_hermes_adapter_formats_cards():
    kernel = _FakeKernelForW12()
    app = create_app(store=MemoryChatStore(), kernel=kernel)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        resp = await client.post(
            '/api/v1/byo/chat/completions',
            headers={'Authorization': 'Bearer user-tok', 'X-Harness-Key': 'hrn_byo_demo'},
            json={
                'model': 'byo-gpt',
                'drawer_id': 'drawer-1',
                'messages': [{'role': 'user', 'content': 'Q2预算是多少？'}],
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data['object'] == 'chat.completion'
        assert data['model_source'] == 'external'
        assert data['privacy_blocked'] is False
        assert '36 万元' in data['choices'][0]['message']['content']
        assert kernel.calls[-1]['model_source'] == 'external'
        assert kernel.calls[-1]['harness_key'] == 'hrn_byo_demo'

    # Hermes independent adapter: normal turn + privacy-blocked card
    adapter = HermesAdapter(kernel=kernel, harness_key='hrn_hermes_demo')
    turn = await adapter.handle_turn(user_token='user-tok', prompt='Q2预算', drawer_id='drawer-1')
    assert turn['privacy_blocked'] is False
    assert turn['card']['header']['template'] == 'blue'
    assert turn['citations']

    blocked_adapter = HermesAdapter(kernel=_FakeKernelForW12(privacy_blocked=True))
    blocked_turn = await blocked_adapter.handle_turn(user_token='user-tok', prompt='机密', drawer_id='drawer-local')
    assert blocked_turn['privacy_blocked'] is True
    assert blocked_turn['citations'] == []
    assert blocked_turn['card']['header']['template'] == 'orange'
    card = build_feishu_reply_card(title='测试', content='已拦截', privacy_blocked=True)
    assert card['header']['template'] == 'orange'


async def test_w12_3_internal_raw_proxy_enforces_service_token_and_proxies_both_protocols(monkeypatch):
    seen_urls: list[str] = []

    class _FakeResp:
        status_code = 200

        def __init__(self, url: str) -> None:
            self._url = url

        def json(self) -> dict:
            if self._url.endswith('/responses'):
                return {'output': [{'type': 'message', 'content': 'resp-ok'}]}
            return {'choices': [{'message': {'role': 'assistant', 'content': 'chat-ok'}}]}

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url: str, headers=None, json=None):
            seen_urls.append(url)
            return _FakeResp(url)

    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', _FakeAsyncClient)

    app = create_app(store=MemoryChatStore(), kernel=_FakeKernelForW12())
    async with real_async_client(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        denied = await client.post(
            '/api/harness/internal/llm/raw-proxy',
            json={'base_url': 'https://mock.llm/v1', 'api_protocol': 'openai_chat', 'payload': {}},
        )
        assert denied.status_code == 403

        tok = get_harness_settings().internal_service_token
        r_chat = await client.post(
            '/api/harness/internal/llm/raw-proxy',
            headers={'X-Service-Token': tok},
            json={'base_url': 'https://mock.llm/v1', 'api_key': 'k', 'api_protocol': 'openai_chat', 'payload': {'model': 'm1'}},
        )
        assert r_chat.status_code == 200, r_chat.text
        assert r_chat.json()['choices'][0]['message']['content'] == 'chat-ok'

        r_resp = await client.post(
            '/api/harness/internal/llm/raw-proxy',
            headers={'X-Service-Token': tok},
            json={'base_url': 'https://mock.llm/v1', 'api_key': 'k', 'api_protocol': 'openai_responses', 'payload': {'model': 'm1'}},
        )
        assert r_resp.status_code == 200, r_resp.text
        assert r_resp.json()['output'][0]['content'] == 'resp-ok'

    assert seen_urls == ['https://mock.llm/v1/chat/completions', 'https://mock.llm/v1/responses']
