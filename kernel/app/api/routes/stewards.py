"""SuperAdmin Web-only management for org personas, org_group mounts and group bindings."""
import json
import uuid
from datetime import datetime, timezone
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import Field
from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_agent_or_web_principal, get_mount_principal, require_permission, require_super_admin_web, require_web_session
from app.core.config import get_settings
from app.core.security import encrypt_secret
from app.core.tenant import get_current_tenant_id
from app.db.session import get_db
from app.models import AgentAssignment, AgentPersona, AgentToken, AiModelProvider, ChannelBinding, Drawer, StewardMount
from app.schemas.steward import GROUP_PLATFORMS, MAX_RUNTIME_BODY_BYTES, AgentPersonaCreate, AgentPersonaOut, AgentPersonaUpdate, ChannelBindingOut, ChannelBindingWrite, Contract, FeishuCommand, FeishuResult, PersonalPersonaCreate, PersonalPersonaUpdate, RuntimeChatRequest, StewardExport, StewardMountOut, StewardMountWrite, StewardResolveContextIn
from app.services.channel_schedule_bridge import request_turn
from app.services.audit_service import record_audit
from app.services.permission_service import AuthPrincipal, resolve_drawer_access
from app.services.model_gateway_service import RuntimeModelUnavailable, RuntimeUpstreamError, RuntimeUpstreamTimeout, call_runtime_model, resolve_runtime_model, validate_runtime_request
from app.services.steward_service import check_mount_quota, resolve_steward_context, touch_mount

router = APIRouter(prefix='/stewards', tags=['Steward Mounts'])


class HermesTurn(Contract):
    context: StewardResolveContextIn
    prompt: str = Field(min_length=1, max_length=4000)
    event_id: str = Field(min_length=1, max_length=180)


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _ensure_drawer_bindable(db: AsyncSession, principal: AuthPrincipal, drawer_id: uuid.UUID) -> Drawer:
    drawer = await db.scalar(select(Drawer).where(Drawer.tenant_id == principal.tenant_id, Drawer.id == drawer_id))
    if drawer is None or drawer.status != 'active':
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='目标抽屉不存在或已停用')
    if drawer.drawer_type == 'personal':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='禁止绑定个人私有抽屉')
    if drawer.drawer_type == 'collab' and drawer.owner_user_id != principal.user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='协同抽屉仅允许属主明确绑定')
    if drawer.drawer_type not in ('collab', 'company_public', 'department'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='该类型抽屉不可绑定')
    access = await resolve_drawer_access(db, principal.user, drawer)
    if not access.has_access or access.via_audit_ticket:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权绑定该抽屉（穿透工单不可用于挂载绑定）')
    return drawer


async def _ensure_org_persona(db: AsyncSession, persona_id: uuid.UUID, tenant_id: uuid.UUID | None = None) -> AgentPersona:
    stmt = select(AgentPersona).where(AgentPersona.id == persona_id)
    persona = await db.scalar(stmt.where(AgentPersona.tenant_id == tenant_id) if tenant_id is not None else stmt)
    if persona is None or persona.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='角色不存在')
    if persona.owner_scope != 'org_shared' or persona.owner_user_id is not None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='只能使用组织共享角色')
    if persona.status != 'active':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='角色已停用，禁止绑定挂载')
    return persona


async def _get_org_persona_for_update(db: AsyncSession, persona_id: uuid.UUID, tenant_id: uuid.UUID | None = None) -> AgentPersona:
    persona = await db.scalar(select(AgentPersona).where(AgentPersona.id == persona_id, AgentPersona.tenant_id == (tenant_id or get_current_tenant_id())))
    if persona is None or persona.deleted_at is not None or persona.owner_scope != 'org_shared' or persona.owner_user_id is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='角色不存在')
    return persona


async def _get_own_persona(db: AsyncSession, principal: AuthPrincipal, persona_id: uuid.UUID) -> AgentPersona:
    persona = await db.scalar(select(AgentPersona).where(AgentPersona.tenant_id == principal.tenant_id, AgentPersona.id == persona_id))
    if persona is None or persona.deleted_at is not None or persona.owner_scope != 'user_personal' or persona.owner_user_id != principal.user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='个人角色不存在')
    return persona


def _ensure_token_usable(token: AgentToken) -> None:
    if not token.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Agent Token 已停用')
    if token.expires_at is not None and token.expires_at <= _now():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Agent Token 已过期')


async def _validate_own_token(db: AsyncSession, principal: AuthPrincipal, token_id: uuid.UUID) -> AgentToken:
    token = await db.scalar(select(AgentToken).where(AgentToken.tenant_id == principal.tenant_id, AgentToken.id == token_id))
    if token is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Agent Token 不存在')
    if token.user_id != principal.user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='只能使用本人签发的专用 Agent Token')
    if token.token_kind != 'mount_runtime':
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='组织群挂载只能绑定“组织群挂载专用”凭证（mount_runtime）')
    _ensure_token_usable(token)
    return token


