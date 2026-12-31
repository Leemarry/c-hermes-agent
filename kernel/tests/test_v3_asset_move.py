from uuid import UUID

from sqlalchemy import select

from app.models import AssetNode, AssetShare, AssetVersion, DocumentChunk, Drawer, QuotaPool, WikiCitation, WikiPage, WikiRevision
from test_phase1_invariants import auth_headers, login_user

pytest_plugins = ['test_steward_security']


async def test_move_transfers_all_version_quota_and_reindexes_without_breaking_citations(client, db_session_factory):
    token, user = await login_user(client, 'admin', 'Admin@123456')
    headers = auth_headers(token)
    drawers = (await client.get('/api/v1/drawers', headers=headers)).json()['accessible']
    source = next(d for d in drawers if d['drawer_type'] == 'personal')
    target_response = await client.post('/api/v1/drawers', headers=headers, json={
        'name': 'Move destination', 'drawer_type': 'collab', 'carve_quota_mb': 32,
        'initial_collections': ['Move target'],
    })
    assert target_response.status_code == 201, target_response.text
    target = target_response.json()
    collection = next(c for c in (await client.get(
        f"/api/v1/drawers/{target['id']}/collections", headers=headers)).json() if c['name'] == 'Move target')
    uploaded = await client.post(f"/api/v1/drawers/{source['id']}/assets", headers=headers,
                                 files={'file': ('move.txt', b'move me', 'text/plain')})
    assert uploaded.status_code == 201, uploaded.text
    asset_id = UUID(uploaded.json()['id'])

    updated = await client.post(f'/api/v1/assets/{asset_id}/versions', headers=headers,
                                files={'file': ('move.txt', b'move me v2', 'text/plain')})
    assert updated.status_code == 200, updated.text
    async with db_session_factory() as db:
        node = await db.scalar(select(AssetNode).where(AssetNode.id == asset_id))
        versions = (await db.scalars(select(AssetVersion).where(AssetVersion.asset_id == asset_id)
                                     .order_by(AssetVersion.version_num))).all()
        version = versions[-1]
        source_pool = await db.scalar(select(QuotaPool).where(QuotaPool.id == UUID(source['quota']['pool_id'])))
        target_pool = await db.scalar(select(QuotaPool).where(QuotaPool.id == UUID(target['quota']['pool_id'])))
        db.add(DocumentChunk(drawer_id=node.drawer_id, collection_id=node.collection_id, asset_id=node.id,
                             asset_version_id=versions[0].id, chunk_index=0, content_text='old version index'))
        db.add(DocumentChunk(drawer_id=node.drawer_id, collection_id=node.collection_id, asset_id=node.id,
                             asset_version_id=version.id, chunk_index=0, content_text='current index'))
        page = WikiPage(drawer_id=node.drawer_id, title='Move citation', slug='move-citation', content_md='source')
        db.add(page)
        await db.flush()
        revision = WikiRevision(wiki_page_id=page.id, revision_num=1, content_md='source', status='committed')
        db.add(revision)
        await db.flush()
        citation = WikiCitation(wiki_page_id=page.id, wiki_revision_id=revision.id, asset_id=node.id,
                                asset_version_id=version.id, origin_id=node.origin_id, excerpt='source excerpt')
        db.add(citation)
        db.add(AssetShare(asset_id=node.id, target_user_id=UUID(user['id']), shared_by=UUID(user['id'])))
        await db.commit()
        old_source_used, old_target_used = source_pool.used_bytes, target_pool.used_bytes

    moved = await client.post(f'/api/v1/assets/{asset_id}/move', headers=headers,
                              json={'expected_source_drawer_id': source['id'],
                                    'target_drawer_id': target['id'], 'target_collection_id': collection['id']})
    assert moved.status_code == 200, moved.text
    assert moved.json()['drawer_id'] == target['id']
    assert moved.json()['collection_id'] == collection['id']
    assert moved.json()['origin_id'] == uploaded.json()['origin_id']
    stale_undo = await client.post(f'/api/v1/assets/{asset_id}/move', headers=headers,
                                   json={'expected_source_drawer_id': source['id'],
                                         'target_drawer_id': source['id'],
                                         'target_collection_id': uploaded.json()['collection_id']})
    assert stale_undo.status_code == 409
    async with db_session_factory() as db:
        node = await db.scalar(select(AssetNode).where(AssetNode.id == asset_id))
        assert node.drawer_id == UUID(target['id'])
        source_pool = await db.scalar(select(QuotaPool).where(QuotaPool.id == UUID(source['quota']['pool_id'])))
        target_pool = await db.scalar(select(QuotaPool).where(QuotaPool.id == UUID(target['quota']['pool_id'])))
        chunk = (await db.scalars(select(DocumentChunk).where(DocumentChunk.asset_id == asset_id))).one()
        assert chunk.asset_version_id == version.id
        assert chunk.drawer_id == UUID(target['id'])
        assert chunk.collection_id == UUID(collection['id'])
        assert source_pool.used_bytes == old_source_used - sum(v.size_bytes for v in versions)
        assert target_pool.used_bytes == old_target_used + sum(v.size_bytes for v in versions)
        assert node.drawer_id == UUID(target['id'])
        assert await db.scalar(select(WikiCitation.id).where(WikiCitation.asset_id == asset_id)) == citation.id
        assert await db.scalar(select(AssetShare.id).where(AssetShare.asset_id == asset_id)) is None


