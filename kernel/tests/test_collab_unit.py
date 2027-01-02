"""Unit tests for Lane A collab goals, task DAG, proposals, space chat, privacy gate & contracts.

Runs without external database dependencies while thoroughly exercising real service & route logic.
"""
from __future__ import annotations

import ast
import json
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.routes import space_chat as space_chat_routes
from app.db.base import Base
from app.main import app
from app.models.audit import EventDelivery
from app.models.collab import (
    GOAL_STATUSES,
    PROPOSAL_OPS,
    PROPOSAL_STATUSES,
    PlanChangeProposal,
    SPACE_CHAT_MSG_TYPES,
    SPACE_CHAT_SENDER_TYPES,
    TASK_PRIORITIES,
    TASK_SOURCE_KINDS,
    TASK_STATUSES,
)
from app.schemas.collab import SpaceChatMessageCreate
from app.services import collab_service
from app.services.permission_service import AGENT_CAPABILITY_SCOPES, ResolvedCapabilities

KERNEL_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = KERNEL_ROOT.parent
CONTRACTS_DIR = REPO_ROOT / 'contracts'


class _ScalarResult:
    def __init__(self, values):
        self._values = list(values)

    def all(self):
        return list(self._values)


class _ExecuteResult:
    def __init__(self, *, rows=None, scalar_one=None):
        self._rows = list(rows or [])
        self._scalar_one = scalar_one

    def scalars(self):
        return _ScalarResult(self._rows)

    def all(self):
        return list(self._rows)

    def scalar_one_or_none(self):
        return self._scalar_one


def _make_db_mock() -> MagicMock:
    db = MagicMock()
    db.added = []
    db.deleted = []
    db.info = {}

    def _add(obj):
        if getattr(obj, 'id', None) is None:
            obj.id = uuid.uuid4()
        if getattr(obj, 'created_at', None) is None and hasattr(obj, 'created_at'):
            obj.created_at = datetime.now(timezone.utc)
        if getattr(obj, 'updated_at', None) is None and hasattr(obj, 'updated_at'):
            obj.updated_at = datetime.now(timezone.utc)
        db.added.append(obj)

    async def _delete(obj):
        db.deleted.append(obj)

    @asynccontextmanager
    async def _begin_nested():
        yield

    db.add = MagicMock(side_effect=_add)
    db.delete = AsyncMock(side_effect=_delete)
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.rollback = AsyncMock()
    db.begin_nested = MagicMock(side_effect=_begin_nested)
    return db


def _make_principal(*, agent_token=None, auth_mode='web_session', tenant_id=None, user_id=None):
    tid = tenant_id or uuid.uuid4()
    uid = user_id or uuid.uuid4()
    user = SimpleNamespace(id=uid, tenant_id=tid, global_role='employee', status='active', department_id=None)
    return SimpleNamespace(
        user=user,
        tenant_id=tid,
        auth_mode=auth_mode,
        agent_token=agent_token,
        ip_address='127.0.0.1',
        mount_id=None,
    )


def _make_drawer(*, tenant_id, drawer_type='collab', ai_privacy_mode='cloud_allowed', owner_user_id=None):
    return SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        drawer_type=drawer_type,
        ai_privacy_mode=ai_privacy_mode,
        owner_user_id=owner_user_id or uuid.uuid4(),
        status='active',
    )


# ---------------------------------------------------------------------------
# 1. Migration, SQLAlchemy Metadata, Contracts & Route Registration Parity
# ---------------------------------------------------------------------------

def test_alembic_head_and_ddl_match_models():
    cfg = Config()
    cfg.set_main_option('script_location', str(KERNEL_ROOT / 'alembic'))
    scripts = ScriptDirectory.from_config(cfg)
    heads = scripts.get_heads()
    assert heads == ['20270115_p3_desktop_devices']
    assert len(heads[0]) <= 32

    revs = [r.revision for r in scripts.walk_revisions()]
    assert revs[:16] == [
        '20270115_p3_desktop_devices',
        '20270114_p2_artifacts_mcp',
        '20270113_p1_quota_skill_spec',
        '20270112_retrieval_hnsw_outline',
        '20270111_chat_context_compact',
        '20270110_p4_harness_reg',
        '20270109_p3_fork_events',
        '20270108_collab_flow_tpl',
        '20270107_collab_task_exec',
        '20270106_collab_step_skill',
        '20270105_agent_token_kind',
        '20270104_drop_oauth_sessions',
        '20270103_collab_task_canvas_pos',
        '20270102_collab_task_assignees',
        '20270101_collab_tasks_chat',
        '20261231_chat_session_archive',
    ]

    migration_src = (KERNEL_ROOT / 'alembic' / 'versions' / '20270101_collab_tasks_chat.py').read_text(encoding='utf-8')
    step_skill_migration_src = (KERNEL_ROOT / 'alembic' / 'versions' / '20270106_collab_step_skill.py').read_text(encoding='utf-8')
    task_exec_migration_src = (KERNEL_ROOT / 'alembic' / 'versions' / '20270107_collab_task_exec.py').read_text(encoding='utf-8')
    flow_tpl_migration_src = (KERNEL_ROOT / 'alembic' / 'versions' / '20270108_collab_flow_tpl.py').read_text(encoding='utf-8')
    all_collab_migration_src = '\n'.join((migration_src, step_skill_migration_src, task_exec_migration_src, flow_tpl_migration_src))
    expected_tables = (
        'collab_goals',
        'collab_tasks',
        'collab_task_edges',
        'plan_change_proposals',
        'space_chat_rooms',
        'space_chat_messages',
    )
    for tbl_name in expected_tables:
        assert tbl_name in Base.metadata.tables, f'Missing model table {tbl_name}'
        table = Base.metadata.tables[tbl_name]
        assert 'tenant_id' in table.columns
        assert 'drawer_id' in table.columns
        assert f'CREATE TABLE IF NOT EXISTS {tbl_name}' in migration_src
        for idx in table.indexes:
            assert idx.name in all_collab_migration_src, f'Index {idx.name} missing from migration DDL'
    assert 'ix_collab_tasks_skill_package_id' in step_skill_migration_src
    assert 'ix_collab_tasks_deliverable_asset_id' in task_exec_migration_src
    assert 'ix_collab_tasks_execution_run_id' in task_exec_migration_src
    assert 'ix_collab_flow_templates_drawer_id' in flow_tpl_migration_src

    assignee_migration_src = (KERNEL_ROOT / 'alembic' / 'versions' / '20270102_collab_task_assignees.py').read_text(encoding='utf-8')
    assignee_table = Base.metadata.tables['collab_task_assignees']
    assert 'tenant_id' in assignee_table.columns and 'drawer_id' in assignee_table.columns
    assert 'CREATE TABLE IF NOT EXISTS collab_task_assignees' in assignee_migration_src
    assert 'INSERT INTO collab_task_assignees' in assignee_migration_src
    for idx in assignee_table.indexes:
        assert idx.name in assignee_migration_src, f'Index {idx.name} missing from migration DDL'


def test_contracts_json_schemas_match_frozen_spec():
    required_files = (
        'collab-goal-task.schema.json',
        'plan-change-proposal.schema.json',
        'run-events.schema.json',
        'run-inbox.schema.json',
        'space-chat.schema.json',
    )
    loaded = {}
    for fname in required_files:
        path = CONTRACTS_DIR / fname
        assert path.exists(), f'Missing contract file {fname}'
        loaded[fname] = json.loads(path.read_text(encoding='utf-8'))

    gt = loaded['collab-goal-task.schema.json']
    assert tuple(gt['$defs']['GoalStatus']['enum']) == GOAL_STATUSES
    assert tuple(gt['$defs']['CollabTaskStatus']['enum']) == TASK_STATUSES
    assert tuple(gt['$defs']['CollabTaskPriority']['enum']) == TASK_PRIORITIES
    assert tuple(gt['$defs']['CollabTaskSourceKind']['enum']) == TASK_SOURCE_KINDS
    assert set(gt['required']) == {'goal', 'tasks', 'edges', 'proposals_pending'}

    prop = loaded['plan-change-proposal.schema.json']
    assert tuple(prop['$defs']['ProposalStatus']['enum']) == PROPOSAL_STATUSES
    assert tuple(prop['$defs']['ProposalOp']['enum']) == PROPOSAL_OPS
    assert prop['$defs']['ProposalDecisionAction']['enum'] == ['approve', 'counter_propose', 'reject']

    ev = loaded['run-events.schema.json']
    assert ev['$defs']['EvidenceTier']['enum'] == ['verified', 'derived', 'inferred', 'unknown']
    assert ev['$defs']['RunEventType']['enum'] == [
        'run_started', 'step_started', 'step_completed', 'tool_call',
        'awaiting_approval', 'delivery_check', 'queue_updated',
        'report_ready', 'run_finished', 'run_failed',
    ]
    assert ev['$defs']['RunStepStatus']['enum'] == ['running', 'done', 'waiting', 'failed']

    inbox = loaded['run-inbox.schema.json']
    assert inbox['$defs']['RunInboxStatus']['enum'] == ['queued', 'promoted', 'cancelled', 'consumed']
    assert inbox['$defs']['RunInboxMode']['enum'] == ['queue']

    chat = loaded['space-chat.schema.json']
    assert tuple(chat['$defs']['SpaceChatMsgType']['enum']) == SPACE_CHAT_MSG_TYPES
    assert tuple(chat['$defs']['SpaceChatSenderType']['enum']) == SPACE_CHAT_SENDER_TYPES


