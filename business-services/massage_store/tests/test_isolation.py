"""1. Cross-store and cross-tenant isolation (Fail-Closed) + immediate revocation."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models import Tenant
from helpers import (
    auth, create_device, create_employee, create_store, ensure_module_enabled,
    grant_permissions, grant_store_member, login,
)


@pytest.mark.asyncio
async def test_cross_store_and_cross_tenant_isolation_and_immediate_revocation(client, db_session_factory):
    await ensure_module_enabled(db_session_factory, True)
    admin_token, _ = await login(client, 'admin', 'Admin@123456')
    store_a = await create_store(client, admin_token, 'A 店')
    store_b = await create_store(client, admin_token, 'B 店')
    device_a = await create_device(client, admin_token, store_a['id'], f'A-{uuid.uuid4().hex[:6]}')
    device_b = await create_device(client, admin_token, store_b['id'], f'B-{uuid.uuid4().hex[:6]}')

    # A ticket in B store created by admin.
    ticket_b = await client.post(
        '/api/v1/biz/massage_store/tickets',
        headers=auth(admin_token),
        json={'device_id': device_b['id'], 'title': 'B 店故障'},
    )
    assert ticket_b.status_code == 201, ticket_b.text

    staff_token, staff_id = await create_employee(client, admin_token, 'staff_a')
    await grant_permissions(db_session_factory, staff_id, ['biz.massage_store.staff'])
    grant_id = await grant_store_member(client, admin_token, store_a['drawer_id'], staff_id)

    # Staff sees only store A's devices.
    resp = await client.get('/api/v1/biz/massage_store/devices', headers=auth(staff_token))
    assert resp.status_code == 200, resp.text
    assert [item['id'] for item in resp.json()] == [device_a['id']]
    # Direct access to store B device/code is rejected.
    resp_by_code = await client.get(f"/api/v1/biz/massage_store/devices/by-code/{device_b['code']}", headers=auth(staff_token))
    assert resp_by_code.status_code == 403
    resp_b_filter = await client.get(f"/api/v1/biz/massage_store/devices?store_id={store_b['id']}", headers=auth(staff_token))
    assert resp_b_filter.status_code == 200 and resp_b_filter.json() == []
    # Tickets and inspections of store B are invisible / rejected.
    tickets = await client.get(f"/api/v1/biz/massage_store/tickets?store_id={store_b['id']}", headers=auth(staff_token))
    assert tickets.status_code == 200 and tickets.json() == []
    inspections = await client.get(f"/api/v1/biz/massage_store/inspections?store_id={store_b['id']}", headers=auth(staff_token))
    assert inspections.status_code == 200 and inspections.json() == []
    assert (await client.post(
        '/api/v1/biz/massage_store/tickets', headers=auth(staff_token),
        json={'device_id': device_a['id'], 'title': '伪造照片', 'photo_asset_ids': [str(uuid.uuid4())]},
    )).status_code == 400
    assert (await client.post(
        '/api/v1/biz/massage_store/tickets', headers=auth(staff_token),
        json={'device_id': device_b['id'], 'title': '越权报修'},
    )).status_code == 403
    assert (await client.post(
        '/api/v1/biz/massage_store/inspections', headers=auth(staff_token),
        json={'store_id': store_b['id'], 'kind': 'open', 'items': [{'key': 'door_lock', 'passed': True}]},
    )).status_code == 403

    # Cross-tenant: a store/device in another tenant never appears and by-code is 404.
    async with db_session_factory() as db:
        other_tenant = Tenant(slug=f'other-{uuid.uuid4().hex[:6]}', name='其他企业')
        db.add(other_tenant)
        await db.commit()
        other_tenant_id = other_tenant.id
    from biz.massage_store.backend.models import MassageDevice, MassageStore
    async with db_session_factory() as db:
        other_store = MassageStore(tenant_id=other_tenant_id, name='其他租户门店', drawer_id=uuid.uuid4())
        db.add(other_store)
        await db.flush()
        cross_code = f'X-{uuid.uuid4().hex[:6]}'
        db.add(MassageDevice(tenant_id=other_tenant_id, store_id=other_store.id, code=cross_code, model='X'))
        await db.commit()
    cross_resp = await client.get(f'/api/v1/biz/massage_store/devices/by-code/{cross_code}', headers=auth(admin_token))
    assert cross_resp.status_code == 404
    admin_devices = (await client.get('/api/v1/biz/massage_store/devices', headers=auth(admin_token))).json()
    assert cross_code not in {item['code'] for item in admin_devices}

    # Revoking the drawer grant takes effect immediately (millisecond-level ACL version bump).
    kick = await client.delete(
        f"/api/v1/drawers/{store_a['drawer_id']}/grants/{grant_id}", headers=auth(admin_token),
    )
    assert kick.status_code == 204, kick.text
    after_devices = await client.get('/api/v1/biz/massage_store/devices', headers=auth(staff_token))
    assert after_devices.status_code == 200 and after_devices.json() == []
    assert (await client.get(f"/api/v1/biz/massage_store/devices/by-code/{device_a['code']}", headers=auth(staff_token))).status_code == 403
    assert (await client.post(
        '/api/v1/biz/massage_store/tickets', headers=auth(staff_token),
        json={'device_id': device_a['id'], 'title': '撤权后报修'},
    )).status_code == 403
    async with db_session_factory() as db:
        from app.models import DrawerGrant
        remaining = (await db.execute(select(DrawerGrant).where(DrawerGrant.id == uuid.UUID(grant_id)))).scalar_one_or_none()
        assert remaining is None
