"""FastAPI routes for the massage_store module (mounted under /api/v1/biz/massage_store)."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from .deps import get_current_principal
from .db import get_db
from .principal import AuthPrincipal

from . import service
from .schemas import (
    DeviceCreate,
    DeviceUpdate,
    InspectionCreate,
    StoreCreate,
    StoreUpdate,
    TherapistCreate,
    TherapistUpdate,
    TicketAssign,
    TicketCreate,
    TicketResolve,
)

router = APIRouter()


@router.get('/stores')
async def list_stores(principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    perms, _ = await service.authorize(db, principal, service.STAFF_LEVEL, scope_key=service.SCOPE_READ, action='biz.massage_store.store_list')
    return await service.list_stores(db, principal, perms)


@router.post('/stores', status_code=status.HTTP_201_CREATED)
async def create_store(body: StoreCreate, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    _, grant_id = await service.authorize(db, principal, service.ADMIN_LEVEL, scope_key=service.SCOPE_WRITE, action='biz.massage_store.store_create')
    return await service.create_store(db, principal, body, grant_id=grant_id)


@router.patch('/stores/{store_id}')
async def update_store(store_id: uuid.UUID, body: StoreUpdate, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    perms, grant_id = await service.authorize(db, principal, service.ADMIN_LEVEL, scope_key=service.SCOPE_WRITE, action='biz.massage_store.store_update')
    return await service.update_store(db, principal, perms, store_id, body, grant_id=grant_id)


@router.get('/devices')
async def list_devices(store_id: uuid.UUID | None = None, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    perms, _ = await service.authorize(db, principal, service.STAFF_LEVEL, scope_key=service.SCOPE_READ, action='biz.massage_store.device_list')
    return await service.list_devices(db, principal, perms, store_id=store_id)


@router.get('/devices/by-code/{code}')
async def get_device_by_code(code: str, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    perms, _ = await service.authorize(db, principal, service.STAFF_LEVEL, scope_key=service.SCOPE_READ, action='biz.massage_store.device_lookup')
    return await service.get_device_by_code(db, principal, perms, code)


@router.post('/devices', status_code=status.HTTP_201_CREATED)
async def create_device(body: DeviceCreate, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    perms, grant_id = await service.authorize(db, principal, service.MANAGE_LEVEL, scope_key=service.SCOPE_WRITE, action='biz.massage_store.device_create')
    return await service.create_device(db, principal, perms, body, grant_id=grant_id)


@router.patch('/devices/{device_id}')
async def update_device(device_id: uuid.UUID, body: DeviceUpdate, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    perms, grant_id = await service.authorize(db, principal, service.MANAGE_LEVEL, scope_key=service.SCOPE_WRITE, action='biz.massage_store.device_update')
    return await service.update_device(db, principal, perms, device_id, body, grant_id=grant_id)


@router.get('/tickets')
async def list_tickets(
    status_filter: str | None = Query(default=None, alias='status'),
    store_id: uuid.UUID | None = None,
    device_id: uuid.UUID | None = None,
    limit: int = Query(default=100, ge=1, le=200),
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    perms, _ = await service.authorize(db, principal, service.STAFF_LEVEL, scope_key=service.SCOPE_READ, action='biz.massage_store.ticket_list')
    return await service.list_tickets(db, principal, perms, status_filter=status_filter, store_id=store_id, device_id=device_id, limit=limit)


@router.post('/tickets', status_code=status.HTTP_201_CREATED)
async def create_ticket(body: TicketCreate, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    perms, grant_id = await service.authorize(db, principal, service.STAFF_LEVEL, scope_key=service.SCOPE_WRITE, action='biz.massage_store.ticket_create')
    return await service.create_ticket(db, principal, perms, body, grant_id=grant_id)


@router.post('/tickets/{ticket_id}/assign')
async def assign_ticket(ticket_id: uuid.UUID, body: TicketAssign | None = None, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    perms, grant_id = await service.authorize(db, principal, service.REPAIR_LEVEL, scope_key=service.SCOPE_WRITE, action='biz.massage_store.ticket_assign')
    return await service.assign_ticket(db, principal, perms, ticket_id, body.assignee_user_id if body else None, grant_id=grant_id)


@router.post('/tickets/{ticket_id}/resolve')
async def resolve_ticket(ticket_id: uuid.UUID, body: TicketResolve, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    perms, grant_id = await service.authorize(db, principal, service.REPAIR_LEVEL, scope_key=service.SCOPE_WRITE, action='biz.massage_store.ticket_resolve')
    return await service.resolve_ticket(db, principal, perms, ticket_id, body.resolution, grant_id=grant_id)


@router.post('/tickets/{ticket_id}/close')
async def close_ticket(ticket_id: uuid.UUID, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    perms, grant_id = await service.authorize(db, principal, service.MANAGE_LEVEL, scope_key=service.SCOPE_WRITE, action='biz.massage_store.ticket_close')
    return await service.close_ticket(db, principal, perms, ticket_id, grant_id=grant_id)


@router.get('/inspections/templates')
async def list_inspection_templates(principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    await service.authorize(db, principal, service.STAFF_LEVEL, scope_key=service.SCOPE_READ, action='biz.massage_store.inspection_templates')
    return {'templates': service.list_inspection_templates()}


@router.get('/inspections')
async def list_inspections(
    store_id: uuid.UUID | None = None,
    kind: str | None = None,
    limit: int = Query(default=100, ge=1, le=200),
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    perms, _ = await service.authorize(db, principal, service.STAFF_LEVEL, scope_key=service.SCOPE_READ, action='biz.massage_store.inspection_list')
    return await service.list_inspections(db, principal, perms, store_id=store_id, kind=kind, limit=limit)


@router.post('/inspections', status_code=status.HTTP_201_CREATED)
async def create_inspection(body: InspectionCreate, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    perms, grant_id = await service.authorize(db, principal, service.STAFF_LEVEL, scope_key=service.SCOPE_WRITE, action='biz.massage_store.inspection_create')
    return await service.create_inspection(db, principal, perms, body, grant_id=grant_id)


@router.get('/therapists')
async def list_therapists(store_id: uuid.UUID | None = None, active: bool | None = None, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    perms, _ = await service.authorize(db, principal, service.MANAGE_LEVEL, scope_key=service.SCOPE_READ, action='biz.massage_store.therapist_list')
    return await service.list_therapists(db, principal, perms, store_id=store_id, active=active)


@router.post('/therapists', status_code=status.HTTP_201_CREATED)
async def create_therapist(body: TherapistCreate, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    perms, grant_id = await service.authorize(db, principal, service.MANAGE_LEVEL, scope_key=service.SCOPE_WRITE, action='biz.massage_store.therapist_create')
    return await service.create_therapist(db, principal, perms, body, grant_id=grant_id)


@router.patch('/therapists/{therapist_id}')
async def update_therapist(therapist_id: uuid.UUID, body: TherapistUpdate, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    perms, grant_id = await service.authorize(db, principal, service.MANAGE_LEVEL, scope_key=service.SCOPE_WRITE, action='biz.massage_store.therapist_update')
    return await service.update_therapist(db, principal, perms, therapist_id, body, grant_id=grant_id)


@router.get('/dashboard')
async def get_dashboard(principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    perms, _ = await service.authorize(db, principal, service.MANAGE_LEVEL, scope_key=service.SCOPE_READ, action='biz.massage_store.dashboard')
    return await service.dashboard(db, principal, perms)
