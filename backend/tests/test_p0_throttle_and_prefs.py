"""Unit tests for P0 push throttle coalescing, quiet hours, dedup, and Fail-Closed flush checks."""
from __future__ import annotations

import asyncio
import json
import sys
import types
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services import push_throttle_service as pts  # noqa: E402


class _FakeRedis:
    def __init__(self) -> None:
        self.kv: dict[str, tuple[str, int | None]] = {}
        self.lists: dict[str, list[str]] = {}
        self.sets: dict[str, set[str]] = {}

    async def set(self, key: str, value: str, nx: bool = False, ex: int | None = None):
        if nx and key in self.kv:
            return False
        self.kv[key] = (value, ex)
        return True

    async def rpush(self, key: str, value: str):
        self.lists.setdefault(key, []).append(value)
        return len(self.lists[key])

    async def lrange(self, key: str, start: int, end: int):
        items = list(self.lists.get(key, []))
        return items[start:] if end == -1 else items[start : end + 1]

    async def delete(self, key: str):
        self.lists.pop(key, None)
        self.kv.pop(key, None)

    async def sadd(self, key: str, member: str):
        self.sets.setdefault(key, set()).add(member)

    async def srem(self, key: str, member: str):
        self.sets.get(key, set()).discard(member)

    async def smembers(self, key: str):
        return set(self.sets.get(key, set()))

    async def exists(self, key: str):
        return 1 if key in self.kv else 0

    def expire_cooldowns(self):
        for k in [k for k in self.kv if k.startswith('push:cooldown:')]:
            del self.kv[k]


class _FakeDB:
    def __init__(self, scalar_results=None, execute_results=None) -> None:
        self._scalar_results = list(scalar_results or [])
        self._execute_results = list(execute_results or [])
        self.added = []
        self.commits = 0

    async def scalar(self, *_args, **_kwargs):
        return self._scalar_results.pop(0) if self._scalar_results else None

    async def execute(self, *_args, **_kwargs):
        val = self._execute_results.pop(0) if self._execute_results else None
        return types.SimpleNamespace(first=lambda: val)

    def add(self, obj):
        self.added.append(obj)

    async def commit(self):
        self.commits += 1


def _utc(year: int, month: int, day: int, hour: int, minute: int) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


def test_quiet_hours_overnight_shanghai():
    qh = {'enabled': True, 'start': '22:00', 'end': '08:00'}
    # 2026-12-19 15:00 UTC = 23:00 CST (in quiet hours)
    assert pts.is_in_quiet_hours(qh, _utc(2026, 12, 19, 15, 0)) is True
    # 2026-12-19 23:30 UTC = 07:30 CST next day (in quiet hours)
    assert pts.is_in_quiet_hours(qh, _utc(2026, 12, 19, 23, 30)) is True
    # 2026-12-20 01:00 UTC = 09:00 CST (outside quiet hours)
    assert pts.is_in_quiet_hours(qh, _utc(2026, 12, 20, 1, 0)) is False


def test_coalesce_four_events_to_one_digest():
    async def run():
        redis = _FakeRedis()
        tid = uuid.uuid4()
        target = str(uuid.uuid4())
        now = _utc(2026, 12, 20, 2, 0)  # 10:00 CST
        decisions = []
        for i in range(4):
            d = await pts.decide_and_enqueue_push(
                redis,
                tenant_id=tid,
                scope='group',
                target_id=target,
                item={'event_id': f'e{i}', 'event_type': 'drawer.file_published', 'drawer_id': str(uuid.uuid4()), 'summary': f'更新了文件 {i}.md', 'urgency': 'normal'},
                window_minutes=30,
                overflow_policy='coalesce_digest',
                now=now + timedelta(minutes=i),
            )
            decisions.append(d)
        assert decisions == ['buffered', 'buffered', 'buffered', 'buffered']
        buffered = await redis.lrange(pts._buffer_key(tid, 'group', target), 0, -1)
        assert len(buffered) == 4
        text = pts.format_digest_text([json.loads(x) for x in buffered], heading='群知识库变更摘要')
        assert '合并 4 条动态' in text
        assert '更新了文件 0.md' in text and '更新了文件 3.md' in text

    asyncio.run(run())


