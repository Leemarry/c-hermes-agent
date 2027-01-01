from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_current_principal
from app.core.security import create_access_token, verify_password
from app.core.tenant import DEFAULT_TENANT_SLUG, DEFAULT_TENANT_ID, tenant_scope
from app.db.session import get_db
from app.models.drawer import QuotaPool
from app.models.org import User
from app.models.tenant import Tenant
from app.schemas import LoginRequest, QuotaSummary, TokenResponse, UserOut
from app.services.audit_service import record_audit
from app.services.permission_service import AuthPrincipal
from app.services.quota_service import available_pool_bytes

router = APIRouter(prefix='/auth', tags=['Auth'])


async def build_user_out(db: AsyncSession, user: User) -> UserOut:
    pool = (
        await db.execute(
            select(QuotaPool).where(
                QuotaPool.tenant_id == user.tenant_id,
                QuotaPool.owner_user_id == user.id,
                QuotaPool.pool_type == 'user_master',
                QuotaPool.status == 'active',
            )
        )
    ).scalar_one_or_none()
    quota_summary = None
    if pool:
        quota_summary = QuotaSummary(
            pool_id=pool.id,
            pool_type=pool.pool_type,
            quota_limit_bytes=pool.quota_limit_bytes,
            allocated_to_children_bytes=pool.allocated_to_children_bytes,
            used_bytes=pool.used_bytes,
            available_bytes=available_pool_bytes(pool),
        )
    return UserOut(
        id=user.id,
        tenant_id=user.tenant_id,
        username=user.username,
        email=user.email,
        display_name=user.display_name,
        department_id=user.department_id,
        global_role=user.global_role,
        status=user.status,
        created_at=user.created_at,
        master_quota=quota_summary,
        permissions=await _permissions_for(db, user),
    )


async def _permissions_for(db: AsyncSession, user: User) -> list[str]:
    from app.services.admin_rbac_service import resolve_user_permissions

    return await resolve_user_permissions(db, user)


@router.post('/login', response_model=TokenResponse)
async def login(body: LoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    slug = (body.tenant_slug or DEFAULT_TENANT_SLUG).strip().lower()
    tenant = (
        await db.execute(
            select(Tenant).where(Tenant.slug == slug).execution_options(tenant_bypass=True)
        )
    ).scalar_one_or_none()
    if tenant is None and (not body.tenant_slug):
        tenant = (
            await db.execute(
                select(Tenant)
                .where(Tenant.id == DEFAULT_TENANT_ID)
                .execution_options(tenant_bypass=True)
            )
        ).scalar_one_or_none()
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='用户名或密码错误')
    if tenant.status != 'active':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='租户已停用')
    with tenant_scope(tenant.id):
        user = (
            await db.execute(
                select(User).where(User.tenant_id == tenant.id, User.username == body.username)
            )
        ).scalar_one_or_none()
        if user is None or not verify_password(body.password, user.password_hash):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='用户名或密码错误')
        if user.status != 'active':
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='账号已禁用或离职')
        token = create_access_token(
            str(user.id),
            {'role': user.global_role, 'tid': str(tenant.id), 'tenant_slug': tenant.slug},
        )
        ip = request.client.host if request.client else ''
        await record_audit(
            db,
            action='auth.login',
            target_type='user',
            tenant_id=tenant.id,
            actor_user_id=user.id,
            target_id=user.id,
            ip_address=ip,
        )
        await db.commit()
        user_out = await build_user_out(db, user)
    return TokenResponse(access_token=token, user=user_out)


@router.get('/me', response_model=UserOut)
async def get_me(
    principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)
):
    return await build_user_out(db, principal.user)
