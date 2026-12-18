import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal
from app.core.config import get_settings
from app.db.session import get_db
from app.models.asset import Collection
from app.models.drawer import AccessRequest, CollectionGrant, Drawer, DrawerGrant, QuotaPool
from app.models.org import AuditPenetrationTicket, Department, SubAdminScope, User, UserGroup
from app.schemas import (
    AccessRequestCreate,
    AccessRequestDecision,
    AccessRequestOut,
    CollectionCreate,
    CollectionGrantUpsert,
    CollectionOut,
    DrawerCreate,
    DrawerGrantOut,
    DrawerGrantUpsert,
    DrawerOut,
    DrawerUpdate,
    QuotaSummary,
)
from app.services.audit_service import record_audit
from app.services.bootstrap_service import create_default_collections
from app.services.event_service import publish_event, resolve_drawer_approver_ids
from app.services.permission_service import (
    ALL_CAPABILITIES,
    ROLE_CAPABILITIES,
    ROLE_RANK,
    AuthPrincipal,
    _apply_overrides,
    _subject_filter,
    delegation_drawers,
    get_user_subject_pairs,
    require_agent_delegation,
    resolve_collection_access,
    resolve_drawer_access,
)
from app.services.quota_service import (
    available_pool_bytes,
    carve_collab_sub_pool,
    reclaim_collab_sub_pool,
    resize_collab_sub_pool,
)

router = APIRouter(prefix="/drawers", tags=["Drawers"])


async def _serialize_drawer(db: AsyncSession, drawer: Drawer, user: User) -> tuple[DrawerOut | None, bool]:
    access = await resolve_drawer_access(db, user, drawer)
    owner = (await db.execute(select(User).where(User.id == drawer.owner_user_id))).scalar_one_or_none()
    pool = (await db.execute(select(QuotaPool).where(QuotaPool.id == drawer.quota_pool_id))).scalar_one()

    quota = QuotaSummary(
        pool_id=pool.id,
        pool_type=pool.pool_type,
        quota_limit_bytes=pool.quota_limit_bytes,
        allocated_to_children_bytes=pool.allocated_to_children_bytes,
        used_bytes=pool.used_bytes,
        available_bytes=available_pool_bytes(pool),
    )

    # If user doesn't have drawer-level access, check if they have collection-level allow grant or if drawer is discoverable
    has_collection_allow = False
    if not access.has_access:
        cols = (await db.execute(select(Collection).where(Collection.drawer_id == drawer.id))).scalars().all()
        for col in cols:
            col_acc = await resolve_collection_access(db, user, drawer, col.id)
            if col_acc.has_access:
                has_collection_allow = True
                break

    visible = access.has_access or has_collection_allow or drawer.visibility_mode in ("discoverable", "org_open")
    if not visible:
        return None, False

    out = DrawerOut(
        id=drawer.id,
        name=drawer.name,
        description=drawer.description,
        drawer_type=drawer.drawer_type,
        owner_user_id=drawer.owner_user_id,
        owner_name=owner.display_name if owner else "Unknown",
        visibility_mode=drawer.visibility_mode,
        join_policy=drawer.join_policy,
        governance_mode=drawer.governance_mode,
        publish_policy=drawer.publish_policy,
        ai_privacy_mode=drawer.ai_privacy_mode,
        auto_compile_wiki=drawer.auto_compile_wiki,
        status=drawer.status,
        acl_version=drawer.acl_version,
        effective_role=access.effective_role or ("collection_scoped" if has_collection_allow else None),
        capabilities=sorted(access.capabilities),
        quota=quota,
        created_at=drawer.created_at,
    )
    return out, (access.has_access or has_collection_allow)


