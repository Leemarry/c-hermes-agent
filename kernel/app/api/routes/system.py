"""Web workbench capabilities and tenant administration."""

from datetime import timedelta
from sqlalchemy import func
from app.models.steward import ChannelDeliveryLog, StewardMount
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import require_web_session, require_super_admin_web
from app.services.channel_schedule_bridge import plugin_features
from app.api.routes.mcp import get_mcp_tools
from app.biz_registry.loader import refresh_registry_from_db, visible_biz_modules_for_user
from app.core.config import get_settings
from app.core.platform_limits import (
    build_platform_limits_view,
    load_feature_catalog_doc,
    resolve_tenant_limits,
    validate_and_merge_tenant_limits,
)
from app.db.session import get_db
from app.models.tenant import Tenant
from app.models.wiki_and_ai import AiModelProvider
from app.services.admin_rbac_service import resolve_user_permissions
from app.services.audit_service import record_audit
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
    require_super_admin_web(principal)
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
    feishu_bot_qr_enabled: bool
    channel_runtime_enabled: bool
    has_default_text_model: bool
    has_default_vision_model: bool
    has_default_embedding_model: bool
    demo_accounts_enabled: bool
    tenant_name: str
    assistant_features: dict[str, bool]
    biz_modules: list[BizModuleCapOut] = []
    limits: dict[str, int] = {}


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
        feishu_bot_qr_enabled=bool(settings.enable_channel_runtime)
        and len(settings.internal_service_token) >= 32,
        channel_runtime_enabled=bool(settings.enable_channel_runtime),
        has_default_text_model='text_llm' in slots,
        has_default_vision_model='vision_vlm' in slots or 'vision_text_llm' in slots,
        has_default_embedding_model='embedding' in slots,
        demo_accounts_enabled=bool(settings.bootstrap_seed_demo_users),
        tenant_name=tenant_name,
        limits=resolve_tenant_limits(tenant.settings_json if tenant is not None else None),
    )


class PlatformLimitItemOut(BaseModel):
    model_config = ConfigDict(extra='forbid')
    key: str
    label: str
    category: str
    unit: str
    value: int
    default: int
    min: int
    max: int
    tenant_configurable: bool
    source: str
    description: str


class PlatformLimitsResponse(BaseModel):
    model_config = ConfigDict(extra='forbid')
    items: list[PlatformLimitItemOut]
    limits: dict[str, int]


class PlatformLimitsUpdateIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    updates: dict[str, int | None]


async def _require_limits_admin(db: AsyncSession, principal: AuthPrincipal) -> None:
    if principal.user.global_role == 'super_admin':
        return
    perms = set(await resolve_user_permissions(db, principal.user))
    if 'admin.org.manage' not in perms:
        raise HTTPException(status_code=403, detail='仅总监管或拥有组织配置权限的管理员可调整系统参数')


@router.get('/platform-limits', response_model=PlatformLimitsResponse)
async def get_platform_limits(db: DB, principal: Web) -> PlatformLimitsResponse:
    tenant = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id))
    settings_json = tenant.settings_json if tenant is not None else {}
    return PlatformLimitsResponse(
        items=[PlatformLimitItemOut(**row) for row in build_platform_limits_view(settings_json)],
        limits=resolve_tenant_limits(settings_json),
    )


@router.put('/platform-limits', response_model=PlatformLimitsResponse)
async def update_platform_limits(
    body: PlatformLimitsUpdateIn, db: DB, principal: Web
) -> PlatformLimitsResponse:
    await _require_limits_admin(db, principal)
    tenant = await db.scalar(
        select(Tenant)
        .where(Tenant.id == principal.tenant_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if tenant is None:
        raise HTTPException(status_code=404, detail='租户不存在')
    next_settings, changed = validate_and_merge_tenant_limits(tenant.settings_json, body.updates)
    tenant.settings_json = next_settings
    await record_audit(
        db,
        action='admin.platform_limits.update',
        target_type='tenant',
        target_id=tenant.id,
        tenant_id=tenant.id,
        actor_user_id=principal.user.id,
        detail_json={'changed': changed},
        ip_address=principal.ip_address,
    )
    await db.commit()
    return PlatformLimitsResponse(
        items=[PlatformLimitItemOut(**row) for row in build_platform_limits_view(tenant.settings_json)],
        limits=resolve_tenant_limits(tenant.settings_json),
    )


class FeatureCatalogItemOut(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    category: str
    name: str
    summary: str
    layer: str
    ui_entry: str
    status: str
    keywords: list[str]
    related_limits: list[str]
    backend_routes: list[str]
    test_locks: list[str]


class FeatureCatalogOut(BaseModel):
    model_config = ConfigDict(extra='forbid')
    schema_version: int
    total: int
    matched: int
    categories: list[str]
    items: list[FeatureCatalogItemOut]


@router.get('/feature-catalog', response_model=FeatureCatalogOut)
async def feature_catalog(
    principal: Web,
    q: str = Query(default='', max_length=120),
    category: str = Query(default='', max_length=64),
) -> FeatureCatalogOut:
    _ = principal
    doc = load_feature_catalog_doc()
    raw_items = doc.get('features') or []
    categories = sorted({str(item.get('category') or '') for item in raw_items if item.get('category')})
    query = q.strip().lower()
    cat_filter = category.strip()
    out: list[FeatureCatalogItemOut] = []
    for item in raw_items:
        if cat_filter and item.get('category') != cat_filter:
            continue
        anchors = item.get('anchors') or {}
        if query:
            haystack = ' '.join([
                str(item.get('id') or ''),
                str(item.get('name') or ''),
                str(item.get('summary') or ''),
                str(item.get('category') or ''),
                str(item.get('layer') or ''),
                str(item.get('ui_entry') or ''),
                ' '.join(item.get('keywords') or []),
                ' '.join(item.get('related_limits') or []),
                ' '.join(anchors.get('backend_routes') or []),
            ]).lower()
            if not all(tok in haystack for tok in query.split()):
                continue
        out.append(
            FeatureCatalogItemOut(
                id=str(item['id']),
                category=str(item['category']),
                name=str(item['name']),
                summary=str(item['summary']),
                layer=str(item['layer']),
                ui_entry=str(item['ui_entry']),
                status=str(item.get('status') or 'live'),
                keywords=[str(k) for k in (item.get('keywords') or [])],
                related_limits=[str(k) for k in (item.get('related_limits') or [])],
                backend_routes=[str(r) for r in (anchors.get('backend_routes') or [])],
                test_locks=[str(t) for t in (anchors.get('test_locks') or [])],
            )
        )
    return FeatureCatalogOut(
        schema_version=int(doc.get('schema_version') or 1),
        total=len(raw_items),
        matched=len(out),
        categories=categories,
        items=out,
    )
