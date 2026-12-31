"""Kernel-side business service registry.

Reads only declarative `module.yaml` metadata (never imports business service code).
Business services own their database, API, pages, MCP handlers and agent assets.
"""
from app.biz_registry.contract import (
    BizChatAgentSpec,
    BizDelegationScopeSpec,
    BizMcpToolSpec,
    BizMenuItem,
    BizModuleDefinition,
    BizPermissionSpec,
    validate_biz_module,
)
from app.biz_registry.loader import (
    all_biz_chat_agents,
    all_biz_delegation_scope_keys,
    all_biz_delegation_scopes,
    all_biz_mcp_tool_names,
    all_biz_mcp_tools,
    all_biz_permissions,
    get_biz_mcp_tool,
    get_loaded_module,
    get_loaded_modules,
    is_module_enabled_for_tenant,
    load_registered_modules,
    parse_enabled_biz,
    refresh_registry,
    register_module_for_testing,
    reset_registry_for_testing,
    visible_biz_modules_for_user,
)

__all__ = [
    'BizChatAgentSpec', 'BizDelegationScopeSpec', 'BizMcpToolSpec', 'BizMenuItem',
    'BizModuleDefinition', 'BizPermissionSpec', 'validate_biz_module',
    'all_biz_chat_agents', 'all_biz_delegation_scope_keys', 'all_biz_delegation_scopes',
    'all_biz_mcp_tool_names', 'all_biz_mcp_tools', 'all_biz_permissions',
    'get_biz_mcp_tool', 'get_loaded_module', 'get_loaded_modules',
    'is_module_enabled_for_tenant', 'load_registered_modules', 'parse_enabled_biz',
    'refresh_registry', 'register_module_for_testing', 'reset_registry_for_testing',
    'visible_biz_modules_for_user',
]
