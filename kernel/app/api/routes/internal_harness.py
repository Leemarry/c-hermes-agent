"""Internal service-to-service endpoints for the independent Harness service.

Protected by shared service token (constant-time compare) + the end user's bearer token.
Kernel enforces the authoritative AI privacy exit gate (disabled / local_only / cloud_allowed)
before any snippet leaves the database; Harness self-reports are never trusted.
"""
from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal, require_internal_service
from app.core.security import decrypt_secret
from app.db.session import get_db
from app.models.drawer import Drawer
from app.models.wiki_and_ai import AiModelProvider
from app.services.audit_service import record_audit
from app.services.permission_service import AuthPrincipal, resolve_drawer_access
from app.services.search_service import federated_hybrid_search, fetch_recent_drawer_chunks

router = APIRouter(
    prefix='/internal/harness',
    tags=['Internal Harness Bridge'],
    dependencies=[Depends(require_internal_service)],
)


class HarnessSearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    drawer_id: uuid.UUID | None = None
    limit: int = Field(default=8, ge=1, le=50)
    model_source: Literal['kernel_default', 'external'] = 'kernel_default'
    fallback_recent: bool = False


async def _choose_default_text_provider(db: AsyncSession, tenant_id: uuid.UUID) -> AiModelProvider | None:
    providers = (await db.execute(
        select(AiModelProvider).where(
            AiModelProvider.tenant_id == tenant_id,
            AiModelProvider.capability_slot == 'text_llm',
        ).order_by(AiModelProvider.is_default.desc(), AiModelProvider.created_at.desc())
    )).scalars().all()
    if not providers:
        return None
    return next((p for p in providers if p.is_default), providers[0])


def _effective_max_privacy_mode(provider: AiModelProvider | None, model_source: str) -> tuple[str, bool]:
    """Authoritatively decide whether Harness may read local_only drawers.

    Only Kernel's own DB provider with is_local_private=True qualifies.
    External / env-fallback / unconfigured models are capped at cloud_allowed.
    """
    is_local_private = model_source == 'kernel_default' and provider is not None and bool(provider.is_local_private)
    return ('local_only' if is_local_private else 'cloud_allowed'), is_local_private


@router.get('/model-config')
async def get_harness_model_config(
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    chosen = await _choose_default_text_provider(db, principal.tenant_id)
    if chosen is None:
        return {'configured': False, 'is_local_private': False}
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


@router.post('/search')
async def harness_privacy_gated_search(
    body: HarnessSearchRequest,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    """Privacy-gated knowledge search for the independent Harness service.

    - Always blocks drawers with ai_privacy_mode == 'disabled'.
    - Blocks drawers with ai_privacy_mode == 'local_only' unless Kernel's active text_llm
      provider has is_local_private=True and model_source == 'kernel_default'.
    - Always enforces SQL-layer ACL, published_only=True, and agent=True (no audit tickets).
    """
    chosen = await _choose_default_text_provider(db, principal.tenant_id)
    max_privacy_mode, is_local_private = _effective_max_privacy_mode(chosen, body.model_source)

    privacy_blocked = False
    blocked_reason: str | None = None
    if body.drawer_id is not None:
        target = await db.scalar(
            select(Drawer).where(
                Drawer.tenant_id == principal.tenant_id,
                Drawer.id == body.drawer_id,
                Drawer.status == 'active',
            )
        )
        if target is not None:
            acc = await resolve_drawer_access(db, principal.user, target)
            if acc.has_access and not acc.via_audit_ticket:
                if target.ai_privacy_mode == 'disabled':
                    privacy_blocked = True
                    blocked_reason = '当前抽屉已开启「禁止 AI 读取」，请直接在工作台检索或人工查看。'
                elif target.ai_privacy_mode == 'local_only' and not is_local_private:
                    privacy_blocked = True
                    blocked_reason = '当前抽屉仅允许内网私有模型读取，当前未启用内网私有模型。'

    if privacy_blocked:
        hits, expanded_terms = [], []
    else:
        hits, expanded_terms = await federated_hybrid_search(
            db,
            user=principal.user,
            query=body.query,
            drawer_id=body.drawer_id,
            limit=body.limit,
            published_only=True,
            agent=True,
            max_privacy_mode=max_privacy_mode,
        )
        if body.fallback_recent and body.drawer_id is not None and len(hits) < body.limit:
            existing_assets = {str(h.get('asset_id')) for h in hits if h.get('asset_id')}
            extra_hits = await fetch_recent_drawer_chunks(
                db,
                user=principal.user,
                drawer_id=body.drawer_id,
                limit=body.limit - len(hits),
                exclude_asset_ids=existing_assets,
                max_privacy_mode=max_privacy_mode,
                agent=True,
            )
            hits.extend(extra_hits)

    await record_audit(
        db,
        action='harness.search',
        target_type='search',
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        drawer_id=body.drawer_id,
        result='denied_privacy' if privacy_blocked else 'success',
        detail_json={
            'query': body.query,
            'model_source': body.model_source,
            'max_privacy_mode': max_privacy_mode,
            'is_local_private': is_local_private,
            'privacy_blocked': privacy_blocked,
            'hit_count': len(hits),
        },
        ip_address=principal.ip_address,
    )
    await db.commit()
    return {
        'query': body.query,
        'expanded_terms': expanded_terms,
        'total': len(hits),
        'hits': hits,
        'max_privacy_mode': max_privacy_mode,
        'is_local_private': is_local_private,
        'privacy_blocked': privacy_blocked,
        'blocked_reason': blocked_reason,
    }
