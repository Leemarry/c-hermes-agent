"""Business logic for massage_store: store SQL ACL, ticket state machine, AI triage, delegation & audit."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import get_business_settings
from .kernel_client import HarnessClient, KernelClient, KernelClientError
from .principal import AuthPrincipal, LocalUser

KERNEL_CLIENT = KernelClient()
HARNESS_CLIENT = HarnessClient()


def configure_clients(kernel_client: KernelClient, harness_client: HarnessClient | None = None) -> None:
    """Allow tests / hosting composition to inject HTTP clients (still no DB/module sharing)."""
    global KERNEL_CLIENT, HARNESS_CLIENT
    KERNEL_CLIENT = kernel_client
    HARNESS_CLIENT = harness_client or HARNESS_CLIENT


def _kc() -> KernelClient:
    return KERNEL_CLIENT


def _hc() -> HarnessClient:
    return HARNESS_CLIENT

from .models import (
    MassageDevice,
    MassageInspection,
    MassageRepairTicket,
    MassageStore,
    MassageTherapist,
)
from .schemas import (
    DeviceCreate,
    DeviceUpdate,
    InspectionCreate,
    StoreCreate,
    StoreUpdate,
    TherapistCreate,
    TherapistUpdate,
    TicketCreate,
)
from .templates import KIND_LABELS, get_templates

PERM_ADMIN = 'biz.massage_store.admin'
PERM_MANAGE = 'biz.massage_store.store_manage'
PERM_STAFF = 'biz.massage_store.staff'
PERM_REPAIR = 'biz.massage_store.repair'

SCOPE_READ = 'biz:massage_store:read'
SCOPE_WRITE = 'biz:massage_store:write'

STAFF_LEVEL = (PERM_STAFF, PERM_MANAGE, PERM_REPAIR, PERM_ADMIN)
MANAGE_LEVEL = (PERM_MANAGE, PERM_ADMIN)
REPAIR_LEVEL = (PERM_REPAIR, PERM_MANAGE, PERM_ADMIN)
ADMIN_LEVEL = (PERM_ADMIN,)
UNFINISHED_TICKET_STATUSES = ('open', 'assigned')


def _iso(value: datetime | date | None) -> str | None:
    return value.isoformat() if value is not None else None


async def _load_context(
    principal: AuthPrincipal,
    *,
    allowed_perms: tuple[str, ...] = (),
    scope_key: str | None = None,
    action: str = '',
    target_type: str = 'biz:massage_store',
) -> None:
    """Fetch identity + permissions + drawer ACL + optional delegation grant in one Kernel round-trip."""
    try:
        result = await _kc().context(
            principal.token,
            allowed_perms=list(allowed_perms),
            scope_key=scope_key,
            action=action,
            target_type=target_type,
        )
    except KernelClientError as exc:
        if exc.status_code in (401, 403):
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail='权限服务暂时不可用') from exc
    user = result.get('user') or {}
    principal.user = LocalUser(
        id=uuid.UUID(str(user['id'])),
        tenant_id=uuid.UUID(str(user['tenant_id'])),
        username=str(user.get('username') or ''),
        display_name=str(user.get('display_name') or ''),
        global_role=str(user.get('global_role') or 'employee'),
        status=str(user.get('status') or 'active'),
    )
    principal.tenant_id = principal.user.tenant_id
    principal.permissions = set(result.get('permissions') or [])
    principal.accessible_drawer_ids = {
        uuid.UUID(str(item)) for item in (result.get('accessible_drawer_ids') or [])
    }
    grant = result.get('grant_id')
    grant_uuid = uuid.UUID(str(grant)) if grant else None
    principal.grant_id = grant_uuid
    if scope_key is not None:
        principal.checked_scopes[scope_key] = grant_uuid
    principal.context_loaded = True


async def authorize(
    db: AsyncSession,
    principal: AuthPrincipal,
    allowed_perms: tuple[str, ...],
    *,
    scope_key: str,
    action: str,
) -> tuple[set[str], uuid.UUID | None]:
    """Enforce RBAC permission AND Web-confirmed Agent Delegation in Kernel (Fail-Closed)."""
    if not principal.context_loaded or scope_key not in principal.checked_scopes:
        await _load_context(
            principal, allowed_perms=allowed_perms, scope_key=scope_key,
            action=action, target_type='biz:massage_store',
        )
    else:
        perms = set(principal.permissions)
        if principal.user and principal.user.global_role != 'super_admin' and allowed_perms and not (set(allowed_perms) & perms):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='缺少业务服务所需的功能权限')
    return set(principal.permissions), principal.checked_scopes.get(scope_key)


async def require_any(db: AsyncSession, principal: AuthPrincipal, allowed: tuple[str, ...]) -> set[str]:
    if not principal.context_loaded:
        await _load_context(
            principal, allowed_perms=allowed, scope_key=None,
            action='biz.massage_store.permission_check', target_type='biz:massage_store',
        )
    else:
        perms = set(principal.permissions)
        if principal.user and principal.user.global_role != 'super_admin' and allowed and not (set(allowed) & perms):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='缺少业务服务所需的功能权限')
    return set(principal.permissions)


def _is_admin_scope(principal: AuthPrincipal, perms: set[str]) -> bool:
    return bool(principal.user and principal.user.global_role == 'super_admin') or PERM_ADMIN in perms


async def _accessible_drawer_ids(db: AsyncSession, principal: AuthPrincipal) -> set[uuid.UUID]:
    """Use the per-request ACL already returned by /internal/biz/context (no second Kernel call)."""
    return set(principal.accessible_drawer_ids)


async def resolve_store_scope(db: AsyncSession, principal: AuthPrincipal, perms: set[str]) -> tuple[bool, set[uuid.UUID]]:
    """Return (all_stores, visible_store_ids) derived from SQL-layer drawer ACL."""
    if _is_admin_scope(principal, perms):
        return True, set()
    drawer_ids = await _accessible_drawer_ids(db, principal)
    if not drawer_ids:
        return False, set()
    rows = await db.execute(
        select(MassageStore.id).where(MassageStore.tenant_id == principal.tenant_id, MassageStore.drawer_id.in_(drawer_ids))
    )
    return False, set(rows.scalars().all())


def _store_filter(scope: tuple[bool, set[uuid.UUID]], column):
    all_stores, store_ids = scope
    return None if all_stores else (column.in_(store_ids) if store_ids else column.in_([]))


async def _get_store_checked(db: AsyncSession, principal: AuthPrincipal, perms: set[str], store_id: uuid.UUID) -> MassageStore:
    store = await db.scalar(select(MassageStore).where(MassageStore.id == store_id, MassageStore.tenant_id == principal.tenant_id))
    if store is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='门店不存在')
    if not _is_admin_scope(principal, perms) and store.drawer_id not in await _accessible_drawer_ids(db, principal):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权访问该门店')
    return store


async def _ensure_tenant_user(db: AsyncSession, principal: AuthPrincipal, user_id: uuid.UUID, label: str) -> None:
    try:
        await _kc().validate_user(principal.token, user_id)
    except KernelClientError as exc:
        if exc.status_code == 400:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'{label}不存在或不属于当前企业') from exc
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail='身份服务暂时不可用') from exc


async def _validate_photo_assets(
    db: AsyncSession, principal: AuthPrincipal, store: MassageStore, photo_asset_ids: list[uuid.UUID],
) -> list[str]:
    unique_ids = list(dict.fromkeys(photo_asset_ids))
    if not unique_ids:
        return []
    try:
        return await _kc().validate_assets(principal.token, store.drawer_id, unique_ids)
    except KernelClientError as exc:
        if exc.status_code in (400, 401, 403, 404):
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail='资产服务暂时不可用') from exc


async def _validate_store_drawer(
    db: AsyncSession, principal: AuthPrincipal, drawer_id: uuid.UUID, *, exclude_store_id: uuid.UUID | None = None,
) -> None:
    try:
        await _kc().validate_drawer(principal.token, drawer_id)
    except KernelClientError as exc:
        if exc.status_code in (401, 403, 404):
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail='抽屉服务暂时不可用') from exc
    stmt = select(MassageStore.id).where(MassageStore.tenant_id == principal.tenant_id, MassageStore.drawer_id == drawer_id)
    if exclude_store_id is not None:
        stmt = stmt.where(MassageStore.id != exclude_store_id)
    if await db.scalar(stmt) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该抽屉已绑定其他门店')


async def audit_biz(
    db: AsyncSession,
    principal: AuthPrincipal,
    action: str,
    *,
    target_type: str,
    target_id: uuid.UUID | None = None,
    drawer_id: uuid.UUID | None = None,
    grant_id: uuid.UUID | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    await _kc().audit(
        principal.token,
        action=action, target_type=target_type, target_id=target_id,
        drawer_id=drawer_id, grant_id=grant_id, detail=detail or {},
    )


# ---------- serializers ----------

def serialize_store(s: MassageStore) -> dict[str, Any]:
    return {
        'id': str(s.id), 'name': s.name, 'address': s.address,
        'manager_user_id': str(s.manager_user_id) if s.manager_user_id else None,
        'drawer_id': str(s.drawer_id), 'status': s.status,
        'created_at': _iso(s.created_at), 'updated_at': _iso(s.updated_at),
    }


def serialize_device(d: MassageDevice, *, store_name: str | None = None) -> dict[str, Any]:
    return {
        'id': str(d.id), 'store_id': str(d.store_id), 'store_name': store_name,
        'code': d.code, 'model': d.model, 'serial_no': d.serial_no, 'status': d.status,
        'installed_at': _iso(d.installed_at), 'note': d.note,
        'created_at': _iso(d.created_at), 'updated_at': _iso(d.updated_at),
    }


def serialize_ticket(
    t: MassageRepairTicket, *, device: MassageDevice | None = None, store: MassageStore | None = None,
) -> dict[str, Any]:
    return {
        'id': str(t.id), 'device_id': str(t.device_id),
        'device_code': device.code if device else None, 'device_model': device.model if device else None,
        'store_id': str(t.store_id), 'store_name': store.name if store else None,
        'reporter_user_id': str(t.reporter_user_id),
        'assignee_user_id': str(t.assignee_user_id) if t.assignee_user_id else None,
        'title': t.title, 'description': t.description,
        'photo_asset_ids': list(t.photo_asset_ids or []), 'ai_suggestion': t.ai_suggestion,
        'status': t.status, 'resolution': t.resolution,
        'closed_at': _iso(t.closed_at), 'created_at': _iso(t.created_at), 'updated_at': _iso(t.updated_at),
    }


def serialize_inspection(i: MassageInspection, *, store_name: str | None = None) -> dict[str, Any]:
    return {
        'id': str(i.id), 'store_id': str(i.store_id), 'store_name': store_name,
        'inspector_user_id': str(i.inspector_user_id), 'kind': i.kind,
        'kind_label': KIND_LABELS.get(i.kind, i.kind),
        'items_json': list(i.items_json or []), 'photo_asset_ids': list(i.photo_asset_ids or []),
        'passed': i.passed, 'created_at': _iso(i.created_at),
    }


def serialize_therapist(t: MassageTherapist, *, store_name: str | None = None) -> dict[str, Any]:
    return {
        'id': str(t.id), 'store_id': str(t.store_id), 'store_name': store_name,
        'name': t.name, 'user_id': str(t.user_id) if t.user_id else None,
        'certificates_json': list(t.certificates_json or []), 'hired_at': _iso(t.hired_at),
        'active': t.active, 'created_at': _iso(t.created_at), 'updated_at': _iso(t.updated_at),
    }


# ---------- stores ----------

async def list_stores(db: AsyncSession, principal: AuthPrincipal, perms: set[str]) -> list[dict[str, Any]]:
    scope = await resolve_store_scope(db, principal, perms)
    stmt = select(MassageStore).where(MassageStore.tenant_id == principal.tenant_id).order_by(MassageStore.created_at.asc())
    if (cond := _store_filter(scope, MassageStore.id)) is not None:
        stmt = stmt.where(cond)
    return [serialize_store(s) for s in (await db.execute(stmt)).scalars().all()]


async def create_store(
    db: AsyncSession, principal: AuthPrincipal, payload: StoreCreate, *, grant_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='门店名称不能为空')
    if payload.manager_user_id is not None:
        await _ensure_tenant_user(db, principal, payload.manager_user_id, '店长')
    drawer_id = payload.drawer_id
    if drawer_id is not None:
        await _validate_store_drawer(db, principal, drawer_id)
    else:
        try:
            drawer_id = await _kc().provision_drawer(
                principal.token,
                name=f'{name} 门店档案',
                description='门店设备手册、巡检与报修照片归档抽屉（由门店运营模块自动创建并 1:1 绑定）。',
            )
        except KernelClientError as exc:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    store = MassageStore(
        tenant_id=principal.tenant_id, name=name, address=payload.address.strip(),
        manager_user_id=payload.manager_user_id, drawer_id=drawer_id, status=payload.status,
    )
    db.add(store)
    await db.flush()
    await audit_biz(
        db, principal, 'biz.massage_store.store_created', target_type='biz_massage_store',
        target_id=store.id, drawer_id=store.drawer_id, grant_id=grant_id,
        detail={'name': store.name, 'drawer_id': str(store.drawer_id)},
    )
    await db.commit()
    await db.refresh(store)
    return serialize_store(store)


async def update_store(
    db: AsyncSession, principal: AuthPrincipal, perms: set[str], store_id: uuid.UUID, payload: StoreUpdate,
    *, grant_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    store = await _get_store_checked(db, principal, perms, store_id)
    changes = payload.model_dump(exclude_unset=True)
    if changes.get('manager_user_id') is not None:
        await _ensure_tenant_user(db, principal, changes['manager_user_id'], '店长')
    if 'name' in changes:
        clean = str(changes['name'] or '').strip()
        if not clean:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='门店名称不能为空')
        store.name = clean
    if 'address' in changes:
        store.address = str(changes['address'] or '').strip()
    if 'manager_user_id' in changes:
        store.manager_user_id = changes['manager_user_id']
    if changes.get('status') is not None:
        store.status = changes['status']
    if changes.get('drawer_id') is not None and changes['drawer_id'] != store.drawer_id:
        await _validate_store_drawer(db, principal, changes['drawer_id'], exclude_store_id=store.id)
        store.drawer_id = changes['drawer_id']
    await db.flush()
    await audit_biz(
        db, principal, 'biz.massage_store.store_updated', target_type='biz_massage_store',
        target_id=store.id, drawer_id=store.drawer_id, grant_id=grant_id,
        detail={'fields': sorted(changes)},
    )
    await db.commit()
    await db.refresh(store)
    return serialize_store(store)


# ---------- devices ----------

async def list_devices(
    db: AsyncSession, principal: AuthPrincipal, perms: set[str],
    *, store_id: uuid.UUID | None = None, code: str | None = None,
) -> list[dict[str, Any]]:
    scope = await resolve_store_scope(db, principal, perms)
    stmt = (
        select(MassageDevice, MassageStore.name)
        .join(MassageStore, MassageStore.id == MassageDevice.store_id)
        .where(MassageDevice.tenant_id == principal.tenant_id, MassageStore.tenant_id == principal.tenant_id)
        .order_by(MassageDevice.created_at.desc())
    )
    if (cond := _store_filter(scope, MassageDevice.store_id)) is not None:
        stmt = stmt.where(cond)
    if store_id is not None:
        stmt = stmt.where(MassageDevice.store_id == store_id)
    if code:
        stmt = stmt.where(MassageDevice.code == code.strip())
    return [serialize_device(d, store_name=name) for d, name in (await db.execute(stmt)).all()]


async def create_device(
    db: AsyncSession, principal: AuthPrincipal, perms: set[str], payload: DeviceCreate,
    *, grant_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    store = await _get_store_checked(db, principal, perms, payload.store_id)
    code = payload.code.strip()
    if not code:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='设备编号不能为空')
    if await db.scalar(select(MassageDevice.id).where(MassageDevice.tenant_id == principal.tenant_id, MassageDevice.code == code)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='设备编号已存在')
    device = MassageDevice(
        tenant_id=principal.tenant_id, store_id=store.id, code=code,
        model=payload.model.strip(), serial_no=payload.serial_no.strip(),
        status=payload.status, installed_at=payload.installed_at, note=payload.note.strip(),
    )
    db.add(device)
    await db.flush()
    await audit_biz(
        db, principal, 'biz.massage_store.device_created', target_type='biz_massage_device',
        target_id=device.id, drawer_id=store.drawer_id, grant_id=grant_id,
        detail={'code': device.code, 'store_id': str(store.id)},
    )
    await db.commit()
    await db.refresh(device)
    return serialize_device(device, store_name=store.name)


async def update_device(
    db: AsyncSession, principal: AuthPrincipal, perms: set[str], device_id: uuid.UUID, payload: DeviceUpdate,
    *, grant_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    device = await db.scalar(select(MassageDevice).where(MassageDevice.id == device_id, MassageDevice.tenant_id == principal.tenant_id))
    if device is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='设备不存在')
    store = await _get_store_checked(db, principal, perms, device.store_id)
    changes = payload.model_dump(exclude_unset=True)
    if changes.get('store_id') is not None and changes['store_id'] != device.store_id:
        store = await _get_store_checked(db, principal, perms, changes['store_id'])
        device.store_id = store.id
    for field in ('model', 'serial_no', 'note'):
        if changes.get(field) is not None:
            setattr(device, field, str(changes[field]).strip())
    if changes.get('status') is not None:
        device.status = changes['status']
    if 'installed_at' in changes:
        device.installed_at = changes['installed_at']
    await db.flush()
    await audit_biz(
        db, principal, 'biz.massage_store.device_updated', target_type='biz_massage_device',
        target_id=device.id, drawer_id=store.drawer_id, grant_id=grant_id,
        detail={'fields': sorted(changes), 'status': device.status},
    )
    await db.commit()
    await db.refresh(device)
    return serialize_device(device, store_name=store.name)


async def get_device_by_code(
    db: AsyncSession, principal: AuthPrincipal, perms: set[str], code: str,
) -> dict[str, Any]:
    device = await db.scalar(select(MassageDevice).where(MassageDevice.tenant_id == principal.tenant_id, MassageDevice.code == code.strip()))
    if device is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='设备不存在')
    store = await _get_store_checked(db, principal, perms, device.store_id)
    rows = (await db.execute(
        select(MassageRepairTicket)
        .where(MassageRepairTicket.tenant_id == principal.tenant_id, MassageRepairTicket.device_id == device.id)
        .order_by(MassageRepairTicket.created_at.desc())
        .limit(5)
    )).scalars().all()
    return {
        'device': serialize_device(device, store_name=store.name),
        'store': serialize_store(store),
        'recent_tickets': [serialize_ticket(t, device=device, store=store) for t in rows],
        'scan_path': f'/biz/massage_store/devices?code={device.code}',
    }


# ---------- tickets ----------

async def _ticket_maps(
    db: AsyncSession, tenant_id: uuid.UUID, tickets: list[MassageRepairTicket],
) -> tuple[dict[uuid.UUID, MassageDevice], dict[uuid.UUID, MassageStore]]:
    device_ids = {t.device_id for t in tickets}
    store_ids = {t.store_id for t in tickets}
    devices = (
        {d.id: d for d in (await db.execute(select(MassageDevice).where(MassageDevice.tenant_id == tenant_id, MassageDevice.id.in_(device_ids)))).scalars().all()}
        if device_ids else {}
    )
    stores = (
        {s.id: s for s in (await db.execute(select(MassageStore).where(MassageStore.tenant_id == tenant_id, MassageStore.id.in_(store_ids)))).scalars().all()}
        if store_ids else {}
    )
    return devices, stores


async def _ticket_scope_filter(db: AsyncSession, principal: AuthPrincipal, perms: set[str]):
    all_stores, store_ids = await resolve_store_scope(db, principal, perms)
    if all_stores:
        return None
    conditions = []
    if store_ids:
        conditions.append(MassageRepairTicket.store_id.in_(store_ids))
    if PERM_REPAIR in perms and principal.user.global_role != 'super_admin':
        conditions.append(MassageRepairTicket.assignee_user_id == principal.user.id)
    return or_(*conditions) if len(conditions) > 1 else (conditions[0] if conditions else MassageRepairTicket.id.is_(None))


async def list_tickets(
    db: AsyncSession, principal: AuthPrincipal, perms: set[str],
    *, status_filter: str | None = None, store_id: uuid.UUID | None = None,
    device_id: uuid.UUID | None = None, limit: int = 100,
) -> list[dict[str, Any]]:
    stmt = (
        select(MassageRepairTicket)
        .where(MassageRepairTicket.tenant_id == principal.tenant_id)
        .order_by(MassageRepairTicket.created_at.desc())
        .limit(max(1, min(limit, 200)))
    )
    if (cond := await _ticket_scope_filter(db, principal, perms)) is not None:
        stmt = stmt.where(cond)
    if status_filter:
        stmt = stmt.where(MassageRepairTicket.status == status_filter)
    if store_id is not None:
        stmt = stmt.where(MassageRepairTicket.store_id == store_id)
    if device_id is not None:
        stmt = stmt.where(MassageRepairTicket.device_id == device_id)
    tickets = list((await db.execute(stmt)).scalars().all())
    devices, stores = await _ticket_maps(db, principal.tenant_id, tickets)
    return [serialize_ticket(t, device=devices.get(t.device_id), store=stores.get(t.store_id)) for t in tickets]


async def _get_ticket_checked(
    db: AsyncSession, principal: AuthPrincipal, perms: set[str], ticket_id: uuid.UUID,
) -> tuple[MassageRepairTicket, MassageStore | None]:
    ticket = await db.scalar(
        select(MassageRepairTicket).where(MassageRepairTicket.id == ticket_id, MassageRepairTicket.tenant_id == principal.tenant_id)
    )
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='工单不存在')
    store = await db.scalar(select(MassageStore).where(MassageStore.tenant_id == principal.tenant_id, MassageStore.id == ticket.store_id))
    visible = (
        _is_admin_scope(principal, perms)
        or (store is not None and store.drawer_id in await _accessible_drawer_ids(db, principal))
        or (PERM_REPAIR in perms and ticket.assignee_user_id == principal.user.id)
    )
    if not visible:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权访问该工单')
    return ticket, store


async def _ai_triage(
    db: AsyncSession, principal: AuthPrincipal, device: MassageDevice, title: str, description: str,
) -> str | None:
    """AI triage strictly within the caller's accessible drawers; never blocks ticket creation."""
    query = f"设备编号 {device.code} 型号 {device.model or '未知'} 故障：{title}。{description}".strip()[:500]
    try:
        turn = await _hc().ask(principal.token, prompt=query)
        content = str(turn.get('content') or '').strip()
        return content[:4000] if content else None
    except Exception:
        return 'AI 排查暂时不可用，已保留工单并等待维修人员处理。'


