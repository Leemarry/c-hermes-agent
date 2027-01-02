"""Harness-side non-sensitive defaults loader reading shared config/platform-defaults.json."""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any


def _locate_defaults_file() -> Path:
    env_dir = os.environ.get('PLATFORM_CONFIG_DIR', '').strip()
    candidates = []
    if env_dir:
        candidates.append(Path(env_dir) / 'platform-defaults.json')
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidates.append(parent / 'config' / 'platform-defaults.json')
    candidates.append(Path('/app/config/platform-defaults.json'))
    for path in candidates:
        if path.is_file():
            return path
    raise FileNotFoundError('config/platform-defaults.json not found')


@lru_cache(maxsize=2)
def load_limits_specs() -> dict[str, dict[str, Any]]:
    raw = json.loads(_locate_defaults_file().read_text(encoding='utf-8'))
    return dict(raw.get('limits') or {})


def default_limit(key: str, fallback: int) -> int:
    try:
        spec = load_limits_specs().get(key)
    except Exception:
        spec = None
    env_val = os.environ.get(f'PLATFORM_LIMIT_{key.upper()}', '').strip()
    if env_val:
        try:
            num = int(env_val)
            if spec:
                return max(int(spec['min']), min(int(spec['max']), num))
            return num
        except ValueError:
            pass
    if spec and 'default' in spec:
        return int(spec['default'])
    return fallback