@router.get("", response_model=dict)
async def list_drawers(
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    """Constant-query batch drawer listing & ACL evaluation (zero N+1 queries)."""
    consent = await require_agent_delegation(
        db, principal, scope_key="kb:search", action="drawer.list", target_type="drawer"
    )
    stmt = select(Drawer).where(Drawer.status == "active").order_by(Drawer.created_at)
    allowed = delegation_drawers(consent)
    if allowed is not None:
        stmt = stmt.where(Drawer.id.in_(allowed))
    drawers = (await db.execute(stmt)).scalars().all()
    if not drawers:
        return {"accessible": [], "discoverable": []}

    user = principal.user
    now = datetime.now(timezone.utc)
    owner_ids = list({d.owner_user_id for d in drawers})
    pool_ids = list({d.quota_pool_id for d in drawers})
    owners_map = {
        u.id: u.display_name
        for u in (await db.execute(select(User).where(User.id.in_(owner_ids)))).scalars().all()
    }
    pools_map = {
        p.id: p
        for p in (await db.execute(select(QuotaPool).where(QuotaPool.id.in_(pool_ids)))).scalars().all()
    }

    pairs = await get_user_subject_pairs(db, user)
    grants_rows = (
        await db.execute(
            select(DrawerGrant).where(
                _subject_filter(DrawerGrant, pairs),
                or_(DrawerGrant.expires_at.is_(None), DrawerGrant.expires_at > now),
            )
        )
    ).scalars().all()
    grants_by_drawer: dict[uuid.UUID, list[DrawerGrant]] = {}
    for g in grants_rows:
        grants_by_drawer.setdefault(g.drawer_id, []).append(g)

    sub_admin_drawers: set[uuid.UUID] = set()
    if user.global_role == "sub_admin":
        sub_admin_drawers = set(
            (
                await db.execute(
                    select(SubAdminScope.target_id).where(
                        SubAdminScope.user_id == user.id,
                        SubAdminScope.scope_type == "drawer",
                    )
                )
            )
            .scalars()
            .all()
        )

    ticket_drawer_ids: set[uuid.UUID] = set()
    ticket_owner_ids: set[uuid.UUID] = set()
    if user.global_role == "super_admin":
        tickets = (
            await db.execute(
                select(AuditPenetrationTicket).where(
                    AuditPenetrationTicket.requested_by_user_id == user.id,
                    AuditPenetrationTicket.status == "active",
                    AuditPenetrationTicket.expires_at > now,
                )
            )
        ).scalars().all()
        for t in tickets:
            if t.target_drawer_id:
                ticket_drawer_ids.add(t.target_drawer_id)
            if t.target_user_id:
                ticket_owner_ids.add(t.target_user_id)

    col_grant_rows = (
        await db.execute(
            select(CollectionGrant, Collection.drawer_id)
            .join(Collection, Collection.id == CollectionGrant.collection_id)
            .where(
                _subject_filter(CollectionGrant, pairs),
                or_(CollectionGrant.expires_at.is_(None), CollectionGrant.expires_at > now),
            )
        )
    ).all()
    denied_cols: set[uuid.UUID] = {cg.collection_id for cg, _ in col_grant_rows if cg.effect == "deny"}
    col_allow_drawers: set[uuid.UUID] = {
        d_id for cg, d_id in col_grant_rows if cg.effect == "allow" and cg.collection_id not in denied_cols
    }

    accessible: list[DrawerOut] = []
    discoverable: list[DrawerOut] = []
    for d in drawers:
        has_access = False
        eff_role: str | None = None
        caps: set[str] = set()

        if d.owner_user_id == user.id:
            has_access, eff_role, caps = True, "owner", set(ALL_CAPABILITIES)
        elif d.drawer_type in ("company_public", "department") and user.global_role == "super_admin":
            has_access, eff_role, caps = True, "owner", set(ALL_CAPABILITIES)
        elif d.drawer_type in ("company_public", "department") and user.global_role == "sub_admin" and d.id in sub_admin_drawers:
            has_access, eff_role, caps = True, "maintainer", set(ROLE_CAPABILITIES["maintainer"])
        else:
            if d.visibility_mode == "org_open" and d.join_policy == "auto_join":
                eff_role = "viewer_download"
                caps |= ROLE_CAPABILITIES["viewer_download"]
            for g in grants_by_drawer.get(d.id, []):
                if eff_role is None or ROLE_RANK.get(g.role, 0) > ROLE_RANK.get(eff_role, 0):
                    eff_role = g.role
                caps |= _apply_overrides(ROLE_CAPABILITIES.get(g.role, set()), g.atomic_overrides_json)
            if caps:
                has_access = True
            elif (
                user.global_role == "super_admin"
                and d.drawer_type in ("personal", "collab")
                and (d.id in ticket_drawer_ids or d.owner_user_id in ticket_owner_ids)
            ):
                has_access = True
                eff_role = "viewer_download"
                caps = set(ROLE_CAPABILITIES["viewer_download"])

        has_col_allow = (not has_access) and (d.id in col_allow_drawers)
        is_member = has_access or has_col_allow
        visible = is_member or d.visibility_mode in ("discoverable", "org_open")
        if not visible:
            continue

        pool = pools_map[d.quota_pool_id]
        quota = QuotaSummary(
            pool_id=pool.id,
            pool_type=pool.pool_type,
            quota_limit_bytes=pool.quota_limit_bytes,
            allocated_to_children_bytes=pool.allocated_to_children_bytes,
            used_bytes=pool.used_bytes,
            available_bytes=available_pool_bytes(pool),
        )
        out = DrawerOut(
            id=d.id,
            name=d.name,
            description=d.description,
            drawer_type=d.drawer_type,
            owner_user_id=d.owner_user_id,
            owner_name=owners_map.get(d.owner_user_id, "Unknown"),
            visibility_mode=d.visibility_mode,
            join_policy=d.join_policy,
            governance_mode=d.governance_mode,
            publish_policy=d.publish_policy,
            ai_privacy_mode=d.ai_privacy_mode,
            auto_compile_wiki=d.auto_compile_wiki,
            status=d.status,
            acl_version=d.acl_version,
            effective_role=eff_role or ("collection_scoped" if has_col_allow else None),
            capabilities=sorted(caps),
            quota=quota,
            created_at=d.created_at,
        )
        if is_member:
            accessible.append(out)
        else:
            discoverable.append(out)
    return {"accessible": accessible, "discoverable": discoverable}


@router.post("", response_model=DrawerOut, status_code=status.HTTP_201_CREATED)
async def create_drawer(
    body: DrawerCreate,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    settings = get_settings()
    grant = None
    if body.drawer_type in ("company_public", "department"):
        if principal.user.global_role != "super_admin":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅总监管可创建公司或部门级大抽屉")
        if principal.auth_mode != "web_session":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="创建公司级大抽屉需在 Web 端操作")
        pool = (
            await db.execute(
                select(QuotaPool).where(QuotaPool.pool_type == "org_public", QuotaPool.status == "active").limit(1)
            )
        ).scalar_one_or_none()
        if pool is None:
            pool = QuotaPool(
                pool_type="org_public",
                owner_user_id=principal.user.id,
                quota_limit_bytes=settings.org_public_quota_bytes,
            )
            db.add(pool)
            await db.flush()
    elif body.drawer_type == "collab":
        carve_bytes = body.carve_quota_mb * 1024 * 1024
        grant = await require_agent_delegation(
            db,
            principal,
            scope_key="drawer:create_collab",
            action="drawer.create_collab",
            target_type="drawer",
            carve_bytes=carve_bytes,
        )
        pool = await carve_collab_sub_pool(db, owner_user_id=principal.user.id, carve_bytes=carve_bytes)
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="仅支持创建 collab / department / company_public 抽屉")

    drawer = Drawer(
        name=body.name,
        description=body.description,
        drawer_type=body.drawer_type,
        owner_user_id=principal.user.id,
        quota_pool_id=pool.id,
        visibility_mode=body.visibility_mode,
        join_policy=body.join_policy,
        governance_mode=body.governance_mode,
        publish_policy=body.publish_policy,
        ai_privacy_mode=body.ai_privacy_mode,
        auto_compile_wiki=body.auto_compile_wiki,
    )
    db.add(drawer)
    await db.flush()
    await create_default_collections(db, drawer.id)

    # Create optional extra initial sub-collections specified at drawer creation
    default_names = {"图库", "客户资源", "工作记录", "通用文档"}
    sort_idx = 10
    for col_name in body.initial_collections:
        cleaned = col_name.strip()
        if cleaned and cleaned not in default_names:
            default_names.add(cleaned)
            db.add(Collection(drawer_id=drawer.id, name=cleaned, collection_kind="general", sort_order=sort_idx))
            sort_idx += 1

    # Assign optional SubAdmins on company/department public drawers
    if body.drawer_type in ("company_public", "department") and body.sub_admin_ids:
        sub_users = (
            await db.execute(select(User).where(User.id.in_(list(set(body.sub_admin_ids))), User.status == "active"))
        ).scalars().all()
        for su in sub_users:
            if su.global_role == "employee":
                su.global_role = "sub_admin"
            db.add(SubAdminScope(user_id=su.id, scope_type="drawer", target_id=drawer.id))

    role = body.initial_member_role if body.initial_member_role in ROLE_CAPABILITIES else "editor"
    granted_member_ids: list[uuid.UUID] = []
    for member_id in set(body.initial_member_ids):
        if member_id != principal.user.id:
            granted_member_ids.append(member_id)
            db.add(
                DrawerGrant(
                    drawer_id=drawer.id,
                    subject_type="user",
                    subject_id=member_id,
                    role=role,
                    granted_by=principal.user.id,
                )
            )

    await record_audit(
        db,
        action="drawer.create",
        target_type="drawer",
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=grant.id if body.drawer_type == "collab" and principal.agent_token else None,
        target_id=drawer.id,
        drawer_id=drawer.id,
        detail_json={
            "drawer_type": body.drawer_type,
            "carve_quota_mb": body.carve_quota_mb if body.drawer_type == "collab" else None,
            "initial_members": len(granted_member_ids),
            "sub_admins": len(set(body.sub_admin_ids)),
        },
        ip_address=principal.ip_address,
    )
    if granted_member_ids:
        await publish_event(
            db,
            event_type="drawer.member_granted",
            summary=f"【{principal.user.display_name}】邀请您加入抽屉【{drawer.name}】（角色：{role}）。",
            recipient_user_ids=granted_member_ids,
            drawer_id=drawer.id,
            context={"role": role},
            urgency="high",
        )
    await db.commit()
    out, _ = await _serialize_drawer(db, drawer, principal.user)
    assert out is not None
    return out


