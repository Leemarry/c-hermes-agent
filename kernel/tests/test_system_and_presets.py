"""Backend-B acceptance tests for capability probing and model presets."""

from sqlalchemy import select
from app.models.tenant import Tenant
from test_phase1_invariants import auth_headers, login_user

CAPABILITIES = '/api/v1/system/capabilities'
PRESETS = '/api/v1/admin/models/presets'


async def _provider(client, web, **overrides):
    body = {
        'provider': 'test-provider',
        'base_url': 'https://example.invalid/v1',
        'api_key': 'sk-test-secret-123456',
        'api_protocol': 'openai_chat',
        'model_id': 'test-model',
        'model_name': 'Test Model',
        'capability_slot': 'text_llm',
        'supports_vision': False,
        'is_local_private': False,
        'is_default': True,
    }
    body.update(overrides)
    resp = await client.post('/api/v1/admin/models', headers=auth_headers(web), json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def test_capabilities_auth_shape_and_switches(client, db_session_factory, monkeypatch):
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, 'feishu_oauth_app_id', '')
    monkeypatch.setattr(settings, 'feishu_oauth_app_secret', '')
    monkeypatch.setattr(settings, 'feishu_oauth_redirect_uri', '')
    monkeypatch.setattr(settings, 'hermes_feishu_key', '')
    monkeypatch.setattr(settings, 'enable_channel_runtime', False)
    monkeypatch.setattr(settings, 'bootstrap_seed_demo_users', False)
    assert (await client.get(CAPABILITIES)).status_code == 401
    employee, _ = await login_user(client, 'zhangsan', 'User@123456')
    expected_keys = {
        'assistant_features',
        'biz_modules',
        'feishu_oauth_enabled',
        'feishu_bot_qr_enabled',
        'channel_runtime_enabled',
        'has_default_text_model',
        'has_default_vision_model',
        'has_default_embedding_model',
        'demo_accounts_enabled',
        'tenant_name',
    }

    async def read(token):
        resp = await client.get(CAPABILITIES, headers=auth_headers(token))
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert set(data) == expected_keys
        assert 'sk-test-secret' not in resp.text
        return data

    data = await read(employee)
    assert data['feishu_oauth_enabled'] is False
    assert data['feishu_bot_qr_enabled'] is False
    assert not data['assistant_features']
    assert data['biz_modules'] == []
    assert data['channel_runtime_enabled'] is False
    assert data['has_default_text_model'] is False
    assert data['has_default_vision_model'] is False
    assert data['has_default_embedding_model'] is False
    assert data['demo_accounts_enabled'] is False
    async with db_session_factory() as db:
        tenant = await db.scalar(select(Tenant))
        assert data['tenant_name'] == tenant.name
    admin, _ = await login_user(client, 'admin', 'Admin@123456')
    token_resp = await client.post(
        '/api/v1/agents/tokens',
        headers=auth_headers(admin),
        json={'name': 'cap-token', 'agent_type': 'hermes', 'expires_days': 30},
    )
    assert token_resp.status_code == 201, token_resp.text
    agent_token = token_resp.json()['raw_token']
    assert (await client.get(CAPABILITIES, headers=auth_headers(agent_token))).status_code == 403
    await _provider(client, admin, capability_slot='text_llm', supports_vision=True)
    await _provider(client, admin, provider='embed', capability_slot='embedding')
    overview = await client.get('/api/v1/system/overview', headers=auth_headers(admin))
    assert overview.json()['configured_models'] == 2
    monkeypatch.setattr(settings, 'feishu_oauth_app_id', 'cli_test')
    monkeypatch.setattr(settings, 'feishu_oauth_app_secret', 'oauth-secret')
    monkeypatch.setattr(settings, 'feishu_oauth_redirect_uri', 'https://example.invalid/callback')
    monkeypatch.setattr(settings, 'hermes_feishu_key', 'k' * 32)
    monkeypatch.setattr(settings, 'enable_channel_runtime', False)
    assert (await read(employee))['feishu_bot_qr_enabled'] is False
    monkeypatch.setattr(settings, 'enable_channel_runtime', True)
    from unittest.mock import AsyncMock

    monkeypatch.setattr(
        'app.api.routes.system.plugin_features', AsyncMock(return_value={'memory_write': True})
    )
    monkeypatch.setattr(settings, 'bootstrap_seed_demo_users', True)
    data = await read(employee)
    assert data['assistant_features'] == {'memory_write': True}
    assert data['feishu_oauth_enabled'] is True
    assert data['feishu_bot_qr_enabled'] is True
    assert data['channel_runtime_enabled'] is True
    assert data['has_default_text_model'] is True
    assert data['has_default_vision_model'] is True
    assert data['has_default_embedding_model'] is True
    assert data['demo_accounts_enabled'] is True
    assert 'oauth-secret' not in str(data) and 'k' * 32 not in str(data)


