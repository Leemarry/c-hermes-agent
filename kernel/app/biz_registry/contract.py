"""Declarative business module metadata contract shared by Kernel registry consumers."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

MODULE_ID_RE = re.compile(r'^[a-z][a-z0-9_]{1,31}$')
TABLE_PREFIX_RE = re.compile(r'^biz_[a-z][a-z0-9_]*_$')
MENU_KEY_RE = re.compile(r'^[a-z][a-z0-9_-]{0,47}$')
ALLOWED_MENU_ICONS = frozenset({
    'box', 'chart', 'clipboard', 'cpu', 'file', 'grid', 'layers', 'list', 'shield', 'users', 'wrench',
})


@dataclass(frozen=True)
class BizMenuItem:
    key: str
    label: str
    icon: str
    permission: str


@dataclass(frozen=True)
class BizPermissionSpec:
    key: str
    label: str
    desc: str
    default_roles: tuple[str, ...] = ()


@dataclass(frozen=True)
class BizDelegationScopeSpec:
    scope_key: str
    label: str
    risk: Literal['low', 'medium', 'high', 'critical'] = 'medium'
    default_enabled: bool = False


@dataclass(frozen=True)
class BizMcpToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any] = field(default_factory=dict)
    required_scopes: tuple[str, ...] = ()
    required_permission: str | None = None
    allow_in_group: bool = False


@dataclass(frozen=True)
class BizChatAgentSpec:
    id: str
    name: str
    description: str
    prompt_path: Path | None
    required_permission: str
    tool_names: tuple[str, ...] = ()


@dataclass(frozen=True)
class BizModuleDefinition:
    """Declarative service descriptor stored in Kernel's registry (no code references)."""

    id: str
    name: str
    version: str
    table_prefix: str
    api_base_url: str = ''
    web_entry_url: str = ''
    menu: tuple[BizMenuItem, ...] = ()
    permissions: tuple[BizPermissionSpec, ...] = ()
    delegation_scopes: tuple[BizDelegationScopeSpec, ...] = ()
    mcp_tools: tuple[BizMcpToolSpec, ...] = ()
    chat_agent: BizChatAgentSpec | None = None
    events_subscribed: tuple[str, ...] = ()
    agent_assets: dict[str, Any] = field(default_factory=dict)


def validate_biz_module(module: BizModuleDefinition) -> None:
    """Enforce declarative isolation and Fail-Closed invariants on registry metadata."""
    if not isinstance(module, BizModuleDefinition):
        raise TypeError('Business module must be a BizModuleDefinition')
    if not MODULE_ID_RE.match(module.id):
        raise ValueError(f'Invalid business module id: {module.id!r}')
    if not TABLE_PREFIX_RE.match(module.table_prefix):
        raise ValueError(f'Business module table_prefix must match biz_<short>_: {module.table_prefix!r}')
    if not module.name.strip():
        raise ValueError(f'Business module {module.id} must have a non-empty display name')

    perm_prefix = f'biz.{module.id}.'
    perm_keys: set[str] = set()
    for perm in module.permissions:
        if not perm.key.startswith(perm_prefix):
            raise ValueError(f'Permission key {perm.key!r} must start with {perm_prefix!r}')
        if perm.key in perm_keys:
            raise ValueError(f'Duplicate permission key {perm.key!r} in module {module.id}')
        perm_keys.add(perm.key)

    menu_keys: set[str] = set()
    for item in module.menu:
        if not MENU_KEY_RE.match(item.key):
            raise ValueError(f'Invalid menu key {item.key!r} in module {module.id}')
        if item.icon not in ALLOWED_MENU_ICONS:
            raise ValueError(f'Unsupported menu icon {item.icon!r} in module {module.id}')
        if item.permission not in perm_keys:
            raise ValueError(f'Menu item {item.key!r} references undeclared permission {item.permission!r}')
        if item.key in menu_keys:
            raise ValueError(f'Duplicate menu key {item.key!r} in module {module.id}')
        menu_keys.add(item.key)

    scope_prefix = f'biz:{module.id}:'
    scope_keys: set[str] = set()
    for scope in module.delegation_scopes:
        if not scope.scope_key.startswith(scope_prefix):
            raise ValueError(f'Delegation scope {scope.scope_key!r} must start with {scope_prefix!r}')
        if scope.default_enabled is not False:
            raise ValueError(f'Delegation scope {scope.scope_key!r} must default_enabled=False (Fail-Closed)')
        if scope.scope_key in scope_keys:
            raise ValueError(f'Duplicate delegation scope {scope.scope_key!r} in module {module.id}')
        scope_keys.add(scope.scope_key)

    tool_names: set[str] = set()
    for tool in module.mcp_tools:
        if not tool.name or not tool.required_scopes:
            raise ValueError(f'MCP tool {tool.name!r} in module {module.id} must declare required_scopes')
        for req_scope in tool.required_scopes:
            if req_scope not in scope_keys:
                raise ValueError(f'MCP tool {tool.name!r} requires undeclared scope {req_scope!r}')
        if tool.name in tool_names:
            raise ValueError(f'Duplicate MCP tool {tool.name!r} in module {module.id}')
        tool_names.add(tool.name)

    if module.chat_agent is not None:
        for tool_name in module.chat_agent.tool_names:
            if tool_name not in tool_names:
                raise ValueError(f'Chat agent {module.chat_agent.id!r} references undeclared tool {tool_name!r}')
        if module.chat_agent.required_permission not in perm_keys:
            raise ValueError(f'Chat agent {module.chat_agent.id!r} references undeclared permission')
