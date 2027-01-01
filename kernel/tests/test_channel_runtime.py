import asyncio
import hashlib
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit
import httpx
from sqlalchemy import select, update
from app.core.config import get_settings
from app.models import (
    AgentPersona,
    AssistantSchedule,
    AuditLog,
    ChannelBinding,
    ChannelDeliveryLog,
    ExternalIdentityAuthSession,
    StewardMount,
)
from test_phase1_invariants import auth_headers, login_user
from test_steward_security import call, delegate

pytest_plugins = ['test_steward_security']
API = '/api/v1/channel-runtime/deliveries'
WEB = '/api/v1/stewards'
IDENTITY = WEB + '/identity'
OAUTH = IDENTITY + '/feishu/oauth'


async def test_web_admin_overview_filters_mounts_and_deliveries(
    client, setup_mount, db_session_factory
):
    from app.core.tenant import tenant_scope
    from app.models.tenant import Tenant

    s = await setup_mount()
    personal = await setup_mount('user_personal_hosted', username='zhangsan')
    url = '/api/v1/system/overview'
    assert (await client.get(url)).status_code == 401
    for denied in (personal.web, s.token):
        assert (await client.get(url, headers=auth_headers(denied))).status_code == 403
    web = auth_headers(s.web)
    assert (await client.get(url, headers=web)).json() == {
        'configured_models': 0,
        'enabled_hermes': 2,
        'sent_24h': 0,
        'failed_24h': 0,
    }
    now = datetime.now(timezone.utc)
    async with db_session_factory() as db:
        other = Tenant(slug='other', name='Other')
        db.add(other)
        await db.flush()

        def delivery(key, status, hours):
            return ChannelDeliveryLog(
                binding_id=s.binding.id,
                mount_id=s.mount.id,
                platform=s.binding.platform,
                external_chat_id=s.binding.external_chat_id,
                kind='broadcast',
                dedupe_key=key,
                status=status,
                created_at=now - timedelta(hours=hours),
            )

        with tenant_scope(other.id):
            db.add(delivery('other', 'sent', 2))
            await db.flush()
        for i, (status, hours) in enumerate(
            [
                ('sent', 1),
                ('failed', 23),
                ('sent', 25),
                ('failed', -1),
                ('claimed', 1),
                ('skipped', 1),
            ]
        ):
            db.add(delivery(str(i), status, hours))
        await db.execute(
            update(StewardMount)
            .where(StewardMount.id == personal.mount.id)
            .values(status='disabled')
        )
        await db.execute(
            update(StewardMount).where(StewardMount.id == s.mount.id).values(deleted_at=now)
        )
        await db.commit()
    assert (await client.get(url, headers=web)).json() == {
        'configured_models': 0,
        'enabled_hermes': 0,
        'sent_24h': 1,
        'failed_24h': 1,
    }


