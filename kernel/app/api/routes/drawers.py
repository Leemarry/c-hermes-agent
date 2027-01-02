import uuid
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_current_principal
from app.core.auth_modes import AuthMode
from app.db.session import get_db
from app.models.asset import Collection
from app.models.drawer import AccessRequest, CollectionGrant, Drawer, DrawerGrant, QuotaPool
from app.models.org import AuditPenetrationTicket, Department, SubAdminScope, User, UserGroup
from app.models.wiki_and_ai import AgentDelegationGrant
from app.schemas import AccessRequestCreate, AccessRequestDecision, AccessRequestOut, CollectionCreate, CollectionGrantOut, CollectionGrantUpsert, CollectionOut, DrawerCreate, DrawerForkIn, DrawerForkOut, DrawerGrantOut, DrawerGrantUpsert, DrawerOut, DrawerUpdate, QuotaSummary
from app.services.admin_rbac_service import get_collab_project_policy, resolve_user_permissions
from app.services.audit_service import record_audit
from app.services.bootstrap_service import create_default_collections
from app.services.drawer_fork_service import fork_drawer
from app.services.event_service import publish_event, resolve_drawer_approver_ids
from app.services.permission_service import ALL_CAPABILITIES, ROLE_CAPABILITIES, ROLE_RANK, AuthPrincipal, ResolvedCapabilities, _apply_overrides, _subject_filter, confirmed_grants, delegation_drawers, get_user_subject_pairs, require_agent_delegation, resolve_collection_access, resolve_drawer_access
from app.services.quota_service import available_pool_bytes, carve_collab_sub_pool, create_collab_project_pool, ensure_org_public_pool, reclaim_collab_sub_pool, resize_collab_sub_pool
from app.services.search_service import compute_user_acl_filters

router = APIRouter(prefix='/drawers', tags=['Drawers'])
SUBJECT_MODELS = {'user': User, 'department': Department, 'group': UserGroup}


def _quota_summary(pool: QuotaPool) -> QuotaSummary:
    return QuotaSummary(pool_id=pool.id, pool_type=pool.pool_type, quota_limit_bytes=pool.quota_limit_bytes, allocated_to_children_bytes=pool.allocated_to_children_bytes, used_bytes=pool.used_bytes, available_bytes=available_pool_bytes(pool))


def _drawer_out(d: Drawer, owner_name: str, pool: QuotaPool, eff_role: str | None, caps: set[str] | list[str]) -> DrawerOut:
    return DrawerOut(id=d.id, name=d.name, description=d.description, drawer_type=d.drawer_type, owner_user_id=d.owner_user_id, owner_name=owner_name, forked_from_drawer_id=getattr(d, 'forked_from_drawer_id', None), visibility_mode=d.visibility_mode, join_policy=d.join_policy, governance_mode=d.governance_mode, publish_policy=d.publish_policy, ai_privacy_mode=d.ai_privacy_mode, auto_compile_wiki=d.auto_compile_wiki, review_prompt=str((d.wiki_schema_json or {}).get('review_prompt') or ''), status=d.status, acl_version=d.acl_version, effective_role=eff_role, capabilities=sorted(caps), quota=_quota_summary(pool), created_at=d.created_at)


def _access_req_out(req: AccessRequest, drawer_name: str, applicant_name: str) -> AccessRequestOut:
    return AccessRequestOut(id=req.id, drawer_id=req.drawer_id, drawer_name=drawer_name, applicant_user_id=req.applicant_user_id, applicant_name=applicant_name, requested_role=req.requested_role, requested_expires_days=req.requested_expires_days, reason=req.reason, status=req.status, decision_note=req.decision_note, decided_via_agent_id=req.decided_via_agent_id, created_at=req.created_at, decided_at=req.decided_at)


async def _audit_drawer(db: AsyncSession, principal: AuthPrincipal, action: str, target_type: str, target_id: uuid.UUID, drawer_id: uuid.UUID, *, grant=None, detail_json: dict | None = None) -> None:
    await record_audit(db, action=action, target_type=target_type, actor_user_id=principal.user.id, auth_mode=principal.auth_mode, agent_token_id=principal.agent_token.id if principal.agent_token else None, delegation_grant_id=grant.id if grant else None, target_id=target_id, drawer_id=drawer_id, detail_json=detail_json, ip_address=principal.ip_address)


async def _active_drawer(db: AsyncSession, drawer_id: uuid.UUID, *, tenant_id: uuid.UUID | None = None, lock: bool = False) -> Drawer:
    stmt = select(Drawer).where(Drawer.id == drawer_id, Drawer.status == 'active')
    if tenant_id is not None:
        stmt = stmt.where(Drawer.tenant_id == tenant_id)
    drawer = await db.scalar(stmt.with_for_update() if lock else stmt)
    if drawer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='抽屉不存在')
    return drawer