async def _ensure_org_mount_ref(db: AsyncSession, principal: AuthPrincipal, mount_id: uuid.UUID, label: str) -> StewardMount:
    mount = await db.scalar(select(StewardMount).where(StewardMount.tenant_id == principal.tenant_id, StewardMount.id == mount_id, StewardMount.deleted_at.is_(None)))
    if mount is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f'{label}不存在')
    if mount.mount_scope != 'org_group':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f'{label}必须是 org_group 组织群挂载')
    token = await db.scalar(select(AgentToken).where(AgentToken.tenant_id == principal.tenant_id, AgentToken.id == mount.service_agent_token_id))
    if token is None or token.user_id != principal.user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f'{label}的专用 Token 不属于当前管理员')
    return mount


async def _get_managed_mount(db: AsyncSession, principal: AuthPrincipal, mount_id: uuid.UUID) -> StewardMount:
    mount = await db.scalar(select(StewardMount).join(AgentToken, AgentToken.id == StewardMount.service_agent_token_id).where(StewardMount.tenant_id == principal.tenant_id, AgentToken.tenant_id == principal.tenant_id, StewardMount.id == mount_id, StewardMount.mount_scope == 'org_group', StewardMount.deleted_at.is_(None), AgentToken.user_id == principal.user.id))
    if mount is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='组织群管家挂载不存在')
    return mount


async def _get_group_binding(db: AsyncSession, principal: AuthPrincipal, binding_id: uuid.UUID) -> ChannelBinding:
    binding = await db.scalar(select(ChannelBinding).where(ChannelBinding.tenant_id == principal.tenant_id, ChannelBinding.id == binding_id))
    if binding is None or binding.platform not in GROUP_PLATFORMS:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='群通道绑定不存在')
    return binding


async def _flush_or_conflict(db: AsyncSession, detail: str) -> None:
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail) from exc


async def _validate_persona_refs(db: AsyncSession, principal: AuthPrincipal, body) -> None:
    if body.preferred_model_id is not None and await db.scalar(select(AiModelProvider.id).where(AiModelProvider.tenant_id == principal.tenant_id, AiModelProvider.id == body.preferred_model_id)) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='模型槽位不存在')
    for drawer_id in body.default_drawer_ids_json:
        await _ensure_drawer_bindable(db, principal, drawer_id)


def _apply_persona_content(p: AgentPersona, b) -> None:
    p.name, p.avatar, p.role_preset, p.system_prompt = b.name, b.avatar, b.role_preset, b.system_prompt
    p.bound_skill_ids_json, p.preferred_model_id = list(b.bound_skill_ids_json), b.preferred_model_id
    p.default_drawer_ids_json, p.allowed_extension_slots_json = [str(d) for d in b.default_drawer_ids_json], list(b.allowed_extension_slots_json)


def _persona_audit_detail(p: AgentPersona, **extra) -> dict:
    return {'owner_scope': p.owner_scope, 'owner_user_id': str(p.owner_user_id) if p.owner_user_id else None, 'name': p.name, 'role_preset': p.role_preset, 'default_drawer_ids': list(p.default_drawer_ids_json or []), 'status': p.status, **extra}


def _binding_audit_detail(b: ChannelBinding) -> dict:
    return {'platform': b.platform, 'external_chat_id': b.external_chat_id, 'bound_drawer_ids': list(b.bound_drawer_ids_json or []), 'primary_broadcaster_mount_id': str(b.primary_broadcaster_mount_id) if b.primary_broadcaster_mount_id else None, 'responder_mount_ids': list(b.responder_mount_ids_json or []), 'enabled': b.enabled}


async def _validate_binding_write(db: AsyncSession, principal: AuthPrincipal, body: ChannelBindingWrite) -> None:
    if body.platform not in GROUP_PLATFORMS:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='仅允许管理飞书群或企业微信群绑定')
    if body.external_identity_link_id is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='群绑定禁止关联外部身份')
    for drawer_id in body.bound_drawer_ids_json:
        await _ensure_drawer_bindable(db, principal, drawer_id)
    mounts = [await _ensure_org_mount_ref(db, principal, body.primary_broadcaster_mount_id, '主播报挂载')] if body.primary_broadcaster_mount_id is not None else []
    mounts.extend([await _ensure_org_mount_ref(db, principal, mid, '响应角色挂载') for mid in body.responder_mount_ids_json])
    if any((m.runtime_type == 'self_runtime') != (body.owner_mode == 'self_runtime') for m in mounts):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='群绑定的 owner_mode 与所引用挂载的 runtime_type 不一致')


async def _validate_mount_model_refs(db: AsyncSession, principal: AuthPrincipal, body: StewardMountWrite) -> None:
    if body.model_provider_id is not None and await db.scalar(select(AiModelProvider.id).where(AiModelProvider.tenant_id == principal.tenant_id, AiModelProvider.id == body.model_provider_id)) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='模型配置不存在')


def _prepare_model_override(raw: dict | None, existing: dict | None = None) -> dict:
    data = dict(raw or {})
    plain_key = data.pop('api_key', None)
    data.pop('api_key_encrypted', None)
    cleaned = {k: v for k, v in data.items() if k in {'model_id', 'base_url', 'api_protocol', 'temperature', 'max_tokens', 'top_p'}}
    encrypted = encrypt_secret(plain_key.strip()) if isinstance(plain_key, str) and plain_key.strip() else (existing or {}).get('api_key_encrypted', '')
    if encrypted:
        cleaned['api_key_encrypted'] = encrypted
    return cleaned


