"""Metadata-only registry loader for external business services.

Kernel NEVER imports business code. It only reads declarative `module.yaml` files
(or receives registry reports) and applies tenant gating.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.biz_registry.contract import (
    BizChatAgentSpec,
    BizDelegationScopeSpec,
    BizMcpToolSpec,
    BizMenuItem,
    BizModuleDefinition,
    BizPermissionSpec,
    validate_biz_module,
)
from app.core.config import get_settings

logger = logging.getLogger(__name__)

_DISK_MODULES: dict[str, BizModuleDefinition] = {}
_DB_MODULES: dict[str, BizModuleDefinition] = {}
_REGISTERED: dict[str, BizModuleDefinition] = {}
_MANUAL_MODULES: dict[str, BizModuleDefinition] = {}
_REGISTRY_SIGNATURE: tuple[tuple[str, float], ...] | None = None


def parse_enabled_biz(raw: str) -> tuple[str, ...]:
    return tuple(sorted({item.strip() for item in (raw or '').split(',') if item.strip()}))


def _services_root() -> Path:
    override = os.environ.get('CP_BIZ_SERVICES_DIR')
    if override:
        return Path(override)
    # kernel/app/biz_registry/loader.py -> repository root -> business-services
    return Path(__file__).resolve().parents[3] / 'business-services'


def _module_yaml_files() -> list[Path]:
    root = _services_root()
    if not root.is_dir():
        return []
    files = [p / 'module.yaml' for p in sorted(root.iterdir()) if p.is_dir() and not p.name.startswith('_')]
    return [path for path in files if path.is_file()]


def manifest_dict_to_definition(
    data: dict[str, Any], *, fallback_id: str, base_dir: Path | None = None,
) -> BizModuleDefinition:
    perms = tuple(
        BizPermissionSpec(
            key=str(p['key']), label=str(p.get('label') or p['key']),
            desc=str(p.get('desc') or ''),
            default_roles=tuple(p.get('default_roles') or ()),
        )
        for p in (data.get('permissions') or [])
    )
    menu = tuple(
        BizMenuItem(
            key=str(m['key']), label=str(m.get('label') or m['key']),
            icon=str(m.get('icon') or 'grid'), permission=str(m['permission']),
        )
        for m in (data.get('menu') or [])
    )
    scopes = tuple(
        BizDelegationScopeSpec(
            scope_key=str(s['scope_key']), label=str(s.get('label') or s['scope_key']),
            risk=str(s.get('risk') or 'medium'),
            default_enabled=bool(s.get('default_enabled', False)),
        )
        for s in (data.get('delegation_scopes') or [])
    )
    tools = tuple(
        BizMcpToolSpec(
            name=str(t['name']), description=str(t.get('description') or ''),
            input_schema=dict(t.get('input_schema') or {}),
            required_scopes=tuple(t.get('required_scopes') or ()),
            required_permission=t.get('required_permission'),
            allow_in_group=bool(t.get('allow_in_group', False)),
        )
        for t in (data.get('mcp_tools') or [])
    )
    agent_raw = data.get('chat_agent')
    chat_agent = None
    if isinstance(agent_raw, dict) and agent_raw.get('required_permission'):
        prompt_path = None
        if base_dir is not None:
            prompt_value = agent_raw.get('prompt_path') or 'agent/prompt.md'
            prompt_rel = Path(str(prompt_value))
            resolved = (base_dir / prompt_rel).resolve() if not prompt_rel.is_absolute() else prompt_rel
            prompt_path = resolved if resolved.exists() else None
        chat_agent = BizChatAgentSpec(
            id=str(agent_raw.get('id') or 'ops'),
            name=str(agent_raw.get('name') or data.get('name') or ''),
            description=str(agent_raw.get('description') or ''),
            prompt_path=prompt_path,
            required_permission=str(agent_raw['required_permission']),
            tool_names=tuple(agent_raw.get('tool_names') or ()),
        )
    mod = BizModuleDefinition(
        id=str(data.get('id') or fallback_id),
        name=str(data.get('name') or fallback_id),
        version=str(data.get('version') or '0.1.0'),
        table_prefix=str(data.get('table_prefix') or ''),
        api_base_url=str(data.get('api_base_url') or ''),
        web_entry_url=str(data.get('web_entry_url') or ''),
        menu=menu, permissions=perms, delegation_scopes=scopes, mcp_tools=tools,
        chat_agent=chat_agent,
        events_subscribed=tuple(data.get('events_subscribed') or ()),
        agent_assets=dict(data.get('agent_assets') or {}),
    )
    validate_biz_module(mod)
    return mod


def _manifest_to_definition(path: Path) -> BizModuleDefinition:
    data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    return manifest_dict_to_definition(data, fallback_id=path.parent.name, base_dir=path.parent)


def _rebuild_registered() -> None:
    _REGISTERED.clear()
    _REGISTERED.update(_DISK_MODULES)
    _REGISTERED.update(_DB_MODULES)
    _REGISTERED.update(_MANUAL_MODULES)


def refresh_registry(force: bool = False) -> tuple[BizModuleDefinition, ...]:
    """Reload declarative metadata when manifest files change."""
    global _REGISTRY_SIGNATURE
    files = _module_yaml_files()
    signature = tuple((str(p), p.stat().st_mtime) for p in files)
    if not force and signature == _REGISTRY_SIGNATURE:
        return tuple(_REGISTERED.values())
    registered: dict[str, BizModuleDefinition] = {}
    seen_tools: set[str] = set()
    for path in files:
        mod = _manifest_to_definition(path)
        for tool in mod.mcp_tools:
            if tool.name in seen_tools:
                raise ValueError(f'Duplicate business MCP tool name across services: {tool.name!r}')
            seen_tools.add(tool.name)
        registered[mod.id] = mod
    _DISK_MODULES.clear()
    _DISK_MODULES.update(registered)
    _rebuild_registered()
    _REGISTRY_SIGNATURE = signature
    return tuple(_REGISTERED.values())


async def refresh_registry_from_db(db: AsyncSession) -> tuple[BizModuleDefinition, ...]:
    """Merge active RegisteredService DB rows into the metadata registry (fail-closed on bad rows)."""
    from app.models.registry import RegisteredService

    refresh_registry()
    rows = (await db.scalars(select(RegisteredService).where(RegisteredService.status == 'active'))).all()
    loaded: dict[str, BizModuleDefinition] = {}
    for row in rows:
        payload = dict(row.manifest_json) if isinstance(row.manifest_json, dict) else {}
        payload['id'] = row.service_id
        payload['name'] = row.name or payload.get('name') or row.service_id
        payload['version'] = row.version or payload.get('version') or '0.1.0'
        payload['api_base_url'] = row.api_base_url or payload.get('api_base_url') or ''
        payload['web_entry_url'] = row.web_entry_url or payload.get('web_entry_url') or ''
        try:
            loaded[row.service_id] = manifest_dict_to_definition(payload, fallback_id=row.service_id)
        except Exception as exc:
            logger.warning('Skipping invalid registered_services row %s: %s', row.service_id, exc)
    _DB_MODULES.clear()
    _DB_MODULES.update(loaded)
    _rebuild_registered()
    return tuple(_REGISTERED.values())


def upsert_db_module_cache(module: BizModuleDefinition) -> None:
    validate_biz_module(module)
    _DB_MODULES[module.id] = module
    _rebuild_registered()


def list_registry_admin_view(tenant: Any) -> list[dict[str, Any]]:
    """Return every known registered module and whether it is enabled for the given tenant."""
    refresh_registry()
    items: list[dict[str, Any]] = []
    for mod in sorted(_REGISTERED.values(), key=lambda m: m.id):
        in_db = mod.id in _DB_MODULES
        in_disk = mod.id in _DISK_MODULES
        source = 'db+disk' if (in_db and in_disk) else ('db' if in_db else ('disk' if in_disk else 'test'))
        items.append({
            'id': mod.id,
            'name': mod.name,
            'version': mod.version,
            'api_base_url': mod.api_base_url,
            'web_entry_url': mod.web_entry_url,
            'source': source,
            'menu_count': len(mod.menu),
            'permission_count': len(mod.permissions),
            'enabled': is_module_enabled_for_tenant(tenant, mod.id),
        })
    return items


def load_registered_modules() -> tuple[BizModuleDefinition, ...]:
    return refresh_registry()


def load_enabled_modules() -> tuple[BizModuleDefinition, ...]:
    """Compatibility name: returns metadata descriptors only (no code is imported)."""
    return refresh_registry()


def register_module_for_testing(module: BizModuleDefinition) -> None:
    validate_biz_module(module)
    _MANUAL_MODULES[module.id] = module
    _REGISTERED[module.id] = module


def reset_registry_for_testing() -> None:
    global _REGISTRY_SIGNATURE
    _DISK_MODULES.clear()
    _DB_MODULES.clear()
    _REGISTERED.clear()
    _MANUAL_MODULES.clear()
    _REGISTRY_SIGNATURE = None


def get_loaded_modules() -> tuple[BizModuleDefinition, ...]:
    return refresh_registry()


def get_loaded_module(module_id: str) -> BizModuleDefinition | None:
    for mod in refresh_registry():
        if mod.id == module_id:
            return mod
    return None


def is_module_enabled_for_tenant(tenant: Any, module_id: str) -> bool:
    if get_loaded_module(module_id) is None or tenant is None or getattr(tenant, 'status', None) != 'active':
        return False
    settings_json = tenant.settings_json if isinstance(getattr(tenant, 'settings_json', None), dict) else {}
    if 'enabled_biz' in settings_json:
        raw = settings_json.get('enabled_biz')
        return isinstance(raw, list) and module_id in raw
    explicit = parse_enabled_biz(get_settings().enabled_biz)
    if explicit:
        return module_id in explicit
    return bool(get_settings().biz_default_enabled_for_tenants)


def all_biz_permissions(tenant: Any = None) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for mod in get_loaded_modules():
        if tenant is not None and not is_module_enabled_for_tenant(tenant, mod.id):
            continue
        for perm in mod.permissions:
            items.append({
                'key': perm.key, 'label': perm.label, 'desc': perm.desc,
                'group': f'biz:{mod.id}', 'redline_locked': False, 'super_admin_only': False,
                'default_roles': perm.default_roles,
            })
    return items


def all_biz_delegation_scopes(tenant: Any = None) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for mod in get_loaded_modules():
        if tenant is not None and not is_module_enabled_for_tenant(tenant, mod.id):
            continue
        for scope in mod.delegation_scopes:
            items.append({
                'scope_key': scope.scope_key, 'label': scope.label, 'risk': scope.risk,
                'default_enabled': False, 'biz_module_id': mod.id,
            })
    return items


def all_biz_delegation_scope_keys() -> set[str]:
    return {s.scope_key for mod in get_loaded_modules() for s in mod.delegation_scopes}


def all_biz_mcp_tools() -> list[tuple[BizModuleDefinition, BizMcpToolSpec]]:
    return [(mod, spec) for mod in get_loaded_modules() for spec in mod.mcp_tools]


def all_biz_mcp_tool_names() -> set[str]:
    return {spec.name for _, spec in all_biz_mcp_tools()}


def get_biz_mcp_tool(name: str) -> tuple[BizModuleDefinition, BizMcpToolSpec] | None:
    for mod, spec in all_biz_mcp_tools():
        if spec.name == name:
            return mod, spec
    return None


def all_biz_chat_agents() -> list[tuple[BizModuleDefinition, BizChatAgentSpec]]:
    return [(mod, mod.chat_agent) for mod in get_loaded_modules() if mod.chat_agent is not None]


def visible_biz_modules_for_user(
    tenant: Any, user_permissions: set[str], *, is_super_admin: bool = False,
) -> list[dict[str, Any]]:
    """Menu metadata for enabled services authorized for this user (no code import)."""
    visible: list[dict[str, Any]] = []
    for mod in get_loaded_modules():
        if not is_module_enabled_for_tenant(tenant, mod.id):
            continue
        menu = [
            {'key': m.key, 'label': m.label, 'icon': m.icon, 'permission': m.permission}
            for m in mod.menu
            if is_super_admin or m.permission in user_permissions
        ]
        if menu:
            visible.append({
                'id': mod.id, 'name': mod.name, 'version': mod.version,
                'menu': menu, 'api_base_url': mod.api_base_url, 'web_entry_url': mod.web_entry_url,
            })
    return visible
