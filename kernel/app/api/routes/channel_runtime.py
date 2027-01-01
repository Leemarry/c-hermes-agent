from datetime import date, datetime, time, timezone
from typing import Annotated, Literal, get_args
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_current_principal, require_permission, require_web_session
from app.api.routes.stewards import _now
from app.core.config import get_settings
from app.db.session import get_db
from app.models import ChannelBinding, ChannelDeliveryLog, ExternalIdentityLink
from app.schemas.steward import Contract, Platform, RuntimeContextOut, StewardResolveContextIn
from app.services.audit_service import record_audit
from app.services.permission_service import AuthPrincipal
from app.services.push_throttle_service import retry_group_delivery
from app.services.steward_service import denied, resolve_steward_context

router = APIRouter(tags=['Channel runtime'])
DB = Annotated[AsyncSession, Depends(get_db)]
Web = Annotated[AuthPrincipal, Depends(require_web_session)]
Kind = Literal['broadcast', 'cron', 'interaction', 'ingest']
Status = Literal['claimed', 'sent', 'failed', 'skipped']


class Claim(Contract):
    binding_id: UUID
    kind: Kind
    dedupe_key: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)
    ]
    event_id: str | None = Field(None, min_length=1, max_length=128)
    summary: str = Field('', max_length=500)


class RetryDelivery(Contract):
    confirm: bool = Field(strict=True)


class Report(Contract):
    status: str
    error: str | None = Field(None, max_length=500)


class DeliveryOut(Claim):
    id: UUID
    mount_id: UUID
    platform: Platform
    external_chat_id: str
    status: Status
    error: str | None
    created_at: datetime
    delivered_at: datetime | None


def runtime_principal(principal: AuthPrincipal = Depends(get_current_principal)) -> AuthPrincipal:
    if (
        not get_settings().enable_channel_runtime
        or not principal.mount_id
        or (not principal.agent_token)
    ):
        raise denied()
    return principal


Runtime = Annotated[AuthPrincipal, Depends(runtime_principal)]


async def authorize(db, principal, binding_id, kind):
    binding = await db.scalar(
        select(ChannelBinding)
        .where(ChannelBinding.tenant_id == principal.tenant_id, ChannelBinding.id == binding_id)
        .with_for_update(read=True)
    )
    if binding is None:
        raise HTTPException(404, '通道不存在')
    if binding.owner_mode != 'self_runtime' or not binding.enabled:
        raise denied()
    primary = binding.primary_broadcaster_mount_id == principal.mount_id
    responder = str(principal.mount_id) in binding.responder_mount_ids_json
    if not {
        'broadcast': primary and binding.realtime_broadcast_enabled,
        'cron': primary,
        'interaction': responder or (primary and (not binding.responder_mount_ids_json)),
        'ingest': responder and binding.allow_ingest_files,
    }[kind]:
        raise denied()
    sender = 'runtime'
    if binding.external_identity_link_id:
        link = await db.scalar(
            select(ExternalIdentityLink)
            .where(
                ExternalIdentityLink.tenant_id == principal.tenant_id,
                ExternalIdentityLink.id == binding.external_identity_link_id,
            )
            .with_for_update(read=True)
        )
        if not link or not link.verified_at:
            raise denied()
        sender = link.external_user_id
    access = await resolve_steward_context(
        db,
        principal,
        StewardResolveContextIn(
            target_mount_id=principal.mount_id,
            platform=binding.platform,
            external_chat_id=binding.external_chat_id,
            sender_external_id=sender,
        ),
        broadcast=kind == 'broadcast',
    )
    if kind == 'cron' and (
        not isinstance(access.context, RuntimeContextOut)
        or access.context.runtime.binding_id != binding.id
        or not access.context.runtime.schedule_enabled
    ):
        raise denied()
    tool = 'file_upload_text_or_base64' if kind == 'ingest' else 'drawer_recent_digest'
    if tool not in access.context.allowed_tools:
        raise denied()
    grants = access.grants_for(tool)
    if not grants:
        raise denied()
    return (binding, grants[0])


