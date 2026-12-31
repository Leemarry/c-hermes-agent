"""Kernel business-service registry API (metadata only, never imports service code)."""
from __future__ import annotations

import secrets
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal, require_web_session
from app.biz_registry.loader import (
    list_registry_admin_view,
    manifest_dict_to_definition,
    refresh_registry_from_db,
    upsert_db_module_cache,
    visible_biz_modules_for_user,
)
from app.core.config import get_settings
from app.db.session import get_db
from app.models.registry import RegisteredService
from app.models.tenant import Tenant
from app.services.admin_rbac_service import resolve_user_permissions
from app.services.audit_service import record_audit
from app.services.permission_service import AuthPrincipal

router = APIRouter(prefix='/biz-registry', tags=['Business Service Registry'])


class TenantBizModulesUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enabled_biz: list[str]


def _require_super_admin(principal: AuthPrincipal = Depends(require_web_session)) -> AuthPrincipal:
    if principal.user.global_role != 'super_admin':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='仅总监管可管理企业业务模块开关')
    return principal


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
    principal: AuthPrincipal = Depends(_require_super_admin),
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
    principal: AuthPrincipal = Depends(_require_super_admin),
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
    x_service_token: str = Header(default='', alias='X-Service-Token'),
    db: AsyncSession = Depends(get_db),
):
    expected = get_settings().internal_service_token
    if not expected or not x_service_token or not secrets.compare_digest(x_service_token, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='无效的服务注册凭证')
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
