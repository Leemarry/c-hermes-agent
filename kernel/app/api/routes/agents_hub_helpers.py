"""Schemas, validation, override sanitization, and mount serialization helpers for Agent Hub."""
import logging
import sys
import uuid
from datetime import datetime, timezone
from typing import Annotated, Literal
from urllib.parse import urlsplit
from fastapi import Depends, HTTPException, Request
from pydantic import AfterValidator, BaseModel, Field, SecretStr, StringConstraints, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import require_internal_service, require_web_session
from app.core.net_guard import validate_host_resolution
from app.core.redaction import redact_text
from app.core.security import decrypt_secret, encrypt_secret, mask_secret
from app.db.session import get_db
from app.models import (
    AgentAssignment, AgentChannelAccount, AgentDelegationGrant, AgentPersona, AgentToken,
    AiModelProvider, Drawer, StewardMount, Tenant, UserModelProfile,
)
from app.schemas.steward import Contract, EntryModes, Ids, Name, Names, RuntimeType, StewardScope
from app.services.admin_rbac_service import resolve_user_permissions
from app.services.permission_service import AuthPrincipal, resolve_drawer_access
from app.services.model_gateway_service import uses_private_provider


logger = logging.getLogger(__name__)
DB = Annotated[AsyncSession, Depends(get_db)]
Web = Annotated[AuthPrincipal, Depends(require_web_session)]
Svc = Annotated[None, Depends(require_internal_service)]
OVERRIDE_KEYS = {'model_id', 'base_url', 'api_protocol', 'temperature', 'max_tokens', 'top_p', 'profile_id', 'profile_name'}
RESPONSE_ONLY_OVERRIDE_KEYS = {'has_api_key', 'api_key_masked', 'api_key_encrypted'}
ACTIVE_CHANNEL_STATUSES = ('pending', 'connected', 'error')
RESERVING_CHANNEL_ACTIONS = ('scan', 'verify', 'confirm')
ROLE_PRESETS = Literal['default', 'pm', 'developer', 'designer', 'analyst', 'research', 'custom']
EXECUTION_AGENT_TYPES = Literal['hermes', 'muse', 'custom']
CHANNEL_PLATFORMS = {'feishu': 'feishu', 'feishu_group': 'feishu', 'feishu_bot': 'feishu', 'lark': 'feishu', 'weixin': 'weixin', 'wechat': 'weixin', 'weixin_dm': 'weixin'}
MODEL_FIELDS = ('model_id', 'base_url', 'api_protocol', 'temperature', 'max_tokens', 'top_p')


def _unique(values: list) -> list:
    if len(values) != len(set(values)):
        raise ValueError('列表不允许重复项')
    return values


ScopeList = Annotated[list[StewardScope], AfterValidator(_unique)]
ModelOverrideKeys = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _err(code: int, detail: str) -> HTTPException:
    return HTTPException(status_code=code, detail=detail)


class WizardGrant(Contract):
    scope_key: ModelOverrideKeys
    constraint_json: dict = Field(default_factory=dict)
    require_passphrase: bool = False
    drawer_ids: list[uuid.UUID] | None = None


class AgentWizardRequest(Contract):
    name: Name
    mount_scope: Literal['org_group', 'user_personal_hosted', 'user_personal_byo'] = 'user_personal_hosted'
    runtime_type: RuntimeType | None = None
    persona_id: uuid.UUID | None = None
    persona_name: Name | None = None
    avatar: str = Field(default='', max_length=512)
    role_preset: ROLE_PRESETS = 'default'
    system_prompt: str = ''
    bound_skill_ids_json: Names = Field(default_factory=list)
    preferred_model_id: uuid.UUID | None = None
    default_drawer_ids_json: Ids = Field(default_factory=list)
    allowed_extension_slots_json: Names = Field(default_factory=list)
    model_provider_id: uuid.UUID | None = None
    personal_model_id: uuid.UUID | None = None
    model_override_json: dict = Field(default_factory=dict)
    entry_modes_json: EntryModes = Field(default_factory=lambda: ['dm', 'group'])
    allowed_scopes_json: ScopeList = Field(default_factory=list)
    delegation_grants: list[WizardGrant] = Field(default_factory=list)
    confirmed_in_web: bool = False
    token_name: Name | None = None
    token_agent_type: EXECUTION_AGENT_TYPES | None = None
    token_expires_days: int | None = Field(default=365, ge=1, le=3650)
    status: Literal['active', 'disabled'] = 'active'

    @model_validator(mode='after')
    def check_mount_runtime(self):
        if self.runtime_type is None:
            self.runtime_type = 'self_runtime' if self.mount_scope == 'user_personal_hosted' else 'hermes'
        if self.mount_scope != 'org_group' and (self.mount_scope == 'user_personal_hosted') != (self.runtime_type == 'self_runtime'):
            raise ValueError('个人托管与自备运行时不匹配')
        return self


