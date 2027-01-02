import uuid
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import (
    get_current_principal,
    require_permission,
    require_super_admin,
    require_web_session,
)
from app.api.routes.auth import build_user_out
from app.core.security import hash_password
from app.db.session import get_db
from app.models.drawer import CollectionGrant, Drawer, DrawerGrant, QuotaPool
from app.models.org import (
    AuditPenetrationTicket,
    Department,
    PermissionRequest,
    SubAdminScope,
    User,
    UserGroup,
    UserGroupMember,
)
from app.schemas import (
    DepartmentCreate,
    DepartmentOut,
    GroupMembersPayload,
    PenetrationTicketCreate,
    PenetrationTicketOut,
    QuotaSummary,
    RbacPermissionsPayload,
    UserCreate,
    UserGroupCreate,
    UserGroupOut,
    UserOut,
)
from app.services.admin_rbac_service import (
    NON_DELEGATABLE_KEYS,
    get_collab_project_policy,
    get_permission_catalog,
    get_permission_labels,
    get_rbac_config,
    grant_user_permission,
    resolve_user_permissions,
    update_collab_project_policy,
    update_group_template,
    update_role_template,
)
from pydantic import BaseModel, Field
from typing import Literal
from app.services.audit_service import record_audit
from app.services.bootstrap_service import provision_personal_drawer_for_user
from app.services.offboarding_service import offboard_user, transfer_user_department
from app.services.permission_service import AuthPrincipal
from app.services.quota_service import available_pool_bytes

router = APIRouter(prefix='/org', tags=['Organization'])


@router.get('/departments', response_model=list[DepartmentOut])
async def list_departments(
    _: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)
):
    rows = (
        (await db.execute(select(Department).order_by(Department.sort_order, Department.name)))
        .scalars()
        .all()
    )
    return [
        DepartmentOut(id=d.id, name=d.name, parent_id=d.parent_id, sort_order=d.sort_order)
        for d in rows
    ]


@router.post('/departments', response_model=DepartmentOut, status_code=status.HTTP_201_CREATED)
async def create_department(
    body: DepartmentCreate,
    principal: AuthPrincipal = Depends(require_permission('admin.org.manage')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    existing = (
        await db.execute(select(Department).where(Department.name == body.name))
    ).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='部门名称已存在')
    dept = Department(name=body.name, parent_id=body.parent_id)
    db.add(dept)
    await db.flush()
    await record_audit(
        db,
        action='org.department_create',
        target_type='department',
        actor_user_id=principal.user.id,
        target_id=dept.id,
        detail_json={'name': dept.name},
        ip_address=principal.ip_address,
    )
    await db.commit()
    return DepartmentOut(
        id=dept.id, name=dept.name, parent_id=dept.parent_id, sort_order=dept.sort_order
    )


@router.get('/users', response_model=list[UserOut])
async def list_users(
    _: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)
):
    users = (await db.execute(select(User).order_by(User.created_at))).scalars().all()
    if not users:
        return []
    user_ids = [u.id for u in users]
    pools = (
        (
            await db.execute(
                select(QuotaPool).where(
                    QuotaPool.owner_user_id.in_(user_ids),
                    QuotaPool.pool_type == 'user_master',
                    QuotaPool.status == 'active',
                )
            )
        )
        .scalars()
        .all()
    )
    pool_map = {p.owner_user_id: p for p in pools}
    out: list[UserOut] = []
    for u in users:
        pool = pool_map.get(u.id)
        quota_summary = (
            QuotaSummary(
                pool_id=pool.id,
                pool_type=pool.pool_type,
                quota_limit_bytes=pool.quota_limit_bytes,
                allocated_to_children_bytes=pool.allocated_to_children_bytes,
                used_bytes=pool.used_bytes,
                available_bytes=available_pool_bytes(pool),
            )
            if pool
            else None
        )
        out.append(
            UserOut(
                id=u.id,
                username=u.username,
                email=u.email,
                display_name=u.display_name,
                department_id=u.department_id,
                global_role=u.global_role,
                status=u.status,
                created_at=u.created_at,
                master_quota=quota_summary,
            )
        )
    return out


