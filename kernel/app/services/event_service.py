import asyncio
import hashlib
import hmac
import json
import logging
import smtplib
import uuid
from datetime import datetime, timezone
from email.message import EmailMessage
from urllib.parse import urlsplit, urlunsplit
from functools import lru_cache
from typing import Any
import anyio
import httpx
from redis.asyncio import ConnectionPool, Redis
from sqlalchemy import event as sa_event, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session
from app.core.config import get_settings
from app.core.net_guard import validate_host_resolution
from app.core.redaction import redact_text
from app.core.tenant import get_current_tenant_id
from app.models.asset import AssetNode, AssetShare, AssetVersion, OriginRecord
from app.models.audit import (
    EventDelivery,
    NotificationSubscription,
    UserNotificationEndpoint,
    UserNotificationPreference,
)
from app.models.drawer import Drawer, DrawerGrant
from app.models.org import SubAdminScope, User, UserGroupMember
from app.models.steward import ChannelBinding
from app.services.permission_service import (
    resolve_asset_access,
    resolve_collection_access,
    resolve_drawer_access,
)
from app.services.push_throttle_service import decide_and_enqueue_push

NOTIFY_QUEUE_KEY = 'drawer:notify_queue'
POST_COMMIT_KEY = 'drawerhub_post_commit_effects'
logger = logging.getLogger(__name__)
SMTP_ALLOWED_PORTS = frozenset({25, 465, 587})
NOTIFY_MODES = frozenset({'silent', 'members', 'groups', 'members_and_groups'})


@lru_cache
def _get_redis_pool() -> ConnectionPool:
    settings = get_settings()
    return ConnectionPool.from_url(settings.redis_url, decode_responses=True, max_connections=50)


def get_redis_client() -> Redis:
    return Redis(connection_pool=_get_redis_pool())


def _send_email_sync(cfg: dict[str, Any], subject: str, body_text: str) -> None:
    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = cfg.get('from_email', 'noreply@drawer-hub.local')
    msg['To'] = cfg['to_email']
    msg.set_content(body_text)
    host = cfg['smtp_host']
    port = int(cfg.get('smtp_port', 587))
    if port not in SMTP_ALLOWED_PORTS:
        raise ValueError('smtp port not allowed')
    use_tls = bool(cfg.get('use_tls', True))
    smtp_cls = smtplib.SMTP_SSL if port == 465 else smtplib.SMTP
    with smtp_cls(host, port, timeout=10) as server:
        if use_tls and port != 465:
            server.starttls()
        if cfg.get('username') and cfg.get('password'):
            server.login(cfg['username'], cfg['password'])
        server.send_message(msg)


async def _resolve_pinned_target(url: str) -> tuple[str, dict[str, str], dict[str, Any]]:
    parts = urlsplit(url)
    host = parts.hostname or ''
    port = parts.port or (443 if parts.scheme == 'https' else 80)
    ips = await validate_host_resolution(host, port, allow_private=False)
    if not ips:
        return (url, {}, {})
    ip_host = f'[{ips[0]}]' if ':' in ips[0] else ips[0]
    netloc = f'{ip_host}:{parts.port}' if parts.port else ip_host
    pinned = urlunsplit((parts.scheme, netloc, parts.path or '/', parts.query, ''))
    return (pinned, {'Host': parts.netloc.rsplit('@', 1)[-1]}, {'sni_hostname': host})


