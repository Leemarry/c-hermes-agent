"""Pure unit tests for the architecture/security audit fixes (no database required)."""

import uuid
import pytest
from unittest.mock import AsyncMock, Mock

from app.core.net_guard import ip_is_forbidden, validate_host_resolution
from app.services.permission_service import AGENT_CAPABILITY_SCOPES
from app.services.push_throttle_service import compute_fingerprint
from app.services.signed_link_service import make_signed_asset_path, verify_signed_asset_token
from app.services.skill_library_service import _safe_int
from app.services.audit_service import record_audit
import ipaddress


def test_share_scope_registered():
    keys = {item['scope_key'] for item in AGENT_CAPABILITY_SCOPES}
    assert 'file:share' in keys


@pytest.mark.asyncio
@pytest.mark.parametrize('missing', ['actor_user_id', 'agent_token_id', 'delegation_grant_id'])
async def test_agent_success_audit_requires_full_dual_signature(missing):
    values = {
        'actor_user_id': uuid.uuid4(),
        'agent_token_id': uuid.uuid4(),
        'delegation_grant_id': uuid.uuid4(),
    }
    values[missing] = None
    db = Mock()
    db.flush = AsyncMock()
    with pytest.raises(ValueError, match='Successful Agent audit records require'):
        await record_audit(
            db, action='test.agent_action', target_type='asset', auth_mode='agent_mcp', **values
        )
    db.add.assert_not_called()
    db.flush.assert_not_awaited()


@pytest.mark.asyncio
async def test_agent_denial_audit_can_omit_missing_delegation():
    db = Mock()
    db.flush = AsyncMock()
    await record_audit(
        db,
        action='test.denied_action',
        target_type='asset',
        actor_user_id=uuid.uuid4(),
        agent_token_id=uuid.uuid4(),
        auth_mode='agent_api',
        result='denied_delegation',
    )
    db.add.assert_called_once()
    db.flush.assert_awaited_once()


def test_push_fingerprint_varies_by_asset_id():
    a = compute_fingerprint('asset.updated', 'd1', 'same summary', 'asset-a')
    b = compute_fingerprint('asset.updated', 'd1', 'same summary', 'asset-b')
    c = compute_fingerprint('asset.updated', 'd1', 'same summary', 'asset-a')
    assert a != b
    assert a == c


def test_net_guard_blocks_private_and_metadata_addresses():
    assert ip_is_forbidden(ipaddress.ip_address('127.0.0.1'))
    assert ip_is_forbidden(ipaddress.ip_address('10.0.0.8'))
    assert ip_is_forbidden(ipaddress.ip_address('169.254.169.254'))
    assert ip_is_forbidden(ipaddress.ip_address('::1'))
    assert ip_is_forbidden(ipaddress.ip_address('::ffff:127.0.0.1'))
    assert not ip_is_forbidden(ipaddress.ip_address('8.8.8.8'))
    assert not ip_is_forbidden(ipaddress.ip_address('10.0.0.8'), allow_private=True)
    assert ip_is_forbidden(ipaddress.ip_address('169.254.169.254'), allow_private=True)


@pytest.mark.asyncio
async def test_validate_host_resolution_rejects_literal_private_host():
    with pytest.raises(ValueError):
        await validate_host_resolution('169.254.169.254', 443, allow_private=False)
    with pytest.raises(ValueError):
        await validate_host_resolution('127.0.0.1', 587, allow_private=True)
    assert await validate_host_resolution('8.8.8.8', 443, allow_private=False) == ['8.8.8.8']


def test_signed_link_kind_enforced_and_verifies():
    aid = uuid.uuid4()
    uid = uuid.uuid4()
    with pytest.raises(ValueError):
        make_signed_asset_path(aid, uid, kind='raw')
    path = make_signed_asset_path(aid, uid, kind='download', ttl_seconds=120, now_ts=1000)
    assert '/signed-download?' in path
    query = dict(pair.split('=', 1) for pair in path.split('?', 1)[1].split('&'))
    assert verify_signed_asset_token(
        aid, uid, 'download', int(query['exp']), query['sig'], now_ts=1001
    )
    assert not verify_signed_asset_token(
        aid, uid, 'preview', int(query['exp']), query['sig'], now_ts=1001
    )
    assert not verify_signed_asset_token(
        aid, uid, 'download', int(query['exp']), query['sig'], now_ts=int(query['exp']) + 1
    )


