"""Lane E · Harness LangGraph 检查点恢复 / 防重 / SSE 契约 / 边界验收测试。

- 静态红线（始终真实执行）：LangGraph 依赖只装在 harness、harness 不直连 kernel 数据库、
  interrupt() 所在节点不含写库/发消息副作用、SSE 事件名/证据分级/run_inbox 契约齐全、报告无外网 CDN。
- 动态恢复验收（需要 harness venv 已安装 langgraph/langgraph-checkpoint-postgres 且存在 *_test 测试库）：
  interrupt() 暂停 → 销毁图与 checkpointer 模拟进程重启 → Command(resume=...) 恢复 → 写接口调用次数 == 1。
  条件不满足时如实 pytest.skip，绝不假通过。
"""
from __future__ import annotations

import ast
import asyncio
import json
import os
import re
import socket
import sys
import tomllib
import uuid
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

# 默认校验本 worktree 的仓库根；审计 Lane B 时可用 LANE_E_AUDIT_REPO_ROOT 指向其 worktree（只读）
REPO_ROOT = Path(os.environ.get('LANE_E_AUDIT_REPO_ROOT') or Path(__file__).resolve().parents[2])
HARNESS_ROOT = REPO_ROOT / 'harness'
HARNESS_APP = HARNESS_ROOT / 'app'
KERNEL_ROOT = REPO_ROOT / 'kernel'

SSE_EVENT_TYPES = (
    'run_started', 'step_started', 'step_completed', 'tool_call', 'awaiting_approval',
    'delivery_check', 'queue_updated', 'report_ready', 'run_finished', 'run_failed',
)
SSE_STATUSES = ('running', 'done', 'waiting', 'failed')
EVIDENCE_TIERS = ('verified', 'derived', 'inferred', 'unknown')
INBOX_STATUSES = ('queued', 'promoted', 'cancelled', 'consumed')
ENVELOPE_FIELDS = (
    'event_id', 'run_id', 'thread_id', 'seq', 'type', 'ts', 'step_id', 'step_label',
    'duration_ms', 'status', 'evidence_tier', 'payload',
)
KERNEL_TABLE_NAMES = (
    'collab_goals', 'collab_tasks', 'collab_task_edges', 'plan_change_proposals',
    'space_chat_rooms', 'space_chat_messages', 'drawer_grants', 'audit_logs', 'asset_nodes',
)
WRITE_VERB_RE = re.compile(r'^(post|put|patch|delete|create|update|apply|write|publish|send|insert|save|commit)', re.IGNORECASE)


def _harness_py_files() -> list[Path]:
    if not HARNESS_APP.exists():
        return []
    return [f for f in sorted(HARNESS_APP.rglob('*.py')) if '__pycache__' not in f.parts]


def _harness_sources() -> dict[str, str]:
    return {f.relative_to(HARNESS_ROOT).as_posix(): f.read_text(encoding='utf-8') for f in _harness_py_files()}