def test_all_contract_rest_routes_registered_on_app():
    openapi_paths = app.openapi()['paths']
    route_methods: dict[str, set[str]] = {
        path: {m.upper() for m in spec}
        for path, spec in openapi_paths.items()
    }

    expected = {
        '/api/v1/drawers/{drawer_id}/collab/goals': {'GET', 'POST'},
        '/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}': {'PATCH'},
        '/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/graph': {'GET'},
        '/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/tasks': {'POST'},
        '/api/v1/drawers/{drawer_id}/collab/tasks/{task_id}': {'PATCH', 'DELETE'},
        '/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/edges': {'POST'},
        '/api/v1/drawers/{drawer_id}/collab/edges/{edge_id}': {'DELETE'},
        '/api/v1/drawers/{drawer_id}/collab/proposals': {'GET', 'POST'},
        '/api/v1/drawers/{drawer_id}/collab/proposals/{proposal_id}/decide': {'POST'},
        '/api/v1/drawers/{drawer_id}/chat/messages': {'GET', 'POST'},
    }
    for path, methods in expected.items():
        assert path in route_methods, f'Route missing: {path}'
        assert methods <= route_methods[path], f'Methods missing for {path}: {methods - route_methods[path]}'


def test_kernel_has_no_langgraph_import_and_scopes_fail_closed():
    for py_file in (KERNEL_ROOT / 'app').rglob('*.py'):
        tree = ast.parse(py_file.read_text(encoding='utf-8'), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split('.')[0] != 'langgraph', str(py_file)
            elif isinstance(node, ast.ImportFrom):
                assert (node.module or '').split('.')[0] != 'langgraph', str(py_file)

    scopes = {item['scope_key']: item for item in AGENT_CAPABILITY_SCOPES}
    for key in ('collab:read', 'collab:propose', 'collab:write'):
        assert key in scopes
        assert scopes[key]['default_enabled'] is False


# ---------------------------------------------------------------------------
# 2. DAG Cycle Detection & Cross-Space / Cross-Goal Edge Rejection
# ---------------------------------------------------------------------------

def test_would_create_cycle_detects_self_direct_indirect_and_allows_diamond():
    a, b, c, d = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    assert collab_service.would_create_cycle([], a, a) is True
    assert collab_service.would_create_cycle([(a, b)], b, a) is True
    assert collab_service.would_create_cycle([(a, b), (b, c)], c, a) is True
    assert collab_service.would_create_cycle([(a, b), (a, c), (b, d)], c, d) is False
    assert collab_service.would_create_cycle([(a, b), (a, c), (b, d), (c, d)], d, a) is True


@pytest.mark.asyncio
async def test_create_edge_validated_blocks_cross_space_cross_goal_duplicate_and_cycle():
    tenant_id = uuid.uuid4()
    drawer_id = uuid.uuid4()
    other_drawer_id = uuid.uuid4()
    goal_id = uuid.uuid4()
    other_goal_id = uuid.uuid4()
    t1, t2 = uuid.uuid4(), uuid.uuid4()

    db = _make_db_mock()
    db.scalar = AsyncMock(return_value=goal_id)
    # Self-loop
    with pytest.raises(HTTPException) as exc_self:
        await collab_service.create_edge_validated(
            db, tenant_id=tenant_id, drawer_id=drawer_id, goal_id=goal_id, from_task_id=t1, to_task_id=t1,
        )
    assert exc_self.value.status_code == 400

    # Cross-drawer rejected
    db.execute = AsyncMock(return_value=_ExecuteResult(rows=[
        SimpleNamespace(id=t1, tenant_id=tenant_id, drawer_id=drawer_id, goal_id=goal_id),
        SimpleNamespace(id=t2, tenant_id=tenant_id, drawer_id=other_drawer_id, goal_id=goal_id),
    ]))
    with pytest.raises(HTTPException) as exc_drawer:
        await collab_service.create_edge_validated(
            db, tenant_id=tenant_id, drawer_id=drawer_id, goal_id=goal_id, from_task_id=t1, to_task_id=t2,
        )
    assert exc_drawer.value.status_code == 400

    # Cross-goal rejected
    db.execute = AsyncMock(return_value=_ExecuteResult(rows=[
        SimpleNamespace(id=t1, tenant_id=tenant_id, drawer_id=drawer_id, goal_id=goal_id),
        SimpleNamespace(id=t2, tenant_id=tenant_id, drawer_id=drawer_id, goal_id=other_goal_id),
    ]))
    with pytest.raises(HTTPException) as exc_goal:
        await collab_service.create_edge_validated(
            db, tenant_id=tenant_id, drawer_id=drawer_id, goal_id=goal_id, from_task_id=t1, to_task_id=t2,
        )
    assert exc_goal.value.status_code == 400

    # Duplicate rejected (409)
    task_rows = [
        SimpleNamespace(id=t1, tenant_id=tenant_id, drawer_id=drawer_id, goal_id=goal_id),
        SimpleNamespace(id=t2, tenant_id=tenant_id, drawer_id=drawer_id, goal_id=goal_id),
    ]
    db.execute = AsyncMock(side_effect=[
        _ExecuteResult(rows=task_rows),
        _ExecuteResult(rows=[(t1, t2)]),
    ])
    with pytest.raises(HTTPException) as exc_dup:
        await collab_service.create_edge_validated(
            db, tenant_id=tenant_id, drawer_id=drawer_id, goal_id=goal_id, from_task_id=t1, to_task_id=t2,
        )
    assert exc_dup.value.status_code == 409

    # Cycle A->B->A rejected (400)
    db.execute = AsyncMock(side_effect=[
        _ExecuteResult(rows=task_rows),
        _ExecuteResult(rows=[(t2, t1)]),
    ])
    with pytest.raises(HTTPException) as exc_cycle:
        await collab_service.create_edge_validated(
            db, tenant_id=tenant_id, drawer_id=drawer_id, goal_id=goal_id, from_task_id=t1, to_task_id=t2,
        )
    assert exc_cycle.value.status_code == 400
    assert '环路' in exc_cycle.value.detail


# ---------------------------------------------------------------------------
# 3. Downstream Unlock Event & Idempotency
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_unlock_downstream_tasks_waits_for_all_preds_and_is_idempotent():
    tenant_id = uuid.uuid4()
    owner_id = uuid.uuid4()
    assignee_id = uuid.uuid4()
    drawer = _make_drawer(tenant_id=tenant_id, owner_user_id=owner_id)
    goal_id = uuid.uuid4()

    pred_a = SimpleNamespace(
        id=uuid.uuid4(), tenant_id=tenant_id, drawer_id=drawer.id, goal_id=goal_id,
        title='上游A', status='done', version=2,
    )
    pred_b = SimpleNamespace(
        id=uuid.uuid4(), tenant_id=tenant_id, drawer_id=drawer.id, goal_id=goal_id,
        title='上游B', status='done', version=2,
    )
    downstream = SimpleNamespace(
        id=uuid.uuid4(), tenant_id=tenant_id, drawer_id=drawer.id, goal_id=goal_id,
        title='下游C', status='blocked', assignee_user_id=assignee_id, version=1, updated_at=None,
    )
    goal = SimpleNamespace(id=goal_id, owner_user_id=owner_id)

    # Case 1: Only one of two predecessors is done -> must NOT unlock
    db1 = _make_db_mock()
    db1.execute = AsyncMock(side_effect=[
        _ExecuteResult(rows=[SimpleNamespace(to_task_id=downstream.id)]),
        _ExecuteResult(rows=[downstream]),
        _ExecuteResult(rows=[pred_a.id, pred_b.id]),
        _ExecuteResult(rows=['done', 'todo']),
    ])
    db1.scalar = AsyncMock(return_value=goal)
    unblocked1 = await collab_service.unlock_downstream_tasks(
        db1, drawer=drawer, completed_task=pred_a, actor_user_id=owner_id,
    )
    assert unblocked1 == []
    assert downstream.status == 'blocked'
    assert db1.added == []

    # Case 2: All predecessors are done -> transitions blocked->todo & emits 1 EventDelivery
    db2 = _make_db_mock()
    db2.execute = AsyncMock(side_effect=[
        _ExecuteResult(rows=[SimpleNamespace(to_task_id=downstream.id)]),
        _ExecuteResult(rows=[downstream]),
        _ExecuteResult(rows=[pred_a.id, pred_b.id]),
        _ExecuteResult(rows=['done', 'done']),
        _ExecuteResult(rows=[]),  # collab_task_assignees rows for downstream (legacy single assignee fallback)
    ])
    db2.scalar = AsyncMock(side_effect=[
        goal,
        None,  # No existing EventDelivery yet
        SimpleNamespace(id=assignee_id, tenant_id=tenant_id, status='active'),
    ])
    with patch.object(
        collab_service,
        'resolve_drawer_access',
        new=AsyncMock(return_value=ResolvedCapabilities(has_access=True, effective_role='editor', capabilities={'view_meta'})),
    ):
        unblocked2 = await collab_service.unlock_downstream_tasks(
            db2, drawer=drawer, completed_task=pred_b, actor_user_id=owner_id,
        )
    assert unblocked2 == [downstream.id]
    assert downstream.status == 'todo'
    assert downstream.version == 2
    deliveries = [obj for obj in db2.added if isinstance(obj, EventDelivery)]
    assert len(deliveries) == 1
    expected_idem = f'unblock:{downstream.id}:{pred_b.id}'
    assert deliveries[0].event_type == 'collab.task.unblocked'
    assert len(deliveries[0].event_id) <= 64
    assert deliveries[0].payload_json['idempotency_key'] == expected_idem
    assert deliveries[0].recipient_user_id == assignee_id

    # Case 3: Triggering again for the same (downstream, pred_b) finds existing delivery -> idempotent
    # Even if downstream was manually moved back to blocked, re-triggering must NOT mutate status/version.
    downstream.status = 'blocked'
    downstream.version = 5
    db3 = _make_db_mock()
    db3.execute = AsyncMock(side_effect=[
        _ExecuteResult(rows=[SimpleNamespace(to_task_id=downstream.id)]),
        _ExecuteResult(rows=[downstream]),
        _ExecuteResult(rows=[pred_a.id, pred_b.id]),
        _ExecuteResult(rows=['done', 'done']),
    ])
    db3.scalar = AsyncMock(side_effect=[
        goal,
        uuid.uuid4(),  # Already exists in event_deliveries!
    ])
    unblocked3 = await collab_service.unlock_downstream_tasks(
        db3, drawer=drawer, completed_task=pred_b, actor_user_id=owner_id,
    )
    assert unblocked3 == []
    assert downstream.status == 'blocked'
    assert downstream.version == 5
    assert db3.added == []


# ---------------------------------------------------------------------------
# 4. PlanChangeProposal: Idempotency, Expiry 409, Human-Only Gate, Dual Audit
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_proposal_idempotent_create_and_cross_drawer_conflict():
    tenant_id = uuid.uuid4()
    drawer = _make_drawer(tenant_id=tenant_id)
    principal = _make_principal(tenant_id=tenant_id)
    ctx = collab_service.AuthorizedCollabContext(
        drawer=drawer,
        access=ResolvedCapabilities(has_access=True, effective_role='owner', capabilities={'view_meta', 'edit_own'}),
    )
    goal = SimpleNamespace(id=uuid.uuid4(), tenant_id=tenant_id, drawer_id=drawer.id)
    existing = PlanChangeProposal(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        drawer_id=drawer.id,
        goal_id=goal.id,
        idempotency_key='idem-001',
        summary='已存在提案',
        changes_json=[{'op': 'create_task', 'after': {'title': 'T1'}}],
        status='pending',
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        counter_note='',
        created_by_user_id=principal.user.id,
    )

    db = _make_db_mock()
    db.execute = AsyncMock(return_value=_ExecuteResult(scalar_one=existing))
    prop, created = await collab_service.create_proposal_idempotent(
        db, ctx=ctx, principal=principal, goal=goal, run_id='run-1',
        idempotency_key='idem-001', summary='重复提交',
        changes_json=[{'op': 'create_task', 'after': {'title': 'T1'}}], expires_at=None,
    )
    assert created is False
    assert prop.id == existing.id
    assert db.added == []

    # Same idempotency_key belonging to another drawer -> 409 Conflict (never leak)
    foreign_existing = SimpleNamespace(
        id=uuid.uuid4(), tenant_id=tenant_id, drawer_id=uuid.uuid4(), goal_id=goal.id,
    )
    db.execute = AsyncMock(return_value=_ExecuteResult(scalar_one=foreign_existing))
    with pytest.raises(HTTPException) as exc_conflict:
        await collab_service.create_proposal_idempotent(
            db, ctx=ctx, principal=principal, goal=goal, run_id='run-1',
            idempotency_key='idem-001', summary='冲突',
            changes_json=[{'op': 'create_task', 'after': {'title': 'T1'}}], expires_at=None,
        )
    assert exc_conflict.value.status_code == 409


@pytest.mark.asyncio
async def test_proposal_expired_returns_409_marks_expired_and_leaves_plan_untouched():
    tenant_id = uuid.uuid4()
    drawer = _make_drawer(tenant_id=tenant_id)
    principal = _make_principal(tenant_id=tenant_id)
    ctx = collab_service.AuthorizedCollabContext(
        drawer=drawer,
        access=ResolvedCapabilities(has_access=True, effective_role='owner', capabilities={'view_meta', 'edit_own'}),
    )
    expired_prop = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        drawer_id=drawer.id,
        goal_id=uuid.uuid4(),
        run_id='run-exp',
        summary='过期提案',
        changes_json=[{'op': 'create_task', 'after': {'title': '不应创建'}}],
        status='pending',
        expires_at=datetime.now(timezone.utc) - timedelta(minutes=5),
        counter_note='',
        created_by_user_id=principal.user.id,
        created_by_agent_token_id=uuid.uuid4(),
        delegation_grant_id=uuid.uuid4(),
        decided_by_user_id=None,
        decided_at=None,
    )
    db = _make_db_mock()
    goal_obj = SimpleNamespace(id=expired_prop.goal_id, status='active')
    db.scalar = AsyncMock(side_effect=[expired_prop, goal_obj, None])

    with (
        patch.object(collab_service, '_apply_proposal_changes', new=AsyncMock()) as apply_mock,
        patch.object(collab_service, 'record_audit', new=AsyncMock()) as audit_mock,
        pytest.raises(HTTPException) as exc,
    ):
        await collab_service.decide_proposal(
            db, ctx=ctx, principal=principal, proposal_id=expired_prop.id, action='approve',
        )
    assert exc.value.status_code == 409
    assert expired_prop.status == 'expired'
    apply_mock.assert_not_awaited()
    assert audit_mock.await_args.kwargs['result'] == 'denied_expired'
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_expire_overdue_proposals_marks_expired_and_syncs_chat_card():
    """Overdue pending proposals must not stay `pending` invisibly while hiding from graph.proposals_pending."""
    tenant_id = uuid.uuid4()
    drawer_id = uuid.uuid4()
    overlapping_card = SimpleNamespace(
        payload_json={'proposal_id': 'x', 'proposal_status': 'pending'},
    )
    overdue = SimpleNamespace(
        id=uuid.uuid4(), tenant_id=tenant_id, drawer_id=drawer_id, goal_id=uuid.uuid4(),
        status='pending', expires_at=datetime.now(timezone.utc) - timedelta(minutes=1), counter_note='',
        decided_at=None,
    )
    db = _make_db_mock()
    db.execute = AsyncMock(return_value=_ExecuteResult(rows=[overdue]))
    db.scalar = AsyncMock(return_value=overlapping_card)

    count = await collab_service.expire_overdue_proposals(db, tenant_id=tenant_id, drawer_id=drawer_id, goal_id=overdue.goal_id)

    assert count == 1
    assert overdue.status == 'expired'
    assert overlapping_card.payload_json['proposal_status'] == 'expired'
    db.flush.assert_awaited()

    # Nothing overdue -> no flush and zero changes (read path stays cheap)
    db2 = _make_db_mock()
    db2.execute = AsyncMock(return_value=_ExecuteResult(rows=[]))
    assert await collab_service.expire_overdue_proposals(db2, tenant_id=tenant_id, drawer_id=drawer_id) == 0
    db2.flush.assert_not_awaited()


