import hashlib
import json

from sqlalchemy import select

from app.models import AuditLog
from test_phase1_invariants import auth_headers, login_user
from test_v3_documents import invoke


async def test_sync_acl_preconditions_and_external_task(client, db_session_factory):
    web, _ = await login_user(client, 'admin', 'Admin@123456')
    session = auth_headers(web)
    drawers = (await client.get('/api/v1/drawers', headers=session)).json()['accessible']
    drawer = next(d['id'] for d in drawers if d['drawer_type'] == 'personal')
    other = next(d['id'] for d in drawers if d['id'] != drawer)
    url = f'/api/v1/drawers/{drawer}/assets'
    data = b'syncwatermelon'
    created = (await client.post(url, headers=session, files={'file': ('sync.txt', data, 'text/plain')})).json()
    token = (await client.post('/api/v1/agents/tokens', headers=session,
                               json={'name': 'sync', 'agent_type': 'custom'})).json()
    raw = token['raw_token']
    headers = auth_headers(raw)

    async def grant(*scopes, drawers=None):
        response = await client.put(f"/api/v1/agents/tokens/{token['id']}/delegations", headers=session, json={
            'confirmed_in_web': True, 'grants': [
                {'scope_key': scope, 'is_enabled': scope in scopes, 'constraint_json': {'drawer_ids': drawers or [drawer]}}
                for scope in ('file:read', 'file:upload_personal', 'file:download_url', 'kb:search', 'harness:run')]})
        assert response.status_code == 200, response.text

    async def run(**kwargs):
        return await invoke(client, raw, 'harness_task_run', **dict({'drawer_id': drawer, 'prompt': 'syncwatermelon'}, **kwargs))

    await grant('harness:run')
    assert (await run())['isError']
    await grant('file:read', 'file:upload_personal', 'kb:search')
    assert (await run())['isError']
    asset = next(a for a in (await client.get(url, headers=headers)).json() if a['id'] == created['id'])
    assert asset['blob_sha256'] == hashlib.sha256(data).hexdigest()
    assert not any(asset[k] for k in ('preview_url', 'download_url', 'thumbnail_url'))
    path = f"/api/v1/assets/{asset['id']}"
    assert (await client.get(path + '/content?download=true', headers=headers)).status_code == 403
    assert (await client.get(url + '?sync=true', headers=headers)).status_code == 403
    await grant('file:read', 'file:upload_personal', 'file:download_url')
    assert (await client.get(f'/api/v1/drawers/{other}/sync-policy', headers=headers)).status_code == 403
    policy = await client.get(f'/api/v1/drawers/{drawer}/sync-policy', headers=headers)
    assert policy.status_code == 200, policy.text
    assert policy.json() == {'drawer_id': drawer, 'publish_policy': 'auto_publish'}
    async with db_session_factory() as db:
        policy_audit = await db.scalar(select(AuditLog).where(AuditLog.action == 'drawer.sync_policy',
            AuditLog.result == 'success', AuditLog.agent_token_id == __import__('uuid').UUID(token['id'])))
        assert policy_audit.actor_user_id and policy_audit.delegation_grant_id
        assert policy_audit.detail_json['download_grant_id']
    assert (await client.get('/api/v1/drawers', headers=headers)).status_code == 403
    listing = await client.get(url + '?sync=true', headers=headers)
    assert listing.status_code == 200, listing.text
    assert any(a['id'] == created['id'] and a['can_download'] for a in listing.json())
    # The generic listing remains protected by kb:search even when sync grants are active.
    await grant('file:read', 'file:upload_personal', 'file:download_url', 'kb:search', 'harness:run')
    listing = (await client.get(url + '?sync=true', headers=headers)).json()
    assert any(a['id'] == created['id'] and a['can_download'] for a in listing)
    hits = (await client.get('/api/v1/search?q=sync.txt', headers=headers)).json()['hits']
    assert any(h['asset_id'] == created['id'] for h in hits)
    assert all(not h.get(k) for h in hits for k in ('preview_url', 'download_url', 'thumbnail_url'))
    assert (await client.get(path + '/content?download=true', headers=headers)).content == data
    assert (await run(drawer_id=other))['isError']
    assert (await run(command='unused'))['isError']
    result = await run()
    assert not result['isError'], result
    assert json.loads(result['content'][0]['text'])['status'] in ('no_hits', 'fallback_search', 'ok', 'model_error', 'timeout')
    async with db_session_factory() as db:
        audit = await db.scalar(select(AuditLog).where(AuditLog.action == 'harness.task_run', AuditLog.agent_token_id.is_not(None), AuditLog.delegation_grant_id.is_not(None), AuditLog.result == 'success'))
        assert audit.actor_user_id and str(audit.agent_token_id) == token['id'] and audit.delegation_grant_id
    for target, expected in ((other, 409), (drawer, 200), (drawer, 409)):
        response = await client.post(path + '/versions', headers=headers,
                                     data={'base_version_num': 1, 'expected_drawer_id': target},
                                     files={'file': ('sync.txt', b'v2', 'text/plain')})
        assert response.status_code == expected, response.text
    await grant('file:read')
    assert (await client.get(url + '?sync=true', headers=headers)).status_code == 403
    assert (await client.get(f'/api/v1/drawers/{drawer}/sync-policy', headers=headers)).status_code == 403
    assert (await client.get(path + '/content?download=true', headers=headers)).status_code == 403
    await grant('file:download_url')
    assert (await client.get(f'/api/v1/drawers/{drawer}/sync-policy', headers=headers)).status_code == 403
    await grant('file:read', 'file:download_url')
    assert (await client.get(f'/api/v1/drawers/{drawer}/sync-policy', headers=headers)).status_code == 200
    await grant('file:read', 'file:download_url', drawers=[other])
    assert (await client.get(f'/api/v1/drawers/{drawer}/sync-policy', headers=headers)).status_code == 403
    await grant('file:read', 'file:upload_personal', 'file:download_url')
    assert (await run())['isError']

