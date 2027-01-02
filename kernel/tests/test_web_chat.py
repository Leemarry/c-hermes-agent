"""Integration tests for Web single-chat and channel MCP ACL boundaries."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4
import pytest
from sqlalchemy import select
from app.core.security import encrypt_secret, hash_agent_token
from app.core.tenant import DEFAULT_TENANT_ID
from app.models import (
    AgentAssignment,
    AgentDelegationGrant,
    AgentPersona,
    AgentToken,
    AiModelProvider,
    AuditLog,
    ChannelBinding,
    Drawer,
    QuotaPool,
    StewardMount,
    User,
    WebChatMessage,
    WebChatSession,
    WikiPage,
)
from test_phase1_invariants import auth_headers, login_user


async def _get_pools(db, admin_id):
    priv_pool = await db.scalar(
        select(QuotaPool).where(
            QuotaPool.tenant_id == DEFAULT_TENANT_ID,
            QuotaPool.pool_type == 'user_master',
            QuotaPool.owner_user_id == admin_id,
        )
    )
    pub_pool = await db.scalar(
        select(QuotaPool).where(
            QuotaPool.tenant_id == DEFAULT_TENANT_ID, QuotaPool.pool_type == 'org_public'
        )
    )
    if priv_pool is None:
        priv_pool = QuotaPool(
            tenant_id=DEFAULT_TENANT_ID,
            pool_type='user_master',
            owner_user_id=admin_id,
            quota_limit_bytes=10 * 1024**3,
        )
        db.add(priv_pool)
    if pub_pool is None:
        pub_pool = QuotaPool(
            tenant_id=DEFAULT_TENANT_ID, pool_type='org_public', quota_limit_bytes=100 * 1024**3
        )
        db.add(pub_pool)
    await db.flush()
    return (priv_pool, pub_pool)


async def _seed_chat_fixture(
    db_session_factory,
    *,
    protocol='openai_chat',
    is_local=False,
    confirmed=True,
    privacy_mode='cloud_allowed',
    entry_modes=None,
):
    async with db_session_factory() as db:
        admin = await db.scalar(
            select(User).where(User.tenant_id == DEFAULT_TENANT_ID, User.username == 'admin')
        )
        assert admin is not None
        priv_pool, pub_pool = await _get_pools(db, admin.id)
        drawer = Drawer(
            tenant_id=DEFAULT_TENANT_ID,
            name=f'ChatDrawer-{uuid4().hex[:6]}',
            drawer_type='personal',
            owner_user_id=admin.id,
            quota_pool_id=priv_pool.id,
            ai_privacy_mode=privacy_mode,
        )
        public_drawer = Drawer(
            tenant_id=DEFAULT_TENANT_ID,
            name=f'PubDrawer-{uuid4().hex[:6]}',
            drawer_type='company_public',
            owner_user_id=admin.id,
            quota_pool_id=pub_pool.id,
            visibility_mode='org_open',
            join_policy='auto_join',
            ai_privacy_mode='cloud_allowed',
        )
        provider = AiModelProvider(
            tenant_id=DEFAULT_TENANT_ID,
            provider_key=f'test_{uuid4().hex[:8]}',
            display_name='MockLLM',
            base_url='https://mock.llm.local/v1',
            api_key_encrypted='',
            api_protocol=protocol,
            model_id='mock-model',
            model_name='Mock Model',
            capability_slot='text_llm',
            is_local_private=is_local,
            is_default=True,
        )
        persona = AgentPersona(
            tenant_id=DEFAULT_TENANT_ID,
            name='ChatPersona',
            owner_scope='user_personal',
            owner_user_id=admin.id,
            role_preset='default',
            system_prompt='你是一个严谨的测试助手。',
            default_drawer_ids_json=[],
            status='active',
        )
        raw_tok = f'drw_{uuid4().hex}{uuid4().hex}'
        agent_tok = AgentToken(
            tenant_id=DEFAULT_TENANT_ID,
            user_id=admin.id,
            name='ChatTok',
            agent_type='custom',
            token_kind='mount_runtime',
            token_hash=hash_agent_token(raw_tok),
            is_active=True,
        )
        db.add_all([drawer, public_drawer, provider, persona, agent_tok])
        await db.flush()
        db.add(
            WikiPage(
                tenant_id=DEFAULT_TENANT_ID,
                drawer_id=drawer.id,
                slug='intro',
                title='指南',
                content_md='hello hi 有哪些抽屉',
            )
        )
        mount = StewardMount(
            tenant_id=DEFAULT_TENANT_ID,
            name='ChatMount',
            mount_scope='user_personal_hosted',
            runtime_type='self_runtime',
            persona_id=persona.id,
            service_agent_token_id=agent_tok.id,
            owner_user_id=admin.id,
            model_provider_id=provider.id,
            entry_modes_json=entry_modes if entry_modes is not None else ['dm', 'group'],
            allowed_scopes_json=['kb:search', 'file:read'],
            status='active',
        )
        grant = AgentDelegationGrant(
            tenant_id=DEFAULT_TENANT_ID,
            user_id=admin.id,
            agent_token_id=agent_tok.id,
            scope_key='kb:search',
            constraint_json={'drawer_ids': [str(drawer.id), str(public_drawer.id)]},
            is_enabled=True,
            require_passphrase=False,
            confirmed_in_web_at=datetime.now(timezone.utc)
            + (timedelta(days=-1) if confirmed else timedelta(days=1)),
        )
        db.add_all([mount, grant])
        await db.commit()
        return (admin.id, drawer.id, public_drawer.id, mount.id, raw_tok, grant.id)


@pytest.mark.asyncio
async def test_web_chat_does_not_require_agent_or_delegation_grant(client, db_session_factory):
    tok, _ = await login_user(client, 'admin', 'Admin@123456')
    _, drawer_id, _, _, _, _ = await _seed_chat_fixture(
        db_session_factory,
        entry_modes=['group'],
        confirmed=False,
        privacy_mode='local_only',
    )
    s_resp = await client.post(
        '/api/v1/chat/sessions',
        headers=auth_headers(tok),
        json={'drawer_ids': [str(drawer_id)]},
    )
    assert s_resp.status_code == 201
    sid = s_resp.json()['id']
    m_resp = await client.post(
        f'/api/v1/chat/sessions/{sid}/messages',
        headers=auth_headers(tok),
        json={'content': '有哪些抽屉'},
    )
    assert m_resp.status_code == 200
    assert m_resp.json()['status'] == 'fallback_search'
    assert m_resp.json()['assistant_message']['citations'][0]['drawer_id'] == str(drawer_id)
    async with db_session_factory() as db:
        session = await db.scalar(select(WebChatSession).where(WebChatSession.id == sid))
        assert session is not None
        audit = await db.scalar(
            select(AuditLog).where(
                AuditLog.action == 'web_chat.turn', AuditLog.target_id == session.id
            )
        )
        assert audit is not None and audit.target_type == 'web_chat_session'


@pytest.mark.asyncio
async def test_web_chat_privacy_modes_and_protocols(client, db_session_factory, monkeypatch):
    tok, _ = await login_user(client, 'admin', 'Admin@123456')
    called = []

    async def fake_post_chat(model, payload):
        called.append((model.api_protocol, payload))
        if model.api_protocol == 'openai_responses':
            return {
                'output': [
                    {
                        'type': 'message',
                        'content': [{'type': 'output_text', 'text': 'responses ok'}],
                    }
                ]
            }
        assert 'tools' not in payload and len(payload['messages']) == 2
        assert '指南' in payload['messages'][1]['content']
        return {'choices': [{'message': {'role': 'assistant', 'content': 'chat tool ok'}}]}

    monkeypatch.setattr('app.services.web_chat_gateway._post_upstream', fake_post_chat)
    _, d_dis, _, _, _, _ = await _seed_chat_fixture(db_session_factory, privacy_mode='disabled')
    sid = (
        await client.post(
            '/api/v1/chat/sessions', headers=auth_headers(tok), json={'drawer_ids': [str(d_dis)]}
        )
    ).json()['id']
    r_dis = await client.post(
        f'/api/v1/chat/sessions/{sid}/messages',
        headers=auth_headers(tok),
        json={'content': 'hello'},
    )
    assert r_dis.status_code == 200
    assert r_dis.json()['status'] == 'fallback_search'
    assert r_dis.json()['assistant_message']['citations'][0]['title'] == '指南'
    assert '指南' in r_dis.text and not called
    _, d_loc, _, _, _, _ = await _seed_chat_fixture(
        db_session_factory, privacy_mode='local_only', is_local=False
    )
    sid_loc = (
        await client.post(
            '/api/v1/chat/sessions', headers=auth_headers(tok), json={'drawer_ids': [str(d_loc)]}
        )
    ).json()['id']
    r_loc = await client.post(
        f'/api/v1/chat/sessions/{sid_loc}/messages',
        headers=auth_headers(tok),
        json={'content': 'hello'},
    )
    assert r_loc.status_code == 200
    assert r_loc.json()['status'] == 'fallback_search'
    assert not called
    _, d_chat, _, _, _, _ = await _seed_chat_fixture(db_session_factory, protocol='openai_chat')
    sid_c = (
        await client.post(
            '/api/v1/chat/sessions', headers=auth_headers(tok), json={'drawer_ids': [str(d_chat)]}
        )
    ).json()['id']
    r_c = await client.post(
        f'/api/v1/chat/sessions/{sid_c}/messages',
        headers=auth_headers(tok),
        json={'content': '有哪些抽屉'},
    )
    assert r_c.status_code == 200
    body_c = r_c.json()
    assert body_c['status'] == 'ok'
    assert body_c['assistant_message']['content'] == 'chat tool ok'
    assert body_c['assistant_message']['tool_calls'][0]['tool'] == 'kb_federated_search'
    assert body_c['assistant_message']['citations'][0]['wiki_page_id']
    async with db_session_factory() as db:
        msgs = (
            (await db.execute(select(WebChatMessage).where(WebChatMessage.session_id == sid_c)))
            .scalars()
            .all()
        )
        assert len(msgs) == 2
    _, d_resp, _, _, _, _ = await _seed_chat_fixture(
        db_session_factory, protocol='openai_responses'
    )
    sid_r = (
        await client.post(
            '/api/v1/chat/sessions', headers=auth_headers(tok), json={'drawer_ids': [str(d_resp)]}
        )
    ).json()['id']
    r_r = await client.post(
        f'/api/v1/chat/sessions/{sid_r}/messages', headers=auth_headers(tok), json={'content': 'hi'}
    )
    assert r_r.status_code == 200
    assert r_r.json()['status'] == 'ok'
    assert r_r.json()['assistant_message']['content'] == 'responses ok'


@pytest.mark.asyncio
async def test_web_chat_cross_user_isolation(client, db_session_factory):
    admin_tok, _ = await login_user(client, 'admin', 'Admin@123456')
    _, drawer_id, _, _, _, _ = await _seed_chat_fixture(db_session_factory)
    sid = (
        await client.post(
            '/api/v1/chat/sessions',
            headers=auth_headers(admin_tok),
            json={'drawer_ids': [str(drawer_id)]},
        )
    ).json()['id']
    u_resp = await client.post(
        '/api/v1/org/users',
        headers=auth_headers(admin_tok),
        json={
            'username': 'chat_other',
            'email': 'chat_other@company.local',
            'password': 'Password123!',
            'display_name': 'Other',
            'global_role': 'employee',
        },
    )
    assert u_resp.status_code in (200, 201), u_resp.text
    other_tok, _ = await login_user(client, 'chat_other', 'Password123!')
    assert (
        await client.get(f'/api/v1/chat/sessions/{sid}/messages', headers=auth_headers(other_tok))
    ).status_code == 404
    assert (
        await client.post(
            f'/api/v1/chat/sessions/{sid}/messages',
            headers=auth_headers(other_tok),
            json={'content': 'peek'},
        )
    ).status_code == 404
    assert (
        await client.post(
            '/api/v1/chat/sessions',
            headers=auth_headers(other_tok),
            json={'drawer_ids': [str(drawer_id)]},
        )
    ).status_code == 403


@pytest.mark.asyncio
async def test_mcp_group_mode_excludes_personal_drawers(client, db_session_factory):
    async with db_session_factory() as db:
        admin = await db.scalar(
            select(User).where(User.tenant_id == DEFAULT_TENANT_ID, User.username == 'admin')
        )
        priv_pool, pub_pool = await _get_pools(db, admin.id)
        pub = Drawer(
            tenant_id=DEFAULT_TENANT_ID,
            name='GrpPub',
            drawer_type='company_public',
            owner_user_id=admin.id,
            quota_pool_id=pub_pool.id,
            visibility_mode='org_open',
            join_policy='auto_join',
        )
        priv = Drawer(
            tenant_id=DEFAULT_TENANT_ID,
            name='GrpPriv',
            drawer_type='personal',
            owner_user_id=admin.id,
            quota_pool_id=priv_pool.id,
        )
        provider = AiModelProvider(
            tenant_id=DEFAULT_TENANT_ID,
            provider_key=f'grp_{uuid4().hex[:8]}',
            display_name='GrpLLM',
            base_url='https://mock.llm.local/v1',
            api_key_encrypted='',
            api_protocol='openai_chat',
            model_id='mock-model',
            model_name='Mock Model',
            capability_slot='text_llm',
            is_default=True,
        )
        persona = AgentPersona(
            tenant_id=DEFAULT_TENANT_ID,
            name='OrgBot',
            owner_scope='org_shared',
            owner_user_id=None,
            role_preset='default',
            system_prompt='org bot',
            default_drawer_ids_json=[],
            status='active',
        )
        from app.core.security import generate_agent_token

        raw_tok, tok_hash = generate_agent_token()
        tok = AgentToken(
            tenant_id=DEFAULT_TENANT_ID,
            user_id=admin.id,
            name='OrgTok',
            agent_type='custom',
            token_kind='mount_runtime',
            token_hash=tok_hash,
            is_active=True,
        )
        db.add_all([pub, priv, provider, persona, tok])
        await db.flush()
        mount = StewardMount(
            tenant_id=DEFAULT_TENANT_ID,
            name='OrgMount',
            mount_scope='org_group',
            runtime_type='self_runtime',
            persona_id=persona.id,
            service_agent_token_id=tok.id,
            owner_user_id=admin.id,
            model_provider_id=provider.id,
            entry_modes_json=['dm', 'group'],
            allowed_scopes_json=['kb:search'],
            status='active',
        )
        grant = AgentDelegationGrant(
            tenant_id=DEFAULT_TENANT_ID,
            user_id=admin.id,
            agent_token_id=tok.id,
            scope_key='kb:search',
            constraint_json={'drawer_ids': [str(pub.id), str(priv.id)]},
            is_enabled=True,
            require_passphrase=False,
            confirmed_in_web_at=datetime.now(timezone.utc) - timedelta(days=1),
        )
        db.add_all([mount, grant])
        await db.flush()
        db.add(
            AgentAssignment(
                tenant_id=DEFAULT_TENANT_ID, mount_id=mount.id, user_id=admin.id, role='owner'
            )
        )
        await db.flush()
        binding = ChannelBinding(
            tenant_id=DEFAULT_TENANT_ID,
            platform='feishu_group',
            external_chat_id='oc_test_group_1',
            display_name='测试群',
            bound_drawer_ids_json=[str(pub.id)],
            owner_mode='self_runtime',
            primary_broadcaster_mount_id=mount.id,
            responder_mount_ids_json=[str(mount.id)],
            enabled=True,
        )
        db.add(binding)
        await db.commit()
        mount_id = mount.id
        priv_name = priv.name
        pub_name = pub.name
    from test_steward_security import call

    context = {
        'platform': 'feishu_group',
        'external_chat_id': 'oc_test_group_1',
        'sender_external_id': 'ou_someone',
        'target_mount_id': str(mount_id),
    }
    result = await call(client, raw_tok, 'drawer_list_accessible', {}, context)
    assert pub_name in str(result) and priv_name not in str(result)


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['drawer_access_revoked', 'page_removed', 'ai_disabled'])
async def test_history_rechecks_drawer_access_and_citations(client, db_session_factory, change):
    admin_token, _ = await login_user(client, 'admin', 'Admin@123456')
    _, drawer_id, _, _, _, _ = await _seed_chat_fixture(
        db_session_factory, privacy_mode='local_only'
    )
    username = f'chat_scope_{uuid4().hex[:8]}'
    created = await client.post(
        '/api/v1/org/users',
        headers=auth_headers(admin_token),
        json={
            'username': username,
            'email': f'{username}@company.local',
            'password': 'Password123!',
            'display_name': '快问范围测试',
            'global_role': 'employee',
        },
    )
    assert created.status_code in (200, 201), created.text
    user_token, _ = await login_user(client, username, 'Password123!')
    async with db_session_factory() as db:
        owner = await db.scalar(
            select(User).where(User.tenant_id == DEFAULT_TENANT_ID, User.username == username)
        )
        assert owner is not None
        (await db.get(Drawer, drawer_id)).owner_user_id = owner.id
        await db.commit()

    headers = auth_headers(user_token)
    session_response = await client.post(
        '/api/v1/chat/sessions',
        headers=headers,
        json={'drawer_ids': [str(drawer_id)]},
    )
    assert session_response.status_code == 201, session_response.text
    session_id = session_response.json()['id']
    url = f'/api/v1/chat/sessions/{session_id}/messages'
    answer = await client.post(url, headers=headers, json={'content': 'hello'})
    assert answer.status_code == 200
    assert answer.json()['assistant_message']['citations'][0]['drawer_id'] == str(drawer_id)
    assert '指南' in (await client.get(url, headers=headers)).text

    async with db_session_factory() as db:
        if change == 'drawer_access_revoked':
            admin = await db.scalar(
                select(User).where(User.tenant_id == DEFAULT_TENANT_ID, User.username == 'admin')
            )
            assert admin is not None
            (await db.get(Drawer, drawer_id)).owner_user_id = admin.id
        elif change == 'ai_disabled':
            (await db.get(Drawer, drawer_id)).ai_privacy_mode = 'disabled'
        else:
            page = await db.scalar(select(WikiPage).where(WikiPage.drawer_id == drawer_id))
            assert page is not None
            await db.delete(page)
        await db.commit()

    history = await client.get(url, headers=headers)
    if change == 'ai_disabled':
        assert history.status_code == 200 and '指南' in history.text
    else:
        assert history.status_code == 200 and [message['role'] for message in history.json()] == [
            'user'
        ]
    followup = await client.post(url, headers=headers, json={'content': 'hello'})
    assert followup.status_code == 200
    expected = {
        'drawer_access_revoked': 'denied_consent',
        'page_removed': 'no_hits',
        'ai_disabled': 'fallback_search',
    }[change]
    assert followup.json()['status'] == expected


async def _seed_unified_chat_fixture(
    db_session_factory,
    *,
    owner_username='admin',
    privacy_modes=('cloud_allowed',),
    confirmed=True,
    mount_status='active',
    persona_status='active',
    grant_revoked=False,
    grant_drawers='all',
    grant_scope='file:read',
    mount_override=None,
    mount_scopes=('kb:search', 'file:read'),
):
    async with db_session_factory() as db:
        owner = await db.scalar(
            select(User).where(User.tenant_id == DEFAULT_TENANT_ID, User.username == owner_username)
        )
        assert owner is not None
        priv_pool, _pub_pool = await _get_pools(db, owner.id)
        drawers = []
        for index, mode in enumerate(privacy_modes):
            drawer = Drawer(
                tenant_id=DEFAULT_TENANT_ID,
                name=f'UniDrawer-{index}-{uuid4().hex[:6]}',
                drawer_type='personal',
                owner_user_id=owner.id,
                quota_pool_id=priv_pool.id,
                ai_privacy_mode=mode,
            )
            db.add(drawer)
            drawers.append(drawer)
        provider = AiModelProvider(
            tenant_id=DEFAULT_TENANT_ID,
            provider_key=f'uni_{uuid4().hex[:8]}',
            display_name='UniTenantLLM',
            base_url='https://tenant.llm.local/v1',
            api_key_encrypted='',
            api_protocol='openai_chat',
            model_id='tenant-mock',
            model_name='Tenant Mock',
            capability_slot='text_llm',
            is_local_private=False,
            is_default=True,
        )
        persona = AgentPersona(
            tenant_id=DEFAULT_TENANT_ID,
            name='UniPersona',
            owner_scope='user_personal',
            owner_user_id=owner.id,
            role_preset='default',
            system_prompt='统一对话测试助手。',
            default_drawer_ids_json=[],
            status=persona_status,
        )
        raw_tok = f'drw_{uuid4().hex}{uuid4().hex}'
        agent_tok = AgentToken(
            tenant_id=DEFAULT_TENANT_ID,
            user_id=owner.id,
            name='UniTok',
            agent_type='custom',
            token_kind='mount_runtime',
            token_hash=hash_agent_token(raw_tok),
            is_active=True,
        )
        db.add_all([provider, persona, agent_tok])
        await db.flush()
        for drawer in drawers:
            db.add(
                WikiPage(
                    tenant_id=DEFAULT_TENANT_ID,
                    drawer_id=drawer.id,
                    slug=f'guide-{uuid4().hex[:6]}',
                    title='指南',
                    content_md='hello hi 有哪些抽屉',
                )
            )
        mount = StewardMount(
            tenant_id=DEFAULT_TENANT_ID,
            name='UniMount',
            mount_scope='user_personal_hosted',
            runtime_type='self_runtime',
            persona_id=persona.id,
            service_agent_token_id=agent_tok.id,
            owner_user_id=owner.id,
            model_provider_id=None if mount_override else provider.id,
            model_override_json=mount_override or {},
            entry_modes_json=['dm', 'group'],
            allowed_scopes_json=list(mount_scopes),
            status=mount_status,
        )
        drawer_ids = [str(drawer.id) for drawer in drawers]
        grant = AgentDelegationGrant(
            tenant_id=DEFAULT_TENANT_ID,
            user_id=owner.id,
            agent_token_id=agent_tok.id,
            scope_key=grant_scope,
            constraint_json={}
            if grant_drawers == 'all'
            else {'drawer_ids': [str(item) for item in grant_drawers]},
            is_enabled=True,
            require_passphrase=False,
            confirmed_in_web_at=datetime.now(timezone.utc)
            + (timedelta(days=-1) if confirmed else timedelta(days=1)),
            revoked_at=datetime.now(timezone.utc) - timedelta(hours=1) if grant_revoked else None,
        )
        db.add_all([mount, grant])
        await db.commit()
        return {
            'owner_id': owner.id,
            'drawer_ids': drawer_ids,
            'mount_id': mount.id,
            'grant_id': grant.id,
            'token_id': agent_tok.id,
            'provider_id': provider.id,
        }


@pytest.mark.asyncio
async def test_unified_chat_assistants_all_accessible_and_privacy_downgrade(
    client, db_session_factory, monkeypatch
):
    admin_tok, _ = await login_user(client, 'admin', 'Admin@123456')
    called = []

    async def fake_post_chat(model, payload):
        called.append((model.base_url, model.model_id, payload))
        return {'choices': [{'message': {'role': 'assistant', 'content': 'mounted ok'}}]}

    monkeypatch.setattr('app.services.web_chat_gateway._post_upstream', fake_post_chat)
    override = {
        'base_url': 'https://cloud.example.com/v1',
        'model_id': 'cloud-chat',
        'api_protocol': 'openai_chat',
        'api_key_encrypted': encrypt_secret('sk-cloud-override'),
    }
    fx = await _seed_unified_chat_fixture(
        db_session_factory, privacy_modes=('cloud_allowed', 'local_only'), mount_override=override
    )
    headers = auth_headers(admin_tok)
    assistants = await client.get('/api/v1/chat/assistants', headers=headers)
    assert assistants.status_code == 200, assistants.text
    items = assistants.json()['assistants']
    assert items[0]['id'] == 'builtin' and items[0]['kind'] == 'builtin'
    mount_items = [item for item in items if item.get('mount_id') == str(fx['mount_id'])]
    assert len(mount_items) == 1 and mount_items[0]['model_label'] == 'cloud-chat'
    assert 'sk-cloud-override' not in assistants.text and 'api_key' not in assistants.text

    created = await client.post(
        '/api/v1/chat/sessions',
        headers=headers,
        json={'all_accessible': True, 'mount_id': str(fx['mount_id'])},
    )
    assert created.status_code == 201, created.text
    session = created.json()
    assert set(fx['drawer_ids']).issubset(set(session['drawer_ids']))
    assert session['mount_id'] == str(fx['mount_id'])
    sent = await client.post(
        f"/api/v1/chat/sessions/{session['id']}/messages",
        headers=headers,
        json={'content': '有哪些抽屉'},
    )
    assert sent.status_code == 200, sent.text
    assert sent.json()['status'] == 'fallback_search'
    assert sent.json()['assistant_message']['status'] == 'fallback_search'
    assert not called

    fx2 = await _seed_unified_chat_fixture(
        db_session_factory, privacy_modes=('cloud_allowed', 'disabled')
    )
    created2 = await client.post(
        '/api/v1/chat/sessions',
        headers=headers,
        json={'all_accessible': True, 'mount_id': str(fx2['mount_id'])},
    )
    assert created2.status_code == 201, created2.text
    sent2 = await client.post(
        f"/api/v1/chat/sessions/{created2.json()['id']}/messages",
        headers=headers,
        json={'content': '有哪些抽屉'},
    )
    assert sent2.status_code == 200 and sent2.json()['status'] == 'fallback_search' and not called

    fx3 = await _seed_unified_chat_fixture(
        db_session_factory, privacy_modes=('cloud_allowed',), mount_override=override
    )
    created3 = await client.post(
        '/api/v1/chat/sessions',
        headers=headers,
        json={'drawer_ids': fx3['drawer_ids'], 'mount_id': str(fx3['mount_id'])},
    )
    assert created3.status_code == 201, created3.text
    sent3 = await client.post(
        f"/api/v1/chat/sessions/{created3.json()['id']}/messages",
        headers=headers,
        json={'content': '有哪些抽屉'},
    )
    assert sent3.status_code == 200 and sent3.json()['status'] == 'ok', sent3.text
    assert (
        len(called) == 1
        and called[0][0] == 'https://cloud.example.com/v1'
        and called[0][1] == 'cloud-chat'
    )
    assert '统一对话测试助手' in called[0][2]['messages'][0]['content']
    assert 'sk-cloud-override' not in sent3.text

    # Redline #4: org_group shared assistant must never bind personal private drawers.
    async with db_session_factory() as db:
        admin = await db.scalar(
            select(User).where(User.tenant_id == DEFAULT_TENANT_ID, User.username == 'admin')
        )
        assert admin is not None
        org_persona = AgentPersona(
            tenant_id=DEFAULT_TENANT_ID,
            name='OrgSharedPersona',
            owner_scope='org_shared',
            owner_user_id=None,
            role_preset='default',
            system_prompt='公司共享助手。',
            status='active',
        )
        raw_tok = f'drw_{uuid4().hex}{uuid4().hex}'
        org_tok = AgentToken(
            tenant_id=DEFAULT_TENANT_ID,
            user_id=admin.id,
            name='OrgTok',
            agent_type='custom',
            token_kind='mount_runtime',
            token_hash=hash_agent_token(raw_tok),
            is_active=True,
        )
        db.add_all([org_persona, org_tok])
        await db.flush()
        org_mount = StewardMount(
            tenant_id=DEFAULT_TENANT_ID,
            name='OrgSharedMount',
            mount_scope='org_group',
            runtime_type='hermes',
            persona_id=org_persona.id,
            service_agent_token_id=org_tok.id,
            owner_user_id=admin.id,
            model_override_json={},
            entry_modes_json=['dm', 'group'],
            allowed_scopes_json=['kb:search', 'file:read'],
            status='active',
        )
        db.add(org_mount)
        await db.commit()
        org_mount_id = str(org_mount.id)
    denied_personal = await client.post(
        '/api/v1/chat/sessions',
        headers=headers,
        json={'drawer_ids': fx3['drawer_ids'], 'mount_id': org_mount_id},
    )
    assert denied_personal.status_code == 403 and '个人私有' in denied_personal.json().get(
        'detail', ''
    )


@pytest.mark.asyncio
async def test_unified_mount_chat_web_session_without_grant_and_real_guards(
    client, db_session_factory, monkeypatch
):
    admin_tok, _ = await login_user(client, 'admin', 'Admin@123456')
    called = []

    async def fake_post_chat(model, payload):
        called.append(payload)
        return {'choices': [{'message': {'role': 'assistant', 'content': 'mounted ok'}}]}

    monkeypatch.setattr('app.services.web_chat_gateway._post_upstream', fake_post_chat)
    headers = auth_headers(admin_tok)

    unconfirmed = await _seed_unified_chat_fixture(db_session_factory, confirmed=False)
    created = await client.post(
        '/api/v1/chat/sessions',
        headers=headers,
        json={'drawer_ids': unconfirmed['drawer_ids'], 'mount_id': str(unconfirmed['mount_id'])},
    )
    assert created.status_code == 201, created.text
    allowed = await client.post(
        f"/api/v1/chat/sessions/{created.json()['id']}/messages",
        headers=headers,
        json={'content': 'hello'},
    )
    assert allowed.status_code == 200 and allowed.json()['status'] == 'ok', allowed.text
    assert len(called) == 1
    async with db_session_factory() as db:
        audits = (
            (
                await db.execute(
                    select(AuditLog).where(
                        AuditLog.action == 'web_chat.turn',
                        AuditLog.target_id == created.json()['id'],
                        AuditLog.result == 'success',
                    )
                )
            )
            .scalars()
            .all()
        )
        assert audits
        audit = audits[-1]
        assert audit.actor_user_id == unconfirmed['owner_id']
        assert audit.auth_mode == 'web_session'
        assert audit.agent_token_id is None and audit.delegation_grant_id is None
        assert audit.detail_json.get('mount_id') == str(unconfirmed['mount_id'])

    revoked = await _seed_unified_chat_fixture(db_session_factory, grant_revoked=True)
    created_r = await client.post(
        '/api/v1/chat/sessions',
        headers=headers,
        json={'drawer_ids': revoked['drawer_ids'], 'mount_id': str(revoked['mount_id'])},
    )
    assert created_r.status_code == 201, created_r.text
    allowed_r = await client.post(
        f"/api/v1/chat/sessions/{created_r.json()['id']}/messages",
        headers=headers,
        json={'content': 'hello'},
    )
    assert allowed_r.status_code == 200 and allowed_r.json()['status'] == 'ok', allowed_r.text
    assert len(called) == 2

    disabled = await _seed_unified_chat_fixture(db_session_factory, mount_status='disabled')
    assert (
        await client.post(
            '/api/v1/chat/sessions',
            headers=headers,
            json={'drawer_ids': disabled['drawer_ids'], 'mount_id': str(disabled['mount_id'])},
        )
    ).status_code == 403
    role_off = await _seed_unified_chat_fixture(db_session_factory, persona_status='disabled')
    assert (
        await client.post(
            '/api/v1/chat/sessions',
            headers=headers,
            json={'drawer_ids': role_off['drawer_ids'], 'mount_id': str(role_off['mount_id'])},
        )
    ).status_code == 403

    no_scope = await _seed_unified_chat_fixture(db_session_factory, mount_scopes=('kb:search',))
    created_ns = await client.post(
        '/api/v1/chat/sessions',
        headers=headers,
        json={'drawer_ids': no_scope['drawer_ids'], 'mount_id': str(no_scope['mount_id'])},
    )
    assert created_ns.status_code == 201, created_ns.text
    denied_ns = await client.post(
        f"/api/v1/chat/sessions/{created_ns.json()['id']}/messages",
        headers=headers,
        json={'content': 'hello'},
    )
    assert denied_ns.status_code == 403 and 'file:read' in denied_ns.json().get('detail', '')
    assert len(called) == 2

    lost_acl = await _seed_unified_chat_fixture(db_session_factory)
    created_la = await client.post(
        '/api/v1/chat/sessions',
        headers=headers,
        json={'drawer_ids': lost_acl['drawer_ids'], 'mount_id': str(lost_acl['mount_id'])},
    )
    assert created_la.status_code == 201, created_la.text
    async with db_session_factory() as db:
        other_owner = await db.scalar(
            select(User).where(User.tenant_id == DEFAULT_TENANT_ID, User.username == 'zhangsan')
        )
        assert other_owner is not None
        for drawer_id in lost_acl['drawer_ids']:
            (await db.get(Drawer, drawer_id)).owner_user_id = other_owner.id
        await db.commit()
    denied_la = await client.post(
        f"/api/v1/chat/sessions/{created_la.json()['id']}/messages",
        headers=headers,
        json={'content': 'hello'},
    )
    assert denied_la.status_code == 403 and '不可访问' in denied_la.json().get('detail', '')
    assert len(called) == 2
    async with db_session_factory() as db:
        denied_audits = (
            (
                await db.execute(
                    select(AuditLog).where(
                        AuditLog.action == 'web_chat.turn',
                        AuditLog.target_id == created_la.json()['id'],
                        AuditLog.result == 'denied_scope',
                    )
                )
            )
            .scalars()
            .all()
        )
        assert denied_audits
        assert (
            denied_audits[-1].actor_user_id == lost_acl['owner_id']
            and denied_audits[-1].agent_token_id is None
            and denied_audits[-1].delegation_grant_id is None
        )

    username = f'uni_other_{uuid4().hex[:6]}'
    resp = await client.post(
        '/api/v1/org/users',
        headers=headers,
        json={
            'username': username,
            'email': f'{username}@company.local',
            'password': 'Password123!',
            'display_name': 'Other',
            'global_role': 'employee',
        },
    )
    assert resp.status_code in (200, 201), resp.text
    other_tok, _ = await login_user(client, username, 'Password123!')
    admin_fx = await _seed_unified_chat_fixture(db_session_factory)
    async with db_session_factory() as db:
        other = await db.scalar(
            select(User).where(User.tenant_id == DEFAULT_TENANT_ID, User.username == username)
        )
        priv_pool, _ = await _get_pools(db, other.id)
        own_drawer = Drawer(
            tenant_id=DEFAULT_TENANT_ID,
            name=f'OtherDrawer-{uuid4().hex[:6]}',
            drawer_type='personal',
            owner_user_id=other.id,
            quota_pool_id=priv_pool.id,
            ai_privacy_mode='cloud_allowed',
        )
        db.add(own_drawer)
        await db.commit()
        own_drawer_id = str(own_drawer.id)
    unassigned = await client.post(
        '/api/v1/chat/sessions',
        headers=auth_headers(other_tok),
        json={'drawer_ids': [own_drawer_id], 'mount_id': str(admin_fx['mount_id'])},
    )
    assert unassigned.status_code == 403 and '未分配' in unassigned.json().get('detail', '')


@pytest.mark.asyncio
async def test_unified_mount_chat_revokes_drawer_and_hides_citations(
    client, db_session_factory, monkeypatch
):
    admin_tok, _ = await login_user(client, 'admin', 'Admin@123456')

    async def fake_post_chat(model, payload):
        return {'choices': [{'message': {'role': 'assistant', 'content': 'mounted ok'}}]}

    monkeypatch.setattr('app.services.web_chat_gateway._post_upstream', fake_post_chat)
    username = f'uni_scope_{uuid4().hex[:6]}'
    created_user = await client.post(
        '/api/v1/org/users',
        headers=auth_headers(admin_tok),
        json={
            'username': username,
            'email': f'{username}@company.local',
            'password': 'Password123!',
            'display_name': '范围测试',
            'global_role': 'employee',
        },
    )
    assert created_user.status_code in (200, 201), created_user.text
    user_tok, _ = await login_user(client, username, 'Password123!')
    fx = await _seed_unified_chat_fixture(db_session_factory, owner_username=username)
    headers = auth_headers(user_tok)
    created = await client.post(
        '/api/v1/chat/sessions',
        headers=headers,
        json={'drawer_ids': fx['drawer_ids'], 'mount_id': str(fx['mount_id'])},
    )
    assert created.status_code == 201, created.text
    url = f"/api/v1/chat/sessions/{created.json()['id']}/messages"
    answer = await client.post(url, headers=headers, json={'content': '有哪些抽屉'})
    assert answer.status_code == 200 and answer.json()['status'] == 'ok'
    assert answer.json()['assistant_message']['citations'][0]['drawer_id'] == fx['drawer_ids'][0]
    assert answer.json()['assistant_message']['model_label'] == 'UniTenantLLM'
    assert '指南' in (await client.get(url, headers=headers)).text
    async with db_session_factory() as db:
        admin = await db.scalar(
            select(User).where(User.tenant_id == DEFAULT_TENANT_ID, User.username == 'admin')
        )
        for drawer_id in fx['drawer_ids']:
            (await db.get(Drawer, drawer_id)).owner_user_id = admin.id
        await db.commit()
    history = await client.get(url, headers=headers)
    assert history.status_code == 200 and [message['role'] for message in history.json()] == [
        'user'
    ]
    followup = await client.post(url, headers=headers, json={'content': '还在吗'})
    assert followup.status_code == 403
    async with db_session_factory() as db:
        audit = await db.scalar(
            select(AuditLog).where(
                AuditLog.action == 'web_chat.turn',
                AuditLog.result == 'denied_scope',
                AuditLog.target_id == created.json()['id'],
            )
        )
        assert audit is not None


@pytest.mark.asyncio
async def test_unified_quick_ask_never_borrows_mount_key_and_keeps_no_memory(
    client, db_session_factory, monkeypatch
):
    admin_tok, _ = await login_user(client, 'admin', 'Admin@123456')
    headers = auth_headers(admin_tok)
    called = []

    async def fake_post_chat(model, payload):
        called.append((model.base_url, model.model_id, payload))
        return {'choices': [{'message': {'role': 'assistant', 'content': 'quick ok'}}]}

    monkeypatch.setattr('app.services.web_chat_gateway._post_upstream', fake_post_chat)
    override = {
        'base_url': 'https://personal-cloud.example.com/v1',
        'model_id': 'personal-key-model',
        'api_protocol': 'openai_chat',
        'api_key_encrypted': encrypt_secret('sk-personal-should-not-use'),
    }
    fx = await _seed_unified_chat_fixture(
        db_session_factory, privacy_modes=('cloud_allowed',), mount_override=override
    )
    created = await client.post(
        '/api/v1/chat/sessions', headers=headers, json={'drawer_ids': fx['drawer_ids']}
    )
    assert created.status_code == 201, created.text
    session = created.json()
    assert session['mount_id'] is None and session['module_agent_id'] is None
    url = f"/api/v1/chat/sessions/{session['id']}/messages"
    first = await client.post(url, headers=headers, json={'content': 'hello 第一问'})
    second = await client.post(url, headers=headers, json={'content': 'hello 第二问'})
    assert first.status_code == 200 and first.json()['status'] == 'ok'
    assert second.status_code == 200 and second.json()['status'] == 'ok'
    assert len(called) == 2
    assert all(
        call[0] == 'https://tenant.llm.local/v1' and call[1] == 'tenant-mock' for call in called
    )
    second_messages = called[1][2]['messages']
    assert second_messages[0]['role'] == 'system'
    assert second_messages[-1]['role'] == 'user'
    assert 'hello 第二问' in second_messages[-1]['content']
    # User-confirmed multi-turn window: same session replays ACL-verified prior turns
    assert any(m['role'] == 'user' and 'hello 第一问' in m['content'] for m in second_messages[1:-1])
    assert 'sk-personal' not in str(called)
    # Cross-session isolation: a brand-new Fast Ask session carries ZERO memory from the prior session
    fresh = await client.post(
        '/api/v1/chat/sessions', headers=headers, json={'drawer_ids': fx['drawer_ids']}
    )
    assert fresh.status_code == 201
    third = await client.post(
        f"/api/v1/chat/sessions/{fresh.json()['id']}/messages",
        headers=headers,
        json={'content': 'hello 新会话'},
    )
    assert third.status_code == 200 and third.json()['status'] == 'ok'
    third_messages = called[2][2]['messages']
    assert len(third_messages) == 2
    assert 'hello 第一问' not in str(third_messages) and 'quick ok' not in str(third_messages)
    assert second.json()['assistant_message']['model_label'] == 'UniTenantLLM'
    async with db_session_factory() as db:
        providers = (
            (
                await db.execute(
                    select(AiModelProvider).where(
                        AiModelProvider.tenant_id == DEFAULT_TENANT_ID,
                        AiModelProvider.capability_slot == 'text_llm',
                    )
                )
            )
            .scalars()
            .all()
        )
        for provider in providers:
            provider.capability_slot = 'embedding'
        await db.commit()
    fourth = await client.post(url, headers=headers, json={'content': 'hello 第三问'})
    assert fourth.status_code == 200 and fourth.json()['status'] == 'fallback_search'
    assert len(called) == 3


@pytest.mark.asyncio
async def test_web_chat_session_rename_archive_and_isolation(client, db_session_factory):
    admin_tok, _ = await login_user(client, 'admin', 'Admin@123456')
    _, drawer_id, _, _, _, _ = await _seed_chat_fixture(db_session_factory)
    created = await client.post(
        '/api/v1/chat/sessions',
        headers=auth_headers(admin_tok),
        json={'drawer_ids': [str(drawer_id)], 'title': '新对话'},
    )
    assert created.status_code == 201
    sid = created.json()['id']
    assert created.json()['archived_at'] is None
    renamed = await client.patch(
        f'/api/v1/chat/sessions/{sid}', headers=auth_headers(admin_tok), json={'title': '季度复盘'}
    )
    assert renamed.status_code == 200 and renamed.json()['title'] == '季度复盘'
    assert (
        await client.patch(
            f'/api/v1/chat/sessions/{sid}', headers=auth_headers(admin_tok), json={'title': '  '}
        )
    ).status_code == 422
    archived = await client.patch(
        f'/api/v1/chat/sessions/{sid}', headers=auth_headers(admin_tok), json={'archived': True}
    )
    assert archived.status_code == 200 and archived.json()['archived_at'] is not None
    listed = (await client.get('/api/v1/chat/sessions', headers=auth_headers(admin_tok))).json()
    assert all(row['id'] != sid for row in listed)
    listed_all = (
        await client.get(
            '/api/v1/chat/sessions?include_archived=true', headers=auth_headers(admin_tok)
        )
    ).json()
    assert any(row['id'] == sid for row in listed_all)
    restored = await client.patch(
        f'/api/v1/chat/sessions/{sid}',
        headers=auth_headers(admin_tok),
        json={'archived': False, 'title': '季度复盘 v2'},
    )
    assert (
        restored.status_code == 200
        and restored.json()['archived_at'] is None
        and restored.json()['title'] == '季度复盘 v2'
    )
    username = f'chat_patch_{uuid4().hex[:6]}'
    u_resp = await client.post(
        '/api/v1/org/users',
        headers=auth_headers(admin_tok),
        json={
            'username': username,
            'email': f'{username}@company.local',
            'password': 'Password123!',
            'display_name': 'PatchOther',
            'global_role': 'employee',
        },
    )
    assert u_resp.status_code in (200, 201), u_resp.text
    other_tok, _ = await login_user(client, username, 'Password123!')
    assert (
        await client.patch(
            f'/api/v1/chat/sessions/{sid}',
            headers=auth_headers(other_tok),
            json={'title': 'hijack'},
        )
    ).status_code == 404
    assert (
        await client.delete(f'/api/v1/chat/sessions/{sid}', headers=auth_headers(admin_tok))
    ).status_code == 204
    assert (
        await client.get(f'/api/v1/chat/sessions/{sid}/messages', headers=auth_headers(admin_tok))
    ).status_code == 404