class AgentModelUpdate(Contract):
    model_provider_id: uuid.UUID | None = None
    personal_model_id: uuid.UUID | None = None
    model_override_json: dict | None = None
    model_id: str | None = Field(default=None, min_length=1, max_length=160)
    base_url: str | None = Field(default=None, min_length=4, max_length=512)
    api_protocol: Literal['openai_chat', 'openai_responses'] | None = None
    api_key: SecretStr | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1, le=200000)
    top_p: float | None = Field(default=None, ge=0, le=1)
    clear_api_key: bool = False


class UserModelProfileWrite(Contract):
    name: Name
    base_url: str = Field(min_length=4, max_length=512)
    model_id: str = Field(min_length=1, max_length=160)
    api_protocol: Literal['openai_chat', 'openai_responses'] = 'openai_chat'
    api_key: SecretStr | None = None
    clear_api_key: bool = False
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1, le=200000)


class UserModelProfileTest(Contract):
    profile_id: uuid.UUID | None = None
    base_url: str | None = Field(default=None, min_length=4, max_length=512)
    model_id: str | None = Field(default=None, min_length=1, max_length=160)
    api_protocol: Literal['openai_chat', 'openai_responses'] | None = None
    api_key: SecretStr | None = None


class AssignmentWrite(Contract):
    user_id: uuid.UUID
    role: Literal['member', 'owner', 'admin'] = 'member'


def _mask_encrypted(encrypted: str | None) -> tuple[bool, str | None]:
    if not encrypted:
        return (False, None)
    try:
        return (True, mask_secret(decrypt_secret(str(encrypted))))
    except Exception:
        return (True, '****')


def _decrypt_safe(encrypted: str | None) -> str:
    if not encrypted:
        return ''
    try:
        return decrypt_secret(str(encrypted))
    except Exception:
        return ''


async def _parse_json_model(request: Request, model_cls: type[BaseModel], detail: str, *, max_bytes: int = 1000000, allow_empty: bool = False):
    raw_body = await request.body()
    if len(raw_body) > max_bytes:
        raise _err(422, '请求参数不合法')
    try:
        return model_cls() if allow_empty and not raw_body.strip() else model_cls.model_validate_json(raw_body)
    except ValueError:
        raise _err(422, detail) from None


async def _get_tenant(db: AsyncSession, tenant_id: uuid.UUID, *, lock: bool = False) -> Tenant:
    stmt = select(Tenant).where(Tenant.id == tenant_id)
    tenant = await db.scalar(stmt.with_for_update() if lock else stmt)
    if tenant is None or tenant.status != 'active':
        raise _err(403, '租户不存在或已停用')
    return tenant


async def _default_provider(db: AsyncSession, tenant_id: uuid.UUID) -> AiModelProvider | None:
    return await db.scalar(select(AiModelProvider).where(AiModelProvider.tenant_id == tenant_id, AiModelProvider.capability_slot == 'text_llm').order_by(AiModelProvider.is_default.desc(), AiModelProvider.updated_at.desc()).limit(1))


async def _resolve_provider_for_mount(db: AsyncSession, tenant_id: uuid.UUID, provider_id: uuid.UUID | None) -> AiModelProvider | None:
    if provider_id is not None:
        return await db.scalar(select(AiModelProvider).where(AiModelProvider.tenant_id == tenant_id, AiModelProvider.id == provider_id))
    return await _default_provider(db, tenant_id)


async def _ensure_provider_exists(db: AsyncSession, tenant_id: uuid.UUID, provider_id: uuid.UUID | None) -> None:
    if provider_id is not None and await db.scalar(select(AiModelProvider.id).where(AiModelProvider.tenant_id == tenant_id, AiModelProvider.id == provider_id)) is None:
        raise _err(404, '模型配置不存在')


