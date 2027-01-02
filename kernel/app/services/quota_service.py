import uuid
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.config import get_settings
from app.core.platform_limits import default_limit
from app.models.drawer import QuotaPool

DEFAULT_COLLAB_PROJECT_LIMIT_MB = default_limit('collab_project_limit_mb')
DEFAULT_COLLAB_PROJECT_LIMIT_BYTES = DEFAULT_COLLAB_PROJECT_LIMIT_MB * 1024 * 1024


def available_pool_bytes(pool: QuotaPool) -> int:
    return max(0, pool.quota_limit_bytes - pool.allocated_to_children_bytes - pool.used_bytes)


async def ensure_org_public_pool(db: AsyncSession, owner_user_id: uuid.UUID) -> QuotaPool:
    """Return the active tenant org_public pool, creating it idempotently if absent."""
    settings = get_settings()
    pool = (
        await db.execute(
            select(QuotaPool)
            .where(QuotaPool.pool_type == 'org_public', QuotaPool.status == 'active')
            .limit(1)
        )
    ).scalar_one_or_none()
    if pool is not None:
        return pool
    try:
        async with db.begin_nested():
            pool = QuotaPool(
                pool_type='org_public',
                owner_user_id=owner_user_id,
                quota_limit_bytes=settings.org_public_quota_bytes,
                allocated_to_children_bytes=0,
                used_bytes=0,
                status='active',
            )
            db.add(pool)
            await db.flush()
            return pool
    except IntegrityError:
        return (
            await db.execute(
                select(QuotaPool)
                .where(QuotaPool.pool_type == 'org_public', QuotaPool.status == 'active')
                .limit(1)
            )
        ).scalar_one()


async def create_collab_project_pool(
    db: AsyncSession, *, owner_user_id: uuid.UUID, limit_bytes: int | None = None
) -> QuotaPool:
    """Create a 0-preallocation collab project quota ledger backed by org_public."""
    effective_limit = (
        int(limit_bytes) if limit_bytes is not None else DEFAULT_COLLAB_PROJECT_LIMIT_BYTES
    )
    if effective_limit <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='单项目上限必须大于 0')
    org_pool = await ensure_org_public_pool(db, owner_user_id=owner_user_id)
    project_pool = QuotaPool(
        pool_type='collab_project',
        owner_user_id=owner_user_id,
        parent_pool_id=org_pool.id,
        quota_limit_bytes=effective_limit,
        allocated_to_children_bytes=0,
        used_bytes=0,
        status='active',
    )
    db.add(project_pool)
    await db.flush()
    return project_pool


async def provision_user_master_pool(
    db: AsyncSession, user_id: uuid.UUID, limit_bytes: int
) -> QuotaPool:
    pool = QuotaPool(
        pool_type='user_master',
        owner_user_id=user_id,
        quota_limit_bytes=limit_bytes,
        allocated_to_children_bytes=0,
        used_bytes=0,
        status='active',
    )
    db.add(pool)
    await db.flush()
    return pool


async def carve_collab_sub_pool(
    db: AsyncSession, *, owner_user_id: uuid.UUID, carve_bytes: int
) -> QuotaPool:
    """Atomically carve a collaborative sub-quota out of the owner's user_master pool."""
    if carve_bytes <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='划拨配额必须大于 0')
    stmt = (
        select(QuotaPool)
        .where(
            QuotaPool.owner_user_id == owner_user_id,
            QuotaPool.pool_type == 'user_master',
            QuotaPool.status == 'active',
        )
        .with_for_update()
    )
    master = (await db.execute(stmt)).scalar_one_or_none()
    if master is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='未找到用户主配额池')
    if available_pool_bytes(master) < carve_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f'个人可用空间不足，当前剩余 {available_pool_bytes(master)} 字节，无法划拨 {carve_bytes} 字节',
        )
    master.allocated_to_children_bytes += carve_bytes
    sub_pool = QuotaPool(
        pool_type='collab_sub',
        owner_user_id=owner_user_id,
        parent_pool_id=master.id,
        quota_limit_bytes=carve_bytes,
        allocated_to_children_bytes=0,
        used_bytes=0,
        status='active',
    )
    db.add(sub_pool)
    await db.flush()
    return sub_pool


