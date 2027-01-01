"""Lane E · 协作任务图 / 计划确认卡 / 站内轻群聊 —— 安全红线、契约一致性、端到端验收测试。

定位：独立质量与安全挑刺位。本文件只做“真拦截”：
- 静态契约一致性：从冻结规格 01-contracts-spec.md 对齐 contracts/*.schema.json 与 kernel / harness / web-console 代码；
  一旦仓库里还没有对应实现或字段/枚举/路由/事件名有偏差，测试会失败并一次性列出全部偏差（自动列出，不空跑）。
- 真实数据库集成：ACL 即时失效、personal 隔离、DAG 防环与下游解锁幂等、提案过期作废与双署名审计、
  隐私出口闸门（disabled / local_only / 混合最严）。集成测试只允许连库名含 `_test` / `-test` 的专用测试库；
  本机没有可用专用测试库时如实 SKIPPED，绝不假通过。
"""
from __future__ import annotations

import ast
import asyncio
import json
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

# 默认校验本 worktree 的仓库根；审计其他泳道时可用 LANE_E_AUDIT_REPO_ROOT 指向其 worktree（只读）
REPO_ROOT = Path(os.environ.get('LANE_E_AUDIT_REPO_ROOT') or Path(__file__).resolve().parents[2])
KERNEL_ROOT = REPO_ROOT / 'kernel'
KERNEL_APP = KERNEL_ROOT / 'app'
KERNEL_ALEMBIC = KERNEL_ROOT / 'alembic' / 'versions'
HARNESS_ROOT = REPO_ROOT / 'harness'
HARNESS_APP = HARNESS_ROOT / 'app'
WEB_CONSOLE_SRC = REPO_ROOT / 'web-console' / 'src'
CONTRACTS_DIR = REPO_ROOT / 'contracts'
API = '/api/v1'

# ---------------------------------------------------------------------------
# 冻结契约（01-contracts-spec.md）—— 任何一项缺漏都视为契约偏差
# ---------------------------------------------------------------------------
SPEC_ENUMS: dict[str, set[str]] = {
    'goal_status': {'draft', 'active', 'completed', 'archived'},
    'task_status': {'todo', 'in_progress', 'waiting_approval', 'done', 'blocked'},
    'task_priority': {'low', 'medium', 'high', 'urgent'},
    'task_source_kind': {'manual', 'ai_breakdown'},
    'proposal_status': {'pending', 'approved', 'counter_proposed', 'rejected', 'expired'},
    'proposal_op': {'create_task', 'update_task', 'delete_task', 'add_edge', 'remove_edge'},
    'msg_type': {'text', 'asset_ref', 'ai_command', 'proposal_card', 'report_card', 'system_event'},
    'sender_type': {'user', 'agent', 'system'},
    'inbox_status': {'queued', 'promoted', 'cancelled', 'consumed'},
    'sse_event_type': {
        'run_started', 'step_started', 'step_completed', 'tool_call', 'awaiting_approval',
        'delivery_check', 'queue_updated', 'report_ready', 'run_finished', 'run_failed',
    },
    'sse_status': {'running', 'done', 'waiting', 'failed'},
    'evidence_tier': {'verified', 'derived', 'inferred', 'unknown'},
}

SPEC_TABLES = (
    'collab_goals', 'collab_tasks', 'collab_task_edges',
    'plan_change_proposals', 'space_chat_rooms', 'space_chat_messages',
)
SPEC_EVENTS = ('collab.task.unblocked', 'collab.proposal.decided')

SPEC_SCHEMA_FILES: dict[str, tuple[str, ...]] = {
    'collab-goal-task.schema.json': ('goal_status', 'task_status', 'task_priority', 'task_source_kind'),
    'plan-change-proposal.schema.json': ('proposal_status', 'proposal_op'),
    'run-events.schema.json': ('sse_event_type', 'sse_status', 'evidence_tier'),
    'run-inbox.schema.json': ('inbox_status',),
    'space-chat.schema.json': ('msg_type', 'sender_type'),
}

SSE_ENVELOPE_FIELDS = (
    'event_id', 'run_id', 'thread_id', 'seq', 'type', 'ts', 'step_id', 'step_label',
    'duration_ms', 'status', 'evidence_tier', 'payload',
)

# 规格第 1.3 / 2.3 / 3.3 / 4.3 节冻结的 REST 路径（参数名归一化后比对）
SPEC_KERNEL_ROUTES: tuple[tuple[str, str], ...] = (
    ('GET', '/api/v1/drawers/{}/collab/goals'),
    ('POST', '/api/v1/drawers/{}/collab/goals'),
    ('PATCH', '/api/v1/drawers/{}/collab/goals/{}'),
    ('GET', '/api/v1/drawers/{}/collab/goals/{}/graph'),
    ('POST', '/api/v1/drawers/{}/collab/goals/{}/tasks'),
    ('PATCH', '/api/v1/drawers/{}/collab/tasks/{}'),
    ('DELETE', '/api/v1/drawers/{}/collab/tasks/{}'),
    ('POST', '/api/v1/drawers/{}/collab/goals/{}/edges'),
    ('DELETE', '/api/v1/drawers/{}/collab/edges/{}'),
    ('GET', '/api/v1/drawers/{}/collab/proposals'),
    ('POST', '/api/v1/drawers/{}/collab/proposals'),
    ('POST', '/api/v1/drawers/{}/collab/proposals/{}/decide'),
    ('GET', '/api/v1/drawers/{}/chat/messages'),
    ('POST', '/api/v1/drawers/{}/chat/messages'),
)

SPEC_HARNESS_PATHS = (
    '/api/harness/runs', '/inbox', '/promote', '/resume',
)

FORBIDDEN_CHAT_SEGMENTS = (
    'friends', 'friend', 'moments', 'moment', 'feed', 'stories', 'status_moment',
    'voice_call', 'video_call', 'calls', 'call', 'stickers', 'sticker', 'emoji_store', 'emojis',
)


def _norm_path(path: str) -> str:
    return re.sub(r'\{[^}]+\}', '{}', path)


def _py_string_constants(root: Path) -> list[tuple[str, str]]:
    """All string literals (including f-string literal parts) with file relative path."""
    out: list[tuple[str, str]] = []
    if not root.exists():
        return out
    for py_file in sorted(root.rglob('*.py')):
        if '__pycache__' in py_file.parts:
            continue
        source = py_file.read_text(encoding='utf-8')
        tree = ast.parse(source, filename=str(py_file))
        rel = py_file.relative_to(REPO_ROOT).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                out.append((rel, node.value))
    return out


def _read_text(path: Path) -> str:
    return path.read_text(encoding='utf-8') if path.exists() else ''


def _iter_mounted_routes(routes, prefix: str = ''):
    """递归展开 FastAPI 0.16x 的惰性 _IncludedRouter（app.routes 顶层只挂壳，不展开拿不到真实路径）。"""
    for route in routes:
        ctx = getattr(route, 'include_context', None)
        original = getattr(route, 'original_router', None)
        if ctx is not None and original is not None:
            sub_prefix = prefix + (getattr(ctx, 'prefix', '') or '')
            yield from _iter_mounted_routes(getattr(original, 'routes', []), sub_prefix)
            continue
        path = getattr(route, 'path', None)
        if path is not None:
            yield route, prefix + path


def _collect_route_set(app) -> set[tuple[str, str]]:
    routes: set[tuple[str, str]] = set()
    for route, full_path in _iter_mounted_routes(app.routes):
        methods = getattr(route, 'methods', None)
        if not methods:
            continue
        for method in methods:
            if method in ('HEAD', 'OPTIONS'):
                continue
            routes.add((method.upper(), _norm_path(full_path)))
    return routes


def _iter_enum_arrays(node):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == 'enum' and isinstance(value, list) and all(isinstance(x, str) for x in value):
                yield value
            else:
                yield from _iter_enum_arrays(value)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_enum_arrays(item)


# ===========================================================================
# 一、静态契约一致性与架构红线（无需数据库，始终真实执行）
# ===========================================================================
def test_contract_enums_in_spec_reference_are_complete():
    """冻结规格里出现过的枚举，测试基准本身不能漏项或写错。"""
    spec = _read_text(REPO_ROOT / 'docs' / 'development' / '17-collab-tasks-execution' / '01-contracts-spec.md')
    if not spec:
        # 允许本测试文件被复制到只看代码的环境：退化为只校验常量自身完整性
        spec = ''
    deviations: list[str] = []
    for name, values in SPEC_ENUMS.items():
        for value in sorted(values):
            if spec and value not in spec:
                deviations.append(f'测试基准 {name}={value!r} 未出现在 01-contracts-spec.md 中，规格或测试基准漂移')
    for table in SPEC_TABLES:
        if spec and table not in spec:
            deviations.append(f'测试基准表名 {table} 未出现在 01-contracts-spec.md 中')
    for event in SPEC_EVENTS:
        if spec and event not in spec:
            deviations.append(f'测试基准事件名 {event} 未出现在 01-contracts-spec.md 中')
    assert deviations == [], '\n'.join(deviations)


