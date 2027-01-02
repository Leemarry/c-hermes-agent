import asyncio
import hashlib
import json
import logging
import uuid
from datetime import datetime, timezone
from redis.asyncio import Redis
from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy import select
from app.core.config import get_settings
from app.core.tenant import DEFAULT_TENANT_ID, tenant_scope
from app.db.session import AsyncSessionLocal
from app.models.tenant import Tenant
from app.services.collab_due_reminder import run_due_collab_task_reminders
from app.services.digest_service import run_due_digests
from app.services.event_service import NOTIFY_QUEUE_KEY, process_notification_delivery
from app.services.external_event_service import run_pending_external_event_deliveries
from app.services.insight_service import (
    INSIGHT_QUEUE_KEY,
    handle_insight_event,
    run_due_patrol_rules,
)
from app.services.pipeline_service import INGEST_QUEUE_KEY, process_asset_ingest
from app.services.push_throttle_service import (
    deliver_feishu_dm_items,
    deliver_group_items,
    flush_due_buffers,
)
from app.services import channel_schedule_bridge
from app.services.channel_schedule_bridge import RedisStreamsJobQueue

logging.basicConfig(level=logging.INFO, format='%(asctime)s [worker] %(levelname)s %(message)s')
logger = logging.getLogger('drawer_worker')
QUEUE_KEYS = (NOTIFY_QUEUE_KEY, INSIGHT_QUEUE_KEY, INGEST_QUEUE_KEY)
MAX_JOB_ATTEMPTS = 3


def _processing_key(queue_key: str) -> str:
    return f'{queue_key}:processing'


def _dead_key(queue_key: str) -> str:
    return f'{queue_key}:dead'


def _attempt_key(queue_key: str, raw: str) -> str:
    return f'{queue_key}:attempts:{hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]}'


async def _recover_processing(redis_conn: Redis) -> int:
    """Requeue jobs left in processing lists after a crash so nothing is silently lost."""
    recovered = 0
    for queue_key in QUEUE_KEYS:
        proc_key = _processing_key(queue_key)
        for _ in range(1000):
            raw = await redis_conn.lmove(proc_key, queue_key, src='RIGHT', dest='RIGHT')
            if not raw:
                break
            recovered += 1
    if recovered:
        logger.warning('Recovered %d unfinished job(s) from processing lists', recovered)
    return recovered


async def _process_job(queue_key: str, raw: str, redis_conn: Redis) -> None:
    job = json.loads(raw)
    if not isinstance(job, dict):
        raise ValueError('job payload is not an object')
    job_tenant = uuid.UUID(job['tenant_id']) if job.get('tenant_id') else DEFAULT_TENANT_ID
    with tenant_scope(job_tenant):
        if queue_key == NOTIFY_QUEUE_KEY:
            job_kind = job.get('kind')
            if job_kind == 'feishu_dm_immediate':
                async with AsyncSessionLocal() as db:
                    status_str, detail = await deliver_feishu_dm_items(
                        db,
                        tenant_id=job_tenant,
                        user_id=uuid.UUID(job['user_id']),
                        items=[job.get('payload') or {}],
                        coalesced=False,
                    )
                    await db.commit()
                logger.info(
                    'Dispatched immediate feishu dm user=%s -> %s (%s)',
                    job['user_id'],
                    status_str,
                    detail,
                )
            elif job_kind == 'group_immediate':
                async with AsyncSessionLocal() as db:
                    status_str, detail = await deliver_group_items(
                        db,
                        tenant_id=job_tenant,
                        binding_id=uuid.UUID(job['binding_id']),
                        items=[job.get('payload') or {}],
                        coalesced=False,
                    )
                    await db.commit()
                logger.info(
                    'Dispatched immediate group push binding=%s -> %s (%s)',
                    job['binding_id'],
                    status_str,
                    detail,
                )
            else:
                deliv_id = uuid.UUID(job['delivery_id'])
                ep_id = uuid.UUID(job['endpoint_id'])
                async with AsyncSessionLocal() as db:
                    res = await process_notification_delivery(
                        db,
                        delivery_id=deliv_id,
                        endpoint_id=ep_id,
                        payload=job.get('payload') or {},
                    )
                logger.info('Dispatched notification delivery=%s -> %s', deliv_id, res)
        elif queue_key == INSIGHT_QUEUE_KEY:
            logger.info(
                'Processing insight event %s drawer=%s asset=%s',
                job.get('event_type'),
                job.get('drawer_id'),
                job.get('asset_id'),
            )
            async with AsyncSessionLocal() as db:
                runs = await handle_insight_event(db, job, redis_client=redis_conn)
                await db.commit()
            logger.info('Completed insight event -> %d run(s)', len(runs))
        else:
            asset_id = uuid.UUID(job['asset_id'])
            version_id = uuid.UUID(job['version_id'])
            logger.info('Processing ingest job asset=%s version=%s', asset_id, version_id)
            async with AsyncSessionLocal() as db:
                res = await process_asset_ingest(db, asset_id=asset_id, version_id=version_id)
                await db.commit()
            logger.info('Completed ingest job asset=%s -> %s', asset_id, res)


