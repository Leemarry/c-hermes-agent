"""Exercise the real JSON-RPC boundary on a fresh Postgres."""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4
import pytest
from sqlalchemy import select
from app.models import (
    AgentAssignment,
    AgentPersona,
    AgentToken,
    AssetNode,
    AssetShare,
    AuditLog,
    ChannelBinding,
    Collection,
    CollectionGrant,
    DocumentChunk,
    Drawer,
    DrawerGrant,
    ExternalIdentityLink,
    OriginRecord,
    StewardMount,
    User,
    WikiPage,
    WikiRevision,
)
from test_phase1_invariants import auth_headers, login_user


async def call(
    client, token, name, args, context=None, *, denied=False, http_403=False, path='/api/v1/mcp'
):
    params = {'name': name, 'arguments': args}
    if context is not None:
        params['_meta'] = {'steward': context}
    response = await client.post(
        path,
        headers=auth_headers(token),
        json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': params},
    )
    if http_403:
        assert response.status_code == 403, response.text
        return
    assert response.status_code == 200, response.text
    result = response.json()['result']
    content = result['content'][0]['text']
    assert result['isError'] is denied, content
    if denied:
        assert '403' in content or '422' in content, content
        return
    return json.loads(content)


async def delegate(client, setup, *grants):
    response = await client.put(
        f'/api/v1/agents/tokens/{setup.token_id}/delegations',
        headers=auth_headers(setup.web),
        json={'confirmed_in_web': True, 'grants': list(grants)},
    )
    assert response.status_code == 200, response.text


def _persona_update_body(persona, **overrides):
    body = {
        'name': persona.name,
        'avatar': persona.avatar,
        'role_preset': persona.role_preset,
        'system_prompt': persona.system_prompt,
        'bound_skill_ids_json': list(persona.bound_skill_ids_json or []),
        'preferred_model_id': str(persona.preferred_model_id)
        if persona.preferred_model_id
        else None,
        'default_drawer_ids_json': list(persona.default_drawer_ids_json or []),
        'allowed_extension_slots_json': list(persona.allowed_extension_slots_json or []),
        'status': persona.status,
    }
    body.update(overrides)
    return body


async def test_mounted_persona_authorized_read_and_immediate_fail_closed(
    client, setup_mount, db_session_factory
):
    s = await setup_mount()
    admin_web = auth_headers(s.web)
    agent = auth_headers(s.token)
    authorized = await client.get('/api/v1/stewards/personas/authorized', headers=agent)
    assert authorized.status_code == 200, authorized.text
    assert [(p['id'], p['status']) for p in authorized.json()] == [(str(s.persona.id), 'active')]
    denied_write = await client.post(
        '/api/v1/stewards/personas',
        headers=agent,
        json={'name': '越权', 'owner_scope': 'org_shared'},
    )
    assert denied_write.status_code == 403
    assert '受限' in denied_write.json()['detail']
    assert (
        await client.put(
            f'/api/v1/stewards/personas/{s.persona.id}',
            headers=agent,
            json=_persona_update_body(s.persona),
        )
    ).status_code == 403
    assert (
        await client.delete(f'/api/v1/stewards/personas/{s.persona.id}', headers=agent)
    ).status_code == 403
    baseline = await call(client, s.token, 'steward_resolve_context', s.ctx)
    assert baseline['mode'] == 'group_mode'
    export_before = await client.post(
        f'/api/v1/stewards/mounts/{s.mount.id}/export', headers=admin_web
    )
    assert export_before.status_code == 200, export_before.text
    disabled = await client.put(
        f'/api/v1/stewards/personas/{s.persona.id}',
        headers=admin_web,
        json=_persona_update_body(s.persona, status='disabled'),
    )
    assert disabled.status_code == 200, disabled.text
    await call(client, s.token, 'steward_resolve_context', s.ctx, denied=True, http_403=True)
    assert (
        await client.get('/api/v1/stewards/personas/authorized', headers=agent)
    ).status_code == 403
    assert (
        await client.post(f'/api/v1/stewards/mounts/{s.mount.id}/export', headers=admin_web)
    ).status_code == 403
    active = await client.put(
        f'/api/v1/stewards/personas/{s.persona.id}',
        headers=admin_web,
        json=_persona_update_body(s.persona, status='active'),
    )
    assert active.status_code == 200
    assert (await call(client, s.token, 'steward_resolve_context', s.ctx))['mode'] == 'group_mode'
    assert (await client.get('/api/v1/stewards/personas/authorized', headers=agent)).json()[0][
        'id'
    ] == str(s.persona.id)
    deleted = await client.delete(f'/api/v1/stewards/personas/{s.persona.id}', headers=admin_web)
    assert deleted.status_code == 204
    await call(client, s.token, 'steward_resolve_context', s.ctx, denied=True, http_403=True)
    assert (
        await client.get('/api/v1/stewards/personas/authorized', headers=agent)
    ).status_code == 403
    assert (
        await client.post(f'/api/v1/stewards/mounts/{s.mount.id}/export', headers=admin_web)
    ).status_code == 403
    async with db_session_factory() as db:
        mount = await db.get(StewardMount, s.mount.id)
        persona = await db.get(AgentPersona, s.persona.id)
        assert mount is not None and mount.status == 'active'
        assert persona is not None and persona.deleted_at is not None
    personal = await setup_mount('user_personal_hosted', username='zhangsan')
    zhang_web = auth_headers(personal.web)
    assert (await call(client, personal.token, 'steward_resolve_context', personal.ctx))[
        'mode'
    ] == 'personal_hosted_mode'
    personal_agent = auth_headers(personal.token)
    assert (
        await client.get('/api/v1/stewards/personas/authorized', headers=personal_agent)
    ).json()[0]['id'] == str(personal.persona.id)
    disabled_personal = await client.put(
        f'/api/v1/stewards/personas/mine/{personal.persona.id}',
        headers=zhang_web,
        json=_persona_update_body(personal.persona, status='disabled'),
    )
    assert disabled_personal.status_code == 200, disabled_personal.text
    await call(
        client, personal.token, 'steward_resolve_context', personal.ctx, denied=True, http_403=True
    )
    assert (
        await client.get('/api/v1/stewards/personas/authorized', headers=personal_agent)
    ).status_code == 403
    other_agent = await setup_mount()
    assert (
        await client.get(
            '/api/v1/stewards/personas/authorized', headers=auth_headers(other_agent.token)
        )
    ).json()[0]['id'] == str(other_agent.persona.id)


