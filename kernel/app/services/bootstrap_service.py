from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.config import get_settings
from app.core.security import hash_password
from app.core.tenant import DEFAULT_TENANT_ID, DEFAULT_TENANT_SLUG, tenant_scope
from app.models.asset import Collection
from app.models.drawer import Drawer, QuotaPool
from app.models.org import Department, SubAdminScope, User
from app.models.tenant import Tenant
from app.services.quota_service import provision_user_master_pool


async def create_default_collections(db: AsyncSession, drawer_id) -> None:
    defaults = [
        ('图库', 'gallery', 1),
        ('客户资源', 'customer', 2),
        ('工作记录', 'worklog', 3),
        ('通用文档', 'general', 4),
    ]
    for name, kind, order in defaults:
        db.add(Collection(drawer_id=drawer_id, name=name, collection_kind=kind, sort_order=order))
    await db.flush()


async def provision_personal_drawer_for_user(
    db: AsyncSession, user: User, quota_bytes: int | None = None
) -> Drawer:
    settings = get_settings()
    master_pool = await provision_user_master_pool(
        db, user_id=user.id, limit_bytes=quota_bytes or settings.default_user_quota_bytes
    )
    personal_drawer = Drawer(
        name=f'{user.display_name} 的个人抽屉',
        description='个人私有空间，外人不可见不可搜，可自由细分图库/客户/工作记录并划出子空间协同。',
        drawer_type='personal',
        owner_user_id=user.id,
        quota_pool_id=master_pool.id,
        visibility_mode='hidden',
        join_policy='private',
        governance_mode='none',
        publish_policy='auto_publish',
        ai_privacy_mode='cloud_allowed',
    )
    db.add(personal_drawer)
    await db.flush()
    await create_default_collections(db, personal_drawer.id)
    return personal_drawer