@router.patch("/{drawer_id}", response_model=DrawerOut)
async def update_drawer(
    drawer_id: uuid.UUID,
    body: DrawerUpdate,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    drawer = (await db.execute(select(Drawer).where(Drawer.id == drawer_id, Drawer.status == "active"))).scalar_one_or_none()
    if drawer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="抽屉不存在")
    access = await resolve_drawer_access(db, principal.user, drawer)
    if not access.allows("manage_quota") and drawer.owner_user_id != principal.user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权修改该抽屉策略")

    for field_name in (
        "name",
        "description",
        "visibility_mode",
        "join_policy",
        "governance_mode",
        "publish_policy",
        "ai_privacy_mode",
        "auto_compile_wiki",
    ):
        val = getattr(body, field_name)
        if val is not None:
            setattr(drawer, field_name, val)

    if body.resize_quota_mb is not None and drawer.drawer_type == "collab":
        await resize_collab_sub_pool(db, sub_pool_id=drawer.quota_pool_id, new_limit_bytes=body.resize_quota_mb * 1024 * 1024)

    drawer.acl_version += 1
    await record_audit(
        db,
        action="drawer.update",
        target_type="drawer",
        actor_user_id=principal.user.id,
        target_id=drawer.id,
        drawer_id=drawer.id,
        detail_json=body.model_dump(exclude_none=True),
        ip_address=principal.ip_address,
    )
    await db.commit()
    out, _ = await _serialize_drawer(db, drawer, principal.user)
    assert out is not None
    return out


