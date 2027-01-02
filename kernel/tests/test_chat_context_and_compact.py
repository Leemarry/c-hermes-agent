"""Minimal behavior locks for multi-turn ACL chat context, follow-up rewrite, /compact & auto-compaction."""
from __future__ import annotations

import uuid

from sqlalchemy import select

from app.core.tenant import DEFAULT_TENANT_ID, tenant_scope
from app.models.audit import AuditLog
from app.models.drawer import DrawerGrant
from app.models.steward import WebChatMessage, WebChatSession
from app.models.wiki_and_ai import AiModelProvider, DocumentChunk
from app.services import web_chat_gateway as ask_ai_service


async def _login(client, username: str, password: str) -> dict[str, str]:
    resp = await client.post('/api/v1/auth/login', json={'username': username, 'password': password})
    assert resp.status_code == 200, resp.text
    return {'Authorization': f'Bearer {resp.json()["access_token"]}'}


async def _seed_text_model(db_session_factory) -> None:
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            existing = await db.scalar(
                select(AiModelProvider).where(
                    AiModelProvider.tenant_id == DEFAULT_TENANT_ID,
                    AiModelProvider.capability_slot == 'text_llm',
                )
            )
            if existing is None:
                db.add(
                    AiModelProvider(
                        tenant_id=DEFAULT_TENANT_ID,
                        provider_key='mock_chat_ctx',
                        display_name='MockCtxLLM',
                        base_url='https://mock.ctx.local/v1',
                        api_key_encrypted='',
                        api_protocol='openai_chat',
                        model_id='mock-ctx-model',
                        model_name='Mock Ctx',
                        capability_slot='text_llm',
                        is_local_private=False,
                        is_default=True,
                    )
                )
                await db.commit()


async def test_multiturn_meta_question_and_cold_miss(client, db_session_factory, monkeypatch):
    await _seed_text_model(db_session_factory)
    admin_h = await _login(client, 'admin', 'Admin@123456')

    drawer = (
        await client.post(
            '/api/v1/drawers',
            headers=admin_h,
            json={'name': '多轮对话空间', 'drawer_type': 'collab', 'carve_quota_mb': 64},
        )
    ).json()
    up = (
        await client.post(
            f'/api/v1/drawers/{drawer["id"]}/assets',
            headers=admin_h,
            files={'file': ('q1.txt', b'Q2 budget 360000', 'text/plain')},
            data={'commit_message': 'init'},
        )
    ).json()
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            db.add(
                DocumentChunk(
                    tenant_id=DEFAULT_TENANT_ID,
                    drawer_id=uuid.UUID(drawer['id']),
                    asset_id=uuid.UUID(up['id']),
                    chunk_index=0,
                    content_text='华东区3月客服响应超时，Q2总预算为36万元。',
                )
            )
            await db.commit()

    calls: list[dict] = []

    async def fake_post(model, payload):
        calls.append(payload)
        last_user = payload['messages'][-1]['content']
        if '前面问' in last_user:
            return {'choices': [{'message': {'role': 'assistant', 'content': '你前面问的是华东区3月异常和Q2总预算。'}}]}
        return {'choices': [{'message': {'role': 'assistant', 'content': 'Q2 总预算为 36 万元。[1]'}}]}

    monkeypatch.setattr(ask_ai_service, '_post_upstream', fake_post)

    # 1. Cold single-turn unrelated miss still returns no_hits without calling LLM
    s_cold = (
        await client.post('/api/v1/chat/sessions', headers=admin_h, json={'drawer_ids': [drawer['id']]})
    ).json()
    r_cold = await client.post(
        f'/api/v1/chat/sessions/{s_cold["id"]}/messages',
        headers=admin_h,
        json={'content': '完全不存在的关键词XYZ999'},
    )
    assert r_cold.status_code == 200
    assert r_cold.json()['status'] == 'no_hits'
    assert len(calls) == 0

    # 2. Turn 1 hits KB -> Turn 2 asks meta-question "我前面问你什么呢" -> answers from history!
    s_multi = (
        await client.post('/api/v1/chat/sessions', headers=admin_h, json={'drawer_ids': [drawer['id']]})
    ).json()
    r1 = await client.post(
        f'/api/v1/chat/sessions/{s_multi["id"]}/messages',
        headers=admin_h,
        json={'content': '华东区3月出了什么异常？Q2总预算多少？'},
    )
    assert r1.status_code == 200 and r1.json()['status'] == 'ok'
    assert r1.json()['context_usage']['used_tokens'] > 0

    r2 = await client.post(
        f'/api/v1/chat/sessions/{s_multi["id"]}/messages',
        headers=admin_h,
        json={'content': '我前面问你什么呢'},
    )
    assert r2.status_code == 200 and r2.json()['status'] == 'ok'
    assert '华东区3月异常' in r2.json()['assistant_message']['content']
    assert any(m['role'] == 'user' and 'Q2总预算' in m['content'] for m in calls[-1]['messages'])