async def _ensure_ssrf_safe(db: AsyncSession, principal: AuthPrincipal, base_url: str) -> None:
    hub_mod = sys.modules.get('app.api.routes.agents_hub')
    perm_fn = getattr(hub_mod, 'resolve_user_permissions', resolve_user_permissions) if hub_mod is not None else resolve_user_permissions
    perms = await perm_fn(db, principal.user)
    if principal.user.global_role != 'super_admin' and 'admin.models.manage' not in perms:
        parts = urlsplit(base_url)
        port = parts.port or (443 if parts.scheme == 'https' else 80)
        try:
            await validate_host_resolution(parts.hostname or '', port, allow_private=False)
        except ValueError:
            raise _err(400, '仅模型管理员可探测内网或本机模型地址，请使用公网模型地址') from None


async def _assignment_for(db: AsyncSession, tenant_id: uuid.UUID, mount_id: uuid.UUID, user_id: uuid.UUID) -> AgentAssignment | None:
    return await db.scalar(select(AgentAssignment).where(AgentAssignment.tenant_id == tenant_id, AgentAssignment.mount_id == mount_id, AgentAssignment.user_id == user_id))


async def _get_mount(db: AsyncSession, principal: AuthPrincipal, mount_id: uuid.UUID, *, manage: bool = False, lock: bool = False) -> StewardMount:
    stmt = select(StewardMount).where(StewardMount.tenant_id == principal.tenant_id, StewardMount.id == mount_id, StewardMount.deleted_at.is_(None))
    mount = await db.scalar(stmt.with_for_update() if lock else stmt)
    if mount is None:
        raise _err(404, 'Agent 不存在')
    assignment = await _assignment_for(db, principal.tenant_id, mount_id, principal.user.id)
    is_owner = mount.owner_user_id == principal.user.id or (assignment is not None and assignment.role in ('owner', 'admin')) or principal.user.global_role == 'super_admin'
    if manage:
        if not is_owner:
            raise _err(403, '仅 Agent 拥有者或管理员可配置')
    elif mount.owner_user_id != principal.user.id and assignment is None:
        raise _err(403, '无权查看该 Agent')
    return mount


async def _validate_drawer_ids(db: AsyncSession, principal: AuthPrincipal, drawer_ids: list[uuid.UUID], *, allow_personal: bool) -> None:
    unique_ids = list(dict.fromkeys(drawer_ids))
    if not unique_ids:
        return
    rows = (await db.scalars(select(Drawer).where(Drawer.tenant_id == principal.tenant_id, Drawer.id.in_(unique_ids)))).all()
    by_id = {row.id: row for row in rows}
    for drawer_id in unique_ids:
        drawer = by_id.get(drawer_id)
        if drawer is None or drawer.status != 'active':
            raise _err(404, '目标抽屉不存在或已停用')
        if not allow_personal and drawer.drawer_type == 'personal':
            raise _err(403, '组织 Agent 不可选择个人私有抽屉')
        access = await resolve_drawer_access(db, principal.user, drawer)
        if not access.has_access or access.via_audit_ticket:
            raise _err(403, '无权访问所选抽屉')


def _validate_url(value: object) -> str:
    text = value.strip() if isinstance(value, str) else ''
    parts = urlsplit(text) if 4 <= len(text) <= 512 else None
    if not parts or parts.scheme not in ('http', 'https') or not parts.hostname or parts.username is not None or parts.password is not None or parts.query or parts.fragment:
        raise _err(400, '模型地址不合法')
    return text


def _check_num(value: object, low: float, high: float, label: str, *, integer: bool = False) -> int | float:
    if isinstance(value, bool) or not isinstance(value, int if integer else (int, float)):
        raise _err(400, f'{label} 参数不合法')
    num = value if integer else float(value)
    if not low <= num <= high:
        raise _err(400, f'{label} 参数不合法')
    return num


