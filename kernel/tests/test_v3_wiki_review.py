from uuid import UUID

from sqlalchemy import select

from app.models.asset import Collection
from app.models.drawer import CollectionGrant, Drawer, DrawerGrant
from app.models.wiki_and_ai import WikiPage, WikiRevision
from tests.test_phase1_invariants import auth_headers, login_user


async def test_wiki_review_and_rollback_respect_publication_and_collection(client, db_session_factory):
    owner_token, owner = await login_user(client, 'admin', 'Admin@123456')
    viewer_token, viewer = await login_user(client, 'zhangsan', 'User@123456')
    owner_headers, viewer_headers = auth_headers(owner_token), auth_headers(viewer_token)
    async with db_session_factory() as db:
        owner_id, viewer_id = UUID(owner['id']), UUID(viewer['id'])
        quota_id = await db.scalar(select(Drawer.quota_pool_id).where(Drawer.owner_user_id == owner_id).limit(1))
        drawer = Drawer(name='Review QA', drawer_type='collab', owner_user_id=owner_id, quota_pool_id=quota_id,
                        publish_policy='pre_audit', ai_privacy_mode='disabled')
        db.add(drawer)
        await db.flush()
        collection = Collection(drawer_id=drawer.id, name='Review collection')
        viewer_grant = DrawerGrant(drawer_id=drawer.id, subject_type='user', subject_id=viewer_id, role='viewer_download')
        db.add_all([collection, viewer_grant])
        await db.flush()
        page = WikiPage(drawer_id=drawer.id, collection_id=collection.id, slug='published', title='Published page',
                        content_md='Published content')
        draft = WikiPage(drawer_id=drawer.id, collection_id=collection.id, slug='unpublished', title='Unpublished page')
        db.add_all([page, draft])
        await db.flush()
        committed = WikiRevision(wiki_page_id=page.id, revision_num=1, content_md=page.content_md)
        candidate = WikiRevision(wiki_page_id=page.id, revision_num=2, status='candidate_pending', is_ai_generated=True,
                                 content_md='Candidate content', diff_patch='+Candidate content')
        pending_draft = WikiRevision(wiki_page_id=draft.id, revision_num=1, status='candidate_pending',
                                     content_md='Unpublished content')
        db.add_all([committed, candidate, pending_draft])
        await db.flush()
        page.current_revision_id = candidate.base_revision_id = committed.id
        drawer_id, collection_id, page_id, draft_id, grant_id = drawer.id, collection.id, page.id, draft.id, viewer_grant.id
        committed_id, candidate_id, pending_draft_id = committed.id, candidate.id, pending_draft.id
        await db.commit()

    wiki_list = f'/api/v1/drawers/{drawer_id}/wiki'
    detail_url = f'/api/v1/wiki/pages/{page_id}'
    decide_url = f'/api/v1/governance/wiki-revisions/{candidate_id}/decide'
    pending_url = '/api/v1/governance/pending'
    rows = (await client.get(wiki_list, headers=viewer_headers)).json()
    assert [(row['id'], row['pending_candidates']) for row in rows] == [(str(page_id), 0)]
    assert (await client.get(f'/api/v1/wiki/pages/{draft_id}', headers=viewer_headers)).status_code == 404
    detail = (await client.get(detail_url, headers=viewer_headers)).json()
    assert not detail['can_review'] and not detail['can_rollback']
    assert detail['content_md'] == 'Published content'
    assert detail['current_revision_id'] == str(committed_id)
    assert [row['id'] for row in detail['revisions']] == [str(committed_id)]
    assert (await client.get(pending_url, headers=viewer_headers)).json()['pending_wiki_revisions'] == []

    async with db_session_factory() as db:
        (await db.get(DrawerGrant, grant_id)).role = 'editor'
        await db.commit()
    assert (await client.get(detail_url, headers=viewer_headers)).json()['can_edit']
    draft_url = f'/api/v1/wiki/pages/{draft_id}'
    assert (await client.put(draft_url, headers=viewer_headers, json={'content_md': 'Unapproved overwrite'})).status_code == 404
    assert (await client.post(f'{draft_url}/rollback', headers=viewer_headers, json={
        'revision_id': str(pending_draft_id),
    })).status_code == 404

    async with db_session_factory() as db:
        (await db.get(DrawerGrant, grant_id)).role = 'maintainer'
        db.add(CollectionGrant(collection_id=collection_id, subject_type='user', subject_id=viewer_id, effect='deny'))
        await db.commit()
    assert (await client.get(detail_url, headers=viewer_headers)).status_code == 404
    assert (await client.put(detail_url, headers=viewer_headers, json={'content_md': 'Denied edit'})).status_code == 404
    assert (await client.post(f'{detail_url}/rollback', headers=viewer_headers, json={
        'revision_id': str(committed_id),
    })).status_code == 404
    assert (await client.get(pending_url, headers=viewer_headers)).json()['pending_wiki_revisions'] == []
    assert (await client.post(decide_url, headers=viewer_headers, json={'decision': 'approve'})).status_code == 404

    detail = (await client.get(detail_url, headers=owner_headers)).json()
    assert detail['can_review'] and detail['can_rollback']
    assert detail['revisions'][0]['diff_patch'] == '+Candidate content'
    assert (await client.get(f'/api/v1/wiki/pages/{draft_id}', headers=owner_headers)).status_code == 200
    assert (await client.post(f'{detail_url}/rollback', headers=owner_headers, json={
        'revision_id': str(candidate_id),
    })).status_code == 404
    approved = await client.post(decide_url, headers=owner_headers, json={'decision': 'approve'})
    assert approved.status_code == 200, approved.text
    assert (await client.get(detail_url, headers=owner_headers)).json()['current_revision_id'] == str(candidate_id)
    history_url = '/api/v1/governance/history?limit=1'
    assert (await client.get(history_url, headers=owner_headers)).json()[0]['target_id'] == str(candidate_id)
    assert (await client.get(history_url, headers=viewer_headers)).json() == []
    rolled_back = await client.post(f'{detail_url}/rollback', headers=owner_headers, json={'revision_id': str(committed_id)})
    assert rolled_back.status_code == 200, rolled_back.text
    after = (await client.get(detail_url, headers=owner_headers)).json()
    assert after['content_md'] == 'Published content'
    assert after['revisions'][0]['revision_num'] == 3 and after['current_revision_id'] == after['revisions'][0]['id']

    edited = await client.put(draft_url, headers=owner_headers, json={'content_md': 'First published version'})
    assert edited.status_code == 200, edited.text
    stale = await client.post(f'/api/v1/governance/wiki-revisions/{pending_draft_id}/decide',
                              headers=owner_headers, json={'decision': 'approve'})
    assert stale.status_code == 409, stale.text
    assert (await client.get(draft_url, headers=owner_headers)).json()['content_md'] == 'First published version'
