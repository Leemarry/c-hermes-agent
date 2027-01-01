"""Backend-B acceptance tests for /api/v1/stewards management and export routes."""

import json
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4
from sqlalchemy import select
from app.models import (
    AgentPersona,
    AgentToken,
    AuditLog,
    ChannelBinding,
    Drawer,
    ExternalIdentityLink,
    StewardMount,
)
from app.schemas.steward import AgentPersonaOut, ChannelBindingOut, StewardExport, StewardMountOut
from test_phase1_invariants import auth_headers, login_user

PREFIX = '/api/v1/stewards'


async def test_feishu_web_owner_only_and_no_secret_echo(client, db_session_factory, monkeypatch):
    from app.core.config import get_settings
    from app.core.security import hash_agent_token
    import httpx

    web, _ = await login_user(client, 'admin', 'Admin@123456')
    sub, _ = await login_user(client, 'subadmin', 'SubAdmin@123')
    persona = await _persona(client, web)
    token = await _token(client, web)
    mount = await _mount(client, web, persona['id'], token['id'])
    path = f"{PREFIX}/mounts/{mount['id']}/feishu"

    async def post(who=web, **body):
        result = await client.post(
            path, headers=auth_headers(who), json=body or {'action': 'status'}
        )
        assert 'secret-value' not in result.text and token['raw_token'] not in result.text
        return result

    assert (await post(sub)).status_code == 403
    assert (await post(token['raw_token'])).status_code == 403
    assert (await post(action='verify', app_secret='secret-value')).status_code == 422
    assert (await post(action='poll')).status_code == 422
    settings = get_settings()
    monkeypatch.setattr(settings, 'internal_service_token', '')
    assert (await post()).status_code == 503
    monkeypatch.setattr(settings, 'internal_service_token', 'k' * 48)

    async def send(self, request, **kwargs):
        if request.url.path != '/manage':
            return await original(self, request, **kwargs)
        assert request.headers['X-Mount-ID'] == mount['id']
        assert request.headers['X-Token-Hash'] == hash_agent_token(token['raw_token'])
        assert request.headers['X-Service-Token'] == 'k' * 48
        if json.loads(request.content)['action'] == 'scan':
            return httpx.Response(502, text='secret-value')
        return httpx.Response(200, json={'state': 'idle', 'app_secret': 'secret-value'})

    original = httpx.AsyncClient.send
    monkeypatch.setattr(httpx.AsyncClient, 'send', send)
    response = await post(action='verify', app_id='cli_test', app_secret='secret-value')
    assert response.status_code == 200 and response.json()['state'] == 'idle'
    assert response.headers['cache-control'] == 'no-store'
    assert (await post(action='scan')).status_code == 502
    await client.delete('/api/v1/agents/tokens/' + token['id'], headers=auth_headers(web))
    assert (await post(action='chats')).status_code == 400
    assert (await post(action='unlink')).status_code == 200
    async with db_session_factory() as db:
        audits = (
            await db.scalars(select(AuditLog).where(AuditLog.action.like('steward.feishu_%')))
        ).all()
        assert audits and 'secret-value' not in str([a.detail_json for a in audits])


ALL_SCOPES = [
    'kb:search',
    'file:read',
    'file:upload_personal',
    'file:submit_public',
    'access:request_join',
    'access:approve_owned',
    'governance:approve_access',
    'governance:approve_content',
]