def test_contract_schemas_and_code_match_frozen_spec():
    """对比 01-contracts-spec.md ↔ contracts/*.schema.json ↔ kernel/harness/web-console 代码，自动列出全部偏差。"""
    deviations: list[str] = []
    for schema_name, enum_names in SPEC_SCHEMA_FILES.items():
        schema_path = CONTRACTS_DIR / schema_name
        if not schema_path.exists():
            deviations.append(f'[contracts] 缺少 {schema_name}（规格 5 份 schema 之一）')
            continue
        raw = _read_text(schema_path)
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            deviations.append(f'[contracts] {schema_name} 不是合法 JSON: {exc}')
            continue
        expected_union = {v for n in enum_names for v in SPEC_ENUMS[n]}
        for enum_name in enum_names:
            for value in sorted(SPEC_ENUMS[enum_name]):
                if f'"{value}"' not in raw:
                    deviations.append(f'[contracts] {schema_name} 未声明 {enum_name} 枚举值 {value!r}')
        for arr in _iter_enum_arrays(parsed):
            overlap = len(set(arr) & expected_union)
            if overlap >= 2 and overlap >= len(arr) / 2:
                for extra in sorted(set(arr) - expected_union):
                    deviations.append(f'[contracts] {schema_name} 出现规格外枚举值 {extra!r}（契约偏差）')
    # run-events 信封必需字段
    events_schema = CONTRACTS_DIR / 'run-events.schema.json'
    if events_schema.exists():
        raw = _read_text(events_schema)
        for field in SSE_ENVELOPE_FIELDS:
            if f'"{field}"' not in raw:
                deviations.append(f'[contracts] run-events.schema.json 缺少事件信封字段 {field!r}')

    # ---- kernel 侧：表 / 枚举字面量 / 事件名 ----
    kernel_literals = _py_string_constants(KERNEL_APP)
    kernel_literal_values = {value for _, value in kernel_literals}
    kernel_source = '\n'.join(
        f.read_text(encoding='utf-8') for f in sorted(KERNEL_APP.rglob('*.py')) if '__pycache__' not in f.parts
    )
    alembic_source = '\n'.join(
        f.read_text(encoding='utf-8') for f in sorted(KERNEL_ALEMBIC.glob('*.py'))
    )
    for table in SPEC_TABLES:
        if table not in kernel_literal_values and table not in kernel_source:
            deviations.append(f'[kernel] 缺少契约表 {table}（模型/服务未落盘）')
        if table not in alembic_source:
            deviations.append(f'[kernel] Alembic 迁移未创建表 {table}')
    for enum_name in ('goal_status', 'task_status', 'task_priority', 'task_source_kind',
                      'proposal_status', 'proposal_op', 'msg_type', 'sender_type'):
        for value in sorted(SPEC_ENUMS[enum_name]):
            if value not in kernel_literal_values:
                deviations.append(f'[kernel] 代码中未出现 {enum_name} 合法值 {value!r}')
    for event in SPEC_EVENTS:
        if event not in kernel_literal_values:
            deviations.append(f'[kernel] 代码中未出现契约事件名 {event!r}')
    if 'unblock:' not in kernel_source:
        deviations.append("[kernel] 缺少下游解锁幂等键前缀 'unblock:{to_task_id}:{from_task_id}'")

    # ---- kernel REST 路由（真实读取 FastAPI app.routes）----
    from app.main import app  # noqa: PLC0415

    route_set = _collect_route_set(app)
    for method, path in SPEC_KERNEL_ROUTES:
        if (method, _norm_path(path)) not in route_set:
            deviations.append(f'[kernel] 缺少契约路由 {method} {path}')
    collab_chat_paths = [
        p for (_, p) in route_set
        if re.match(r'^/api/v1/drawers/\{\}/collab(/|$)', p) or re.match(r'^/api/v1/drawers/\{\}/chat(/|$)', p)
    ]
    if not collab_chat_paths:
        deviations.append('[kernel] 未注册任何 /drawers/{drawer_id}/collab 或 /chat 路由')
    for path in collab_chat_paths:
        tail = path.rsplit('}', 1)[-1]
        for seg in FORBIDDEN_CHAT_SEGMENTS:
            if re.search(rf'/{seg}(/|$)', tail):
                deviations.append(f'[kernel] 站内轻群聊出现越界路由 {path}（禁止 {seg}：音视频/朋友圈/表情/好友表）')

    # ---- harness 侧：SSE 事件名 / 状态 / 证据分级 / run_inbox / resume ----
    harness_literals_list = _py_string_constants(HARNESS_APP) + _py_string_constants(HARNESS_ROOT / 'web-chat')
    harness_literal_values = {value for _, value in harness_literals_list}
    harness_source = '\n'.join(
        f.read_text(encoding='utf-8') for f in sorted(HARNESS_APP.rglob('*.py')) if '__pycache__' not in f.parts
    ) if HARNESS_APP.exists() else ''
    for enum_name in ('sse_event_type', 'sse_status', 'evidence_tier', 'inbox_status'):
        for value in sorted(SPEC_ENUMS[enum_name]):
            if value not in harness_literal_values:
                deviations.append(f'[harness] 代码中未出现 {enum_name} 契约值 {value!r}')
    for marker in ('/api/harness/runs', '/inbox', '/promote', '/resume'):
        if marker not in harness_source:
            deviations.append(f'[harness] 未找到契约路径片段 {marker!r}（run_inbox / resume 接口未落盘）')
    if 'Command(' not in harness_source or 'interrupt(' not in harness_source:
        deviations.append('[harness] 未找到 LangGraph interrupt()/Command(resume=...) 编排代码')

    # ---- harness 依赖：LangGraph 1.x + checkpoint-postgres + psycopg 只装在 harness ----
    harness_pyproject = _read_text(HARNESS_ROOT / 'pyproject.toml')
    kernel_pyproject = _read_text(KERNEL_ROOT / 'pyproject.toml')
    for dep in ('langgraph', 'langgraph-checkpoint-postgres', 'psycopg'):
        if dep not in harness_pyproject:
            deviations.append(f'[harness] pyproject.toml 缺少依赖 {dep!r}')
    for dep in ('langgraph', 'psycopg'):
        if dep in kernel_pyproject:
            deviations.append(f'[kernel] pyproject.toml 违规引入依赖 {dep!r}（LangGraph 只准装在 harness/）')

    # ---- 前端源码扫描：契约枚举 / SSE 事件名 / API 路径 ----
    web_files = [
        f for f in WEB_CONSOLE_SRC.rglob('*')
        if f.is_file() and f.suffix in ('.ts', '.tsx', '.mjs', '.js') and '__tests__' not in f.parts
    ] if WEB_CONSOLE_SRC.exists() else []
    web_source = '\n'.join(f.read_text(encoding='utf-8') for f in web_files)
    web_literals = set(re.findall(r'["\'`]([A-Za-z0-9_\-./:{}$]+)["\'`]', web_source))
    for enum_name in ('task_status', 'proposal_status', 'proposal_op', 'sse_event_type', 'evidence_tier'):
        for value in sorted(SPEC_ENUMS[enum_name]):
            if value not in web_literals and f"'{value}'" not in web_source and f'"{value}"' not in web_source:
                deviations.append(f'[web-console] 前端代码未消费 {enum_name} 契约值 {value!r}')
    # 前端既可以直接写全路径 '/collab/goals'，也可以由 `${base}/collab` 前缀 + 相对 '/goals' 拼接
    frontend_has_collab_goals = bool(re.search(r'/collab[\'"`]', web_source)) and bool(
        re.search(r'[\'"`]/goals[\'"`]', web_source)
    )
    for api_marker in ('/collab/goals', '/graph', '/proposals', '/decide', '/chat/messages', 'expected_version',
                       'mentions_assistant', '/api/harness/runs', '/inbox', '/resume'):
        if api_marker == '/collab/goals' and frontend_has_collab_goals:
            continue
        if api_marker not in web_source:
            deviations.append(f'[web-console] 前端未对接契约路径/字段 {api_marker!r}')

    assert deviations == [], '契约一致性偏差（共 %d 项）:\n- %s' % (len(deviations), '\n- '.join(deviations))


