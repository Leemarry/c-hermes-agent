"""Contract tests for Lane B: LangGraph collaboration runs, interrupt/resume idempotency,
run_inbox, SSE envelope/waterfall fields, self-contained report and Harness isolation.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import uuid
from pathlib import Path

import httpx
import pytest

from app.checkpointer import PostgresCheckpointerLifecycle
from app.collab_report import build_report_html
from app.collab_graph import step_await_approval
from app.config import HarnessSettings
from app.kernel_client import KernelClientError
from app.main import create_app
from app.run_events import EVENT_STATUSES, EVENT_TYPES, EVIDENCE_TIERS
from app.run_store import MemoryRunStore
from app.store import MemoryChatStore

ALLOWED_STEP_IDS = {
    'run', 'run_inbox', 'step_research', 'step_breakdown', 'step_draft_proposal',
    'step_await_approval', 'step_apply_decision', 'step_delivery_check', 'step_report',
}


class FakeCollabKernel:
    def __init__(self, *, configured: bool = True, privacy_blocked: bool = False,
                 decide_conflict: bool = False):
        self.configured = configured
        self.privacy_blocked = privacy_blocked
        self.decide_conflict = decide_conflict
        self.users = {
            'good': {'id': 'user-1', 'tenant_id': 'tenant-1'},
            'other': {'id': 'user-2', 'tenant_id': 'tenant-1'},
        }
        self.writes: list[dict] = []
        self.proposals: dict[str, dict] = {}
        self.proposal_calls = 0
        self.decide_calls = 0
        self.upload_calls = 0
        self.chat_calls = 0
        self.search_calls = 0
        self.model_config_calls = 0

    async def me(self, token: str):
        if token in self.users:
            return dict(self.users[token])
        raise KernelClientError('未登录', status_code=401)

    async def list_drawers(self, token: str):
        # Default fake caller is not a member of any drawer: cross-user access stays owner-only (404).
        return {'accessible': [], 'discoverable': []}

    async def model_config(self, token: str):
        self.model_config_calls += 1
        if not self.configured:
            return {'configured': False, 'is_local_private': False}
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
        self.search_calls += 1
        if self.privacy_blocked:
            return {
                'query': query, 'expanded_terms': [], 'hits': [],
                'max_privacy_mode': 'blocked', 'is_local_private': False,
                'privacy_blocked': True,
                'blocked_reason': '当前空间已开启「禁止 AI 读取」，请直接在工作台检索或人工查看。',
            }
        return {
            'query': query,
            'expanded_terms': ['任务'],
            'hits': [{
                'asset_id': 'asset-1', 'title': '项目背景', 'snippet': '新版协作空间需要先完成调研',
                'drawer_id': drawer_id, 'ai_privacy_mode': 'cloud_allowed',
            }],
            'max_privacy_mode': 'cloud_allowed',
            'is_local_private': False,
            'privacy_blocked': False,
        }

    async def get_collab_goal_graph(self, token: str, drawer_id: str, goal_id: str):
        return {
            'goal': {
                'id': goal_id, 'tenant_id': 'tenant-1', 'drawer_id': drawer_id,
                'title': '发布新版协作空间', 'description': '完成新版协作空间上线',
                'owner_user_id': 'user-1', 'due_at': None, 'status': 'active',
                'origin_id': 'origin-goal-1',
            },
            'tasks': [],
            'edges': [],
            'proposals_pending': [],
        }

    async def create_proposal(self, token: str, drawer_id: str, *, payload: dict, idempotency_key: str):
        self.proposal_calls += 1
        existing = next(
            (p for p in self.proposals.values() if p['idempotency_key'] == idempotency_key), None)
        if existing:
            return dict(existing)
        proposal_id = f'prop-{len(self.proposals) + 1}'
        record = {
            'id': proposal_id, 'status': 'pending', 'expires_at': payload.get('expires_at'),
            'idempotency_key': idempotency_key, 'summary': payload.get('summary'),
            'changes_json': payload.get('changes_json'), 'run_id': payload.get('run_id'),
            'goal_id': payload.get('goal_id'), 'drawer_id': drawer_id,
        }
        self.proposals[proposal_id] = record
        self.writes.append({
            'op': 'create_proposal', 'proposal_id': proposal_id,
            'idempotency_key': idempotency_key, 'payload': payload,
        })
        return dict(record)

    async def decide_proposal(self, token: str, drawer_id: str, proposal_id: str, *, action: str,
                              counter_note: str | None = None, idempotency_key: str | None = None):
        self.decide_calls += 1
        self.writes.append({
            'op': 'decide_proposal', 'proposal_id': proposal_id, 'action': action,
            'counter_note': counter_note, 'idempotency_key': idempotency_key,
        })
        if self.decide_conflict:
            raise KernelClientError('提案已过期，请重新发起', status_code=409)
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
        self.writes.append({
            'op': 'upload_asset', 'idempotency_key': idempotency_key, 'filename': filename,
            'mime_type': mime_type, 'tags': list(tags or []), 'html': content.decode('utf-8'),
        })
        return {'id': f'asset-report-{self.upload_calls}'}

    async def post_chat_message(self, token: str, drawer_id: str, *, msg_type: str, content_text: str,
                                payload_json: dict | None = None, reply_to_message_id: str | None = None,
                                idempotency_key: str | None = None):
        self.chat_calls += 1
        self.writes.append({
            'op': 'post_chat_message', 'idempotency_key': idempotency_key,
            'msg_type': msg_type, 'payload': dict(payload_json or {}),
        })
        return {'id': f'msg-{self.chat_calls}'}


def _mock_llm(monkeypatch, tasks_payload: dict, *, status_code: int = 200):
    """Mock OpenAI-compatible endpoint via existing app.llm._http_client hook."""
    import json as jsonlib

    calls: list[dict] = []

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            calls.append({'url': url, 'headers': headers, 'json': json})
            if status_code >= 400:
                return httpx.Response(status_code, json={'error': 'bad gateway'})
            return httpx.Response(200, json={
                'choices': [{'message': {'role': 'assistant',
                                         'content': jsonlib.dumps(tasks_payload, ensure_ascii=False)}}],
            })

    monkeypatch.setattr('app.llm._http_client', lambda timeout: FakeAsyncClient())
    return calls


def test_completion_text_reports_reasoning_budget_truncation_truthfully():
    from app.llm import _completion_text_or_error

    text, error = _completion_text_or_error(
        {'choices': [{'finish_reason': 'length', 'message': {
            'content': '', 'reasoning_content': 'very long chain of thought'}}]},
        max_tokens=1200,
    )
    assert text is None
    assert 'max_tokens=1200' in error and '思维链' in error

    text, error = _completion_text_or_error(
        {'choices': [{'finish_reason': 'stop', 'message': {'content': '{"tasks": []}'}}]},
        max_tokens=4096,
    )
    assert text == '{"tasks": []}' and error is None


def _client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test')


def _parse_sse(text: str) -> list[dict]:
    events: list[dict] = []
    for block in text.split('\n\n'):
        block = block.strip()
        if not block or block.startswith(':'):
            continue
        assert block.startswith('data: '), block[:80]
        events.append(json.loads(block[len('data: '):]))
    return events


async def _wait_status(client, run_id: str, wanted: set[str], headers: dict, timeout: float = 5.0) -> dict:
    deadline = asyncio.get_event_loop().time() + timeout
    last: dict | None = None
    while asyncio.get_event_loop().time() < deadline:
        resp = await client.get(f'/api/harness/runs/{run_id}', headers=headers)
        assert resp.status_code == 200, resp.text
        last = resp.json()
        if last['status'] in wanted:
            return last
        await asyncio.sleep(0.01)
    raise AssertionError(f'run {run_id} did not reach {wanted}, last={last}')


def _assert_envelope(env: dict, *, run_id: str, thread_id: str):
    expected_keys = {
        'event_id', 'run_id', 'thread_id', 'seq', 'type', 'ts', 'step_id', 'step_label',
        'duration_ms', 'status', 'evidence_tier', 'payload',
    }
    assert expected_keys.issubset(env.keys())
    assert env['event_id'].startswith('evt_')
    assert env['run_id'] == run_id
    assert env['thread_id'] == thread_id
    assert env['type'] in EVENT_TYPES
    assert env['status'] in EVENT_STATUSES
    assert env['evidence_tier'] in EVIDENCE_TIERS
    assert isinstance(env['duration_ms'], int) and env['duration_ms'] >= 0
    assert env['ts'].endswith('Z')
    assert env['step_id'] is None or env['step_id'] in ALLOWED_STEP_IDS
    assert isinstance(env['payload'], dict)


async def _start_run(client, *, room_id: str | None = 'room-1', headers=None) -> dict:
    resp = await client.post(
        '/api/harness/runs',
        headers=headers or {'Authorization': 'Bearer good'},
        json={'drawer_id': 'drawer-1', 'goal_id': 'goal-1', 'room_id': room_id,
              'prompt': '把目标拆成可执行任务'},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


TASKS_PAYLOAD = {
    'tasks': [
        {'key': 't1', 'title': '梳理需求与验收标准', 'description': '整理目标背景与验收标准', 'priority': 'high'},
        {'key': 't2', 'title': '搭建任务看板', 'description': '实现看板与依赖连线', 'priority': 'medium', 'depends_on': ['t1']},
        {'key': 't3', 'title': '验收与发布', 'description': '完成交付自检后发布', 'priority': 'high', 'depends_on': ['t2']},
    ]
}


async def test_interrupt_resume_rebuilt_graph_does_not_repeat_writes(monkeypatch):
    llm_calls = _mock_llm(monkeypatch, TASKS_PAYLOAD)
    kernel = FakeCollabKernel()
    run_store = MemoryRunStore()
    from langgraph.checkpoint.memory import InMemorySaver

    checkpointer = InMemorySaver()
    app = create_app(store=MemoryChatStore(), kernel=kernel, run_store=run_store, checkpointer=checkpointer)
    headers = {'Authorization': 'Bearer good'}
    async with _client(app) as client:
        run = await _start_run(client)
        run_id = run['id']
        assert run['thread_id'] == 'drawer:drawer-1:goal:goal-1:room:room-1'
        paused = await _wait_status(client, run_id, {'awaiting_approval', 'failed'}, headers)
        assert paused['status'] == 'awaiting_approval', paused
        assert paused['proposal_id'] == 'prop-1'
        assert kernel.proposal_calls == 1
        assert kernel.decide_calls == 0 and kernel.upload_calls == 0 and kernel.chat_calls == 0
        # 提案确认卡由 Kernel 在创建提案的同一事务里原子写回群聊；Harness 不得重复发卡
        assert [w['op'] for w in kernel.writes] == ['create_proposal']
        assert kernel.writes[0]['idempotency_key'] == f'proposal:{run_id}'

        events_before = _parse_sse(
            (await client.get(f'/api/harness/runs/{run_id}/events?follow=false', headers=headers)).text)
        assert [e['seq'] for e in events_before] == list(range(1, len(events_before) + 1))
        for env in events_before:
            _assert_envelope(env, run_id=run_id, thread_id=run['thread_id'])
        types_before = [e['type'] for e in events_before]
        assert types_before[0] == 'run_started'
        assert types_before.count('awaiting_approval') == 1
        # awaiting_approval must be emitted only after run.status was persisted, i.e. after the
        # draft step completed; otherwise a frontend clicking approve on the event would race
        # with the status transition and get a spurious 409.
        draft_done_idx = next(
            i for i, e in enumerate(events_before)
            if e['type'] == 'step_completed' and e['step_id'] == 'step_draft_proposal')
        awaiting_idx = types_before.index('awaiting_approval')
        assert awaiting_idx > draft_done_idx, types_before
        awaiting_event = events_before[awaiting_idx]
        assert awaiting_event['status'] == 'waiting'
        assert awaiting_event['payload']['proposal_id'] == 'prop-1'
        assert awaiting_event['payload']['change_count'] == 5
        assert awaiting_event['payload']['summary']
        assert awaiting_event['payload']['expires_at']
        completed_before = [e for e in events_before if e['type'] == 'step_completed']
        assert [e['step_id'] for e in completed_before] == [
            'step_research', 'step_breakdown', 'step_draft_proposal']
        assert all(e['status'] == 'done' and e['duration_ms'] >= 0 for e in completed_before)
        started_steps = [e['step_id'] for e in events_before if e['type'] == 'step_started']
        assert started_steps == ['step_research', 'step_breakdown', 'step_draft_proposal']
        tool_calls = [e for e in events_before if e['type'] == 'tool_call']
        assert {e['payload'].get('tool') for e in tool_calls} == {
            'kernel.get_goal_graph', 'harness.tools_ready', 'kernel.search', 'llm.chat_completion', 'kernel.create_proposal'}
        # LLM was called with the model-management config, never a hardcoded provider
        assert llm_calls and llm_calls[0]['url'] == 'https://model.example/v1/chat/completions'
        assert llm_calls[0]['json']['model'] == 'test-model'
        # Reasoning models spend max_tokens on hidden reasoning_content before JSON;
        # 1200 truncated them to an empty content body on long goals.
        assert llm_calls[0]['json']['max_tokens'] >= 4096

    # Simulate a full service restart: new app + new RunManager + recompiled graph on same checkpointer.
    app2 = create_app(store=MemoryChatStore(), kernel=kernel, run_store=run_store, checkpointer=checkpointer)
    async with _client(app2) as client2:
        # Wrong proposal id is rejected without touching the graph
        bad = await client2.post(
            f'/api/harness/runs/{run_id}/resume', headers=headers,
            json={'proposal_id': 'prop-unknown', 'action': 'approve'})
        assert bad.status_code == 409
        assert (await client2.get(f'/api/harness/runs/{run_id}', headers=headers)).json()['status'] == 'awaiting_approval'

        resumed = await client2.post(
            f'/api/harness/runs/{run_id}/resume', headers=headers,
            json={'proposal_id': 'prop-1', 'action': 'approve'})
        assert resumed.status_code == 202, resumed.text
        # Double resume while running is rejected by atomic status transition
        duplicate = await client2.post(
            f'/api/harness/runs/{run_id}/resume', headers=headers,
            json={'proposal_id': 'prop-1', 'action': 'approve'})
        assert duplicate.status_code == 409
        finished = await _wait_status(client2, run_id, {'completed', 'failed'}, headers)
        assert finished['status'] == 'completed', finished
        assert finished['report_asset_id'] == 'asset-report-1'
        assert finished['decision'] == 'approve'

        events_after = _parse_sse(
            (await client2.get(f'/api/harness/runs/{run_id}/events?follow=false', headers=headers)).text)
        assert [e['seq'] for e in events_after] == list(range(1, len(events_after) + 1))
        for env in events_after:
            _assert_envelope(env, run_id=run_id, thread_id=run['thread_id'])
        assert events_after[:len(events_before)] == events_before
        assert [e['type'] for e in events_after].count('awaiting_approval') == 1
        assert [e['type'] for e in events_after].count('run_started') == 1
        new_events = events_after[len(events_before):]
        new_types = [e['type'] for e in new_events]
        assert new_types[0] == 'step_started'
        assert new_types[-1] == 'run_finished'
        assert [e['step_id'] for e in new_events if e['type'] == 'step_started' and e['step_id'] != 'run_inbox'][:2] == [
            'step_apply_decision', 'step_delivery_check']
        # step_apply_decision is started/completed exactly once, after resume
        assert [e['step_id'] for e in new_events if e['type'] == 'step_started'].count('step_apply_decision') == 1
        assert [e['step_id'] for e in new_events if e['type'] == 'step_completed'].count('step_apply_decision') == 1
        check_event = next(e for e in new_events if e['type'] == 'delivery_check')
        assert check_event['payload']['passed'] is True
        assert check_event['payload']['checks']
        for check in check_event['payload']['checks']:
            assert check['evidence_tier'] in EVIDENCE_TIERS
        report_event = next(e for e in new_events if e['type'] == 'report_ready')
        assert report_event['payload']['asset_id'] == 'asset-report-1'
        assert set(report_event['payload']['evidence_tier_summary']) == set(EVIDENCE_TIERS)
        finished_event = new_events[-1]
        assert finished_event['payload']['status'] == 'completed'
        assert finished_event['payload']['report_asset_id'] == 'asset-report-1'
        assert finished_event['payload']['applied'] is True
        # after_seq replay returns only events newer than the cursor
        incremental = _parse_sse((await client2.get(
            f'/api/harness/runs/{run_id}/events?follow=false&after_seq={len(events_before)}',
            headers=headers)).text)
        assert incremental == new_events
        # Standard SSE reconnect via Last-Event-ID header behaves like after_seq
        resumed_by_header = _parse_sse((await client2.get(
            f'/api/harness/runs/{run_id}/events?follow=false',
            headers={**headers, 'Last-Event-ID': str(len(events_before))})).text)
        assert resumed_by_header == new_events
        # follow=true on a terminal run replays everything and closes cleanly
        followed = _parse_sse((await client2.get(
            f'/api/harness/runs/{run_id}/events?follow=true', headers=headers)).text)
        assert followed == events_after
        # Secrets must never leak into SSE events or LangGraph checkpoint state;
        # report HTML is uploaded to Kernel, not stored inside checkpoint state (no bloat).
        serialized_events = json.dumps(events_after, ensure_ascii=False)
        assert 'test-key' not in serialized_events and 'Bearer' not in serialized_events
        state = await app2.state.run_manager.graph.aget_state(
            {'configurable': {'thread_id': run['thread_id']}})
        serialized_state = repr(state.values)
        assert 'test-key' not in serialized_state and 'Bearer' not in serialized_state
        assert '<!DOCTYPE html>' not in serialized_state
        assert 'report_html' not in state.values
        assert state.values.get('report_asset_id') == 'asset-report-1'

    # Idempotency proof: resume did not call create_proposal again; each downstream write once with keys.
    assert kernel.proposal_calls == 1
    assert kernel.decide_calls == 1
    assert kernel.upload_calls == 1
    assert kernel.chat_calls == 1
    assert [w['op'] for w in kernel.writes] == [
        'create_proposal', 'decide_proposal', 'upload_asset', 'post_chat_message']
    assert kernel.writes[1]['idempotency_key'] == 'decide:prop-1'
    assert kernel.writes[2]['idempotency_key'] == f'report:{run_id}'
    assert kernel.writes[3]['idempotency_key'] == f'chat-report:{run_id}'
    # create_proposal payload changes contain task creation + dependency edges
    changes = kernel.writes[0]['payload']['changes_json']
    ops = [c['op'] for c in changes]
    assert ops.count('create_task') == 3
    assert ops.count('add_edge') == 2
    for item in (c for c in changes if c['op'] == 'create_task'):
        assert item['after']['source_kind'] == 'ai_breakdown'
        assert item['after']['origin_id'] == 'origin-goal-1'
    task_ids = {c['task_id'] for c in changes if c['op'] == 'create_task'}
    for edge in (c['after'] for c in changes if c['op'] == 'add_edge'):
        assert edge['from_task_id'] in task_ids and edge['to_task_id'] in task_ids
    # report_ready and chat report_card payloads carry Lane D UI fields
    report_ready = next(e for e in events_after if e['type'] == 'report_ready')
    assert report_ready['payload']['title'].startswith('AI 协作执行报告')
    assert report_ready['payload']['report_asset_id'] == 'asset-report-1'
    chat_write = kernel.writes[3]
    assert chat_write['payload']['report_asset_id'] == 'asset-report-1'
    assert chat_write['payload']['report_title'].startswith('AI 协作执行报告')
    assert chat_write['payload']['origin_id'] == 'origin-goal-1'
    assert set(chat_write['payload']['evidence_summary']) == set(EVIDENCE_TIERS)

    html = kernel.writes[2]['html']
    assert html.startswith('<!DOCTYPE html>')
    assert 'Content-Security-Policy' in html
    assert '原文 / 工具直读' in html and '确定性推导' in html
    assert '合理推断' in html and '未知 / 缺证据' in html
    assert 'origin-goal-1' in html
    assert '<script' not in html.lower()
    assert 'http://' not in html and 'https://' not in html
    assert 'dangerouslySetInnerHTML' not in html


@pytest.mark.parametrize('action,counter_note,expected_status', [
    ('reject', None, 'rejected'),
    ('counter_propose', '先补充安全评审任务', 'counter_proposed'),
])
async def test_resume_reject_and_counter_propose_finish_without_report(monkeypatch, action, counter_note, expected_status):
    _mock_llm(monkeypatch, TASKS_PAYLOAD)
    kernel = FakeCollabKernel()
    run_store = MemoryRunStore()
    from langgraph.checkpoint.memory import InMemorySaver

    app = create_app(store=MemoryChatStore(), kernel=kernel, run_store=run_store, checkpointer=InMemorySaver())
    headers = {'Authorization': 'Bearer good'}
    async with _client(app) as client:
        run = await _start_run(client, room_id=None)
        run_id = run['id']
        assert run['thread_id'] == 'drawer:drawer-1:goal:goal-1:room:none'
        await _wait_status(client, run_id, {'awaiting_approval'}, headers)

        if action == 'counter_propose':
            missing_note = await client.post(
                f'/api/harness/runs/{run_id}/resume', headers=headers,
                json={'proposal_id': 'prop-1', 'action': 'counter_propose'})
            assert missing_note.status_code == 422
            assert (await client.get(f'/api/harness/runs/{run_id}', headers=headers)).json()['status'] == 'awaiting_approval'

        body = {'proposal_id': 'prop-1', 'action': action}
        if counter_note:
            body['counter_note'] = counter_note
        resp = await client.post(f'/api/harness/runs/{run_id}/resume', headers=headers, json=body)
        assert resp.status_code == 202, resp.text
        if action == 'counter_propose':
            # 多轮修订：counter_propose 记录意见后自动重新拆解并起草第 2 轮提案，等待再次确认（仍不产报告）。
            second = await _wait_status(client, run_id, {'awaiting_approval', 'failed', 'completed'}, headers)
            assert second['status'] == 'awaiting_approval', second
            assert second['proposal_id'] == 'prop-2', second
            assert kernel.upload_calls == 0 and kernel.chat_calls == 0
            assert kernel.decide_calls == 1 and kernel.proposal_calls == 2
            assert kernel.writes[1]['action'] == action and kernel.writes[1]['counter_note'] == counter_note
            assert kernel.writes[2]['idempotency_key'] == f'proposal:{run_id}:r2'
            events = _parse_sse(
                (await client.get(f'/api/harness/runs/{run_id}/events?follow=false', headers=headers)).text)
            awaiting = [e for e in events if e['type'] == 'awaiting_approval']
            assert [e['payload']['proposal_round'] for e in awaiting] == [1, 2]
            # 第 2 轮批准后正常应用并产出报告
            resp2 = await client.post(
                f'/api/harness/runs/{run_id}/resume', headers=headers,
                json={'proposal_id': 'prop-2', 'action': 'approve'})
            assert resp2.status_code == 202, resp2.text
            finished = await _wait_status(client, run_id, {'completed', 'failed'}, headers)
            assert finished['status'] == 'completed', finished
            assert finished['decision'] == 'approve'
            assert finished['report_asset_id'] == 'asset-report-1'
            assert kernel.upload_calls == 1 and kernel.chat_calls == 1
            assert kernel.decide_calls == 2
            decide_writes = [w for w in kernel.writes if w['op'] == 'decide_proposal']
            assert decide_writes[-1]['action'] == 'approve' and decide_writes[-1]['proposal_id'] == 'prop-2'
            return

        finished = await _wait_status(client, run_id, {'completed', 'failed'}, headers)
        assert finished['status'] == 'completed', finished
        assert finished['decision'] == action
        assert finished['report_asset_id'] is None
        assert kernel.upload_calls == 0 and kernel.chat_calls == 0
        assert kernel.decide_calls == 1 and kernel.writes[-1]['action'] == action
        assert kernel.writes[-1]['counter_note'] == counter_note
        events = _parse_sse(
            (await client.get(f'/api/harness/runs/{run_id}/events?follow=false', headers=headers)).text)
        check_event = next(e for e in events if e['type'] == 'delivery_check')
        assert check_event['payload']['passed'] is True
        assert 'report_ready' not in [e['type'] for e in events]
        finished_event = events[-1]
        assert finished_event['type'] == 'run_finished'
        assert finished_event['payload']['applied'] is False
        assert finished_event['payload']['proposal_status'] == expected_status
        assert kernel.proposal_calls == 1


async def test_resume_expired_conflict_marks_run_failed(monkeypatch):
    _mock_llm(monkeypatch, TASKS_PAYLOAD)
    kernel = FakeCollabKernel(decide_conflict=True)
    from langgraph.checkpoint.memory import InMemorySaver

    app = create_app(store=MemoryChatStore(), kernel=kernel, run_store=MemoryRunStore(),
                     checkpointer=InMemorySaver())
    headers = {'Authorization': 'Bearer good'}
    async with _client(app) as client:
        run = await _start_run(client)
        run_id = run['id']
        await _wait_status(client, run_id, {'awaiting_approval'}, headers)
        resp = await client.post(
            f'/api/harness/runs/{run_id}/resume', headers=headers,
            json={'proposal_id': 'prop-1', 'action': 'approve'})
        assert resp.status_code == 202
        finished = await _wait_status(client, run_id, {'completed', 'failed'}, headers)
        assert finished['status'] == 'failed'
        assert '过期' in (finished.get('error') or '')
        events = _parse_sse(
            (await client.get(f'/api/harness/runs/{run_id}/events?follow=false', headers=headers)).text)
        check_event = next(e for e in events if e['type'] == 'delivery_check')
        assert check_event['payload']['passed'] is False
        failed_checks = {c['id'] for c in check_event['payload']['checks'] if not c['passed']}
        assert 'decision_recorded' in failed_checks
        assert events[-1]['type'] == 'run_failed'
        assert kernel.upload_calls == 0
        assert kernel.proposal_calls == 1 and kernel.decide_calls == 1


async def test_resume_decide_409_replay_is_treated_as_idempotent_success(monkeypatch):
    _mock_llm(monkeypatch, TASKS_PAYLOAD)

    class ReplayKernel(FakeCollabKernel):
        async def list_proposals(self, token, drawer_id, *, goal_id=None, status=None):
            return [{'id': 'prop-1', 'status': 'approved'}]

    kernel = ReplayKernel(decide_conflict=True)
    from langgraph.checkpoint.memory import InMemorySaver

    app = create_app(store=MemoryChatStore(), kernel=kernel, run_store=MemoryRunStore(),
                     checkpointer=InMemorySaver())
    headers = {'Authorization': 'Bearer good'}
    async with _client(app) as client:
        run = await _start_run(client)
        run_id = run['id']
        await _wait_status(client, run_id, {'awaiting_approval'}, headers)
        resp = await client.post(
            f'/api/harness/runs/{run_id}/resume', headers=headers,
            json={'proposal_id': 'prop-1', 'action': 'approve'})
        assert resp.status_code == 202
        finished = await _wait_status(client, run_id, {'completed', 'failed'}, headers)
        assert finished['status'] == 'completed', finished
        assert kernel.upload_calls == 1
        events = _parse_sse(
            (await client.get(f'/api/harness/runs/{run_id}/events?follow=false', headers=headers)).text)
        decide_tool = next(e for e in events if e['type'] == 'tool_call'
                           and e['payload'].get('tool') == 'kernel.decide_proposal')
        assert decide_tool['payload']['ok'] is True
        assert decide_tool['payload']['replayed'] is True
        check_event = next(e for e in events if e['type'] == 'delivery_check')
        assert check_event['payload']['passed'] is True


async def test_run_inbox_queue_cancel_promote_consume_and_events(monkeypatch):
    _mock_llm(monkeypatch, TASKS_PAYLOAD)
    kernel = FakeCollabKernel()
    from langgraph.checkpoint.memory import InMemorySaver

    app = create_app(store=MemoryChatStore(), kernel=kernel, run_store=MemoryRunStore(),
                     checkpointer=InMemorySaver())
    headers = {'Authorization': 'Bearer good'}
    async with _client(app) as client:
        run = await _start_run(client)
        run_id = run['id']
        await _wait_status(client, run_id, {'awaiting_approval'}, headers)

        empty = await client.get(f'/api/harness/runs/{run_id}/inbox', headers=headers)
        assert empty.status_code == 200 and empty.json()['items'] == []

        first = await client.post(
            f'/api/harness/runs/{run_id}/inbox', headers=headers,
            json={'content': '补充：加入安全评审'})
        assert first.status_code == 201, first.text
        item1 = first.json()
        assert item1['status'] == 'queued' and item1['mode'] == 'queue'
        # Item strictly matches contracts/run-inbox.schema.json (no internal tenant_id/user_id)
        assert set(item1.keys()) == {'id', 'run_id', 'content', 'mode', 'status', 'created_at', 'updated_at'}
        # Default mode is queue; extra fields / invalid modes are rejected by strict schema
        bad_mode = await client.post(
            f'/api/harness/runs/{run_id}/inbox', headers=headers,
            json={'content': 'x', 'mode': 'immediate'})
        assert bad_mode.status_code == 422
        extra_field = await client.post(
            f'/api/harness/runs/{run_id}/inbox', headers=headers,
            json={'content': 'x', 'mode': 'queue', 'unexpected': True})
        assert extra_field.status_code == 422

        listed = await client.get(f'/api/harness/runs/{run_id}/inbox', headers=headers)
        assert [i['id'] for i in listed.json()['items']] == [item1['id']]

        cancelled = await client.delete(
            f'/api/harness/runs/{run_id}/inbox/{item1["id"]}', headers=headers)
        assert cancelled.status_code == 200
        assert cancelled.json()['cancelled'] is True
        assert cancelled.json()['item']['status'] == 'cancelled'
        # Cancelled items cannot be promoted again
        promote_cancelled = await client.post(
            f'/api/harness/runs/{run_id}/inbox/{item1["id"]}/promote', headers=headers)
        assert promote_cancelled.status_code == 409

        second = await client.post(
            f'/api/harness/runs/{run_id}/inbox', headers=headers,
            json={'content': '追加：加上回归测试', 'mode': 'queue'})
        item2 = second.json()
        promoted = await client.post(
            f'/api/harness/runs/{run_id}/inbox/{item2["id"]}/promote', headers=headers)
        assert promoted.status_code == 200
        assert promoted.json()['status'] == 'promoted'
        promote_twice = await client.post(
            f'/api/harness/runs/{run_id}/inbox/{item2["id"]}/promote', headers=headers)
        assert promote_twice.status_code == 409

        events_before_resume = _parse_sse(
            (await client.get(f'/api/harness/runs/{run_id}/events?follow=false', headers=headers)).text)
        queue_actions = [e['payload'].get('action') for e in events_before_resume if e['type'] == 'queue_updated']
        assert queue_actions == ['queued', 'cancelled', 'queued', 'promoted']

        resp = await client.post(
            f'/api/harness/runs/{run_id}/resume', headers=headers,
            json={'proposal_id': 'prop-1', 'action': 'approve'})
        assert resp.status_code == 202
        finished = await _wait_status(client, run_id, {'completed', 'failed'}, headers)
        assert finished['status'] == 'completed'

        final_items = (await client.get(f'/api/harness/runs/{run_id}/inbox', headers=headers)).json()['items']
        by_id = {i['id']: i for i in final_items}
        assert by_id[item1['id']]['status'] == 'cancelled'
        assert by_id[item2['id']]['status'] == 'consumed'

        events = _parse_sse(
            (await client.get(f'/api/harness/runs/{run_id}/events?follow=false', headers=headers)).text)
        assert [e['seq'] for e in events] == list(range(1, len(events) + 1))
        queue_actions_all = [e['payload'].get('action') for e in events if e['type'] == 'queue_updated']
        assert queue_actions_all == ['queued', 'cancelled', 'queued', 'promoted', 'consumed']
        consumed_event = [e for e in events if e['type'] == 'queue_updated'][-1]
        assert consumed_event['payload']['item_ids'] == [item2['id']]
        html = next(w['html'] for w in kernel.writes if w['op'] == 'upload_asset')
        assert '追加：加上回归测试' in html
        assert '补充：加入安全评审' not in html

        # Terminal run: queueing and cancelling consumed items are rejected
        closed_queue = await client.post(
            f'/api/harness/runs/{run_id}/inbox', headers=headers, json={'content': '迟到的消息'})
        assert closed_queue.status_code == 409
        delete_consumed = await client.delete(
            f'/api/harness/runs/{run_id}/inbox/{item2["id"]}', headers=headers)
        assert delete_consumed.status_code == 409

        # Cross-user access is rejected as not found (no existence leak)
        other_headers = {'Authorization': 'Bearer other'}
        assert (await client.get(f'/api/harness/runs/{run_id}', headers=other_headers)).status_code == 404
        assert (await client.get(f'/api/harness/runs/{run_id}/inbox', headers=other_headers)).status_code == 404
        assert (await client.get(f'/api/harness/runs/{run_id}/events?follow=false', headers=other_headers)).status_code == 404
        assert (await client.post(
            f'/api/harness/runs/{run_id}/resume', headers=other_headers,
            json={'proposal_id': 'prop-1', 'action': 'approve'})).status_code == 404


async def test_privacy_gate_blocks_llm_and_fails_run_closed(monkeypatch):
    def llm_must_not_be_called(timeout):
        raise AssertionError('LLM must never be called when Kernel privacy gate blocked the drawer')

    monkeypatch.setattr('app.llm._http_client', llm_must_not_be_called)
    kernel = FakeCollabKernel(privacy_blocked=True)
    from langgraph.checkpoint.memory import InMemorySaver

    app = create_app(store=MemoryChatStore(), kernel=kernel, run_store=MemoryRunStore(),
                     checkpointer=InMemorySaver())
    headers = {'Authorization': 'Bearer good'}
    async with _client(app) as client:
        run = await _start_run(client)
        run_id = run['id']
        failed = await _wait_status(client, run_id, {'failed', 'completed'}, headers)
        assert failed['status'] == 'failed'
        assert '禁止 AI 读取' in (failed.get('error') or '')
        assert kernel.proposal_calls == 0 and kernel.writes == []
        events = _parse_sse(
            (await client.get(f'/api/harness/runs/{run_id}/events?follow=false', headers=headers)).text)
        assert [e['seq'] for e in events] == list(range(1, len(events) + 1))
        assert events[-1]['type'] == 'run_failed'
        research_done = [e for e in events if e['type'] == 'step_completed' and e['step_id'] == 'step_research']
        assert research_done and research_done[0]['status'] == 'failed'


async def test_breakdown_fails_truthfully_when_model_unavailable(monkeypatch):
    """模型调用失败必须如实失败（不得静默改用确定性模板假装修好）。"""
    _mock_llm(monkeypatch, TASKS_PAYLOAD, status_code=502)
    kernel = FakeCollabKernel()
    from langgraph.checkpoint.memory import InMemorySaver

    app = create_app(store=MemoryChatStore(), kernel=kernel, run_store=MemoryRunStore(),
                     checkpointer=InMemorySaver())
    headers = {'Authorization': 'Bearer good'}
    async with _client(app) as client:
        run = await _start_run(client)
        run_id = run['id']
        failed = await _wait_status(client, run_id, {'awaiting_approval', 'failed'}, headers)
        assert failed['status'] == 'failed', failed
        assert kernel.proposal_calls == 0
        assert kernel.writes == []
        events = _parse_sse(
            (await client.get(f'/api/harness/runs/{run_id}/events?follow=false', headers=headers)).text)
        assert events[-1]['type'] == 'run_failed'
        assert 'awaiting_approval' not in [e['type'] for e in events]
        llm_tool = next(
            e for e in events if e['type'] == 'tool_call' and e['payload'].get('tool') == 'llm.chat_completion')
        assert llm_tool['status'] == 'failed' and 'HTTP 502' in (llm_tool['payload'].get('error') or '')
        assert '模型' in (failed.get('error') or '')


async def test_breakdown_placeholder_output_fails_truthfully_without_template(monkeypatch):
    """真实小模型常把提示词示例“任务标题/任务说明”原样吐回；必须判无效并如实失败，不得写占位任务或静默套模板。"""
    _mock_llm(monkeypatch, {
        'tasks': [
            {'key': 't1', 'title': '任务标题', 'description': '任务说明', 'priority': 'medium'},
            {'key': 't2', 'title': '任务2', 'description': '任务描述', 'priority': 'low'},
        ],
    })
    kernel = FakeCollabKernel()
    from langgraph.checkpoint.memory import InMemorySaver

    app = create_app(store=MemoryChatStore(), kernel=kernel, run_store=MemoryRunStore(),
                     checkpointer=InMemorySaver())
    headers = {'Authorization': 'Bearer good'}
    async with _client(app) as client:
        run = await _start_run(client)
        run_id = run['id']
        failed = await _wait_status(client, run_id, {'awaiting_approval', 'failed'}, headers)
        assert failed['status'] == 'failed', failed
        assert '占位任务标题' in (failed.get('error') or '')
        events = _parse_sse(
            (await client.get(f'/api/harness/runs/{run_id}/events?follow=false', headers=headers)).text)
        assert events[-1]['type'] == 'run_failed'
        llm_tool = next(
            e for e in events if e['type'] == 'tool_call' and e['payload'].get('tool') == 'llm.chat_completion')
        assert llm_tool['status'] == 'failed'
        assert llm_tool['payload']['error'] == 'invalid_breakdown'
        assert llm_tool['payload']['placeholder_dropped'] == 2
        assert '占位' in llm_tool['payload']['summary']
        # 不得写库、不得起草提案或套用模板
        assert kernel.proposal_calls == 0
        assert kernel.writes == []
        assert 'awaiting_approval' not in [e['type'] for e in events]


def test_placeholder_titles_are_rejected_before_normalization():
    from app.collab_graph import _is_placeholder_description, _is_placeholder_title, _normalize_breakdown

    for bad in ('任务标题', '任务名称', '任务1', '任务 2', 'Task Title', 'task 3', '子任务1', ''):
        assert _is_placeholder_title(bad) is True, bad
    for good in ('盘点十店现有物料库存并列出缺口', '发布新版协作空间'):
        assert _is_placeholder_title(good) is False, good
    assert _is_placeholder_description('任务说明') is True
    assert _is_placeholder_description('逐店核对清单并汇总缺口表') is False
    dropped: list[str] = []
    tasks = _normalize_breakdown(
        {'tasks': [{'key': 't1', 'title': '任务标题', 'description': '任务说明'}]},
        max_tasks=5, dropped_placeholders=dropped,
    )
    assert tasks == [] and dropped == ['任务标题']


async def test_collab_uses_only_model_management_config_not_env_fallback(monkeypatch):
    from app.config import get_harness_settings

    monkeypatch.setenv('LLM_BASE_URL', 'https://env-model.example/v1')
    monkeypatch.setenv('LLM_API_KEY', 'env-key')
    monkeypatch.setenv('LLM_MODEL_ID', 'env-model')
    get_harness_settings.cache_clear()

    def llm_must_not_be_called(timeout):
        raise AssertionError('collab runs must not use process env model fallback')

    monkeypatch.setattr('app.llm._http_client', llm_must_not_be_called)
    kernel = FakeCollabKernel(configured=False)
    from langgraph.checkpoint.memory import InMemorySaver

    try:
        app = create_app(store=MemoryChatStore(), kernel=kernel, run_store=MemoryRunStore(),
                         checkpointer=InMemorySaver())
        headers = {'Authorization': 'Bearer good'}
        async with _client(app) as client:
            run = await _start_run(client)
            run_id = run['id']
            failed = await _wait_status(client, run_id, {'awaiting_approval', 'failed'}, headers)
            assert failed['status'] == 'failed', failed
            assert '模型管理台' in (failed.get('error') or '')
            events = _parse_sse(
                (await client.get(f'/api/harness/runs/{run_id}/events?follow=false', headers=headers)).text)
            llm_tools = [e for e in events if e['type'] == 'tool_call'
                         and e['payload'].get('tool') == 'llm.chat_completion']
            assert llm_tools == []
            assert events[-1]['type'] == 'run_failed'
            assert kernel.proposal_calls == 0 and kernel.writes == []
            assert kernel.model_config_calls >= 1
    finally:
        get_harness_settings.cache_clear()


def test_dag_validation_rejects_cycles_self_loops_and_bad_refs():
    from app.collab_graph import _filter_acyclic_edges, _normalize_breakdown, is_acyclic

    nodes = {'a', 'b', 'c'}
    assert is_acyclic(nodes, [{'from_task_id': 'a', 'to_task_id': 'b'},
                              {'from_task_id': 'b', 'to_task_id': 'c'}]) is True
    assert is_acyclic(nodes, [{'from_task_id': 'a', 'to_task_id': 'b'},
                              {'from_task_id': 'b', 'to_task_id': 'a'}]) is False
    assert is_acyclic(nodes, [{'from_task_id': 'a', 'to_task_id': 'a'}]) is False
    assert is_acyclic(nodes, [{'from_task_id': 'a', 'to_task_id': 'missing'}]) is False
    kept, dropped = _filter_acyclic_edges(nodes, [
        {'from_task_id': 'a', 'to_task_id': 'b'},
        {'from_task_id': 'b', 'to_task_id': 'c'},
        {'from_task_id': 'c', 'to_task_id': 'a'},  # would close a cycle -> dropped
        {'from_task_id': 'a', 'to_task_id': 'a'},  # self loop -> dropped
        {'from_task_id': 'a', 'to_task_id': 'b'},  # duplicate -> dropped
    ])
    assert len(kept) == 2 and len(dropped) == 3
    assert is_acyclic(nodes, kept)
    normalized = _normalize_breakdown({'tasks': [
        {'key': 't1', 'title': 'A', 'priority': 'urgent'},
        {'key': 't2', 'title': 'B', 'priority': 'not-a-priority', 'depends_on': ['t1']},
        {'key': 't3', 'title': '', 'description': 'empty title skipped'},
    ]}, max_tasks=10)
    assert len(normalized) == 2
    assert normalized[1]['priority'] == 'medium'
    assert normalized[1]['depends_on'] == [normalized[0]['task_id']]

    # LLM-supplied assignee/due_at must be validated or dropped before reaching Kernel apply
    valid_user = str(uuid.uuid4())
    cleaned = _normalize_breakdown({'tasks': [
        {'key': 'a', 'title': 'A', 'assignee_user_id': 'not-a-uuid', 'due_at': 'next friday'},
        {'key': 'b', 'title': 'B', 'assignee_user_id': valid_user, 'due_at': '2027-01-02T03:04:05Z'},
    ]}, max_tasks=10)
    assert cleaned[0]['assignee_user_id'] is None and cleaned[0]['due_at'] is None
    assert cleaned[1]['assignee_user_id'] == valid_user
    assert cleaned[1]['due_at'] == '2027-01-02T03:04:05Z'

    from app.collab_graph import _build_changes
    changes = _build_changes(
        [{'task_id': str(uuid.uuid4()), 'title': 'X', 'assignee_user_id': 'bad',
          'due_at': 'not-a-date', 'priority': 'high'}],
        [], goal={'origin_id': str(uuid.uuid4())},
    )
    assert changes[0]['after']['assignee_user_id'] is None
    assert changes[0]['after']['due_at'] is None


def test_interrupt_node_is_pure_no_side_effects():
    source = inspect.getsource(step_await_approval)
    assert 'interrupt(' in source
    assert 'await ' not in source
    assert '.emit(' not in source
    assert 'kernel.' not in source
    assert '.store.' not in source


def test_report_is_self_contained_and_escapes_dynamic_values():
    html = build_report_html(
        run_id='run_x',
        goal={'id': 'g1', 'drawer_id': 'd1', 'title': '<script>alert(1)</script>',
              'origin_id': 'origin-x'},
        summary='摘要 & "引号" <b>粗体</b>',
        tasks=[{'task_id': 't1', 'title': '</script><img src=x onerror=alert(1)>',
                'description': '<iframe src=//evil>', 'priority': 'high', 'assignee_user_id': None}],
        edges=[],
        evidence=[{'key': 'goal_graph', 'tier': 'verified', 'source': 'kernel:goal:g1',
                   'detail': '<script>x</script>'}],
        delivery_checks=[{'id': 'c1', 'label': '标题', 'passed': True, 'evidence_tier': 'derived',
                          'detail': 'ok'}],
        decision={'action': 'approve', 'applied': True},
    )
    lowered = html.lower()
    assert '<script' not in lowered
    assert '<iframe' not in lowered
    assert '<img' not in lowered
    assert '&lt;img src=x onerror=alert(1)&gt;' in html  # attribute stays inert escaped text
    assert '&lt;script&gt;alert(1)&lt;/script&gt;' in html
    assert '&lt;/script&gt;&lt;img' in html
    assert 'Content-Security-Policy' in html
    assert "default-src 'none'" in html
    assert 'http://' not in lowered and 'https://' not in lowered
    assert 'cdn' not in lowered
    assert '原文 / 工具直读' in html and '确定性推导' in html
    assert '合理推断' in html and '未知 / 缺证据' in html


async def test_postgres_checkpointer_lifecycle_uses_harness_dsn_only():
    settings = HarnessSettings(
        harness_database_url='postgresql+asyncpg://drawer_hub:secret@db:5432/drawer_hub_harness',
        harness_checkpointer_pool_size=3,
    )
    assert settings.harness_psycopg_dsn() == 'postgresql://drawer_hub:secret@db:5432/drawer_hub_harness'
    assert settings.harness_psycopg_dsn().endswith('/drawer_hub_harness')
    assert '+asyncpg' not in settings.harness_psycopg_dsn()

    class FakePool:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.opened = False
            self.closed = False

        async def open(self, wait=False):
            self.opened = True

        async def close(self):
            self.closed = True

    class FakeSaver:
        def __init__(self, pool):
            self.pool = pool
            self.conn = pool
            self.setup_called = False

        async def setup(self):
            self.setup_called = True

    lifecycle = PostgresCheckpointerLifecycle.from_settings(
        settings, pool_factory=FakePool, saver_factory=FakeSaver)
    saver = await lifecycle.open()
    pool = saver.pool
    assert saver.setup_called and pool.opened
    assert pool.kwargs['conninfo'] == 'postgresql://drawer_hub:secret@db:5432/drawer_hub_harness'
    assert pool.kwargs['max_size'] == 3
    assert pool.kwargs['kwargs']['autocommit'] is True
    assert pool.kwargs['kwargs']['prepare_threshold'] == 0
    assert await lifecycle.open() is saver  # idempotent open
    await lifecycle.close()
    assert pool.closed
    assert lifecycle.checkpointer is None


def test_harness_no_direct_kernel_sql_and_langgraph_only_in_harness():
    root = Path(__file__).resolve().parents[1] / 'app'
    forbidden_imports = ('from kernel', 'import kernel', 'app.models.drawer', 'kernel.app')
    sql_engine_users: list[str] = []
    langgraph_users: list[str] = []
    kernel_table_sql = ('collab_goals', 'collab_tasks', 'plan_change_proposals', 'space_chat_messages')
    for py in root.rglob('*.py'):
        source = py.read_text(encoding='utf-8')
        for token in forbidden_imports:
            assert token not in source, f'{py}: forbidden {token}'
        if 'create_async_engine' in source:
            sql_engine_users.append(py.name)
            assert py.name == 'db.py' and 'harness_database_url' in source
        if 'langgraph' in source:
            langgraph_users.append(py.name)
        for table in kernel_table_sql:
            assert table not in source, f'{py}: harness must not touch kernel table {table}'
    assert sql_engine_users == ['db.py']
    assert set(langgraph_users).issubset({'collab_graph.py', 'checkpointer.py', 'main.py', 'run_manager.py'})
    checkpointer_src = (root / 'checkpointer.py').read_text(encoding='utf-8')
    assert 'kernel_base_url' not in checkpointer_src
    assert 'harness_psycopg_dsn' in checkpointer_src
    kernel_client_src = (root / 'kernel_client.py').read_text(encoding='utf-8')
    assert 'sqlalchemy' not in kernel_client_src and 'psycopg' not in kernel_client_src
    assert 'asyncpg' not in kernel_client_src
    # Kernel client has all contract endpoints and idempotency header support
    for endpoint in (
        '/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/graph',
        '/api/v1/drawers/{drawer_id}/collab/proposals',
        '/api/v1/drawers/{drawer_id}/collab/proposals/{proposal_id}/decide',
        '/api/v1/drawers/{drawer_id}/assets',
        '/api/v1/drawers/{drawer_id}/chat/messages',
    ):
        assert endpoint in kernel_client_src
    assert 'Idempotency-Key' in kernel_client_src
    # pyproject pins the LangGraph stack inside harness only
    pyproject = (Path(__file__).resolve().parents[1] / 'pyproject.toml').read_text(encoding='utf-8')
    assert 'langgraph>=1.0' in pyproject
    assert 'langgraph-checkpoint-postgres' in pyproject
    assert 'psycopg[binary,pool]' in pyproject
    assert 'sqlalchemy[asyncio]' in pyproject and 'asyncpg' in pyproject


async def test_kernel_client_http_shapes_match_kernel_contract(monkeypatch):
    """Exercise the real KernelClient HTTP serialization (headers / multipart / query params)
    against a mock transport, mirroring Lane A's route signatures."""
    import app.kernel_client as kc_module
    from app.kernel_client import KernelClient

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path.endswith('/assets'):
            return httpx.Response(200, json={'id': 'asset-http-1'})
        if path.endswith('/chat/messages'):
            return httpx.Response(200, json={'id': 'msg-http-1'})
        if path.endswith('/proposals') and request.method == 'GET':
            return httpx.Response(200, json=[])
        if path.endswith('/proposals'):
            return httpx.Response(201, json={'id': 'prop-http-1', 'status': 'pending'})
        if path.endswith('/decide'):
            return httpx.Response(200, json={'id': 'prop-http-1', 'status': 'approved'})
        return httpx.Response(404, json={'detail': 'not found'})

    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    def factory(*args, **kwargs):
        return real_async_client(transport=transport)

    monkeypatch.setattr(kc_module.httpx, 'AsyncClient', factory)
    client = KernelClient(base_url='http://kernel.test', internal_token='svc-token')

    await client.create_proposal(
        'user-token', 'drawer-1',
        payload={'goal_id': 'g1', 'run_id': 'run-1', 'summary': 's',
                 'changes_json': [], 'expires_at': '2027-01-01T02:00:00Z'},
        idempotency_key='proposal:run-1')
    req = seen[-1]
    assert req.method == 'POST'
    assert req.url.path == '/api/v1/drawers/drawer-1/collab/proposals'
    assert req.headers['authorization'] == 'Bearer user-token'
    assert req.headers['idempotency-key'] == 'proposal:run-1'
    body = json.loads(req.content)
    assert body['idempotency_key'] == 'proposal:run-1' and body['goal_id'] == 'g1'

    await client.decide_proposal(
        'user-token', 'drawer-1', 'prop-http-1', action='approve', idempotency_key='decide:prop-http-1')
    req = seen[-1]
    assert req.url.path == '/api/v1/drawers/drawer-1/collab/proposals/prop-http-1/decide'
    assert req.headers['idempotency-key'] == 'decide:prop-http-1'
    assert json.loads(req.content) == {'action': 'approve'}

    await client.post_chat_message(
        'user-token', 'drawer-1', msg_type='report_card', content_text='报告',
        payload_json={'report_asset_id': 'asset-http-1'}, idempotency_key='chat-report:run-1')
    req = seen[-1]
    assert req.url.path == '/api/v1/drawers/drawer-1/chat/messages'
    assert req.headers['x-service-token'] == 'svc-token'
    assert req.headers['idempotency-key'] == 'chat-report:run-1'
    chat_body = json.loads(req.content)
    assert chat_body['sender_type'] == 'agent' and chat_body['msg_type'] == 'report_card'

    await client.upload_asset(
        'user-token', 'drawer-1', filename='report.html', content=b'<html></html>',
        mime_type='text/html', commit_message='报告', tags=['ai-report'], idempotency_key='report:run-1')
    req = seen[-1]
    assert req.url.path == '/api/v1/drawers/drawer-1/assets'
    assert req.headers['idempotency-key'] == 'report:run-1'
    assert req.headers['content-type'].startswith('multipart/form-data')
    assert b'name="commit_message"' in req.content
    assert b'name="tags_json"' in req.content
    assert b'name="file"; filename="report.html"' in req.content
    assert b'<html></html>' in req.content

    assert await client.list_proposals('user-token', 'drawer-1', goal_id='g1') == []
    req = seen[-1]
    assert req.method == 'GET'
    assert req.url.path == '/api/v1/drawers/drawer-1/collab/proposals'
    assert req.url.params.get('goal_id') == 'g1'