async def test_delivery_permissions_and_idempotency(
    client, setup_mount, db_session_factory, monkeypatch
):
    s = await setup_mount()
    other = await setup_mount('user_personal_hosted', username='zhangsan')
    agent, web = (auth_headers(s.token), auth_headers(s.web))
    payload = dict(binding_id=str(s.binding.id), kind='broadcast', dedupe_key='broadcast:one')

    async def claim(headers=agent, **extra):
        return await client.post(API + '/claim', headers=headers, json=payload | extra)

    async def configure(**values):
        async with db_session_factory() as db:
            await db.execute(
                update(StewardMount)
                .where(StewardMount.id == s.mount.id)
                .values(runtime_type='self_runtime')
            )
            await db.execute(
                update(ChannelBinding)
                .where(ChannelBinding.id == s.binding.id)
                .values(owner_mode='self_runtime', **values)
            )
            await db.commit()

    monkeypatch.setattr(get_settings(), 'enable_channel_runtime', True)
    assert (await claim(kind='interaction')).status_code == 403
    await configure(realtime_broadcast_enabled=False)
    for kind in ('broadcast', 'cron', 'ingest'):
        assert (await claim(kind=kind)).status_code == 403
    await configure(realtime_broadcast_enabled=True)
    monkeypatch.setattr(get_settings(), 'enable_channel_runtime', False)
    assert 'runtime' not in await call(client, s.token, 'steward_resolve_context', s.ctx)
    assert (await claim()).status_code == 403
    monkeypatch.setattr(get_settings(), 'enable_channel_runtime', True)
    token = (
        await client.post(
            '/api/v1/agents/tokens', headers=web, json={'name': 'plain', 'agent_type': 'custom'}
        )
    ).json()
    for headers in (web, auth_headers(other.token), auth_headers(token['raw_token'])):
        assert (await claim(headers)).status_code == 403
    assert (await claim(dedupe_key='  ')).status_code == 422
    assert (await claim(secret='no')).status_code == 422
    ctx = await call(client, s.token, 'steward_resolve_context', s.ctx)
    assert ctx['runtime'] == dict(
        binding_id=str(s.binding.id),
        max_agent_hops=2,
        realtime_broadcast_enabled=True,
        schedule_enabled=False,
    )
    results = await asyncio.gather(claim(), claim())
    assert all((r.status_code == 200 for r in results)), results[0].text
    assert sorted((r.json()['claimed'] for r in results)) == [False, True]
    delivery = results[0].json()['delivery_id']
    report = API + '/' + delivery + '/report'
    assert (
        await client.post(report, headers=auth_headers(other.token), json={'status': 'sent'})
    ).status_code == 404
    assert (await client.post(report, headers=agent, json={'status': 'other'})).status_code == 400
    sent = await client.post(report, headers=agent, json={'status': 'sent', 'error': 'ignore'})
    assert sent.json()['delivered_at']
    assert (
        await client.post(report, headers=agent, json={'status': 'failed'})
    ).json() == sent.json()
    assert (await claim()).json() == dict(delivery_id=delivery, claimed=False, status='sent')
    for route in ('/deliveries', '/channel-runtime'):
        assert (await client.get(WEB + route, headers=auth_headers(other.web))).status_code == 403
    assert (await client.get(WEB + '/channel-runtime', headers=web)).json()['active_bindings'] == 2
    logs = (
        await client.get(WEB + '/deliveries', headers=web, params={'binding_id': s.binding.id})
    ).json()
    assert len(logs) == 1 and logs[0]['error'] is None
    async with db_session_factory() as db:
        audits = (
            await db.scalars(select(AuditLog).where(AuditLog.action.like('channel.delivery%')))
        ).all()
        assert len(audits) == 2 and all(
            (a.agent_token_id == s.token_id and a.delegation_grant_id for a in audits)
        )
    await configure(responder_mount_ids_json=[str(other.mount.id)])
    assert (await claim(kind='interaction')).status_code == 403
    await delegate(client, s, {'scope_key': 'file:read', 'is_enabled': False})
    assert (await claim()).status_code == 403


async def test_delivery_log_filters_utc_status_tenant_and_validation(
    client, setup_mount, db_session_factory
):
    from app.core.tenant import tenant_scope
    from app.models.tenant import Tenant

    s = await setup_mount()
    web = auth_headers(s.web)
    other = await setup_mount('user_personal_hosted', username='zhangsan')
    endpoint = WEB + '/deliveries'
    assert (await client.get(endpoint, headers=auth_headers(s.token))).status_code == 403
    assert (await client.get(endpoint, headers=auth_headers(other.web))).status_code == 403
    start = datetime(2026, 6, 17, tzinfo=timezone.utc)
    async with db_session_factory() as db:
        samples = [
            ('utc-start', 'sent', start),
            ('utc-end', 'failed', start + timedelta(days=1) - timedelta(microseconds=1)),
            ('next-day', 'skipped', start + timedelta(days=1)),
            ('previous-day', 'claimed', start - timedelta(microseconds=1)),
        ]

        def delivery(key, status, created_at, owner=s):
            return ChannelDeliveryLog(
                binding_id=owner.binding.id,
                mount_id=owner.mount.id,
                platform=owner.binding.platform,
                external_chat_id=owner.binding.external_chat_id,
                kind='broadcast',
                dedupe_key=key,
                status=status,
                created_at=created_at,
            )

        tenant = Tenant(slug='other', name='Other')
        db.add(tenant)
        await db.flush()
        with tenant_scope(tenant.id):
            db.add(delivery('foreign-tenant', 'failed', start))
            await db.flush()
        db.add(delivery('different-binding', 'failed', start, other))
        db.add_all([delivery(*sample) for sample in samples])
        await db.commit()
    base = {'binding_id': str(s.binding.id), 'from_date': '2026-06-17', 'to_date': '2026-06-17'}
    response = await client.get(endpoint, headers=web, params=base)
    assert response.status_code == 200, response.text
    assert [row['dedupe_key'] for row in response.json()] == ['utc-end', 'utc-start']
    for key, status, _ in samples:
        filtered = await client.get(
            endpoint,
            headers=web,
            params={
                'binding_id': s.binding.id,
                'status': status,
                'to_date': '9999-12-31',
                'limit': 1,
            },
        )
        assert filtered.status_code == 200 and [row['dedupe_key'] for row in filtered.json()] == [
            key
        ]
    for params in (
        base | {'status': 'unknown'},
        base | {'limit': '0'},
        base | {'limit': '201'},
        base | {'from_date': '2026-06-18', 'to_date': '2026-06-17'},
        base | {'binding_id': 'not-a-uuid'},
        base | {'from_date': 'not-a-date'},
    ):
        invalid = await client.get(endpoint, headers=web, params=params)
        assert invalid.status_code == 422, (params, invalid.text)


