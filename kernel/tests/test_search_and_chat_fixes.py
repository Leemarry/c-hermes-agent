"""Minimal regression locks for live-tested search, chat scope, harness fallback, and Kanban auto-relay fixes:
1. Cross-space keyword search ranks exact newer drawer chunks above older broad-match chunks and preserves
   full relevant excerpts (>360 chars) without requiring an embedding model.
2. GET /api/v1/chat/sessions?drawer_id=<single> returns only sessions scoped to that single drawer,
   never leaking multi-drawer all_accessible sessions.
3. POST /api/v1/internal/harness/search with fallback_recent=True returns published space reference docs
   for generic template task queries while preserving strict disabled / local_only privacy gates.
4. PATCH /api/v1/drawers/{drawer_id}/collab/tasks/{task_id} status='done' (Kanban drag) triggers
   non-blocking auto-relay for newly unblocked cloud_ai downstream tasks when auto_relay_enabled=True.
"""
from __future__ import annotations

import uuid

from sqlalchemy import select

from app.api.routes import collab as collab_routes
from app.core.config import get_settings
from app.core.tenant import DEFAULT_TENANT_ID, tenant_scope
from app.models.asset import AssetNode, AssetVersion, OriginRecord
from app.models.drawer import Drawer
from app.models.org import User
from app.models.wiki_and_ai import DocumentChunk
from app.services import search_service


async def _login(client, username: str, password: str) -> dict[str, str]:
    resp = await client.post('/api/v1/auth/login', json={'username': username, 'password': password})
    assert resp.status_code == 200, resp.text
    return {'Authorization': f'Bearer {resp.json()["access_token"]}'}


async def _insert_published_doc(
    db_session_factory,
    *,
    drawer_id: uuid.UUID,
    user_id: uuid.UUID,
    title: str,
    chunks: list[str],
) -> uuid.UUID:
    digest = uuid.uuid4().hex + uuid.uuid4().hex
    with tenant_scope(DEFAULT_TENANT_ID):
        async with db_session_factory() as db:
            origin = OriginRecord(
                tenant_id=DEFAULT_TENANT_ID,
                origin_drawer_id=drawer_id,
                origin_uploader_id=user_id,
                origin_filename=title,
                origin_sha256=digest,
            )
            db.add(origin)
            await db.flush()
            asset = AssetNode(
                tenant_id=DEFAULT_TENANT_ID,
                drawer_id=drawer_id,
                origin_id=origin.id,
                title=title,
                mime_type='text/plain',
                publish_status='published',
                current_version_num=1,
                created_by=user_id,
            )
            db.add(asset)
            await db.flush()
            ver = AssetVersion(
                tenant_id=DEFAULT_TENANT_ID,
                asset_id=asset.id,
                version_num=1,
                minio_object_key=f'test/{asset.id}/v1',
                blob_sha256=digest,
                size_bytes=sum(len(c.encode('utf-8')) for c in chunks),
                editor_user_id=user_id,
            )
            db.add(ver)
            await db.flush()
            asset.current_version_id = ver.id
            for idx, text in enumerate(chunks):
                db.add(
                    DocumentChunk(
                        tenant_id=DEFAULT_TENANT_ID,
                        drawer_id=drawer_id,
                        asset_id=asset.id,
                        asset_version_id=ver.id,
                        chunk_index=idx,
                        content_text=text,
                    )
                )
            await db.commit()
            return asset.id


