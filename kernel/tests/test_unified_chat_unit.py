"""Unit tests for unified Web chat privacy downgrade, quick-ask defaults and grant constraints."""
from types import SimpleNamespace
import uuid

import pytest

from app.services import web_chat_gateway as ask_ai_service
from app.services.permission_service import delegation_drawers
from app.services.model_gateway_service import RuntimeModelConfig, RuntimeModelUnavailable


def _acl(*modes):
    return {
        uuid.uuid4(): SimpleNamespace(drawer=SimpleNamespace(ai_privacy_mode=mode))
        for mode in modes
    }


def _hits():
    return [{
        'hit_type': 'wiki',
        'wiki_page_id': str(uuid.uuid4()),
        'asset_id': None,
        'drawer_id': str(uuid.uuid4()),
        'drawer_name': '测试库',
        'title': '指南',
        'excerpt': 'hello 内容',
    }]


def _user():
    return SimpleNamespace(id=uuid.uuid4(), tenant_id=uuid.uuid4())


@pytest.mark.asyncio
async def test_answer_once_blocks_disabled_and_local_only_with_cloud_mount_key(monkeypatch):
    calls: list[RuntimeModelConfig] = []

    async def fake_search(db, **kwargs):
        return _hits(), []

    async def fake_post(model, payload):
        calls.append(model)
        return {'choices': [{'message': {'content': 'ok'}}]}

    async def cloud_mount_model(db, mount):
        return RuntimeModelConfig(
            model_id='cloud-chat', base_url='https://cloud.example.com/v1', api_protocol='openai_chat',
            source='mount_override', is_local_private=False, display_name='CloudChat',
        )

    monkeypatch.setattr(ask_ai_service, 'federated_hybrid_search', fake_search)
    monkeypatch.setattr(ask_ai_service, '_post_upstream', fake_post)
    monkeypatch.setattr(ask_ai_service, 'resolve_runtime_model', cloud_mount_model)

    mount = SimpleNamespace(id=uuid.uuid4())
    disabled_mixed = await ask_ai_service.answer_once(
        None, user=_user(), acl=_acl('cloud_allowed', 'disabled'), prompt='q', mount=mount,
    )
    assert disabled_mixed['status'] == 'fallback_search'
    assert disabled_mixed['citations'][0]['title'] == '指南'

    local_only = await ask_ai_service.answer_once(
        None, user=_user(), acl=_acl('cloud_allowed', 'local_only'), prompt='q', mount=mount,
    )
    assert local_only['status'] == 'fallback_search'
    assert not calls

    async def local_mount_model(db, mount):
        return RuntimeModelConfig(
            model_id='local-chat', base_url='http://127.0.0.1:8080/v1', api_protocol='openai_chat',
            source='mount_provider', is_local_private=True, display_name='LocalChat',
        )

    monkeypatch.setattr(ask_ai_service, 'resolve_runtime_model', local_mount_model)
    local_ok = await ask_ai_service.answer_once(
        None, user=_user(), acl=_acl('cloud_allowed', 'local_only'), prompt='q', mount=mount,
    )
    assert local_ok['status'] == 'ok'
    assert len(calls) == 1 and calls[0].model_id == 'local-chat'


@pytest.mark.asyncio
async def test_quick_ask_mount_none_never_borrows_personal_key_or_memory(monkeypatch):
    prompts: list[list[dict]] = []
    resolved: list[tuple] = []

    async def fake_search(db, **kwargs):
        return _hits(), []

    async def tenant_model(db, tenant_id, provider_id=None, override=None):
        resolved.append((tenant_id, provider_id, override))
        return RuntimeModelConfig(
            model_id='tenant-model', base_url='https://tenant.example.com/v1', api_protocol='openai_chat',
            source='tenant_default', is_local_private=False, display_name='TenantChat',
        )

    async def forbidden_mount_model(db, mount):
        raise AssertionError('quick-ask must never resolve a mount/personal model')

    async def fake_post(model, payload):
        assert model.base_url == 'https://tenant.example.com/v1'
        prompts.append(payload['messages'])
        return {'choices': [{'message': {'content': 'answer'}}]}

    monkeypatch.setattr(ask_ai_service, 'federated_hybrid_search', fake_search)
    monkeypatch.setattr(ask_ai_service, 'resolve_tenant_model', tenant_model)
    monkeypatch.setattr(ask_ai_service, 'resolve_runtime_model', forbidden_mount_model)
    monkeypatch.setattr(ask_ai_service, '_post_upstream', fake_post)

    user = _user()
    first = await ask_ai_service.answer_once(None, user=user, acl=_acl('cloud_allowed'), prompt='第一问')
    second = await ask_ai_service.answer_once(None, user=user, acl=_acl('cloud_allowed'), prompt='第二问')
    assert first['status'] == second['status'] == 'ok'
    assert resolved and all(item[0] == user.tenant_id for item in resolved)
    assert all(len(messages) == 2 and messages[0]['role'] == 'system' for messages in prompts)
    assert '第一问' in prompts[0][1]['content']
    assert '第二问' in prompts[1][1]['content'] and '第一问' not in prompts[1][1]['content']
    assert 'answer' not in prompts[1][1]['content']


@pytest.mark.asyncio
async def test_quick_ask_without_default_model_returns_fallback_search(monkeypatch):
    async def fake_search(db, **kwargs):
        return _hits(), []

    async def no_model(db, tenant_id, provider_id=None, override=None):
        raise RuntimeModelUnavailable()

    monkeypatch.setattr(ask_ai_service, 'federated_hybrid_search', fake_search)
    monkeypatch.setattr(ask_ai_service, 'resolve_tenant_model', no_model)

    result = await ask_ai_service.answer_once(None, user=_user(), acl=_acl('cloud_allowed'), prompt='q')
    assert result['status'] == 'fallback_search'
    assert '仅展示权限内命中结果' in result['content']
    assert result['citations'][0]['title'] == '指南'


def test_mount_read_grant_drawer_allowlist_is_fail_closed():
    allowed = uuid.uuid4()
    constrained = SimpleNamespace(constraint_json={'drawer_ids': [str(allowed)]})
    assert delegation_drawers(constrained) == {allowed}
    assert delegation_drawers(SimpleNamespace(constraint_json={})) is None
    for malformed in (
        {'drawer_ids': []},
        {'drawer_ids': 'not-a-list'},
        {'drawer_ids': ['not-a-uuid']},
        {'unknown_key': True},
    ):
        ids = delegation_drawers(SimpleNamespace(constraint_json=malformed))
        assert ids == set()
        assert not {allowed}.issubset(ids)
