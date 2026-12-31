"""Channel-bound reminders. Neither credentials nor model replies are persisted in Redis jobs."""
import asyncio
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid5
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from fastapi import HTTPException
from sqlalchemy import select

from app.core.config import get_settings
from app.core.redaction import redact_text
from app.core.tenant import get_current_tenant_id
from app.models import AssistantSchedule
from app.schemas.steward import StewardResolveContextIn
from app.services.audit_service import record_audit
from app.services.digest_service import _parse_cron, cron_due
from app.services.event_service import get_redis_client
from app.services.push_throttle_service import _post_feishu_push
from app.services.runtime_layers import RedisStreamsJobQueue
from app.services.steward_service import authority, denied, resolve_steward_context

STREAM = 'drawer:assistant:turns'


def next_trigger(expr: str, zone_name: str, after: datetime) -> datetime:
    parsed = _parse_cron(expr)
    if not parsed:
        raise ValueError('cron 表达式不合法')
    zone = ZoneInfo(zone_name)
    minutes, hours, _, months, _ = parsed[0]
    start = after.astimezone(zone)
    for offset in range(366 * 8):
        day = (start + timedelta(days=offset)).replace(second=0, microsecond=0)
        if day.month not in months:
            continue
        first = day.replace(hour=min(hours), minute=min(minutes))
        if not cron_due(expr, first, zone=zone):
            continue
        for hour in sorted(hours):
            for minute in sorted(minutes):
                candidate = day.replace(hour=hour, minute=minute, fold=0).astimezone(timezone.utc)
                if candidate > after and cron_due(expr, candidate, zone=zone):
                    return candidate
    raise ValueError('未找到有效触发日期')


def public_schedule(row):
    return {'id': str(row.id), 'status': row.status, 'cron_expr': row.cron_expr,
            'timezone_name': row.timezone_name, 'prompt': row.payload_json['prompt'],
            'once': row.payload_json['once'], 'next_run_at': row.next_run_at}


async def schedule_tool(db, principal, access, context, name, args):
    if context.platform not in ('feishu_group', 'feishu_dm'):
        raise denied()
    base = select(AssistantSchedule).where(
        AssistantSchedule.tenant_id == principal.tenant_id, AssistantSchedule.assistant_id == principal.mount_id,
        AssistantSchedule.binding_id == access.binding.id, AssistantSchedule.created_by == principal.user.id,
        AssistantSchedule.status != 'deleted',
        AssistantSchedule.payload_json['sender'].astext == context.sender_external_id)
    if name == 'schedule_list':
        return {'schedules': [public_schedule(row) for row in await db.scalars(base.order_by(AssistantSchedule.created_at.desc()))]}
    if name == 'schedule_delete':
        row = await db.scalar(base.where(AssistantSchedule.id == UUID(args['schedule_id'])).with_for_update())
        if not row:
            raise HTTPException(404, '未找到本会话的提醒')
        row.status = 'deleted'
        return {'deleted': True, 'id': str(row.id)}
    expr, zone = args['cron_expr'], args.get('timezone_name', 'Asia/Shanghai')
    prompt, once = args['prompt'], args.get('once', True)
    if (not all(isinstance(v, str) and v.strip() for v in (expr, zone, prompt))
            or len(expr) > 120 or len(zone) > 64 or len(prompt) > 2000 or type(once) is not bool):
        raise HTTPException(422, '提醒参数不合法')
    try:
        due = next_trigger(expr, zone, datetime.now(timezone.utc))
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise HTTPException(422, '请输入有效的时间和时区') from exc
    row = AssistantSchedule(tenant_id=principal.tenant_id, assistant_id=principal.mount_id,
        binding_id=access.binding.id, created_by=principal.user.id, target_session=context.external_chat_id,
        cron_expr=expr, timezone_name=zone, next_run_at=due, payload_json={
            'sender': context.sender_external_id, 'platform': context.platform, 'once': once,
            'grant': str(access.grant_ids['assistant:schedule']), 'prompt': redact_text(prompt.strip())})
    db.add(row)
    await db.flush()
    return public_schedule(row)


