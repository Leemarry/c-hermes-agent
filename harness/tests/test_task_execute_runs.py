"""Minimal behavior locks for Round 1 W1 Harness task_execute runs:
- task_execute 5-step execution producing .txt / .html / .svg (XSS sanitized) / .png deliverables
- ai_assist keeps task status unchanged (keep_status=True) while attaching draft artifact
- concurrency semaphore queues excess task_execute runs and cancel_run stops cleanly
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
from app.task_artifacts import build_task_artifact, sanitize_svg


class TaskExecFakeKernel:
    def __init__(self) -> None:
        self.uploads: list[dict] = []
        self.deliverables: list[dict] = []
        self.chats: list[dict] = []
        self.tasks = [
            {
                'id': 'task-1', 'title': '生成周期经营简报', 'description': '整理关键指标并输出简报',
                'step_code': '1a', 'status': 'in_progress', 'executor_kind': 'cloud_ai',
                'output_format': 'txt', 'skill_name': '分析助手', 'review_note': '请补充风险点',
            },
            {
                'id': 'task-2', 'title': '起草宣传文案提纲', 'description': '输出脚本提纲给设计师收尾',
                'step_code': '2b', 'status': 'todo', 'executor_kind': 'ai_assist',
                'output_format': 'svg', 'skill_name': None, 'review_note': '',
            },
            {
                'id': 'task-3', 'title': '并发队列任务 3', 'description': '测试并发池排队',
                'step_code': '3', 'status': 'todo', 'executor_kind': 'cloud_ai',
                'output_format': 'html', 'skill_name': None, 'review_note': '',
            },
        ]

    async def me(self, token: str):
        if token == 'owner':
            return {'id': 'u-1', 'tenant_id': 't-1'}
        raise KernelClientError('未登录', status_code=401)

    async def list_drawers(self, token: str):
        return {'accessible': [{'id': 'drawer-1', 'capabilities': ['view_meta', 'edit_own']}]}

    async def list_authorized_tools(self, token: str, drawer_id: str):
        return {'drawer_id': drawer_id, 'privacy_mode': 'cloud_allowed', 'tool_count': 2, 'tools': []}

    async def get_collab_goal_graph(self, token: str, drawer_id: str, goal_id: str):
        return {
            'goal': {
                'id': goal_id, 'title': '本月经营复盘', 'description': '全流程自动验证',
                'acceptance_criteria': [{'id': 'c1', 'text': '包含核心指标与风险点', 'done': False}],
            },
            'tasks': list(self.tasks),
            'edges': [],
            'proposals_pending': [],
        }

    async def search(self, token: str, query: str, *, limit: int = 8, drawer_id: str | None = None, **_kw):
        return {'hits': [{'asset_id': 'a-1', 'title': '参考数据', 'snippet': '营收环比增长 12%，库存健康。'}]}

    async def model_config(self, token: str):
        return {'configured': True, 'provider': 'openai_compat', 'base_url': 'http://mock.local/v1', 'api_key': 'sk-mock', 'model_id': 'mock-model'}

    async def upload_asset(self, token: str, drawer_id: str, *, filename: str, content: bytes, mime_type: str = '', **_kw):
        asset_id = f'asset-{len(self.uploads) + 1}'
        self.uploads.append({'id': asset_id, 'filename': filename, 'mime_type': mime_type, 'content': content})
        return {'id': asset_id, 'filename': filename}

    async def submit_task_deliverable(
        self, token: str, drawer_id: str, task_id: str, *, deliverable_note: str,
        deliverable_asset_id: str | None = None, deliverable_link: str | None = None, keep_status: bool = False,
    ):
        self.deliverables.append({
            'task_id': task_id, 'note': deliverable_note,
            'asset_id': deliverable_asset_id, 'keep_status': keep_status,
        })
        return {'id': task_id, 'status': 'todo' if keep_status else 'waiting_approval'}

    async def post_chat_message(self, token: str, drawer_id: str, **kwargs):
        self.chats.append(kwargs)
        return {'id': f'msg-{len(self.chats)}'}


def test_task_artifacts_supports_light_formats_and_sanitizes_svg():
    fname_txt, bytes_txt, mime_txt = build_task_artifact(
        task_title='测试文本', goal_title='测试目标', output_format='txt',
        content_text='第一点：收入增长。\n第二点：风险可控。', summary='简报摘要',
    )
    assert fname_txt.endswith('.txt') and mime_txt.startswith('text/plain')
    assert '测试文本' in bytes_txt.decode('utf-8')

    dirty_svg = '<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><script>evil()</script><rect width="10" height="10"/></svg>'
    cleaned = sanitize_svg(dirty_svg)
    assert '<script' not in cleaned.lower() and 'onload=' not in cleaned.lower()

    fname_svg, bytes_svg, mime_svg = build_task_artifact(
        task_title='流程图', goal_title='目标', output_format='svg',
        content_text='1. 数据汇集\n2. 异常分析\n3. 报告交付', summary='摘要',
    )
    assert fname_svg.endswith('.svg') and mime_svg == 'image/svg+xml'
    assert b'<svg' in bytes_svg and b'<script' not in bytes_svg.lower()

    fname_png, bytes_png, mime_png = build_task_artifact(
        task_title='简图', goal_title='目标', output_format='png',
        content_text='要点', summary='摘要',
    )
    assert fname_png.endswith('.png') and mime_png == 'image/png'
    assert bytes_png.startswith(b'\x89PNG\r\n\x1a\n')

    # HTML mode: fenced raw HTML from LLM is extracted & sanitized (never escaped into <p> text)
    fenced_html = (
        '这是说明\n```html\n<!DOCTYPE html><html lang="zh-CN"><head>'
        '<script>alert(1)</script><link rel="stylesheet" href="https://evil.example/a.css"/>'
        '</head><body onload="bad()"><h1>经营报告</h1><p>核心结论</p></body></html>\n```'
    )
    fname_h1, bytes_h1, mime_h1 = build_task_artifact(
        task_title='HTML 报告', goal_title='目标', output_format='html',
        content_text=fenced_html, summary='摘要',
    )
    html1 = bytes_h1.decode('utf-8')
    assert fname_h1.endswith('.html') and 'text/html' in mime_h1
    assert '<h1>经营报告</h1>' in html1
    assert '&lt;!DOCTYPE' not in html1 and '```html' not in html1
    assert '<script' not in html1.lower() and 'onload=' not in html1.lower() and 'evil.example' not in html1

    # HTML mode: structured Markdown renders semantic headings, bold, list, and table
    md_src = '## 核心指标\n- **营收**：环比增长 12%\n\n| 指标 | 数值 |\n| --- | --- |\n| 营收 | 100万 |'
    _, bytes_h2, _ = build_task_artifact(
        task_title='MD 转 HTML', goal_title='目标', output_format='html',
        content_text=md_src, summary='摘要',
    )
    html2 = bytes_h2.decode('utf-8')
    assert '<h3>核心指标</h3>' in html2 and '<strong>营收</strong>' in html2 and '<table>' in html2 and '<td>100万</td>' in html2


@pytest.mark.asyncio
async def test_task_execute_cloud_ai_and_ai_assist_deliverables(monkeypatch):
    import app.collab_graph as cg

    async def fake_complete(config, *, system_prompt, user_prompt, max_tokens=1200, temperature=0.2):
        assert '核心指标与风险点' in user_prompt
        return '1. 核心指标稳步上升\n2. 已按意见补充风险点分析与应对动作', None

    monkeypatch.setattr(cg, 'complete_text', fake_complete)
    kernel = TaskExecFakeKernel()
    store = MemoryRunStore()
    app = create_app(
        store=MemoryChatStore(), kernel=kernel, run_store=store,
        checkpointer=InMemorySaver(), settings=HarnessSettings(max_concurrent_task_runs=2),
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://harness') as client:
        r1 = await client.post(
            '/api/harness/runs',
            headers={'Authorization': 'Bearer owner'},
            json={'drawer_id': 'drawer-1', 'goal_id': 'goal-1', 'mode': 'task_execute', 'task_id': 'task-1', 'executor_kind': 'cloud_ai', 'output_format': 'txt'},
        )
        assert r1.status_code == 201, r1.text
        run1_id = r1.json()['id']

        r2 = await client.post(
            '/api/harness/runs',
            headers={'Authorization': 'Bearer owner'},
            json={'drawer_id': 'drawer-1', 'goal_id': 'goal-1', 'mode': 'task_execute', 'task_id': 'task-2', 'executor_kind': 'ai_assist', 'output_format': 'svg'},
        )
        assert r2.status_code == 201, r2.text
        run2_id = r2.json()['id']

        for _ in range(80):
            s1 = (await client.get(f'/api/harness/runs/{run1_id}', headers={'Authorization': 'Bearer owner'})).json()
            s2 = (await client.get(f'/api/harness/runs/{run2_id}', headers={'Authorization': 'Bearer owner'})).json()
            if s1['status'] in ('completed', 'failed') and s2['status'] in ('completed', 'failed'):
                break
            await asyncio.sleep(0.05)

        assert s1['status'] == 'completed', s1
        assert s2['status'] == 'completed', s2
        assert s1['deliverable_asset_id'] is not None
        assert s2['deliverable_asset_id'] is not None
        by_task = {d['task_id']: d for d in kernel.deliverables}
        assert by_task['task-1']['keep_status'] is False
        assert by_task['task-2']['keep_status'] is True


@pytest.mark.asyncio
async def test_task_execute_concurrency_queue_and_cancel_run(monkeypatch):
    import app.collab_graph as cg

    gate = asyncio.Event()

    async def slow_complete(config, *, system_prompt, user_prompt, max_tokens=1200, temperature=0.2):
        await gate.wait()
        return '完成内容：已整理全部关键结论与行动清单。', None

    monkeypatch.setattr(cg, 'complete_text', slow_complete)
    kernel = TaskExecFakeKernel()
    store = MemoryRunStore()
    app = create_app(
        store=MemoryChatStore(), kernel=kernel, run_store=store,
        checkpointer=InMemorySaver(), settings=HarnessSettings(max_concurrent_task_runs=1),
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://harness') as client:
        r1 = await client.post(
            '/api/harness/runs',
            headers={'Authorization': 'Bearer owner'},
            json={'drawer_id': 'drawer-1', 'goal_id': 'goal-1', 'mode': 'task_execute', 'task_id': 'task-1', 'executor_kind': 'cloud_ai', 'output_format': 'txt'},
        )
        r2 = await client.post(
            '/api/harness/runs',
            headers={'Authorization': 'Bearer owner'},
            json={'drawer_id': 'drawer-1', 'goal_id': 'goal-1', 'mode': 'task_execute', 'task_id': 'task-3', 'executor_kind': 'cloud_ai', 'output_format': 'html'},
        )
        assert r1.status_code == 201 and r2.status_code == 201
        await asyncio.sleep(0.1)

        # Concurrency=1 => second task stays queued while first holds semaphore
        s2 = (await client.get(f'/api/harness/runs/{r2.json()["id"]}', headers={'Authorization': 'Bearer owner'})).json()
        assert s2['status'] == 'queued'

        # Cancel the queued run cleanly
        cancelled = await client.post(f'/api/harness/runs/{r2.json()["id"]}/cancel', headers={'Authorization': 'Bearer owner'})
        assert cancelled.status_code == 200
        assert cancelled.json()['status'] == 'cancelled'

        # Release first run and confirm it completes
        gate.set()
        for _ in range(80):
            s1 = (await client.get(f'/api/harness/runs/{r1.json()["id"]}', headers={'Authorization': 'Bearer owner'})).json()
            if s1['status'] in ('completed', 'failed'):
                break
            await asyncio.sleep(0.05)
        assert s1['status'] == 'completed'


@pytest.mark.asyncio
async def test_task_execute_consumes_kernel_excerpt_with_fallback_recent(monkeypatch):
    import app.collab_graph as cg

    captured_prompts: list[str] = []
    search_calls: list[dict] = []

    class ExcerptKernel(TaskExecFakeKernel):
        async def search(self, token: str, query: str, **kwargs):
            search_calls.append({'query': query, **kwargs})
            return {
                'hits': [
                    {
                        'asset_id': 'a-q1',
                        'title': '01-2026Q1经营数据简报.txt',
                        'excerpt': ('前文指标说明。' * 50) + '华东区 3 月高峰客服超时，流失率上升 5.8%。',
                    },
                    {
                        'asset_id': 'a-q2',
                        'title': '02-Q2增长活动预算与风险说明.md',
                        'excerpt': '总预算 36 万元，精准投放 14 万元，老客裂变 9.5 万元。',
                    },
                ],
                'privacy_blocked': False,
                'is_local_private': False,
            }

    async def fake_complete(config, *, system_prompt, user_prompt, max_tokens=1200, temperature=0.2):
        captured_prompts.append(user_prompt)
        return '已汇总华东区 3 月客服超时异常及 36 万元 Q2 预算分配。', None

    monkeypatch.setattr(cg, 'complete_text', fake_complete)
    kernel = ExcerptKernel()
    store = MemoryRunStore()
    app = create_app(
        store=MemoryChatStore(), kernel=kernel, run_store=store,
        checkpointer=InMemorySaver(), settings=HarnessSettings(max_concurrent_task_runs=2),
    )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://harness') as client:
        r = await client.post(
            '/api/harness/runs',
            headers={'Authorization': 'Bearer owner'},
            json={'drawer_id': 'drawer-1', 'goal_id': 'goal-1', 'mode': 'task_execute', 'task_id': 'task-1', 'executor_kind': 'cloud_ai', 'output_format': 'md'},
        )
        assert r.status_code == 201, r.text
        run_id = r.json()['id']
        for _ in range(80):
            s = (await client.get(f'/api/harness/runs/{run_id}', headers={'Authorization': 'Bearer owner'})).json()
            if s['status'] in ('completed', 'failed'):
                break
            await asyncio.sleep(0.05)
        assert s['status'] == 'completed', s

    assert search_calls and search_calls[0].get('fallback_recent') is True
    assert captured_prompts
    assert '华东区 3 月高峰客服超时' in captured_prompts[0]
    assert '总预算 36 万元' in captured_prompts[0]


@pytest.mark.asyncio
async def test_complete_text_with_usage_retries_transient_ssl_error(monkeypatch):
    import ssl
    import app.llm as llm_mod

    attempts = {'n': 0}

    class FlakyClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, *, headers=None, json=None):
            attempts['n'] += 1
            if attempts['n'] == 1:
                raise ssl.SSLError('[SSL] record layer failure (_ssl.c:2581)')
            return httpx.Response(
                200,
                json={
                    'choices': [{'message': {'content': '重试后生成成功'}}],
                    'usage': {'prompt_tokens': 12, 'completion_tokens': 8, 'total_tokens': 20},
                },
            )

    monkeypatch.setattr(llm_mod, '_http_client', lambda _timeout: FlakyClient())
    monkeypatch.setattr(llm_mod, '_LLM_RETRY_BASE_DELAY', 0.0)

    cfg = llm_mod.ModelConfig(
        base_url='https://mock.local/v1',
        api_key='sk-test',
        model_id='mock-model',
        source='kernel-provider',
        is_local_private=False,
    )
    text, err, usage = await llm_mod.complete_text_with_usage(
        cfg, system_prompt='sys', user_prompt='hi', max_tokens=100,
    )
    assert err is None
    assert text == '重试后生成成功'
    assert usage['total_tokens'] == 20
    assert attempts['n'] == 2


@pytest.mark.asyncio
async def test_complete_text_with_usage_retries_reasoning_max_tokens_truncation(monkeypatch):
    import app.llm as llm_mod

    seen_budgets: list[int] = []

    class ReasoningClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, *, headers=None, json=None):
            budget = int((json or {}).get('max_tokens') or 0)
            seen_budgets.append(budget)
            if len(seen_budgets) == 1:
                return httpx.Response(
                    200,
                    json={
                        'choices': [
                            {
                                'finish_reason': 'length',
                                'message': {'content': '', 'reasoning_content': '很长的思维链...'},
                            }
                        ],
                        'usage': {'prompt_tokens': 50, 'completion_tokens': 2200, 'total_tokens': 2250},
                    },
                )
            return httpx.Response(
                200,
                json={
                    'choices': [
                        {
                            'finish_reason': 'stop',
                            'message': {'content': '扩充预算后产出的完整报告正文'},
                        }
                    ],
                    'usage': {'prompt_tokens': 50, 'completion_tokens': 900, 'total_tokens': 950},
                },
            )

    monkeypatch.setattr(llm_mod, '_http_client', lambda _timeout: ReasoningClient())

    cfg = llm_mod.ModelConfig(
        base_url='https://mock.local/v1',
        api_key='sk-test',
        model_id='deepseek-reasoner',
        source='kernel-provider',
        is_local_private=False,
    )
    text, err, usage = await llm_mod.complete_text_with_usage(
        cfg, system_prompt='sys', user_prompt='report', max_tokens=2200,
    )
    assert err is None
    assert text == '扩充预算后产出的完整报告正文'
    assert seen_budgets == [2200, 4400]
    assert usage['total_tokens'] == 950
