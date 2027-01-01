"""Backend-B acceptance tests for /api/v1/agents/hub contracts and redlines."""

import asyncio
import json
from uuid import UUID, uuid4
import httpx
from sqlalchemy import select
from app.core.config import get_settings
from app.core.security import decrypt_secret, encrypt_secret
from app.core.tenant import DEFAULT_TENANT_ID, tenant_scope
from app.models import (
    AgentAssignment,
    AgentChannelAccount,
    AgentDelegationGrant,
    AgentPersona,
    AgentToken,
    AiModelProvider,
    AuditLog,
    ChannelBinding,
    StewardMount,
    Tenant,
)
from test_phase1_invariants import auth_headers, login_user

HUB = '/api/v1/agents/hub'


async def _provider(client, web, **overrides):
    body = {
        'provider': f'provider-{uuid4().hex[:8]}',
        'base_url': 'https://api.example.invalid/v1',
        'api_key': 'sk-provider-secret-123456',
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


async def _zhang_drawer(client, web):
    resp = await client.get('/api/v1/drawers', headers=auth_headers(web))
    assert resp.status_code == 200, resp.text
    data = resp.json()
    for drawer in data['accessible'] + data['discoverable']:
        if drawer['drawer_type'] == 'personal' and drawer.get('can_manage'):
            return drawer['id']
    for drawer in data['accessible']:
        if drawer['drawer_type'] == 'personal':
            return drawer['id']
    created = await client.post(
        '/api/v1/drawers',
        headers=auth_headers(web),
        json={'name': '助手测试抽屉', 'drawer_type': 'collab', 'carve_quota_mb': 10},
    )
    assert created.status_code == 201, created.text
    return created.json()['id']


async def _wizard(client, web, **overrides):
    body = {
        'name': '小张助手',
        'persona_name': '小张角色',
        'role_preset': 'pm',
        'system_prompt': '你是一个严谨的助手',
        'bound_skill_ids_json': ['skill-a'],
        'allowed_scopes_json': ['kb:search', 'file:read'],
        'entry_modes_json': ['dm', 'group'],
    }
    body.update(overrides)
    resp = await client.post(f'{HUB}/wizard', headers=auth_headers(web), json=body)
    return resp


async def _set_tenant(db_session_factory, **fields):
    async with db_session_factory() as db:
        tenant = await db.get(Tenant, DEFAULT_TENANT_ID)
        for key, value in fields.items():
            setattr(tenant, key, value)
        await db.commit()


async def test_wizard_atomic_create_quota_redaction_and_audit(client, db_session_factory):
    admin_web, _ = await login_user(client, 'admin', 'Admin@123456')
    zhang_web, zhang = await login_user(client, 'zhangsan', 'User@123456')
    provider = await _provider(client, admin_web)
    drawer_id = await _zhang_drawer(client, zhang_web)
    assert (await client.get(HUB)).status_code == 401
    token_resp = await client.post(
        '/api/v1/agents/tokens',
        headers=auth_headers(admin_web),
        json={'name': 'hub-agent-token', 'agent_type': 'hermes', 'expires_days': 30},
    )
    assert token_resp.status_code == 201, token_resp.text
    agent_token = token_resp.json()['raw_token']
    assert (await client.get(HUB, headers=auth_headers(agent_token))).status_code == 403
    assert (await _wizard(client, agent_token)).status_code == 403
    private_key = 'sk-agent-private-987654'
    resp = await _wizard(
        client,
        zhang_web,
        model_provider_id=provider['id'],
        model_override_json={'api_key': private_key, 'temperature': 0.4},
        default_drawer_ids_json=[drawer_id],
        delegation_grants=[
            {
                'scope_key': 'kb:search',
                'constraint_json': {'drawer_ids': [drawer_id], 'max_carve_bytes': 1024},
                'require_passphrase': False,
            },
            {'scope_key': 'file:delete', 'require_passphrase': True},
        ],
        confirmed_in_web=True,
        token_name='小张专用',
    )
    assert resp.status_code == 201, resp.text
    created = resp.json()
    assert private_key not in resp.text
    assert 'sk-provider-secret-123456' not in resp.text
    assert 'dh_ag_' not in resp.text
    assert created['mount_scope'] == 'user_personal_hosted'
    assert created['runtime_type'] == 'self_runtime'
    assert created['status'] == 'active'
    assert created['owner_user_id'] == zhang['id']
    assert created['persona']['owner_scope'] == 'user_personal'
    assert created['persona']['owner_user_id'] == zhang['id']
    assert created['skills'] == ['skill-a']
    assert created['model_provider_id'] == provider['id']
    assert created['model']['provider_id'] == provider['id']
    assert created['model']['source'] == 'mount_provider'
    assert created['model']['model_id'] == 'test-model'
    assert created['model']['parameters'] == {'temperature': 0.4}
    assert created['has_api_key'] is True
    assert created['api_key_masked'] and private_key not in created['api_key_masked']
    assert 'api_key_encrypted' not in json.dumps(created)
    assert created['available_entry_modes'] == ['dm', 'group']
    assert created['service_agent_token_id']
    assert created['persona']['default_drawer_ids_json'] == [drawer_id]
    assert len(created['delegation_grants']) == 2
    assert any((row['role'] == 'owner' for row in created['assignments']))
    mount_id = UUID(created['id'])
    async with db_session_factory() as db:
        mount = await db.get(StewardMount, mount_id)
        assert mount is not None and mount.tenant_id == DEFAULT_TENANT_ID
        assert mount.model_override_json['api_key_encrypted'] != private_key
        assert private_key not in mount.model_override_json['api_key_encrypted']
        assert decrypt_secret(mount.model_override_json['api_key_encrypted']) == private_key
        token = await db.get(AgentToken, mount.service_agent_token_id)
        assert token is not None and token.user_id == UUID(zhang['id'])
        assert token.is_active and token.token_hash != agent_token
        grants = (
            await db.scalars(
                select(AgentDelegationGrant).where(
                    AgentDelegationGrant.tenant_id == DEFAULT_TENANT_ID,
                    AgentDelegationGrant.agent_token_id == token.id,
                )
            )
        ).all()
        assert {g.scope_key for g in grants} == {'kb:search', 'file:delete'}
        kb_grant = next((g for g in grants if g.scope_key == 'kb:search'))
        assert kb_grant.constraint_json == {'drawer_ids': [drawer_id], 'max_carve_bytes': 1024}
        assert kb_grant.confirmed_in_web_at is not None and kb_grant.is_enabled
        assert kb_grant.revoked_at is None
        assert next((g for g in grants if g.scope_key == 'file:delete')).require_passphrase is True
        audits = (
            await db.scalars(
                select(AuditLog).where(
                    AuditLog.tenant_id == DEFAULT_TENANT_ID,
                    AuditLog.action == 'agent_hub.wizard_create',
                    AuditLog.target_id == mount_id,
                )
            )
        ).all()
        assert len(audits) == 1
        audit = audits[0]
        assert audit.actor_user_id == UUID(zhang['id'])
        assert audit.auth_mode == 'web_session'
        assert audit.agent_token_id == token.id
        detail_text = json.dumps(audit.detail_json, ensure_ascii=False)
        assert private_key not in detail_text
        assert 'sk-provider-secret-123456' not in detail_text
        assert 'dh_ag_' not in detail_text
    await _set_tenant(db_session_factory, max_agents=1)
    blocked = await _wizard(client, zhang_web, name='超配额助手')
    assert blocked.status_code == 400
    assert '配额' in blocked.text
    async with db_session_factory() as db:
        mounts = (
            await db.scalars(
                select(StewardMount).where(StewardMount.tenant_id == DEFAULT_TENANT_ID)
            )
        ).all()
        assert len(mounts) == 1
        personas = (
            await db.scalars(
                select(AgentPersona).where(AgentPersona.tenant_id == DEFAULT_TENANT_ID)
            )
        ).all()
        assert len(personas) == 1
    listed = await client.get(HUB, headers=auth_headers(zhang_web))
    assert listed.status_code == 200, listed.text
    rows = listed.json()
    assert [row['id'] for row in rows] == [created['id']]
    assert private_key not in listed.text and 'sk-provider-secret-123456' not in listed.text
    assert 'api_key_encrypted' not in listed.text
    assert rows[0]['model']['api_key_masked'] == created['api_key_masked']


async def test_wizard_validation_explicit_consent_and_tenant_policies(client, db_session_factory):
    admin_web, _ = await login_user(client, 'admin', 'Admin@123456')
    zhang_web, _ = await login_user(client, 'zhangsan', 'User@123456')
    sub_web, _ = await login_user(client, 'subadmin', 'SubAdmin@123')
    unconfirmed = await _wizard(
        client, zhang_web, delegation_grants=[{'scope_key': 'kb:search'}], confirmed_in_web=False
    )
    assert unconfirmed.status_code == 400
    assert 'Web' in unconfirmed.text
    assert (
        await _wizard(
            client,
            zhang_web,
            delegation_grants=[{'scope_key': 'unknown:scope'}],
            confirmed_in_web=True,
        )
    ).status_code == 400
    assert (
        await _wizard(
            client,
            zhang_web,
            delegation_grants=[{'scope_key': 'kb:search'}, {'scope_key': 'kb:search'}],
            confirmed_in_web=True,
        )
    ).status_code == 400
    assert (
        await _wizard(
            client,
            zhang_web,
            delegation_grants=[{'scope_key': 'kb:search', 'constraint_json': {'unknown': 1}}],
            confirmed_in_web=True,
        )
    ).status_code == 400
    assert (
        await _wizard(
            client,
            zhang_web,
            delegation_grants=[
                {'scope_key': 'kb:search', 'constraint_json': {'max_carve_bytes': -1}}
            ],
            confirmed_in_web=True,
        )
    ).status_code == 400
    malformed = await client.post(
        f'{HUB}/wizard',
        headers={**auth_headers(zhang_web), 'Content-Type': 'application/json'},
        content=b'{"name": "x", "model_override_json": {"api_key": "sk-should-not-echo"',
    )
    assert malformed.status_code == 422
    assert 'sk-should-not-echo' not in malformed.text
    bad_runtime = await _wizard(client, zhang_web, runtime_type='hermes')
    assert bad_runtime.status_code == 422
    secret_echo_sentinel = 'sk-validation-secret-000'
    invalid_body = await client.post(
        f'{HUB}/wizard',
        headers={**auth_headers(zhang_web), 'Content-Type': 'application/json'},
        content=json.dumps(
            {'name': '', 'model_override_json': {'api_key': secret_echo_sentinel}}
        ).encode(),
    )
    assert invalid_body.status_code == 422
    assert secret_echo_sentinel not in invalid_body.text
    bad_override = await _wizard(
        client, zhang_web, model_override_json={'api_key': secret_echo_sentinel, 'unknown_field': 1}
    )
    assert bad_override.status_code == 400
    assert secret_echo_sentinel not in bad_override.text
    bad_url = await _wizard(
        client,
        zhang_web,
        model_override_json={'base_url': 'file:///etc/passwd', 'api_key': secret_echo_sentinel},
    )
    assert bad_url.status_code == 400
    assert secret_echo_sentinel not in bad_url.text
    assert (await _wizard(client, zhang_web, model_provider_id=str(uuid4()))).status_code == 404
    admin_drawer = await _zhang_drawer(client, admin_web)
    forbidden_drawer = await _wizard(
        client,
        zhang_web,
        default_drawer_ids_json=[admin_drawer],
        delegation_grants=[
            {'scope_key': 'kb:search', 'constraint_json': {'drawer_ids': [admin_drawer]}}
        ],
        confirmed_in_web=True,
    )
    assert forbidden_drawer.status_code in (403, 404)
    assert (
        await _wizard(client, zhang_web, mount_scope='org_group', runtime_type='hermes')
    ).status_code == 403
    assert (
        await _wizard(client, sub_web, mount_scope='org_group', runtime_type='hermes')
    ).status_code == 403
    await _set_tenant(db_session_factory, allow_private_model_key=False)
    private_blocked = await _wizard(
        client, zhang_web, model_override_json={'api_key': secret_echo_sentinel}
    )
    assert private_blocked.status_code == 403
    assert secret_echo_sentinel not in private_blocked.text
    await _set_tenant(
        db_session_factory, allow_private_model_key=True, allow_employee_create_agent=False
    )
    employee_blocked = await _wizard(client, zhang_web)
    assert employee_blocked.status_code == 403
    async with db_session_factory() as db:
        assert (
            await db.scalars(
                select(StewardMount).where(StewardMount.tenant_id == DEFAULT_TENANT_ID)
            )
        ).all() == []
    await _set_tenant(db_session_factory, allow_employee_create_agent=True)
    ok = await _wizard(
        client,
        admin_web,
        name='组织助手',
        mount_scope='org_group',
        runtime_type='hermes',
        persona_name='组织角色',
    )
    assert ok.status_code == 201, ok.text
    data = ok.json()
    assert data['mount_scope'] == 'org_group' and data['owner_user_id'] is None
    assert data['persona']['owner_scope'] == 'org_shared'
    assert data['delegation_grants'] == []
    async with db_session_factory() as db:
        grants = (
            await db.scalars(
                select(AgentDelegationGrant).where(
                    AgentDelegationGrant.tenant_id == DEFAULT_TENANT_ID
                )
            )
        ).all()
        assert grants == []


async def test_hub_visibility_assignments_and_revocation(client, db_session_factory):
    admin_web, _ = await login_user(client, 'admin', 'Admin@123456')
    zhang_web, zhang = await login_user(client, 'zhangsan', 'User@123456')
    sub_web, _ = await login_user(client, 'subadmin', 'SubAdmin@123')
    created = (await _wizard(client, admin_web, name='管理员助手')).json()
    mount_id = created['id']
    zhang_list = (await client.get(HUB, headers=auth_headers(zhang_web))).json()
    assert zhang_list == []
    admin_list = (await client.get(HUB, headers=auth_headers(admin_web))).json()
    assert [row['id'] for row in admin_list] == [mount_id]
    assign_body = {'user_id': zhang['id'], 'role': 'member'}
    assert (
        await client.post(
            f'{HUB}/{mount_id}/assignments', headers=auth_headers(zhang_web), json=assign_body
        )
    ).status_code == 403
    assert (
        await client.post(
            f'{HUB}/{mount_id}/assignments', headers=auth_headers(sub_web), json=assign_body
        )
    ).status_code == 403
    assert (
        await client.post(
            f'{HUB}/{mount_id}/assignments',
            headers=auth_headers(admin_web),
            json={'user_id': str(uuid4())},
        )
    ).status_code == 404
    assigned = await client.post(
        f'{HUB}/{mount_id}/assignments', headers=auth_headers(admin_web), json=assign_body
    )
    assert assigned.status_code == 201, assigned.text
    assignment = assigned.json()
    assert assignment['user_id'] == zhang['id'] and assignment['role'] == 'member'
    assert assignment['mount_id'] == mount_id
    duplicate = await client.post(
        f'{HUB}/{mount_id}/assignments', headers=auth_headers(admin_web), json=assign_body
    )
    assert duplicate.status_code == 409
    zhang_list = (await client.get(HUB, headers=auth_headers(zhang_web))).json()
    assert [row['id'] for row in zhang_list] == [mount_id]
    update_member = await client.put(
        f'{HUB}/{mount_id}/model',
        headers=auth_headers(zhang_web),
        json={'model_override_json': {'temperature': 0.2}},
    )
    assert update_member.status_code == 403
    assert (
        await client.delete(
            f"{HUB}/{mount_id}/assignments?user_id={zhang['id']}", headers=auth_headers(zhang_web)
        )
    ).status_code == 403
    removed = await client.delete(
        f"{HUB}/{mount_id}/assignments?user_id={zhang['id']}", headers=auth_headers(admin_web)
    )
    assert removed.status_code == 204
    assert (await client.get(HUB, headers=auth_headers(zhang_web))).json() == []
    assert (
        await client.delete(
            f"{HUB}/{mount_id}/assignments?user_id={zhang['id']}", headers=auth_headers(admin_web)
        )
    ).status_code == 404
    await client.post(
        f'{HUB}/{mount_id}/assignments', headers=auth_headers(admin_web), json=assign_body
    )
    removed_body = await client.request(
        'DELETE',
        f'{HUB}/{mount_id}/assignments',
        headers=auth_headers(admin_web),
        json={'user_id': zhang['id']},
    )
    assert removed_body.status_code == 204
    await client.post(
        f'{HUB}/{mount_id}/assignments', headers=auth_headers(admin_web), json=assign_body
    )
    removed_path = await client.delete(
        f"{HUB}/{mount_id}/assignments/{zhang['id']}", headers=auth_headers(admin_web)
    )
    assert removed_path.status_code == 204
    async with db_session_factory() as db:
        rows = (
            await db.scalars(
                select(AgentAssignment).where(
                    AgentAssignment.tenant_id == DEFAULT_TENANT_ID,
                    AgentAssignment.mount_id == UUID(mount_id),
                    AgentAssignment.user_id == UUID(zhang['id']),
                )
            )
        ).all()
        assert rows == []
        audits = (
            await db.scalars(
                select(AuditLog).where(
                    AuditLog.tenant_id == DEFAULT_TENANT_ID,
                    AuditLog.action.in_(
                        ('agent_hub.assignment_add', 'agent_hub.assignment_remove')
                    ),
                )
            )
        ).all()
        assert {log.action for log in audits} == {
            'agent_hub.assignment_add',
            'agent_hub.assignment_remove',
        }
        assert all((log.actor_user_id != UUID(zhang['id']) for log in audits))


async def test_model_update_policy_redaction_and_cross_tenant(client, db_session_factory):
    admin_web, _ = await login_user(client, 'admin', 'Admin@123456')
    zhang_web, _ = await login_user(client, 'zhangsan', 'User@123456')
    provider_a = await _provider(
        client, admin_web, provider='provider-a', model_id='model-a', is_default=True
    )
    provider_b = await _provider(
        client,
        admin_web,
        provider='provider-b',
        model_id='model-b',
        base_url='https://b.example.invalid/v1',
        api_key='sk-provider-b-secret-123456',
        is_default=False,
    )
    mount = (await _wizard(client, admin_web, name='模型测试助手')).json()
    mount_id = mount['id']
    switched = await client.put(
        f'{HUB}/{mount_id}/model',
        headers=auth_headers(admin_web),
        json={'model_provider_id': provider_b['id']},
    )
    assert switched.status_code == 200, switched.text
    data = switched.json()
    assert data['model_provider_id'] == provider_b['id']
    assert data['model']['provider_id'] == provider_b['id']
    assert data['model']['model_id'] == 'model-b'
    assert data['has_api_key'] is True
    assert 'sk-provider-b-secret-123456' not in switched.text
    assert 'sk-provider-secret-123456' not in switched.text
    assert 'api_key_encrypted' not in switched.text
    override_key = 'sk-model-override-secret-777'
    overridden = await client.put(
        f'{HUB}/{mount_id}/model',
        headers=auth_headers(admin_web),
        json={
            'model_id': 'model-override',
            'base_url': 'https://override.example.invalid/v1',
            'api_protocol': 'openai_responses',
            'temperature': 0.7,
            'max_tokens': 2048,
            'top_p': 0.9,
            'api_key': override_key,
        },
    )
    assert overridden.status_code == 200, overridden.text
    data = overridden.json()
    assert override_key not in overridden.text
    assert 'api_key_encrypted' not in overridden.text
    assert data['model']['model_id'] == 'model-override'
    assert data['model']['base_url'] == 'https://override.example.invalid/v1'
    assert data['model']['api_protocol'] == 'openai_responses'
    assert data['model']['parameters'] == {'temperature': 0.7, 'max_tokens': 2048, 'top_p': 0.9}
    assert data['has_api_key'] is True and data['api_key_masked']
    async with db_session_factory() as db:
        row = await db.get(StewardMount, UUID(mount_id))
        encrypted = row.model_override_json['api_key_encrypted']
        assert override_key not in encrypted
        assert decrypt_secret(encrypted) == override_key
        assert row.model_override_json['model_id'] == 'model-override'
        audits = (
            await db.scalars(
                select(AuditLog).where(
                    AuditLog.tenant_id == DEFAULT_TENANT_ID,
                    AuditLog.action == 'agent_hub.model_update',
                    AuditLog.target_id == UUID(mount_id),
                )
            )
        ).all()
        assert len(audits) == 2
        audit_text = json.dumps([log.detail_json for log in audits], ensure_ascii=False)
        assert override_key not in audit_text
        assert 'sk-provider-b-secret-123456' not in audit_text
        assert 'api_key_encrypted' not in audit_text
    bad_url = await client.put(
        f'{HUB}/{mount_id}/model',
        headers=auth_headers(admin_web),
        json={'base_url': 'javascript:alert(1)', 'api_key': 'sk-bad-url-secret'},
    )
    assert bad_url.status_code == 400 and 'sk-bad-url-secret' not in bad_url.text
    bad_json = await client.put(
        f'{HUB}/{mount_id}/model',
        headers={**auth_headers(admin_web), 'Content-Type': 'application/json'},
        content=b'{"temperature": "hot", "api_key": "sk-bad-json-secret"}',
    )
    assert bad_json.status_code == 422 and 'sk-bad-json-secret' not in bad_json.text
    bad_unknown = await client.put(
        f'{HUB}/{mount_id}/model',
        headers=auth_headers(admin_web),
        json={'model_override_json': {'api_key': 'sk-bad-key-secret', 'nope': 1}},
    )
    assert bad_unknown.status_code == 400 and 'sk-bad-key-secret' not in bad_unknown.text
    await _set_tenant(db_session_factory, allow_private_model_key=False)
    masked = overridden.json()['api_key_masked']
    new_key_blocked = await client.put(
        f'{HUB}/{mount_id}/model',
        headers=auth_headers(admin_web),
        json={'api_key': 'sk-new-private-secret-999'},
    )
    assert new_key_blocked.status_code == 403
    assert 'sk-new-private-secret-999' not in new_key_blocked.text
    preserved = await client.put(
        f'{HUB}/{mount_id}/model',
        headers=auth_headers(admin_web),
        json={'model_override_json': {'model_id': 'model-keep-key', 'api_key': masked}},
    )
    assert preserved.status_code == 200, preserved.text
    assert preserved.json()['has_api_key'] is True
    async with db_session_factory() as db:
        row = await db.get(StewardMount, UUID(mount_id))
        assert decrypt_secret(row.model_override_json['api_key_encrypted']) == override_key
        assert row.model_override_json['model_id'] == 'model-keep-key'
    await _set_tenant(db_session_factory, allow_private_model_key=True)
    cleared = await client.put(
        f'{HUB}/{mount_id}/model',
        headers=auth_headers(admin_web),
        json={'clear_api_key': True, 'model_override_json': {'model_id': 'model-no-key'}},
    )
    assert cleared.status_code == 200, cleared.text
    async with db_session_factory() as db:
        row = await db.get(StewardMount, UUID(mount_id))
        assert 'api_key_encrypted' not in row.model_override_json
        assert row.model_override_json['model_id'] == 'model-no-key'
    await client.put(
        f'{HUB}/{mount_id}/model',
        headers=auth_headers(admin_web),
        json={
            'model_provider_id': provider_b['id'],
            'model_override_json': {'model_id': 'keep-override', 'api_key': 'sk-switch-old-123'},
        },
    )
    switched_back = await client.put(
        f'{HUB}/{mount_id}/model',
        headers=auth_headers(admin_web),
        json={'model_provider_id': provider_a['id']},
    )
    assert switched_back.status_code == 200, switched_back.text
    assert switched_back.json()['model']['model_id'] == 'model-a'
    assert switched_back.json()['model_override_json'].get('model_id') is None
    assert 'api_key_encrypted' not in switched_back.text
    other_tenant = uuid4()
    async with db_session_factory() as db:
        db.add(
            Tenant(
                id=other_tenant,
                slug=f'tenant-{other_tenant.hex[:8]}',
                name='其他租户',
                status='active',
            )
        )
        await db.flush()
        with tenant_scope(other_tenant):
            foreign_provider = AiModelProvider(
                tenant_id=other_tenant,
                provider_key='foreign-provider',
                display_name='Foreign',
                base_url='https://foreign.example.invalid/v1',
                api_key_encrypted=encrypt_secret('sk-foreign-secret'),
                model_id='foreign-model',
                model_name='Foreign Model',
                capability_slot='text_llm',
            )
            db.add(foreign_provider)
            await db.commit()
            foreign_provider_id = str(foreign_provider.id)
    cross_provider = await client.put(
        f'{HUB}/{mount_id}/model',
        headers=auth_headers(admin_web),
        json={'model_provider_id': foreign_provider_id},
    )
    assert cross_provider.status_code == 404
    assert 'sk-foreign-secret' not in cross_provider.text
    assert (
        await client.put(
            f'{HUB}/{mount_id}/model',
            headers=auth_headers(zhang_web),
            json={'model_override_json': {'temperature': 0.1}},
        )
    ).status_code == 403


async def test_channel_bind_feishu_state_machine_quota_and_redaction(
    client, db_session_factory, monkeypatch
):
    zhang_web, zhang = await login_user(client, 'zhangsan', 'User@123456')
    sub_web, _ = await login_user(client, 'subadmin', 'SubAdmin@123')
    mount_resp = await _wizard(client, zhang_web, name='飞书助手')
    assert mount_resp.status_code == 201, mount_resp.text
    mount_id = mount_resp.json()['id']
    async with db_session_factory() as db:
        mount_row = await db.get(StewardMount, UUID(mount_id))
        token_row = await db.get(AgentToken, mount_row.service_agent_token_id)
        token_hash = token_row.token_hash
        token_id = token_row.id
    settings = get_settings()
    monkeypatch.setattr(settings, 'internal_service_token', 'k' * 48)
    captured = []
    secret_sentinel = 'feishu-app-secret-sentinel-123'

    async def send(self, request, **kwargs):
        if request.url.path != '/manage':
            return await original(self, request, **kwargs)
        body = json.loads(request.content)
        captured.append(
            {
                'action': body['action'],
                'mount_id': request.headers.get('X-Mount-ID'),
                'auth': request.headers.get('X-Service-Token'),
                'token_hash': request.headers.get('X-Token-Hash'),
                'body': body,
            }
        )
        action = body['action']
        if action == 'status':
            return httpx.Response(200, json={'state': 'idle'})
        if action == 'scan':
            return httpx.Response(
                200,
                json={
                    'state': 'waiting',
                    'session_id': str(uuid4()),
                    'qr_png': 'aGVsbG8=',
                    'expires_in': 300,
                    'interval': 2,
                },
            )
        if action == 'verify':
            return httpx.Response(
                200,
                json={
                    'state': 'ready',
                    'session_id': str(uuid4()),
                    'bot_name': '测试机器人',
                    'app_id': 'cli_test_bot',
                    'expires_in': 300,
                },
            )
        if action == 'confirm':
            return httpx.Response(
                200,
                json={
                    'state': 'linked',
                    'bot_name': '测试机器人',
                    'app_id': 'cli_test_bot',
                    'online': True,
                },
            )
        if action == 'chats':
            return httpx.Response(
                200,
                json={
                    'state': 'linked',
                    'bot_name': '测试机器人',
                    'app_id': 'cli_test_bot',
                    'online': True,
                    'chats': [{'chat_id': 'oc_test_group', 'name': '测试群'}],
                },
            )
        if action == 'unlink':
            return httpx.Response(200, json={'state': 'idle'})
        return httpx.Response(409, json={'detail': 'unexpected'})

    original = httpx.AsyncClient.send
    monkeypatch.setattr(httpx.AsyncClient, 'send', send)

    async def bind(who, body, platform='feishu', **extra):
        resp = await client.post(
            f'{HUB}/{mount_id}/channels/{platform}/bind', headers=auth_headers(who), json=body
        )
        assert secret_sentinel not in resp.text
        assert token_hash not in resp.text
        return resp

    assert (
        await client.post(
            f'{HUB}/{mount_id}/channels/feishu/bind',
            headers=auth_headers(zhang_web),
            json={'action': 'status'},
        )
    ).status_code == 200
    assert (
        await client.post(
            f'{HUB}/{mount_id}/channels/feishu/bind',
            headers=auth_headers(sub_web),
            json={'action': 'status'},
        )
    ).status_code == 403
    assert (await bind(zhang_web, {'action': 'status'}, platform='telegram')).status_code == 400
    bad_command = await bind(zhang_web, {'action': 'verify', 'app_secret': secret_sentinel})
    assert bad_command.status_code == 422
    bad_json = await client.post(
        f'{HUB}/{mount_id}/channels/feishu/bind',
        headers={**auth_headers(zhang_web), 'Content-Type': 'application/json'},
        content=f'{{"action": "verify", "app_secret": "{secret_sentinel}"'.encode(),
    )
    assert bad_json.status_code == 422 and secret_sentinel not in bad_json.text
    status = await bind(zhang_web, {'action': 'status'})
    assert status.status_code == 200 and status.json()['state'] == 'idle'
    assert status.headers['cache-control'] == 'no-store'
    async with db_session_factory() as db:
        assert (
            await db.scalars(
                select(AgentChannelAccount).where(
                    AgentChannelAccount.tenant_id == DEFAULT_TENANT_ID,
                    AgentChannelAccount.mount_id == UUID(mount_id),
                )
            )
        ).all() == []
    scan = await bind(zhang_web, {'action': 'scan'})
    assert scan.status_code == 200 and scan.json()['state'] == 'waiting'
    async with db_session_factory() as db:
        row = await db.scalar(
            select(AgentChannelAccount).where(
                AgentChannelAccount.tenant_id == DEFAULT_TENANT_ID,
                AgentChannelAccount.mount_id == UUID(mount_id),
                AgentChannelAccount.platform == 'feishu',
            )
        )
        assert row is not None and row.status == 'pending'
        assert row.credentials_encrypted == ''
    verify = await bind(
        zhang_web, {'action': 'verify', 'app_id': 'cli_test_bot', 'app_secret': secret_sentinel}
    )
    assert verify.status_code == 200, verify.text
    assert verify.json()['state'] == 'ready'
    assert captured[-1]['body']['app_secret'] == secret_sentinel
    assert captured[-1]['auth'] == 'k' * 48
    assert captured[-1]['mount_id'] == mount_id
    assert captured[-1]['token_hash'] == token_hash
    async with db_session_factory() as db:
        row = await db.scalar(
            select(AgentChannelAccount).where(
                AgentChannelAccount.tenant_id == DEFAULT_TENANT_ID,
                AgentChannelAccount.mount_id == UUID(mount_id),
                AgentChannelAccount.platform == 'feishu',
            )
        )
        assert row.status == 'pending'
        assert row.external_app_id == 'cli_test_bot'
        assert row.account_label == '测试机器人'
        assert row.credentials_encrypted
        assert secret_sentinel not in row.credentials_encrypted
        assert secret_sentinel in decrypt_secret(row.credentials_encrypted)
    listed = await client.get(HUB, headers=auth_headers(zhang_web))
    assert 'credentials_encrypted' not in listed.text
    assert 'bot_open_id' not in listed.text
    assert secret_sentinel not in listed.text
    item = next((row for row in listed.json() if row['id'] == mount_id))
    assert item['channel_status'] == {'feishu': 'pending'}
    assert item['channels'][0]['has_credentials'] is True
    confirm = await bind(zhang_web, {'action': 'confirm', 'session_id': str(uuid4())})
    assert confirm.status_code == 200 and confirm.json()['state'] == 'linked'
    assert confirm.json()['online'] is True
    async with db_session_factory() as db:
        row = await db.scalar(
            select(AgentChannelAccount).where(
                AgentChannelAccount.tenant_id == DEFAULT_TENANT_ID,
                AgentChannelAccount.mount_id == UUID(mount_id),
                AgentChannelAccount.platform == 'feishu',
            )
        )
        assert row.status == 'connected'
        assert row.last_heartbeat_at is not None
        assert secret_sentinel in decrypt_secret(row.credentials_encrypted)
    chats = await bind(zhang_web, {'action': 'chats'})
    assert chats.status_code == 200 and chats.json()['chats'] == [
        {'chat_id': 'oc_test_group', 'name': '测试群'}
    ]
    await _set_tenant(db_session_factory, max_channel_accounts=1)
    second = await _wizard(client, zhang_web, name='第二助手')
    assert second.status_code == 201, second.text
    second_id = second.json()['id']
    before_scan = len(captured)
    second_scan = await client.post(
        f'{HUB}/{second_id}/channels/feishu/bind',
        headers=auth_headers(zhang_web),
        json={'action': 'scan'},
    )
    assert second_scan.status_code == 400
    assert '配额' in second_scan.text
    after_scan = len(captured)
    assert after_scan == before_scan
    async with db_session_factory() as db:
        assert (
            await db.scalar(
                select(AgentChannelAccount).where(
                    AgentChannelAccount.tenant_id == DEFAULT_TENANT_ID,
                    AgentChannelAccount.mount_id == UUID(second_id),
                )
            )
            is None
        )
    unlinked = await bind(zhang_web, {'action': 'unlink'})
    assert unlinked.status_code == 200 and unlinked.json()['state'] == 'idle'
    async with db_session_factory() as db:
        row = await db.scalar(
            select(AgentChannelAccount).where(
                AgentChannelAccount.tenant_id == DEFAULT_TENANT_ID,
                AgentChannelAccount.mount_id == UUID(mount_id),
                AgentChannelAccount.platform == 'feishu',
            )
        )
        assert row.status == 'unconfigured'
        assert row.credentials_encrypted == ''
        assert row.external_app_id is None
        assert row.account_label == ''
    before_scan = len(captured)
    second_scan = await client.post(
        f'{HUB}/{second_id}/channels/feishu/bind',
        headers=auth_headers(zhang_web),
        json={'action': 'scan'},
    )
    assert second_scan.status_code == 200
    after_scan = len(captured)
    assert after_scan == before_scan + 1
    async with db_session_factory() as db:
        row = await db.scalar(
            select(AgentChannelAccount).where(
                AgentChannelAccount.tenant_id == DEFAULT_TENANT_ID,
                AgentChannelAccount.mount_id == UUID(second_id),
            )
        )
        assert row is not None and row.status == 'pending'
    await _set_tenant(db_session_factory, max_channel_accounts=5)
    second_verify = await client.post(
        f'{HUB}/{second_id}/channels/feishu/bind',
        headers=auth_headers(zhang_web),
        json={'action': 'verify', 'app_id': 'cli_test_bot', 'app_secret': secret_sentinel},
    )
    assert second_verify.status_code == 200, second_verify.text
    conflict = await bind(
        zhang_web, {'action': 'verify', 'app_id': 'cli_test_bot', 'app_secret': secret_sentinel}
    )
    assert conflict.status_code == 409
    assert secret_sentinel not in conflict.text

    async def set_token_active(active: bool):
        async with db_session_factory() as db:
            token = await db.get(AgentToken, token_id)
            token.is_active = active
            await db.commit()

    await set_token_active(False)
    inactive_scan = await client.post(
        f'{HUB}/{mount_id}/channels/feishu/bind',
        headers=auth_headers(zhang_web),
        json={'action': 'scan'},
    )
    assert inactive_scan.status_code == 400
    assert (await bind(zhang_web, {'action': 'unlink'})).status_code == 200
    async with db_session_factory() as db:
        audits = (
            await db.scalars(
                select(AuditLog).where(
                    AuditLog.tenant_id == DEFAULT_TENANT_ID,
                    AuditLog.action.like('agent_hub.channel_%'),
                )
            )
        ).all()
        actions = {log.action for log in audits}
        assert {
            'agent_hub.channel_scan',
            'agent_hub.channel_verify',
            'agent_hub.channel_confirm',
            'agent_hub.channel_chats',
            'agent_hub.channel_unlink',
        } <= actions
        assert all((log.actor_user_id == UUID(zhang['id']) for log in audits))
        assert all((log.auth_mode == 'web_session' for log in audits))
        serialized = json.dumps([log.detail_json for log in audits], ensure_ascii=False)
        assert secret_sentinel not in serialized
        assert token_hash not in serialized


async def test_channel_bind_quota_precheck_blocks_scan_verify_confirm_before_hermes(
    client, db_session_factory, monkeypatch
):
    zhang_web, _ = await login_user(client, 'zhangsan', 'User@123456')
    first = await _wizard(client, zhang_web, name='已有通道助手')
    second = await _wizard(client, zhang_web, name='末席助手')
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    first_id = first.json()['id']
    second_id = second.json()['id']
    settings = get_settings()
    monkeypatch.setattr(settings, 'internal_service_token', 'k' * 48)
    captured = []
    secret_sentinel = 'feishu-prequota-secret-123'

    async def send(self, request, **kwargs):
        if request.url.path != '/manage':
            return await original(self, request, **kwargs)
        body = json.loads(request.content)
        captured.append((request.headers.get('X-Mount-ID'), body['action']))
        if body['action'] == 'scan':
            return httpx.Response(
                200,
                json={
                    'state': 'waiting',
                    'session_id': str(uuid4()),
                    'qr_png': 'aGVsbG8=',
                    'expires_in': 300,
                    'interval': 2,
                },
            )
        if body['action'] == 'confirm':
            return httpx.Response(
                200,
                json={
                    'state': 'linked',
                    'bot_name': '测试机器人',
                    'app_id': 'cli_test_bot',
                    'online': True,
                },
            )
        return httpx.Response(200, json={'state': 'idle'})

    original = httpx.AsyncClient.send
    monkeypatch.setattr(httpx.AsyncClient, 'send', send)
    await _set_tenant(db_session_factory, max_channel_accounts=1)
    first_scan = await client.post(
        f'{HUB}/{first_id}/channels/feishu/bind',
        headers=auth_headers(zhang_web),
        json={'action': 'scan'},
    )
    assert first_scan.status_code == 200, first_scan.text
    assert captured == [(str(UUID(first_id)), 'scan')]
    blocked_payloads = (
        {'action': 'scan'},
        {'action': 'verify', 'app_id': 'cli_other_bot', 'app_secret': secret_sentinel},
        {'action': 'confirm', 'session_id': str(uuid4())},
    )
    for payload in blocked_payloads:
        before = len(captured)
        resp = await client.post(
            f'{HUB}/{second_id}/channels/feishu/bind', headers=auth_headers(zhang_web), json=payload
        )
        assert resp.status_code == 400, resp.text
        assert '配额' in resp.text
        assert len(captured) == before
        assert secret_sentinel not in resp.text
    async with db_session_factory() as db:
        assert (
            await db.scalar(
                select(AgentChannelAccount).where(
                    AgentChannelAccount.tenant_id == DEFAULT_TENANT_ID,
                    AgentChannelAccount.mount_id == UUID(second_id),
                )
            )
            is None
        )
    before = len(captured)
    existing_confirm = await client.post(
        f'{HUB}/{first_id}/channels/feishu/bind',
        headers=auth_headers(zhang_web),
        json={'action': 'confirm', 'session_id': str(uuid4())},
    )
    assert existing_confirm.status_code == 200, existing_confirm.text
    assert len(captured) == before + 1
    assert captured[-1] == (str(UUID(first_id)), 'confirm')
    async with db_session_factory() as db:
        row = await db.scalar(
            select(AgentChannelAccount).where(
                AgentChannelAccount.tenant_id == DEFAULT_TENANT_ID,
                AgentChannelAccount.mount_id == UUID(first_id),
                AgentChannelAccount.platform == 'feishu',
            )
        )
        assert row is not None and row.status == 'connected'


async def test_channel_bind_concurrent_last_slot_reserves_single_account(
    client, db_session_factory, monkeypatch
):
    zhang_web, _ = await login_user(client, 'zhangsan', 'User@123456')
    first = await _wizard(client, zhang_web, name='并发助手一')
    second = await _wizard(client, zhang_web, name='并发助手二')
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    first_id = first.json()['id']
    second_id = second.json()['id']
    settings = get_settings()
    monkeypatch.setattr(settings, 'internal_service_token', 'k' * 48)
    captured = []

    async def send(self, request, **kwargs):
        if request.url.path != '/manage':
            return await original(self, request, **kwargs)
        body = json.loads(request.content)
        captured.append((request.headers.get('X-Mount-ID'), body['action']))
        await asyncio.sleep(0.2)
        return httpx.Response(
            200,
            json={
                'state': 'waiting',
                'session_id': str(uuid4()),
                'qr_png': 'aGVsbG8=',
                'expires_in': 300,
                'interval': 2,
            },
        )

    original = httpx.AsyncClient.send
    monkeypatch.setattr(httpx.AsyncClient, 'send', send)
    await _set_tenant(db_session_factory, max_channel_accounts=1)

    async def scan(mount_id: str):
        return await client.post(
            f'{HUB}/{mount_id}/channels/feishu/bind',
            headers=auth_headers(zhang_web),
            json={'action': 'scan'},
        )

    responses = await asyncio.gather(scan(first_id), scan(second_id))
    assert sorted((resp.status_code for resp in responses)) == [200, 400]
    rejected = next((resp for resp in responses if resp.status_code == 400))
    assert '配额' in rejected.text
    assert len(captured) == 1 and captured[0][1] == 'scan'
    async with db_session_factory() as db:
        rows = (
            await db.scalars(
                select(AgentChannelAccount).where(
                    AgentChannelAccount.tenant_id == DEFAULT_TENANT_ID,
                    AgentChannelAccount.platform == 'feishu',
                )
            )
        ).all()
        assert len(rows) == 1 and rows[0].status == 'pending'
        assert str(rows[0].mount_id) == captured[0][0]


async def test_channel_bind_failure_releases_reserved_slot_and_preserves_existing(
    client, db_session_factory, monkeypatch
):
    zhang_web, _ = await login_user(client, 'zhangsan', 'User@123456')
    first = await _wizard(client, zhang_web, name='失败释放助手')
    second = await _wizard(client, zhang_web, name='后续助手')
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    first_id = first.json()['id']
    second_id = second.json()['id']
    settings = get_settings()
    monkeypatch.setattr(settings, 'internal_service_token', 'k' * 48)
    captured = []
    failure = {'action': None, 'network': False}
    old_secret = 'feishu-old-secret-123'
    new_secret = 'feishu-new-secret-456'

    async def send(self, request, **kwargs):
        if request.url.path != '/manage':
            return await original(self, request, **kwargs)
        body = json.loads(request.content)
        action = body['action']
        captured.append((request.headers.get('X-Mount-ID'), action))
        if failure['action'] == action:
            if failure['network']:
                raise httpx.ConnectError('fake hermes unavailable')
            return httpx.Response(503, json={'detail': 'fake hermes failure'})
        if action == 'scan':
            return httpx.Response(
                200,
                json={
                    'state': 'waiting',
                    'session_id': str(uuid4()),
                    'qr_png': 'aGVsbG8=',
                    'expires_in': 300,
                    'interval': 2,
                },
            )
        if action == 'verify':
            return httpx.Response(
                200,
                json={
                    'state': 'ready',
                    'session_id': str(uuid4()),
                    'bot_name': '测试机器人',
                    'app_id': 'cli_release_bot',
                    'expires_in': 300,
                },
            )
        if action == 'confirm':
            return httpx.Response(200, json={'state': 'linked', 'app_id': 'cli_release_bot'})
        if action == 'unlink':
            return httpx.Response(200, json={'state': 'idle'})
        return httpx.Response(200, json={'state': 'idle'})

    original = httpx.AsyncClient.send
    monkeypatch.setattr(httpx.AsyncClient, 'send', send)
    await _set_tenant(db_session_factory, max_channel_accounts=1)

    async def bind(mount_id: str, payload: dict):
        return await client.post(
            f'{HUB}/{mount_id}/channels/feishu/bind', headers=auth_headers(zhang_web), json=payload
        )

    async def first_row():
        async with db_session_factory() as db:
            return await db.scalar(
                select(AgentChannelAccount).where(
                    AgentChannelAccount.tenant_id == DEFAULT_TENANT_ID,
                    AgentChannelAccount.mount_id == UUID(first_id),
                    AgentChannelAccount.platform == 'feishu',
                )
            )

    failure.update(action='scan', network=False)
    before = len(captured)
    failed_scan = await bind(first_id, {'action': 'scan'})
    assert failed_scan.status_code == 502, failed_scan.text
    assert len(captured) == before + 1
    assert await first_row() is None
    failure.update(action=None, network=False)
    assert (await bind(first_id, {'action': 'scan'})).status_code == 200
    verified = await bind(
        first_id, {'action': 'verify', 'app_id': 'cli_release_bot', 'app_secret': old_secret}
    )
    assert verified.status_code == 200, verified.text
    unlinked = await bind(first_id, {'action': 'unlink'})
    assert unlinked.status_code == 200 and unlinked.json()['state'] == 'idle'
    failure.update(action='verify', network=False)
    failed_verify = await bind(
        first_id, {'action': 'verify', 'app_id': 'cli_release_bot', 'app_secret': new_secret}
    )
    assert failed_verify.status_code == 502, failed_verify.text
    assert new_secret not in failed_verify.text
    row = await first_row()
    assert row is not None and row.status == 'unconfigured'
    assert row.credentials_encrypted == '' and row.external_app_id is None
    failure.update(action='confirm', network=True)
    failed_confirm = await bind(first_id, {'action': 'confirm', 'session_id': str(uuid4())})
    assert failed_confirm.status_code == 502, failed_confirm.text
    row = await first_row()
    assert row is not None and row.status == 'unconfigured'
    assert row.credentials_encrypted == '' and row.external_app_id is None
    failure.update(action=None, network=False)
    second_scan = await bind(second_id, {'action': 'scan'})
    assert second_scan.status_code == 200, second_scan.text
    second_verify = await bind(
        second_id, {'action': 'verify', 'app_id': 'cli_release_bot', 'app_secret': old_secret}
    )
    assert second_verify.status_code == 200, second_verify.text
    failure.update(action='verify', network=False)
    failed_update = await bind(
        second_id, {'action': 'verify', 'app_id': 'cli_release_bot', 'app_secret': new_secret}
    )
    assert failed_update.status_code == 502, failed_update.text
    assert new_secret not in failed_update.text
    async with db_session_factory() as db:
        row = await db.scalar(
            select(AgentChannelAccount).where(
                AgentChannelAccount.tenant_id == DEFAULT_TENANT_ID,
                AgentChannelAccount.mount_id == UUID(second_id),
                AgentChannelAccount.platform == 'feishu',
            )
        )
        assert row is not None and row.status == 'pending'
        assert row.external_app_id == 'cli_release_bot'
        decrypted = decrypt_secret(row.credentials_encrypted)
        assert old_secret in decrypted
        assert new_secret not in decrypted


async def test_channel_bind_cancel_and_unlink_release_slot(client, db_session_factory, monkeypatch):
    zhang_web, _ = await login_user(client, 'zhangsan', 'User@123456')
    first = await _wizard(client, zhang_web, name='取消助手')
    second = await _wizard(client, zhang_web, name='解绑助手')
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    first_id = first.json()['id']
    second_id = second.json()['id']
    settings = get_settings()
    monkeypatch.setattr(settings, 'internal_service_token', 'k' * 48)
    secret_sentinel = 'feishu-cancel-secret-123'

    async def send(self, request, **kwargs):
        if request.url.path != '/manage':
            return await original(self, request, **kwargs)
        body = json.loads(request.content)
        action = body['action']
        if action == 'scan':
            return httpx.Response(
                200,
                json={
                    'state': 'waiting',
                    'session_id': str(uuid4()),
                    'qr_png': 'aGVsbG8=',
                    'expires_in': 300,
                    'interval': 2,
                },
            )
        if action == 'verify':
            return httpx.Response(
                200,
                json={
                    'state': 'ready',
                    'bot_name': '测试机器人',
                    'app_id': 'cli_cancel_bot',
                    'expires_in': 300,
                },
            )
        return httpx.Response(200, json={'state': 'idle'})

    original = httpx.AsyncClient.send
    monkeypatch.setattr(httpx.AsyncClient, 'send', send)
    await _set_tenant(db_session_factory, max_channel_accounts=1)
    for action_payload in (
        {'action': 'scan'},
        {'action': 'verify', 'app_id': 'cli_cancel_bot', 'app_secret': secret_sentinel},
    ):
        resp = await client.post(
            f'{HUB}/{first_id}/channels/feishu/bind',
            headers=auth_headers(zhang_web),
            json=action_payload,
        )
        assert resp.status_code == 200, resp.text
    cancelled = await client.post(
        f'{HUB}/{first_id}/channels/feishu/bind',
        headers=auth_headers(zhang_web),
        json={'action': 'cancel', 'session_id': str(uuid4())},
    )
    assert cancelled.status_code == 200, cancelled.text
    async with db_session_factory() as db:
        row = await db.scalar(
            select(AgentChannelAccount).where(
                AgentChannelAccount.tenant_id == DEFAULT_TENANT_ID,
                AgentChannelAccount.mount_id == UUID(first_id),
                AgentChannelAccount.platform == 'feishu',
            )
        )
        assert row is not None and row.status == 'unconfigured'
        assert row.credentials_encrypted == ''
        assert row.external_app_id is None
        assert row.account_label == ''
    second_scan = await client.post(
        f'{HUB}/{second_id}/channels/feishu/bind',
        headers=auth_headers(zhang_web),
        json={'action': 'scan'},
    )
    assert second_scan.status_code == 200, second_scan.text
    unlinked = await client.post(
        f'{HUB}/{second_id}/channels/feishu/bind',
        headers=auth_headers(zhang_web),
        json={'action': 'unlink'},
    )
    assert unlinked.status_code == 200 and unlinked.json()['state'] == 'idle'
    async with db_session_factory() as db:
        row = await db.scalar(
            select(AgentChannelAccount).where(
                AgentChannelAccount.tenant_id == DEFAULT_TENANT_ID,
                AgentChannelAccount.mount_id == UUID(second_id),
                AgentChannelAccount.platform == 'feishu',
            )
        )
        assert row is not None and row.status == 'unconfigured'
        audits = (
            await db.scalars(
                select(AuditLog).where(
                    AuditLog.tenant_id == DEFAULT_TENANT_ID,
                    AuditLog.action.in_(['agent_hub.channel_cancel', 'agent_hub.channel_unlink']),
                )
            )
        ).all()
        assert {log.action for log in audits} == {
            'agent_hub.channel_cancel',
            'agent_hub.channel_unlink',
        }
        assert all((secret_sentinel not in json.dumps(log.detail_json) for log in audits))


async def test_agent_delete_soft_delete_revokes_hides_and_keeps_audit(client, db_session_factory):
    zhang_web, zhang = await login_user(client, 'zhangsan', 'User@123456')
    sub_web, _ = await login_user(client, 'subadmin', 'SubAdmin@123')
    first = await _wizard(
        client,
        zhang_web,
        name='待删除助手',
        delegation_grants=[
            {'scope_key': 'kb:search', 'constraint_json': {}, 'require_passphrase': False}
        ],
        confirmed_in_web=True,
    )
    assert first.status_code == 201, first.text
    mount_id = first.json()['id']
    assert first.json()['runtime_token_ready'] is True
    second = await _wizard(client, zhang_web, name='保留助手')
    assert second.status_code == 201, second.text
    assert (
        await client.delete(f'{HUB}/{mount_id}', headers=auth_headers(sub_web))
    ).status_code == 403
    deleted = await client.delete(f'{HUB}/{mount_id}', headers=auth_headers(zhang_web))
    assert deleted.status_code == 204, deleted.text
    assert (
        await client.delete(f'{HUB}/{mount_id}', headers=auth_headers(zhang_web))
    ).status_code == 404
    rows = (await client.get(HUB, headers=auth_headers(zhang_web))).json()
    ids = [row['id'] for row in rows]
    assert mount_id not in ids and second.json()['id'] in ids
    async with db_session_factory() as db:
        mount = await db.get(StewardMount, UUID(mount_id))
        token = await db.get(AgentToken, mount.service_agent_token_id)
        persona = await db.get(AgentPersona, mount.persona_id)
        grants = (
            await db.scalars(
                select(AgentDelegationGrant).where(AgentDelegationGrant.agent_token_id == token.id)
            )
        ).all()
        assignments = (
            await db.scalars(select(AgentAssignment).where(AgentAssignment.mount_id == mount.id))
        ).all()
        audits = (
            await db.scalars(select(AuditLog).where(AuditLog.action == 'agent_hub.agent_delete'))
        ).all()
    assert mount.deleted_at is not None and mount.status == 'disabled'
    assert token.is_active is False and token.token_secret_encrypted is None
    assert grants and all((g.revoked_at is not None and g.is_enabled is False for g in grants))
    assert persona.deleted_at is not None and persona.status == 'disabled'
    assert list(assignments) == []
    assert len(audits) == 1 and audits[0].target_id == UUID(mount_id)
    assert all((log.actor_user_id == UUID(zhang['id']) for log in audits))
    await _set_tenant(db_session_factory, max_agents=1)
    assert (await _wizard(client, zhang_web, name='超配额助手')).status_code == 400
    second_id = second.json()['id']
    assert (
        await client.delete(f'{HUB}/{second_id}', headers=auth_headers(zhang_web))
    ).status_code == 204
    third = await _wizard(client, zhang_web, name='重建助手')
    assert third.status_code == 201, third.text


async def test_agent_delete_blocked_when_referenced_by_channel_binding(client, db_session_factory):
    zhang_web, _ = await login_user(client, 'zhangsan', 'User@123456')
    created = await _wizard(client, zhang_web, name='通道引用助手')
    assert created.status_code == 201, created.text
    mount_id = created.json()['id']
    async with db_session_factory() as db:
        db.add(
            ChannelBinding(
                tenant_id=DEFAULT_TENANT_ID,
                platform='feishu_group',
                external_chat_id='oc_ref_mount',
                display_name='引用该助手的群',
                primary_broadcaster_mount_id=UUID(mount_id),
                responder_mount_ids_json=[mount_id],
                enabled=False,
            )
        )
        await db.commit()
    blocked = await client.delete(f'{HUB}/{mount_id}', headers=auth_headers(zhang_web))
    assert blocked.status_code == 409
    assert '通道' in blocked.text


async def test_internal_runtime_token_requires_encrypted_per_mount_secret(
    client, db_session_factory, monkeypatch
):
    zhang_web, _ = await login_user(client, 'zhangsan', 'User@123456')
    settings = get_settings()
    monkeypatch.setattr(settings, 'internal_service_token', 's' * 40)
    monkeypatch.delenv('DRAWER_AGENT_TOKEN', raising=False)
    created = await _wizard(client, zhang_web, name='运行时令牌助手')
    assert created.status_code == 201, created.text
    mount_id = created.json()['id']
    async with db_session_factory() as db:
        mount = await db.get(StewardMount, UUID(mount_id))
        token = await db.get(AgentToken, mount.service_agent_token_id)
        raw = decrypt_secret(token.token_secret_encrypted)
        assert raw.startswith('dh_ag_')
        token.token_secret_encrypted = None
        await db.commit()
    url = f'{HUB}/internal/runtime-token/{mount_id}'
    svc = {'X-Service-Token': 's' * 40}
    assert (await client.get(url)).status_code == 401
    assert (await client.get(url, headers={'X-Service-Token': 'wrong'})).status_code == 401
    unavailable = await client.get(url, headers=svc)
    assert unavailable.status_code == 409 and raw not in unavailable.text
    async with db_session_factory() as db:
        token = await db.get(AgentToken, token.id)
        token.token_secret_encrypted = encrypt_secret(raw)
        await db.commit()
    ok = await client.get(url, headers=svc)
    assert ok.status_code == 200
    assert ok.json()['runtime_token'] == raw
    assert ok.headers['cache-control'] == 'no-store'
    assert raw not in (await client.get(HUB, headers=auth_headers(zhang_web))).text
    listed = (await client.get(HUB, headers=auth_headers(zhang_web))).json()
    item = next((row for row in listed if row['id'] == mount_id))
    assert item['runtime_token_ready'] is True


async def test_default_owner_limit_and_tenant_override(client, db_session_factory):
    admin, _ = await login_user(client, 'admin', 'Admin@123456')
    web, _ = await login_user(client, 'zhangsan', 'User@123456')
    await _provider(client, admin)
    for i in range(3):
        result = await _wizard(client, web, name=f'助理{i}', persona_name=f'角色{i}')
        assert result.status_code == 201, result.text
    assert (await _wizard(client, web)).status_code == 400
    await _set_tenant(db_session_factory, settings_json={'max_assistants_per_user': 4})
    assert (await _wizard(client, web)).status_code == 201


async def test_agent_model_connectivity_probe_endpoint(client, db_session_factory, monkeypatch):
    from app.api.routes import agents_hub

    admin_web, _ = await login_user(client, 'admin', 'Admin@123456')
    zhang_web, _ = await login_user(client, 'zhangsan', 'User@123456')
    provider = await _provider(
        client, admin_web, model_id='pool-model', api_key='sk-pool-probe-secret-123'
    )
    mount = (await _wizard(client, zhang_web, name='连通测试助手')).json()
    mount_id = mount['id']
    calls: list[dict] = []

    async def fake_probe(**kwargs):
        calls.append(kwargs)
        return ('ok', '连通成功 (200, 42 ms)')

    monkeypatch.setattr(agents_hub, '_probe_openai_endpoint', fake_probe)
    # Pool mode probes tenant default / selected provider
    pool_ok = await client.post(
        f'{HUB}/{mount_id}/model/test',
        headers=auth_headers(zhang_web),
        json={
            'model_provider_id': provider['id'],
            'model_override_json': {},
            'clear_api_key': True,
        },
    )
    assert pool_ok.status_code == 200, pool_ok.text
    assert pool_ok.json()['status'] == 'ok'
    assert calls[-1]['model_id'] == 'pool-model'
    assert calls[-1]['api_key'] == 'sk-pool-probe-secret-123'
    assert 'sk-pool-probe-secret-123' not in pool_ok.text

    # Save custom override and verify subsequent probe reuses stored key at same endpoint
    saved = await client.put(
        f'{HUB}/{mount_id}/model',
        headers=auth_headers(zhang_web),
        json={
            'base_url': 'https://8.8.8.8/v1',
            'model_id': 'deepseek-v4.1-flash',
            'api_protocol': 'openai_chat',
            'api_key': 'sk-custom-probe-secret-456',
        },
    )
    assert saved.status_code == 200, saved.text
    custom_ok = await client.post(
        f'{HUB}/{mount_id}/model/test',
        headers=auth_headers(zhang_web),
        json={
            'model_provider_id': None,
            'model_override_json': {
                'base_url': 'https://8.8.8.8/v1',
                'model_id': 'deepseek-v4.1-flash',
                'api_protocol': 'openai_chat',
            },
        },
    )
    assert custom_ok.status_code == 200, custom_ok.text
    assert calls[-1]['api_key'] == 'sk-custom-probe-secret-456'
    assert 'sk-custom-probe-secret-456' not in custom_ok.text

    # Employee cannot probe loopback SSRF target
    ssrf = await client.post(
        f'{HUB}/{mount_id}/model/test',
        headers=auth_headers(zhang_web),
        json={
            'model_provider_id': None,
            'model_override_json': {'base_url': 'http://127.0.0.1:8000/v1', 'model_id': 'local'},
        },
    )
    assert ssrf.status_code == 400


async def test_personal_multi_model_profiles_crud_switching_and_isolation(client, monkeypatch):
    zhang_web, _ = await login_user(client, 'zhangsan', 'User@123456')
    sub_web, _ = await login_user(client, 'subadmin', 'SubAdmin@123')
    calls = []

    async def fake_probe(**kwargs):
        calls.append(kwargs)
        return 'ok', f"OK {kwargs['model_id']} {kwargs['api_key']}"

    monkeypatch.setattr('app.api.routes.agents_hub._probe_openai_endpoint', fake_probe)

    # Save two reusable personal custom models
    m1 = await client.post(
        f'{HUB}/my-models',
        headers=auth_headers(zhang_web),
        json={
            'name': 'DeepSeek 个人 Key',
            'base_url': 'https://8.8.8.8/v1',
            'model_id': 'deepseek-chat',
            'api_protocol': 'openai_chat',
            'api_key': 'sk-zhang-secret-one-1111',
        },
    )
    m2 = await client.post(
        f'{HUB}/my-models',
        headers=auth_headers(zhang_web),
        json={
            'name': 'Qwen 个人 Key',
            'base_url': 'https://1.1.1.1/v1',
            'model_id': 'qwen-plus',
            'api_protocol': 'openai_responses',
            'api_key': 'sk-zhang-secret-two-2222',
        },
    )
    assert m1.status_code == 201 and m2.status_code == 201
    assert 'sk-zhang-secret-one-1111' not in m1.text and m1.json()['has_api_key'] is True
    p1, p2 = m1.json()['id'], m2.json()['id']

    # Isolated per user: subadmin cannot list, use, or delete zhangsan's models
    assert (await client.get(f'{HUB}/my-models', headers=auth_headers(sub_web))).json() == []
    assert (
        await client.delete(f'{HUB}/my-models/{p1}', headers=auth_headers(sub_web))
    ).status_code == 404
    assert (
        await client.post(
            f'{HUB}/wizard',
            headers=auth_headers(sub_web),
            json={
                'name': '偷用别人Key',
                'mount_scope': 'user_personal_hosted',
                'personal_model_id': p1,
            },
        )
    ).status_code == 404

    # Create assistant directly referencing personal_model_id p1, then switch to p2
    created = await client.post(
        f'{HUB}/wizard',
        headers=auth_headers(zhang_web),
        json={
            'name': '多模型测试助手',
            'mount_scope': 'user_personal_hosted',
            'personal_model_id': p1,
        },
    )
    assert created.status_code == 201, created.text
    mount_id = created.json()['mount_id']
    assert created.json()['model']['personal_model_id'] == p1
    assert created.json()['model']['model_id'] == 'deepseek-chat'
    assert 'sk-zhang-secret-one-1111' not in created.text

    switched = await client.put(
        f'{HUB}/{mount_id}/model', headers=auth_headers(zhang_web), json={'personal_model_id': p2}
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()['model']['personal_model_id'] == p2
    assert switched.json()['model']['model_id'] == 'qwen-plus'

    # Updating p2 propagates to bound mount and preserves key when omitted
    updated = await client.put(
        f'{HUB}/my-models/{p2}',
        headers=auth_headers(zhang_web),
        json={
            'name': 'Qwen Max 个人 Key',
            'base_url': 'https://1.1.1.1/v1',
            'model_id': 'qwen-max',
            'api_protocol': 'openai_responses',
        },
    )
    assert updated.status_code == 200 and updated.json()['has_api_key'] is True
    listed = (await client.get(HUB, headers=auth_headers(zhang_web))).json()
    target = next(item for item in listed if item['mount_id'] == mount_id)
    assert (
        target['model']['model_id'] == 'qwen-max'
        and target['model']['personal_model_name'] == 'Qwen Max 个人 Key'
    )

    # Probe saved profile reuses encrypted key and redacts it from response
    probed = await client.post(
        f'{HUB}/my-models/test', headers=auth_headers(zhang_web), json={'profile_id': p2}
    )
    assert probed.status_code == 200 and calls[-1]['api_key'] == 'sk-zhang-secret-two-2222'
    assert 'sk-zhang-secret-two-2222' not in probed.text

    # Deleting p2 detaches profile_id cleanly without breaking the mount
    assert (
        await client.delete(f'{HUB}/my-models/{p2}', headers=auth_headers(zhang_web))
    ).status_code == 204
    listed_after = (await client.get(HUB, headers=auth_headers(zhang_web))).json()
    target_after = next(item for item in listed_after if item['mount_id'] == mount_id)
    assert (
        target_after['model']['personal_model_id'] is None
        and target_after['model']['model_id'] == 'qwen-max'
    )