async def resize_collab_sub_pool(
    db: AsyncSession, *, sub_pool_id: uuid.UUID, new_limit_bytes: int
) -> QuotaPool:
    """Grow or shrink a collaborative pool (personal carve or company-backed project limit)."""
    if new_limit_bytes <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='新配额必须大于 0')
    sub = (
        await db.execute(select(QuotaPool).where(QuotaPool.id == sub_pool_id).with_for_update())
    ).scalar_one_or_none()
    if sub is None or sub.pool_type not in ('collab_sub', 'collab_project') or sub.status != 'active':
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='未找到有效协同子配额池')
    if new_limit_bytes < sub.used_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail='新配额上限不能小于当前抽屉已占用空间'
        )
    if sub.pool_type == 'collab_project':
        sub.quota_limit_bytes = new_limit_bytes
        await db.flush()
        return sub
    delta = new_limit_bytes - sub.quota_limit_bytes
    if sub.parent_pool_id is not None and delta != 0:
        parent = (
            await db.execute(
                select(QuotaPool).where(QuotaPool.id == sub.parent_pool_id).with_for_update()
            )
        ).scalar_one_or_none()
        if parent is not None:
            if delta > 0 and available_pool_bytes(parent) < delta:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST, detail='主配额池剩余空间不足以扩容'
                )
            new_allocated = parent.allocated_to_children_bytes + delta
            if new_allocated < 0:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail='配额账本不一致：父池已分配额度小于应回收额度，已中止操作并请管理员核对',
                )
            parent.allocated_to_children_bytes = new_allocated
    sub.quota_limit_bytes = new_limit_bytes
    await db.flush()
    return sub


async def reclaim_collab_sub_pool(db: AsyncSession, *, sub_pool_id: uuid.UUID) -> int:
    """Reclaim a collaborative pool when dissolved (returns reclaimed personal-carve bytes)."""
    sub = (
        await db.execute(select(QuotaPool).where(QuotaPool.id == sub_pool_id).with_for_update())
    ).scalar_one_or_none()
    if sub is None or sub.status != 'active':
        return 0
    if sub.pool_type == 'collab_project':
        if sub.parent_pool_id is not None and sub.used_bytes > 0:
            parent = (
                await db.execute(
                    select(QuotaPool).where(QuotaPool.id == sub.parent_pool_id).with_for_update()
                )
            ).scalar_one_or_none()
            if parent is not None:
                parent.used_bytes = max(0, parent.used_bytes - sub.used_bytes)
        sub.used_bytes = 0
        sub.status = 'reclaimed'
        await db.flush()
        return 0
    reclaimed_bytes = sub.quota_limit_bytes
    if sub.parent_pool_id is not None:
        parent = (
            await db.execute(
                select(QuotaPool).where(QuotaPool.id == sub.parent_pool_id).with_for_update()
            )
        ).scalar_one_or_none()
        if parent is not None:
            parent.allocated_to_children_bytes = max(
                0, parent.allocated_to_children_bytes - reclaimed_bytes
            )
    sub.used_bytes = 0
    sub.status = 'reclaimed'
    await db.flush()
    return reclaimed_bytes


async def _lock_pools_ordered(
    db: AsyncSession, pool_ids: set[uuid.UUID]
) -> dict[uuid.UUID, QuotaPool]:
    if not pool_ids:
        return {}
    rows = (
        (
            await db.execute(
                select(QuotaPool)
                .where(QuotaPool.id.in_(sorted(pool_ids)))
                .order_by(QuotaPool.id)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    return {p.id: p for p in rows}


async def consume_quota(
    db: AsyncSession, *, quota_pool_id: uuid.UUID, size_bytes: int
) -> QuotaPool:
    """Row-locked atomic quota check and increment (supports 0-prealloc collab_project pools)."""
    meta = (
        await db.execute(
            select(QuotaPool.pool_type, QuotaPool.parent_pool_id).where(
                QuotaPool.id == quota_pool_id
            )
        )
    ).first()
    if meta is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='配额池不存在或已回收')
    pool_type, parent_id = meta
    lock_ids = {quota_pool_id}
    if pool_type == 'collab_project' and parent_id is not None:
        lock_ids.add(parent_id)
    by_id = await _lock_pools_ordered(db, lock_ids)
    pool = by_id.get(quota_pool_id)
    if pool is None or pool.status != 'active':
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='配额池不存在或已回收')
    if available_pool_bytes(pool) < size_bytes:
        if pool.pool_type == 'collab_project':
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f'该项目已达单项目空间上限（剩余 {available_pool_bytes(pool)} 字节，需要 {size_bytes} 字节），请联系管理员调高上限',
            )
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f'抽屉空间配额不足（剩余 {available_pool_bytes(pool)} 字节，需要 {size_bytes} 字节）',
        )
    parent = by_id.get(parent_id) if (pool.pool_type == 'collab_project' and parent_id) else None
    if parent is not None:
        if parent.status != 'active':
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='企业存储总池不可用')
        if available_pool_bytes(parent) < size_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f'企业公共存储总池空间不足（剩余 {available_pool_bytes(parent)} 字节，需要 {size_bytes} 字节）',
            )
        parent.used_bytes += size_bytes
    pool.used_bytes += size_bytes
    await db.flush()
    return pool