async def test_visible_history_strips_revoked_citations_before_llm(
    client, db_session_factory, monkeypatch
):
    await _seed_text_model(db_session_factory)
    admin_h = await _login(client, 'admin', 'Admin@123456')
    emp_h = await _login(client, 'zhangsan', 'User@123456')
    emp_id = (await client.get('/api/v1/auth/me', headers=emp_h)).json()['id']

    d_keep = (
        await client.post(
            '/api/v1/drawers',
            headers=admin_h,
            json={'name': '保留空间', 'drawer_type': 'collab', 'carve_quota_mb': 64},
        )
    ).json()
    d_revoke = (
        await client.post(
            '/api/v1/drawers',
            headers=admin_h,
            json={'name': '撤销空间', 'drawer_type': 'collab', 'carve_quota_mb': 64},
        )
    ).json()
    for d in (d_keep, d_revoke):
        await client.post(
            f'/api/v1/drawers/{d["id"]}/grants',
            headers=admin_h,
            json={'subject_type': 'user', 'subject_id': emp_id, 'role': 'editor'},
        )
    up_rev = (
        await client.post(
            f'/api/v1/drawers/{d_revoke["id"]}/assets',
            headers=admin_h,
            files={'file': ('secret.txt', b'SECRET_REVOKED_888', 'text/plain')},
            data={'commit_message': 'secret'},
        )
    ).json()

    sess = (
        await client.post(
            '/api/v1/chat/sessions',
            headers=emp_h,
            json={'drawer_ids': [d_keep['id'], d_revoke['id']]},
        )
    ).json()
    # Seed a prior assistant answer citing the soon-to-be-revoked asset
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            db.add(
                WebChatMessage(
                    tenant_id=DEFAULT_TENANT_ID,
                    session_id=uuid.UUID(sess['id']),
                    role='user',
                    content='查一下机密',
                )
            )
            db.add(
                WebChatMessage(
                    tenant_id=DEFAULT_TENANT_ID,
                    session_id=uuid.UUID(sess['id']),
                    role='assistant',
                    content='机密数字是 SECRET_REVOKED_888',
                    citations_json=[{'asset_id': up_rev['id'], 'drawer_id': d_revoke['id'], 'title': 'secret.txt'}],
                )
            )
            await db.commit()

    # Revoke employee access from d_revoke
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            g = await db.scalar(
                select(DrawerGrant).where(
                    DrawerGrant.drawer_id == uuid.UUID(d_revoke['id']),
                    DrawerGrant.subject_id == uuid.UUID(emp_id),
                )
            )
            await db.delete(g)
            await db.commit()

    # visible_history + load_uncompacted_visible_messages MUST drop the revoked assistant message!
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            user_row = (
                await db.execute(select(ask_ai_service.User).where(ask_ai_service.User.id == uuid.UUID(emp_id)))
            ).scalar_one()
            sess_row = await db.get(WebChatSession, uuid.UUID(sess['id']))
            visible, acl_intact = await ask_ai_service.load_uncompacted_visible_messages(
                db,
                user=user_row,
                session=sess_row,
                drawer_ids=[d_keep['id'], d_revoke['id']],
            )
            assert acl_intact is False
            assert all('SECRET_REVOKED_888' not in m.content for m in visible)