async def _ensure_runtime_compatible_bindings(db: AsyncSession, mount_id: uuid.UUID, runtime_type: str) -> None:
    for b in (await db.scalars(select(ChannelBinding).where(ChannelBinding.platform.in_(GROUP_PLATFORMS), ChannelBinding.tenant_id == get_current_tenant_id()))).all():
        if (b.primary_broadcaster_mount_id == mount_id or str(mount_id) in (b.responder_mount_ids_json or [])) and (b.owner_mode == 'self_runtime') != (runtime_type == 'self_runtime'):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='挂载 runtime_type 与现有群绑定的 owner_mode 不一致')


async def _save_persona_audit(db: AsyncSession, principal: AuthPrincipal, persona: AgentPersona, action: str, **extra) -> AgentPersonaOut:
    await record_audit(db, action=action, target_type='agent_persona', actor_user_id=principal.user.id, target_id=persona.id, detail_json=_persona_audit_detail(persona, **extra), ip_address=principal.ip_address)
    await db.commit()
    return AgentPersonaOut.model_validate(persona)


@router.get('/personas', response_model=list[AgentPersonaOut])
async def list_personas(principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    require_super_admin_web(principal)
    return [AgentPersonaOut.model_validate(r) for r in (await db.scalars(select(AgentPersona).where(AgentPersona.tenant_id == principal.tenant_id, AgentPersona.owner_scope == 'org_shared', AgentPersona.owner_user_id.is_(None), AgentPersona.deleted_at.is_(None)).order_by(AgentPersona.name, AgentPersona.id))).all()]


@router.post('/personas', response_model=AgentPersonaOut, status_code=status.HTTP_201_CREATED)
async def create_persona(body: AgentPersonaCreate, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    require_super_admin_web(principal)
    if body.owner_scope != 'org_shared' or body.owner_user_id is not None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='本接口仅登记组织共享角色，个人角色由员工本人维护')
    await _validate_persona_refs(db, principal, body)
    p = AgentPersona(owner_scope='org_shared', owner_user_id=None, status='active')
    _apply_persona_content(p, body)
    db.add(p)
    await db.flush()
    return await _save_persona_audit(db, principal, p, 'steward.persona_create')


@router.put('/personas/{persona_id}', response_model=AgentPersonaOut)
async def update_persona(persona_id: uuid.UUID, body: AgentPersonaUpdate, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    require_super_admin_web(principal)
    p = await _get_org_persona_for_update(db, persona_id, principal.tenant_id)
    await _validate_persona_refs(db, principal, body)
    _apply_persona_content(p, body)
    p.status = body.status
    return await _save_persona_audit(db, principal, p, 'steward.persona_update')


@router.delete('/personas/{persona_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_persona(persona_id: uuid.UUID, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    require_super_admin_web(principal)
    p = await _get_org_persona_for_update(db, persona_id, principal.tenant_id)
    p.status, p.deleted_at = 'disabled', _now()
    await _save_persona_audit(db, principal, p, 'steward.persona_delete', deleted=True)


@router.get('/personas/mine', response_model=list[AgentPersonaOut])
async def list_my_personas(principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    return [AgentPersonaOut.model_validate(r) for r in (await db.scalars(select(AgentPersona).where(AgentPersona.tenant_id == principal.tenant_id, AgentPersona.owner_scope == 'user_personal', AgentPersona.owner_user_id == principal.user.id, AgentPersona.deleted_at.is_(None)).order_by(AgentPersona.name, AgentPersona.id))).all()]


@router.post('/personas/mine', response_model=AgentPersonaOut, status_code=status.HTTP_201_CREATED)
async def create_my_persona(body: PersonalPersonaCreate, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    await _validate_persona_refs(db, principal, body)
    p = AgentPersona(owner_scope='user_personal', owner_user_id=principal.user.id, status='active')
    _apply_persona_content(p, body)
    db.add(p)
    await db.flush()
    return await _save_persona_audit(db, principal, p, 'steward.persona_create')


@router.put('/personas/mine/{persona_id}', response_model=AgentPersonaOut)
async def update_my_persona(persona_id: uuid.UUID, body: PersonalPersonaUpdate, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    p = await _get_own_persona(db, principal, persona_id)
    await _validate_persona_refs(db, principal, body)
    _apply_persona_content(p, body)
    p.status = body.status
    return await _save_persona_audit(db, principal, p, 'steward.persona_update')


@router.delete('/personas/mine/{persona_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_my_persona(persona_id: uuid.UUID, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    p = await _get_own_persona(db, principal, persona_id)
    p.status, p.deleted_at = 'disabled', _now()
    await _save_persona_audit(db, principal, p, 'steward.persona_delete', deleted=True)


@router.get('/personas/authorized', response_model=list[AgentPersonaOut])
async def list_authorized_personas(principal: AuthPrincipal = Depends(get_agent_or_web_principal), db: AsyncSession = Depends(get_db)):
    if principal.mount_id is not None:
        if principal.agent_token is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='挂载角色授权不可用')
        if await db.scalar(select(AgentAssignment.id).where(AgentAssignment.tenant_id == principal.tenant_id, AgentAssignment.mount_id == principal.mount_id, AgentAssignment.user_id == principal.user.id)) is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='Agent 尚未分配给当前员工')
        persona = await db.scalar(select(AgentPersona).join(StewardMount, StewardMount.persona_id == AgentPersona.id).where(AgentPersona.tenant_id == principal.tenant_id, StewardMount.tenant_id == principal.tenant_id, StewardMount.id == principal.mount_id, StewardMount.deleted_at.is_(None), StewardMount.status == 'active', StewardMount.service_agent_token_id == principal.agent_token.id, AgentPersona.status == 'active', AgentPersona.deleted_at.is_(None), or_(and_(StewardMount.mount_scope == 'org_group', AgentPersona.owner_scope == 'org_shared', AgentPersona.owner_user_id.is_(None)), and_(StewardMount.mount_scope.in_(('user_personal_hosted', 'user_personal_byo')), AgentPersona.owner_scope == 'user_personal', AgentPersona.owner_user_id == principal.user.id))).execution_options(populate_existing=True))
        if persona is None or (principal.agent_token.expires_at is not None and principal.agent_token.expires_at <= _now()):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='挂载角色不可用或未授权')
        return [AgentPersonaOut.model_validate(persona)]
    rows = (await db.scalars(select(AgentPersona).where(AgentPersona.tenant_id == principal.tenant_id, AgentPersona.status == 'active', AgentPersona.deleted_at.is_(None), or_(and_(AgentPersona.owner_scope == 'org_shared', AgentPersona.owner_user_id.is_(None)), and_(AgentPersona.owner_scope == 'user_personal', AgentPersona.owner_user_id == principal.user.id))).order_by(AgentPersona.name, AgentPersona.id))).all()
    return [AgentPersonaOut.model_validate(r) for r in rows]


@router.get('/mounts', response_model=list[StewardMountOut])
async def list_mounts(principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    require_super_admin_web(principal)
    return [StewardMountOut.model_validate(r) for r in (await db.scalars(select(StewardMount).join(AgentToken, AgentToken.id == StewardMount.service_agent_token_id).where(StewardMount.tenant_id == principal.tenant_id, AgentToken.tenant_id == principal.tenant_id, StewardMount.mount_scope == 'org_group', StewardMount.deleted_at.is_(None), AgentToken.user_id == principal.user.id).order_by(StewardMount.name, StewardMount.id))).all()]


@router.post('/mounts', response_model=StewardMountOut, status_code=status.HTTP_201_CREATED)
async def create_mount(body: StewardMountWrite, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    require_super_admin_web(principal)
    if body.mount_scope != 'org_group':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='本接口仅管理 org_group 组织群挂载')
    await _ensure_org_persona(db, body.persona_id, principal.tenant_id)
    await _validate_own_token(db, principal, body.service_agent_token_id)
    await _validate_mount_model_refs(db, principal, body)
    if await db.scalar(select(StewardMount.id).where(StewardMount.tenant_id == principal.tenant_id, StewardMount.service_agent_token_id == body.service_agent_token_id, StewardMount.deleted_at.is_(None))) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该专用 Token 已绑定其他管家挂载')
    await check_mount_quota(db, principal)
    mount = StewardMount(name=body.name, mount_scope='org_group', runtime_type=body.runtime_type, persona_id=body.persona_id, service_agent_token_id=body.service_agent_token_id, owner_user_id=None, model_provider_id=body.model_provider_id, model_override_json=_prepare_model_override(body.model_override_json), entry_modes_json=list(body.entry_modes_json), allowed_scopes_json=list(body.allowed_scopes_json), allowed_extension_slots_json=list(body.allowed_extension_slots_json), status=body.status)
    db.add(mount)
    await _flush_or_conflict(db, '该专用 Token 已绑定其他管家挂载')
    db.add(AgentAssignment(tenant_id=principal.tenant_id, mount_id=mount.id, user_id=principal.user.id, role='owner', assigned_by=principal.user.id))
    await db.flush()
    await record_audit(db, action='steward.mount_create', target_type='steward_mount', actor_user_id=principal.user.id, target_id=mount.id, detail_json={'name': mount.name, 'mount_scope': mount.mount_scope, 'runtime_type': mount.runtime_type, 'persona_id': str(mount.persona_id), 'service_agent_token_id': str(mount.service_agent_token_id), 'allowed_scopes': list(mount.allowed_scopes_json or []), 'status': mount.status}, ip_address=principal.ip_address)
    await db.commit()
    return StewardMountOut.model_validate(mount)


@router.put('/mounts/{mount_id}', response_model=StewardMountOut)
async def update_mount(mount_id: uuid.UUID, body: StewardMountWrite, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    require_super_admin_web(principal)
    mount = await _get_managed_mount(db, principal, mount_id)
    if body.mount_scope != 'org_group':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='本接口仅管理 org_group 组织群挂载')
    if body.service_agent_token_id != mount.service_agent_token_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='PUT 不得更换挂载绑定的专用 Token')
    if body.status == 'active':
        token = await db.scalar(select(AgentToken).where(AgentToken.tenant_id == principal.tenant_id, AgentToken.id == mount.service_agent_token_id))
        if token is None or token.user_id != principal.user.id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='只能使用本人签发的专用 Agent Token')
        if token.token_kind != 'mount_runtime':
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='挂载绑定的凭证类型必须为 mount_runtime')
        _ensure_token_usable(token)
    if body.runtime_type != mount.runtime_type:
        await _ensure_runtime_compatible_bindings(db, mount.id, body.runtime_type)
    await _ensure_org_persona(db, body.persona_id, principal.tenant_id)
    await _validate_mount_model_refs(db, principal, body)
    mount.name, mount.runtime_type, mount.persona_id = body.name, body.runtime_type, body.persona_id
    if 'model_provider_id' in body.model_fields_set:
        mount.model_provider_id = body.model_provider_id
    if 'model_override_json' in body.model_fields_set:
        mount.model_override_json = _prepare_model_override(body.model_override_json, mount.model_override_json)
    if 'entry_modes_json' in body.model_fields_set:
        mount.entry_modes_json = list(body.entry_modes_json)
    mount.allowed_scopes_json, mount.allowed_extension_slots_json, mount.status = list(body.allowed_scopes_json), list(body.allowed_extension_slots_json), body.status
    await record_audit(db, action='steward.mount_update', target_type='steward_mount', actor_user_id=principal.user.id, target_id=mount.id, detail_json={'name': mount.name, 'runtime_type': mount.runtime_type, 'persona_id': str(mount.persona_id), 'allowed_scopes': list(mount.allowed_scopes_json or []), 'status': mount.status}, ip_address=principal.ip_address)
    await db.commit()
    return StewardMountOut.model_validate(mount)


@router.delete('/mounts/{mount_id}', status_code=status.HTTP_204_NO_CONTENT)
async def disable_mount(mount_id: uuid.UUID, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    require_super_admin_web(principal)
    mount = await _get_managed_mount(db, principal, mount_id)
    mount.status = 'disabled'
    await record_audit(db, action='steward.mount_disable', target_type='steward_mount', actor_user_id=principal.user.id, target_id=mount.id, detail_json={'name': mount.name}, ip_address=principal.ip_address)
    await db.commit()


@router.post('/mounts/{mount_id}/feishu', response_model=FeishuResult)
async def manage_feishu(mount_id: uuid.UUID, request: Request, response: Response, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    require_super_admin_web(principal)
    mount = await _get_managed_mount(db, principal, mount_id)
    try:
        command = FeishuCommand.model_validate_json(await request.body())
    except ValueError:
        raise HTTPException(422, '请检查飞书操作、应用凭据或扫码会话') from None
    if mount.runtime_type != 'hermes' and command.action not in ('status', 'unlink'):
        raise HTTPException(400, '请使用 Hermes 组织群挂载')
    token = await db.scalar(select(AgentToken).where(AgentToken.tenant_id == principal.tenant_id, AgentToken.id == mount.service_agent_token_id))
    if command.action not in ('status', 'unlink', 'cancel'):
        _ensure_token_usable(token)
    config = get_settings()
    if len(config.internal_service_token) < 32:
        raise HTTPException(503, '请配置 INTERNAL_SERVICE_TOKEN 并启动 hermes-agent 服务')
    payload = command.model_dump(mode='json', exclude_none=True)
    if command.app_secret:
        payload['app_secret'] = command.app_secret.get_secret_value()
    headers, actor_id = {'X-Service-Token': config.internal_service_token, 'X-Mount-ID': str(mount_id), 'X-Token-Hash': token.token_hash if token else ''}, principal.user.id
    await db.commit()
    try:
        async with httpx.AsyncClient(timeout=35, trust_env=False) as client:
            result = await client.post(config.effective_hermes_url + '/manage', headers=headers, json=payload)
        if result.status_code != 200:
            messages = {401: '请核对两个服务的 INTERNAL_SERVICE_TOKEN', 403: '此 Hermes 服务的专用 Token 与当前挂载不匹配', 409: '关联状态已变化，请重新打开机器人设置', 410: '二维码或确认会话已失效，请重新开始', 422: '飞书未能验证机器人，请检查应用凭据、机器人能力和发布状态', 424: '无法读取群列表，请检查群信息权限和应用发布状态后刷新'}
            raise HTTPException(502, messages.get(result.status_code, '飞书服务暂不可用，请稍后重试'))
        output = FeishuResult.model_validate(result.json())
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, '无法连接 hermes-agent 服务，请检查配置') from None
    if command.action not in ('status', 'poll'):
        await record_audit(db, action=f'steward.feishu_{command.action}', target_type='steward_mount', actor_user_id=actor_id, target_id=mount_id, detail_json={'feishu_state': output.state})
        await db.commit()
    response.headers['Cache-Control'] = 'no-store'
    return output


@router.post('/mounts/{mount_id}/export', response_model=StewardExport)
async def export_mount(mount_id: uuid.UUID, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    require_super_admin_web(principal)
    mount = await _get_managed_mount(db, principal, mount_id)
    if mount.runtime_type not in ('hermes', 'muse'):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='仅 Hermes 或 Muse 挂载支持导出配置包')
    persona = await db.scalar(select(AgentPersona).where(AgentPersona.tenant_id == principal.tenant_id, AgentPersona.id == mount.persona_id))
    if persona is None or persona.status != 'active' or persona.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='绑定角色已停用或已删除，无法导出配置包')
    related = [b for b in (await db.scalars(select(ChannelBinding).where(ChannelBinding.tenant_id == principal.tenant_id, ChannelBinding.platform.in_(GROUP_PLATFORMS)).order_by(ChannelBinding.platform, ChannelBinding.external_chat_id))).all() if b.primary_broadcaster_mount_id == mount.id or str(mount.id) in (b.responder_mount_ids_json or [])]
    files = _build_export_files(mount, persona, related)
    await record_audit(db, action='steward.mount_export', target_type='steward_mount', actor_user_id=principal.user.id, target_id=mount.id, detail_json={'runtime_type': mount.runtime_type, 'files': sorted(files)}, ip_address=principal.ip_address)
    await db.commit()
    return StewardExport(mount_id=mount.id, runtime_type=mount.runtime_type, files=files)


def _apply_binding_fields(b: ChannelBinding, body: ChannelBindingWrite) -> None:
    b.platform, b.external_chat_id, b.external_identity_link_id, b.display_name = body.platform, body.external_chat_id, None, body.display_name
    b.bound_drawer_ids_json, b.owner_mode, b.primary_broadcaster_mount_id = [str(d) for d in body.bound_drawer_ids_json], body.owner_mode, body.primary_broadcaster_mount_id
    b.responder_mount_ids_json, b.max_agent_hops, b.realtime_broadcast_enabled = [str(m) for m in body.responder_mount_ids_json], body.max_agent_hops, body.realtime_broadcast_enabled
    b.allow_proactive_broadcast, b.throttle_window_minutes, b.overflow_policy = body.allow_proactive_broadcast, body.throttle_window_minutes, body.overflow_policy
    b.quiet_hours_json, b.urgent_bypass, b.allow_ingest_files, b.enabled = body.quiet_hours_json, body.urgent_bypass, body.allow_ingest_files, body.enabled


@router.get('/bindings', response_model=list[ChannelBindingOut])
async def list_bindings(principal: AuthPrincipal = Depends(require_web_session), _: AuthPrincipal = Depends(require_permission('admin.channels.manage')), db: AsyncSession = Depends(get_db)):
    return [ChannelBindingOut.model_validate(r) for r in (await db.scalars(select(ChannelBinding).where(ChannelBinding.tenant_id == principal.tenant_id, ChannelBinding.platform.in_(GROUP_PLATFORMS)).order_by(ChannelBinding.platform, ChannelBinding.external_chat_id))).all()]


@router.post('/bindings', response_model=ChannelBindingOut, status_code=status.HTTP_201_CREATED)
async def create_binding(body: ChannelBindingWrite, principal: AuthPrincipal = Depends(require_web_session), _: AuthPrincipal = Depends(require_permission('admin.channels.manage')), db: AsyncSession = Depends(get_db)):
    await _validate_binding_write(db, principal, body)
    if await db.scalar(select(ChannelBinding.id).where(ChannelBinding.tenant_id == principal.tenant_id, ChannelBinding.platform == body.platform, ChannelBinding.external_chat_id == body.external_chat_id)) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该平台的群聊已存在通道绑定')
    b = ChannelBinding()
    _apply_binding_fields(b, body)
    db.add(b)
    await _flush_or_conflict(db, '该平台的群聊已存在通道绑定')
    await record_audit(db, action='steward.binding_create', target_type='channel_binding', actor_user_id=principal.user.id, target_id=b.id, detail_json=_binding_audit_detail(b), ip_address=principal.ip_address)
    await db.commit()
    return ChannelBindingOut.model_validate(b)


@router.put('/bindings/{binding_id}', response_model=ChannelBindingOut)
async def update_binding(binding_id: uuid.UUID, body: ChannelBindingWrite, principal: AuthPrincipal = Depends(require_web_session), _: AuthPrincipal = Depends(require_permission('admin.channels.manage')), db: AsyncSession = Depends(get_db)):
    b = await _get_group_binding(db, principal, binding_id)
    await _validate_binding_write(db, principal, body)
    if await db.scalar(select(ChannelBinding.id).where(ChannelBinding.tenant_id == principal.tenant_id, ChannelBinding.platform == body.platform, ChannelBinding.external_chat_id == body.external_chat_id, ChannelBinding.id != b.id)) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该平台的群聊已存在通道绑定')
    _apply_binding_fields(b, body)
    await record_audit(db, action='steward.binding_update', target_type='channel_binding', actor_user_id=principal.user.id, target_id=b.id, detail_json=_binding_audit_detail(b), ip_address=principal.ip_address)
    await db.commit()
    return ChannelBindingOut.model_validate(b)


@router.delete('/bindings/{binding_id}', status_code=status.HTTP_204_NO_CONTENT)
async def disable_binding(binding_id: uuid.UUID, principal: AuthPrincipal = Depends(require_web_session), _: AuthPrincipal = Depends(require_permission('admin.channels.manage')), db: AsyncSession = Depends(get_db)):
    b = await _get_group_binding(db, principal, binding_id)
    b.enabled = False
    await record_audit(db, action='steward.binding_disable', target_type='channel_binding', actor_user_id=principal.user.id, target_id=b.id, detail_json={'platform': b.platform, 'external_chat_id': b.external_chat_id}, ip_address=principal.ip_address)
    await db.commit()


@router.get('/runtime/artifacts/{artifact_id}')
async def download_runtime_artifact(artifact_id: uuid.UUID, tid: uuid.UUID, uid: uuid.UUID, exp: int, sig: str, name: str = 'artifact.bin', mime: str = 'application/octet-stream'):
    """Serve a short-lived HMAC-signed sandbox artifact stored in MinIO (strictly UUID-scoped, no path traversal)."""
    from urllib.parse import quote
    from app.services.signed_link_service import verify_signed_artifact_token
    from app.services.storage_service import read_runtime_artifact
    if not verify_signed_artifact_token(artifact_id, tid, uid, exp, sig):
        raise HTTPException(403, '附件链接无效或已过期')
    try:
        data = await read_runtime_artifact(tid, artifact_id)
    except Exception:
        raise HTTPException(404, '附件不存在或已过期') from None
    safe_name = ''.join(ch for ch in (name or 'artifact.bin') if ch not in '/\\\r\n\x00"')[:120] or 'artifact.bin'
    safe_mime = mime if '/' in (mime or '') and '\r' not in mime and '\n' not in mime else 'application/octet-stream'
    return Response(content=data, media_type=safe_mime, headers={'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff', 'Content-Disposition': f"attachment; filename*=UTF-8''{quote(safe_name)}"})


@router.post('/runtime/turn')
async def enqueue_hermes_turn(body: HermesTurn, response: Response, db: AsyncSession = Depends(get_db), principal: AuthPrincipal = Depends(get_mount_principal)):
    response.headers['Cache-Control'] = 'no-store'
    return await request_turn(db, principal, body.context, body.prompt, body.event_id)


@router.post('/runtime/chat')
async def stewards_runtime_chat(request: Request, response: Response, db: AsyncSession = Depends(get_db), principal: AuthPrincipal = Depends(get_mount_principal)):
    """Limited model proxy for the current mount; keys never leave the hub."""
    response.headers['Cache-Control'] = 'no-store'
    actor_id, token_id, tenant_id, auth_mode, ip, mount_id = principal.user.id, principal.agent_token.id, principal.tenant_id, principal.auth_mode, principal.ip_address, principal.mount_id
    grant_id = None

    async def record_result(result: str, model_id: str | None = None) -> None:
        await record_audit(db, action='steward.runtime_chat', target_type='steward_mount', target_id=mount_id, tenant_id=tenant_id, actor_user_id=actor_id, agent_token_id=token_id, delegation_grant_id=grant_id, auth_mode=auth_mode, result=result, detail_json={'model_id': model_id} if model_id else {}, ip_address=ip)

    async def fail(exc: HTTPException, result: str, model_id: str | None = None) -> None:
        await db.rollback()
        await record_result(result, model_id)
        await db.commit()
        raise exc

    cl = request.headers.get('content-length')
    raw = b'' if (cl and cl.isdigit() and int(cl) > MAX_RUNTIME_BODY_BYTES) else await request.body()
    if not raw or len(raw) > MAX_RUNTIME_BODY_BYTES:
        await fail(HTTPException(422, '运行时请求格式不合法'), 'invalid_request')
    try:
        body = RuntimeChatRequest.model_validate_json(raw)
    except (ValueError, TypeError):
        await fail(HTTPException(422, '运行时请求格式不合法'), 'invalid_request')
    try:
        access = await resolve_steward_context(db, principal, body.context)
        grant_id = next(iter(access.grants_for('steward_resolve_context')))
    except HTTPException as exc:
        await fail(exc, 'denied_delegation')
    try:
        exposed_names = validate_runtime_request(body, access)
    except HTTPException as exc:
        await fail(exc, 'denied_delegation' if exc.status_code == 403 else 'invalid_request')
    try:
        mount = await db.scalar(select(StewardMount).where(StewardMount.tenant_id == tenant_id, StewardMount.id == mount_id, StewardMount.deleted_at.is_(None)).execution_options(populate_existing=True))
        if mount is None:
            raise HTTPException(403, '挂载、通道身份或 Web 授权不允许本次操作')
        model = await resolve_runtime_model(db, mount)
        if not model.is_local_private and await db.scalar(select(Drawer.id).where(Drawer.tenant_id == tenant_id, Drawer.id.in_(access.context.drawer_ids), Drawer.ai_privacy_mode == 'local_only')):
            raise HTTPException(403, '当前抽屉只允许本地模型')
    except HTTPException as exc:
        await fail(exc, 'denied_delegation')
    except RuntimeModelUnavailable:
        await fail(HTTPException(503, '当前挂载暂无可用模型'), 'no_model')
    try:
        reply = await call_runtime_model(model, body, access, exposed_names)
    except RuntimeUpstreamTimeout:
        await fail(HTTPException(504, '模型服务响应超时'), 'timeout', model.model_id)
    except RuntimeUpstreamError:
        await fail(HTTPException(502, '模型服务暂时不可用'), 'upstream_error', model.model_id)
    await touch_mount(db, mount_id)
    await record_result('success', model.model_id)
    await db.commit()
    return {'choices': [{'message': {'role': 'assistant', 'content': reply.content, **({'tool_calls': reply.tool_calls} if reply.tool_calls else {})}}]}


def _yaml_scalar(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _yaml_list(indent: str, key: str, values: list) -> list[str]:
    return [f'{indent}{key}: []'] if not values else [f'{indent}{key}:', *[f'{indent}  - {_yaml_scalar(str(v))}' for v in values]]


def _build_export_files(mount: StewardMount, persona: AgentPersona | None, bindings: list[ChannelBinding]) -> dict[str, str]:
    lines = ['# Enterprise Drawer Hub steward config (exported from Web console).', '# Never store the credential here: set DRAWER_AGENT_TOKEN in the runtime environment.', 'steward:', f'  mount_id: {_yaml_scalar(str(mount.id))}', f'  name: {_yaml_scalar(mount.name)}', f'  runtime_type: {mount.runtime_type}', f'  mount_scope: {mount.mount_scope}', f'  status: {mount.status}', '  token_env: DRAWER_AGENT_TOKEN', '  hub_url_env: DRAWER_HUB_URL', '  mcp_path: /api/v1/mcp', '  events_path: /api/v1/events/stream', *_yaml_list('  ', 'allowed_scopes', list(mount.allowed_scopes_json or [])), *_yaml_list('  ', 'extension_slots', list(mount.allowed_extension_slots_json or [])), *_yaml_list('  ', 'context_fields', ['platform', 'external_chat_id', 'sender_external_id', 'target_mount_id'])]
    if persona is not None:
        lines += ['persona:', f'  persona_id: {_yaml_scalar(str(persona.id))}', f'  name: {_yaml_scalar(persona.name)}', f'  role_preset: {persona.role_preset}']
    lines.append('bindings:' if bindings else 'bindings: []')
    for b in bindings:
        lines += [f'  - platform: {b.platform}', f'    external_chat_id: {_yaml_scalar(b.external_chat_id)}', f'    display_name: {_yaml_scalar(b.display_name)}', f"    enabled: {'true' if b.enabled else 'false'}", f'    owner_mode: {b.owner_mode}', f'    max_agent_hops: {b.max_agent_hops}', f"    allow_ingest_files: {'true' if b.allow_ingest_files else 'false'}", f"    realtime_broadcast_enabled: {'true' if b.realtime_broadcast_enabled else 'false'}", f"    primary_broadcaster: {'true' if b.primary_broadcaster_mount_id == mount.id else 'false'}", *_yaml_list('    ', 'bound_drawer_ids', list(b.bound_drawer_ids_json or []))]
    mcp_template = '\n'.join(['# Hermes / Muse MCP Streamable HTTP template.', '# The credential comes from the environment only; never paste a raw', '# token into this file, a URL or any log line.', 'mcp_servers:' if mount.runtime_type == 'hermes' else 'mcpServers:', '  drawer-hub:', '    # Trusted adapter must supply _meta.steward for every scoped tool call.', '    url: "${DRAWER_HUB_URL}/api/v1/mcp"', '    headers:', '      Authorization: "Bearer ${DRAWER_AGENT_TOKEN}"', 'steward:', '  resolve_tool: steward_resolve_context', '  meta_key: steward', '  context_fields: [platform, external_chat_id, sender_external_id, target_mount_id]'])
    cron_template = '\n'.join(['# Cron digest presets for org_group channels (read-only; group chats cannot approve).', "# Only the channel's primary broadcaster runs these jobs.", '# Every job must call steward_resolve_context first and replay the same four', '# fields in params._meta.steward on each following tools/call.', 'timezone: Asia/Shanghai', 'presets:', '  - id: morning-digest', '    schedule: "0 9 * * 1-5"', '    tool: drawer_recent_digest', '    arguments:', '      since_hours: 24', '      include_diff: true', '  - id: evening-digest', '    schedule: "0 18 * * 1-5"', '    tool: drawer_recent_digest', '    arguments:', '      since_hours: 8', '      include_diff: true'])
    skill = '\n'.join(['# 企业抽屉知识中枢 · 管家技能（导出配置包）', '', '1. 每轮对话先从可信通道事件取得 platform、external_chat_id、sender_external_id、target_mount_id 四字段，调用 steward_resolve_context；后续每个 tools/call 在 params._meta.steward 原样带回同样四字段，禁止模型编造或替换。', '2. 只使用 allowed_tools 中的工具，查询范围以 tool_drawer_ids 为准；群聊模式下禁止审批，未开启 allow_ingest_files 时禁止归档。', '3. 主播报者才可使用带四字段的受限 SSE 与 cron-presets.yaml 定时简报；实时事件收到后用 drawer_recent_digest 获取内容，不转发员工原始通知。', '4. 凭证仅从环境变量 DRAWER_AGENT_TOKEN 读取，仅放在 Authorization 头，禁止写入模板、日志或 URL；遇到 403 拒绝时提示管理员到 Web 端确认，不得绕过。'])
    return {'config.yaml': '\n'.join(lines) + '\n', 'mcp-config.template.yaml': mcp_template + '\n', 'cron-presets.yaml': cron_template + '\n', 'SKILL.md': skill + '\n'}