@pytest.mark.asyncio
async def test_proposal_decide_blocks_agent_self_approval_and_records_dual_signature_on_human_approve():
    tenant_id = uuid.uuid4()
    drawer = _make_drawer(tenant_id=tenant_id)
    agent_token_id = uuid.uuid4()
    grant_id = uuid.uuid4()

    # 1) Agent token attempting to approve -> 403
    agent_principal = _make_principal(
        tenant_id=tenant_id,
        auth_mode='agent_api',
        agent_token=SimpleNamespace(id=agent_token_id, agent_type='hermes'),
    )
    ctx = collab_service.AuthorizedCollabContext(
        drawer=drawer,
        access=ResolvedCapabilities(has_access=True, effective_role='editor', capabilities={'view_meta', 'edit_own'}),
        delegation_grant=SimpleNamespace(id=grant_id),
    )
    db_agent = _make_db_mock()
    with (
        patch.object(collab_service, 'record_audit', new=AsyncMock()) as audit_mock,
        pytest.raises(HTTPException) as exc_403,
    ):
        await collab_service.decide_proposal(
            db_agent, ctx=ctx, principal=agent_principal, proposal_id=uuid.uuid4(), action='approve',
        )
    assert exc_403.value.status_code == 403
    assert audit_mock.await_args.kwargs['result'] == 'denied_delegation'

    # 2) Human Web user approving an agent-drafted proposal -> dual-signed audit + collab.proposal.decided event
    human_principal = _make_principal(tenant_id=tenant_id, auth_mode='web_session')
    proposal = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        drawer_id=drawer.id,
        goal_id=uuid.uuid4(),
        run_id='run-ok',
        summary='拆解为两步任务',
        changes_json=[{'op': 'create_task', 'after': {'title': '第一步'}}],
        status='pending',
        expires_at=datetime.now(timezone.utc) + timedelta(hours=2),
        counter_note='',
        created_by_user_id=human_principal.user.id,
        created_by_agent_token_id=agent_token_id,
        delegation_grant_id=grant_id,
        decided_by_user_id=None,
        decided_at=None,
    )
    db_ok = _make_db_mock()
    goal_ok = SimpleNamespace(id=proposal.goal_id, status='active')
    db_ok.scalar = AsyncMock(side_effect=[proposal, goal_ok, None])

    with (
        patch.object(collab_service, '_apply_proposal_changes', new=AsyncMock(return_value=[])) as apply_mock,
        patch.object(collab_service, 'record_audit', new=AsyncMock()) as audit_mock,
        patch.object(collab_service, 'resolve_related_recipients', new=AsyncMock(return_value=[human_principal.user.id])),
        patch.object(collab_service, 'publish_event', new=AsyncMock()) as pub_mock,
    ):
        result = await collab_service.decide_proposal(
            db_ok, ctx=ctx, principal=human_principal, proposal_id=proposal.id, action='approve',
        )
    assert result.status == 'approved'
    assert result.decided_by_user_id == human_principal.user.id
    apply_mock.assert_awaited_once()
    audit_kwargs = audit_mock.await_args.kwargs
    assert audit_kwargs['actor_user_id'] == human_principal.user.id
    assert audit_kwargs['agent_token_id'] == agent_token_id
    assert audit_kwargs['delegation_grant_id'] == grant_id
    assert pub_mock.await_args.kwargs['event_type'] == 'collab.proposal.decided'