async def _token(client, web, name='steward-token', agent_type='hermes', expires_days=30, token_kind='mount_runtime'):
    resp = await client.post(
        '/api/v1/agents/tokens',
        headers=auth_headers(web),
        json={
            'name': name,
            'agent_type': agent_type,
            'token_kind': token_kind,
            'expires_days': expires_days,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _persona(client, web, name='产品管家', **overrides):
    body = {'name': name, 'owner_scope': 'org_shared', 'role_preset': 'pm'}
    body.update(overrides)
    resp = await client.post(f'{PREFIX}/personas', headers=auth_headers(web), json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _mount_body(persona_id, token_id, **overrides):
    body = {
        'name': '产品管家挂载',
        'mount_scope': 'org_group',
        'runtime_type': 'hermes',
        'persona_id': persona_id,
        'service_agent_token_id': token_id,
        'allowed_scopes_json': list(ALL_SCOPES),
        'allowed_extension_slots_json': [],
        'status': 'disabled',
    }
    body.update(overrides)
    return body


async def _mount(client, web, persona_id, token_id, **overrides):
    resp = await client.post(
        f'{PREFIX}/mounts',
        headers=auth_headers(web),
        json=_mount_body(persona_id, token_id, **overrides),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _binding_body(drawer_ids, mount_id, **overrides):
    body = {
        'platform': 'feishu_group',
        'external_chat_id': 'oc_matrix',
        'external_identity_link_id': None,
        'display_name': '研发群',
        'bound_drawer_ids_json': list(drawer_ids),
        'owner_mode': 'external_steward',
        'primary_broadcaster_mount_id': mount_id,
        'responder_mount_ids_json': [mount_id] if mount_id else [],
        'max_agent_hops': 2,
        'realtime_broadcast_enabled': False,
        'allow_ingest_files': False,
        'enabled': True,
    }
    body.update(overrides)
    return body


async def _drawer_ids(db_session_factory):
    async with db_session_factory() as db:
        drawers = (await db.scalars(select(Drawer))).all()
    return drawers


async def test_persona_and_mount_crud_audit_and_scope_filters(client, db_session_factory):
    admin_web, admin = await login_user(client, 'admin', 'Admin@123456')
    admin_uid = UUID(admin['id'])
    token = await _token(client, admin_web)
    resp = await client.get(f'{PREFIX}/personas', headers=auth_headers(admin_web))
    assert resp.status_code == 200 and resp.json() == []
    persona = await _persona(client, admin_web)
    AgentPersonaOut.model_validate(persona)
    assert persona['owner_scope'] == 'org_shared' and persona['owner_user_id'] is None
    fingerprint = await _token(client, admin_web, name='other', agent_type='muse')
    async with db_session_factory() as db:
        personal_persona = AgentPersona(
            name='私密角色', owner_scope='user_personal', owner_user_id=admin_uid
        )
        db.add(personal_persona)
        await db.flush()
        db.add(
            StewardMount(
                name='个人自备挂载',
                mount_scope='user_personal_byo',
                runtime_type='hermes',
                persona_id=personal_persona.id,
                service_agent_token_id=UUID(fingerprint['id']),
                status='active',
            )
        )
        await db.commit()
        personal_persona_id = personal_persona.id
    listed = (await client.get(f'{PREFIX}/personas', headers=auth_headers(admin_web))).json()
    assert [p['id'] for p in listed] == [persona['id']]
    body = _mount_body(persona['id'], token['id'], status='disabled')
    created = await client.post(f'{PREFIX}/mounts', headers=auth_headers(admin_web), json=body)
    assert created.status_code == 201, created.text
    mount = created.json()
    StewardMountOut.model_validate(mount)
    assert mount['mount_scope'] == 'org_group' and mount['last_heartbeat_at'] is None
    assert token['raw_token'] not in created.text
    dup = await client.post(f'{PREFIX}/mounts', headers=auth_headers(admin_web), json=body)
    assert dup.status_code == 409
    bad_persona = await client.post(
        f'{PREFIX}/mounts',
        headers=auth_headers(admin_web),
        json=_mount_body(str(personal_persona_id), fingerprint['id']),
    )
    assert bad_persona.status_code == 403
    bad_scope = await client.post(
        f'{PREFIX}/mounts',
        headers=auth_headers(admin_web),
        json=_mount_body(
            persona['id'],
            token['id'],
            mount_scope='user_personal_hosted',
            runtime_type='self_runtime',
        ),
    )
    assert bad_scope.status_code == 403
    missing_persona = await client.post(
        f'{PREFIX}/mounts',
        headers=auth_headers(admin_web),
        json=_mount_body(str(uuid4()), token['id']),
    )
    assert missing_persona.status_code == 404
    mounts = (await client.get(f'{PREFIX}/mounts', headers=auth_headers(admin_web))).json()
    assert [m['id'] for m in mounts] == [mount['id']]
    updated_body = _mount_body(
        persona['id'], token['id'], name='产品管家挂载 v2', runtime_type='muse', status='active'
    )
    updated = await client.put(
        f"{PREFIX}/mounts/{mount['id']}", headers=auth_headers(admin_web), json=updated_body
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()['name'] == '产品管家挂载 v2'
    assert updated.json()['runtime_type'] == 'muse' and updated.json()['status'] == 'active'
    swap = await client.put(
        f"{PREFIX}/mounts/{mount['id']}",
        headers=auth_headers(admin_web),
        json=_mount_body(persona['id'], fingerprint['id']),
    )
    assert swap.status_code == 400
    async with db_session_factory() as db:
        row = await db.get(StewardMount, UUID(mount['id']))
        assert row.service_agent_token_id == UUID(token['id'])
    deleted = await client.delete(f"{PREFIX}/mounts/{mount['id']}", headers=auth_headers(admin_web))
    assert deleted.status_code == 204
    async with db_session_factory() as db:
        row = await db.get(StewardMount, UUID(mount['id']))
        assert row is not None and row.status == 'disabled'
        assert row.service_agent_token_id == UUID(token['id'])
    async with db_session_factory() as db:
        logs = (
            await db.scalars(
                select(AuditLog).where(AuditLog.target_type.in_(('agent_persona', 'steward_mount')))
            )
        ).all()
        actions = {log.action for log in logs}
        assert {
            'steward.persona_create',
            'steward.mount_create',
            'steward.mount_update',
            'steward.mount_disable',
        } <= actions
        assert all(
            (log.actor_user_id == admin_uid and log.auth_mode == 'web_session' for log in logs)
        )
        serialized = json.dumps([log.detail_json for log in logs], ensure_ascii=False)
        assert token['raw_token'] not in serialized


async def test_binding_crud_validation_and_disable_preserves_row(client, db_session_factory):
    admin_web, admin = await login_user(client, 'admin', 'Admin@123456')
    admin_uid = UUID(admin['id'])
    zhang_web, zhang = await login_user(client, 'zhangsan', 'User@123456')
    zhang_uid = UUID(zhang['id'])
    persona = await _persona(client, admin_web)
    token_a = await _token(client, admin_web, name='primary')
    token_b = await _token(client, admin_web, name='responder', agent_type='muse')
    mount_a = await _mount(client, admin_web, persona['id'], token_a['id'], name='主播报')
    mount_b = await _mount(client, admin_web, persona['id'], token_b['id'], name='响应角色')
    collab = await client.post(
        '/api/v1/drawers',
        headers=auth_headers(admin_web),
        json={'name': '总监管协同抽屉', 'drawer_type': 'collab', 'carve_quota_mb': 10},
    )
    assert collab.status_code == 201, collab.text
    dept = await client.post(
        '/api/v1/drawers',
        headers=auth_headers(admin_web),
        json={'name': '研发部公共抽屉', 'drawer_type': 'department'},
    )
    assert dept.status_code == 201, dept.text
    zhang_collab = await client.post(
        '/api/v1/drawers',
        headers=auth_headers(zhang_web),
        json={'name': '张三协同抽屉', 'drawer_type': 'collab', 'carve_quota_mb': 10},
    )
    assert zhang_collab.status_code == 201, zhang_collab.text
    drawers = await _drawer_ids(db_session_factory)
    public = next((d for d in drawers if d.visibility_mode == 'org_open'))
    personal = next(
        (d for d in drawers if d.owner_user_id == admin_uid and d.drawer_type == 'personal')
    )
    body = _binding_body(
        [str(public.id), collab.json()['id'], dept.json()['id']],
        mount_a['id'],
        responder_mount_ids_json=[mount_a['id'], mount_b['id']],
        max_agent_hops=3,
        realtime_broadcast_enabled=True,
        allow_ingest_files=True,
    )
    created = await client.post(f'{PREFIX}/bindings', headers=auth_headers(admin_web), json=body)
    assert created.status_code == 201, created.text
    binding = created.json()
    ChannelBindingOut.model_validate(binding)
    assert binding['responder_mount_ids_json'] == [mount_a['id'], mount_b['id']]
    assert binding['enabled'] is True and binding['max_agent_hops'] == 3
    async with db_session_factory() as db:
        row = await db.get(ChannelBinding, UUID(binding['id']))
        assert all((isinstance(v, str) for v in row.bound_drawer_ids_json))
        assert all((isinstance(v, str) for v in row.responder_mount_ids_json))
        assert isinstance(row.primary_broadcaster_mount_id, UUID)
        assert row.external_identity_link_id is None
        link = ExternalIdentityLink(
            user_id=zhang_uid,
            platform='feishu_dm',
            external_user_id='ou_private',
            verified_at=datetime.now(timezone.utc),
        )
        db.add(link)
        await db.flush()
        dm_binding = ChannelBinding(
            platform='feishu_dm',
            external_chat_id='oc_private_dm',
            external_identity_link_id=link.id,
            display_name='私聊',
            bound_drawer_ids_json=[str(personal.id)],
            enabled=True,
        )
        db.add(dm_binding)
        await db.commit()
        dm_binding_id = dm_binding.id
    listed = (await client.get(f'{PREFIX}/bindings', headers=auth_headers(admin_web))).json()
    assert [b['id'] for b in listed] == [binding['id']]
    duplicate = await client.post(f'{PREFIX}/bindings', headers=auth_headers(admin_web), json=body)
    assert duplicate.status_code == 409
    updated_body = body | {'display_name': '研发群 v2', 'max_agent_hops': 4}
    updated = await client.put(
        f"{PREFIX}/bindings/{binding['id']}", headers=auth_headers(admin_web), json=updated_body
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()['display_name'] == '研发群 v2' and updated.json()['max_agent_hops'] == 4
    second = await client.post(
        f'{PREFIX}/bindings',
        headers=auth_headers(admin_web),
        json=_binding_body([], None, external_chat_id='oc_second', enabled=False),
    )
    assert second.status_code == 201, second.text
    conflict = await client.put(
        f"{PREFIX}/bindings/{binding['id']}",
        headers=auth_headers(admin_web),
        json=updated_body | {'external_chat_id': 'oc_second'},
    )
    assert conflict.status_code == 409
    for forbidden_body, expected in [
        (
            _binding_body(
                [str(public.id)],
                mount_a['id'],
                platform='feishu_dm',
                external_identity_link_id=str(uuid4()),
            ),
            403,
        ),
        (_binding_body([str(personal.id)], mount_a['id']), 403),
        (_binding_body([zhang_collab.json()['id']], mount_a['id']), 403),
        (_binding_body([str(uuid4())], mount_a['id']), 404),
        (_binding_body([str(public.id)], str(uuid4())), 404),
    ]:
        resp = await client.post(
            f'{PREFIX}/bindings',
            headers=auth_headers(admin_web),
            json=forbidden_body | {'external_chat_id': f'oc_bad_{uuid4().hex[:6]}'},
        )
        assert resp.status_code == expected, resp.text
    group_with_identity = await client.post(
        f'{PREFIX}/bindings',
        headers=auth_headers(admin_web),
        json=_binding_body([str(public.id)], mount_a['id'])
        | {'external_identity_link_id': str(uuid4())},
    )
    assert group_with_identity.status_code == 422
    sub_web, _ = await login_user(client, 'subadmin', 'SubAdmin@123')
    sub_token = await _token(client, sub_web, name='sub-token', token_kind='user_agent')
    async with db_session_factory() as db:
        foreign_mount = StewardMount(
            name='他人挂载',
            mount_scope='org_group',
            runtime_type='hermes',
            persona_id=UUID(persona['id']),
            service_agent_token_id=UUID(sub_token['id']),
            status='active',
        )
        db.add(foreign_mount)
        await db.commit()
        foreign_mount_id = str(foreign_mount.id)
    foreign = await client.post(
        f'{PREFIX}/bindings',
        headers=auth_headers(admin_web),
        json=_binding_body([str(public.id)], foreign_mount_id)
        | {'external_chat_id': 'oc_foreign_mount'},
    )
    assert foreign.status_code == 403
    self_token = await _token(client, admin_web, name='self-runtime', agent_type='custom')
    self_mount = await _mount(
        client,
        admin_web,
        persona['id'],
        self_token['id'],
        name='自研运行时',
        runtime_type='self_runtime',
    )
    for mismatched in [
        _binding_body(
            [str(public.id)], mount_a['id'], owner_mode='self_runtime', external_chat_id='oc_mode_a'
        ),
        _binding_body([str(public.id)], self_mount['id'], external_chat_id='oc_mode_b'),
        _binding_body(
            [str(public.id)],
            self_mount['id'],
            owner_mode='self_runtime',
            responder_mount_ids_json=[self_mount['id'], mount_a['id']],
            external_chat_id='oc_mode_c',
        ),
        _binding_body(
            [str(public.id)],
            mount_a['id'],
            owner_mode='self_runtime',
            responder_mount_ids_json=[mount_a['id'], self_mount['id']],
            external_chat_id='oc_mode_d',
        ),
    ]:
        resp = await client.post(
            f'{PREFIX}/bindings', headers=auth_headers(admin_web), json=mismatched
        )
        assert resp.status_code == 400, resp.text
    self_binding = await client.post(
        f'{PREFIX}/bindings',
        headers=auth_headers(admin_web),
        json=_binding_body(
            [str(public.id)],
            self_mount['id'],
            owner_mode='self_runtime',
            responder_mount_ids_json=[self_mount['id']],
            external_chat_id='oc_self_mode',
        ),
    )
    assert self_binding.status_code == 201, self_binding.text
    break_external = await client.put(
        f"{PREFIX}/mounts/{mount_a['id']}",
        headers=auth_headers(admin_web),
        json=_mount_body(persona['id'], token_a['id'], runtime_type='self_runtime'),
    )
    assert break_external.status_code == 400
    break_self = await client.put(
        f"{PREFIX}/mounts/{self_mount['id']}",
        headers=auth_headers(admin_web),
        json=_mount_body(persona['id'], self_token['id'], runtime_type='hermes'),
    )
    assert break_self.status_code == 400
    flip = await client.put(
        f"{PREFIX}/bindings/{binding['id']}",
        headers=auth_headers(admin_web),
        json=updated_body | {'owner_mode': 'self_runtime', 'external_chat_id': 'oc_flip'},
    )
    assert flip.status_code == 400
    deleted = await client.delete(
        f"{PREFIX}/bindings/{binding['id']}", headers=auth_headers(admin_web)
    )
    assert deleted.status_code == 204
    after = (await client.get(f'{PREFIX}/bindings', headers=auth_headers(admin_web))).json()
    disabled = next((b for b in after if b['id'] == binding['id']))
    assert disabled['enabled'] is False
    async with db_session_factory() as db:
        row = await db.get(ChannelBinding, UUID(binding['id']))
        assert row is not None and row.enabled is False
        assert await db.get(AgentToken, UUID(token_a['id'])) is not None
    assert (
        await client.delete(f'{PREFIX}/bindings/{dm_binding_id}', headers=auth_headers(admin_web))
    ).status_code == 404
    async with db_session_factory() as db:
        logs = (
            await db.scalars(select(AuditLog).where(AuditLog.target_type == 'channel_binding'))
        ).all()
        actions = {log.action for log in logs}
        assert {
            'steward.binding_create',
            'steward.binding_update',
            'steward.binding_disable',
        } <= actions
        assert all((log.actor_user_id == admin_uid for log in logs))


async def test_export_requires_hermes_or_muse_and_never_contains_secrets(
    client, db_session_factory
):
    admin_web, admin = await login_user(client, 'admin', 'Admin@123456')
    admin_uid = UUID(admin['id'])
    persona = await _persona(client, admin_web, name='导出角色')
    hermes_token = await _token(client, admin_web, name='hermes')
    hermes_mount = await _mount(
        client, admin_web, persona['id'], hermes_token['id'], name='Hermes 管家'
    )
    muse_token = await _token(client, admin_web, name='muse', agent_type='muse')
    muse_mount = await _mount(
        client, admin_web, persona['id'], muse_token['id'], name='Muse 管家', runtime_type='muse'
    )
    custom_token = await _token(client, admin_web, name='custom', agent_type='custom')
    custom_mount = await _mount(
        client, admin_web, persona['id'], custom_token['id'], name='自研管家', runtime_type='custom'
    )
    drawers = await _drawer_ids(db_session_factory)
    public = next((d for d in drawers if d.visibility_mode == 'org_open'))
    binding = await client.post(
        f'{PREFIX}/bindings',
        headers=auth_headers(admin_web),
        json=_binding_body([str(public.id)], hermes_mount['id'], external_chat_id='oc_export'),
    )
    assert binding.status_code == 201, binding.text
    resp = await client.post(
        f"{PREFIX}/mounts/{hermes_mount['id']}/export", headers=auth_headers(admin_web)
    )
    assert resp.status_code == 200, resp.text
    exported = StewardExport.model_validate(resp.json())
    assert exported.mount_id == UUID(hermes_mount['id']) and exported.runtime_type == 'hermes'
    assert {'config.yaml', 'mcp-config.template.yaml', 'cron-presets.yaml', 'SKILL.md'} <= set(
        exported.files
    )
    assert all(
        (isinstance(name, str) and isinstance(text, str) for name, text in exported.files.items())
    )
    assert 'token_env: DRAWER_AGENT_TOKEN' in exported.files['config.yaml']
    assert 'mcp_servers:' in exported.files['mcp-config.template.yaml']
    assert str(public.id) in exported.files['config.yaml']
    cron = exported.files['cron-presets.yaml']
    assert 'morning-digest' in cron and 'evening-digest' in cron
    assert 'drawer_recent_digest' in cron
    assert 'pending_approvals_list' not in cron
    assert 'pending-approvals-reminder' not in cron
    serialized = json.dumps(exported.model_dump(mode='json'), ensure_ascii=False)
    for secret in [
        hermes_token['raw_token'],
        muse_token['raw_token'],
        custom_token['raw_token'],
        'dh_ag_',
    ]:
        assert secret not in serialized
    async with db_session_factory() as db:
        for token in await db.scalars(select(AgentToken)):
            assert token.token_hash not in serialized
    muse_resp = await client.post(
        f"{PREFIX}/mounts/{muse_mount['id']}/export", headers=auth_headers(admin_web)
    )
    assert muse_resp.status_code == 200 and muse_resp.json()['runtime_type'] == 'muse'
    assert (
        await client.post(
            f"{PREFIX}/mounts/{custom_mount['id']}/export", headers=auth_headers(admin_web)
        )
    ).status_code == 400
    assert (
        await client.post(f'{PREFIX}/mounts/{uuid4()}/export', headers=auth_headers(admin_web))
    ).status_code == 404
    other_token = await _token(client, admin_web, name='personal-byo')
    async with db_session_factory() as db:
        personal_persona = AgentPersona(
            name='个人', owner_scope='user_personal', owner_user_id=admin_uid
        )
        db.add(personal_persona)
        await db.flush()
        personal_mount = StewardMount(
            name='个人 BYO',
            mount_scope='user_personal_byo',
            runtime_type='hermes',
            persona_id=personal_persona.id,
            service_agent_token_id=UUID(other_token['id']),
            status='active',
        )
        db.add(personal_mount)
        await db.commit()
        personal_mount_id = personal_mount.id
    assert (
        await client.post(
            f'{PREFIX}/mounts/{personal_mount_id}/export', headers=auth_headers(admin_web)
        )
    ).status_code == 404
    async with db_session_factory() as db:
        export_log = await db.scalar(
            select(AuditLog).where(AuditLog.action == 'steward.mount_export')
        )
        assert export_log is not None and export_log.actor_user_id == admin_uid
        assert hermes_token['raw_token'] not in json.dumps(
            export_log.detail_json, ensure_ascii=False
        )


async def test_rejects_non_web_non_admin_and_cross_user_tokens(client):
    admin_web, _ = await login_user(client, 'admin', 'Admin@123456')
    sub_web, _ = await login_user(client, 'subadmin', 'SubAdmin@123')
    admin_token = await _token(client, admin_web, name='agent', token_kind='user_agent')
    sub_token = await _token(client, sub_web, name='sub-agent', token_kind='user_agent')
    persona = await _persona(client, admin_web)
    for method, path, body in [
        ('GET', f'{PREFIX}/personas', None),
        ('POST', f'{PREFIX}/personas', {'name': 'X', 'owner_scope': 'org_shared'}),
        ('GET', f'{PREFIX}/mounts', None),
        ('POST', f'{PREFIX}/mounts', _mount_body(persona['id'], admin_token['id'])),
        ('DELETE', f'{PREFIX}/mounts/{uuid4()}', None),
        ('POST', f'{PREFIX}/mounts/{uuid4()}/export', None),
        ('GET', f'{PREFIX}/bindings', None),
        ('POST', f'{PREFIX}/bindings', _binding_body([], None, enabled=False)),
        ('DELETE', f'{PREFIX}/bindings/{uuid4()}', None),
    ]:
        resp = await client.request(
            method, path, headers=auth_headers(admin_token['raw_token']), json=body
        )
        assert resp.status_code == 403, (method, path, resp.text)
    for method, path, body in [
        ('GET', f'{PREFIX}/personas', None),
        ('POST', f'{PREFIX}/personas', {'name': 'X', 'owner_scope': 'org_shared'}),
        ('GET', f'{PREFIX}/mounts', None),
        ('POST', f'{PREFIX}/mounts', _mount_body(persona['id'], sub_token['id'])),
        ('POST', f'{PREFIX}/mounts/{uuid4()}/export', None),
        ('GET', f'{PREFIX}/bindings', None),
        ('POST', f'{PREFIX}/bindings', _binding_body([], None, enabled=False)),
    ]:
        resp = await client.request(method, path, headers=auth_headers(sub_web), json=body)
        assert resp.status_code == 403, (method, path, resp.text)
    cross = await client.post(
        f'{PREFIX}/mounts',
        headers=auth_headers(admin_web),
        json=_mount_body(persona['id'], sub_token['id']),
    )
    assert cross.status_code == 403
    assert (await client.get(f'{PREFIX}/personas')).status_code == 401


async def test_persona_mount_fk_expiry_and_personal_scope_rules(client, db_session_factory):
    admin_web, admin = await login_user(client, 'admin', 'Admin@123456')
    admin_uid = UUID(admin['id'])
    drawers = await _drawer_ids(db_session_factory)
    personal = next(
        (d for d in drawers if d.owner_user_id == admin_uid and d.drawer_type == 'personal')
    )
    public = next((d for d in drawers if d.visibility_mode == 'org_open'))
    personal_owner = await client.post(
        f'{PREFIX}/personas',
        headers=auth_headers(admin_web),
        json={'name': '私密', 'owner_scope': 'user_personal', 'owner_user_id': str(admin_uid)},
    )
    assert personal_owner.status_code == 403
    personal_no_owner = await client.post(
        f'{PREFIX}/personas',
        headers=auth_headers(admin_web),
        json={'name': '私密', 'owner_scope': 'user_personal'},
    )
    assert personal_no_owner.status_code == 422
    private_drawer = await client.post(
        f'{PREFIX}/personas',
        headers=auth_headers(admin_web),
        json={
            'name': '非法抽屉',
            'owner_scope': 'org_shared',
            'default_drawer_ids_json': [str(personal.id)],
        },
    )
    assert private_drawer.status_code == 403
    unknown_drawer = await client.post(
        f'{PREFIX}/personas',
        headers=auth_headers(admin_web),
        json={
            'name': '未知抽屉',
            'owner_scope': 'org_shared',
            'default_drawer_ids_json': [str(uuid4())],
        },
    )
    assert unknown_drawer.status_code == 404
    unknown_model = await client.post(
        f'{PREFIX}/personas',
        headers=auth_headers(admin_web),
        json={'name': '未知模型', 'owner_scope': 'org_shared', 'preferred_model_id': str(uuid4())},
    )
    assert unknown_model.status_code == 404
    ok_persona = await client.post(
        f'{PREFIX}/personas',
        headers=auth_headers(admin_web),
        json={
            'name': '公开默认范围',
            'owner_scope': 'org_shared',
            'default_drawer_ids_json': [str(public.id)],
        },
    )
    assert ok_persona.status_code == 201, ok_persona.text
    assert ok_persona.json()['default_drawer_ids_json'] == [str(public.id)]
    expired = await _token(client, admin_web, name='expired')
    inactive = await _token(client, admin_web, name='inactive')
    active = await _token(client, admin_web, name='active')
    async with db_session_factory() as db:
        (await db.get(AgentToken, UUID(expired['id']))).expires_at = datetime.now(
            timezone.utc
        ) - timedelta(minutes=1)
        (await db.get(AgentToken, UUID(inactive['id']))).is_active = False
        await db.commit()
    for token_id, expected in [(expired['id'], 400), (inactive['id'], 400), (str(uuid4()), 404)]:
        resp = await client.post(
            f'{PREFIX}/mounts',
            headers=auth_headers(admin_web),
            json=_mount_body(ok_persona.json()['id'], token_id),
        )
        assert resp.status_code == expected, resp.text
    mount = await _mount(client, admin_web, ok_persona.json()['id'], active['id'])
    other_active = await _token(client, admin_web, name='other-active')
    swapped = await client.put(
        f"{PREFIX}/mounts/{mount['id']}",
        headers=auth_headers(admin_web),
        json=_mount_body(ok_persona.json()['id'], other_active['id'], name='试图换 Token'),
    )
    assert swapped.status_code == 400
    async with db_session_factory() as db:
        (await db.get(AgentToken, UUID(active['id']))).is_active = False
        await db.commit()
    reactivate = await client.put(
        f"{PREFIX}/mounts/{mount['id']}",
        headers=auth_headers(admin_web),
        json=_mount_body(
            ok_persona.json()['id'], active['id'], name='尝试重新启用', status='active'
        ),
    )
    assert reactivate.status_code == 400
    kept = await client.put(
        f"{PREFIX}/mounts/{mount['id']}",
        headers=auth_headers(admin_web),
        json=_mount_body(
            ok_persona.json()['id'], active['id'], name='保留原 Token', status='disabled'
        ),
    )
    assert kept.status_code == 200, kept.text
    assert kept.json()['service_agent_token_id'] == active['id']
    expiring = await _token(client, admin_web, name='expiring')
    expiring_mount = await _mount(
        client, admin_web, ok_persona.json()['id'], expiring['id'], name='即将到期挂载'
    )
    async with db_session_factory() as db:
        (await db.get(AgentToken, UUID(expiring['id']))).expires_at = datetime.now(
            timezone.utc
        ) - timedelta(minutes=1)
        await db.commit()
    expired_active = await client.put(
        f"{PREFIX}/mounts/{expiring_mount['id']}",
        headers=auth_headers(admin_web),
        json=_mount_body(ok_persona.json()['id'], expiring['id'], status='active'),
    )
    assert expired_active.status_code == 400
    expired_disabled = await client.put(
        f"{PREFIX}/mounts/{expiring_mount['id']}",
        headers=auth_headers(admin_web),
        json=_mount_body(ok_persona.json()['id'], expiring['id'], status='disabled'),
    )
    assert expired_disabled.status_code == 200, expired_disabled.text
    zhang_web, _ = await login_user(client, 'zhangsan', 'User@123456')
    zhang_collab = await client.post(
        '/api/v1/drawers',
        headers=auth_headers(zhang_web),
        json={'name': '张三私有协同', 'drawer_type': 'collab', 'carve_quota_mb': 10},
    )
    assert zhang_collab.status_code == 201, zhang_collab.text
    ticket = await client.post(
        '/api/v1/org/penetration-tickets',
        headers=auth_headers(admin_web),
        json={
            'target_drawer_id': zhang_collab.json()['id'],
            'ticket_type': 'compliance_audit',
            'reason': '测试穿透工单不得用于绑定',
            'valid_hours': 2,
        },
    )
    assert ticket.status_code == 201, ticket.text
    fresh_token = await _token(client, admin_web, name='fresh')
    fresh_mount = await _mount(client, admin_web, ok_persona.json()['id'], fresh_token['id'])
    denied = await client.post(
        f'{PREFIX}/bindings',
        headers=auth_headers(admin_web),
        json=_binding_body([zhang_collab.json()['id']], fresh_mount['id']),
    )
    assert denied.status_code == 403


async def test_only_super_admin_can_issue_mount_runtime_token(client):
    sub_web, _ = await login_user(client, 'subadmin', 'SubAdmin@123')
    denied = await client.post(
        '/api/v1/agents/tokens',
        headers=auth_headers(sub_web),
        json={'name': 'forbidden-mount-kind', 'agent_type': 'hermes', 'token_kind': 'mount_runtime'},
    )
    assert denied.status_code == 403, denied.text
    normal = await _token(client, sub_web, name='ordinary-agent', token_kind='user_agent')
    assert normal['token_kind'] == 'user_agent'


async def test_mount_rejects_user_agent_token_without_mutating_kind(client, db_session_factory):
    admin_web, _ = await login_user(client, 'admin', 'Admin@123456')
    persona = await _persona(client, admin_web)
    plain = await _token(client, admin_web, name='plain-kind', token_kind='user_agent')
    assert plain['token_kind'] == 'user_agent'
    rejected = await client.post(
        f'{PREFIX}/mounts',
        headers=auth_headers(admin_web),
        json=_mount_body(persona['id'], plain['id']),
    )
    assert rejected.status_code in (400, 403), rejected.text
    async with db_session_factory() as db:
        row = await db.get(AgentToken, UUID(plain['id']))
        assert row.token_kind == 'user_agent'
    mount_kind = await _token(client, admin_web, name='bound-kind', token_kind='mount_runtime')
    mount = await _mount(client, admin_web, persona['id'], mount_kind['id'])
    occupied = await client.post(
        f'{PREFIX}/mounts',
        headers=auth_headers(admin_web),
        json=_mount_body(persona['id'], mount_kind['id'], name='重复占用'),
    )
    assert occupied.status_code == 409, occupied.text
    async with db_session_factory() as db:
        assert (await db.get(StewardMount, UUID(mount['id']))).service_agent_token_id == UUID(
            mount_kind['id']
        )