async def test_sequential_runs_same_thread_do_not_leak_stale_report_and_block_concurrent_active(monkeypatch):
    """thread_id is shared per drawer/goal/room: a new run must start from clean state and only
    one active (running/awaiting_approval) run may exist per thread."""
    _mock_llm(monkeypatch, TASKS_PAYLOAD)
    kernel = FakeCollabKernel()
    run_store = MemoryRunStore()
    from langgraph.checkpoint.memory import InMemorySaver

    app = create_app(store=MemoryChatStore(), kernel=kernel, run_store=run_store,
                     checkpointer=InMemorySaver())
    headers = {'Authorization': 'Bearer good'}
    async with _client(app) as client:
        first = await _start_run(client)
        await _wait_status(client, first['id'], {'awaiting_approval'}, headers)
        # A second run on the same thread while the first is still active is rejected (DB + store guard)
        conflict = await client.post('/api/harness/runs', headers=headers, json={
            'drawer_id': 'drawer-1', 'goal_id': 'goal-1', 'room_id': 'room-1', 'prompt': 'dup'})
        assert conflict.status_code == 409, conflict.text
        resp1 = await client.post(
            f'/api/harness/runs/{first["id"]}/resume', headers=headers,
            json={'proposal_id': 'prop-1', 'action': 'approve'})
        assert resp1.status_code == 202
        done1 = await _wait_status(client, first['id'], {'completed', 'failed'}, headers)
        assert done1['status'] == 'completed' and done1['report_asset_id'] == 'asset-report-1'

        # Second run reuses the same thread_id; reject must NOT inherit the prior run's report state.
        second = await _start_run(client)
        assert second['id'] != first['id'] and second['thread_id'] == first['thread_id']
        paused2 = await _wait_status(client, second['id'], {'awaiting_approval', 'failed'}, headers)
        assert paused2['status'] == 'awaiting_approval', paused2
        assert paused2['proposal_id'] == 'prop-2', paused2
        resp2 = await client.post(
            f'/api/harness/runs/{second["id"]}/resume', headers=headers,
            json={'proposal_id': 'prop-2', 'action': 'reject'})
        assert resp2.status_code == 202
        done2 = await _wait_status(client, second['id'], {'completed', 'failed'}, headers)
        assert done2['status'] == 'completed', done2
        assert done2['report_asset_id'] is None, 'stale report_asset_id leaked from previous run on same thread'
        events2 = _parse_sse((await client.get(
            f'/api/harness/runs/{second["id"]}/events?follow=false', headers=headers)).text)
        assert [e['seq'] for e in events2] == list(range(1, len(events2) + 1))
        assert {e['run_id'] for e in events2} == {second['id']}
        assert 'report_ready' not in [e['type'] for e in events2]
        finished2 = events2[-1]
        assert finished2['type'] == 'run_finished'
        assert finished2['payload']['report_asset_id'] is None
        assert finished2['payload']['applied'] is False

        # Third run (approve) produces its own fresh report.
        third = await _start_run(client)
        await _wait_status(client, third['id'], {'awaiting_approval'}, headers)
        resp3 = await client.post(
            f'/api/harness/runs/{third["id"]}/resume', headers=headers,
            json={'proposal_id': 'prop-3', 'action': 'approve'})
        assert resp3.status_code == 202
        done3 = await _wait_status(client, third['id'], {'completed', 'failed'}, headers)
        assert done3['status'] == 'completed'
        assert done3['report_asset_id'] == 'asset-report-2'
    assert kernel.proposal_calls == 3 and kernel.decide_calls == 3 and kernel.upload_calls == 2