@pytest.fixture
async def setup_mount(client, db_session_factory):

    async def create(scope='org_group', *, username='admin', consent=True):
        group = scope == 'org_group'
        hosted = scope == 'user_personal_hosted'
        web, user = await login_user(
            client,
            username,
            {'admin': 'Admin@123456', 'subadmin': 'SubAdmin@123', 'zhangsan': 'User@123456'}[
                username
            ],
        )
        token = (
            await client.post(
                '/api/v1/agents/tokens',
                headers=auth_headers(web),
                json={'name': scope, 'agent_type': 'custom' if hosted else 'hermes'},
            )
        ).json()
        uid = UUID(user['id'])
        token_id = UUID(token['id'])
        platform = 'feishu_group' if group else 'feishu_dm'
        sender = f'external-{username}'
        scopes = [
            'kb:search',
            'file:read',
            'governance:approve_access',
            'governance:approve_content',
            'file:submit_public',
        ]
        async with db_session_factory() as db:
            (await db.get(AgentToken, token_id)).token_kind = 'mount_runtime'
            drawers = (await db.scalars(select(Drawer))).all()
            own = next(
                (d.id for d in drawers if d.owner_user_id == uid and d.drawer_type == 'personal')
            )
            other = next(
                (d.id for d in drawers if d.owner_user_id != uid and d.drawer_type == 'personal')
            )
            public = next((d.id for d in drawers if d.visibility_mode == 'org_open'))
            vip = next((d.id for d in drawers if d.visibility_mode == 'discoverable'))
            persona = AgentPersona(
                name='PM',
                owner_scope='org_shared' if group else 'user_personal',
                owner_user_id=None if group else uid,
                allowed_extension_slots_json=['shell'],
            )
            link = (
                None
                if group
                else ExternalIdentityLink(
                    user_id=uid,
                    platform=platform,
                    external_user_id=sender,
                    verified_at=datetime.now(timezone.utc),
                )
            )
            db.add(persona)
            if link:
                db.add(link)
            await db.flush()
            mount = StewardMount(
                name='PM',
                persona_id=persona.id,
                mount_scope=scope,
                runtime_type='self_runtime' if hosted else 'hermes',
                service_agent_token_id=token_id,
                allowed_scopes_json=scopes,
                status='active',
                allowed_extension_slots_json=['shell'],
            )
            db.add(mount)
            await db.flush()
            db.add(AgentAssignment(mount_id=mount.id, user_id=uid, role='owner', assigned_by=uid))
            chat = str(uuid4())
            bound = [public, own, other] if group else [public, vip, own, other]
            binding = ChannelBinding(
                platform=platform,
                external_chat_id=chat,
                display_name='研发',
                external_identity_link_id=link.id if link else None,
                owner_mode='self_runtime' if hosted else 'external_steward',
                bound_drawer_ids_json=list(map(str, bound)),
                enabled=True,
                responder_mount_ids_json=[str(mount.id)],
                primary_broadcaster_mount_id=mount.id,
            )
            db.add(binding)
            await db.commit()
            ctx = dict(
                platform=platform,
                external_chat_id=chat,
                sender_external_id=sender,
                target_mount_id=str(mount.id),
            )
            s = SimpleNamespace(
                web=web,
                uid=uid,
                token=token['raw_token'],
                token_id=token_id,
                own=own,
                other=other,
                public=public,
                vip=vip,
                ctx=ctx,
                mount=mount,
                binding=binding,
                persona=persona,
                link=link,
            )
        if consent:
            await delegate(client, s, *[dict(scope_key=k, is_enabled=True) for k in scopes])
        return s

    return create


