"""Enforce Kernel / business-service / Harness isolation iron laws (R1-R5)."""
from __future__ import annotations

import ast
import re
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.routes import mcp as mcp_route
from app.biz_registry import (
    BizDelegationScopeSpec,
    BizMcpToolSpec,
    BizMenuItem,
    BizModuleDefinition,
    BizPermissionSpec,
    all_biz_delegation_scopes,
    all_biz_mcp_tools,
    all_biz_permissions,
    is_module_enabled_for_tenant,
    register_module_for_testing,
    reset_registry_for_testing,
    validate_biz_module,
    visible_biz_modules_for_user,
)
from app.schemas.steward import StewardMountWrite, get_steward_scope_keys
from app.services import admin_rbac_service, permission_service, steward_service

KERNEL_ROOT = Path(__file__).resolve().parents[1]
APP_ROOT = KERNEL_ROOT / 'app'
ALEMBIC_ROOT = KERNEL_ROOT / 'alembic'

BANNED_EN_RE = re.compile(r'\b(massage|massage_store|therapist|restaurant)\b', re.IGNORECASE)
BANNED_ZH_WORDS = ('按摩', '技师', '门店', '餐饮', '巡店', '报修工单')


def _make_demo_module() -> BizModuleDefinition:
    return BizModuleDefinition(
        id='demo_mod',
        name='示例业务',
        version='0.1.0',
        table_prefix='biz_demo_',
        api_base_url='http://demo-business:8300',
        web_entry_url='http://demo-business:4300',
        menu=(BizMenuItem(key='items', label='台账', icon='list', permission='biz.demo_mod.view'),),
        permissions=(
            BizPermissionSpec(key='biz.demo_mod.view', label='查看示例', desc='查看示例模块', default_roles=('tenant_admin',)),
            BizPermissionSpec(key='biz.demo_mod.manage', label='管理示例', desc='管理示例模块'),
        ),
        delegation_scopes=(
            BizDelegationScopeSpec(scope_key='biz:demo_mod:read', label='读取示例数据', risk='low', default_enabled=False),
        ),
        mcp_tools=(
            BizMcpToolSpec(
                name='demo_mod_lookup',
                description='查询示例记录',
                input_schema={'type': 'object', 'properties': {'code': {'type': 'string'}}},
                required_scopes=('biz:demo_mod:read',),
                required_permission='biz.demo_mod.view',
            ),
        ),
    )


def test_r1_kernel_never_imports_business_services_or_harness():
    """R1: kernel/app/** never imports biz/harness or dynamically imports service code."""
    violations: list[str] = []
    for py_file in sorted(APP_ROOT.rglob('*.py')):
        source = py_file.read_text(encoding='utf-8')
        tree = ast.parse(source, filename=str(py_file))
        rel = py_file.relative_to(KERNEL_ROOT).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split('.')[0] in ('biz', 'harness', 'business_services'):
                        violations.append(f'{rel}:{node.lineno} import {alias.name}')
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ''
                if mod.split('.')[0] in ('biz', 'harness', 'business_services'):
                    violations.append(f'{rel}:{node.lineno} from {mod} import ...')
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr == 'import_module':
                    violations.append(f'{rel}:{node.lineno} dynamic import_module is forbidden')
    assert violations == [], f'R1 violated: {violations}'


def test_r2_kernel_contains_no_vertical_business_words():
    """R2: kernel/app/** contains zero vertical industry words."""
    violations: list[str] = []
    for py_file in sorted(APP_ROOT.rglob('*.py')):
        source = py_file.read_text(encoding='utf-8')
        rel = py_file.relative_to(KERNEL_ROOT).as_posix()
        for match in BANNED_EN_RE.finditer(source):
            violations.append(f'{rel}: matched {match.group(0)!r}')
        for word in BANNED_ZH_WORDS:
            if word in source:
                violations.append(f'{rel}: matched {word!r}')
    assert violations == [], f'R2 violated: {violations}'