# ---------------------------------------------------------------------------
# 5. Personal Rejection, Real-Time ACL, Privacy Exit Gate, and SpaceChat 6 Boundaries
# ---------------------------------------------------------------------------

def test_strictest_privacy_mode_ordering_and_fail_closed():
    assert collab_service.strictest_privacy_mode(['cloud_allowed']) == 'cloud_allowed'
    assert collab_service.strictest_privacy_mode(['cloud_allowed', 'local_only']) == 'local_only'
    assert collab_service.strictest_privacy_mode(['cloud_allowed', 'local_only', 'disabled']) == 'disabled'
    assert collab_service.strictest_privacy_mode(['cloud_allowed', 'unexpected_value']) == 'disabled'


@pytest.mark.asyncio
async def test_authorize_rejects_personal_non_collab_kicked_and_privacy_violations():
    tenant_id = uuid.uuid4()
    principal = _make_principal(tenant_id=tenant_id)
    db = _make_db_mock()

    # Personal drawer always rejected (403)
    personal_drawer = _make_drawer(tenant_id=tenant_id, drawer_type='personal')
    db.scalar = AsyncMock(return_value=personal_drawer)
    with pytest.raises(HTTPException) as exc_personal:
        await collab_service.authorize_collab_drawer(
            db, principal, drawer_id=personal_drawer.id,
            required_capability='view_meta', agent_scope='collab:read',
            audit_action='collab.goal.list', audit_target_type='collab_goal',
        )
    assert exc_personal.value.status_code == 403
    assert '个人私有空间' in exc_personal.value.detail

    with pytest.raises(HTTPException) as exc_room_personal:
        await collab_service.get_or_create_space_chat_room(db, drawer=personal_drawer)
    assert exc_room_personal.value.status_code == 403

    # Non-collab (company_public) rejected (403)
    public_drawer = _make_drawer(tenant_id=tenant_id, drawer_type='company_public')
    db.scalar = AsyncMock(return_value=public_drawer)
    with pytest.raises(HTTPException) as exc_pub:
        await collab_service.authorize_collab_drawer(
            db, principal, drawer_id=public_drawer.id,
            required_capability='view_meta', agent_scope='collab:read',
            audit_action='collab.goal.list', audit_target_type='collab_goal',
        )
    assert exc_pub.value.status_code == 403

    # Kicked member / revoked ACL gets immediate 403
    collab_drawer = _make_drawer(tenant_id=tenant_id, drawer_type='collab', ai_privacy_mode='cloud_allowed')
    db.scalar = AsyncMock(return_value=collab_drawer)
    with (
        patch.object(
            collab_service, 'resolve_drawer_access', new=AsyncMock(return_value=ResolvedCapabilities(has_access=False)),
        ),
        pytest.raises(HTTPException) as exc_kicked,
    ):
        await collab_service.authorize_collab_drawer(
            db, principal, drawer_id=collab_drawer.id,
            required_capability='view_meta', agent_scope='collab:read',
            audit_action='collab.goal.list', audit_target_type='collab_goal',
        )
    assert exc_kicked.value.status_code == 403

    # disabled drawer: Human Web user allowed, Agent Token blocked (403 + denied_privacy)
    disabled_drawer = _make_drawer(tenant_id=tenant_id, drawer_type='collab', ai_privacy_mode='disabled')
    db.scalar = AsyncMock(return_value=disabled_drawer)
    editor_acc = ResolvedCapabilities(has_access=True, effective_role='editor', capabilities={'view_meta', 'edit_own'})
    with patch.object(collab_service, 'resolve_drawer_access', new=AsyncMock(return_value=editor_acc)):
        human_ctx = await collab_service.authorize_collab_drawer(
            db, principal, drawer_id=disabled_drawer.id,
            required_capability='view_meta', agent_scope='collab:read',
            audit_action='collab.goal.list', audit_target_type='collab_goal',
        )
        assert human_ctx.drawer.id == disabled_drawer.id

    agent_principal = _make_principal(
        tenant_id=tenant_id, auth_mode='agent_api',
        agent_token=SimpleNamespace(id=uuid.uuid4(), agent_type='hermes'),
    )
    with (
        patch.object(collab_service, 'resolve_drawer_access', new=AsyncMock(return_value=editor_acc)),
        patch.object(collab_service, 'require_agent_delegation', new=AsyncMock(return_value=SimpleNamespace(id=uuid.uuid4()))),
        patch.object(collab_service, 'record_audit', new=AsyncMock()) as audit_mock,
        pytest.raises(HTTPException) as exc_disabled,
    ):
        await collab_service.authorize_collab_drawer(
            db, agent_principal, drawer_id=disabled_drawer.id,
            required_capability='view_meta', agent_scope='collab:read',
            audit_action='collab.goal.list', audit_target_type='collab_goal',
        )
    assert exc_disabled.value.status_code == 403
    assert audit_mock.await_args.kwargs['result'] == 'denied_privacy'

    # local_only drawer: cloud model blocked, local_private allowed, external override blocked
    local_drawer = _make_drawer(tenant_id=tenant_id, drawer_type='collab', ai_privacy_mode='local_only')
    db.scalar = AsyncMock(return_value=local_drawer)
    with (
        patch.object(collab_service, 'resolve_drawer_access', new=AsyncMock(return_value=editor_acc)),
        patch.object(collab_service, 'require_agent_delegation', new=AsyncMock(return_value=SimpleNamespace(id=uuid.uuid4()))),
        patch.object(collab_service, '_default_tenant_text_provider', new=AsyncMock(return_value=SimpleNamespace(is_local_private=False))),
        patch.object(collab_service, 'record_audit', new=AsyncMock()) as audit_mock,
        pytest.raises(HTTPException) as exc_local_cloud,
    ):
        await collab_service.authorize_collab_drawer(
            db, agent_principal, drawer_id=local_drawer.id,
            required_capability='view_meta', agent_scope='collab:read',
            audit_action='collab.goal.list', audit_target_type='collab_goal',
        )
    assert exc_local_cloud.value.status_code == 403
    assert audit_mock.await_args.kwargs['result'] == 'denied_privacy'

    with (
        patch.object(collab_service, 'resolve_drawer_access', new=AsyncMock(return_value=editor_acc)),
        patch.object(collab_service, 'require_agent_delegation', new=AsyncMock(return_value=SimpleNamespace(id=uuid.uuid4()))),
        patch.object(collab_service, '_default_tenant_text_provider', new=AsyncMock(return_value=SimpleNamespace(is_local_private=True))),
        patch.object(collab_service, 'record_audit', new=AsyncMock()),
    ):
        ok_ctx = await collab_service.authorize_collab_drawer(
            db, agent_principal, drawer_id=local_drawer.id,
            required_capability='view_meta', agent_scope='collab:read',
            audit_action='collab.goal.list', audit_target_type='collab_goal',
            x_model_source='kernel_default',
        )
        assert ok_ctx.drawer.id == local_drawer.id

        with pytest.raises(HTTPException) as exc_local_ext:
            await collab_service.authorize_collab_drawer(
                db, agent_principal, drawer_id=local_drawer.id,
                required_capability='view_meta', agent_scope='collab:read',
                audit_action='collab.goal.list', audit_target_type='collab_goal',
                x_model_source='external',
            )
        assert exc_local_ext.value.status_code == 403