def test_safe_int_rejects_malformed_template_values():
    assert _safe_int('abc', 30, 0) == 30
    assert _safe_int(None, 20, 1) == 20
    assert _safe_int(True, 20, 1) == 20
    assert _safe_int('15', 30, 0) == 15
    assert _safe_int(-5, 20, 1) == 1


def test_ask_citations_redact_and_deduplicate():
    from app.services.web_chat_gateway import _format_citations

    hit = {
        'hit_type': 'asset',
        'asset_id': '123',
        'title': '指南',
        'excerpt': 'sk-abcdefghijklmnopqrst dh_ag_secret_12345',
    }
    result = _format_citations([hit, hit])
    assert len(result) == 1
    assert '[REDACTED]' in result[0]['excerpt']
    assert 'sk-abc' not in result[0]['excerpt'] and 'dh_ag_' not in result[0]['excerpt']


def test_resolve_insight_channels_honors_flags_and_blocks_personal_group():
    from app.services.insight_service import resolve_insight_channels

    assert resolve_insight_channels([], has_group_binding=False, is_personal_drawer=False) == {
        'in_app': True,
        'feishu_dm': False,
        'group': False,
    }
    assert resolve_insight_channels(
        ['feishu_dm'], has_group_binding=True, is_personal_drawer=False
    ) == {
        'in_app': False,
        'feishu_dm': True,
        'group': False,
    }
    assert resolve_insight_channels(
        ['in_app', 'group'], has_group_binding=True, is_personal_drawer=True
    ) == {
        'in_app': True,
        'feishu_dm': False,
        'group': False,
    }
    assert resolve_insight_channels(
        ['in_app', 'group'], has_group_binding=True, is_personal_drawer=False
    ) == {
        'in_app': True,
        'feishu_dm': False,
        'group': True,
    }


