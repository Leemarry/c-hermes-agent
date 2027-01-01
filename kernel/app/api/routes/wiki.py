import uuid
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_current_principal, require_web_session
from app.db.session import get_db
from app.models.asset import AssetNode, Collection, OriginRecord
from app.models.drawer import Drawer
from app.models.org import User
from app.models.wiki_and_ai import WikiCitation, WikiPage, WikiRevision
from app.services.event_service import publish_event, resolve_related_recipients
from app.services.permission_service import (
    AuthPrincipal,
    confirmed_grants,
    delegation_drawers,
    require_agent_delegation,
    resolve_collection_access,
    resolve_drawer_access,
)
from app.services.pipeline_service import compile_drawer_pending_wiki, process_asset_ingest
from app.services.search_service import collection_acl_clause, compute_user_acl_filters
from app.services.wiki_service import human_edit_wiki_page

router = APIRouter(tags=['LLM Wiki'])


class WikiEditRequest(BaseModel):
    content_md: str
    locked_by_human: bool | None = None
    change_summary: str = '人工编辑更新知识页'


class WikiRollbackRequest(BaseModel):
    revision_id: uuid.UUID


def _wiki_write_scope(drawer: Drawer) -> str:
    return (
        'file:submit_public'
        if drawer.drawer_type in ('company_public', 'department')
        else 'file:upload_personal'
    )


def _wiki_publication_clause(review_drawers: list[uuid.UUID]):
    return or_(
        WikiPage.drawer_id.in_(review_drawers),
        WikiPage.current_revision_id.is_not(None),
        WikiPage.content_md != '',
    )


@router.get('/drawers/{drawer_id}/wiki')
async def list_drawer_wiki_pages(
    drawer_id: uuid.UUID,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    drawer = (
        await db.execute(
            select(Drawer).where(
                Drawer.tenant_id == principal.tenant_id,
                Drawer.id == drawer_id,
                Drawer.status == 'active',
            )
        )
    ).scalar_one_or_none()
    if drawer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='抽屉不存在')
    await require_agent_delegation(
        db,
        principal,
        scope_key='file:read',
        action='wiki.list',
        target_type='drawer',
        drawer_id=drawer_id,
    )
    mesh_ids = (principal.tool_drawer_ids or set()) if principal.mount_id else None
    acl_map = await compute_user_acl_filters(
        db, principal.user, allowed_drawer_ids=mesh_ids, agent=bool(principal.agent_token)
    )
    if drawer_id not in acl_map:
        return []
    can_review = not principal.agent_token and acl_map[drawer_id].can_approve
    pages_query = select(WikiPage).where(
        WikiPage.tenant_id == principal.tenant_id,
        WikiPage.drawer_id == drawer_id,
        collection_acl_clause(WikiPage, acl_map),
        _wiki_publication_clause([drawer_id] if can_review else []),
    )
    pages = (await db.execute(pages_query.order_by(WikiPage.updated_at.desc()))).scalars().all()
    cols = (
        (
            await db.execute(
                select(Collection).where(
                    Collection.tenant_id == principal.tenant_id, Collection.drawer_id == drawer_id
                )
            )
        )
        .scalars()
        .all()
    )
    col_name_map = {c.id: c.name for c in cols}
    page_ids = [p.id for p in pages]
    pending_map = (
        dict(
            (
                await db.execute(
                    select(WikiRevision.wiki_page_id, func.count(WikiRevision.id))
                    .where(
                        WikiRevision.tenant_id == principal.tenant_id,
                        WikiRevision.wiki_page_id.in_(page_ids),
                        WikiRevision.status == 'candidate_pending',
                    )
                    .group_by(WikiRevision.wiki_page_id)
                )
            ).all()
        )
        if can_review and page_ids
        else {}
    )
    visible = []
    for p in pages:
        visible.append(
            {
                'id': str(p.id),
                'drawer_id': str(p.drawer_id),
                'collection_id': str(p.collection_id) if p.collection_id else None,
                'collection_name': col_name_map.get(p.collection_id) if p.collection_id else None,
                'slug': p.slug,
                'title': p.title,
                'page_type': p.page_type,
                'locked_by_human': p.locked_by_human,
                'pending_candidates': int(pending_map.get(p.id, 0)),
                'excerpt': p.content_md[:240],
                'updated_at': p.updated_at,
            }
        )
    return visible