async def _dispatch_to_endpoint(
    endpoint: UserNotificationEndpoint, payload: dict[str, Any]
) -> tuple[str, str]:
    cfg = endpoint.target_config_json or {}
    try:
        if endpoint.channel_type == 'webhook':
            url = cfg.get('url')
            if not url:
                return ('failed', 'missing webhook url')
            target_url, pin_headers, extensions = await _resolve_pinned_target(str(url))
            body_bytes = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            headers = {'Content-Type': 'application/json', **pin_headers}
            secret = cfg.get('secret')
            if secret:
                sig = hmac.new(str(secret).encode('utf-8'), body_bytes, hashlib.sha256).hexdigest()
                headers['X-DrawerHub-Signature'] = f'sha256={sig}'
            async with httpx.AsyncClient(
                timeout=8.0, trust_env=False, follow_redirects=False
            ) as client:
                r = await client.post(
                    target_url, content=body_bytes, headers=headers, extensions=extensions
                )
                return (
                    'delivered' if 200 <= r.status_code < 300 else 'failed',
                    f'HTTP {r.status_code}',
                )
        if endpoint.channel_type == 'feishu_bot':
            url = cfg.get('webhook_url')
            if not url:
                return ('failed', 'missing feishu webhook_url')
            target_url, pin_headers, extensions = await _resolve_pinned_target(str(url))
            text = f"【企业抽屉协同通知】{payload.get('summary', '')}\n事件: {payload.get('event_type')}"
            async with httpx.AsyncClient(
                timeout=8.0, trust_env=False, follow_redirects=False
            ) as client:
                r = await client.post(
                    target_url,
                    json={'msg_type': 'text', 'content': {'text': text}},
                    headers=pin_headers or None,
                    extensions=extensions,
                )
                return (
                    'delivered' if 200 <= r.status_code < 300 else 'failed',
                    f'HTTP {r.status_code}',
                )
        if endpoint.channel_type == 'email':
            if not cfg.get('smtp_host') or not cfg.get('to_email'):
                return ('failed', 'incomplete smtp config')
            port = int(cfg.get('smtp_port', 587))
            if port not in SMTP_ALLOWED_PORTS:
                return ('failed', 'smtp port not allowed')
            await validate_host_resolution(str(cfg.get('smtp_host')), port, allow_private=True)
            await anyio.to_thread.run_sync(
                _send_email_sync,
                cfg,
                f"[DrawerHub] {payload.get('event_type')}",
                payload.get('summary', ''),
            )
            return ('delivered', 'sent')
        return ('skipped', 'unknown channel')
    except Exception as exc:
        return ('failed', redact_text(str(exc))[:200])


async def _recipient_still_allowed(
    db: AsyncSession, *, tenant_id: uuid.UUID, recipient_user_id: uuid.UUID, payload: dict[str, Any]
) -> bool:
    recipient = await db.scalar(
        select(User).where(
            User.tenant_id == tenant_id, User.id == recipient_user_id, User.status == 'active'
        )
    )
    if recipient is None:
        return False
    raw_drawer = payload.get('drawer_id')
    if not raw_drawer:
        return True
    try:
        drawer_id = uuid.UUID(str(raw_drawer))
    except ValueError:
        return False
    drawer = await db.scalar(
        select(Drawer).where(
            Drawer.tenant_id == tenant_id, Drawer.id == drawer_id, Drawer.status == 'active'
        )
    )
    if drawer is None:
        return False
    context = payload.get('context') if isinstance(payload.get('context'), dict) else {}
    raw_asset = context.get('asset_id')
    if raw_asset:
        try:
            asset_id = uuid.UUID(str(raw_asset))
        except ValueError:
            return False
        asset = await db.scalar(
            select(AssetNode).where(
                AssetNode.tenant_id == tenant_id,
                AssetNode.id == asset_id,
                AssetNode.is_deleted.is_(False),
            )
        )
        if asset is None or asset.drawer_id != drawer.id:
            return False
        acc = await resolve_asset_access(db, recipient, drawer, asset)
        return acc.allows('view_meta')
    acc = await resolve_drawer_access(db, recipient, drawer)
    return acc.allows('view_meta')


