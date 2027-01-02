"""Minimal behavior locks for Doc 32 Phase 0: Harness task_execute assignee identity propagation.

Verifies:
1. Cross-user assignee_user_id on POST /api/harness/runs requires valid X-Service-Token (403 otherwise).
2. Boss-triggered task_execute for an intern assignee propagates act_as_user_id='u-intern' to
   search, mount_context, upload_asset, submit_task_deliverable, and post_chat_message.
3. Self-triggered task_execute omits act_as_user_id cleanly.
"""
from __future__ import annotations

import asyncio

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.config import HarnessSettings
from app.kernel_client import KernelClientError
from app.main import create_app
from app.run_store import MemoryRunStore
from app.store import MemoryChatStore


class AssigneeRecordingKernel:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None]] = []
        self.tasks = [
            {
                'id': 'task-intern',
                'title': '整理渠道公开数据',
                'description': '只汇总公开渠道统计',
                'step_code': '1a',
                'status': 'in_progress',
                'executor_kind': 'cloud_ai',
                'output_format': 'txt',
                'assignee_user_id': 'u-intern',
            },
            {
                'id': 'task-boss',
                'title': '老板自跑任务',
                'description': '本人触发执行',
                'step_code': '1b',
                'status': 'in_progress',
                'executor_kind': 'cloud_ai',
                'output_format': 'txt',
                'assignee_user_id': 'u-boss',
            },
        ]

    async def me(self, token: str):
        if token == 'boss-token':
            return {'id': 'u-boss', 'tenant_id': 't-1'}
        if token == 'intern-token':
            return {'id': 'u-intern', 'tenant_id': 't-1'}
        raise KernelClientError('未登录', status_code=401)

    async def list_drawers(self, token: str):
        return {'accessible': [{'id': 'drawer-1', 'capabilities': ['view_meta', 'edit_own']}]}

    async def list_authorized_tools(self, token: str, drawer_id: str, *, act_as_user_id: str | None = None):
        self.calls.append(('list_authorized_tools', act_as_user_id))
        return {'drawer_id': drawer_id, 'privacy_mode': 'cloud_allowed', 'tool_count': 2, 'tools': []}

    async def get_collab_goal_graph(self, token: str, drawer_id: str, goal_id: str, *, act_as_user_id: str | None = None):
        self.calls.append(('get_collab_goal_graph', act_as_user_id))
        return {
            'goal': {'id': goal_id, 'title': '权限隔离测试目标', 'description': '', 'acceptance_criteria': []},
            'tasks': list(self.tasks),
            'edges': [],
            'proposals_pending': [],
        }

    async def search(self, token: str, query: str, *, limit: int = 8, drawer_id: str | None = None,
                     act_as_user_id: str | None = None, **_kw):
        self.calls.append(('search', act_as_user_id))
        return {'hits': [{'asset_id': 'a-pub', 'title': '公开表', 'snippet': '公开渠道增长 10%。'}]}

    async def mount_context(self, token: str, *, mount_id: str | None = None, drawer_id: str | None = None,
                            act_as_user_id: str | None = None):
        self.calls.append(('mount_context', act_as_user_id))
        return {'available': False}

    async def model_config(self, token: str):
        return {'configured': True, 'provider': 'openai_compat', 'base_url': 'http://mock.local/v1', 'api_key': 'sk-mock', 'model_id': 'mock-model'}

    async def upload_asset(self, token: str, drawer_id: str, *, filename: str, content: bytes,
                           mime_type: str = '', act_as_user_id: str | None = None, **_kw):
        self.calls.append(('upload_asset', act_as_user_id))
        return {'id': 'asset-1', 'filename': filename}

    async def submit_task_deliverable(self, token: str, drawer_id: str, task_id: str, *,
                                      deliverable_note: str, deliverable_asset_id: str | None = None,
                                      deliverable_link: str | None = None, keep_status: bool = False,
                                      act_as_user_id: str | None = None):
        self.calls.append(('submit_task_deliverable', act_as_user_id))
        return {'id': task_id, 'status': 'waiting_approval'}

    async def post_chat_message(self, token: str, drawer_id: str, *, act_as_user_id: str | None = None, **_kw):
        self.calls.append(('post_chat_message', act_as_user_id))
        return {'id': 'msg-1'}


