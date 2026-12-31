import asyncio, ipaddress, json, uuid; from datetime import datetime, timezone; from typing import Any; from urllib.parse import urlsplit
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status; from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select, update; from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_stream_principal, require_web_session; from app.core.tenant import tenant_scope
from app.db.session import get_db; from app.models.asset import AssetNode, Collection
from app.models.audit import EventDelivery, NotificationSubscription, UserNotificationEndpoint, UserNotificationPreference
from app.models.drawer import Drawer; from app.models.steward import StewardMount
from app.models.org import User
from app.models.tenant import Tenant
from app.models.wiki_and_ai import AgentDelegationGrant; from app.schemas.steward import StewardResolveContextIn
from app.services.audit_service import record_audit; from app.services.digest_service import build_user_digest, count_pending_approvals, validate_cron
from app.services.event_service import SMTP_ALLOWED_PORTS, get_redis_client, publish_event
from app.services.notification_inbox_service import inbox_acl_clause, inbox_payload, web_event_payload
from app.core.net_guard import validate_host_resolution
from app.services.permission_service import AuthPrincipal, confirmed_grants, delegation_drawers, require_agent_delegation, resolve_collection_access, resolve_drawer_access
from app.services.search_service import collection_acl_clause, compute_user_acl_filters
from app.services.steward_service import denied, resolve_steward_context, steward_event, touch_mount
router = APIRouter(tags=['Events & Notifications']); ENDPOINT_TYPES = {'webhook', 'feishu_bot', 'email'}
SUBSCRIPTION_CHANNELS = {'sse', 'webhook', 'feishu_bot', 'email'}
SENSITIVE_CONFIG_KEYS = {'secret', 'password', 'token', 'api_key', 'authorization', 'access_token', 'webhook_secret'}

def _mask_url(raw: str) -> str:
    try:
        parts = urlsplit(raw)
        if parts.scheme and parts.netloc:
            return f'{parts.scheme}://{parts.netloc}/***'
    except ValueError:
        pass
    return '***'

def _redact_endpoint_config(cfg: dict[str, Any] | None) -> dict[str, Any]:
    redacted: dict[str, Any] = {}
    for key, value in (cfg or {}).items():
        lower = str(key).lower()
        if lower in SENSITIVE_CONFIG_KEYS or any((word in lower for word in ('secret', 'password', 'token', 'apikey', 'api_key', 'authorization', 'credential', 'private_key'))):
            redacted[key] = '***'
        elif lower in {'url', 'webhook_url'} and isinstance(value, str):
            redacted[key] = _mask_url(value)
        else:
            redacted[key] = value
    return redacted

def _validate_https_url(raw: Any, field_name: str) -> str:
    if not isinstance(raw, str) or not raw.strip() or len(raw.strip()) > 2048:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'{field_name} 必须为合法的 HTTPS 地址')
    url = raw.strip(); parts = urlsplit(url)
    if parts.scheme != 'https' or not parts.hostname or parts.username or parts.password:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'{field_name} 仅支持不含内嵌凭证的 HTTPS 地址')
    host = parts.hostname.rstrip('.').lower()
    if host in {'localhost', 'localhost.localdomain'} or host.endswith('.localhost'):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'{field_name} 不允许指向本机或内网地址')
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None and (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'{field_name} 不允许指向本机或内网地址')
    return url

def _validate_endpoint_config(channel_type: str, cfg: dict[str, Any]) -> None:
    if channel_type == 'webhook':
        _validate_https_url(cfg.get('url'), 'Webhook URL')
    elif channel_type == 'feishu_bot':
        _validate_https_url(cfg.get('webhook_url'), '飞书机器人 Webhook')
    elif channel_type == 'email':
        smtp_host = cfg.get('smtp_host'); to_email = cfg.get('to_email')
        if not isinstance(smtp_host, str) or not smtp_host.strip() or '://' in smtp_host or any((ch.isspace() for ch in smtp_host)):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='smtp_host 必须为合法的主机名')
        if not isinstance(to_email, str) or '@' not in to_email or any((ch.isspace() for ch in to_email)):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='to_email 必须为合法的接收邮箱')
        port = cfg.get('smtp_port', 587)
        if not isinstance(port, int) or isinstance(port, bool) or port not in SMTP_ALLOWED_PORTS:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='smtp_port 仅支持 25 / 465 / 587')