@router.delete("/{drawer_id}", response_model=dict)
async def dissolve_drawer(
    drawer_id: uuid.UUID,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    drawer = (await db.execute(select(Drawer).where(Drawer.id == drawer_id, Drawer.status == "active"))).scalar_one_or_none()
    if drawer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="抽屉不存在")
    if drawer.drawer_type == "personal":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="个人主抽屉不可解散")
    if drawer.owner_user_id != principal.user.id and principal.user.global_role != "super_admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅抽屉创建者或总监管可解散抽屉")

    grant = await require_agent_delegation(
        db, principal, scope_key="file:delete", action="drawer.dissolve", target_type="drawer", drawer_id=drawer.id
    )
    drawer.status = "dissolved"
    drawer.acl_version += 1
    reclaimed_bytes = 0
    if drawer.drawer_type == "collab":
        reclaimed_bytes = await reclaim_collab_sub_pool(db, sub_pool_id=drawer.quota_pool_id)

    await record_audit(
        db,
        action="drawer.dissolve",
        target_type="drawer",
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=grant.id if grant else None,
        target_id=drawer.id,
        drawer_id=drawer.id,
        detail_json={"reclaimed_bytes": reclaimed_bytes},
        ip_address=principal.ip_address,
    )
    await db.commit()
    return {"status": "dissolved", "reclaimed_bytes": reclaimed_bytes}