@pytest.mark.parametrize(
    'scope,tool', [('assistant:memory', 'memory'), ('assistant:skills', 'skills_list')]
)
async def test_private_state_requires_local_model_and_current_grant(
    client, setup_mount, db_session_factory, monkeypatch, scope, tool
):
    from unittest.mock import AsyncMock
    from app.models import AiModelProvider
    from app.services import model_gateway_service as steward_runtime_service

    s = await setup_mount('user_personal_byo', username='zhangsan', consent=False)
    async with db_session_factory() as db:
        provider = AiModelProvider(
            provider_key='qa',
            display_name='QA',
            base_url='https://external.invalid/v1',
            model_id='qa',
            model_name='QA',
            capability_slot='text_llm',
            api_protocol='openai_chat',
            is_local_private=False,
            created_by=s.uid,
            api_key_encrypted='',
            raw_config_json={},
        )
        db.add(provider)
        await db.flush()
        mount = await db.get(StewardMount, s.mount.id)
        mount.model_provider_id = provider.id
        mount.allowed_scopes_json = ['kb:search', scope]
        own_drawer = await db.get(Drawer, s.own)
        own_drawer.ai_privacy_mode = 'local_only'
        await db.commit()
    search = dict(scope_key='kb:search', is_enabled=True)
    await delegate(client, s, search, dict(scope_key=scope, is_enabled=True))
    upstream = AsyncMock(
        return_value={'choices': [{'message': {'role': 'assistant', 'content': 'ok'}}]}
    )
    monkeypatch.setattr(steward_runtime_service, '_post_upstream', upstream)
    body = dict(context=s.ctx, messages=[dict(role='user', content='hello')])
    url = '/api/v1/stewards/runtime/chat'
    # local_only drawer MUST still block external cloud model (403 redline)
    response = await client.post(url, headers=auth_headers(s.token), json=body)
    assert response.status_code == 403 and '本地模型' in response.json()['detail']
    upstream.assert_not_awaited()

    # Once all bound drawers are cloud_allowed, cloud model MAY use delegated memory/skills
    async with db_session_factory() as db:
        own_drawer = await db.get(Drawer, s.own)
        own_drawer.ai_privacy_mode = 'cloud_allowed'
        await db.commit()
    body['tools'] = [
        dict(
            type='function',
            function=dict(name=tool, description='native', parameters={'type': 'object'}),
        )
    ]
    response = await client.post(url, headers=auth_headers(s.token), json=body)
    assert response.status_code == 200
    upstream.assert_awaited_once()

    # Revoking the delegation grant immediately blocks memory/skills tool (403)
    upstream.reset_mock()
    await delegate(client, s, dict(scope_key=scope, is_enabled=False))
    context = await call(client, s.token, 'steward_resolve_context', s.ctx)
    assert context['allowed_extension_slots'] == []
    response = await client.post(url, headers=auth_headers(s.token), json=body)
    assert response.status_code == 403 and '授权' in response.json()['detail']
    upstream.assert_not_awaited()


