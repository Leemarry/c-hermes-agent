"""Push quiet-hours, fingerprint deduplication and digest formatting owned by Harness."""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

SHANGHAI = ZoneInfo('Asia/Shanghai')


def normalize_quiet_hours(raw: dict[str, Any] | None) -> tuple[int, int] | None:
    if not isinstance(raw, dict) or not raw.get('enabled'):
        return None
    start = str(raw.get('start') or '').strip()
    end = str(raw.get('end') or '').strip()
    if ':' not in start or ':' not in end:
        return None
    try:
        sh, sm = (int(x) for x in start.split(':', 1))
        eh, em = (int(x) for x in end.split(':', 1))
    except ValueError:
        return None
    if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59):
        return None
    return sh * 60 + sm, eh * 60 + em


def is_in_quiet_hours(quiet_hours: dict[str, Any] | None, now: datetime) -> bool:
    window = normalize_quiet_hours(quiet_hours)
    if window is None:
        return False
    local = (now if now.tzinfo else now.replace(tzinfo=timezone.utc)).astimezone(SHANGHAI)
    cur = local.hour * 60 + local.minute
    start_m, end_m = window
    if start_m == end_m:
        return False
    if start_m < end_m:
        return start_m <= cur < end_m
    return cur >= start_m or cur < end_m


def compute_fingerprint(target_key: str, event_type: str, summary: str) -> str:
    raw = f'{target_key}|{event_type}|{summary.strip()[:200]}'
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:32]


def format_digest_text(items: list[dict[str, Any]], *, max_lines: int = 12) -> str:
    if not items:
        return ''
    lines = [f'• {str(item.get("summary") or item.get("title") or "").strip()}' for item in items[:max_lines]]
    if len(items) > max_lines:
        lines.append(f'…其余 {len(items) - max_lines} 条请在工作台查看')
    return '\n'.join(lines)