def test_dedup_urgent_bypass_and_quiet_defer():
    async def run():
        redis = _FakeRedis()
        tid = uuid.uuid4()
        target = str(uuid.uuid4())
        did = str(uuid.uuid4())
        day = _utc(2026, 12, 20, 2, 0)    # 10:00 CST
        night = _utc(2026, 12, 19, 15, 0)  # 23:00 CST
        qh = {'enabled': True, 'start': '22:00', 'end': '08:00'}

        item = {'event_type': 'drawer.file_published', 'drawer_id': did, 'summary': '同样内容', 'urgency': 'normal'}
        assert await pts.decide_and_enqueue_push(redis, tenant_id=tid, scope='group', target_id=target, item=item, window_minutes=30, now=day) == 'buffered'
        assert await pts.decide_and_enqueue_push(redis, tenant_id=tid, scope='group', target_id=target, item=item, window_minutes=30, now=day) == 'suppressed_dedup'

        urgent = {'event_type': 'alert.security', 'drawer_id': did, 'summary': '紧急告警', 'urgency': 'high'}
        assert await pts.decide_and_enqueue_push(redis, tenant_id=tid, scope='group', target_id=target, item=urgent, window_minutes=30, quiet_hours=qh, urgent_bypass=True, now=night) == 'send_now'

        night_normal = {'event_type': 'drawer.file_published', 'drawer_id': did, 'summary': '夜间更新', 'urgency': 'normal'}
        assert await pts.decide_and_enqueue_push(redis, tenant_id=tid, scope='group', target_id=target, item=night_normal, window_minutes=30, quiet_hours=qh, urgent_bypass=True, now=night) == 'deferred_quiet'

    asyncio.run(run())


def test_drop_silent_and_allow_all():
    async def run():
        redis = _FakeRedis()
        tid = uuid.uuid4()
        target = str(uuid.uuid4())
        now = _utc(2026, 12, 20, 2, 0)
        d1 = await pts.decide_and_enqueue_push(redis, tenant_id=tid, scope='group', target_id=target, item={'event_type': 'x', 'summary': 'A'}, window_minutes=30, overflow_policy='drop_silent', now=now)
        d2 = await pts.decide_and_enqueue_push(redis, tenant_id=tid, scope='group', target_id=target, item={'event_type': 'x', 'summary': 'B'}, window_minutes=30, overflow_policy='drop_silent', now=now)
        assert (d1, d2) == ('send_now', 'suppressed_overflow')

        d3 = await pts.decide_and_enqueue_push(redis, tenant_id=tid, scope='group', target_id=target, item={'event_type': 'x', 'summary': 'C'}, window_minutes=30, overflow_policy='allow_all', now=now)
        assert d3 == 'send_now'

    asyncio.run(run())


def test_flush_rechecks_acl_and_drops_revoked_drawer():
    async def run():
        tid = uuid.uuid4()
        uid = uuid.uuid4()
        mid = uuid.uuid4()
        bid = uuid.uuid4()
        did = uuid.uuid4()
        pref = types.SimpleNamespace(forward_to_feishu_dm=True, muted_drawer_ids_json=[], quiet_hours_json=None)
        user = types.SimpleNamespace(id=uid, tenant_id=tid, status='active')
        binding = types.SimpleNamespace(id=bid, primary_broadcaster_mount_id=mid, responder_mount_ids_json=[], external_chat_id='oc_dm_1')
        mount = types.SimpleNamespace(id=mid, tenant_id=tid, status='active', deleted_at=None)
        drawer = types.SimpleNamespace(id=did, tenant_id=tid, status='active', drawer_type='collab')
        denied_access = types.SimpleNamespace(allows=lambda _p: False)

        db = _FakeDB(scalar_results=[pref, user, mount, drawer], execute_results=[(binding, object())])
        with (
            patch.object(pts, 'resolve_drawer_access', AsyncMock(return_value=denied_access)),
            patch.object(pts, 'record_audit', AsyncMock()) as audit_mock,
            patch.object(pts, '_post_feishu_push', AsyncMock()) as push_mock,
        ):
            status_str, detail = await pts.deliver_feishu_dm_items(
                db,
                tenant_id=tid,
                user_id=uid,
                items=[{'event_type': 'drawer.file_published', 'drawer_id': str(did), 'summary': '敏感文档'}],
                coalesced=False,
            )
        assert (status_str, detail) == ('suppressed', 'acl_filtered')
        push_mock.assert_not_awaited()
        audit_mock.assert_awaited_once()

    asyncio.run(run())