@router.get('/{drawer_id}/sync-policy', response_model=dict)
async def get_drawer_sync_policy(drawer_id: uuid.UUID, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    read_grant = await require_agent_delegation(db, principal, scope_key='file:read', action='drawer.sync_policy', target_type='drawer', drawer_id=drawer_id)
    download_grant = await require_agent_delegation(db, principal, scope_key='file:download_url', action='drawer.sync_policy', target_type='drawer', drawer_id=drawer_id)
    access = (await compute_user_acl_filters(db, principal.user, target_drawer_id=drawer_id, agent=bool(principal.agent_token))).get(drawer_id)
    if access is None or not (access.allows_download(None) or access.download_collection_ids):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权同步此抽屉')
    if principal.agent_token:
        await _audit_drawer(db, principal, 'drawer.sync_policy', 'drawer', drawer_id, drawer_id, grant=read_grant, detail_json={'download_grant_id': str(download_grant.id)})
        await db.commit()
    return {'drawer_id': str(drawer_id), 'publish_policy': access.drawer.publish_policy}


async def _serialize_drawer(db: AsyncSession, drawer: Drawer, user: User) -> tuple[DrawerOut | None, bool]:
    access = await resolve_drawer_access(db, user, drawer)
    owner = (await db.execute(select(User).where(User.id == drawer.owner_user_id))).scalar_one_or_none()
    pool = (await db.execute(select(QuotaPool).where(QuotaPool.id == drawer.quota_pool_id))).scalar_one()
    has_col_allow = False
    if not access.has_access:
        for col in (await db.execute(select(Collection).where(Collection.drawer_id == drawer.id))).scalars().all():
            if (await resolve_collection_access(db, user, drawer, col.id)).has_access:
                has_col_allow = True
                break
    if not (access.has_access or has_col_allow or drawer.visibility_mode in ('discoverable', 'org_open')):
        return (None, False)
    return (_drawer_out(drawer, owner.display_name if owner else 'Unknown', pool, access.effective_role or ('collection_scoped' if has_col_allow else None), access.capabilities), access.has_access or has_col_allow)


@router.get('', response_model=dict)
async def list_drawers(principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    """Constant-query batch drawer listing & ACL evaluation (zero N+1 queries)."""
    consent = await require_agent_delegation(db, principal, scope_key='kb:search', action='drawer.list', target_type='drawer')
    stmt = select(Drawer).where(Drawer.status == 'active').order_by(Drawer.created_at)
    if (allowed := delegation_drawers(consent)) is not None:
        stmt = stmt.where(Drawer.id.in_(allowed))
    drawers = (await db.execute(stmt)).scalars().all()
    if not drawers:
        return {'accessible': [], 'discoverable': []}
    user, now = principal.user, datetime.now(timezone.utc)
    owners_map = {u.id: u.display_name for u in (await db.execute(select(User).where(User.id.in_(list({d.owner_user_id for d in drawers}))))).scalars().all()}
    pools_map = {p.id: p for p in (await db.execute(select(QuotaPool).where(QuotaPool.id.in_(list({d.quota_pool_id for d in drawers}))))).scalars().all()}
    pairs = await get_user_subject_pairs(db, user)
    grants_by_drawer: dict[uuid.UUID, list[DrawerGrant]] = {}
    for g in (await db.execute(select(DrawerGrant).where(_subject_filter(DrawerGrant, pairs), or_(DrawerGrant.expires_at.is_(None), DrawerGrant.expires_at > now)))).scalars().all():
        grants_by_drawer.setdefault(g.drawer_id, []).append(g)
    sub_admin_drawers = set((await db.execute(select(SubAdminScope.target_id).where(SubAdminScope.user_id == user.id, SubAdminScope.scope_type == 'drawer'))).scalars().all()) if user.global_role == 'sub_admin' else set()
    ticket_drawer_ids: set[uuid.UUID] = set()
    ticket_owner_ids: set[uuid.UUID] = set()
    if user.global_role == 'super_admin':
        for t in (await db.execute(select(AuditPenetrationTicket).where(AuditPenetrationTicket.requested_by_user_id == user.id, AuditPenetrationTicket.status == 'active', AuditPenetrationTicket.expires_at > now))).scalars().all():
            if t.target_drawer_id:
                ticket_drawer_ids.add(t.target_drawer_id)
            if t.target_user_id:
                ticket_owner_ids.add(t.target_user_id)
    col_grant_rows = (await db.execute(select(CollectionGrant, Collection.drawer_id).join(Collection, Collection.id == CollectionGrant.collection_id).where(_subject_filter(CollectionGrant, pairs), or_(CollectionGrant.expires_at.is_(None), CollectionGrant.expires_at > now)))).all()
    denied_cols = {cg.collection_id for cg, _ in col_grant_rows if cg.effect == 'deny'}
    col_allow_drawers = {d_id for cg, d_id in col_grant_rows if cg.effect == 'allow' and cg.collection_id not in denied_cols}
    accessible: list[DrawerOut] = []
    discoverable: list[DrawerOut] = []
    for d in drawers:
        has_access, eff_role, caps = False, None, set()
        if d.owner_user_id == user.id or (d.drawer_type in ('company_public', 'department') and user.global_role == 'super_admin'):
            has_access, eff_role, caps = True, 'owner', set(ALL_CAPABILITIES)
        elif d.drawer_type in ('company_public', 'department') and user.global_role == 'sub_admin' and d.id in sub_admin_drawers:
            has_access, eff_role, caps = True, 'maintainer', set(ROLE_CAPABILITIES['maintainer'])
        else:
            if d.drawer_type != 'personal' and d.visibility_mode == 'org_open' and d.join_policy == 'auto_join':
                eff_role, caps = 'viewer_download', caps | ROLE_CAPABILITIES['viewer_download']
            for g in grants_by_drawer.get(d.id, []):
                if eff_role is None or ROLE_RANK.get(g.role, 0) > ROLE_RANK.get(eff_role, 0):
                    eff_role = g.role
                caps |= _apply_overrides(ROLE_CAPABILITIES.get(g.role, set()), g.atomic_overrides_json)
            if caps:
                has_access = True
            elif user.global_role == 'super_admin' and d.drawer_type in ('personal', 'collab') and (d.id in ticket_drawer_ids or d.owner_user_id in ticket_owner_ids):
                has_access, eff_role, caps = True, 'viewer_download', set(ROLE_CAPABILITIES['viewer_download'])
        has_col_allow = not has_access and d.id in col_allow_drawers
        is_member = has_access or has_col_allow
        if not (is_member or d.visibility_mode in ('discoverable', 'org_open')):
            continue
        out = _drawer_out(d, owners_map.get(d.owner_user_id, 'Unknown'), pools_map[d.quota_pool_id], eff_role or ('collection_scoped' if has_col_allow else None), caps)
        (accessible if is_member else discoverable).append(out)
    return {'accessible': accessible, 'discoverable': discoverable}


@router.post('', response_model=DrawerOut, status_code=status.HTTP_201_CREATED)
async def create_drawer(body: DrawerCreate, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    grant = None
    quota_billing = 'org_public'
    if body.drawer_type in ('company_public', 'department'):
        if principal.user.global_role != 'super_admin':
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='仅总监管可创建公司或部门级大抽屉')
        if principal.auth_mode != AuthMode.WEB_SESSION.value:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='创建公司级大抽屉需在 Web 端操作')
        pool = await ensure_org_public_pool(db, owner_user_id=principal.user.id)
    elif body.drawer_type == 'collab':
        perms = set(await resolve_user_permissions(db, principal.user))
        if principal.user.global_role != 'super_admin' and 'collab.project.create' not in perms:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail='您暂无新建协作项目的权限，请联系管理员开启',
            )
        use_personal_carve = (
            body.quota_source == 'personal_carve'
            or (
                body.quota_source is None
                and 'carve_quota_mb' in body.model_fields_set
                and (body.carve_quota_mb or 0) > 0
            )
        )
        if use_personal_carve:
            quota_billing = 'personal_carve'
            from app.core.platform_limits import get_tenant_limit
            from app.models.tenant import Tenant
            tenant_row = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id))
            min_carve_mb = get_tenant_limit(tenant_row.settings_json if tenant_row is not None else None, 'min_personal_carve_mb')
            carve_mb = int(body.carve_quota_mb or 1024)
            if carve_mb < min_carve_mb:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'个人划拨配额至少为 {min_carve_mb} MB')
            carve_bytes = carve_mb * 1024 * 1024
            grant = await require_agent_delegation(db, principal, scope_key='drawer:create_collab', action='drawer.create_collab', target_type='drawer', carve_bytes=carve_bytes)
            pool = await carve_collab_sub_pool(db, owner_user_id=principal.user.id, carve_bytes=carve_bytes)
        else:
            grant = await require_agent_delegation(db, principal, scope_key='drawer:create_collab', action='drawer.create_collab', target_type='drawer', carve_bytes=0)
            policy = await get_collab_project_policy(db, principal.tenant_id)
            limit_mb = int(policy['default_limit_mb'])
            if body.project_quota_limit_mb is not None and (
                principal.user.global_role == 'super_admin' or 'admin.org.manage' in perms
            ):
                limit_mb = int(body.project_quota_limit_mb)
            pool = await create_collab_project_pool(
                db, owner_user_id=principal.user.id, limit_bytes=limit_mb * 1024 * 1024
            )
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='仅支持创建 collab / department / company_public 抽屉')
    drawer = Drawer(name=body.name, description=body.description, drawer_type=body.drawer_type, owner_user_id=principal.user.id, quota_pool_id=pool.id, visibility_mode=body.visibility_mode, join_policy=body.join_policy, governance_mode=body.governance_mode, publish_policy=body.publish_policy, ai_privacy_mode=body.ai_privacy_mode, auto_compile_wiki=body.auto_compile_wiki)
    db.add(drawer)
    await db.flush()
    await create_default_collections(db, drawer.id)
    default_names, sort_idx = {'图库', '客户资源', '工作记录', '通用文档'}, 10
    for col_name in body.initial_collections:
        cleaned = col_name.strip()
        if cleaned and cleaned not in default_names:
            default_names.add(cleaned)
            db.add(Collection(drawer_id=drawer.id, name=cleaned, collection_kind='general', sort_order=sort_idx))
            sort_idx += 1
    if body.drawer_type in ('company_public', 'department') and body.sub_admin_ids:
        for su in (await db.execute(select(User).where(User.id.in_(list(set(body.sub_admin_ids))), User.status == 'active'))).scalars().all():
            if su.global_role == 'employee':
                su.global_role = 'sub_admin'
            db.add(SubAdminScope(user_id=su.id, scope_type='drawer', target_id=drawer.id))
    role = body.initial_member_role if body.initial_member_role in ROLE_CAPABILITIES else 'editor'
    granted_member_ids = [mid for mid in set(body.initial_member_ids) if mid != principal.user.id]
    db.add_all([DrawerGrant(drawer_id=drawer.id, subject_type='user', subject_id=mid, role=role, granted_by=principal.user.id) for mid in granted_member_ids])
    granted_group_ids: list[uuid.UUID] = []
    if body.initial_group_ids:
        valid_groups = (
            await db.execute(
                select(UserGroup.id).where(
                    UserGroup.tenant_id == principal.tenant_id,
                    UserGroup.id.in_(list(set(body.initial_group_ids))),
                )
            )
        ).scalars().all()
        granted_group_ids = list(valid_groups)
        db.add_all([DrawerGrant(drawer_id=drawer.id, subject_type='group', subject_id=gid, role=role, granted_by=principal.user.id) for gid in granted_group_ids])
    await _audit_drawer(db, principal, 'drawer.create', 'drawer', drawer.id, drawer.id, grant=grant if body.drawer_type == 'collab' and principal.agent_token else None, detail_json={'drawer_type': body.drawer_type, 'quota_billing': quota_billing, 'carve_quota_mb': body.carve_quota_mb if quota_billing == 'personal_carve' else 0, 'quota_limit_bytes': pool.quota_limit_bytes, 'initial_members': len(granted_member_ids), 'initial_groups': len(granted_group_ids), 'sub_admins': len(set(body.sub_admin_ids))})
    if granted_member_ids:
        await publish_event(db, event_type='drawer.member_granted', summary=f'【{principal.user.display_name}】邀请您加入抽屉【{drawer.name}】（角色：{role}）。', recipient_user_ids=granted_member_ids, drawer_id=drawer.id, context={'role': role}, urgency='high')
    await db.commit()
    out, _ = await _serialize_drawer(db, drawer, principal.user)
    assert out is not None
    return out