@router.post('/users', response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def create_user(
    body: UserCreate,
    principal: AuthPrincipal = Depends(require_permission('admin.org.manage')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    dup = (
        await db.execute(
            select(User).where((User.username == body.username) | (User.email == body.email))
        )
    ).scalar_one_or_none()
    if dup:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='用户名或邮箱已存在')
    if body.global_role not in ('super_admin', 'tenant_admin', 'sub_admin', 'auditor', 'employee'):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='非法的全局角色')
    if (
        body.global_role in ('super_admin', 'tenant_admin')
        and principal.user.global_role != 'super_admin'
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='安全红线：仅总监管可创建总监管或租户管理员账号',
        )
    user = User(
        username=body.username,
        email=body.email,
        password_hash=hash_password(body.password),
        display_name=body.display_name,
        department_id=body.department_id,
        global_role=body.global_role,
        status='active',
    )
    db.add(user)
    await db.flush()
    quota_bytes = int(body.quota_limit_gb * 1024 * 1024 * 1024)
    await provision_personal_drawer_for_user(db, user, quota_bytes=quota_bytes)
    await record_audit(
        db,
        action='org.user_create',
        target_type='user',
        actor_user_id=principal.user.id,
        target_id=user.id,
        detail_json={
            'username': user.username,
            'global_role': user.global_role,
            'quota_gb': body.quota_limit_gb,
        },
        ip_address=principal.ip_address,
    )
    await db.commit()
    return await build_user_out(db, user)


@router.get('/groups', response_model=list[UserGroupOut])
async def list_groups(
    _: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)
):
    groups = (await db.execute(select(UserGroup).order_by(UserGroup.created_at))).scalars().all()
    if not groups:
        return []
    grp_ids = [g.id for g in groups]
    rows = (
        await db.execute(select(UserGroupMember).where(UserGroupMember.group_id.in_(grp_ids)))
    ).all()
    members_by_group: dict[uuid.UUID, list[uuid.UUID]] = {}
    for (member,) in rows:
        members_by_group.setdefault(member.group_id, []).append(member.user_id)
    return [
        UserGroupOut(
            id=g.id,
            name=g.name,
            description=g.description,
            member_user_ids=members_by_group.get(g.id, []),
        )
        for g in groups
    ]


