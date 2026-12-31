from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app.kernel_client import KernelClientError
from app.main import create_app
from app.store import MemoryChatStore


class FakeKernel:
    def __init__(self, *, fail: bool = False):
        self.fail = fail
        self.searches: list[tuple[str, str]] = []

    async def me(self, token: str):
        if self.fail or token == 'bad':
            raise KernelClientError('未登录', status_code=401)
        return {'id': 'user-1', 'tenant_id': 'tenant-1'}

    async def search(self, token: str, query: str, *, limit: int = 8, drawer_id: str | None = None):
        self.searches.append((token, query))
        return {
            'query': query,
            'expanded_terms': ['门店'],
            'hits': [{'asset_id': 'a1', 'title': '设备手册', 'snippet': '每月检查一次电源线', 'drawer_id': 'd1'}],
        }

    async def model_config(self, token: str):
        return {'configured': False}


def _client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test')


async def test_healthz_and_chat_quick_ask_persists_session():
    store = MemoryChatStore()
    kernel = FakeKernel()
    app = create_app(store=store, kernel=kernel)
    async with _client(app) as client:
        health = await client.get('/healthz')
        assert health.status_code == 200
        assert health.json()['service'] == 'harness'

        page = await client.get('/chat')
        assert page.status_code == 200
        assert 'Harness 对话' in page.text

        resp = await client.post('/api/v1/chat/ask', headers={'Authorization': 'Bearer good'},
                                 json={'prompt': '设备多久检查一次？'})
        assert resp.status_code == 200
        body = resp.json()
        assert body['session_id']
        assert '每月检查一次电源线' in body['content']
        assert body['citations'][0]['asset_id'] == 'a1'
        assert kernel.searches == [('good', '设备多久检查一次？')]

        sessions = await client.get('/api/v1/chat/sessions', headers={'Authorization': 'Bearer good'})
        assert len(sessions.json()['sessions']) == 1
        sid = body['session_id']
        messages = await client.get(f'/api/v1/chat/sessions/{sid}/messages', headers={'Authorization': 'Bearer good'})
        assert [m['role'] for m in messages.json()['messages']] == ['user', 'assistant']

        deleted = await client.delete(f'/api/v1/chat/sessions/{sid}', headers={'Authorization': 'Bearer good'})
        assert deleted.status_code == 200
        again = await client.get(f'/api/v1/chat/sessions/{sid}/messages', headers={'Authorization': 'Bearer good'})
        assert again.status_code == 404


async def test_chat_requires_kernel_identity_and_does_not_bypass_privacy_search():
    app = create_app(store=MemoryChatStore(), kernel=FakeKernel(fail=True))
    async with _client(app) as client:
        resp = await client.post('/api/v1/chat/ask', headers={'Authorization': 'Bearer bad'}, json={'prompt': 'hi'})
        assert resp.status_code == 401
        missing = await client.get('/api/v1/chat/sessions')
        assert missing.status_code == 401


def test_chat_completions_url_normalizes_openai_compatible_bases():
    from app.llm import chat_completions_url

    assert chat_completions_url('https://ai.muxllm.com/v1') == 'https://ai.muxllm.com/v1/chat/completions'
    assert chat_completions_url('https://api.example.com') == 'https://api.example.com/v1/chat/completions'
    assert chat_completions_url('https://api.example.com/v1/chat/completions/') == 'https://api.example.com/v1/chat/completions'
    assert chat_completions_url('https://ark.example.com/api/v3') == 'https://ark.example.com/api/v3/chat/completions'


class ConfiguredKernel(FakeKernel):
    def __init__(self, *, configured: bool = True):
        super().__init__()
        self.configured = configured

    async def model_config(self, token: str):
        if not self.configured:
            return {'configured': False}
        return {
            'configured': True,
            'base_url': 'https://model.example/v1',
            'api_key': 'test-key',
            'model_id': 'test-model',
            'api_protocol': 'openai_chat',
        }