def test_r3_registry_is_metadata_only_and_tenant_gated():
    """R3: registry only reads declarative metadata; default tenant is gated off (Fail-Closed)."""
    tenant_disabled = SimpleNamespace(status='active', settings_json={})
    tenant_enabled = SimpleNamespace(status='active', settings_json={'enabled_biz': ['demo_mod']})
    tenant_inactive = SimpleNamespace(status='suspended', settings_json={'enabled_biz': ['demo_mod']})
    try:
        register_module_for_testing(_make_demo_module())
        assert is_module_enabled_for_tenant(tenant_disabled, 'demo_mod') is False
        assert is_module_enabled_for_tenant(tenant_inactive, 'demo_mod') is False
        assert is_module_enabled_for_tenant(tenant_enabled, 'demo_mod') is True
        assert all_biz_permissions(tenant_disabled) == []
        assert all_biz_delegation_scopes(tenant_disabled) == []
        assert len(all_biz_permissions(tenant_enabled)) == 2
        assert all_biz_mcp_tools()  # metadata available for gateway schema generation
    finally:
        reset_registry_for_testing()


def test_r4_kernel_alembic_has_no_biz_tables_and_contract_enforces_fail_closed():
    """R4: Kernel alembic has zero biz_ references; manifest contract enforces prefixes and Fail-Closed."""
    alembic_hits: list[str] = []
    for f in sorted(ALEMBIC_ROOT.rglob('*')):
        if f.is_file() and f.suffix in ('.py', '.sql'):
            text = f.read_text(encoding='utf-8')
            if 'biz_' in text or 'alembic_version_biz_' in text:
                alembic_hits.append(f.relative_to(KERNEL_ROOT).as_posix())
    assert alembic_hits == [], f'R4 violated in kernel alembic: {alembic_hits}'

    bad_prefix = BizModuleDefinition(id='demo_mod', name='示例', version='1', table_prefix='plain_')
    with pytest.raises(ValueError, match='must match biz_'):
        validate_biz_module(bad_prefix)

    bad_scope = BizModuleDefinition(
        id='demo_mod', name='示例', version='0.1.0', table_prefix='biz_demo_',
        delegation_scopes=(BizDelegationScopeSpec(scope_key='biz:demo_mod:read', label='读', default_enabled=True),),
    )
    with pytest.raises(ValueError, match='default_enabled=False'):
        validate_biz_module(bad_scope)

    bad_tool = BizModuleDefinition(
        id='demo_mod', name='示例', version='0.1.0', table_prefix='biz_demo_',
        mcp_tools=(BizMcpToolSpec(name='demo_unsafe', description='x', input_schema={}, required_scopes=()),),
    )
    with pytest.raises(ValueError, match='required_scopes'):
        validate_biz_module(bad_tool)

    validate_biz_module(_make_demo_module())


def test_registry_metadata_merges_into_rbac_delegation_steward_and_mcp_catalog():
    """Registry metadata (not imported code) feeds RBAC, delegation scopes, Steward scopes and MCP catalog."""
    try:
        register_module_for_testing(_make_demo_module())
        assert 'biz.demo_mod.view' in admin_rbac_service.get_permission_keys()
        assert admin_rbac_service._validate_delegatable(['biz.demo_mod.view']) == ['biz.demo_mod.view']
        with pytest.raises(HTTPException) as exc:
            admin_rbac_service._validate_delegatable(['biz.demo_mod.view', 'admin.models.manage'])
        assert exc.value.status_code == 403

        scopes = {s['scope_key']: s for s in permission_service.get_agent_capability_scopes()}
        assert 'biz:demo_mod:read' in scopes and scopes['biz:demo_mod:read']['default_enabled'] is False
        assert 'biz:demo_mod:read' in get_steward_scope_keys()
        mount_write = StewardMountWrite(
            name='demo-bot', mount_scope='org_group', runtime_type='hermes',
            persona_id=uuid.uuid4(), service_agent_token_id=uuid.uuid4(),
            allowed_scopes_json=['kb:search', 'biz:demo_mod:read'],
        )
        assert 'biz:demo_mod:read' in mount_write.allowed_scopes_json
        with pytest.raises(ValueError):
            StewardMountWrite(
                name='demo-bot', mount_scope='org_group', runtime_type='hermes',
                persona_id=uuid.uuid4(), service_agent_token_id=uuid.uuid4(),
                allowed_scopes_json=['biz:unknown:read'],
            )

        assert 'demo_mod_lookup' in {t['name'] for t in mcp_route.get_mcp_tools()}
        assert steward_service.get_tool_scopes()['demo_mod_lookup'] == ('biz:demo_mod:read',)

        tenant_enabled = SimpleNamespace(status='active', settings_json={'enabled_biz': ['demo_mod']})
        vis = visible_biz_modules_for_user(tenant_enabled, {'biz.demo_mod.view'})
        assert len(vis) == 1 and vis[0]['id'] == 'demo_mod'
        assert vis[0]['api_base_url'] == 'http://demo-business:8300'
        assert vis[0]['web_entry_url'] == 'http://demo-business:4300'
    finally:
        reset_registry_for_testing()