@router.patch('/{drawer_id}', response_model=DrawerOut)
async def update_drawer(drawer_id: uuid.UUID, body: DrawerUpdate, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    if principal.auth_mode != AuthMode.WEB_SESSION.value:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='抽屉策略与设置仅允许在 Web 页面手动修改（禁止 AI Token 直接改权限策略）')
    drawer = await _active_drawer(db, drawer_id)
    access, fields_set = await resolve_drawer_access(db, principal.user, drawer), body.model_fields_set
    mutated = {f for f in fields_set if f != 'review_prompt' and getattr(body, f) is not None}
    if drawer.drawer_type == 'personal' and (mutated & {'visibility_mode', 'join_policy', 'governance_mode', 'publish_policy'}):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='个人私有抽屉不可修改可见性、加入方式、审批或发布策略')
    can_manage = access.allows('manage_quota') or drawer.owner_user_id == principal.user.id
    admin_project_quota_only = False
    if not can_manage and drawer.drawer_type == 'collab' and fields_set == {'resize_quota_mb'} and body.resize_quota_mb is not None:
        current_pool = await db.scalar(select(QuotaPool).where(QuotaPool.id == drawer.quota_pool_id))
        if current_pool is not None and current_pool.pool_type == 'collab_project':
            user_perms = set(await resolve_user_permissions(db, principal.user))
            if principal.user.global_role == 'super_admin' or 'admin.org.manage' in user_perms:
                admin_project_quota_only = True
    if not can_manage and not admin_project_quota_only and not (access.allows('approve_access') and bool(fields_set) and fields_set <= {'review_prompt'}):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权修改该抽屉策略')
    for f in ('name', 'description', 'visibility_mode', 'join_policy', 'governance_mode', 'publish_policy', 'ai_privacy_mode', 'auto_compile_wiki'):
        if (val := getattr(body, f)) is not None:
            setattr(drawer, f, val)
    if 'review_prompt' in fields_set:
        schema_json = dict(drawer.wiki_schema_json or {})
        if (cleaned := (body.review_prompt or '').strip()[:1200]):
            schema_json['review_prompt'] = cleaned
        else:
            schema_json.pop('review_prompt', None)
        drawer.wiki_schema_json = schema_json
    if body.resize_quota_mb is not None and drawer.drawer_type == 'collab':
        current_pool = await db.scalar(select(QuotaPool).where(QuotaPool.id == drawer.quota_pool_id))
        if current_pool is not None and current_pool.pool_type == 'collab_project':
            user_perms = set(await resolve_user_permissions(db, principal.user))
            if principal.user.global_role != 'super_admin' and 'admin.org.manage' not in user_perms:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='企业池协作项目的空间上限仅管理员可调整')
        await resize_collab_sub_pool(db, sub_pool_id=drawer.quota_pool_id, new_limit_bytes=body.resize_quota_mb * 1024 * 1024)
    drawer.acl_version += 1
    await record_audit(db, action='drawer.update', target_type='drawer', actor_user_id=principal.user.id, target_id=drawer.id, drawer_id=drawer.id, detail_json=body.model_dump(exclude_none=True), ip_address=principal.ip_address)
    await db.commit()
    out, _ = await _serialize_drawer(db, drawer, principal.user)
    if out is None and admin_project_quota_only:
        owner = await db.scalar(select(User).where(User.id == drawer.owner_user_id))
        pool = await db.scalar(select(QuotaPool).where(QuotaPool.id == drawer.quota_pool_id))
        assert pool is not None
        out = _drawer_out(drawer, owner.display_name if owner else 'Unknown', pool, None, set())
    assert out is not None
    return out