@pytest.mark.asyncio
async def test_agent_model_probe_reuses_key_only_for_same_endpoint_and_blocks_employee_ssrf(
    monkeypatch,
):
    import json
    from types import SimpleNamespace
    from fastapi import HTTPException, Response
    from app.api.routes import agents_hub
    from app.core.security import encrypt_secret
    from app.services.permission_service import AuthPrincipal

    tenant_id = uuid.uuid4()
    mount_id = uuid.uuid4()
    user_id = uuid.uuid4()
    saved_secret = 'sk-saved-private-999888'
    mount = SimpleNamespace(
        id=mount_id,
        tenant_id=tenant_id,
        model_provider_id=None,
        model_override_json={
            'base_url': 'https://8.8.8.8/v1',
            'model_id': 'deepseek-v4.1-flash',
            'api_protocol': 'openai_chat',
            'api_key_encrypted': encrypt_secret(saved_secret),
        },
    )
    tenant = SimpleNamespace(id=tenant_id, status='active', allow_private_model_key=True)
    probed: list[dict] = []

    async def fake_get_mount(db, principal, mid, *, manage=False, lock=False):
        return mount

    async def fake_get_tenant(db, tid, *, lock=False):
        return tenant

    async def fake_probe(**kwargs):
        probed.append(kwargs)
        return ('ok', f"连通成功 (200, 88 ms) {kwargs['api_key']}")

    async def fake_perms(db, user):
        return set()

    monkeypatch.setattr(agents_hub, '_get_mount', fake_get_mount)
    monkeypatch.setattr(agents_hub, '_get_tenant', fake_get_tenant)
    monkeypatch.setattr(agents_hub, '_probe_openai_endpoint', fake_probe)
    monkeypatch.setattr(agents_hub, 'resolve_user_permissions', fake_perms)

    def make_req(payload: dict):
        raw = json.dumps(payload).encode('utf-8')
        req = Mock()
        req.body = AsyncMock(return_value=raw)
        return req

    employee = AuthPrincipal(
        user=SimpleNamespace(id=user_id, global_role='employee', tenant_id=tenant_id),
        auth_mode='web_session',
        agent_token=None,
        ip_address='127.0.0.1',
        tenant_id=tenant_id,
    )
    db = Mock()

    # 1) Same base_url reuses saved encrypted key without echoing it back
    resp = Response()
    out = await agents_hub.test_agent_model(
        mount_id,
        make_req(
            {
                'model_override_json': {
                    'base_url': 'https://8.8.8.8/v1',
                    'model_id': 'deepseek-v4.1-flash',
                    'api_protocol': 'openai_chat',
                }
            }
        ),
        resp,
        db,
        employee,
    )
    assert out['status'] == 'ok'
    assert saved_secret not in out['message']
    assert resp.headers['cache-control'] == 'no-store'
    assert probed[-1]['api_key'] == saved_secret

    # 2) Changing base_url must NOT forward saved key to the new host
    await agents_hub.test_agent_model(
        mount_id,
        make_req(
            {
                'model_override_json': {
                    'base_url': 'https://1.1.1.1/v1',
                    'model_id': 'deepseek-v4.1-flash',
                    'api_protocol': 'openai_chat',
                }
            }
        ),
        Response(),
        db,
        employee,
    )
    assert probed[-1]['api_key'] == ''

    # 3) Non-admin employee cannot probe loopback/private URLs (SSRF guard)
    with pytest.raises(HTTPException) as exc:
        await agents_hub.test_agent_model(
            mount_id,
            make_req(
                {
                    'model_override_json': {
                        'base_url': 'http://127.0.0.1:11434/v1',
                        'model_id': 'llama3',
                        'api_protocol': 'openai_chat',
                    }
                }
            ),
            Response(),
            db,
            employee,
        )
    assert exc.value.status_code == 400

    # 4) Super admin CAN probe local private model URLs (e.g. Ollama)
    admin = AuthPrincipal(
        user=SimpleNamespace(id=user_id, global_role='super_admin', tenant_id=tenant_id),
        auth_mode='web_session',
        agent_token=None,
        ip_address='127.0.0.1',
        tenant_id=tenant_id,
    )
    local_out = await agents_hub.test_agent_model(
        mount_id,
        make_req(
            {
                'model_override_json': {
                    'base_url': 'http://127.0.0.1:11434/v1',
                    'model_id': 'llama3',
                    'api_protocol': 'openai_chat',
                }
            }
        ),
        Response(),
        db,
        admin,
    )
    assert local_out['status'] == 'ok'

    # 5) Tenant policy blocking private keys rejects fresh custom api_key
    tenant.allow_private_model_key = False
    with pytest.raises(HTTPException) as forbidden:
        await agents_hub.test_agent_model(
            mount_id,
            make_req(
                {
                    'model_override_json': {
                        'base_url': 'https://8.8.8.8/v1',
                        'model_id': 'deepseek-v4.1-flash',
                    },
                    'api_key': 'sk-brand-new-secret',
                }
            ),
            Response(),
            db,
            employee,
        )
    assert forbidden.value.status_code == 403
    assert 'sk-brand-new-secret' not in str(forbidden.value.detail)


def test_build_distilled_skill_item_never_copies_system_prompt():
    from app.services.skill_library_service import build_distilled_skill_item

    stub = build_distilled_skill_item('contract_check')
    assert stub['id'] == 'contract_check'
    assert 'SKILL.md' in stub['content_md']
    real = build_distilled_skill_item(
        'contract_check', {'contract_check': '# 真实合同检查\n1. 查违约金'}
    )
    assert real['content_md'].startswith('# 真实合同检查')