async def create_ticket_impl(
    db: AsyncSession, principal: AuthPrincipal, perms: set[str],
    *, device: MassageDevice, store: MassageStore, title: str, description: str,
    photo_asset_ids: list[uuid.UUID], grant_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    clean_title = title.strip()
    if not clean_title:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='报修标题不能为空')
    clean_photos = await _validate_photo_assets(db, principal, store, photo_asset_ids)
    ticket = MassageRepairTicket(
        tenant_id=principal.tenant_id, device_id=device.id, store_id=store.id,
        reporter_user_id=principal.user.id, title=clean_title, description=description.strip(),
        photo_asset_ids=clean_photos, status='open',
    )
    db.add(ticket)
    await db.flush()
    if device.status != 'disabled':
        device.status = 'fault'
    ticket.ai_suggestion = await _ai_triage(db, principal, device, clean_title, description.strip())
    await db.flush()
    await audit_biz(
        db, principal, 'biz.massage_store.ticket_created', target_type='biz_massage_repair_ticket',
        target_id=ticket.id, drawer_id=store.drawer_id, grant_id=grant_id,
        detail={'device_id': str(device.id), 'device_code': device.code, 'status': ticket.status, 'has_ai_suggestion': bool(ticket.ai_suggestion)},
    )
    await db.commit()
    await db.refresh(ticket)
    return serialize_ticket(ticket, device=device, store=store)