@router.get('/wiki/pages/{page_id}')
async def get_wiki_page_detail(
    page_id: uuid.UUID,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    mount_ids = (principal.tool_drawer_ids or set()) if principal.mount_id else None
    if principal.agent_token:
        from app.models import AgentDelegationGrant

        grant = await db.scalar(
            confirmed_grants(principal).where(AgentDelegationGrant.scope_key == 'file:read')
        )
        if not grant:
            await require_agent_delegation(
                db,
                principal,
                scope_key='file:read',
                action='wiki.read',
                target_type='wiki_page',
                target_id=page_id,
            )
        allowed = delegation_drawers(grant)
        if allowed is not None:
            mount_ids = allowed if mount_ids is None else mount_ids & allowed
    acl = await compute_user_acl_filters(
        db, principal.user, allowed_drawer_ids=mount_ids, agent=bool(principal.agent_token)
    )
    stmt = select(WikiPage).where(
        WikiPage.tenant_id == principal.tenant_id,
        WikiPage.id == page_id,
        collection_acl_clause(WikiPage, acl),
    )
    review_drawers = [
        d for d, access in acl.items() if not principal.agent_token and access.can_approve
    ]
    stmt = stmt.where(_wiki_publication_clause(review_drawers))
    if principal.agent_token:
        stmt = stmt.where(WikiPage.content_md != '', WikiPage.page_type.notin_(('index', 'log')))
    page = await db.scalar(stmt)
    if principal.agent_token and page is None:
        raise HTTPException(403, '挂载无权查看该知识页')
    if page is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='知识页不存在')
    drawer = (await db.execute(select(Drawer).where(Drawer.id == page.drawer_id))).scalar_one()
    await require_agent_delegation(
        db,
        principal,
        scope_key='file:read',
        action='wiki.read',
        target_type='wiki_page',
        drawer_id=drawer.id,
        target_id=page.id,
    )
    acc = await resolve_collection_access(db, principal.user, drawer, page.collection_id)
    if not acc.allows('view_meta'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权查看该知识页')
    can_review = page.drawer_id in review_drawers
    revisions = select(WikiRevision).where(
        WikiRevision.tenant_id == principal.tenant_id, WikiRevision.wiki_page_id == page.id
    )
    if not can_review:
        revisions = revisions.where(WikiRevision.status == 'committed')
    sources = (
        select(WikiCitation, AssetNode)
        .join(AssetNode, AssetNode.id == WikiCitation.asset_id)
        .join(WikiRevision, WikiRevision.id == WikiCitation.wiki_revision_id)
        .where(
            WikiCitation.wiki_page_id == page.id,
            WikiRevision.status == 'committed',
            AssetNode.is_deleted.is_(False),
            AssetNode.publish_status == 'published',
        )
    )
    if principal.agent_token:
        revisions = revisions.where(
            WikiRevision.id == page.current_revision_id, WikiRevision.status == 'committed'
        )
        sources = sources.where(WikiCitation.wiki_revision_id == page.current_revision_id)
    sources = sources.where(
        AssetNode.tenant_id == principal.tenant_id,
        WikiCitation.tenant_id == principal.tenant_id,
        collection_acl_clause(AssetNode, acl),
    )
    revs = (await db.scalars(revisions.order_by(WikiRevision.revision_num.desc()))).all()
    citations_rows = (await db.execute(sources)).all()
    citations = []
    seen_origins: set[uuid.UUID] = set()
    unique_rows = []
    for c, asset in citations_rows:
        if c.origin_id in seen_origins:
            continue
        seen_origins.add(c.origin_id)
        unique_rows.append((c, asset))
    origin_ids = list(seen_origins)
    origins_map = (
        {
            o.id: o
            for o in (
                await db.execute(
                    select(OriginRecord).where(
                        OriginRecord.tenant_id == principal.tenant_id,
                        OriginRecord.id.in_(origin_ids),
                    )
                )
            )
            .scalars()
            .all()
        }
        if origin_ids
        else {}
    )
    uploader_ids = list(
        {o.origin_uploader_id for o in origins_map.values() if o.origin_uploader_id}
    )
    uploaders_map = (
        {
            u.id: u
            for u in (await db.execute(select(User).where(User.id.in_(uploader_ids))))
            .scalars()
            .all()
        }
        if uploader_ids
        else {}
    )
    for c, asset in unique_rows:
        origin = origins_map.get(c.origin_id)
        uploader = uploaders_map.get(origin.origin_uploader_id) if origin else None
        citations.append(
            {
                'id': str(c.id),
                'asset_id': str(c.asset_id),
                'asset_title': asset.title if asset else '已删除文件',
                'origin_id': str(c.origin_id),
                'origin_uploader_name': uploader.display_name if uploader else 'Unknown',
                'excerpt': c.excerpt,
            }
        )
    backlink_rows = (
        await db.execute(
            select(WikiPage.id, WikiPage.slug, WikiPage.title, WikiPage.updated_at)
            .where(
                WikiPage.tenant_id == principal.tenant_id,
                WikiPage.drawer_id == page.drawer_id,
                WikiPage.id != page.id,
                WikiPage.content_md.ilike(f'%[[{page.slug}]]%'),
                collection_acl_clause(WikiPage, acl),
            )
            .order_by(WikiPage.updated_at.desc())
            .limit(20)
        )
    ).all()
    backlinks = [
        {'id': str(b_id), 'slug': b_slug, 'title': b_title, 'updated_at': b_updated}
        for b_id, b_slug, b_title, b_updated in backlink_rows
    ]
    return {
        'id': str(page.id),
        'drawer_id': str(page.drawer_id),
        'collection_id': str(page.collection_id) if page.collection_id else None,
        'slug': page.slug,
        'title': page.title,
        'page_type': page.page_type,
        'content_md': page.content_md,
        'current_revision_id': str(page.current_revision_id) if page.current_revision_id else None,
        'locked_by_human': page.locked_by_human,
        'can_edit': not principal.agent_token and (acc.allows('upload') or acc.allows('edit_any')),
        'can_review': can_review,
        'can_rollback': not principal.agent_token
        and (acc.allows('edit_any') or drawer.owner_user_id == principal.user.id),
        'updated_at': page.updated_at,
        'citations': citations,
        'backlinks': backlinks,
        'revisions': [
            {
                'id': str(r.id),
                'revision_num': r.revision_num,
                'is_ai_generated': r.is_ai_generated,
                'status': r.status,
                'change_summary': r.change_summary,
                'diff_patch': r.diff_patch,
                'content_md': r.content_md,
                'created_at': r.created_at,
            }
            for r in revs
        ],
    }


async def _lock_visible_wiki_page(
    db: AsyncSession, principal: AuthPrincipal, page_id: uuid.UUID
) -> tuple[WikiPage, Drawer]:
    acl = await compute_user_acl_filters(db, principal.user)
    review_drawers = [drawer_id for drawer_id, access in acl.items() if access.can_approve]
    page = await db.scalar(
        select(WikiPage)
        .where(
            WikiPage.id == page_id,
            WikiPage.tenant_id == principal.tenant_id,
            collection_acl_clause(WikiPage, acl),
            _wiki_publication_clause(review_drawers),
        )
        .with_for_update()
    )
    if page is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='知识页不存在')
    return page, acl[page.drawer_id].drawer


