import asyncio
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from redis.asyncio import Redis

pytest_plugins = ('test_steward_security',)

from app.core.config import get_settings  # noqa: E402
from cp_shared.runtime_layers import RedisStreamsJobQueue  # noqa: E402
from app.services.digest_service import cron_due  # noqa: E402
from app.worker import _run_due_assistant_schedules  # noqa: E402
from test_steward_security import call, delegate  # noqa: E402


async def test_stream_idempotency_retry_and_ack():
    redis = Redis.from_url(get_settings().redis_url, decode_responses=True)
    stream = f'test:assistant:{uuid4()}'
    queue = RedisStreamsJobQueue(redis, retry_ms=1)
    seen = []

    async def handle(job, message_id):
        seen.append(message_id)
        assert job == {'msg': 'hi'}
        if len(seen) == 1:
            raise RuntimeError('interrupted')

    try:
        first = await queue.enqueue(stream, {'msg': 'hi'}, message_id='one')
        assert first == await queue.enqueue(stream, {'msg': 'hi'}, message_id='one')
        assert await redis.xlen(stream) == 1
        with pytest.raises(RuntimeError):
            await queue.consume(stream, 'one', handle)
        await asyncio.sleep(.015)
        assert await queue.consume(stream, 'two', handle)
        assert seen == [first, first]
        assert await redis.xlen(stream) == 0
        assert (await redis.xpending(stream, queue.group))['pending'] == 0
    finally:
        await redis.delete(stream)
        await redis.aclose()


async def test_bound_reminder_live_authority(client, setup_mount, db_session_factory, monkeypatch):
    from app.services import channel_schedule_bridge as jobs
    from app.models import AssistantSchedule
    from sqlalchemy import select

    s = await setup_mount('user_personal_hosted')
    args = dict(cron_expr='0 10 * * *', timezone_name='Asia/Shanghai', prompt='开会', once=True)
    await call(client, s.token, 'schedule_create', args, s.ctx, denied=True)
    grant = dict(scope_key='assistant:schedule', is_enabled=True, constraint_json={'drawer_ids': [str(s.own)]})
    await delegate(client, s, grant)
    await call(client, s.token, 'schedule_create', args | {'target_session': 'other'}, s.ctx, denied=True)
    await call(client, s.token, 'schedule_create', args | {'timezone_name': 'unknown'}, s.ctx, denied=True)
    created = await call(client, s.token, 'schedule_create', args, s.ctx)
    listed = await call(client, s.token, 'schedule_list', {}, s.ctx)
    assert listed['schedules'][0]['id'] == created['id']
    now = datetime(2030, 1, 3, 2, 0, tzinfo=timezone.utc)
    assert not cron_due(args['cron_expr'], now, zone=timezone.utc)
    stream = 'test:schedules:' + str(uuid4())
    monkeypatch.setattr(jobs, 'STREAM', stream)
    redis = Redis.from_url(get_settings().redis_url, decode_responses=True)
    events = []
    delivery_ids = []
    async def execute(**kw):
        events.append(kw['prompt'])
        return '开会'
    async def push(**kw):
        assert kw['chat_id'] == s.ctx['external_chat_id']
        delivery_ids.append(kw['idempotency_key'])
        events.append(kw['text'])
        return True, 'sent'
    monkeypatch.setattr(jobs, 'run_plugin', execute)
    monkeypatch.setattr(jobs, '_post_feishu_push', push)
    try:
        async with db_session_factory() as db:
            assert await _run_due_assistant_schedules(db, redis, now) == 1
            await db.commit()
            assert await _run_due_assistant_schedules(db, redis, now) == 0
            await db.commit()
        queue = RedisStreamsJobQueue(redis, retry_ms=1)
        audit_calls = 0
        original_audit = jobs.record_audit
        async def fail_after_delivery_once(*args, **kwargs):
            nonlocal audit_calls
            audit_calls += 1
            if audit_calls == 1:
                raise RuntimeError('simulate worker crash after Feishu accepted the message')
            return await original_audit(*args, **kwargs)
        monkeypatch.setattr(jobs, 'record_audit', fail_after_delivery_once)
        async def handle(job, key):
            async with db_session_factory() as db:
                await jobs.process_job(db, redis, job, key)
        with pytest.raises(RuntimeError, match='simulate worker crash'):
            await queue.consume(stream, 'worker-a', handle)
        await asyncio.sleep(.015)
        assert await queue.consume(stream, 'worker-b', handle)
        assert len(events) == 4 and events[1] == events[3] == '开会'
        assert len(delivery_ids) == 2 and delivery_ids[0] == delivery_ids[1]
        async with db_session_factory() as db:
            assert (await db.scalar(select(AssistantSchedule))).status == 'paused'
        await call(client, s.token, 'schedule_delete', {'schedule_id':created['id']}, s.ctx)
        await call(client, s.token, 'schedule_create', args, s.ctx)
        async with db_session_factory() as db:
            assert await _run_due_assistant_schedules(db, redis, now) == 1
            await db.commit()
        await delegate(client, s, grant | {'is_enabled': False})
        assert await queue.consume(stream, 'worker', handle)
        assert len(events) == 4
    finally:
        await redis.delete(stream)
        await redis.aclose()


