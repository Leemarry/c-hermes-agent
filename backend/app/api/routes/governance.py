import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal
from app.db.session import get_db
from app.models.asset import AssetNode
from app.models.drawer import Drawer
from app.models.org import User
from app.models.wiki_and_ai import WikiPage, WikiRevision
from app.services.audit_service import record_audit
from app.services.event_service import publish_event
from app.services.permission_service import AuthPrincipal, require_agent_delegation, resolve_drawer_access
from app.services.search_service import collection_acl_clause, compute_user_acl_filters
from app.services.wiki_service import decide_wiki_candidate

router = APIRouter(prefix="/governance", tags=["Governance"])


class ContentDecisionRequest(BaseModel):
    decision: str  # approve | reject | retract
    note: str = ""


@router.get("/pending")
async def list_pending_governance_items(
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    pending_assets = (
        await db.execute(
            select(AssetNode)
            .where(AssetNode.publish_status.in_(["pending_stage1", "pending_stage2"]), AssetNode.is_deleted.is_(False))
            .order_by(AssetNode.created_at.desc())
        )
    ).scalars().all()

    pending_revs = (
        await db.execute(
            select(WikiRevision)
            .where(WikiRevision.status == "candidate_pending")
            .order_by(WikiRevision.created_at.desc())
        )
    ).scalars().all()

    page_ids = list({r.wiki_page_id for r in pending_revs})
    pages_map: dict[uuid.UUID, WikiPage] = {}
    if page_ids:
        pages = (await db.execute(select(WikiPage).where(WikiPage.id.in_(page_ids)))).scalars().all()
        pages_map = {p.id: p for p in pages}

    drawer_ids = list({a.drawer_id for a in pending_assets} | {p.drawer_id for p in pages_map.values()})
    drawers_map: dict[uuid.UUID, Drawer] = {}
    approvable_map: dict[uuid.UUID, bool] = {}
    if drawer_ids:
        drawers = (await db.execute(select(Drawer).where(Drawer.id.in_(drawer_ids)))).scalars().all()
        drawers_map = {d.id: d for d in drawers}
        for d in drawers:
            acc = await resolve_drawer_access(db, principal.user, d)
            approvable_map[d.id] = acc.allows("approve_access")

    creator_ids = list({a.created_by for a in pending_assets})
    creator_map: dict[uuid.UUID, str] = {}
    if creator_ids:
        creators = (await db.execute(select(User).where(User.id.in_(creator_ids)))).scalars().all()
        creator_map = {u.id: u.display_name for u in creators}

    asset_items = []
    for a in pending_assets:
        drawer = drawers_map.get(a.drawer_id)
        if drawer is None or not approvable_map.get(drawer.id):
            continue
        asset_items.append(
            {
                "id": str(a.id),
                "drawer_id": str(drawer.id),
                "drawer_name": drawer.name,
                "governance_mode": drawer.governance_mode,
                "title": a.title,
                "publish_status": a.publish_status,
                "creator_name": creator_map.get(a.created_by, "Unknown"),
                "created_at": a.created_at,
            }
        )

    wiki_items = []
    for r in pending_revs:
        page = pages_map.get(r.wiki_page_id)
        if page is None:
            continue
        drawer = drawers_map.get(page.drawer_id)
        if drawer is None or not approvable_map.get(drawer.id):
            continue
        wiki_items.append(
            {
                "revision_id": str(r.id),
                "wiki_page_id": str(page.id),
                "drawer_id": str(drawer.id),
                "drawer_name": drawer.name,
                "page_title": page.title,
                "revision_num": r.revision_num,
                "change_summary": r.change_summary,
                "diff_patch": r.diff_patch,
                "created_at": r.created_at,
            }
        )

    return {"pending_assets": asset_items, "pending_wiki_revisions": wiki_items}


@router.post("/assets/{asset_id}/decide")
async def decide_asset_publication(
    asset_id: uuid.UUID,
    body: ContentDecisionRequest,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(AssetNode).where(AssetNode.id == asset_id, AssetNode.is_deleted.is_(False))
    if principal.mount_id:
        acl = await compute_user_acl_filters(db, principal.user, allowed_drawer_ids=principal.tool_drawer_ids or set())
        stmt = stmt.where(collection_acl_clause(AssetNode, acl)).with_for_update()
    asset = await db.scalar(stmt)
    if principal.mount_id and (not asset or body.decision not in ("approve", "reject")):
        raise HTTPException(403, "挂载无权处理该内容")
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="资产不存在")
    drawer = (await db.execute(select(Drawer).where(Drawer.id == asset.drawer_id))).scalar_one()
    principal.require_approval_stage(drawer, asset.publish_status, "pending_stage1", "pending_stage2")
    acc = await resolve_drawer_access(db, principal.user, drawer)
    if not acc.allows("approve_access"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权审批该抽屉内容")

    ag_grant = await require_agent_delegation(
        db,
        principal,
        scope_key="governance:approve_content",
        action="governance.decide_asset",
        target_type="asset",
        drawer_id=drawer.id,
        target_id=asset.id,
    )

    if body.decision == "approve":
        if (
            drawer.governance_mode == "two_tier"
            and principal.user.global_role == "sub_admin"
            and asset.publish_status == "pending_stage1"
        ):
            asset.publish_status = "pending_stage2"
        else:
            asset.publish_status = "published"
    elif body.decision == "reject":
        asset.publish_status = "rejected"
    elif body.decision == "retract":
        if principal.user.global_role != "super_admin" and drawer.owner_user_id != principal.user.id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅总监管或抽屉主可撤回")
        asset.publish_status = "retracted"
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="decision 必须为 approve / reject / retract")

    await record_audit(
        db,
        action=f"governance.asset_{asset.publish_status}",
        target_type="asset",
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=ag_grant.id if ag_grant else None,
        target_id=asset.id,
        drawer_id=drawer.id,
        origin_id=asset.origin_id,
        detail_json={"decision": body.decision, "note": body.note},
        ip_address=principal.ip_address,
    )
    await publish_event(
        db,
        event_type="governance.content_decided",
        summary=f"您提交至【{drawer.name}】的《{asset.title}》审核状态已更新为：{asset.publish_status}",
        recipient_user_ids=[asset.created_by],
        drawer_id=drawer.id,
        context={"asset_id": str(asset.id), "publish_status": asset.publish_status},
    )
    await db.commit()
    return {"asset_id": str(asset.id), "publish_status": asset.publish_status}


@router.post("/wiki-revisions/{revision_id}/decide")
async def decide_wiki_revision(
    revision_id: uuid.UUID,
    body: ContentDecisionRequest,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    rev = (await db.execute(select(WikiRevision).where(WikiRevision.id == revision_id))).scalar_one_or_none()
    if rev is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Wiki 候选修订不存在")
    page = (await db.execute(select(WikiPage).where(WikiPage.id == rev.wiki_page_id))).scalar_one()
    drawer = (await db.execute(select(Drawer).where(Drawer.id == page.drawer_id))).scalar_one()

    acc = await resolve_drawer_access(db, principal.user, drawer)
    if not acc.allows("approve_access"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权审批 Wiki 候选修订")

    ag_grant = await require_agent_delegation(
        db,
        principal,
        scope_key="governance:approve_content",
        action="governance.decide_wiki",
        target_type="wiki_revision",
        drawer_id=drawer.id,
        target_id=rev.id,
    )
    if body.decision not in ("approve", "reject"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="decision 必须为 approve 或 reject")

    updated = await decide_wiki_candidate(
        db,
        revision=rev,
        page=page,
        drawer=drawer,
        decider_user_id=principal.user.id,
        decision=body.decision,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=ag_grant.id if ag_grant else None,
    )
    await db.commit()
    return {"revision_id": str(updated.id), "status": updated.status}
