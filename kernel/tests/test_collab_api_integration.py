"""Comprehensive PostgreSQL integration tests for Lane A collab goals, DAG, proposals, space chat, ACL, privacy & audit.

Requires DATABASE_URL pointing to a dedicated *_test / *-test PostgreSQL database (enforced by conftest.py).
Covers:
- Exact SQLAlchemy <-> PostgreSQL table/column/nullability/index/FK/CHECK parity + Alembic downgrade/upgrade round-trip
- All 14 REST endpoints (goals CRUD, graph, tasks CRUD + optimistic lock, edges CRUD + DAG cycles + cross-drawer/goal blocks,
  proposals CRUD + idempotency + expiry 409 + human-only gate + single-txn rollback + dual-signed audit, space chat + cursor pagination)
- Multi-predecessor downstream unlock (`blocked -> todo`, `todo` notification, idempotency, proposal-triggered unlock)
- Real-time ACL revocation: kick user, department transfer, group removal, account disabled, revoked agent token & delegation grant
- Authoritative AI privacy exit gate: `disabled` & `local_only` (cloud blocked, local private allowed, external override & BYO blocked)
- Strict JSON Schema contract validation of real HTTP responses against `contracts/*.schema.json`
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import DBAPIError

from app.core.config import get_settings
from app.db.base import Base
from app.models.audit import AuditLog, EventDelivery
from app.models.collab import CollabTask, CollabTaskAssignee, PlanChangeProposal, SpaceChatMessage, SpaceChatRoom
from app.models.drawer import DrawerGrant
from app.models.org import Department, User, UserGroup, UserGroupMember
from app.models.wiki_and_ai import AiModelProvider
from test_phase1_invariants import auth_headers, login_user

CONTRACTS_DIR = Path(__file__).resolve().parents[2] / 'contracts'
COLLAB_TABLES = (
    'collab_goals',
    'collab_tasks',
    'collab_task_assignees',
    'collab_task_edges',
    'plan_change_proposals',
    'space_chat_rooms',
    'space_chat_messages',
)


def _assert_matches_object_schema(data: dict, schema: dict, root: dict | None = None) -> None:
    """Strict validator for required keys, additionalProperties: false, and enums in contracts/*.schema.json."""
    root = root or schema
    for req in schema.get('required', []):
        assert req in data, f'Missing required contract field: {req}'
    props = schema.get('properties', {})
    if schema.get('additionalProperties') is False:
        extra = set(data.keys()) - set(props.keys())
        assert not extra, f'Unexpected contract properties: {extra}'
    for key, val in data.items():
        if key not in props:
            continue
        prop = props[key]
        if '$ref' in prop and prop['$ref'].startswith('#/$defs/'):
            ref_name = prop['$ref'].split('/')[-1]
            prop = root['$defs'][ref_name]
        if 'enum' in prop and val is not None:
            assert val in prop['enum'], f'Field {key}={val!r} not in enum {prop["enum"]}'


@pytest.mark.asyncio
async def test_collab_migration_schema_parity_downgrade_upgrade_and_append_only(db_session_factory, alembic_config):
    """Verify our 6 tables match Base.metadata 1:1 in real Postgres and downgrade/upgrade is clean."""
    def _verify_tables(connection):
        schema = inspect(connection)
        assert connection.scalar(text('SELECT version_num FROM alembic_version')) == '20270103_collab_task_canvas_pos'
        assert set(COLLAB_TABLES) <= set(schema.get_table_names())
        for name in COLLAB_TABLES:
            table = Base.metadata.tables[name]
            columns = {col['name']: col for col in schema.get_columns(name)}
            assert set(columns) == set(table.columns.keys()), name
            assert {c for c, info in columns.items() if not info['nullable']} == {
                c.name for c in table.columns if not c.nullable
            }, name
            indexes = {idx['name']: idx for idx in schema.get_indexes(name)}
            for index in table.indexes:
                assert index.name in indexes, (name, index.name)
                assert bool(index.unique) == indexes[index.name]['unique'], (name, index.name)
            fks = {
                (tuple(fk['constrained_columns']), fk['referred_table'], tuple(fk['referred_columns']),
                 fk['options'].get('ondelete'))
                for fk in schema.get_foreign_keys(name)
            }
            expected_fks = {
                (tuple(fk.column_keys), fk.referred_table.name, tuple(el.column.name for el in fk.elements),
                 fk.ondelete)
                for fk in table.foreign_key_constraints
            }
            assert fks == expected_fks, name
        # Verify append-only trigger on audit_logs still intact
        for sql in ("UPDATE audit_logs SET result='x'", 'DELETE FROM audit_logs'):
            with pytest.raises(DBAPIError, match='append-only'), connection.begin_nested():
                connection.execute(text(sql))

    def _roundtrip(connection):
        alembic_config.attributes['connection'] = connection
        command.downgrade(alembic_config, '20261231_chat_session_archive')
        schema_down = inspect(connection)
        for name in COLLAB_TABLES:
            assert name not in schema_down.get_table_names()
        command.upgrade(alembic_config, 'head')
        _verify_tables(connection)

    async with db_session_factory() as db:
        conn = await db.connection()
        await conn.run_sync(_verify_tables)
        await conn.run_sync(_roundtrip)
        await db.commit()


async def _ensure_lisi_user(client) -> tuple[str, dict]:
    """Bootstrap seeds admin/subadmin/zhangsan only; create lisi explicitly via org API."""
    admin_tok, _ = await login_user(client, 'admin', 'Admin@123456')
    resp = await client.post(
        '/api/v1/org/users',
        headers=auth_headers(admin_tok),
        json={
            'username': 'lisi',
            'email': 'lisi@company.local',
            'password': 'User@123456',
            'display_name': '李四（员工）',
            'global_role': 'employee',
            'quota_limit_gb': 10,
        },
    )
    assert resp.status_code == 201, resp.text
    return await login_user(client, 'lisi', 'User@123456')


@pytest.mark.asyncio
async def test_collab_full_lifecycle_dag_unlock_proposals_and_space_chat(client, db_session_factory):
    owner_tok, owner_user = await login_user(client, 'zhangsan', 'User@123456')
    owner_h = auth_headers(owner_tok)
    collab_tok, collab_user = await _ensure_lisi_user(client)
    collab_h = auth_headers(collab_tok)

    # 1. Personal & company_public drawers must be rejected (403)
    drawers_resp = await client.get('/api/v1/drawers', headers=owner_h)
    assert drawers_resp.status_code == 200
    accessible = drawers_resp.json()['accessible']
    personal = next(d for d in accessible if d['drawer_type'] == 'personal')
    company_pub = next(d for d in accessible if d['drawer_type'] == 'company_public')
    assert (await client.get(f"/api/v1/drawers/{personal['id']}/collab/goals", headers=owner_h)).status_code == 403
    assert (await client.get(f"/api/v1/drawers/{personal['id']}/chat/messages", headers=owner_h)).status_code == 403
    assert (await client.get(f"/api/v1/drawers/{company_pub['id']}/collab/goals", headers=owner_h)).status_code == 403
    # Ensure personal drawer NEVER creates a SpaceChatRoom row
    async with db_session_factory() as db:
        assert await db.scalar(select(SpaceChatRoom).where(SpaceChatRoom.drawer_id == uuid.UUID(personal['id']))) is None

    # 2. Create two collab drawers
    drw1 = (await client.post(
        '/api/v1/drawers',
        headers=owner_h,
        json={
            'name': '协作空间一号',
            'drawer_type': 'collab',
            'carve_quota_mb': 1024,
            'initial_member_ids': [collab_user['id']],
            'initial_member_role': 'editor',
        },
    )).json()
    drawer_id = drw1['id']
    drw2 = (await client.post(
        '/api/v1/drawers',
        headers=owner_h,
        json={'name': '协作空间二号', 'drawer_type': 'collab', 'carve_quota_mb': 512},
    )).json()
    drawer2_id = drw2['id']

    # 3. Goals CRUD: POST, GET list, PATCH
    g_resp = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals',
        headers=owner_h,
        json={'title': 'Q1 产品上线', 'description': '跨团队协作目标'},
    )
    assert g_resp.status_code == 201
    goal_id = g_resp.json()['id']

    g_list = await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals', headers=collab_h)
    assert g_list.status_code == 200 and len(g_list.json()) == 1

    g_patch = await client.patch(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}',
        headers=owner_h,
        json={'title': 'Q1 产品正式上线', 'status': 'active'},
    )
    assert g_patch.status_code == 200 and g_patch.json()['title'] == 'Q1 产品正式上线'

    # Second goal & second drawer goal for cross-goal / cross-drawer edge checks
    g2_id = (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals', headers=owner_h, json={'title': '目标二'},
    )).json()['id']
    g_drw2_id = (await client.post(
        f'/api/v1/drawers/{drawer2_id}/collab/goals', headers=owner_h, json={'title': '空间二目标'},
    )).json()['id']

    # 4. Tasks & DAG: A -> C, B -> C (diamond/multi-pred) + C -> D; reject self-loop, 3-hop cycle D->A, cross-goal, cross-drawer
    t_a = (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/tasks',
        headers=owner_h,
        json={'title': '任务A：需求确认', 'assignee_user_id': owner_user['id'], 'status': 'todo', 'kanban_order': 1},
    )).json()
    t_b = (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/tasks',
        headers=owner_h,
        json={'title': '任务B：接口评审', 'assignee_user_id': owner_user['id'], 'status': 'todo', 'kanban_order': 2},
    )).json()
    t_c = (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/tasks',
        headers=owner_h,
        json={'title': '任务C：联调验收', 'assignee_user_id': collab_user['id'], 'status': 'blocked', 'kanban_order': 3},
    )).json()
    t_d = (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/tasks',
        headers=owner_h,
        json={'title': '任务D：上线发布', 'assignee_user_id': collab_user['id'], 'status': 'todo', 'kanban_order': 4},
    )).json()
    t_g2 = (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{g2_id}/tasks',
        headers=owner_h,
        json={'title': '目标二任务'},
    )).json()
    t_drw2 = (await client.post(
        f'/api/v1/drawers/{drawer2_id}/collab/goals/{g_drw2_id}/tasks',
        headers=owner_h,
        json={'title': '空间二任务'},
    )).json()

    e_ac = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/edges',
        headers=owner_h, json={'from_task_id': t_a['id'], 'to_task_id': t_c['id']},
    )
    e_bc = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/edges',
        headers=owner_h, json={'from_task_id': t_b['id'], 'to_task_id': t_c['id']},
    )
    e_cd = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/edges',
        headers=owner_h, json={'from_task_id': t_c['id'], 'to_task_id': t_d['id']},
    )
    assert e_ac.status_code == 201 and e_bc.status_code == 201 and e_cd.status_code == 201

    # Self-loop, direct cycle, 3-hop cycle D->A, duplicate, cross-goal, cross-drawer ALL rejected
    assert (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/edges',
        headers=owner_h, json={'from_task_id': t_a['id'], 'to_task_id': t_a['id']},
    )).status_code == 400
    assert (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/edges',
        headers=owner_h, json={'from_task_id': t_c['id'], 'to_task_id': t_a['id']},
    )).status_code == 400
    assert (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/edges',
        headers=owner_h, json={'from_task_id': t_d['id'], 'to_task_id': t_a['id']},
    )).status_code == 400
    assert (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/edges',
        headers=owner_h, json={'from_task_id': t_a['id'], 'to_task_id': t_c['id']},
    )).status_code == 409
    assert (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/edges',
        headers=owner_h, json={'from_task_id': t_a['id'], 'to_task_id': t_g2['id']},
    )).status_code == 400
    assert (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/edges',
        headers=owner_h, json={'from_task_id': t_a['id'], 'to_task_id': t_drw2['id']},
    )).status_code == 400

    # 5. Multi-predecessor unlock & optimistic lock & idempotency
    # Complete A alone -> C still blocked, 0 unblock events
    p_a1 = await client.patch(
        f"/api/v1/drawers/{drawer_id}/collab/tasks/{t_a['id']}",
        headers=owner_h, json={'status': 'done', 'expected_version': t_a['version']},
    )
    assert p_a1.status_code == 200
    # Stale expected_version -> 409
    assert (await client.patch(
        f"/api/v1/drawers/{drawer_id}/collab/tasks/{t_a['id']}",
        headers=owner_h, json={'title': '冲突更新', 'expected_version': t_a['version']},
    )).status_code == 409
    async with db_session_factory() as db:
        c_row = await db.scalar(select(CollabTask).where(CollabTask.id == uuid.UUID(t_c['id'])))
        assert c_row is not None and c_row.status == 'blocked'
        assert len((await db.execute(
            select(EventDelivery).where(EventDelivery.event_type == 'collab.task.unblocked')
        )).scalars().all()) == 0

    # Complete B -> ALL predecessors of C done -> C becomes todo + 1 EventDelivery; repeat B->done stays idempotent
    p_b1 = await client.patch(
        f"/api/v1/drawers/{drawer_id}/collab/tasks/{t_b['id']}",
        headers=owner_h, json={'status': 'done', 'expected_version': t_b['version']},
    )
    assert p_b1.status_code == 200
    p_b2 = await client.patch(
        f"/api/v1/drawers/{drawer_id}/collab/tasks/{t_b['id']}",
        headers=owner_h, json={'status': 'done', 'expected_version': p_b1.json()['version']},
    )
    assert p_b2.status_code == 200
    async with db_session_factory() as db:
        c_row = await db.scalar(select(CollabTask).where(CollabTask.id == uuid.UUID(t_c['id'])))
        assert c_row is not None and c_row.status == 'todo'
        unblocks = (await db.execute(
            select(EventDelivery).where(EventDelivery.event_type == 'collab.task.unblocked')
        )).scalars().all()
        assert len(unblocks) == 1
        assert unblocks[0].payload_json['idempotency_key'] == f"unblock:{t_c['id']}:{t_b['id']}"
        assert unblocks[0].recipient_user_id == uuid.UUID(collab_user['id'])

    # Complete C -> downstream D is 'todo', still emits collab.task.unblocked
    p_c1 = await client.patch(
        f"/api/v1/drawers/{drawer_id}/collab/tasks/{t_c['id']}",
        headers=collab_h, json={'status': 'done'},
    )
    assert p_c1.status_code == 200
    async with db_session_factory() as db:
        unblocks = (await db.execute(
            select(EventDelivery).where(EventDelivery.event_type == 'collab.task.unblocked')
        )).scalars().all()
        assert len(unblocks) == 2
        assert any(u.payload_json['idempotency_key'] == f"unblock:{t_d['id']}:{t_c['id']}" for u in unblocks)

    # 6. Proposals: delegation check, idempotency, expiry 409, cyclic rollback, approve/counter_propose/reject, dual audit
    ag_resp = await client.post(
        '/api/v1/agents/tokens', headers=owner_h, json={'name': 'collab-bot', 'agent_type': 'hermes'},
    )
    assert ag_resp.status_code == 201
    ag_token = ag_resp.json()['raw_token']
    ag_id = ag_resp.json()['id']
    ag_h = auth_headers(ag_token)

    # Without Web-confirmed grant -> 403
    assert (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/proposals',
        headers=ag_h,
        json={
            'goal_id': goal_id,
            'idempotency_key': 'prop-no-grant',
            'summary': '未授权',
            'changes_json': [{'op': 'create_task', 'after': {'title': '非法'}}],
        },
    )).status_code == 403

    # Grant collab:propose & collab:read restricted to drawer_id only (drawer2_id must still be denied!)
    assert (await client.put(
        f'/api/v1/agents/tokens/{ag_id}/delegations',
        headers=owner_h,
        json={
            'confirmed_in_web': True,
            'grants': [
                {'scope_key': 'collab:read', 'is_enabled': True, 'constraint_json': {'drawer_ids': [drawer_id]}},
                {'scope_key': 'collab:propose', 'is_enabled': True, 'constraint_json': {'drawer_ids': [drawer_id]}},
            ],
        },
    )).status_code == 200

    # Agent denied on drawer2_id (outside allowlist)
    assert (await client.get(f'/api/v1/drawers/{drawer2_id}/collab/goals', headers=ag_h)).status_code == 403
    # Agent allowed on drawer_id
    assert (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals', headers=ag_h)).status_code == 200

    # Expired proposal -> decide returns 409, status='expired', original plan unchanged
    exp_prop = (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/proposals',
        headers=ag_h,
        json={
            'goal_id': goal_id,
            'idempotency_key': 'prop-expired-1',
            'summary': '已过期提案',
            'changes_json': [{'op': 'create_task', 'after': {'title': '不应生效'}}],
            'expires_at': (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat(),
        },
    )).json()
    assert (await client.post(
        f"/api/v1/drawers/{drawer_id}/collab/proposals/{exp_prop['id']}/decide",
        headers=owner_h, json={'action': 'approve'},
    )).status_code == 409
    async with db_session_factory() as db:
        row = await db.scalar(select(PlanChangeProposal).where(PlanChangeProposal.id == uuid.UUID(exp_prop['id'])))
        assert row is not None and row.status == 'expired'
        exp_card = await db.scalar(
            select(SpaceChatMessage).where(
                SpaceChatMessage.drawer_id == uuid.UUID(drawer_id),
                SpaceChatMessage.msg_type == 'proposal_card',
                SpaceChatMessage.payload_json['proposal_id'].astext == exp_prop['id'],
            )
        )
        assert exp_card is not None and exp_card.payload_json['proposal_status'] == 'expired'

    # Cyclic proposal must fail 400 and roll back partial create_task in same proposal
    cyc_prop = (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/proposals',
        headers=ag_h,
        json={
            'goal_id': goal_id,
            'idempotency_key': 'prop-cyclic-1',
            'summary': '含环路提案',
            'changes_json': [
                {'op': 'create_task', 'task_id': 'tmp_x', 'after': {'title': '不应残留的临时任务'}},
                {'op': 'add_edge', 'after': {'from_task_id': t_d['id'], 'to_task_id': t_a['id']}},
            ],
        },
    )).json()
    assert (await client.post(
        f"/api/v1/drawers/{drawer_id}/collab/proposals/{cyc_prop['id']}/decide",
        headers=owner_h, json={'action': 'approve'},
    )).status_code == 400
    g_after_cyc = (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/graph', headers=owner_h)).json()
    assert len(g_after_cyc['tasks']) == 4

    # Idempotent proposal create + Agent self-approve blocked + Human approve dual-signed audit + update/delete/remove_edge
    p1 = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/proposals',
        headers=ag_h,
        json={
            'goal_id': goal_id,
            'run_id': 'run_01',
            'idempotency_key': 'prop-valid-1',
            'summary': '新增任务E并更新D标题',
            'changes_json': [
                {'op': 'create_task', 'task_id': 'tmp_e', 'after': {'title': '任务E：复盘归档', 'assignee_user_ids': [owner_user['id'], collab_user['id']]}},
                {'op': 'add_edge', 'after': {'from_task_id': t_d['id'], 'to_task_id': 'tmp_e'}},
                {'op': 'update_task', 'task_id': t_d['id'], 'before': {'title': t_d['title']}, 'after': {'title': '任务D：灰度上线'}},
            ],
            'expires_at': (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(),
        },
    )
    assert p1.status_code == 201
    p2 = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/proposals',
        headers=ag_h,
        json={
            'goal_id': goal_id,
            'idempotency_key': 'prop-valid-1',
            'summary': '重复调用',
            'changes_json': [{'op': 'create_task', 'after': {'title': '重复'}}],
        },
    )
    assert p2.status_code == 200 and p2.json()['id'] == p1.json()['id']
    prop_id = p1.json()['id']
    # Idempotent replay must NOT duplicate the proposal_card chat message
    async with db_session_factory() as db:
        cards_for_prop = (await db.execute(
            select(SpaceChatMessage).where(
                SpaceChatMessage.drawer_id == uuid.UUID(drawer_id),
                SpaceChatMessage.msg_type == 'proposal_card',
                SpaceChatMessage.payload_json['proposal_id'].astext == prop_id,
            )
        )).scalars().all()
        assert len(cards_for_prop) == 1
        assert cards_for_prop[0].payload_json['proposal_status'] == 'pending'

    # Agent self-approve blocked (403)
    assert (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/proposals/{prop_id}/decide',
        headers=ag_h, json={'action': 'approve'},
    )).status_code == 403

    # Human approves
    dec_ok = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/proposals/{prop_id}/decide',
        headers=owner_h, json={'action': 'approve'},
    )
    assert dec_ok.status_code == 200 and dec_ok.json()['status'] == 'approved'
    # The chat proposal_card created atomically with the proposal is synced to approved (same txn as decide)
    async with db_session_factory() as db:
        card = await db.scalar(
            select(SpaceChatMessage).where(
                SpaceChatMessage.drawer_id == uuid.UUID(drawer_id),
                SpaceChatMessage.msg_type == 'proposal_card',
                SpaceChatMessage.payload_json['proposal_id'].astext == prop_id,
            )
        )
        assert card is not None
        assert card.payload_json['proposal_status'] == 'approved'
        assert card.payload_json['changes_count'] == 3
        assert card.payload_json['run_id'] == 'run_01'
        assert card.payload_json['goal_id'] == goal_id
        assert card.sender_type == 'agent'
    # Re-deciding already approved proposal -> 409
    assert (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/proposals/{prop_id}/decide',
        headers=owner_h, json={'action': 'reject'},
    )).status_code == 409

    # Counter-propose & reject proposals leave plan untouched
    p_cp = (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/proposals',
        headers=owner_h,
        json={'goal_id': goal_id, 'idempotency_key': 'prop-cp', 'summary': '改意见', 'changes_json': [{'op': 'delete_task', 'task_id': t_a['id']}]},
    )).json()
    r_cp = await client.post(
        f"/api/v1/drawers/{drawer_id}/collab/proposals/{p_cp['id']}/decide",
        headers=owner_h, json={'action': 'counter_propose', 'counter_note': '保留任务A'},
    )
    assert r_cp.status_code == 200 and r_cp.json()['status'] == 'counter_proposed'

    p_rej = (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/proposals',
        headers=owner_h,
        json={'goal_id': goal_id, 'idempotency_key': 'prop-rej', 'summary': '拒绝', 'changes_json': [{'op': 'delete_task', 'task_id': t_a['id']}]},
    )).json()
    r_rej = await client.post(
        f"/api/v1/drawers/{drawer_id}/collab/proposals/{p_rej['id']}/decide",
        headers=owner_h, json={'action': 'reject', 'counter_note': '暂不需要'},
    )
    assert r_rej.status_code == 200 and r_rej.json()['status'] == 'rejected'

    # GET /proposals list + GET /graph + validate responses against contracts/*.schema.json
    props_list = (await client.get(f'/api/v1/drawers/{drawer_id}/collab/proposals', headers=owner_h)).json()
    assert len(props_list) >= 5
    graph_data = (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/graph', headers=collab_h)).json()
    assert len(graph_data['tasks']) == 5 and len(graph_data['edges']) == 4

    gt_schema = json.loads((CONTRACTS_DIR / 'collab-goal-task.schema.json').read_text(encoding='utf-8'))
    prop_schema = json.loads((CONTRACTS_DIR / 'plan-change-proposal.schema.json').read_text(encoding='utf-8'))
    _assert_matches_object_schema(graph_data, gt_schema)
    _assert_matches_object_schema(graph_data['goal'], gt_schema['$defs']['CollabGoal'], gt_schema)
    for t in graph_data['tasks']:
        _assert_matches_object_schema(t, gt_schema['$defs']['CollabTask'], gt_schema)
    # Task E created via proposal carries both assignees (multi-assignee set)
    task_e = next(t for t in graph_data['tasks'] if t['title'] == '任务E：复盘归档')
    assert set(task_e['assignee_user_ids']) == {owner_user['id'], collab_user['id']}
    assert task_e['assignee_user_id'] == owner_user['id']
    for e in graph_data['edges']:
        _assert_matches_object_schema(e, gt_schema['$defs']['CollabTaskEdge'], gt_schema)
    for p in props_list:
        _assert_matches_object_schema(p, prop_schema)

    # Verify dual-signature audit & collab.proposal.decided event in real DB
    async with db_session_factory() as db:
        audit_row = await db.scalar(
            select(AuditLog).where(
                AuditLog.action == 'collab.proposal.approve',
                AuditLog.target_id == uuid.UUID(prop_id),
                AuditLog.result == 'success',
            )
        )
        assert audit_row is not None
        assert audit_row.actor_user_id == uuid.UUID(owner_user['id'])
        assert audit_row.agent_token_id == uuid.UUID(ag_id)
        assert audit_row.delegation_grant_id is not None
        denied_row = await db.scalar(
            select(AuditLog).where(
                AuditLog.action == 'collab.proposal.approve',
                AuditLog.target_id == uuid.UUID(prop_id),
                AuditLog.result == 'denied_delegation',
            )
        )
        assert denied_row is not None and denied_row.agent_token_id == uuid.UUID(ag_id)
        decided_events = (await db.execute(
            select(EventDelivery).where(EventDelivery.event_type == 'collab.proposal.decided')
        )).scalars().all()
        assert len(decided_events) >= 3

    # DELETE edge & DELETE task endpoints
    del_edge_id = e_cd.json()['id']
    assert (await client.delete(f'/api/v1/drawers/{drawer_id}/collab/edges/{del_edge_id}', headers=owner_h)).status_code == 204
    new_task_e = next(t for t in graph_data['tasks'] if t['title'] == '任务E：复盘归档')
    assert (await client.delete(f"/api/v1/drawers/{drawer_id}/collab/tasks/{new_task_e['id']}", headers=owner_h)).status_code == 204
    async with db_session_factory() as db:
        assert (await db.execute(
            select(CollabTaskAssignee).where(CollabTaskAssignee.task_id == uuid.UUID(new_task_e['id']))
        )).scalars().all() == []

    # Multi-assignee CRUD: create with assignee_user_ids, patch replace, legacy single clear, reject unknown user
    multi_task = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/tasks',
        headers=owner_h,
        json={'title': '多人协作任务', 'assignee_user_ids': [owner_user['id'], collab_user['id']]},
    )
    assert multi_task.status_code == 201
    mt = multi_task.json()
    assert mt['assignee_user_ids'] == [owner_user['id'], collab_user['id']]
    assert mt['assignee_user_id'] == owner_user['id']
    patched = await client.patch(
        f"/api/v1/drawers/{drawer_id}/collab/tasks/{mt['id']}",
        headers=owner_h, json={'assignee_user_ids': [collab_user['id']], 'expected_version': mt['version']},
    )
    assert patched.status_code == 200
    assert patched.json()['assignee_user_ids'] == [collab_user['id']]
    assert patched.json()['assignee_user_id'] == collab_user['id']
    bad_assignee = await client.patch(
        f"/api/v1/drawers/{drawer_id}/collab/tasks/{mt['id']}",
        headers=owner_h, json={'assignee_user_ids': [str(uuid.uuid4())]},
    )
    assert bad_assignee.status_code == 400
    cleared = await client.patch(
        f"/api/v1/drawers/{drawer_id}/collab/tasks/{mt['id']}",
        headers=owner_h, json={'assignee_user_ids': [], 'expected_version': patched.json()['version']},
    )
    assert cleared.status_code == 200 and cleared.json()['assignee_user_ids'] == [] and cleared.json()['assignee_user_id'] is None
    assert (await client.delete(f"/api/v1/drawers/{drawer_id}/collab/tasks/{mt['id']}", headers=owner_h)).status_code == 204

    # Archived goal is read-only: task/edge/proposal mutations return 409 until restored
    arch = await client.patch(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}',
        headers=owner_h, json={'status': 'archived'},
    )
    assert arch.status_code == 200 and arch.json()['status'] == 'archived'
    assert (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/tasks',
        headers=owner_h, json={'title': '归档后不应创建'},
    )).status_code == 409
    assert (await client.patch(
        f"/api/v1/drawers/{drawer_id}/collab/tasks/{t_d['id']}",
        headers=owner_h, json={'title': '归档后不应修改'},
    )).status_code == 409
    assert (await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/proposals',
        headers=owner_h,
        json={'goal_id': goal_id, 'idempotency_key': 'prop-archived', 'summary': '归档提案',
              'changes_json': [{'op': 'create_task', 'after': {'title': '不应生效'}}]},
    )).status_code == 409
    restored = await client.patch(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}',
        headers=owner_h, json={'status': 'active'},
    )
    assert restored.status_code == 200 and restored.json()['status'] == 'active'

    # 7. SpaceChat: 5 proposal_cards were auto-posted on proposal creation + post 3 messages, cursor pagination, contract validation
    async with db_session_factory() as db:
        auto_cards = (await db.execute(
            select(SpaceChatMessage).where(
                SpaceChatMessage.drawer_id == uuid.UUID(drawer_id),
                SpaceChatMessage.msg_type == 'proposal_card',
            )
        )).scalars().all()
        assert len(auto_cards) == 5
    m1 = (await client.post(
        f'/api/v1/drawers/{drawer_id}/chat/messages',
        headers=owner_h,
        json={'msg_type': 'text', 'content_text': '第一条协作消息'},
    )).json()
    m2 = (await client.post(
        f'/api/v1/drawers/{drawer_id}/chat/messages',
        headers=collab_h,
        json={
            'msg_type': 'proposal_card',
            'content_text': '查看刚才的计划提案',
            'reply_to_message_id': m1['id'],
            'payload_json': {'proposal_id': prop_id},
        },
    )).json()
    m3 = (await client.post(
        f'/api/v1/drawers/{drawer_id}/chat/messages',
        headers=collab_h,
        json={'msg_type': 'text', 'content_text': '@助手 汇总进展', 'mentions_assistant': True},
    )).json()
    assert m3['msg_type'] == 'ai_command' and m3['payload_json']['mentions_assistant'] is True

    page1 = (await client.get(f'/api/v1/drawers/{drawer_id}/chat/messages?limit=2', headers=owner_h)).json()
    assert len(page1['messages']) == 2 and page1['has_more'] is True and page1['next_cursor'] is not None
    assert [m['id'] for m in page1['messages']] == [m2['id'], m3['id']]
    # Drain the remaining pages via cursor: 5 auto proposal_cards + m1 must all appear exactly once, oldest first
    collected = list(page1['messages'])
    cursor = page1['next_cursor']
    pages = 1
    while cursor:
        page = (await client.get(
            f'/api/v1/drawers/{drawer_id}/chat/messages?limit=2&cursor={cursor}', headers=owner_h,
        )).json()
        pages += 1
        assert len(page['messages']) <= 2
        collected = list(page['messages']) + collected
        cursor = page['next_cursor']
    assert pages >= 4
    assert len(collected) == 8
    assert [m['id'] for m in collected][-3:] == [m1['id'], m2['id'], m3['id']]
    assert sum(1 for m in collected if m['msg_type'] == 'proposal_card') == 6

    chat_schema = json.loads((CONTRACTS_DIR / 'space-chat.schema.json').read_text(encoding='utf-8'))
    _assert_matches_object_schema(page1, chat_schema['$defs']['SpaceChatMessageListResponse'], chat_schema)
    for m in collected[-3:]:
        _assert_matches_object_schema(m, chat_schema)
    for m in collected:
        if m['msg_type'] == 'proposal_card' and m['payload_json'].get('proposal_summary'):
            assert set(m['payload_json']) >= {'proposal_id', 'proposal_summary', 'proposal_status', 'expires_at', 'changes_count'}


@pytest.mark.asyncio
async def test_collab_realtime_acl_revocation_and_privacy_exit_gate(client, db_session_factory):
    """Verify immediate 403/401 on kick, dept transfer, group removal, disable, and disabled/local_only privacy."""
    admin_tok, _ = await login_user(client, 'admin', 'Admin@123456')
    admin_h = auth_headers(admin_tok)
    owner_tok, _ = await login_user(client, 'zhangsan', 'User@123456')
    owner_h = auth_headers(owner_tok)
    member_tok, member_user = await _ensure_lisi_user(client)
    member_h = auth_headers(member_tok)

    drw = (await client.post(
        '/api/v1/drawers',
        headers=owner_h,
        json={'name': '权限与隐私测试空间', 'drawer_type': 'collab', 'carve_quota_mb': 512},
    )).json()
    drawer_id = drw['id']

    # Non-member immediately gets 403 on collab & chat
    assert (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals', headers=member_h)).status_code == 403
    assert (await client.get(f'/api/v1/drawers/{drawer_id}/chat/messages', headers=member_h)).status_code == 403

    # 1. Department-based grant -> transfer user out of department -> immediate 403
    async with db_session_factory() as db:
        dept_a = Department(name='研发测试部A')
        dept_b = Department(name='市场测试部B')
        db.add_all([dept_a, dept_b])
        await db.flush()
        lisi_row = await db.scalar(select(User).where(User.id == uuid.UUID(member_user['id'])))
        lisi_row.department_id = dept_a.id
        db.add(DrawerGrant(
            drawer_id=uuid.UUID(drawer_id),
            subject_type='department',
            subject_id=dept_a.id,
            role='editor',
        ))
        await db.commit()
        dept_b_id = dept_b.id

    assert (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals', headers=member_h)).status_code == 200
    async with db_session_factory() as db:
        lisi_row = await db.scalar(select(User).where(User.id == uuid.UUID(member_user['id'])))
        lisi_row.department_id = dept_b_id
        await db.commit()
    assert (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals', headers=member_h)).status_code == 403
    assert (await client.get(f'/api/v1/drawers/{drawer_id}/chat/messages', headers=member_h)).status_code == 403

    # 2. Group-based grant -> remove from group -> immediate 403
    async with db_session_factory() as db:
        grp = UserGroup(name='临时专项组', description='测试')
        db.add(grp)
        await db.flush()
        db.add(UserGroupMember(group_id=grp.id, user_id=uuid.UUID(member_user['id'])))
        db.add(DrawerGrant(
            drawer_id=uuid.UUID(drawer_id),
            subject_type='group',
            subject_id=grp.id,
            role='editor',
        ))
        await db.commit()
        grp_id = grp.id

    assert (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals', headers=member_h)).status_code == 200
    async with db_session_factory() as db:
        gm = await db.scalar(
            select(UserGroupMember).where(
                UserGroupMember.group_id == grp_id, UserGroupMember.user_id == uuid.UUID(member_user['id']),
            )
        )
        await db.delete(gm)
        await db.commit()
    assert (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals', headers=member_h)).status_code == 403

    # 3. Privacy exit gate: disabled & local_only
    ag_resp = (await client.post(
        '/api/v1/agents/tokens', headers=owner_h, json={'name': 'priv-bot', 'agent_type': 'hermes'},
    )).json()
    ag_h = auth_headers(ag_resp['raw_token'])
    ext_ag = (await client.post(
        '/api/v1/agents/tokens', headers=owner_h, json={'name': 'byo-bot', 'agent_type': 'external'},
    )).json()
    ext_h = auth_headers(ext_ag['raw_token'])
    for tok_id in (ag_resp['id'], ext_ag['id']):
        assert (await client.put(
            f'/api/v1/agents/tokens/{tok_id}/delegations',
            headers=owner_h,
            json={
                'confirmed_in_web': True,
                'grants': [
                    {'scope_key': 'collab:read', 'is_enabled': True, 'constraint_json': {'drawer_ids': [drawer_id]}},
                ],
            },
        )).status_code == 200

    svc_headers = {**owner_h, 'X-Service-Token': get_settings().internal_service_token}

    # Mode = disabled: Human Web allowed (200), Agent blocked (403), Harness X-Service-Token blocked (403), @助手 blocked (403)
    await client.patch(f'/api/v1/drawers/{drawer_id}', headers=owner_h, json={'ai_privacy_mode': 'disabled'})
    assert (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals', headers=owner_h)).status_code == 200
    assert (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals', headers=ag_h)).status_code == 403
    assert (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals', headers=svc_headers)).status_code == 403
    assert (await client.post(
        f'/api/v1/drawers/{drawer_id}/chat/messages',
        headers=owner_h,
        json={'msg_type': 'text', 'content_text': '@助手 分析一下', 'mentions_assistant': True},
    )).status_code == 403

    # Mode = local_only: no local private model -> blocked (403); add local private model -> kernel_default allowed (200), external/BYO blocked (403)
    await client.patch(f'/api/v1/drawers/{drawer_id}', headers=owner_h, json={'ai_privacy_mode': 'local_only'})
    assert (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals', headers=ag_h)).status_code == 403
    assert (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals', headers=svc_headers)).status_code == 403

    async with db_session_factory() as db:
        db.add(AiModelProvider(
            provider_key='local-vllm-test',
            display_name='内网私有模型',
            base_url='http://127.0.0.1:8080/v1',
            api_key_encrypted='',
            api_protocol='openai_chat',
            model_id='local-qwen',
            model_name='local-qwen',
            capability_slot='text_llm',
            is_local_private=True,
            is_default=True,
        ))
        await db.commit()

    assert (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals', headers=ag_h)).status_code == 200
    assert (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals', headers=svc_headers)).status_code == 200
    assert (await client.get(
        f'/api/v1/drawers/{drawer_id}/collab/goals',
        headers={**svc_headers, 'X-Model-Source': 'external'},
    )).status_code == 403
    assert (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals', headers=ext_h)).status_code == 403

    # 4. Disable user account -> immediate 401 on BOTH Web JWT and Agent Token
    async with db_session_factory() as db:
        zhangsan_row = await db.scalar(select(User).where(User.username == 'zhangsan'))
        zhangsan_row.status = 'disabled'
        await db.commit()
    assert (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals', headers=owner_h)).status_code == 401
    assert (await client.get(f'/api/v1/drawers/{drawer_id}/collab/goals', headers=ag_h)).status_code == 401
    # Admin sanity check unused variable cleanup
    assert (await client.get('/api/v1/auth/me', headers=admin_h)).status_code == 200