async def test_cron_claim_requires_active_schedule_for_same_binding(
    client, setup_mount, db_session_factory, monkeypatch
):
    s = await setup_mount()
    monkeypatch.setattr(get_settings(), 'enable_channel_runtime', True)
    async with db_session_factory() as db:
        await db.execute(
            update(StewardMount)
            .where(StewardMount.id == s.mount.id)
            .values(runtime_type='self_runtime')
        )
        await db.execute(
            update(ChannelBinding)
            .where(ChannelBinding.id == s.binding.id)
            .values(owner_mode='self_runtime')
        )
        db.add(
            AssistantSchedule(
                assistant_id=s.mount.id,
                binding_id=s.binding.id,
                cron_expr='0 9 * * *',
                timezone_name='Asia/Shanghai',
                created_by=s.uid,
                status='paused',
            )
        )
        await db.commit()
    agent = auth_headers(s.token)
    context = await call(client, s.token, 'steward_resolve_context', s.ctx)
    assert context['runtime']['schedule_enabled'] is False
    claim = {'binding_id': str(s.binding.id), 'kind': 'cron', 'dedupe_key': 'cron-paused'}
    assert (await client.post(API + '/claim', headers=agent, json=claim)).status_code == 403
    async with db_session_factory() as db:
        await db.execute(
            update(AssistantSchedule)
            .where(AssistantSchedule.assistant_id == s.mount.id)
            .values(status='active')
        )
        await db.commit()
    context = await call(client, s.token, 'steward_resolve_context', s.ctx)
    assert context['runtime']['schedule_enabled'] is True
    assert (
        await client.post(API + '/claim', headers=agent, json=claim | {'dedupe_key': 'cron-active'})
    ).status_code == 200
    async with db_session_factory() as db:
        schedule = await db.scalar(
            select(AssistantSchedule).where(AssistantSchedule.assistant_id == s.mount.id)
        )
        schedule.binding_id = None
        await db.commit()
    context = await call(client, s.token, 'steward_resolve_context', s.ctx)
    assert context['runtime']['schedule_enabled'] is False
    assert (
        await client.post(
            API + '/claim', headers=agent, json=claim | {'dedupe_key': 'cron-unbound'}
        )
    ).status_code == 403


async def test_persona_disable_and_delete_fail_closed_for_channel_runtime(
    client, setup_mount, db_session_factory, monkeypatch
):
    s = await setup_mount()
    monkeypatch.setattr(get_settings(), 'enable_channel_runtime', True)
    async with db_session_factory() as db:
        await db.execute(
            update(StewardMount)
            .where(StewardMount.id == s.mount.id)
            .values(runtime_type='self_runtime')
        )
        await db.execute(
            update(ChannelBinding)
            .where(ChannelBinding.id == s.binding.id)
            .values(owner_mode='self_runtime', realtime_broadcast_enabled=True)
        )
        await db.commit()
    payload = dict(binding_id=str(s.binding.id), kind='broadcast', dedupe_key='broadcast:persona')
    agent = auth_headers(s.token)
    assert (await client.post(API + '/claim', headers=agent, json=payload)).status_code == 200
    async with db_session_factory() as db:
        await db.execute(
            update(AgentPersona).where(AgentPersona.id == s.persona.id).values(status='disabled')
        )
        await db.commit()
    denied_disabled = await client.post(
        API + '/claim', headers=agent, json=payload | {'dedupe_key': 'broadcast:persona2'}
    )
    assert denied_disabled.status_code == 403, denied_disabled.text
    async with db_session_factory() as db:
        await db.execute(
            update(AgentPersona)
            .where(AgentPersona.id == s.persona.id)
            .values(status='active', deleted_at=datetime.now(timezone.utc))
        )
        await db.commit()
    denied_deleted = await client.post(
        API + '/claim', headers=agent, json=payload | {'dedupe_key': 'broadcast:persona3'}
    )
    assert denied_deleted.status_code == 403, denied_deleted.text