async def _validate_endpoint_dns(channel_type: str, cfg: dict[str, Any]) -> None:
    try:
        if channel_type == 'webhook':
            parts = urlsplit(str(cfg.get('url') or '')); await validate_host_resolution(parts.hostname or '', parts.port or 443, allow_private=False)
        elif channel_type == 'feishu_bot':
            parts = urlsplit(str(cfg.get('webhook_url') or '')); await validate_host_resolution(parts.hostname or '', parts.port or 443, allow_private=False)
        elif channel_type == 'email':
            await validate_host_resolution(str(cfg.get('smtp_host') or ''), int(cfg.get('smtp_port', 587)), allow_private=True)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='目标主机解析到本机或内网受限地址，已拒绝')

def _normalize_keywords(raw: list[str]) -> list[str]:
    normalized: list[str] = []
    for item in raw or []:
        if not isinstance(item, str):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='keywords_json 只能包含字符串')
        word = item.strip()
        if not word:
            continue
        if len(word) > 64:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='单个订阅关键字不能超过 64 个字符')
        if word not in normalized:
            normalized.append(word)
    if len(normalized) > 20:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='订阅关键字最多 20 个')
    return normalized

async def _validate_subscription_scope(db: AsyncSession, principal: AuthPrincipal, body: 'SubscriptionCreate') -> tuple[uuid.UUID | None, uuid.UUID | None]:
    drawer_id = body.drawer_id; collection_id = body.collection_id
    if collection_id is not None:
        collection = (await db.execute(select(Collection).where(Collection.tenant_id == principal.tenant_id, Collection.id == collection_id))).scalar_one_or_none()
        if collection is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='目标分类不存在或无权订阅')
        if drawer_id is not None and collection.drawer_id != drawer_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='分类不属于所选抽屉')
        drawer_id = collection.drawer_id
    if drawer_id is not None:
        drawer = (await db.execute(select(Drawer).where(Drawer.tenant_id == principal.tenant_id, Drawer.id == drawer_id))).scalar_one_or_none()
        if drawer is None or drawer.status != 'active':
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='目标抽屉不存在或无权订阅')
        access = await resolve_drawer_access(db, principal.user, drawer)
        if not (access.allows('view_meta') and access.allows('preview')):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='目标抽屉不存在或无权订阅')
        if collection_id is not None:
            collection_access = await resolve_collection_access(db, principal.user, drawer, collection_id)
            if not (collection_access.allows('view_meta') and collection_access.allows('preview')):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='目标分类不存在或无权订阅')
    return (drawer_id, collection_id)

class EndpointCreate(BaseModel):
    channel_type: str; target_config_json: dict[str, Any]; is_enabled: bool = True

class SubscriptionCreate(BaseModel):
    drawer_id: uuid.UUID | None = None; collection_id: uuid.UUID | None = None; keywords_json: list[str] = []
    urgency_threshold: str = 'normal'; channels_json: list[str] = ['sse']; digest_cron: str | None = None

class MarkReadRequest(BaseModel):
    event_ids: list[str] | None = None; mark_all: bool = False

class NotificationPreferenceUpdate(BaseModel):
    receive_normal_events: bool = True
    forward_to_agent: bool = False
    forward_to_feishu_dm: bool = False
    muted_drawer_ids_json: list[uuid.UUID] = []
    throttle_window_minutes: int = 15
    quiet_hours_json: dict[str, Any] | None = None

