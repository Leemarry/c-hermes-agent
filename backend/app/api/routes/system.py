"""Non-sensitive runtime capability probe used by the Web workbench."""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_web_session
from app.core.config import get_settings
from app.db.session import get_db
from app.models.tenant import Tenant
from app.models.wiki_and_ai import AiModelProvider
from app.services.permission_service import AuthPrincipal

router = APIRouter(prefix="/system", tags=["System Capabilities"])
DB = Annotated[AsyncSession, Depends(get_db)]
Web = Annotated[AuthPrincipal, Depends(require_web_session)]


class SystemCapabilitiesOut(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    feishu_oauth_enabled: bool
    feishu_bot_qr_enabled: bool
    channel_runtime_enabled: bool
    has_default_text_model: bool
    has_default_vision_model: bool
    has_default_embedding_model: bool
    demo_accounts_enabled: bool
    tenant_name: str


def _feishu_oauth_enabled() -> bool:
    settings = get_settings()
    return bool(
        all(
            value.strip()
            for value in (
                settings.feishu_oauth_app_id,
                settings.feishu_oauth_app_secret,
                settings.feishu_oauth_redirect_uri,
            )
        )
        and settings.feishu_oauth_api_base.startswith("https://")
    )


async def _model_slots(db: AsyncSession, tenant_id) -> set[str]:
    rows = (
        await db.execute(
            select(
                AiModelProvider.capability_slot,
                AiModelProvider.supports_vision,
            ).where(
                AiModelProvider.tenant_id == tenant_id,
            )
        )
    ).all()
    slots: set[str] = set()
    for slot, supports_vision in rows:
        slots.add(slot)
        if slot == "text_llm" and supports_vision:
            slots.add("vision_text_llm")
    return slots


@router.get("/capabilities", response_model=SystemCapabilitiesOut)
async def capabilities(db: DB, principal: Web) -> SystemCapabilitiesOut:
    settings = get_settings()
    tenant = await db.scalar(
        select(Tenant).where(Tenant.id == principal.tenant_id)
    )
    tenant_name = tenant.name if tenant is not None else ""
    slots = await _model_slots(db, principal.tenant_id)
    return SystemCapabilitiesOut(
        feishu_oauth_enabled=_feishu_oauth_enabled(),
        feishu_bot_qr_enabled=len(settings.hermes_feishu_key) >= 32,
        channel_runtime_enabled=bool(settings.enable_channel_runtime),
        has_default_text_model="text_llm" in slots,
        has_default_vision_model="vision_vlm" in slots or "vision_text_llm" in slots,
        has_default_embedding_model="embedding" in slots,
        demo_accounts_enabled=bool(settings.bootstrap_seed_demo_users),
        tenant_name=tenant_name,
    )
