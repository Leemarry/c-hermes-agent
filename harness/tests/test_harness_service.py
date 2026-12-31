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
