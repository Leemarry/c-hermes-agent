"""Real PostgreSQL integration tests for Lane B collaboration runs.

These tests run only when ``HARNESS_DATABASE_URL`` is set at process start and points to a
reachable PostgreSQL database whose name ends with ``_test`` / ``-test`` (never a non-test DB).
They exercise the real stack that unit tests fake:
  - Alembic schema (``harness_runs`` / ``harness_run_events`` / ``run_inbox`` + partial unique index)
  - ``PostgresCheckpointerLifecycle`` (AsyncPostgresSaver on the Harness-owned database)
  - ``SqlRunStore`` persistence
  - FastAPI lifespan startup/shutdown across an application "restart"
  - orphaned ``running`` run recovery on startup
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

if sys.platform == 'win32':
    # psycopg v3 async cannot run on Windows' default ProactorEventLoop. pytest-asyncio creates
    # each test loop from the current policy at run time, so set it at collection time.
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
async def _dispose_harness_engine_between_tests():
    """pytest-asyncio creates a fresh loop per test; pooled asyncpg connections belong to the
    loop that created them, so dispose the module-level engine's pool after each test."""
    yield
    from app.db import engine

    await engine.dispose()


def _require_harness_test_db() -> str:
    raw = (os.environ.get('HARNESS_DATABASE_URL') or '').strip()
    if not raw:
        pytest.skip('SKIPPED: 需在进程启动时设置 HARNESS_DATABASE_URL 指向 *_test PostgreSQL 测试库')
    sync_url = (raw.replace('postgresql+asyncpg://', 'postgresql://')
                .replace('postgresql+psycopg://', 'postgresql://')
                .replace('postgres+psycopg://', 'postgresql://'))
    parsed = make_url(sync_url)
    db_name = (parsed.database or '').lower()
    if not (db_name.endswith('_test') or db_name.endswith('-test')):
        pytest.skip(f'SKIPPED: 数据库名 {db_name!r} 不是 *_test/-test 专用测试库，拒绝连接（绝不写非测试库）')
    host = parsed.host or '127.0.0.1'
    port = int(parsed.port or 5432)
    try:
        with socket.create_connection((host, port), timeout=1.5):
            pass
    except OSError as exc:
        pytest.skip(f'SKIPPED: 无法连接 PostgreSQL 测试库 {host}:{port}（{exc}）')
    return raw


async def _require_schema() -> None:
    from app.db import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        exists = (await db.execute(text("SELECT to_regclass('public.harness_runs')"))).scalar()
    if not exists:
        pytest.skip('SKIPPED: 测试库尚未执行 harness Alembic 迁移（先运行 alembic -c alembic.ini upgrade head）')


async def _clean_tables() -> None:
    from app.db import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        await db.execute(text('DELETE FROM run_inbox'))
        await db.execute(text('DELETE FROM harness_run_events'))
        await db.execute(text('DELETE FROM harness_runs'))
        await db.commit()