def _string_literals(sources: dict[str, str]) -> set[str]:
    values: set[str] = set()
    for rel, source in sources.items():
        tree = ast.parse(source, filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                values.add(node.value)
    return values


def test_harness_declares_langgraph_postgres_checkpoint_dependencies_only_in_harness():
    harness_pyproject = tomllib.loads((HARNESS_ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
    deps = list(harness_pyproject.get('project', {}).get('dependencies', []))
    dep_names = {re.split(r'[<>=!~\[ ]', d, maxsplit=1)[0].strip().lower() for d in deps}
    missing = [d for d in ('langgraph', 'langgraph-checkpoint-postgres', 'psycopg') if d not in dep_names]
    assert missing == [], f'harness/pyproject.toml 缺少依赖: {missing}（当前: {sorted(dep_names)}）'
    # LangGraph 1.x 约束：不能误装旧 0.x
    langgraph_line = next(d for d in deps if d.lower().startswith('langgraph'))
    assert not re.search(r'[<>=~]=?\s*0\.', langgraph_line), f'langgraph 必须为 1.x: {langgraph_line}'
    kernel_pyproject = (KERNEL_ROOT / 'pyproject.toml').read_text(encoding='utf-8')
    for banned in ('langgraph', 'psycopg'):
        assert banned not in kernel_pyproject, f'kernel/pyproject.toml 违规出现 {banned}（LangGraph 只准装在 harness/）'


def test_harness_never_directly_touches_kernel_database_tables():
    """Harness 只能走 Kernel REST/SSE，不得直连 kernel DB、不得出现 kernel 表名或 kernel 默认库。"""
    sources = _harness_sources()
    assert sources, 'harness/app 为空'
    violations: list[str] = []
    for rel, source in sources.items():
        tree = ast.parse(source, filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                for table in KERNEL_TABLE_NAMES:
                    if table in node.value:
                        violations.append(f'{rel}:{node.lineno} 字符串出现 kernel 表名 {table}')
    config_src = sources.get('app/config.py', '')
    if 'drawer_hub_harness' not in config_src:
        violations.append('app/config.py 未把 harness 独立库默认值固定为 drawer_hub_harness')
    if re.search(r'postgresql\+asyncpg://[^\'"]+/drawer_hub[\'"]', config_src):
        violations.append('app/config.py 默认库指向了 kernel 的 drawer_hub 库')
    assert violations == [], '\n'.join(violations)


def test_interrupt_nodes_have_no_write_or_message_side_effects():
    """LangGraph 铁律：interrupt() 恢复时节点从头重跑，interrupt 所在节点禁止写库/发消息/调写接口。"""
    sources = _harness_sources()
    interrupt_nodes: list[str] = []
    violations: list[str] = []
    for rel, source in sources.items():
        tree = ast.parse(source, filename=rel)
        for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
            calls = [n for n in ast.walk(fn) if isinstance(n, ast.Call)]
            has_interrupt = any(isinstance(c.func, ast.Name) and c.func.id == 'interrupt' for c in calls)
            if not has_interrupt:
                continue
            interrupt_nodes.append(f'{rel}:{fn.name}')
            for call in calls:
                func = call.func
                name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ''
                if not name or name == 'interrupt':
                    continue
                if WRITE_VERB_RE.match(name):
                    violations.append(f'{rel}:{call.lineno} 函数 {fn.name}（含 interrupt）内调用写副作用方法 {name}()')
                if name in ('add', 'flush', 'execute') and isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in ('db', 'session'):
                    violations.append(f'{rel}:{call.lineno} 函数 {fn.name}（含 interrupt）内直接操作数据库 {func.value.id}.{name}()')
    assert interrupt_nodes, 'harness/app 中未找到调用 interrupt() 的 LangGraph 审批暂停节点'
    assert violations == [], 'interrupt 节点含非幂等副作用（重启恢复会重复执行）:\n' + '\n'.join(violations)


def test_harness_contract_sse_envelope_evidence_tiers_inbox_and_resume():
    sources = _harness_sources()
    literals = _string_literals(sources)
    joined = '\n'.join(sources.values())
    missing: list[str] = []
    for value in SSE_EVENT_TYPES:
        if value not in literals:
            missing.append(f'SSE 事件类型 {value}')
    for value in SSE_STATUSES:
        if value not in literals:
            missing.append(f'SSE status {value}')
    for value in EVIDENCE_TIERS:
        if value not in literals:
            missing.append(f'evidence_tier {value}')
    for value in INBOX_STATUSES:
        if value not in literals:
            missing.append(f'run_inbox 状态 {value}')
    for field in ENVELOPE_FIELDS:
        if field not in literals and f'"{field}"' not in joined:
            missing.append(f'SSE 信封字段 {field}')
    for marker in ('AsyncPostgresSaver', 'Command(', 'interrupt(', 'idempotency_key', 'delivery_check',
                   '/api/harness/runs', '/inbox', '/promote', '/resume'):
        if marker not in joined:
            missing.append(f'实现标记 {marker!r}')
    # 恢复接口 body 必须支持三种动作
    for action in ('approve', 'counter_propose', 'reject'):
        if action not in literals:
            missing.append(f'resume/decide 动作 {action}')
    assert missing == [], 'harness 契约缺失（共 %d 项）:\n- %s' % (len(missing), '\n- '.join(missing))


def test_html_report_generator_is_self_contained_and_labels_provenance():
    sources = _harness_sources()
    violations: list[str] = []
    report_files = [(rel, src) for rel, src in sources.items() if 'report' in rel.lower() or '<html' in src.lower() or '<!doctype html' in src.lower()]
    if not report_files:
        violations.append('未找到单页 HTML 报告生成器（无文件名含 report 且无 <html> 字面量）')
    external_re = re.compile(r'(cdn\.jsdelivr|cdnjs\.cloudflare|unpkg\.com|jsdelivr\.net|esm\.sh|skypack\.dev|<script[^>]+src\s*=\s*["\']https?://)', re.IGNORECASE)
    for rel, src in report_files:
        if external_re.search(src):
            violations.append(f'{rel}: 报告生成器引用了外网 CDN/外部脚本，违反自包含单页 HTML 契约')
    combined = '\n'.join(src for _, src in report_files)
    for marker in ('origin_id', 'evidence_tier'):
        if marker not in combined:
            violations.append(f'HTML 报告生成器未标注来源/证据分级摘要字段 {marker!r}')
    assert violations == [], '\n'.join(violations)


# ---------------------------------------------------------------------------
# 动态验收：驱动 Lane B 真实 collab_graph / RunManager / 路由，验证 interrupt → 重启重建 → resume → 写接口恰 1 次
# ---------------------------------------------------------------------------
def _has_langgraph() -> bool:
    try:
        import langgraph  # noqa: F401, PLC0415
        import langgraph.checkpoint.memory  # noqa: F401, PLC0415
        from langgraph.types import Command, interrupt  # noqa: F401, PLC0415
    except Exception:
        return False
    return True


def _require_langgraph() -> None:
    if not _has_langgraph():
        pytest.skip('SKIPPED: 当前 Python 环境未安装 langgraph（请在 harness 虚拟环境运行本测试）')


def _test_database_url_from_env() -> str:
    raw_url = (
        os.environ.get('HARNESS_TEST_DATABASE_URL')
        or os.environ.get('HARNESS_DATABASE_URL')
        or os.environ.get('DATABASE_URL')
        or ''
    ).strip()
    if not raw_url:
        pytest.skip('SKIPPED: 未提供 HARNESS_TEST_DATABASE_URL（库名须以 _test/-test 结尾），无 PostgreSQL 专用测试库可做检查点落库联调')
    sync_url = (raw_url.replace('postgresql+asyncpg://', 'postgresql://')
                .replace('postgresql+psycopg://', 'postgresql://')
                .replace('postgres+psycopg://', 'postgresql://'))
    parsed = make_url(sync_url)
    db_name = (parsed.database or '').lower()
    if not (db_name.endswith('_test') or db_name.endswith('-test')):
        pytest.skip(f'SKIPPED: 检查点测试库名 {db_name!r} 不是 *_test/-test 专用测试库，拒绝连接（绝不写非测试库）')
    host = parsed.host or '127.0.0.1'
    port = int(parsed.port or 5432)
    try:
        with socket.create_connection((host, port), timeout=1.5):
            pass
    except OSError as exc:
        pytest.skip(f'SKIPPED: 本机无法连接 PostgreSQL 测试库 {host}:{port}（{exc}），检查点落库恢复测试跳过')
    return raw_url


class _LaneEFakeKernel:
    """最小 Kernel 替身：所有写接口逐次计数（不做隐藏去重），用于暴露恢复重跑导致的重复写。"""

    def __init__(self, *, privacy_blocked: bool = False, configured_model: bool = False) -> None:
        self.privacy_blocked = privacy_blocked
        self.configured_model = configured_model
        self.users = {
            'good-token': {'id': 'user-1', 'tenant_id': 'tenant-1'},
            'other-token': {'id': 'user-2', 'tenant_id': 'tenant-1'},
        }
        self.writes: list[dict] = []
        self.create_proposal_calls = 0
        self.decide_calls = 0
        self.upload_calls = 0
        self.chat_calls = 0
        self.proposals: dict[str, dict] = {}

    async def me(self, token: str):
        from app.kernel_client import KernelClientError  # noqa: PLC0415
        if token in self.users:
            return dict(self.users[token])
        raise KernelClientError('未登录', status_code=401)

    async def model_config(self, token: str):
        if not self.configured_model:
            # 未配置模型 → Lane B 走确定性兜底拆解（不发起外部 LLM HTTP）
            return {'configured': False, 'is_local_private': False}
        return {
            'configured': True, 'base_url': 'https://model.example/v1', 'api_key': 'test-key',
            'model_id': 'test-model', 'api_protocol': 'openai_chat', 'is_local_private': False,
        }

    async def search(self, token: str, query: str, *, limit: int = 8, drawer_id: str | None = None,
                     model_source: str = 'kernel_default'):
        if self.privacy_blocked:
            return {
                'query': query, 'expanded_terms': [], 'hits': [],
                'max_privacy_mode': 'blocked', 'is_local_private': False, 'privacy_blocked': True,
                'blocked_reason': '当前协作空间已开启「禁止 AI 读取」，禁止向 AI 返回或处理正文。',
            }
        return {
            'query': query, 'expanded_terms': [], 'hits': [{
                'asset_id': 'asset-ctx-1', 'title': '协作背景', 'snippet': '已通过权限与隐私闸门过滤的资料片段',
                'drawer_id': drawer_id, 'ai_privacy_mode': 'cloud_allowed',
            }],
            'max_privacy_mode': 'cloud_allowed', 'is_local_private': False, 'privacy_blocked': False,
        }

    async def get_collab_goal_graph(self, token: str, drawer_id: str, goal_id: str):
        return {
            'goal': {
                'id': goal_id, 'tenant_id': 'tenant-1', 'drawer_id': drawer_id,
                'title': '发布协作任务图', 'description': '完成协作任务图、计划确认卡与轻群聊上线',
                'owner_user_id': 'user-1', 'due_at': None, 'status': 'active',
                'origin_id': 'origin-lane-e-goal',
            },
            'tasks': [], 'edges': [], 'proposals_pending': [],
        }

    async def create_proposal(self, token: str, drawer_id: str, *, payload: dict, idempotency_key: str):
        self.create_proposal_calls += 1
        self.writes.append({'op': 'create_proposal', 'idempotency_key': idempotency_key})
        existing = next((p for p in self.proposals.values() if p['idempotency_key'] == idempotency_key), None)
        if existing is None:
            proposal_id = f'prop-e{len(self.proposals) + 1}'
            existing = {
                'id': proposal_id, 'status': 'pending', 'expires_at': payload.get('expires_at'),
                'idempotency_key': idempotency_key, 'summary': payload.get('summary'),
                'changes_json': payload.get('changes_json'), 'run_id': payload.get('run_id'),
                'goal_id': payload.get('goal_id'), 'drawer_id': drawer_id,
            }
            self.proposals[proposal_id] = existing
        return dict(existing)

    async def decide_proposal(self, token: str, drawer_id: str, proposal_id: str, *, action: str,
                              counter_note: str | None = None, idempotency_key: str | None = None):
        self.decide_calls += 1
        self.writes.append({'op': 'decide_proposal', 'proposal_id': proposal_id, 'action': action,
                            'idempotency_key': idempotency_key})
        status_map = {'approve': 'approved', 'counter_propose': 'counter_proposed', 'reject': 'rejected'}
        if proposal_id not in self.proposals:
            from app.kernel_client import KernelClientError  # noqa: PLC0415
            raise KernelClientError('提案不存在', status_code=404)
        self.proposals[proposal_id]['status'] = status_map[action]
        return {'id': proposal_id, 'status': status_map[action], 'applied': action == 'approve'}

    async def upload_asset(self, token: str, drawer_id: str, *, filename: str, content: bytes,
                           mime_type: str = 'text/html', commit_message: str = '',
                           tags: list[str] | None = None, idempotency_key: str | None = None):
        self.upload_calls += 1
        self.writes.append({'op': 'upload_asset', 'idempotency_key': idempotency_key,
                            'html': content.decode('utf-8')})
        return {'id': f'asset-e-{self.upload_calls}'}

    async def post_chat_message(self, token: str, drawer_id: str, *, msg_type: str, content_text: str,
                                payload_json: dict | None = None, reply_to_message_id: str | None = None,
                                idempotency_key: str | None = None):
        self.chat_calls += 1
        self.writes.append({'op': 'post_chat_message', 'idempotency_key': idempotency_key,
                            'msg_type': msg_type})
        return {'id': f'msg-e-{self.chat_calls}'}


def _parse_sse(text: str) -> list[dict]:
    events: list[dict] = []
    for block in text.split('\n\n'):
        block = block.strip()
        if not block or block.startswith(':'):
            continue
        assert block.startswith('data: '), f'非契约 SSE 帧: {block[:80]}'
        events.append(json.loads(block[len('data: '):]))
    return events


async def _wait_run_status(client, run_id: str, headers: dict, wanted: set[str], timeout: float = 8.0) -> dict:
    deadline = asyncio.get_event_loop().time() + timeout
    last: dict | None = None
    while asyncio.get_event_loop().time() < deadline:
        resp = await client.get(f'/api/harness/runs/{run_id}', headers=headers)
        assert resp.status_code == 200, resp.text
        last = resp.json()
        if last['status'] in wanted:
            return last
        await asyncio.sleep(0.01)
    raise AssertionError(f'run {run_id} 未在 {timeout}s 内进入 {wanted}，最后状态: {last}')


def _assert_sse_contract(events: list[dict], *, run_id: str, thread_id: str) -> None:
    assert events, 'SSE 事件流为空'
    assert [e['seq'] for e in events] == list(range(1, len(events) + 1)), 'SSE seq 必须从 1 连续递增'
    for env in events:
        for field in ENVELOPE_FIELDS:
            assert field in env, f'SSE 信封缺少字段 {field}: {env}'
        assert env['run_id'] == run_id and env['thread_id'] == thread_id, f'SSE 事件 run/thread 不匹配: {env}'
        assert env['type'] in SSE_EVENT_TYPES, f"SSE 事件类型越界: {env['type']!r}"
        assert env['status'] in SSE_STATUSES, f"SSE status 越界: {env['status']!r}"
        assert env['evidence_tier'] in EVIDENCE_TIERS, f"evidence_tier 越界: {env['evidence_tier']!r}"
        assert isinstance(env['duration_ms'], int) and env['duration_ms'] >= 0
        assert isinstance(env['payload'], dict)


def _build_real_app(kernel, run_store, checkpointer):
    from app.main import create_app  # noqa: PLC0415
    from app.store import MemoryChatStore  # noqa: PLC0415

    return create_app(store=MemoryChatStore(), kernel=kernel, run_store=run_store, checkpointer=checkpointer)


def _http_client(app):
    import httpx  # noqa: PLC0415

    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://harness')


async def _fake_e2e_complete_text(config, *, system_prompt: str, user_prompt: str,
                                  max_tokens: int = 1200, temperature: float = 0.2):
    """E2E 图测试用：不发起外部 HTTP，返回一份可执行的真实任务 JSON。"""
    import json as jsonlib  # noqa: PLC0415

    return jsonlib.dumps({
        'tasks': [
            {'key': 't1', 'title': '梳理目标背景与验收标准', 'description': '整理目标约束与验收口径', 'priority': 'high'},
            {'key': 't2', 'title': '起草计划变更提案', 'description': '按依赖生成可确认提案', 'priority': 'medium', 'depends_on': ['t1']},
            {'key': 't3', 'title': '验收归档并发布', 'description': '核对交付自检后归档', 'priority': 'high', 'depends_on': ['t2']},
        ],
    }, ensure_ascii=False), None


@pytest.mark.asyncio
async def test_lane_b_graph_interrupt_resume_after_app_restart_writes_exactly_once(monkeypatch):
    """真实驱动 Lane B create_app + build_collab_graph：interrupt 暂停 → 销毁 app/graph 模拟重启 → resume → 每个写接口只调 1 次。"""
    _require_langgraph()
    from langgraph.checkpoint.memory import InMemorySaver  # noqa: PLC0415

    from app.run_store import MemoryRunStore  # noqa: PLC0415

    monkeypatch.setattr('app.collab_graph.complete_text', _fake_e2e_complete_text)
    kernel = _LaneEFakeKernel(configured_model=True)
    run_store = MemoryRunStore()
    checkpointer = InMemorySaver()
    headers = {'Authorization': 'Bearer good-token'}
    other_headers = {'Authorization': 'Bearer other-token'}

    app1 = _build_real_app(kernel, run_store, checkpointer)
    async with _http_client(app1) as client1:
        created = await client1.post('/api/harness/runs', headers=headers, json={
            'drawer_id': 'drawer-e', 'goal_id': 'goal-e', 'room_id': 'room-e',
            'prompt': '把目标拆成可执行任务并标注依赖',
        })
        assert created.status_code == 201, created.text
        run = created.json()
        run_id = run['id']
        thread_id = run['thread_id']
        assert thread_id == 'drawer:drawer-e:goal:goal-e:room:room-e', thread_id

        paused = await _wait_run_status(client1, run_id, headers, {'awaiting_approval', 'failed'})
        assert paused['status'] == 'awaiting_approval', f'首次运行未在 interrupt() 暂停: {paused}'
        assert paused.get('proposal_id') == 'prop-e1', paused
        # interrupt 之前：只允许起草提案；批准/报告/群聊报告卡一律不得提前发生。
        # 群聊 proposal_card 由 Kernel 在 create_proposal 同一事务原子写回，Harness 不重复发卡。
        assert kernel.create_proposal_calls == 1, f'起草提案调用次数异常: {kernel.create_proposal_calls}'
        assert kernel.decide_calls == 0 and kernel.upload_calls == 0 and kernel.chat_calls == 0
        assert [w['op'] for w in kernel.writes] == ['create_proposal'], kernel.writes
        assert kernel.writes[0]['idempotency_key'] == f'proposal:{run_id}'

        # run_inbox：排队 → 撤回/取消 → 追加（promote）；终态消息不得复活
        first_item = await client1.post(f'/api/harness/runs/{run_id}/inbox', headers=headers,
                                        json={'content': '草稿消息：已撤回不应进入报告'})
        assert first_item.status_code == 201, first_item.text
        item1 = first_item.json()
        assert item1['status'] == 'queued', item1
        cancelled = await client1.delete(f'/api/harness/runs/{run_id}/inbox/{item1["id"]}', headers=headers)
        assert cancelled.status_code == 200, cancelled.text
        promote_cancelled = await client1.post(
            f'/api/harness/runs/{run_id}/inbox/{item1["id"]}/promote', headers=headers)
        assert promote_cancelled.status_code == 409, '已取消的队列消息不允许再 promote'
        second_item = await client1.post(f'/api/harness/runs/{run_id}/inbox', headers=headers,
                                         json={'content': '补充：加入回归测试', 'mode': 'queue'})
        assert second_item.status_code == 201, second_item.text
        item2 = second_item.json()
        promoted = await client1.post(f'/api/harness/runs/{run_id}/inbox/{item2["id"]}/promote', headers=headers)
        assert promoted.status_code == 200 and promoted.json()['status'] == 'promoted', promoted.text
        assert (await client1.post(
            f'/api/harness/runs/{run_id}/inbox/{item2["id"]}/promote', headers=headers)).status_code == 409

        events_before = _parse_sse((await client1.get(
            f'/api/harness/runs/{run_id}/events?follow=false', headers=headers)).text)
        _assert_sse_contract(events_before, run_id=run_id, thread_id=thread_id)
        types_before = [e['type'] for e in events_before]
        assert types_before[0] == 'run_started'
        assert types_before.count('awaiting_approval') == 1, types_before
        assert 'report_ready' not in types_before and 'run_finished' not in types_before

        # 跨用户隔离：其他用户看不到也恢复不了这个 run（不泄露存在性）
        assert (await client1.get(f'/api/harness/runs/{run_id}', headers=other_headers)).status_code == 404
        assert (await client1.post(f'/api/harness/runs/{run_id}/resume', headers=other_headers,
                                   json={'proposal_id': 'prop-e1', 'action': 'approve'})).status_code == 404
        # 伪造 proposal_id 恢复必须 409 且不触碰图
        wrong = await client1.post(f'/api/harness/runs/{run_id}/resume', headers=headers,
                                   json={'proposal_id': 'prop-unknown', 'action': 'approve'})
        assert wrong.status_code == 409, wrong.text
        assert (await client1.get(f'/api/harness/runs/{run_id}', headers=headers)).json()['status'] == 'awaiting_approval'
        assert kernel.create_proposal_calls == 1 and kernel.decide_calls == 0

    # —— 模拟服务重启：关掉旧 RunManager，创建全新 app（重新 compile 的 StateGraph），只共享持久化 checkpointer ——
    await app1.state.run_manager.shutdown()
    app2 = _build_real_app(kernel, run_store, checkpointer)
    async with _http_client(app2) as client2:
        resumed = await client2.post(f'/api/harness/runs/{run_id}/resume', headers=headers,
                                     json={'proposal_id': 'prop-e1', 'action': 'approve'})
        assert resumed.status_code == 202, resumed.text
        # 原子状态迁移：运行中重复 resume 必须 409，不允许同一提案被二次驱动
        duplicate = await client2.post(f'/api/harness/runs/{run_id}/resume', headers=headers,
                                       json={'proposal_id': 'prop-e1', 'action': 'approve'})
        assert duplicate.status_code == 409, f'重复 resume 未拦截: {duplicate.status_code} {duplicate.text}'

        finished = await _wait_run_status(client2, run_id, headers, {'completed', 'failed'})
        assert finished['status'] == 'completed', f'重启后恢复运行失败: {finished}'
        assert finished.get('decision') == 'approve'
        assert finished.get('report_asset_id') == 'asset-e-1'

        events_after = _parse_sse((await client2.get(
            f'/api/harness/runs/{run_id}/events?follow=false', headers=headers)).text)
        _assert_sse_contract(events_after, run_id=run_id, thread_id=thread_id)
        assert events_after[:len(events_before)] == events_before, '重启后历史 SSE 事件被改写或重排'
        new_events = events_after[len(events_before):]
        new_types = [e['type'] for e in new_events]
        assert new_types[-1] == 'run_finished', new_types
        assert 'run_finished' not in [e['type'] for e in events_before], 'run_finished 在重启前就出现'
        assert [e['type'] for e in events_after].count('run_started') == 1, '恢复时不应重复发 run_started'
        assert [e['type'] for e in events_after].count('awaiting_approval') == 1, '恢复时不应重复发 awaiting_approval'
        assert 'delivery_check' in new_types and 'report_ready' in new_types, new_types
        check_event = next(e for e in new_events if e['type'] == 'delivery_check')
        assert check_event['payload'].get('passed') is True, check_event['payload']
        for check in check_event['payload'].get('checks', []):
            assert check.get('evidence_tier') in EVIDENCE_TIERS, check

        # run_inbox 终态：撤回项保持 cancelled，已追加项被本次 run 消费为 consumed，live 队列拒绝再写入
        final_items = (await client2.get(f'/api/harness/runs/{run_id}/inbox', headers=headers)).json()['items']
        by_id = {i['id']: i for i in final_items}
        assert by_id[item1['id']]['status'] == 'cancelled', by_id
        assert by_id[item2['id']]['status'] == 'consumed', by_id
        queue_actions = [e['payload'].get('action') for e in events_after if e['type'] == 'queue_updated']
        assert queue_actions == ['queued', 'cancelled', 'queued', 'promoted', 'consumed'], queue_actions
        terminal_queue = await client2.post(f'/api/harness/runs/{run_id}/inbox', headers=headers,
                                            json={'content': '迟到消息'})
        assert terminal_queue.status_code == 409, f'已结束 run 不应再接受队列消息: {terminal_queue.status_code}'

    # —— 核心幂等断言：interrupt 恢复重跑没有导致任何写接口被调第二次 ——
    assert kernel.create_proposal_calls == 1, f'恢复后重复起草提案: {kernel.create_proposal_calls}'
    assert kernel.decide_calls == 1, f'decide 应恰好 1 次，实际 {kernel.decide_calls}'
    assert kernel.upload_calls == 1, f'报告上传应恰好 1 次，实际 {kernel.upload_calls}'
    assert kernel.chat_calls == 1, f'群聊报告卡应恰好 1 次，实际 {kernel.chat_calls}'
    assert [w['op'] for w in kernel.writes] == [
        'create_proposal', 'decide_proposal', 'upload_asset', 'post_chat_message'], kernel.writes
    assert kernel.writes[1]['idempotency_key'] == 'decide:prop-e1'
    assert kernel.writes[2]['idempotency_key'] == f'report:{run_id}'
    assert kernel.writes[3]['idempotency_key'] == f'chat-report:{run_id}'
    # 单页 HTML 报告：自包含、无外部脚本/CDN、带血缘 origin 与证据分级
    html = kernel.writes[2]['html']
    assert html.lstrip().lower().startswith('<!doctype html>')
    assert 'origin-lane-e-goal' in html, '报告未标注目标血缘 origin_id'
    assert '<script' not in html.lower(), '报告出现 <script> 标签（违反自包含 CSP 单页契约）'
    assert 'http://' not in html and 'https://' not in html, '报告引用了外部 URL/CDN'
    for label in ('原文 / 工具直读', '确定性推导', '合理推断', '未知 / 缺证据'):
        assert label in html, f'报告缺少证据分级标签 {label!r}'
    assert '补充：加入回归测试' in html, '已 promote 的队列补充要求未进入最终报告'
    assert '草稿消息：已撤回不应进入报告' not in html, '已取消的队列消息混入了最终报告'


@pytest.mark.asyncio
async def test_lane_b_reject_and_counter_propose_finish_without_report_or_duplicate_writes(monkeypatch):
    """reject 直接结束；counter_propose 记录意见后重拆并起草第 2 轮提案等待再次确认；均不产报告且每个写接口只调 1 次/轮。"""
    _require_langgraph()
    from langgraph.checkpoint.memory import InMemorySaver  # noqa: PLC0415

    from app.run_store import MemoryRunStore  # noqa: PLC0415

    monkeypatch.setattr('app.collab_graph.complete_text', _fake_e2e_complete_text)
    for action, counter_note in (('reject', None), ('counter_propose', '先补充安全评审任务后再执行')):
        kernel = _LaneEFakeKernel(configured_model=True)
        run_store = MemoryRunStore()
        checkpointer = InMemorySaver()
        headers = {'Authorization': 'Bearer good-token'}
        app1 = _build_real_app(kernel, run_store, checkpointer)
        async with _http_client(app1) as client1:
            created = await client1.post('/api/harness/runs', headers=headers, json={
                'drawer_id': 'drawer-e', 'goal_id': 'goal-e', 'room_id': 'room-e', 'prompt': '拆解任务',
            })
            assert created.status_code == 201, created.text
            run_id = created.json()['id']
            paused = await _wait_run_status(client1, run_id, headers, {'awaiting_approval', 'failed'})
            assert paused['status'] == 'awaiting_approval', paused
            if action == 'counter_propose':
                missing_note = await client1.post(
                    f'/api/harness/runs/{run_id}/resume', headers=headers,
                    json={'proposal_id': 'prop-e1', 'action': 'counter_propose'})
                assert missing_note.status_code == 422, 'counter_propose 缺修改意见必须 422'

        await app1.state.run_manager.shutdown()
        app2 = _build_real_app(kernel, run_store, checkpointer)
        async with _http_client(app2) as client2:
            body = {'proposal_id': 'prop-e1', 'action': action}
            if counter_note:
                body['counter_note'] = counter_note
            resp = await client2.post(f'/api/harness/runs/{run_id}/resume', headers=headers, json=body)
            assert resp.status_code == 202, resp.text
            if action == 'counter_propose':
                second = await _wait_run_status(client2, run_id, headers, {'awaiting_approval', 'completed', 'failed'})
                assert second['status'] == 'awaiting_approval', second
                assert second.get('proposal_id') == 'prop-e2', second
                assert kernel.create_proposal_calls == 2 and kernel.decide_calls == 1
                assert kernel.upload_calls == 0 and kernel.chat_calls == 0
                # 第 2 轮提案拒绝后结束（不产报告）
                resp2 = await client2.post(
                    f'/api/harness/runs/{run_id}/resume', headers=headers,
                    json={'proposal_id': 'prop-e2', 'action': 'reject'})
                assert resp2.status_code == 202, resp2.text
                finished = await _wait_run_status(client2, run_id, headers, {'completed', 'failed'})
                assert finished['status'] == 'completed', finished
                assert finished.get('decision') == 'reject'
                assert finished.get('report_asset_id') is None, f'counter_propose 不应产出报告资产: {finished}'
                events = _parse_sse((await client2.get(
                    f'/api/harness/runs/{run_id}/events?follow=false', headers=headers)).text)
                _assert_sse_contract(events, run_id=run_id, thread_id=created.json()['thread_id'])
                assert 'report_ready' not in [e['type'] for e in events]
                assert [e['payload']['proposal_round'] for e in events if e['type'] == 'awaiting_approval'] == [1, 2]
                assert kernel.create_proposal_calls == 2, kernel.create_proposal_calls
                assert kernel.decide_calls == 2, kernel.decide_calls
                assert kernel.upload_calls == 0 and kernel.chat_calls == 0
                assert [w['op'] for w in kernel.writes] == [
                    'create_proposal', 'decide_proposal', 'create_proposal', 'decide_proposal'], kernel.writes
                continue

            finished = await _wait_run_status(client2, run_id, headers, {'completed', 'failed'})
            assert finished['status'] == 'completed', finished
            assert finished.get('decision') == action
            assert finished.get('report_asset_id') is None, f'{action} 不应产出报告资产: {finished}'
            events = _parse_sse((await client2.get(
                f'/api/harness/runs/{run_id}/events?follow=false', headers=headers)).text)
            _assert_sse_contract(events, run_id=run_id, thread_id=created.json()['thread_id'])
            assert 'report_ready' not in [e['type'] for e in events], f'{action} 不应触发 report_ready'

        assert kernel.create_proposal_calls == 1, f'{action}: 提案被重复起草 {kernel.create_proposal_calls} 次'
        assert kernel.decide_calls == 1, f'{action}: decide 应恰好 1 次，实际 {kernel.decide_calls}'
        assert kernel.upload_calls == 0, f'{action}: 原计划不变却上传了报告资产'
        assert kernel.chat_calls == 0, f'{action}: 原计划不变却发了群聊卡片，实际 {kernel.chat_calls}'
        assert [w['op'] for w in kernel.writes] == ['create_proposal', 'decide_proposal'], kernel.writes


@pytest.mark.asyncio
async def test_privacy_blocked_kernel_fails_run_closed_before_llm_or_any_write(monkeypatch):
    """Kernel 出口闸门返回 privacy_blocked 时：Harness 必须失败关闭，不得调 LLM、不得起草提案或发生任何写。"""
    _require_langgraph()
    from langgraph.checkpoint.memory import InMemorySaver  # noqa: PLC0415

    from app.run_store import MemoryRunStore  # noqa: PLC0415

    kernel = _LaneEFakeKernel(privacy_blocked=True, configured_model=True)

    def _llm_must_not_be_called(timeout):
        raise AssertionError('Kernel 隐私闸门已拦截，Harness 仍发起了模型调用')

    monkeypatch.setattr('app.llm._http_client', _llm_must_not_be_called)
    headers = {'Authorization': 'Bearer good-token'}
    app = _build_real_app(kernel, MemoryRunStore(), InMemorySaver())
    async with _http_client(app) as client:
        created = await client.post('/api/harness/runs', headers=headers, json={
            'drawer_id': 'drawer-disabled', 'goal_id': 'goal-disabled', 'room_id': 'room-disabled',
            'prompt': '读取空间资料并拆解任务',
        })
        assert created.status_code == 201, created.text
        run_id = created.json()['id']
        failed = await _wait_run_status(client, run_id, headers, {'failed', 'completed'})
        assert failed['status'] == 'failed', f'隐私被拦截却报告成功: {failed}'
        assert '禁止 AI 读取' in (failed.get('error') or ''), failed
        events = _parse_sse((await client.get(
            f'/api/harness/runs/{run_id}/events?follow=false', headers=headers)).text)
        _assert_sse_contract(events, run_id=run_id, thread_id=created.json()['thread_id'])
        assert events[-1]['type'] == 'run_failed', [e['type'] for e in events]
        research = [e for e in events if e['type'] == 'step_completed' and e['step_id'] == 'step_research']
        assert research and research[0]['status'] == 'failed', research
        assert 'awaiting_approval' not in [e['type'] for e in events]
        assert 'report_ready' not in [e['type'] for e in events]
    assert kernel.create_proposal_calls == 0, '隐私拦截后仍起草了提案'
    assert kernel.writes == [], f'隐私拦截后仍调用了写接口: {kernel.writes}'


def test_langgraph_postgres_checkpointer_resume_across_new_connection_writes_once():
    """真实 PostgreSQL 检查点库（库名须 *_test/-test）：异步连接 1 跑图暂停 → 关闭连接池 → 全新连接 2 重建图恢复 → 写接口只 1 次。"""
    _require_langgraph()
    try:
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver  # noqa: F401, PLC0415
    except Exception as exc:
        pytest.skip(f'SKIPPED: 当前环境缺少 langgraph-checkpoint-postgres / psycopg（{exc}）')
    raw_url = _test_database_url_from_env()

    async def _run_checkpoint_resume() -> None:
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver  # noqa: PLC0415
        from langgraph.types import Command  # noqa: PLC0415

        from app.collab_graph import RunContext, build_collab_graph  # noqa: PLC0415
        from app.config import HarnessSettings  # noqa: PLC0415
        from app.run_events import RunEmitter, RunEventBus  # noqa: PLC0415
        from app.run_store import MemoryRunStore  # noqa: PLC0415

        settings = HarnessSettings(collab_max_tasks=6, collab_proposal_ttl_minutes=30)
        kernel = _LaneEFakeKernel(configured_model=True)
        import app.collab_graph as collab_graph_module  # noqa: PLC0415
        original_complete = collab_graph_module.complete_text
        collab_graph_module.complete_text = _fake_e2e_complete_text
        run_store = MemoryRunStore()
        run_id = f'run_{uuid.uuid4().hex[:20]}'
        thread_id = f'lane-e-thread-{uuid.uuid4().hex[:12]}'
        config = {'configurable': {'thread_id': thread_id}}

        def _make_ctx() -> RunContext:
            emitter = RunEmitter(
                run_id=run_id, thread_id=thread_id, store=run_store, bus=RunEventBus(), start_seq=0,
            )
            return RunContext(token='good-token', kernel=kernel, emitter=emitter, store=run_store, settings=settings)

        initial_state = {
            'run_id': run_id, 'thread_id': thread_id, 'tenant_id': 'tenant-1', 'user_id': 'user-1',
            'drawer_id': 'drawer-e', 'goal_id': 'goal-e', 'room_id': 'room-e',
            'instruction': '把目标拆成可执行任务并标注依赖', 'evidence': [],
        }

        async with AsyncPostgresSaver.from_conn_string(raw_url) as saver1:
            await saver1.setup()
            graph1 = build_collab_graph(saver1)
            first = await graph1.ainvoke(initial_state, config=config, context=_make_ctx())
            assert first.get('__interrupt__'), f'图未在 interrupt() 暂停: keys={list(first.keys())}'
            assert kernel.create_proposal_calls == 1, kernel.create_proposal_calls
            assert kernel.decide_calls == 0 and kernel.upload_calls == 0
            snapshot = await graph1.aget_state(config)
            assert snapshot.interrupts, 'PostgreSQL 检查点中未持久化中断上下文'

        # 全新 psycopg 连接 + 全新 compile 的 StateGraph，仅从 PostgreSQL 检查点恢复
        async with AsyncPostgresSaver.from_conn_string(raw_url) as saver2:
            await saver2.setup()
            graph2 = build_collab_graph(saver2)
            resume_value = {'proposal_id': 'prop-e1', 'action': 'approve', 'counter_note': '',
                            'extra_instructions': [], 'inbox_item_ids': []}
            result = await graph2.ainvoke(Command(resume=resume_value), config=config, context=_make_ctx())
            assert result.get('decision_applied', {}).get('applied') is True, result.get('decision_applied')

        assert kernel.create_proposal_calls == 1, f'跨连接恢复后重复起草提案: {kernel.create_proposal_calls}'
        assert kernel.decide_calls == 1, f'decide 应恰好 1 次，实际 {kernel.decide_calls}'
        assert kernel.upload_calls == 1, f'报告上传应恰好 1 次，实际 {kernel.upload_calls}'
        assert [w['op'] for w in kernel.writes] == [
            'create_proposal', 'decide_proposal', 'upload_asset', 'post_chat_message'], kernel.writes
        collab_graph_module.complete_text = original_complete

    # Windows 默认 ProactorEventLoop 与 psycopg 异步不兼容，本用例切 Selector 事件循环真实连接 PostgreSQL。
    previous_policy = None
    if sys.platform == 'win32':
        previous_policy = asyncio.get_event_loop_policy()
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    try:
        asyncio.run(_run_checkpoint_resume())
    finally:
        if previous_policy is not None:
            asyncio.set_event_loop_policy(previous_policy)
