"""Cron parser and digest summary formatting owned by Harness."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

SHANGHAI = ZoneInfo('Asia/Shanghai')


def _parse_field(token: str, lo: int, hi: int) -> set[int] | None:
    out: set[int] = set()
    for part in token.split(','):
        part = part.strip()
        if not part:
            return None
        step = 1
        if '/' in part:
            part, step_s = part.split('/', 1)
            if not step_s.isdigit() or int(step_s) <= 0:
                return None
            step = int(step_s)
        if part == '*':
            out.update(range(lo, hi + 1, step))
        elif '-' in part:
            a_s, b_s = part.split('-', 1)
            if not (a_s.isdigit() and b_s.isdigit()):
                return None
            a, b = int(a_s), int(b_s)
            if a < lo or b > hi or a > b:
                return None
            out.update(range(a, b + 1, step))
        elif part.isdigit():
            val = int(part)
            if val < lo or val > hi:
                return None
            out.add(val)
        else:
            return None
    return out or None


def _parse_cron(expr: str) -> list[set[int]] | None:
    fields = expr.strip().split()
    if len(fields) != 5:
        return None
    bounds = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
    parsed: list[set[int]] = []
    for raw, (lo, hi) in zip(fields, bounds):
        vals = _parse_field(raw, lo, hi)
        if vals is None:
            return None
        parsed.append(vals)
    if 7 in parsed[4]:
        parsed[4].add(0)
    return parsed


def validate_cron(expr: str) -> bool:
    return _parse_cron(expr) is not None


def cron_due(expr: str | None, now: datetime, *, zone: ZoneInfo = SHANGHAI) -> bool:
    if not expr:
        return False
    parsed = _parse_cron(expr)
    if parsed is None:
        return False
    local = (now if now.tzinfo else now.replace(tzinfo=timezone.utc)).astimezone(zone)
    dow = (local.weekday() + 1) % 7  # Sunday=0 .. Saturday=6
    return (
        local.minute in parsed[0]
        and local.hour in parsed[1]
        and local.day in parsed[2]
        and local.month in parsed[3]
        and dow in parsed[4]
    )


def format_user_digest(display_name: str, pending_approvals: int, recent_items: list[dict[str, Any]]) -> str:
    header = f'{display_name} 的周期工作摘要：待审批 {pending_approvals} 项，近期更新 {len(recent_items)} 项。'
    if not recent_items:
        return header
    bullets = '\n'.join(f'- {str(it.get("title") or it.get("summary") or "")[:120]}' for it in recent_items[:10])
    return f'{header}\n{bullets}'
