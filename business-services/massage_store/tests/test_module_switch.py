"""5. Module switch isolation: tenant off -> 404, deployment ENABLED_BIZ='' -> 404 and hidden in capabilities."""
from __future__ import annotations

import pytest

from app.biz_host.loader import clear_loaded_modules, load_enabled_modules
from helpers import auth, ensure_module_enabled, login


@pytest.mark.asyncio
async def test_tenant_and_deployment_module_switch(client, db_session_factory, monkeypatch):
    await ensure_module_enabled(db_session_factory, True)
    admin_token, _ = await login(client, 'admin', 'Admin@123456')
    headers = auth(admin_token)

    # Enabled for tenant + deployed -> endpoint works and capabilities lists the module.
    assert (await client.get('/api/v1/biz/massage_store/devices', headers=headers)).status_code == 200
    caps = await client.get('/api/v1/system/capabilities', headers=headers)
    assert caps.status_code == 200, caps.text
    assert any(item['id'] == 'massage_store' for item in caps.json()['biz_modules'])

    # Tenant switch off -> all module routes 404 + capabilities hides it.
    await ensure_module_enabled(db_session_factory, False)
    for path in (
        '/api/v1/biz/massage_store/stores',
        '/api/v1/biz/massage_store/devices',
        '/api/v1/biz/massage_store/tickets',
        '/api/v1/biz/massage_store/inspections',
        '/api/v1/biz/massage_store/dashboard',
    ):
        assert (await client.get(path, headers=headers)).status_code == 404, path
    caps_off = await client.get('/api/v1/system/capabilities', headers=headers)
    assert caps_off.status_code == 200
    assert all(item['id'] != 'massage_store' for item in caps_off.json()['biz_modules'])

    # Deployment ENABLED_BIZ='' -> module unloaded, all routes 404, capabilities hides it.
    await ensure_module_enabled(db_session_factory, True)
    monkeypatch.setenv('ENABLED_BIZ', '')
    clear_loaded_modules()
    try:
        assert load_enabled_modules(force_reload=True) == ()
        assert (await client.get('/api/v1/biz/massage_store/devices', headers=headers)).status_code == 404
        assert (await client.get('/api/v1/biz/massage_store/stores', headers=headers)).status_code == 404
        caps_off2 = await client.get('/api/v1/system/capabilities', headers=headers)
        assert caps_off2.status_code == 200
        assert all(item['id'] != 'massage_store' for item in caps_off2.json()['biz_modules'])
    finally:
        monkeypatch.setenv('ENABLED_BIZ', 'massage_store')
        clear_loaded_modules()
        load_enabled_modules(force_reload=True)