async def agent_asset_event(db: AsyncSession, principal: AuthPrincipal, event: dict) -> dict | None:
    if not isinstance(event, dict) or not isinstance(event.get('context'), dict):
        return None
    try:
        drawer_id = uuid.UUID(str(event.get('drawer_id')))
        asset_id = uuid.UUID(str(event['context'].get('asset_id')))
    except ValueError:
        return None
    tenant_id, user_id = principal.tenant_id, principal.user.id
    grant = await db.scalar(confirmed_grants(principal).where(
        AgentDelegationGrant.scope_key == 'file:read',
        ~select(StewardMount.id).where(StewardMount.service_agent_token_id == principal.agent_token.id).exists(),
    ))
    if not grant:
        return None
    user = await db.scalar(select(User).join(Tenant, Tenant.id == User.tenant_id).join(
        UserNotificationPreference, UserNotificationPreference.user_id == User.id
    ).where(User.id == user_id, User.tenant_id == tenant_id, User.status == 'active',
            Tenant.status == 'active', UserNotificationPreference.tenant_id == tenant_id,
            UserNotificationPreference.forward_to_agent.is_(True)).execution_options(populate_existing=True))
    if not user:
        return None
    acl = await compute_user_acl_filters(db, user, drawer_id, allowed_drawer_ids=delegation_drawers(grant), agent=True)
    title = await db.scalar(select(AssetNode.title).where(
        AssetNode.tenant_id == tenant_id, AssetNode.drawer_id == drawer_id, AssetNode.id == asset_id,
        AssetNode.is_deleted.is_(False), AssetNode.publish_status == 'published', collection_acl_clause(AssetNode, acl)))
    if title is None:
        return None
    await record_audit(db, action='events.stream', target_type='asset', target_id=asset_id, drawer_id=drawer_id,
                       actor_user_id=user_id, agent_token_id=principal.agent_token.id, delegation_grant_id=grant.id,
                       auth_mode=principal.auth_mode, ip_address=principal.ip_address)
    signal = {k: event[k] for k in ('event_id', 'event_type', 'urgency', 'occurred_at') if isinstance(event.get(k), str)}
    return dict(signal, summary=title, drawer_id=str(drawer_id), context={'asset_id': str(asset_id)})


@router.get('/events/stream')
async def stream_user_events(request: Request, principal: AuthPrincipal=Depends(get_stream_principal), db: AsyncSession=Depends(get_db)):
    """Long-lived SSE event stream for employee AI Agents (Hermes / Muse) and Web dashboards."""
    user_id = principal.user.id; context = None
    if principal.agent_token and not principal.mount_id:
        await require_agent_delegation(db, principal, scope_key='file:read', action='events.stream', target_type='agent_token')
        await db.commit()
    if principal.mount_id:
        try:
            context = StewardResolveContextIn.model_validate(dict(request.query_params)); await steward_event(db, principal, context)
        except (ValidationError, HTTPException) as exc:
            await record_audit(db, action='steward.subscribe', target_type='steward_mount', target_id=principal.mount_id, actor_user_id=user_id, agent_token_id=principal.agent_token.id, auth_mode=principal.auth_mode, result='denied_delegation', ip_address=principal.ip_address)
            await db.commit(); raise denied() from exc
    await db.commit()

    async def event_generator():
        scope = tenant_scope(principal.tenant_id); scope.__enter__()
        connected_payload = {'event_type': 'system.connected', 'auth_mode': principal.auth_mode, 'connected_at': datetime.now(timezone.utc).isoformat()}
        if not context:
            connected_payload['user_id'] = str(user_id)
        yield f'event: connected\ndata: {json.dumps(connected_payload, ensure_ascii=False)}\n\n'; redis_conn = None; pubsub = None
        try:
            redis_conn = get_redis_client(); pubsub = redis_conn.pubsub(); await pubsub.subscribe(f'user_events:{user_id}')
            while True:
                if await request.is_disconnected():
                    break
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=15.0)
                if msg and msg.get('data'):
                    data = msg['data']
                    if context:
                        async with db.begin():
                            signal = await steward_event(db, principal, context, json.loads(data))
                        if not signal:
                            continue
                        data = json.dumps(signal)
                    elif principal.agent_token:
                        async with db.begin():
                            signal = await agent_asset_event(db, principal, json.loads(data))
                        if not signal:
                            continue
                        data = json.dumps(signal)
                    else:
                        event = json.loads(data)
                        async with db.begin():
                            signal = await web_event_payload(db, user_id, principal.tenant_id, event.get('event_id'))
                        if not signal:
                            continue
                        data = json.dumps(signal, ensure_ascii=False)
                    yield f'event: drawer_event\ndata: {data}\n\n'
                else:
                    if context:
                        async with db.begin():
                            await resolve_steward_context(db, principal, context, broadcast=True)
                            await touch_mount(db, context.target_mount_id)
                    yield ': keepalive\n\n'; await asyncio.sleep(0.1)
        except Exception:
            yield ': stream_closed\n\n'
        finally:
            if pubsub is not None:
                try:
                    await pubsub.unsubscribe(f'user_events:{user_id}'); await pubsub.aclose()
                except Exception:
                    pass
            if redis_conn is not None:
                try:
                    await redis_conn.aclose()
                except Exception:
                    pass
            scope.__exit__(None, None, None)
    return StreamingResponse(event_generator(), media_type='text/event-stream', headers={'Cache-Control': 'no-cache', 'Connection': 'keep-alive', 'X-Accel-Buffering': 'no'})