async def test_search_ranks_exact_new_drawer_above_old_broad_chunks_and_preserves_excerpt(
    client, db_session_factory, monkeypatch
):
    admin_headers = await _login(client, 'admin', 'Admin@123456')
    suffix = uuid.uuid4().hex[:6]

    old_drawer = await client.post(
        '/api/v1/drawers',
        headers=admin_headers,
        json={'name': f'旧历史空间-{suffix}', 'drawer_type': 'collab', 'carve_quota_mb': 64},
    )
    new_drawer = await client.post(
        '/api/v1/drawers',
        headers=admin_headers,
        json={'name': f'Q2增长专项协作组-{suffix}', 'drawer_type': 'collab', 'carve_quota_mb': 64},
    )
    assert old_drawer.status_code in (200, 201) and new_drawer.status_code in (200, 201)
    old_id = uuid.UUID(old_drawer.json()['id'])
    new_id = uuid.UUID(new_drawer.json()['id'])

    with tenant_scope(DEFAULT_TENANT_ID):
        async with db_session_factory() as db:
            admin = await db.scalar(select(User).where(User.username == 'admin'))
            assert admin is not None
            admin_id = admin.id

    # Seed 25 older broad chunks matching only generic words ("Q1" / "经营" / "异常")
    await _insert_published_doc(
        db_session_factory,
        drawer_id=old_id,
        user_id=admin_id,
        title='旧汇总报告.html',
        chunks=[f'第 {i} 段 Q1 经营复盘样式模板，常规异常占位内容。' for i in range(25)],
    )

    # Seed newer exact-match documents (>600 chars so anomaly appears past char 360)
    q1_brief = (
        '2026 年第一季度（Q1）经营数据简报\n'
        '统计周期：2026-01-01 至 2026-03-31\n'
        + ('一、核心经营指标：总营收 428.6 万元，活跃付费客户 3640 人，老客复购稳定。\n' * 6)
        + '三、重点异常波动（需在 Q2 重点整改）：\n'
        '1. 华东区 3 月下旬高峰时段客服响应超时，从 8 分钟拉长到 21 分钟，导致意向客户流失率上升 5.8%。\n'
    )
    q2_budget = (
        '# 2026 Q2 增长活动预算与风险控制说明\n'
        '## 1. 预算分配表（总预算 36 万元）\n'
        '- 精准渠道投放：14.0 万元\n- 老客裂变回馈：9.5 万元\n- 内容物料与客服排班：10.0 万元\n'
    )
    await _insert_published_doc(
        db_session_factory,
        drawer_id=new_id,
        user_id=admin_id,
        title='01-2026Q1经营数据简报.txt',
        chunks=[q1_brief],
    )
    await _insert_published_doc(
        db_session_factory,
        drawer_id=new_id,
        user_id=admin_id,
        title='02-Q2增长活动预算与风险说明.md',
        chunks=[q2_budget],
    )

    # Disable embedding & LLM expansion to verify pure SQL/keyword ranking
    async def no_embed(*args, **kwargs):
        return None

    async def no_llm(*args, **kwargs):
        return None

    monkeypatch.setattr(search_service, 'call_embedding', no_embed)
    monkeypatch.setattr(search_service, 'call_text_llm', no_llm)

    with tenant_scope(DEFAULT_TENANT_ID):
        async with db_session_factory() as db:
            admin = await db.scalar(select(User).where(User.username == 'admin'))
            hits, _terms = await search_service.federated_hybrid_search(
                db,
                user=admin,
                query='根据 Q1 经营数据简报，华东区 3 月出了什么异常？Q2 总预算一共多少万？',
                limit=8,
                allowed_drawer_ids={old_id, new_id},
                published_only=True,
            )

    titles = [h['title'] for h in hits]
    assert '01-2026Q1经营数据简报.txt' in titles[:4], titles
    assert '02-Q2增长活动预算与风险说明.md' in titles[:4], titles
    q1_hit = next(h for h in hits if h['title'] == '01-2026Q1经营数据简报.txt')
    q2_hit = next(h for h in hits if h['title'] == '02-Q2增长活动预算与风险说明.md')
    assert '华东区 3 月' in q1_hit['excerpt']
    assert '36 万元' in q2_hit['excerpt']


async def test_list_chat_sessions_single_drawer_excludes_all_accessible_sessions(client):
    admin_headers = await _login(client, 'admin', 'Admin@123456')
    suffix = uuid.uuid4().hex[:6]

    d_resp = await client.post(
        '/api/v1/drawers',
        headers=admin_headers,
        json={'name': f'快问隔离空间-{suffix}', 'drawer_type': 'collab', 'carve_quota_mb': 64},
    )
    assert d_resp.status_code in (200, 201), d_resp.text
    drawer_id = d_resp.json()['id']

    all_sess = await client.post(
        '/api/v1/chat/sessions',
        headers=admin_headers,
        json={'all_accessible': True, 'title': f'全部文件会话-{suffix}'},
    )
    assert all_sess.status_code == 201, all_sess.text
    all_sid = all_sess.json()['id']
    assert len(all_sess.json()['drawer_ids']) > 1

    single_sess = await client.post(
        '/api/v1/chat/sessions',
        headers=admin_headers,
        json={'drawer_ids': [drawer_id], 'title': f'单空间会话-{suffix}'},
    )
    assert single_sess.status_code == 201, single_sess.text
    single_sid = single_sess.json()['id']

    listed = await client.get(
        f'/api/v1/chat/sessions?drawer_id={drawer_id}',
        headers=admin_headers,
    )
    assert listed.status_code == 200, listed.text
    ids = [row['id'] for row in listed.json()]
    assert single_sid in ids
    assert all_sid not in ids


