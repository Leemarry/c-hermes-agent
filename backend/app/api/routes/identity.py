import hashlib
import secrets
from datetime import timedelta
from typing import Annotated
from urllib.parse import urlencode
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_web_session
from app.api.routes.stewards import _now
from app.core.config import get_settings
from app.db.session import get_db
from app.models import ExternalIdentityAuthSession as Session, ExternalIdentityLink as Link
from app.schemas.steward import Contract, ExternalIdentityLinkOut
from app.services.audit_service import record_audit
from app.services.permission_service import AuthPrincipal

router = APIRouter(prefix="/stewards/identity", tags=["Identity links"])
Web = Annotated[AuthPrincipal, Depends(require_web_session)]
DB = Annotated[AsyncSession, Depends(get_db)]
PLATFORM = "feishu_dm"


class OAuthComplete(Contract):
    code: str = Field(min_length=1, max_length=512)
    state: str = Field(min_length=16, max_length=256)


def configured():
    settings = get_settings()
    if not all(
        v.strip()
        for v in (
            settings.feishu_oauth_app_id,
            settings.feishu_oauth_app_secret,
            settings.feishu_oauth_redirect_uri,
        )
    ) or not settings.feishu_oauth_api_base.startswith("https://"):
        raise HTTPException(503, "飞书身份绑定尚未配置")
    return settings


def state_hash(state):
    return hashlib.sha256(state.encode()).hexdigest()


async def audit(db, principal, action, target):
    await record_audit(
        db,
        action="steward.identity_" + action,
        actor_user_id=principal.user.id,
        target_type=target.__tablename__,
        target_id=target.id,
        ip_address=principal.ip_address,
    )
    await db.commit()


@router.get("/links/me", response_model=list[ExternalIdentityLinkOut])
async def my_links(db: DB, principal: Web):
    return (
        await db.scalars(
            select(Link)
            .where(Link.tenant_id == principal.tenant_id, Link.user_id == principal.user.id)
            .order_by(Link.id)
        )
    ).all()


@router.post("/feishu/oauth/start")
async def start(db: DB, principal: Web):
    settings = configured()
    state = secrets.token_urlsafe(32)
    session = Session(
        tenant_id=principal.tenant_id,
        user_id=principal.user.id,
        platform=PLATFORM,
        state_hash=state_hash(state),
        expires_at=_now() + timedelta(seconds=settings.identity_oauth_ttl_seconds),
    )
    db.add(session)
    await db.flush()
    await audit(db, principal, "oauth_start", session)
    query = urlencode(
        dict(
            client_id=settings.feishu_oauth_app_id,
            redirect_uri=settings.feishu_oauth_redirect_uri,
            response_type="code",
            state=state,
        )
    )
    return {
        "authorize_url": settings.feishu_oauth_authorize_url + "?" + query,
        "expires_at": session.expires_at,
    }


async def exchange_identity(settings, code):
    base = settings.feishu_oauth_api_base.rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                base + "/authen/v2/oauth/token",
                json={
                    "grant_type": "authorization_code",
                    "client_id": settings.feishu_oauth_app_id,
                    "client_secret": settings.feishu_oauth_app_secret,
                    "code": code,
                    "redirect_uri": settings.feishu_oauth_redirect_uri,
                },
            )
            data = response.raise_for_status().json()
            token = data["access_token"]
            if (
                data.get("code", 0) != 0
                or not isinstance(token, str)
                or not token
                or not token.isascii()
                or not token.isprintable()
                or any(c.isspace() for c in token)
            ):
                raise ValueError
            response = await client.get(
                base + "/authen/v1/user_info", headers={"Authorization": "Bearer " + token}
            )
            data = response.raise_for_status().json()
            identity = data["data"]["open_id"]
            if (
                data.get("code") != 0
                or not isinstance(identity, str)
                or not 1 <= len(identity) <= 255
                or not identity.isprintable()
                or any(c.isspace() for c in identity)
            ):
                raise ValueError
            return identity
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        raise HTTPException(502, "飞书身份验证失败，请重新授权") from None


@router.post("/feishu/oauth/complete", response_model=ExternalIdentityLinkOut)
async def complete(body: OAuthComplete, db: DB, principal: Web):
    settings = configured()
    uid = principal.user.id
    consumed = await db.scalar(
        update(Session)
        .where(
            Session.tenant_id == principal.tenant_id,
            Session.state_hash == state_hash(body.state),
            Session.platform == PLATFORM,
            Session.user_id == uid,
            Session.consumed_at.is_(None),
            Session.expires_at > func.clock_timestamp(),
        )
        .values(consumed_at=func.clock_timestamp())
        .returning(Session.id)
    )
    if consumed is None:
        raise HTTPException(400, "授权请求无效、已使用或已过期")
    # Keep state single-use even on provider failure. No database lock during network I/O.
    await db.commit()
    identity = await exchange_identity(settings, body.code)
    link = await db.scalar(
        insert(Link)
        .values(
            tenant_id=principal.tenant_id,
            user_id=uid,
            external_user_id=identity,
            platform=PLATFORM,
            verified_at=_now(),
        )
        .on_conflict_do_update(
            constraint="uq_external_identity",
            set_={"verified_at": _now()},
            where=Link.user_id == uid,
        )
        .returning(Link)
    )
    if not link:
        raise HTTPException(409, "该飞书身份已关联其他员工")
    await audit(db, principal, "link_verified", link)
    return link


@router.delete("/links/{link_id}", status_code=204)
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
        raise HTTPException(404, "身份绑定不存在")
    if link.verified_at:
        link.verified_at = None
        await audit(db, principal, "unlink", link)