async def enqueue_due(db, redis, now):
    stmt = select(AssistantSchedule).where(
        AssistantSchedule.tenant_id == get_current_tenant_id(), AssistantSchedule.status == 'active',
        AssistantSchedule.next_run_at <= now).order_by(AssistantSchedule.next_run_at).with_for_update(skip_locked=True)
    fired = 0
    for row in await db.scalars(stmt):
        due = row.next_run_at
        job = dict(tenant_id=str(row.tenant_id), schedule_id=str(row.id), due=due.isoformat())
        await RedisStreamsJobQueue(redis).enqueue(STREAM, job, message_id=f'{row.tenant_id}/{row.id}/{due.isoformat()}')
        row.last_triggered_at = due
        row.next_run_at = None if row.payload_json['once'] else next_trigger(row.cron_expr, row.timezone_name, now)
        fired += 1
    await db.flush()
    return fired


MCP_FEATURE_REQUIREMENTS = {
    'feishu_schedule': frozenset({'schedule_create', 'schedule_list', 'schedule_delete'}),
    'document_read': frozenset({'doc_read'}),
    'document_write_version': frozenset({'doc_read', 'doc_write_version'}),
    'drawer_move': frozenset({'asset_move'}),
}


def available_features(runtime_features, registered_tools):
    if not isinstance(runtime_features, dict) or runtime_features.get('mcp') is not True:
        return {}
    registered_tools = set(registered_tools)
    features = {name: True for name in ('memory_write', 'skill_install')
                if runtime_features.get(name) is True}
    features.update({name: True for name, required in MCP_FEATURE_REQUIREMENTS.items()
                     if required <= registered_tools})
    return features


async def plugin_features(registered_tools):
    cfg = get_settings()
    if len(cfg.effective_hermes_runtime_key) < 32:
        return {}
    try:
        async with httpx.AsyncClient(timeout=2, trust_env=False, follow_redirects=False) as client:
            response = await client.get(cfg.effective_hermes_runtime_url + '/internal/capabilities',
                        headers={'Authorization': 'Bearer ' + cfg.effective_hermes_runtime_key})
            features = response.raise_for_status().json()['features']
            return available_features(features, registered_tools)
    except (httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError):
        return {}


async def plugin_workspace(mount, action, value):
    cfg = get_settings()
    if len(cfg.effective_hermes_runtime_key) < 32:
        raise HTTPException(503, '助手未连接')
    try:
        async with httpx.AsyncClient(timeout=45, trust_env=False, follow_redirects=False) as client:
            response = await client.post(cfg.effective_hermes_runtime_url + '/internal/workspace',
                        headers={'Authorization': 'Bearer ' + cfg.effective_hermes_runtime_key},
                        json={'tenant_id': str(mount.tenant_id), 'mount_id': str(mount.id), 'action': action, 'value': value})
            if response.status_code == 422:
                raise HTTPException(422, '助手无法完成操作，请刷新后检查条目')
            data = response.raise_for_status().json()
            return {'memory': [{'id': x['id'], 'text': redact_text(x['text']), 'target': x['target']}
                               for x in data['memory']], 'skills': [redact_text(x) for x in data['skills']]}
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        raise HTTPException(503, '助手未连接') from None


async def run_plugin(*, tenant_id, context, token_hash, prompt, key, reminder):
    cfg = get_settings()
    if len(cfg.effective_hermes_runtime_key) < 32:
        raise RuntimeError('未启用助手插件')
    async with httpx.AsyncClient(timeout=cfg.assistant_timeout_seconds + 10, trust_env=False, follow_redirects=False) as client:
        response = await client.post(cfg.effective_hermes_runtime_url + '/internal/turn',
            headers={'Authorization': 'Bearer ' + cfg.effective_hermes_runtime_key, 'X-Token-Hash': token_hash},
            json={'tenant_id': str(tenant_id), 'context': context.model_dump(mode='json'), 'prompt': prompt, 'key': key, 'reminder': reminder})
        response.raise_for_status()
        value = response.json().get('content')
        if not isinstance(value, str) or not value.strip():
            raise RuntimeError('助手没有返回有效回复')
        return redact_text(value)[:3500]