async def test_harness_search_fallback_recent_and_privacy_gate(client, db_session_factory, monkeypatch):
    admin_headers = await _login(client, 'admin', 'Admin@123456')
    suffix = uuid.uuid4().hex[:6]
    svc_headers = {**admin_headers, 'X-Service-Token': get_settings().internal_service_token}

    cloud_resp = await client.post(
        '/api/v1/drawers',
        headers=admin_headers,
        json={'name': f'任务兜底空间-{suffix}', 'drawer_type': 'collab', 'carve_quota_mb': 64},
    )
    disabled_resp = await client.post(
        '/api/v1/drawers',
        headers=admin_headers,
        json={'name': f'禁用隐私空间-{suffix}', 'drawer_type': 'collab', 'carve_quota_mb': 64},
    )
    assert cloud_resp.status_code in (200, 201) and disabled_resp.status_code in (200, 201)
    cloud_id = uuid.UUID(cloud_resp.json()['id'])
    disabled_id = uuid.UUID(disabled_resp.json()['id'])

    with tenant_scope(DEFAULT_TENANT_ID):
        async with db_session_factory() as db:
            admin = await db.scalar(select(User).where(User.username == 'admin'))
            assert admin is not None
            admin_id = admin.id
            d_dis = await db.scalar(select(Drawer).where(Drawer.id == disabled_id))
            assert d_dis is not None
            d_dis.ai_privacy_mode = 'disabled'
            await db.commit()

    await _insert_published_doc(
        db_session_factory,
        drawer_id=cloud_id,
        user_id=admin_id,
        title='01-2026Q1经营数据简报.txt',
        chunks=['2026 Q1 总营收 428.6 万元，华东区 3 月高峰客服超时，流失率上升 5.8%。' * 2],
    )
    await _insert_published_doc(
        db_session_factory,
        drawer_id=disabled_id,
        user_id=admin_id,
        title='绝密薪资表.txt',
        chunks=['绝密内容绝不能被 AI fallback_recent 读取。' * 3],
    )

    async def no_embed(*args, **kwargs):
        return None

    async def no_llm(*args, **kwargs):
        return None

    monkeypatch.setattr(search_service, 'call_embedding', no_embed)
    monkeypatch.setattr(search_service, 'call_text_llm', no_llm)

    # Generic template task title that doesn't substring-match Q1/428.6 -> fallback_recent returns space docs
    ok_resp = await client.post(
        '/api/v1/internal/harness/search',
        headers=svc_headers,
        json={
            'query': '汇集本周期业务数据与原始材料',
            'drawer_id': str(cloud_id),
            'limit': 6,
            'fallback_recent': True,
        },
    )
    assert ok_resp.status_code == 200, ok_resp.text
    payload = ok_resp.json()
    assert payload['privacy_blocked'] is False
    assert any('01-2026Q1经营数据简报.txt' == h['title'] for h in payload['hits']), payload
    assert any('428.6 万元' in (h.get('excerpt') or '') for h in payload['hits'])

    # Disabled privacy drawer MUST remain strictly blocked even with fallback_recent=True
    blocked_resp = await client.post(
        '/api/v1/internal/harness/search',
        headers=svc_headers,
        json={
            'query': '汇集本周期业务数据与原始材料',
            'drawer_id': str(disabled_id),
            'limit': 6,
            'fallback_recent': True,
        },
    )
    assert blocked_resp.status_code == 200, blocked_resp.text
    blocked_data = blocked_resp.json()
    assert blocked_data['privacy_blocked'] is True
    assert blocked_data['hits'] == []


async def test_kanban_drag_done_triggers_auto_relay(client, monkeypatch):
    admin_headers = await _login(client, 'admin', 'Admin@123456')
    suffix = uuid.uuid4().hex[:6]

    d_resp = await client.post(
        '/api/v1/drawers',
        headers=admin_headers,
        json={'name': f'看板接力空间-{suffix}', 'drawer_type': 'collab', 'carve_quota_mb': 64},
    )
    assert d_resp.status_code in (200, 201), d_resp.text
    drawer_id = d_resp.json()['id']

    g_resp = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals',
        headers=admin_headers,
        json={'title': f'拖拽接力目标-{suffix}', 'auto_relay_enabled': True},
    )
    assert g_resp.status_code == 201, g_resp.text
    goal_id = g_resp.json()['id']

    t1_resp = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/tasks',
        headers=admin_headers,
        json={'title': '上游任务 A', 'executor_kind': 'human', 'output_format': 'txt'},
    )
    t2_resp = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/tasks',
        headers=admin_headers,
        json={'title': '下游 AI 汇总 B', 'executor_kind': 'cloud_ai', 'output_format': 'html'},
    )
    assert t1_resp.status_code == 201 and t2_resp.status_code == 201
    t1_id, t2_id = t1_resp.json()['id'], t2_resp.json()['id']

    edge_resp = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/edges',
        headers=admin_headers,
        json={'from_task_id': t1_id, 'to_task_id': t2_id},
    )
    assert edge_resp.status_code == 201, edge_resp.text

    relayed: list[str] = []

    async def fake_trigger_harness(**kwargs):
        relayed.append(str(kwargs['task'].id))
        return {'run_id': f'run_{uuid.uuid4().hex[:10]}', 'status': 'queued'}

    monkeypatch.setattr(collab_routes, 'trigger_harness_task_run', fake_trigger_harness)

    # Simulate Kanban drag to done via PATCH /tasks/{t1_id}
    drag_resp = await client.patch(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{t1_id}',
        headers=admin_headers,
        json={'status': 'done'},
    )
    assert drag_resp.status_code == 200, drag_resp.text
    assert relayed == [t2_id], f'Expected auto-relay to trigger {t2_id}, got {relayed}'

    graph_resp = await client.get(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/graph',
        headers=admin_headers,
    )
    assert graph_resp.status_code == 200
    t2_state = next(t for t in graph_resp.json()['tasks'] if t['id'] == t2_id)
    assert t2_state['status'] == 'in_progress'
    assert t2_state['execution_run_id']


