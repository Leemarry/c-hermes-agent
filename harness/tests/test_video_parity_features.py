"""Minimal behavior locks for video-parity Harness capabilities:
- step-boundary automatic steering (mode='steer') & queue toggle
- auto-continuation of queued items after run completion (parent_run_id + attempt_number)
- tool preparation status (tools_ready) & real token usage extraction
- generic high-risk external action confirmation gate (pure interrupt, zero write before approve)
- drawer-scoped GET /api/harness/runs ACL enforcement for Team Progress Board
"""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.kernel_client import KernelClientError
from app.llm import estimate_cost_cents, extract_usage
from app.main import create_app
from app.run_store import MemoryRunStore
from app.store import MemoryChatStore


class ParityFakeKernel:
    def __init__(self, *, allowed_drawer: str = 'drawer-1', member_caps: list[str] | None = None) -> None:
        self.allowed_drawer = allowed_drawer
        self.member_caps = member_caps if member_caps is not None else ['view_meta', 'edit_own']
        self.users = {
            'owner': {'id': 'u-1', 'tenant_id': 't-1'},
            'viewer': {'id': 'u-2', 'tenant_id': 't-1'},
            'outsider': {'id': 'u-3', 'tenant_id': 't-1'},
        }
        self.proposals: dict[str, dict] = {}
        self.action_executions: list[dict] = []
        self.chat_posts: list[dict] = []

    async def me(self, token: str):
        if token in self.users:
            return dict(self.users[token])
        raise KernelClientError('未登录', status_code=401)

    async def list_drawers(self, token: str):
        if token == 'owner':
            return {'accessible': [{'id': self.allowed_drawer, 'capabilities': list(self.member_caps)}]}
        if token == 'viewer':
            return {'accessible': [{'id': self.allowed_drawer, 'capabilities': ['view_meta']}]}
        return {'accessible': []}

    async def list_authorized_tools(self, token: str, drawer_id: str):
        return {
            'drawer_id': drawer_id,
            'privacy_mode': 'cloud_allowed',
            'tool_count': 3,
            'tools': [
                {'name': 'collab.goal.graph.read', 'label': '读取目标与任务图', 'risk': 'read', 'allowed': True},
                {'name': 'collab.search', 'label': '权限内资料检索', 'risk': 'read', 'allowed': True},
                {'name': 'collab.proposal.create', 'label': '起草计划变更提案', 'risk': 'write', 'allowed': True},
            ],
        }

    async def model_config(self, token: str):
        return {
            'configured': True, 'base_url': 'https://model.example/v1', 'api_key': 'k',
            'model_id': 'parity-model', 'api_protocol': 'openai_chat', 'is_local_private': False,
        }

    async def search(self, token: str, query: str, *, limit: int = 8, drawer_id: str | None = None,
                     model_source: str = 'kernel_default'):
        return {'query': query, 'expanded_terms': [], 'hits': [], 'max_privacy_mode': 'cloud_allowed',
                'is_local_private': False, 'privacy_blocked': False}

    async def get_collab_goal_graph(self, token: str, drawer_id: str, goal_id: str):
        return {
            'goal': {
                'id': goal_id, 'tenant_id': 't-1', 'drawer_id': drawer_id, 'title': '对齐视频功能',
                'description': '补齐全部原视频能力', 'goal_type': 'completion',
                'acceptance_criteria': [{'id': 'c1', 'text': '全部单测通过', 'done': False}],
                'owner_user_id': 'u-1', 'status': 'active', 'origin_id': 'orig-1',
            },
            'tasks': [], 'edges': [], 'proposals_pending': [],
        }

    async def create_proposal(self, token: str, drawer_id: str, *, payload: dict, idempotency_key: str):
        pid = f'prop-{len(self.proposals) + 1}'
        rec = {
            'id': pid, 'status': 'pending', 'expires_at': payload.get('expires_at'),
            'idempotency_key': idempotency_key, 'summary': payload.get('summary'),
            'changes_json': payload.get('changes_json'), 'run_id': payload.get('run_id'),
            'goal_id': payload.get('goal_id'), 'drawer_id': drawer_id,
        }
        self.proposals[pid] = rec
        return dict(rec)

    async def decide_proposal(self, token: str, drawer_id: str, proposal_id: str, *, action: str,
                              counter_note: str | None = None, idempotency_key: str | None = None):
        rec = self.proposals[proposal_id]
        rec['status'] = {'approve': 'approved', 'counter_propose': 'counter_proposed', 'reject': 'rejected'}[action]
        return {'id': proposal_id, 'status': rec['status'], 'applied': action == 'approve'}

    async def upload_asset(self, token: str, drawer_id: str, *, filename: str, content: bytes, **kwargs):
        return {'id': 'asset-report-1'}

    async def post_chat_message(self, token: str, drawer_id: str, *, msg_type: str, content_text: str, **kwargs):
        self.chat_posts.append({'msg_type': msg_type, 'content_text': content_text})
        return {'id': f'msg-{len(self.chat_posts)}'}

    async def execute_action_gate(self, token: str, drawer_id: str, **kwargs):
        self.action_executions.append(dict(kwargs))
        return {'gate_id': kwargs['gate_id'], 'executed': True, 'detail': '已发布群内确认公告'}


