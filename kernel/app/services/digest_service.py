"""ACL-safe personal digest generation and scheduled delivery."""

from __future__ import annotations
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.asset import AssetNode, Collection
from app.models.audit import EventDelivery, NotificationSubscription
from app.models.drawer import AccessRequest
from app.models.org import User
from app.models.wiki_and_ai import WikiPage, WikiRevision
from app.services.event_service import get_redis_client, publish_event
from app.services.search_service import collection_acl_clause, compute_user_acl_filters

logger = logging.getLogger(__name__)
SHANGHAI = timezone(timedelta(hours=8))
_FIELD_BOUNDS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))


def _parse_field(token: str, lo: int, hi: int) -> set[int] | None:
    values: set[int] = set()
    for part in token.split(','):
        if not part:
            return None
        base, sep, step_raw = part.partition('/')
        step = 1
        if sep:
            if not step_raw.isdigit() or int(step_raw) < 1:
                return None
            step = int(step_raw)
        if base == '*':
            start, end = (lo, hi)
        elif '-' in base:
            left, _, right = base.partition('-')
            if not (left.isdigit() and right.isdigit()):
                return None
            start, end = (int(left), int(right))
        elif base.isdigit():
            start = int(base)
            end = hi if sep else start
        else:
            return None
        if start < lo or end > hi or start > end:
            return None
        values.update(range(start, end + 1, step))
    return values or None


def _parse_cron(expr: str) -> tuple[list[set[int]], list[str]] | None:
    if not isinstance(expr, str):
        return None
    parts = expr.split()
    if len(parts) != 5:
        return None
    parsed: list[set[int]] = []
    for part, (lo, hi) in zip(parts, _FIELD_BOUNDS):
        values = _parse_field(part, lo, hi)
        if values is None:
            return None
        parsed.append(values)
    if 7 in parsed[4]:
        parsed[4].discard(7)
        parsed[4].add(0)
    return (parsed, parts)


def validate_cron(expr: str) -> bool:
    return _parse_cron(expr) is not None


def cron_due(expr: str | None, now: datetime, *, zone=SHANGHAI) -> bool:
    parsed = _parse_cron(expr or '')
    if parsed is None:
        return False
    fields, raw = parsed
    minute, hour, dom, month, dow = fields
    local = (now if now.tzinfo else now.replace(tzinfo=timezone.utc)).astimezone(zone)
    if local.minute not in minute or local.hour not in hour or local.month not in month:
        return False
    cron_dow = (local.weekday() + 1) % 7
    dom_match = local.day in dom
    dow_match = cron_dow in dow
    if raw[2] != '*' and raw[4] != '*':
        return dom_match or dow_match
    return dom_match and dow_match


async def count_pending_approvals(
    db: AsyncSession, user: User, acl_map: dict[uuid.UUID, Any]
) -> int:
    approvable = [did for did, f in acl_map.items() if f.can_approve]
    if not approvable:
        return 0
    asset_clause = collection_acl_clause(AssetNode, acl_map)
    wiki_clause = collection_acl_clause(WikiPage, acl_map)
    request_count = await db.scalar(
        select(func.count(AccessRequest.id)).where(
            AccessRequest.tenant_id == user.tenant_id,
            AccessRequest.drawer_id.in_(approvable),
            AccessRequest.status.in_(['pending', 'stage1_approved']),
        )
    )
    asset_count = await db.scalar(
        select(func.count(AssetNode.id)).where(
            AssetNode.tenant_id == user.tenant_id,
            AssetNode.drawer_id.in_(approvable),
            asset_clause,
            AssetNode.is_deleted.is_(False),
            AssetNode.publish_status.in_(['pending_stage1', 'pending_stage2']),
        )
    )
    wiki_count = await db.scalar(
        select(func.count(WikiRevision.id))
        .join(WikiPage, WikiPage.id == WikiRevision.wiki_page_id)
        .where(
            WikiRevision.tenant_id == user.tenant_id,
            WikiPage.tenant_id == user.tenant_id,
            WikiPage.drawer_id.in_(approvable),
            wiki_clause,
            WikiRevision.status == 'candidate_pending',
        )
    )
    return int(request_count or 0) + int(asset_count or 0) + int(wiki_count or 0)