async def _consumer_loop(queue_key: str, redis_conn: Redis) -> None:
    proc_key = _processing_key(queue_key)
    while True:
        raw = None
        try:
            raw = await redis_conn.blmove(queue_key, proc_key, 5, src='LEFT', dest='RIGHT')
            if not raw:
                continue
            await _process_job(queue_key, raw, redis_conn)
        except (TimeoutError, RedisTimeoutError):
            continue
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if 'raw' in locals() and raw is not None:
                try:
                    await redis_conn.lrem(proc_key, 1, raw)
                    if isinstance(exc, (json.JSONDecodeError, ValueError, KeyError, TypeError)):
                        await redis_conn.rpush(
                            _dead_key(queue_key),
                            json.dumps(
                                {
                                    'queue': queue_key,
                                    'raw': raw,
                                    'error': str(exc)[:400],
                                    'dead_at': datetime.now(timezone.utc).isoformat(),
                                },
                                ensure_ascii=False,
                            ),
                        )
                        logger.error(
                            'Moved malformed job from %s to dead-letter queue: %s', queue_key, exc
                        )
                    else:
                        akey = _attempt_key(queue_key, raw)
                        attempts = int(await redis_conn.incr(akey))
                        await redis_conn.expire(akey, 86400)
                        if attempts < MAX_JOB_ATTEMPTS:
                            await redis_conn.rpush(queue_key, raw)
                            logger.warning(
                                'Job failed on %s (attempt %d/%d), requeued: %s',
                                queue_key,
                                attempts,
                                MAX_JOB_ATTEMPTS,
                                exc,
                            )
                            await asyncio.sleep(min(2, attempts))
                        else:
                            await redis_conn.rpush(
                                _dead_key(queue_key),
                                json.dumps(
                                    {
                                        'queue': queue_key,
                                        'raw': raw,
                                        'error': str(exc)[:400],
                                        'attempts': attempts,
                                        'dead_at': datetime.now(timezone.utc).isoformat(),
                                    },
                                    ensure_ascii=False,
                                ),
                            )
                            logger.error(
                                'Moved job from %s to dead-letter queue after %d attempts: %s',
                                queue_key,
                                attempts,
                                exc,
                            )
                except Exception:
                    logger.exception('Failed to requeue/dead-letter job from %s', queue_key)
            else:
                logger.exception('Worker job error on %s: %s', queue_key, exc)
                await asyncio.sleep(1)
            continue
        if raw:
            try:
                await redis_conn.lrem(proc_key, 1, raw)
                await redis_conn.delete(_attempt_key(queue_key, raw))
            except Exception:
                logger.exception('Failed to acknowledge job on %s', queue_key)


async def _run_due_assistant_schedules(db, redis_conn: Redis, now: datetime) -> int:
    return await channel_schedule_bridge.enqueue_due(db, redis_conn, now)


async def _assistant_consumer(redis_conn: Redis) -> None:
    consumer = str(uuid.uuid4())
    queue = RedisStreamsJobQueue(
        redis_conn, retry_ms=(get_settings().assistant_timeout_seconds + 60) * 1000
    )

    async def handle(job, key):
        with tenant_scope(uuid.UUID(job['tenant_id'])):
            async with AsyncSessionLocal() as db:
                await channel_schedule_bridge.process_job(db, redis_conn, job, key)

    while True:
        try:
            await queue.consume(channel_schedule_bridge.STREAM, consumer, handle)
        except Exception as exc:
            logger.error('Assistant job failed (%s), pending retry', type(exc).__name__)
            await asyncio.sleep(1)