def test_space_chat_schema_enforces_6_boundaries_and_rejects_extra_fields():
    msg = SpaceChatMessageCreate(msg_type='text', content_text='@助手 帮我拆任务', mentions_assistant=True)
    assert msg.mentions_assistant is True

    with pytest.raises(ValidationError):
        SpaceChatMessageCreate(msg_type='text', content_text='   ')

    with pytest.raises(ValidationError):
        SpaceChatMessageCreate.model_validate({
            'msg_type': 'text',
            'content_text': 'hi',
            'sticker_pack_id': 'banned_social_field',
        })

    with pytest.raises(ValidationError):
        SpaceChatMessageCreate.model_validate({
            'msg_type': 'video_call',
            'content_text': 'call',
        })


@pytest.mark.asyncio
async def test_space_chat_post_forbids_user_spoofing_system_event_and_promotes_mention():
    tenant_id = uuid.uuid4()
    drawer = _make_drawer(tenant_id=tenant_id, drawer_type='collab', ai_privacy_mode='cloud_allowed')
    principal = _make_principal(tenant_id=tenant_id, auth_mode='web_session')
    ctx = collab_service.AuthorizedCollabContext(
        drawer=drawer,
        access=ResolvedCapabilities(has_access=True, effective_role='editor', capabilities={'view_meta', 'edit_own'}),
    )
    db = _make_db_mock()
    room = SimpleNamespace(id=uuid.uuid4(), tenant_id=tenant_id, drawer_id=drawer.id)

    # Regular user attempting system_event -> 403
    with (
        patch.object(space_chat_routes, 'authorize_collab_drawer', new=AsyncMock(return_value=ctx)),
        pytest.raises(HTTPException) as exc_sys,
    ):
        await space_chat_routes.post_space_chat_message(
            drawer_id=drawer.id,
            body=SpaceChatMessageCreate(msg_type='system_event', content_text='fake'),
            principal=principal,
            db=db,
            x_service_token=None,
            x_model_source=None,
        )
    assert exc_sys.value.status_code == 403

    # @助手 mention promotes text -> ai_command and prevents sender_type spoofing
    with (
        patch.object(space_chat_routes, 'authorize_collab_drawer', new=AsyncMock(return_value=ctx)) as auth_mock,
        patch.object(space_chat_routes, 'get_or_create_space_chat_room', new=AsyncMock(return_value=room)),
        patch.object(space_chat_routes, 'validate_space_chat_payload', new=AsyncMock(return_value={})),
        patch.object(space_chat_routes, 'record_audit', new=AsyncMock()),
        patch.object(space_chat_routes, 'resolve_related_recipients', new=AsyncMock(return_value=[principal.user.id])),
        patch.object(space_chat_routes, 'publish_event', new=AsyncMock()) as pub_mock,
    ):
        out = await space_chat_routes.post_space_chat_message(
            drawer_id=drawer.id,
            body=SpaceChatMessageCreate(
                msg_type='text',
                content_text='@助手 请帮我们拆分下周发布计划',
                mentions_assistant=True,
                sender_type='system',  # Must be ignored for normal Web users
            ),
            principal=principal,
            db=db,
            x_service_token=None,
            x_model_source=None,
        )
    assert auth_mock.await_args.kwargs['require_ai_privacy_check'] is True
    assert out.msg_type == 'ai_command'
    assert out.sender_type == 'user'
    assert out.payload_json['mentions_assistant'] is True
    assert pub_mock.await_args.kwargs['event_type'] == 'collab.chat.assistant_mentioned'


@pytest.mark.asyncio
async def test_space_chat_post_structured_slash_command_is_not_marked_as_assistant_mention():
    tenant_id = uuid.uuid4()
    drawer = _make_drawer(tenant_id=tenant_id, drawer_type='collab', ai_privacy_mode='cloud_allowed')
    principal = _make_principal(tenant_id=tenant_id, auth_mode='web_session')
    ctx = collab_service.AuthorizedCollabContext(
        drawer=drawer,
        access=ResolvedCapabilities(has_access=True, effective_role='editor', capabilities={'view_meta', 'edit_own'}),
    )
    db = _make_db_mock()
    room = SimpleNamespace(id=uuid.uuid4(), tenant_id=tenant_id, drawer_id=drawer.id)
    cleaned = {
        'commands': [{
            'id': 'progress-report', 'kind': 'command', 'label': '进度汇报',
            'trigger': '/', 'invokes_assistant': True,
        }],
    }
    with (
        patch.object(space_chat_routes, 'authorize_collab_drawer', new=AsyncMock(return_value=ctx)) as auth_mock,
        patch.object(space_chat_routes, 'get_or_create_space_chat_room', new=AsyncMock(return_value=room)),
        patch.object(space_chat_routes, 'validate_space_chat_payload', new=AsyncMock(return_value=cleaned)),
        patch.object(space_chat_routes, 'record_audit', new=AsyncMock()),
        patch.object(space_chat_routes, 'resolve_related_recipients', new=AsyncMock(return_value=[principal.user.id])),
        patch.object(space_chat_routes, 'publish_event', new=AsyncMock()) as pub_mock,
    ):
        out = await space_chat_routes.post_space_chat_message(
            drawer_id=drawer.id,
            body=SpaceChatMessageCreate(msg_type='ai_command', content_text='/进度汇报'),
            principal=principal,
            db=db,
            x_service_token=None,
            x_model_source=None,
        )
    assert auth_mock.await_args.kwargs['require_ai_privacy_check'] is True
    assert out.msg_type == 'ai_command'
    assert out.payload_json['mentions_assistant'] is False
    assert out.payload_json['commands'][0]['id'] == 'progress-report'
    pub_mock.assert_not_awaited()
    # Slash skill tokens (kind='skill') must behave the same as built-in commands.
    assert space_chat_routes._has_structured_slash_commands(
        {'commands': [{'id': 'skill-1', 'kind': 'skill', 'trigger': '/'}]}
    ) is True


@pytest.mark.asyncio
async def test_space_chat_post_legacy_ai_command_without_structured_commands_keeps_assistant_mention():
    tenant_id = uuid.uuid4()
    drawer = _make_drawer(tenant_id=tenant_id, drawer_type='collab', ai_privacy_mode='cloud_allowed')
    principal = _make_principal(tenant_id=tenant_id, auth_mode='web_session')
    ctx = collab_service.AuthorizedCollabContext(
        drawer=drawer,
        access=ResolvedCapabilities(has_access=True, effective_role='editor', capabilities={'view_meta', 'edit_own'}),
    )
    db = _make_db_mock()
    room = SimpleNamespace(id=uuid.uuid4(), tenant_id=tenant_id, drawer_id=drawer.id)
    with (
        patch.object(space_chat_routes, 'authorize_collab_drawer', new=AsyncMock(return_value=ctx)),
        patch.object(space_chat_routes, 'get_or_create_space_chat_room', new=AsyncMock(return_value=room)),
        patch.object(space_chat_routes, 'validate_space_chat_payload', new=AsyncMock(return_value={})),
        patch.object(space_chat_routes, 'record_audit', new=AsyncMock()),
        patch.object(space_chat_routes, 'resolve_related_recipients', new=AsyncMock(return_value=[principal.user.id])),
        patch.object(space_chat_routes, 'publish_event', new=AsyncMock()) as pub_mock,
    ):
        out = await space_chat_routes.post_space_chat_message(
            drawer_id=drawer.id,
            body=SpaceChatMessageCreate(msg_type='ai_command', content_text='@助手 汇总进展'),
            principal=principal,
            db=db,
            x_service_token=None,
            x_model_source=None,
        )
    assert out.payload_json['mentions_assistant'] is True
    assert pub_mock.await_args.kwargs['event_type'] == 'collab.chat.assistant_mentioned'


