"""P4 Ecosystem Harness node registry (local_private / hermes / byo / platform) with hard privacy caps."""
from __future__ import annotations

import hashlib
import secrets
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_super_admin_web
from app.db.session import get_db
from app.models.registry import HarnessRegistration
from app.services.audit_service import record_audit
from app.services.permission_service import AuthPrincipal

router = APIRouter(prefix='/harness-registry', tags=['Harness Ecosystem Registry'])


def hash_harness_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.strip().encode('utf-8')).hexdigest()


def _generate_harness_key() -> tuple[str, str]:
    raw = f'hrn_{secrets.token_urlsafe(24)}'
    return raw, hash_harness_key(raw)


def _serialize_reg(
    reg: HarnessRegistration, *, harness_key: str | None = None
) -> dict[str, Any]:
    out: dict[str, Any] = {
        'id': str(reg.id),
        'name': reg.name,
        'harness_type': reg.harness_type,
        'endpoint_url': reg.endpoint_url,
        'is_local_private': bool(reg.is_local_private),
        'max_privacy_mode': reg.max_privacy_mode,
        'status': reg.status,
        'last_seen_at': reg.last_seen_at.isoformat() if reg.last_seen_at else None,
        'created_at': reg.created_at.isoformat() if reg.created_at else None,
        'updated_at': reg.updated_at.isoformat() if reg.updated_at else None,
    }
    if harness_key is not None:
        out['harness_key'] = harness_key
    return out


def _enforce_privacy_policy(
    *, harness_type: str, is_local_private: bool, max_privacy_mode: str
) -> tuple[bool, str]:
    if harness_type == 'byo':
        if is_local_private or max_privacy_mode != 'cloud_allowed':
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail='隐私红线：BYO 外部客户端仅允许 cloud_allowed 空间，禁止开启 local_only 或本地私有标记',
            )
        return False, 'cloud_allowed'
    if max_privacy_mode == 'local_only' and not is_local_private:
        if harness_type == 'local_private':
            return True, 'local_only'
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='隐私红线：仅已认证本地私有节点（is_local_private=true）可授权读取 local_only 空间',
        )
    return bool(is_local_private), max_privacy_mode


class HarnessRegistrationCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=120)
    harness_type: Literal['platform', 'local_private', 'hermes', 'byo'] = 'local_private'
    endpoint_url: str = Field(default='', max_length=512)
    is_local_private: bool = False
    max_privacy_mode: Literal['cloud_allowed', 'local_only'] = 'cloud_allowed'


class HarnessRegistrationUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str | None = Field(default=None, min_length=1, max_length=120)
    endpoint_url: str | None = Field(default=None, max_length=512)
    is_local_private: bool | None = None
    max_privacy_mode: Literal['cloud_allowed', 'local_only'] | None = None
    status: Literal['active', 'disabled'] | None = None
    rotate_key: bool = False


@router.get('')
async def list_harness_registrations(
    principal: AuthPrincipal = Depends(require_super_admin_web),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        (
            await db.execute(
                select(HarnessRegistration)
                .where(HarnessRegistration.tenant_id == principal.tenant_id)
                .order_by(HarnessRegistration.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return {'registrations': [_serialize_reg(r) for r in rows]}


@router.post('', status_code=status.HTTP_201_CREATED)
async def create_harness_registration(
    body: HarnessRegistrationCreate,
    principal: AuthPrincipal = Depends(require_super_admin_web),
    db: AsyncSession = Depends(get_db),
):
    effective_local = True if body.harness_type == 'local_private' else body.is_local_private
    effective_local, effective_privacy = _enforce_privacy_policy(
        harness_type=body.harness_type,
        is_local_private=effective_local,
        max_privacy_mode=body.max_privacy_mode,
    )
    raw_key, key_hash = _generate_harness_key()
    reg = HarnessRegistration(
        tenant_id=principal.tenant_id,
        name=body.name.strip(),
        harness_type=body.harness_type,
        endpoint_url=body.endpoint_url.strip(),
        api_key_hash=key_hash,
        is_local_private=effective_local,
        max_privacy_mode=effective_privacy,
        status='active',
        created_by=principal.user.id,
    )
    db.add(reg)
    await db.flush()
    await record_audit(
        db,
        action='harness_registry.created',
        target_type='harness_registration',
        target_id=reg.id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        ip_address=principal.ip_address,
        detail_json={
            'name': reg.name,
            'harness_type': reg.harness_type,
            'is_local_private': reg.is_local_private,
            'max_privacy_mode': reg.max_privacy_mode,
        },
    )
    await db.commit()
    await db.refresh(reg)
    return _serialize_reg(reg, harness_key=raw_key)


@router.patch('/{reg_id}')
async def update_harness_registration(
    reg_id: uuid.UUID,
    body: HarnessRegistrationUpdate,
    principal: AuthPrincipal = Depends(require_super_admin_web),
    db: AsyncSession = Depends(get_db),
):
    reg = await db.scalar(
        select(HarnessRegistration)
        .where(
            HarnessRegistration.tenant_id == principal.tenant_id,
            HarnessRegistration.id == reg_id,
        )
        .with_for_update()
    )
    if reg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Harness 节点登记不存在')
    next_local = reg.is_local_private if body.is_local_private is None else body.is_local_private
    next_privacy = body.max_privacy_mode or reg.max_privacy_mode
    effective_local, effective_privacy = _enforce_privacy_policy(
        harness_type=reg.harness_type,
        is_local_private=next_local,
        max_privacy_mode=next_privacy,
    )
    url_changed = (
        body.endpoint_url is not None and body.endpoint_url.strip() != (reg.endpoint_url or '')
    )
    if body.name is not None:
        reg.name = body.name.strip()
    if body.endpoint_url is not None:
        reg.endpoint_url = body.endpoint_url.strip()
    reg.is_local_private = effective_local
    reg.max_privacy_mode = effective_privacy
    if body.status is not None:
        reg.status = body.status

    new_raw_key: str | None = None
    # Redline #8: changing endpoint_url MUST invalidate old credential and rotate key
    if body.rotate_key or url_changed:
        new_raw_key, reg.api_key_hash = _generate_harness_key()

    await record_audit(
        db,
        action='harness_registry.updated',
        target_type='harness_registration',
        target_id=reg.id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        ip_address=principal.ip_address,
        detail_json={
            'status': reg.status,
            'max_privacy_mode': reg.max_privacy_mode,
            'url_changed': url_changed,
            'key_rotated': bool(new_raw_key),
        },
    )
    await db.commit()
    await db.refresh(reg)
    return _serialize_reg(reg, harness_key=new_raw_key)


@router.delete('/{reg_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_harness_registration(
    reg_id: uuid.UUID,
    principal: AuthPrincipal = Depends(require_super_admin_web),
    db: AsyncSession = Depends(get_db),
):
    reg = await db.scalar(
        select(HarnessRegistration)
        .where(
            HarnessRegistration.tenant_id == principal.tenant_id,
            HarnessRegistration.id == reg_id,
        )
        .with_for_update()
    )
    if reg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Harness 节点登记不存在')
    await record_audit(
        db,
        action='harness_registry.deleted',
        target_type='harness_registration',
        target_id=reg.id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        ip_address=principal.ip_address,
        detail_json={'name': reg.name, 'harness_type': reg.harness_type},
    )
    await db.delete(reg)
    await db.commit()