async def test_identity_session(client, db_session_factory, monkeypatch):
    web = auth_headers((await login_user(client, 'admin', 'Admin@123456'))[0])
    other = auth_headers((await login_user(client, 'zhangsan', 'User@123456'))[0])
    settings = get_settings()
    monkeypatch.setattr(settings, 'feishu_oauth_app_id', '')
    assert (await client.post(OAUTH + '/start', headers=web)).status_code == 503
    for key in ('app_id', 'app_secret', 'redirect_uri'):
        monkeypatch.setattr(settings, 'feishu_oauth_' + key, 'mock-' + key)

    async def start(headers=web):
        r = await client.post(OAUTH + '/start', headers=headers)
        assert r.status_code == 200 and 'mock-app_secret' not in r.text
        return parse_qs(urlsplit(r.json()['authorize_url']).query)['state'][0]

    async def complete(state, headers=web):
        return await client.post(
            OAUTH + '/complete', headers=headers, json={'code': 'test-code', 'state': state}
        )

    calls = []
    fail_provider = False

    async def exchange(self, request, **kwargs):
        if fail_provider:
            raise httpx.ConnectError('private-provider-detail')
        calls.append(request.url.path)
        if request.method == 'POST':
            return httpx.Response(200, json={'access_token': 'test-user-token'}, request=request)
        assert request.headers['authorization'] == 'Bearer test-user-token'
        return httpx.Response(
            200, json={'code': 0, 'data': {'open_id': 'ou_test'}}, request=request
        )

    original = httpx.AsyncClient.send

    async def mock_send(self, request, **kwargs):
        if request.url.host == 'open.feishu.cn':
            return await exchange(self, request, **kwargs)
        return await original(self, request, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, 'send', mock_send)
    state = await start()
    async with db_session_factory() as db:
        session = await db.scalar(select(ExternalIdentityAuthSession))
        assert session.state_hash == hashlib.sha256(state.encode()).hexdigest()
        session.expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        await db.commit()
    assert (await complete(state)).status_code in (400, 410)
    state = await start()
    assert (await complete(state, other)).status_code == 400
    responses = await asyncio.gather(complete(state), complete(state))
    assert sorted((r.status_code for r in responses)) == [200, 400]
    assert len(calls) == 2
    link = next((r.json() for r in responses if r.status_code == 200))
    assert link['verified_at'] and link['external_user_id'] == 'ou_test'
    path = IDENTITY + '/links/' + link['id']
    assert (await client.delete(path, headers=other)).status_code == 404
    assert (await client.delete(path, headers=web)).status_code == 204
    assert (await client.get(IDENTITY + '/links/me', headers=web)).json()[0]['verified_at'] is None
    assert (await complete(await start(other), other)).status_code == 409
    assert (await complete(await start())).json()['id'] == link['id']
    state = await start()
    fail_provider = True
    failure = await complete(state)
    assert failure.status_code == 502 and 'private-provider-detail' not in failure.text
    assert (await complete(state)).status_code == 400