async def create_ticket(
    db: AsyncSession, principal: AuthPrincipal, perms: set[str], payload: TicketCreate,
    *, grant_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    device = await db.scalar(select(MassageDevice).where(MassageDevice.id == payload.device_id, MassageDevice.tenant_id == principal.tenant_id))
    if device is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='设备不存在')
    store = await _get_store_checked(db, principal, perms, device.store_id)
    return await create_ticket_impl(
        db, principal, perms, device=device, store=store,
        title=payload.title, description=payload.description, photo_asset_ids=payload.photo_asset_ids, grant_id=grant_id,
    )


async def _sync_device_after_repair_done(db: AsyncSession, ticket: MassageRepairTicket) -> MassageDevice | None:
    device = await db.scalar(select(MassageDevice).where(MassageDevice.id == ticket.device_id, MassageDevice.tenant_id == ticket.tenant_id))
    if device is None:
        return None
    other = await db.scalar(
        select(MassageRepairTicket.id).where(
            MassageRepairTicket.tenant_id == ticket.tenant_id,
            MassageRepairTicket.device_id == ticket.device_id,
            MassageRepairTicket.id != ticket.id,
            MassageRepairTicket.status.in_(UNFINISHED_TICKET_STATUSES),
        ).limit(1)
    )
    if other is None and device.status != 'disabled':
        device.status = 'normal'
    return device


