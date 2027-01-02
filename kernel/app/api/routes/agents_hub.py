"""Employee-facing Agent Hub: atomic wizard creation, model switching, assignments and channels."""
import logging
import uuid
from datetime import timedelta
from typing import Annotated
import httpx
from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import require_internal_service, require_web_session
from app.api.routes.models_admin import _probe_openai_endpoint
from app.core.config import get_settings
from app.core.security import encrypt_secret, generate_agent_token
from app.db.session import get_db
from app.models import (
    AgentAssignment, AgentChannelAccount, AgentDelegationGrant, AgentPersona, AgentToken,
    ChannelBinding, StewardMount, Tenant,
)
from app.schemas.steward import get_steward_scope_keys
from app.services.admin_rbac_service import resolve_user_permissions
from app.services.audit_service import record_audit
from app.services.permission_service import AuthPrincipal, get_agent_capability_scopes
from app.services.steward_service import check_mount_quota

from app.api.routes.agents_hub_channels_routes import (
    bind_channel,
    router as _channels_router,
)
from app.api.routes.agents_hub_helpers import (
    AgentWizardRequest,
    MODEL_FIELDS,
    OVERRIDE_KEYS,
    WizardGrant,
    _ensure_provider_exists,
    _err,
    _get_mount,
    _get_tenant,
    _model_summary,
    _normalize_grant_constraint,
    _now,
    _override_from_profile,
    _parse_json_model,
    _prepare_model_override,
    _require_private_key_allowed,
    _resolve_provider_for_mount,
    _serialize_mounts,
    _validate_drawer_ids,
)
from app.api.routes.agents_hub_models_routes import (
    _load_user_model,
    router as _models_router,
    test_agent_model,
    test_my_model,
)

router = APIRouter(prefix='/agents/hub', tags=['Agents Hub'])
logger = logging.getLogger(__name__)
DB = Annotated[AsyncSession, Depends(get_db)]
Web = Annotated[AuthPrincipal, Depends(require_web_session)]
Svc = Annotated[None, Depends(require_internal_service)]

@router.get('')
async def list_agent_hub(db: DB, principal: Web) -> list[dict]:
    assigned = select(AgentAssignment.mount_id).where(AgentAssignment.tenant_id == principal.tenant_id, AgentAssignment.user_id == principal.user.id)
    mounts = (await db.scalars(select(StewardMount).where(StewardMount.tenant_id == principal.tenant_id, StewardMount.deleted_at.is_(None), or_(StewardMount.owner_user_id == principal.user.id, StewardMount.id.in_(assigned))).order_by(StewardMount.is_default_collab.desc(), StewardMount.name, StewardMount.id))).all()
    return await _serialize_mounts(db, principal, list(mounts))


@router.post('/ensure-default')
async def ensure_default_personal_assistant(db: DB, principal: Web) -> dict:
    """Idempotently ensure the logged-in user has 1 default personal assistant (personal drawer OFF by default)."""
    existing = (
        await db.scalars(
            select(StewardMount)
            .where(
                StewardMount.tenant_id == principal.tenant_id,
                StewardMount.owner_user_id == principal.user.id,
                StewardMount.mount_scope.in_(('user_personal_hosted', 'user_personal_byo')),
                StewardMount.deleted_at.is_(None),
            )
            .order_by(StewardMount.is_default_collab.desc(), StewardMount.id)
        )
    ).all()
    if existing:
        chosen = next((m for m in existing if m.is_default_collab), existing[0])
        if not chosen.is_default_collab:
            chosen.is_default_collab = True
            await db.commit()
        return {'created': False, 'mount': (await _serialize_mounts(db, principal, [chosen]))[0]}
    persona = AgentPersona(
        tenant_id=principal.tenant_id,
        owner_scope='user_personal',
        owner_user_id=principal.user.id,
        name='我的默认助手',
        avatar='sparkles',
        role_preset='default',
        system_prompt='',
        bound_skill_ids_json=[],
        preferred_model_id=None,
        default_drawer_ids_json=[],
        allowed_extension_slots_json=[],
        status='active',
    )
    db.add(persona)
    await db.flush()
    raw_token, token_hash = generate_agent_token()
    token = AgentToken(
        tenant_id=principal.tenant_id,
        user_id=principal.user.id,
        name='我的默认助手 专用令牌',
        agent_type='custom',
        token_kind='mount_runtime',
        token_hash=token_hash,
        token_secret_encrypted=encrypt_secret(raw_token),
        is_active=True,
    )
    db.add(token)
    await db.flush()
    default_scopes = ['kb:search', 'file:read', 'collab:read', 'collab:write']
    mount = StewardMount(
        tenant_id=principal.tenant_id,
        name='我的默认助手',
        mount_scope='user_personal_hosted',
        runtime_type='self_runtime',
        persona_id=persona.id,
        service_agent_token_id=token.id,
        owner_user_id=principal.user.id,
        model_provider_id=None,
        model_override_json={},
        entry_modes_json=['dm'],
        allowed_scopes_json=default_scopes,
        allowed_extension_slots_json=[],
        status='active',
        is_default_collab=True,
    )
    db.add(mount)
    await db.flush()
    db.add(
        AgentAssignment(
            tenant_id=principal.tenant_id,
            mount_id=mount.id,
            user_id=principal.user.id,
            role='owner',
            assigned_by=principal.user.id,
        )
    )
    db.add_all(
        [
            AgentDelegationGrant(
                tenant_id=principal.tenant_id,
                agent_token_id=token.id,
                user_id=principal.user.id,
                scope_key=scope_key,
                constraint_json={},
                require_passphrase=False,
                confirmed_in_web_at=_now(),
                is_enabled=True,
                revoked_at=None,
            )
            for scope_key in default_scopes
        ]
    )
    await record_audit(
        db,
        action='agent_hub.default_provision',
        target_type='steward_mount',
        target_id=mount.id,
        actor_user_id=principal.user.id,
        tenant_id=principal.tenant_id,
        agent_token_id=token.id,
        detail_json={'name': mount.name, 'personal_drawer_enabled': False, 'is_default_collab': True},
        ip_address=principal.ip_address,
    )
    await db.commit()
    return {'created': True, 'mount': (await _serialize_mounts(db, principal, [mount]))[0]}