async def test_unlink_revokes_hosted_delivery(client, setup_mount, monkeypatch):
    monkeypatch.setattr(get_settings(), 'enable_channel_runtime', True)
    s = await setup_mount('user_personal_hosted')
    agent = auth_headers(s.token)
    assert (await client.get(IDENTITY + '/links/me', headers=agent)).status_code == 403
    payload = dict(binding_id=str(s.binding.id), kind='interaction', dedupe_key='interaction:a')
    assert (await client.post(API + '/claim', headers=agent, json=payload)).status_code == 200
    await delegate(client, s, {'scope_key': 'file:read', 'is_enabled': False})
    assert (await client.post(API + '/claim', headers=agent, json=payload)).status_code == 403
    await delegate(client, s, {'scope_key': 'file:read', 'is_enabled': True})
    path = IDENTITY + '/links/' + str(s.link.id)
    assert (await client.delete(path, headers=auth_headers(s.web))).status_code == 204
    payload['dedupe_key'] = 'interaction:b'
    assert (await client.post(API + '/claim', headers=agent, json=payload)).status_code == 403
    await call(client, s.token, 'steward_resolve_context', s.ctx, denied=True)


async def test_disabled_persona_blocks_new_channel_delivery(client, setup_mount, monkeypatch):
    monkeypatch.setattr(get_settings(), 'enable_channel_runtime', True)
    s = await setup_mount('user_personal_hosted')
    agent = auth_headers(s.token)
    payload = {
        'binding_id': str(s.binding.id),
        'kind': 'interaction',
        'dedupe_key': 'persona-lifecycle:before-disable',
    }
    first = await client.post(API + '/claim', headers=agent, json=payload)
    assert first.status_code == 200, first.text
    persona = s.persona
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
        'status': 'disabled',
    }
    disabled = await client.put(
        f'/api/v1/stewards/personas/mine/{persona.id}', headers=auth_headers(s.web), json=body
    )
    assert disabled.status_code == 200, disabled.text
    blocked = await client.post(
        API + '/claim',
        headers=agent,
        json=payload | {'dedupe_key': 'persona-lifecycle:after-disable'},
    )
    assert blocked.status_code == 403, blocked.text
    assert (
        await client.get('/api/v1/stewards/personas/authorized', headers=agent)
    ).status_code == 403


async def test_failed_group_retry_confirmation_acl_and_idempotency(
    client, setup_mount, db_session_factory, monkeypatch
):
    from unittest.mock import AsyncMock
    from app.core.tenant import get_current_tenant_id
    from app.services import push_throttle_service as pushes

    s = await setup_mount()
    send = AsyncMock(return_value=(False, 'timeout'))
    monkeypatch.setattr(pushes, '_post_feishu_push', send)
    async with db_session_factory() as db:
        binding = await db.get(ChannelBinding, s.binding.id)
        binding.realtime_broadcast_enabled = binding.allow_proactive_broadcast = True
        await db.commit()
        for i in range(3):
            assert (
                await pushes.deliver_group_items(
                    db,
                    tenant_id=get_current_tenant_id(),
                    binding_id=binding.id,
                    items=[dict(drawer_id=str(s.public), summary=f'change {i}')],
                    coalesced=True,
                )
            )[0] == 'failed'
            await db.commit()
        rows = (
            await db.scalars(select(ChannelDeliveryLog).order_by(ChannelDeliveryLog.summary))
        ).all()
        assert len(rows) == 3
        rows[1].retry_payload_json = {
            **rows[1].retry_payload_json,
            'started': (datetime.now(timezone.utc) - timedelta(minutes=56)).isoformat(),
        }
        await db.commit()

    async def retry(row, token=s.web, **body):
        return await client.post(
            f'{WEB}/deliveries/{row.id}/retry', headers=auth_headers(token), json=body
        )

    assert (await retry(rows[0])).status_code == 422
    assert (await retry(rows[0], confirm=False)).status_code == 422
    assert (await retry(rows[0], confirm=True, text='new')).status_code == 422
    assert (await retry(rows[0], s.token, confirm=True)).status_code == 403
    send.return_value = (True, 'sent')
    first, second = await asyncio.gather(*(retry(rows[0], confirm=True) for _ in range(2)))
    assert first.status_code == second.status_code == 200, first.text
    assert first.json() == second.json() and first.json()['status'] == 'sent'
    assert 'retry_text' not in first.json() and 'retry_payload_json' not in first.json()
    assert send.await_args.kwargs == send.await_args_list[0].kwargs
    assert (await retry(rows[1], confirm=True)).json()['error'] == 'retry_window_expired'
    await delegate(client, s, dict(scope_key='file:read', is_enabled=False))
    assert (await retry(rows[2], confirm=True)).json()['status'] == 'failed'
    assert send.await_count == 4
