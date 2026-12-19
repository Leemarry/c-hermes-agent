"""Cross-department relay REST API (web-session confirmed actions)."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_web_session
from app.db.session import get_db
from app.models.enterprise import AssetRelay
from app.services.admin_rbac_service import resolve_user_permissions
from app.services.pipeline_service import enqueue_ingest_job
from app.services.permission_service import AuthPrincipal
from app.services.relay_service import (
    RELAY_MODES, adopt_relay, create_relays, feedback_relay, forward_relay,
    lock_relay, retract_relay, serialize_relay,
)

router = APIRouter(prefix='/relays', tags=['Relays'])


class RelayCreate(BaseModel):
    asset_id: uuid.UUID
    recipient_user_ids: list[uuid.UUID] = Field(default_factory=list)
    relay_mode: str = 'dept_handoff'
    recommendation_note: str = Field(default='', max_length=500)
    expires_days: int = Field(default=7, ge=1, le=90)
    confirm_risk: bool = False


class RelayNote(BaseModel):
    note: str = Field(default='', max_length=500)


class RelayFeedback(BaseModel):
    note: str = Field(..., min_length=1, max_length=500)


class RelayForward(BaseModel):
    target_drawer_id: uuid.UUID
    target_collection_id: uuid.UUID | None = None
    commit_message: str = Field(default='跨部门接力转发至本部门抽屉', max_length=500)


@router.post('', status_code=status.HTTP_201_CREATED)
async def create_relay(
    body: RelayCreate,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    if body.relay_mode not in RELAY_MODES:
        raise HTTPException(status_code=400, detail='接力方式仅支持 temp_share / dept_handoff / public_promote')
    relays = await create_relays(
        db, sender=principal.user, asset_id=body.asset_id,
        recipient_user_ids=body.recipient_user_ids, relay_mode=body.relay_mode,
        recommendation_note=body.recommendation_note, expires_days=body.expires_days,
        risk_confirmed=body.confirm_risk,
    )
    await db.commit()
    items = [await serialize_relay(db, r, principal.user) for r in relays]
    out = {'items': items, 'relays': items, 'count': len(items)}
    if len(items) == 1:
        out['id'] = items[0]['id']
        out['short_code'] = items[0]['short_code']
        out['status'] = items[0]['status']
    return out


@router.get('/inbox')
async def relay_inbox(
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    rows = (await db.execute(select(AssetRelay).where(
        AssetRelay.tenant_id == principal.user.tenant_id,
        AssetRelay.recipient_user_id == principal.user.id,
    ).order_by(AssetRelay.created_at.desc()).limit(100))).scalars().all()
    return [await serialize_relay(db, r, principal.user) for r in rows]


@router.get('/sent')
async def relay_sent(
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    rows = (await db.execute(select(AssetRelay).where(
        AssetRelay.tenant_id == principal.user.tenant_id,
        AssetRelay.sender_user_id == principal.user.id,
    ).order_by(AssetRelay.created_at.desc()).limit(100))).scalars().all()
    return [await serialize_relay(db, r, principal.user) for r in rows]


@router.post('/{relay_id}/adopt')
async def adopt(
    relay_id: uuid.UUID,
    body: RelayNote | None = None,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    relay = await lock_relay(db, tenant_id=principal.user.tenant_id, relay_id=relay_id)
    await adopt_relay(db, relay, principal.user, note=(body.note if body is not None else ''))
    await db.commit()
    return await serialize_relay(db, relay, principal.user)


@router.post('/{relay_id}/feedback')
async def feedback(
    relay_id: uuid.UUID,
    body: RelayFeedback,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    relay = await lock_relay(db, tenant_id=principal.user.tenant_id, relay_id=relay_id)
    await feedback_relay(db, relay, principal.user, body.note)
    await db.commit()
    return await serialize_relay(db, relay, principal.user)


@router.post('/{relay_id}/forward')
async def forward(
    relay_id: uuid.UUID,
    body: RelayForward,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    relay = await lock_relay(db, tenant_id=principal.user.tenant_id, relay_id=relay_id)
    relay, node, version = await forward_relay(
        db, relay, principal.user, target_drawer_id=body.target_drawer_id,
        target_collection_id=body.target_collection_id, commit_message=body.commit_message,
    )
    await db.commit()
    await enqueue_ingest_job(node.id, version.id)
    serialized = await serialize_relay(db, relay, principal.user)
    return {
        'relay': serialized,
        'asset_id': str(node.id),
        'forwarded_asset_id': str(node.id),
        'version_id': str(version.id),
        'publish_status': node.publish_status,
    }


@router.post('/{relay_id}/retract')
async def retract(
    relay_id: uuid.UUID,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    relay = await lock_relay(db, tenant_id=principal.user.tenant_id, relay_id=relay_id)
    perms = await resolve_user_permissions(db, principal.user)
    can_manage = principal.user.global_role == 'super_admin' or 'relay.manage_org' in perms
    await retract_relay(db, relay, principal.user, can_manage_org=can_manage)
    await db.commit()
    return await serialize_relay(db, relay, principal.user)
