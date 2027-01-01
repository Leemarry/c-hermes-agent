"""Redis-backed push throttle, quiet-hours defer, dedup, and digest coalescer with Fail-Closed ACL re-check."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from fastapi import HTTPException
from app.schemas.steward import StewardResolveContextIn
from app.services.steward_service import authority
from app.models import WikiPage
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.redaction import redact_text
from app.core.tenant import get_current_tenant_id
from app.models.asset import AssetNode
from app.models.audit import UserNotificationPreference
from app.models.drawer import Drawer
from app.models.org import User
from app.models.steward import ChannelBinding, ChannelDeliveryLog, ExternalIdentityLink, StewardMount
from app.services.audit_service import record_audit
from app.services.permission_service import resolve_asset_access, resolve_drawer_access

logger = logging.getLogger(__name__)
SHANGHAI = timezone(timedelta(hours=8))
OVERFLOW_POLICIES = frozenset({'coalesce_digest', 'drop_silent', 'allow_all'})
HHMM_RE = re.compile(r'^([01]\d|2[0-3]):([0-5]\d)$')
DEFAULT_DEDUP_SECONDS = 300


def _ensure_utc(now: datetime | None) -> datetime:
    dt = now or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _cooldown_key(tenant_id: uuid.UUID, scope: str, target_id: str) -> str:
    return f'push:cooldown:{tenant_id}:{scope}:{target_id}'


def _buffer_key(tenant_id: uuid.UUID, scope: str, target_id: str) -> str:
    return f'push:buffer:{tenant_id}:{scope}:{target_id}'


def _dedup_key(tenant_id: uuid.UUID, scope: str, target_id: str, fingerprint: str) -> str:
    return f'push:dedup:{tenant_id}:{scope}:{target_id}:{fingerprint}'


def _targets_key(tenant_id: uuid.UUID) -> str:
    return f'push:targets:{tenant_id}'


def normalize_quiet_hours(raw: Any) -> dict[str, Any] | None:
    if raw is None or not isinstance(raw, dict):
        return None
    enabled = bool(raw.get('enabled', False))
    start = str(raw.get('start') or '').strip()
    end = str(raw.get('end') or '').strip()
    if not enabled:
        return None
    if not HHMM_RE.match(start) or not HHMM_RE.match(end) or start == end:
        return None
    return {'enabled': True, 'start': start, 'end': end}


def is_in_quiet_hours(quiet_hours: dict[str, Any] | None, now: datetime | None = None) -> bool:
    qh = normalize_quiet_hours(quiet_hours)
    if not qh:
        return False
    local = _ensure_utc(now).astimezone(SHANGHAI)
    cur = local.hour * 60 + local.minute
    sh, sm = (int(x) for x in qh['start'].split(':'))
    eh, em = (int(x) for x in qh['end'].split(':'))
    start_min = sh * 60 + sm
    end_min = eh * 60 + em
    if start_min < end_min:
        return start_min <= cur < end_min
    return cur >= start_min or cur < end_min


def compute_fingerprint(event_type: str, drawer_id: str | None, summary: str, asset_id: str | None = None) -> str:
    raw = f"{event_type}|{drawer_id or ''}|{asset_id or ''}|{(summary or '').strip()[:160]}"
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]


def format_digest_text(items: list[dict[str, Any]], *, heading: str = '知识库更新摘要') -> str:
    cleaned = [it for it in items if isinstance(it, dict) and str(it.get('summary') or '').strip()]
    if not cleaned:
        return ''
    if len(cleaned) == 1:
        return redact_text(str(cleaned[0]['summary']).strip())[:1800]
    lines = [f'【{heading}】本时段合并 {len(cleaned)} 条动态：']
    for idx, it in enumerate(cleaned[:10], start=1):
        lines.append(f"{idx}. {redact_text(str(it['summary']).strip())[:180]}")
    if len(cleaned) > 10:
        lines.append(f'…其余 {len(cleaned) - 10} 条请打开网页工作台查看。')
    return '\n'.join(lines)[:3200]


async def decide_and_enqueue_push(
    redis: Any,
    *,
    tenant_id: uuid.UUID,
    scope: str,
    target_id: str,
    item: dict[str, Any],
    window_minutes: int,
    overflow_policy: str = 'coalesce_digest',
    quiet_hours: dict[str, Any] | None = None,
    urgent_bypass: bool = True,
    dedup_window_seconds: int = DEFAULT_DEDUP_SECONDS,
    now: datetime | None = None,
) -> str:
    """Apply dedup, quiet hours, urgent bypass, and batch-window coalescing for one push target."""
    if redis is None:
        return 'send_now'
    policy = overflow_policy if overflow_policy in OVERFLOW_POLICIES else 'coalesce_digest'
    urgency = str(item.get('urgency') or 'normal')
    is_urgent = urgency in ('high', 'critical')
    ctx = item.get('context') if isinstance(item.get('context'), dict) else {}
    fingerprint = compute_fingerprint(str(item.get('event_type') or ''), item.get('drawer_id'), str(item.get('summary') or ''), str(ctx.get('asset_id') or ''))
    if urgent_bypass and is_urgent:
        return 'send_now'
    if dedup_window_seconds > 0 and not item.get('bypass_dedup'):
        first_seen = await redis.set(_dedup_key(tenant_id, scope, target_id, fingerprint), '1', nx=True, ex=dedup_window_seconds)
        if not first_seen:
            return 'suppressed_dedup'
    if is_in_quiet_hours(quiet_hours, now):
        await redis.rpush(_buffer_key(tenant_id, scope, target_id), json.dumps(item, ensure_ascii=False))
        await redis.sadd(_targets_key(tenant_id), f'{scope}:{target_id}')
        return 'deferred_quiet'
    win_min = max(0, min(int(window_minutes or 0), 1440))
    if win_min == 0 or policy == 'allow_all':
        return 'send_now'
    ttl_seconds = win_min * 60
    if policy == 'drop_silent':
        acquired = await redis.set(_cooldown_key(tenant_id, scope, target_id), '1', nx=True, ex=ttl_seconds)
        return 'send_now' if acquired else 'suppressed_overflow'
    # Batch-window coalescing: 4 events in 30 min -> strictly 1 digest when the window expires.
    await redis.rpush(_buffer_key(tenant_id, scope, target_id), json.dumps(item, ensure_ascii=False))
    await redis.set(_cooldown_key(tenant_id, scope, target_id), '1', nx=True, ex=ttl_seconds)
    await redis.sadd(_targets_key(tenant_id), f'{scope}:{target_id}')
    return 'buffered'


async def _post_feishu_push(*, mount_id: uuid.UUID, chat_id: str, text: str, approval_card: dict[str, Any] | None = None, relay_card: dict[str, Any] | None = None, idempotency_key: str | None = None, platform: str | None = None) -> tuple[bool, str]:
    settings = get_settings()
    if len(settings.effective_hermes_key or '') < 32 or not settings.effective_hermes_url:
        return (False, 'feishu_service_unconfigured')
    url = settings.effective_hermes_url + '/internal/push'
    headers = {'Authorization': f'Bearer {settings.effective_hermes_key}'}
    body: dict[str, Any] = {'mount_id': str(mount_id), 'chat_id': chat_id, 'text': redact_text(text)[:3200]}
    if platform:
        body['platform'] = platform
    if approval_card:
        body['approval_card'] = approval_card
    if relay_card:
        body['relay_card'] = relay_card
    if idempotency_key is not None:
        try:
            body['idempotency_key'] = str(uuid.UUID(idempotency_key))
        except (AttributeError, TypeError, ValueError):
            return (False, 'invalid_idempotency_key')
    try:
        async with httpx.AsyncClient(timeout=10.0, trust_env=False) as client:
            resp = await client.post(url, headers=headers, json=body)
        if resp.status_code == 200:
            return (True, 'sent')
        return (False, f'HTTP {resp.status_code}')
    except httpx.HTTPError as exc:
        return (False, redact_text(str(exc))[:120])


async def deliver_feishu_dm_items(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    items: list[dict[str, Any]],
    coalesced: bool,
) -> tuple[str, str]:
    """Re-verify user preference, pairing state, and per-item drawer/asset ACL before pushing DM."""
    pref = await db.scalar(
        select(UserNotificationPreference).where(
            UserNotificationPreference.tenant_id == tenant_id,
            UserNotificationPreference.user_id == user_id,
        )
    )
    if pref is None or not pref.forward_to_feishu_dm:
        return ('suppressed', 'opt_out')
    user = await db.scalar(select(User).where(User.tenant_id == tenant_id, User.id == user_id, User.status == 'active'))
    if user is None:
        return ('suppressed', 'inactive_user')
    pair_row = (
        await db.execute(
            select(ChannelBinding, ExternalIdentityLink)
            .join(ExternalIdentityLink, ExternalIdentityLink.id == ChannelBinding.external_identity_link_id)
            .where(
                ChannelBinding.tenant_id == tenant_id,
                ChannelBinding.platform == 'feishu_dm',
                ChannelBinding.enabled.is_(True),
                ExternalIdentityLink.tenant_id == tenant_id,
                ExternalIdentityLink.user_id == user_id,
                ExternalIdentityLink.platform == 'feishu_dm',
            )
            .order_by(ChannelBinding.id)
        )
    ).first()
    if pair_row is None:
        return ('suppressed', 'unpaired')
    binding = pair_row[0]
    mount_id = binding.primary_broadcaster_mount_id
    if mount_id is None and binding.responder_mount_ids_json:
        try:
            mount_id = uuid.UUID(str(binding.responder_mount_ids_json[0]))
        except ValueError:
            mount_id = None
    if mount_id is None:
        return ('suppressed', 'no_mount')
    mount = await db.scalar(
        select(StewardMount).where(
            StewardMount.tenant_id == tenant_id,
            StewardMount.id == mount_id,
            StewardMount.status == 'active',
            StewardMount.deleted_at.is_(None),
        )
    )
    if mount is None:
        return ('suppressed', 'mount_inactive')

    muted = {str(x) for x in (pref.muted_drawer_ids_json or [])}
    allowed_items: list[dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        raw_did = it.get('drawer_id')
        if raw_did:
            if str(raw_did) in muted:
                continue
            try:
                did = uuid.UUID(str(raw_did))
            except ValueError:
                continue
            drawer = await db.scalar(select(Drawer).where(Drawer.tenant_id == tenant_id, Drawer.id == did, Drawer.status == 'active'))
            if drawer is None:
                continue
            raw_aid = (it.get('context') or {}).get('asset_id') if isinstance(it.get('context'), dict) else None
            if raw_aid:
                try:
                    asset = await db.scalar(select(AssetNode).where(AssetNode.tenant_id == tenant_id, AssetNode.drawer_id == did, AssetNode.id == uuid.UUID(str(raw_aid)), AssetNode.is_deleted.is_(False)))
                except ValueError:
                    asset = None
                if asset is None:
                    continue
                acc = await resolve_asset_access(db, user, drawer, asset)
            else:
                acc = await resolve_drawer_access(db, user, drawer)
            if not acc.allows('view_meta'):
                continue
        allowed_items.append(it)
    if not allowed_items:
        await record_audit(db, action='push.suppressed', target_type='user', target_id=user_id, tenant_id=tenant_id, actor_user_id=user_id, result='denied_acl', detail_json={'channel': 'feishu_dm', 'dropped_count': len(items)})
        return ('suppressed', 'acl_filtered')

    text = format_digest_text(allowed_items, heading='抽屉动态摘要' if coalesced else '抽屉提醒')
    approval_card = None
    relay_card = None
    if len(allowed_items) == 1 and isinstance(allowed_items[0].get('context'), dict):
        maybe_card = allowed_items[0]['context'].get('approval_card')
        if isinstance(maybe_card, dict) and maybe_card.get('short_code'):
            approval_card = maybe_card
        maybe_relay = allowed_items[0]['context'].get('relay_card')
        if isinstance(maybe_relay, dict) and maybe_relay.get('short_code'):
            relay_card = maybe_relay
    ok, detail = await _post_feishu_push(mount_id=mount.id, chat_id=binding.external_chat_id, text=text, approval_card=approval_card, relay_card=relay_card)
    action = 'push.coalesced' if coalesced else 'push.delivered'
    await record_audit(
        db,
        action=action if ok else 'push.suppressed',
        target_type='channel_binding',
        target_id=binding.id,
        tenant_id=tenant_id,
        actor_user_id=user_id,
        result='success' if ok else 'failed',
        detail_json={'channel': 'feishu_dm', 'item_count': len(allowed_items), 'detail': detail},
    )
    return ('delivered' if ok else 'failed', detail)


async def deliver_group_items(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    binding_id: uuid.UUID,
    items: list[dict[str, Any]],
    coalesced: bool,
) -> tuple[str, str]:
    """Re-verify group binding gate, non-personal drawer whitelist, and primary broadcaster before sending."""
    binding = await db.scalar(
        select(ChannelBinding).where(
            ChannelBinding.tenant_id == tenant_id,
            ChannelBinding.id == binding_id,
            ChannelBinding.platform.in_(('feishu_group', 'wecom_group')),
        )
    )
    if binding is None or not binding.enabled or not binding.allow_proactive_broadcast:
        return ('suppressed', 'group_gate_closed')
    if binding.primary_broadcaster_mount_id is None:
        return ('suppressed', 'no_broadcaster')
    mount = await db.scalar(
        select(StewardMount).where(
            StewardMount.tenant_id == tenant_id,
            StewardMount.id == binding.primary_broadcaster_mount_id,
            StewardMount.status == 'active',
            StewardMount.deleted_at.is_(None),
        )
    )
    if mount is None:
        return ('suppressed', 'broadcaster_inactive')

    whitelist = {str(x) for x in (binding.bound_drawer_ids_json or [])}
    access = None
    allowed_items: list[dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        raw_did = it.get('drawer_id')
        if not raw_did or str(raw_did) not in whitelist:
            continue
        try:
            did = uuid.UUID(str(raw_did))
        except ValueError:
            continue
        # Double-lock: NEVER broadcast personal private drawer info into any group chat.
        drawer = await db.scalar(
            select(Drawer).where(
                Drawer.tenant_id == tenant_id,
                Drawer.id == did,
                Drawer.status == 'active',
                Drawer.drawer_type != 'personal',
            )
        )
        if drawer is None:
            continue
        if access is None:
            try:
                principal, access = await authority(db, tenant_id, StewardResolveContextIn(
                    platform=binding.platform, target_mount_id=mount.id,
                    external_chat_id=binding.external_chat_id, sender_external_id='broadcast'), broadcast=True)
            except HTTPException:
                return ('suppressed', 'broadcaster_not_authorized')
        if did not in access.drawer_ids_for('file:read'):
            continue
        ctx = it.get('context') or {}
        if not isinstance(ctx, dict):
            continue
        visible = True
        for field, model in (('asset_id', AssetNode), ('wiki_page_id', WikiPage)):
            if field in ctx:
                try:
                    target = uuid.UUID(str(ctx[field]))
                except ValueError:
                    visible = False
                    break
                clause = await access.collection_filter(db, model, 'file:read')
                if not await db.scalar(select(model.id).where(model.id == target, model.drawer_id == did, clause)):
                    visible = False
                    break
        if visible:
            allowed_items.append(it)
    if not allowed_items:
        await record_audit(db, action='push.suppressed', target_type='channel_binding', target_id=binding.id, tenant_id=tenant_id, result='denied_acl', detail_json={'channel': binding.platform, 'dropped_count': len(items)})
        return ('suppressed', 'whitelist_filtered')

    if binding.platform != 'feishu_group':
        return ('suppressed', 'platform_not_connected')
    text = format_digest_text(allowed_items, heading='群知识库变更摘要' if coalesced else '群知识库提醒')
    started = datetime.now(timezone.utc)
    text = redact_text(text)[:3200]
    retry_key = str(uuid.uuid4())
    ok, detail = await _post_feishu_push(mount_id=mount.id, chat_id=binding.external_chat_id, text=text, idempotency_key=retry_key)
    dedupe = f"coalesce:{uuid.uuid4().hex[:16]}"
    db.add(
        ChannelDeliveryLog(
            tenant_id=tenant_id,
            binding_id=binding.id,
            mount_id=mount.id,
            platform=binding.platform,
            external_chat_id=binding.external_chat_id,
            kind='broadcast',
            event_id=str(allowed_items[0].get('event_id') or '')[:128] or None,
            dedupe_key=dedupe,
            status='sent' if ok else 'failed',
            summary=text[:500],
            retry_payload_json=None if ok else {
                'started': started.isoformat(),
                'token': str(principal.agent_token.id),
                'grant': str(access.grant_ids['file:read']),
                'items': [{'drawer_id': str(item['drawer_id']), 'context': {
                    k: str(v) for k, v in (item.get('context') or {}).items()
                    if k in ('asset_id', 'wiki_page_id')
                }} for item in allowed_items],
            },
            retry_text=None if ok else text,
            retry_idempotency_key=None if ok else retry_key,
            error=None if ok else detail[:500],
            delivered_at=datetime.now(timezone.utc) if ok else None,
        )
    )
    await record_audit(
        db,
        action='push.coalesced' if (ok and coalesced) else ('push.delivered' if ok else 'push.suppressed'),
        target_type='channel_binding',
        target_id=binding.id,
        tenant_id=tenant_id, actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode, agent_token_id=principal.agent_token.id,
        delegation_grant_id=access.grant_ids['file:read'],
        result='success' if ok else 'failed',
        detail_json={'channel': binding.platform, 'item_count': len(allowed_items), 'detail': detail},
    )
    return ('delivered' if ok else 'failed', detail)


async def retry_group_delivery(db: AsyncSession, *, source: ChannelDeliveryLog) -> tuple[str, str]:
    """Recheck the source broadcast's exact ACL context before reusing its Feishu idempotency key."""
    if (source.platform != 'feishu_group' or source.kind != 'broadcast'
            or not isinstance(source.retry_payload_json, dict)
            or not source.retry_payload_json or not source.retry_text or not source.retry_idempotency_key):
        return ('suppressed', 'delivery_not_replayable')
    try:
        uuid.UUID(source.retry_idempotency_key)
        payload = source.retry_payload_json
        started = datetime.fromisoformat(payload['started'])
        if started.tzinfo is None or not isinstance(payload.get('items'), list) or not payload['items']:
            return ('suppressed', 'invalid_retry_payload')
    except (KeyError, TypeError, ValueError):
        return ('suppressed', 'invalid_idempotency_key')
    if not timedelta(0) <= datetime.now(timezone.utc) - started < timedelta(minutes=55):
        return ('suppressed', 'retry_window_expired')
    binding = await db.scalar(select(ChannelBinding).where(
        ChannelBinding.tenant_id == source.tenant_id, ChannelBinding.id == source.binding_id,
        ChannelBinding.platform == 'feishu_group', ChannelBinding.external_chat_id == source.external_chat_id,
        ChannelBinding.enabled.is_(True), ChannelBinding.allow_proactive_broadcast.is_(True),
    ).execution_options(populate_existing=True))
    if binding is None or binding.primary_broadcaster_mount_id != source.mount_id:
        return ('suppressed', 'binding_or_destination_changed')
    if is_in_quiet_hours(binding.quiet_hours_json):
        return ('suppressed', 'quiet_hours')
    mount = await db.scalar(select(StewardMount).where(
        StewardMount.tenant_id == source.tenant_id, StewardMount.id == source.mount_id,
        StewardMount.status == 'active', StewardMount.deleted_at.is_(None),
    ).execution_options(populate_existing=True))
    if mount is None:
        return ('suppressed', 'broadcaster_inactive')
    try:
        principal, access = await authority(db, source.tenant_id, StewardResolveContextIn(
            platform=binding.platform, target_mount_id=mount.id,
            external_chat_id=binding.external_chat_id, sender_external_id='broadcast'), broadcast=True)
    except HTTPException:
        return ('suppressed', 'broadcaster_not_authorized')
    whitelist = {str(x) for x in (binding.bound_drawer_ids_json or [])}
    if (payload.get('token') != str(principal.agent_token.id)
            or payload.get('grant') != str(access.grant_ids.get('file:read'))):
        return ('suppressed', 'authorization_changed')
    for item in payload['items']:
        if not isinstance(item, dict) or not item.get('drawer_id') or str(item['drawer_id']) not in whitelist:
            return ('suppressed', 'drawer_not_bound')
        try:
            drawer_id = uuid.UUID(str(item['drawer_id']))
        except ValueError:
            return ('suppressed', 'invalid_drawer')
        drawer = await db.scalar(select(Drawer).where(
            Drawer.tenant_id == source.tenant_id, Drawer.id == drawer_id,
            Drawer.status == 'active', Drawer.drawer_type != 'personal',
        ))
        if drawer is None or drawer_id not in access.drawer_ids_for('file:read'):
            return ('suppressed', 'drawer_access_revoked')
        context = item.get('context') if isinstance(item.get('context'), dict) else {}
        for field, model in (('asset_id', AssetNode), ('wiki_page_id', WikiPage)):
            if field not in context:
                continue
            try:
                target_id = uuid.UUID(str(context[field]))
            except ValueError:
                return ('suppressed', 'invalid_content_reference')
            clause = await access.collection_filter(db, model, 'file:read')
            if not await db.scalar(select(model.id).where(model.id == target_id, model.drawer_id == drawer_id, clause)):
                return ('suppressed', 'content_access_revoked')
    ok, detail = await _post_feishu_push(
        mount_id=mount.id, chat_id=binding.external_chat_id, text=source.retry_text,
        idempotency_key=source.retry_idempotency_key,
    )
    await record_audit(db, action='channel.delivery_retry', target_type='channel_delivery',
        target_id=source.id, actor_user_id=principal.user.id, auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id, delegation_grant_id=access.grant_ids['file:read'],
        detail_json={'source_delivery_id': str(source.id), 'binding_id': str(binding.id), 'status': 'sent' if ok else 'failed'})
    return ('delivered' if ok else 'failed', detail)