@router.post('/{mount_id}/set-default-collab')
async def set_default_collab_assistant(mount_id: uuid.UUID, db: DB, principal: Web) -> dict:
    """Designate one owned personal assistant as the user's default project execution assistant."""
    mount = await _get_mount(db, principal, mount_id, manage=True, lock=True)
    if mount.owner_user_id != principal.user.id or mount.mount_scope == 'org_group':
        raise _err(403, '仅可将本人的个人助手设为默认项目执行助手')
    siblings = (
        await db.scalars(
            select(StewardMount).where(
                StewardMount.tenant_id == principal.tenant_id,
                StewardMount.owner_user_id == principal.user.id,
                StewardMount.deleted_at.is_(None),
            )
        )
    ).all()
    for s in siblings:
        s.is_default_collab = s.id == mount.id
    await record_audit(
        db,
        action='agent_hub.set_default_collab',
        target_type='steward_mount',
        target_id=mount.id,
        actor_user_id=principal.user.id,
        tenant_id=principal.tenant_id,
        detail_json={'mount_id': str(mount.id), 'name': mount.name},
        ip_address=principal.ip_address,
    )
    await db.commit()
    return (await _serialize_mounts(db, principal, [mount]))[0]


@router.delete('/{mount_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent(mount_id: uuid.UUID, request: Request, db: DB, principal: Web) -> Response:
    """Soft-delete an assistant while keeping audit logs, lineage and chat history intact."""
    mount = await _get_mount(db, principal, mount_id, manage=True, lock=True)
    mount_key = str(mount.id)
    for binding in (await db.scalars(select(ChannelBinding).where(ChannelBinding.tenant_id == principal.tenant_id))).all():
        if binding.primary_broadcaster_mount_id == mount.id or mount_key in [str(i) for i in binding.responder_mount_ids_json or []]:
            raise _err(409, '该助手仍被群通道绑定引用，请先在通道配置中解除后再删除')
    token = await db.scalar(select(AgentToken).where(AgentToken.tenant_id == principal.tenant_id, AgentToken.id == mount.service_agent_token_id).with_for_update())
    accounts = (await db.scalars(select(AgentChannelAccount).where(AgentChannelAccount.tenant_id == principal.tenant_id, AgentChannelAccount.mount_id == mount.id))).all()
    config = get_settings()
    feishu_cleanup_ok: bool | None = None
    if len(config.internal_service_token) >= 32 and token is not None:
        for ch_plat, ch_path in (('feishu', '/manage'), ('weixin', '/manage/weixin')):
            if any(row.platform == ch_plat for row in accounts):
                try:
                    async with httpx.AsyncClient(timeout=8, trust_env=False) as client:
                        resp = await client.post(config.effective_hermes_url + ch_path, headers={'X-Service-Token': config.internal_service_token, 'X-Mount-ID': mount_key, 'X-Token-Hash': token.token_hash}, json={'action': 'unlink'})
                    if ch_plat == 'feishu':
                        feishu_cleanup_ok = resp.status_code == 200
                except httpx.HTTPError:
                    if ch_plat == 'feishu':
                        feishu_cleanup_ok = False
                    logger.warning('hermes-agent %s unlink failed during agent delete mount=%s', ch_plat, mount.id)
    now = _now()
    revoked = await db.execute(update(AgentDelegationGrant).where(AgentDelegationGrant.tenant_id == principal.tenant_id, AgentDelegationGrant.agent_token_id == mount.service_agent_token_id, AgentDelegationGrant.revoked_at.is_(None)).values(is_enabled=False, revoked_at=now))
    if token is not None:
        token.is_active, token.token_secret_encrypted = False, None
    for row in [*accounts, *(await db.scalars(select(AgentAssignment).where(AgentAssignment.tenant_id == principal.tenant_id, AgentAssignment.mount_id == mount.id))).all()]:
        await db.delete(row)
    persona = await db.scalar(select(AgentPersona).where(AgentPersona.tenant_id == principal.tenant_id, AgentPersona.id == mount.persona_id))
    persona_deleted = False
    if persona is not None and persona.owner_scope == 'user_personal' and persona.deleted_at is None:
        if await db.scalar(select(StewardMount.id).where(StewardMount.tenant_id == principal.tenant_id, StewardMount.persona_id == persona.id, StewardMount.id != mount.id, StewardMount.deleted_at.is_(None)).limit(1)) is None:
            persona.status, persona.deleted_at, persona_deleted = 'disabled', now, True
    mount.status, mount.deleted_at = 'disabled', now
    await record_audit(db, action='agent_hub.agent_delete', target_type='steward_mount', target_id=mount.id, actor_user_id=principal.user.id, tenant_id=principal.tenant_id, detail_json={'name': mount.name, 'mount_scope': mount.mount_scope, 'runtime_type': mount.runtime_type, 'persona_deleted': persona_deleted, 'revoked_grants': int(revoked.rowcount or 0), 'deleted_channel_accounts': [r.platform for r in accounts], 'feishu_cleanup_ok': feishu_cleanup_ok}, ip_address=principal.ip_address)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post('/wizard', status_code=status.HTTP_201_CREATED)
async def create_agent_wizard(request: Request, db: DB, principal: Web) -> dict:
    body: AgentWizardRequest = await _parse_json_model(request, AgentWizardRequest, '请检查助手创建参数')
    mount_scope, runtime_type = body.mount_scope, body.runtime_type or 'hermes'
    if mount_scope == 'org_group' and principal.user.global_role != 'super_admin':
        raise _err(403, '仅租户超管可创建组织 Agent')
    if body.delegation_grants and not body.confirmed_in_web:
        raise _err(400, '必须在 Web 页面显式确认授权')
    tenant = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id))
    valid_scopes = {item['scope_key'] for item in get_agent_capability_scopes(tenant=tenant)}
    steward_scopes = get_steward_scope_keys()
    seen_scopes: set[str] = set()
    normalized_grants: list[tuple[WizardGrant, dict]] = []
    for grant in body.delegation_grants:
        if grant.scope_key not in valid_scopes:
            raise _err(400, f'未知权限标识: {grant.scope_key}')
        if grant.scope_key in seen_scopes:
            raise _err(400, '权限标识不可重复')
        seen_scopes.add(grant.scope_key)
        normalized_grants.append((grant, _normalize_grant_constraint(grant)))
    allowed_scopes = list(dict.fromkeys([*body.allowed_scopes_json, *(g.scope_key for g, _ in normalized_grants if g.scope_key in steward_scopes)]))
    tenant = await _get_tenant(db, principal.tenant_id, lock=True)
    if principal.user.global_role != 'super_admin' and not tenant.allow_employee_create_agent:
        raise _err(403, '当前租户未允许员工自建 Agent')
    await check_mount_quota(db, principal)
    await _ensure_provider_exists(db, principal.tenant_id, body.preferred_model_id)
    await _ensure_provider_exists(db, principal.tenant_id, body.model_provider_id)
    if body.personal_model_id is not None:
        profile = await _load_user_model(db, principal, body.personal_model_id)
        if profile.api_key_encrypted:
            _require_private_key_allowed(tenant.allow_private_model_key)
        prepared_override = _override_from_profile(profile)
    else:
        prepared_override = _prepare_model_override(body.model_override_json, None, allow_private_key=tenant.allow_private_model_key, preserve_existing_key=False)
    allow_personal = mount_scope != 'org_group'
    await _validate_drawer_ids(db, principal, list(body.default_drawer_ids_json), allow_personal=allow_personal)
    for _, constraint in normalized_grants:
        await _validate_drawer_ids(db, principal, [uuid.UUID(i) for i in constraint.get('drawer_ids', [])], allow_personal=allow_personal)
    persona_created = False
    if body.persona_id is not None:
        persona = await db.scalar(select(AgentPersona).where(AgentPersona.tenant_id == principal.tenant_id, AgentPersona.id == body.persona_id, AgentPersona.deleted_at.is_(None)))
        if persona is None:
            raise _err(404, '角色不存在')
        if persona.status != 'active':
            raise _err(403, '角色已停用')
        valid_persona = (persona.owner_scope == 'org_shared' and persona.owner_user_id is None) if mount_scope == 'org_group' else (persona.owner_scope == 'user_personal' and persona.owner_user_id == principal.user.id)
        if not valid_persona:
            raise _err(403, '不可使用该角色')
    else:
        persona = AgentPersona(tenant_id=principal.tenant_id, owner_scope='org_shared' if mount_scope == 'org_group' else 'user_personal', owner_user_id=None if mount_scope == 'org_group' else principal.user.id, name=body.persona_name or body.name, avatar=body.avatar, role_preset=body.role_preset, system_prompt=body.system_prompt, bound_skill_ids_json=list(body.bound_skill_ids_json), preferred_model_id=body.preferred_model_id or body.model_provider_id, default_drawer_ids_json=[str(i) for i in body.default_drawer_ids_json], allowed_extension_slots_json=list(body.allowed_extension_slots_json), status='active')
        db.add(persona)
        await db.flush()
        persona_created = True
    selected_provider_id = None if body.personal_model_id is not None else (body.model_provider_id or persona.preferred_model_id)
    await _ensure_provider_exists(db, principal.tenant_id, selected_provider_id)
    raw_token, token_hash = generate_agent_token()
    expires_at = _now() + timedelta(days=body.token_expires_days) if body.token_expires_days is not None else None
    token = AgentToken(tenant_id=principal.tenant_id, user_id=principal.user.id, name=body.token_name or f'{body.name} 专用令牌'[:120], agent_type=body.token_agent_type or {'hermes': 'hermes', 'muse': 'muse'}.get(runtime_type, 'custom'), token_kind='mount_runtime', token_hash=token_hash, token_secret_encrypted=encrypt_secret(raw_token), is_active=True, expires_at=expires_at)
    db.add(token)
    await db.flush()
    mount = StewardMount(tenant_id=principal.tenant_id, name=body.name, mount_scope=mount_scope, runtime_type=runtime_type, persona_id=persona.id, service_agent_token_id=token.id, owner_user_id=None if mount_scope == 'org_group' else principal.user.id, model_provider_id=selected_provider_id, model_override_json=prepared_override, entry_modes_json=list(body.entry_modes_json), allowed_scopes_json=allowed_scopes, allowed_extension_slots_json=list(body.allowed_extension_slots_json) if body.allowed_extension_slots_json else list(persona.allowed_extension_slots_json or []), status=body.status)
    db.add(mount)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise _err(409, 'Agent 创建冲突，请重试') from None
    db.add(AgentAssignment(tenant_id=principal.tenant_id, mount_id=mount.id, user_id=principal.user.id, role='owner', assigned_by=principal.user.id))
    created_grants = [AgentDelegationGrant(tenant_id=principal.tenant_id, agent_token_id=token.id, user_id=principal.user.id, scope_key=g.scope_key, constraint_json=c, require_passphrase=g.require_passphrase, confirmed_in_web_at=_now(), is_enabled=True, revoked_at=None) for g, c in normalized_grants]
    db.add_all(created_grants)
    provider = await _resolve_provider_for_mount(db, principal.tenant_id, mount.model_provider_id)
    model = _model_summary(mount, provider, prepared_override)
    await record_audit(db, action='agent_hub.wizard_create', target_type='steward_mount', target_id=mount.id, actor_user_id=principal.user.id, tenant_id=principal.tenant_id, agent_token_id=token.id, detail_json={'name': mount.name, 'mount_scope': mount.mount_scope, 'runtime_type': mount.runtime_type, 'persona_id': str(mount.persona_id), 'persona_created': persona_created, 'model_provider_id': str(mount.model_provider_id) if mount.model_provider_id else None, 'model_source': model['source'], 'has_api_key': model['has_api_key'], 'api_key_masked': model['api_key_masked'], 'service_agent_token_id': str(token.id), 'agent_type': token.agent_type, 'allowed_scopes': allowed_scopes, 'entry_modes': list(mount.entry_modes_json or []), 'delegation_scopes': [g.scope_key for g in created_grants], 'delegation_grant_ids': [str(g.id) for g in created_grants]}, ip_address=principal.ip_address)
    await db.commit()
    return (await _serialize_mounts(db, principal, [mount]))[0]



router.include_router(_models_router)
router.include_router(_channels_router)

__all__ = [
    'router', 'AgentWizardRequest', 'WizardGrant', 'OVERRIDE_KEYS', 'MODEL_FIELDS',
    '_probe_openai_endpoint', '_get_mount', '_get_tenant', '_model_summary',
    'resolve_user_permissions', 'test_agent_model', 'test_my_model', 'bind_channel',
]
