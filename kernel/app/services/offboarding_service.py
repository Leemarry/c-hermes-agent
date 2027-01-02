"""Employee offboarding & department transfer service: atomic revocation, handover preserving origin_id, append-only audit."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import AssetNode, AssetVersion, Collection
from app.models.drawer import CollectionGrant, Drawer, DrawerGrant
from app.models.org import (
    AuditPenetrationTicket,
    Department,
    SubAdminScope,
    User,
    UserGroupMember,
)
from app.models.registry import DesktopWorkerDevice
from app.models.steward import ChannelBinding, ExternalIdentityLink, StewardMount
from app.models.wiki_and_ai import AgentDelegationGrant, AgentToken, DocumentChunk
from app.services.audit_service import record_audit
from app.services.external_event_service import publish_external_event
from app.services.permission_service import AuthPrincipal
from app.services.quota_service import reclaim_collab_sub_pool


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def _handover_personal_assets(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    source_drawer: Drawer,
    target_drawer: Drawer,
    departing_user: User,
    actor_user_id: uuid.UUID,
) -> int:
    """Copy published personal assets into successor's handover collection preserving immutable origin_id."""
    src_assets = (
        (
            await db.execute(
                select(AssetNode)
                .where(
                    AssetNode.tenant_id == tenant_id,
                    AssetNode.drawer_id == source_drawer.id,
                    AssetNode.is_deleted.is_(False),
                    AssetNode.publish_status == 'published',
                )
                .order_by(AssetNode.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    if not src_assets:
        return 0
    handover_col = Collection(
        tenant_id=tenant_id,
        drawer_id=target_drawer.id,
        name=f'离职交接 · {departing_user.display_name}'[:120],
        collection_kind='general',
        sort_order=99,
    )
    db.add(handover_col)
    await db.flush()

    ver_ids = [a.current_version_id for a in src_assets if a.current_version_id]
    vers_map = (
        {
            v.id: v
            for v in (
                await db.execute(
                    select(AssetVersion).where(
                        AssetVersion.tenant_id == tenant_id, AssetVersion.id.in_(ver_ids)
                    )
                )
            )
            .scalars()
            .all()
        }
        if ver_ids
        else {}
    )
    asset_ids = [a.id for a in src_assets]
    chunks_by_asset: dict[uuid.UUID, list[DocumentChunk]] = {}
    for ch in (
        (
            await db.execute(
                select(DocumentChunk)
                .where(DocumentChunk.tenant_id == tenant_id, DocumentChunk.asset_id.in_(asset_ids))
                .order_by(DocumentChunk.chunk_index.asc())
            )
        )
        .scalars()
        .all()
    ):
        if ch.asset_id:
            chunks_by_asset.setdefault(ch.asset_id, []).append(ch)

    handed_over = 0
    for src in src_assets:
        cloned = AssetNode(
            tenant_id=tenant_id,
            drawer_id=target_drawer.id,
            collection_id=handover_col.id,
            origin_id=src.origin_id,
            parent_asset_id=src.id,
            derivation_type='offboarding_handover',
            title=src.title,
            mime_type=src.mime_type,
            current_version_num=1,
            tags_json=list(src.tags_json or []),
            extracted_metadata_json=dict(src.extracted_metadata_json or {}),
            publish_status='published',
            created_by=actor_user_id,
            is_deleted=False,
        )
        db.add(cloned)
        await db.flush()
        src_ver = vers_map.get(src.current_version_id) if src.current_version_id else None
        new_ver_id: uuid.UUID | None = None
        if src_ver is not None:
            cloned_ver = AssetVersion(
                tenant_id=tenant_id,
                asset_id=cloned.id,
                version_num=1,
                blob_sha256=src_ver.blob_sha256,
                minio_object_key=src_ver.minio_object_key,
                thumbnail_object_key=src_ver.thumbnail_object_key,
                size_bytes=src_ver.size_bytes,
                editor_user_id=actor_user_id,
                commit_message=f'离职交接自 {departing_user.display_name}',
            )
            db.add(cloned_ver)
            await db.flush()
            cloned.current_version_id = cloned_ver.id
            new_ver_id = cloned_ver.id
        for ch in chunks_by_asset.get(src.id, []):
            db.add(
                DocumentChunk(
                    tenant_id=tenant_id,
                    drawer_id=target_drawer.id,
                    collection_id=handover_col.id,
                    asset_id=cloned.id,
                    asset_version_id=new_ver_id,
                    chunk_index=ch.chunk_index,
                    content_text=ch.content_text,
                    embedding=ch.embedding,
                    metadata_json=dict(ch.metadata_json or {}),
                )
            )
        handed_over += 1
    return handed_over


async def offboard_user(
    db: AsyncSession,
    *,
    principal: AuthPrincipal,
    target_user_id: uuid.UUID,
    reason: str,
    collab_action: Literal['transfer', 'dissolve'] = 'transfer',
    collab_target_user_id: uuid.UUID | None = None,
    personal_action: Literal['archive', 'transfer'] = 'archive',
    personal_target_user_id: uuid.UUID | None = None,
    remove_from_department: bool = True,
) -> dict[str, Any]:
    """Atomically offboard a user: disable account, revoke tokens/grants/mounts, handover/dissolve drawers, audit."""
    if target_user_id == principal.user.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='不可对自己执行离职停用')

    target = await db.scalar(
        select(User)
        .where(User.tenant_id == principal.tenant_id, User.id == target_user_id)
        .with_for_update()
    )
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='目标员工不存在')
    if target.global_role == 'super_admin' and principal.user.global_role != 'super_admin':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='仅总监管可停用总监管账号')
    if target.status == 'disabled':
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该员工账号已处于停用状态')

    owned_collabs = (
        (
            await db.execute(
                select(Drawer)
                .where(
                    Drawer.tenant_id == principal.tenant_id,
                    Drawer.owner_user_id == target.id,
                    Drawer.drawer_type == 'collab',
                    Drawer.status == 'active',
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    personal_drawer = await db.scalar(
        select(Drawer)
        .where(
            Drawer.tenant_id == principal.tenant_id,
            Drawer.owner_user_id == target.id,
            Drawer.drawer_type == 'personal',
            Drawer.status == 'active',
        )
        .with_for_update()
    )

    collab_target: User | None = None
    if owned_collabs and collab_action == 'transfer':
        if collab_target_user_id is None or collab_target_user_id == target.id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail='移交协同空间时必须指定有效的在职接手人',
            )
        collab_target = await db.scalar(
            select(User).where(
                User.tenant_id == principal.tenant_id,
                User.id == collab_target_user_id,
                User.status == 'active',
            )
        )
        if collab_target is None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='协同空间接手人不存在或未在职')

    personal_target_drawer: Drawer | None = None
    if personal_drawer is not None and personal_action == 'transfer':
        if personal_target_user_id is None or personal_target_user_id == target.id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail='移交个人空间资料时必须指定有效的在职接手人',
            )
        p_target = await db.scalar(
            select(User).where(
                User.tenant_id == principal.tenant_id,
                User.id == personal_target_user_id,
                User.status == 'active',
            )
        )
        if p_target is None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='个人空间接手人不存在或未在职')
        personal_target_drawer = await db.scalar(
            select(Drawer).where(
                Drawer.tenant_id == principal.tenant_id,
                Drawer.owner_user_id == p_target.id,
                Drawer.drawer_type == 'personal',
                Drawer.status == 'active',
            )
        )
        if personal_target_drawer is None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='接手人缺少活跃个人空间')

    now = utcnow()
    # 1. Disable user account (immediate JWT invalidation on next auth check)
    target.status = 'disabled'
    if remove_from_department:
        target.department_id = None

    # 2. Revoke all AgentTokens, AgentDelegationGrants, StewardMounts, identity links, channel bindings & tickets
    tokens = (
        (
            await db.execute(
                select(AgentToken).where(
                    AgentToken.tenant_id == principal.tenant_id,
                    AgentToken.user_id == target.id,
                    AgentToken.is_active.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    for tok in tokens:
        tok.is_active = False

    grants = (
        (
            await db.execute(
                select(AgentDelegationGrant).where(
                    AgentDelegationGrant.tenant_id == principal.tenant_id,
                    AgentDelegationGrant.user_id == target.id,
                    AgentDelegationGrant.is_enabled.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    for gr in grants:
        gr.is_enabled = False
        gr.revoked_at = now

    mounts = (
        (
            await db.execute(
                select(StewardMount).where(
                    StewardMount.tenant_id == principal.tenant_id,
                    StewardMount.owner_user_id == target.id,
                    StewardMount.status == 'active',
                )
            )
        )
        .scalars()
        .all()
    )
    for m in mounts:
        m.status = 'disabled'

    desktop_devices = (
        (
            await db.execute(
                select(DesktopWorkerDevice).where(
                    DesktopWorkerDevice.tenant_id == principal.tenant_id,
                    DesktopWorkerDevice.user_id == target.id,
                    DesktopWorkerDevice.status == 'active',
                )
            )
        )
        .scalars()
        .all()
    )
    for dev in desktop_devices:
        dev.status = 'revoked'
        dev.revoked_at = now
        dev.updated_at = now

    link_ids = list(
        (
            await db.execute(
                select(ExternalIdentityLink.id).where(
                    ExternalIdentityLink.tenant_id == principal.tenant_id,
                    ExternalIdentityLink.user_id == target.id,
                )
            )
        )
        .scalars()
        .all()
    )
    if link_ids:
        await db.execute(
            delete(ChannelBinding).where(
                ChannelBinding.tenant_id == principal.tenant_id,
                ChannelBinding.external_identity_link_id.in_(link_ids),
            )
        )
        await db.execute(
            delete(ExternalIdentityLink).where(
                ExternalIdentityLink.tenant_id == principal.tenant_id,
                ExternalIdentityLink.id.in_(link_ids),
            )
        )

    tickets = (
        (
            await db.execute(
                select(AuditPenetrationTicket).where(
                    AuditPenetrationTicket.tenant_id == principal.tenant_id,
                    AuditPenetrationTicket.requested_by_user_id == target.id,
                    AuditPenetrationTicket.status == 'active',
                )
            )
        )
        .scalars()
        .all()
    )
    for tk in tickets:
        tk.status = 'revoked'

    # 3. Remove from groups, sub-admin scopes, and direct user grants
    group_res = await db.execute(
        delete(UserGroupMember).where(
            UserGroupMember.tenant_id == principal.tenant_id,
            UserGroupMember.user_id == target.id,
        )
    )
    await db.execute(
        delete(SubAdminScope).where(
            SubAdminScope.tenant_id == principal.tenant_id,
            SubAdminScope.user_id == target.id,
        )
    )
    await db.execute(
        delete(DrawerGrant).where(
            DrawerGrant.tenant_id == principal.tenant_id,
            DrawerGrant.subject_type == 'user',
            DrawerGrant.subject_id == target.id,
        )
    )
    await db.execute(
        delete(CollectionGrant).where(
            CollectionGrant.tenant_id == principal.tenant_id,
            CollectionGrant.subject_type == 'user',
            CollectionGrant.subject_id == target.id,
        )
    )

    # 4. Handle owned collab drawers
    collab_handled: list[dict[str, Any]] = []
    for d in owned_collabs:
        d.acl_version += 1
        if collab_action == 'transfer' and collab_target is not None:
            d.owner_user_id = collab_target.id
            existing_grant = await db.scalar(
                select(DrawerGrant).where(
                    DrawerGrant.tenant_id == principal.tenant_id,
                    DrawerGrant.drawer_id == d.id,
                    DrawerGrant.subject_type == 'user',
                    DrawerGrant.subject_id == collab_target.id,
                )
            )
            if existing_grant is None:
                db.add(
                    DrawerGrant(
                        tenant_id=principal.tenant_id,
                        drawer_id=d.id,
                        subject_type='user',
                        subject_id=collab_target.id,
                        role='owner',
                        granted_by=principal.user.id,
                    )
                )
            else:
                existing_grant.role = 'owner'
            await record_audit(
                db,
                action='drawer.owner_transfer',
                target_type='drawer',
                target_id=d.id,
                drawer_id=d.id,
                actor_user_id=principal.user.id,
                detail_json={
                    'from_user_id': str(target.id),
                    'to_user_id': str(collab_target.id),
                    'reason': reason[:300],
                },
                ip_address=principal.ip_address,
            )
            collab_handled.append({'drawer_id': str(d.id), 'action': 'transferred', 'to_user_id': str(collab_target.id)})
        else:
            d.status = 'dissolved'
            reclaimed = await reclaim_collab_sub_pool(db, sub_pool_id=d.quota_pool_id)
            await record_audit(
                db,
                action='drawer.dissolve',
                target_type='drawer',
                target_id=d.id,
                drawer_id=d.id,
                actor_user_id=principal.user.id,
                detail_json={'reclaimed_bytes': reclaimed, 'reason': f'offboard:{reason[:200]}'},
                ip_address=principal.ip_address,
            )
            collab_handled.append({'drawer_id': str(d.id), 'action': 'dissolved', 'reclaimed_bytes': reclaimed})

    # 5. Handle personal drawer (archive or handover preserving immutable origin_id)
    handed_over_assets = 0
    if personal_drawer is not None:
        if personal_action == 'transfer' and personal_target_drawer is not None:
            handed_over_assets = await _handover_personal_assets(
                db,
                tenant_id=principal.tenant_id,
                source_drawer=personal_drawer,
                target_drawer=personal_target_drawer,
                departing_user=target,
                actor_user_id=principal.user.id,
            )
        personal_drawer.status = 'archived'
        personal_drawer.ai_privacy_mode = 'disabled'
        personal_drawer.acl_version += 1

    summary: dict[str, Any] = {
        'user_id': str(target.id),
        'username': target.username,
        'status': target.status,
        'reason': reason[:500],
        'revoked_tokens': len(tokens),
        'revoked_grants': len(grants),
        'disabled_mounts': len(mounts),
        'removed_groups': int(group_res.rowcount or 0),
        'collab_drawers_handled': collab_handled,
        'personal_drawer_action': personal_action if personal_drawer is not None else 'none',
        'handed_over_assets': handed_over_assets,
    }
    await record_audit(
        db,
        action='org.user_offboard',
        target_type='user',
        target_id=target.id,
        actor_user_id=principal.user.id,
        detail_json=summary,
        ip_address=principal.ip_address,
    )
    await publish_external_event(
        db,
        tenant_id=principal.tenant_id,
        event_type='user.offboarded',
        payload={
            'user_id': str(target.id),
            'username': target.username,
            'collab_count': len(collab_handled),
            'personal_action': summary['personal_drawer_action'],
        },
    )
    await db.commit()
    return summary


async def transfer_user_department(
    db: AsyncSession,
    *,
    principal: AuthPrincipal,
    target_user_id: uuid.UUID,
    department_id: uuid.UUID | None,
) -> User:
    target = await db.scalar(
        select(User)
        .where(User.tenant_id == principal.tenant_id, User.id == target_user_id)
        .with_for_update()
    )
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='目标员工不存在')
    if department_id is not None:
        dept = await db.scalar(
            select(Department).where(
                Department.tenant_id == principal.tenant_id, Department.id == department_id
            )
        )
        if dept is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='目标部门不存在')
    prev_dept = str(target.department_id) if target.department_id else None
    target.department_id = department_id
    await record_audit(
        db,
        action='org.user_department_transfer',
        target_type='user',
        target_id=target.id,
        actor_user_id=principal.user.id,
        detail_json={
            'previous_department_id': prev_dept,
            'new_department_id': str(department_id) if department_id else None,
        },
        ip_address=principal.ip_address,
    )
    await db.commit()
    await db.refresh(target)
    return target
