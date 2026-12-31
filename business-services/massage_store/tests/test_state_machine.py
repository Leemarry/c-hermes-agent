"""2. Repair ticket state machine and device status linkage."""
from __future__ import annotations

import uuid

import pytest

from helpers import auth, create_device, create_store, ensure_module_enabled, login


@pytest.mark.asyncio
async def test_ticket_state_machine_and_device_status_linkage(client, db_session_factory):
    await ensure_module_enabled(db_session_factory, True)
    admin_token, _ = await login(client, 'admin', 'Admin@123456')
    store = await create_store(client, admin_token, '状态机门店')
    device = await create_device(client, admin_token, store['id'], f'SM-{uuid.uuid4().hex[:6]}')
    code = device['code']

    async def device_status() -> str:
        resp = await client.get(f'/api/v1/biz/massage_store/devices/by-code/{code}', headers=auth(admin_token))
        assert resp.status_code == 200, resp.text
        return resp.json()['device']['status']

    assert await device_status() == 'normal'
    created = await client.post(
        '/api/v1/biz/massage_store/tickets',
        headers=auth(admin_token),
        json={'device_id': device['id'], 'title': '腿部不按', 'description': '3 号机腿部滚轮不转'},
    )
    assert created.status_code == 201, created.text
    ticket = created.json()
    tid = ticket['id']
    assert ticket['status'] == 'open'
    assert await device_status() == 'fault'

    # Illegal jumps are rejected with 409.
    assert (await client.post(f'/api/v1/biz/massage_store/tickets/{tid}/resolve', headers=auth(admin_token), json={'resolution': '直接修'})).status_code == 409
    assert (await client.post(f'/api/v1/biz/massage_store/tickets/{tid}/close', headers=auth(admin_token))).status_code == 409
    assert (await client.post(f'/api/v1/biz/massage_store/tickets/{tid}/assign', headers=auth(admin_token), json={})).status_code == 200
    assigned = (await client.get(f'/api/v1/biz/massage_store/tickets?device_id={device["id"]}', headers=auth(admin_token))).json()[0]
    assert assigned['status'] == 'assigned' and assigned['assignee_user_id']
    assert await device_status() == 'repairing'
    assert (await client.post(f'/api/v1/biz/massage_store/tickets/{tid}/assign', headers=auth(admin_token), json={})).status_code == 409
    assert (await client.post(f'/api/v1/biz/massage_store/tickets/{tid}/close', headers=auth(admin_token))).status_code == 409

    resolved = await client.post(
        f'/api/v1/biz/massage_store/tickets/{tid}/resolve',
        headers=auth(admin_token),
        json={'resolution': '更换腿部电机线'},
    )
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()['status'] == 'resolved'
    assert await device_status() == 'normal'
    assert (await client.post(f'/api/v1/biz/massage_store/tickets/{tid}/resolve', headers=auth(admin_token), json={'resolution': '重复'})).status_code == 409

    closed = await client.post(f'/api/v1/biz/massage_store/tickets/{tid}/close', headers=auth(admin_token))
    assert closed.status_code == 200, closed.text
    assert closed.json()['status'] == 'closed' and closed.json()['closed_at']
    assert await device_status() == 'normal'

    # Two open tickets on the same device: device returns to normal only after all are resolved.
    t1 = (await client.post('/api/v1/biz/massage_store/tickets', headers=auth(admin_token), json={'device_id': device['id'], 'title': '问题一'})).json()
    t2 = (await client.post('/api/v1/biz/massage_store/tickets', headers=auth(admin_token), json={'device_id': device['id'], 'title': '问题二'})).json()
    await client.post(f'/api/v1/biz/massage_store/tickets/{t1["id"]}/assign', headers=auth(admin_token), json={})
    await client.post(f'/api/v1/biz/massage_store/tickets/{t2["id"]}/assign', headers=auth(admin_token), json={})
    await client.post(f'/api/v1/biz/massage_store/tickets/{t1["id"]}/resolve', headers=auth(admin_token), json={'resolution': '修好一'})
    assert await device_status() == 'repairing'
    await client.post(f'/api/v1/biz/massage_store/tickets/{t2["id"]}/resolve', headers=auth(admin_token), json={'resolution': '修好二'})
    assert await device_status() == 'normal'
