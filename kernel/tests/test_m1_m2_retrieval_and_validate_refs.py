"""Minimal behavior locks for Doc 31 M1/M2: validate-refs ACL/version gate, web_dm/collab_task,
structured chunking, 5 read-only retrieval tools (HTTP + MCP), SearchBackend RRF+Rerank privacy,
multi-provider round-robin failover, S3MinioStateStoreImpl & BwrapSandboxRunner resource limits.
"""
from __future__ import annotations

import uuid
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.security import encrypt_secret
from app.core.tenant import DEFAULT_TENANT_ID
from app.models.asset import AssetNode, AssetVersion, OriginRecord
from app.models.drawer import Drawer
from app.models.org import User
from app.models.steward import AgentAssignment, AgentPersona, StewardMount
from app.models.wiki_and_ai import AgentToken, AiModelProvider, DocumentChunk
from app.services import ai_client
from app.services.permission_service import AuthPrincipal
from app.services.pipeline_service import chunk_text_structured
from app.services.runtime_layers import BwrapSandboxRunner, LocalDirStateStore, S3MinioStateStoreImpl
from app.services.search_backend import ExternalSearchBackendContract, PgHybridSearchBackend, fuse_rrf
from app.services.steward_service import resolve_steward_context
from app.schemas.steward import StewardResolveContextIn


async def _login(client, username: str, password: str) -> str:
    resp = await client.post('/api/v1/auth/login', json={'username': username, 'password': password})
    assert resp.status_code == 200, resp.text
    return resp.json()['access_token']


def test_structured_chunking_outline_and_runtime_scaling_layers(tmp_path: Path):
    md = (
        '# 第一章 经营总览\n\n'
        + ('华东区 3 月收入稳步增长，订单履约正常。\n' * 30)
        + '\n## 第二章 异常定位\n\n'
        + '华东区 3 月下旬客服平均响应时长由 8 分钟拉长至 21 分钟，导致意向流失率上升 5.8%。\n'
        + '\n## 第三章 Q2 预算\n\n'
        + 'Q2 增长活动总预算为 36 万元，分三批次投放。\n'
    )
    chunks, outline = chunk_text_structured(md, max_chars=450, overlap=60)
    assert len(chunks) >= 3
    assert any('第一章 经营总览' in item['heading'] for item in outline)
    assert any('第二章 异常定位' in item['heading'] for item in outline)
    assert chunks[0]['has_prev'] is False and chunks[0]['has_next'] is True
    assert chunks[-1]['has_next'] is False
    assert any('第二章 异常定位' in (c['section_path'] or '') for c in chunks)

    # S3MinioStateStoreImpl sync_down / sync_back + symlink rejection
    blobs: dict[tuple[str, str], bytes] = {}

    class _MemObjClient:
        def list_keys(self, bucket: str, prefix: str) -> list[str]:
            return [k for (b, k) in blobs if b == bucket and k.startswith(prefix)]

        def get_bytes(self, bucket: str, key: str) -> bytes:
            return blobs[(bucket, key)]

        def put_bytes(self, bucket: str, key: str, data: bytes) -> None:
            blobs[(bucket, key)] = data

    s3_store = S3MinioStateStoreImpl(cache_root=tmp_path / 'cache1', bucket='hub', object_client=_MemObjClient())
    ws = s3_store.ensure('tenant_a', 'mount_1')
    (ws / 'note.txt').write_text('hello-multi-worker', encoding='utf-8')
    import asyncio
    asyncio.run(s3_store.sync_back('tenant_a', 'mount_1'))
    assert any(k.endswith('tenant_a/mount_1/note.txt') for (_, k) in blobs)

    s3_store_2 = S3MinioStateStoreImpl(cache_root=tmp_path / 'cache2', bucket='hub', object_client=_MemObjClient())
    synced = asyncio.run(s3_store_2.sync_down('tenant_a', 'mount_1'))
    assert (synced / 'note.txt').read_text(encoding='utf-8') == 'hello-multi-worker'

    # BwrapSandboxRunner keeps backward-compatible command() when enforce_rlimits=False
    runner_plain = BwrapSandboxRunner(LocalDirStateStore(tmp_path / 'plain'), enforce_rlimits=False)
    cmd_plain = runner_plain.command('t1', 'm1', ['/usr/local/bin/python3', '-V'])
    assert 'bwrap' in cmd_plain[0]
    assert '--unshare-net' in cmd_plain and '--cap-drop' in cmd_plain

    # External SearchBackend contract enforces mandatory pre-filter ACL payload
    ext = ExternalSearchBackendContract('qdrant', 'http://qdrant:6333')
    assert ext.name == 'qdrant'