async def test_model_presets_shape_order_and_no_keys(client):
    assert (await client.get(PRESETS)).status_code == 401
    employee, _ = await login_user(client, 'zhangsan', 'User@123456')
    assert (await client.get(PRESETS, headers=auth_headers(employee))).status_code == 403
    admin, _ = await login_user(client, 'admin', 'Admin@123456')
    token_resp = await client.post(
        '/api/v1/agents/tokens',
        headers=auth_headers(admin),
        json={'name': 'preset-token', 'agent_type': 'hermes', 'expires_days': 30},
    )
    assert token_resp.status_code == 201, token_resp.text
    agent_token = token_resp.json()['raw_token']
    assert (await client.get(PRESETS, headers=auth_headers(agent_token))).status_code == 403
    resp = await client.get(PRESETS, headers=auth_headers(admin))
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert isinstance(data, list) and len(data) == 5
    expected_keys = {'id', 'name', 'base_url', 'api_protocol', 'model_id'}
    assert [item['id'] for item in data] == [
        'deepseek',
        'hunyuan',
        'qwen_vl',
        'ollama',
        'custom_openai',
    ]
    for item in data:
        assert set(item) == expected_keys
        assert all((isinstance(value, str) and value for value in item.values()))
        assert 'key' not in str(item).lower()
        assert 'secret' not in str(item).lower()
    names = [item['name'] for item in data]
    assert names == [
        'DeepSeek',
        '腾讯云混元',
        '通义千问 / Qwen-VL',
        'Ollama 本地',
        '自定义 OpenAI 兼容',
    ]
    data[0]['base_url'] = 'https://evil.invalid'
    second = (await client.get(PRESETS, headers=auth_headers(admin))).json()
    assert second[0]['base_url'] == 'https://api.deepseek.com/v1'


async def test_model_edit_preserves_key_only_at_same_endpoint(client, monkeypatch):
    from app.api.routes import models_admin

    admin, _ = await login_user(client, 'admin', 'Admin@123456')
    headers = auth_headers(admin)
    original = await _provider(client, admin)

    async def probe(**kwargs):
        return ('ok', 'connected')

    monkeypatch.setattr(models_admin, '_probe_openai_endpoint', probe)
    tested = await client.post(f"/api/v1/admin/models/{original['id']}/test", headers=headers)
    assert tested.json()['last_test_status'] == 'ok'
    edited = await _provider(client, admin, api_key='', model_id='other')
    assert edited['api_key_masked'] == original['api_key_masked']
    assert edited['last_test_status'] == 'untested'
    assert edited['last_test_message'] == ''
    assert edited['last_tested_at'] is None
    moved = await _provider(client, admin, api_key='', base_url='https://other.invalid/v1')
    assert not moved['api_key_masked']


async def test_workspace_mode_endpoint_removed_and_capabilities_keep_biz_modules(client):
    admin, _ = await login_user(client, 'admin', 'Admin@123456')
    employee, _ = await login_user(client, 'zhangsan', 'User@123456')
    url = '/api/v1/system/workspace-mode'
    assert (
        await client.put(url, headers=auth_headers(admin), json={'workspace_mode': 'personal'})
    ).status_code in (404, 405)
    caps = await client.get(CAPABILITIES, headers=auth_headers(employee))
    assert caps.status_code == 200, caps.text
    data = caps.json()
    assert 'workspace_mode' not in data
    assert 'biz_modules' in data
