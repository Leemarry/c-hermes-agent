"""Minimal behavior locks for Round 1 (W1 / W4 / W7 / W8 / W10):
- W1: executor_kind / output_format / submit-deliverable / review approve & reject / auto-relay hook
      + Web ai-run without AgentDelegationGrant (Doc 26) + disabled privacy hard block + upstream 409
- W4: due-soon & overdue reminder worker idempotency per task/day
- W7: auto-seeded 2 generic flow templates, apply, save from goal, 6th rejected (max 5/space)
- W8: MCP collab_list_my_tasks / collab_get_task / collab_submit_deliverable / collab_report_task_progress
      with strict AgentDelegationGrant, drawer whitelist, personal-drawer exclusion & privacy gate
- W10: external-callback HMAC-SHA256 verification, tamper 403, replay 409
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.api.routes import collab as collab_routes
from app.core.config import get_settings
from app.core.tenant import DEFAULT_TENANT_ID, tenant_scope
from app.models.audit import AuditLog
from app.models.drawer import Drawer
from app.services.collab_due_reminder import run_due_collab_task_reminders


async def _login(client, username: str, password: str) -> dict[str, str]:
    resp = await client.post('/api/v1/auth/login', json={'username': username, 'password': password})
    assert resp.status_code == 200, resp.text
    return {'Authorization': f'Bearer {resp.json()["access_token"]}'}


def _sign_cb(*, secret: str, drawer_id: str, target_id: str, kind: str, action: str, exp: int) -> str:
    body = {'d': drawer_id, 't': target_id, 'k': kind, 'a': action, 'e': exp}
    raw = json.dumps(body, separators=(',', ':'), sort_keys=True).encode('utf-8')
    b64 = base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')
    sig = hmac.new(secret.encode('utf-8'), b64.encode('ascii'), hashlib.sha256).hexdigest()
    return f'{b64}.{sig}'


async def test_round1_w1_w4_w7_w8_w10_end_to_end(client, db_session_factory, monkeypatch):
    admin_headers = await _login(client, 'admin', 'Admin@123456')
    suffix = uuid.uuid4().hex[:6]

    create_drawer = await client.post(
        '/api/v1/drawers',
        headers=admin_headers,
        json={'name': f'第一轮闭环空间-{suffix}', 'drawer_type': 'collab', 'carve_quota_mb': 128},
    )
    assert create_drawer.status_code in (200, 201), create_drawer.text
    drawer_id = create_drawer.json()['id']

    # --- W7: Auto-seed 2 built-in generic templates + apply + save from goal + max 5 ---
    tpl_list = await client.get(f'/api/v1/drawers/{drawer_id}/collab/templates', headers=admin_headers)
    assert tpl_list.status_code == 200, tpl_list.text
    templates = tpl_list.json()
    assert len(templates) == 2
    assert {t['origin'] for t in templates} == {'builtin'}

    applied = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/templates/{templates[0]["id"]}/apply',
        headers=admin_headers,
        json={'title': f'模板目标-{suffix}', 'auto_relay_enabled': True},
    )
    assert applied.status_code == 201, applied.text
    graph = applied.json()
    goal_id = graph['goal']['id']
    assert graph['goal']['auto_relay_enabled'] is True
    assert len(graph['tasks']) >= 3
    assert len(graph['edges']) >= 1

    # Save goal as template (count becomes 3), then add 2 more (count 5), 6th rejected with 409
    saved_tpl = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/templates',
        headers=admin_headers,
        json={'name': f'复用模板-{suffix}', 'source_goal_id': goal_id},
    )
    assert saved_tpl.status_code == 201, saved_tpl.text
    assert saved_tpl.json()['origin'] == 'saved'
    for idx in range(2):
        r = await client.post(
            f'/api/v1/drawers/{drawer_id}/collab/templates',
            headers=admin_headers,
            json={'name': f'自定义模板-{idx}-{suffix}'},
        )
        assert r.status_code == 201, r.text
    sixth = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/templates',
        headers=admin_headers,
        json={'name': f'超限模板-{suffix}'},
    )
    assert sixth.status_code == 409

    # --- W1: Task execution, deliverable, review reject/approve, auto-relay & Doc 26 Web auth ---
    up_tasks = [t for t in graph['tasks'] if t['step_code'] in ('1a', '1b')]
    down_task = next(t for t in graph['tasks'] if t['step_code'] == '2')
    t1a, t1b = up_tasks[0], up_tasks[1]

    # Create a human-only task and verify ai-run rejects it with 422
    human_resp = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/tasks',
        headers=admin_headers,
        json={'title': '人工确认任务', 'executor_kind': 'human', 'output_format': 'txt'},
    )
    assert human_resp.status_code == 201, human_resp.text
    human_id = human_resp.json()['id']

    triggered_calls: list[dict] = []

    async def fake_trigger_harness(**kwargs):
        triggered_calls.append({'task_id': str(kwargs['task'].id), 'output_format': kwargs.get('output_format')})
        return {'run_id': f'run_{uuid.uuid4().hex[:12]}', 'status': 'queued'}

    monkeypatch.setattr(collab_routes, 'trigger_harness_task_run', fake_trigger_harness)

    # Human task blocked from ai-run
    bad_human_run = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{human_id}/ai-run',
        headers=admin_headers,
        json={},
    )
    assert bad_human_run.status_code == 422

    # Downstream task with unfinished upstream blocked with 409
    blocked_down = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{down_task["id"]}/ai-run',
        headers=admin_headers,
        json={},
    )
    assert blocked_down.status_code == 409

    # Web user runs ready AI tasks directly (Doc 26: zero AgentDelegationGrant needed)
    batch = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/ai-run-ready',
        headers=admin_headers,
    )
    assert batch.status_code == 200, batch.text
    assert len(batch.json()['started']) == 2

    # Submit deliverable for t1a -> waiting_approval -> reject requires note -> approve unlocks nothing yet (t1b pending)
    sub_a = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{t1a["id"]}/submit-deliverable',
        headers=admin_headers,
        json={'deliverable_note': '首版汇总完成', 'deliverable_link': 'https://example.com/report'},
    )
    assert sub_a.status_code == 200, sub_a.text
    assert sub_a.json()['status'] == 'waiting_approval'

    bad_reject = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{t1a["id"]}/review',
        headers=admin_headers,
        json={'action': 'reject', 'note': '   '},
    )
    assert bad_reject.status_code == 422

    rej = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{t1a["id"]}/review',
        headers=admin_headers,
        json={'action': 'reject', 'note': '请补充异常原因'},
    )
    assert rej.status_code == 200, rej.text
    assert rej.json()['task']['status'] == 'in_progress'
    assert rej.json()['task']['review_note'] == '请补充异常原因'

    # Resubmit both t1a & t1b and approve -> unlocks down_task & triggers auto-relay!
    await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{t1a["id"]}/submit-deliverable',
        headers=admin_headers,
        json={'deliverable_note': '已补充异常原因'},
    )
    await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{t1b["id"]}/submit-deliverable',
        headers=admin_headers,
        json={'deliverable_note': '风险项清单完成'},
    )
    app_a = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{t1a["id"]}/review',
        headers=admin_headers,
        json={'action': 'approve'},
    )
    assert app_a.status_code == 200, app_a.text
    assert app_a.json()['auto_triggered_run_ids'] == []

    app_b = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{t1b["id"]}/review',
        headers=admin_headers,
        json={'action': 'approve'},
    )
    assert app_b.status_code == 200, app_b.text
    assert down_task['id'] in app_b.json()['unblocked_task_ids']
    assert len(app_b.json()['auto_triggered_run_ids']) == 1

    # --- W4: Due/overdue reminder idempotency ---
    past_due = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    upd_due = await client.patch(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{human_id}',
        headers=admin_headers,
        json={'due_at': past_due},
    )
    assert upd_due.status_code == 200, upd_due.text
    with tenant_scope(DEFAULT_TENANT_ID):
        async with db_session_factory() as db:
            first_sent = await run_due_collab_task_reminders(db, now=datetime.now(timezone.utc))
            await db.commit()
        async with db_session_factory() as db:
            second_sent = await run_due_collab_task_reminders(db, now=datetime.now(timezone.utc))
            await db.commit()
    assert first_sent >= 1
    assert second_sent == 0

    # --- W8: MCP connector (collab:task:read & collab:task:deliver with strict delegation) ---
    tok_resp = await client.post(
        '/api/v1/agents/tokens',
        headers=admin_headers,
        json={'name': f'mcp-collab-{suffix}', 'agent_type': 'custom', 'token_kind': 'user_agent'},
    )
    assert tok_resp.status_code in (200, 201), tok_resp.text
    token_id = tok_resp.json()['id']
    raw_agent_token = tok_resp.json()['raw_token']
    agent_headers = {'Authorization': f'Bearer {raw_agent_token}'}

    async def mcp_call(tool_name: str, arguments: dict):
        return await client.post(
            '/api/v1/mcp',
            headers=agent_headers,
            json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': tool_name, 'arguments': arguments}},
        )

    # Without delegation grant -> denied (isError=True)
    denied_res = await mcp_call('collab_list_my_tasks', {'drawer_id': drawer_id})
    assert denied_res.status_code == 200
    assert denied_res.json()['result']['isError'] is True

    # Grant collab:task:read + collab:task:deliver scoped ONLY to this drawer
    grant_resp = await client.put(
        f'/api/v1/agents/tokens/{token_id}/delegations',
        headers=admin_headers,
        json={
            'confirmed_in_web': True,
            'grants': [
                {'scope_key': 'collab:task:read', 'is_enabled': True, 'constraint_json': {'drawer_ids': [drawer_id]}},
                {'scope_key': 'collab:task:deliver', 'is_enabled': True, 'constraint_json': {'drawer_ids': [drawer_id]}},
            ],
        },
    )
    assert grant_resp.status_code == 200, grant_resp.text

    listed = await mcp_call('collab_list_my_tasks', {'drawer_id': drawer_id})
    assert listed.json()['result']['isError'] is False
    listed_data = json.loads(listed.json()['result']['content'][0]['text'])
    assert listed_data['total'] >= 1

    got = await mcp_call('collab_get_task', {'task_id': human_id})
    assert got.json()['result']['isError'] is False

    prog = await mcp_call('collab_report_task_progress', {'task_id': human_id, 'progress_note': '外部工作台已完成初稿'})
    assert prog.json()['result']['isError'] is False

    deliv = await mcp_call(
        'collab_submit_deliverable',
        {
            'task_id': human_id,
            'note': '外部 MCP 提交的 TXT 成品',
            'filename': 'mcp-deliverable.txt',
            'text_content': '这是外部工作台提交的轻量成品正文。',
        },
    )
    assert deliv.json()['result']['isError'] is False
    deliv_data = json.loads(deliv.json()['result']['content'][0]['text'])
    assert deliv_data['status'] == 'waiting_approval'
    assert deliv_data['deliverable_asset_id'] is not None
    assert deliv_data['origin_id'] is not None

    # --- W10: External callback HMAC verification, tamper 403, replay 409 ---
    prop = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/proposals',
        headers=admin_headers,
        json={
            'goal_id': goal_id,
            'idempotency_key': f'ext-cb-prop-{suffix}',
            'summary': '外部回调测试提案',
            'changes_json': [{'op': 'create_task', 'after': {'title': '外部确认新增任务'}}],
        },
    )
    assert prop.status_code in (200, 201), prop.text
    prop_id = prop.json()['id']

    secret = 'unit-test-ext-callback-secret'
    monkeypatch.setattr(get_settings(), 'collab_external_callback_secret', secret)
    svc_headers = {**admin_headers, 'X-Service-Token': get_settings().internal_service_token}
    valid_tok = _sign_cb(
        secret=secret, drawer_id=drawer_id, target_id=prop_id,
        kind='proposal_card', action='approve', exp=int(time.time()) + 300,
    )
    bad_tok = valid_tok[:-1] + ('0' if valid_tok[-1] != '0' else '1')
    tamper = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/external-callback',
        headers=svc_headers,
        json={'callback_token': bad_tok, 'channel': 'feishu'},
    )
    assert tamper.status_code == 403

    ok_cb = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/external-callback',
        headers=svc_headers,
        json={'callback_token': valid_tok, 'channel': 'feishu'},
    )
    assert ok_cb.status_code == 200, ok_cb.text
    assert ok_cb.json()['applied'] is True

    replay = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/external-callback',
        headers=svc_headers,
        json={'callback_token': valid_tok, 'channel': 'feishu'},
    )
    assert replay.status_code == 409

    # Disabled privacy drawer blocks W1 ai-run immediately with 403
    with tenant_scope(DEFAULT_TENANT_ID):
        async with db_session_factory() as db:
            d = await db.scalar(select(Drawer).where(Drawer.id == uuid.UUID(drawer_id)))
            d.ai_privacy_mode = 'disabled'
            await db.commit()

    priv_blocked = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{down_task["id"]}/ai-run',
        headers=admin_headers,
        json={},
    )
    assert priv_blocked.status_code == 403

    with tenant_scope(DEFAULT_TENANT_ID):
        async with db_session_factory() as db:
            audits = (
                await db.execute(select(AuditLog.action).where(AuditLog.drawer_id == uuid.UUID(drawer_id)))
            ).scalars().all()
            assert 'collab.template.apply' in audits
            assert 'collab.task.review_approve' in audits
            assert 'mcp.collab.submit_deliverable' in audits
            assert 'collab.external_callback' in audits
