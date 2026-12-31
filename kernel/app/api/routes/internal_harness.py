"""Internal service-to-service endpoints for the independent Harness service.

Protected by shared service token + the end user's bearer token handled by get_current_principal.
The model API key is returned only to the internal Harness process and never logged.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal
from app.core.config import get_settings
from app.core.security import decrypt_secret
from app.db.session import get_db
from app.models.wiki_and_ai import AiModelProvider
from app.services.permission_service import AuthPrincipal

router = APIRouter(prefix='/internal/harness', tags=['Internal Harness Bridge'])


def _require_service_token(x_service_token: str) -> None:
    expected = get_settings().internal_service_token
    if not expected or x_service_token != expected:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='无效的内部服务凭证')


@router.get('/model-config')
async def get_harness_model_config(
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str = Header(default='', alias='X-Service-Token'),
):
    _require_service_token(x_service_token)
    providers = (await db.execute(
        select(AiModelProvider).where(
            AiModelProvider.tenant_id == principal.tenant_id,
            AiModelProvider.capability_slot == 'text_llm',
        ).order_by(AiModelProvider.is_default.desc(), AiModelProvider.created_at.desc())
    )).scalars().all()
    if not providers:
        return {'configured': False}
    chosen = next((p for p in providers if p.is_default), providers[0])
    return {
        'configured': True,
        'provider_id': str(chosen.id),
        'provider_key': chosen.provider_key,
        'base_url': chosen.base_url,
        'api_key': decrypt_secret(chosen.api_key_encrypted) if chosen.api_key_encrypted else '',
        'api_protocol': chosen.api_protocol,
        'model_id': chosen.model_id,
        'model_name': chosen.model_name,
        'is_local_private': bool(chosen.is_local_private),
    }
