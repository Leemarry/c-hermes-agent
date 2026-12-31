"""PostgreSQL integration tests for Lane A collab goals, DAG, proposals, space chat, ACL & audit.

Requires DATABASE_URL pointing to a dedicated *_test / *-test PostgreSQL database (enforced by conftest.py).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.audit import AuditLog, EventDelivery
from app.models.collab import CollabTask, PlanChangeProposal
from app.models.drawer import DrawerGrant
from test_phase1_invariants import auth_headers, login_user


@pytest.mark.asyncio
async def test_collab_full_lifecycle_dag_unlock_proposal_and_space_chat(client, db_session_factory):
    # Login as owner (zhangsan) and collaborator (lisi)
    owner_tok, owner_user = await login_user(client, 'zhangsan', 'User@123456')
    owner_h = auth_headers(owner_tok)
    collab_tok, collab_user = await login_user(client, 'lisi', 'User@123456')
    collab_h = auth_headers(collab_tok)

    # 1. Personal drawer must be rejected for both collab goals and space chat
    drawers_resp = await client.get('/api/v1/drawers', headers=owner_h)
    assert drawers_resp.status_code == 200
    personal = next(d for d in drawers_resp.json()['accessible'] if d['drawer_type'] == 'personal')
    assert (await client.get(f"/api/v1/drawers/{personal['id']}/collab/goals", headers=owner_h)).status_code == 403
    assert (await client.get(f"/api/v1/drawers/{personal['id']}/chat/messages", headers=owner_h)).status_code == 403

    # 2. Create a collab drawer with lisi as editor
    create_drw = await client.post(
        '/api/v1/drawers',
        headers=owner_h,
        json={
            'name': '协作任务验证空间',
            'drawer_type': 'collab',
            'carve_quota_mb': 1024,
            'initial_member_ids': [collab_user['id']],
            'initial_member_role': 'editor',
        },
    )
    assert create_drw.status_code == 201
    drawer_id = create_drw.json()['id']

    # 3. Create Goal & Tasks A -> B
    g_resp = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals',
        headers=owner_h,
        json={'title': 'Q1 产品上线', 'description': '跨团队协作目标'},
    )
    assert g_resp.status_code == 201
    goal_id = g_resp.json()['id']

    t_a = (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/tasks',
        headers=owner_h,
        json={'title': '任务A：准备资料', 'assignee_user_id': owner_user['id'], 'status': 'todo'},
    )).json()
    t_b = (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/tasks',
        headers=owner_h,
        json={'title': '任务B：评审发布', 'assignee_user_id': collab_user['id'], 'status': 'blocked'},
    )).json()

    # Add edge A -> B, reject cycle B -> A
    e_ok = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/edges',
        headers=owner_h,
        json={'from_task_id': t_a['id'], 'to_task_id': t_b['id']},
    )
    assert e_ok.status_code == 201
    e_cyc = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/edges',
        headers=owner_h,
        json={'from_task_id': t_b['id'], 'to_task_id': t_a['id']},
    )
    assert e_cyc.status_code == 400

    # 4. Complete A twice -> unlocks B once (idempotent collab.task.unblocked)
    p1 = await client.patch(
        f"/api/v1/drawers/{drawer_id}/collab/tasks/{t_a['id']}",
        headers=owner_h,
        json={'status': 'done', 'expected_version': t_a['version']},
    )
    assert p1.status_code == 200
    # Optimistic lock conflict test with stale version
    p_stale = await client.patch(
        f"/api/v1/drawers/{drawer_id}/collab/tasks/{t_a['id']}",
        headers=owner_h,
        json={'status': 'done', 'expected_version': t_a['version']},
    )
    assert p_stale.status_code == 409
    # Second valid update with status='done' must remain idempotent for unblock event
    p2 = await client.patch(
        f"/api/v1/drawers/{drawer_id}/collab/tasks/{t_a['id']}",
        headers=owner_h,
        json={'status': 'done', 'expected_version': p1.json()['version']},
    )
    assert p2.status_code == 200

    async with db_session_factory() as db:
        b_row = await db.scalar(select(CollabTask).where(CollabTask.id == uuid.UUID(t_b['id'])))
        assert b_row is not None and b_row.status == 'todo'
        unblock_rows = (await db.execute(
            select(EventDelivery).where(EventDelivery.event_type == 'collab.task.unblocked')
        )).scalars().all()
        assert len(unblock_rows) == 1
        assert unblock_rows[0].payload_json['idempotency_key'] == f"unblock:{t_b['id']}:{t_a['id']}"

    # 5. Proposal: idempotency, expired 409, and valid agent-drafted approval with dual-signed audit
    ag_resp = await client.post(
        '/api/v1/agents/tokens',
        headers=owner_h,
        json={'name': 'collab-bot', 'agent_type': 'hermes'},
    )
    assert ag_resp.status_code == 201
    ag_token = ag_resp.json()['raw_token']
    ag_id = ag_resp.json()['id']
    ag_h = auth_headers(ag_token)

    # Without delegation grant, agent must be denied (403)
    denied_prop = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/proposals',
        headers=ag_h,
        json={
            'goal_id': goal_id,
            'idempotency_key': 'prop-denied',
            'summary': '未授权提案',
            'changes_json': [{'op': 'create_task', 'after': {'title': '非法任务'}}],
        },
    )
    assert denied_prop.status_code == 403

    # Confirm collab:propose grant in Web
    grant_resp = await client.put(
        f'/api/v1/agents/tokens/{ag_id}/delegations',
        headers=owner_h,
        json={
            'confirmed_in_web': True,
            'grants': [
                {'scope_key': 'collab:propose', 'is_enabled': True, 'constraint_json': {'drawer_ids': [drawer_id]}},
            ],
        },
    )
    assert grant_resp.status_code == 200

    # Expired proposal -> decide returns 409 and marks status='expired'
    exp_prop = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/proposals',
        headers=ag_h,
        json={
            'goal_id': goal_id,
            'idempotency_key': 'prop-expired-1',
            'summary': '即将过期提案',
            'changes_json': [{'op': 'create_task', 'after': {'title': '不应生效任务'}}],
            'expires_at': (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat(),
        },
    )
    assert exp_prop.status_code == 201
    exp_id = exp_prop.json()['id']
    dec_exp = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/proposals/{exp_id}/decide',
        headers=owner_h,
        json={'action': 'approve'},
    )
    assert dec_exp.status_code == 409
    async with db_session_factory() as db:
        row = await db.scalar(select(PlanChangeProposal).where(PlanChangeProposal.id == uuid.UUID(exp_id)))
        assert row is not None and row.status == 'expired'

    # Idempotent proposal create + Agent self-approve blocked + Human approve dual-signed audit
    p_create_1 = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/proposals',
        headers=ag_h,
        json={
            'goal_id': goal_id,
            'idempotency_key': 'prop-valid-1',
            'summary': '新增任务C并连边 B->C',
            'changes_json': [
                {'op': 'create_task', 'task_id': 'tmp_c', 'after': {'title': '任务C：复盘归档'}},
                {'op': 'add_edge', 'after': {'from_task_id': t_b['id'], 'to_task_id': 'tmp_c'}},
            ],
            'expires_at': (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(),
        },
    )
    assert p_create_1.status_code == 201
    p_create_2 = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/proposals',
        headers=ag_h,
        json={
            'goal_id': goal_id,
            'idempotency_key': 'prop-valid-1',
            'summary': '重复调用',
            'changes_json': [{'op': 'create_task', 'after': {'title': '任务C：复盘归档'}}],
        },
    )
    assert p_create_2.status_code == 200
    assert p_create_2.json()['id'] == p_create_1.json()['id']

    prop_id = p_create_1.json()['id']
    # Agent cannot self-approve
    assert (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/proposals/{prop_id}/decide',
        headers=ag_h,
        json={'action': 'approve'},
    )).status_code == 403

    # Human approves
    dec_ok = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/proposals/{prop_id}/decide',
        headers=owner_h,
        json={'action': 'approve'},
    )
    assert dec_ok.status_code == 200
    assert dec_ok.json()['status'] == 'approved'

    # Graph now has 3 tasks and 2 edges
    graph = (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/graph', headers=collab_h)).json()
    assert len(graph['tasks']) == 3
    assert len(graph['edges']) == 2

    async with db_session_factory() as db:
        approve_audit = await db.scalar(
            select(AuditLog).where(
                AuditLog.action == 'collab.proposal.approve',
                AuditLog.target_id == uuid.UUID(prop_id),
            )
        )
        assert approve_audit is not None
        assert approve_audit.actor_user_id == uuid.UUID(owner_user['id'])
        assert approve_audit.agent_token_id == uuid.UUID(ag_id)
        assert approve_audit.delegation_grant_id is not None

    # 6. SpaceChat post + list + immediate 403 after kicking collaborator
    chat_post = await client.post(
        f'/api/v1/drawers/{drawer_id}/chat/messages',
        headers=collab_h,
        json={'msg_type': 'text', 'content_text': '@助手 总结当前进度', 'mentions_assistant': True},
    )
    assert chat_post.status_code == 201
    assert chat_post.json()['msg_type'] == 'ai_command'

    chat_list = await client.get(f'/api/v1/drawers/{drawer_id}/chat/messages', headers=collab_h)
    assert chat_list.status_code == 200
    assert len(chat_list.json()['messages']) == 1

    # Kick lisi from drawer -> next request fails immediately with 403
    async with db_session_factory() as db:
        grant_row = await db.scalar(
            select(DrawerGrant).where(
                DrawerGrant.drawer_id == uuid.UUID(drawer_id),
                DrawerGrant.subject_id == uuid.UUID(collab_user['id']),
            )
        )
        assert grant_row is not None
        await db.delete(grant_row)
        await db.commit()

    assert (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals', headers=collab_h)).status_code == 403
    assert (await client.get(f'/api/v1/drawers/{drawer_id}/chat/messages', headers=collab_h)).status_code == 403

    # 7. Cross-goal edge rejected (400), counter_propose leaves tasks unchanged, disabled privacy blocks Agent & @助手
    g2_id = (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals',
        headers=owner_h,
        json={'title': '第二个目标'},
    )).json()['id']
    t_other = (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{g2_id}/tasks',
        headers=owner_h,
        json={'title': '目标2的任务'},
    )).json()
    e_cross = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/edges',
        headers=owner_h,
        json={'from_task_id': t_a['id'], 'to_task_id': t_other['id']},
    )
    assert e_cross.status_code == 400

    p_counter = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/proposals',
        headers=owner_h,
        json={
            'goal_id': goal_id,
            'idempotency_key': 'prop-counter-1',
            'summary': '拟删除任务A',
            'changes_json': [{'op': 'delete_task', 'task_id': t_a['id']}],
        },
    )
    assert p_counter.status_code == 201
    dec_counter = await client.post(
        f"/api/v1/drawers/{drawer_id}/collab/proposals/{p_counter.json()['id']}/decide",
        headers=owner_h,
        json={'action': 'counter_propose', 'counter_note': '不要删任务A，改为延期'},
    )
    assert dec_counter.status_code == 200
    assert dec_counter.json()['status'] == 'counter_proposed'
    assert dec_counter.json()['counter_note'] == '不要删任务A，改为延期'
    graph_after_counter = (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/graph', headers=owner_h)).json()
    assert len(graph_after_counter['tasks']) == 3

    # Switch drawer ai_privacy_mode='disabled': Agent & @助手 blocked (403), human Web GET still allowed (200)
    await client.patch(f'/api/v1/drawers/{drawer_id}', headers=owner_h, json={'ai_privacy_mode': 'disabled'})
    assert (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals', headers=owner_h)).status_code == 200
    assert (await client.post(
        f'/api/v1/drawers/{drawer_id}/chat/messages',
        headers=owner_h,
        json={'msg_type': 'text', 'content_text': '@助手 读一下任务', 'mentions_assistant': True},
    )).status_code == 403
    assert (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/proposals',
        headers=ag_h,
        json={
            'goal_id': goal_id,
            'idempotency_key': 'prop-privacy-blocked',
            'summary': '禁AI空间提案',
            'changes_json': [{'op': 'create_task', 'after': {'title': '不应创建'}}],
        },
    )).status_code == 403

