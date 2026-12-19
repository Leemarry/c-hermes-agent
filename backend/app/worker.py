import asyncio, json, logging, uuid; from datetime import datetime, timezone
from redis.asyncio import Redis
from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy import select; from app.core.config import get_settings; from app.core.tenant import DEFAULT_TENANT_ID, tenant_scope
from app.db.session import AsyncSessionLocal; from app.models.tenant import Tenant; from app.services.digest_service import run_due_digests
from app.services.event_service import NOTIFY_QUEUE_KEY, process_notification_delivery
from app.services.insight_service import INSIGHT_QUEUE_KEY, handle_insight_event, run_due_patrol_rules
from app.services.pipeline_service import INGEST_QUEUE_KEY, process_asset_ingest
from app.services.push_throttle_service import deliver_feishu_dm_items, deliver_group_items, flush_due_buffers
logging.basicConfig(level=logging.INFO, format='%(asctime)s [worker] %(levelname)s %(message)s')
logger = logging.getLogger('drawer_worker')

async def run_worker_loop() -> None:
    logger.info('Starting Git-watcher, async notification, & LLM Wiki worker loop...'); settings = get_settings()
    redis_conn = Redis.from_url(settings.redis_url, decode_responses=True, socket_timeout=15.0)
    try:
        last_digest_slot: str | None = None
        while True:
            try:
                now = datetime.now(timezone.utc); slot = now.strftime('%Y%m%d%H%M')
                if slot != last_digest_slot:
                    last_digest_slot = slot
                    try:
                        async with AsyncSessionLocal() as db:
                            tenant_ids = (await db.execute(select(Tenant.id).where(Tenant.status == 'active').execution_options(tenant_bypass=True))).scalars().all()
                        for tenant_id in tenant_ids:
                            try:
                                with tenant_scope(tenant_id):
                                    async with AsyncSessionLocal() as db:
                                        sent = await run_due_digests(db, now=now, redis_client=redis_conn)
                                        flushed = await flush_due_buffers(db, now=now, redis_client=redis_conn)
                                        patrol_runs = await run_due_patrol_rules(db, now=now, redis_client=redis_conn)
                                        await db.commit()
                                if patrol_runs:
                                    logger.info('Executed %d patrol insight run(s) for tenant %s slot %s', len(patrol_runs), tenant_id, slot)
                                if sent:
                                    logger.info('Dispatched %d scheduled digest(s) for tenant %s slot %s', sent, tenant_id, slot)
                                if any(flushed.values()):
                                    logger.info('Flushed push buffers for tenant %s: %s', tenant_id, flushed)
                            except Exception as exc:
                                logger.exception('Scheduled digest tick failed for tenant %s: %s', tenant_id, exc)
                    except Exception as exc:
                        logger.exception('Scheduled digest tick failed: %s', exc)
                item = await redis_conn.blpop([NOTIFY_QUEUE_KEY, INSIGHT_QUEUE_KEY, INGEST_QUEUE_KEY], timeout=2)
                if not item:
                    continue
                queue_key, raw = item; job = json.loads(raw)
                job_tenant = uuid.UUID(job['tenant_id']) if job.get('tenant_id') else DEFAULT_TENANT_ID
                with tenant_scope(job_tenant):
                    if queue_key == NOTIFY_QUEUE_KEY:
                        job_kind = job.get('kind')
                        if job_kind == 'feishu_dm_immediate':
                            async with AsyncSessionLocal() as db:
                                status_str, detail = await deliver_feishu_dm_items(db, tenant_id=job_tenant, user_id=uuid.UUID(job['user_id']), items=[job.get('payload') or {}], coalesced=False)
                                await db.commit()
                            logger.info('Dispatched immediate feishu dm user=%s -> %s (%s)', job['user_id'], status_str, detail)
                        elif job_kind == 'group_immediate':
                            async with AsyncSessionLocal() as db:
                                status_str, detail = await deliver_group_items(db, tenant_id=job_tenant, binding_id=uuid.UUID(job['binding_id']), items=[job.get('payload') or {}], coalesced=False)
                                await db.commit()
                            logger.info('Dispatched immediate group push binding=%s -> %s (%s)', job['binding_id'], status_str, detail)
                        else:
                            deliv_id = uuid.UUID(job['delivery_id']); ep_id = uuid.UUID(job['endpoint_id'])
                            async with AsyncSessionLocal() as db:
                                res = await process_notification_delivery(db, delivery_id=deliv_id, endpoint_id=ep_id, payload=job.get('payload') or {})
                            logger.info('Dispatched notification delivery=%s -> %s', deliv_id, res)
                    elif queue_key == INSIGHT_QUEUE_KEY:
                        logger.info('Processing insight event %s drawer=%s asset=%s', job.get('event_type'), job.get('drawer_id'), job.get('asset_id'))
                        async with AsyncSessionLocal() as db:
                            runs = await handle_insight_event(db, job, redis_client=redis_conn)
                            await db.commit()
                        logger.info('Completed insight event -> %d run(s)', len(runs))
                    else:
                        asset_id = uuid.UUID(job['asset_id']); version_id = uuid.UUID(job['version_id'])
                        logger.info('Processing ingest job asset=%s version=%s', asset_id, version_id)
                        async with AsyncSessionLocal() as db:
                            res = await process_asset_ingest(db, asset_id=asset_id, version_id=version_id)
                        logger.info('Completed ingest job asset=%s -> %s', asset_id, res)
            except (TimeoutError, RedisTimeoutError):
                continue
            except Exception as exc:
                logger.exception('Worker job error: %s', exc); await asyncio.sleep(1)
    finally:
        await redis_conn.aclose()
if __name__ == '__main__':
    asyncio.run(run_worker_loop())
