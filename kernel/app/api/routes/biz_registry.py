"""Kernel business-service registry API (metadata only, never imports service code)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal
from app.biz_registry.loader import visible_biz_modules_for_user
from app.core.config import get_settings
from app.db.session import get_db
from app.models.registry import RegisteredService
from app.models.tenant import Tenant
from app.services.admin_rbac_service import resolve_user_permissions
from app.services.permission_service import AuthPrincipal

router = APIRouter(prefix='/biz-registry', tags=['Business Service Registry'])


@router.get('/services')
async def list_visible_services(
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    tenant = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id))
    perms = set(await resolve_user_permissions(db, principal.user))
    return {
        'services': visible_biz_modules_for_user(
            tenant, perms, is_super_admin=principal.user.global_role == 'super_admin',
        )
    }


@router.post('/services', status_code=status.HTTP_201_CREATED)
async def register_service(
    payload: dict[str, Any],
    x_service_token: str = Header(default='', alias='X-Service-Token'),
    db: AsyncSession = Depends(get_db),
):
    if not x_service_token or x_service_token != get_settings().internal_service_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='无效的服务注册凭证')
    service_id = str(payload.get('id') or '').strip()
    if not service_id:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='缺少服务 id')
    row = await db.scalar(select(RegisteredService).where(RegisteredService.service_id == service_id))
    if row is None:
        row = RegisteredService(
            service_id=service_id,
            name=str(payload.get('name') or service_id),
            version=str(payload.get('version') or '0.1.0'),
            api_base_url=str(payload.get('api_base_url') or ''),
            web_entry_url=str(payload.get('web_entry_url') or ''),
            manifest_json=payload,
        )
        db.add(row)
    else:
        row.name = str(payload.get('name') or row.name)
        row.version = str(payload.get('version') or row.version)
        row.api_base_url = str(payload.get('api_base_url') or row.api_base_url)
        row.web_entry_url = str(payload.get('web_entry_url') or row.web_entry_url)
        row.manifest_json = payload
        row.status = 'active'
    await db.commit()
    await db.refresh(row)
    return {'id': row.service_id, 'status': row.status}
