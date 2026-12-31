"""Module F acceptance tests: white-box workstation 5 sections, memory privacy and secret-free payloads."""
import json
import uuid

import pytest
from sqlalchemy import select

from app.models.audit import AuditLog
from test_phase1_invariants import auth_headers, login_user


async def _make_user(client, admin_tok, username, role='employee'):
    resp = await client.post('/api/v1/org/users', headers=auth_headers(admin_tok), json={
        'username': username, 'email': f'{username}@company.local', 'password': 'Password123!',
        'display_name': username.title(), 'global_role': role, 'quota_limit_gb': 10,
    })
    assert resp.status_code == 201, resp.text
    tok, user = await login_user(client, username, 'Password123!')
    return tok, user


async def _create_agent(client, token, drawer_ids=None, name='工位助手'):
    resp = await client.post('/api/v1/agents/hub/wizard', headers=auth_headers(token), json={
        'name': name, 'mount_scope': 'user_personal_hosted', 'persona_name': name,
        'role_preset': 'custom', 'system_prompt': '严谨的合同审查助手',
        'bound_skill_ids_json': ['kb.search', 'contract_check'],
        'default_drawer_ids_json': drawer_ids or [], 'delegation_grants': [], 'confirmed_in_web': False,
    })
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _personal_drawer(client, tok):
    data = (await client.get('/api/v1/drawers', headers=auth_headers(tok))).json()
    return next(d for d in data['accessible'] if d['drawer_type'] == 'personal')


@pytest.mark.asyncio
async def test_workstation_memories_privacy_and_forget_audit(client, db_session_factory, monkeypatch):
    from unittest.mock import AsyncMock
    notes = []
    async def workspace(mount, action, value):
        if action == 'add':
            notes.append({'id': uuid.uuid4().hex, 'text': value, 'target': 'memory'})
        if action == 'forget':
            notes[:] = [row for row in notes if row['id'] != value]
        return {'memory': list(notes), 'skills': ['brief']}
    monkeypatch.setattr('app.api.routes.workstation.plugin_workspace', workspace)
    monkeypatch.setattr('app.api.routes.workstation.plugin_features', AsyncMock(return_value={'memory_write': True}))
    admin_tok, admin = await login_user(client, 'admin', 'Admin@123456')
    alice_tok, alice = await _make_user(client, admin_tok, 'ws_alice')
    alice_drawer = await _personal_drawer(client, alice_tok)
    agent = await _create_agent(client, alice_tok, [alice_drawer['id']])
    mount_id = agent['mount_id']

    add1 = await client.post(f'/api/v1/agents-hub/{mount_id}/workstation/memories', headers=auth_headers(alice_tok), json={'text': '我偏好简洁的三点式汇报'})
    assert add1.status_code == 201, add1.text
    note1 = add1.json()['note']['id']
    add2 = await client.post(f'/api/v1/agents-hub/{mount_id}/workstation/memories', headers=auth_headers(alice_tok), json={'text': '合同里必须标出违约金比例'})
    assert add2.status_code == 201
    note2 = add2.json()['note']['id']

    owner_view = await client.get(f'/api/v1/agents-hub/{mount_id}/workstation', headers=auth_headers(alice_tok))
    assert owner_view.status_code == 200, owner_view.text
    data = owner_view.json()
    for block in ('identity', 'skills', 'schedules', 'memories', 'duty_logs'):
        assert block in data
    assert data['memories']['restricted'] is False
    assert {x['id'] for x in data['memories']['items']} == {note1, note2}
    assert data['memories']['external_memory_status'] == 'connected'
    assert data['identity']['mount_id'] == mount_id
    assert {s['id'] for s in data['skills']} >= {'kb.search', 'contract_check'}
    assert any(s['source'] == 'builtin' for s in data['skills'])

    # Secret-free payload: no api_key / token / app_secret / password_hash anywhere
    dumped = json.dumps(data, ensure_ascii=False).lower()
    for forbidden in ('api_key', 'token', 'app_secret', 'password_hash'):
        assert forbidden not in dumped, f'forbidden substring {forbidden} leaked in workstation payload'

    # Non-owner (even super_admin) sees restricted memories and cannot add/forget
    admin_view = await client.get(f'/api/v1/agents-hub/{mount_id}/workstation', headers=auth_headers(admin_tok))
    assert admin_view.status_code == 200, admin_view.text
    admin_data = admin_view.json()
    assert admin_data['memories']['restricted'] is True and admin_data['memories']['items'] == []
    assert '我偏好简洁的三点式汇报' not in json.dumps(admin_data, ensure_ascii=False)
    # alice personal drawer is invisible to admin => must not appear in authorized_drawers
    assert all(d['id'] != alice_drawer['id'] for d in admin_data['identity']['authorized_drawers'])
    denied_add = await client.post(f'/api/v1/agents-hub/{mount_id}/workstation/memories', headers=auth_headers(admin_tok), json={'text': '越权写入'})
    assert denied_add.status_code == 403
    denied_del = await client.delete(f'/api/v1/agents-hub/{mount_id}/workstation/memories/{note1}', headers=auth_headers(admin_tok))
    assert denied_del.status_code == 403

    # Cross-tenant / unknown mount -> 404
    bogus = await client.get(f'/api/v1/agents-hub/{uuid.uuid4()}/workstation', headers=auth_headers(alice_tok))
    assert bogus.status_code == 404

    # Precise forget + audit
    forgot = await client.delete(f'/api/v1/agents-hub/{mount_id}/workstation/memories/{note1}', headers=auth_headers(alice_tok))
    assert forgot.status_code == 200, forgot.text
    remaining = forgot.json()['items']
    assert [x['id'] for x in remaining] == [note2]
    async with db_session_factory() as db:
        logs = (await db.execute(select(AuditLog).where(
            AuditLog.action == 'workstation.memory_forget',
            AuditLog.target_id == uuid.UUID(mount_id),
        ))).scalars().all()
        assert len(logs) == 1
        assert (logs[0].detail_json or {}).get('note_id') == note1

    # Skills update by owner only
    upd = await client.put(f'/api/v1/agents-hub/{mount_id}/workstation/skills', headers=auth_headers(alice_tok), json={'skill_ids': ['kb.search', 'wiki.cite']})
    assert upd.status_code == 200, upd.text
    assert [s['id'] for s in upd.json()['skills']] == ['kb.search', 'wiki.cite']
    assert (await client.put(f'/api/v1/agents-hub/{mount_id}/workstation/skills', headers=auth_headers(admin_tok), json={'skill_ids': ['kb.search']})).status_code == 403


async def test_plugin_state_is_owner_only(client, monkeypatch):
    from unittest.mock import AsyncMock
    admin, _ = await login_user(client, 'admin', 'Admin@123456')
    web, _ = await _make_user(client, admin, 'owner_only')
    agent = await _create_agent(client, web)
    url = f"/api/v1/agents-hub/{agent['mount_id']}/workstation/hermes"
    upstream = AsyncMock(return_value={'memory': [], 'skills': ['report']})
    monkeypatch.setattr('app.api.routes.workstation.plugin_workspace', upstream)
    assert (await client.post(url, headers=auth_headers(admin), json={'action':'list'})).status_code == 403
    assert (await client.post(url, headers=auth_headers(web), json={'action':'shell'})).status_code == 422
    assert (await client.post(url, headers=auth_headers(web), json={'action':'list'})).json()['skills'] == ['report']
    upstream.assert_awaited_once()
