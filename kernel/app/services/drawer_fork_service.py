"""Space-level Fork service: derive an independent space while preserving immutable origin_id lineage."""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import AssetNode, AssetVersion, Collection
from app.models.drawer import Drawer, DrawerGrant
from app.models.wiki_and_ai import DocumentChunk, WikiPage
from app.services.audit_service import record_audit
from app.services.bootstrap_service import create_default_collections
from app.services.external_event_service import publish_external_event
from app.services.permission_service import AuthPrincipal, resolve_drawer_access
from app.services.quota_service import carve_collab_sub_pool
from app.services.search_service import collection_acl_clause, compute_user_acl_filters

_PRIVACY_STRICTNESS = {'cloud_allowed': 0, 'local_only': 1, 'disabled': 2}


async def fork_drawer(
    db: AsyncSession,
    *,
    principal: AuthPrincipal,
    source_drawer_id: uuid.UUID,
    name: str,
    description: str = '',
    carve_quota_mb: int = 1024,
    ai_privacy_mode: str | None = None,
    include_assets: bool = True,
    include_wiki: bool = False,
) -> tuple[Drawer, dict[str, int]]:
    """Fork an accessible space into a new independent collab space preserving origin_id & parent_asset_id."""
    source = await db.scalar(
        select(Drawer).where(
            Drawer.tenant_id == principal.tenant_id,
            Drawer.id == source_drawer_id,
            Drawer.status == 'active',
        )
    )
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='源空间不存在或已归档')

    if source.drawer_type == 'personal' and source.owner_user_id != principal.user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='隐私红线：不可派生他人的个人私有空间',
        )

    access = await resolve_drawer_access(db, principal.user, source)
    can_fork = access.has_access and (
        'preview' in access.capabilities
        and bool({'download', 'edit_own', 'manage_quota'} & set(access.capabilities))
    )
    if not can_fork:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='当前账号没有派生该空间的权限（需具备预览与下载/编辑权限）',
        )

    effective_privacy = ai_privacy_mode or source.ai_privacy_mode
    if effective_privacy not in _PRIVACY_STRICTNESS:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='非法的隐私模式')
    if (
        _PRIVACY_STRICTNESS[effective_privacy] < _PRIVACY_STRICTNESS.get(source.ai_privacy_mode, 0)
        and principal.user.global_role != 'super_admin'
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='安全红线：派生空间不可放宽源空间的 AI 隐私限制（仅总监管可显式调整）',
        )

    from app.core.platform_limits import get_tenant_limit
    from app.models.tenant import Tenant
    tenant = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id))
    min_carve_mb = get_tenant_limit(tenant.settings_json if tenant is not None else None, 'min_personal_carve_mb')
    carve_bytes = max(min_carve_mb, int(carve_quota_mb)) * 1024 * 1024
    new_pool = await carve_collab_sub_pool(
        db, owner_user_id=principal.user.id, carve_bytes=carve_bytes
    )

    new_drawer = Drawer(
        tenant_id=principal.tenant_id,
        name=name.strip()[:160],
        description=(description or f'派生自「{source.name}」').strip(),
        drawer_type='collab',
        owner_user_id=principal.user.id,
        quota_pool_id=new_pool.id,
        forked_from_drawer_id=source.id,
        visibility_mode='hidden',
        join_policy='private',
        governance_mode='none',
        publish_policy='auto_publish',
        ai_privacy_mode=effective_privacy,
        auto_compile_wiki=False,
    )
    db.add(new_drawer)
    await db.flush()

    db.add(
        DrawerGrant(
            tenant_id=principal.tenant_id,
            drawer_id=new_drawer.id,
            subject_type='user',
            subject_id=principal.user.id,
            role='owner',
            granted_by=principal.user.id,
        )
    )

    acl_map = await compute_user_acl_filters(
        db, principal.user, target_drawer_id=source.id, agent=bool(principal.agent_token)
    )
    src_filter = acl_map.get(source.id)

    # Copy only caller-accessible collections
    src_cols = (
        (
            await db.execute(
                select(Collection)
                .where(Collection.tenant_id == principal.tenant_id, Collection.drawer_id == source.id)
                .order_by(Collection.sort_order.asc(), Collection.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    col_id_map: dict[uuid.UUID, uuid.UUID] = {}
    accessible_cols = [
        c
        for c in src_cols
        if src_filter is not None
        and (c.id in src_filter.allowed_collection_ids)
        and (c.id not in src_filter.denied_collection_ids)
    ]
    for c in accessible_cols:
        cloned_col = Collection(
            tenant_id=principal.tenant_id,
            drawer_id=new_drawer.id,
            parent_id=None,
            name=c.name,
            collection_kind=c.collection_kind,
            custom_schema_json=dict(c.custom_schema_json or {}),
            sort_order=c.sort_order,
        )
        db.add(cloned_col)
        await db.flush()
        col_id_map[c.id] = cloned_col.id
    for c in accessible_cols:
        if c.parent_id and c.parent_id in col_id_map:
            cloned_child = await db.get(Collection, col_id_map[c.id])
            if cloned_child is not None:
                cloned_child.parent_id = col_id_map[c.parent_id]
    if not accessible_cols:
        await create_default_collections(db, new_drawer.id)

    copied_assets = 0
    copied_wikis = 0
    total_copied_bytes = 0

    if include_assets and src_filter is not None:
        asset_stmt = (
            select(AssetNode)
            .where(
                AssetNode.tenant_id == principal.tenant_id,
                AssetNode.drawer_id == source.id,
                AssetNode.is_deleted.is_(False),
                AssetNode.publish_status == 'published',
                collection_acl_clause(AssetNode, acl_map),
            )
            .order_by(AssetNode.created_at.asc())
        )
        src_assets = (await db.execute(asset_stmt)).scalars().all()
        ver_ids = [a.current_version_id for a in src_assets if a.current_version_id]
        vers_map = (
            {
                v.id: v
                for v in (
                    await db.execute(
                        select(AssetVersion).where(
                            AssetVersion.tenant_id == principal.tenant_id,
                            AssetVersion.id.in_(ver_ids),
                        )
                    )
                )
                .scalars()
                .all()
            }
            if ver_ids
            else {}
        )
        needed_bytes = sum(
            int(vers_map[a.current_version_id].size_bytes)
            for a in src_assets
            if a.current_version_id and a.current_version_id in vers_map
        )
        if needed_bytes > new_pool.quota_limit_bytes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f'派生空间配额不足：源空间文件共需 {needed_bytes} 字节，超出划拨额度 {new_pool.quota_limit_bytes} 字节',
            )

        src_asset_ids = [a.id for a in src_assets]
        chunks_by_asset: dict[uuid.UUID, list[DocumentChunk]] = {}
        if src_asset_ids:
            all_chunks = (
                (
                    await db.execute(
                        select(DocumentChunk)
                        .where(
                            DocumentChunk.tenant_id == principal.tenant_id,
                            DocumentChunk.asset_id.in_(src_asset_ids),
                        )
                        .order_by(DocumentChunk.chunk_index.asc())
                    )
                )
                .scalars()
                .all()
            )
            for ch in all_chunks:
                if ch.asset_id:
                    chunks_by_asset.setdefault(ch.asset_id, []).append(ch)

        for src in src_assets:
            new_col_id = col_id_map.get(src.collection_id) if src.collection_id else None
            forked_asset = AssetNode(
                tenant_id=principal.tenant_id,
                drawer_id=new_drawer.id,
                collection_id=new_col_id,
                origin_id=src.origin_id,
                parent_asset_id=src.id,
                derivation_type='fork',
                title=src.title,
                mime_type=src.mime_type,
                current_version_num=1,
                tags_json=list(src.tags_json or []),
                extracted_metadata_json=dict(src.extracted_metadata_json or {}),
                publish_status='published',
                created_by=principal.user.id,
                is_deleted=False,
            )
            db.add(forked_asset)
            await db.flush()
            src_ver = vers_map.get(src.current_version_id) if src.current_version_id else None
            new_ver_id: uuid.UUID | None = None
            if src_ver is not None:
                forked_ver = AssetVersion(
                    tenant_id=principal.tenant_id,
                    asset_id=forked_asset.id,
                    version_num=1,
                    blob_sha256=src_ver.blob_sha256,
                    minio_object_key=src_ver.minio_object_key,
                    thumbnail_object_key=src_ver.thumbnail_object_key,
                    size_bytes=src_ver.size_bytes,
                    editor_user_id=principal.user.id,
                    commit_message=f'Forked from {source.name}',
                )
                db.add(forked_ver)
                await db.flush()
                forked_asset.current_version_id = forked_ver.id
                new_ver_id = forked_ver.id
                total_copied_bytes += int(src_ver.size_bytes)
            for ch in chunks_by_asset.get(src.id, []):
                db.add(
                    DocumentChunk(
                        tenant_id=principal.tenant_id,
                        drawer_id=new_drawer.id,
                        collection_id=new_col_id,
                        asset_id=forked_asset.id,
                        asset_version_id=new_ver_id,
                        chunk_index=ch.chunk_index,
                        content_text=ch.content_text,
                        embedding=ch.embedding,
                        metadata_json=dict(ch.metadata_json or {}),
                    )
                )
            copied_assets += 1
        new_pool.used_bytes = total_copied_bytes

    if include_wiki and src_filter is not None:
        wiki_stmt = select(WikiPage).where(
            WikiPage.tenant_id == principal.tenant_id,
            WikiPage.drawer_id == source.id,
            WikiPage.content_md != '',
            collection_acl_clause(WikiPage, acl_map),
        )
        for wp in (await db.execute(wiki_stmt)).scalars().all():
            new_col_id = col_id_map.get(wp.collection_id) if wp.collection_id else None
            db.add(
                WikiPage(
                    tenant_id=principal.tenant_id,
                    drawer_id=new_drawer.id,
                    collection_id=new_col_id,
                    slug=wp.slug,
                    title=wp.title,
                    page_type=wp.page_type,
                    content_md=wp.content_md,
                    locked_by_human=False,
                )
            )
            copied_wikis += 1

    stats: dict[str, Any] = {
        'copied_collections': len(accessible_cols),
        'copied_assets': copied_assets,
        'copied_wikis': copied_wikis,
        'used_bytes': total_copied_bytes,
    }
    await record_audit(
        db,
        action='drawer.fork',
        target_type='drawer',
        target_id=new_drawer.id,
        drawer_id=new_drawer.id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        detail_json={
            'source_drawer_id': str(source.id),
            'source_drawer_name': source.name,
            'ai_privacy_mode': effective_privacy,
            **stats,
        },
        ip_address=principal.ip_address,
    )
    await publish_external_event(
        db,
        tenant_id=principal.tenant_id,
        event_type='drawer.forked',
        drawer_id=new_drawer.id,
        payload={
            'drawer_id': str(new_drawer.id),
            'source_drawer_id': str(source.id),
            'name': new_drawer.name,
            'copied_assets': copied_assets,
        },
    )
    await db.commit()
    return new_drawer, stats
