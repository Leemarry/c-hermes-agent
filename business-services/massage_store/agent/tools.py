"""按摩门店企业 Agent：4 个 MCP 工具定义与处理函数。"""
from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.contract import BizMcpToolSpec

from api import service
from api.models import MassageDevice


class DeviceLookupArgs(BaseModel):
    model_config = ConfigDict(extra='forbid')
    code: str | None = Field(default=None, max_length=64)
    store_id: uuid.UUID | None = None


class TicketListArgs(BaseModel):
    model_config = ConfigDict(extra='forbid')
    status: Literal['open', 'assigned', 'resolved', 'closed'] | None = None
    store_id: uuid.UUID | None = None
    device_id: uuid.UUID | None = None
    limit: int = Field(default=20, ge=1, le=50)


class TicketCreateArgs(BaseModel):
    model_config = ConfigDict(extra='forbid')
    device_id: uuid.UUID | None = None
    code: str | None = Field(default=None, max_length=64)
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default='', max_length=4000)
    photo_asset_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)

    @model_validator(mode='after')
    def _require_device_ref(self):
        if self.device_id is None and not (self.code and self.code.strip()):
            raise ValueError('必须提供设备 ID 或设备编号')
        return self


class InspectionSummaryArgs(BaseModel):
    model_config = ConfigDict(extra='forbid')
    store_id: uuid.UUID | None = None
    days: int = Field(default=7, ge=1, le=30)


def _validate(model_cls, args: dict[str, Any] | None):
    try:
        return model_cls.model_validate(args or {})
    except ValidationError as exc:
        first = exc.errors()[0] if exc.errors() else {}
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f'无效的工具参数：{first.get("msg", "参数校验失败")}',
        ) from None


async def massage_device_lookup(args: dict[str, Any], principal, db: AsyncSession) -> dict[str, Any]:
    parsed = _validate(DeviceLookupArgs, args)
    perms = await service.require_any(db, principal, service.STAFF_LEVEL)
    return await service.tool_device_lookup(db, principal, perms, code=parsed.code, store_id=parsed.store_id)


async def massage_ticket_list(args: dict[str, Any], principal, db: AsyncSession) -> dict[str, Any]:
    parsed = _validate(TicketListArgs, args)
    perms = await service.require_any(db, principal, service.STAFF_LEVEL)
    tickets = await service.list_tickets(
        db, principal, perms,
        status_filter=parsed.status, store_id=parsed.store_id, device_id=parsed.device_id, limit=parsed.limit,
    )
    return {'tickets': tickets, 'count': len(tickets)}


async def massage_ticket_create(args: dict[str, Any], principal, db: AsyncSession) -> dict[str, Any]:
    parsed = _validate(TicketCreateArgs, args)
    perms, grant_id = await service.authorize(
        db, principal, service.STAFF_LEVEL, scope_key=service.SCOPE_WRITE, action='biz.massage_store.ticket_create',
    )
    if parsed.device_id is not None:
        device = await db.scalar(
            select(MassageDevice).where(
                MassageDevice.id == parsed.device_id, MassageDevice.tenant_id == principal.tenant_id,
            )
        )
    else:
        device = await db.scalar(
            select(MassageDevice).where(
                MassageDevice.code == str(parsed.code).strip(), MassageDevice.tenant_id == principal.tenant_id,
            )
        )
    if device is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='设备不存在或无权访问')
    store = await service._get_store_checked(db, principal, perms, device.store_id)
    ticket = await service.create_ticket_impl(
        db, principal, perms,
        device=device,
        store=store,
        title=parsed.title,
        description=parsed.description,
        photo_asset_ids=parsed.photo_asset_ids,
        grant_id=grant_id,
    )
    return {'ticket': ticket, 'status': ticket['status'], 'ai_suggestion': ticket['ai_suggestion']}


async def massage_inspection_summary(args: dict[str, Any], principal, db: AsyncSession) -> dict[str, Any]:
    parsed = _validate(InspectionSummaryArgs, args)
    perms = await service.require_any(db, principal, service.STAFF_LEVEL)
    return await service.tool_inspection_summary(db, principal, perms, store_id=parsed.store_id, days=parsed.days)


TOOL_SPECS: tuple[BizMcpToolSpec, ...] = (
    BizMcpToolSpec(
        name='massage_device_lookup',
        description='按设备编号/门店查询权限内的按摩机器人设备状态、型号与最近维修记录。',
        input_schema={
            'type': 'object',
            'properties': {
                'code': {'type': 'string', 'maxLength': 64, 'description': '设备唯一编号'},
                'store_id': {'type': 'string', 'format': 'uuid', 'description': '门店 ID'},
            },
            'additionalProperties': False,
        },
        required_scopes=('biz:massage_store:read',),
        required_permission=None,
        handler=massage_device_lookup,
    ),
    BizMcpToolSpec(
        name='massage_ticket_list',
        description='查询当前权限内待处理或历史报修工单（可按状态、门店、设备筛选）。',
        input_schema={
            'type': 'object',
            'properties': {
                'status': {'type': 'string', 'enum': ['open', 'assigned', 'resolved', 'closed']},
                'store_id': {'type': 'string', 'format': 'uuid'},
                'device_id': {'type': 'string', 'format': 'uuid'},
                'limit': {'type': 'integer', 'minimum': 1, 'maximum': 50, 'default': 20},
            },
            'additionalProperties': False,
        },
        required_scopes=('biz:massage_store:read',),
        required_permission=None,
        handler=massage_ticket_list,
    ),
    BizMcpToolSpec(
        name='massage_ticket_create',
        description='代员工提交报修工单（按设备 ID 或编号），自动触发权限内知识库 AI 排查并记录双署名审计。',
        input_schema={
            'type': 'object',
            'properties': {
                'device_id': {'type': 'string', 'format': 'uuid'},
                'code': {'type': 'string', 'maxLength': 64, 'description': '设备唯一编号'},
                'title': {'type': 'string', 'minLength': 1, 'maxLength': 200, 'description': '故障标题'},
                'description': {'type': 'string', 'maxLength': 4000, 'description': '故障现象描述'},
                'photo_asset_ids': {'type': 'array', 'items': {'type': 'string', 'format': 'uuid'}, 'maxItems': 20},
            },
            'required': ['title'],
            'additionalProperties': False,
        },
        required_scopes=('biz:massage_store:write',),
        required_permission=None,
        handler=massage_ticket_create,
    ),
    BizMcpToolSpec(
        name='massage_inspection_summary',
        description='查询今日或近 N 天（默认 7 天）权限内门店巡检完成情况、合格率与异常摘要。',
        input_schema={
            'type': 'object',
            'properties': {
                'store_id': {'type': 'string', 'format': 'uuid'},
                'days': {'type': 'integer', 'minimum': 1, 'maximum': 30, 'default': 7},
            },
            'additionalProperties': False,
        },
        required_scopes=('biz:massage_store:read',),
        required_permission=None,
        handler=massage_inspection_summary,
    ),
)
