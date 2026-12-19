import asyncio
import hashlib
import hmac
import json
import smtplib
import uuid
from datetime import datetime, timezone
from email.message import EmailMessage
from functools import lru_cache
from typing import Any

import anyio
import httpx
from redis.asyncio import ConnectionPool, Redis
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.redaction import redact_text
from app.core.tenant import get_current_tenant_id
from app.models.asset import AssetNode, AssetShare, AssetVersion, OriginRecord
from app.models.audit import EventDelivery, NotificationSubscription, UserNotificationEndpoint
from app.models.drawer import Drawer, DrawerGrant
from app.models.org import SubAdminScope, User, UserGroupMember
from app.services.permission_service import resolve_asset_access, resolve_collection_access

NOTIFY_QUEUE_KEY = "drawer:notify_queue"


@lru_cache
def _get_redis_pool() -> ConnectionPool:
    settings = get_settings()
    return ConnectionPool.from_url(settings.redis_url, decode_responses=True, max_connections=50)


def get_redis_client() -> Redis:
    return Redis(connection_pool=_get_redis_pool())


def _send_email_sync(cfg: dict[str, Any], subject: str, body_text: str) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg.get("from_email", "noreply@drawer-hub.local")
    msg["To"] = cfg["to_email"]
    msg.set_content(body_text)

    host = cfg["smtp_host"]
    port = int(cfg.get("smtp_port", 587))
    use_tls = bool(cfg.get("use_tls", True))
    with smtplib.SMTP(host, port, timeout=10) as server:
        if use_tls:
            server.starttls()
        if cfg.get("username") and cfg.get("password"):
            server.login(cfg["username"], cfg["password"])
        server.send_message(msg)


