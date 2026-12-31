from __future__ import annotations

import httpx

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