async def test_manual_compact_and_auto_compact_and_disabled_privacy(
    client, db_session_factory, monkeypatch
):
    await _seed_text_model(db_session_factory)
    admin_h = await _login(client, 'admin', 'Admin@123456')

    d_norm = (
        await client.post(
            '/api/v1/drawers',
            headers=admin_h,
            json={'name': '压缩测试空间', 'drawer_type': 'collab', 'carve_quota_mb': 64},
        )
    ).json()
    d_disabled = (
        await client.post(
            '/api/v1/drawers',
            headers=admin_h,
            json={
                'name': '禁AI压缩空间',
                'drawer_type': 'collab',
                'carve_quota_mb': 64,
                'ai_privacy_mode': 'disabled',
            },
        )
    ).json()

    llm_calls: list[dict] = []

    async def fake_post(model, payload):
        llm_calls.append(payload)
        sys_txt = payload['messages'][0]['content']
        if '压缩器' in sys_txt:
            return {'choices': [{'message': {'role': 'assistant', 'content': '压缩摘要：已确认预算36万，保留华东区指标。'}}]}
        return {'choices': [{'message': {'role': 'assistant', 'content': '收到，已基于压缩摘要和近期对话继续推进。'}}]}

    monkeypatch.setattr(ask_ai_service, '_post_upstream', fake_post)

    # 1. Manual /compact on normal drawer
    sess = (
        await client.post('/api/v1/chat/sessions', headers=admin_h, json={'drawer_ids': [d_norm['id']]})
    ).json()
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            for idx in range(4):
                db.add(WebChatMessage(tenant_id=DEFAULT_TENANT_ID, session_id=uuid.UUID(sess['id']), role='user', content=f'第{idx + 1}轮问题 预算36万'))
                db.add(WebChatMessage(tenant_id=DEFAULT_TENANT_ID, session_id=uuid.UUID(sess['id']), role='assistant', content=f'第{idx + 1}轮答复 华东区异常'))
            await db.commit()

    cmp_resp = await client.post(
        f'/api/v1/chat/sessions/{sess["id"]}/compact',
        headers=admin_h,
        json={'focus': '保留36万预算'},
    )
    assert cmp_resp.status_code == 200, cmp_resp.text
    cmp_data = cmp_resp.json()
    assert cmp_data['compacted'] is True
    assert cmp_data['compacted_messages'] >= 2
    assert cmp_data['context_usage']['compacted_turns'] >= 1
    assert cmp_data['context_usage']['has_summary'] is True

    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            audit = await db.scalar(
                select(AuditLog).where(
                    AuditLog.action == 'web_chat.compact',
                    AuditLog.target_id == uuid.UUID(sess['id']),
                )
            )
            assert audit is not None

    # 2. Manual /compact on disabled drawer MUST NOT call cloud LLM (uses extractive local fallback!)
    calls_before_disabled = len(llm_calls)
    sess_dis = (
        await client.post('/api/v1/chat/sessions', headers=admin_h, json={'drawer_ids': [d_disabled['id']]})
    ).json()
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            for idx in range(4):
                db.add(WebChatMessage(tenant_id=DEFAULT_TENANT_ID, session_id=uuid.UUID(sess_dis['id']), role='user', content=f'机密问{idx}'))
                db.add(WebChatMessage(tenant_id=DEFAULT_TENANT_ID, session_id=uuid.UUID(sess_dis['id']), role='assistant', content=f'机密答{idx}'))
            await db.commit()
    cmp_dis = await client.post(
        f'/api/v1/chat/sessions/{sess_dis["id"]}/compact',
        headers=admin_h,
        json={'focus': ''},
    )
    assert cmp_dis.status_code == 200 and cmp_dis.json()['compacted'] is True
    assert len(llm_calls) == calls_before_disabled

    # 3. Auto-compaction when uncompacted messages reach threshold (long 200-turn style session)
    sess_long = (
        await client.post('/api/v1/chat/sessions', headers=admin_h, json={'drawer_ids': [d_norm['id']]})
    ).json()
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            for idx in range(10):  # 20 messages >= AUTO_COMPACT_UNCOMPACTED_MSGS (18)
                db.add(WebChatMessage(tenant_id=DEFAULT_TENANT_ID, session_id=uuid.UUID(sess_long['id']), role='user', content=f'长对话第{idx + 1}轮需求讨论'))
                db.add(WebChatMessage(tenant_id=DEFAULT_TENANT_ID, session_id=uuid.UUID(sess_long['id']), role='assistant', content=f'长对话第{idx + 1}轮方案记录'))
            await db.commit()

    auto_resp = await client.post(
        f'/api/v1/chat/sessions/{sess_long["id"]}/messages',
        headers=admin_h,
        json={'content': '继续总结前面讨论的重点'},
    )
    assert auto_resp.status_code == 200, auto_resp.text
    auto_data = auto_resp.json()
    assert auto_data['auto_compacted'] is True
    assert auto_data['context_usage']['compacted_turns'] >= 1
    assert auto_data['context_usage']['has_summary'] is True