@router.get('/notifications/endpoints')
async def list_endpoints(principal: AuthPrincipal=Depends(require_web_session), db: AsyncSession=Depends(get_db)):
    rows = (await db.execute(select(UserNotificationEndpoint).where(UserNotificationEndpoint.tenant_id == principal.tenant_id, UserNotificationEndpoint.user_id == principal.user.id))).scalars().all()
    return [{'id': str(r.id), 'channel_type': r.channel_type, 'target_config_json': _redact_endpoint_config(r.target_config_json), 'is_enabled': r.is_enabled} for r in rows]

@router.post('/notifications/endpoints', status_code=status.HTTP_201_CREATED)
async def create_endpoint(body: EndpointCreate, principal: AuthPrincipal=Depends(require_web_session), db: AsyncSession=Depends(get_db)):
    if body.channel_type not in ENDPOINT_TYPES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='通道类型仅支持 webhook / feishu_bot / email')
    _validate_endpoint_config(body.channel_type, body.target_config_json)
    await _validate_endpoint_dns(body.channel_type, body.target_config_json)
    ep = UserNotificationEndpoint(user_id=principal.user.id, channel_type=body.channel_type, target_config_json=body.target_config_json, is_verified=True, is_enabled=body.is_enabled)
    db.add(ep); await db.commit(); return {'id': str(ep.id), 'channel_type': ep.channel_type}

@router.delete('/notifications/endpoints/{endpoint_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_endpoint(endpoint_id: uuid.UUID, principal: AuthPrincipal=Depends(require_web_session), db: AsyncSession=Depends(get_db)):
    ep = (await db.execute(select(UserNotificationEndpoint).where(UserNotificationEndpoint.tenant_id == principal.tenant_id, UserNotificationEndpoint.id == endpoint_id, UserNotificationEndpoint.user_id == principal.user.id))).scalar_one_or_none()
    if ep:
        await db.delete(ep); await db.commit()

@router.get('/notifications/subscriptions')
async def list_subscriptions(principal: AuthPrincipal=Depends(require_web_session), db: AsyncSession=Depends(get_db)):
    rows = (await db.execute(select(NotificationSubscription).where(NotificationSubscription.tenant_id == principal.tenant_id, NotificationSubscription.user_id == principal.user.id))).scalars().all()
    drawer_ids = {r.drawer_id for r in rows if r.drawer_id is not None}; drawer_names: dict[uuid.UUID, str] = {}
    if drawer_ids:
        drawer_rows = (await db.execute(select(Drawer.id, Drawer.name).where(Drawer.tenant_id == principal.tenant_id, Drawer.id.in_(drawer_ids)))).all()
        drawer_names = {did: name for did, name in drawer_rows}
    return [{'id': str(r.id), 'drawer_id': str(r.drawer_id) if r.drawer_id else None, 'drawer_name': drawer_names.get(r.drawer_id) if r.drawer_id else None, 'collection_id': str(r.collection_id) if r.collection_id else None, 'keywords_json': r.keywords_json, 'urgency_threshold': r.urgency_threshold, 'channels_json': r.channels_json, 'digest_cron': r.digest_cron, 'is_enabled': r.is_enabled} for r in rows]

@router.post('/notifications/subscriptions', status_code=status.HTTP_201_CREATED)
async def create_subscription(body: SubscriptionCreate, principal: AuthPrincipal=Depends(require_web_session), db: AsyncSession=Depends(get_db)):
    drawer_id, collection_id = await _validate_subscription_scope(db, principal, body); keywords = _normalize_keywords(body.keywords_json)
    if body.urgency_threshold not in {'normal', 'high', 'critical'}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='urgency_threshold 仅支持 normal / high / critical')
    if not body.channels_json:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='channels_json 不能为空')
    if any((channel not in SUBSCRIPTION_CHANNELS for channel in body.channels_json)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='channels_json 仅支持 sse / webhook / feishu_bot / email')
    digest_cron = (body.digest_cron or '').strip() or None
    if digest_cron is not None and (len(digest_cron) > 64 or not validate_cron(digest_cron)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='digest_cron 须为合法的五段 Cron 表达式（分 时 日 月 周）')
    sub = NotificationSubscription(user_id=principal.user.id, drawer_id=drawer_id, collection_id=collection_id, keywords_json=keywords, urgency_threshold=body.urgency_threshold, channels_json=list(dict.fromkeys(body.channels_json)), digest_cron=digest_cron, is_enabled=True)
    db.add(sub); await db.commit(); return {'id': str(sub.id)}