@router.delete('/{drawer_id}', response_model=dict)
async def dissolve_drawer(drawer_id: uuid.UUID, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    drawer = await _active_drawer(db, drawer_id)
    if drawer.drawer_type == 'personal':
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='个人主抽屉不可解散')
    if drawer.owner_user_id != principal.user.id and principal.user.global_role != 'super_admin':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='仅抽屉创建者或总监管可解散抽屉')
    grant = await require_agent_delegation(db, principal, scope_key='file:delete', action='drawer.dissolve', target_type='drawer', drawer_id=drawer.id)
    drawer.status, drawer.acl_version = 'dissolved', drawer.acl_version + 1
    reclaimed = await reclaim_collab_sub_pool(db, sub_pool_id=drawer.quota_pool_id) if drawer.drawer_type == 'collab' else 0
    await _audit_drawer(db, principal, 'drawer.dissolve', 'drawer', drawer.id, drawer.id, grant=grant, detail_json={'reclaimed_bytes': reclaimed})
    await db.commit()
    return {'status': 'dissolved', 'reclaimed_bytes': reclaimed}


@router.post('/{drawer_id}/fork', response_model=DrawerForkOut, status_code=status.HTTP_201_CREATED)
async def fork_drawer_route(
    drawer_id: uuid.UUID,
    body: DrawerForkIn,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    new_drawer, stats = await fork_drawer(
        db,
        principal=principal,
        source_drawer_id=drawer_id,
        name=body.name,
        description=body.description,
        carve_quota_mb=body.carve_quota_mb,
        ai_privacy_mode=body.ai_privacy_mode,
        include_assets=body.include_assets,
        include_wiki=body.include_wiki,
    )
    out, _ = await _serialize_drawer(db, new_drawer, principal.user)
    assert out is not None
    return DrawerForkOut(
        drawer=out,
        forked_from_drawer_id=drawer_id,
        copied_collections=int(stats['copied_collections']),
        copied_assets=int(stats['copied_assets']),
        copied_wikis=int(stats['copied_wikis']),
        used_bytes=int(stats['used_bytes']),
    )


@router.get('/{drawer_id}/grants', response_model=list[DrawerGrantOut])
async def list_drawer_grants(drawer_id: uuid.UUID, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    drawer = (await db.execute(select(Drawer).where(Drawer.id == drawer_id))).scalar_one_or_none()
    if drawer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='抽屉不存在')
    if not (await resolve_drawer_access(db, principal.user, drawer)).allows('view_meta'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权查看成员')
    out: list[DrawerGrantOut] = []
    for g in (await db.execute(select(DrawerGrant).where(DrawerGrant.drawer_id == drawer_id))).scalars().all():
        label = str(g.subject_id)
        if g.subject_type == 'user':
            u = (await db.execute(select(User).where(User.id == g.subject_id))).scalar_one_or_none()
            label = f'{u.display_name} (@{u.username})' if u else label
        elif g.subject_type in ('department', 'group'):
            model, prefix = (Department, '部门: ') if g.subject_type == 'department' else (UserGroup, '用户组: ')
            row = (await db.execute(select(model).where(model.id == g.subject_id))).scalar_one_or_none()
            label = f'{prefix}{row.name}' if row else label
        out.append(DrawerGrantOut(id=g.id, subject_type=g.subject_type, subject_id=g.subject_id, subject_label=label, role=g.role, atomic_overrides=g.atomic_overrides_json or {}, expires_at=g.expires_at, created_at=g.created_at))
    return out


@router.post('/{drawer_id}/grants', response_model=DrawerGrantOut, status_code=status.HTTP_201_CREATED)
async def upsert_drawer_grant(drawer_id: uuid.UUID, body: DrawerGrantUpsert, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    drawer = await _active_drawer(db, drawer_id, tenant_id=principal.tenant_id, lock=True)
    access = await resolve_drawer_access(db, principal.user, drawer)
    if not access.allows('invite_member'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权邀请或调整成员权限')
    subject_model = SUBJECT_MODELS.get(body.subject_type)
    if subject_model is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='非法授权主体类型')
    if body.role not in ROLE_CAPABILITIES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='非法角色名')
    if body.role == 'owner' and drawer.owner_user_id != principal.user.id and principal.user.global_role != 'super_admin':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='仅抽屉创建者或总监管可授予 owner 角色')
    if body.subject_type == 'user' and body.subject_id == principal.user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='不能修改自己的抽屉授权')
    if set((body.atomic_overrides or {}).keys()) - set(ALL_CAPABILITIES):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='存在非法能力覆盖项')
    if not _apply_overrides(ROLE_CAPABILITIES.get(body.role, set()), body.atomic_overrides or {}).issubset(access.capabilities):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='不能授予超出自身权限范围的角色或能力')
    ag_grant = await require_agent_delegation(db, principal, scope_key='member:manage_owned', action='member.grant', target_type='drawer', drawer_id=drawer_id)
    if await db.scalar(select(subject_model.id).where(subject_model.tenant_id == principal.tenant_id, subject_model.id == body.subject_id)) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='授权对象不存在')
    expires_at = datetime.now(timezone.utc) + timedelta(days=body.expires_days) if body.expires_days else None
    existing = (await db.execute(select(DrawerGrant).where(DrawerGrant.drawer_id == drawer_id, DrawerGrant.subject_type == body.subject_type, DrawerGrant.subject_id == body.subject_id))).scalar_one_or_none()
    if existing:
        existing.role, existing.atomic_overrides_json, existing.expires_at, grant_row = body.role, body.atomic_overrides, expires_at, existing
    else:
        grant_row = DrawerGrant(drawer_id=drawer_id, subject_type=body.subject_type, subject_id=body.subject_id, role=body.role, atomic_overrides_json=body.atomic_overrides, expires_at=expires_at, granted_by=principal.user.id)
        db.add(grant_row)
    drawer.acl_version += 1
    await db.flush()
    await _audit_drawer(db, principal, 'member.invite_or_update', 'drawer_grant', grant_row.id, drawer_id, grant=ag_grant, detail_json={'subject_type': body.subject_type, 'subject_id': str(body.subject_id), 'role': body.role})
    if body.subject_type == 'user' and body.subject_id != principal.user.id:
        await publish_event(db, event_type='drawer.member_granted', summary=f'【{principal.user.display_name}】授予您抽屉【{drawer.name}】权限（角色：{body.role}）。', recipient_user_ids=[body.subject_id], drawer_id=drawer.id, context={'role': body.role}, urgency='high')
    await db.commit()
    return DrawerGrantOut(id=grant_row.id, subject_type=grant_row.subject_type, subject_id=grant_row.subject_id, subject_label=str(grant_row.subject_id), role=grant_row.role, atomic_overrides=grant_row.atomic_overrides_json or {}, expires_at=grant_row.expires_at, created_at=grant_row.created_at)


