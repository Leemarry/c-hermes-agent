"""Non-sensitive shared defaults loader for Hermes channel bridge."""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=2)
def _load_limits() -> dict:
    here = Path(__file__).resolve()
    candidates = [
        here.parent / 'config' / 'platform-defaults.json',
        Path('/opt/bridge/config/platform-defaults.json'),
        *[p / 'config' / 'platform-defaults.json' for p in here.parents],
    ]
    for path in candidates:
        if path.is_file():
            try:
                return dict(json.loads(path.read_text(encoding='utf-8')).get('limits') or {})
            except Exception:
                break
    return {}


def default_limit(key: str, fallback: int) -> int:
    env_val = os.environ.get(f'PLATFORM_LIMIT_{key.upper()}', '').strip()
    if env_val.isdigit():
        return int(env_val)
    spec = _load_limits().get(key)
    if isinstance(spec, dict) and 'default' in spec:
        return int(spec['default'])
    return fallback
