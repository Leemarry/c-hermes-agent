"""Kernel business-service registry API (metadata only, never imports service code)."""
from __future__ import annotations

import asyncio
import json
import secrets
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_current_principal,
    require_internal_service,
    require_super_admin_web,
)
from app.biz_registry.loader import (
    list_registry_admin_view,
    manifest_dict_to_definition,
    refresh_registry_from_db,
    upsert_db_module_cache,
    visible_biz_modules_for_user,
)
from app.core.security import encrypt_secret
from app.db.session import get_db
from app.models.drawer import Drawer
from app.models.registry import (
    ExternalEventDelivery,
    ExternalEventSubscription,
    RegisteredService,
)
from app.models.tenant import Tenant
from app.services.admin_rbac_service import resolve_user_permissions
from app.services.audit_service import record_audit
from app.services.external_event_service import deliver_single_external_event
from app.services.permission_service import AuthPrincipal

router = APIRouter(prefix='/biz-registry', tags=['Business Service Registry'])


class TenantBizModulesUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enabled_biz: list[str]


@router.get('/services')
async def list_visible_services(
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    await refresh_registry_from_db(db)
    tenant = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id))
    perms = set(await resolve_user_permissions(db, principal.user))
    return {
        'services': visible_biz_modules_for_user(
            tenant, perms, is_super_admin=principal.user.global_role == 'super_admin',
        )
    }


@router.get('/admin/services')
async def list_admin_services(
    principal: AuthPrincipal = Depends(require_super_admin_web),
    db: AsyncSession = Depends(get_db),
):
    await refresh_registry_from_db(db)
    tenant = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id))
    return {
        'tenant_id': str(principal.tenant_id),
        'tenant_name': tenant.name if tenant is not None else '',
        'services': list_registry_admin_view(tenant),
    }


@router.put('/admin/enabled')
async def update_tenant_enabled_services(
    body: TenantBizModulesUpdate,
    principal: AuthPrincipal = Depends(require_super_admin_web),
    db: AsyncSession = Depends(get_db),
):
    await refresh_registry_from_db(db)
    tenant = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id).with_for_update())
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='企业租户不存在')
    known_ids = {item['id'] for item in list_registry_admin_view(tenant)}
    cleaned = sorted({str(item).strip() for item in body.enabled_biz if str(item).strip()})
    unknown = [item for item in cleaned if item not in known_ids]
    if unknown:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f'存在未注册的业务模块：{", ".join(unknown)}',
        )
    next_settings = dict(tenant.settings_json) if isinstance(tenant.settings_json, dict) else {}
    next_settings['enabled_biz'] = cleaned
    tenant.settings_json = next_settings
    await record_audit(
        db, action='biz_module.updated', target_type='tenant', target_id=tenant.id,
        actor_user_id=principal.user.id, auth_mode=principal.auth_mode,
        ip_address=principal.ip_address, detail_json={'enabled_biz': cleaned},
    )
    await db.commit()
    await db.refresh(tenant)
    return {
        'tenant_id': str(tenant.id),
        'tenant_name': tenant.name,
        'enabled_biz': cleaned,
        'services': list_registry_admin_view(tenant),
    }


@router.post('/services', status_code=status.HTTP_201_CREATED)
async def register_service(
    payload: dict[str, Any],
    _: None = Depends(require_internal_service),
    db: AsyncSession = Depends(get_db),
):
    service_id = str(payload.get('id') or '').strip()
    if not service_id:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='缺少服务 id')
    try:
        validated = manifest_dict_to_definition(payload, fallback_id=service_id)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f'服务清单校验失败：{exc}') from exc
    row = await db.scalar(select(RegisteredService).where(RegisteredService.service_id == service_id))
    if row is None:
        row = RegisteredService(
            service_id=service_id,
            name=validated.name,
            version=validated.version,
            api_base_url=validated.api_base_url,
            web_entry_url=validated.web_entry_url,
            manifest_json=payload,
        )
        db.add(row)
    else:
        row.name = validated.name
        row.version = validated.version
        row.api_base_url = validated.api_base_url
        row.web_entry_url = validated.web_entry_url
        row.manifest_json = payload
        row.status = 'active'
    await db.commit()
    await db.refresh(row)
    upsert_db_module_cache(validated)
    return {'id': row.service_id, 'status': row.status}


class ExternalEventSubscriptionCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    service_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    delivery_mode: Literal['webhook', 'sse'] = 'webhook'
    webhook_url: str | None = Field(default=None, max_length=512)
    event_types: list[str] = Field(default_factory=lambda: ['*'])
    drawer_id: uuid.UUID | None = None
    is_enabled: bool = True


class ExternalEventSubscriptionUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str | None = Field(default=None, min_length=1, max_length=120)
    delivery_mode: Literal['webhook', 'sse'] | None = None
    webhook_url: str | None = Field(default=None, max_length=512)
    event_types: list[str] | None = None
    is_enabled: bool | None = None
    rotate_secret: bool = False


def _serialize_ext_sub(
    sub: ExternalEventSubscription, *, signing_secret: str | None = None
) -> dict[str, Any]:
    out: dict[str, Any] = {
        'id': str(sub.id),
        'service_id': sub.service_id,
        'name': sub.name,
        'delivery_mode': sub.delivery_mode,
        'webhook_url': sub.webhook_url,
        'event_types': list(sub.event_types_json or []),
        'drawer_id': str(sub.drawer_id) if sub.drawer_id else None,
        'is_enabled': bool(sub.is_enabled),
        'has_signing_secret': bool(sub.signing_secret_encrypted),
        'created_at': sub.created_at.isoformat() if sub.created_at else None,
        'updated_at': sub.updated_at.isoformat() if sub.updated_at else None,
    }
    if signing_secret is not None:
        out['signing_secret'] = signing_secret
    return out


def _serialize_ext_delivery(d: ExternalEventDelivery) -> dict[str, Any]:
    return {
        'id': str(d.id),
        'subscription_id': str(d.subscription_id),
        'event_id': d.event_id,
        'event_type': d.event_type,
        'drawer_id': str(d.drawer_id) if d.drawer_id else None,
        'status': d.status,
        'http_status': d.http_status,
        'attempt_count': d.attempt_count,
        'max_attempts': d.max_attempts,
        'last_error': d.last_error or '',
        'next_retry_at': d.next_retry_at.isoformat() if d.next_retry_at else None,
        'delivered_at': d.delivered_at.isoformat() if d.delivered_at else None,
        'created_at': d.created_at.isoformat() if d.created_at else None,
        'payload': d.payload_json or {},
    }


def _validate_webhook_url(url: str | None, delivery_mode: str) -> str | None:
    cleaned = (url or '').strip() or None
    if delivery_mode == 'webhook':
        if not cleaned or not (cleaned.startswith('http://') or cleaned.startswith('https://')):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail='Webhook 模式必须提供合法的 http:// 或 https:// 回调地址',
            )
    return cleaned