async def test_mcp_biz_tool_dispatch_enforces_tenant_rbac_delegation_and_never_calls_local_handler(monkeypatch):
    """Kernel MCP gateway keeps tenant -> RBAC -> Web delegation -> audit, then forwards (503 in this build)."""
    audits: list[dict] = []

    class _FakeDb:
        def __init__(self, tenant):
            self.tenant = tenant
            self.committed = 0

        async def scalar(self, stmt):
            return self.tenant

        async def commit(self):
            self.committed += 1

    user_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    token_id = uuid.uuid4()
    grant_id = uuid.uuid4()
    principal = SimpleNamespace(
        user=SimpleNamespace(id=user_id, tenant_id=tenant_id, global_role='employee'),
        tenant_id=tenant_id, auth_mode='agent_mcp',
        agent_token=SimpleNamespace(id=token_id), ip_address='127.0.0.1',
    )

    async def fake_record_audit(db, **kwargs):
        audits.append(kwargs)

    monkeypatch.setattr(mcp_route, 'record_audit', fake_record_audit)
    try:
        register_module_for_testing(_make_demo_module())
        db_off = _FakeDb(SimpleNamespace(status='active', settings_json={}))
        with pytest.raises(HTTPException) as exc_404:
            await mcp_route._dispatch_biz_mcp_tool('demo_mod_lookup', {'code': 'A1'}, principal, db_off)
        assert exc_404.value.status_code == 404

        db_on = _FakeDb(SimpleNamespace(status='active', settings_json={'enabled_biz': ['demo_mod']}))

        async def no_perms(db, user):
            return []

        monkeypatch.setattr(mcp_route, 'resolve_user_permissions', no_perms)
        with pytest.raises(HTTPException) as exc_perm:
            await mcp_route._dispatch_biz_mcp_tool('demo_mod_lookup', {'code': 'A1'}, principal, db_on)
        assert exc_perm.value.status_code == 403

        async def has_perms(db, user):
            return ['biz.demo_mod.view']

        async def deny_delegation(*args, **kwargs):
            raise HTTPException(status_code=403, detail='AI 授权未开放')

        monkeypatch.setattr(mcp_route, 'resolve_user_permissions', has_perms)
        monkeypatch.setattr(mcp_route, 'require_agent_delegation', deny_delegation)
        with pytest.raises(HTTPException) as exc_del:
            await mcp_route._dispatch_biz_mcp_tool('demo_mod_lookup', {'code': 'A1'}, principal, db_on)
        assert exc_del.value.status_code == 403
        assert db_on.committed == 0

        async def allow_delegation(*args, **kwargs):
            assert kwargs['scope_key'] == 'biz:demo_mod:read'
            return SimpleNamespace(id=grant_id)

        monkeypatch.setattr(mcp_route, 'require_agent_delegation', allow_delegation)
        with pytest.raises(HTTPException) as exc_fwd:
            await mcp_route._dispatch_biz_mcp_tool('demo_mod_lookup', {'code': 'A1'}, principal, db_on)
        assert exc_fwd.value.status_code == 503
        assert db_on.committed == 1
        assert len(audits) == 1
        assert audits[0]['action'] == 'mcp.biz.demo_mod.demo_mod_lookup'
        assert audits[0]['actor_user_id'] == user_id
        assert audits[0]['agent_token_id'] == token_id
        assert audits[0]['delegation_grant_id'] == grant_id
    finally:
        reset_registry_for_testing()


def test_r5_kernel_has_no_vendor_llm_sdk_and_uses_http_harness_bridge():
    """R5: kernel/app/** never imports vendor LLM/agent SDKs; Harness delegation is HTTP-only."""
    banned_sdks = {'openai', 'anthropic', 'langgraph', 'langchain', 'langchain_core', 'google', 'litellm'}
    violations: list[str] = []
    for py_file in sorted(APP_ROOT.rglob('*.py')):
        source = py_file.read_text(encoding='utf-8')
        tree = ast.parse(source, filename=str(py_file))
        rel = py_file.relative_to(KERNEL_ROOT).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split('.')[0] in banned_sdks:
                        violations.append(f'{rel}:{node.lineno} import {alias.name}')
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ''
                if mod.split('.')[0] in banned_sdks:
                    violations.append(f'{rel}:{node.lineno} from {mod} import ...')
    assert violations == [], f'R5 violated: {violations}'

    bridge_path = APP_ROOT / 'services' / 'harness_bridge.py'
    assert bridge_path.exists(), 'harness_bridge.py must exist for HTTP-only delegation'
    bridge_src = bridge_path.read_text(encoding='utf-8')
    assert '/api/harness/internal/llm/complete' in bridge_src
    assert 'X-Service-Token' in bridge_src


