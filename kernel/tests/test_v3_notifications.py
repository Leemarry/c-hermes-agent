import uuid

from sqlalchemy import delete, select, update

from app.models.asset import AssetNode, Collection, OriginRecord
from app.models.audit import EventDelivery
from app.models.drawer import AccessRequest, CollectionGrant, Drawer, DrawerGrant
from app.models.org import Department, User
from app.models.wiki_and_ai import WikiPage
from app.services.event_service import resolve_related_recipients
from app.services.notification_inbox_service import web_event_payload
from tests.test_phase1_invariants import auth_headers, login_user


async def test_cross_department_alert_requires_live_grant(db_session_factory):
    async with db_session_factory() as db:
        users = {u.username: u for u in await db.scalars(select(User))}
        owner, recipient, outsider = (users[k] for k in ('admin', 'zhangsan', 'subadmin'))
        sales, design = Department(name='Sales QA'), Department(name='Design QA')
        db.add_all([sales, design])
        await db.flush()
        owner.department_id = outsider.department_id = sales.id
        recipient.department_id = design.id
        pool = await db.scalar(select(Drawer.quota_pool_id).where(Drawer.owner_user_id == owner.id))
        drawer = Drawer(name='Cross-team QA', drawer_type='collab', owner_user_id=owner.id, quota_pool_id=pool)
        db.add(drawer)
        await db.flush()
        grant = DrawerGrant(drawer_id=drawer.id, subject_type='department', subject_id=design.id, role='editor')
        db.add(grant)
        await db.commit()
        assert await resolve_related_recipients(db, drawer=drawer, actor_user_id=owner.id,
                                                extra_user_ids=[outsider.id]) == [recipient.id]
        await db.delete(grant)
        await db.commit()
        assert await resolve_related_recipients(db, drawer=drawer, actor_user_id=owner.id,
                                                extra_user_ids=[recipient.id]) == []