@router.put('/wiki/pages/{page_id}')
async def edit_wiki_page(
    page_id: uuid.UUID,
    body: WikiEditRequest,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    page, drawer = await _lock_visible_wiki_page(db, principal, page_id)
    acc = await resolve_collection_access(db, principal.user, drawer, page.collection_id)
    if not acc.allows('upload') and (not acc.allows('edit_any')):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权编辑该抽屉知识页')
    rev = await human_edit_wiki_page(
        db,
        page=page,
        drawer=drawer,
        user_id=principal.user.id,
        content_md=body.content_md,
        locked_by_human=body.locked_by_human,
        change_summary=body.change_summary,
    )
    related_users = await resolve_related_recipients(
        db,
        drawer=drawer,
        actor_user_id=principal.user.id,
        collection_id=page.collection_id,
        exclude_actor=True,
    )
    if related_users:
        await publish_event(
            db,
            event_type='wiki.updated',
            summary=f'【{principal.user.display_name}】更新了抽屉【{drawer.name}】的知识页《{page.title}》（v{rev.revision_num}）。',
            recipient_user_ids=related_users,
            drawer_id=drawer.id,
            context={'wiki_page_id': str(page.id), 'revision_num': rev.revision_num},
        )
    await db.commit()
    return {
        'status': 'committed',
        'revision_num': rev.revision_num,
        'locked_by_human': page.locked_by_human,
    }


@router.post('/wiki/pages/{page_id}/rollback')
async def rollback_wiki_page(
    page_id: uuid.UUID,
    body: WikiRollbackRequest,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    page, drawer = await _lock_visible_wiki_page(db, principal, page_id)
    acc = await resolve_collection_access(db, principal.user, drawer, page.collection_id)
    if not acc.allows('edit_any') and drawer.owner_user_id != principal.user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权回滚该知识页')
    target_rev = await db.scalar(
        select(WikiRevision).where(
            WikiRevision.id == body.revision_id,
            WikiRevision.tenant_id == principal.tenant_id,
            WikiRevision.wiki_page_id == page.id,
            WikiRevision.status == 'committed',
        )
    )
    if target_rev is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='目标历史版本不存在')
    new_rev = await human_edit_wiki_page(
        db,
        page=page,
        drawer=drawer,
        user_id=principal.user.id,
        content_md=target_rev.content_md,
        change_summary=f'回滚至修订版本 v{target_rev.revision_num}',
    )
    related_users = await resolve_related_recipients(
        db,
        drawer=drawer,
        actor_user_id=principal.user.id,
        collection_id=page.collection_id,
        exclude_actor=True,
    )
    if related_users:
        await publish_event(
            db,
            event_type='wiki.updated',
            summary=f'【{principal.user.display_name}】将抽屉【{drawer.name}】知识页《{page.title}》回滚至 v{target_rev.revision_num}。',
            recipient_user_ids=related_users,
            drawer_id=drawer.id,
            context={'wiki_page_id': str(page.id), 'revision_num': new_rev.revision_num},
        )
    await db.commit()
    return {'status': 'rolled_back', 'new_revision_num': new_rev.revision_num}


@router.post('/assets/{asset_id}/ingest')
async def trigger_asset_ingest(
    asset_id: uuid.UUID,
    compile_wiki: bool | None = Query(default=None),
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    asset = (
        await db.execute(
            select(AssetNode).where(AssetNode.id == asset_id, AssetNode.is_deleted.is_(False))
        )
    ).scalar_one_or_none()
    if asset is None or asset.current_version_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='文件不存在')
    drawer = (await db.execute(select(Drawer).where(Drawer.id == asset.drawer_id))).scalar_one()
    acc = await resolve_collection_access(db, principal.user, drawer, asset.collection_id)
    if not acc.allows('upload'):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail='无权触发该文件的知识编译'
        )
    await require_agent_delegation(
        db,
        principal,
        scope_key=_wiki_write_scope(drawer),
        action='asset.ingest',
        target_type='asset',
        drawer_id=drawer.id,
        target_id=asset.id,
    )
    want_wiki = compile_wiki is not False
    if want_wiki and asset.publish_status != 'published':
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail='文件尚未通过审核，禁止编译 Wiki'
        )
    if want_wiki:
        existing_cite = (
            await db.execute(
                select(WikiCitation.id, WikiRevision.status)
                .join(WikiRevision, WikiRevision.id == WikiCitation.wiki_revision_id)
                .where(
                    WikiCitation.asset_id == asset.id,
                    WikiCitation.asset_version_id == asset.current_version_id,
                    WikiRevision.status.in_(['committed', 'candidate_pending']),
                )
                .limit(1)
            )
        ).first()
        if existing_cite is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail='该文件当前版本已入编 Wiki 或正在审核中，请上传新版后再编译',
            )
    return await process_asset_ingest(
        db, asset_id=asset.id, version_id=asset.current_version_id, compile_wiki=compile_wiki
    )


@router.post('/drawers/{drawer_id}/wiki/compile')
async def compile_drawer_wiki_on_demand(
    drawer_id: uuid.UUID,
    force_all: bool = Query(default=False),
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    """On-demand batch compilation of drawer assets into categorized LLM Wiki pages."""
    drawer = (
        await db.execute(select(Drawer).where(Drawer.id == drawer_id, Drawer.status == 'active'))
    ).scalar_one_or_none()
    if drawer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='抽屉不存在')
    d_acc = await resolve_drawer_access(db, principal.user, drawer)
    if not d_acc.allows('upload'):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail='无权触发该抽屉的知识库编译'
        )
    await require_agent_delegation(
        db,
        principal,
        scope_key=_wiki_write_scope(drawer),
        action='drawer.wiki_compile',
        target_type='drawer',
        drawer_id=drawer.id,
    )
    return await compile_drawer_pending_wiki(
        db, drawer=drawer, user=principal.user, force_all=force_all
    )
