from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.api.routes.notifications import agent_asset_event
from app.models.audit import AuditLog
from app.models.drawer import Drawer
from app.models.org import User
from app.models.wiki_and_ai import AgentToken
from app.services.permission_service import AuthPrincipal
from test_phase1_invariants import auth_headers, login_user

pytestmark = pytest.mark.asyncio


async def create(client, path, headers, **payload):
    response = await client.post(f'/api/v1/{path}', headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def setup_collection_grants(client):
    owner, owner_user = await login_user(client, 'admin', 'Admin@123456')
    web = auth_headers(owner)
    member = await create(client, 'org/users', web, username='grant-member', email='grant-member@example.test',
                          password='Password123!', display_name='测试成员')
    member_token, _ = await login_user(client, 'grant-member', 'Password123!')
    drawer = await create(client, 'drawers', web, name='分类规则验收', carve_quota_mb=32)
    collections = [await create(client, f"drawers/{drawer['id']}/collections", web, name=name)
                   for name in ('保密草稿', '团队资料', '受限草稿')]
    return web, owner_user, auth_headers(member_token), member, drawer, collections


def rules(collection):
    return f"/api/v1/drawers/collections/{collection['id']}/grants"


async def confirm_agent(client, web, drawer, *scopes):
    token = await create(client, 'agents/tokens', web, name='规则测试助手', agent_type='hermes')
    response = await client.put(f"/api/v1/agents/tokens/{token['id']}/delegations", headers=web, json={
        'confirmed_in_web': True, 'grants': [{'scope_key': scope, 'is_enabled': True,
            'constraint_json': {'drawer_ids': [drawer['id']]}} for scope in scopes],
    })
    assert response.status_code == 200, response.text
    return token, auth_headers(token['raw_token'], 'mcp')


async def upload(client, web, drawer, collection, name):
    response = await client.post(f"/api/v1/drawers/{drawer['id']}/assets", headers=web,
        data={'collection_id': collection['id']}, files={'file': (name, b'drawer grant test data', 'text/plain')})
    assert response.status_code == 201, response.text
    return response.json()


async def test_collection_rules_are_readable_removable_and_delegated(client, db_session_factory):
    web, owner, member_web, member, drawer, (private, other, _) = await setup_collection_grants(client)
    base = rules(private)
    member_rule = {'subject_id': member['id'], 'effect': 'deny'}
    assert (await client.get(base, headers=member_web)).status_code == 403
    assert (await client.post(base, headers=member_web, json=member_rule)).status_code == 403
    assert (await client.post(base, headers=web, json={**member_rule, 'expires_days': -1})).status_code == 422
    assert (await client.post(base, headers=web, json={**member_rule, 'subject_id': str(uuid4())})).status_code == 404
    assert (await client.post(base, headers=web, json={**member_rule, 'atomic_overrides': {'view_meta': True}})).status_code == 400
    assert (await client.post(f"/api/v1/drawers/{drawer['id']}/grants", headers=web,
                              json={'subject_id': str(uuid4()), 'role': 'viewer_preview'})).status_code == 404
    await create(client, f"drawers/{drawer['id']}/grants", web, subject_id=member['id'], role='viewer_download')
    asset = await upload(client, web, drawer, private, 'withdraw-rule.txt')
    content = f"/api/v1/assets/{asset['id']}/content"
    _, wrong = await confirm_agent(client, web, drawer, 'kb:search')
    assert (await client.post(base, headers=wrong, json=member_rule)).status_code == 403
    token, delegated = await confirm_agent(client, web, drawer, 'member:manage_owned')
    async with db_session_factory() as db:
        acl_before = (await db.get(Drawer, UUID(drawer['id']))).acl_version
    applied = await client.post(base, headers=delegated, json=member_rule)
    assert applied.status_code == 201, applied.text
    rule = applied.json()
    assert rule['effect'] == 'deny' and rule['role'] is None and rule['atomic_overrides'] == {}
    assert (await client.get(base, headers=web)).json() == [rule]
    assert (await client.get(base, headers=delegated)).status_code == 403
    assert (await client.get(content, headers=member_web)).status_code == 403
    assert (await client.delete(f"{rules(other)}/{rule['id']}", headers=web)).status_code == 404
    assert (await client.delete(f"{base}/{rule['id']}", headers=member_web)).status_code == 403
    assert (await client.delete(f"{base}/{rule['id']}", headers=wrong)).status_code == 403
    revoked = await client.delete(f"{base}/{rule['id']}", headers=delegated)
    assert revoked.status_code == 204, revoked.text
    assert (await client.get(base, headers=web)).json() == []
    assert (await client.get(content, headers=member_web)).status_code == 200
    async with db_session_factory() as db:
        assert (await db.get(Drawer, UUID(drawer['id']))).acl_version == acl_before + 2
        logs = (await db.scalars(select(AuditLog).where(
            AuditLog.target_id == UUID(private['id']), AuditLog.actor_user_id == UUID(owner['id']),
            AuditLog.result == 'success', AuditLog.action.in_(('collection.grant_override', 'collection.grant_revoke')),
        ))).all()
        assert {log.action for log in logs} == {'collection.grant_override', 'collection.grant_revoke'}
        assert all(log.agent_token_id == UUID(token['id']) and log.delegation_grant_id for log in logs)


async def test_kick_revokes_exact_subject_allows_for_web_agent_search_and_events(client, db_session_factory):
    web, _, member_web, member, drawer, (private, group_area, blocked) = await setup_collection_grants(client)
    group = await create(client, 'org/groups', web, name='独立协作组', member_user_ids=[member['id']])
    member_row = await create(client, f"drawers/{drawer['id']}/grants", web, subject_id=member['id'], role='viewer_download')
    for col, payload in (
        (private, {'subject_id': member['id'], 'role': 'viewer_preview', 'atomic_overrides': {'download': False}}),
        (group_area, {'subject_type': 'group', 'subject_id': group['id'], 'role': 'viewer_preview'}),
        (blocked, {'subject_id': member['id'], 'effect': 'deny'}),
        (blocked, {'subject_type': 'group', 'subject_id': group['id'], 'role': 'viewer_preview'}),
    ):
        response = await client.post(rules(col), headers=web, json=payload)
        assert response.status_code == 201, response.text
    private_asset = await upload(client, web, drawer, private, 'privatebeforekick.txt')
    group_asset = await upload(client, web, drawer, group_area, 'groupafterkick.txt')
    blocked_asset = await upload(client, web, drawer, blocked, 'blockedthroughout.txt')
    token, delegated = await confirm_agent(client, member_web, drawer, 'kb:search', 'file:read', 'file:download_url')
    response = await client.put('/api/v1/notifications/preferences', headers=member_web, json={'forward_to_agent': True})
    assert response.is_success, response.text

    async def assert_visible(headers, asset, visible):
        response = await client.get(f"/api/v1/assets/{asset['id']}/content", headers=headers)
        assert response.status_code == (200 if visible else 403), response.text
        result = await client.get('/api/v1/search', headers=headers, params={'q': asset['title']})
        assert result.status_code == 200, result.text
        assert (asset['id'] in result.text) is visible

    async def event_allowed():
        async with db_session_factory() as db:
            agent = await db.get(AgentToken, UUID(token['id']))
            principal = AuthPrincipal(await db.get(User, agent.user_id), auth_mode='agent_api', agent_token=agent)
            return await agent_asset_event(db, principal, {
                'event_type': 'asset.promoted', 'drawer_id': drawer['id'], 'context': {'asset_id': private_asset['id']},
            })

    for headers in (member_web, delegated):
        await assert_visible(headers, private_asset, True)
        await assert_visible(headers, blocked_asset, False)
    assert await event_allowed()
    response = await client.delete(f"/api/v1/drawers/{drawer['id']}/grants/{member_row['id']}", headers=web)
    assert response.status_code == 204, response.text
    for headers in (member_web, delegated):
        await assert_visible(headers, private_asset, False)
        await assert_visible(headers, group_asset, True)
        await assert_visible(headers, blocked_asset, False)
    assert not await event_allowed()
    assert (await client.get(rules(private), headers=web)).json() == []
    assert {g['effect'] for g in (await client.get(rules(blocked), headers=web)).json()} == {'allow', 'deny'}
    async with db_session_factory() as db:
        audit = await db.scalar(select(AuditLog).where(AuditLog.target_id == UUID(member_row['id']), AuditLog.action == 'member.kick'))
        assert audit.detail_json['removed_collection_allows'] == 1