async def test_web_inbox_rechecks_collection_acl_and_membership(client, db_session_factory):
    token, person = await login_user(client, 'zhangsan', 'User@123456')
    headers = auth_headers(token)
    user_id = uuid.UUID(person['id'])
    async with db_session_factory() as db:
        owner = await db.scalar(select(User).where(User.username == 'admin'))
        pool = await db.scalar(select(Drawer.quota_pool_id).where(Drawer.owner_user_id == owner.id).limit(1))
        drawer = Drawer(name='Inbox private folder', drawer_type='collab', owner_user_id=owner.id, quota_pool_id=pool)
        db.add(drawer)
        await db.flush()
        drawer_id = drawer.id
        collection = Collection(drawer_id=drawer_id, name='Restricted subsection')
        member = DrawerGrant(drawer_id=drawer_id, subject_type='user', subject_id=user_id, role='maintainer')
        request = AccessRequest(drawer_id=drawer_id, applicant_user_id=user_id, status='rejected')
        other_request = AccessRequest(drawer_id=drawer_id, applicant_user_id=owner.id, status='rejected')
        origin = OriginRecord(origin_uploader_id=owner.id, origin_drawer_id=drawer_id,
                              origin_filename='private.txt', origin_sha256='a' * 64)
        db.add_all([collection, member, request, other_request, origin])
        await db.flush()
        collection_id, member_id = collection.id, member.id
        asset = AssetNode(drawer_id=drawer_id, collection_id=collection_id, origin_id=origin.id,
                          created_by=owner.id, title='private.txt', publish_status='pending_stage1')
        wiki = WikiPage(drawer_id=drawer_id, collection_id=collection_id, slug='restricted', title='Restricted')
        db.add_all([asset, wiki])
        await db.flush()

        def delivery(event_id, event_type, *, drawer=drawer_id, channel='sse', **context):
            return EventDelivery(event_id=event_id, event_type=event_type, recipient_user_id=user_id,
                                 channel=channel, payload_json={
                                     'drawer_id': str(drawer) if drawer else None,
                                     'context': context, 'summary': event_id,
                                 })

        db.add_all([
            delivery('restricted-file', 'governance.candidate_pending', asset_id=str(asset.id)),
            delivery('restricted-webhook', 'asset.updated', channel='webhook', asset_id=str(asset.id)),
            delivery('restricted-wiki', 'wiki.updated', wiki_page_id=str(wiki.id)),
            delivery('root', 'drawer.member_granted'),
            delivery('malformed', 'asset.updated', asset_id='not-a-uuid'),
            delivery('personal', 'skill.package_reviewed', drawer=None),
            delivery('restricted-file-in-digest', 'digest.periodic', drawer=None, count=1),
            delivery('own-rejection', 'access.request_decided', request_id=str(request.id)),
            delivery('other-rejection', 'access.request_decided', request_id=str(other_request.id)),
        ])
        await db.commit()

    async def read_summary():
        result = await client.get('/api/v1/notifications/summary', headers=headers)
        assert result.status_code == 200, result.text
        data = result.json()
        return data, {item['event_id']: item for item in data['items']}

    before, items = await read_summary()
    assert before['pending_approvals_count'] == 1
    assert {'restricted-file', 'restricted-wiki', 'root', 'own-rejection', 'personal'} <= items.keys()
    assert {'malformed', 'other-rejection'}.isdisjoint(items)
    digest_payload = items['restricted-file-in-digest']['payload_json']
    assert digest_payload['summary'] != 'restricted-file-in-digest'
    assert digest_payload['context'] == {}

    async with db_session_factory() as db:
        user = await db.get(User, user_id)
        assert await web_event_payload(db, user_id, user.tenant_id, 'restricted-file')
        db.add(CollectionGrant(collection_id=collection_id, subject_type='user', subject_id=user_id, effect='deny'))
        await db.commit()

    denied, items = await read_summary()
    assert denied['pending_approvals_count'] == 0
    assert denied['unread_count'] == before['unread_count'] - 2
    assert 'root' in items
    assert 'restricted-file' not in items and 'restricted-wiki' not in items
    history = await client.get('/api/v1/notifications/deliveries', headers=headers)
    assert history.status_code == 200
    assert 'restricted-webhook' not in {item['event_id'] for item in history.json()}
    read_hidden = await client.post('/api/v1/notifications/read', headers=headers, json={'event_ids': ['restricted-file']})
    assert read_hidden.json() == {'updated': 0}
    async with db_session_factory() as db:
        user = await db.get(User, user_id)
        assert await web_event_payload(db, user_id, user.tenant_id, 'restricted-file') is None
        await db.execute(delete(DrawerGrant).where(DrawerGrant.id == member_id))
        await db.commit()

    after, items = await read_summary()
    assert after['unread_count'] < denied['unread_count']
    assert {'root', 'restricted-file', 'restricted-wiki', 'other-rejection'}.isdisjoint(items)
    assert {'own-rejection', 'personal'} <= items.keys()
    marked = await client.post('/api/v1/notifications/read', headers=headers, json={'mark_all': True})
    assert marked.json() == {'updated': after['unread_count']}
    async with db_session_factory() as db:
        unread = set(await db.scalars(select(EventDelivery.event_id).where(EventDelivery.is_read.is_(False))))
        assert {'root', 'restricted-file', 'restricted-wiki'} <= unread

    agent = await client.post('/api/v1/agents/tokens', headers=headers, json={'name': 'Inbox test agent'})
    assert agent.status_code == 201, agent.text
    agent_headers = auth_headers(agent.json()['raw_token'])
    for path in ('summary', 'deliveries'):
        response = await client.get(f'/api/v1/notifications/{path}', headers=agent_headers)
        assert response.status_code == 403
    response = await client.post('/api/v1/notifications/read', headers=agent_headers, json={'mark_all': True})
    assert response.status_code == 403

    async with db_session_factory() as stream_db:
        user = await stream_db.get(User, user_id)
        tenant_id = user.tenant_id
        assert await web_event_payload(stream_db, user_id, tenant_id, 'personal')
        await stream_db.commit()
        async with db_session_factory() as db:
            await db.execute(update(User).where(User.id == user_id).values(status='disabled'))
            await db.commit()
        assert await web_event_payload(stream_db, user_id, tenant_id, 'personal') is None