async def release_quota(db: AsyncSession, *, quota_pool_id: uuid.UUID, size_bytes: int) -> None:
    meta = (
        await db.execute(
            select(QuotaPool.pool_type, QuotaPool.parent_pool_id).where(
                QuotaPool.id == quota_pool_id
            )
        )
    ).first()
    if meta is None:
        return
    pool_type, parent_id = meta
    lock_ids = {quota_pool_id}
    if pool_type == 'collab_project' and parent_id is not None:
        lock_ids.add(parent_id)
    by_id = await _lock_pools_ordered(db, lock_ids)
    pool = by_id.get(quota_pool_id)
    if pool is not None:
        pool.used_bytes = max(0, pool.used_bytes - size_bytes)
        if pool.pool_type == 'collab_project' and parent_id is not None:
            parent = by_id.get(parent_id)
            if parent is not None:
                parent.used_bytes = max(0, parent.used_bytes - size_bytes)
        await db.flush()


async def transfer_quota(
    db: AsyncSession, *, source_pool_id: uuid.UUID, target_pool_id: uuid.UUID, size_bytes: int
) -> None:
    """Move occupied bytes between pools with deterministic row-lock order and full rollback safety."""
    if size_bytes < 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='文件大小无效')
    if source_pool_id == target_pool_id:
        return
    meta_rows = (
        await db.execute(
            select(QuotaPool.id, QuotaPool.pool_type, QuotaPool.parent_pool_id).where(
                QuotaPool.id.in_((source_pool_id, target_pool_id))
            )
        )
    ).all()
    lock_ids: set[uuid.UUID] = {source_pool_id, target_pool_id}
    for _pid, ptype, parent_id in meta_rows:
        if ptype == 'collab_project' and parent_id is not None:
            lock_ids.add(parent_id)
    by_id = await _lock_pools_ordered(db, lock_ids)
    source = by_id.get(source_pool_id)
    target = by_id.get(target_pool_id)
    if source is None or source.status != 'active' or target is None or target.status != 'active':
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='源或目标配额池不可用')
    if source.used_bytes < size_bytes:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail='源抽屉配额账本不足，移动已取消'
        )
    if available_pool_bytes(target) < size_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f'目标抽屉空间配额不足（剩余 {available_pool_bytes(target)} 字节，需要 {size_bytes} 字节）',
        )
    src_parent = (
        by_id.get(source.parent_pool_id)
        if source.pool_type == 'collab_project' and source.parent_pool_id
        else None
    )
    tgt_parent = (
        by_id.get(target.parent_pool_id)
        if target.pool_type == 'collab_project' and target.parent_pool_id
        else None
    )
    # Effective org_public accounting: avoid double-counting when moving within same org_public hierarchy
    if tgt_parent is not None and tgt_parent.id != source.id and (src_parent is None or src_parent.id != tgt_parent.id):
        if available_pool_bytes(tgt_parent) < size_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f'企业公共存储总池空间不足（剩余 {available_pool_bytes(tgt_parent)} 字节，需要 {size_bytes} 字节）',
            )
    if source.id != (tgt_parent.id if tgt_parent else None):
        source.used_bytes -= size_bytes
    if src_parent is not None and src_parent.id != target.id and (tgt_parent is None or tgt_parent.id != src_parent.id):
        src_parent.used_bytes = max(0, src_parent.used_bytes - size_bytes)
    if target.id != (src_parent.id if src_parent else None):
        target.used_bytes += size_bytes
    if tgt_parent is not None and tgt_parent.id != source.id and (src_parent is None or src_parent.id != tgt_parent.id):
        tgt_parent.used_bytes += size_bytes
    await db.flush()