async def _dispatch_to_endpoint(
    endpoint: UserNotificationEndpoint,
    payload: dict[str, Any],
) -> tuple[str, str]:
    cfg = endpoint.target_config_json or {}
    try:
        if endpoint.channel_type == "webhook":
            url = cfg.get("url")
            if not url:
                return "failed", "missing webhook url"
            body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers = {"Content-Type": "application/json"}
            secret = cfg.get("secret")
            if secret:
                sig = hmac.new(str(secret).encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()
                headers["X-DrawerHub-Signature"] = f"sha256={sig}"
            async with httpx.AsyncClient(timeout=8.0) as client:
                r = await client.post(url, content=body_bytes, headers=headers)
                return ("delivered" if 200 <= r.status_code < 300 else "failed"), f"HTTP {r.status_code}"

        if endpoint.channel_type == "feishu_bot":
            url = cfg.get("webhook_url")
            if not url:
                return "failed", "missing feishu webhook_url"
            text = f"【企业抽屉协同通知】{payload.get('summary', '')}\n事件: {payload.get('event_type')}"
            async with httpx.AsyncClient(timeout=8.0) as client:
                r = await client.post(url, json={"msg_type": "text", "content": {"text": text}})
                return ("delivered" if 200 <= r.status_code < 300 else "failed"), f"HTTP {r.status_code}"

        if endpoint.channel_type == "email":
            if not cfg.get("smtp_host") or not cfg.get("to_email"):
                return "failed", "incomplete smtp config"
            await anyio.to_thread.run_sync(
                _send_email_sync,
                cfg,
                f"[DrawerHub] {payload.get('event_type')}",
                payload.get("summary", ""),
            )
            return "delivered", "sent"

        return "skipped", "unknown channel"
    except Exception as exc:
        return "failed", redact_text(str(exc))[:200]


async def process_notification_delivery(
    db: AsyncSession,
    *,
    delivery_id: uuid.UUID,
    endpoint_id: uuid.UUID,
    payload: dict[str, Any],
) -> dict[str, str]:
    """Executed asynchronously by worker.py so slow Webhook/Feishu/SMTP calls never block API latency."""
    tenant_id = get_current_tenant_id()
    delivery = (
        await db.execute(
            select(EventDelivery).where(
                EventDelivery.tenant_id == tenant_id,
                EventDelivery.id == delivery_id,
            )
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
    if delivery is None or endpoint is None or not endpoint.is_enabled:
        return {"status": "skipped"}

    status_str, detail = await _dispatch_to_endpoint(endpoint, payload)
    delivery.retry_count += 1
    delivery.delivery_status = status_str
    if status_str == "delivered":
        delivery.delivered_at = datetime.now(timezone.utc)
    await db.commit()

    # Bounded async retry (up to 3 total attempts)
    if status_str == "failed" and delivery.retry_count < 3:
        await asyncio.sleep(min(2, delivery.retry_count))
        try:
            r = get_redis_client()
            await r.rpush(
                NOTIFY_QUEUE_KEY,
                json.dumps(
                    {
                        "tenant_id": str(tenant_id),
                        "delivery_id": str(delivery_id),
                        "endpoint_id": str(endpoint_id),
                        "payload": payload,
                    }
                ),
            )
            await r.aclose()
        except Exception:
            pass
    return {"status": status_str, "detail": detail}


async def publish_event(
    db: AsyncSession,
    *,
    event_type: str,
    summary: str,
    recipient_user_ids: list[uuid.UUID],
    drawer_id: uuid.UUID | None = None,
    context: dict[str, Any] | None = None,
    suggested_actions: list[dict[str, Any]] | None = None,
    urgency: str = "normal",
) -> str:
    """Persist EventDelivery rows, publish over Redis SSE immediately, and queue external channels async."""
    tenant_id = get_current_tenant_id()
    event_id = f"evt_{uuid.uuid4().hex[:12]}"
    payload: dict[str, Any] = {
        "event_id": event_id,
        "event_type": event_type,
        "summary": summary,
        "urgency": urgency,
        "drawer_id": str(drawer_id) if drawer_id else None,
        "context": context or {},
        "suggested_actions": suggested_actions or [],
        "occurred_at": datetime.now(timezone.utc).isoformat(),
    }

    unique_recipients = list(dict.fromkeys(recipient_user_ids))
    if not unique_recipients:
        return event_id

    # Batch-fetch subscriptions & external endpoints in 2 queries instead of N+1
    all_subs = (
        await db.execute(
            select(NotificationSubscription).where(
                NotificationSubscription.tenant_id == tenant_id,
                NotificationSubscription.user_id.in_(unique_recipients),
                NotificationSubscription.is_enabled.is_(True),
            )
        )
    ).scalars().all()
    subs_by_user: dict[uuid.UUID, list[NotificationSubscription]] = {}
    for s in all_subs:
        subs_by_user.setdefault(s.user_id, []).append(s)

    all_eps = (
        await db.execute(
            select(UserNotificationEndpoint).where(
                UserNotificationEndpoint.tenant_id == tenant_id,
                UserNotificationEndpoint.user_id.in_(unique_recipients),
                UserNotificationEndpoint.is_enabled.is_(True),
            )
        )
    ).scalars().all()
    eps_by_user: dict[uuid.UUID, list[UserNotificationEndpoint]] = {}
    for ep in all_eps:
        eps_by_user.setdefault(ep.user_id, []).append(ep)

    now = datetime.now(timezone.utc)
    sse_messages: list[tuple[str, str]] = []
    queued_external: list[tuple[EventDelivery, UserNotificationEndpoint]] = []

    for uid in unique_recipients:
        subs = subs_by_user.get(uid, [])
        if subs and drawer_id and urgency == "normal":
            matching = [s for s in subs if s.drawer_id is None or s.drawer_id == drawer_id]
            if not matching:
                continue
            kw_filters = [k for s in matching for k in (s.keywords_json or []) if str(k).strip()]
            if kw_filters and not any(str(k).lower() in summary.lower() for k in kw_filters):
                continue

        sse_delivery = EventDelivery(
            tenant_id=tenant_id,
            event_id=event_id,
            event_type=event_type,
            recipient_user_id=uid,
            channel="sse",
            payload_json=payload,
            delivery_status="delivered",
            is_read=False,
            delivered_at=now,
        )
        db.add(sse_delivery)
        sse_messages.append((f"user_events:{uid}", json.dumps(payload, ensure_ascii=False)))

        for ep in eps_by_user.get(uid, []):
            ext_delivery = EventDelivery(
                tenant_id=tenant_id,
                event_id=event_id,
                event_type=event_type,
                recipient_user_id=uid,
                channel=ep.channel_type,
                payload_json=payload,
                delivery_status="queued",
                is_read=True,  # External delivery log does not duplicate Web inbox unread badge
            )
            db.add(ext_delivery)
            queued_external.append((ext_delivery, ep))

    await db.flush()

    try:
        redis_conn = get_redis_client()
        for channel_key, raw_msg in sse_messages:
            await redis_conn.publish(channel_key, raw_msg)
        for ext_deliv, ep in queued_external:
            await redis_conn.rpush(
                NOTIFY_QUEUE_KEY,
                json.dumps(
                    {
                        "tenant_id": str(tenant_id),
                        "delivery_id": str(ext_deliv.id),
                        "endpoint_id": str(ep.id),
                        "payload": payload,
                    },
                    ensure_ascii=False,
                ),
            )
        await redis_conn.aclose()
    except Exception:
        pass

    return event_id


async def resolve_drawer_approver_ids(
    db: AsyncSession, drawer_id: uuid.UUID, owner_user_id: uuid.UUID, drawer_type: str
) -> list[uuid.UUID]:
    """Determine who should receive actionable approval notifications for a drawer."""
    tenant_id = get_current_tenant_id()
    approvers: list[uuid.UUID] = [owner_user_id]
    if drawer_type in ("company_public", "department"):
        super_admins = (
            await db.execute(
                select(User.id).where(
                    User.tenant_id == tenant_id,
                    User.global_role == "super_admin",
                    User.status == "active",
                )
            )
        ).scalars().all()
        approvers.extend(super_admins)
        sub_admins = (
            await db.execute(
                select(SubAdminScope.user_id).where(
                    SubAdminScope.tenant_id == tenant_id,
                    SubAdminScope.scope_type == "drawer",
                    SubAdminScope.target_id == drawer_id,
                )
            )
        ).scalars().all()
        approvers.extend(sub_admins)
    maintainers = (
        await db.execute(
            select(DrawerGrant.subject_id).where(
                DrawerGrant.tenant_id == tenant_id,
                DrawerGrant.drawer_id == drawer_id,
                DrawerGrant.subject_type == "user",
                DrawerGrant.role.in_(["owner", "maintainer"]),
            )
        )
    ).scalars().all()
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
) -> list[uuid.UUID]:
    """Resolve ACL-verified users related to a drawer/asset update (collaborators, origin author, editors, shares, subscribers)."""
    now = datetime.now(timezone.utc)
    tenant_id = get_current_tenant_id()
    candidate_ids: set[uuid.UUID] = {drawer.owner_user_id}
    if extra_user_ids:
        candidate_ids.update(extra_user_ids)

    # Drawer governance admins & explicit members
    if drawer.drawer_type in ("company_public", "department"):
        sub_admins = (
            await db.execute(
                select(SubAdminScope.user_id).where(
                    SubAdminScope.tenant_id == tenant_id,
                    SubAdminScope.scope_type == "drawer",
                    SubAdminScope.target_id == drawer.id,
                )
            )
        ).scalars().all()
        candidate_ids.update(sub_admins)
        # Active subscribers watching this public/department drawer
        subs = (
            await db.execute(
                select(NotificationSubscription.user_id).where(
                    NotificationSubscription.tenant_id == tenant_id,
                    NotificationSubscription.drawer_id == drawer.id,
                    NotificationSubscription.is_enabled.is_(True),
                )
            )
        ).scalars().all()
        candidate_ids.update(subs)

    # Active DrawerGrants (user / department / group)
    grants = (
        await db.execute(
            select(DrawerGrant).where(
                DrawerGrant.tenant_id == tenant_id,
                DrawerGrant.drawer_id == drawer.id,
                or_(DrawerGrant.expires_at.is_(None), DrawerGrant.expires_at > now),
            )
        )
    ).scalars().all()
    dept_ids: list[uuid.UUID] = []
    group_ids: list[uuid.UUID] = []
    for g in grants:
        # For org_open public drawers, only notify maintainers/owners unless explicitly subscribed/contributing
        if drawer.drawer_type == "company_public" and drawer.visibility_mode == "org_open":
            if g.role not in ("owner", "maintainer"):
                continue
        if g.subject_type == "user":
            candidate_ids.add(g.subject_id)
        elif g.subject_type == "department":
            dept_ids.append(g.subject_id)
        elif g.subject_type == "group":
            group_ids.append(g.subject_id)

    if dept_ids:
        dept_users = (
            await db.execute(
                select(User.id).where(
                    User.tenant_id == tenant_id,
                    User.department_id.in_(dept_ids),
                    User.status == "active",
                )
            )
        ).scalars().all()
        candidate_ids.update(dept_users)
    if group_ids:
        grp_users = (
            await db.execute(
                select(UserGroupMember.user_id).where(
                    UserGroupMember.tenant_id == tenant_id,
                    UserGroupMember.group_id.in_(group_ids),
                )
            )
        ).scalars().all()
        candidate_ids.update(grp_users)

    # Asset-level provenance stakeholders: original creator, node creator, version editors, explicit share recipients
    if asset is not None:
        candidate_ids.add(asset.created_by)
        origin = (
            await db.execute(
                select(OriginRecord).where(
                    OriginRecord.tenant_id == tenant_id,
                    OriginRecord.id == asset.origin_id,
                )
            )
        ).scalar_one_or_none()
        if origin is not None:
            candidate_ids.add(origin.origin_uploader_id)
        editors = (
            await db.execute(
                select(AssetVersion.editor_user_id).where(
                    AssetVersion.tenant_id == tenant_id,
                    AssetVersion.asset_id == asset.id,
                )
            )
        ).scalars().all()
        candidate_ids.update(editors)
        shares = (
            await db.execute(
                select(AssetShare.target_user_id).where(
                    AssetShare.tenant_id == tenant_id,
                    AssetShare.asset_id == asset.id,
                    or_(AssetShare.expires_at.is_(None), AssetShare.expires_at > now),
                )
            )
        ).scalars().all()
        candidate_ids.update(shares)

    if exclude_actor and actor_user_id is not None:
        candidate_ids.discard(actor_user_id)
    if not candidate_ids:
        return []

    # Fail-closed verification: only notify users who currently retain view_meta permission on the target
    users = (
        await db.execute(
            select(User).where(
                User.tenant_id == tenant_id,
                User.id.in_(list(candidate_ids)),
                User.status == "active",
            )
        )
    ).scalars().all()
    verified: list[uuid.UUID] = []
    eff_col_id = asset.collection_id if asset is not None else collection_id
    for u in users:
        if asset is not None:
            acc = await resolve_asset_access(db, u, drawer, asset)
        else:
            acc = await resolve_collection_access(db, u, drawer, eff_col_id)
        if acc.allows("view_meta"):
            verified.append(u.id)
    return verified