async def test_group_isolation_sql_search_and_wiki(client, setup_mount, db_session_factory):
    s = await setup_mount()
    async with db_session_factory() as db:
        pages = []
        for d in [s.public, s.own, s.vip, s.other]:
            page = WikiPage(drawer_id=d, title='needle', slug='needle', content_md=str(d))
            db.add(page)
            pages.append(page)
        await db.flush()
        db.add(
            WikiRevision(
                wiki_page_id=pages[0].id,
                revision_num=1,
                status='candidate_pending',
                content_md='unpublished-secret',
            )
        )
        origin = OriginRecord(
            origin_uploader_id=s.uid,
            origin_drawer_id=s.other,
            origin_filename='needle',
            origin_sha256='a' * 64,
        )
        db.add(origin)
        await db.flush()
        asset = AssetNode(
            drawer_id=s.other,
            origin_id=origin.id,
            title='needle',
            mime_type='text/plain',
            created_by=s.uid,
        )
        db.add(asset)
        await db.flush()
        db.add(AssetShare(asset_id=asset.id, target_user_id=s.uid, shared_by=s.uid))
        await db.commit()
    out = await call(client, s.token, 'steward_resolve_context', s.ctx)
    assert out['mode'] == 'group_mode' and out['drawer_ids'] == [str(s.public)]
    assert out['allowed_extension_slots'] == []
    assert set(out['allowed_tools']) >= {'kb_federated_search', 'wiki_read_and_cite'}
    assert 'access_request_decide' not in out['allowed_tools']
    assert 'file_upload_text_or_base64' not in out['allowed_tools']
    listed = await call(client, s.token, 'drawer_list_accessible', {}, s.ctx)
    assert [d['id'] for d in listed['accessible']] == [str(s.public)] and (
        not listed['discoverable']
    )
    assert set(listed['accessible'][0]) == {'id', 'name', 'drawer_type'}
    hits = await call(client, s.token, 'kb_federated_search', {'query': 'needle'}, s.ctx)
    assert [h['drawer_id'] for h in hits['hits']] == [str(s.public)]
    wiki = await call(client, s.token, 'wiki_read_and_cite', {'page_id': str(pages[0].id)}, s.ctx)
    assert wiki['content_md'] == str(s.public) and 'unpublished-secret' not in str(wiki)
    for page in pages[1:]:
        await call(
            client,
            s.token,
            'kb_federated_search',
            {'query': 'needle', 'drawer_id': str(page.drawer_id)},
            s.ctx,
            denied=True,
        )
        await call(
            client, s.token, 'wiki_read_and_cite', {'page_id': str(page.id)}, s.ctx, denied=True
        )
    await call(
        client,
        s.token,
        'access_request_decide',
        {'request_id': str(uuid4()), 'decision': 'approve'},
        s.ctx,
        denied=True,
    )
    async with db_session_factory() as db:
        rows = (
            await db.scalars(select(AuditLog).where(AuditLog.agent_token_id == s.token_id))
        ).all()
        assert any((r.result.startswith('denied') for r in rows))
        assert any((r.action == 'steward.resolve_context' and r.result == 'success' for r in rows))
        assert all(
            (
                r.actor_user_id == s.uid and r.auth_mode == 'agent_mcp' and r.delegation_grant_id
                for r in rows
                if r.result == 'success'
            )
        )
    activity = (await client.get('/api/v1/agents/activity', headers=auth_headers(s.web))).json()
    assert any(
        (
            entry['target_id'] == str(s.mount.id)
            and entry['delegation_grant_id']
            and (entry['agent_token_id'] == str(s.token_id))
            for entry in activity
        )
    )


async def test_no_context_bypass_or_role_and_chat_switch(client, setup_mount, db_session_factory):
    a, b = (await setup_mount(), await setup_mount())
    assert (await client.post('/mcp', headers=auth_headers(a.token), json={})).status_code == 404
    await call(client, a.token, 'drawer_list_accessible', {}, denied=True)
    for path in ['/api/v1/drawers', '/api/v1/audit/logs', '/api/v1/notifications/summary']:
        assert (await client.get(path, headers=auth_headers(a.token, 'mcp'))).status_code == 403
    for bad in [
        b.ctx,
        a.ctx | {'external_chat_id': b.ctx['external_chat_id']},
        a.ctx | {'target_mount_id': str(b.mount.id)},
        a.ctx | {'platform': 'feishu_dm'},
        a.ctx | {'drawer_ids': [str(a.own)]},
    ]:
        await call(client, a.token, 'steward_resolve_context', bad, denied=True)
    await call(client, a.web, 'steward_resolve_context', a.ctx, denied=True)
    await call(
        client, a.token, 'drawer_list_accessible', {'drawer_ids': [str(a.own)]}, a.ctx, denied=True
    )
    async with db_session_factory() as db:
        binding = await db.get(ChannelBinding, a.binding.id)
        binding.responder_mount_ids_json = [str(a.mount.id), str(b.mount.id)]
        binding.bound_drawer_ids_json = [str(a.public), str(a.vip)]
        (await db.get(AgentPersona, a.persona.id)).default_drawer_ids_json = [str(a.public)]
        (await db.get(AgentPersona, b.persona.id)).default_drawer_ids_json = [str(a.vip)]
        (await db.get(StewardMount, b.mount.id)).allowed_scopes_json = ['kb:search']
        await db.commit()
    same_chat = b.ctx | {'external_chat_id': a.ctx['external_chat_id']}
    out = await call(client, b.token, 'steward_resolve_context', same_chat)
    assert out['drawer_ids'] == [str(a.vip)] and 'wiki_read_and_cite' not in out['allowed_tools']
    assert (await call(client, a.token, 'steward_resolve_context', a.ctx))['drawer_ids'] == [
        str(a.public)
    ]
    await call(client, a.token, 'drawer_list_accessible', {}, same_chat, denied=True)
    async with db_session_factory() as db:
        (await db.get(ChannelBinding, a.binding.id)).enabled = False
        (await db.get(StewardMount, b.mount.id)).status = 'disabled'
        await db.commit()
    await call(client, a.token, 'drawer_list_accessible', {}, a.ctx, denied=True)
    await call(client, b.token, 'drawer_list_accessible', {}, b.ctx, denied=True, http_403=True)
    await call(client, b.token, 'drawer_list_accessible', {}, denied=True, http_403=True)


