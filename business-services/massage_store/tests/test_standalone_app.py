from __future__ import annotations

import uuid

import httpx

from api import service
from api.db import get_db
from api.main import app


async def test_standalone_app_health_and_route_contract():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        health = await client.get('/healthz')
        assert health.status_code == 200
        assert health.json()['service'] == 'massage_store'

        unauth = await client.get('/api/v1/biz/massage_store/stores')
        assert unauth.status_code == 401


def test_openapi_contains_only_business_routes():
    schema = app.openapi()
    paths = set(schema['paths'])
    assert '/healthz' in paths
    assert '/api/v1/biz/massage_store/stores' in paths
    assert '/api/v1/biz/massage_store/tickets' in paths
    assert not any(path.startswith('/api/v1/auth') for path in paths)
    assert not any(path.startswith('/api/v1/admin') for path in paths)


class _EmptyScalars:
    def all(self):
        return []


class _EmptyResult:
    def scalars(self):
        return _EmptyScalars()


class _FakeDb:
    async def execute(self, _stmt):
        return _EmptyResult()


class _CountingKernel:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    async def context(self, token: str, **kwargs):
        self.calls.append((token, kwargs))
        return {
            'user': {
                'id': str(uuid.uuid4()), 'tenant_id': str(uuid.uuid4()), 'username': 'staff',
                'display_name': 'Staff', 'global_role': 'employee', 'status': 'active',
            },
            'permissions': ['biz.massage_store.staff'],
            'accessible_drawer_ids': [],
            'grant_id': None,
        }

    def __getattr__(self, name):
        raise AssertionError(f'unexpected KernelClient call: {name}')


async def test_single_business_endpoint_calls_kernel_context_once(monkeypatch):
    fake = _CountingKernel()
    monkeypatch.setattr(service, 'KERNEL_CLIENT', fake)

    async def _fake_db():
        yield _FakeDb()

    app.dependency_overrides[get_db] = _fake_db
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            for path in ('/api/v1/biz/massage_store/stores', '/api/v1/biz/massage_store/tickets'):
                before = len(fake.calls)
                resp = await client.get(path, headers={'Authorization': 'Bearer user-token'})
                assert resp.status_code == 200, resp.text
                assert len(fake.calls) - before == 1, (path, fake.calls)
                _, kwargs = fake.calls[-1]
                assert kwargs['scope_key'] is None or isinstance(kwargs['scope_key'], str)
    finally:
        app.dependency_overrides.pop(get_db, None)


async def test_authorize_rechecks_kernel_when_scope_changes(monkeypatch):
    read_grant = uuid.uuid4()
    write_grant = uuid.uuid4()

    class _ScopedKernel(_CountingKernel):
        async def context(self, token: str, **kwargs):
            self.calls.append((token, kwargs))
            gid = write_grant if kwargs.get('scope_key') == service.SCOPE_WRITE else read_grant
            return {
                'user': {
                    'id': str(uuid.uuid4()), 'tenant_id': str(uuid.uuid4()), 'username': 'staff',
                    'display_name': 'Staff', 'global_role': 'employee', 'status': 'active',
                },
                'permissions': ['biz.massage_store.staff'],
                'accessible_drawer_ids': [],
                'grant_id': str(gid),
            }

    fake = _ScopedKernel()
    monkeypatch.setattr(service, 'KERNEL_CLIENT', fake)
    principal = service.AuthPrincipal(token='user-token')
    _, g1 = await service.authorize(_FakeDb(), principal, service.STAFF_LEVEL, scope_key=service.SCOPE_READ, action='read')
    _, g2 = await service.authorize(_FakeDb(), principal, service.STAFF_LEVEL, scope_key=service.SCOPE_READ, action='read_again')
    assert g1 == read_grant and g2 == read_grant and len(fake.calls) == 1
    _, g3 = await service.authorize(_FakeDb(), principal, service.STAFF_LEVEL, scope_key=service.SCOPE_WRITE, action='write')
    assert g3 == write_grant and len(fake.calls) == 2