@router.get('/event-subscriptions')
async def list_external_event_subscriptions(
    principal: AuthPrincipal = Depends(require_super_admin_web),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        (
            await db.execute(
                select(ExternalEventSubscription)
                .where(ExternalEventSubscription.tenant_id == principal.tenant_id)
                .order_by(ExternalEventSubscription.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return {'subscriptions': [_serialize_ext_sub(r) for r in rows]}


@router.post('/event-subscriptions', status_code=status.HTTP_201_CREATED)
async def create_external_event_subscription(
    body: ExternalEventSubscriptionCreate,
    principal: AuthPrincipal = Depends(require_super_admin_web),
    db: AsyncSession = Depends(get_db),
):
    cleaned_url = _validate_webhook_url(body.webhook_url, body.delivery_mode)
    if body.drawer_id is not None:
        drw = await db.scalar(
            select(Drawer).where(
                Drawer.tenant_id == principal.tenant_id, Drawer.id == body.drawer_id
            )
        )
        if drw is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='目标空间不存在')
        if drw.drawer_type == 'personal':
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail='安全红线：个人空间禁止创建外部事件订阅',
            )
    cleaned_types = sorted({str(t).strip() for t in body.event_types if str(t).strip()}) or ['*']
    raw_secret = f'whsec_{secrets.token_urlsafe(24)}'
    sub = ExternalEventSubscription(
        tenant_id=principal.tenant_id,
        service_id=body.service_id.strip(),
        name=body.name.strip(),
        delivery_mode=body.delivery_mode,
        webhook_url=cleaned_url,
        signing_secret_encrypted=encrypt_secret(raw_secret),
        event_types_json=cleaned_types,
        drawer_id=body.drawer_id,
        is_enabled=body.is_enabled,
        created_by=principal.user.id,
    )
    db.add(sub)
    await db.flush()
    await record_audit(
        db,
        action='external_event.subscription_created',
        target_type='external_event_subscription',
        target_id=sub.id,
        drawer_id=sub.drawer_id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        ip_address=principal.ip_address,
        detail_json={
            'service_id': sub.service_id,
            'delivery_mode': sub.delivery_mode,
            'event_types': cleaned_types,
        },
    )
    await db.commit()
    await db.refresh(sub)
    return _serialize_ext_sub(sub, signing_secret=raw_secret)


@router.patch('/event-subscriptions/{sub_id}')
async def update_external_event_subscription(
    sub_id: uuid.UUID,
    body: ExternalEventSubscriptionUpdate,
    principal: AuthPrincipal = Depends(require_super_admin_web),
    db: AsyncSession = Depends(get_db),
):
    sub = await db.scalar(
        select(ExternalEventSubscription)
        .where(
            ExternalEventSubscription.tenant_id == principal.tenant_id,
            ExternalEventSubscription.id == sub_id,
        )
        .with_for_update()
    )
    if sub is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='外部事件订阅不存在')
    next_mode = body.delivery_mode or sub.delivery_mode
    next_url = body.webhook_url if body.webhook_url is not None else sub.webhook_url
    cleaned_url = _validate_webhook_url(next_url, next_mode)
    if body.name is not None:
        sub.name = body.name.strip()
    sub.delivery_mode = next_mode
    sub.webhook_url = cleaned_url
    if body.event_types is not None:
        sub.event_types_json = sorted(
            {str(t).strip() for t in body.event_types if str(t).strip()}
        ) or ['*']
    if body.is_enabled is not None:
        sub.is_enabled = body.is_enabled
    rotated_secret: str | None = None
    if body.rotate_secret:
        rotated_secret = f'whsec_{secrets.token_urlsafe(24)}'
        sub.signing_secret_encrypted = encrypt_secret(rotated_secret)
    await record_audit(
        db,
        action='external_event.subscription_updated',
        target_type='external_event_subscription',
        target_id=sub.id,
        drawer_id=sub.drawer_id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        ip_address=principal.ip_address,
        detail_json={
            'delivery_mode': sub.delivery_mode,
            'is_enabled': sub.is_enabled,
            'rotated_secret': bool(rotated_secret),
        },
    )
    await db.commit()
    await db.refresh(sub)
    return _serialize_ext_sub(sub, signing_secret=rotated_secret)


@router.delete('/event-subscriptions/{sub_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_external_event_subscription(
    sub_id: uuid.UUID,
    principal: AuthPrincipal = Depends(require_super_admin_web),
    db: AsyncSession = Depends(get_db),
):
    sub = await db.scalar(
        select(ExternalEventSubscription)
        .where(
            ExternalEventSubscription.tenant_id == principal.tenant_id,
            ExternalEventSubscription.id == sub_id,
        )
        .with_for_update()
    )
    if sub is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='外部事件订阅不存在')
    await record_audit(
        db,
        action='external_event.subscription_deleted',
        target_type='external_event_subscription',
        target_id=sub.id,
        drawer_id=sub.drawer_id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        ip_address=principal.ip_address,
        detail_json={'service_id': sub.service_id, 'name': sub.name},
    )
    await db.execute(
        delete(ExternalEventDelivery).where(
            ExternalEventDelivery.tenant_id == principal.tenant_id,
            ExternalEventDelivery.subscription_id == sub.id,
        )
    )
    await db.delete(sub)
    await db.commit()