@router.delete('/notifications/subscriptions/{subscription_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_subscription(subscription_id: uuid.UUID, principal: AuthPrincipal=Depends(require_web_session), db: AsyncSession=Depends(get_db)):
    sub = (await db.execute(select(NotificationSubscription).where(NotificationSubscription.tenant_id == principal.tenant_id, NotificationSubscription.id == subscription_id, NotificationSubscription.user_id == principal.user.id))).scalar_one_or_none()
    if sub:
        await db.delete(sub); await db.commit()

@router.get('/notifications/preferences')
async def get_notification_preferences(principal: AuthPrincipal=Depends(require_web_session), db: AsyncSession=Depends(get_db)):
    from app.models.steward import ChannelBinding, ExternalIdentityLink
    pref = await db.scalar(select(UserNotificationPreference).where(UserNotificationPreference.tenant_id == principal.tenant_id, UserNotificationPreference.user_id == principal.user.id))
    has_feishu_dm = (await db.scalar(select(ChannelBinding.id).join(ExternalIdentityLink, ExternalIdentityLink.id == ChannelBinding.external_identity_link_id).where(ChannelBinding.tenant_id == principal.tenant_id, ChannelBinding.platform == 'feishu_dm', ChannelBinding.enabled.is_(True), ExternalIdentityLink.tenant_id == principal.tenant_id, ExternalIdentityLink.user_id == principal.user.id, ExternalIdentityLink.platform == 'feishu_dm').limit(1))) is not None
    if pref is None:
        return {'receive_normal_events': True, 'forward_to_agent': False, 'forward_to_feishu_dm': False, 'muted_drawer_ids_json': [], 'throttle_window_minutes': 15, 'quiet_hours_json': None, 'feishu_dm_paired': has_feishu_dm}
    return {'receive_normal_events': pref.receive_normal_events, 'forward_to_agent': pref.forward_to_agent, 'forward_to_feishu_dm': pref.forward_to_feishu_dm, 'muted_drawer_ids_json': [str(x) for x in (pref.muted_drawer_ids_json or [])], 'throttle_window_minutes': pref.throttle_window_minutes, 'quiet_hours_json': pref.quiet_hours_json, 'feishu_dm_paired': has_feishu_dm}

@router.put('/notifications/preferences')
async def update_notification_preferences(body: NotificationPreferenceUpdate, principal: AuthPrincipal=Depends(require_web_session), db: AsyncSession=Depends(get_db)):
    from app.services.push_throttle_service import normalize_quiet_hours
    if not (0 <= body.throttle_window_minutes <= 1440):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='合并窗口须在 0 到 1440 分钟之间')
    qh = normalize_quiet_hours(body.quiet_hours_json) if body.quiet_hours_json is not None else None
    if body.quiet_hours_json and body.quiet_hours_json.get('enabled') and qh is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='静音时段起止时间须为不同的 HH:MM 格式')
    pref = await db.scalar(select(UserNotificationPreference).where(UserNotificationPreference.tenant_id == principal.tenant_id, UserNotificationPreference.user_id == principal.user.id))
    muted = list(dict.fromkeys(str(x) for x in body.muted_drawer_ids_json[:200]))
    if pref is None:
        pref = UserNotificationPreference(user_id=principal.user.id, receive_normal_events=body.receive_normal_events, forward_to_agent=body.forward_to_agent, forward_to_feishu_dm=body.forward_to_feishu_dm, muted_drawer_ids_json=muted, throttle_window_minutes=body.throttle_window_minutes, quiet_hours_json=qh)
        db.add(pref)
    else:
        pref.receive_normal_events = body.receive_normal_events; pref.forward_to_agent = body.forward_to_agent
        pref.forward_to_feishu_dm = body.forward_to_feishu_dm; pref.muted_drawer_ids_json = muted
        pref.throttle_window_minutes = body.throttle_window_minutes; pref.quiet_hours_json = qh
    await record_audit(db, action='notifications.preferences_update', target_type='user', target_id=principal.user.id, actor_user_id=principal.user.id, detail_json={'receive_normal_events': pref.receive_normal_events, 'forward_to_agent': pref.forward_to_agent, 'forward_to_feishu_dm': pref.forward_to_feishu_dm, 'throttle_window_minutes': pref.throttle_window_minutes, 'muted_count': len(muted)}, ip_address=principal.ip_address)
    await db.commit()
    return {'receive_normal_events': pref.receive_normal_events, 'forward_to_agent': pref.forward_to_agent, 'forward_to_feishu_dm': pref.forward_to_feishu_dm, 'muted_drawer_ids_json': muted, 'throttle_window_minutes': pref.throttle_window_minutes, 'quiet_hours_json': qh}