async def _run_scheduled_tick(redis_conn: Redis, slot: str, now: datetime) -> None:
    try:
        async with AsyncSessionLocal() as db:
            tenant_ids = (
                (
                    await db.execute(
                        select(Tenant.id)
                        .where(Tenant.status == 'active')
                        .execution_options(tenant_bypass=True)
                    )
                )
                .scalars()
                .all()
            )
        for tenant_id in tenant_ids:
            try:
                with tenant_scope(tenant_id):
                    async with AsyncSessionLocal() as db:
                        sent = await run_due_digests(db, now=now, redis_client=redis_conn)
                        assistant_jobs = await _run_due_assistant_schedules(db, redis_conn, now)
                        flushed = await flush_due_buffers(db, now=now, redis_client=redis_conn)
                        patrol_runs = await run_due_patrol_rules(
                            db, now=now, redis_client=redis_conn
                        )
                        due_reminders = await run_due_collab_task_reminders(db, now=now)
                        ext_deliveries = await run_pending_external_event_deliveries(db)
                        await db.commit()
                if any(ext_deliveries.values()):
                    logger.info(
                        'Processed external event deliveries for tenant %s: %s',
                        tenant_id,
                        ext_deliveries,
                    )
                if due_reminders:
                    logger.info(
                        'Dispatched %d collab task due reminder(s) for tenant %s slot %s',
                        due_reminders,
                        tenant_id,
                        slot,
                    )
                if assistant_jobs:
                    logger.info(
                        'Queued %d assistant schedule job(s) for tenant %s slot %s',
                        assistant_jobs,
                        tenant_id,
                        slot,
                    )
                if patrol_runs:
                    logger.info(
                        'Executed %d patrol insight run(s) for tenant %s slot %s',
                        len(patrol_runs),
                        tenant_id,
                        slot,
                    )
                if sent:
                    logger.info(
                        'Dispatched %d scheduled digest(s) for tenant %s slot %s',
                        sent,
                        tenant_id,
                        slot,
                    )
                if any(flushed.values()):
                    logger.info('Flushed push buffers for tenant %s: %s', tenant_id, flushed)
            except Exception as exc:
                logger.exception('Scheduled tick failed for tenant %s: %s', tenant_id, exc)
    except Exception as exc:
        logger.exception('Scheduled tick failed: %s', exc)


async def _scheduler_loop(redis_conn: Redis, stop_event: asyncio.Event) -> None:
    last_slot: str | None = None
    while not stop_event.is_set():
        try:
            now = datetime.now(timezone.utc)
            slot = now.strftime('%Y%m%d%H%M')
            if slot != last_slot:
                last_slot = slot
                await _run_scheduled_tick(redis_conn, slot, now)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception('Scheduler loop error: %s', exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=2.0)
        except (TimeoutError, asyncio.TimeoutError):
            pass


async def run_worker_loop() -> None:
    logger.info('Starting Git-watcher, async notification, & LLM Wiki worker loop...')
    settings = get_settings()
    redis_conn = Redis.from_url(settings.redis_url, decode_responses=True, socket_timeout=30.0)
    stop_event = asyncio.Event()
    tasks: list[asyncio.Task] = []
    try:
        await _recover_processing(redis_conn)
        tasks.append(asyncio.create_task(_scheduler_loop(redis_conn, stop_event), name='scheduler'))
        tasks.append(asyncio.create_task(_assistant_consumer(redis_conn), name='assistant'))
        for queue_key in QUEUE_KEYS:
            tasks.append(
                asyncio.create_task(
                    _consumer_loop(queue_key, redis_conn), name=f'consumer:{queue_key}'
                )
            )
        await asyncio.gather(*tasks)
    finally:
        stop_event.set()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await redis_conn.aclose()


if __name__ == '__main__':
    asyncio.run(run_worker_loop())