async def test_sse_follow_stream_closes_promptly_after_run_finishes(monkeypatch):
    """A live follow=true stream must wake on the terminal status transition (not wait for the
    15s heartbeat) and deliver the final run_finished event before closing."""
    _mock_llm(monkeypatch, TASKS_PAYLOAD)
    kernel = FakeCollabKernel()
    from langgraph.checkpoint.memory import InMemorySaver

    app = create_app(store=MemoryChatStore(), kernel=kernel, run_store=MemoryRunStore(),
                     checkpointer=InMemorySaver())
    headers = {'Authorization': 'Bearer good'}
    async with _client(app) as client:
        run = await _start_run(client, room_id=None)
        run_id = run['id']
        await _wait_status(client, run_id, {'awaiting_approval'}, headers)

        follow_task = asyncio.create_task(
            client.get(f'/api/harness/runs/{run_id}/events?follow=true', headers=headers))
        await asyncio.sleep(0.05)  # let the follower subscribe and replay initial events
        resp = await client.post(
            f'/api/harness/runs/{run_id}/resume', headers=headers,
            json={'proposal_id': 'prop-1', 'action': 'approve'})
        assert resp.status_code == 202
        await _wait_status(client, run_id, {'completed', 'failed'}, headers)

        streamed = await asyncio.wait_for(follow_task, timeout=3.0)
        assert streamed.status_code == 200
        events = _parse_sse(streamed.text)
        assert [e['seq'] for e in events] == list(range(1, len(events) + 1))
        assert events[-1]['type'] == 'run_finished'
        assert events[-1]['payload']['status'] == 'completed'
        assert events[-1]['payload']['report_asset_id'] == 'asset-report-1'
        replayed = _parse_sse((await client.get(
            f'/api/harness/runs/{run_id}/events?follow=false', headers=headers)).text)
        assert events == replayed
    assert kernel.proposal_calls == 1 and kernel.decide_calls == 1 and kernel.upload_calls == 1


