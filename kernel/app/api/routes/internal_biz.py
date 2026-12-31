"""Internal service-to-service endpoints for independent business services.

Protected by shared X-Service-Token plus the end user's bearer token (get_current_principal).
Business services never read Kernel tables; all ACL / delegation / audit stays in Kernel.
"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal
from app.core.config import get_settings
from app.core.tenant import tenant_scope
from app.db.session import get_db
from app.models.asset import AssetNode
from app.models.drawer import Drawer, QuotaPool
from app.models.org import User
from app.services.admin_rbac_service import resolve_user_permissions
from app.services.audit_service import record_audit
from app.services.event_service import publish_event
from app.services.permission_service import AuthPrincipal, require_agent_delegation
from app.services.search_service import compute_user_acl_filters

router = APIRouter(prefix='/internal/biz', tags=['Internal Business Bridge'])


def _require_service_token(x_service_token: str) -> None:
    expected = get_settings().internal_service_token
    if not expected or x_service_token != expected:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='无效的内部服务凭证')


class AuthorizeIn(BaseModel):
    allowed_perms: list[str] = Field(default_factory=list)
    scope_key: str | None = None
    action: str = ''
    target_type: str = 'business_service'
    drawer_id: uuid.UUID | None = None
    target_id: uuid.UUID | None = None


@router.post('/authorize')
async def authorize_business_action(
    body: AuthorizeIn,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str = Header(default='', alias='X-Service-Token'),
):
    _require_service_token(x_service_token)
    perms = set(await resolve_user_permissions(db, principal.user))
    if principal.user.global_role != 'super_admin' and body.allowed_perms and not (set(body.allowed_perms) & perms):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='缺少业务服务所需的功能权限')
    grant_id: str | None = None
    if body.scope_key:
        grant = await require_agent_delegation(
            db, principal, scope_key=body.scope_key, action=body.action or 'business.action',
            target_type=body.target_type, drawer_id=body.drawer_id, target_id=body.target_id,
        )
        grant_id = str(grant.id) if grant is not None else None
    return {'permissions': sorted(perms), 'grant_id': grant_id}


@router.post('/accessible-drawers')
async def accessible_drawers(
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str = Header(default='', alias='X-Service-Token'),
):
    _require_service_token(x_service_token)
    acl = await compute_user_acl_filters(db, principal.user)
    return {'drawer_ids': [str(item) for item in acl.keys()]}


class UserValidateIn(BaseModel):
    user_id: uuid.UUID


@router.post('/users/validate')
async def validate_tenant_user(
    body: UserValidateIn,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str = Header(default='', alias='X-Service-Token'),
):
    _require_service_token(x_service_token)
    user = await db.scalar(select(User).where(
        User.id == body.user_id, User.tenant_id == principal.tenant_id, User.status == 'active'))
    if user is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='账号不存在或不属于当前企业')
    return {'valid': True, 'user_id': str(user.id)}


class DrawerValidateIn(BaseModel):
    drawer_id: uuid.UUID


@router.post('/drawers/validate')
async def validate_drawer(
    body: DrawerValidateIn,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str = Header(default='', alias='X-Service-Token'),
):
    _require_service_token(x_service_token)
    drawer = await db.scalar(select(Drawer).where(Drawer.id == body.drawer_id, Drawer.tenant_id == principal.tenant_id))
    if drawer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='关联抽屉不存在')
    return {'valid': True, 'drawer_id': str(drawer.id)}


class AssetsValidateIn(BaseModel):
    drawer_id: uuid.UUID
    asset_ids: list[uuid.UUID]


@router.post('/assets/validate')
async def validate_assets(
    body: AssetsValidateIn,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str = Header(default='', alias='X-Service-Token'),
):
    _require_service_token(x_service_token)
    unique_ids = list(dict.fromkeys(body.asset_ids))
    if not unique_ids:
        return {'valid_ids': []}
    found = set((await db.execute(
        select(AssetNode.id).where(
            AssetNode.tenant_id == principal.tenant_id,
            AssetNode.drawer_id == body.drawer_id,
            AssetNode.is_deleted.is_(False),
            AssetNode.id.in_(unique_ids),
        )
    )).scalars().all())
    if len(found) != len(unique_ids):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='现场照片不存在或不属于目标抽屉')
    return {'valid_ids': [str(item) for item in unique_ids]}


class ProvisionDrawerIn(BaseModel):
    name: str
    description: str = ''


@router.post('/drawers/provision', status_code=status.HTTP_201_CREATED)
async def provision_drawer(
    body: ProvisionDrawerIn,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str = Header(default='', alias='X-Service-Token'),
):
    _require_service_token(x_service_token)
    with tenant_scope(principal.tenant_id):
        pool = await db.scalar(select(QuotaPool).where(
            QuotaPool.tenant_id == principal.tenant_id,
            QuotaPool.pool_type == 'org_public',
            QuotaPool.status == 'active',
        ).limit(1))
        if pool is None:
            pool = QuotaPool(
                tenant_id=principal.tenant_id, pool_type='org_public', owner_user_id=principal.user.id,
                quota_limit_bytes=100 * 1024 ** 3, status='active',
            )
            db.add(pool)
            await db.flush()
        drawer = Drawer(
            tenant_id=principal.tenant_id, name=body.name,
            description=body.description,
            drawer_type='department', owner_user_id=principal.user.id, quota_pool_id=pool.id,
            visibility_mode='hidden', join_policy='invite_only', governance_mode='none',
            publish_policy='auto_publish', ai_privacy_mode='cloud_allowed',
        )
        db.add(drawer)
        await db.flush()
        await db.commit()
        return {'drawer_id': str(drawer.id)}


class AuditIn(BaseModel):
    action: str
    target_type: str
    target_id: uuid.UUID | None = None
    drawer_id: uuid.UUID | None = None
    grant_id: uuid.UUID | None = None
    detail: dict[str, Any] = Field(default_factory=dict)
    result: str = 'success'


@router.post('/audit')
async def write_business_audit(
    body: AuditIn,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str = Header(default='', alias='X-Service-Token'),
):
    _require_service_token(x_service_token)
    with tenant_scope(principal.tenant_id):
        await record_audit(
            db,
            action=body.action,
            target_type=body.target_type,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user.id,
            auth_mode=principal.auth_mode,
            agent_token_id=principal.agent_token.id if principal.agent_token else None,
            delegation_grant_id=body.grant_id,
            target_id=body.target_id,
            drawer_id=body.drawer_id,
            detail_json=body.detail,
            ip_address=principal.ip_address,
            result=body.result,
        )
        await db.commit()
    return {'ok': True}


class EventPublishIn(BaseModel):
    event_type: str
    summary: str
    recipient_user_ids: list[uuid.UUID] = Field(default_factory=list)
    drawer_id: uuid.UUID | None = None
    context: dict[str, Any] = Field(default_factory=dict)
    allow_feishu_dm: bool = False


@router.post('/events/publish')
async def publish_business_event(
    body: EventPublishIn,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str = Header(default='', alias='X-Service-Token'),
):
    _require_service_token(x_service_token)
    with tenant_scope(principal.tenant_id):
        event_id = await publish_event(
            db, event_type=body.event_type, summary=body.summary,
            recipient_user_ids=body.recipient_user_ids, drawer_id=body.drawer_id,
            context=body.context, allow_feishu_dm=body.allow_feishu_dm,
        )
        await db.commit()
    return {'event_id': event_id}
