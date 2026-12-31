"""3. AI triage safety boundary: ACL-scoped retrieval and graceful degradation."""
from __future__ import annotations

import uuid

import pytest

from helpers import (
    auth, create_device, create_employee, create_store, ensure_module_enabled,
    grant_permissions, grant_store_member, login,
)


@pytest.mark.asyncio
async def test_ai_triage_only_searches_permitted_drawers_and_degrades(client, db_session_factory, monkeypatch):
    await ensure_module_enabled(db_session_factory, True)
    admin_token, _ = await login(client, 'admin', 'Admin@123456')
    store_a = await create_store(client, admin_token, 'AI A 店')
    store_b = await create_store(client, admin_token, 'AI B 店')
    device_a = await create_device(client, admin_token, store_a['id'], f'AI-{uuid.uuid4().hex[:6]}')

    staff_token, staff_id = await create_employee(client, admin_token, 'staff_ai')
    await grant_permissions(db_session_factory, staff_id, ['biz.massage_store.staff'])
    await grant_store_member(client, admin_token, store_a['drawer_id'], staff_id)

    captured: list[dict] = []

    async def fake_answer_once(db, *, user, acl, prompt, **kwargs):
        captured.append({'acl': set(acl.keys()), 'prompt': prompt})
        return {'content': '先检查电源线与腿部电机插头，再重启自检。', 'status': 'ok'}

    monkeypatch.setattr('biz.massage_store.backend.service.answer_once', fake_answer_once)
    resp = await client.post(
        '/api/v1/biz/massage_store/tickets',
        headers=auth(staff_token),
        json={'device_id': device_a['id'], 'title': '腿部不按', 'description': '开机后腿部无动作'},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body['status'] == 'open' and '电源线' in body['ai_suggestion']
    assert len(captured) == 1
    acl_ids = {str(item) for item in captured[0]['acl']}
    assert store_a['drawer_id'] in acl_ids
    assert store_b['drawer_id'] not in acl_ids
    assert device_a['code'] in captured[0]['prompt']

    # Graceful degradation: model failure must not block ticket creation.
    async def broken_answer_once(*args, **kwargs):
        raise RuntimeError('no text_llm model configured')

    monkeypatch.setattr('biz.massage_store.backend.service.answer_once', broken_answer_once)
    resp2 = await client.post(
        '/api/v1/biz/massage_store/tickets',
        headers=auth(staff_token),
        json={'device_id': device_a['id'], 'title': '电源灯不亮'},
    )
    assert resp2.status_code == 201, resp2.text
    body2 = resp2.json()
    assert body2['status'] == 'open'
    assert body2['ai_suggestion'] and 'AI 排查暂时不可用' in body2['ai_suggestion']
    tickets = await client.get(f'/api/v1/biz/massage_store/tickets?device_id={device_a["id"]}', headers=auth(staff_token))
    assert tickets.status_code == 200 and len(tickets.json()) == 2
