from typing import Annotated
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import require_web_session
from app.db.session import get_db
from app.models import ExternalIdentityLink as Link
from app.schemas.steward import ExternalIdentityLinkOut
from app.services.audit_service import record_audit
from app.services.permission_service import AuthPrincipal

router = APIRouter(prefix='/stewards/identity', tags=['Identity links'])
Web = Annotated[AuthPrincipal, Depends(require_web_session)]
DB = Annotated[AsyncSession, Depends(get_db)]


async def audit(db, principal, action, target):
    await record_audit(
        db,
        action='steward.identity_' + action,
        actor_user_id=principal.user.id,
        target_type=target.__tablename__,
        target_id=target.id,
        ip_address=principal.ip_address,
    )
    await db.commit()


@router.get('/links/me', response_model=list[ExternalIdentityLinkOut])
async def my_links(db: DB, principal: Web):
    return (
        await db.scalars(
            select(Link)
            .where(Link.tenant_id == principal.tenant_id, Link.user_id == principal.user.id)
            .order_by(Link.id)
        )
    ).all()


@router.delete('/links/{link_id}', status_code=204)
async def unlink(link_id: UUID, db: DB, principal: Web):
    link = await db.scalar(
        select(Link)
        .where(
            Link.tenant_id == principal.tenant_id,
            Link.id == link_id,
            Link.user_id == principal.user.id,
        )
        .with_for_update()
    )
    if not link:
        raise HTTPException(404, '身份绑定不存在')
    if link.verified_at:
        link.verified_at = None
        await audit(db, principal, 'unlink', link)