def _validate_override_values(raw: dict) -> dict:
    if set(raw) - OVERRIDE_KEYS - {'api_key'} - RESPONSE_ONLY_OVERRIDE_KEYS:
        raise _err(400, '模型覆盖参数包含不支持的字段')
    cleaned: dict = {}
    for key, value in raw.items():
        if key not in OVERRIDE_KEYS or value is None:
            continue
        if key == 'model_id':
            if not isinstance(value, str) or not 1 <= len(value.strip()) <= 160:
                raise _err(400, '模型 ID 参数不合法')
            cleaned[key] = value.strip()
        elif key == 'base_url':
            cleaned[key] = _validate_url(value)
        elif key == 'api_protocol':
            if value not in ('openai_chat', 'openai_responses'):
                raise _err(400, 'API 协议参数不合法')
            cleaned[key] = value
        elif key == 'temperature':
            cleaned[key] = _check_num(value, 0, 2, 'temperature')
        elif key == 'max_tokens':
            cleaned[key] = _check_num(value, 1, 200000, 'max_tokens', integer=True)
        elif key == 'top_p':
            cleaned[key] = _check_num(value, 0, 1, 'top_p')
        elif key in ('profile_id', 'profile_name'):
            if not isinstance(value, str) or len(value.strip()) > 120:
                raise _err(400, '自定义模型标识参数不合法')
            if value.strip():
                cleaned[key] = value.strip()
    return cleaned


def _require_private_key_allowed(allow_private_key: bool) -> None:
    if not allow_private_key:
        raise _err(403, '租户策略禁止使用私有模型 Key')


def _prepare_model_override(raw: dict | None, existing: dict | None = None, *, allow_private_key: bool, preserve_existing_key: bool = True) -> dict:
    if raw is not None and not isinstance(raw, dict):
        raise _err(400, '模型覆盖参数不合法')
    data = dict(raw or {})
    plain_key = data.get('api_key')
    cleaned = _validate_override_values(data)
    encrypted = existing.get('api_key_encrypted') if preserve_existing_key and isinstance(existing, dict) and isinstance(existing.get('api_key_encrypted'), str) else ''
    if plain_key is not None:
        if not isinstance(plain_key, str):
            raise _err(400, '私有模型 Key 参数不合法')
        if plain_key.strip() and '****' not in plain_key:
            _require_private_key_allowed(allow_private_key)
            encrypted = encrypt_secret(plain_key.strip())
    if encrypted:
        cleaned['api_key_encrypted'] = encrypted
    return cleaned


def _merge_override_input(body: AgentModelUpdate) -> dict:
    raw = dict(body.model_override_json or {})
    for field in MODEL_FIELDS:
        if (val := getattr(body, field)) is not None:
            raw[field] = val
    if body.api_key is not None:
        raw['api_key'] = body.api_key.get_secret_value()
    if body.clear_api_key and 'api_key' in raw:
        raise _err(400, '不可同时提交清空与新的私有 Key')
    return raw


def _sanitize_override(override: dict | None) -> tuple[dict, bool, str | None]:
    data = override if isinstance(override, dict) else {}
    cleaned = {k: v for k, v in data.items() if k in OVERRIDE_KEYS}
    has_key, masked = _mask_encrypted(data.get('api_key_encrypted'))
    return (cleaned, has_key, masked)


def _model_summary(mount: StewardMount, provider: AiModelProvider | None, override: dict | None) -> dict:
    clean, override_has_key, override_mask = _sanitize_override(override)
    provider_has_key, provider_mask = _mask_encrypted(provider.api_key_encrypted if provider else None)
    has_override = any(k in clean for k in ('model_id', 'base_url', 'api_protocol'))
    if mount.model_provider_id is not None and provider is not None:
        source = 'mount_provider'
    elif has_override or override_has_key:
        source = 'mount_override'
    elif provider is not None:
        source = 'tenant_default'
    else:
        source = 'none'
    ov_json = {**clean, 'has_api_key': override_has_key, **({'api_key_masked': override_mask} if override_mask else {})}
    summary: dict = {
        'provider_id': provider.id if provider else None, 'provider_key': provider.provider_key if provider else None,
        'display_name': clean.get('profile_name') if source == 'mount_override' and clean.get('profile_name') else (provider.display_name if provider else None),
        'personal_model_id': clean.get('profile_id') if source == 'mount_override' else None,
        'personal_model_name': clean.get('profile_name') if source == 'mount_override' else None,
        'base_url': provider.base_url if provider else None, 'api_protocol': provider.api_protocol if provider else None,
        'model_id': provider.model_id if provider else None, 'model_name': provider.model_name if provider else None,
        'capability_slot': provider.capability_slot if provider else None, 'supports_vision': provider.supports_vision if provider else None,
        'is_local_private': uses_private_provider(provider, override), 'is_default': provider.is_default if provider else None,
        'source': source, 'parameters': {k: clean[k] for k in ('temperature', 'max_tokens', 'top_p') if k in clean},
        'has_api_key': override_has_key or provider_has_key, 'api_key_masked': override_mask if override_has_key else provider_mask,
        'model_override_json': ov_json,
    }
    for key in ('model_id', 'base_url', 'api_protocol'):
        if key in clean:
            summary[key] = clean[key]
    return summary


