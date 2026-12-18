import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal, require_web_session
from app.db.session import get_db
from app.models.asset import AssetNode
from app.models.audit import EventDelivery, NotificationSubscription, UserNotificationEndpoint
from app.models.drawer import AccessRequest, Drawer
from app.models.steward import StewardMount
from app.models.wiki_and_ai import AgentToken, WikiRevision
from app.schemas.steward import StewardResolveContextIn
from app.services.audit_service import record_audit
from app.services.event_service import get_redis_client, publish_event
from app.services.permission_service import AuthPrincipal, resolve_drawer_access
from app.services.search_service import compute_user_acl_filters
from app.services.steward_service import denied, resolve_steward_context, steward_event, touch_mount

router = APIRouter(tags=["Events & Notifications"])


class EndpointCreate(BaseModel):
    channel_type: str  # webhook | feishu_bot | email
    target_config_json: dict[str, Any]
    is_enabled: bool = True


class SubscriptionCreate(BaseModel):
    drawer_id: uuid.UUID | None = None
    collection_id: uuid.UUID | None = None
    keywords_json: list[str] = []
    urgency_threshold: str = "normal"
    channels_json: list[str] = ["sse"]
    digest_cron: str | None = None


class MarkReadRequest(BaseModel):
    event_ids: list[str] | None = None
    mark_all: bool = False


@router.get("/events/stream")
async def stream_user_events(
    request: Request,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    """Long-lived SSE event stream for employee AI Agents (Hermes / Muse) and Web dashboards."""
    user_id = principal.user.id
    context = None
    if principal.mount_id:
        try:
            context = StewardResolveContextIn.model_validate(dict(request.query_params))
            await steward_event(db, principal, context)
        except (ValidationError, HTTPException) as exc:
            await record_audit(
                db, action="steward.subscribe", target_type="steward_mount", target_id=principal.mount_id,
                actor_user_id=user_id, agent_token_id=principal.agent_token.id, auth_mode=principal.auth_mode,
                result="denied_delegation", ip_address=principal.ip_address,
            )
            await db.commit()
            raise denied() from exc
    # Release the token row lock before waiting on Redis.
    await db.commit()

    async def event_generator():
        connected_payload = {
            "event_type": "system.connected",
            "auth_mode": principal.auth_mode,
            "connected_at": datetime.now(timezone.utc).isoformat(),
        }
        if not context:
            connected_payload["user_id"] = str(user_id)
        yield f"event: connected\ndata: {json.dumps(connected_payload, ensure_ascii=False)}\n\n"

        redis_conn = None
        pubsub = None
        try:
            redis_conn = get_redis_client()
            pubsub = redis_conn.pubsub()
            await pubsub.subscribe(f"user_events:{user_id}")
            while True:
                if await request.is_disconnected():
                    break
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=15.0)
                if msg and msg.get("data"):
                    data = msg["data"]
                    if context:
                        async with db.begin():
                            signal = await steward_event(db, principal, context, json.loads(data))
                        if not signal:
                            continue
                        data = json.dumps(signal)
                    elif principal.agent_token:
                        # Close pre-existing personal streams if a Token is revoked or becomes mounted.
                        async with db.begin():
                            active = await db.scalar(
                                select(AgentToken.id).outerjoin(StewardMount).where(
                                    AgentToken.id == principal.agent_token.id, AgentToken.is_active.is_(True),
                                    StewardMount.id.is_(None),
                                    (AgentToken.expires_at.is_(None) | (AgentToken.expires_at > func.now())),
                                )
                            )
                        if not active:
                            break
                    yield f"event: drawer_event\ndata: {data}\n\n"
                else:
                    if context:
                        async with db.begin():
                            await resolve_steward_context(db, principal, context, broadcast=True)
                            await touch_mount(db, context.target_mount_id)
                    yield ": keepalive\n\n"
                    await asyncio.sleep(0.1)
        except Exception:
            yield ": stream_closed\n\n"
        finally:
            if pubsub is not None:
                try:
                    await pubsub.unsubscribe(f"user_events:{user_id}")
                    await pubsub.aclose()
                except Exception:
                    pass
            if redis_conn is not None:
                try:
                    await redis_conn.aclose()
                except Exception:
                    pass

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@router.get("/notifications/endpoints")
async def list_endpoints(
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(select(UserNotificationEndpoint).where(UserNotificationEndpoint.user_id == principal.user.id))
    ).scalars().all()
    return [
        {
            "id": str(r.id),
            "channel_type": r.channel_type,
            "target_config_json": r.target_config_json,
            "is_enabled": r.is_enabled,
        }
        for r in rows
    ]