@router.delete('/{drawer_id}/grants/{grant_id}', status_code=status.HTTP_204_NO_CONTENT)
async def kick_drawer_member(drawer_id: uuid.UUID, grant_id: uuid.UUID, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    """Kick member / revoke subject grant with immediate ACL version bump."""
    drawer = await _active_drawer(db, drawer_id, tenant_id=principal.tenant_id, lock=True)
    if not (await resolve_drawer_access(db, principal.user, drawer)).allows('kick_member'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权踢除成员')
    ag_grant = await require_agent_delegation(db, principal, scope_key='member:manage_owned', action='member.kick', target_type='drawer', drawer_id=drawer_id)
    grant_row = (await db.execute(select(DrawerGrant).where(DrawerGrant.id == grant_id, DrawerGrant.drawer_id == drawer_id))).scalar_one_or_none()
    if grant_row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='授权记录不存在')
    removed = await db.execute(delete(CollectionGrant).where(CollectionGrant.tenant_id == principal.tenant_id, CollectionGrant.collection_id.in_(select(Collection.id).where(Collection.tenant_id == principal.tenant_id, Collection.drawer_id == drawer_id)), CollectionGrant.subject_type == grant_row.subject_type, CollectionGrant.subject_id == grant_row.subject_id, CollectionGrant.effect == 'allow'))
    detail = {'subject_type': grant_row.subject_type, 'subject_id': str(grant_row.subject_id), 'removed_collection_allows': removed.rowcount}
    kicked_user_id = grant_row.subject_id if grant_row.subject_type == 'user' else None
    await db.delete(grant_row)
    drawer.acl_version += 1
    await _audit_drawer(db, principal, 'member.kick', 'drawer_grant', grant_id, drawer_id, grant=ag_grant, detail_json=detail)
    if kicked_user_id is not None:
        await publish_event(db, event_type='drawer.member_revoked', summary=f'您在抽屉【{drawer.name}】的个人成员授权及分类放行已撤销。', recipient_user_ids=[kicked_user_id], drawer_id=drawer_id, urgency='high')
    await db.commit()


@router.get('/{drawer_id}/collections', response_model=list[CollectionOut])
async def list_collections(drawer_id: uuid.UUID, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    drawer = await _active_drawer(db, drawer_id)
    visible = [CollectionOut(id=c.id, drawer_id=c.drawer_id, parent_id=c.parent_id, name=c.name, collection_kind=c.collection_kind, custom_schema_json=c.custom_schema_json or {}, sort_order=c.sort_order, has_access=True) for c in (await db.execute(select(Collection).where(Collection.drawer_id == drawer_id).order_by(Collection.sort_order, Collection.created_at))).scalars().all() if (await resolve_collection_access(db, principal.user, drawer, c.id)).allows('view_meta')]
    if not visible and not (await resolve_drawer_access(db, principal.user, drawer)).allows('view_meta'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权访问该抽屉')
    return visible


@router.post('/{drawer_id}/collections', response_model=CollectionOut, status_code=status.HTTP_201_CREATED)
async def create_collection(drawer_id: uuid.UUID, body: CollectionCreate, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    drawer = await _active_drawer(db, drawer_id)
    if not (await resolve_drawer_access(db, principal.user, drawer)).allows('manage_collection'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权创建子分类')
    ag_grant = await require_agent_delegation(db, principal, scope_key='file:upload_personal', action='collection.create', target_type='collection', drawer_id=drawer_id)
    col = Collection(drawer_id=drawer_id, parent_id=body.parent_id, name=body.name, collection_kind=body.collection_kind, custom_schema_json=body.custom_schema_json)
    db.add(col)
    await db.flush()
    await _audit_drawer(db, principal, 'collection.create', 'collection', col.id, drawer_id, grant=ag_grant, detail_json={'name': col.name, 'kind': col.collection_kind})
    await db.commit()
    return CollectionOut(id=col.id, drawer_id=col.drawer_id, parent_id=col.parent_id, name=col.name, collection_kind=col.collection_kind, custom_schema_json=col.custom_schema_json or {}, sort_order=col.sort_order)


async def _managed_collection(db: AsyncSession, principal: AuthPrincipal, collection_id: uuid.UUID, *, lock: bool = False) -> tuple[Drawer, ResolvedCapabilities]:
    q = select(Drawer).join(Collection, Collection.drawer_id == Drawer.id).where(Drawer.tenant_id == principal.tenant_id, Drawer.status == 'active', Collection.tenant_id == principal.tenant_id, Collection.id == collection_id)
    drawer = await db.scalar(q.with_for_update(of=Drawer) if lock else q)
    if drawer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='子分类不存在')
    access = await resolve_drawer_access(db, principal.user, drawer)
    if not access.allows('invite_member') or not (await resolve_collection_access(db, principal.user, drawer, collection_id)).allows('view_meta'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权配置子分类覆盖权限')
    return drawer, access


def _collection_grants_query(principal: AuthPrincipal, collection_id: uuid.UUID):
    return select(CollectionGrant).where(CollectionGrant.tenant_id == principal.tenant_id, CollectionGrant.collection_id == collection_id)


@router.get('/collections/{collection_id}/grants', response_model=list[CollectionGrantOut])
async def list_collection_grants(collection_id: uuid.UUID, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    if principal.auth_mode != AuthMode.WEB_SESSION.value:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='分类规则清单仅在网页开放')
    await _managed_collection(db, principal, collection_id)
    return (await db.scalars(_collection_grants_query(principal, collection_id).order_by(CollectionGrant.created_at, CollectionGrant.id))).all()


@router.post('/collections/{collection_id}/grants', response_model=CollectionGrantOut, status_code=status.HTTP_201_CREATED)
async def upsert_collection_grant(collection_id: uuid.UUID, body: CollectionGrantUpsert, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    drawer, access = await _managed_collection(db, principal, collection_id, lock=True)
    subject_model = SUBJECT_MODELS.get(body.subject_type)
    if subject_model is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='非法授权主体类型')
    if body.effect not in ('allow', 'deny'):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='effect 仅支持 allow / deny')
    if body.subject_type == 'user' and body.subject_id == principal.user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='不能修改自己的子分类授权')
    ag_grant = await require_agent_delegation(db, principal, scope_key='member:manage_owned', action='collection.grant', target_type='collection', drawer_id=drawer.id, target_id=collection_id)
    if await db.scalar(select(subject_model.id).where(subject_model.tenant_id == principal.tenant_id, subject_model.id == body.subject_id)) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='授权对象不存在')
    final_role, final_overrides = None, {}
    if body.effect == 'allow':
        final_role = body.role or 'viewer_download'
        if final_role not in ROLE_CAPABILITIES or final_role == 'owner':
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='非法或不允许的子分类角色')
        final_overrides = dict(body.atomic_overrides or {})
        if set(final_overrides) - set(ALL_CAPABILITIES):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='存在非法能力覆盖项')
        if not _apply_overrides(ROLE_CAPABILITIES.get(final_role, set()), final_overrides).issubset(access.capabilities):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='不能授予超出自身权限范围的子分类权限')
    elif body.role is not None or body.atomic_overrides:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='阻止规则不能指定角色或能力')
    rule = await db.scalar(_collection_grants_query(principal, collection_id).where(CollectionGrant.subject_type == body.subject_type, CollectionGrant.subject_id == body.subject_id))
    if rule is None:
        rule = CollectionGrant(tenant_id=drawer.tenant_id, collection_id=collection_id, subject_type=body.subject_type, subject_id=body.subject_id)
        db.add(rule)
    rule.effect, rule.role, rule.atomic_overrides_json = body.effect, final_role, final_overrides
    rule.expires_at = datetime.now(timezone.utc) + timedelta(days=body.expires_days) if body.expires_days else None
    rule.granted_by, drawer.acl_version = principal.user.id, drawer.acl_version + 1
    await db.flush()
    await _audit_drawer(db, principal, 'collection.grant_override', 'collection', collection_id, drawer.id, grant=ag_grant, detail_json=CollectionGrantOut.model_validate(rule).model_dump(mode='json'))
    await db.commit()
    return rule