def _serialize_persona(p: AgentPersona) -> dict:
    return {'id': p.id, 'owner_scope': p.owner_scope, 'owner_user_id': p.owner_user_id, 'name': p.name, 'avatar': p.avatar, 'role_preset': p.role_preset, 'system_prompt': p.system_prompt, 'bound_skill_ids_json': list(p.bound_skill_ids_json or []), 'preferred_model_id': p.preferred_model_id, 'default_drawer_ids_json': list(p.default_drawer_ids_json or []), 'allowed_extension_slots_json': list(p.allowed_extension_slots_json or []), 'status': p.status}


def _serialize_channel(a: AgentChannelAccount) -> dict:
    return {'id': a.id, 'mount_id': a.mount_id, 'platform': a.platform, 'account_label': a.account_label, 'status': a.status, 'external_app_id': a.external_app_id, 'has_credentials': bool(a.credentials_encrypted), 'last_heartbeat_at': a.last_heartbeat_at, 'last_error': redact_text(a.last_error or '') or None, 'created_at': a.created_at, 'updated_at': a.updated_at}


def _serialize_assignment(a: AgentAssignment) -> dict:
    return {'id': a.id, 'mount_id': a.mount_id, 'user_id': a.user_id, 'role': a.role, 'assigned_by': a.assigned_by, 'created_at': a.created_at}


def _serialize_user_model(row: UserModelProfile) -> dict:
    has_key, masked = _mask_encrypted(row.api_key_encrypted)
    return {'id': row.id, 'name': row.name, 'base_url': row.base_url, 'model_id': row.model_id, 'api_protocol': row.api_protocol, 'temperature': row.temperature, 'max_tokens': row.max_tokens, 'has_api_key': has_key, 'api_key_masked': masked, 'created_at': row.created_at, 'updated_at': row.updated_at}


def _override_from_profile(profile: UserModelProfile) -> dict:
    data: dict = {'base_url': profile.base_url, 'model_id': profile.model_id, 'api_protocol': profile.api_protocol, 'profile_id': str(profile.id), 'profile_name': profile.name}
    for key in ('temperature', 'max_tokens', 'api_key_encrypted'):
        if (val := getattr(profile, key)) is not None and val != '':
            data[key] = val
    return data