async def process_notification_delivery(
    db: AsyncSession, *, delivery_id: uuid.UUID, endpoint_id: uuid.UUID, payload: dict[str, Any]
) -> dict[str, str]:
    """Executed asynchronously by worker.py so slow Webhook/Feishu/SMTP calls never block API latency."""
    tenant_id = get_current_tenant_id()
    delivery = (
        await db.execute(
            select(EventDelivery)
            .where(EventDelivery.tenant_id == tenant_id, EventDelivery.id == delivery_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    endpoint = (
        await db.execute(
            select(UserNotificationEndpoint).where(
                UserNotificationEndpoint.tenant_id == tenant_id,
                UserNotificationEndpoint.id == endpoint_id,
            )
        )
    ).scalar_one_or_none()
    if delivery is None:
        return {'status': 'skipped'}
    if delivery.delivery_status == 'delivered':
        return {'status': 'skipped', 'detail': 'already_delivered'}
    if (
        endpoint is None
        or (not endpoint.is_enabled)
        or not (
            await _recipient_still_allowed(
                db,
                tenant_id=tenant_id,
                recipient_user_id=delivery.recipient_user_id,
                payload=payload,
            )
        )
    ):
        delivery.delivery_status = 'skipped'
        await db.commit()
        return {'status': 'skipped', 'detail': 'endpoint_or_acl_revoked'}
    status_str, detail = await _dispatch_to_endpoint(endpoint, payload)
    delivery.retry_count += 1
    delivery.delivery_status = status_str
    if status_str == 'delivered':
        delivery.delivered_at = datetime.now(timezone.utc)
    await db.commit()
    if status_str == 'failed' and delivery.retry_count < 3:
        await asyncio.sleep(min(2, delivery.retry_count))
        try:
            r = get_redis_client()
            await r.rpush(
                NOTIFY_QUEUE_KEY,
                json.dumps(
                    {
                        'tenant_id': str(tenant_id),
                        'delivery_id': str(delivery_id),
                        'endpoint_id': str(endpoint_id),
                        'payload': payload,
                    }
                ),
            )
            await r.aclose()
        except Exception:
            logger.exception('Failed to requeue notification delivery %s', delivery_id)
    return {'status': status_str, 'detail': detail}


async def _run_event_side_effects(
    *,
    tenant_id: str,
    sse_messages: list[tuple[str, str]],
    queued_external: list[tuple[str, str]],
    dm_candidates: list[tuple[str, int, Any]],
    group_bindings: list[tuple[str, int, str, Any, bool]],
    payload: dict[str, Any],
    now_iso: str,
) -> None:
    redis_conn = None
    try:
        redis_conn = get_redis_client()
        for channel_key, raw_msg in sse_messages:
            await redis_conn.publish(channel_key, raw_msg)
        for delivery_id, endpoint_id in queued_external:
            await redis_conn.rpush(
                NOTIFY_QUEUE_KEY,
                json.dumps(
                    {
                        'tenant_id': tenant_id,
                        'delivery_id': delivery_id,
                        'endpoint_id': endpoint_id,
                        'payload': payload,
                    },
                    ensure_ascii=False,
                ),
            )
        now_dt = datetime.fromisoformat(now_iso)
        for uid, window_minutes, quiet_hours in dm_candidates:
            decision = await decide_and_enqueue_push(
                redis_conn,
                tenant_id=uuid.UUID(tenant_id),
                scope='user_feishu_dm',
                target_id=uid,
                item=payload,
                window_minutes=window_minutes,
                overflow_policy='coalesce_digest',
                quiet_hours=quiet_hours,
                urgent_bypass=True,
                now=now_dt,
            )
            if decision == 'send_now':
                await redis_conn.rpush(
                    NOTIFY_QUEUE_KEY,
                    json.dumps(
                        {
                            'kind': 'feishu_dm_immediate',
                            'tenant_id': tenant_id,
                            'user_id': uid,
                            'payload': payload,
                        },
                        ensure_ascii=False,
                    ),
                )
        for (
            binding_id,
            window_minutes,
            overflow_policy,
            quiet_hours,
            urgent_bypass,
        ) in group_bindings:
            decision = await decide_and_enqueue_push(
                redis_conn,
                tenant_id=uuid.UUID(tenant_id),
                scope='group',
                target_id=binding_id,
                item=payload,
                window_minutes=window_minutes,
                overflow_policy=overflow_policy,
                quiet_hours=quiet_hours,
                urgent_bypass=urgent_bypass,
                now=now_dt,
            )
            if decision == 'send_now':
                await redis_conn.rpush(
                    NOTIFY_QUEUE_KEY,
                    json.dumps(
                        {
                            'kind': 'group_immediate',
                            'tenant_id': tenant_id,
                            'binding_id': binding_id,
                            'payload': payload,
                        },
                        ensure_ascii=False,
                    ),
                )
    except Exception:
        logger.exception('Post-commit event side effects failed (DB rows already committed)')
    finally:
        if redis_conn is not None:
            try:
                await redis_conn.aclose()
            except Exception:
                pass


async def _run_post_commit_effects(effects: list[tuple[Any, dict[str, Any]]]) -> None:
    for fn, kwargs in effects:
        try:
            await fn(**kwargs)
        except Exception:
            logger.exception('Post-commit effect failed: %s', getattr(fn, '__name__', fn))


@sa_event.listens_for(Session, 'after_commit')
def _fire_post_commit_effects(session: Session) -> None:
    effects = session.info.pop(POST_COMMIT_KEY, None)
    if not effects:
        return
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_run_post_commit_effects(effects))
    except RuntimeError:
        logger.warning('No running loop to dispatch %d post-commit effect(s)', len(effects))


@sa_event.listens_for(Session, 'after_rollback')
def _clear_post_commit_effects(session: Session) -> None:
    session.info.pop(POST_COMMIT_KEY, None)


async def publish_event(
    db: AsyncSession,
    *,
    event_type: str,
    summary: str,
    recipient_user_ids: list[uuid.UUID],
    drawer_id: uuid.UUID | None = None,
    context: dict[str, Any] | None = None,
    suggested_actions: list[dict[str, Any]] | None = None,
    urgency: str = 'normal',
    notify_mode: str = 'members',
    allow_in_app: bool = True,
    allow_feishu_dm: bool = True,
) -> str:
    """Persist EventDelivery rows, publish over Redis SSE immediately, and route external/DM/group pushes through throttle."""
    tenant_id = get_current_tenant_id()
    event_id = f'evt_{uuid.uuid4().hex[:12]}'
    mode = notify_mode if notify_mode in NOTIFY_MODES else 'members'
    if mode == 'silent':
        return event_id
    payload: dict[str, Any] = {
        'event_id': event_id,
        'event_type': event_type,
        'summary': summary,
        'urgency': urgency,
        'drawer_id': str(drawer_id) if drawer_id else None,
        'context': context or {},
        'suggested_actions': suggested_actions or [],
        'occurred_at': datetime.now(timezone.utc).isoformat(),
    }
    send_members = mode in ('members', 'members_and_groups')
    send_groups = mode in ('groups', 'members_and_groups') and drawer_id is not None
    unique_recipients = list(dict.fromkeys(recipient_user_ids)) if send_members else []
    if not unique_recipients and not send_groups:
        return event_id
    subs_by_user: dict[uuid.UUID, list[NotificationSubscription]] = {}
    eps_by_user: dict[uuid.UUID, list[UserNotificationEndpoint]] = {}
    prefs_by_user: dict[uuid.UUID, UserNotificationPreference] = {}
    if unique_recipients:
        all_subs = (
            (
                await db.execute(
                    select(NotificationSubscription).where(
                        NotificationSubscription.tenant_id == tenant_id,
                        NotificationSubscription.user_id.in_(unique_recipients),
                        NotificationSubscription.is_enabled.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
        for s in all_subs:
            subs_by_user.setdefault(s.user_id, []).append(s)
        all_eps = (
            (
                await db.execute(
                    select(UserNotificationEndpoint).where(
                        UserNotificationEndpoint.tenant_id == tenant_id,
                        UserNotificationEndpoint.user_id.in_(unique_recipients),
                        UserNotificationEndpoint.is_enabled.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
        for ep in all_eps:
            eps_by_user.setdefault(ep.user_id, []).append(ep)
        all_prefs = (
            (
                await db.execute(
                    select(UserNotificationPreference).where(
                        UserNotificationPreference.tenant_id == tenant_id,
                        UserNotificationPreference.user_id.in_(unique_recipients),
                    )
                )
            )
            .scalars()
            .all()
        )
        prefs_by_user = {p.user_id: p for p in all_prefs}
    now = datetime.now(timezone.utc)
    sse_messages: list[tuple[str, str]] = []
    queued_external: list[tuple[EventDelivery, UserNotificationEndpoint]] = []
    dm_candidates: list[tuple[uuid.UUID, UserNotificationPreference]] = []
    for uid in unique_recipients:
        subs = subs_by_user.get(uid, [])
        pref = prefs_by_user.get(uid)
        if urgency == 'normal':
            if (
                drawer_id
                and pref is not None
                and str(drawer_id) in {str(x) for x in (pref.muted_drawer_ids_json or [])}
            ):
                continue
            if subs and drawer_id:
                matching = [s for s in subs if s.drawer_id is None or s.drawer_id == drawer_id]
                if not matching:
                    continue
                kw_filters = [k for s in matching for k in s.keywords_json or [] if str(k).strip()]
                if kw_filters and (
                    not any((str(k).lower() in summary.lower() for k in kw_filters))
                ):
                    continue
            elif not subs and pref is not None and not pref.receive_normal_events:
                continue
        if allow_in_app:
            sse_delivery = EventDelivery(
                tenant_id=tenant_id,
                event_id=event_id,
                event_type=event_type,
                recipient_user_id=uid,
                channel='sse',
                payload_json=payload,
                delivery_status='delivered',
                is_read=False,
                delivered_at=now,
            )
            db.add(sse_delivery)
            sse_messages.append((f'user_events:{uid}', json.dumps(payload, ensure_ascii=False)))
            for ep in eps_by_user.get(uid, []):
                ext_delivery = EventDelivery(
                    tenant_id=tenant_id,
                    event_id=event_id,
                    event_type=event_type,
                    recipient_user_id=uid,
                    channel=ep.channel_type,
                    payload_json=payload,
                    delivery_status='queued',
                    is_read=True,
                )
                db.add(ext_delivery)
                queued_external.append((ext_delivery, ep))
        if allow_feishu_dm and pref is not None and pref.forward_to_feishu_dm:
            dm_candidates.append((uid, pref))
    group_bindings: list[ChannelBinding] = []
    if send_groups and drawer_id is not None:
        drw = await db.scalar(
            select(Drawer).where(
                Drawer.tenant_id == tenant_id, Drawer.id == drawer_id, Drawer.status == 'active'
            )
        )
        # Double-lock: NEVER broadcast personal private drawers to any group chat.
        if drw is not None and drw.drawer_type != 'personal':
            candidates = (
                (
                    await db.execute(
                        select(ChannelBinding).where(
                            ChannelBinding.tenant_id == tenant_id,
                            ChannelBinding.platform == 'feishu_group',
                            ChannelBinding.enabled.is_(True),
                            ChannelBinding.allow_proactive_broadcast.is_(True),
                        )
                    )
                )
                .scalars()
                .all()
            )
            drawer_key = str(drawer_id)
            group_bindings = [
                b
                for b in candidates
                if drawer_key in {str(x) for x in (b.bound_drawer_ids_json or [])}
            ]
    try:
        from app.services.external_event_service import publish_external_event

        await publish_external_event(
            db,
            tenant_id=tenant_id,
            event_type=event_type,
            drawer_id=drawer_id,
            payload={
                'summary': summary,
                'context': dict(context or {}),
                'urgency': urgency,
            },
        )
    except Exception:  # noqa: BLE001
        logger.exception('Failed to queue external event deliveries for %s', event_type)
    await db.flush()
    effect_kwargs = {
        'tenant_id': str(tenant_id),
        'sse_messages': sse_messages,
        'queued_external': [(str(ext_deliv.id), str(ep.id)) for ext_deliv, ep in queued_external],
        'dm_candidates': [
            (str(uid), int(pref.throttle_window_minutes or 0), pref.quiet_hours_json)
            for uid, pref in dm_candidates
        ],
        'group_bindings': [
            (
                str(b.id),
                int(b.throttle_window_minutes or 0),
                b.overflow_policy,
                b.quiet_hours_json,
                bool(b.urgent_bypass),
            )
            for b in group_bindings
        ],
        'payload': payload,
        'now_iso': now.isoformat(),
    }
    info = getattr(db, 'info', None)
    if isinstance(info, dict):
        info.setdefault(POST_COMMIT_KEY, []).append((_run_event_side_effects, effect_kwargs))
    else:
        await _run_event_side_effects(**effect_kwargs)
    return event_id


async def resolve_drawer_approver_ids(
    db: AsyncSession, drawer_id: uuid.UUID, owner_user_id: uuid.UUID, drawer_type: str
) -> list[uuid.UUID]:
    """Determine who should receive actionable approval notifications for a drawer."""
    tenant_id = get_current_tenant_id()
    approvers: list[uuid.UUID] = [owner_user_id]
    if drawer_type in ('company_public', 'department'):
        super_admins = (
            (
                await db.execute(
                    select(User.id).where(
                        User.tenant_id == tenant_id,
                        User.global_role == 'super_admin',
                        User.status == 'active',
                    )
                )
            )
            .scalars()
            .all()
        )
        approvers.extend(super_admins)
        sub_admins = (
            (
                await db.execute(
                    select(SubAdminScope.user_id).where(
                        SubAdminScope.tenant_id == tenant_id,
                        SubAdminScope.scope_type == 'drawer',
                        SubAdminScope.target_id == drawer_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        approvers.extend(sub_admins)
    maintainers = (
        (
            await db.execute(
                select(DrawerGrant.subject_id).where(
                    DrawerGrant.tenant_id == tenant_id,
                    DrawerGrant.drawer_id == drawer_id,
                    DrawerGrant.subject_type == 'user',
                    DrawerGrant.role.in_(['owner', 'maintainer']),
                )
            )
        )
        .scalars()
        .all()
    )
    approvers.extend(maintainers)
    return list(dict.fromkeys(approvers))


async def resolve_related_recipients(
    db: AsyncSession,
    *,
    drawer: Drawer,
    actor_user_id: uuid.UUID | None = None,
    asset: AssetNode | None = None,
    collection_id: uuid.UUID | None = None,
    extra_user_ids: list[uuid.UUID] | None = None,
    exclude_actor: bool = True,
    include_org_open_all: bool = False,
) -> list[uuid.UUID]:
    """Resolve ACL-verified users related to a drawer/asset update (collaborators, origin author, editors, shares, subscribers)."""
    now = datetime.now(timezone.utc)
    tenant_id = get_current_tenant_id()
    candidate_ids: set[uuid.UUID] = {drawer.owner_user_id}
    if extra_user_ids:
        candidate_ids.update(extra_user_ids)
    if drawer.drawer_type in ('company_public', 'department'):
        sub_admins = (
            (
                await db.execute(
                    select(SubAdminScope.user_id).where(
                        SubAdminScope.tenant_id == tenant_id,
                        SubAdminScope.scope_type == 'drawer',
                        SubAdminScope.target_id == drawer.id,
                    )
                )
            )
            .scalars()
            .all()
        )
        candidate_ids.update(sub_admins)
        subs = (
            (
                await db.execute(
                    select(NotificationSubscription.user_id).where(
                        NotificationSubscription.tenant_id == tenant_id,
                        NotificationSubscription.drawer_id == drawer.id,
                        NotificationSubscription.is_enabled.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
        candidate_ids.update(subs)
        if (
            include_org_open_all
            and drawer.drawer_type == 'company_public'
            and drawer.visibility_mode == 'org_open'
        ):
            org_users = (
                (
                    await db.execute(
                        select(User.id).where(User.tenant_id == tenant_id, User.status == 'active')
                    )
                )
                .scalars()
                .all()
            )
            candidate_ids.update(org_users)
    grants = (
        (
            await db.execute(
                select(DrawerGrant).where(
                    DrawerGrant.tenant_id == tenant_id,
                    DrawerGrant.drawer_id == drawer.id,
                    or_(DrawerGrant.expires_at.is_(None), DrawerGrant.expires_at > now),
                )
            )
        )
        .scalars()
        .all()
    )
    dept_ids: list[uuid.UUID] = []
    group_ids: list[uuid.UUID] = []
    for g in grants:
        if drawer.drawer_type == 'company_public' and drawer.visibility_mode == 'org_open':
            if g.role not in ('owner', 'maintainer'):
                continue
        if g.subject_type == 'user':
            candidate_ids.add(g.subject_id)
        elif g.subject_type == 'department':
            dept_ids.append(g.subject_id)
        elif g.subject_type == 'group':
            group_ids.append(g.subject_id)
    if dept_ids:
        dept_users = (
            (
                await db.execute(
                    select(User.id).where(
                        User.tenant_id == tenant_id,
                        User.department_id.in_(dept_ids),
                        User.status == 'active',
                    )
                )
            )
            .scalars()
            .all()
        )
        candidate_ids.update(dept_users)
    if group_ids:
        grp_users = (
            (
                await db.execute(
                    select(UserGroupMember.user_id).where(
                        UserGroupMember.tenant_id == tenant_id,
                        UserGroupMember.group_id.in_(group_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        candidate_ids.update(grp_users)
    if asset is not None:
        candidate_ids.add(asset.created_by)
        origin = (
            await db.execute(
                select(OriginRecord).where(
                    OriginRecord.tenant_id == tenant_id, OriginRecord.id == asset.origin_id
                )
            )
        ).scalar_one_or_none()
        if origin is not None:
            candidate_ids.add(origin.origin_uploader_id)
        editors = (
            (
                await db.execute(
                    select(AssetVersion.editor_user_id).where(
                        AssetVersion.tenant_id == tenant_id, AssetVersion.asset_id == asset.id
                    )
                )
            )
            .scalars()
            .all()
        )
        candidate_ids.update(editors)
        shares = (
            (
                await db.execute(
                    select(AssetShare.target_user_id).where(
                        AssetShare.tenant_id == tenant_id,
                        AssetShare.asset_id == asset.id,
                        or_(AssetShare.expires_at.is_(None), AssetShare.expires_at > now),
                    )
                )
            )
            .scalars()
            .all()
        )
        candidate_ids.update(shares)
    if exclude_actor and actor_user_id is not None:
        candidate_ids.discard(actor_user_id)
    if not candidate_ids:
        return []
    users = (
        (
            await db.execute(
                select(User).where(
                    User.tenant_id == tenant_id,
                    User.id.in_(list(candidate_ids)),
                    User.status == 'active',
                )
            )
        )
        .scalars()
        .all()
    )
    verified: list[uuid.UUID] = []
    eff_col_id = asset.collection_id if asset is not None else collection_id
    for u in users:
        if asset is not None:
            acc = await resolve_asset_access(db, u, drawer, asset)
        else:
            acc = await resolve_collection_access(db, u, drawer, eff_col_id)
        if acc.allows('view_meta'):
            verified.append(u.id)
    return verified