async def test_recover_orphaned_running_runs_and_keep_awaiting_runs_resumable():
    from langgraph.checkpoint.memory import InMemorySaver

    from app.run_manager import RunManager

    store = MemoryRunStore()
    manager = RunManager(
        store=store, kernel=FakeCollabKernel(), checkpointer=InMemorySaver(),
        settings=HarnessSettings(collab_sse_heartbeat_seconds=0.05),
    )
    orphan = await store.create_run(
        thread_id='drawer:d1:goal:g1:room:none', user_id='user-1', tenant_id='tenant-1',
        drawer_id='d1', goal_id='g1', room_id=None, prompt='orphan')
    waiting = await store.create_run(
        thread_id='drawer:d1:goal:g2:room:none', user_id='user-1', tenant_id='tenant-1',
        drawer_id='d1', goal_id='g2', room_id=None, prompt='waiting')
    await store.update_run(run_id=waiting['id'], status='awaiting_approval', proposal_id='prop-w')

    assert await manager.recover_orphaned_runs() == 1
    orphan_row = await store.get_run(run_id=orphan['id'], user_id='user-1')
    assert orphan_row['status'] == 'failed'
    assert '中断' in (orphan_row['error'] or '')
    orphan_events = await store.list_events(orphan['id'])
    assert [e['type'] for e in orphan_events] == ['run_failed']
    assert orphan_events[0]['payload']['status'] == 'failed'
    assert orphan_events[0]['payload']['error_type'] == 'OrphanedRunRecovered'
    # awaiting_approval runs survive a restart (checkpointed in PostgreSQL, resumable later)
    waiting_row = await store.get_run(run_id=waiting['id'], user_id='user-1')
    assert waiting_row['status'] == 'awaiting_approval'
    assert waiting_row['proposal_id'] == 'prop-w'
    assert await manager.recover_orphaned_runs() == 0
    await manager.shutdown()


