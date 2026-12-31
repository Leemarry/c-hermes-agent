import json
from uuid import UUID

import pytest
from sqlalchemy import select

from app.models import AssetNode, AssetVersion, AuditLog, DocumentChunk, WikiCitation
from app.services import storage_service
from test_phase1_invariants import auth_headers, login_user


async def invoke(client, token, tool, **args):
    response = await client.post('/api/v1/mcp', headers=auth_headers(token), json={
        'jsonrpc': '2.0', 'method': 'tools/call', 'id': 1, 'params': {'name': tool, 'arguments': args}})
    assert response.status_code == 200
    return response.json()['result']


@pytest.mark.parametrize('public', [False, True])
async def test_version_history_and_review_boundary(client, db_session_factory, public):
    web, admin = await login_user(client, 'admin', 'Admin@123456')
    headers = auth_headers(web)
    drawers = (await client.get('/api/v1/drawers', headers=headers)).json()['accessible']
    drawer = next(d for d in drawers if (d['name'] == '核心客户资源大抽屉' if public else d['drawer_type'] == 'personal'))
    uploaded = await client.post(f"/api/v1/drawers/{drawer['id']}/assets", headers=headers,
                                 files={'file': ('notes.txt', b'original', 'text/plain')})
    assert uploaded.status_code == 201, uploaded.text
    asset = uploaded.json()['id']
    if public:
        # A previously approved public version is the starting point for a new submission.
        async with db_session_factory() as db:
            (await db.get(AssetNode, UUID(asset))).publish_status = 'published'
            await db.commit()
    token = (await client.post('/api/v1/agents/tokens', headers=headers,
                              json={'name': 'docs', 'agent_type': 'hermes'})).json()
    auth = token['raw_token']
    args = dict(asset_id=asset, base_version_num=1, text_content='modified')
    assert (await invoke(client, auth, 'doc_write_version', **args))['isError']
    grants = [{'scope_key': key, 'is_enabled': True, 'constraint_json': {'drawer_ids': [drawer['id']]}}
              for key in ('file:read', 'file:submit_public' if public else 'file:upload_personal')]
    response = await client.put(f"/api/v1/agents/tokens/{token['id']}/delegations", headers=headers,
                                json={'confirmed_in_web': True, 'grants': grants})
    assert response.status_code == 200
    read = await invoke(client, auth, 'doc_read', asset_id=asset)
    assert not read['isError'], read
    read_data = json.loads(read['content'][0]['text'])
    assert read_data['text_content'] == 'original'
    assert read_data['drawer_id'] == drawer['id']
    result = await invoke(client, auth, 'doc_write_version', **args)
    assert not result['isError'], result
    data = json.loads(result['content'][0]['text'])
    assert data['version_num'] == 2 and '+modified' in data['diff_patch']
    assert data['publish_status'] == ('pending_stage1' if public else 'published')
    assert (await invoke(client, auth, 'doc_write_version', **args))['isError']
    if public:
        assert (await invoke(client, auth, 'doc_read', asset_id=asset))['isError']
        await client.post(f'/api/v1/assets/{asset}/ingest?compile_wiki=true', headers=headers)
        async with db_session_factory() as db:
            assert not await db.scalar(select(DocumentChunk.id).where(DocumentChunk.asset_id == UUID(asset)))
            assert not await db.scalar(select(WikiCitation.id).where(WikiCitation.asset_id == UUID(asset)))
    else:
        response = await client.post(f'/api/v1/assets/{asset}/versions/1/rollback', headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()['current_version_num'] == 3
        assert response.json()['origin_id'] == uploaded.json()['origin_id']
        async with db_session_factory() as db:
            versions = (await db.scalars(select(AssetVersion).where(AssetVersion.asset_id == UUID(asset))
                                         .order_by(AssetVersion.version_num))).all()
            assert len(versions) == 3 and versions[2].parent_version_id == versions[1].id
            assert versions[0].blob_sha256 == versions[2].blob_sha256 != versions[1].blob_sha256
            assert [await storage_service.read_object_bytes(v.minio_object_key) for v in versions] == [
                b'original', b'modified', b'original']
    async with db_session_factory() as db:
        audit = await db.scalar(select(AuditLog).where(AuditLog.action == 'mcp.doc_write_version',
                               AuditLog.result == 'success', AuditLog.target_id == UUID(asset)))
        assert audit and audit.delegation_grant_id and str(audit.agent_token_id) == token['id']
        assert str(audit.actor_user_id) == admin['id']