async def _ensure_demo_user(
    db: AsyncSession,
    *,
    username: str,
    email: str,
    password: str,
    display_name: str,
    department_id,
    global_role: str,
) -> User:
    existing = (
        await db.execute(select(User).where(User.username == username))
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    user = User(
        username=username,
        email=email,
        password_hash=hash_password(password),
        display_name=display_name,
        department_id=department_id,
        global_role=global_role,
        status='active',
    )
    db.add(user)
    await db.flush()
    await provision_personal_drawer_for_user(db, user)
    return user


async def ensure_default_tenant(db: AsyncSession) -> Tenant:
    tenant = (
        (
            await db.execute(
                select(Tenant).where(
                    (Tenant.id == DEFAULT_TENANT_ID) | (Tenant.slug == DEFAULT_TENANT_SLUG)
                )
            )
        )
        .scalars()
        .first()
    )
    if tenant is None:
        tenant = Tenant(
            id=DEFAULT_TENANT_ID,
            slug=DEFAULT_TENANT_SLUG,
            name='默认租户',
            status='active',
            max_agents=50,
            max_channel_accounts=20,
            allow_employee_create_agent=True,
            allow_private_model_key=True,
            settings_json={},
        )
        db.add(tenant)
        await db.flush()
    return tenant


async def bootstrap_initial_data(db: AsyncSession, *, seed_demo_users: bool = False) -> None:
    """Idempotent startup seed for the default tenant, departments, SuperAdmin, public drawers, and demo accounts."""
    settings = get_settings()
    with tenant_scope(DEFAULT_TENANT_ID):
        await ensure_default_tenant(db)
        dept_names = ['管理部', '产品与设计部', '市场与销售部', '研发部']
        depts: dict[str, Department] = {}
        for idx, name in enumerate(dept_names):
            existing_dept = (
                await db.execute(select(Department).where(Department.name == name))
            ).scalar_one_or_none()
            if existing_dept is None:
                existing_dept = Department(name=name, sort_order=idx)
                db.add(existing_dept)
                await db.flush()
            depts[name] = existing_dept
        admin_user = await _ensure_demo_user(
            db,
            username=settings.bootstrap_admin_username,
            email=settings.bootstrap_admin_email,
            password=settings.bootstrap_admin_password,
            display_name=settings.bootstrap_admin_display_name,
            department_id=depts['管理部'].id,
            global_role='super_admin',
        )
        org_pool = (
            await db.execute(
                select(QuotaPool)
                .where(QuotaPool.pool_type == 'org_public', QuotaPool.status == 'active')
                .limit(1)
            )
        ).scalar_one_or_none()
        if org_pool is None:
            org_pool = QuotaPool(
                pool_type='org_public',
                owner_user_id=admin_user.id,
                quota_limit_bytes=settings.org_public_quota_bytes,
                allocated_to_children_bytes=0,
                used_bytes=0,
                status='active',
            )
            db.add(org_pool)
            await db.flush()
        open_public = (
            await db.execute(select(Drawer).where(Drawer.name == '公司公共图库与制度库').limit(1))
        ).scalar_one_or_none()
        if open_public is None:
            open_public = Drawer(
                name='公司公共图库与制度库',
                description='全员免申请直看大抽屉，用于沉淀公司品牌视觉图库、通用模板与制度公告。',
                drawer_type='company_public',
                owner_user_id=admin_user.id,
                quota_pool_id=org_pool.id,
                visibility_mode='org_open',
                join_policy='auto_join',
                governance_mode='single_tier',
                publish_policy='post_audit',
                ai_privacy_mode='cloud_allowed',
            )
            db.add(open_public)
            await db.flush()
            await create_default_collections(db, open_public.id)
        vip_public = (
            await db.execute(select(Drawer).where(Drawer.name == '核心客户资源大抽屉').limit(1))
        ).scalar_one_or_none()
        if vip_public is None:
            vip_public = Drawer(
                name='核心客户资源大抽屉',
                description='受控公共大抽屉：员工可发现并申请访问，需经分监管/总监管审核（支持监管通过自己的 AI 对话批复）。',
                drawer_type='company_public',
                owner_user_id=admin_user.id,
                quota_pool_id=org_pool.id,
                visibility_mode='discoverable',
                join_policy='approval_required',
                governance_mode='two_tier',
                publish_policy='pre_audit',
                ai_privacy_mode='cloud_allowed',
            )
            db.add(vip_public)
            await db.flush()
            await create_default_collections(db, vip_public.id)
        if seed_demo_users:
            if not (
                settings.bootstrap_demo_subadmin_password and settings.bootstrap_demo_user_password
            ):
                raise RuntimeError(
                    '启用 BOOTSTRAP_SEED_DEMO_USERS 时必须通过环境变量提供 BOOTSTRAP_DEMO_SUBADMIN_PASSWORD 与 BOOTSTRAP_DEMO_USER_PASSWORD'
                )
            sub_admin = await _ensure_demo_user(
                db,
                username='subadmin',
                email='subadmin@company.local',
                password=settings.bootstrap_demo_subadmin_password,
                display_name='李分管（分监管）',
                department_id=depts['产品与设计部'].id,
                global_role='sub_admin',
            )
            for pub_drawer in (open_public, vip_public):
                has_scope = (
                    await db.execute(
                        select(SubAdminScope).where(
                            SubAdminScope.user_id == sub_admin.id,
                            SubAdminScope.scope_type == 'drawer',
                            SubAdminScope.target_id == pub_drawer.id,
                        )
                    )
                ).scalar_one_or_none()
                if has_scope is None:
                    db.add(
                        SubAdminScope(
                            user_id=sub_admin.id, scope_type='drawer', target_id=pub_drawer.id
                        )
                    )
            await _ensure_demo_user(
                db,
                username='zhangsan',
                email='zhangsan@company.local',
                password=settings.bootstrap_demo_user_password,
                display_name='张三（员工）',
                department_id=depts['市场与销售部'].id,
                global_role='employee',
            )
        await db.commit()
