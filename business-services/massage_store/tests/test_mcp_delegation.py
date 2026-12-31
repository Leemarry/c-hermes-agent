"""4. MCP delegation triple-check: missing Web scope -> 403 + denied audit; granted -> success + dual-signature."""
from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import select

from app.models import AuditLog
from helpers import (
    auth, create_agent_token, create_delegation_grant, create_device, create_employee,
    create_store, ensure_module_enabled, grant_permissions, grant_store_member, login,
)


async def _call_mcp(client, token: str, name: str, arguments: dict):
    resp = await client.post(
        '/api/v1/mcp',
        headers=auth(token),
        json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}},
    )
    assert resp.status_code == 200, resp.text
    result = resp.json()['result']
    text = result['content'][0]['text']
    return result['isError'], text


@pytest.mark.asyncio
async def test_mcp_biz_ticket_create_requires_web_delegation_and_writes_dual_sign_audit(client, db_session_factory):
    await ensure_module_enabled(db_session_factory, True)
    admin_token, _ = await login(client, 'admin', 'Admin@123456')
    store = await create_store(client, admin_token, 'MCP 门店')
    device = await create_device(client, admin_token, store['id'], f'MCP-{uuid.uuid4().hex[:6]}')

    staff_token, staff_id = await create_employee(client, admin_token, 'staff_mcp')
    await grant_permissions(db_session_factory, staff_id, ['biz.massage_store.staff'])
    await grant_store_member(client, admin_token, store['drawer_id'], staff_id)
    raw_agent_token, agent_token_id = await create_agent_token(db_session_factory, staff_id)

    args = {'code': device['code'], 'title': 'MCP 代报修：腿部不按', 'description': '员工让 Agent 代提交'}

    # 1) No Web-confirmed `biz:massage_store:write` delegation -> denied on BOTH MCP and direct REST API.
    rest_denied = await client.post(
        '/api/v1/biz/massage_store/tickets',
        headers=auth(raw_agent_token),
        json={'device_id': device['id'], 'title': 'REST 绕过报修'},
    )
    assert rest_denied.status_code == 403, rest_denied.text
    is_error, text = await _call_mcp(client, raw_agent_token, 'massage_ticket_create', args)
    assert is_error is True and '403' in text, text
    async with db_session_factory() as db:
        denied = (await db.execute(
            select(AuditLog).where(
                AuditLog.action == 'mcp.biz.massage_store.massage_ticket_create',
                AuditLog.result == 'denied_delegation',
            )
        )).scalars().all()
        assert len(denied) == 1
        assert denied[0].actor_user_id == uuid.UUID(staff_id)
        assert denied[0].agent_token_id == uuid.UUID(agent_token_id)
        assert denied[0].detail_json.get('missing_scope') == 'biz:massage_store:write'

    # 2) Confirm the write delegation in DB (equivalent to Web 授权台勾选确认) -> succeeds.
    grant_id = await create_delegation_grant(
        db_session_factory, user_id=staff_id, token_id=agent_token_id,
        scope_key='biz:massage_store:write', confirmed=True,
    )
    is_error2, text2 = await _call_mcp(client, raw_agent_token, 'massage_ticket_create', args)
    assert is_error2 is False, text2
    payload = json.loads(text2)
    assert payload['status'] == 'open'
    ticket_id = uuid.UUID(payload['ticket']['id'])

    async with db_session_factory() as db:
        mcp_audit = await db.scalar(
            select(AuditLog).where(
                AuditLog.action == 'mcp.biz.massage_store.massage_ticket_create',
                AuditLog.result == 'success',
            )
        )
        assert mcp_audit is not None
        assert mcp_audit.actor_user_id == uuid.UUID(staff_id)
        assert mcp_audit.agent_token_id == uuid.UUID(agent_token_id)
        assert mcp_audit.delegation_grant_id == uuid.UUID(grant_id)

        biz_audit = await db.scalar(
            select(AuditLog).where(
                AuditLog.action == 'biz.massage_store.ticket_created',
                AuditLog.target_id == ticket_id,
            )
        )
        assert biz_audit is not None
        assert biz_audit.actor_user_id == uuid.UUID(staff_id)
        assert biz_audit.agent_token_id == uuid.UUID(agent_token_id)
        assert biz_audit.delegation_grant_id == uuid.UUID(grant_id)

    # 3) A grant not yet confirmed in Web (future timestamp) is rejected again.
    async with db_session_factory() as db:
        from app.models import AgentDelegationGrant
        grant = await db.scalar(select(AgentDelegationGrant).where(AgentDelegationGrant.id == uuid.UUID(grant_id)))
        assert grant is not None
        await db.delete(grant)
        await db.commit()
    await create_delegation_grant(
        db_session_factory, user_id=staff_id, token_id=agent_token_id,
        scope_key='biz:massage_store:write', confirmed=False,
    )
    is_error3, text3 = await _call_mcp(client, raw_agent_token, 'massage_ticket_create', args)
    assert is_error3 is True and '403' in text3, text3