@router.delete('/collections/{collection_id}/grants/{grant_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_collection_grant(collection_id: uuid.UUID, grant_id: uuid.UUID, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    drawer, _ = await _managed_collection(db, principal, collection_id, lock=True)
    ag_grant = await require_agent_delegation(db, principal, scope_key='member:manage_owned', action='collection.grant_revoke', target_type='collection', drawer_id=drawer.id, target_id=collection_id)
    rule = await db.scalar(_collection_grants_query(principal, collection_id).where(CollectionGrant.id == grant_id))
    if rule is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='分类规则不存在')
    if rule.subject_type == 'user' and rule.subject_id == principal.user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='不能修改自己的子分类授权')
    await _audit_drawer(db, principal, 'collection.grant_revoke', 'collection', collection_id, drawer.id, grant=ag_grant, detail_json=CollectionGrantOut.model_validate(rule).model_dump(mode='json'))
    await db.delete(rule)
    drawer.acl_version += 1
    await db.commit()


@router.post('/{drawer_id}/access-requests', response_model=AccessRequestOut, status_code=status.HTTP_201_CREATED)
async def create_access_request(drawer_id: uuid.UUID, body: AccessRequestCreate, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    drawer = (await db.execute(select(Drawer).where(Drawer.id == drawer_id, Drawer.status == 'active'))).scalar_one_or_none()
    if drawer is None or drawer.visibility_mode == 'hidden':
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='抽屉不存在或不可公开申请')
    if drawer.join_policy != 'approval_required':
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='该抽屉当前不开放申请加入')
    ag_grant = await require_agent_delegation(db, principal, scope_key='access:request_join', action='access.request_create', target_type='access_request', drawer_id=drawer_id)
    req = AccessRequest(drawer_id=drawer_id, applicant_user_id=principal.user.id, requested_role=body.requested_role if body.requested_role in ROLE_CAPABILITIES else 'viewer_download', requested_expires_days=body.requested_expires_days, reason=body.reason, status='pending')
    db.add(req)
    await db.flush()
    await _audit_drawer(db, principal, 'access.request_create', 'access_request', req.id, drawer_id, grant=ag_grant, detail_json={'requested_role': req.requested_role, 'reason': body.reason})
    approver_ids = await resolve_drawer_approver_ids(db, drawer.id, drawer.owner_user_id, drawer.drawer_type)
    req_scope = 'governance:approve_access' if drawer.drawer_type in ('company_public', 'department') else 'access:approve_owned'
    await publish_event(db, event_type='access.request_created', summary=f"员工【{principal.user.display_name}】申请加入抽屉【{drawer.name}】（期望角色：{req.requested_role}，理由：{body.reason or '无'}）", recipient_user_ids=approver_ids, drawer_id=drawer.id, context={'request_id': str(req.id), 'drawer_id': str(drawer.id), 'applicant_name': principal.user.display_name, 'requested_role': req.requested_role}, suggested_actions=[{'action': 'approve', 'mcp_tool': 'access_request_decide', 'required_scope': req_scope}, {'action': 'reject', 'mcp_tool': 'access_request_decide', 'required_scope': req_scope}], urgency='high')
    await db.commit()
    return _access_req_out(req, drawer.name, principal.user.display_name)