@pytest.mark.asyncio
async def test_visible_history_keeps_empty_citation_replies_and_fails_closed_on_revoked_drawer(
    monkeypatch,
):
    from types import SimpleNamespace
    from app.services import web_chat_gateway as ask_ai_service

    drawer_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    user = SimpleNamespace(id=uuid.uuid4(), tenant_id=uuid.uuid4())
    messages = [
        SimpleNamespace(role='user', content='q1', citations_json=[]),
        SimpleNamespace(
            role='assistant', content='在当前授权的知识库中没有找到相关资料。', citations_json=[]
        ),
        SimpleNamespace(role='assistant', content='无 citation 字段', citations_json=None),
        SimpleNamespace(
            role='assistant',
            content='已失效引用',
            citations_json=[{'asset_id': str(asset_id), 'drawer_id': str(drawer_id)}],
        ),
    ]

    class _EmptyDb:
        async def execute(self, _stmt):
            return []

    async def _grant_acl(_db, _user, allowed_drawer_ids):
        return {did: SimpleNamespace() for did in allowed_drawer_ids}

    monkeypatch.setattr(ask_ai_service, 'compute_user_acl_filters', _grant_acl)
    monkeypatch.setattr(ask_ai_service, 'collection_acl_clause', lambda *_a, **_kw: True)
    kept = await ask_ai_service.visible_history(_EmptyDb(), user, [str(drawer_id)], messages)
    assert [m.content for m in kept] == [
        'q1',
        '在当前授权的知识库中没有找到相关资料。',
        '无 citation 字段',
    ]

    async def _revoke_acl(_db, _user, allowed_drawer_ids):
        return {}

    monkeypatch.setattr(ask_ai_service, 'compute_user_acl_filters', _revoke_acl)
    revoked = await ask_ai_service.visible_history(_EmptyDb(), user, [str(drawer_id)], messages)
    assert [m.content for m in revoked] == ['q1']


@pytest.mark.asyncio
async def test_workstation_drawers_follow_live_delegation_constraints(monkeypatch):
    from types import SimpleNamespace
    from app.api.routes import workstation

    tenant_id = uuid.uuid4()
    d_allowed, d_other = uuid.uuid4(), uuid.uuid4()
    user = SimpleNamespace(id=uuid.uuid4(), tenant_id=tenant_id)
    mount = SimpleNamespace(service_agent_token_id=uuid.uuid4())
    persona = SimpleNamespace(default_drawer_ids_json=[str(d_allowed), str(d_other)])

    class _Scalars:
        def __init__(self, rows):
            self._rows = rows

        def all(self):
            return self._rows

    class _FakeDb:
        def __init__(self, grant_rows, drawer_rows):
            self._calls = 0
            self._grant_rows = grant_rows
            self._drawer_rows = drawer_rows

        async def scalars(self, _stmt):
            self._calls += 1
            return _Scalars(self._grant_rows if self._calls == 1 else self._drawer_rows)

    async def _allow_all(_db, _user, _drawer):
        return SimpleNamespace(allows=lambda cap: cap == 'view_meta', effective_role='owner')

    monkeypatch.setattr(workstation, 'resolve_drawer_access', _allow_all)
    grant = SimpleNamespace(constraint_json={'drawer_ids': [str(d_allowed)]})
    db = _FakeDb(
        [grant], [SimpleNamespace(id=d_allowed, name='公共库', drawer_type='company_public')]
    )
    rows, constrained = await workstation._resolve_mount_authorized_drawers(
        db, user, mount, persona
    )
    assert constrained is True
    assert [r['id'] for r in rows] == [str(d_allowed)]

    empty_db = _FakeDb([], [])
    empty_rows, empty_constrained = await workstation._resolve_mount_authorized_drawers(
        empty_db, user, mount, persona
    )
    assert empty_rows == [] and empty_constrained is True


@pytest.mark.asyncio
async def test_rbac_user_grant_keeps_redline_keys_locked(monkeypatch):
    from types import SimpleNamespace
    from app.services import admin_rbac_service

    tenant = SimpleNamespace(
        id=uuid.uuid4(),
        settings_json={
            'rbac_templates': {
                'roles': {'employee': []},
                'groups': {},
                'users': {'u1': ['admin.audit.view', 'admin.models.manage']},
            }
        },
    )
    user = SimpleNamespace(id='u1', tenant_id=tenant.id, global_role='employee')

    class _FakeScalars:
        def all(self):
            return []

    class _FakeExecuteResult:
        def scalars(self):
            return _FakeScalars()

    class _FakeDb:
        async def scalar(self, _stmt):
            return tenant

        async def execute(self, _stmt):
            return _FakeExecuteResult()

    perms = await admin_rbac_service.resolve_user_permissions(_FakeDb(), user)
    assert 'admin.audit.view' in perms
    assert 'admin.models.manage' not in perms