@pytest.mark.parametrize(
    'scope,mode',
    [('user_personal_byo', 'dm_mode'), ('user_personal_hosted', 'personal_hosted_mode')],
)
async def test_verified_dm_and_hosted_tenant_require_live_consent(
    scope, mode, client, setup_mount, db_session_factory
):
    s = await setup_mount(scope, consent=False)
    await call(client, s.token, 'steward_resolve_context', s.ctx, denied=True)
    await delegate(
        client,
        s,
        dict(
            scope_key='kb:search',
            is_enabled=True,
            constraint_json={'drawer_ids': [str(s.own), str(s.other)]},
        ),
        dict(
            scope_key='file:read', is_enabled=True, constraint_json={'drawer_ids': [str(s.public)]}
        ),
        dict(scope_key='governance:approve_access', is_enabled=True, require_passphrase=True),
    )
    async with db_session_factory() as db:
        db.add(DrawerGrant(drawer_id=s.other, subject_type='user', subject_id=s.uid, role='editor'))
        await db.commit()
    out = await call(client, s.token, 'steward_resolve_context', s.ctx)
    assert out['mode'] == mode and set(out['drawer_ids']) == {str(s.own), str(s.public)}
    assert out['tool_drawer_ids']['kb_federated_search'] == [str(s.own)]
    assert out['tool_drawer_ids']['wiki_read_and_cite'] == [str(s.public)]
    assert 'access_request_decide' not in out['allowed_tools']
    await call(
        client,
        s.token,
        'steward_resolve_context',
        s.ctx | {'sender_external_id': 'someone-else'},
        denied=True,
    )
    await call(
        client,
        s.token,
        'kb_federated_search',
        dict(drawer_id=str(s.public), query='a'),
        s.ctx,
        denied=True,
    )
    await delegate(client, s, dict(scope_key='kb:search', is_enabled=False))
    await call(client, s.token, 'drawer_list_accessible', {}, s.ctx, denied=True)
    await delegate(
        client, s, dict(scope_key='kb:search', is_enabled=True, constraint_json={'drawer_ids': []})
    )
    await call(client, s.token, 'drawer_list_accessible', {}, s.ctx, denied=True)
    async with db_session_factory() as db:
        (await db.get(ExternalIdentityLink, s.link.id)).verified_at = None
        await db.commit()
    await call(client, s.token, 'steward_resolve_context', s.ctx, denied=True)
    async with db_session_factory() as db:
        link = await db.get(ExternalIdentityLink, s.link.id)
        link.verified_at = datetime.now(timezone.utc)
        link.user_id = await db.scalar(select(User.id).where(User.username == 'zhangsan'))
        await db.commit()
    await call(client, s.token, 'steward_resolve_context', s.ctx, denied=True)


async def test_live_collab_revocation_and_collection_deny(client, setup_mount, db_session_factory):
    s = await setup_mount(username='zhangsan')
    admin, _ = await login_user(client, 'admin', 'Admin@123456')
    res = await client.post(
        '/api/v1/drawers',
        headers=auth_headers(admin),
        json={
            'name': 'collab',
            'drawer_type': 'collab',
            'carve_quota_mb': 10,
            'initial_member_ids': [str(s.uid)],
        },
    )
    assert res.status_code == 201, res.text
    did = UUID(res.json()['id'])
    async with db_session_factory() as db:
        binding = await db.get(ChannelBinding, s.binding.id)
        binding.bound_drawer_ids_json = [str(did), str(s.vip)]
        col = await db.scalar(select(Collection.id).where(Collection.drawer_id == did))
        db.add(
            CollectionGrant(collection_id=col, subject_type='user', subject_id=s.uid, effect='deny')
        )
        db.add(
            WikiPage(
                drawer_id=did, collection_id=col, slug='hidden', title='needle', content_md='secret'
            )
        )
        db.add(
            WikiPage(
                drawer_id=did, slug='log', page_type='log', title='needle', content_md='secret'
            )
        )
        grant = await db.scalar(
            select(DrawerGrant).where(DrawerGrant.drawer_id == did, DrawerGrant.subject_id == s.uid)
        )
        await db.commit()
    out = await call(client, s.token, 'steward_resolve_context', s.ctx)
    assert out['drawer_ids'] == [str(did)]
    assert (await call(client, s.token, 'kb_federated_search', {'query': 'needle'}, s.ctx))[
        'hits'
    ] == []
    kick = await client.delete(
        f'/api/v1/drawers/{did}/grants/{grant.id}', headers=auth_headers(admin)
    )
    assert kick.status_code == 204
    await call(client, s.token, 'kb_federated_search', {'query': 'needle'}, s.ctx, denied=True)
    async with db_session_factory() as db:
        (await db.get(AgentToken, s.token_id)).is_active = False
        await db.commit()
    assert (
        await client.post('/api/v1/mcp', headers=auth_headers(s.token), json={})
    ).status_code == 401