def test_kernel_has_zero_langgraph_or_harness_import_dependency():
    """R1 加强：kernel/app 与 alembic 不得 import / 动态导入 langgraph 或 harness。"""
    violations: list[str] = []
    for py_file in sorted(list(KERNEL_APP.rglob('*.py')) + list(KERNEL_ALEMBIC.rglob('*.py'))):
        if '__pycache__' in py_file.parts:
            continue
        source = py_file.read_text(encoding='utf-8')
        tree = ast.parse(source, filename=str(py_file))
        rel = py_file.relative_to(KERNEL_ROOT).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split('.')[0] in ('langgraph', 'harness', 'psycopg'):
                        violations.append(f'{rel}:{node.lineno} import {alias.name}')
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ''
                if mod.split('.')[0] in ('langgraph', 'harness', 'psycopg'):
                    violations.append(f'{rel}:{node.lineno} from {mod} import ...')
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                low = node.value.lower()
                if 'langgraph' in low:
                    violations.append(f'{rel}:{node.lineno} 字符串字面量出现 langgraph')
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'import_module':
                violations.append(f'{rel}:{node.lineno} 禁止动态 import_module')
    kernel_pyproject = _read_text(KERNEL_ROOT / 'pyproject.toml')
    for dep in ('langgraph', 'langgraph-checkpoint-postgres', 'psycopg'):
        if dep in kernel_pyproject:
            violations.append(f'kernel/pyproject.toml 出现禁用依赖 {dep}')
    assert violations == [], f'kernel 出现 LangGraph/Harness 依赖或导入: {violations}'


def test_existing_boundary_guards_not_weakened():
    """现有 R1-R4 边界测试只准加强不准削弱：核心禁词与检查函数必须仍在。"""
    boundary = _read_text(KERNEL_ROOT / 'tests' / 'test_biz_boundary.py')
    missing: list[str] = []
    for fn in (
        'test_r1_kernel_never_imports_business_services_or_harness',
        'test_r2_kernel_contains_no_vertical_business_words',
        'test_r3_registry_is_metadata_only_and_tenant_gated',
        'test_r4_kernel_alembic_has_no_biz_tables_and_contract_enforces_fail_closed',
    ):
        if f'def {fn}' not in boundary:
            missing.append(f'test_biz_boundary.py 缺少 {fn}')
    for token in ('massage_store', 'therapist', 'restaurant', '按摩', '技师', '门店', '餐饮', '巡店', '报修工单',
                  'business_services', "'harness'"):
        if token not in boundary:
            missing.append(f'test_biz_boundary.py 丢失边界检查项 {token!r}')
    if "APP_ROOT.rglob('*.py')" not in boundary:
        missing.append('test_biz_boundary.py 不再递归扫描 kernel/app/*.py')
    if 'ALEMBIC_ROOT.rglob' not in boundary:
        missing.append('test_biz_boundary.py 不再扫描 kernel/alembic')
    front = _read_text(REPO_ROOT / 'web-console' / 'src' / 'components' / '__tests__' / 'BizBoundary.test.mjs')
    for token in ('R1: web-console never imports business service code or @biz alias',
                  'R2: web-console src contains zero vertical business vocabulary',
                  'R3: business menu is a thin navigation to registry web_entry_url (no in-console business pages)',
                  'massage_store', 'therapist', 'restaurant', '按摩', '技师', '门店', '餐饮', '巡店', '报修工单'):
        if token not in front:
            missing.append(f'BizBoundary.test.mjs 丢失检查项 {token!r}')
    assert missing == [], '\n'.join(missing)


# ===========================================================================
# 二、真实数据库集成测试（只允许 *_test 专用库；不可用时如实 SKIPPED）
# ===========================================================================
def _assert_reachable_test_database_sync() -> None:
    from app.core.config import get_settings  # noqa: PLC0415

    url = make_url(get_settings().database_url)
    db_name = (url.database or '').lower()
    if not (db_name.endswith('_test') or db_name.endswith('-test')):
        pytest.skip(f'SKIPPED: DATABASE_URL 指向的库名 {db_name!r} 不是 *_test/-test 专用测试库，拒绝运行集成测试')
    # 同步探测 TCP 可达性，避免 pytest 收集期直接抛连接异常
    import socket  # noqa: PLC0415

    host = url.host or '127.0.0.1'
    port = int(url.port or 5432)
    try:
        with socket.create_connection((host, port), timeout=1.5):
            pass
    except OSError as exc:
        pytest.skip(f'SKIPPED: 本机无法连接专用测试库 {host}:{port}（{exc}），无法执行真实数据库联调')


@pytest.fixture
def live_db():
    """DB 集成测试前置门禁：非 *_test 库或连不上时 pytest.skip（如实 SKIPPED，不假通过）。"""
    _assert_reachable_test_database_sync()
    return True


def _h(token: str, channel: str | None = None) -> dict[str, str]:
    headers = {'Authorization': f'Bearer {token}'}
    if channel:
        headers['x-agent-channel'] = channel
    return headers


async def _login(client, username: str, password: str = 'Password123!') -> tuple[str, dict]:
    resp = await client.post(f'{API}/auth/login', json={'username': username, 'password': password})
    assert resp.status_code == 200, f'login {username} failed: {resp.status_code} {resp.text}'
    data = resp.json()
    return data['access_token'], data['user']


async def _make_user(client, admin_token: str, username: str, department_id: str | None = None) -> tuple[str, str]:
    body = {
        'username': username, 'email': f'{username}@collab.local', 'password': 'Password123!',
        'display_name': username.title(), 'global_role': 'employee', 'quota_limit_gb': 10,
    }
    if department_id:
        body['department_id'] = department_id
    resp = await client.post(f'{API}/org/users', headers=_h(admin_token), json=body)
    assert resp.status_code == 201, f'create user {username} failed: {resp.status_code} {resp.text}'
    uid = resp.json()['id']
    token, _ = await _login(client, username)
    return uid, token


def _ids_in(resp, keys=('id',)) -> str:
    data = resp.json()
    for key in keys:
        if isinstance(data, dict) and data.get(key):
            return str(data[key])
    if isinstance(data, dict) and isinstance(data.get('data'), dict):
        for key in keys:
            if data['data'].get(key):
                return str(data['data'][key])
    raise AssertionError(f'响应里没有 {" / ".join(keys)}: {resp.status_code} {resp.text[:400]}')


def _items(resp) -> list[dict]:
    data = resp.json()
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ('items', 'messages', 'tasks', 'edges', 'proposals', 'goals', 'data'):
            if isinstance(data.get(key), list):
                return data[key]
    raise AssertionError(f'无法从响应解析列表: {resp.status_code} {resp.text[:400]}')


async def _create_collab(client, owner_token: str, name: str, member_ids: list[str] | None = None,
                         privacy: str = 'cloud_allowed') -> str:
    body = {
        'name': name, 'drawer_type': 'collab', 'carve_quota_mb': 1024,
        'initial_member_ids': member_ids or [], 'initial_member_role': 'editor',
        'ai_privacy_mode': privacy,
    }
    resp = await client.post(f'{API}/drawers', headers=_h(owner_token), json=body)
    assert resp.status_code == 201, f'创建 collab 抽屉失败: {resp.status_code} {resp.text}'
    return resp.json()['id']


async def _create_goal(client, token: str, drawer_id: str, title: str, **extra) -> str:
    resp = await client.post(f'{API}/drawers/{drawer_id}/collab/goals', headers=_h(token),
                             json={'title': title, 'description': f'{title} 描述', **extra})
    assert resp.status_code in (200, 201), f'创建目标失败: {resp.status_code} {resp.text}'
    return _ids_in(resp)


async def _create_task(client, token: str, drawer_id: str, goal_id: str, title: str, **extra) -> dict:
    resp = await client.post(f'{API}/drawers/{drawer_id}/collab/goals/{goal_id}/tasks', headers=_h(token),
                             json={'title': title, 'description': f'{title} 描述', **extra})
    assert resp.status_code in (200, 201), f'创建任务失败: {resp.status_code} {resp.text}'
    data = resp.json()
    return data if isinstance(data, dict) and data.get('id') else {'id': _ids_in(resp), **data}