async def test_move_rejects_inaccessible_source_and_pending_asset(client, db_session_factory):
    admin_token, _ = await login_user(client, 'admin', 'Admin@123456')
    admin_headers = auth_headers(admin_token)
    created = await client.post('/api/v1/org/users', headers=admin_headers, json={
        'username': 'move_private', 'email': 'move_private@company.local', 'password': 'Password123!',
        'display_name': 'Move Private', 'quota_limit_gb': 1,
    })
    assert created.status_code == 201, created.text
    user_token, _ = await login_user(client, 'move_private', 'Password123!')
    user_headers = auth_headers(user_token)
    personal = next(d for d in (await client.get('/api/v1/drawers', headers=user_headers)).json()['accessible']
                    if d['drawer_type'] == 'personal')
    uploaded = await client.post(f"/api/v1/drawers/{personal['id']}/assets", headers=user_headers,
                                 files={'file': ('private.txt', b'private', 'text/plain')})
    assert uploaded.status_code == 201, uploaded.text
    target = next(d for d in (await client.get('/api/v1/drawers', headers=admin_headers)).json()['accessible']
                  if d['drawer_type'] == 'company_public')
    denied = await client.post(f"/api/v1/assets/{uploaded.json()['id']}/move", headers=admin_headers,
                               json={'expected_source_drawer_id': personal['id'],
                                     'target_drawer_id': target['id']})
    assert denied.status_code == 404

    async with db_session_factory() as db:
        node = await db.scalar(select(AssetNode).where(AssetNode.id == UUID(uploaded.json()['id'])))
        node.publish_status = 'pending_stage1'
        await db.commit()
    pending = await client.post(f"/api/v1/assets/{uploaded.json()['id']}/move", headers=user_headers,
                                json={'expected_source_drawer_id': personal['id'],
                                      'target_drawer_id': target['id']})
    assert pending.status_code == 409


async def test_agent_move_requires_source_and_destination_web_scopes(client, db_session_factory, setup_mount):
    from test_steward_security import call, delegate
    from app.models import ChannelBinding

    mount = await setup_mount('user_personal_hosted')
    web = mount.web
    headers = auth_headers(web)
    drawers = (await client.get('/api/v1/drawers', headers=headers)).json()['accessible']
    source = next(d for d in drawers if d['drawer_type'] == 'personal')
    target_response = await client.post('/api/v1/drawers', headers=headers, json={
        'name': 'Agent Move Destination', 'drawer_type': 'collab', 'carve_quota_mb': 16,
    })
    assert target_response.status_code == 201, target_response.text
    target = target_response.json()
    uploaded = await client.post(f"/api/v1/drawers/{source['id']}/assets", headers=headers,
                                 files={'file': ('agent-move.txt', b'agent move', 'text/plain')})
    assert uploaded.status_code == 201, uploaded.text
    async with db_session_factory() as db:
        binding = await db.get(ChannelBinding, mount.binding.id)
        binding.allow_ingest_files = True
        binding.bound_drawer_ids_json = [source['id'], target['id']]
        await db.commit()
    args = {'asset_id': uploaded.json()['id'], 'expected_source_drawer_id': source['id'],
            'target_drawer_id': target['id']}
    await delegate(client, mount, {'scope_key': 'file:upload_personal', 'is_enabled': True,
                                   'constraint_json': {'drawer_ids': [source['id']]}})
    await call(client, mount.token, 'asset_move', args, mount.ctx, denied=True)
    await delegate(client, mount,
                   {'scope_key': 'file:upload_personal', 'is_enabled': True,
                    'constraint_json': {'drawer_ids': [source['id'], target['id']]}})
    moved = await call(client, mount.token, 'asset_move', args, mount.ctx)
    assert moved['drawer_id'] == target['id']
    assert moved['origin_id'] == uploaded.json()['origin_id']