async def test_shutdown_cancels_inflight_run_marks_failed_and_emits_terminal_event():
    from langgraph.checkpoint.memory import InMemorySaver

    from app.run_manager import RunManager

    started_evt = asyncio.Event()

    class SlowKernel(FakeCollabKernel):
        async def get_collab_goal_graph(self, token, drawer_id, goal_id):
            started_evt.set()
            await asyncio.Event().wait()

    store = MemoryRunStore()
    manager = RunManager(
        store=store, kernel=SlowKernel(), checkpointer=InMemorySaver(),
        settings=HarnessSettings(collab_sse_heartbeat_seconds=0.05),
    )
    run = await manager.start_run(
        token='good', user_id='user-1', tenant_id='tenant-1',
        drawer_id='drawer-1', goal_id='goal-1', room_id=None, prompt='p')
    await asyncio.wait_for(started_evt.wait(), timeout=2.0)
    await manager.shutdown()

    row = await store.get_run(run_id=run['id'], user_id='user-1')
    assert row['status'] == 'failed', row
    assert '关闭' in (row['error'] or '')
    events = await store.list_events(run['id'])
    assert [e['seq'] for e in events] == list(range(1, len(events) + 1))
    assert events[-1]['type'] == 'run_failed'
    assert events[-1]['payload']['error_type'] == 'RunCancelledOnShutdown'
    assert events[-1]['payload']['status'] == 'failed'