async def assign_ticket(
    db: AsyncSession, principal: AuthPrincipal, perms: set[str], ticket_id: uuid.UUID,
    assignee_user_id: uuid.UUID | None, *, grant_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    ticket, store = await _get_ticket_checked(db, principal, perms, ticket_id)
    if ticket.status != 'open':
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='仅待接单工单可以指派')
    target_id = assignee_user_id or principal.user.id
    await _ensure_tenant_user(db, principal, target_id, '维修人员')
    ticket.status = 'assigned'
    ticket.assignee_user_id = target_id
    device = await db.scalar(select(MassageDevice).where(MassageDevice.id == ticket.device_id, MassageDevice.tenant_id == principal.tenant_id))
    if device is not None and device.status != 'disabled':
        device.status = 'repairing'
    await db.flush()
    await audit_biz(
        db, principal, 'biz.massage_store.ticket_assigned', target_type='biz_massage_repair_ticket',
        target_id=ticket.id, drawer_id=store.drawer_id if store else None, grant_id=grant_id,
        detail={'assignee_user_id': str(target_id), 'status': ticket.status},
    )
    await db.commit()
    await db.refresh(ticket)
    return serialize_ticket(ticket, device=device, store=store)


async def resolve_ticket(
    db: AsyncSession, principal: AuthPrincipal, perms: set[str], ticket_id: uuid.UUID, resolution: str,
    *, grant_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    ticket, store = await _get_ticket_checked(db, principal, perms, ticket_id)
    if ticket.status != 'assigned':
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='仅已指派维修中的工单可以提交维修结果')
    clean = resolution.strip()
    if not clean:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='维修结果不能为空')
    ticket.status = 'resolved'
    ticket.resolution = clean
    await db.flush()
    device = await _sync_device_after_repair_done(db, ticket)
    await audit_biz(
        db, principal, 'biz.massage_store.ticket_resolved', target_type='biz_massage_repair_ticket',
        target_id=ticket.id, drawer_id=store.drawer_id if store else None, grant_id=grant_id,
        detail={'status': ticket.status, 'device_status': device.status if device else None},
    )
    await db.commit()
    await db.refresh(ticket)
    return serialize_ticket(ticket, device=device, store=store)