@router.post("/notifications/endpoints", status_code=status.HTTP_201_CREATED)
async def create_endpoint(
    body: EndpointCreate,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    if body.channel_type not in ("webhook", "feishu_bot", "email"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="通道类型仅支持 webhook / feishu_bot / email")
    ep = UserNotificationEndpoint(
        user_id=principal.user.id,
        channel_type=body.channel_type,
        target_config_json=body.target_config_json,
        is_verified=True,
        is_enabled=body.is_enabled,
    )
    db.add(ep)
    await db.commit()
    return {"id": str(ep.id), "channel_type": ep.channel_type}


@router.delete("/notifications/endpoints/{endpoint_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_endpoint(
    endpoint_id: uuid.UUID,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    ep = (
        await db.execute(
            select(UserNotificationEndpoint).where(
                UserNotificationEndpoint.id == endpoint_id,
                UserNotificationEndpoint.user_id == principal.user.id,
            )
        )
    ).scalar_one_or_none()
    if ep:
        await db.delete(ep)
        await db.commit()


@router.get("/notifications/subscriptions")
async def list_subscriptions(
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(select(NotificationSubscription).where(NotificationSubscription.user_id == principal.user.id))
    ).scalars().all()
    return [
        {
            "id": str(r.id),
            "drawer_id": str(r.drawer_id) if r.drawer_id else None,
            "keywords_json": r.keywords_json,
            "urgency_threshold": r.urgency_threshold,
            "channels_json": r.channels_json,
            "digest_cron": r.digest_cron,
            "is_enabled": r.is_enabled,
        }
        for r in rows
    ]


@router.post("/notifications/subscriptions", status_code=status.HTTP_201_CREATED)
async def create_subscription(
    body: SubscriptionCreate,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    sub = NotificationSubscription(
        user_id=principal.user.id,
        drawer_id=body.drawer_id,
        collection_id=body.collection_id,
        keywords_json=body.keywords_json,
        urgency_threshold=body.urgency_threshold,
        channels_json=body.channels_json,
        digest_cron=body.digest_cron,
        is_enabled=True,
    )
    db.add(sub)
    await db.commit()
    return {"id": str(sub.id)}


@router.delete("/notifications/subscriptions/{subscription_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_subscription(
    subscription_id: uuid.UUID,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    sub = (
        await db.execute(
            select(NotificationSubscription).where(
                NotificationSubscription.id == subscription_id,
                NotificationSubscription.user_id == principal.user.id,
            )
        )
    ).scalar_one_or_none()
    if sub:
        await db.delete(sub)
        await db.commit()


@router.get("/notifications/summary")
async def get_notification_summary(
    limit: int = Query(default=30, ge=1, le=100),
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    """Fast enterprise inbox summary: unread count + actionable pending counts + SSE notifications."""
    unread_count = (
        await db.execute(
            select(func.count(EventDelivery.id)).where(
                EventDelivery.recipient_user_id == principal.user.id,
                EventDelivery.channel == "sse",
                EventDelivery.is_read.is_(False),
            )
        )
    ).scalar_one()

    rows = (
        await db.execute(
            select(EventDelivery)
            .where(
                EventDelivery.recipient_user_id == principal.user.id,
                EventDelivery.channel == "sse",
            )
            .order_by(EventDelivery.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()

    # Count pending access requests & governance assets/revisions actionable by this user
    pending_reqs = (
        await db.execute(select(AccessRequest).where(AccessRequest.status.in_(["pending", "stage1_approved"])))
    ).scalars().all()
    pending_assets = (
        await db.execute(
            select(AssetNode).where(
                AssetNode.publish_status.in_(["pending_stage1", "pending_stage2"]),
                AssetNode.is_deleted.is_(False),
            )
        )
    ).scalars().all()
    pending_wiki_count = 0
    if principal.user.global_role in ("super_admin", "sub_admin"):
        pending_wiki_count = (
            await db.execute(select(func.count(WikiRevision.id)).where(WikiRevision.status == "candidate_pending"))
        ).scalar_one()

    needed_drawer_ids = {r.drawer_id for r in pending_reqs} | {a.drawer_id for a in pending_assets}
    drawers_map: dict[uuid.UUID, Drawer] = {}
    if needed_drawer_ids:
        d_rows = (await db.execute(select(Drawer).where(Drawer.id.in_(list(needed_drawer_ids))))).scalars().all()
        drawers_map = {d.id: d for d in d_rows}

    approvable_drawers: dict[uuid.UUID, bool] = {}
    for did, drw in drawers_map.items():
        acc = await resolve_drawer_access(db, principal.user, drw)
        approvable_drawers[did] = acc.allows("approve_access")

    pending_approvals_count = (
        sum(1 for r in pending_reqs if approvable_drawers.get(r.drawer_id))
        + sum(1 for a in pending_assets if approvable_drawers.get(a.drawer_id))
        + pending_wiki_count
    )

    return {
        "unread_count": int(unread_count or 0),
        "pending_approvals_count": pending_approvals_count,
        "items": [
            {
                "id": str(r.id),
                "event_id": r.event_id,
                "event_type": r.event_type,
                "is_read": r.is_read,
                "payload_json": r.payload_json,
                "created_at": r.created_at,
            }
            for r in rows
        ],
    }


@router.post("/notifications/read")
async def mark_notifications_read(
    body: MarkReadRequest,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    now = datetime.now(timezone.utc)
    stmt = (
        update(EventDelivery)
        .where(
            EventDelivery.recipient_user_id == principal.user.id,
            EventDelivery.channel == "sse",
            EventDelivery.is_read.is_(False),
        )
        .values(is_read=True, read_at=now)
    )
    if not body.mark_all:
        if not body.event_ids:
            return {"updated": 0}
        stmt = stmt.where(EventDelivery.event_id.in_(body.event_ids))
    res = await db.execute(stmt)
    await db.commit()
    return {"updated": res.rowcount or 0}


@router.get("/notifications/deliveries")
async def list_my_deliveries(
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(EventDelivery)
            .where(EventDelivery.recipient_user_id == principal.user.id)
            .order_by(EventDelivery.created_at.desc())
            .limit(80)
        )
    ).scalars().all()
    return [
        {
            "id": str(r.id),
            "event_id": r.event_id,
            "event_type": r.event_type,
            "channel": r.channel,
            "delivery_status": r.delivery_status,
            "payload_json": r.payload_json,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.post("/notifications/digest/run")
async def run_proactive_digest_for_me(
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    """Generate and push a proactive 24h digest across all drawers the user can access."""
    acl_map = await compute_user_acl_filters(db, principal.user)
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    recent_lines: list[str] = []
    for d_id, f in acl_map.items():
        assets = (
            await db.execute(
                select(AssetNode)
                .where(AssetNode.drawer_id == d_id, AssetNode.updated_at >= since, AssetNode.is_deleted.is_(False))
                .order_by(AssetNode.updated_at.desc())
                .limit(5)
            )
        ).scalars().all()
        for a in assets:
            recent_lines.append(f"• [{f.drawer.name}] 《{a.title}》 (v{a.current_version_num})")

    summary = (
        "今日抽屉动态简报：\n" + "\n".join(recent_lines)
        if recent_lines
        else "今日您有权查看的抽屉暂无新增变动。"
    )
    evt_id = await publish_event(
        db,
        event_type="digest.periodic",
        summary=summary,
        recipient_user_ids=[principal.user.id],
        context={"count": len(recent_lines)},
        urgency="high",
    )
    await db.commit()
    return {"event_id": evt_id, "summary": summary}