async def test_private_tools_require_independent_web_consent(client, setup_mount):
    for scope in ('org_group', 'user_personal_hosted'):
        s = await setup_mount(scope)
        assert not (await call(client, s.token, 'steward_resolve_context', s.ctx))['allowed_extension_slots']
        await delegate(client, s, {'scope_key': 'assistant:memory', 'is_enabled': True, 'constraint_json': {}})
        context = await call(client, s.token, 'steward_resolve_context', s.ctx)
        assert context['allowed_extension_slots'] == ([] if scope == 'org_group' else ['assistant:memory'])


async def test_group_delivery_checks_group_token_after_buffer(client, setup_mount, db_session_factory, monkeypatch):
    from app.services import push_throttle_service as pushes
    from app.models import ChannelBinding
    from app.core.tenant import get_current_tenant_id
    from unittest.mock import AsyncMock
    s = await setup_mount()
    tenant = get_current_tenant_id()
    send = AsyncMock(return_value=(True, 'sent'))
    monkeypatch.setattr(pushes, '_post_feishu_push', send)
    async with db_session_factory() as db:
        binding = await db.get(ChannelBinding, s.binding.id)
        binding.realtime_broadcast_enabled = binding.allow_proactive_broadcast = True
        await db.commit()
        async def flush():
            return await pushes.deliver_group_items(db, tenant_id=tenant, binding_id=binding.id,
                items=[dict(drawer_id=str(s.public),summary='public change'),
                       dict(drawer_id=str(s.own),summary='private change')], coalesced=True)
        assert (await flush())[0] == 'delivered'
        assert 'private change' not in send.await_args.kwargs['text']
        await db.commit()
        await delegate(client, s, dict(scope_key='file:read', is_enabled=False))
        assert (await flush())[0] == 'suppressed'
        send.assert_awaited_once()


def test_feature_contract_requires_sandbox_and_complete_mounted_tools():
    from app.services.channel_schedule_bridge import available_features
    from app.api.routes.mcp import MCP_TOOLS
    tools = {item['name'] for item in MCP_TOOLS}
    assert available_features({'feishu_schedule': True, 'memory_write': True}, tools) == {}
    probe = {'mcp': True, 'memory_write': True, 'skill_install': 'yes', 'unknown': True}
    assert available_features(probe, tools) == dict(memory_write=True, feishu_schedule=True,
        document_read=True, document_write_version=True, drawer_move=True)
    assert available_features(probe, tools - {'schedule_delete', 'asset_move'}) == {
        'memory_write': True, 'document_read': True, 'document_write_version': True}
    without_read = available_features(probe, tools - {'doc_read'})
    assert 'document_read' not in without_read and 'document_write_version' not in without_read
    assert not available_features({'mcp': 1}, tools)