async def close_ticket(
    db: AsyncSession, principal: AuthPrincipal, perms: set[str], ticket_id: uuid.UUID,
    *, grant_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    ticket, store = await _get_ticket_checked(db, principal, perms, ticket_id)
    if ticket.status != 'resolved':
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='仅已修复待确认的工单可以验收关闭')
    ticket.status = 'closed'
    ticket.closed_at = datetime.now(timezone.utc)
    await db.flush()
    device = await _sync_device_after_repair_done(db, ticket)
    await audit_biz(
        db, principal, 'biz.massage_store.ticket_closed', target_type='biz_massage_repair_ticket',
        target_id=ticket.id, drawer_id=store.drawer_id if store else None, grant_id=grant_id,
        detail={'status': ticket.status, 'device_status': device.status if device else None},
    )
    await db.commit()
    await db.refresh(ticket)
    return serialize_ticket(ticket, device=device, store=store)


# ---------- inspections ----------

def list_inspection_templates() -> list[dict[str, Any]]:
    return get_templates()


async def create_inspection(
    db: AsyncSession, principal: AuthPrincipal, perms: set[str], payload: InspectionCreate,
    *, grant_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    store = await _get_store_checked(db, principal, perms, payload.store_id)
    clean_photos = await _validate_photo_assets(db, principal, store, payload.photo_asset_ids)
    items = [item.model_dump() for item in payload.items]
    passed = all(item['passed'] for item in items)
    inspection = MassageInspection(
        tenant_id=principal.tenant_id, store_id=store.id, inspector_user_id=principal.user.id,
        kind=payload.kind, items_json=items, photo_asset_ids=clean_photos, passed=passed,
    )
    db.add(inspection)
    await db.flush()
    await audit_biz(
        db, principal, 'biz.massage_store.inspection_created', target_type='biz_massage_inspection',
        target_id=inspection.id, drawer_id=store.drawer_id, grant_id=grant_id,
        detail={'store_id': str(store.id), 'kind': payload.kind, 'passed': passed, 'items_count': len(items)},
    )
    if not passed and store.manager_user_id is not None:
        failed_items = [item for item in items if not item['passed']]
        try:
            await _kc().publish_event(
                principal.token,
                event_type='biz.massage_store.inspection_failed',
                summary=f'{store.name} {KIND_LABELS.get(payload.kind, payload.kind)}发现 {len(failed_items)} 项异常',
                recipient_user_ids=[store.manager_user_id], drawer_id=store.drawer_id,
                context={'store_id': str(store.id), 'inspection_id': str(inspection.id), 'failed_items': failed_items},
                allow_feishu_dm=False,
            )
        except Exception:
            pass
    await db.commit()
    await db.refresh(inspection)
    return serialize_inspection(inspection, store_name=store.name)


async def list_inspections(
    db: AsyncSession, principal: AuthPrincipal, perms: set[str],
    *, store_id: uuid.UUID | None = None, kind: str | None = None, limit: int = 100,
) -> list[dict[str, Any]]:
    scope = await resolve_store_scope(db, principal, perms)
    stmt = (
        select(MassageInspection, MassageStore.name)
        .join(MassageStore, MassageStore.id == MassageInspection.store_id)
        .where(MassageInspection.tenant_id == principal.tenant_id, MassageStore.tenant_id == principal.tenant_id)
        .order_by(MassageInspection.created_at.desc())
        .limit(max(1, min(limit, 200)))
    )
    if (cond := _store_filter(scope, MassageInspection.store_id)) is not None:
        stmt = stmt.where(cond)
    if store_id is not None:
        stmt = stmt.where(MassageInspection.store_id == store_id)
    if kind is not None:
        stmt = stmt.where(MassageInspection.kind == kind)
    return [serialize_inspection(row, store_name=name) for row, name in (await db.execute(stmt)).all()]


async def inspection_summary(
    db: AsyncSession, principal: AuthPrincipal, perms: set[str],
    *, store_id: uuid.UUID | None = None, days: int = 7,
) -> dict[str, Any]:
    days = max(1, min(days, 30))
    scope = await resolve_store_scope(db, principal, perms)
    if store_id is not None:
        await _get_store_checked(db, principal, perms, store_id)
    since = datetime.now(timezone.utc) - timedelta(days=days)
    stmt = select(MassageInspection).where(MassageInspection.tenant_id == principal.tenant_id, MassageInspection.created_at >= since)
    if (cond := _store_filter(scope, MassageInspection.store_id)) is not None:
        stmt = stmt.where(cond)
    if store_id is not None:
        stmt = stmt.where(MassageInspection.store_id == store_id)
    rows = (await db.execute(stmt.order_by(MassageInspection.created_at.desc()))).scalars().all()
    store_stmt = select(MassageStore).where(MassageStore.tenant_id == principal.tenant_id)
    if (scond := _store_filter(scope, MassageStore.id)) is not None:
        store_stmt = store_stmt.where(scond)
    if store_id is not None:
        store_stmt = store_stmt.where(MassageStore.id == store_id)
    visible_stores = (await db.execute(store_stmt)).scalars().all()
    store_map = {s.id: s for s in visible_stores}
    inspected_ids = {r.store_id for r in rows}
    passed = sum(1 for r in rows if r.passed)
    return {
        'days': days, 'total': len(rows), 'passed_count': passed, 'failed_count': len(rows) - passed,
        'pass_rate': round(passed / len(rows) * 100, 1) if rows else None,
        'failed_inspections': [
            serialize_inspection(r, store_name=store_map[r.store_id].name if r.store_id in store_map else None)
            for r in rows if not r.passed
        ][:20],
        'stores_without_inspection': [
            {'store_id': str(s.id), 'store_name': s.name} for s in visible_stores if s.id not in inspected_ids
        ],
    }


# ---------- therapists ----------

async def list_therapists(
    db: AsyncSession, principal: AuthPrincipal, perms: set[str],
    *, store_id: uuid.UUID | None = None, active: bool | None = None,
) -> list[dict[str, Any]]:
    scope = await resolve_store_scope(db, principal, perms)
    stmt = (
        select(MassageTherapist, MassageStore.name)
        .join(MassageStore, MassageStore.id == MassageTherapist.store_id)
        .where(MassageTherapist.tenant_id == principal.tenant_id, MassageStore.tenant_id == principal.tenant_id)
        .order_by(MassageTherapist.created_at.desc())
    )
    if (cond := _store_filter(scope, MassageTherapist.store_id)) is not None:
        stmt = stmt.where(cond)
    if store_id is not None:
        stmt = stmt.where(MassageTherapist.store_id == store_id)
    if active is not None:
        stmt = stmt.where(MassageTherapist.active.is_(active))
    return [serialize_therapist(t, store_name=name) for t, name in (await db.execute(stmt)).all()]


async def create_therapist(
    db: AsyncSession, principal: AuthPrincipal, perms: set[str], payload: TherapistCreate,
    *, grant_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    store = await _get_store_checked(db, principal, perms, payload.store_id)
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='姓名不能为空')
    if payload.user_id is not None:
        await _ensure_tenant_user(db, principal, payload.user_id, '关联账号')
    therapist = MassageTherapist(
        tenant_id=principal.tenant_id, store_id=store.id, name=name, user_id=payload.user_id,
        certificates_json=payload.certificates_json, hired_at=payload.hired_at, active=payload.active,
    )
    db.add(therapist)
    await db.flush()
    await audit_biz(
        db, principal, 'biz.massage_store.therapist_created', target_type='biz_massage_therapist',
        target_id=therapist.id, drawer_id=store.drawer_id, grant_id=grant_id,
        detail={'store_id': str(store.id), 'name': therapist.name},
    )
    await db.commit()
    await db.refresh(therapist)
    return serialize_therapist(therapist, store_name=store.name)


async def update_therapist(
    db: AsyncSession, principal: AuthPrincipal, perms: set[str], therapist_id: uuid.UUID, payload: TherapistUpdate,
    *, grant_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    therapist = await db.scalar(
        select(MassageTherapist).where(MassageTherapist.id == therapist_id, MassageTherapist.tenant_id == principal.tenant_id)
    )
    if therapist is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='技师档案不存在')
    store = await _get_store_checked(db, principal, perms, therapist.store_id)
    changes = payload.model_dump(exclude_unset=True)
    if changes.get('store_id') is not None and changes['store_id'] != therapist.store_id:
        store = await _get_store_checked(db, principal, perms, changes['store_id'])
        therapist.store_id = store.id
    if 'name' in changes and changes['name'] is not None:
        clean = str(changes['name']).strip()
        if not clean:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='姓名不能为空')
        therapist.name = clean
    if 'user_id' in changes:
        if changes['user_id'] is not None:
            await _ensure_tenant_user(db, principal, changes['user_id'], '关联账号')
        therapist.user_id = changes['user_id']
    if changes.get('certificates_json') is not None:
        therapist.certificates_json = changes['certificates_json']
    if 'hired_at' in changes:
        therapist.hired_at = changes['hired_at']
    if changes.get('active') is not None:
        therapist.active = changes['active']
    await db.flush()
    await audit_biz(
        db, principal, 'biz.massage_store.therapist_updated', target_type='biz_massage_therapist',
        target_id=therapist.id, drawer_id=store.drawer_id, grant_id=grant_id,
        detail={'fields': sorted(changes), 'active': therapist.active},
    )
    await db.commit()
    await db.refresh(therapist)
    return serialize_therapist(therapist, store_name=store.name)