def _parse_sse(body: str) -> list[dict]:
    out = []
    for block in body.split('\n\n'):
        block = block.strip()
        if block.startswith('data: '):
            out.append(json.loads(block[6:]))
    return out


async def _wait(client, run_id: str, headers: dict, wanted: set[str], timeout: float = 5.0) -> dict:
    deadline = asyncio.get_event_loop().time() + timeout
    last = None
    while asyncio.get_event_loop().time() < deadline:
        resp = await client.get(f'/api/harness/runs/{run_id}', headers=headers)
        assert resp.status_code == 200
        last = resp.json()
        if last['status'] in wanted:
            return last
        await asyncio.sleep(0.01)
    raise AssertionError(f'timeout waiting for {wanted}, last={last}')


def test_usage_extraction_and_honest_cost_estimation():
    assert extract_usage({'usage': {'prompt_tokens': 120, 'completion_tokens': 80, 'total_tokens': 200}}) == {
        'tokens_in': 120, 'tokens_out': 80, 'total_tokens': 200,
    }
    assert extract_usage({}) == {'tokens_in': 0, 'tokens_out': 0, 'total_tokens': 0}

    class ZeroRates:
        llm_input_cost_per_1m_cents = 0.0
        llm_output_cost_per_1m_cents = 0.0

    class PricedRates:
        llm_input_cost_per_1m_cents = 100.0
        llm_output_cost_per_1m_cents = 200.0

    assert estimate_cost_cents(1000, 500, settings=ZeroRates()) is None
    assert estimate_cost_cents(100000, 50000, settings=PricedRates()) == 20


@pytest.mark.asyncio
async def test_tools_ready_usage_and_step_boundary_steering_plus_auto_continue(monkeypatch):
    prompts_seen: list[str] = []

    class UsageLlmClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            import json as _json
            prompts_seen.append(str((json or {}).get('messages', [{}, {}])[1].get('content') or ''))
            payload = {'tasks': [{'key': 't1', 'step_code': '2a', 'title': '梳理发布验收清单', 'priority': 'high'}]}
            return httpx.Response(200, json={
                'choices': [{'message': {'role': 'assistant', 'content': _json.dumps(payload, ensure_ascii=False)}}],
                'usage': {'prompt_tokens': 150, 'completion_tokens': 50, 'total_tokens': 200},
            })

    monkeypatch.setattr('app.llm._http_client', lambda timeout: UsageLlmClient())
    kernel = ParityFakeKernel()
    store = MemoryRunStore()
    app = create_app(store=MemoryChatStore(), kernel=kernel, run_store=store, checkpointer=InMemorySaver())
    headers = {'Authorization': 'Bearer owner'}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        created = await client.post('/api/harness/runs', headers=headers, json={
            'drawer_id': 'drawer-1', 'goal_id': 'goal-1', 'room_id': 'room-1',
            'permission_tier': 'ask_before_write', 'prompt': '拆解第一轮',
        })
        assert created.status_code == 201
        run1 = created.json()
        run1_id = run1['id']
        assert run1['attempt_number'] == 1
        assert run1['hosting_tier'] == 'cloud_confirm'

        paused = await _wait(client, run1_id, headers, {'awaiting_approval', 'failed'})
        assert paused['status'] == 'awaiting_approval', paused
        assert paused['tokens_in'] == 150 and paused['tokens_out'] == 50
        assert paused['tool_count'] == 3

        # Queue two messages: one toggled to 'steer' (step-boundary inject on counter_propose),
        # one kept as 'queue' (auto-continued as child run once run1 completes).
        m_steer = (await client.post(f'/api/harness/runs/{run1_id}/inbox', headers=headers, json={'content': '插话：优先覆盖边界场景'})).json()
        toggled = await client.patch(f'/api/harness/runs/{run1_id}/inbox/{m_steer["id"]}', headers=headers, json={'mode': 'steer'})
        assert toggled.status_code == 200 and toggled.json()['mode'] == 'steer'

        m_queue = (await client.post(f'/api/harness/runs/{run1_id}/inbox', headers=headers, json={'content': '下一轮补充：核对权限清单', 'mode': 'queue'})).json()
        assert m_queue['mode'] == 'queue'

        # Approve run1 -> run1 finishes -> queued item auto-continues into run2!
        resumed = await client.post(f'/api/harness/runs/{run1_id}/resume', headers=headers, json={'proposal_id': paused['proposal_id'], 'action': 'approve'})
        assert resumed.status_code == 202
        await _wait(client, run1_id, headers, {'completed', 'failed'})

        # Wait briefly for auto-continued child run to be created.
        for _ in range(50):
            runs_resp = await client.get('/api/harness/runs?drawer_id=drawer-1', headers=headers)
            assert runs_resp.status_code == 200
            rows = runs_resp.json()['runs']
            if len(rows) >= 2:
                break
            await asyncio.sleep(0.02)
        assert len(rows) == 2, rows
        child = next(r for r in rows if r['id'] != run1_id)
        assert child['parent_run_id'] == run1_id
        assert child['attempt_number'] == 2
        assert '核对权限清单' in child['prompt']

        # Outsider is blocked from reading team progress runs.
        forbidden = await client.get('/api/harness/runs?drawer_id=drawer-1', headers={'Authorization': 'Bearer outsider'})
        assert forbidden.status_code == 403

        # Verify SSE contains tools_ready & real usage.
        events = _parse_sse((await client.get(f'/api/harness/runs/{run1_id}/events?follow=false', headers=headers)).text)
        assert any(e['type'] == 'tool_call' and e['payload'].get('kind') == 'tools_ready' and e['payload'].get('tool_count') == 3 for e in events)
        finished_ev = next(e for e in events if e['type'] == 'run_finished')
        assert finished_ev['payload']['usage']['total_tokens'] == 200


