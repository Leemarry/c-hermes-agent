"""Unit tests for DB-merged business service registry metadata & tenant gating."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.biz_registry.loader import (
    is_module_enabled_for_tenant,
    list_registry_admin_view,
    manifest_dict_to_definition,
    reset_registry_for_testing,
    upsert_db_module_cache,
    visible_biz_modules_for_user,
)


def _sample_manifest(**overrides):
    data = {
        'id': 'sample_ops',
        'name': '样例业务',
        'version': '1.2.3',
        'table_prefix': 'biz_sample_',
        'api_base_url': 'http://sample-ops:8400',
        'web_entry_url': '/sample/',
        'menu': [{'key': 'home', 'label': '概览', 'icon': 'grid', 'permission': 'biz.sample_ops.staff'}],
        'permissions': [{'key': 'biz.sample_ops.staff', 'label': '员工', 'desc': '基础访问', 'default_roles': []}],
        'delegation_scopes': [{'scope_key': 'biz:sample_ops:read', 'label': '只读', 'risk': 'low', 'default_enabled': False}],
        'mcp_tools': [],
    }
    data.update(overrides)
    return data


def teardown_function():
    reset_registry_for_testing()


def test_manifest_rejects_default_enabled_scope_fail_closed():
    bad = _sample_manifest(
        delegation_scopes=[{'scope_key': 'biz:sample_ops:read', 'label': '只读', 'risk': 'low', 'default_enabled': True}],
    )
    with pytest.raises(ValueError, match='default_enabled=False'):
        manifest_dict_to_definition(bad, fallback_id='sample_ops')


def test_db_module_cache_and_tenant_gating():
    mod = manifest_dict_to_definition(_sample_manifest(), fallback_id='sample_ops')
    upsert_db_module_cache(mod)

    disabled_tenant = SimpleNamespace(status='active', settings_json={'enabled_biz': []})
    enabled_tenant = SimpleNamespace(status='active', settings_json={'enabled_biz': ['sample_ops']})

    assert is_module_enabled_for_tenant(disabled_tenant, 'sample_ops') is False
    assert is_module_enabled_for_tenant(enabled_tenant, 'sample_ops') is True
    assert visible_biz_modules_for_user(disabled_tenant, {'biz.sample_ops.staff'}) == []
    assert [m['id'] for m in visible_biz_modules_for_user(enabled_tenant, {'biz.sample_ops.staff'})] == ['sample_ops']
    assert visible_biz_modules_for_user(enabled_tenant, set()) == []

    admin_view = {item['id']: item for item in list_registry_admin_view(enabled_tenant)}
    assert admin_view['sample_ops']['source'] == 'db'
    assert admin_view['sample_ops']['enabled'] is True
    assert admin_view['sample_ops']['web_entry_url'] == '/sample/'