async def test_sse_follow_polls_persisted_events_when_bus_wakeup_is_missed():
    """A follower must still receive events appended directly to the store (e.g. emitted by
    another worker) via the persisted-event poll, not only via the in-process bus."""
    from langgraph.checkpoint.memory import InMemorySaver

    from app.run_events import build_event
    from app.run_manager import RunManager

    store = MemoryRunStore()
    manager = RunManager(
        store=store, kernel=FakeCollabKernel(), checkpointer=InMemorySaver(),
        settings=HarnessSettings(collab_sse_heartbeat_seconds=0.05),
    )
    run = await store.create_run(
        thread_id='thread-sse', user_id='user-1', tenant_id='tenant-1',
        drawer_id='d1', goal_id='g1', room_id=None, prompt='p')
    run_id = run['id']
    gen = manager.iter_events(run_id=run_id, user_id='user-1', after_seq=0, follow=True)

    async def _next_event():
        return await gen.__anext__()

    pending = asyncio.ensure_future(_next_event())
    # Append straight to the store WITHOUT publishing on the in-process bus.
    envelope = build_event(
        run_id=run_id, thread_id='thread-sse', seq=1, type='queue_updated', step_id='run_inbox',
        step_label='待发送队列', duration_ms=0, status='done', evidence_tier='verified',
        payload={'action': 'queued', 'item_id': 'inbox-1'},
    )
    await store.append_event(run_id, envelope)
    received = await asyncio.wait_for(pending, timeout=1.0)
    while received is None:  # skip heartbeat sentinels
        received = await asyncio.wait_for(gen.__anext__(), timeout=1.0)
    assert received['seq'] == 1 and received['type'] == 'queue_updated'
    assert received['payload']['item_id'] == 'inbox-1'

    await store.update_run(run_id=run_id, status='completed')
    trailing = [item async for item in gen if item is not None]
    assert trailing == []
    await manager.shutdown()