@router.get('/access-requests/pending', response_model=list[AccessRequestOut])
async def list_pending_access_requests(principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    drawers = (await db.execute(select(Drawer).where(Drawer.tenant_id == principal.tenant_id, Drawer.status == 'active'))).scalars().all()
    agent_approval_drawers = {g.scope_key: delegation_drawers(g) for g in (await db.execute(confirmed_grants(principal).where(AgentDelegationGrant.scope_key.in_(('access:approve_owned', 'governance:approve_access'))))).scalars().all()} if principal.agent_token else {}
    approvable_ids: set[uuid.UUID] = set()
    for d in drawers:
        if not (await resolve_drawer_access(db, principal.user, d)).allows('approve_access'):
            continue
        if principal.agent_token:
            scope = 'governance:approve_access' if d.drawer_type in ('company_public', 'department') else 'access:approve_owned'
            allowed = agent_approval_drawers.get(scope, set())
            if allowed is not None and d.id not in allowed:
                continue
        approvable_ids.add(d.id)
    terms = [AccessRequest.applicant_user_id == principal.user.id, *([AccessRequest.drawer_id.in_(approvable_ids)] if approvable_ids else [])]
    rows = (await db.execute(select(AccessRequest, Drawer, User).join(Drawer, Drawer.id == AccessRequest.drawer_id).join(User, User.id == AccessRequest.applicant_user_id).where(AccessRequest.status.in_(['pending', 'stage1_approved']), Drawer.tenant_id == principal.tenant_id, Drawer.status == 'active', or_(*terms)).order_by(AccessRequest.created_at.desc()))).all()
    return [_access_req_out(req, drawer.name, applicant.display_name) for req, drawer, applicant in rows]


@router.post('/access-requests/{request_id}/decide', response_model=AccessRequestOut)
async def decide_access_request(request_id: uuid.UUID, body: AccessRequestDecision, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    stmt = select(AccessRequest).where(AccessRequest.id == request_id).with_for_update()
    req = await db.scalar(stmt.where(AccessRequest.drawer_id.in_(principal.tool_drawer_ids or set())) if principal.mount_id else stmt)
    if principal.mount_id and (not req or body.decision not in ('approve', 'reject')):
        raise HTTPException(403, '挂载无权处理该申请')
    if req is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='访问申请不存在')
    if req.status not in ('pending', 'stage1_approved'):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f'该访问申请已处理（当前状态：{req.status}），请刷新后重试')
    drawer = (await db.execute(select(Drawer).where(Drawer.id == req.drawer_id).with_for_update())).scalar_one()
    principal.require_approval_stage(drawer, req.status, 'pending', 'stage1_approved')
    if not (await resolve_drawer_access(db, principal.user, drawer)).allows('approve_access'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权审批该抽屉访问申请')
    req_scope = 'governance:approve_access' if drawer.drawer_type in ('company_public', 'department') else 'access:approve_owned'
    ag_grant = await require_agent_delegation(db, principal, scope_key=req_scope, action='access.decide', target_type='access_request', drawer_id=drawer.id, target_id=req.id)
    now, via_agent = datetime.now(timezone.utc), principal.agent_token.id if principal.agent_token else None
    if body.decision == 'reject':
        req.status, req.decided_by_user_id, req.decided_via_agent_id, req.decision_note, req.decided_at = 'rejected', principal.user.id, via_agent, body.note, now
    elif body.decision == 'retract':
        if principal.user.global_role != 'super_admin' and drawer.owner_user_id != principal.user.id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='仅总监管或抽屉主可撤回')
        req.status, req.decided_by_user_id, req.decision_note, req.decided_at = 'retracted', principal.user.id, body.note, now
    elif body.decision == 'approve':
        if drawer.governance_mode == 'two_tier' and req.status == 'stage1_approved' and principal.user.global_role != 'super_admin' and drawer.owner_user_id != principal.user.id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='两级审批终审仅允许总监管或抽屉创建者完成')
        if drawer.governance_mode == 'two_tier' and principal.user.global_role == 'sub_admin' and drawer.owner_user_id != principal.user.id and req.status == 'pending':
            req.status, req.stage1_by_user_id, req.decided_via_agent_id, req.decision_note = 'stage1_approved', principal.user.id, via_agent, body.note
        else:
            final_role = body.granted_role or req.requested_role
            if final_role not in ROLE_CAPABILITIES or final_role == 'owner':
                final_role = 'viewer_download'
            exp_days = body.expires_days if body.expires_days is not None else req.requested_expires_days
            exp_at = now + timedelta(days=exp_days) if exp_days else None
            existing_grant = (await db.execute(select(DrawerGrant).where(DrawerGrant.drawer_id == drawer.id, DrawerGrant.subject_type == 'user', DrawerGrant.subject_id == req.applicant_user_id))).scalar_one_or_none()
            if existing_grant:
                existing_grant.role, existing_grant.expires_at = final_role, exp_at
            else:
                db.add(DrawerGrant(drawer_id=drawer.id, subject_type='user', subject_id=req.applicant_user_id, role=final_role, expires_at=exp_at, granted_by=principal.user.id))
            drawer.acl_version += 1
            req.status, req.decided_by_user_id, req.decided_via_agent_id, req.decision_note, req.decided_at = 'approved', principal.user.id, via_agent, body.note, now
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='decision 必须为 approve / reject / retract')
    await _audit_drawer(db, principal, f'access.request_{req.status}', 'access_request', req.id, drawer.id, grant=ag_grant, detail_json={'decision': body.decision, 'note': body.note})
    await publish_event(db, event_type='access.request_decided', summary=f"您申请加入抽屉【{drawer.name}】的处理结果已更新为：{req.status}（{body.note or '无备注'}）", recipient_user_ids=[req.applicant_user_id], drawer_id=drawer.id, context={'request_id': str(req.id), 'status': req.status}, urgency='high')
    await db.commit()
    applicant = (await db.execute(select(User).where(User.id == req.applicant_user_id))).scalar_one_or_none()
    return _access_req_out(req, drawer.name, applicant.display_name if applicant else 'Unknown')
