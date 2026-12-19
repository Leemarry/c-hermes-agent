import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal
from app.db.session import get_db
from app.models.asset import AssetNode
from app.models.drawer import Drawer
from app.models.org import User
from app.models.wiki_and_ai import WikiPage, WikiRevision
from app.services.governance_service import decide_asset_locked, decide_wiki_locked, list_governance_history
from app.services.permission_service import AuthPrincipal, resolve_drawer_access

router = APIRouter(prefix='/governance', tags=['Governance'])


class ContentDecisionRequest(BaseModel):
    decision: str
    note: str = ''


@router.get('/pending')
async def list_pending_governance_items(
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    pending_assets = (
        await db.execute(
            select(AssetNode)
            .where(
                AssetNode.publish_status.in_(['pending_stage1', 'pending_stage2']),
                AssetNode.is_deleted.is_(False),
            )
            .order_by(AssetNode.created_at.desc())
        )
    ).scalars().all()
    pending_revs = (
        await db.execute(
            select(WikiRevision)
            .where(WikiRevision.status == 'candidate_pending')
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
            approvable_map[d.id] = acc.allows('approve_access')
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
        is_final = principal.user.global_role == 'super_admin' or drawer.owner_user_id == principal.user.id
        if a.publish_status == 'pending_stage2' and not is_final:
            continue
        meta = a.extracted_metadata_json or {}
        asset_items.append({
            'id': str(a.id),
            'drawer_id': str(drawer.id),
            'drawer_name': drawer.name,
            'governance_mode': drawer.governance_mode,
            'title': a.title,
            'publish_status': a.publish_status,
            'creator_name': creator_map.get(a.created_by, 'Unknown'),
            'can_skip_stage1': bool(drawer.governance_mode == 'two_tier' and a.publish_status == 'pending_stage1' and is_final),
            'ai_summary': str(meta.get('vision_description') or meta.get('text_summary') or '')[:240],
            'review_assessment': meta.get('review_assessment') if isinstance(meta.get('review_assessment'), dict) else None,
            'created_at': a.created_at,
        })
    wiki_items = []
    for r in pending_revs:
        page = pages_map.get(r.wiki_page_id)
        if page is None:
            continue
        drawer = drawers_map.get(page.drawer_id)
        if drawer is None or not approvable_map.get(drawer.id):
            continue
        wiki_items.append({
            'revision_id': str(r.id),
            'wiki_page_id': str(page.id),
            'drawer_id': str(drawer.id),
            'drawer_name': drawer.name,
            'page_title': page.title,
            'revision_num': r.revision_num,
            'change_summary': r.change_summary,
            'diff_patch': r.diff_patch,
            'created_at': r.created_at,
        })
    return {'pending_assets': asset_items, 'pending_wiki_revisions': wiki_items}


@router.get('/history')
async def get_governance_history(
    limit: int = Query(default=60, ge=1, le=200),
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    return await list_governance_history(db, principal=principal, limit=limit)


@router.post('/assets/{asset_id}/decide')
async def decide_asset_publication(
    asset_id: uuid.UUID,
    body: ContentDecisionRequest,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    return await decide_asset_locked(
        db,
        asset_id=asset_id,
        decision=body.decision,
        note=body.note,
        principal=principal,
    )


@router.post('/wiki-revisions/{revision_id}/decide')
async def decide_wiki_revision(
    revision_id: uuid.UUID,
    body: ContentDecisionRequest,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    return await decide_wiki_locked(
        db,
        revision_id=revision_id,
        decision=body.decision,
        note=body.note,
        principal=principal,
    )