async def _serialize_mounts(db: AsyncSession, principal: AuthPrincipal, mounts: list[StewardMount]) -> list[dict]:
    if not mounts:
        return []
    tid = principal.tenant_id
    mount_ids = [m.id for m in mounts]
    persona_ids = {m.persona_id for m in mounts}
    token_ids = {m.service_agent_token_id for m in mounts}
    persona_map = {r.id: r for r in (await db.scalars(select(AgentPersona).where(AgentPersona.tenant_id == tid, AgentPersona.id.in_(persona_ids)))).all()}
    token_map = {r.id: r for r in (await db.scalars(select(AgentToken).where(AgentToken.tenant_id == tid, AgentToken.id.in_(token_ids)))).all()}
    providers = (await db.scalars(select(AiModelProvider).where(AiModelProvider.tenant_id == tid).order_by(AiModelProvider.is_default.desc(), AiModelProvider.updated_at.desc(), AiModelProvider.id))).all()
    provider_map = {r.id: r for r in providers}
    default_providers: dict[str, AiModelProvider] = {}
    for row in providers:
        default_providers.setdefault(row.capability_slot, row)
    account_map: dict[uuid.UUID, list[AgentChannelAccount]] = {}
    for acc in (await db.scalars(select(AgentChannelAccount).where(AgentChannelAccount.tenant_id == tid, AgentChannelAccount.mount_id.in_(mount_ids)).order_by(AgentChannelAccount.platform, AgentChannelAccount.created_at))).all():
        account_map.setdefault(acc.mount_id, []).append(acc)
    assignment_map: dict[uuid.UUID, list[AgentAssignment]] = {}
    for asg in (await db.scalars(select(AgentAssignment).where(AgentAssignment.tenant_id == tid, AgentAssignment.mount_id.in_(mount_ids)).order_by(AgentAssignment.created_at))).all():
        assignment_map.setdefault(asg.mount_id, []).append(asg)
    grant_map: dict[uuid.UUID, list[AgentDelegationGrant]] = {}
    for gr in (await db.scalars(select(AgentDelegationGrant).where(AgentDelegationGrant.tenant_id == tid, AgentDelegationGrant.agent_token_id.in_(token_ids), AgentDelegationGrant.revoked_at.is_(None)).order_by(AgentDelegationGrant.scope_key))).all():
        grant_map.setdefault(gr.agent_token_id, []).append(gr)
    results = []
    for m in mounts:
        persona = persona_map.get(m.persona_id)
        provider = provider_map.get(m.model_provider_id) if m.model_provider_id else default_providers.get('text_llm')
        model = _model_summary(m, provider, m.model_override_json)
        channels = [_serialize_channel(r) for r in account_map.get(m.id, [])]
        tok = token_map.get(m.service_agent_token_id)
        results.append({
            'id': m.id, 'mount_id': m.id, 'name': m.name, 'mount_scope': m.mount_scope, 'runtime_type': m.runtime_type,
            'status': m.status, 'is_default_collab': bool(getattr(m, 'is_default_collab', False)), 'owner_user_id': m.owner_user_id, 'persona_id': m.persona_id,
            'persona': _serialize_persona(persona) if persona else None,
            'skills': list(persona.bound_skill_ids_json or []) if persona else [],
            'service_agent_token_id': m.service_agent_token_id, 'agent_token_id': m.service_agent_token_id,
            'runtime_token_ready': bool(tok and tok.token_secret_encrypted), 'model_provider_id': m.model_provider_id,
            'model_override_json': model['model_override_json'], 'has_api_key': model['has_api_key'], 'api_key_masked': model['api_key_masked'],
            'model': model, 'model_id': model.get('model_id'), 'base_url': model.get('base_url'), 'api_protocol': model.get('api_protocol'),
            'entry_modes_json': list(m.entry_modes_json or []), 'available_entry_modes': list(m.entry_modes_json or []),
            'allowed_scopes_json': list(m.allowed_scopes_json or []), 'allowed_extension_slots_json': list(m.allowed_extension_slots_json or []),
            'last_heartbeat_at': m.last_heartbeat_at, 'channels': channels, 'channel_accounts': channels,
            'channel_status': {r['platform']: r['status'] for r in channels},
            'assignments': [_serialize_assignment(r) for r in assignment_map.get(m.id, [])],
            'delegation_grants': [{'id': g.id, 'scope_key': g.scope_key, 'constraint_json': g.constraint_json, 'require_passphrase': g.require_passphrase, 'is_enabled': g.is_enabled, 'confirmed_in_web_at': g.confirmed_in_web_at} for g in grant_map.get(m.service_agent_token_id, [])],
        })
    return results


def _normalize_grant_constraint(grant: WizardGrant) -> dict:
    raw = dict(grant.constraint_json or {})
    if grant.drawer_ids is not None and 'drawer_ids' not in raw:
        raw['drawer_ids'] = [str(item) for item in grant.drawer_ids]
    if set(raw) - {'drawer_ids', 'max_carve_bytes'}:
        raise _err(400, '授权约束参数不合法')
    cleaned: dict = {}
    if 'drawer_ids' in raw:
        values = raw['drawer_ids']
        if not isinstance(values, list) or not all(isinstance(item, str) for item in values):
            raise _err(400, '授权抽屉参数不合法')
        parsed: list[str] = []
        seen: set[uuid.UUID] = set()
        for item in values:
            try:
                pid = uuid.UUID(item)
            except ValueError:
                raise _err(400, '授权抽屉参数不合法') from None
            if pid not in seen:
                seen.add(pid)
                parsed.append(str(pid))
        cleaned['drawer_ids'] = parsed
    if 'max_carve_bytes' in raw:
        cleaned['max_carve_bytes'] = _check_num(raw['max_carve_bytes'], 0, 10**18, '授权额度', integer=True)
    return cleaned