async def _wait_done(client: httpx.AsyncClient, run_id: str, headers: dict[str, str]) -> dict:
    for _ in range(80):
        resp = await client.get(f'/api/harness/runs/{run_id}', headers=headers)
        assert resp.status_code == 200
        body = resp.json()
        if body['status'] in ('completed', 'failed', 'cancelled'):
            return body
        await asyncio.sleep(0.02)
    raise AssertionError('run timed out')


@pytest.mark.asyncio
async def test_cross_user_assignee_requires_service_token_and_propagates_act_as(monkeypatch):
    import app.collab_graph as cg

    async def fake_llm(config, *, system_prompt, user_prompt, max_tokens=2000, temperature=0.2):
        return '公开渠道汇总完成，增长 10%。', None, {'tokens_in': 10, 'tokens_out': 12, 'total_tokens': 22}

    monkeypatch.setattr(cg, '_run_llm_completion', fake_llm)
    monkeypatch.setattr(
        'adapters.hermes.HermesAgentAdapter.check_capabilities',
        lambda self: asyncio.sleep(0, result={'mcp': True}),
    )

    kernel = AssigneeRecordingKernel()
    settings = HarnessSettings(
        internal_service_token='svc-secret-p0',
        hermes_agent_url='http://mock-hermes.local',
        max_concurrent_task_runs=2,
    )
    app = create_app(
        kernel=kernel,
        store=MemoryChatStore(),
        run_store=MemoryRunStore(),
        checkpointer=InMemorySaver(),
        settings=settings,
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url='http://harness.test') as client:
        # 1. Spoofing cross-user assignee_user_id without X-Service-Token -> 403
        bad = await client.post(
            '/api/harness/runs',
            headers={'Authorization': 'Bearer boss-token'},
            json={
                'drawer_id': 'drawer-1', 'goal_id': 'goal-1', 'mode': 'task_execute',
                'task_id': 'task-intern', 'assignee_user_id': 'u-intern',
                'executor_kind': 'cloud_ai', 'output_format': 'txt',
            },
        )
        assert bad.status_code == 403

        # 2. Valid internal service call propagates act_as_user_id='u-intern' across all steps
        ok = await client.post(
            '/api/harness/runs',
            headers={'Authorization': 'Bearer boss-token', 'X-Service-Token': 'svc-secret-p0'},
            json={
                'drawer_id': 'drawer-1', 'goal_id': 'goal-1', 'mode': 'task_execute',
                'task_id': 'task-intern', 'assignee_user_id': 'u-intern',
                'executor_kind': 'cloud_ai', 'output_format': 'txt',
            },
        )
        assert ok.status_code == 201, ok.text
        final = await _wait_done(client, ok.json()['id'], {'Authorization': 'Bearer boss-token'})
        assert final['status'] == 'completed', final

        by_method = {name: uid for name, uid in kernel.calls}
        for method in (
            'list_authorized_tools',
            'get_collab_goal_graph',
            'search',
            'mount_context',
            'upload_asset',
            'submit_task_deliverable',
            'post_chat_message',
        ):
            assert by_method.get(method) == 'u-intern', f'{method} got {by_method.get(method)}'

        # 3. Self-execution omits act_as_user_id
        kernel.calls.clear()
        self_run = await client.post(
            '/api/harness/runs',
            headers={'Authorization': 'Bearer boss-token'},
            json={
                'drawer_id': 'drawer-1', 'goal_id': 'goal-1', 'mode': 'task_execute',
                'task_id': 'task-boss', 'assignee_user_id': 'u-boss',
                'executor_kind': 'cloud_ai', 'output_format': 'txt',
            },
        )
        assert self_run.status_code == 201, self_run.text
        final_self = await _wait_done(client, self_run.json()['id'], {'Authorization': 'Bearer boss-token'})
        assert final_self['status'] == 'completed', final_self
        assert all(uid is None for _, uid in kernel.calls), f'Expected None act_as on self run: {kernel.calls}'