class PgFakeKernel:
    """Kernel stand-in over HTTP-contract methods; counts every write call so duplicates show."""

    def __init__(self) -> None:
        self.proposals: dict[str, dict] = {}
        self.create_calls = 0
        self.decide_calls = 0
        self.upload_calls = 0
        self.chat_calls = 0

    async def me(self, token: str):
        from app.kernel_client import KernelClientError

        if token == 'good':
            return {'id': 'user-1', 'tenant_id': 'tenant-1'}
        raise KernelClientError('未登录', status_code=401)

    async def model_config(self, token: str):
        # Model management console has a configured default model (fake LLM endpoint in tests).
        return {
            'configured': True,
            'base_url': 'https://model.example/v1',
            'api_key': 'test-key',
            'model_id': 'test-model',
            'api_protocol': 'openai_chat',
            'is_local_private': False,
        }

    async def search(self, token: str, query: str, *, limit: int = 8, drawer_id: str | None = None,
                     model_source: str = 'kernel_default'):
        return {
            'query': query, 'expanded_terms': [], 'hits': [{
                'asset_id': 'asset-pg-ctx', 'title': '协作背景',
                'snippet': '已通过权限与隐私出口闸门过滤的资料片段',
                'drawer_id': drawer_id, 'ai_privacy_mode': 'cloud_allowed',
            }], 'max_privacy_mode': 'cloud_allowed', 'is_local_private': False,
            'privacy_blocked': False,
        }

    async def get_collab_goal_graph(self, token: str, drawer_id: str, goal_id: str):
        return {
            'goal': {
                'id': goal_id, 'tenant_id': 'tenant-1', 'drawer_id': drawer_id,
                'title': 'PG 集成测试目标', 'description': '验证真实 PostgreSQL 检查点与重启恢复',
                'owner_user_id': 'user-1', 'due_at': None, 'status': 'active',
                'origin_id': 'origin-pg-goal',
            },
            'tasks': [], 'edges': [], 'proposals_pending': [],
        }

    async def create_proposal(self, token: str, drawer_id: str, *, payload: dict, idempotency_key: str):
        self.create_calls += 1
        existing = next((p for p in self.proposals.values() if p['idempotency_key'] == idempotency_key), None)
        if existing:
            return dict(existing)
        proposal_id = f'prop-pg-{len(self.proposals) + 1}'
        record = {
            'id': proposal_id, 'status': 'pending', 'expires_at': payload.get('expires_at'),
            'idempotency_key': idempotency_key, 'summary': payload.get('summary'),
            'changes_json': payload.get('changes_json'), 'run_id': payload.get('run_id'),
            'goal_id': payload.get('goal_id'), 'drawer_id': drawer_id,
        }
        self.proposals[proposal_id] = record
        return dict(record)

    async def list_proposals(self, token: str, drawer_id: str, *, goal_id: str | None = None,
                             status: str | None = None):
        return [dict(p) for p in self.proposals.values()]

    async def decide_proposal(self, token: str, drawer_id: str, proposal_id: str, *, action: str,
                              counter_note: str | None = None, idempotency_key: str | None = None):
        from app.kernel_client import KernelClientError

        self.decide_calls += 1
        proposal = self.proposals.get(proposal_id)
        if proposal is None:
            raise KernelClientError('提案不存在', status_code=404)
        status_map = {'approve': 'approved', 'counter_propose': 'counter_proposed', 'reject': 'rejected'}
        proposal['status'] = status_map[action]
        return {'id': proposal_id, 'status': proposal['status'], 'applied': action == 'approve'}

    async def upload_asset(self, token: str, drawer_id: str, *, filename: str, content: bytes,
                           mime_type: str = 'text/html', commit_message: str = '',
                           tags: list[str] | None = None, idempotency_key: str | None = None):
        self.upload_calls += 1
        return {'id': f'asset-pg-{self.upload_calls}'}

    async def post_chat_message(self, token: str, drawer_id: str, *, msg_type: str, content_text: str,
                                payload_json: dict | None = None, reply_to_message_id: str | None = None,
                                idempotency_key: str | None = None):
        self.chat_calls += 1
        return {'id': f'msg-pg-{self.chat_calls}'}


def _parse_sse(text_body: str) -> list[dict]:
    events: list[dict] = []
    for block in text_body.split('\n\n'):
        block = block.strip()
        if not block or block.startswith(':'):
            continue
        assert block.startswith('data: ')
        events.append(json.loads(block[len('data: '):]))
    return events