async def test_move_to_pre_audit_queues_approval_pipeline(client, db_session_factory, monkeypatch):
    from app.api.routes import assets as assets_route

    queued = []

    async def capture_enqueue(asset_id, version_id):
        queued.append((asset_id, version_id))

    monkeypatch.setattr(assets_route, 'enqueue_ingest_job', capture_enqueue)
    token, _ = await login_user(client, 'admin', 'Admin@123456')
    headers = auth_headers(token)
    drawers = (await client.get('/api/v1/drawers', headers=headers)).json()['accessible']
    source = next(d for d in drawers if d['drawer_type'] == 'personal')
    target = next(d for d in drawers if d['drawer_type'] == 'company_public')
    async with db_session_factory() as db:
        target_node = await db.get(Drawer, UUID(target['id']))
        target_node.publish_policy = 'pre_audit'
        await db.commit()

    uploaded = await client.post(f"/api/v1/drawers/{source['id']}/assets", headers=headers,
                                 files={'file': ('review.txt', b'review this content', 'text/plain')})
    assert uploaded.status_code == 201, uploaded.text
    async with db_session_factory() as db:
        source_asset = await db.get(AssetNode, UUID(uploaded.json()['id']))
        source_asset.extracted_metadata_json = {
            **(source_asset.extracted_metadata_json or {}),
            'pending_notified_version': source_asset.current_version_num,
            'published_notified_version': source_asset.current_version_num,
        }
        await db.commit()
    queued.clear()  # Ignore the upload pipeline and observe the move enqueue.
    moved = await client.post(f"/api/v1/assets/{uploaded.json()['id']}/move", headers=headers,
                              json={'expected_source_drawer_id': source['id'],
                                    'target_drawer_id': target['id']})
    assert moved.status_code == 200, moved.text
    assert moved.json()['publish_status'] == 'pending_stage1'
    assert len(queued) == 1
    assert str(queued[0][0]) == uploaded.json()['id']
    async with db_session_factory() as db:
        moved_asset = await db.get(AssetNode, UUID(uploaded.json()['id']))
        assert 'pending_notified_version' not in (moved_asset.extracted_metadata_json or {})
        assert 'published_notified_version' not in (moved_asset.extracted_metadata_json or {})


async def test_ingest_task_started_before_move_skips_stale_drawer_context(client, db_session_factory, monkeypatch):
    from app.services import pipeline_service

    token, _ = await login_user(client, 'admin', 'Admin@123456')
    headers = auth_headers(token)
    drawers = (await client.get('/api/v1/drawers', headers=headers)).json()['accessible']
    source = next(d for d in drawers if d['drawer_type'] == 'personal')
    target_resp = await client.post('/api/v1/drawers', headers=headers, json={
        'name': 'Ingest race target', 'drawer_type': 'collab', 'carve_quota_mb': 16,
    })
    assert target_resp.status_code == 201, target_resp.text
    uploaded = await client.post(f"/api/v1/drawers/{source['id']}/assets", headers=headers,
                                 files={'file': ('race.txt', b'race content', 'text/plain')})
    assert uploaded.status_code == 201, uploaded.text
    asset_id = UUID(uploaded.json()['id'])
    async with db_session_factory() as db:
        node = await db.get(AssetNode, asset_id)
        version_id = node.current_version_id
    changed = False

    async def read_and_move(object_key):
        nonlocal changed
        if not changed:
            changed = True
            async with db_session_factory() as db:
                node = await db.get(AssetNode, asset_id)
                node.drawer_id = UUID(target_resp.json()['id'])
                node.collection_id = None
                node.extracted_metadata_json = {'published_notified_version': 99}
                await db.commit()
        return b'race content'

    monkeypatch.setattr(pipeline_service, 'read_object_bytes', read_and_move)
    async with db_session_factory() as db:
        result = await pipeline_service.process_asset_ingest(db, asset_id=asset_id, version_id=version_id)
        assert result['status'] == 'stale_skipped'

    async with db_session_factory() as db:
        node = await db.get(AssetNode, asset_id)
        assert node.drawer_id == UUID(target_resp.json()['id'])
        assert node.extracted_metadata_json == {'published_notified_version': 99}
        assert await db.scalar(select(DocumentChunk.id).where(DocumentChunk.asset_id == asset_id)) is None