async def test_agent_stream_rechecks_live_scope_and_asset(client, db_session_factory):
    import uuid
    from app.api.routes.notifications import agent_asset_event
    from app.models.org import User
    from app.models.wiki_and_ai import AgentToken
    from app.services.permission_service import AuthPrincipal, require_agent_delegation
    web, _ = await login_user(client, 'admin', 'Admin@123456')
    headers = auth_headers(web)
    drawers = (await client.get('/api/v1/drawers', headers=headers)).json()['accessible']
    drawer = next(d['id'] for d in drawers if d['drawer_type'] == 'personal')
    other = next(d['id'] for d in drawers if d['id'] != drawer)
    asset = (await client.post(f'/api/v1/drawers/{drawer}/assets', headers=headers,
                               files={'file': ('news.txt', b'news', 'text/plain')})).json()
    token = (await client.post('/api/v1/agents/tokens', headers=headers, json={'name': 'sse', 'agent_type': 'custom'})).json()
    async def allow(ids):
        r = await client.put(f"/api/v1/agents/tokens/{token['id']}/delegations", headers=headers,
            json={'confirmed_in_web': True, 'grants': [{'scope_key': 'file:read', 'is_enabled': True,
                                                       'constraint_json': {'drawer_ids': ids}}]})
        assert r.status_code == 200, r.text

    await allow([drawer])
    event = {'event_type': 'asset.promoted', 'drawer_id': drawer,
             'context': {'asset_id': asset['id'], 'source_asset_id': other}, 'suggested_actions': ['private']}
    async with db_session_factory() as db:
        agent = await db.get(AgentToken, uuid.UUID(token['id']))
        who = AuthPrincipal(await db.get(User, agent.user_id), auth_mode='agent_api', agent_token=agent)
        await require_agent_delegation(db, who, scope_key='file:read', action='events.stream', target_type='agent_token')
        assert not await agent_asset_event(db, who, event)
        prefs = '/api/v1/notifications/preferences'
        assert (await client.put(prefs, headers=headers, json={'forward_to_agent': True})).is_success
        safe = await agent_asset_event(db, who, event)
        assert safe['context'] == {'asset_id': asset['id']} and 'suggested_actions' not in safe
        assert not await agent_asset_event(db, who, dict(event, drawer_id=other))
        assert not await agent_asset_event(db, who, dict(event, context={}))
        await allow([other])
        assert not await agent_asset_event(db, who, event)
        await allow([drawer])
        assert await agent_asset_event(db, who, event)
        await client.put(prefs, headers=headers, json={'forward_to_agent': False})
        assert not await agent_asset_event(db, who, event)