async def test_lifespan_checkpointer_fail_fast_and_explicit_memory_opt_in(monkeypatch):
    """Startup must never silently degrade to InMemorySaver when Postgres checkpointer fails."""
    import app.main as main_module

    class BrokenLifecycle:
        @classmethod
        def from_settings(cls, settings):
            return cls()

        async def open(self):
            raise ConnectionError('db down')

        async def close(self):
            return None

    monkeypatch.setattr(main_module, 'PostgresCheckpointerLifecycle', BrokenLifecycle)
    monkeypatch.setattr(
        main_module,
        'get_harness_settings',
        lambda: HarnessSettings(
            harness_database_url='postgresql+asyncpg://u:p@127.0.0.1:1/harness_test',
            harness_allow_inmemory_checkpointer=False,
        ),
    )
    app_strict = create_app(store=MemoryChatStore(), kernel=FakeCollabKernel(), run_store=MemoryRunStore())
    with pytest.raises(RuntimeError, match='HARNESS_ALLOW_INMEMORY_CHECKPOINTER=1'):
        async with app_strict.router.lifespan_context(app_strict):
            pass

    monkeypatch.setattr(
        main_module,
        'get_harness_settings',
        lambda: HarnessSettings(
            harness_database_url='postgresql+asyncpg://u:p@127.0.0.1:1/harness_test',
            harness_allow_inmemory_checkpointer=True,
        ),
    )
    app_opt_in = create_app(store=MemoryChatStore(), kernel=FakeCollabKernel(), run_store=MemoryRunStore())
    async with app_opt_in.router.lifespan_context(app_opt_in):
        async with _client(app_opt_in) as client:
            health = await client.get('/healthz')
            assert health.status_code == 200
            assert health.json()['checkpointer'] == 'memory'


# ---------------------------------------------------------------------------
# Round-2 hardening: cross-member collaboration, stale awaiting runs, inbox -> next prompt
# ---------------------------------------------------------------------------

