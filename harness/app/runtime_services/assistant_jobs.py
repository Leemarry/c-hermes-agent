"""Assistant schedule evaluation and workspace helpers owned by Harness."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.runtime_services.digest import cron_due, validate_cron

STREAM = 'harness:assistant_jobs'


def next_trigger(expr: str, zone_name: str, after: datetime) -> datetime:
    """Compute the next minute-aligned UTC trigger time matching a 5-field cron expression."""
    if not validate_cron(expr):
        raise ValueError(f'Invalid cron expression: {expr}')
    tz = ZoneInfo(zone_name or 'Asia/Shanghai')
    cursor = after.astimezone(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=1)
    for _ in range(60 * 24 * 32):
        if cron_due(expr, cursor, zone=tz):
            return cursor
        cursor += timedelta(minutes=1)
    raise ValueError(f'No trigger found within 32 days for cron: {expr}')