# ---------- dashboard & tool helpers ----------

async def dashboard(db: AsyncSession, principal: AuthPrincipal, perms: set[str]) -> dict[str, Any]:
    scope = await resolve_store_scope(db, principal, perms)
    store_stmt = select(MassageStore).where(MassageStore.tenant_id == principal.tenant_id)
    if (cond := _store_filter(scope, MassageStore.id)) is not None:
        store_stmt = store_stmt.where(cond)
    stores = (await db.execute(store_stmt.order_by(MassageStore.created_at.asc()))).scalars().all()
    store_ids = [s.id for s in stores]
    now = datetime.now(timezone.utc)

    devices = (await db.execute(select(MassageDevice).where(MassageDevice.tenant_id == principal.tenant_id, MassageDevice.store_id.in_(store_ids)))).scalars().all() if store_ids else []
    tickets = (await db.execute(select(MassageRepairTicket).where(MassageRepairTicket.tenant_id == principal.tenant_id, MassageRepairTicket.store_id.in_(store_ids)))).scalars().all() if store_ids else []
    inspections = (await db.execute(select(MassageInspection).where(MassageInspection.tenant_id == principal.tenant_id, MassageInspection.store_id.in_(store_ids)))).scalars().all() if store_ids else []

    device_map = {d.id: d for d in devices}
    fault_device_count = sum(1 for d in devices if d.status in ('fault', 'repairing'))
    closed_hours = [(t.closed_at - t.created_at).total_seconds() / 3600.0 for t in tickets if t.status == 'closed' and t.closed_at is not None]
    model_counts: dict[str, int] = {}
    for t in tickets:
        m = (device_map[t.device_id].model if t.device_id in device_map and device_map[t.device_id].model else '未填写型号')
        model_counts[m] = model_counts.get(m, 0) + 1

    insp_7d = [i for i in inspections if i.created_at >= now - timedelta(days=7)]
    insp_30d = [i for i in inspections if i.created_at >= now - timedelta(days=30)]
    today_start = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
    done_today = {(i.store_id, i.kind) for i in inspections if i.created_at >= today_start and i.kind in ('open', 'close')}

    return {
        'store_count': len(stores),
        'device_total': len(devices),
        'fault_device_count': fault_device_count,
        'fault_rate': round(fault_device_count / len(devices) * 100, 1) if devices else 0.0,
        'top_fault_models': [{'model': m, 'ticket_count': c} for m, c in sorted(model_counts.items(), key=lambda x: (-x[1], x[0]))[:5]],
        'open_ticket_count': sum(1 for t in tickets if t.status != 'closed'),
        'avg_repair_hours': round(sum(closed_hours) / len(closed_hours), 1) if closed_hours else None,
        'inspection_pass_rate_7d': round(sum(1 for i in insp_7d if i.passed) / len(insp_7d) * 100, 1) if insp_7d else None,
        'inspection_pass_rate_30d': round(sum(1 for i in insp_30d if i.passed) / len(insp_30d) * 100, 1) if insp_30d else None,
        'inspection_total_7d': len(insp_7d),
        'inspection_total_30d': len(insp_30d),
        'missed_today': [
            {'store_id': str(s.id), 'store_name': s.name, 'missing_kinds': missing}
            for s in stores
            if (missing := [k for k in ('open', 'close') if (s.id, k) not in done_today])
        ],
        'generated_at': now.isoformat(),
    }