@pytest.mark.asyncio
async def test_action_gate_blocks_write_until_explicit_human_approval():
    kernel = ParityFakeKernel()
    app = create_app(store=MemoryChatStore(), kernel=kernel, run_store=MemoryRunStore(), checkpointer=InMemorySaver())
    headers = {'Authorization': 'Bearer owner'}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        # Case 1: reject -> zero external write executed.
        r1 = await client.post('/api/harness/runs', headers=headers, json={
            'drawer_id': 'drawer-1', 'goal_id': 'goal-1', 'mode': 'action_gate', 'prompt': '推送公告',
            'action_request': {
                'action_type': 'space_chat_broadcast', 'title': '发布上线通知',
                'summary': '向协作空间发布上线公告', 'target_label': '发布协作空间', 'message': '今晚发布',
            },
        })
        assert r1.status_code == 201
        run1 = await _wait(client, r1.json()['id'], headers, {'awaiting_approval', 'failed'})
        assert run1['status'] == 'awaiting_approval'
        assert kernel.action_executions == []
        gate1 = run1['pending_action_json']['gate_id']
        res_rej = await client.post(f'/api/harness/runs/{run1["id"]}/action-gate', headers=headers, json={'gate_id': gate1, 'action': 'reject'})
        assert res_rej.status_code == 202
        done1 = await _wait(client, run1['id'], headers, {'completed', 'failed'})
        assert done1['status'] == 'completed' and done1['decision'] == 'reject'
        assert kernel.action_executions == []

        # Case 2: approve -> external write executes exactly once.
        r2 = await client.post('/api/harness/runs', headers=headers, json={
            'drawer_id': 'drawer-1', 'goal_id': 'goal-1', 'mode': 'action_gate', 'prompt': '推送公告',
            'action_request': {
                'action_type': 'space_chat_broadcast', 'title': '发布上线通知',
                'summary': '向协作空间发布上线公告', 'target_label': '发布协作空间', 'message': '今晚发布',
            },
        })
        run2 = await _wait(client, r2.json()['id'], headers, {'awaiting_approval', 'failed'})
        gate2 = run2['pending_action_json']['gate_id']
        assert kernel.action_executions == []
        res_app = await client.post(f'/api/harness/runs/{run2["id"]}/action-gate', headers=headers, json={'gate_id': gate2, 'action': 'approve'})
        assert res_app.status_code == 202
        done2 = await _wait(client, run2['id'], headers, {'completed', 'failed'})
        assert done2['status'] == 'completed' and done2['decision'] == 'approve'
        assert len(kernel.action_executions) == 1
        assert kernel.action_executions[0]['gate_id'] == gate2