async def test_agent_promotion_intersects_grants_and_masks_other_drawers(client, db_session_factory):
    web, _ = await login_user(client, 'admin', 'Admin@123456')
    session = auth_headers(web)
    src = next(d['id'] for d in (await client.get('/api/v1/drawers', headers=session)).json()['accessible']
               if d['drawer_type'] == 'personal')
    dest = (await client.post('/api/v1/drawers', headers=session, json={
        'name': 'isolated target', 'drawer_type': 'collab', 'carve_quota_mb': 16,
        'initial_collections': ['public']})).json()['id']
    col = (await client.get(f'/api/v1/drawers/{dest}/collections', headers=session)).json()[0]['id']
    original = (await client.post(f'/api/v1/drawers/{src}/assets', headers=session,
                                  files={'file': ('a.txt', b'test', 'text/plain')})).json()
    token = (await client.post('/api/v1/agents/tokens', headers=session,
                               json={'name': 'transfer', 'agent_type': 'custom'})).json()
    agent = auth_headers(token['raw_token'])
    async def allow(read, download):
        grants = [{'scope_key': scope, 'is_enabled': True, 'constraint_json': {'drawer_ids': ids}}
                  for scope, ids in [('file:read', read), ('file:download_url', download), ('file:upload_personal', [dest])]]
        r = await client.put(f"/api/v1/agents/tokens/{token['id']}/delegations", headers=session,
                             json={'confirmed_in_web': True, 'grants': grants})
        assert r.status_code == 200, r.text
    url = f"/api/v1/assets/{original['id']}/promote"
    data = {'target_drawer_id': dest}
    for read, download in [([dest], [src]), ([src, dest], [dest]), ([src], [src])]:
        await allow(read, download)
        assert (await client.get(url + '-check', headers=agent, params=data)).status_code == 403
        assert (await client.post(url, headers=agent, json=data)).status_code == 403
    await allow([src, dest], [src])
    copy = await client.post(url, headers=agent, json=data)
    assert copy.status_code == 201, copy.text
    changed = await client.post(url, headers=agent, json=dict(data, target_collection_id=col,
                                                            conflict_strategy='reclassify_if_identical'))
    assert changed.status_code == 201
    async with db_session_factory() as db:
        audit = await db.scalar(select(AuditLog).where(AuditLog.action == 'asset.reclassify_on_promote'))
        assert str(audit.agent_token_id) == token['id'] and audit.delegation_grant_id
    await allow([dest], [dest])
    response = await client.get(f"/api/v1/assets/{copy.json()['id']}/lineage", headers=agent)
    assert response.status_code == 200
    result = response.json()
    assert not result['origin_sha256']
    assert result['origin_uploader_id'] is None and result['origin_drawer_id'] is None
    assert [row['asset_id'] for row in result['ancestry_chain']] == [copy.json()['id']]
    assert result['downstream_nodes'] == [] and result['relays'] == []
    assert original['id'] not in json.dumps(result, ensure_ascii=False)
    assert (await client.get('/api/v1/assets/shared-with-me', headers=agent)).status_code == 403


async def test_agent_thumbnail_read_has_dual_signature_audit(client, db_session_factory):
    from io import BytesIO

    from PIL import Image

    image_data = BytesIO()
    Image.new('RGB', (8, 8), color=(80, 120, 160)).save(image_data, format='PNG')
    web, _ = await login_user(client, 'admin', 'Admin@123456')
    session = auth_headers(web)
    drawer = next(d['id'] for d in (await client.get('/api/v1/drawers', headers=session)).json()['accessible']
                  if d['drawer_type'] == 'personal')
    asset = (await client.post(f'/api/v1/drawers/{drawer}/assets', headers=session,
                               files={'file': ('thumbnail.png', image_data.getvalue(), 'image/png')})).json()
    token = (await client.post('/api/v1/agents/tokens', headers=session,
                               json={'name': 'thumbnail-audit', 'agent_type': 'custom'})).json()
    grant_response = await client.put(f"/api/v1/agents/tokens/{token['id']}/delegations", headers=session,
        json={'confirmed_in_web': True, 'grants': [{'scope_key': 'file:read', 'is_enabled': True,
                                                   'constraint_json': {'drawer_ids': [drawer]}}]})
    assert grant_response.status_code == 200, grant_response.text
    response = await client.get(f"/api/v1/assets/{asset['id']}/thumbnail", headers=auth_headers(token['raw_token']))
    assert response.status_code == 200 and response.headers['content-type'] == 'image/webp'
    async with db_session_factory() as db:
        audit = await db.scalar(select(AuditLog).where(AuditLog.action == 'asset.thumbnail',
            AuditLog.target_id == __import__('uuid').UUID(asset['id']),
            AuditLog.agent_token_id == __import__('uuid').UUID(token['id'])))
        assert audit is not None and audit.actor_user_id and audit.delegation_grant_id