async def audit_delivery(db, principal, log, grant_id, action):
    await record_audit(
        db,
        action=action,
        target_type='channel_delivery',
        target_id=log.id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id,
        delegation_grant_id=grant_id,
        ip_address=principal.ip_address,
        detail_json={'binding_id': str(log.binding_id), 'status': log.status},
    )
    await db.commit()


@router.post('/channel-runtime/deliveries/claim')
async def claim_delivery(body: Claim, db: DB, principal: Runtime):
    if body.dedupe_key.startswith('retry:'):
        raise HTTPException(422, '该编号前缀仅用于服务端重试')
    binding, grant = await authorize(db, principal, body.binding_id, body.kind)
    log = await db.scalar(
        insert(ChannelDeliveryLog)
        .values(
            **body.model_dump(),
            tenant_id=principal.tenant_id,
            mount_id=principal.mount_id,
            platform=binding.platform,
            external_chat_id=binding.external_chat_id,
        )
        .on_conflict_do_nothing(constraint='uq_channel_delivery')
        .returning(ChannelDeliveryLog)
    )
    claimed = log is not None
    if claimed:
        await audit_delivery(db, principal, log, grant, 'channel.delivery_claim')
    else:
        log = await db.scalar(
            select(ChannelDeliveryLog).where(
                ChannelDeliveryLog.tenant_id == principal.tenant_id,
                ChannelDeliveryLog.binding_id == binding.id,
                ChannelDeliveryLog.dedupe_key == body.dedupe_key,
            )
        )
    return dict(claimed=claimed, delivery_id=log.id, status=log.status)


@router.post('/channel-runtime/deliveries/{delivery_id}/report')
async def report_delivery(delivery_id: UUID, body: Report, db: DB, principal: Runtime):
    if body.status not in ('sent', 'failed', 'skipped'):
        raise HTTPException(400, '无效的投递终态')
    log = await db.scalar(
        select(ChannelDeliveryLog)
        .where(
            ChannelDeliveryLog.tenant_id == principal.tenant_id,
            ChannelDeliveryLog.id == delivery_id,
            ChannelDeliveryLog.mount_id == principal.mount_id,
        )
        .with_for_update()
    )
    if log is None:
        raise HTTPException(404, '投递记录不存在')
    _, grant = await authorize(db, principal, log.binding_id, log.kind)
    if log.status == 'claimed':
        log.status = body.status
        log.error = body.error if body.status == 'failed' else None
        log.delivered_at = _now()
        await audit_delivery(db, principal, log, grant, 'channel.delivery_report')
    return dict(delivery_id=log.id, status=log.status, delivered_at=log.delivered_at)


@router.get('/stewards/deliveries', response_model=list[DeliveryOut])
async def deliveries(
    db: DB,
    principal: Web,
    _: AuthPrincipal = Depends(require_permission('admin.channels.manage')),
    binding_id: UUID | None = None,
    status: Status | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    limit: int = Query(50, ge=1, le=200),
):
    if from_date and to_date and from_date > to_date:
        raise HTTPException(422, '开始日期不能晚于结束日期')
    stmt = select(ChannelDeliveryLog).where(ChannelDeliveryLog.tenant_id == principal.tenant_id)
    if binding_id:
        stmt = stmt.where(ChannelDeliveryLog.binding_id == binding_id)
    if status:
        stmt = stmt.where(ChannelDeliveryLog.status == status)
    if from_date:
        stmt = stmt.where(
            ChannelDeliveryLog.created_at >= datetime.combine(from_date, time.min, timezone.utc)
        )
    if to_date:
        stmt = stmt.where(
            ChannelDeliveryLog.created_at <= datetime.combine(to_date, time.max, timezone.utc)
        )
    return (
        await db.scalars(
            stmt.order_by(ChannelDeliveryLog.created_at.desc(), ChannelDeliveryLog.id.desc()).limit(
                limit
            )
        )
    ).all()


