"""Single-source non-sensitive platform limits loader and tenant override resolver.

All numeric limits default from ``config/platform-defaults.json`` (never secrets)
and can be overridden per-tenant in ``Tenant.settings_json['limits']`` at runtime
without restarting containers.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import HTTPException

_FORBIDDEN_SECRET_TOKENS = ('password', 'secret', 'api_key', 'private_key', 'access_key', 'token')


def _locate_config_file(filename: str) -> Path:
    env_dir = os.environ.get('PLATFORM_CONFIG_DIR', '').strip()
    candidates = []
    if env_dir:
        candidates.append(Path(env_dir) / filename)
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidates.append(parent / 'config' / filename)
    candidates.append(Path('/app/config') / filename)
    for path in candidates:
        if path.is_file():
            return path
    raise FileNotFoundError(f'Configuration file not found: {filename}')


@lru_cache(maxsize=4)
def load_platform_defaults_doc() -> dict[str, Any]:
    path = _locate_config_file('platform-defaults.json')
    raw = json.loads(path.read_text(encoding='utf-8'))
    limits = raw.get('limits')
    if not isinstance(limits, dict) or not limits:
        raise ValueError('config/platform-defaults.json must contain a non-empty "limits" object')
    for key in limits:
        lower = key.lower()
        if any(bad in lower for bad in _FORBIDDEN_SECRET_TOKENS) and key != 'chat_context_window_tokens':
            raise ValueError(f'Sensitive key not allowed in platform-defaults.json: {key}')
    return raw


def limit_specs() -> dict[str, dict[str, Any]]:
    return dict(load_platform_defaults_doc()['limits'])


def default_limit(key: str) -> int:
    spec = limit_specs()[key]
    env_override = os.environ.get(f'PLATFORM_LIMIT_{key.upper()}', '').strip()
    if env_override:
        try:
            val = int(env_override)
            return max(int(spec['min']), min(int(spec['max']), val))
        except ValueError:
            pass
    return int(spec['default'])


def default_limits_map() -> dict[str, int]:
    return {key: default_limit(key) for key in limit_specs()}


def resolve_tenant_limits(settings_json: dict[str, Any] | None) -> dict[str, int]:
    """Resolve effective numeric limits for a tenant (defaults + DB overrides)."""
    specs = limit_specs()
    resolved = default_limits_map()
    settings = settings_json if isinstance(settings_json, dict) else {}
    overrides = settings.get('limits') if isinstance(settings.get('limits'), dict) else {}

    # Back-compat sync for legacy top-level keys stored before unified limits:
    if 'max_assistants_per_user' in settings and 'max_assistants_per_user' not in overrides:
        overrides = {**overrides, 'max_assistants_per_user': settings['max_assistants_per_user']}
    collab_policy = settings.get('collab_project_policy') if isinstance(settings.get('collab_project_policy'), dict) else {}
    if 'default_limit_mb' in collab_policy and 'collab_project_limit_mb' not in overrides:
        overrides = {**overrides, 'collab_project_limit_mb': collab_policy['default_limit_mb']}

    for key, spec in specs.items():
        if not spec.get('tenant_configurable'):
            continue
        raw_val = overrides.get(key)
        if raw_val is None or isinstance(raw_val, bool):
            continue
        try:
            num = int(raw_val)
        except (TypeError, ValueError):
            continue
        lo, hi = int(spec['min']), int(spec['max'])
        resolved[key] = max(lo, min(hi, num))
    return resolved


def get_tenant_limit(settings_json: dict[str, Any] | None, key: str) -> int:
    return resolve_tenant_limits(settings_json)[key]


def build_platform_limits_view(settings_json: dict[str, Any] | None) -> list[dict[str, Any]]:
    specs = limit_specs()
    resolved = resolve_tenant_limits(settings_json)
    settings = settings_json if isinstance(settings_json, dict) else {}
    raw_overrides = settings.get('limits') if isinstance(settings.get('limits'), dict) else {}
    items: list[dict[str, Any]] = []
    for key, spec in specs.items():
        default_val = default_limit(key)
        effective_val = resolved[key]
        is_overridden = bool(spec.get('tenant_configurable')) and (
            key in raw_overrides or effective_val != default_val
        )
        items.append({
            'key': key,
            'label': str(spec['label']),
            'category': str(spec['category']),
            'unit': str(spec['unit']),
            'value': effective_val,
            'default': default_val,
            'min': int(spec['min']),
            'max': int(spec['max']),
            'tenant_configurable': bool(spec.get('tenant_configurable')),
            'source': 'tenant' if is_overridden else 'default',
            'description': str(spec.get('description') or ''),
        })
    return items


def validate_and_merge_tenant_limits(
    settings_json: dict[str, Any] | None,
    updates: dict[str, int | None],
) -> tuple[dict[str, Any], dict[str, int]]:
    """Validate incoming updates against platform-defaults.json bounds and return updated settings_json."""
    specs = limit_specs()
    next_settings = dict(settings_json) if isinstance(settings_json, dict) else {}
    current_limits = dict(next_settings.get('limits')) if isinstance(next_settings.get('limits'), dict) else {}
    changed: dict[str, int] = {}

    for key, value in updates.items():
        if key not in specs:
            raise HTTPException(status_code=422, detail=f'未知配置项：{key}')
        spec = specs[key]
        if not spec.get('tenant_configurable'):
            raise HTTPException(status_code=422, detail=f'运维参数 {spec["label"]}（{key}）请通过部署环境变量调整，不支持页面修改')
        if value is None:
            current_limits.pop(key, None)
            if key == 'max_assistants_per_user':
                next_settings.pop('max_assistants_per_user', None)
            changed[key] = default_limit(key)
            continue
        if isinstance(value, bool) or not isinstance(value, int):
            raise HTTPException(status_code=422, detail=f'{spec["label"]} 必须为整数')
        lo, hi = int(spec['min']), int(spec['max'])
        if value < lo or value > hi:
            raise HTTPException(
                status_code=422,
                detail=f'{spec["label"]} 需在 {lo}–{hi} {spec["unit"]} 之间',
            )
        current_limits[key] = value
        changed[key] = value
        # Keep legacy sibling keys in lockstep so every reader sees the exact same value
        if key == 'max_assistants_per_user':
            next_settings['max_assistants_per_user'] = value
        elif key == 'collab_project_limit_mb':
            policy = dict(next_settings.get('collab_project_policy')) if isinstance(next_settings.get('collab_project_policy'), dict) else {}
            policy['default_limit_mb'] = value
            next_settings['collab_project_policy'] = policy

    next_settings['limits'] = current_limits
    return next_settings, changed


def load_feature_catalog_doc() -> dict[str, Any]:
    path = _locate_config_file('feature-catalog.json')
    return json.loads(path.read_text(encoding='utf-8'))