@pytest.mark.asyncio
async def test_apply_proposal_changes_supports_temp_ids_and_validates_dag_edges():
    tenant_id = uuid.uuid4()
    drawer = _make_drawer(tenant_id=tenant_id)
    principal = _make_principal(tenant_id=tenant_id)
    goal_id = uuid.uuid4()

    proposal = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        drawer_id=drawer.id,
        goal_id=goal_id,
        created_by_user_id=principal.user.id,
        created_by_agent_token_id=uuid.uuid4(),
        changes_json=[
            {'op': 'create_task', 'task_id': 'tmp_1', 'after': {'title': '需求调研'}},
            {'op': 'create_task', 'task_id': 'tmp_2', 'after': {'title': '方案评审'}},
            {'op': 'add_edge', 'after': {'from_task_id': 'tmp_1', 'to_task_id': 'tmp_2'}},
        ],
    )
    db = _make_db_mock()
    captured_edges: list[tuple[uuid.UUID, uuid.UUID]] = []

    async def _fake_create_edge(db_arg, *, tenant_id, drawer_id, goal_id, from_task_id, to_task_id):
        captured_edges.append((from_task_id, to_task_id))
        return SimpleNamespace(id=uuid.uuid4(), from_task_id=from_task_id, to_task_id=to_task_id)

    with patch.object(collab_service, 'create_edge_validated', new=AsyncMock(side_effect=_fake_create_edge)):
        unblocked = await collab_service._apply_proposal_changes(
            db, drawer=drawer, proposal=proposal, decider=principal,
        )
    assert unblocked == []
    assert len(db.added) == 2
    assert db.added[0].source_kind == 'ai_breakdown'
    assert captured_edges == [(db.added[0].id, db.added[1].id)]


@pytest.mark.asyncio
async def test_http_asgi_routes_validate_and_enforce_personal_and_extra_field_blocks():
    from httpx import ASGITransport, AsyncClient
    from app.api.deps import get_current_principal
    from app.db.session import get_db

    tenant_id = uuid.uuid4()
    principal = _make_principal(tenant_id=tenant_id)
    personal_drawer = _make_drawer(tenant_id=tenant_id, drawer_type='personal')
    db = _make_db_mock()
    db.scalar = AsyncMock(return_value=personal_drawer)

    async def _override_principal():
        return principal

    async def _override_db():
        yield db

    app.dependency_overrides[get_current_principal] = _override_principal
    app.dependency_overrides[get_db] = _override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as ac:
            r_goals = await ac.get(f'/api/v1/drawers/{personal_drawer.id}/collab/goals')
            assert r_goals.status_code == 403

            r_chat = await ac.get(f'/api/v1/drawers/{personal_drawer.id}/chat/messages')
            assert r_chat.status_code == 403

            r_bad_social = await ac.post(
                f'/api/v1/drawers/{personal_drawer.id}/chat/messages',
                json={'msg_type': 'text', 'content_text': 'hi', 'moments_feed': True},
            )
            assert r_bad_social.status_code == 422

            r_blank_goal = await ac.post(
                f'/api/v1/drawers/{personal_drawer.id}/collab/goals',
                json={'title': '   '},
            )
            assert r_blank_goal.status_code == 422
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_resolve_parent_asset_origin_validates_same_drawer_and_acl():
    tenant_id = uuid.uuid4()
    drawer = _make_drawer(tenant_id=tenant_id)
    principal = _make_principal(tenant_id=tenant_id)
    asset_id = uuid.uuid4()
    origin_id = uuid.uuid4()

    db = _make_db_mock()
    # Missing / cross-drawer asset -> 400
    db.scalar = AsyncMock(return_value=None)
    with pytest.raises(HTTPException) as exc_400:
        await collab_service.resolve_parent_asset_origin(
            db, drawer=drawer, principal=principal, parent_asset_id=asset_id, explicit_origin_id=None,
        )
    assert exc_400.value.status_code == 400

    # Asset exists but user lacks view_meta -> 403
    asset = SimpleNamespace(id=asset_id, drawer_id=drawer.id, tenant_id=tenant_id, origin_id=origin_id, is_deleted=False)
    db.scalar = AsyncMock(return_value=asset)
    with (
        patch.object(
            collab_service, 'resolve_asset_access', new=AsyncMock(return_value=ResolvedCapabilities(has_access=False)),
        ),
        pytest.raises(HTTPException) as exc_403,
    ):
        await collab_service.resolve_parent_asset_origin(
            db, drawer=drawer, principal=principal, parent_asset_id=asset_id, explicit_origin_id=None,
        )
    assert exc_403.value.status_code == 403

    # Readable asset inherits origin_id when explicit_origin_id is omitted
    with patch.object(
        collab_service,
        'resolve_asset_access',
        new=AsyncMock(return_value=ResolvedCapabilities(has_access=True, effective_role='editor', capabilities={'view_meta'})),
    ):
        inherited = await collab_service.resolve_parent_asset_origin(
            db, drawer=drawer, principal=principal, parent_asset_id=asset_id, explicit_origin_id=None,
        )
    assert inherited == origin_id


def test_serialized_pydantic_models_strictly_match_contract_json_schemas():
    from app.schemas.collab import (
        CollabGoalGraphOut,
        CollabGoalOut,
        CollabTaskEdgeOut,
        CollabTaskOut,
        PlanChangeProposalOut,
        SpaceChatMessageListOut,
        SpaceChatMessageOut,
    )

    now = datetime.now(timezone.utc)
    tid, did, gid, uid, t1, t2, rid, mid, pid = (uuid.uuid4() for _ in range(9))

    goal = CollabGoalOut(
        id=gid, tenant_id=tid, drawer_id=did, title='G', description='',
        owner_user_id=uid, due_at=None, status='active', origin_id=None, created_at=now, updated_at=now,
    )
    task = CollabTaskOut(
        id=t1, tenant_id=tid, drawer_id=did, goal_id=gid, title='T1', description='',
        assignee_user_id=uid, status='todo', priority='medium', due_at=None, kanban_order=0,
        source_kind='manual', origin_id=None, parent_asset_id=None, version=1,
        created_by_user_id=uid, created_by_agent_token_id=None, created_at=now, updated_at=now,
    )
    edge = CollabTaskEdgeOut(id=uuid.uuid4(), tenant_id=tid, drawer_id=did, goal_id=gid, from_task_id=t1, to_task_id=t2, created_at=now)
    prop = PlanChangeProposalOut(
        id=pid, tenant_id=tid, drawer_id=did, goal_id=gid, run_id='run_1', idempotency_key='k1',
        summary='S', changes_json=[{'op': 'create_task', 'after': {'title': 'X'}}], status='pending',
        expires_at=now + timedelta(hours=1), counter_note='', created_by_user_id=uid,
        created_by_agent_token_id=None, delegation_grant_id=None, decided_by_user_id=None, decided_at=None, created_at=now,
    )
    graph = CollabGoalGraphOut(goal=goal, tasks=[task], edges=[edge], proposals_pending=[prop])
    msg = SpaceChatMessageOut(
        id=mid, tenant_id=tid, room_id=rid, drawer_id=did, sender_type='user',
        sender_user_id=uid, sender_agent_token_id=None, msg_type='text', content_text='hi',
        reply_to_message_id=None, payload_json={'mentions_assistant': False}, created_at=now,
    )
    msg_list = SpaceChatMessageListOut(room_id=rid, drawer_id=did, messages=[msg], next_cursor=None, has_more=False)

    def _check(obj: dict, schema: dict, root: dict | None = None):
        root = root or schema
        for r in schema.get('required', []):
            assert r in obj, f'missing {r}'
        props = schema.get('properties', {})
        if schema.get('additionalProperties') is False:
            assert set(obj.keys()) <= set(props.keys()), f'extra keys: {set(obj.keys()) - set(props.keys())}'

    gt_s = json.loads((CONTRACTS_DIR / 'collab-goal-task.schema.json').read_text(encoding='utf-8'))
    pr_s = json.loads((CONTRACTS_DIR / 'plan-change-proposal.schema.json').read_text(encoding='utf-8'))
    ch_s = json.loads((CONTRACTS_DIR / 'space-chat.schema.json').read_text(encoding='utf-8'))

    g_dump = graph.model_dump(mode='json')
    _check(g_dump, gt_s)
    _check(g_dump['goal'], gt_s['$defs']['CollabGoal'], gt_s)
    _check(g_dump['tasks'][0], gt_s['$defs']['CollabTask'], gt_s)
    _check(g_dump['edges'][0], gt_s['$defs']['CollabTaskEdge'], gt_s)
    _check(prop.model_dump(mode='json'), pr_s)
    _check(msg.model_dump(mode='json'), ch_s)
    _check(msg_list.model_dump(mode='json'), ch_s['$defs']['SpaceChatMessageListResponse'], ch_s)


def test_postgresql_dialect_ddl_and_alembic_upgrade_downgrade_sql():
    """Compile all 6 SQLAlchemy models with the real PostgreSQL dialect and verify Alembic downgrade DDL."""
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateTable

    dialect = postgresql.dialect()
    for table_name in (
        'collab_goals',
        'collab_tasks',
        'collab_task_edges',
        'plan_change_proposals',
        'space_chat_rooms',
        'space_chat_messages',
    ):
        table = Base.metadata.tables[table_name]
        ddl_sql = str(CreateTable(table).compile(dialect=dialect))
        assert f'CREATE TABLE {table_name}' in ddl_sql
        assert 'tenant_id UUID' in ddl_sql
        assert 'drawer_id UUID' in ddl_sql

    migration_src = (KERNEL_ROOT / 'alembic' / 'versions' / '20270101_collab_tasks_chat.py').read_text(encoding='utf-8')
    # Verify downgrade drops child tables before parent tables (FK safe order)
    pos_msg = migration_src.index('DROP TABLE IF EXISTS space_chat_messages')
    pos_room = migration_src.index('DROP TABLE IF EXISTS space_chat_rooms')
    pos_prop = migration_src.index('DROP TABLE IF EXISTS plan_change_proposals')
    pos_edge = migration_src.index('DROP TABLE IF EXISTS collab_task_edges')
    pos_task = migration_src.index('DROP TABLE IF EXISTS collab_tasks')
    pos_goal = migration_src.index('DROP TABLE IF EXISTS collab_goals')
    assert pos_msg < pos_room
    assert pos_edge < pos_task < pos_goal
    assert pos_prop < pos_goal