@router.post('/stewards/deliveries/{delivery_id}/retry', response_model=DeliveryOut)
async def retry_delivery(
    delivery_id: UUID,
    body: RetryDelivery,
    db: DB,
    principal: Web,
    _: AuthPrincipal = Depends(require_permission('admin.channels.manage')),
):
    """Retry a permission-checked failed group broadcast without accepting caller-supplied content."""
    if not body.confirm:
        raise HTTPException(422, '请确认重试投递')
    source = await db.scalar(
        select(ChannelDeliveryLog)
        .where(
            ChannelDeliveryLog.tenant_id == principal.tenant_id,
            ChannelDeliveryLog.id == delivery_id,
        )
        .with_for_update()
    )
    if source is None:
        raise HTTPException(404, '投递记录不存在')
    if source.status != 'failed':
        raise HTTPException(409, '仅失败的投递记录可以重试')
    if (
        source.platform != 'feishu_group'
        or source.kind != 'broadcast'
        or not source.retry_payload_json
        or not source.retry_text
        or not source.retry_idempotency_key
    ):
        raise HTTPException(409, '该记录没有可安全重试的原始群播报内容')
    binding = await db.scalar(
        select(ChannelBinding)
        .where(
            ChannelBinding.tenant_id == principal.tenant_id,
            ChannelBinding.id == source.binding_id,
        )
        .with_for_update(read=True)
    )
    if (
        binding is None
        or not binding.enabled
        or binding.platform != source.platform
        or binding.external_chat_id != source.external_chat_id
    ):
        raise HTTPException(409, '原通道已停用或目标已变更，无法安全重试')
    retry_key = f'retry:{source.id}'
    attempt = await db.scalar(
        select(ChannelDeliveryLog)
        .where(
            ChannelDeliveryLog.tenant_id == principal.tenant_id,
            ChannelDeliveryLog.binding_id == source.binding_id,
            ChannelDeliveryLog.dedupe_key == retry_key,
        )
        .with_for_update()
    )
    created = attempt is None
    if created:
        attempt = ChannelDeliveryLog(
            tenant_id=principal.tenant_id,
            binding_id=source.binding_id,
            mount_id=source.mount_id,
            platform=source.platform,
            external_chat_id=source.external_chat_id,
            kind=source.kind,
            event_id=source.event_id,
            dedupe_key=retry_key,
            status='claimed',
            summary=source.summary,
            retry_payload_json=source.retry_payload_json,
            retry_text=source.retry_text,
            retry_idempotency_key=source.retry_idempotency_key,
            error=None,
        )
        db.add(attempt)
        await db.flush()
        await record_audit(
            db,
            action='channel.delivery_retry_claim',
            target_type='channel_delivery',
            target_id=attempt.id,
            actor_user_id=principal.user.id,
            auth_mode=principal.auth_mode,
            ip_address=principal.ip_address,
            detail_json={
                'source_delivery_id': str(source.id),
                'binding_id': str(source.binding_id),
            },
        )
    else:
        return attempt
    result, detail = await retry_group_delivery(db, source=attempt)
    attempt.status = 'sent' if result == 'delivered' else 'failed'
    attempt.error = None if result == 'delivered' else detail[:500]
    attempt.delivered_at = _now() if result == 'delivered' else None
    await record_audit(
        db,
        action='channel.delivery_retry_report',
        target_type='channel_delivery',
        target_id=attempt.id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        ip_address=principal.ip_address,
        detail_json={
            'source_delivery_id': str(source.id),
            'binding_id': str(source.binding_id),
            'status': attempt.status,
        },
    )
    await db.commit()
    return attempt


@router.get('/stewards/channel-runtime')
async def runtime_status(
    db: DB, principal: Web, _: AuthPrincipal = Depends(require_permission('admin.channels.manage'))
):
    count = await db.scalar(
        select(func.count())
        .select_from(ChannelBinding)
        .where(
            ChannelBinding.tenant_id == principal.tenant_id,
            ChannelBinding.enabled.is_(True),
            ChannelBinding.owner_mode == 'self_runtime',
        )
    )
    return dict(
        enabled=get_settings().enable_channel_runtime,
        platforms=get_args(Platform),
        active_bindings=count,
    )
