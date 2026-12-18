import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal, require_super_admin
from app.api.routes.auth import build_user_out
from app.core.security import hash_password
from app.db.session import get_db
from app.models.drawer import QuotaPool
from app.models.org import (
    AuditPenetrationTicket,
    Department,
    SubAdminScope,
    User,
    UserGroup,
    UserGroupMember,
)
from app.schemas import (
    DepartmentCreate,
    DepartmentOut,
    PenetrationTicketCreate,
    PenetrationTicketOut,
    QuotaSummary,
    UserCreate,
    UserGroupCreate,
    UserGroupOut,
    UserOut,
)
from app.services.audit_service import record_audit
from app.services.bootstrap_service import provision_personal_drawer_for_user
from app.services.permission_service import AuthPrincipal
from app.services.quota_service import available_pool_bytes

router = APIRouter(prefix="/org", tags=["Organization"])


@router.get("/departments", response_model=list[DepartmentOut])
async def list_departments(
    _: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    rows = (await db.execute(select(Department).order_by(Department.sort_order, Department.name))).scalars().all()
    return [DepartmentOut(id=d.id, name=d.name, parent_id=d.parent_id, sort_order=d.sort_order) for d in rows]


@router.post("/departments", response_model=DepartmentOut, status_code=status.HTTP_201_CREATED)
async def create_department(
    body: DepartmentCreate,
    principal: AuthPrincipal = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
):
    existing = (await db.execute(select(Department).where(Department.name == body.name))).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="部门名称已存在")
    dept = Department(name=body.name, parent_id=body.parent_id)
    db.add(dept)
    await db.flush()
    await record_audit(
        db,
        action="org.department_create",
        target_type="department",
        actor_user_id=principal.user.id,
        target_id=dept.id,
        detail_json={"name": dept.name},
        ip_address=principal.ip_address,
    )
    await db.commit()
    return DepartmentOut(id=dept.id, name=dept.name, parent_id=dept.parent_id, sort_order=dept.sort_order)


@router.get("/users", response_model=list[UserOut])
async def list_users(
    _: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    users = (await db.execute(select(User).order_by(User.created_at))).scalars().all()
    if not users:
        return []
    user_ids = [u.id for u in users]
    pools = (
        await db.execute(
            select(QuotaPool).where(
                QuotaPool.owner_user_id.in_(user_ids),
                QuotaPool.pool_type == "user_master",
                QuotaPool.status == "active",
            )
        )
    ).scalars().all()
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


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def create_user(
    body: UserCreate,
    principal: AuthPrincipal = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
):
    dup = (
        await db.execute(select(User).where((User.username == body.username) | (User.email == body.email)))
    ).scalar_one_or_none()
    if dup:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="用户名或邮箱已存在")
    if body.global_role not in ("super_admin", "sub_admin", "auditor", "employee"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="非法的全局角色")

    user = User(
        username=body.username,
        email=body.email,
        password_hash=hash_password(body.password),
        display_name=body.display_name,
        department_id=body.department_id,
        global_role=body.global_role,
        status="active",
    )
    db.add(user)
    await db.flush()
    quota_bytes = int(body.quota_limit_gb * 1024 * 1024 * 1024)
    await provision_personal_drawer_for_user(db, user, quota_bytes=quota_bytes)
    await record_audit(
        db,
        action="org.user_create",
        target_type="user",
        actor_user_id=principal.user.id,
        target_id=user.id,
        detail_json={"username": user.username, "global_role": user.global_role, "quota_gb": body.quota_limit_gb},
        ip_address=principal.ip_address,
    )
    await db.commit()
    return await build_user_out(db, user)


@router.get("/groups", response_model=list[UserGroupOut])
async def list_groups(
    _: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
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


@router.post("/groups", response_model=UserGroupOut, status_code=status.HTTP_201_CREATED)
async def create_group(
    body: UserGroupCreate,
    principal: AuthPrincipal = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
):
    existing = (await db.execute(select(UserGroup).where(UserGroup.name == body.name))).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="用户组名称已存在")
    grp = UserGroup(name=body.name, description=body.description, created_by=principal.user.id)
    db.add(grp)
    await db.flush()
    for uid in set(body.member_user_ids):
        db.add(UserGroupMember(group_id=grp.id, user_id=uid))
    await db.commit()
    return UserGroupOut(id=grp.id, name=grp.name, description=grp.description, member_user_ids=list(set(body.member_user_ids)))


@router.post("/sub-admins/{user_id}/drawers/{drawer_id}", status_code=status.HTTP_204_NO_CONTENT)
async def assign_sub_admin_drawer(
    user_id: uuid.UUID,
    drawer_id: uuid.UUID,
    principal: AuthPrincipal = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
):
    target_user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if target_user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")
    if target_user.global_role == "employee":
        target_user.global_role = "sub_admin"
    exists = (
        await db.execute(
            select(SubAdminScope).where(
                SubAdminScope.user_id == user_id,
                SubAdminScope.scope_type == "drawer",
                SubAdminScope.target_id == drawer_id,
            )
        )
    ).scalar_one_or_none()
    if exists is None:
        db.add(SubAdminScope(user_id=user_id, scope_type="drawer", target_id=drawer_id))
    await record_audit(
        db,
        action="org.sub_admin_assign",
        target_type="user",
        actor_user_id=principal.user.id,
        target_id=user_id,
        drawer_id=drawer_id,
        ip_address=principal.ip_address,
    )
    await db.commit()


@router.post("/penetration-tickets", response_model=PenetrationTicketOut, status_code=status.HTTP_201_CREATED)
async def create_penetration_ticket(
    body: PenetrationTicketCreate,
    principal: AuthPrincipal = Depends(require_super_admin),
    db: AsyncSession = Depends(get_db),
):
    """Explicit compliance/offboarding ticket allowing SuperAdmin audited inspection of private/collab drawers."""
    if not body.target_user_id and not body.target_drawer_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="必须指定目标用户或目标抽屉")
    expires_at = datetime.now(timezone.utc) + timedelta(hours=body.valid_hours)
    ticket = AuditPenetrationTicket(
        requested_by_user_id=principal.user.id,
        target_user_id=body.target_user_id,
        target_drawer_id=body.target_drawer_id,
        ticket_type=body.ticket_type,
        reason=body.reason,
        status="active",
        expires_at=expires_at,
    )
    db.add(ticket)
    await db.flush()
    await record_audit(
        db,
        action="compliance.penetration_ticket_created",
        target_type="audit_ticket",
        actor_user_id=principal.user.id,
        target_id=ticket.id,
        drawer_id=body.target_drawer_id,
        detail_json={"target_user_id": str(body.target_user_id) if body.target_user_id else None, "reason": body.reason},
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
