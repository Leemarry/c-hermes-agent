"""Stage E/F regression locks: single service header, CORS, single business context endpoint."""
import uuid

from test_phase1_invariants import auth_headers, login_user


async def test_single_internal_service_header_context_and_cors(client, monkeypatch):
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, 'internal_service_token', 's' * 40)
    admin, _ = await login_user(client, 'admin', 'Admin@123456')

    origin = settings.cors_origins[0] if settings.cors_origins else 'http://localhost:3100'
    disallowed = await client.options(
        '/api/v1/internal/harness/model-config',
        headers={
            'Origin': origin,
            'Access-Control-Request-Method': 'GET',
            'Access-Control-Request-Headers': 'X-Service-Token',
        },
    )
    assert 'x-service-token' not in disallowed.headers.get('access-control-allow-headers', '').lower()
    allowed = await client.options(
        '/api/v1/internal/harness/model-config',
        headers={
            'Origin': origin,
            'Access-Control-Request-Method': 'GET',
            'Access-Control-Request-Headers': 'X-Model-Source',
        },
    )
    assert allowed.status_code == 200
    assert 'x-model-source' in allowed.headers.get('access-control-allow-headers', '').lower()

    url = '/api/v1/internal/harness/model-config'
    assert (await client.get(url, headers=auth_headers(admin))).status_code == 401
    assert (await client.get(url, headers={'X-Service-Token': 's' * 40})).status_code == 401
    assert (await client.get(url, headers={**auth_headers(admin), 'X-Service-Token': 'wrong'})).status_code == 401
    assert (await client.get(url, headers={**auth_headers(admin), 'X-Service-Token': 's' * 40})).status_code == 200

    hub_url = f'/api/v1/agents/hub/internal/runtime-token/{uuid.uuid4()}'
    assert (await client.get(hub_url)).status_code == 401
    assert (await client.get(hub_url, headers={'X-Service-Token': 'wrong'})).status_code == 401

    context_url = '/api/v1/internal/biz/context'
    assert (await client.post(context_url, headers=auth_headers(admin), json={})).status_code == 401
    bad = await client.post(context_url, headers={**auth_headers(admin), 'X-Service-Token': 'wrong'}, json={})
    assert bad.status_code == 401
    ok = await client.post(
        context_url,
        headers={**auth_headers(admin), 'X-Service-Token': 's' * 40},
        json={'allowed_perms': ['biz.massage_store.staff'], 'scope_key': None},
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert set(body) == {'user', 'permissions', 'accessible_drawer_ids', 'grant_id'}
    assert set(body['user']) == {'id', 'tenant_id', 'username', 'display_name', 'global_role', 'status'}
    assert isinstance(body['permissions'], list)
    assert isinstance(body['accessible_drawer_ids'], list)
    assert body['grant_id'] is None