async def tool_device_lookup(
    db: AsyncSession, principal: AuthPrincipal, perms: set[str], *, code: str | None, store_id: uuid.UUID | None,
) -> dict[str, Any]:
    devices = (await list_devices(db, principal, perms, store_id=store_id, code=code))[:20]
    device_ids = [uuid.UUID(d['id']) for d in devices]
    by_device: dict[str, list[dict[str, Any]]] = {d['id']: [] for d in devices}
    if device_ids:
        rows = (await db.execute(
            select(MassageRepairTicket)
            .where(MassageRepairTicket.tenant_id == principal.tenant_id, MassageRepairTicket.device_id.in_(device_ids))
            .order_by(MassageRepairTicket.created_at.desc())
            .limit(200)
        )).scalars().all()
        dev_map, store_map = await _ticket_maps(db, principal.tenant_id, list(rows))
        for t in rows:
            bucket = by_device.get(str(t.device_id))
            if bucket is not None and len(bucket) < 5:
                bucket.append(serialize_ticket(t, device=dev_map.get(t.device_id), store=store_map.get(t.store_id)))
    results = [{**d, 'recent_tickets': by_device[d['id']]} for d in devices]
    return {'devices': results, 'count': len(results)}


async def tool_inspection_summary(
    db: AsyncSession, principal: AuthPrincipal, perms: set[str], *, store_id: uuid.UUID | None, days: int,
) -> dict[str, Any]:
    return await inspection_summary(db, principal, perms, store_id=store_id, days=days)