@pytest.mark.asyncio
async def test_all_14_http_endpoints_end_to_end_via_asgi_transport():
    """Invoke every single one of the 14 contract REST endpoints through FastAPI's real HTTP/ASGI pipeline."""
    from httpx import ASGITransport, AsyncClient
    from app.api.deps import get_current_principal
    from app.api.routes import collab as collab_routes
    from app.db.session import get_db

    now = datetime.now(timezone.utc)
    tenant_id = uuid.uuid4()
    principal = _make_principal(tenant_id=tenant_id)
    drawer = _make_drawer(tenant_id=tenant_id, drawer_type='collab', ai_privacy_mode='cloud_allowed', owner_user_id=principal.user.id)
    ctx = collab_service.AuthorizedCollabContext(
        drawer=drawer,
        access=ResolvedCapabilities(has_access=True, effective_role='owner', capabilities={'view_meta', 'edit_own', 'edit_any'}),
    )

    goal_id = uuid.uuid4()
    task_id = uuid.uuid4()
    task2_id = uuid.uuid4()
    edge_id = uuid.uuid4()
    prop_id = uuid.uuid4()
    room_id = uuid.uuid4()
    msg_id = uuid.uuid4()

    goal_obj = SimpleNamespace(
        id=goal_id, tenant_id=tenant_id, drawer_id=drawer.id, title='目标1', description='描述',
        owner_user_id=principal.user.id, due_at=now, status='active', origin_id=None, created_at=now, updated_at=now,
    )
    task_obj = SimpleNamespace(
        id=task_id, tenant_id=tenant_id, drawer_id=drawer.id, goal_id=goal_id, title='任务1', description='',
        assignee_user_id=principal.user.id, status='todo', priority='medium', due_at=now, kanban_order=0,
        source_kind='manual', origin_id=None, parent_asset_id=None, version=1,
        created_by_user_id=principal.user.id, created_by_agent_token_id=None, created_at=now, updated_at=now,
    )
    edge_obj = SimpleNamespace(
        id=edge_id, tenant_id=tenant_id, drawer_id=drawer.id, goal_id=goal_id,
        from_task_id=task_id, to_task_id=task2_id, created_at=now,
    )
    prop_obj = SimpleNamespace(
        id=prop_id, tenant_id=tenant_id, drawer_id=drawer.id, goal_id=goal_id, run_id='run_1',
        idempotency_key='idem-http-1', summary='提案1', changes_json=[{'op': 'create_task', 'after': {'title': '新任务'}}],
        status='pending', expires_at=now + timedelta(hours=1), counter_note='',
        created_by_user_id=principal.user.id, created_by_agent_token_id=None, delegation_grant_id=None,
        decided_by_user_id=None, decided_at=None, created_at=now,
    )
    room_obj = SimpleNamespace(id=room_id, tenant_id=tenant_id, drawer_id=drawer.id, created_at=now)
    msg_obj = SimpleNamespace(
        id=msg_id, tenant_id=tenant_id, room_id=room_id, drawer_id=drawer.id, sender_type='user',
        sender_user_id=principal.user.id, sender_agent_token_id=None, msg_type='text', content_text='hello',
        reply_to_message_id=None, payload_json={}, created_at=now,
    )

    db = _make_db_mock()

    async def _override_principal():
        return principal

    async def _override_db():
        yield db

    app.dependency_overrides[get_current_principal] = _override_principal
    app.dependency_overrides[get_db] = _override_db
    try:
        with (
            patch.object(collab_routes, 'authorize_collab_drawer', new=AsyncMock(return_value=ctx)),
            patch.object(space_chat_routes, 'authorize_collab_drawer', new=AsyncMock(return_value=ctx)),
            patch.object(collab_routes, 'record_audit', new=AsyncMock()),
            patch.object(space_chat_routes, 'record_audit', new=AsyncMock()),
        ):
            async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as ac:
                # 1. GET /goals
                db.execute = AsyncMock(return_value=_ExecuteResult(rows=[goal_obj]))
                r = await ac.get(f'/api/v1/drawers/{drawer.id}/collab/goals')
                assert r.status_code == 200 and len(r.json()) == 1

                # 2. POST /goals
                r = await ac.post(f'/api/v1/drawers/{drawer.id}/collab/goals', json={'title': '目标2'})
                assert r.status_code == 201 and r.json()['title'] == '目标2'

                # 3. PATCH /goals/{goal_id} (including clearing due_at to null)
                with patch.object(collab_routes, 'get_collab_goal_or_404', new=AsyncMock(return_value=goal_obj)):
                    r = await ac.patch(f'/api/v1/drawers/{drawer.id}/collab/goals/{goal_id}', json={'due_at': None, 'status': 'completed'})
                    assert r.status_code == 200 and r.json()['due_at'] is None and r.json()['status'] == 'completed'

                # 4. GET /goals/{goal_id}/graph
                db.execute = AsyncMock(side_effect=[
                    _ExecuteResult(rows=[]),  # expire_overdue_proposals: nothing overdue
                    _ExecuteResult(rows=[task_obj]),
                    _ExecuteResult(rows=[edge_obj]),
                    _ExecuteResult(rows=[prop_obj]),
                    _ExecuteResult(rows=[]),  # collab_task_assignees batch lookup
                ])
                with patch.object(collab_routes, 'get_collab_goal_or_404', new=AsyncMock(return_value=goal_obj)):
                    r = await ac.get(f'/api/v1/drawers/{drawer.id}/collab/goals/{goal_id}/graph')
                    assert r.status_code == 200
                    body = r.json()
                    assert len(body['tasks']) == 1 and len(body['edges']) == 1 and len(body['proposals_pending']) == 1

                # 5. POST /goals/{goal_id}/tasks
                with patch.object(collab_routes, 'get_collab_goal_or_404', new=AsyncMock(return_value=goal_obj)):
                    r = await ac.post(
                        f'/api/v1/drawers/{drawer.id}/collab/goals/{goal_id}/tasks',
                        json={'title': '新任务', 'priority': 'high', 'source_kind': 'ai_breakdown'},
                    )
                    assert r.status_code == 201 and r.json()['priority'] == 'high'

                # 6. PATCH /tasks/{task_id} (409 on stale version, 200 on matching version + null clear)
                db.scalar = AsyncMock(return_value=task_obj)
                db.execute = AsyncMock(return_value=_ExecuteResult(rows=[]))
                r_conflict = await ac.patch(
                    f'/api/v1/drawers/{drawer.id}/collab/tasks/{task_id}',
                    json={'title': '过期更新', 'expected_version': 99},
                )
                assert r_conflict.status_code == 409
                r_ok = await ac.patch(
                    f'/api/v1/drawers/{drawer.id}/collab/tasks/{task_id}',
                    json={'assignee_user_id': None, 'due_at': None, 'expected_version': 1},
                )
                assert r_ok.status_code == 200 and r_ok.json()['version'] == 2 and r_ok.json()['assignee_user_id'] is None
                assert r_ok.json()['assignee_user_ids'] == []

                # 7. DELETE /tasks/{task_id}
                db.scalar = AsyncMock(return_value=task_obj)
                db.execute = AsyncMock(side_effect=[
                    _ExecuteResult(rows=[]),  # outgoing edges before delete
                    _ExecuteResult(rows=[]),  # delete edges
                    _ExecuteResult(rows=[]),  # delete assignees
                ])
                r = await ac.delete(f'/api/v1/drawers/{drawer.id}/collab/tasks/{task_id}')
                assert r.status_code == 204

                # 8. POST /goals/{goal_id}/edges
                with (
                    patch.object(collab_routes, 'get_collab_goal_or_404', new=AsyncMock(return_value=goal_obj)),
                    patch.object(collab_routes, 'create_edge_validated', new=AsyncMock(return_value=edge_obj)),
                ):
                    r = await ac.post(
                        f'/api/v1/drawers/{drawer.id}/collab/goals/{goal_id}/edges',
                        json={'from_task_id': str(task_id), 'to_task_id': str(task2_id)},
                    )
                    assert r.status_code == 201 and r.json()['id'] == str(edge_id)

                # 9. DELETE /edges/{edge_id}
                db.scalar = AsyncMock(side_effect=[edge_obj, goal_obj])
                db.execute = AsyncMock(return_value=_ExecuteResult(rows=[]))
                r = await ac.delete(f'/api/v1/drawers/{drawer.id}/collab/edges/{edge_id}')
                assert r.status_code == 204

                # 10. GET /proposals
                db.execute = AsyncMock(side_effect=[
                    _ExecuteResult(rows=[]),  # expire_overdue_proposals: nothing overdue
                    _ExecuteResult(rows=[prop_obj]),
                ])
                r = await ac.get(f'/api/v1/drawers/{drawer.id}/collab/proposals')
                assert r.status_code == 200 and len(r.json()) == 1

                # 11. POST /proposals (201 on create, 200 on idempotent replay)
                with (
                    patch.object(collab_routes, 'get_collab_goal_or_404', new=AsyncMock(return_value=goal_obj)),
                    patch.object(collab_routes, 'create_proposal_idempotent', new=AsyncMock(side_effect=[(prop_obj, True), (prop_obj, False)])),
                ):
                    payload = {
                        'goal_id': str(goal_id),
                        'idempotency_key': 'idem-http-1',
                        'summary': '提案1',
                        'changes_json': [{'op': 'create_task', 'after': {'title': '新任务'}}],
                    }
                    r1 = await ac.post(f'/api/v1/drawers/{drawer.id}/collab/proposals', json=payload)
                    r2 = await ac.post(f'/api/v1/drawers/{drawer.id}/collab/proposals', json=payload)
                    assert r1.status_code == 201 and r2.status_code == 200 and r1.json()['id'] == r2.json()['id']

                # 12. POST /proposals/{proposal_id}/decide
                prop_approved = SimpleNamespace(**{**prop_obj.__dict__, 'status': 'approved', 'decided_by_user_id': principal.user.id, 'decided_at': now})
                with patch.object(collab_routes, 'decide_proposal', new=AsyncMock(return_value=prop_approved)):
                    r = await ac.post(
                        f'/api/v1/drawers/{drawer.id}/collab/proposals/{prop_id}/decide',
                        json={'action': 'approve'},
                    )
                    assert r.status_code == 200 and r.json()['status'] == 'approved'

                # 13. GET /chat/messages
                with (
                    patch.object(space_chat_routes, 'get_or_create_space_chat_room', new=AsyncMock(return_value=room_obj)),
                    patch.object(space_chat_routes, 'list_space_chat_messages', new=AsyncMock(return_value=([msg_obj], None, False))),
                ):
                    r = await ac.get(f'/api/v1/drawers/{drawer.id}/chat/messages?limit=50')
                    assert r.status_code == 200 and r.json()['room_id'] == str(room_id) and len(r.json()['messages']) == 1

                # 14. POST /chat/messages
                with (
                    patch.object(space_chat_routes, 'get_or_create_space_chat_room', new=AsyncMock(return_value=room_obj)),
                    patch.object(space_chat_routes, 'validate_space_chat_payload', new=AsyncMock(return_value={})),
                ):
                    r = await ac.post(
                        f'/api/v1/drawers/{drawer.id}/chat/messages',
                        json={'msg_type': 'text', 'content_text': '大家同步一下进度'},
                    )
                    assert r.status_code == 201 and r.json()['sender_type'] == 'user' and r.json()['msg_type'] == 'text'
    finally:
        app.dependency_overrides.clear()


