"""Web workbench capabilities and tenant administration."""

from datetime import timedelta
from sqlalchemy import func
from app.models.steward import ChannelDeliveryLog, StewardMount
from typing import Annotated
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import require_web_session, require_super_admin
from app.services.assistant_jobs import plugin_features
from app.api.routes.mcp import get_mcp_tools
from app.biz_registry.loader import refresh_registry_from_db, visible_biz_modules_for_user
from app.core.config import get_settings
from app.db.session import get_db
from app.models.tenant import Tenant
from app.models.wiki_and_ai import AiModelProvider
from app.services.admin_rbac_service import resolve_user_permissions
from app.services.permission_service import AuthPrincipal

router = APIRouter(prefix='/system', tags=['System Capabilities'])
DB = Annotated[AsyncSession, Depends(get_db)]
Web = Annotated[AuthPrincipal, Depends(require_web_session)]


class SystemOverviewOut(BaseModel):
    configured_models: int
    enabled_hermes: int
    sent_24h: int
    failed_24h: int


@router.get('/overview', response_model=SystemOverviewOut)
async def overview(db: DB, principal: Web) -> SystemOverviewOut:
    require_super_admin(principal)
    tenant_id = principal.tenant_id
    models = (
        select(func.count())
        .select_from(AiModelProvider)
        .where(AiModelProvider.tenant_id == tenant_id)
    )
    mounts = (
        select(func.count())
        .select_from(StewardMount)
        .where(
            StewardMount.tenant_id == tenant_id,
            StewardMount.status == 'active',
            StewardMount.deleted_at.is_(None),
            StewardMount.runtime_type.in_(('hermes', 'self_runtime')),
        )
    )
    statement = select(
        models.scalar_subquery().label('configured_models'),
        mounts.scalar_subquery().label('enabled_hermes'),
        func.count().filter(ChannelDeliveryLog.status == 'sent').label('sent_24h'),
        func.count().filter(ChannelDeliveryLog.status == 'failed').label('failed_24h'),
    ).where(
        ChannelDeliveryLog.tenant_id == tenant_id,
        ChannelDeliveryLog.created_at.between(func.now() - timedelta(hours=24), func.now()),
    )
    return SystemOverviewOut(**(await db.execute(statement)).mappings().one())


class BizMenuItemOut(BaseModel):
    model_config = ConfigDict(extra='forbid')
    key: str
    label: str
    icon: str
    permission: str


class BizModuleCapOut(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    name: str
    version: str
    menu: list[BizMenuItemOut]
    api_base_url: str = ''
    web_entry_url: str = ''


class SystemCapabilitiesOut(BaseModel):
    model_config = ConfigDict(extra='forbid', from_attributes=True)
    feishu_oauth_enabled: bool
    feishu_bot_qr_enabled: bool
    channel_runtime_enabled: bool
    has_default_text_model: bool
    has_default_vision_model: bool
    has_default_embedding_model: bool
    demo_accounts_enabled: bool
    tenant_name: str
    assistant_features: dict[str, bool]
    biz_modules: list[BizModuleCapOut] = []


def _feishu_oauth_enabled() -> bool:
    settings = get_settings()
    return bool(
        all(
            (
                value.strip()
                for value in (
                    settings.feishu_oauth_app_id,
                    settings.feishu_oauth_app_secret,
                    settings.feishu_oauth_redirect_uri,
                )
            )
        )
        and settings.feishu_oauth_api_base.startswith('https://')
    )


async def _model_slots(db: AsyncSession, tenant_id) -> set[str]:
    rows = (
        await db.execute(
            select(AiModelProvider.capability_slot, AiModelProvider.supports_vision).where(
                AiModelProvider.tenant_id == tenant_id
            )
        )
    ).all()
    slots: set[str] = set()
    for slot, supports_vision in rows:
        slots.add(slot)
        if slot == 'text_llm' and supports_vision:
            slots.add('vision_text_llm')
    return slots


@router.get('/capabilities', response_model=SystemCapabilitiesOut)
async def capabilities(db: DB, principal: Web) -> SystemCapabilitiesOut:
    settings = get_settings()
    tenant = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id))
    tenant_name = tenant.name if tenant is not None else ''
    slots = await _model_slots(db, principal.tenant_id)
    tools = {item['name'] for item in get_mcp_tools()}
    user_perms = set(await resolve_user_permissions(db, principal.user))
    await refresh_registry_from_db(db)
    biz_modules = visible_biz_modules_for_user(
        tenant, user_perms, is_super_admin=principal.user.global_role == 'super_admin'
    )
    return SystemCapabilitiesOut(
        assistant_features=await plugin_features(tools),
        biz_modules=biz_modules,
        feishu_oauth_enabled=_feishu_oauth_enabled(),
        feishu_bot_qr_enabled=bool(settings.enable_channel_runtime)
        and len(settings.effective_hermes_key) >= 32,
        channel_runtime_enabled=bool(settings.enable_channel_runtime),
        has_default_text_model='text_llm' in slots,
        has_default_vision_model='vision_vlm' in slots or 'vision_text_llm' in slots,
        has_default_embedding_model='embedding' in slots,
        demo_accounts_enabled=bool(settings.bootstrap_seed_demo_users),
        tenant_name=tenant_name,
    )