async def test_ask_uses_configured_model_and_reports_model_metadata(monkeypatch):
    import httpx as httpx_module

    calls: list[dict] = []

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            calls.append({'url': url, 'headers': headers, 'json': json})
            return httpx_module.Response(
                200,
                json={'choices': [{'message': {'role': 'assistant', 'content': '每月检查一次电源线 [1]'}}]},
            )

    monkeypatch.setattr('app.llm._http_client', lambda timeout: FakeAsyncClient())
    app = create_app(store=MemoryChatStore(), kernel=ConfiguredKernel())
    async with _client(app) as client:
        resp = await client.post('/api/v1/chat/ask', headers={'Authorization': 'Bearer good'}, json={'prompt': '设备多久检查一次？'})
    assert resp.status_code == 200
    body = resp.json()
    assert body['content'] == '每月检查一次电源线 [1]'
    assert body['model_used'] == 'test-model'
    assert body['model_error'] is None
    assert calls[0]['url'] == 'https://model.example/v1/chat/completions'
    assert calls[0]['headers']['Authorization'] == 'Bearer test-key'
    assert calls[0]['json']['model'] == 'test-model'


async def test_ask_falls_back_to_search_summary_when_model_fails(monkeypatch):
    import httpx as httpx_module

    class FailingAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            return httpx_module.Response(502, json={'error': 'bad gateway'})

    monkeypatch.setattr('app.llm._http_client', lambda timeout: FailingAsyncClient())
    app = create_app(store=MemoryChatStore(), kernel=ConfiguredKernel())
    async with _client(app) as client:
        resp = await client.post('/api/v1/chat/ask', headers={'Authorization': 'Bearer good'}, json={'prompt': '设备多久检查一次？'})
    assert resp.status_code == 200
    body = resp.json()
    assert body['model_used'] == 'search-only'
    assert 'HTTP 502' in body['model_error']
    assert '每月检查一次电源线' in body['content']


async def test_ask_uses_environment_model_fallback_when_kernel_has_no_provider(monkeypatch):
    from app.config import get_harness_settings

    monkeypatch.setenv('LLM_BASE_URL', 'https://env-model.example/v1')
    monkeypatch.setenv('LLM_API_KEY', 'env-key')
    monkeypatch.setenv('LLM_MODEL_ID', 'env-model')
    get_harness_settings.cache_clear()
    try:
        from app.llm import resolve_model_config

        class UnconfiguredKernel:
            async def model_config(self, token: str):
                return {'configured': False}

        config = await resolve_model_config(UnconfiguredKernel(), 'token')
        assert config is not None
        assert config.source == 'environment'
        assert config.model_id == 'env-model'
        assert config.api_key == 'env-key'
    finally:
        get_harness_settings.cache_clear()


def test_harness_static_boundary_no_kernel_imports_and_no_cross_db():
    root = Path(__file__).resolve().parents[1] / 'app'
    forbidden = ('app.biz_host', 'app.api', 'app.services', 'biz_host', 'drawer_hub:5432')
    for py in root.rglob('*.py'):
        source = py.read_text(encoding='utf-8')
        for token in forbidden:
            assert token not in source, f'{py}: forbidden {token}'
    assert 'HARNESS_DATABASE_URL' not in (root / 'kernel_client.py').read_text(encoding='utf-8')
    # Kernel client must be HTTP-only (no ORM/session import)
    kc = (root / 'kernel_client.py').read_text(encoding='utf-8')
    assert 'sqlalchemy' not in kc and 'asyncpg' not in kc
    assert '/api/v1/internal/harness/search' in kc


async def test_ask_stops_and_explains_when_kernel_privacy_gate_blocks(monkeypatch):
    class BlockedKernel(ConfiguredKernel):
        async def search(self, token: str, query: str, *, limit: int = 8, drawer_id: str | None = None, model_source: str = 'kernel_default'):
            self.searches.append((token, f'{query}:{model_source}'))
            return {
                'query': query,
                'expanded_terms': [],
                'hits': [],
                'max_privacy_mode': 'cloud_allowed',
                'is_local_private': False,
                'privacy_blocked': True,
                'blocked_reason': '当前抽屉已开启「禁止 AI 读取」，请直接在工作台检索或人工查看。',
            }

    called = {'llm': 0}

    def fail_if_called(timeout):
        called['llm'] += 1
        raise AssertionError('LLM must not be invoked when privacy gate blocked the drawer')

    monkeypatch.setattr('app.llm._http_client', fail_if_called)
    kernel = BlockedKernel()
    app = create_app(store=MemoryChatStore(), kernel=kernel)
    async with _client(app) as client:
        resp = await client.post('/api/v1/chat/ask', headers={'Authorization': 'Bearer good'}, json={'prompt': '机密'})
    assert resp.status_code == 200
    body = resp.json()
    assert body['model_used'] == 'privacy-blocked'
    assert '禁止 AI 读取' in body['content']
    assert called['llm'] == 0
    assert kernel.searches == [('good', '机密:kernel_default')]

