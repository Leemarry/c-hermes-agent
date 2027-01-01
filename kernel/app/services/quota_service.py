import uuid
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.drawer import QuotaPool


def available_pool_bytes(pool: QuotaPool) -> int:
    return max(0, pool.quota_limit_bytes - pool.allocated_to_children_bytes - pool.used_bytes)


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
    """Grow or shrink a carved collaborative pool while returning/consuming parent capacity."""
    if new_limit_bytes <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='新配额必须大于 0')
    sub = (
        await db.execute(select(QuotaPool).where(QuotaPool.id == sub_pool_id).with_for_update())
    ).scalar_one_or_none()
    if sub is None or sub.pool_type != 'collab_sub' or sub.status != 'active':
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='未找到有效协同子配额池')
    if new_limit_bytes < sub.used_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail='新配额上限不能小于当前抽屉已占用空间'
        )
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
    """Reclaim a collaborative sub-pool back into its owner's master pool when dissolved."""
    sub = (
        await db.execute(select(QuotaPool).where(QuotaPool.id == sub_pool_id).with_for_update())
    ).scalar_one_or_none()
    if sub is None or sub.status != 'active':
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


async def consume_quota(
    db: AsyncSession, *, quota_pool_id: uuid.UUID, size_bytes: int
) -> QuotaPool:
    """Row-locked atomic quota check and increment to prevent concurrent overdraft."""
    pool = (
        await db.execute(select(QuotaPool).where(QuotaPool.id == quota_pool_id).with_for_update())
    ).scalar_one_or_none()
    if pool is None or pool.status != 'active':
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='配额池不存在或已回收')
    if available_pool_bytes(pool) < size_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f'抽屉空间配额不足（剩余 {available_pool_bytes(pool)} 字节，需要 {size_bytes} 字节）',
        )
    pool.used_bytes += size_bytes
    await db.flush()
    return pool


async def release_quota(db: AsyncSession, *, quota_pool_id: uuid.UUID, size_bytes: int) -> None:
    pool = (
        await db.execute(select(QuotaPool).where(QuotaPool.id == quota_pool_id).with_for_update())
    ).scalar_one_or_none()
    if pool is not None:
        pool.used_bytes = max(0, pool.used_bytes - size_bytes)
        await db.flush()


async def transfer_quota(
    db: AsyncSession, *, source_pool_id: uuid.UUID, target_pool_id: uuid.UUID, size_bytes: int
) -> None:
    """Move occupied bytes between pools with deterministic row-lock order and full rollback safety."""
    if size_bytes < 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='文件大小无效')
    if source_pool_id == target_pool_id:
        return
    pools = (
        (
            await db.execute(
                select(QuotaPool)
                .where(QuotaPool.id.in_((source_pool_id, target_pool_id)))
                .order_by(QuotaPool.id)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    by_id = {pool.id: pool for pool in pools}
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
    source.used_bytes -= size_bytes
    target.used_bytes += size_bytes
    await db.flush()