async def test_heartbeat_only_on_success(client, setup_mount, db_session_factory):
    s = await setup_mount()

    async def heartbeat():
        async with db_session_factory() as db:
            return (await db.get(StewardMount, s.mount.id)).last_heartbeat_at

    await call(client, s.token, 'steward_resolve_context', {}, denied=True)
    assert await heartbeat() is None
    await call(client, s.token, 'steward_resolve_context', s.ctx)
    first = await heartbeat()
    assert first is not None
    await call(client, s.token, 'drawer_list_accessible', {}, s.ctx)
    second = await heartbeat()
    assert second > first
    await call(client, s.token, 'drawer_list_accessible', {'extra': 1}, s.ctx, denied=True)
    await delegate(client, s, dict(scope_key='kb:search', is_enabled=False))
    await call(client, s.token, 'drawer_list_accessible', {}, s.ctx, denied=True)
    assert await heartbeat() == second


async def test_mount_rejects_writes_before_dispatch(
    client, setup_mount, db_session_factory, monkeypatch
):
    from unittest.mock import AsyncMock
    from app.services.steward_service import StewardAccess

    s = await setup_mount('user_personal_byo')
    async with db_session_factory() as db:
        (await db.get(ChannelBinding, s.binding.id)).allow_ingest_files = True
        await db.commit()
    dispatch = AsyncMock(return_value={})
    monkeypatch.setattr('app.api.routes.mcp._dispatch_mcp_tool', dispatch)
    for name, body in [
        ('access_request_decide', dict(request_id=str(uuid4()), decision='approve')),
        ('governance_decide_content', dict(asset_id=str(uuid4()), decision='reject')),
    ]:
        await call(client, s.token, name, body, s.ctx, denied=True)
        dispatch.assert_not_awaited()
    monkeypatch.setattr(StewardAccess, 'grants_for', lambda *args: [])
    body = dict(drawer_id=str(s.public), filename='no.txt', text_content='denied')
    await call(client, s.token, 'file_upload_text_or_base64', body, s.ctx, denied=True)
    dispatch.assert_not_awaited()


async def test_mounted_events_recheck_each_message(
    client, setup_mount, db_session_factory, monkeypatch
):
    from unittest.mock import AsyncMock, MagicMock

    s = await setup_mount()
    url = '/api/v1/events/stream'
    headers = auth_headers(s.token)
    redis = MagicMock()
    pubsub = AsyncMock()
    redis.pubsub.return_value = pubsub
    redis.aclose = AsyncMock()
    monkeypatch.setattr('app.api.routes.notifications.get_redis_client', lambda: redis)
    pubsub.get_message.side_effect = EOFError
    assert (await client.get(url, headers=headers)).status_code == 403
    assert (await client.get(url, headers=headers, params=s.ctx)).status_code == 403
    async with db_session_factory() as db:
        (await db.get(ChannelBinding, s.binding.id)).realtime_broadcast_enabled = True
        page = WikiPage(drawer_id=s.public, slug='wiki', title='Demo', content_md='ok')
        db.add(page)
        await db.commit()
    events = iter([('private', s.own), ('visible', s.public), ('revoked', s.public)])

    async def receive(**kwargs):
        event_id, drawer_id = next(events)
        if event_id == 'revoked':
            await delegate(client, s, dict(scope_key='file:read', is_enabled=False))
        return {
            'data': json.dumps(
                {
                    'event_type': 'wiki.updated',
                    'drawer_id': str(drawer_id),
                    'event_id': event_id,
                    'summary': 'confidential',
                    'context': {'wiki_page_id': str(page.id), 'private': 'secret'},
                }
            )
        }

    pubsub.get_message.side_effect = receive
    response = await client.get(url, headers=headers, params=s.ctx)
    assert response.status_code == 200 and 'visible' in response.text
    assert 'private' not in response.text and 'confidential' not in response.text
    assert 'revoked' not in response.text and str(s.uid) not in response.text
    assert response.text.count('event: drawer_event') == 1
    async with db_session_factory() as db:
        assert (await db.get(StewardMount, s.mount.id)).last_heartbeat_at is not None
    assert (await client.get(url, headers=headers, params=s.ctx)).status_code == 403


async def test_group_ingest_only_bound_drawer_and_collection(
    client, setup_mount, db_session_factory
):
    s = await setup_mount()
    tool = 'file_upload_text_or_base64'
    body = dict(drawer_id=str(s.public), filename='news.txt', text_content='approved news')
    await call(client, s.token, tool, body, s.ctx, denied=True)
    async with db_session_factory() as db:
        (await db.get(ChannelBinding, s.binding.id)).allow_ingest_files = True
        foreign = await db.scalar(select(Collection.id).where(Collection.drawer_id == s.own))
        await db.commit()
    await call(client, s.token, tool, body | {'collection_id': str(foreign)}, s.ctx, denied=True)
    await call(client, s.token, tool, body | {'drawer_id': str(s.own)}, s.ctx, denied=True)
    res = await call(client, s.token, tool, body, s.ctx)
    assert res['publish_status'] == 'published'
    digest = await call(client, s.token, 'drawer_recent_digest', {'include_diff': True}, s.ctx)
    assert any((item['target_id'] == res['asset_id'] for item in digest['items']))
    async with db_session_factory() as db:
        asset = await db.get(AssetNode, UUID(res['asset_id']))
        origin = await db.get(OriginRecord, asset.origin_id)
        assert origin.origin_agent_id == s.token_id and origin.origin_drawer_id == s.public
        log = await db.scalar(
            select(AuditLog).where(
                AuditLog.action == 'asset.upload', AuditLog.target_id == asset.id
            )
        )
        assert (
            log.actor_user_id == s.uid
            and log.delegation_grant_id
            and (log.agent_token_id == s.token_id)
        )