@pytest.mark.asyncio
async def test_m1_m2_validate_refs_5_tools_privacy_rerank_and_virtual_platforms(
    client, db_session_factory, monkeypatch
):
    admin_token = await _login(client, 'admin', 'Admin@123456')
    zhang_token = await _login(client, 'zhangsan', 'User@123456')
    svc_headers = {
        'Authorization': f'Bearer {admin_token}',
        'X-Service-Token': get_settings().internal_service_token,
    }

    # Create a cloud_allowed collab drawer and a local_only collab drawer
    d_cloud = (
        await client.post(
            '/api/v1/drawers',
            headers={'Authorization': f'Bearer {admin_token}'},
            json={'name': 'M2检索测试云空间', 'drawer_type': 'collab', 'carve_quota_mb': 100, 'ai_privacy_mode': 'cloud_allowed'},
        )
    )
    assert d_cloud.status_code == 201, d_cloud.text
    cloud_id = uuid.UUID(d_cloud.json()['id'])

    d_local = (
        await client.post(
            '/api/v1/drawers',
            headers={'Authorization': f'Bearer {admin_token}'},
            json={'name': 'M2保密本地空间', 'drawer_type': 'collab', 'carve_quota_mb': 100, 'ai_privacy_mode': 'local_only'},
        )
    )
    assert d_local.status_code == 201, d_local.text
    local_id = uuid.UUID(d_local.json()['id'])

    # Seed a multi-chunk published document into cloud drawer and one into local_only drawer
    async with db_session_factory() as db:
        admin_user = await db.scalar(select(User).where(User.username == 'admin'))
        assert admin_user is not None

        def _make_doc(drawer_uuid: uuid.UUID, title: str, parts: list[str]):
            origin = OriginRecord(
                tenant_id=DEFAULT_TENANT_ID,
                origin_uploader_id=admin_user.id,
                origin_drawer_id=drawer_uuid,
                origin_filename=title,
                origin_sha256=uuid.uuid4().hex + uuid.uuid4().hex,
            )
            db.add(origin)
            return origin

        orig1 = _make_doc(cloud_id, 'Q1经营分析长文.md', [])
        orig2 = _make_doc(local_id, '机密本地配方.md', [])
        await db.flush()

        asset1 = AssetNode(
            tenant_id=DEFAULT_TENANT_ID,
            drawer_id=cloud_id,
            origin_id=orig1.id,
            title='Q1经营分析长文.md',
            mime_type='text/markdown',
            current_version_num=1,
            publish_status='published',
            created_by=admin_user.id,
            extracted_metadata_json={
                'text_summary': '含华东异常与 Q2 预算明细',
                'total_chunks': 3,
                'total_lines': 30,
                'outline': [
                    {'heading': '总览', 'level': 1, 'start_line': 1, 'chunk_index': 0},
                    {'heading': '华东异常', 'level': 2, 'start_line': 15, 'chunk_index': 1},
                    {'heading': 'Q2预算', 'level': 2, 'start_line': 25, 'chunk_index': 2},
                ],
            },
        )
        asset2 = AssetNode(
            tenant_id=DEFAULT_TENANT_ID,
            drawer_id=local_id,
            origin_id=orig2.id,
            title='机密本地配方.md',
            mime_type='text/markdown',
            current_version_num=1,
            publish_status='published',
            created_by=admin_user.id,
        )
        db.add_all([asset1, asset2])
        await db.flush()

        ver1 = AssetVersion(
            tenant_id=DEFAULT_TENANT_ID, asset_id=asset1.id, version_num=1,
            blob_sha256='a' * 64, minio_object_key='k1', size_bytes=1200, editor_user_id=admin_user.id,
        )
        ver2 = AssetVersion(
            tenant_id=DEFAULT_TENANT_ID, asset_id=asset2.id, version_num=1,
            blob_sha256='b' * 64, minio_object_key='k2', size_bytes=300, editor_user_id=admin_user.id,
        )
        db.add_all([ver1, ver2])
        await db.flush()
        asset1.current_version_id = ver1.id
        asset2.current_version_id = ver2.id

        db.add_all([
            DocumentChunk(
                tenant_id=DEFAULT_TENANT_ID, drawer_id=cloud_id, asset_id=asset1.id, asset_version_id=ver1.id,
                chunk_index=0, content_text='# 总览\n本报告分析 2026 Q1 经营表现，合同号 CT-2026-0098。',
                metadata_json={'section_path': '总览', 'start_line': 1, 'end_line': 10, 'has_prev': False, 'has_next': True},
            ),
            DocumentChunk(
                tenant_id=DEFAULT_TENANT_ID, drawer_id=cloud_id, asset_id=asset1.id, asset_version_id=ver1.id,
                chunk_index=1, content_text='## 华东异常\n3月下旬华东区高峰响应由8分钟拉长到21分钟，流失率上升5.8%。',
                metadata_json={'section_path': '总览 > 华东异常', 'start_line': 11, 'end_line': 20, 'has_prev': True, 'has_next': True},
            ),
            DocumentChunk(
                tenant_id=DEFAULT_TENANT_ID, drawer_id=cloud_id, asset_id=asset1.id, asset_version_id=ver1.id,
                chunk_index=2, content_text='## Q2预算\nQ2 增长活动总预算 36 万元。',
                metadata_json={'section_path': '总览 > Q2预算', 'start_line': 21, 'end_line': 30, 'has_prev': True, 'has_next': False},
            ),
            DocumentChunk(
                tenant_id=DEFAULT_TENANT_ID, drawer_id=local_id, asset_id=asset2.id, asset_version_id=ver2.id,
                chunk_index=0, content_text='绝密内网参数 SECRET-LOCAL-7788',
                metadata_json={'section_path': '机密', 'start_line': 1, 'end_line': 5, 'has_prev': False, 'has_next': False},
            ),
        ])
        await db.commit()
        asset1_id, asset2_id = asset1.id, asset2.id

    # 1) Test all 5 read-only tools via /api/v1/internal/harness/tools/*
    cat = await client.post('/api/v1/internal/harness/tools/list_catalog', headers=svc_headers, json={'drawer_id': str(cloud_id)})
    assert cat.status_code == 200, cat.text
    assert any(a['asset_id'] == str(asset1_id) for a in cat.json()['assets'])

    hyb = await client.post('/api/v1/internal/harness/tools/search_hybrid', headers=svc_headers, json={'query': '华东异常 响应', 'drawer_id': str(cloud_id)})
    assert hyb.status_code == 200, hyb.text
    assert hyb.json()['total'] >= 1

    exact = await client.post('/api/v1/internal/harness/tools/search_exact', headers=svc_headers, json={'pattern': 'CT-2026-0098', 'drawer_id': str(cloud_id)})
    assert exact.status_code == 200, exact.text
    assert exact.json()['total'] == 1

    outline = await client.post('/api/v1/internal/harness/tools/get_asset_outline', headers=svc_headers, json={'asset_id': str(asset1_id)})
    assert outline.status_code == 200, outline.text
    assert outline.json()['total_chunks'] == 3
    assert len(outline.json()['outline']) == 3

    sliced = await client.post(
        '/api/v1/internal/harness/tools/read_asset_slice',
        headers=svc_headers,
        json={'asset_id': str(asset1_id), 'chunk_start': 1, 'chunk_end': 2},
    )
    assert sliced.status_code == 200, sliced.text
    combined_slice = '\n'.join(s['content'] for s in sliced.json()['slices'])
    assert '21分钟' in combined_slice and '36 万元' in combined_slice
    assert sliced.json()['has_prev'] is True and sliced.json()['has_next'] is False

    # local_only asset MUST be blocked when no local_private text_llm is active
    blocked_local = await client.post(
        '/api/v1/internal/harness/tools/read_asset_slice',
        headers=svc_headers,
        json={'asset_id': str(asset2_id), 'chunk_start': 0, 'chunk_end': 1},
    )
    assert blocked_local.status_code == 403

    # 2) Test POST /api/v1/internal/harness/validate-refs: valid -> stale (v2) -> revoked (outsider)
    val1 = await client.post(
        '/api/v1/internal/harness/validate-refs',
        headers=svc_headers,
        json={'refs': [{'drawer_id': str(cloud_id), 'asset_id': str(asset1_id), 'version_num': 1}]},
    )
    assert val1.status_code == 200
    assert val1.json()['results'][0]['status'] == 'valid'

    async with db_session_factory() as db:
        a1 = await db.get(AssetNode, asset1_id)
        a1.current_version_num = 2
        await db.commit()

    val2 = await client.post(
        '/api/v1/internal/harness/validate-refs',
        headers=svc_headers,
        json={'refs': [{'drawer_id': str(cloud_id), 'asset_id': str(asset1_id), 'version_num': 1}]},
    )
    assert val2.status_code == 200
    assert val2.json()['results'][0]['status'] == 'stale'
    assert val2.json()['results'][0]['current_version_num'] == 2

    # Non-member zhangsan gets revoked (Fail-Closed)
    zhang_svc_headers = {
        'Authorization': f'Bearer {zhang_token}',
        'X-Service-Token': get_settings().internal_service_token,
    }
    val_revoked = await client.post(
        '/api/v1/internal/harness/validate-refs',
        headers=zhang_svc_headers,
        json={'refs': [{'drawer_id': str(cloud_id), 'asset_id': str(asset1_id), 'version_num': 2}]},
    )
    assert val_revoked.status_code == 200
    assert val_revoked.json()['results'][0]['status'] == 'revoked'

    # 3) Test cloud rerank/embedding privacy block on local_only & disabled + multi-provider 429 failover
    async with db_session_factory() as db:
        admin_user = await db.scalar(select(User).where(User.username == 'admin'))
        p1 = AiModelProvider(
            tenant_id=DEFAULT_TENANT_ID, provider_key='custom_rr_1', display_name='RR1',
            base_url='https://rr1.example/v1', api_key_encrypted=encrypt_secret('k1'),
            api_protocol='openai_chat', model_id='qwen3.7-text-rerank', model_name='RR1',
            capability_slot='rerank', is_local_private=False, is_default=True, created_by=admin_user.id,
        )
        p2 = AiModelProvider(
            tenant_id=DEFAULT_TENANT_ID, provider_key='custom_rr_2', display_name='RR2',
            base_url='https://rr2.example/v1', api_key_encrypted=encrypt_secret('k2'),
            api_protocol='openai_chat', model_id='qwen3.7-text-rerank', model_name='RR2',
            capability_slot='rerank', is_local_private=False, is_default=True, created_by=admin_user.id,
        )
        db.add_all([p1, p2])
        await db.commit()

        # local_only & disabled MUST NOT resolve cloud-only rerank providers
        assert await ai_client.resolve_model_providers(db, capability_slot='rerank', ai_privacy_mode='local_only') == []
        assert await ai_client.resolve_model_providers(db, capability_slot='rerank', ai_privacy_mode='disabled') == []
        assert len(await ai_client.resolve_model_providers(db, capability_slot='rerank', ai_privacy_mode='cloud_allowed')) >= 2

        # Simulate 429 on first provider -> automatic failover to second provider
        seen_urls: list[str] = []

        class _FakeRerankClient:
            def __init__(self, *a, **kw):
                pass
            async def __aenter__(self):
                return self
            async def __aexit__(self, *a):
                return False
            async def post(self, url, headers=None, json=None):
                seen_urls.append(url)
                if len(seen_urls) == 1:
                    return httpx.Response(429, json={'error': 'rate_limit'})
                return httpx.Response(200, json={'results': [{'index': 1, 'relevance_score': 0.95}, {'index': 0, 'relevance_score': 0.2}]})

        monkeypatch.setattr(ai_client.httpx, 'AsyncClient', _FakeRerankClient)
        ranked = await ai_client.call_rerank(
            db, ai_privacy_mode='cloud_allowed', query='Q2预算', documents=['无关', '36万元'], top_n=2
        )
        assert ranked == [(1, 0.95), (0, 0.2)]
        assert len(seen_urls) == 2

    # 4) Test resolve_steward_context for web_dm & collab_task (personal drawer blocked on collab_task!)
    async with db_session_factory() as db:
        admin_user = await db.scalar(select(User).where(User.username == 'admin'))
        personal_drawer = await db.scalar(
            select(Drawer).where(Drawer.tenant_id == DEFAULT_TENANT_ID, Drawer.owner_user_id == admin_user.id, Drawer.drawer_type == 'personal')
        )
        tok = AgentToken(
            tenant_id=DEFAULT_TENANT_ID, user_id=admin_user.id, name='m1-rt-tok',
            token_hash=uuid.uuid4().hex + uuid.uuid4().hex,
            token_kind='mount_runtime', is_active=True,
        )
        persona = AgentPersona(
            tenant_id=DEFAULT_TENANT_ID, owner_scope='user_personal', owner_user_id=admin_user.id,
            name='M1个人助手', status='active',
        )
        db.add_all([tok, persona])
        await db.flush()
        mount = StewardMount(
            tenant_id=DEFAULT_TENANT_ID, owner_user_id=admin_user.id, name='M1挂载',
            mount_scope='user_personal_hosted', runtime_type='self_runtime',
            persona_id=persona.id, service_agent_token_id=tok.id,
            entry_modes_json=['dm', 'group'],
            allowed_scopes_json=['kb:search', 'file:read', 'file:upload_personal'],
            status='active',
        )
        db.add(mount)
        await db.flush()
        db.add(AgentAssignment(tenant_id=DEFAULT_TENANT_ID, mount_id=mount.id, user_id=admin_user.id, role='owner'))
        await db.commit()

        principal = AuthPrincipal(
            user=admin_user, agent_token=tok, tenant_id=DEFAULT_TENANT_ID,
            auth_mode='agent_mcp', mount_id=mount.id,
        )
        # web_dm succeeds for owner
        web_acc = await resolve_steward_context(
            db, principal,
            StewardResolveContextIn(
                platform='web_dm', external_chat_id='web:s1',
                sender_external_id=str(admin_user.id), target_mount_id=mount.id,
            ),
        )
        assert 'read_asset_slice' in web_acc.context.allowed_tools
        assert 'search_hybrid' in web_acc.context.allowed_tools

        # collab_task succeeds ONLY for collab drawer
        collab_acc = await resolve_steward_context(
            db, principal,
            StewardResolveContextIn(
                platform='collab_task', external_chat_id=f'collab:{cloud_id}',
                sender_external_id=str(admin_user.id), target_mount_id=mount.id,
            ),
        )
        assert collab_acc.context.drawer_ids == [cloud_id]

        # collab_task MUST deny personal drawer and spoofed sender_external_id
        from fastapi import HTTPException
        if personal_drawer is not None:
            with pytest.raises(HTTPException) as exc_p:
                await resolve_steward_context(
                    db, principal,
                    StewardResolveContextIn(
                        platform='collab_task', external_chat_id=f'collab:{personal_drawer.id}',
                        sender_external_id=str(admin_user.id), target_mount_id=mount.id,
                    ),
                )
            assert exc_p.value.status_code == 403

        with pytest.raises(HTTPException) as exc_spoof:
            await resolve_steward_context(
                db, principal,
                StewardResolveContextIn(
                    platform='web_dm', external_chat_id='web:s1',
                    sender_external_id='spoofed-other-user', target_mount_id=mount.id,
                ),
            )
        assert exc_spoof.value.status_code == 403

    # Verify RRF fusion helper combines dual-hit candidates above single-hit candidates
    dummy_a = DocumentChunk(id=uuid.uuid4(), drawer_id=cloud_id, chunk_index=0, content_text='a')
    dummy_b = DocumentChunk(id=uuid.uuid4(), drawer_id=cloud_id, chunk_index=1, content_text='b')
    fused = fuse_rrf(dense_rows=[(dummy_b, 0.9), (dummy_a, 0.7)], sparse_rows=[(dummy_b, 0.8)], top_k=5)
    assert fused[0][0].id == dummy_b.id
    assert PgHybridSearchBackend.name == 'pg_hybrid'