async def build_user_digest(
    db: AsyncSession,
    user: User,
    scopes: list[tuple[uuid.UUID | None, uuid.UUID | None]],
    *,
    since_hours: int = 24,
    now: datetime | None = None,
) -> dict[str, Any]:
    now_utc = now or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    now_utc = now_utc.astimezone(timezone.utc)
    since = now_utc - timedelta(hours=since_hours)
    all_acl = await compute_user_acl_filters(db, user)
    assets: dict[uuid.UUID, tuple[AssetNode, Any]] = {}
    accessible_scopes = 0
    for drawer_id, collection_id in scopes:
        scope_acl = {did: f for did, f in all_acl.items() if drawer_id is None or did == drawer_id}
        if drawer_id is not None and drawer_id not in scope_acl:
            continue
        if collection_id is not None:
            collection = await db.scalar(
                select(Collection).where(
                    Collection.tenant_id == user.tenant_id, Collection.id == collection_id
                )
            )
            if collection is None:
                continue
            scoped = scope_acl.get(collection.drawer_id)
            if scoped is None or collection_id not in scoped.allowed_collection_ids:
                continue
            scope_acl = {collection.drawer_id: scoped}
        if not scope_acl:
            continue
        accessible_scopes += 1
        clause = collection_acl_clause(AssetNode, scope_acl)
        stmt = select(AssetNode).where(
            clause,
            AssetNode.updated_at >= since,
            AssetNode.is_deleted.is_(False),
            or_(AssetNode.publish_status == 'published', AssetNode.created_by == user.id),
        )
        if collection_id is not None:
            stmt = stmt.where(AssetNode.collection_id == collection_id)
        rows = (
            (
                await db.execute(
                    stmt.order_by(AssetNode.updated_at.desc(), AssetNode.id.desc()).limit(40)
                )
            )
            .scalars()
            .all()
        )
        for asset in rows:
            assets.setdefault(asset.id, (asset, scope_acl[asset.drawer_id].drawer))
    ordered = sorted(
        assets.values(), key=lambda pair: (pair[0].updated_at, str(pair[0].id)), reverse=True
    )[:30]
    lines = [
        f'• [{drawer.name}] 《{asset.title[:120]}》 (v{asset.current_version_num})'
        for asset, drawer in ordered
    ]
    pending_count = await count_pending_approvals(db, user, all_acl) if accessible_scopes else 0
    if lines:
        summary = '今日抽屉动态简报：\n' + '\n'.join(lines)
    else:
        summary = '今日您有权查看的抽屉暂无新增变动。'
    if pending_count:
        summary += f'\n待办审批：{pending_count} 项待处理'
    return {
        'summary': summary,
        'count': len(ordered),
        'pending_approvals_count': pending_count,
        'accessible_scopes': accessible_scopes,
    }


async def run_due_digests(
    db: AsyncSession, now: datetime | None = None, redis_client: Any = None
) -> int:
    now_utc = now or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    now_utc = now_utc.astimezone(timezone.utc)
    local_now = now_utc.astimezone(SHANGHAI)
    rows = (
        await db.execute(
            select(NotificationSubscription, User)
            .join(User, User.id == NotificationSubscription.user_id)
            .where(
                NotificationSubscription.tenant_id == User.tenant_id,
                NotificationSubscription.is_enabled.is_(True),
                NotificationSubscription.digest_cron.is_not(None),
                User.status == 'active',
            )
        )
    ).all()
    due_by_user: dict[uuid.UUID, tuple[User, list[NotificationSubscription]]] = {}
    for sub, user in rows:
        if sub.digest_cron and cron_due(sub.digest_cron, now_utc):
            entry = due_by_user.setdefault(user.id, (user, []))
            entry[1].append(sub)
    if not due_by_user:
        return 0
    redis = redis_client
    own_redis = False
    if redis is None:
        redis = get_redis_client()
        own_redis = True
    sent = 0
    minute_start = local_now.replace(second=0, microsecond=0).astimezone(timezone.utc)

    async def _release_slot(key: str) -> None:
        deleter = getattr(redis, 'delete', None)
        if deleter is None:
            return
        try:
            await deleter(key)
        except Exception:
            logger.warning('Failed to release digest claim %s', key)

    try:
        for user_id, (user, subscriptions) in due_by_user.items():
            slot_key = f'drawer:digest_scheduled:{user_id}:{local_now:%Y%m%d%H%M}'
            scopes = [(sub.drawer_id, sub.collection_id) for sub in subscriptions]
            claimed_slot = False
            try:
                existing = await db.scalar(
                    select(EventDelivery.id)
                    .where(
                        EventDelivery.recipient_user_id == user_id,
                        EventDelivery.event_type == 'digest.periodic',
                        EventDelivery.created_at >= minute_start,
                    )
                    .limit(1)
                )
                if existing is not None:
                    continue
                try:
                    claimed = await redis.set(slot_key, '1', nx=True, ex=7200)
                except Exception:
                    logger.exception(
                        'Digest slot claim failed for user %s; skipping fail-closed', user_id
                    )
                    continue
                if not claimed:
                    continue
                claimed_slot = True
                async with db.begin_nested():
                    digest = await build_user_digest(db, user, scopes, now=now_utc)
                    if digest['accessible_scopes'] <= 0:
                        await _release_slot(slot_key)
                        claimed_slot = False
                        continue
                    await publish_event(
                        db,
                        event_type='digest.periodic',
                        summary=digest['summary'],
                        recipient_user_ids=[user_id],
                        context={
                            'count': digest['count'],
                            'pending_approvals_count': digest['pending_approvals_count'],
                            'scheduled': True,
                        },
                        urgency='high',
                    )
                    sent += 1
                claimed_slot = False
            except Exception:
                if claimed_slot:
                    await _release_slot(slot_key)
                logger.exception(
                    'Scheduled digest failed for user %s; continuing with remaining users', user_id
                )
                continue
        if sent > 0:
            await db.commit()
    finally:
        if own_redis:
            try:
                await redis.aclose()
            except Exception:
                pass
    return sent