@router.post('/groups', response_model=UserGroupOut, status_code=status.HTTP_201_CREATED)
async def create_group(
    body: UserGroupCreate,
    principal: AuthPrincipal = Depends(require_permission('admin.org.manage')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    existing = (
        await db.execute(select(UserGroup).where(UserGroup.name == body.name))
    ).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='用户组名称已存在')
    grp = UserGroup(name=body.name, description=body.description, created_by=principal.user.id)
    db.add(grp)
    await db.flush()
    for uid in set(body.member_user_ids):
        db.add(UserGroupMember(group_id=grp.id, user_id=uid))
    await record_audit(
        db,
        action='org.group_create',
        target_type='user_group',
        actor_user_id=principal.user.id,
        target_id=grp.id,
        detail_json={'name': grp.name, 'member_count': len(set(body.member_user_ids))},
        ip_address=principal.ip_address,
    )
    await db.commit()
    return UserGroupOut(
        id=grp.id,
        name=grp.name,
        description=grp.description,
        member_user_ids=list(set(body.member_user_ids)),
    )


@router.put('/groups/{group_id}/members', response_model=UserGroupOut)
async def update_group_members(
    group_id: uuid.UUID,
    body: GroupMembersPayload,
    principal: AuthPrincipal = Depends(require_permission('admin.org.manage')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    grp = await db.scalar(
        select(UserGroup)
        .where(UserGroup.tenant_id == principal.tenant_id, UserGroup.id == group_id)
        .with_for_update()
    )
    if grp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='用户组不存在')
    wanted = set(body.member_user_ids)
    if wanted:
        valid_ids = set(
            (
                await db.execute(
                    select(User.id).where(
                        User.tenant_id == principal.tenant_id, User.id.in_(list(wanted))
                    )
                )
            )
            .scalars()
            .all()
        )
        if valid_ids != wanted:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail='成员列表包含不存在或跨租户用户'
            )
    await db.execute(
        delete(UserGroupMember).where(
            UserGroupMember.tenant_id == principal.tenant_id, UserGroupMember.group_id == group_id
        )
    )
    for uid in wanted:
        db.add(UserGroupMember(tenant_id=principal.tenant_id, group_id=group_id, user_id=uid))
    await record_audit(
        db,
        action='org.group_members_update',
        target_type='user_group',
        actor_user_id=principal.user.id,
        target_id=group_id,
        detail_json={
            'member_count': len(wanted),
            'member_user_ids': sorted(str(x) for x in wanted),
        },
        ip_address=principal.ip_address,
    )
    await db.commit()
    return UserGroupOut(
        id=grp.id,
        name=grp.name,
        description=grp.description,
        member_user_ids=sorted(wanted, key=str),
    )


@router.delete('/groups/{group_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_group(
    group_id: uuid.UUID,
    principal: AuthPrincipal = Depends(require_permission('admin.org.manage')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    grp = await db.scalar(
        select(UserGroup)
        .where(UserGroup.tenant_id == principal.tenant_id, UserGroup.id == group_id)
        .with_for_update()
    )
    if grp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='用户组不存在')
    await db.execute(
        delete(DrawerGrant).where(
            DrawerGrant.tenant_id == principal.tenant_id,
            DrawerGrant.subject_type == 'group',
            DrawerGrant.subject_id == group_id,
        )
    )
    await db.execute(
        delete(CollectionGrant).where(
            CollectionGrant.tenant_id == principal.tenant_id,
            CollectionGrant.subject_type == 'group',
            CollectionGrant.subject_id == group_id,
        )
    )
    await db.execute(
        delete(UserGroupMember).where(
            UserGroupMember.tenant_id == principal.tenant_id,
            UserGroupMember.group_id == group_id,
        )
    )
    await record_audit(
        db,
        action='org.group_delete',
        target_type='user_group',
        actor_user_id=principal.user.id,
        target_id=grp.id,
        detail_json={'name': grp.name},
        ip_address=principal.ip_address,
    )
    await db.delete(grp)
    await db.commit()


class UserOffboardIn(BaseModel):
    reason: str = Field(min_length=1, max_length=500)
    collab_action: Literal['transfer', 'dissolve'] = 'transfer'
    collab_target_user_id: uuid.UUID | None = None
    personal_action: Literal['archive', 'transfer'] = 'archive'
    personal_target_user_id: uuid.UUID | None = None
    remove_from_department: bool = True


class UserDepartmentTransferIn(BaseModel):
    department_id: uuid.UUID | None = None


@router.post('/users/{user_id}/offboard')
async def offboard_org_user(
    user_id: uuid.UUID,
    body: UserOffboardIn,
    principal: AuthPrincipal = Depends(require_permission('admin.org.manage')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    return await offboard_user(
        db,
        principal=principal,
        target_user_id=user_id,
        reason=body.reason.strip(),
        collab_action=body.collab_action,
        collab_target_user_id=body.collab_target_user_id,
        personal_action=body.personal_action,
        personal_target_user_id=body.personal_target_user_id,
        remove_from_department=body.remove_from_department,
    )


@router.patch('/users/{user_id}/department', response_model=UserOut)
async def update_user_department(
    user_id: uuid.UUID,
    body: UserDepartmentTransferIn,
    principal: AuthPrincipal = Depends(require_permission('admin.org.manage')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    user = await transfer_user_department(
        db,
        principal=principal,
        target_user_id=user_id,
        department_id=body.department_id,
    )
    return await build_user_out(db, user)


@router.post('/sub-admins/{user_id}/drawers/{drawer_id}', status_code=status.HTTP_204_NO_CONTENT)
async def assign_sub_admin_drawer(
    user_id: uuid.UUID,
    drawer_id: uuid.UUID,
    principal: AuthPrincipal = Depends(require_permission('admin.org.manage')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    target_user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if target_user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='用户不存在')
    if target_user.global_role == 'super_admin':
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail='不可通过分监管分配接口修改总监管账号'
        )
    if target_user.global_role == 'employee':
        target_user.global_role = 'sub_admin'
    exists = (
        await db.execute(
            select(SubAdminScope).where(
                SubAdminScope.user_id == user_id,
                SubAdminScope.scope_type == 'drawer',
                SubAdminScope.target_id == drawer_id,
            )
        )
    ).scalar_one_or_none()
    if exists is None:
        db.add(SubAdminScope(user_id=user_id, scope_type='drawer', target_id=drawer_id))
    await record_audit(
        db,
        action='org.sub_admin_assign',
        target_type='user',
        actor_user_id=principal.user.id,
        target_id=user_id,
        drawer_id=drawer_id,
        ip_address=principal.ip_address,
    )
    await db.commit()


@router.post(
    '/penetration-tickets', response_model=PenetrationTicketOut, status_code=status.HTTP_201_CREATED
)
async def create_penetration_ticket(
    body: PenetrationTicketCreate,
    principal: AuthPrincipal = Depends(require_super_admin),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    """Explicit compliance/offboarding ticket allowing SuperAdmin audited inspection of private/collab drawers."""
    if not body.target_user_id and (not body.target_drawer_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail='必须指定目标用户或目标抽屉'
        )
    expires_at = datetime.now(timezone.utc) + timedelta(hours=body.valid_hours)
    ticket = AuditPenetrationTicket(
        requested_by_user_id=principal.user.id,
        target_user_id=body.target_user_id,
        target_drawer_id=body.target_drawer_id,
        ticket_type=body.ticket_type,
        reason=body.reason,
        status='active',
        expires_at=expires_at,
    )
    db.add(ticket)
    await db.flush()
    await record_audit(
        db,
        action='compliance.penetration_ticket_created',
        target_type='audit_ticket',
        actor_user_id=principal.user.id,
        target_id=ticket.id,
        drawer_id=body.target_drawer_id,
        detail_json={
            'target_user_id': str(body.target_user_id) if body.target_user_id else None,
            'reason': body.reason,
        },
        ip_address=principal.ip_address,
    )
    await db.commit()
    return PenetrationTicketOut(
        id=ticket.id,
        target_user_id=ticket.target_user_id,
        target_drawer_id=ticket.target_drawer_id,
        ticket_type=ticket.ticket_type,
        reason=ticket.reason,
        status=ticket.status,
        expires_at=ticket.expires_at,
        created_at=ticket.created_at,
    )


@router.get('/rbac')
async def read_rbac_config(
    principal: AuthPrincipal = Depends(require_permission('admin.rbac.manage')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    return await get_rbac_config(db, principal.tenant_id)


@router.put('/rbac/roles/{role_name}')
async def write_role_rbac(
    role_name: str,
    body: RbacPermissionsPayload,
    principal: AuthPrincipal = Depends(require_permission('admin.rbac.manage')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    return await update_role_template(
        db, principal.tenant_id, role_name, body.permissions, principal
    )


@router.put('/rbac/groups/{group_id}')
async def write_group_rbac(
    group_id: uuid.UUID,
    body: RbacPermissionsPayload,
    principal: AuthPrincipal = Depends(require_permission('admin.rbac.manage')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    return await update_group_template(
        db, principal.tenant_id, group_id, body.permissions, principal
    )


class PermissionRequestCreate(BaseModel):
    permission_key: str = Field(..., min_length=1, max_length=64)
    reason: str = Field(default='', max_length=500)


class PermissionRequestDecision(BaseModel):
    decision: Literal['approve', 'reject']
    note: str = Field(default='', max_length=500)


def _serialize_perm_request(req: PermissionRequest, names: dict[uuid.UUID, str]) -> dict:
    return {
        'id': str(req.id),
        'applicant_user_id': str(req.applicant_user_id),
        'applicant_name': names.get(req.applicant_user_id, ''),
        'permission_key': req.permission_key,
        'permission_label': get_permission_labels().get(req.permission_key, req.permission_key),
        'reason': req.reason,
        'status': req.status,
        'decision_note': req.decision_note,
        'decided_by_name': names.get(req.decided_by_user_id, '') if req.decided_by_user_id else '',
        'created_at': req.created_at,
        'decided_at': req.decided_at,
    }


@router.get('/rbac/delegatable')
async def list_delegatable_permissions(
    principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)
):
    from app.models.tenant import Tenant

    tenant = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id))
    return [
        {'key': item['key'], 'label': item['label'], 'desc': item['desc']}
        for item in get_permission_catalog(tenant=tenant)
        if item['key'] not in NON_DELEGATABLE_KEYS
    ]


@router.post('/rbac/requests', status_code=status.HTTP_201_CREATED)
async def create_permission_request(
    body: PermissionRequestCreate,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    from app.models.tenant import Tenant
    from app.services.event_service import publish_event

    key = body.permission_key.strip()
    tenant = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id))
    labels = get_permission_labels(tenant=tenant)
    if key not in labels:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='未知的功能权限标识')
    if key in NON_DELEGATABLE_KEYS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='该权限属总监管专属红线，不可通过申请委派，请由总监管本人操作',
        )
    current_perms = await resolve_user_permissions(db, principal.user)
    if key in current_perms:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail='你已拥有该功能权限，无需重复申请'
        )
    dup = await db.scalar(
        select(PermissionRequest).where(
            PermissionRequest.tenant_id == principal.tenant_id,
            PermissionRequest.applicant_user_id == principal.user.id,
            PermissionRequest.permission_key == key,
            PermissionRequest.status == 'pending',
        )
    )
    if dup is not None:
        return _serialize_perm_request(dup, {principal.user.id: principal.user.display_name})
    req = PermissionRequest(
        tenant_id=principal.tenant_id,
        applicant_user_id=principal.user.id,
        permission_key=key,
        reason=body.reason.strip(),
        status='pending',
    )
    db.add(req)
    await db.flush()
    await record_audit(
        db,
        action='rbac.request_create',
        target_type='permission_request',
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        target_id=req.id,
        detail_json={'permission_key': key, 'reason': req.reason},
        ip_address=principal.ip_address,
    )
    admin_ids = list(
        (
            await db.execute(
                select(User.id).where(
                    User.tenant_id == principal.tenant_id,
                    User.global_role == 'super_admin',
                    User.status == 'active',
                )
            )
        )
        .scalars()
        .all()
    )
    if admin_ids:
        await publish_event(
            db,
            event_type='access.request_created',
            summary=f"员工【{principal.user.display_name}】申请功能权限「{labels[key]}」",
            recipient_user_ids=admin_ids,
            context={'permission_request_id': str(req.id), 'permission_key': key},
            urgency='high',
        )
    await db.commit()
    return _serialize_perm_request(req, {principal.user.id: principal.user.display_name})


@router.get('/rbac/requests')
async def list_permission_requests(
    principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)
):
    perms = await resolve_user_permissions(db, principal.user)
    stmt = select(PermissionRequest).where(PermissionRequest.tenant_id == principal.tenant_id)
    if 'admin.rbac.manage' not in perms:
        stmt = stmt.where(PermissionRequest.applicant_user_id == principal.user.id)
    rows = list(
        (await db.execute(stmt.order_by(PermissionRequest.created_at.desc()).limit(100)))
        .scalars()
        .all()
    )
    uid_set = {r.applicant_user_id for r in rows} | {
        r.decided_by_user_id for r in rows if r.decided_by_user_id
    }
    names: dict[uuid.UUID, str] = {}
    if uid_set:
        for uid, dname in (
            await db.execute(
                select(User.id, User.display_name).where(
                    User.tenant_id == principal.tenant_id, User.id.in_(uid_set)
                )
            )
        ).all():
            names[uid] = dname
    return [_serialize_perm_request(r, names) for r in rows]


@router.post('/rbac/requests/{request_id}/decide')
async def decide_permission_request(
    request_id: uuid.UUID,
    body: PermissionRequestDecision,
    principal: AuthPrincipal = Depends(require_permission('admin.rbac.manage')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    from app.services.event_service import publish_event

    req = await db.scalar(
        select(PermissionRequest)
        .where(
            PermissionRequest.tenant_id == principal.tenant_id, PermissionRequest.id == request_id
        )
        .with_for_update()
    )
    if req is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='功能权限申请不存在')
    if req.status != 'pending':
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该申请已处理')
    if req.applicant_user_id == principal.user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='不能审批自己的权限申请')
    if body.decision == 'approve':
        await grant_user_permission(
            db, principal.tenant_id, req.applicant_user_id, req.permission_key, principal
        )
        req.status = 'approved'
    else:
        req.status = 'rejected'
    req.decided_by_user_id = principal.user.id
    req.decision_note = body.note.strip()
    req.decided_at = datetime.now(timezone.utc)
    await record_audit(
        db,
        action='rbac.request_decide',
        target_type='permission_request',
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        target_id=req.id,
        detail_json={
            'permission_key': req.permission_key,
            'decision': body.decision,
            'note': req.decision_note,
        },
        ip_address=principal.ip_address,
    )
    label = get_permission_labels().get(req.permission_key, req.permission_key)
    await publish_event(
        db,
        event_type='access.request_decided',
        summary=f"你的功能权限申请「{label}」已{'通过' if body.decision == 'approve' else '驳回'}",
        recipient_user_ids=[req.applicant_user_id],
        context={'permission_request_id': str(req.id), 'decision': body.decision},
        urgency='high',
    )
    await db.commit()
    applicant_name = (
        await db.scalar(select(User.display_name).where(User.id == req.applicant_user_id)) or ''
    )
    return _serialize_perm_request(
        req, {req.applicant_user_id: applicant_name, principal.user.id: principal.user.display_name}
    )


class CollabProjectPolicyUpdatePayload(BaseModel):
    default_limit_mb: int | None = Field(default=None, ge=16, le=1048576)
    revoked_user_ids: list[uuid.UUID] | None = None
    revoked_group_ids: list[uuid.UUID] | None = None


async def _build_collab_policy_out(db: AsyncSession, tenant_id: uuid.UUID, owner_user_id: uuid.UUID) -> dict:
    from app.services.quota_service import ensure_org_public_pool

    policy = await get_collab_project_policy(db, tenant_id)
    org_pool = await ensure_org_public_pool(db, owner_user_id=owner_user_id)
    collab_rows = (
        await db.execute(
            select(Drawer, QuotaPool, User.display_name)
            .join(QuotaPool, QuotaPool.id == Drawer.quota_pool_id)
            .join(User, User.id == Drawer.owner_user_id)
            .where(
                Drawer.tenant_id == tenant_id,
                Drawer.drawer_type == 'collab',
                Drawer.status == 'active',
            )
            .order_by(QuotaPool.used_bytes.desc(), Drawer.created_at.desc())
        )
    ).all()
    return {
        **policy,
        'org_public_quota': {
            'pool_id': str(org_pool.id),
            'pool_type': org_pool.pool_type,
            'quota_limit_bytes': org_pool.quota_limit_bytes,
            'allocated_to_children_bytes': org_pool.allocated_to_children_bytes,
            'used_bytes': org_pool.used_bytes,
            'available_bytes': available_pool_bytes(org_pool),
        },
        'projects': [
            {
                'drawer_id': str(d.id),
                'name': d.name,
                'owner_user_id': str(d.owner_user_id),
                'owner_name': owner_name,
                'pool_type': p.pool_type,
                'used_bytes': p.used_bytes,
                'quota_limit_bytes': p.quota_limit_bytes,
                'available_bytes': available_pool_bytes(p),
            }
            for d, p, owner_name in collab_rows
        ],
    }


@router.get('/storage/collab-policy')
async def get_org_collab_storage_policy(
    principal: AuthPrincipal = Depends(require_permission('admin.org.manage')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    return await _build_collab_policy_out(db, principal.tenant_id, principal.user.id)


@router.put('/storage/collab-policy')
async def put_org_collab_storage_policy(
    body: CollabProjectPolicyUpdatePayload,
    principal: AuthPrincipal = Depends(require_permission('admin.org.manage')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    await update_collab_project_policy(
        db,
        principal.tenant_id,
        default_limit_mb=body.default_limit_mb,
        revoked_user_ids=[str(u) for u in body.revoked_user_ids] if body.revoked_user_ids is not None else None,
        revoked_group_ids=[str(g) for g in body.revoked_group_ids] if body.revoked_group_ids is not None else None,
        actor=principal,
    )
    return await _build_collab_policy_out(db, principal.tenant_id, principal.user.id)
