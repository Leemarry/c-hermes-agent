"""Minimal behavior locks for Round 2 Wave B (W12 — Kernel HTTP bridge & P4 Harness Registry):
- W12-1: harness_bridge.py HTTP-only delegation with X-Service-Token + standalone fallback when disabled
- W12-2: /api/v1/harness-registry CRUD, BYO local_only 403 hard cap, endpoint_url change auto-rotating key,
         and authoritative X-Harness-Key privacy exit gate in /api/v1/internal/harness/search
"""
from __future__ import annotations

import uuid

import httpx

from app.core.config import get_settings
from app.core.tenant import DEFAULT_TENANT_ID, tenant_scope
from app.models.wiki_and_ai import AiModelProvider, DocumentChunk
from app.services import harness_bridge


async def _login(client, username: str, password: str) -> dict[str, str]:
    resp = await client.post('/api/v1/auth/login', json={'username': username, 'password': password})
    assert resp.status_code == 200, resp.text
    return {'Authorization': f'Bearer {resp.json()["access_token"]}'}


async def test_w12_1_harness_bridge_http_delegation_and_fallback(monkeypatch):
    settings = get_settings()
    captured: list[tuple[str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append((str(request.url), dict(request.headers)))
        if request.url.path.endswith('/llm/complete'):
            return httpx.Response(200, json={'content': 'delegated reply', 'usage': {'total_tokens': 12}})
        if request.url.path.endswith('/llm/embed'):
            return httpx.Response(200, json={'embeddings': [[0.1, 0.2]]})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_http:
        reply = await harness_bridge.delegate_text_completion(
            base_url='https://llm.example/v1',
            api_key='k-test',
            model_id='demo-model',
            messages=[{'role': 'user', 'content': 'hello'}],
            http_client=mock_http,
        )
        assert reply == 'delegated reply'
        vecs = await harness_bridge.delegate_embedding(
            base_url='https://llm.example/v1',
            api_key='k-test',
            model_id='demo-embed',
            texts=['hello'],
            http_client=mock_http,
        )
        assert vecs == [[0.1, 0.2]]

    assert len(captured) == 2
    for url, hdrs in captured:
        assert '/api/harness/internal/llm/' in url
        tok = hdrs.get('x-service-token') or hdrs.get('X-Service-Token')
        assert tok == settings.internal_service_token


async def test_w12_2_harness_registry_and_authoritative_privacy_exit_gate(
    client, db_session_factory
):
    admin_h = await _login(client, 'admin', 'Admin@123456')
    settings = get_settings()
    internal_h = {**admin_h, 'X-Service-Token': settings.internal_service_token}

    # 1. Seed a tenant local_private text_llm provider so local_only drawers CAN be authorized
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            db.add(
                AiModelProvider(
                    tenant_id=DEFAULT_TENANT_ID,
                    provider_key='local_vllm',
                    display_name='内网私有模型',
                    base_url='http://10.0.0.9:8000/v1',
                    api_key_encrypted='',
                    api_protocol='openai_compatible',
                    model_id='qwen-local',
                    model_name='Qwen Local',
                    capability_slot='text_llm',
                    is_local_private=True,
                    is_default=True,
                )
            )
            await db.commit()

    # 2. Create a local_only drawer & a disabled drawer with searchable chunks
    d_local = (
        await client.post(
            '/api/v1/drawers',
            headers=admin_h,
            json={
                'name': 'W12内网空间',
                'drawer_type': 'collab',
                'carve_quota_mb': 64,
                'ai_privacy_mode': 'local_only',
            },
        )
    ).json()
    d_disabled = (
        await client.post(
            '/api/v1/drawers',
            headers=admin_h,
            json={
                'name': 'W12禁AI空间',
                'drawer_type': 'collab',
                'carve_quota_mb': 64,
                'ai_privacy_mode': 'disabled',
            },
        )
    ).json()

    up_local = (
        await client.post(
            f'/api/v1/drawers/{d_local["id"]}/assets',
            headers=admin_h,
            files={'file': ('secret-spec.txt', b'ALPHA_LOCAL_SECRET_991', 'text/plain')},
            data={'commit_message': 'local doc'},
        )
    ).json()
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            db.add(
                DocumentChunk(
                    tenant_id=DEFAULT_TENANT_ID,
                    drawer_id=uuid.UUID(d_local['id']),
                    asset_id=uuid.UUID(up_local['id']),
                    chunk_index=0,
                    content_text='ALPHA_LOCAL_SECRET_991 内网核心指标说明',
                )
            )
            await db.commit()

    # 3. BYO attempting local_only is rejected 403
    bad_byo = await client.post(
        '/api/v1/harness-registry',
        headers=admin_h,
        json={
            'name': '非法BYO节点',
            'harness_type': 'byo',
            'is_local_private': True,
            'max_privacy_mode': 'local_only',
        },
    )
    assert bad_byo.status_code == 403, bad_byo.text

    # 4. Register valid BYO node (cloud_allowed) and local_private node (local_only)
    byo_reg = (
        await client.post(
            '/api/v1/harness-registry',
            headers=admin_h,
            json={
                'name': '外部BYO客户端',
                'harness_type': 'byo',
                'endpoint_url': 'https://byo.example.test',
                'max_privacy_mode': 'cloud_allowed',
            },
        )
    ).json()
    byo_key = byo_reg['harness_key']
    assert byo_key.startswith('hrn_')

    local_reg = (
        await client.post(
            '/api/v1/harness-registry',
            headers=admin_h,
            json={
                'name': '机房私有Harness',
                'harness_type': 'local_private',
                'endpoint_url': 'http://10.0.0.8:8200',
                'is_local_private': True,
                'max_privacy_mode': 'local_only',
            },
        )
    ).json()
    local_key = local_reg['harness_key']

    # GET list must NOT expose raw keys
    listed = (await client.get('/api/v1/harness-registry', headers=admin_h)).json()['registrations']
    assert all('harness_key' not in item for item in listed)

    # 5. Authoritative privacy exit gate tests with X-Harness-Key:
    # (a) local_private key CAN read local_only drawer
    ok_local = await client.post(
        '/api/v1/internal/harness/search',
        headers={**internal_h, 'X-Harness-Key': local_key},
        json={'query': 'ALPHA_LOCAL_SECRET_991', 'drawer_id': d_local['id']},
    )
    assert ok_local.status_code == 200, ok_local.text
    assert ok_local.json()['privacy_blocked'] is False
    assert ok_local.json()['max_privacy_mode'] == 'local_only'
    assert ok_local.json()['total'] >= 1

    # (b) local_private key is STILL blocked on disabled drawer
    blk_dis = await client.post(
        '/api/v1/internal/harness/search',
        headers={**internal_h, 'X-Harness-Key': local_key},
        json={'query': 'test', 'drawer_id': d_disabled['id']},
    )
    assert blk_dis.status_code == 200
    assert blk_dis.json()['privacy_blocked'] is True
    assert blk_dis.json()['hits'] == []

    # (c) BYO key is HARD-BLOCKED on local_only drawer (even if claiming model_source='kernel_default'!)
    blk_byo = await client.post(
        '/api/v1/internal/harness/search',
        headers={**internal_h, 'X-Harness-Key': byo_key},
        json={
            'query': 'ALPHA_LOCAL_SECRET_991',
            'drawer_id': d_local['id'],
            'model_source': 'kernel_default',
        },
    )
    assert blk_byo.status_code == 200
    assert blk_byo.json()['privacy_blocked'] is True
    assert blk_byo.json()['max_privacy_mode'] == 'cloud_allowed'
    assert blk_byo.json()['hits'] == []

    # (d) Changing endpoint_url auto-rotates key -> old key immediately returns 403!
    patched = await client.patch(
        f'/api/v1/harness-registry/{local_reg["id"]}',
        headers=admin_h,
        json={'endpoint_url': 'http://10.0.0.99:8200'},
    )
    assert patched.status_code == 200, patched.text
    rotated_key = patched.json()['harness_key']
    assert rotated_key and rotated_key != local_key

    old_key_resp = await client.post(
        '/api/v1/internal/harness/search',
        headers={**internal_h, 'X-Harness-Key': local_key},
        json={'query': 'ALPHA_LOCAL_SECRET_991', 'drawer_id': d_local['id']},
    )
    assert old_key_resp.status_code == 403, old_key_resp.text

    # (e) Disabling registration -> rotated key immediately returns 403
    dis_resp = await client.patch(
        f'/api/v1/harness-registry/{local_reg["id"]}',
        headers=admin_h,
        json={'status': 'disabled'},
    )
    assert dis_resp.status_code == 200
    dis_search = await client.post(
        '/api/v1/internal/harness/search',
        headers={**internal_h, 'X-Harness-Key': rotated_key},
        json={'query': 'ALPHA_LOCAL_SECRET_991', 'drawer_id': d_local['id']},
    )
    assert dis_search.status_code == 403, dis_search.text