def test_r6_kernel_boots_independently_without_harness_or_business_modules():
    """R6: Kernel FastAPI app mounts cleanly with zero harness or business_services modules loaded."""
    from app.main import app as kernel_app

    openapi_paths = set(kernel_app.openapi().get('paths', {}).keys())
    assert '/healthz' in openapi_paths
    assert '/api/v1/drawers' in openapi_paths
    assert '/api/v1/internal/harness/search' in openapi_paths
    assert '/api/v1/harness-registry' in openapi_paths
    leaked = [
        name for name in sys.modules
        if name == 'harness' or name.startswith('harness.') or name.startswith('business_services')
    ]
    assert leaked == [], f'R6 violated — cross-layer modules imported: {leaked}'


def test_r7_legacy_p1_transition_files_removed_and_sandbox_decoupled():
    """R7: The 4 legacy P1 transition files are deleted; Kernel owns zero sandbox/state-store classes."""
    legacy_files = (
        'ask_ai_service.py',
        'steward_runtime_service.py',
        'assistant_jobs.py',
        'runtime_layers.py',
    )
    still_present = [f for f in legacy_files if (APP_ROOT / 'services' / f).exists()]
    assert still_present == [], f'R7 violated — legacy P1 files still present: {still_present}'

    banned_mod_names = {'ask_ai_service', 'steward_runtime_service', 'assistant_jobs', 'runtime_layers'}
    banned_sandbox_symbols = {'BwrapSandboxRunner', 'LocalDirStateStore', 'S3MinioStateStoreImpl'}
    violations: list[str] = []
    for py_file in sorted(APP_ROOT.rglob('*.py')):
        source = py_file.read_text(encoding='utf-8')
        tree = ast.parse(source, filename=str(py_file))
        rel = py_file.relative_to(KERNEL_ROOT).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name in banned_sandbox_symbols:
                violations.append(f'{rel}:{node.lineno} defines sandbox/state class {node.name}')
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ''
                if mod.startswith('app.services.') and mod.split('.')[-1] in banned_mod_names:
                    violations.append(f'{rel}:{node.lineno} imports legacy {mod}')
                if mod == 'app.services':
                    for alias in node.names:
                        if alias.name in banned_mod_names:
                            violations.append(f'{rel}:{node.lineno} imports legacy app.services.{alias.name}')
                for alias in node.names:
                    if alias.name in banned_sandbox_symbols:
                        violations.append(f'{rel}:{node.lineno} imports sandbox/state symbol {alias.name}')

    assert violations == [], f'R7 violated: {violations}'
    bridge_src = (APP_ROOT / 'services' / 'harness_bridge.py').read_text(encoding='utf-8')
    assert '/api/harness/internal/llm/raw-proxy' in bridge_src


async def test_r7_model_gateway_delegates_raw_proxy_to_harness_when_enabled(monkeypatch):
    """When KERNEL_DELEGATE_LLM_TO_HARNESS is enabled, model_gateway_service routes raw LLM calls via Harness."""
    from app.services import model_gateway_service

    captured: dict = {}

    async def fake_delegate(**kwargs):
        captured.update(kwargs)
        return {'choices': [{'message': {'role': 'assistant', 'content': 'via-harness'}}]}, None

    monkeypatch.setattr(model_gateway_service, 'should_delegate_to_harness', lambda: True)
    monkeypatch.setattr(model_gateway_service, 'delegate_raw_upstream_proxy', fake_delegate)

    cfg = model_gateway_service.RuntimeModelConfig(
        base_url='https://example.invalid/v1',
        api_key='sk-fake',
        model_id='demo-model',
        api_protocol='openai_chat',
        is_local_private=False,
    )
    data = await model_gateway_service._post_upstream(cfg, {'model': 'demo-model', 'messages': []})
    assert data['choices'][0]['message']['content'] == 'via-harness'
    assert captured['base_url'] == 'https://example.invalid/v1'
    assert captured['api_protocol'] == 'openai_chat'