FLUSH_BUFFER_LUA = """
if redis.call('exists', KEYS[2]) == 1 then return {} end
local items = redis.call('lrange', KEYS[1], 0, -1)
redis.call('del', KEYS[1])
redis.call('srem', KEYS[3], ARGV[1])
return items
"""

async def flush_due_buffers(db: AsyncSession, *, now: datetime | None = None, redis_client: Any = None) -> dict[str, int]:
    """Flush buffered push items whose cooldown window expired and quiet hours ended."""
    stats = {'delivered': 0, 'suppressed': 0, 'failed': 0}
    if redis_client is None:
        return stats
    tenant_id = get_current_tenant_id()
    now_utc = _ensure_utc(now)
    targets = await redis_client.smembers(_targets_key(tenant_id))
    if not targets:
        return stats
    for entry in sorted(targets):
        if ':' not in entry:
            await redis_client.srem(_targets_key(tenant_id), entry)
            continue
        scope, target_id = entry.split(':', 1)
        if await redis_client.exists(_cooldown_key(tenant_id, scope, target_id)):
            continue
        try:
            tid = uuid.UUID(target_id)
        except ValueError:
            await redis_client.srem(_targets_key(tenant_id), entry)
            continue
        quiet_hours: dict[str, Any] | None = None
        if scope == 'group':
            binding = await db.scalar(select(ChannelBinding).where(ChannelBinding.tenant_id == tenant_id, ChannelBinding.id == tid))
            quiet_hours = binding.quiet_hours_json if binding else None
        elif scope == 'user_feishu_dm':
            pref = await db.scalar(select(UserNotificationPreference).where(UserNotificationPreference.tenant_id == tenant_id, UserNotificationPreference.user_id == tid))
            quiet_hours = pref.quiet_hours_json if pref else None
        if is_in_quiet_hours(quiet_hours, now_utc):
            continue
        bkey = _buffer_key(tenant_id, scope, target_id)
        ckey = _cooldown_key(tenant_id, scope, target_id)
        raw_items = None
        eval_fn = getattr(redis_client, 'eval', None)
        if eval_fn is not None:
            try:
                raw_items = await eval_fn(FLUSH_BUFFER_LUA, 3, bkey, ckey, _targets_key(tenant_id), entry)
            except (AttributeError, NotImplementedError):
                raw_items = None
            except Exception:
                logger.exception('Atomic push buffer pop unavailable for %s; leaving buffer untouched', entry)
                continue
        if raw_items is None:
            raw_items = await redis_client.lrange(bkey, 0, -1)
            await redis_client.delete(bkey)
            await redis_client.srem(_targets_key(tenant_id), entry)
        items: list[dict[str, Any]] = []
        for raw in raw_items or []:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    items.append(parsed)
            except ValueError:
                continue
        if not items:
            continue
        try:
            if scope == 'group':
                status_str, _ = await deliver_group_items(db, tenant_id=tenant_id, binding_id=tid, items=items, coalesced=len(items) > 1)
            elif scope == 'user_feishu_dm':
                status_str, _ = await deliver_feishu_dm_items(db, tenant_id=tenant_id, user_id=tid, items=items, coalesced=len(items) > 1)
            else:
                continue
        except Exception:
            logger.exception('Push flush delivery failed for %s; requeueing %d item(s)', entry, len(items))
            for raw in raw_items or []:
                await redis_client.rpush(bkey, raw)
            await redis_client.sadd(_targets_key(tenant_id), entry)
            await redis_client.set(ckey, '1', ex=60)
            continue
        if status_str == 'failed':
            for raw in raw_items or []:
                await redis_client.rpush(bkey, raw)
            await redis_client.sadd(_targets_key(tenant_id), entry)
            await redis_client.set(ckey, '1', ex=60)
        stats[status_str] = stats.get(status_str, 0) + 1
    if any(stats.values()):
        await db.commit()
    return stats