async def process_job(db, redis, job, key):
    tenant = UUID(job['tenant_id'])
    if tenant != get_current_tenant_id():
        raise denied()
    schedule_id = job.get('schedule_id')
    scheduled = bool(schedule_id)
    if scheduled:
        stmt = select(AssistantSchedule).where(AssistantSchedule.tenant_id == tenant,
            AssistantSchedule.id == UUID(schedule_id), AssistantSchedule.status == 'active').execution_options(populate_existing=True)
        row = await db.scalar(stmt.with_for_update())
        if not row or row.last_triggered_at != datetime.fromisoformat(job['due']):
            return
        data = row.payload_json
        context = StewardResolveContextIn(platform=data['platform'], sender_external_id=data['sender'],
                    target_mount_id=row.assistant_id, external_chat_id=row.target_session)
        prompt = '这是已到点的提醒，只输出提醒正文，不要创建新任务。提醒内容为 ' + data['prompt']
    else:
        context = StewardResolveContextIn.model_validate(job['context'])
        prompt = job['prompt']
    for before in (True, False):
        try:
            principal, access = await authority(db, tenant, context)
            if scheduled:
                if not before:
                    row = await db.scalar(stmt.with_for_update())
                if (not row or row.binding_id != access.binding.id or row.created_by != principal.user.id
                        or 'schedule_create' not in access.context.allowed_tools
                        or str(access.grant_ids.get('assistant:schedule')) != data['grant']):
                    raise denied()
                grant = access.grant_ids['assistant:schedule']
            else:
                if str(access.binding.id) != job['binding_id'] or str(principal.agent_token.id) != job['token_id']:
                    raise denied()
                grant = next(iter(access.grant_ids.values()))
        except HTTPException as exc:
            if exc.status_code != 403:
                raise
            if not scheduled:
                await redis.set('assistant:reply:' + key, 'denied', ex=90)
            return
        if before:
            token_hash = principal.agent_token.token_hash
            await db.commit()
            answer = await run_plugin(tenant_id=tenant, context=context, token_hash=token_hash, prompt=prompt, key=key, reminder=scheduled)
    if scheduled:
        delivery_id = str(uuid5(UUID(schedule_id), job['due']))
        ok, _ = await _post_feishu_push(mount_id=context.target_mount_id,
            chat_id=context.external_chat_id, text=answer, idempotency_key=delivery_id)
        if not ok:
            raise RuntimeError('提醒发送失败')
        if data['once']:
            row.status = 'paused'
    else:
        await redis.set('assistant:reply:' + key, 'ok:' + answer, ex=90)
    await record_audit(db, action='assistant.reminder' if scheduled else 'assistant.turn',
        target_type='assistant_schedule' if scheduled else 'steward_mount',
        target_id=row.id if scheduled else context.target_mount_id, actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode, agent_token_id=principal.agent_token.id, delegation_grant_id=grant,
        detail_json={'binding_id': str(access.binding.id), 'job': key})
    await db.commit()


async def request_turn(db, principal, context, prompt, event_id):
    access = await resolve_steward_context(db, principal, context)
    if context.platform not in ('feishu_dm', 'feishu_group', 'weixin_dm') or not prompt.strip():
        raise denied()
    if not await plugin_features(set()):
        raise HTTPException(503, '助手执行环境暂不可用')
    token = principal.agent_token
    tenant, binding, token_id = str(principal.tenant_id), str(access.binding.id), str(token.id)
    job = dict(tenant_id=tenant, binding_id=binding, token_id=token_id,
               context=context.model_dump(mode='json'), prompt=prompt.strip())
    await db.commit()
    redis = get_redis_client()
    try:
        key = await RedisStreamsJobQueue(redis).enqueue(STREAM, job,
                message_id='/'.join((tenant, binding, token_id, context.sender_external_id, event_id)))
        async with asyncio.timeout(get_settings().assistant_timeout_seconds + 15):
            while True:
                response = await redis.get('assistant:reply:' + key)
                if response:
                    if not response.startswith('ok:'):
                        raise denied()
                    _, latest = await authority(db, principal.tenant_id, context)
                    if str(latest.binding.id) != binding:
                        raise denied()
                    return {'status': 'ok', 'content': response[3:]}
                await asyncio.sleep(.3)
    except TimeoutError as exc:
        raise HTTPException(504, '助手任务超时') from exc
    finally:
        await redis.aclose()