@router.get('/notifications/summary')
async def get_notification_summary(limit: int=Query(default=30, ge=1, le=100), principal: AuthPrincipal=Depends(require_web_session), db: AsyncSession=Depends(get_db)):
    """Fast enterprise inbox summary: unread count + actionable pending counts + SSE notifications."""
    acl = await compute_user_acl_filters(db, principal.user)
    visible = inbox_acl_clause(principal.user, acl)
    sse = EventDelivery.channel == 'sse'
    unread_count = await db.scalar(select(func.count(EventDelivery.id)).where(visible, sse, EventDelivery.is_read.is_(False)))
    rows = (await db.scalars(select(EventDelivery).where(visible, sse).order_by(EventDelivery.created_at.desc()).limit(limit))).all()
    pending_approvals_count = await count_pending_approvals(db, principal.user, acl)
    return {'unread_count': int(unread_count or 0), 'pending_approvals_count': pending_approvals_count, 'items': [{'id': str(r.id), 'event_id': r.event_id, 'event_type': r.event_type, 'is_read': r.is_read, 'payload_json': inbox_payload(r), 'created_at': r.created_at} for r in rows]}

@router.post('/notifications/read')
async def mark_notifications_read(body: MarkReadRequest, principal: AuthPrincipal=Depends(require_web_session), db: AsyncSession=Depends(get_db)):
    if not body.mark_all and not body.event_ids:
        return {'updated': 0}
    now = datetime.now(timezone.utc)
    acl = await compute_user_acl_filters(db, principal.user)
    stmt = update(EventDelivery).where(inbox_acl_clause(principal.user, acl), EventDelivery.channel == 'sse', EventDelivery.is_read.is_(False)).values(is_read=True, read_at=now)
    if not body.mark_all:
        stmt = stmt.where(EventDelivery.event_id.in_(body.event_ids))
    res = await db.execute(stmt); await db.commit(); return {'updated': res.rowcount or 0}

@router.get('/notifications/deliveries')
async def list_my_deliveries(principal: AuthPrincipal=Depends(require_web_session), db: AsyncSession=Depends(get_db)):
    acl = await compute_user_acl_filters(db, principal.user)
    rows = (await db.scalars(select(EventDelivery).where(inbox_acl_clause(principal.user, acl)).order_by(EventDelivery.created_at.desc()).limit(80))).all()
    return [{'id': str(r.id), 'event_id': r.event_id, 'event_type': r.event_type, 'channel': r.channel, 'delivery_status': r.delivery_status, 'payload_json': inbox_payload(r), 'created_at': r.created_at} for r in rows]

@router.post('/notifications/digest/run')
async def run_proactive_digest_for_me(principal: AuthPrincipal=Depends(require_web_session), db: AsyncSession=Depends(get_db)):
    """Generate and push a proactive 24h digest across all ACL-accessible drawers."""
    digest = await build_user_digest(db, principal.user, [(None, None)], since_hours=24); summary = digest['summary']
    evt_id = await publish_event(db, event_type='digest.periodic', summary=summary, recipient_user_ids=[principal.user.id], context={'count': digest['count'], 'pending_approvals_count': digest['pending_approvals_count'], 'scheduled': False}, urgency='high')
    await db.commit(); return {'event_id': evt_id, 'summary': summary}
