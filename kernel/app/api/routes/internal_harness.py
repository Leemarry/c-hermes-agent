"""Internal service-to-service endpoints for the independent Harness service.

Protected by shared service token (constant-time compare) + the end user's bearer token.
Kernel enforces the authoritative AI privacy exit gate (disabled / local_only / cloud_allowed)
before any snippet leaves the database; Harness self-reports are never trusted.
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal, require_internal_service, resolve_act_as_principal
from app.core.security import decrypt_secret
from app.db.session import get_db
from app.models.drawer import Drawer
from app.models.registry import HarnessRegistration
from app.models.steward import AgentAssignment, AgentPersona, StewardMount
from app.models.wiki_and_ai import AgentToken, AiModelProvider
from app.services.audit_service import record_audit
from app.services.permission_service import AuthPrincipal, resolve_drawer_access
from app.services.retrieval_tools_service import (
    tool_get_asset_outline,
    tool_list_catalog,
    tool_read_asset_slice,
    tool_search_exact,
    tool_search_hybrid,
    validate_refs_for_user,
)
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


class HarnessRefItem(BaseModel):
    drawer_id: str
    asset_id: str | None = None
    wiki_page_id: str | None = None
    version_num: int | None = None


class HarnessValidateRefsRequest(BaseModel):
    refs: list[HarnessRefItem] = Field(default_factory=list, max_length=200)
    model_source: Literal['kernel_default', 'external'] = 'kernel_default'


class HarnessMountContextRequest(BaseModel):
    mount_id: uuid.UUID | None = None
    drawer_id: uuid.UUID | None = None


class HarnessCatalogToolRequest(BaseModel):
    drawer_id: uuid.UUID | None = None
    query: str | None = Field(default=None, max_length=200)
    limit: int = Field(default=30, ge=1, le=100)
    model_source: Literal['kernel_default', 'external'] = 'kernel_default'


class HarnessExactSearchToolRequest(BaseModel):
    pattern: str = Field(..., min_length=1, max_length=120)
    is_regex: bool = False
    drawer_id: uuid.UUID | None = None
    limit: int = Field(default=20, ge=1, le=50)
    model_source: Literal['kernel_default', 'external'] = 'kernel_default'


class HarnessOutlineToolRequest(BaseModel):
    asset_id: uuid.UUID
    model_source: Literal['kernel_default', 'external'] = 'kernel_default'


class HarnessSliceToolRequest(BaseModel):
    asset_id: uuid.UUID
    chunk_start: int = Field(default=0, ge=0, le=5000)
    chunk_end: int = Field(default=2, ge=0, le=5000)
    line_start: int | None = Field(default=None, ge=1)
    line_end: int | None = Field(default=None, ge=1)
    model_source: Literal['kernel_default', 'external'] = 'kernel_default'


async def get_harness_effective_principal(
    principal: AuthPrincipal = Depends(get_current_principal),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_act_as_user_id: str | None = Header(default=None, alias='X-Act-As-User-Id'),
    db: AsyncSession = Depends(get_db),
) -> AuthPrincipal:
    """Resolve effective execution principal for Harness calls (supports X-Act-As-User-Id for collab tasks)."""
    return await resolve_act_as_principal(
        db,
        principal=principal,
        x_service_token=x_service_token,
        x_act_as_user_id=x_act_as_user_id,
    )


def _with_triggered_by(principal: AuthPrincipal, detail: dict) -> dict:
    triggered_by = getattr(principal, 'triggered_by_user_id', None)
    if triggered_by is None:
        return detail
    return {
        **detail,
        'triggered_by_user_id': str(triggered_by),
        'execution_identity': 'collab_task_assignee',
    }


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
    harness_key: str | None = Header(default=None, alias='X-Harness-Key'),
    principal: AuthPrincipal = Depends(get_harness_effective_principal),
    db: AsyncSession = Depends(get_db),
):
    """Privacy-gated knowledge search for the independent Harness service.

    - Always blocks drawers with ai_privacy_mode == 'disabled'.
    - Blocks drawers with ai_privacy_mode == 'local_only' unless Kernel's active text_llm
      provider has is_local_private=True and model_source == 'kernel_default' (and, when
      X-Harness-Key is supplied, the registered Harness node is active and authorized for local_only).
    - Always enforces SQL-layer ACL, published_only=True, and agent=True (no audit tickets).
    """
    chosen = await _choose_default_text_provider(db, principal.tenant_id)
    max_privacy_mode, is_local_private = _effective_max_privacy_mode(chosen, body.model_source)

    harness_reg: HarnessRegistration | None = None
    if isinstance(harness_key, str) and harness_key.strip():
        key_hash = hashlib.sha256(harness_key.strip().encode('utf-8')).hexdigest()
        harness_reg = await db.scalar(
            select(HarnessRegistration).where(
                HarnessRegistration.tenant_id == principal.tenant_id,
                HarnessRegistration.api_key_hash == key_hash,
            )
        )
        if harness_reg is None or harness_reg.status != 'active':
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail='Harness 节点凭证无效或已停用',
            )
        harness_reg.last_seen_at = datetime.now(timezone.utc)
        if (
            harness_reg.harness_type == 'byo'
            or not harness_reg.is_local_private
            or harness_reg.max_privacy_mode != 'local_only'
        ):
            max_privacy_mode = 'cloud_allowed'
            is_local_private = False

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
        detail_json=_with_triggered_by(
            principal,
            {
                'query': body.query,
                'model_source': body.model_source,
                'max_privacy_mode': max_privacy_mode,
                'is_local_private': is_local_private,
                'privacy_blocked': privacy_blocked,
                'hit_count': len(hits),
                'harness_registration_id': str(harness_reg.id) if harness_reg else None,
                'harness_type': harness_reg.harness_type if harness_reg else None,
            },
        ),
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


async def _resolve_effective_privacy(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    model_source: str,
    harness_key: str | None,
) -> tuple[str, bool, HarnessRegistration | None]:
    chosen = await _choose_default_text_provider(db, tenant_id)
    max_privacy_mode, is_local_private = _effective_max_privacy_mode(chosen, model_source)
    harness_reg: HarnessRegistration | None = None
    if isinstance(harness_key, str) and harness_key.strip():
        key_hash = hashlib.sha256(harness_key.strip().encode('utf-8')).hexdigest()
        harness_reg = await db.scalar(
            select(HarnessRegistration).where(
                HarnessRegistration.tenant_id == tenant_id,
                HarnessRegistration.api_key_hash == key_hash,
            )
        )
        if harness_reg is None or harness_reg.status != 'active':
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail='Harness 节点凭证无效或已停用',
            )
        harness_reg.last_seen_at = datetime.now(timezone.utc)
        if (
            harness_reg.harness_type == 'byo'
            or not harness_reg.is_local_private
            or harness_reg.max_privacy_mode != 'local_only'
        ):
            max_privacy_mode = 'cloud_allowed'
            is_local_private = False
    return max_privacy_mode, is_local_private, harness_reg


@router.post('/validate-refs')
async def harness_validate_refs(
    body: HarnessValidateRefsRequest,
    harness_key: str | None = Header(default=None, alias='X-Harness-Key'),
    principal: AuthPrincipal = Depends(get_harness_effective_principal),
    db: AsyncSession = Depends(get_db),
):
    """Pre-turn authoritative ACL, privacy-mode and version gate for Harness compacted state cards."""
    max_privacy_mode, is_local_private, _ = await _resolve_effective_privacy(
        db,
        tenant_id=principal.tenant_id,
        model_source=body.model_source,
        harness_key=harness_key,
    )
    results = await validate_refs_for_user(
        db,
        user=principal.user,
        refs=[item.model_dump() for item in body.refs],
        agent=True,
        max_privacy_mode=max_privacy_mode,
    )
    revoked_count = sum(1 for r in results if r['status'] == 'revoked')
    stale_count = sum(1 for r in results if r['status'] == 'stale')
    await record_audit(
        db,
        action='harness.validate_refs',
        target_type='search',
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        detail_json=_with_triggered_by(
            principal,
            {
                'checked': len(results),
                'revoked': revoked_count,
                'stale': stale_count,
                'max_privacy_mode': max_privacy_mode,
            },
        ),
        ip_address=principal.ip_address,
    )
    await db.commit()
    return {
        'max_privacy_mode': max_privacy_mode,
        'is_local_private': is_local_private,
        'results': results,
        'revoked_count': revoked_count,
        'stale_count': stale_count,
    }


@router.post('/mount-context')
async def harness_resolve_mount_context(
    body: HarnessMountContextRequest,
    principal: AuthPrincipal = Depends(get_harness_effective_principal),
    db: AsyncSession = Depends(get_db),
):
    """Resolve active personal hosted StewardMount metadata (token hash only, never raw token) for Hermes dispatch."""
    stmt = (
        select(StewardMount, AgentPersona, AgentToken)
        .join(AgentPersona, AgentPersona.id == StewardMount.persona_id)
        .join(AgentToken, AgentToken.id == StewardMount.service_agent_token_id)
        .where(
            StewardMount.tenant_id == principal.tenant_id,
            StewardMount.deleted_at.is_(None),
            StewardMount.status == 'active',
            AgentPersona.deleted_at.is_(None),
            AgentPersona.status == 'active',
            AgentToken.is_active.is_(True),
        )
    )
    if body.mount_id is not None:
        stmt = stmt.where(StewardMount.id == body.mount_id)
    else:
        stmt = stmt.where(
            StewardMount.owner_user_id == principal.user.id,
            StewardMount.mount_scope == 'user_personal_hosted',
        ).order_by(StewardMount.created_at.asc())
    row = (await db.execute(stmt)).first()
    if row is None:
        return {'available': False, 'reason': '未找到可用的个人托管助手挂载'}
    mount, persona, token_row = row
    if mount.owner_user_id != principal.user.id:
        assigned = await db.scalar(
            select(AgentAssignment.id).where(
                AgentAssignment.tenant_id == principal.tenant_id,
                AgentAssignment.mount_id == mount.id,
                AgentAssignment.user_id == principal.user.id,
            )
        )
        if assigned is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权使用该助手挂载')
    return {
        'available': True,
        'tenant_id': str(principal.tenant_id),
        'user_id': str(principal.user.id),
        'mount_id': str(mount.id),
        'mount_name': mount.name,
        'mount_scope': mount.mount_scope,
        'token_hash': token_row.token_hash,
        'allowed_scopes': list(mount.allowed_scopes_json or []),
        'persona_name': persona.name,
    }


@router.post('/tools/list_catalog')
async def harness_tool_list_catalog(
    body: HarnessCatalogToolRequest,
    harness_key: str | None = Header(default=None, alias='X-Harness-Key'),
    principal: AuthPrincipal = Depends(get_harness_effective_principal),
    db: AsyncSession = Depends(get_db),
):
    max_privacy_mode, _, _ = await _resolve_effective_privacy(
        db, tenant_id=principal.tenant_id, model_source=body.model_source, harness_key=harness_key
    )
    res = await tool_list_catalog(
        db,
        user=principal.user,
        drawer_id=body.drawer_id,
        query=body.query,
        limit=body.limit,
        agent=True,
        max_privacy_mode=max_privacy_mode,
    )
    await record_audit(
        db, action='harness.tool.list_catalog', target_type='search',
        actor_user_id=principal.user.id, auth_mode=principal.auth_mode,
        drawer_id=body.drawer_id, detail_json=_with_triggered_by(principal, {'total': res['total'], 'max_privacy_mode': max_privacy_mode}),
        ip_address=principal.ip_address,
    )
    await db.commit()
    return res


@router.post('/tools/search_hybrid')
async def harness_tool_search_hybrid(
    body: HarnessSearchRequest,
    harness_key: str | None = Header(default=None, alias='X-Harness-Key'),
    principal: AuthPrincipal = Depends(get_harness_effective_principal),
    db: AsyncSession = Depends(get_db),
):
    max_privacy_mode, _, _ = await _resolve_effective_privacy(
        db, tenant_id=principal.tenant_id, model_source=body.model_source, harness_key=harness_key
    )
    res = await tool_search_hybrid(
        db,
        user=principal.user,
        query=body.query,
        drawer_id=body.drawer_id,
        limit=body.limit,
        agent=True,
        max_privacy_mode=max_privacy_mode,
    )
    await record_audit(
        db, action='harness.tool.search_hybrid', target_type='search',
        actor_user_id=principal.user.id, auth_mode=principal.auth_mode,
        drawer_id=body.drawer_id, detail_json=_with_triggered_by(principal, {'query': body.query, 'total': res['total'], 'max_privacy_mode': max_privacy_mode}),
        ip_address=principal.ip_address,
    )
    await db.commit()
    return res


@router.post('/tools/search_exact')
async def harness_tool_search_exact(
    body: HarnessExactSearchToolRequest,
    harness_key: str | None = Header(default=None, alias='X-Harness-Key'),
    principal: AuthPrincipal = Depends(get_harness_effective_principal),
    db: AsyncSession = Depends(get_db),
):
    max_privacy_mode, _, _ = await _resolve_effective_privacy(
        db, tenant_id=principal.tenant_id, model_source=body.model_source, harness_key=harness_key
    )
    res = await tool_search_exact(
        db,
        user=principal.user,
        pattern=body.pattern,
        is_regex=body.is_regex,
        drawer_id=body.drawer_id,
        limit=body.limit,
        agent=True,
        max_privacy_mode=max_privacy_mode,
    )
    await record_audit(
        db, action='harness.tool.search_exact', target_type='search',
        actor_user_id=principal.user.id, auth_mode=principal.auth_mode,
        drawer_id=body.drawer_id, detail_json=_with_triggered_by(principal, {'pattern': body.pattern[:60], 'total': res['total'], 'max_privacy_mode': max_privacy_mode}),
        ip_address=principal.ip_address,
    )
    await db.commit()
    return res


@router.post('/tools/get_asset_outline')
async def harness_tool_get_asset_outline(
    body: HarnessOutlineToolRequest,
    harness_key: str | None = Header(default=None, alias='X-Harness-Key'),
    principal: AuthPrincipal = Depends(get_harness_effective_principal),
    db: AsyncSession = Depends(get_db),
):
    max_privacy_mode, _, _ = await _resolve_effective_privacy(
        db, tenant_id=principal.tenant_id, model_source=body.model_source, harness_key=harness_key
    )
    res = await tool_get_asset_outline(
        db,
        user=principal.user,
        asset_id=body.asset_id,
        agent=True,
        max_privacy_mode=max_privacy_mode,
    )
    await record_audit(
        db, action='harness.tool.get_asset_outline', target_type='asset',
        target_id=body.asset_id, actor_user_id=principal.user.id, auth_mode=principal.auth_mode,
        detail_json=_with_triggered_by(principal, {'total_chunks': res['total_chunks'], 'max_privacy_mode': max_privacy_mode}),
        ip_address=principal.ip_address,
    )
    await db.commit()
    return res


@router.post('/tools/read_asset_slice')
async def harness_tool_read_asset_slice(
    body: HarnessSliceToolRequest,
    harness_key: str | None = Header(default=None, alias='X-Harness-Key'),
    principal: AuthPrincipal = Depends(get_harness_effective_principal),
    db: AsyncSession = Depends(get_db),
):
    max_privacy_mode, _, _ = await _resolve_effective_privacy(
        db, tenant_id=principal.tenant_id, model_source=body.model_source, harness_key=harness_key
    )
    res = await tool_read_asset_slice(
        db,
        user=principal.user,
        asset_id=body.asset_id,
        chunk_start=body.chunk_start,
        chunk_end=body.chunk_end,
        line_start=body.line_start,
        line_end=body.line_end,
        agent=True,
        max_privacy_mode=max_privacy_mode,
    )
    await record_audit(
        db, action='harness.tool.read_asset_slice', target_type='asset',
        target_id=body.asset_id, actor_user_id=principal.user.id, auth_mode=principal.auth_mode,
        detail_json=_with_triggered_by(principal, {'slices': len(res['slices']), 'max_privacy_mode': max_privacy_mode}),
        ip_address=principal.ip_address,
    )
    await db.commit()
    return res


class HarnessOrgMemberLookupRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=80)
    department_id: uuid.UUID | None = None
    group_id: uuid.UUID | None = None
    limit: int = Field(default=10, ge=1, le=30)


class HarnessOrgDeptMembersRequest(BaseModel):
    department_id: uuid.UUID | None = None
    department_name: str | None = Field(default=None, max_length=120)
    group_id: uuid.UUID | None = None
    group_name: str | None = Field(default=None, max_length=120)
    limit: int = Field(default=50, ge=1, le=100)


@router.post('/tools/org_member_lookup')
async def harness_tool_org_member_lookup(
    body: HarnessOrgMemberLookupRequest,
    principal: AuthPrincipal = Depends(get_harness_effective_principal),
    db: AsyncSession = Depends(get_db),
):
    from app.services.org_lookup_service import lookup_org_members

    res = await lookup_org_members(
        db,
        tenant_id=principal.tenant_id,
        query=body.query,
        department_id=body.department_id,
        group_id=body.group_id,
        limit=body.limit,
    )
    await record_audit(
        db, action='harness.tool.org_member_lookup', target_type='org',
        actor_user_id=principal.user.id, auth_mode=principal.auth_mode,
        detail_json=_with_triggered_by(principal, {'total': res['total'], 'needs_disambiguation': res['needs_disambiguation']}),
        ip_address=principal.ip_address,
    )
    await db.commit()
    return res


@router.post('/tools/org_dept_members')
async def harness_tool_org_dept_members(
    body: HarnessOrgDeptMembersRequest,
    principal: AuthPrincipal = Depends(get_harness_effective_principal),
    db: AsyncSession = Depends(get_db),
):
    from app.services.org_lookup_service import list_org_dept_members

    res = await list_org_dept_members(
        db,
        tenant_id=principal.tenant_id,
        department_id=body.department_id,
        department_name=body.department_name,
        group_id=body.group_id,
        group_name=body.group_name,
        limit=body.limit,
    )
    await record_audit(
        db, action='harness.tool.org_dept_members', target_type='org',
        actor_user_id=principal.user.id, auth_mode=principal.auth_mode,
        detail_json=_with_triggered_by(principal, {'total': res['total']}),
        ip_address=principal.ip_address,
    )
    await db.commit()
    return res


class HarnessAuthorizedMcpToolsRequest(BaseModel):
    mount_id: uuid.UUID | None = None
    drawer_id: uuid.UUID | None = None


@router.post('/tools/authorized-mcp')
async def harness_tool_authorized_mcp(
    body: HarnessAuthorizedMcpToolsRequest,
    principal: AuthPrincipal = Depends(get_harness_effective_principal),
    db: AsyncSession = Depends(get_db),
):
    from app.api.routes.external_mcp import resolve_authorized_external_mcp_tools

    res = await resolve_authorized_external_mcp_tools(
        db, principal=principal, mount_id=body.mount_id, drawer_id=body.drawer_id
    )
    await record_audit(
        db,
        action='harness.tool.authorized_mcp',
        target_type='external_mcp_server',
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        drawer_id=body.drawer_id,
        detail_json=_with_triggered_by(
            principal,
            {
                'allowed_count': len(res['tools']),
                'pruned_count': res['pruned_count'],
                'privacy_blocked': res['privacy_blocked'],
            },
        ),
        ip_address=principal.ip_address,
    )
    await db.commit()
    return res


class HarnessDesktopVerifyRequest(BaseModel):
    device_token: str = Field(min_length=16, max_length=256)


class HarnessDesktopAuditRequest(BaseModel):
    device_id: uuid.UUID
    user_id: uuid.UUID
    tool_name: str = Field(min_length=1, max_length=64)
    decision: str = Field(min_length=1, max_length=32)
    result: str = Field(default='success', max_length=32)
    target_path: str = Field(default='', max_length=512)
    command_summary: str = Field(default='', max_length=256)
    working_dir_label: str = Field(default='', max_length=255)
    approval_confirmed: bool = False
    triggered_by_user_id: uuid.UUID | None = None


@router.post('/desktop/verify-device')
async def harness_verify_desktop_device(
    body: HarnessDesktopVerifyRequest,
    _service_ok: None = Depends(require_internal_service),
    db: AsyncSession = Depends(get_db),
):
    from app.api.routes.desktop_bridge import _serialize_device, verify_desktop_device_token

    device, user = await verify_desktop_device_token(db, body.device_token)
    await db.commit()
    return {
        'device': _serialize_device(device),
        'tenant_id': str(device.tenant_id),
        'user_id': str(user.id),
        'username': user.username,
        'display_name': user.display_name,
    }


@router.post('/desktop/audit')
async def harness_record_desktop_audit(
    body: HarnessDesktopAuditRequest,
    _service_ok: None = Depends(require_internal_service),
    db: AsyncSession = Depends(get_db),
):
    from app.models.registry import DesktopWorkerDevice

    device = await db.scalar(
        select(DesktopWorkerDevice).where(
            DesktopWorkerDevice.id == body.device_id,
            DesktopWorkerDevice.user_id == body.user_id,
        )
    )
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='未找到对应桌面设备')
    await record_audit(
        db,
        action=f'desktop_bridge.{body.tool_name}',
        target_type='desktop_worker_device',
        target_id=device.id,
        actor_user_id=body.user_id,
        auth_mode='desktop_bridge',
        result=body.result,
        detail_json={
            'desktop_device_id': str(device.id),
            'device_name': device.device_name,
            'tool_name': body.tool_name,
            'decision': body.decision,
            'target_path': body.target_path[:256],
            'command_summary': body.command_summary[:200],
            'working_dir_label': body.working_dir_label[:200],
            'approval_confirmed': bool(body.approval_confirmed),
            'triggered_by_user_id': str(body.triggered_by_user_id or body.user_id),
        },
        tenant_id=device.tenant_id,
    )
    await db.commit()
    return {'recorded': True, 'desktop_device_id': str(device.id)}