@router.get("/{drawer_id}/grants", response_model=list[DrawerGrantOut])
async def list_drawer_grants(
    drawer_id: uuid.UUID,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    drawer = (await db.execute(select(Drawer).where(Drawer.id == drawer_id))).scalar_one_or_none()
    if drawer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="抽屉不存在")
    access = await resolve_drawer_access(db, principal.user, drawer)
    if not access.allows("view_meta"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权查看成员")

    grants = (await db.execute(select(DrawerGrant).where(DrawerGrant.drawer_id == drawer_id))).scalars().all()
    out: list[DrawerGrantOut] = []
    for g in grants:
        label = str(g.subject_id)
        if g.subject_type == "user":
            u = (await db.execute(select(User).where(User.id == g.subject_id))).scalar_one_or_none()
            label = f"{u.display_name} (@{u.username})" if u else label
        elif g.subject_type == "department":
            d = (await db.execute(select(Department).where(Department.id == g.subject_id))).scalar_one_or_none()
            label = f"部门: {d.name}" if d else label
        elif g.subject_type == "group":
            grp = (await db.execute(select(UserGroup).where(UserGroup.id == g.subject_id))).scalar_one_or_none()
            label = f"用户组: {grp.name}" if grp else label
        out.append(
            DrawerGrantOut(
                id=g.id,
                subject_type=g.subject_type,
                subject_id=g.subject_id,
                subject_label=label,
                role=g.role,
                atomic_overrides=g.atomic_overrides_json or {},
                expires_at=g.expires_at,
                created_at=g.created_at,
            )
        )
    return out


@router.post("/{drawer_id}/grants", response_model=DrawerGrantOut, status_code=status.HTTP_201_CREATED)
async def upsert_drawer_grant(
    drawer_id: uuid.UUID,
    body: DrawerGrantUpsert,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    drawer = (await db.execute(select(Drawer).where(Drawer.id == drawer_id, Drawer.status == "active"))).scalar_one_or_none()
    if drawer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="抽屉不存在")
    access = await resolve_drawer_access(db, principal.user, drawer)
    if not access.allows("invite_member"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权邀请或调整成员权限")
    if body.role not in ROLE_CAPABILITIES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="非法角色名")

    ag_grant = await require_agent_delegation(
        db, principal, scope_key="member:manage_owned", action="member.grant", target_type="drawer", drawer_id=drawer_id
    )
    expires_at = datetime.now(timezone.utc) + timedelta(days=body.expires_days) if body.expires_days else None

    existing = (
        await db.execute(
            select(DrawerGrant).where(
                DrawerGrant.drawer_id == drawer_id,
                DrawerGrant.subject_type == body.subject_type,
                DrawerGrant.subject_id == body.subject_id,
            )
        )
    ).scalar_one_or_none()

    if existing:
        existing.role = body.role
        existing.atomic_overrides_json = body.atomic_overrides
        existing.expires_at = expires_at
        grant_row = existing
    else:
        grant_row = DrawerGrant(
            drawer_id=drawer_id,
            subject_type=body.subject_type,
            subject_id=body.subject_id,
            role=body.role,
            atomic_overrides_json=body.atomic_overrides,
            expires_at=expires_at,
            granted_by=principal.user.id,
        )
        db.add(grant_row)
    drawer.acl_version += 1
    await db.flush()

    await record_audit(
        db,
        action="member.invite_or_update",
        target_type="drawer_grant",
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=ag_grant.id if ag_grant else None,
        target_id=grant_row.id,
        drawer_id=drawer_id,
        detail_json={"subject_type": body.subject_type, "subject_id": str(body.subject_id), "role": body.role},
        ip_address=principal.ip_address,
    )
    if body.subject_type == "user" and body.subject_id != principal.user.id:
        await publish_event(
            db,
            event_type="drawer.member_granted",
            summary=f"【{principal.user.display_name}】授予您抽屉【{drawer.name}】权限（角色：{body.role}）。",
            recipient_user_ids=[body.subject_id],
            drawer_id=drawer.id,
            context={"role": body.role},
            urgency="high",
        )
    await db.commit()
    return DrawerGrantOut(
        id=grant_row.id,
        subject_type=grant_row.subject_type,
        subject_id=grant_row.subject_id,
        subject_label=str(grant_row.subject_id),
        role=grant_row.role,
        atomic_overrides=grant_row.atomic_overrides_json or {},
        expires_at=grant_row.expires_at,
        created_at=grant_row.created_at,
    )


@router.delete("/{drawer_id}/grants/{grant_id}", status_code=status.HTTP_204_NO_CONTENT)
async def kick_drawer_member(
    drawer_id: uuid.UUID,
    grant_id: uuid.UUID,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    """Kick member / revoke subject grant with immediate ACL version bump."""
    drawer = (await db.execute(select(Drawer).where(Drawer.id == drawer_id))).scalar_one_or_none()
    if drawer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="抽屉不存在")
    access = await resolve_drawer_access(db, principal.user, drawer)
    if not access.allows("kick_member"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权踢除成员")

    ag_grant = await require_agent_delegation(
        db, principal, scope_key="member:manage_owned", action="member.kick", target_type="drawer", drawer_id=drawer_id
    )
    grant_row = (
        await db.execute(select(DrawerGrant).where(DrawerGrant.id == grant_id, DrawerGrant.drawer_id == drawer_id))
    ).scalar_one_or_none()
    if grant_row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="授权记录不存在")

    removed_subject = {"subject_type": grant_row.subject_type, "subject_id": str(grant_row.subject_id)}
    kicked_user_id = grant_row.subject_id if grant_row.subject_type == "user" else None
    await db.delete(grant_row)
    drawer.acl_version += 1

    await record_audit(
        db,
        action="member.kick",
        target_type="drawer_grant",
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=ag_grant.id if ag_grant else None,
        target_id=grant_id,
        drawer_id=drawer_id,
        detail_json=removed_subject,
        ip_address=principal.ip_address,
    )
    if kicked_user_id is not None:
        await publish_event(
            db,
            event_type="drawer.member_revoked",
            summary=f"您已被移出抽屉【{drawer.name}】，访问与检索权限已同步失效。",
            recipient_user_ids=[kicked_user_id],
            drawer_id=drawer_id,
            urgency="high",
        )
    await db.commit()


@router.get("/{drawer_id}/collections", response_model=list[CollectionOut])
async def list_collections(
    drawer_id: uuid.UUID,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    drawer = (await db.execute(select(Drawer).where(Drawer.id == drawer_id, Drawer.status == "active"))).scalar_one_or_none()
    if drawer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="抽屉不存在")

    cols = (
        await db.execute(select(Collection).where(Collection.drawer_id == drawer_id).order_by(Collection.sort_order, Collection.created_at))
    ).scalars().all()

    visible: list[CollectionOut] = []
    for c in cols:
        col_acc = await resolve_collection_access(db, principal.user, drawer, c.id)
        if col_acc.allows("view_meta"):
            visible.append(
                CollectionOut(
                    id=c.id,
                    drawer_id=c.drawer_id,
                    parent_id=c.parent_id,
                    name=c.name,
                    collection_kind=c.collection_kind,
                    custom_schema_json=c.custom_schema_json or {},
                    sort_order=c.sort_order,
                    has_access=True,
                )
            )
    if not visible:
        # Verify caller at least has drawer view_meta
        d_acc = await resolve_drawer_access(db, principal.user, drawer)
        if not d_acc.allows("view_meta"):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权访问该抽屉")
    return visible


@router.post("/{drawer_id}/collections", response_model=CollectionOut, status_code=status.HTTP_201_CREATED)
async def create_collection(
    drawer_id: uuid.UUID,
    body: CollectionCreate,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    drawer = (await db.execute(select(Drawer).where(Drawer.id == drawer_id, Drawer.status == "active"))).scalar_one_or_none()
    if drawer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="抽屉不存在")
    access = await resolve_drawer_access(db, principal.user, drawer)
    if not access.allows("manage_collection"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权创建子分类")

    await require_agent_delegation(
        db,
        principal,
        scope_key="file:upload_personal",
        action="collection.create",
        target_type="collection",
        drawer_id=drawer_id,
    )
    col = Collection(
        drawer_id=drawer_id,
        parent_id=body.parent_id,
        name=body.name,
        collection_kind=body.collection_kind,
        custom_schema_json=body.custom_schema_json,
    )
    db.add(col)
    await db.flush()
    await record_audit(
        db,
        action="collection.create",
        target_type="collection",
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        target_id=col.id,
        drawer_id=drawer_id,
        detail_json={"name": col.name, "kind": col.collection_kind},
        ip_address=principal.ip_address,
    )
    await db.commit()
    return CollectionOut(
        id=col.id,
        drawer_id=col.drawer_id,
        parent_id=col.parent_id,
        name=col.name,
        collection_kind=col.collection_kind,
        custom_schema_json=col.custom_schema_json or {},
        sort_order=col.sort_order,
    )


@router.post("/collections/{collection_id}/grants", status_code=status.HTTP_201_CREATED)
async def upsert_collection_grant(
    collection_id: uuid.UUID,
    body: CollectionGrantUpsert,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    col = (await db.execute(select(Collection).where(Collection.id == collection_id))).scalar_one_or_none()
    if col is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="子分类不存在")
    drawer = (await db.execute(select(Drawer).where(Drawer.id == col.drawer_id))).scalar_one()
    access = await resolve_drawer_access(db, principal.user, drawer)
    if not access.allows("invite_member"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权配置子分类覆盖权限")

    expires_at = datetime.now(timezone.utc) + timedelta(days=body.expires_days) if body.expires_days else None
    existing = (
        await db.execute(
            select(CollectionGrant).where(
                CollectionGrant.collection_id == collection_id,
                CollectionGrant.subject_type == body.subject_type,
                CollectionGrant.subject_id == body.subject_id,
            )
        )
    ).scalar_one_or_none()
    if existing:
        existing.effect = body.effect
        existing.role = body.role
        existing.atomic_overrides_json = body.atomic_overrides
        existing.expires_at = expires_at
    else:
        db.add(
            CollectionGrant(
                collection_id=collection_id,
                subject_type=body.subject_type,
                subject_id=body.subject_id,
                effect=body.effect,
                role=body.role,
                atomic_overrides_json=body.atomic_overrides,
                expires_at=expires_at,
                granted_by=principal.user.id,
            )
        )
    drawer.acl_version += 1
    await record_audit(
        db,
        action="collection.grant_override",
        target_type="collection",
        actor_user_id=principal.user.id,
        target_id=collection_id,
        drawer_id=drawer.id,
        detail_json={"effect": body.effect, "subject_type": body.subject_type, "subject_id": str(body.subject_id)},
        ip_address=principal.ip_address,
    )
    await db.commit()
    return {"status": "ok"}


@router.post("/{drawer_id}/access-requests", response_model=AccessRequestOut, status_code=status.HTTP_201_CREATED)
async def create_access_request(
    drawer_id: uuid.UUID,
    body: AccessRequestCreate,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    drawer = (await db.execute(select(Drawer).where(Drawer.id == drawer_id, Drawer.status == "active"))).scalar_one_or_none()
    if drawer is None or drawer.visibility_mode == "hidden":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="抽屉不存在或不可公开申请")
    if drawer.join_policy != "approval_required":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="该抽屉当前不开放申请加入")

    req = AccessRequest(
        drawer_id=drawer_id,
        applicant_user_id=principal.user.id,
        requested_role=body.requested_role if body.requested_role in ROLE_CAPABILITIES else "viewer_download",
        requested_expires_days=body.requested_expires_days,
        reason=body.reason,
        status="pending",
    )
    db.add(req)
    await db.flush()
    await record_audit(
        db,
        action="access.request_create",
        target_type="access_request",
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        target_id=req.id,
        drawer_id=drawer_id,
        detail_json={"requested_role": req.requested_role, "reason": body.reason},
        ip_address=principal.ip_address,
    )
    approver_ids = await resolve_drawer_approver_ids(db, drawer.id, drawer.owner_user_id, drawer.drawer_type)
    await publish_event(
        db,
        event_type="access.request_created",
        summary=f"员工【{principal.user.display_name}】申请加入抽屉【{drawer.name}】（期望角色：{req.requested_role}，理由：{body.reason or '无'}）",
        recipient_user_ids=approver_ids,
        drawer_id=drawer.id,
        context={
            "request_id": str(req.id),
            "drawer_id": str(drawer.id),
            "applicant_name": principal.user.display_name,
            "requested_role": req.requested_role,
        },
        suggested_actions=[
            {"action": "approve", "mcp_tool": "access_request_decide", "required_scope": "governance:approve_access" if drawer.drawer_type in ("company_public", "department") else "access:approve_owned"},
            {"action": "reject", "mcp_tool": "access_request_decide", "required_scope": "governance:approve_access" if drawer.drawer_type in ("company_public", "department") else "access:approve_owned"},
        ],
        urgency="high",
    )
    await db.commit()
    return AccessRequestOut(
        id=req.id,
        drawer_id=drawer.id,
        drawer_name=drawer.name,
        applicant_user_id=principal.user.id,
        applicant_name=principal.user.display_name,
        requested_role=req.requested_role,
        requested_expires_days=req.requested_expires_days,
        reason=req.reason,
        status=req.status,
        decision_note=req.decision_note,
        decided_via_agent_id=req.decided_via_agent_id,
        created_at=req.created_at,
        decided_at=req.decided_at,
    )


@router.get("/access-requests/pending", response_model=list[AccessRequestOut])
async def list_pending_access_requests(
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(AccessRequest)
            .where(AccessRequest.status.in_(["pending", "stage1_approved"]))
            .order_by(AccessRequest.created_at.desc())
        )
    ).scalars().all()
    if not rows:
        return []

    drawer_ids = list({r.drawer_id for r in rows})
    applicant_ids = list({r.applicant_user_id for r in rows})
    drawers_map = {
        d.id: d for d in (await db.execute(select(Drawer).where(Drawer.id.in_(drawer_ids)))).scalars().all()
    }
    applicants_map = {
        u.id: u.display_name for u in (await db.execute(select(User).where(User.id.in_(applicant_ids)))).scalars().all()
    }

    out: list[AccessRequestOut] = []
    for req in rows:
        drawer = drawers_map.get(req.drawer_id)
        if drawer is None:
            continue
        acc = await resolve_drawer_access(db, principal.user, drawer)
        if not acc.allows("approve_access") and req.applicant_user_id != principal.user.id:
            continue
        out.append(
            AccessRequestOut(
                id=req.id,
                drawer_id=drawer.id,
                drawer_name=drawer.name,
                applicant_user_id=req.applicant_user_id,
                applicant_name=applicants_map.get(req.applicant_user_id, "Unknown"),
                requested_role=req.requested_role,
                requested_expires_days=req.requested_expires_days,
                reason=req.reason,
                status=req.status,
                decision_note=req.decision_note,
                decided_via_agent_id=req.decided_via_agent_id,
                created_at=req.created_at,
                decided_at=req.decided_at,
            )
        )
    return out


@router.post("/access-requests/{request_id}/decide", response_model=AccessRequestOut)
async def decide_access_request(
    request_id: uuid.UUID,
    body: AccessRequestDecision,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(AccessRequest).where(AccessRequest.id == request_id)
    if principal.mount_id:
        stmt = stmt.where(AccessRequest.drawer_id.in_(principal.tool_drawer_ids or set())).with_for_update()
    req = await db.scalar(stmt)
    if principal.mount_id and (not req or body.decision not in ("approve", "reject")):
        raise HTTPException(403, "挂载无权处理该申请")
    if req is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="访问申请不存在")
    drawer = (await db.execute(select(Drawer).where(Drawer.id == req.drawer_id))).scalar_one()
    principal.require_approval_stage(drawer, req.status, "pending", "stage1_approved")

    acc = await resolve_drawer_access(db, principal.user, drawer)
    if not acc.allows("approve_access"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权审批该抽屉访问申请")

    required_scope = (
        "governance:approve_access" if drawer.drawer_type in ("company_public", "department") else "access:approve_owned"
    )
    ag_grant = await require_agent_delegation(
        db,
        principal,
        scope_key=required_scope,
        action="access.decide",
        target_type="access_request",
        drawer_id=drawer.id,
        target_id=req.id,
    )

    now = datetime.now(timezone.utc)
    if body.decision == "reject":
        req.status = "rejected"
        req.decided_by_user_id = principal.user.id
        req.decided_via_agent_id = principal.agent_token.id if principal.agent_token else None
        req.decision_note = body.note
        req.decided_at = now
    elif body.decision == "retract":
        if principal.user.global_role != "super_admin" and drawer.owner_user_id != principal.user.id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅总监管或抽屉主可撤回")
        req.status = "retracted"
        req.decided_by_user_id = principal.user.id
        req.decision_note = body.note
        req.decided_at = now
    elif body.decision == "approve":
        # Two-tier governance: SubAdmin approves stage 1 -> SuperAdmin finalizes
        if (
            drawer.governance_mode == "two_tier"
            and principal.user.global_role == "sub_admin"
            and req.status == "pending"
        ):
            req.status = "stage1_approved"
            req.stage1_by_user_id = principal.user.id
            req.decided_via_agent_id = principal.agent_token.id if principal.agent_token else None
            req.decision_note = body.note
        else:
            final_role = body.granted_role or req.requested_role
            if final_role not in ROLE_CAPABILITIES or final_role == "owner":
                final_role = "viewer_download"
            exp_days = body.expires_days if body.expires_days is not None else req.requested_expires_days
            exp_at = now + timedelta(days=exp_days) if exp_days else None

            existing_grant = (
                await db.execute(
                    select(DrawerGrant).where(
                        DrawerGrant.drawer_id == drawer.id,
                        DrawerGrant.subject_type == "user",
                        DrawerGrant.subject_id == req.applicant_user_id,
                    )
                )
            ).scalar_one_or_none()
            if existing_grant:
                existing_grant.role = final_role
                existing_grant.expires_at = exp_at
            else:
                db.add(
                    DrawerGrant(
                        drawer_id=drawer.id,
                        subject_type="user",
                        subject_id=req.applicant_user_id,
                        role=final_role,
                        expires_at=exp_at,
                        granted_by=principal.user.id,
                    )
                )
            drawer.acl_version += 1
            req.status = "approved"
            req.decided_by_user_id = principal.user.id
            req.decided_via_agent_id = principal.agent_token.id if principal.agent_token else None
            req.decision_note = body.note
            req.decided_at = now
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="decision 必须为 approve / reject / retract")

    await record_audit(
        db,
        action=f"access.request_{req.status}",
        target_type="access_request",
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=ag_grant.id if ag_grant else None,
        target_id=req.id,
        drawer_id=drawer.id,
        detail_json={"decision": body.decision, "note": body.note},
        ip_address=principal.ip_address,
    )
    await publish_event(
        db,
        event_type="access.request_decided",
        summary=f"您申请加入抽屉【{drawer.name}】的处理结果已更新为：{req.status}（{body.note or '无备注'}）",
        recipient_user_ids=[req.applicant_user_id],
        drawer_id=drawer.id,
        context={"request_id": str(req.id), "status": req.status},
        urgency="high",
    )
    await db.commit()
    applicant = (await db.execute(select(User).where(User.id == req.applicant_user_id))).scalar_one_or_none()
    return AccessRequestOut(
        id=req.id,
        drawer_id=drawer.id,
        drawer_name=drawer.name,
        applicant_user_id=req.applicant_user_id,
        applicant_name=applicant.display_name if applicant else "Unknown",
        requested_role=req.requested_role,
        requested_expires_days=req.requested_expires_days,
        reason=req.reason,
        status=req.status,
        decision_note=req.decision_note,
        decided_via_agent_id=req.decided_via_agent_id,
        created_at=req.created_at,
        decided_at=req.decided_at,
    )