async def test_ask_ai_sends_full_excerpt_past_200_chars_and_skips_redundant_llm_expand(
    client, db_session_factory, monkeypatch
):
    from app.services import web_chat_gateway as ask_ai_service
    from app.services.model_gateway_service import RuntimeModelConfig

    admin_headers = await _login(client, 'admin', 'Admin@123456')
    suffix = uuid.uuid4().hex[:6]

    d_resp = await client.post(
        '/api/v1/drawers',
        headers=admin_headers,
        json={'name': f'快问完整正文空间-{suffix}', 'drawer_type': 'collab', 'carve_quota_mb': 64},
    )
    assert d_resp.status_code in (200, 201), d_resp.text
    drawer_id = uuid.UUID(d_resp.json()['id'])

    with tenant_scope(DEFAULT_TENANT_ID):
        async with db_session_factory() as db:
            admin = await db.scalar(select(User).where(User.username == 'admin'))
            assert admin is not None
            admin_id = admin.id

    q1_brief = (
        '2026 年第一季度（Q1）经营数据简报\n'
        + ('一、核心经营指标：总营收 428.6 万元，复购率稳步提升。\n' * 8)
        + '三、重点异常波动：华东区 3 月下旬高峰时段客服响应超时，流失率上升 5.8%。\n'
    )
    await _insert_published_doc(
        db_session_factory,
        drawer_id=drawer_id,
        user_id=admin_id,
        title='01-2026Q1经营数据简报.txt',
        chunks=[q1_brief],
    )

    expand_calls = {'n': 0}

    async def spy_expand(*args, **kwargs):
        expand_calls['n'] += 1
        return None

    async def no_embed(*args, **kwargs):
        return None

    captured: dict = {}

    async def fake_summary(model, *, prompt, excerpts, system_prompt=None):
        captured['excerpts'] = excerpts
        return '华东区 3 月高峰客服响应超时，导致意向客户流失率上升 5.8%。[1]'

    async def fake_resolve_model(db, tenant_id, *args, **kwargs):
        return RuntimeModelConfig(
            model_id='mock-reasoner',
            base_url='https://mock.local/v1',
            api_protocol='openai_chat',
            api_key='sk-test',
            source='tenant_default',
            is_local_private=False,
            display_name='mock-reasoner',
        )

    monkeypatch.setattr(search_service, 'call_text_llm', spy_expand)
    monkeypatch.setattr(search_service, 'call_embedding', no_embed)
    monkeypatch.setattr(ask_ai_service, '_call_summary_model', fake_summary)
    monkeypatch.setattr(ask_ai_service, 'resolve_tenant_model', fake_resolve_model)

    with tenant_scope(DEFAULT_TENANT_ID):
        async with db_session_factory() as db:
            admin = await db.scalar(select(User).where(User.username == 'admin'))
            turn = await ask_ai_service.run_ask_turn(
                db,
                user=admin,
                drawer_ids=[str(drawer_id)],
                prompt='根据 Q1 经营数据简报，华东区 3 月出了什么异常？',
            )

    assert turn['status'] == 'ok'
    assert expand_calls['n'] == 0, 'Direct keyword hit should skip redundant synchronous LLM query expansion'
    assert captured.get('excerpts')
    assert '华东区 3 月下旬高峰时段客服响应超时' in captured['excerpts'][0]['excerpt']
    assert len(captured['excerpts'][0]['excerpt']) > 260

