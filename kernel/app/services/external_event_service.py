"""External business service event subscriptions: HMAC-SHA256 Webhook delivery, retry backoff & SSE."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redaction import redact_text
from app.core.security import decrypt_secret
from app.models.drawer import Drawer
from app.models.registry import ExternalEventDelivery, ExternalEventSubscription
from app.services.event_service import _resolve_pinned_target

logger = logging.getLogger(__name__)
_DISABLED_STRIP_KEYS = frozenset({'summary', 'content', 'excerpt', 'body', 'text', 'snippet'})


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def sign_external_event(secret: str, timestamp: int, event_id: str, body_bytes: bytes) -> str:
    msg = f'{timestamp}.{event_id}.'.encode('utf-8') + body_bytes
    return hmac.new(secret.encode('utf-8'), msg, hashlib.sha256).hexdigest()


def verify_external_event_signature(
    secret: str,
    timestamp: int,
    event_id: str,
    body_bytes: bytes,
    signature_header: str,
) -> bool:
    if not secret or not signature_header or not signature_header.startswith('sha256='):
        return False
    expected = f'sha256={sign_external_event(secret, timestamp, event_id, body_bytes)}'
    return hmac.compare_digest(expected, signature_header.strip())


def _sanitize_for_disabled_drawer(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        k: v
        for k, v in payload.items()
        if k.lower() not in _DISABLED_STRIP_KEYS
    }


async def publish_external_event(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    event_type: str,
    drawer_id: uuid.UUID | None = None,
    payload: dict[str, Any] | None = None,
) -> list[ExternalEventDelivery]:
    """Queue outbound external-service deliveries while strictly enforcing personal/disabled privacy."""
    clean_payload: dict[str, Any] = dict(payload or {})
    clean_payload.setdefault('event_type', event_type)
    clean_payload.setdefault('occurred_at', utcnow().isoformat())
    if drawer_id is not None:
        clean_payload.setdefault('drawer_id', str(drawer_id))
        drawer = await db.scalar(
            select(Drawer).where(Drawer.tenant_id == tenant_id, Drawer.id == drawer_id)
        )
        if drawer is not None:
            if drawer.drawer_type == 'personal':
                return []
            if drawer.ai_privacy_mode == 'disabled':
                clean_payload = _sanitize_for_disabled_drawer(clean_payload)

    stmt = select(ExternalEventSubscription).where(
        ExternalEventSubscription.tenant_id == tenant_id,
        ExternalEventSubscription.is_enabled.is_(True),
    )
    if drawer_id is not None:
        stmt = stmt.where(
            or_(
                ExternalEventSubscription.drawer_id.is_(None),
                ExternalEventSubscription.drawer_id == drawer_id,
            )
        )
    else:
        stmt = stmt.where(ExternalEventSubscription.drawer_id.is_(None))

    subs = (await db.execute(stmt)).scalars().all()
    if not subs:
        return []

    created: list[ExternalEventDelivery] = []
    event_id = f'evt_{uuid.uuid4().hex}'
    clean_payload['event_id'] = event_id
    for sub in subs:
        types = [str(t).strip() for t in (sub.event_types_json or []) if str(t).strip()]
        if types and '*' not in types and event_type not in types:
            continue
        delivery = ExternalEventDelivery(
            tenant_id=tenant_id,
            subscription_id=sub.id,
            event_id=event_id,
            event_type=event_type,
            drawer_id=drawer_id,
            payload_json=dict(clean_payload),
            status='pending',
            attempt_count=0,
            max_attempts=3,
        )
        db.add(delivery)
        created.append(delivery)
    if created:
        await db.flush()
    return created


async def deliver_single_external_event(
    db: AsyncSession,
    delivery: ExternalEventDelivery,
    sub: ExternalEventSubscription,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> str:
    """Deliver a single webhook event with HMAC-SHA256 signature and exponential retry backoff."""
    if sub.delivery_mode != 'webhook' or not sub.webhook_url:
        delivery.status = 'delivered'
        delivery.delivered_at = utcnow()
        return delivery.status

    body_bytes = json.dumps(
        {
            'event_id': delivery.event_id,
            'event_type': delivery.event_type,
            'drawer_id': str(delivery.drawer_id) if delivery.drawer_id else None,
            'payload': delivery.payload_json or {},
        },
        ensure_ascii=False,
        separators=(',', ':'),
    ).encode('utf-8')
    ts = int(utcnow().timestamp())
    headers: dict[str, str] = {
        'Content-Type': 'application/json',
        'X-DrawerHub-Event': delivery.event_type,
        'X-DrawerHub-Event-Id': delivery.event_id,
        'X-DrawerHub-Timestamp': str(ts),
    }
    secret = decrypt_secret(sub.signing_secret_encrypted) if sub.signing_secret_encrypted else ''
    if secret:
        headers['X-DrawerHub-Signature'] = (
            f'sha256={sign_external_event(secret, ts, delivery.event_id, body_bytes)}'
        )

    delivery.attempt_count += 1
    try:
        if http_client is not None:
            resp = await http_client.post(sub.webhook_url, content=body_bytes, headers=headers)
        else:
            target_url, pin_headers, extensions = await _resolve_pinned_target(sub.webhook_url)
            req_headers = {**headers, **pin_headers}
            async with httpx.AsyncClient(
                timeout=8.0, trust_env=False, follow_redirects=False
            ) as client:
                resp = await client.post(
                    target_url, content=body_bytes, headers=req_headers, extensions=extensions
                )
        delivery.http_status = resp.status_code
        if 200 <= resp.status_code < 300:
            delivery.status = 'delivered'
            delivery.delivered_at = utcnow()
            delivery.next_retry_at = None
            delivery.last_error = ''
            return 'delivered'
        delivery.last_error = f'HTTP {resp.status_code}'
    except Exception as exc:  # noqa: BLE001
        delivery.last_error = redact_text(str(exc))[:300]

    if delivery.attempt_count < delivery.max_attempts:
        backoff_seconds = 30 * (2 ** max(0, delivery.attempt_count - 1))
        delivery.status = 'retrying'
        delivery.next_retry_at = utcnow() + timedelta(seconds=backoff_seconds)
    else:
        delivery.status = 'failed'
        delivery.next_retry_at = None
    return delivery.status


async def run_pending_external_event_deliveries(
    db: AsyncSession,
    *,
    limit: int = 50,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, int]:
    """Process pending and due-retry external webhook deliveries for the current tenant."""
    now = utcnow()
    rows = (
        await db.execute(
            select(ExternalEventDelivery, ExternalEventSubscription)
            .join(
                ExternalEventSubscription,
                ExternalEventSubscription.id == ExternalEventDelivery.subscription_id,
            )
            .where(
                ExternalEventSubscription.is_enabled.is_(True),
                ExternalEventSubscription.delivery_mode == 'webhook',
                or_(
                    ExternalEventDelivery.status == 'pending',
                    (ExternalEventDelivery.status == 'retrying')
                    & (ExternalEventDelivery.next_retry_at <= now),
                ),
            )
            .order_by(ExternalEventDelivery.created_at.asc())
            .limit(limit)
        )
    ).all()
    counts = {'delivered': 0, 'retrying': 0, 'failed': 0}
    for delivery, sub in rows:
        result = await deliver_single_external_event(db, delivery, sub, http_client=http_client)
        if result in counts:
            counts[result] += 1
    if rows:
        await db.commit()
    return counts