def _http(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://harness')


PG_TASKS_PAYLOAD = {
    'tasks': [
        {'key': 't1', 'title': '梳理需求与验收标准', 'description': '整理目标背景与验收标准', 'priority': 'high'},
        {'key': 't2', 'title': '搭建任务看板', 'description': '实现看板与依赖连线', 'priority': 'medium', 'depends_on': ['t1']},
        {'key': 't3', 'title': '验收与发布', 'description': '完成交付自检后发布', 'priority': 'high', 'depends_on': ['t2']},
    ]
}


def _mock_llm(monkeypatch, tasks_payload: dict):
    calls: list[dict] = []

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            import json as _json
            calls.append({'url': url, 'json': json})
            return httpx.Response(200, json={
                'choices': [{'message': {'role': 'assistant',
                                         'content': _json.dumps(tasks_payload, ensure_ascii=False)}}],
            })

    monkeypatch.setattr('app.llm._http_client', lambda timeout: FakeAsyncClient())
    return calls


async def _wait_status(client, run_id: str, headers: dict, wanted: set[str], timeout: float = 10.0) -> dict:
    deadline = asyncio.get_event_loop().time() + timeout
    last: dict | None = None
    while asyncio.get_event_loop().time() < deadline:
        resp = await client.get(f'/api/harness/runs/{run_id}', headers=headers)
        assert resp.status_code == 200, resp.text
        last = resp.json()
        if last['status'] in wanted:
            return last
        await asyncio.sleep(0.02)
    raise AssertionError(f'run {run_id} did not reach {wanted}, last={last}')


async def test_postgres_lifespan_pause_restart_resume_persists_everything(monkeypatch):
    _require_harness_test_db()
    await _require_schema()
    await _clean_tables()
    _mock_llm(monkeypatch, PG_TASKS_PAYLOAD)

    from app.db import AsyncSessionLocal
    from app.main import create_app
    from app.run_store import SqlRunStore
    from app.store import MemoryChatStore

    suffix = uuid.uuid4().hex[:8]
    drawer_id, goal_id, room_id = f'drawer-{suffix}', f'goal-{suffix}', f'room-{suffix}'
    kernel = PgFakeKernel()
    headers = {'Authorization': 'Bearer good'}

    # ---- Process 1: real lifespan opens AsyncPostgresSaver pool against the Harness test DB.
    app1 = create_app(store=MemoryChatStore(), kernel=kernel, run_store=SqlRunStore())
    async with app1.router.lifespan_context(app1):
        assert type(app1.state.checkpointer).__name__ == 'AsyncPostgresSaver', type(app1.state.checkpointer)
        async with _http(app1) as client1:
            health = (await client1.get('/healthz')).json()
            assert health['checkpointer'] == 'postgres' and health['collab_runs'] is True
            created = await client1.post('/api/harness/runs', headers=headers, json={
                'drawer_id': drawer_id, 'goal_id': goal_id, 'room_id': room_id,
                'prompt': '把目标拆成可执行任务并标注依赖',
            })
            assert created.status_code == 201, created.text
            run = created.json()
            run_id, thread_id = run['id'], run['thread_id']
            assert thread_id == f'drawer:{drawer_id}:goal:{goal_id}:room:{room_id}'

            paused = await _wait_status(client1, run_id, headers, {'awaiting_approval', 'failed'})
            assert paused['status'] == 'awaiting_approval', paused
            assert paused['proposal_id'] == 'prop-pg-1'

            item = (await client1.post(
                f'/api/harness/runs/{run_id}/inbox', headers=headers,
                json={'content': 'PG 追加要求：补充回归测试'})).json()
            assert item['status'] == 'queued'
            promoted = await client1.post(
                f'/api/harness/runs/{run_id}/inbox/{item["id"]}/promote', headers=headers)
            assert promoted.status_code == 200 and promoted.json()['status'] == 'promoted'

            async with AsyncSessionLocal() as db:
                row = (await db.execute(
                    text('SELECT status, proposal_id, goal_id FROM harness_runs WHERE id = :id'),
                    {'id': run_id})).first()
                assert row is not None and row.status == 'awaiting_approval'
                assert row.proposal_id == 'prop-pg-1' and row.goal_id == goal_id
                ev_count = (await db.execute(
                    text('SELECT count(*) FROM harness_run_events WHERE run_id = :id'),
                    {'id': run_id})).scalar()
                assert ev_count and ev_count > 0
                inbox_row = (await db.execute(
                    text("SELECT status FROM run_inbox WHERE id = :id"), {'id': item['id']})).first()
                assert inbox_row.status == 'promoted'
                ckpt_count = (await db.execute(
                    text('SELECT count(*) FROM checkpoints WHERE thread_id = :tid'),
                    {'tid': thread_id})).scalar()
                assert ckpt_count and ckpt_count > 0, 'LangGraph checkpoint was not written to PostgreSQL'

            events_before = _parse_sse((await client1.get(
                f'/api/harness/runs/{run_id}/events?follow=false', headers=headers)).text)
            assert [e['seq'] for e in events_before] == list(range(1, len(events_before) + 1))
            types_before = [e['type'] for e in events_before]
            assert types_before.count('awaiting_approval') == 1
            assert 'report_ready' not in types_before
            assert types_before.index('awaiting_approval') < types_before.index('queue_updated')
    # Lifespan shutdown: run manager cancelled/cleared and psycopg pool closed.
    assert app1.state.checkpointer_lifecycle is None
    assert app1.state.run_manager._tasks == {}

    # ---- Process 2 ("restart"): brand new pool, AsyncPostgresSaver, RunManager and compiled graph.
    app2 = create_app(store=MemoryChatStore(), kernel=kernel, run_store=SqlRunStore())
    async with app2.router.lifespan_context(app2):
        assert type(app2.state.checkpointer).__name__ == 'AsyncPostgresSaver'
        async with _http(app2) as client2:
            after_restart = (await client2.get(f'/api/harness/runs/{run_id}', headers=headers)).json()
            # awaiting_approval runs survive the restart (not treated as orphans)
            assert after_restart['status'] == 'awaiting_approval', after_restart

            resumed = await client2.post(
                f'/api/harness/runs/{run_id}/resume', headers=headers,
                json={'proposal_id': 'prop-pg-1', 'action': 'approve'})
            assert resumed.status_code == 202, resumed.text
            finished = await _wait_status(client2, run_id, headers, {'completed', 'failed'})
            assert finished['status'] == 'completed', finished
            assert finished['decision'] == 'approve'
            assert finished['report_asset_id'] == 'asset-pg-1'

            async with AsyncSessionLocal() as db:
                row = (await db.execute(
                    text('SELECT status, decision, report_asset_id FROM harness_runs WHERE id = :id'),
                    {'id': run_id})).first()
                assert row.status == 'completed' and row.decision == 'approve'
                assert row.report_asset_id == 'asset-pg-1'
                inbox_row = (await db.execute(
                    text('SELECT status FROM run_inbox WHERE id = :id'), {'id': item['id']})).first()
                assert inbox_row.status == 'consumed'
                ckpt_count = (await db.execute(
                    text('SELECT count(*) FROM checkpoints WHERE thread_id = :tid'),
                    {'tid': thread_id})).scalar()
                assert ckpt_count and ckpt_count > 1, 'checkpoint did not advance after resume'

            events_after = _parse_sse((await client2.get(
                f'/api/harness/runs/{run_id}/events?follow=false', headers=headers)).text)
            assert [e['seq'] for e in events_after] == list(range(1, len(events_after) + 1))
            assert events_after[:len(events_before)] == events_before
            new_types = [e['type'] for e in events_after[len(events_before):]]
            assert 'report_ready' in new_types and new_types[-1] == 'run_finished'
            assert events_after[-1]['payload']['status'] == 'completed'
            assert events_after[-1]['payload']['report_asset_id'] == 'asset-pg-1'

    # Writes across pause -> restart -> resume happen exactly once each (report card only;
    # the chat proposal_card is written atomically by Kernel inside create_proposal).
    assert kernel.create_calls == 1
    assert kernel.decide_calls == 1
    assert kernel.upload_calls == 1
    assert kernel.chat_calls == 1


async def test_postgres_startup_recovers_orphaned_running_runs_but_keeps_awaiting_ones():
    _require_harness_test_db()
    await _require_schema()
    await _clean_tables()

    from app.main import create_app
    from app.run_store import SqlRunStore
    from app.store import MemoryChatStore

    suffix = uuid.uuid4().hex[:8]
    store = SqlRunStore()
    orphan = await store.create_run(
        thread_id=f'drawer:o-{suffix}:goal:g-{suffix}:room:none', user_id='user-1',
        tenant_id='tenant-1', drawer_id=f'o-{suffix}', goal_id=f'g-{suffix}', room_id=None,
        prompt='orphan')
    waiting = await store.create_run(
        thread_id=f'drawer:w-{suffix}:goal:g-{suffix}:room:none', user_id='user-1',
        tenant_id='tenant-1', drawer_id=f'w-{suffix}', goal_id=f'g-{suffix}', room_id=None,
        prompt='waiting')
    await store.update_run(run_id=waiting['id'], status='awaiting_approval', proposal_id='prop-w')

    app = create_app(store=MemoryChatStore(), kernel=PgFakeKernel(), run_store=SqlRunStore())
    async with app.router.lifespan_context(app):
        async with _http(app) as client:
            headers = {'Authorization': 'Bearer good'}
            orphan_row = (await client.get(f'/api/harness/runs/{orphan["id"]}', headers=headers)).json()
            assert orphan_row['status'] == 'failed', orphan_row
            assert '中断' in (orphan_row['error'] or '')
            orphan_events = _parse_sse((await client.get(
                f'/api/harness/runs/{orphan["id"]}/events?follow=false', headers=headers)).text)
            assert [e['type'] for e in orphan_events] == ['run_failed']
            assert orphan_events[0]['seq'] == 1
            assert orphan_events[0]['payload']['error_type'] == 'OrphanedRunRecovered'

            waiting_row = (await client.get(f'/api/harness/runs/{waiting["id"]}', headers=headers)).json()
            assert waiting_row['status'] == 'awaiting_approval'
            assert waiting_row['proposal_id'] == 'prop-w'


async def test_postgres_partial_unique_index_allows_one_active_run_per_thread():
    _require_harness_test_db()
    await _require_schema()
    await _clean_tables()

    from app.run_store import ActiveRunConflictError, SqlRunStore

    store = SqlRunStore()
    suffix = uuid.uuid4().hex[:8]
    kwargs = dict(
        thread_id=f'drawer:d-{suffix}:goal:g-{suffix}:room:none', user_id='user-1',
        tenant_id='tenant-1', drawer_id=f'd-{suffix}', goal_id=f'g-{suffix}', room_id=None, prompt='p',
    )
    first = await store.create_run(**kwargs)
    with pytest.raises(ActiveRunConflictError):
        await store.create_run(**kwargs)
    # awaiting_approval also occupies the thread
    await store.update_run(run_id=first['id'], status='awaiting_approval', proposal_id='prop-x')
    with pytest.raises(ActiveRunConflictError):
        await store.create_run(**kwargs)
    # terminal runs free the thread for a new run
    await store.update_run(run_id=first['id'], status='completed', decision='approve')
    second = await store.create_run(**kwargs)
    assert second['id'] != first['id']