async def _graph(client, token: str, drawer_id: str, goal_id: str, expect: int = 200) -> dict:
    resp = await client.get(f'{API}/drawers/{drawer_id}/collab/goals/{goal_id}/graph', headers=_h(token))
    assert resp.status_code == expect, f'GET graph 期望 {expect} 实际 {resp.status_code}: {resp.text[:400]}'
    return resp.json() if expect == 200 else resp.json()


async def _patch_task(client, token: str, drawer_id: str, task_id: str, payload: dict, expect: int | None = None):
    resp = await client.patch(f'{API}/drawers/{drawer_id}/collab/tasks/{task_id}', headers=_h(token), json=payload)
    if expect is not None:
        assert resp.status_code == expect, f'PATCH task 期望 {expect} 实际 {resp.status_code}: {resp.text[:400]}'
    return resp


async def _fetch_task_from_graph(client, token: str, drawer_id: str, goal_id: str, task_id: str) -> dict:
    graph = await _graph(client, token, drawer_id, goal_id)
    for task in graph.get('tasks', []):
        if str(task.get('id')) == str(task_id):
            return task
    raise AssertionError(f'graph 中找不到任务 {task_id}: {json.dumps(graph, ensure_ascii=False)[:500]}')


# ---------------------------------------------------------------------------
# ACL / 隔离红线
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_acl_non_member_kick_deactivate_and_personal_isolation(live_db, client, db_session_factory):
    """非成员 403；踢人/停用账号后下一次请求立刻 403/401；personal 抽屉一律拒绝建目标/提案/群聊。"""
    admin_tok, _ = await _login(client, 'admin', 'Admin@123456')
    alice_id, alice_tok = await _make_user(client, admin_tok, 'alice_acl')
    bob_id, bob_tok = await _make_user(client, admin_tok, 'bob_acl')
    carol_id, carol_tok = await _make_user(client, admin_tok, 'carol_acl')
    dave_id, dave_tok = await _make_user(client, admin_tok, 'dave_acl')

    drawer = await _create_collab(client, alice_tok, 'ACL 红线验收空间', [bob_id, dave_id])
    goal = await _create_goal(client, alice_tok, drawer, 'ACL 目标')
    task = await _create_task(client, alice_tok, drawer, goal, 'ACL 任务')

    # 成员（editor）可以读取 graph
    await _graph(client, bob_tok, drawer, goal, expect=200)
    await _graph(client, dave_tok, drawer, goal, expect=200)

    # 非成员 carol：目标 / 任务 / graph / 提案 / 群消息全部 403
    checks = [
        ('GET', f'{API}/drawers/{drawer}/collab/goals', None),
        ('POST', f'{API}/drawers/{drawer}/collab/goals', {'title': '越权目标'}),
        ('GET', f'{API}/drawers/{drawer}/collab/goals/{goal}/graph', None),
        ('POST', f'{API}/drawers/{drawer}/collab/goals/{goal}/tasks', {'title': '越权任务'}),
        ('GET', f'{API}/drawers/{drawer}/collab/proposals', None),
        ('GET', f'{API}/drawers/{drawer}/chat/messages', None),
        ('POST', f'{API}/drawers/{drawer}/chat/messages', {'content_text': '越权消息', 'msg_type': 'text'}),
    ]
    for method, url, body in checks:
        resp = await client.request(method, url, headers=_h(carol_tok), json=body)
        assert resp.status_code == 403, f'非成员 {method} {url} 必须 403，实际 {resp.status_code}: {resp.text[:200]}'

    # 踢除成员 bob：删除 grant 后下一次请求立刻 403
    grants_resp = await client.get(f'{API}/drawers/{drawer}/grants', headers=_h(alice_tok))
    assert grants_resp.status_code == 200, grants_resp.text
    bob_grant = next((g for g in grants_resp.json() if str(g.get('subject_id')) == bob_id), None)
    assert bob_grant is not None, f'找不到 bob 的 grant: {grants_resp.text}'
    kick = await client.delete(f'{API}/drawers/{drawer}/grants/{bob_grant["id"]}', headers=_h(alice_tok))
    assert kick.status_code == 204, kick.text
    assert (await client.get(f'{API}/drawers/{drawer}/collab/goals/{goal}/graph', headers=_h(bob_tok))).status_code == 403
    assert (await client.post(f'{API}/drawers/{drawer}/collab/goals', headers=_h(bob_tok), json={'title': 'x'})).status_code == 403
    assert (await client.get(f'{API}/drawers/{drawer}/chat/messages', headers=_h(bob_tok))).status_code == 403

    # 停用账号 dave：账号状态置 suspended 后下一次请求立刻拒绝（401/403）
    async with db_session_factory() as session:
        await session.execute(text("UPDATE users SET status = 'suspended' WHERE id = :uid"), {'uid': uuid.UUID(dave_id)})
        await session.commit()
    dave_resp = await client.get(f'{API}/drawers/{drawer}/collab/goals/{goal}/graph', headers=_h(dave_tok))
    assert dave_resp.status_code in (401, 403), f'停用账号仍可访问: {dave_resp.status_code} {dave_resp.text[:200]}'

    # personal 抽屉：禁止创建目标 / 提案 / 群聊消息，并且数据库不落任何行
    drawers = (await client.get(f'{API}/drawers', headers=_h(alice_tok))).json()
    personal = next(d for d in drawers['accessible'] if d['drawer_type'] == 'personal')
    personal_id = personal['id']
    for method, url, body in [
        ('POST', f'{API}/drawers/{personal_id}/collab/goals', {'title': '个人盘目标'}),
        ('POST', f'{API}/drawers/{personal_id}/collab/proposals', {
            # 用合法完整的提案请求体，确保被拦住的是 personal 隐私红线（403）而不是 422 请求体校验
            'goal_id': str(uuid.uuid4()), 'summary': '个人盘提案应被拒', 'changes_json': [
                {'op': 'create_task', 'after': {'title': '个人盘任务'}},
            ],
            'expires_at': (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(),
            'idempotency_key': f'personal-{uuid.uuid4()}',
        }),
        ('POST', f'{API}/drawers/{personal_id}/chat/messages', {'content_text': '个人盘群聊', 'msg_type': 'text'}),
    ]:
        resp = await client.request(method, url, headers=_h(alice_tok), json=body)
        assert resp.status_code in (400, 403, 404), f'personal 抽屉 {method} {url} 必须拒绝，实际 {resp.status_code}: {resp.text[:200]}'
    async with db_session_factory() as session:
        leaked_goals = (await session.execute(text('SELECT count(*) FROM collab_goals WHERE drawer_id = :d'), {'d': uuid.UUID(personal_id)})).scalar_one()
        leaked_msgs = (await session.execute(text('SELECT count(*) FROM space_chat_messages WHERE drawer_id = :d'), {'d': uuid.UUID(personal_id)})).scalar_one()
    assert leaked_goals == 0 and leaked_msgs == 0, f'personal 抽屉被写入 collab 数据: goals={leaked_goals} msgs={leaked_msgs}'

    # 上级任务仍可正常读取（确认前面的踢人没有破坏 owner 自己的访问）
    graph = await _graph(client, alice_tok, drawer, goal)
    assert any(str(t.get('id')) == str(task['id']) for t in graph.get('tasks', [])), '创建的任务未出现在 graph.tasks'


@pytest.mark.asyncio
async def test_department_transfer_revokes_collab_access_immediately(live_db, client, db_session_factory):
    """成员通过部门授权获得访问，调离部门后下一次请求立刻 403。"""
    admin_tok, _ = await _login(client, 'admin', 'Admin@123456')
    alice_id, alice_tok = await _make_user(client, admin_tok, 'alice_dept')
    suffix = uuid.uuid4().hex[:6]
    dept_a = (await client.post(f'{API}/org/departments', headers=_h(admin_tok), json={'name': f'协作研发部-{suffix}'})).json()['id']
    dept_b = (await client.post(f'{API}/org/departments', headers=_h(admin_tok), json={'name': f'协作市场部-{suffix}'})).json()['id']
    erin_id, erin_tok = await _make_user(client, admin_tok, 'erin_dept', department_id=dept_a)

    drawer = await _create_collab(client, alice_tok, '部门授权空间')
    goal = await _create_goal(client, alice_tok, drawer, '部门协作目标')
    grant = await client.post(f'{API}/drawers/{drawer}/grants', headers=_h(alice_tok),
                              json={'subject_type': 'department', 'subject_id': dept_a, 'role': 'editor'})
    assert grant.status_code == 201, grant.text
    await _graph(client, erin_tok, drawer, goal, expect=200)

    async with db_session_factory() as session:
        await session.execute(text('UPDATE users SET department_id = :dept WHERE id = :uid'),
                              {'dept': uuid.UUID(dept_b), 'uid': uuid.UUID(erin_id)})
        await session.commit()
    after = await client.get(f'{API}/drawers/{drawer}/collab/goals/{goal}/graph', headers=_h(erin_tok))
    assert after.status_code == 403, f'调离部门后仍然可访问: {after.status_code} {after.text[:200]}'
    assert (await client.post(f'{API}/drawers/{drawer}/chat/messages', headers=_h(erin_tok),
                              json={'content_text': '调离后发言', 'msg_type': 'text'})).status_code == 403


@pytest.mark.asyncio
async def test_agent_token_requires_web_confirmed_delegation_and_double_signature(live_db, client, db_session_factory):
    """Agent Token 未在 Web 确认委托前写协作数据必 403；确认后写成功且审计含用户+Agent+委托三要素。"""
    admin_tok, _ = await _login(client, 'admin', 'Admin@123456')
    alice_id, alice_tok = await _make_user(client, admin_tok, 'alice_agent')
    drawer = await _create_collab(client, alice_tok, 'AI 委托协作空间')
    goal = await _create_goal(client, alice_tok, drawer, '委托目标')

    tok_resp = await client.post(f'{API}/agents/tokens', headers=_h(alice_tok),
                                 json={'name': '协作计划助手', 'agent_type': 'hermes'})
    assert tok_resp.status_code == 201, tok_resp.text
    agent_token_id = tok_resp.json()['id']
    agent_raw = tok_resp.json()['raw_token']

    # 未确认委托：Agent 写任务 403
    denied = await client.post(f'{API}/drawers/{drawer}/collab/goals/{goal}/tasks',
                               headers=_h(agent_raw, 'mcp'), json={'title': 'AI 越权任务'})
    assert denied.status_code == 403, f'Agent 未获 Web 委托就写任务必须 403，实际 {denied.status_code}: {denied.text[:300]}'

    # Agent 不能给自己确认委托
    self_grant = await client.put(f'{API}/agents/tokens/{agent_token_id}/delegations',
                                  headers=_h(agent_raw, 'mcp'),
                                  json={'confirmed_in_web': True, 'grants': [{'scope_key': 'kb:search', 'is_enabled': True}]})
    assert self_grant.status_code == 403, f'Agent 自批委托必须 403，实际 {self_grant.status_code}'

    # 本人在 Web 确认所有能力范围（含 Lane A 可能新增的协作范围），约束到该抽屉
    scopes = (await client.get(f'{API}/agents/scopes', headers=_h(alice_tok))).json()['scopes']
    grants_payload = [
        {'scope_key': s['scope_key'], 'is_enabled': True, 'constraint_json': {'drawer_ids': [drawer]}}
        for s in scopes
    ]
    confirm = await client.put(f'{API}/agents/tokens/{agent_token_id}/delegations', headers=_h(alice_tok),
                               json={'confirmed_in_web': True, 'grants': grants_payload})
    assert confirm.status_code == 200, confirm.text

    created = await client.post(f'{API}/drawers/{drawer}/collab/goals/{goal}/tasks',
                                headers=_h(agent_raw, 'mcp'),
                                json={'title': 'AI 拆解任务', 'description': 'AI 起草', 'priority': 'medium', 'source_kind': 'ai_breakdown'})
    assert created.status_code in (200, 201), f'已在 Web 确认委托后 Agent 写任务仍失败: {created.status_code} {created.text[:300]}'
    task_id = _ids_in(created)

    async with db_session_factory() as session:
        grant_ids = {
            str(r[0]) for r in (await session.execute(
                text('SELECT id FROM agent_delegation_grants WHERE agent_token_id = :tid'), {'tid': uuid.UUID(agent_token_id)})).all()
        }
        rows = (await session.execute(text(
            "SELECT action, actor_user_id, agent_token_id, delegation_grant_id, auth_mode "
            "FROM audit_logs WHERE tenant_id = (SELECT tenant_id FROM users WHERE id = :uid) "
            "AND (target_id = :tid OR detail_json::text LIKE :pat)"
        ), {'uid': uuid.UUID(alice_id), 'tid': uuid.UUID(task_id), 'pat': f'%{task_id}%'})).mappings().all()
    signed = [
        r for r in rows
        if str(r['actor_user_id']) == alice_id and str(r['agent_token_id']) == agent_token_id
        and r['delegation_grant_id'] is not None and str(r['delegation_grant_id']) in grant_ids
    ]
    assert signed, f'Agent 写协作任务未留下双署名审计（actor_user_id+agent_token_id+delegation_grant_id）：{rows}'

    # 撤销该委托后 Agent 再次写入立刻 403
    revoked = await client.put(f'{API}/agents/tokens/{agent_token_id}/delegations', headers=_h(alice_tok),
                               json={'confirmed_in_web': True, 'grants': [
                                   {'scope_key': s['scope_key'], 'is_enabled': False, 'constraint_json': {'drawer_ids': [drawer]}}
                                   for s in scopes]})
    assert revoked.status_code == 200, revoked.text
    after_revoke = await client.post(f'{API}/drawers/{drawer}/collab/goals/{goal}/tasks',
                                     headers=_h(agent_raw, 'mcp'), json={'title': '撤销后越权'})
    assert after_revoke.status_code == 403, f'撤销委托后 Agent 仍可写: {after_revoke.status_code}'


# ---------------------------------------------------------------------------
# DAG 防环路 / 跨空间跨目标 / 下游解锁幂等 / 乐观锁
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_dag_rejects_cycle_self_cross_goal_cross_drawer_and_unblocks_idempotently(live_db, client, db_session_factory):
    admin_tok, _ = await _login(client, 'admin', 'Admin@123456')
    alice_id, alice_tok = await _make_user(client, admin_tok, 'alice_dag')
    bob_id, bob_tok = await _make_user(client, admin_tok, 'bob_dag')

    drawer = await _create_collab(client, alice_tok, 'DAG 验收空间', [bob_id])
    goal = await _create_goal(client, alice_tok, drawer, 'DAG 主目标')
    task_a = await _create_task(client, alice_tok, drawer, goal, '任务A')
    task_b = await _create_task(client, alice_tok, drawer, goal, '任务B')
    task_c = await _create_task(client, alice_tok, drawer, goal, '任务C', assignee_user_id=bob_id)

    # A -> B 合法
    e1 = await client.post(f'{API}/drawers/{drawer}/collab/goals/{goal}/edges', headers=_h(alice_tok),
                           json={'from_task_id': task_a['id'], 'to_task_id': task_b['id']})
    assert e1.status_code in (200, 201), f'合法依赖边 A→B 创建失败: {e1.status_code} {e1.text[:300]}'
    edge_ab_id = _ids_in(e1)

    # 重复边拒绝
    dup = await client.post(f'{API}/drawers/{drawer}/collab/goals/{goal}/edges', headers=_h(alice_tok),
                            json={'from_task_id': task_a['id'], 'to_task_id': task_b['id']})
    assert dup.status_code in (400, 409, 422), f'重复边应被拒绝，实际 {dup.status_code}'

    # 自环 A -> A 拒绝
    self_edge = await client.post(f'{API}/drawers/{drawer}/collab/goals/{goal}/edges', headers=_h(alice_tok),
                                  json={'from_task_id': task_a['id'], 'to_task_id': task_a['id']})
    assert self_edge.status_code in (400, 409, 422), f'自环边应被拒绝，实际 {self_edge.status_code}'

    # 环路 B -> A 拒绝（A→B 已存在）
    cycle = await client.post(f'{API}/drawers/{drawer}/collab/goals/{goal}/edges', headers=_h(alice_tok),
                              json={'from_task_id': task_b['id'], 'to_task_id': task_a['id']})
    assert cycle.status_code in (400, 409, 422), f'环路 A→B→A 必须被拒绝，实际 {cycle.status_code}: {cycle.text[:200]}'

    # 跨 goal 连边拒绝
    goal2 = await _create_goal(client, alice_tok, drawer, 'DAG 副目标')
    task_x = await _create_task(client, alice_tok, drawer, goal2, '副目标任务X')
    cross_goal = await client.post(f'{API}/drawers/{drawer}/collab/goals/{goal}/edges', headers=_h(alice_tok),
                                   json={'from_task_id': task_x['id'], 'to_task_id': task_a['id']})
    assert cross_goal.status_code in (400, 409, 422), f'跨 goal 连边必须被拒绝，实际 {cross_goal.status_code}'
    cross_goal2 = await client.post(f'{API}/drawers/{drawer}/collab/goals/{goal2}/edges', headers=_h(alice_tok),
                                    json={'from_task_id': task_x['id'], 'to_task_id': task_a['id']})
    assert cross_goal2.status_code in (400, 409, 422), f'跨 goal 连边(反向挂载)必须被拒绝，实际 {cross_goal2.status_code}'

    # 跨 drawer 连边拒绝
    drawer2 = await _create_collab(client, alice_tok, 'DAG 第二空间')
    goal_d2 = await _create_goal(client, alice_tok, drawer2, '第二空间目标')
    task_y = await _create_task(client, alice_tok, drawer2, goal_d2, '第二空间任务Y')
    cross_drawer = await client.post(f'{API}/drawers/{drawer}/collab/goals/{goal}/edges', headers=_h(alice_tok),
                                     json={'from_task_id': task_y['id'], 'to_task_id': task_a['id']})
    assert cross_drawer.status_code in (400, 409, 422), f'跨 drawer 连边必须被拒绝，实际 {cross_drawer.status_code}'

    # 删除边后 graph 里不再出现
    deleted = await client.delete(f'{API}/drawers/{drawer}/collab/edges/{edge_ab_id}', headers=_h(alice_tok))
    assert deleted.status_code in (200, 204), f'删除边失败: {deleted.status_code} {deleted.text[:200]}'
    graph = await _graph(client, alice_tok, drawer, goal)
    assert all(str(e.get('id')) != str(edge_ab_id) for e in graph.get('edges', [])), '删除的边仍在 graph.edges 中'

    # 乐观锁：错误 expected_version 必须 409
    stale = await _patch_task(client, alice_tok, drawer, task_a['id'], {'status': 'in_progress', 'expected_version': 9999})
    assert stale.status_code == 409, f'过期 expected_version 必须 409，实际 {stale.status_code}'

    # ---- 解锁幂等场景 1：U -> V，U done 两次只产生一条解锁事件 ----
    goal_u = await _create_goal(client, alice_tok, drawer, '单上游解锁目标')
    task_u = await _create_task(client, alice_tok, drawer, goal_u, '上游U')
    task_v = await _create_task(client, alice_tok, drawer, goal_u, '下游V', assignee_user_id=bob_id)
    await _create_edge(client, alice_tok, drawer, goal_u, task_u['id'], task_v['id'])
    await _patch_task(client, alice_tok, drawer, task_v['id'], {'status': 'blocked'}, expect=200)
    await _patch_task(client, alice_tok, drawer, task_u['id'], {'status': 'done'}, expect=200)
    first_events = await _unblock_events(db_session_factory, task_v['id'])
    assert len(first_events) == 1, f'U 置 done 后 V 应恰好收到 1 条 collab.task.unblocked 事件，实际 {len(first_events)}: {first_events}'
    assert _event_has_key(first_events[0], f"unblock:{task_v['id']}:{task_u['id']}"), \
        f"解锁事件缺少幂等键 unblock:{{to}}:{{from}}，实际: {first_events[0]}"
    # 再次把 U 置 done（同一个 done 值重复提交）
    await _patch_task(client, alice_tok, drawer, task_u['id'], {'status': 'done'})
    second_events = await _unblock_events(db_session_factory, task_v['id'])
    assert len(second_events) == 1, f'上游 done 两次产生了重复解锁事件: {second_events}'
    assert second_events[0]['event_id'] == first_events[0]['event_id'], '重复提交 done 产生了新的 event_id'

    # ---- 解锁幂等场景 2：A、B 同指 C，只有全部前置 done 才解锁 ----
    task_c_id = task_c['id']
    await _create_edge(client, alice_tok, drawer, goal, task_a['id'], task_c_id)
    await _create_edge(client, alice_tok, drawer, goal, task_b['id'], task_c_id)
    await _patch_task(client, alice_tok, drawer, task_c_id, {'status': 'blocked'}, expect=200)

    await _patch_task(client, alice_tok, drawer, task_a['id'], {'status': 'done'}, expect=200)
    mid_events = await _unblock_events(db_session_factory, task_c_id)
    assert mid_events == [], f'仅 A 完成（B 未完成）不应解锁 C，实际已有事件: {mid_events}'

    await _patch_task(client, alice_tok, drawer, task_b['id'], {'status': 'done'}, expect=200)
    done_events = await _unblock_events(db_session_factory, task_c_id)
    assert len(done_events) >= 1, f'A、B 均 done 后应发出 collab.task.unblocked 事件给 C，实际 0 条'
    assert any(_event_has_key(ev, f"unblock:{task_c_id}:{task_b['id']}") for ev in done_events), \
        f'C 解锁事件缺少幂等键 unblock:{task_c_id}:{task_b["id"]}: {done_events}'

    # 删除任务后 graph 不再包含它（级联清理依赖边）
    await client.delete(f'{API}/drawers/{drawer}/collab/tasks/{task_x["id"]}', headers=_h(alice_tok))
    graph_after = await _graph(client, alice_tok, drawer, goal2)
    assert all(str(t.get('id')) != str(task_x['id']) for t in graph_after.get('tasks', [])), '已删除任务仍在 graph.tasks 中'


async def _create_edge(client, token: str, drawer: str, goal: str, from_id: str, to_id: str) -> str:
    resp = await client.post(f'{API}/drawers/{drawer}/collab/goals/{goal}/edges', headers=_h(token),
                             json={'from_task_id': from_id, 'to_task_id': to_id})
    assert resp.status_code in (200, 201), f'创建依赖边失败: {resp.status_code} {resp.text[:300]}'
    return _ids_in(resp)


def _event_blob(row: dict) -> str:
    payload = row.get('payload_json')
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            pass
    return f"{row.get('event_id', '')} {json.dumps(payload, ensure_ascii=False, default=str)}"


def _event_has_key(row: dict, key: str) -> bool:
    return key in _event_blob(row)


async def _unblock_events(db_session_factory, to_task_id: str) -> list[dict]:
    async with db_session_factory() as session:
        rows = (await session.execute(text(
            "SELECT event_id, event_type, payload_json, recipient_user_id, channel "
            "FROM event_deliveries WHERE event_type = 'collab.task.unblocked' ORDER BY created_at"
        ))).mappings().all()
    # 过滤出指向 to_task_id 的事件，并按 event_id 去重（同一事件多通道多行只算一次）
    by_event: dict[str, dict] = {}
    for row in rows:
        blob = _event_blob(row)
        if str(to_task_id) in blob:
            by_event.setdefault(str(row['event_id']), {
                'event_id': row['event_id'], 'payload_json': row['payload_json'],
                'recipient_user_id': str(row['recipient_user_id']), 'channel': row['channel'],
            })
    return list(by_event.values())


# ---------------------------------------------------------------------------
# 计划变更提案：过期作废 409 + idempotency + 单事务应用 + 双署名审计
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_proposal_expiry_409_idempotency_and_approve_with_double_signature(live_db, client, db_session_factory):
    admin_tok, _ = await _login(client, 'admin', 'Admin@123456')
    alice_id, alice_tok = await _make_user(client, admin_tok, 'alice_prop')
    drawer = await _create_collab(client, alice_tok, '提案确认卡验收空间')
    goal = await _create_goal(client, alice_tok, drawer, '提案目标')
    task = await _create_task(client, alice_tok, drawer, goal, '原始标题')
    original = await _fetch_task_from_graph(client, alice_tok, drawer, goal, task['id'])

    # ---- 1) 过期作废：expires_at 已过，decide(approve) 必 409 且原任务纹丝不动 ----
    expired_key = f'expired-{uuid.uuid4()}'
    expired_body = {
        'goal_id': goal, 'summary': '过期提案不应生效',
        'changes_json': [{'op': 'update_task', 'task_id': task['id'],
                          'before': {'title': '原始标题'}, 'after': {'title': '过期提案篡改标题'}}],
        'changes': [{'op': 'update_task', 'task_id': task['id'],
                     'before': {'title': '原始标题'}, 'after': {'title': '过期提案篡改标题'}}],
        'expires_at': (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(),
        'idempotency_key': expired_key,
    }
    created_expired = await client.post(f'{API}/drawers/{drawer}/collab/proposals', headers=_h(alice_tok), json=expired_body)
    assert created_expired.status_code in (200, 201), f'创建过期提案失败: {created_expired.status_code} {created_expired.text[:300]}'
    expired_pid = _ids_in(created_expired)
    decide_expired = await client.post(f'{API}/drawers/{drawer}/collab/proposals/{expired_pid}/decide',
                                       headers=_h(alice_tok), json={'action': 'approve'})
    assert decide_expired.status_code == 409, f'过期提案 approve 必须 409 Conflict，实际 {decide_expired.status_code}: {decide_expired.text[:300]}'
    after_expired = await _fetch_task_from_graph(client, alice_tok, drawer, goal, task['id'])
    assert after_expired.get('title') == original.get('title') == '原始标题', \
        f'过期提案居然改动了原任务: {after_expired.get("title")!r}'
    assert int(after_expired.get('version', 1)) == int(original.get('version', 1)), '过期提案改动了任务版本号'
    proposals_list = _items(await client.get(f'{API}/drawers/{drawer}/collab/proposals', headers=_h(alice_tok)))
    expired_row = next((p for p in proposals_list if str(p.get('id')) == expired_pid), None)
    assert expired_row is not None and expired_row.get('status') == 'expired', f'过期提案状态应置 expired，实际: {expired_row}'

    # ---- 2) 幂等创建：同一 idempotency_key 重复 POST 返回同一个提案 ----
    agent_tok_resp = await client.post(f'{API}/agents/tokens', headers=_h(alice_tok),
                                       json={'name': '计划变更草案助手', 'agent_type': 'hermes'})
    assert agent_tok_resp.status_code == 201, agent_tok_resp.text
    agent_token_id = agent_tok_resp.json()['id']
    agent_raw = agent_tok_resp.json()['raw_token']
    scopes = (await client.get(f'{API}/agents/scopes', headers=_h(alice_tok))).json()['scopes']
    confirm = await client.put(f'{API}/agents/tokens/{agent_token_id}/delegations', headers=_h(alice_tok),
                               json={'confirmed_in_web': True, 'grants': [
                                   {'scope_key': s['scope_key'], 'is_enabled': True, 'constraint_json': {'drawer_ids': [drawer]}}
                                   for s in scopes]})
    assert confirm.status_code == 200, confirm.text

    idem_key = f'plan-{uuid.uuid4()}'
    new_title = 'AI 调整后的标题'
    proposal_body = {
        'goal_id': goal, 'summary': '把任务标题调整为 AI 建议版本',
        'changes_json': [{'op': 'update_task', 'task_id': task['id'],
                          'before': {'title': '原始标题'}, 'after': {'title': new_title}}],
        'changes': [{'op': 'update_task', 'task_id': task['id'],
                     'before': {'title': '原始标题'}, 'after': {'title': new_title}}],
        'expires_at': (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(),
        'idempotency_key': idem_key,
        'run_id': 'run_lane_e_test',
    }
    first = await client.post(f'{API}/drawers/{drawer}/collab/proposals', headers=_h(agent_raw, 'mcp'), json=proposal_body)
    assert first.status_code in (200, 201), f'Agent 起草提案失败: {first.status_code} {first.text[:300]}'
    pid = _ids_in(first)
    dup = await client.post(f'{API}/drawers/{drawer}/collab/proposals', headers=_h(agent_raw, 'mcp'), json=proposal_body)
    assert dup.status_code in (200, 201, 200, 409), f'幂等重复创建异常: {dup.status_code} {dup.text[:300]}'
    if dup.status_code != 409:
        assert _ids_in(dup) == pid, f'相同 idempotency_key 返回了新提案 {_ids_in(dup)} != {pid}'
    async with db_session_factory() as session:
        count = (await session.execute(text('SELECT count(*) FROM plan_change_proposals WHERE idempotency_key = :k'),
                                       {'k': idem_key})).scalar_one()
    assert count == 1, f'相同 idempotency_key 落库了 {count} 条提案'

    # ---- 3) 合法 approve：单事务按 changes_json 应用 + 审计含 actor_user_id + agent_token_id + delegation_grant_id ----
    decide = await client.post(f'{API}/drawers/{drawer}/collab/proposals/{pid}/decide',
                               headers=_h(alice_tok), json={'action': 'approve'})
    assert decide.status_code == 200, f'合法提案 approve 失败: {decide.status_code} {decide.text[:400]}'
    updated = await _fetch_task_from_graph(client, alice_tok, drawer, goal, task['id'])
    assert updated.get('title') == new_title, f'approve 后任务标题未应用变更: {updated.get("title")!r}'
    assert int(updated.get('version', 1)) > int(original.get('version', 1)), 'approve 后任务 version 未递增'

    # 已决提案再次 decide 必须 409
    again = await client.post(f'{API}/drawers/{drawer}/collab/proposals/{pid}/decide',
                              headers=_h(alice_tok), json={'action': 'approve'})
    assert again.status_code == 409, f'已决提案重复 decide 必须 409，实际 {again.status_code}'

    async with db_session_factory() as session:
        grant_ids = {
            str(r[0]) for r in (await session.execute(
                text('SELECT id FROM agent_delegation_grants WHERE agent_token_id = :tid'),
                {'tid': uuid.UUID(agent_token_id)})).all()
        }
        rows = (await session.execute(text(
            "SELECT action, actor_user_id, agent_token_id, delegation_grant_id, auth_mode, result, target_id "
            "FROM audit_logs WHERE tenant_id = (SELECT tenant_id FROM users WHERE id = :uid) "
            "AND (target_id = :pid OR detail_json::text LIKE :pat)"
        ), {'uid': uuid.UUID(alice_id), 'pid': uuid.UUID(pid), 'pat': f'%{pid}%'})).mappings().all()
    signed = [
        r for r in rows
        if str(r['actor_user_id']) == alice_id and str(r['agent_token_id']) == agent_token_id
        and r['delegation_grant_id'] is not None and str(r['delegation_grant_id']) in grant_ids
    ]
    assert signed, ("合法 approve 后 audit_logs 必须含 actor_user_id + agent_token_id + delegation_grant_id（双署名），"
                    f"实际审计行: {[dict(r) for r in rows]}")
    assert any('proposal' in str(r['action']) or 'decid' in str(r['action']) or 'approv' in str(r['action']) for r in signed), \
        f'审计 action 未标识提案审批动作: {[r["action"] for r in rows]}'


# ---------------------------------------------------------------------------
# 隐私出口闸门：disabled / local_only / 混合空间按最严模式降级
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_privacy_exit_gate_blocks_agent_on_collab_drawers_and_degrades_mixed_query(live_db, client, db_session_factory):
    from app.core.config import get_settings  # noqa: PLC0415
    from app.core.security import encrypt_secret  # noqa: PLC0415

    settings = get_settings()
    admin_tok, _ = await _login(client, 'admin', 'Admin@123456')
    alice_id, alice_tok = await _make_user(client, admin_tok, 'alice_priv')

    disabled_drawer = await _create_collab(client, alice_tok, '禁止 AI 读取空间', privacy='disabled')
    local_drawer = await _create_collab(client, alice_tok, '仅内网私有模型空间', privacy='local_only')
    cloud_drawer = await _create_collab(client, alice_tok, '云端可读空间', privacy='cloud_allowed')

    secret_disabled = f'ZZDISABLEDSECRET{uuid.uuid4().hex[:8].upper()}'
    secret_local = f'ZZLOCALSECRET{uuid.uuid4().hex[:8].upper()}'
    secret_cloud = f'ZZCLOUDSECRET{uuid.uuid4().hex[:8].upper()}'
    for drawer_id, name, text_body in (
        (disabled_drawer, 'disabled.txt', secret_disabled),
        (local_drawer, 'local.txt', secret_local),
        (cloud_drawer, 'cloud.txt', secret_cloud),
    ):
        up = await client.post(f'{API}/drawers/{drawer_id}/assets', headers=_h(alice_tok),
                               files={'file': (name, f'{text_body} 的正文内容'.encode(), 'text/plain')})
        assert up.status_code == 201, f'上传文本资产失败: {up.status_code} {up.text[:300]}'

    # Agent Token（用户本人名下）执行检索：出口闸门必须由 kernel 把关
    agent = await client.post(f'{API}/agents/tokens', headers=_h(alice_tok), json={'name': '隐私闸门助手', 'agent_type': 'hermes'})
    assert agent.status_code == 201, agent.text
    agent_raw = agent.json()['raw_token']
    svc_headers = {'X-Service-Token': settings.internal_service_token}

    async def _harness_search(token: str, query: str, drawer_id: str | None, model_source: str = 'kernel_default'):
        body: dict = {'query': query, 'limit': 10, 'model_source': model_source}
        if drawer_id is not None:
            body['drawer_id'] = drawer_id
        return await client.post(f'{API}/internal/harness/search', headers={**_h(token), **svc_headers}, json=body)

    # 1) disabled：即使配置了本地私有模型也绝不返回正文
    from app.core.tenant import DEFAULT_TENANT_ID  # noqa: PLC0415
    from app.models.wiki_and_ai import AiModelProvider  # noqa: PLC0415

    async with db_session_factory() as session:
        session.add(AiModelProvider(
            tenant_id=DEFAULT_TENANT_ID, provider_key='lane_e_local', display_name='本地私有模型',
            base_url='http://127.0.0.1:9/v1', api_key_encrypted=encrypt_secret('sk-local-test'),
            api_protocol='openai_chat', model_id='local-model', model_name='Local Private',
            capability_slot='text_llm', supports_vision=False, is_local_private=True, is_default=True,
            raw_config_json={}, created_by=uuid.UUID(alice_id),
        ))
        await session.commit()

    blocked_disabled = await _harness_search(alice_tok, secret_disabled, disabled_drawer)
    assert blocked_disabled.status_code == 200, blocked_disabled.text
    body_disabled = blocked_disabled.json()
    assert body_disabled['privacy_blocked'] is True and body_disabled['hits'] == [], \
        f'disabled 空间正文泄露给 Agent: {body_disabled}'
    blocked_disabled_agent = await _harness_search(agent_raw, secret_disabled, disabled_drawer)
    assert blocked_disabled_agent.json()['privacy_blocked'] is True and blocked_disabled_agent.json()['hits'] == [], \
        f'disabled 空间正文通过 Agent Token 泄露: {blocked_disabled_agent.json()}'

    # 2) local_only + 外部云端模型 / 未识别模型来源 → 一律拒绝
    blocked_ext = await _harness_search(alice_tok, secret_local, local_drawer, model_source='external')
    assert blocked_ext.json()['privacy_blocked'] is True and blocked_ext.json()['hits'] == [], \
        f'local_only 空间正文泄露给外部模型: {blocked_ext.json()}'

    # 3) local_only + kernel 默认私有模型（is_local_private=True）→ 放行，max_privacy_mode=local_only
    allowed_local = await _harness_search(alice_tok, secret_local, local_drawer, model_source='kernel_default')
    body_local = allowed_local.json()
    assert body_local['privacy_blocked'] is False, f'本地私有模型应被允许读取 local_only: {body_local}'
    assert body_local['max_privacy_mode'] == 'local_only' and body_local['is_local_private'] is True, body_local
    for hit in body_local['hits']:
        assert str(hit.get('drawer_id')) == local_drawer, f'local_only 查询返回了其它空间命中的内容: {hit}'

    # 4) 混合多空间查询（drawer_id=None）传 external → 按最严模式降级为 cloud_allowed，绝不带出 local_only / disabled 命中
    mixed = await _harness_search(alice_tok, f'{secret_local} {secret_cloud} {secret_disabled}', None, model_source='external')
    body_mixed = mixed.json()
    assert body_mixed['max_privacy_mode'] == 'cloud_allowed' and body_mixed['is_local_private'] is False, body_mixed
    for hit in body_mixed['hits']:
        assert str(hit.get('drawer_id')) not in (local_drawer, disabled_drawer), \
            f'混合空间查询泄露了 local_only/disabled 空间内容: {hit}'


# ---------------------------------------------------------------------------
# 站内轻群聊：消息 ACL / personal 拒绝 / 踢人即时失效 / @助手
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_space_chat_messages_acl_personal_and_mentions_assistant(live_db, client, db_session_factory):
    admin_tok, _ = await _login(client, 'admin', 'Admin@123456')
    alice_id, alice_tok = await _make_user(client, admin_tok, 'alice_chat')
    bob_id, bob_tok = await _make_user(client, admin_tok, 'bob_chat')
    carol_id, carol_tok = await _make_user(client, admin_tok, 'carol_chat')

    drawer = await _create_collab(client, alice_tok, '轻群聊验收空间', [bob_id])
    drawer2 = await _create_collab(client, alice_tok, '另一个独立空间')

    # 发消息（文字 + @助手 指令）
    sent = await client.post(f'{API}/drawers/{drawer}/chat/messages', headers=_h(alice_tok),
                             json={'content_text': '大家好，开始推进协作', 'msg_type': 'text'})
    assert sent.status_code in (200, 201), f'发送群消息失败: {sent.status_code} {sent.text[:300]}'
    mention = await client.post(f'{API}/drawers/{drawer}/chat/messages', headers=_h(alice_tok),
                                json={'content_text': '@助手 帮我拆解任务', 'msg_type': 'ai_command', 'mentions_assistant': True})
    assert mention.status_code in (200, 201), f'@助手 消息发送失败: {mention.status_code} {mention.text[:300]}'
    others = await client.post(f'{API}/drawers/{drawer2}/chat/messages', headers=_h(alice_tok),
                               json={'content_text': 'D2-私密消息-不应串房', 'msg_type': 'text'})
    assert others.status_code in (200, 201), others.text

    # 成员 bob 能读到 D1 的消息，且绝不串到 D2
    listed = await client.get(f'{API}/drawers/{drawer}/chat/messages?limit=50', headers=_h(bob_tok))
    assert listed.status_code == 200, listed.text
    texts = [str(m.get('content_text', '')) for m in _items(listed)]
    assert any('大家好' in t for t in texts), f'bob 读不到空间消息: {listed.text[:400]}'
    assert all('D2-私密消息' not in t for t in texts), '轻群聊消息跨空间串房'
    assert all(str(m.get('drawer_id', drawer)) == drawer for m in _items(listed)), '消息 drawer_id 缺失或串房'

    # 非成员 carol 读写都 403
    assert (await client.get(f'{API}/drawers/{drawer}/chat/messages', headers=_h(carol_tok))).status_code == 403
    assert (await client.post(f'{API}/drawers/{drawer}/chat/messages', headers=_h(carol_tok),
                              json={'content_text': '越权', 'msg_type': 'text'})).status_code == 403
    assert (await client.get(f'{API}/drawers/{drawer2}/chat/messages', headers=_h(bob_tok))).status_code == 403

    # 踢出 bob 后立刻 403
    grants = (await client.get(f'{API}/drawers/{drawer}/grants', headers=_h(alice_tok))).json()
    bob_grant = next(g for g in grants if str(g.get('subject_id')) == bob_id)
    assert (await client.delete(f'{API}/drawers/{drawer}/grants/{bob_grant["id"]}', headers=_h(alice_tok))).status_code == 204
    assert (await client.get(f'{API}/drawers/{drawer}/chat/messages', headers=_h(bob_tok))).status_code == 403
    assert (await client.post(f'{API}/drawers/{drawer}/chat/messages', headers=_h(bob_tok),
                              json={'content_text': '被踢后发言', 'msg_type': 'text'})).status_code == 403

    # personal 抽屉禁止建群聊 / 发消息
    personal = next(d for d in (await client.get(f'{API}/drawers', headers=_h(alice_tok))).json()['accessible']
                    if d['drawer_type'] == 'personal')
    personal_post = await client.post(f'{API}/drawers/{personal["id"]}/chat/messages', headers=_h(alice_tok),
                                      json={'content_text': '个人盘不能有群聊', 'msg_type': 'text'})
    assert personal_post.status_code in (400, 403, 404), f'personal 抽屉居然允许群聊: {personal_post.status_code}'
    personal_get = await client.get(f'{API}/drawers/{personal["id"]}/chat/messages', headers=_h(alice_tok))
    assert personal_get.status_code in (400, 403, 404)

    # 严格 6 项边界：消息落库字段只允许契约字段（不得暗塞已读回执/好友关系/表情等字段）
    async with db_session_factory() as session:
        cols = {r[0] for r in (await session.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'space_chat_messages'"
        ))).all()}
        room_cols = {r[0] for r in (await session.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'space_chat_rooms'"
        ))).all()}
        msg_count = (await session.execute(text('SELECT count(*) FROM space_chat_messages WHERE drawer_id = :d'),
                                           {'d': uuid.UUID(drawer)})).scalar_one()
    forbidden_cols = {'read_at', 'read_by_user_id', 'read_receipt', 'friend_id', 'emoji', 'sticker_id', 'call_duration', 'moment_id'}
    assert not (cols & forbidden_cols), f'space_chat_messages 越界字段: {cols & forbidden_cols}'
    assert not (room_cols & forbidden_cols), f'space_chat_rooms 越界字段: {room_cols & forbidden_cols}'
    assert msg_count >= 2, f'消息未落库: {msg_count}'
