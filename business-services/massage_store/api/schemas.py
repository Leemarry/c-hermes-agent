"""Pydantic request/response schemas for the massage_store business module."""
from __future__ import annotations

import uuid
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

StoreStatus = Literal['active', 'inactive']
DeviceStatus = Literal['normal', 'fault', 'repairing', 'disabled']
TicketStatus = Literal['open', 'assigned', 'resolved', 'closed']
InspectionKind = Literal['open', 'close', 'hygiene', 'device']


class StoreCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=160)
    address: str = Field(default='', max_length=2000)
    manager_user_id: uuid.UUID | None = None
    drawer_id: uuid.UUID | None = None
    status: StoreStatus = 'active'


class StoreUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str | None = Field(default=None, min_length=1, max_length=160)
    address: str | None = Field(default=None, max_length=2000)
    manager_user_id: uuid.UUID | None = None
    drawer_id: uuid.UUID | None = None
    status: StoreStatus | None = None


class DeviceCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    store_id: uuid.UUID
    code: str = Field(min_length=1, max_length=64)
    model: str = Field(default='', max_length=120)
    serial_no: str = Field(default='', max_length=120)
    status: DeviceStatus = 'normal'
    installed_at: date | None = None
    note: str = Field(default='', max_length=4000)


class DeviceUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    store_id: uuid.UUID | None = None
    model: str | None = Field(default=None, max_length=120)
    serial_no: str | None = Field(default=None, max_length=120)
    status: DeviceStatus | None = None
    installed_at: date | None = None
    note: str | None = Field(default=None, max_length=4000)


class TicketCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    device_id: uuid.UUID
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default='', max_length=4000)
    photo_asset_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)


class TicketAssign(BaseModel):
    model_config = ConfigDict(extra='forbid')
    assignee_user_id: uuid.UUID | None = None


class TicketResolve(BaseModel):
    model_config = ConfigDict(extra='forbid')
    resolution: str = Field(min_length=1, max_length=4000)


class InspectionItemIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    key: str = Field(min_length=1, max_length=64)
    passed: bool
    note: str = Field(default='', max_length=500)


class InspectionCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    store_id: uuid.UUID
    kind: InspectionKind
    items: list[InspectionItemIn] = Field(min_length=1, max_length=32)
    photo_asset_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)


class TherapistCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    store_id: uuid.UUID
    name: str = Field(min_length=1, max_length=120)
    user_id: uuid.UUID | None = None
    certificates_json: list[dict[str, Any]] = Field(default_factory=list, max_length=30)
    hired_at: date | None = None
    active: bool = True


class TherapistUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    store_id: uuid.UUID | None = None
    name: str | None = Field(default=None, min_length=1, max_length=120)
    user_id: uuid.UUID | None = None
    certificates_json: list[dict[str, Any]] | None = Field(default=None, max_length=30)
    hired_at: date | None = None
    active: bool | None = None