async def test_private_chat_approval_intersects_target_scope(
    client, setup_mount, db_session_factory
):
    from app.models import AccessRequest

    s = await setup_mount('user_personal_byo')
    async with db_session_factory() as db:
        applicant = await db.scalar(select(User.id).where(User.username == 'zhangsan'))
        req = AccessRequest(drawer_id=s.vip, applicant_user_id=applicant, status='stage1_approved')
        db.add(req)
        await db.commit()
    approve = dict(request_id=str(req.id), decision='approve')
    scope = 'governance:approve_access'
    for allowed, password in [([s.public], False), ([s.vip], True)]:
        await delegate(
            client,
            s,
            dict(
                scope_key=scope,
                is_enabled=True,
                require_passphrase=password,
                constraint_json={'drawer_ids': list(map(str, allowed))},
            ),
        )
        await call(client, s.token, 'access_request_decide', approve, s.ctx, denied=True)
    await delegate(
        client,
        s,
        dict(scope_key=scope, is_enabled=True, constraint_json={'drawer_ids': [str(s.vip)]}),
    )
    result = await call(client, s.token, 'access_request_decide', approve, s.ctx)
    assert result['status'] == 'approved' and result['decided_via_agent_id'] == str(s.token_id)
    await call(client, s.token, 'access_request_decide', approve, s.ctx, denied=True)


async def test_tools_list_and_context_do_not_overstate_grants(client, setup_mount):
    s = await setup_mount()

    async def names(params):
        response = await client.post(
            '/api/v1/mcp',
            headers=auth_headers(s.token),
            json={'jsonrpc': '2.0', 'id': 4, 'method': 'tools/list', 'params': params},
        )
        return {t['name'] for t in response.json()['result']['tools']}

    resolve = 'steward_resolve_context'
    assert await names({}) == {resolve}
    metadata = {'_meta': {'steward': s.ctx}}
    assert await names(metadata) == {
        resolve,
        'drawer_list_accessible',
        'kb_federated_search',
        'list_catalog',
        'search_hybrid',
        'search_exact',
        'get_asset_outline',
        'read_asset_slice',
        'wiki_read_and_cite',
        'drawer_recent_digest',
        'doc_read',
    }
    await delegate(client, s, dict(scope_key='kb:search', is_enabled=False))
    assert await names(metadata) == {
        resolve,
        'get_asset_outline',
        'read_asset_slice',
        'wiki_read_and_cite',
        'drawer_recent_digest',
        'doc_read',
    }


async def test_mounted_digest_and_pending_boundary(client, setup_mount, db_session_factory):
    s = await setup_mount()
    digest, pending = ('drawer_recent_digest', 'pending_approvals_list')
    for tool in (digest, pending):
        await call(client, s.token, tool, {}, denied=True)
        await call(client, s.web, tool, {}, denied=True)
    await call(client, s.token, pending, {}, s.ctx, denied=True)
    for invalid in ({'drawer_id': str(s.own)}, {'since_hours': True}, {'include_diff': 1}):
        await call(client, s.token, digest, invalid, s.ctx, denied=True)
    async with db_session_factory() as db:
        binding = await db.get(ChannelBinding, s.binding.id)
        binding.responder_mount_ids_json = []
        binding.realtime_broadcast_enabled = True
        await db.commit()
    context = await call(client, s.token, 'steward_resolve_context', s.ctx)
    assert context['allowed_tools'] == [digest]
    assert await call(client, s.token, digest, {'drawer_id': None}, s.ctx) == {'items': []}
    async with db_session_factory() as db:
        log = await db.scalar(
            select(AuditLog).where(
                AuditLog.agent_token_id == s.token_id,
                AuditLog.action == 'mcp.tool_invoked',
                AuditLog.delegation_grant_id.is_not(None),
            )
        )
        assert log.actor_user_id == s.uid and log.detail_json['tool'] == digest
    await delegate(client, s, dict(scope_key='file:read', is_enabled=False))
    await call(client, s.token, digest, {}, s.ctx, denied=True)