def test_quality_guards_reject_malformed_proposals_kanban_bounds_and_oversized_chat_payload():
    from app.schemas.collab import CollabTaskCreate

    # Oversized SpaceChat payload_json (>16KB) rejected
    with pytest.raises(ValidationError):
        SpaceChatMessageCreate(
            msg_type='text',
            content_text='ok',
            payload_json={'blob': 'x' * 20000},
        )

    # Out-of-range kanban_order rejected
    with pytest.raises(ValidationError):
        CollabTaskCreate(title='溢出排序', kanban_order=999_999_999)

    # Malformed proposal changes rejected upfront (400) before persisting
    bad_cases = [
        [],
        [{'op': 'create_task', 'after': {}}],
        [{'op': 'create_task', 'after': {'title': ['not-a-str']}}],
        [{'op': 'create_task', 'after': {'title': 'ok', 'kanban_order': True}}],
        [{'op': 'create_task', 'after': {'title': 'ok', 'kanban_order': 10_000_000}}],
        [{'op': 'update_task', 'after': {'title': 'no-task-id'}}],
        [{'op': 'delete_task', 'before': {}}],
        [{'op': 'add_edge', 'after': {'from_task_id': str(uuid.uuid4())}}],
        [{'op': 'remove_edge', 'before': {}}],
    ]
    for case in bad_cases:
        with pytest.raises(HTTPException) as exc:
            collab_service.validate_proposal_changes(case)
        assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_apply_proposal_skips_unlock_for_task_deleted_in_same_proposal():
    tenant_id = uuid.uuid4()
    drawer = _make_drawer(tenant_id=tenant_id)
    principal = _make_principal(tenant_id=tenant_id)
    goal_id = uuid.uuid4()
    tid = uuid.uuid4()
    task_row = SimpleNamespace(
        id=tid, tenant_id=tenant_id, drawer_id=drawer.id, goal_id=goal_id,
        title='临时任务', description='', assignee_user_id=None, status='todo',
        priority='medium', due_at=None, kanban_order=0, version=1, updated_at=None,
    )
    proposal = SimpleNamespace(
        id=uuid.uuid4(), tenant_id=tenant_id, drawer_id=drawer.id, goal_id=goal_id,
        created_by_user_id=principal.user.id, created_by_agent_token_id=None,
        changes_json=[
            {'op': 'update_task', 'task_id': str(tid), 'after': {'status': 'done'}},
            {'op': 'delete_task', 'task_id': str(tid)},
        ],
    )
    db = _make_db_mock()
    db.scalar = AsyncMock(side_effect=[task_row, task_row])
    db.execute = AsyncMock(side_effect=[
        _ExecuteResult(rows=[]),  # outgoing edges before delete
        _ExecuteResult(rows=[]),  # delete edges
    ])
    with patch.object(collab_service, 'unlock_downstream_tasks', new=AsyncMock()) as unlock_mock:
        unblocked = await collab_service._apply_proposal_changes(
            db, drawer=drawer, proposal=proposal, decider=principal,
        )
    assert unblocked == []
    unlock_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_release_unblocked_tasks_unlocks_when_no_remaining_preds_and_respects_open_preds():
    tenant_id = uuid.uuid4()
    owner_id = uuid.uuid4()
    assignee_id = uuid.uuid4()
    drawer = _make_drawer(tenant_id=tenant_id, owner_user_id=owner_id)
    goal_id = uuid.uuid4()
    trigger_id = uuid.uuid4()
    downstream = SimpleNamespace(
        id=uuid.uuid4(), tenant_id=tenant_id, drawer_id=drawer.id, goal_id=goal_id,
        title='下游D', status='blocked', assignee_user_id=assignee_id, version=3, updated_at=None,
    )
    goal = SimpleNamespace(id=goal_id, owner_user_id=owner_id)

    # Case 1: another predecessor is still todo -> stay blocked
    db1 = _make_db_mock()
    db1.execute = AsyncMock(side_effect=[
        _ExecuteResult(rows=[downstream]),
        _ExecuteResult(rows=[uuid.uuid4()]),
        _ExecuteResult(rows=['todo']),
    ])
    db1.scalar = AsyncMock(return_value=goal)
    released1 = await collab_service.release_unblocked_tasks(
        db1, drawer=drawer, goal_id=goal_id, candidate_task_ids=[downstream.id],
        trigger_id=trigger_id, trigger_label='前置依赖已移除', actor_user_id=owner_id,
    )
    assert released1 == []
    assert downstream.status == 'blocked'

    # Case 2: zero remaining predecessors -> blocked -> todo + idempotent EventDelivery
    db2 = _make_db_mock()
    db2.execute = AsyncMock(side_effect=[
        _ExecuteResult(rows=[downstream]),
        _ExecuteResult(rows=[]),
        _ExecuteResult(rows=[]),  # collab_task_assignees
    ])
    db2.scalar = AsyncMock(side_effect=[
        goal,
        None,
        SimpleNamespace(id=assignee_id, tenant_id=tenant_id, status='active'),
    ])
    with patch.object(
        collab_service,
        'resolve_drawer_access',
        new=AsyncMock(return_value=ResolvedCapabilities(has_access=True, effective_role='editor', capabilities={'view_meta'})),
    ):
        released2 = await collab_service.release_unblocked_tasks(
            db2, drawer=drawer, goal_id=goal_id, candidate_task_ids=[downstream.id],
            trigger_id=trigger_id, trigger_label='前置任务「A」已删除', actor_user_id=owner_id,
        )
    assert released2 == [downstream.id]
    assert downstream.status == 'todo'
    assert downstream.version == 4
    deliveries = [obj for obj in db2.added if isinstance(obj, EventDelivery)]
    assert len(deliveries) == 1
    assert deliveries[0].event_type == 'collab.task.unblocked'
    assert deliveries[0].recipient_user_id == assignee_id