@router.get('/event-subscriptions/{sub_id}/deliveries')
async def list_external_event_deliveries(
    sub_id: uuid.UUID,
    limit: int = Query(default=30, ge=1, le=200),
    principal: AuthPrincipal = Depends(require_super_admin_web),
    db: AsyncSession = Depends(get_db),
):
    sub = await db.scalar(
        select(ExternalEventSubscription).where(
            ExternalEventSubscription.tenant_id == principal.tenant_id,
            ExternalEventSubscription.id == sub_id,
        )
    )
    if sub is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='外部事件订阅不存在')
    rows = (
        (
            await db.execute(
                select(ExternalEventDelivery)
                .where(
                    ExternalEventDelivery.tenant_id == principal.tenant_id,
                    ExternalEventDelivery.subscription_id == sub_id,
                )
                .order_by(ExternalEventDelivery.created_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return {'deliveries': [_serialize_ext_delivery(r) for r in rows]}


@router.post('/event-subscriptions/{sub_id}/test')
async def send_external_event_test(
    sub_id: uuid.UUID,
    principal: AuthPrincipal = Depends(require_super_admin_web),
    db: AsyncSession = Depends(get_db),
):
    sub = await db.scalar(
        select(ExternalEventSubscription).where(
            ExternalEventSubscription.tenant_id == principal.tenant_id,
            ExternalEventSubscription.id == sub_id,
        )
    )
    if sub is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='外部事件订阅不存在')
    delivery = ExternalEventDelivery(
        tenant_id=principal.tenant_id,
        subscription_id=sub.id,
        event_id=f'evt_test_{uuid.uuid4().hex[:16]}',
        event_type='system.ping',
        drawer_id=sub.drawer_id,
        payload_json={'event_type': 'system.ping', 'service_id': sub.service_id, 'test': True},
        status='pending',
        attempt_count=0,
        max_attempts=1,
    )
    db.add(delivery)
    await db.flush()
    if sub.delivery_mode == 'webhook':
        await deliver_single_external_event(db, delivery, sub)
    else:
        delivery.status = 'delivered'
    await db.commit()
    await db.refresh(delivery)
    return _serialize_ext_delivery(delivery)


@router.get('/event-subscriptions/{sub_id}/stream')
async def stream_external_events_sse(
    sub_id: uuid.UUID,
    once: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    if principal.user.global_role != 'super_admin':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='仅总监管可接入外部事件流')
    sub = await db.scalar(
        select(ExternalEventSubscription).where(
            ExternalEventSubscription.tenant_id == principal.tenant_id,
            ExternalEventSubscription.id == sub_id,
        )
    )
    if sub is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='外部事件订阅不存在')
    if not sub.is_enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='该外部事件订阅已停用')
    rows = (
        (
            await db.execute(
                select(ExternalEventDelivery)
                .where(
                    ExternalEventDelivery.tenant_id == principal.tenant_id,
                    ExternalEventDelivery.subscription_id == sub.id,
                )
                .order_by(ExternalEventDelivery.created_at.asc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        if row.status == 'pending':
            row.status = 'delivered'
    if rows:
        await db.commit()

    async def event_gen():
        for row in rows:
            data = json.dumps(_serialize_ext_delivery(row), ensure_ascii=False)
            yield f'id: {row.event_id}\nevent: {row.event_type}\ndata: {data}\n\n'
        if once:
            yield 'event: end\ndata: {"done":true}\n\n'
            return
        yield ': heartbeat\n\n'
        await asyncio.sleep(0.1)

    return StreamingResponse(event_gen(), media_type='text/event-stream')