def test_deliver_feishu_dm_blocks_opt_out_and_unpaired():
    async def run():
        tid = uuid.uuid4()
        uid = uuid.uuid4()
        db_opt_out = _FakeDB(scalar_results=[types.SimpleNamespace(forward_to_feishu_dm=False)])
        assert await pts.deliver_feishu_dm_items(db_opt_out, tenant_id=tid, user_id=uid, items=[{'summary': 'x'}], coalesced=False) == ('suppressed', 'opt_out')

        pref_on = types.SimpleNamespace(forward_to_feishu_dm=True, muted_drawer_ids_json=[])
        user = types.SimpleNamespace(id=uid, tenant_id=tid, status='active')
        db_unpaired = _FakeDB(scalar_results=[pref_on, user], execute_results=[None])
        assert await pts.deliver_feishu_dm_items(db_unpaired, tenant_id=tid, user_id=uid, items=[{'summary': 'x'}], coalesced=False) == ('suppressed', 'unpaired')

    asyncio.run(run())


def test_deliver_group_never_broadcasts_personal_or_closed_gate():
    async def run():
        tid = uuid.uuid4()
        bid = uuid.uuid4()
        mid = uuid.uuid4()
        did = uuid.uuid4()
        closed_binding = types.SimpleNamespace(id=bid, enabled=True, allow_proactive_broadcast=False)
        db_closed = _FakeDB(scalar_results=[closed_binding])
        assert await pts.deliver_group_items(db_closed, tenant_id=tid, binding_id=bid, items=[{'drawer_id': str(did), 'summary': 'hi'}], coalesced=False) == ('suppressed', 'group_gate_closed')

        open_binding = types.SimpleNamespace(id=bid, enabled=True, allow_proactive_broadcast=True, primary_broadcaster_mount_id=mid, bound_drawer_ids_json=[str(did)], platform='feishu_group', external_chat_id='oc_grp')
        mount = types.SimpleNamespace(id=mid, tenant_id=tid, status='active', deleted_at=None)
        # Drawer query filters Drawer.drawer_type != 'personal', so personal drawer returns None.
        db_personal = _FakeDB(scalar_results=[open_binding, mount, None])
        with patch.object(pts, 'record_audit', AsyncMock()) as audit_mock, patch.object(pts, '_post_feishu_push', AsyncMock()) as push_mock:
            res = await pts.deliver_group_items(db_personal, tenant_id=tid, binding_id=bid, items=[{'drawer_id': str(did), 'summary': '老板私有日记'}], coalesced=False)
        assert res == ('suppressed', 'whitelist_filtered')
        push_mock.assert_not_awaited()
        audit_mock.assert_awaited_once()

    asyncio.run(run())


def test_flush_due_buffers_sends_single_coalesced_digest_after_cooldown():
    async def run():
        redis = _FakeRedis()
        tid = uuid.uuid4()
        bid = uuid.uuid4()
        did = uuid.uuid4()
        now = _utc(2026, 12, 20, 3, 0)
        for i in range(4):
            await pts.decide_and_enqueue_push(
                redis,
                tenant_id=tid,
                scope='group',
                target_id=str(bid),
                item={'event_id': f'ev{i}', 'event_type': 'drawer.file_published', 'drawer_id': str(did), 'summary': f'文档 {i}', 'urgency': 'normal'},
                window_minutes=30,
                now=now,
            )
        binding = types.SimpleNamespace(quiet_hours_json=None)
        db = _FakeDB(scalar_results=[binding])
        with (
            patch.object(pts, 'get_current_tenant_id', return_value=tid),
            patch.object(pts, 'deliver_group_items', AsyncMock(return_value=('delivered', 'sent'))) as deliv_mock,
        ):
            # Before cooldown expires, nothing flushes.
            assert await pts.flush_due_buffers(db, now=now + timedelta(minutes=10), redis_client=redis) == {'delivered': 0, 'suppressed': 0, 'failed': 0}
            deliv_mock.assert_not_awaited()
            # Once cooldown expires, all 4 items flush together as 1 coalesced digest.
            redis.expire_cooldowns()
            stats = await pts.flush_due_buffers(db, now=now + timedelta(minutes=31), redis_client=redis)
        assert stats == {'delivered': 1, 'suppressed': 0, 'failed': 0}
        deliv_mock.assert_awaited_once()
        assert deliv_mock.call_args.kwargs['coalesced'] is True
        assert len(deliv_mock.call_args.kwargs['items']) == 4

    asyncio.run(run())