async def test_two_tier_mounted_approvals(client, setup_mount, db_session_factory):
    from app.models import AccessRequest

    admin = await setup_mount('user_personal_hosted')
    sub = await setup_mount('user_personal_byo', username='subadmin')
    async with db_session_factory() as db:
        applicant = await db.scalar(select(User.id).where(User.username == 'zhangsan'))
        req = AccessRequest(drawer_id=admin.vip, applicant_user_id=applicant)
        origin = OriginRecord(
            origin_uploader_id=applicant,
            origin_drawer_id=admin.vip,
            origin_filename='demo',
            origin_sha256='b' * 64,
        )
        db.add_all([req, origin])
        await db.flush()
        asset = AssetNode(
            drawer_id=admin.vip,
            origin_id=origin.id,
            created_by=applicant,
            title='demo',
            publish_status='pending_stage1',
        )
        db.add(asset)
        await db.commit()

    async def pending(actor):
        result = await call(
            client, actor.token, 'pending_approvals_list', {'drawer_id': str(admin.vip)}, actor.ctx
        )
        return {row['target_id'] for row in result['items']}

    assert await pending(sub) == {str(req.id), str(asset.id)}
    assert not await pending(admin)
    for name, args, key, stage, final in [
        (
            'access_request_decide',
            {'request_id': str(req.id)},
            'status',
            'stage1_approved',
            'approved',
        ),
        (
            'governance_decide_content',
            {'asset_id': str(asset.id)},
            'publish_status',
            'pending_stage2',
            'published',
        ),
    ]:
        body = args | {'decision': 'approve'}
        await call(client, admin.token, name, body, admin.ctx, denied=True)
        assert (await call(client, sub.token, name, body, sub.ctx))[key] == stage
        assert await pending(admin) == set(args.values())
        await call(client, sub.token, name, body, sub.ctx, denied=True)
        assert (await call(client, admin.token, name, body, admin.ctx))[key] == final
        assert not await pending(admin)
        await call(client, admin.token, name, body, admin.ctx, denied=True)


async def test_vector_and_keyword_queries_filter_before_limit(
    client, setup_mount, db_session_factory, monkeypatch
):
    from unittest.mock import AsyncMock

    s = await setup_mount()
    async with db_session_factory() as db:
        for drawer, label, state, vector in [
            (s.own, 'personal', 'published', [1.0, 0.0]),
            (s.public, 'candidate', 'pending_stage1', [1.0, 0.0]),
            (s.public, 'published', 'published', [0.8, 0.6]),
        ]:
            origin = OriginRecord(
                origin_uploader_id=s.uid,
                origin_drawer_id=drawer,
                origin_filename=label,
                origin_sha256='f' * 64,
            )
            db.add(origin)
            await db.flush()
            asset = AssetNode(
                drawer_id=drawer,
                origin_id=origin.id,
                created_by=s.uid,
                title=label,
                publish_status=state,
            )
            db.add(asset)
            await db.flush()
            db.add(
                DocumentChunk(
                    drawer_id=drawer,
                    asset_id=asset.id,
                    content_text='match ' + label,
                    embedding=vector,
                )
            )
        await db.commit()
    monkeypatch.setattr(
        'app.services.search_service.call_embedding', AsyncMock(return_value=[[1.0, 0.0]])
    )
    for query in ['vector-only', 'match']:
        out = await call(client, s.token, 'kb_federated_search', dict(query=query, limit=1), s.ctx)
        assert [row['excerpt'] for row in out['hits']] == ['match published']
        assert out['hits'][0]['can_download'] is False
    from app.schemas.steward import StewardResolveContextIn
    from app.services.permission_service import AuthPrincipal
    from app.services.steward_service import resolve_steward_context

    async with db_session_factory() as db:
        principal = AuthPrincipal(
            user=await db.get(User, s.uid),
            auth_mode='agent_mcp',
            agent_token=await db.get(AgentToken, s.token_id),
            mount_id=s.mount.id,
        )
        access = await resolve_steward_context(db, principal, StewardResolveContextIn(**s.ctx))
        for scope, expected in [('file:read', ['published']), ('governance:approve_content', [])]:
            clause = await access.collection_filter(db, AssetNode, scope)
            assert list(await db.scalars(select(AssetNode.title).where(clause))) == expected


async def test_personal_owner_and_expiry(client, setup_mount, db_session_factory):
    s = await setup_mount('user_personal_hosted')
    async with db_session_factory() as db:
        persona = await db.get(AgentPersona, s.persona.id)
        persona.owner_user_id = await db.scalar(select(User.id).where(User.username == 'zhangsan'))
        await db.commit()
        await call(client, s.token, 'steward_resolve_context', s.ctx, denied=True)
        persona.owner_user_id = s.uid
        binding = await db.get(ChannelBinding, s.binding.id)
        binding.bound_drawer_ids_json = []
        await db.commit()
        await call(client, s.token, 'steward_resolve_context', s.ctx, denied=True)
        binding.bound_drawer_ids_json = [str(s.own)]
        token = await db.get(AgentToken, s.token_id)
        token.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        await db.commit()
    assert (
        await client.post('/api/v1/mcp', headers=auth_headers(s.token), json={})
    ).status_code == 401
