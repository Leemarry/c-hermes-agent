"""Static contract tests for the standalone massage_store business service (no DB / Kernel)."""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from agent.tools import TOOL_SPECS
from api import schemas, templates
from api.models import BIZ_METADATA

MODULE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = MODULE_ROOT.parents[1]
EXPECTED_TABLES = {
    'biz_massage_store', 'biz_massage_device', 'biz_massage_repair_ticket',
    'biz_massage_inspection', 'biz_massage_therapist',
}


def _manifest():
    return yaml.safe_load((MODULE_ROOT / 'module.yaml').read_text(encoding='utf-8'))


def test_module_contract_and_isolated_metadata():
    manifest = _manifest()
    assert manifest['id'] == 'massage_store'
    assert manifest['name'] == '门店运营'
    assert manifest['table_prefix'] == 'biz_massage_'
    assert manifest['api_base_url'] and manifest['web_entry_url']
    assert set(BIZ_METADATA.tables) == EXPECTED_TABLES
    for table_name, table in BIZ_METADATA.tables.items():
        assert table_name.startswith(manifest['table_prefix'])
        assert 'tenant_id' in table.columns and not table.columns['tenant_id'].nullable
        # No cross-layer FK to Kernel tables (tenants/users/drawers/assets).
        for fk in table.foreign_keys:
            assert fk.column.table.name.startswith('biz_massage_'), f'cross-layer FK: {fk.target_fullname}'
    assert (MODULE_ROOT / 'migrations' / 'env.py').is_file()
    assert (MODULE_ROOT / 'migrations' / 'versions' / '0001_massage_store.py').is_file()
    env_text = (MODULE_ROOT / 'migrations' / 'env.py').read_text(encoding='utf-8')
    assert 'alembic_version_biz_massage_store' in env_text
    assert 'app.biz_host' not in env_text


def test_manifest_matches_mcp_tools_and_chat_agent():
    manifest = _manifest()
    assert len(TOOL_SPECS) == 4
    assert {tool.name for tool in TOOL_SPECS} == {
        'massage_device_lookup', 'massage_ticket_list',
        'massage_ticket_create', 'massage_inspection_summary',
    }
    tools = {tool.name: tool for tool in TOOL_SPECS}
    assert tools['massage_ticket_create'].required_scopes == ('biz:massage_store:write',)
    for read_tool in ('massage_device_lookup', 'massage_ticket_list', 'massage_inspection_summary'):
        assert tools[read_tool].required_scopes == ('biz:massage_store:read',)
    manifest_tools = {t['name']: t for t in manifest['mcp_tools']}
    assert set(manifest_tools) == set(tools)
    for name, tool in tools.items():
        assert tool.description.strip()
        assert tool.input_schema.get('type') == 'object'
        assert tuple(manifest_tools[name]['required_scopes']) == tool.required_scopes
    agent = manifest['chat_agent']
    assert agent['required_permission'] == 'biz.massage_store.staff'
    assert set(agent['tool_names']) == set(tools)
    prompt = (MODULE_ROOT / agent['prompt_path']).read_text(encoding='utf-8')
    assert 'massage_ticket_create' in prompt and '权限' in prompt


def test_permissions_menu_and_delegation_scopes_are_fail_closed():
    manifest = _manifest()
    perm_keys = {p['key'] for p in manifest['permissions']}
    assert perm_keys == {
        'biz.massage_store.admin', 'biz.massage_store.store_manage',
        'biz.massage_store.staff', 'biz.massage_store.repair',
    }
    assert [m['key'] for m in manifest['menu']] == ['devices', 'tickets', 'inspections', 'therapists', 'dashboard']
    for item in manifest['menu']:
        assert item['permission'] in perm_keys
    scopes = {s['scope_key']: s for s in manifest['delegation_scopes']}
    assert set(scopes) == {'biz:massage_store:read', 'biz:massage_store:write'}
    assert all(scope['default_enabled'] is False for scope in scopes.values())
    schema = json.loads((REPO_ROOT / 'contracts' / 'biz-module.schema.json').read_text(encoding='utf-8'))
    assert schema['required'] == ['id', 'name', 'version', 'table_prefix', 'api_base_url', 'web_entry_url']


def test_inspection_templates_and_schema_validation():
    items = templates.get_templates()
    assert [item['kind'] for item in items] == ['open', 'close', 'hygiene', 'device']
    for template in items:
        assert template['label'] and len(template['items']) == 4
        for check in template['items']:
            assert check['key'] and check['label']
    payload = schemas.InspectionCreate.model_validate({
        'store_id': '00000000-0000-0000-0000-000000000001',
        'kind': 'open',
        'items': [{'key': 'door_lock', 'passed': True, 'note': ''}],
    })
    assert payload.kind == 'open'
    try:
        schemas.InspectionCreate.model_validate({
            'store_id': '00000000-0000-0000-0000-000000000001',
            'kind': 'unknown_kind',
            'items': [{'key': 'door_lock', 'passed': True}],
        })
    except Exception:
        pass
    else:
        raise AssertionError('unknown inspection kind should be rejected')


def test_eight_piece_layout_and_frontend_assets_present():
    for required in ('README.md', 'module.yaml', 'compose.yaml', 'Dockerfile'):
        assert (MODULE_ROOT / required).is_file(), required
    for folder in ('api', 'migrations', 'web', 'agent', 'tests'):
        assert (MODULE_ROOT / folder).is_dir(), folder
    expected_web = {
        'index.ts', 'api.ts', 'ui.tsx', 'DevicesPage.tsx', 'TicketsPage.tsx',
        'InspectionsPage.tsx', 'TherapistsPage.tsx', 'DashboardPage.tsx',
    }
    for name in expected_web:
        assert (MODULE_ROOT / 'web' / name).is_file(), name
    index_source = (MODULE_ROOT / 'web' / 'index.ts').read_text(encoding='utf-8')
    for key in ('devices', 'tickets', 'inspections', 'therapists', 'dashboard'):
        assert f'{key}:' in index_source
    assert (MODULE_ROOT / 'agent' / 'skills' / 'store_troubleshooting.md').is_file()


def test_business_service_source_never_imports_kernel_internals():
    forbidden = ('from app.', 'import app.', 'biz_host')
    for folder in ('api', 'agent'):
        for py in (MODULE_ROOT / folder).rglob('*.py'):
            source = py.read_text(encoding='utf-8')
            for token in forbidden:
                assert token not in source, f'{py}: forbidden {token}'