class MemberAwareKernel(FakeCollabKernel):
    """Fake kernel exposing per-token drawer capabilities (mirrors Kernel GET /api/v1/drawers)."""

    def __init__(self, *, member_caps: dict[str, set[str]] | None = None, **kwargs):
        super().__init__(**kwargs)
        self.member_caps = dict(member_caps or {})

    async def list_drawers(self, token: str):
        caps = self.member_caps.get(token)
        if caps is None:
            return {'accessible': [], 'discoverable': []}
        return {'accessible': [{'id': 'drawer-1', 'capabilities': sorted(caps)}], 'discoverable': []}

    async def list_proposals(self, token: str, drawer_id: str, *, goal_id: str | None = None,
                             status: str | None = None):
        return [
            dict(p) for p in self.proposals.values()
            if (goal_id is None or p.get('goal_id') == goal_id)
            and (status is None or p.get('status') == status)
        ]


async def test_drawer_member_with_edit_can_resume_and_follow_run_but_viewer_cannot(monkeypatch):
    """Kernel decides proposals; any drawer member with real edit_own must be able to continue the
    run (otherwise B approving A's proposal leaves the run stuck in awaiting_approval forever)."""
    _mock_llm(monkeypatch, TASKS_PAYLOAD)
    kernel = MemberAwareKernel(member_caps={
        'other': {'view_meta', 'preview', 'download', 'upload', 'edit_own', 'manage_collection'},
        'viewer': {'view_meta', 'preview'},
    })
    kernel.users['viewer'] = {'id': 'user-3', 'tenant_id': 'tenant-1'}
    from langgraph.checkpoint.memory import InMemorySaver

    app = create_app(store=MemoryChatStore(), kernel=kernel, run_store=MemoryRunStore(),
                     checkpointer=InMemorySaver())
    owner = {'Authorization': 'Bearer good'}
    member = {'Authorization': 'Bearer other'}
    viewer = {'Authorization': 'Bearer viewer'}
    async with _client(app) as client:
        run = await _start_run(client, room_id=None, headers=owner)
        run_id = run['id']
        await _wait_status(client, run_id, {'awaiting_approval'}, owner)

        # Viewer (drawer member without edit_own): may read run + follow events, may not resume or queue.
        assert (await client.get(f'/api/harness/runs/{run_id}', headers=viewer)).status_code == 200
        viewer_events = await client.get(f'/api/harness/runs/{run_id}/events?follow=false', headers=viewer)
        assert viewer_events.status_code == 200 and 'awaiting_approval' in viewer_events.text
        assert (await client.post(f'/api/harness/runs/{run_id}/resume', headers=viewer,
                                  json={'proposal_id': 'prop-1', 'action': 'approve'})).status_code == 403
        assert (await client.post(f'/api/harness/runs/{run_id}/inbox', headers=viewer,
                                  json={'content': '不会生效'})).status_code == 403

        # Another drawer editor (not the run initiator) continues the run after deciding the proposal.
        resume = await client.post(f'/api/harness/runs/{run_id}/resume', headers=member,
                                   json={'proposal_id': 'prop-1', 'action': 'approve'})
        assert resume.status_code == 202, resume.text
        finished = await _wait_status(client, run_id, {'completed', 'failed'}, member)
        assert finished['status'] == 'completed', finished
        assert kernel.proposal_calls == 1 and kernel.decide_calls == 1 and kernel.upload_calls == 1
        member_events = await client.get(f'/api/harness/runs/{run_id}/events?follow=false', headers=member)
        assert member_events.status_code == 200 and 'run_finished' in member_events.text
        # Outsiders (not a drawer member at all) still get 404 with no existence leak.
        assert (await client.get(f'/api/harness/runs/{run_id}', headers={'Authorization': 'Bearer stranger'})).status_code in (401, 404)


async def test_awaiting_run_blocks_until_proposal_gone_then_is_retired_automatically(monkeypatch):
    """An awaiting_approval run must not block the goal forever after its proposal expired or was decided."""
    _mock_llm(monkeypatch, TASKS_PAYLOAD)
    kernel = MemberAwareKernel()
    from langgraph.checkpoint.memory import InMemorySaver

    app = create_app(store=MemoryChatStore(), kernel=kernel, run_store=MemoryRunStore(),
                     checkpointer=InMemorySaver())
    headers = {'Authorization': 'Bearer good'}
    async with _client(app) as client:
        first = await _start_run(client, room_id=None, headers=headers)
        await _wait_status(client, first['id'], {'awaiting_approval'}, headers)

        # Proposal still pending -> 409 with an actionable message, old run untouched.
        blocked = await client.post('/api/harness/runs', headers=headers, json={
            'drawer_id': 'drawer-1', 'goal_id': 'goal-1', 'room_id': None, 'prompt': '再来一次'})
        assert blocked.status_code == 409
        assert '等待确认' in blocked.json()['detail']
        assert (await client.get(f'/api/harness/runs/{first["id"]}', headers=headers)).json()['status'] == 'awaiting_approval'

        # Kernel lazy-expiry marked the proposal expired -> next start retires the stale run truthfully.
        kernel.proposals['prop-1']['status'] = 'expired'
        second = await _start_run(client, room_id=None, headers=headers)
        assert second['id'] != first['id']
        old = (await client.get(f'/api/harness/runs/{first["id"]}', headers=headers)).json()
        assert old['status'] == 'failed' and '已过期或已被处理' in (old.get('error') or '')
        old_events = _parse_sse((await client.get(
            f'/api/harness/runs/{first["id"]}/events?follow=false', headers=headers)).text)
        assert old_events[-1]['type'] == 'run_failed'
        assert old_events[-1]['payload']['error_type'] == 'StaleAwaitingRunClosed'
        second_paused = await _wait_status(client, second['id'], {'awaiting_approval'}, headers)
        assert second_paused['proposal_id'] == 'prop-2'

        # Defense in depth: even if Kernel still reports `pending`, an already-past expires_at retires it.
        kernel.proposals['prop-2']['expires_at'] = '2000-01-01T00:00:00Z'
        third = await _start_run(client, room_id=None, headers=headers)
        assert third['id'] not in (first['id'], second['id'])
        assert (await client.get(f'/api/harness/runs/{second["id"]}', headers=headers)).json()['status'] == 'failed'
        third_paused = await _wait_status(client, third['id'], {'awaiting_approval'}, headers)
        assert third_paused['proposal_id'] == 'prop-3'


async def test_promoted_inbox_extra_instructions_feed_the_next_breakdown_prompt(monkeypatch):
    """Inbox messages promoted with「追加到本次」while waiting must reach the re-draft prompt after counter_propose."""
    llm_calls = _mock_llm(monkeypatch, TASKS_PAYLOAD)
    kernel = MemberAwareKernel()
    from langgraph.checkpoint.memory import InMemorySaver

    app = create_app(store=MemoryChatStore(), kernel=kernel, run_store=MemoryRunStore(),
                     checkpointer=InMemorySaver())
    headers = {'Authorization': 'Bearer good'}
    async with _client(app) as client:
        run = await _start_run(client, room_id=None, headers=headers)
        run_id = run['id']
        await _wait_status(client, run_id, {'awaiting_approval'}, headers)
        item = (await client.post(f'/api/harness/runs/{run_id}/inbox', headers=headers,
                                  json={'content': '把验收拆成两步'})).json()
        promoted = await client.post(f'/api/harness/runs/{run_id}/inbox/{item["id"]}/promote', headers=headers)
        assert promoted.status_code == 200, promoted.text
        resp = await client.post(f'/api/harness/runs/{run_id}/resume', headers=headers, json={
            'proposal_id': 'prop-1', 'action': 'counter_propose', 'counter_note': '先补安全评审'})
        assert resp.status_code == 202, resp.text
        paused = await _wait_status(client, run_id, {'awaiting_approval', 'failed'}, headers)
        assert paused['status'] == 'awaiting_approval' and paused['proposal_id'] == 'prop-2', paused
    assert len(llm_calls) >= 2
    second_prompt = json.dumps(llm_calls[1]['json'], ensure_ascii=False)
    assert '先补安全评审' in second_prompt
    assert '补充要求：把验收拆成两步' in second_prompt


async def test_progress_report_mode_runs_read_only_without_proposal(monkeypatch):
    """/进度汇报 mode skips breakdown/proposal/interrupt and publishes a read-only HTML report."""
    _mock_llm(monkeypatch, '本周已完成 1 项，阻塞 1 项，建议优先解除前置依赖。')
    kernel = FakeCollabKernel()
    from langgraph.checkpoint.memory import InMemorySaver

    app = create_app(store=MemoryChatStore(), kernel=kernel, run_store=MemoryRunStore(), checkpointer=InMemorySaver())
    headers = {'Authorization': 'Bearer good'}
    async with _client(app) as client:
        resp = await client.post('/api/harness/runs', headers=headers, json={
            'drawer_id': 'drawer-1', 'goal_id': 'goal-1', 'room_id': 'room-1',
            'mode': 'progress_report', 'prompt': '汇报本周进度',
        })
        assert resp.status_code == 201, resp.text
        run = resp.json()
        finished = await _wait_status(client, run['id'], {'completed', 'failed'}, headers)
        assert finished['status'] == 'completed', finished
        assert finished['report_asset_id'] == 'asset-report-1'
        assert finished['decision'] == 'progress_report'
        assert finished['proposal_id'] is None
    assert kernel.proposal_calls == 0
    assert kernel.decide_calls == 0
    assert kernel.upload_calls == 1
    assert kernel.chat_calls == 1
    assert 'AI 协作进度汇报' in kernel.writes[0]['html']
    assert '只读进度汇总' in kernel.writes[0]['html']


