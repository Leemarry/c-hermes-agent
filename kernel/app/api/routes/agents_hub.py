"""Employee-facing Agent Hub: atomic wizard creation, model switching, assignments and channels."""
import hashlib, json, logging, os, secrets, uuid; from dataclasses import dataclass; from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal; from urllib.parse import urlsplit; import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import AfterValidator, Field, SecretStr, StringConstraints, model_validator
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession; from app.api.deps import require_web_session; from app.core.config import get_settings
from app.core.net_guard import validate_host_resolution
from app.core.redaction import redact_text; from app.core.security import decrypt_secret, encrypt_secret, generate_agent_token, mask_secret
from app.api.routes.models_admin import _probe_openai_endpoint
from app.services.admin_rbac_service import resolve_user_permissions
from app.db.session import get_db
from app.models import AgentAssignment, AgentChannelAccount, AgentDelegationGrant, AgentPersona, AgentToken, AiModelProvider, ChannelBinding, Drawer, ExternalIdentityLink, StewardMount, Tenant, User, UserModelProfile
from app.schemas.steward import Contract, EntryModes, FeishuCommand, FeishuResult, WeixinResult, Ids, Name, Names, RuntimeType, StewardScope, get_steward_scope_keys
from app.services.audit_service import record_audit
from app.services.steward_service import check_mount_quota
from app.services.steward_runtime_service import uses_private_provider
from app.services.permission_service import AuthPrincipal, get_agent_capability_scopes, resolve_drawer_access
router = APIRouter(prefix='/agents/hub', tags=['Agents Hub']); logger = logging.getLogger(__name__)
DB = Annotated[AsyncSession, Depends(get_db)]; Web = Annotated[AuthPrincipal, Depends(require_web_session)]
OVERRIDE_KEYS = {'model_id', 'base_url', 'api_protocol', 'temperature', 'max_tokens', 'top_p', 'profile_id', 'profile_name'}
RESPONSE_ONLY_OVERRIDE_KEYS = {'has_api_key', 'api_key_masked', 'api_key_encrypted'}
ACTIVE_CHANNEL_STATUSES = ('pending', 'connected', 'error'); RESERVING_CHANNEL_ACTIONS = ('scan', 'verify', 'confirm')
ROLE_PRESETS = Literal['default', 'pm', 'developer', 'designer', 'analyst', 'research', 'custom']
EXECUTION_AGENT_TYPES = Literal['hermes', 'muse', 'custom']
CHANNEL_PLATFORMS = {'feishu': 'feishu', 'feishu_group': 'feishu', 'feishu_bot': 'feishu', 'lark': 'feishu', 'weixin': 'weixin', 'wechat': 'weixin', 'weixin_dm': 'weixin'}

def _unique(values: list) -> list:
    if len(values) != len(set(values)):
        raise ValueError('列表不允许重复项')
    return values
ScopeList = Annotated[list[StewardScope], AfterValidator(_unique)]
ModelOverrideKeys = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]

def _now() -> datetime:
    return datetime.now(timezone.utc)

class WizardGrant(Contract):
    scope_key: ModelOverrideKeys; constraint_json: dict = Field(default_factory=dict); require_passphrase: bool = False
    drawer_ids: list[uuid.UUID] | None = None

class AgentWizardRequest(Contract):
    name: Name; mount_scope: Literal['org_group', 'user_personal_hosted', 'user_personal_byo'] = 'user_personal_hosted'
    runtime_type: RuntimeType | None = None; persona_id: uuid.UUID | None = None; persona_name: Name | None = None
    avatar: str = Field(default='', max_length=512); role_preset: ROLE_PRESETS = 'default'; system_prompt: str = ''
    bound_skill_ids_json: Names = Field(default_factory=list); preferred_model_id: uuid.UUID | None = None
    default_drawer_ids_json: Ids = Field(default_factory=list); allowed_extension_slots_json: Names = Field(default_factory=list)
    model_provider_id: uuid.UUID | None = None; personal_model_id: uuid.UUID | None = None; model_override_json: dict = Field(default_factory=dict)
    entry_modes_json: EntryModes = Field(default_factory=lambda: ['dm', 'group'])
    allowed_scopes_json: ScopeList = Field(default_factory=list); delegation_grants: list[WizardGrant] = Field(default_factory=list)
    confirmed_in_web: bool = False; token_name: Name | None = None; token_agent_type: EXECUTION_AGENT_TYPES | None = None
    token_expires_days: int | None = Field(default=365, ge=1, le=3650); status: Literal['active', 'disabled'] = 'active'

    @model_validator(mode='after')
    def check_mount_runtime(self):
        if self.runtime_type is None:
            self.runtime_type = 'self_runtime' if self.mount_scope == 'user_personal_hosted' else 'hermes'
        if self.mount_scope != 'org_group' and (self.mount_scope == 'user_personal_hosted') != (self.runtime_type == 'self_runtime'):
            raise ValueError('个人托管与自备运行时不匹配')
        return self

class AgentModelUpdate(Contract):
    model_provider_id: uuid.UUID | None = None; personal_model_id: uuid.UUID | None = None; model_override_json: dict | None = None
    model_id: str | None = Field(default=None, min_length=1, max_length=160)
    base_url: str | None = Field(default=None, min_length=4, max_length=512)
    api_protocol: Literal['openai_chat', 'openai_responses'] | None = None; api_key: SecretStr | None = None
    temperature: float | None = Field(default=None, ge=0, le=2); max_tokens: int | None = Field(default=None, ge=1, le=200000)
    top_p: float | None = Field(default=None, ge=0, le=1); clear_api_key: bool = False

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
    user_id: uuid.UUID; role: Literal['member', 'owner', 'admin'] = 'member'

def _require_super_admin(principal: AuthPrincipal) -> None:
    if principal.user.global_role != 'super_admin':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='仅租户超管可分配或收回 Agent 使用权')

async def _get_tenant(db: AsyncSession, tenant_id: uuid.UUID, *, lock: bool=False) -> Tenant:
    stmt = select(Tenant).where(Tenant.id == tenant_id)
    if lock:
        stmt = stmt.with_for_update()
    tenant = await db.scalar(stmt)
    if tenant is None or tenant.status != 'active':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='租户不存在或已停用')
    return tenant

async def _assignment_for(db: AsyncSession, tenant_id: uuid.UUID, mount_id: uuid.UUID, user_id: uuid.UUID) -> AgentAssignment | None:
    return await db.scalar(select(AgentAssignment).where(AgentAssignment.tenant_id == tenant_id, AgentAssignment.mount_id == mount_id, AgentAssignment.user_id == user_id))

async def _get_mount(db: AsyncSession, principal: AuthPrincipal, mount_id: uuid.UUID, *, manage: bool=False, lock: bool=False) -> StewardMount:
    stmt = select(StewardMount).where(StewardMount.tenant_id == principal.tenant_id, StewardMount.id == mount_id, StewardMount.deleted_at.is_(None))
    if lock:
        stmt = stmt.with_for_update()
    mount = await db.scalar(stmt)
    if mount is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Agent 不存在')
    assignment = await _assignment_for(db, principal.tenant_id, mount_id, principal.user.id)
    is_owner = mount.owner_user_id == principal.user.id or (assignment is not None and assignment.role in ('owner', 'admin')) or principal.user.global_role == 'super_admin'
    if manage:
        if not is_owner:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='仅 Agent 拥有者或管理员可配置')
    elif mount.owner_user_id != principal.user.id and assignment is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权查看该 Agent')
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
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='目标抽屉不存在或已停用')
        if not allow_personal and drawer.drawer_type == 'personal':
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='组织 Agent 不可选择个人私有抽屉')
        access = await resolve_drawer_access(db, principal.user, drawer)
        if not access.has_access or access.via_audit_ticket:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权访问所选抽屉')

def _validate_url(value: object) -> str:
    if not isinstance(value, str):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='模型地址不合法')
    text = value.strip()
    if not 4 <= len(text) <= 512:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='模型地址不合法')
    parts = urlsplit(text)
    if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username is not None or (parts.password is not None) or parts.query or parts.fragment:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='模型地址不合法')
    return text

def _validate_override_values(raw: dict) -> dict:
    cleaned: dict = {}; unknown = set(raw) - OVERRIDE_KEYS - {'api_key'} - RESPONSE_ONLY_OVERRIDE_KEYS
    if unknown:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='模型覆盖参数包含不支持的字段')
    for key, value in raw.items():
        if key not in OVERRIDE_KEYS or value is None:
            continue
        if key == 'model_id':
            if not isinstance(value, str) or not value.strip() or len(value.strip()) > 160:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='模型 ID 参数不合法')
            cleaned[key] = value.strip()
        elif key == 'base_url':
            cleaned[key] = _validate_url(value)
        elif key == 'api_protocol':
            if value not in ('openai_chat', 'openai_responses'):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='API 协议参数不合法')
            cleaned[key] = value
        elif key == 'temperature':
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='temperature 参数不合法')
            number = float(value)
            if not 0 <= number <= 2:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='temperature 参数不合法')
            cleaned[key] = number
        elif key == 'max_tokens':
            if isinstance(value, bool) or not isinstance(value, int) or (not 1 <= value <= 200000):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='max_tokens 参数不合法')
            cleaned[key] = value
        elif key == 'top_p':
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='top_p 参数不合法')
            number = float(value)
            if not 0 <= number <= 1:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='top_p 参数不合法')
            cleaned[key] = number
        elif key in ('profile_id', 'profile_name'):
            if not isinstance(value, str) or len(value.strip()) > 120:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='自定义模型标识参数不合法')
            if value.strip():
                cleaned[key] = value.strip()
    return cleaned

def _prepare_model_override(raw: dict | None, existing: dict | None=None, *, allow_private_key: bool, preserve_existing_key: bool=True) -> dict:
    if raw is not None and (not isinstance(raw, dict)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='模型覆盖参数不合法')
    data = dict(raw or {}); plain_key = data.get('api_key'); cleaned = _validate_override_values(data); encrypted = ''
    if preserve_existing_key and isinstance(existing, dict):
        candidate = existing.get('api_key_encrypted')
        if isinstance(candidate, str) and candidate:
            encrypted = candidate
    if plain_key is not None:
        if not isinstance(plain_key, str):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='私有模型 Key 参数不合法')
        if plain_key.strip() and '****' not in plain_key:
            if not allow_private_key:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='租户策略禁止使用私有模型 Key')
            encrypted = encrypt_secret(plain_key.strip())
    if encrypted:
        cleaned['api_key_encrypted'] = encrypted
    return cleaned

def _sanitize_override(override: dict | None) -> tuple[dict, bool, str | None]:
    data = override if isinstance(override, dict) else {}; cleaned: dict = {}
    for key, value in data.items():
        if key in OVERRIDE_KEYS:
            cleaned[key] = value
    encrypted = data.get('api_key_encrypted') or ''; has_key = bool(encrypted); masked: str | None = None
    if encrypted:
        try:
            masked = mask_secret(decrypt_secret(str(encrypted)))
        except Exception:
            masked = '****'
    return (cleaned, has_key, masked)

def _mask_provider_key(provider: AiModelProvider) -> tuple[bool, str | None]:
    if not provider.api_key_encrypted:
        return (False, None)
    try:
        return (True, mask_secret(decrypt_secret(provider.api_key_encrypted)))
    except Exception:
        return (True, '****')

def _model_summary(mount: StewardMount, provider: AiModelProvider | None, override: dict | None) -> dict:
    clean, override_has_key, override_mask = _sanitize_override(override); provider_has_key = False; provider_mask = None
    if provider is not None:
        provider_has_key, provider_mask = _mask_provider_key(provider)
    has_override_model = any((key in clean for key in ('model_id', 'base_url', 'api_protocol')))
    if mount.model_provider_id is not None and provider is not None:
        source = 'mount_provider'
    elif has_override_model or override_has_key:
        source = 'mount_override'
    elif provider is not None:
        source = 'tenant_default'
    else:
        source = 'none'
    summary: dict = {'provider_id': provider.id if provider is not None else None, 'provider_key': provider.provider_key if provider is not None else None, 'display_name': clean.get('profile_name') if source == 'mount_override' and clean.get('profile_name') else (provider.display_name if provider is not None else None), 'personal_model_id': clean.get('profile_id') if source == 'mount_override' else None, 'personal_model_name': clean.get('profile_name') if source == 'mount_override' else None, 'base_url': provider.base_url if provider is not None else None, 'api_protocol': provider.api_protocol if provider is not None else None, 'model_id': provider.model_id if provider is not None else None, 'model_name': provider.model_name if provider is not None else None, 'capability_slot': provider.capability_slot if provider is not None else None, 'supports_vision': provider.supports_vision if provider is not None else None, 'is_local_private': uses_private_provider(provider, override), 'is_default': provider.is_default if provider is not None else None, 'source': source, 'parameters': {key: clean[key] for key in ('temperature', 'max_tokens', 'top_p') if key in clean}, 'has_api_key': override_has_key or provider_has_key, 'api_key_masked': override_mask if override_has_key else provider_mask, 'model_override_json': {**clean, 'has_api_key': override_has_key, **({'api_key_masked': override_mask} if override_mask else {})}}
    for key in ('model_id', 'base_url', 'api_protocol'):
        if key in clean:
            summary[key] = clean[key]
    return summary

def _serialize_persona(persona: AgentPersona) -> dict:
    return {'id': persona.id, 'owner_scope': persona.owner_scope, 'owner_user_id': persona.owner_user_id, 'name': persona.name, 'avatar': persona.avatar, 'role_preset': persona.role_preset, 'system_prompt': persona.system_prompt, 'bound_skill_ids_json': list(persona.bound_skill_ids_json or []), 'preferred_model_id': persona.preferred_model_id, 'default_drawer_ids_json': list(persona.default_drawer_ids_json or []), 'allowed_extension_slots_json': list(persona.allowed_extension_slots_json or []), 'status': persona.status}

def _serialize_channel(account: AgentChannelAccount) -> dict:
    return {'id': account.id, 'mount_id': account.mount_id, 'platform': account.platform, 'account_label': account.account_label, 'status': account.status, 'external_app_id': account.external_app_id, 'has_credentials': bool(account.credentials_encrypted), 'last_heartbeat_at': account.last_heartbeat_at, 'last_error': redact_text(account.last_error or '') or None, 'created_at': account.created_at, 'updated_at': account.updated_at}

def _serialize_assignment(assignment: AgentAssignment) -> dict:
    return {'id': assignment.id, 'mount_id': assignment.mount_id, 'user_id': assignment.user_id, 'role': assignment.role, 'assigned_by': assignment.assigned_by, 'created_at': assignment.created_at}

async def _serialize_mounts(db: AsyncSession, principal: AuthPrincipal, mounts: list[StewardMount]) -> list[dict]:
    if not mounts:
        return []
    mount_ids = [mount.id for mount in mounts]; persona_ids = {mount.persona_id for mount in mounts}
    token_ids = {mount.service_agent_token_id for mount in mounts}
    personas = (await db.scalars(select(AgentPersona).where(AgentPersona.tenant_id == principal.tenant_id, AgentPersona.id.in_(persona_ids)))).all()
    persona_map = {row.id: row for row in personas}
    token_rows = (await db.scalars(select(AgentToken).where(AgentToken.tenant_id == principal.tenant_id, AgentToken.id.in_(token_ids)))).all()
    token_map = {row.id: row for row in token_rows}
    providers = (await db.scalars(select(AiModelProvider).where(AiModelProvider.tenant_id == principal.tenant_id).order_by(AiModelProvider.is_default.desc(), AiModelProvider.updated_at.desc(), AiModelProvider.id))).all()
    provider_map = {row.id: row for row in providers}; default_providers: dict[str, AiModelProvider] = {}
    for row in providers:
        default_providers.setdefault(row.capability_slot, row)
    accounts = (await db.scalars(select(AgentChannelAccount).where(AgentChannelAccount.tenant_id == principal.tenant_id, AgentChannelAccount.mount_id.in_(mount_ids)).order_by(AgentChannelAccount.platform, AgentChannelAccount.created_at))).all()
    account_map: dict[uuid.UUID, list[AgentChannelAccount]] = {}
    for account in accounts:
        account_map.setdefault(account.mount_id, []).append(account)
    assignments = (await db.scalars(select(AgentAssignment).where(AgentAssignment.tenant_id == principal.tenant_id, AgentAssignment.mount_id.in_(mount_ids)).order_by(AgentAssignment.created_at))).all()
    assignment_map: dict[uuid.UUID, list[AgentAssignment]] = {}
    for assignment in assignments:
        assignment_map.setdefault(assignment.mount_id, []).append(assignment)
    grants = (await db.scalars(select(AgentDelegationGrant).where(AgentDelegationGrant.tenant_id == principal.tenant_id, AgentDelegationGrant.agent_token_id.in_(token_ids), AgentDelegationGrant.revoked_at.is_(None)).order_by(AgentDelegationGrant.scope_key))).all()
    grant_map: dict[uuid.UUID, list[AgentDelegationGrant]] = {}
    for grant in grants:
        grant_map.setdefault(grant.agent_token_id, []).append(grant)
    results = []
    for mount in mounts:
        persona = persona_map.get(mount.persona_id); provider = None
        if mount.model_provider_id:
            provider = provider_map.get(mount.model_provider_id)
        else:
            provider = default_providers.get('text_llm')
        model = _model_summary(mount, provider, mount.model_override_json)
        channels = [_serialize_channel(row) for row in account_map.get(mount.id, [])]
        results.append({'id': mount.id, 'mount_id': mount.id, 'name': mount.name, 'mount_scope': mount.mount_scope, 'runtime_type': mount.runtime_type, 'status': mount.status, 'owner_user_id': mount.owner_user_id, 'persona_id': mount.persona_id, 'persona': _serialize_persona(persona) if persona is not None else None, 'skills': list(persona.bound_skill_ids_json or []) if persona is not None else [], 'service_agent_token_id': mount.service_agent_token_id, 'agent_token_id': mount.service_agent_token_id, 'runtime_token_ready': bool(token_map.get(mount.service_agent_token_id) and token_map[mount.service_agent_token_id].token_secret_encrypted), 'model_provider_id': mount.model_provider_id, 'model_override_json': model['model_override_json'], 'has_api_key': model['has_api_key'], 'api_key_masked': model['api_key_masked'], 'model': model, 'model_id': model.get('model_id'), 'base_url': model.get('base_url'), 'api_protocol': model.get('api_protocol'), 'entry_modes_json': list(mount.entry_modes_json or []), 'available_entry_modes': list(mount.entry_modes_json or []), 'allowed_scopes_json': list(mount.allowed_scopes_json or []), 'allowed_extension_slots_json': list(mount.allowed_extension_slots_json or []), 'last_heartbeat_at': mount.last_heartbeat_at, 'channels': channels, 'channel_accounts': channels, 'channel_status': {row['platform']: row['status'] for row in channels}, 'assignments': [_serialize_assignment(row) for row in assignment_map.get(mount.id, [])], 'delegation_grants': [{'id': grant.id, 'scope_key': grant.scope_key, 'constraint_json': grant.constraint_json, 'require_passphrase': grant.require_passphrase, 'is_enabled': grant.is_enabled, 'confirmed_in_web_at': grant.confirmed_in_web_at} for grant in grant_map.get(mount.service_agent_token_id, [])]})
    return results

def _normalize_grant_constraint(grant: WizardGrant) -> dict:
    raw = dict(grant.constraint_json or {})
    if grant.drawer_ids is not None and 'drawer_ids' not in raw:
        raw['drawer_ids'] = [str(item) for item in grant.drawer_ids]
    if set(raw) - {'drawer_ids', 'max_carve_bytes'}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='授权约束参数不合法')
    cleaned: dict = {}
    if 'drawer_ids' in raw:
        values = raw['drawer_ids']
        if not isinstance(values, list) or not all((isinstance(item, str) for item in values)):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='授权抽屉参数不合法')
        parsed: list[str] = []; seen: set[uuid.UUID] = set()
        for item in values:
            try:
                parsed_id = uuid.UUID(item)
            except ValueError:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='授权抽屉参数不合法') from None
            if parsed_id not in seen:
                seen.add(parsed_id); parsed.append(str(parsed_id))
        cleaned['drawer_ids'] = parsed
    if 'max_carve_bytes' in raw:
        value = raw['max_carve_bytes']
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='授权额度参数不合法')
        cleaned['max_carve_bytes'] = value
    return cleaned

@router.get('')
async def list_agent_hub(db: DB, principal: Web) -> list[dict]:
    assigned_mount_ids = select(AgentAssignment.mount_id).where(AgentAssignment.tenant_id == principal.tenant_id, AgentAssignment.user_id == principal.user.id)
    mounts = (await db.scalars(select(StewardMount).where(StewardMount.tenant_id == principal.tenant_id, StewardMount.deleted_at.is_(None), or_(StewardMount.owner_user_id == principal.user.id, StewardMount.id.in_(assigned_mount_ids))).order_by(StewardMount.name, StewardMount.id))).all()
    return await _serialize_mounts(db, principal, list(mounts))


def _serialize_user_model(row: UserModelProfile) -> dict:
    has_key = bool(row.api_key_encrypted)
    masked: str | None = None
    if has_key:
        try:
            masked = mask_secret(decrypt_secret(row.api_key_encrypted))
        except Exception:
            masked = '****'
    return {
        'id': row.id,
        'name': row.name,
        'base_url': row.base_url,
        'model_id': row.model_id,
        'api_protocol': row.api_protocol,
        'temperature': row.temperature,
        'max_tokens': row.max_tokens,
        'has_api_key': has_key,
        'api_key_masked': masked,
        'created_at': row.created_at,
        'updated_at': row.updated_at,
    }


def _override_from_profile(profile: UserModelProfile) -> dict:
    data: dict = {
        'base_url': profile.base_url,
        'model_id': profile.model_id,
        'api_protocol': profile.api_protocol,
        'profile_id': str(profile.id),
        'profile_name': profile.name,
    }
    if profile.temperature is not None:
        data['temperature'] = profile.temperature
    if profile.max_tokens is not None:
        data['max_tokens'] = profile.max_tokens
    if profile.api_key_encrypted:
        data['api_key_encrypted'] = profile.api_key_encrypted
    return data


async def _load_user_model(db: AsyncSession, principal: AuthPrincipal, profile_id: uuid.UUID) -> UserModelProfile:
    row = await db.scalar(
        select(UserModelProfile).where(
            UserModelProfile.id == profile_id,
            UserModelProfile.tenant_id == principal.tenant_id,
            UserModelProfile.owner_user_id == principal.user.id,
        )
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='个人自定义模型不存在')
    return row


async def _sync_mounts_for_profile(
    db: AsyncSession, principal: AuthPrincipal, profile: UserModelProfile, *, deleted: bool = False,
) -> None:
    target_id = str(profile.id)
    mounts = (await db.scalars(
        select(StewardMount).where(
            StewardMount.tenant_id == principal.tenant_id,
            StewardMount.owner_user_id == principal.user.id,
            StewardMount.deleted_at.is_(None),
        )
    )).all()
    for mount in mounts:
        override = mount.model_override_json if isinstance(mount.model_override_json, dict) else {}
        if str(override.get('profile_id') or '') != target_id:
            continue
        if deleted:
            cleaned = {k: v for k, v in override.items() if k not in ('profile_id', 'profile_name')}
            mount.model_override_json = cleaned
        else:
            mount.model_provider_id = None
            mount.model_override_json = _override_from_profile(profile)


@router.get('/my-models')
async def list_my_models(db: DB, principal: Web) -> list[dict]:
    rows = (await db.scalars(
        select(UserModelProfile)
        .where(UserModelProfile.tenant_id == principal.tenant_id, UserModelProfile.owner_user_id == principal.user.id)
        .order_by(UserModelProfile.updated_at.desc(), UserModelProfile.id)
    )).all()
    return [_serialize_user_model(row) for row in rows]


@router.post('/my-models', status_code=status.HTTP_201_CREATED)
async def create_my_model(body: UserModelProfileWrite, db: DB, principal: Web) -> dict:
    tenant = await _get_tenant(db, principal.tenant_id)
    base_url = _validate_url(body.base_url)
    model_id = body.model_id.strip()
    if not model_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='模型 ID 不能为空')
    plain_key = body.api_key.get_secret_value().strip() if body.api_key is not None else ''
    encrypted = ''
    if plain_key and '****' not in plain_key:
        if not tenant.allow_private_model_key:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='租户策略禁止使用私有模型 Key')
        encrypted = encrypt_secret(plain_key)
    row = UserModelProfile(
        tenant_id=principal.tenant_id,
        owner_user_id=principal.user.id,
        name=body.name.strip(),
        base_url=base_url,
        api_key_encrypted=encrypted,
        api_protocol=body.api_protocol,
        model_id=model_id,
        temperature=body.temperature,
        max_tokens=body.max_tokens,
    )
    db.add(row)
    await db.flush()
    out = _serialize_user_model(row)
    await record_audit(
        db, action='agent_hub.personal_model_create', target_type='user_model_profile', target_id=row.id,
        actor_user_id=principal.user.id, tenant_id=principal.tenant_id,
        detail_json={'name': row.name, 'model_id': row.model_id, 'has_api_key': out['has_api_key'], 'api_key_masked': out['api_key_masked']},
        ip_address=principal.ip_address,
    )
    await db.commit()
    return out


@router.put('/my-models/{profile_id}')
async def update_my_model(profile_id: uuid.UUID, body: UserModelProfileWrite, db: DB, principal: Web) -> dict:
    tenant = await _get_tenant(db, principal.tenant_id)
    row = await _load_user_model(db, principal, profile_id)
    plain_key = body.api_key.get_secret_value().strip() if body.api_key is not None else ''
    if body.clear_api_key and plain_key and '****' not in plain_key:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='不可同时提交清空与新的私有 Key')
    row.name = body.name.strip()
    row.base_url = _validate_url(body.base_url)
    row.model_id = body.model_id.strip()
    row.api_protocol = body.api_protocol
    row.temperature = body.temperature
    row.max_tokens = body.max_tokens
    if body.clear_api_key:
        row.api_key_encrypted = ''
    elif plain_key and '****' not in plain_key:
        if not tenant.allow_private_model_key:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='租户策略禁止使用私有模型 Key')
        row.api_key_encrypted = encrypt_secret(plain_key)
    row.updated_at = _now()
    await _sync_mounts_for_profile(db, principal, row, deleted=False)
    out = _serialize_user_model(row)
    await record_audit(
        db, action='agent_hub.personal_model_update', target_type='user_model_profile', target_id=row.id,
        actor_user_id=principal.user.id, tenant_id=principal.tenant_id,
        detail_json={'name': row.name, 'model_id': row.model_id, 'has_api_key': out['has_api_key'], 'api_key_masked': out['api_key_masked']},
        ip_address=principal.ip_address,
    )
    await db.commit()
    return out


@router.delete('/my-models/{profile_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_my_model(profile_id: uuid.UUID, db: DB, principal: Web) -> Response:
    row = await _load_user_model(db, principal, profile_id)
    name = row.name
    await _sync_mounts_for_profile(db, principal, row, deleted=True)
    await db.delete(row)
    await record_audit(
        db, action='agent_hub.personal_model_delete', target_type='user_model_profile', target_id=profile_id,
        actor_user_id=principal.user.id, tenant_id=principal.tenant_id,
        detail_json={'name': name}, ip_address=principal.ip_address,
    )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post('/my-models/test')
async def test_my_model(body: UserModelProfileTest, response: Response, db: DB, principal: Web) -> dict:
    tenant = await _get_tenant(db, principal.tenant_id)
    saved: UserModelProfile | None = await _load_user_model(db, principal, body.profile_id) if body.profile_id else None
    base_url_raw = body.base_url or (saved.base_url if saved else None)
    model_id = (body.model_id or (saved.model_id if saved else '')).strip()
    api_protocol = body.api_protocol or (saved.api_protocol if saved else 'openai_chat')
    if not base_url_raw or not model_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='请先填写模型接口地址和模型名称后再检测连通性')
    base_url = _validate_url(base_url_raw)
    plain_key = body.api_key.get_secret_value().strip() if body.api_key is not None else ''
    if plain_key and '****' not in plain_key:
        if not tenant.allow_private_model_key:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='租户策略禁止使用私有模型 Key')
        effective_key = plain_key
    elif saved and saved.api_key_encrypted and saved.base_url.rstrip('/') == base_url.rstrip('/'):
        try:
            effective_key = decrypt_secret(saved.api_key_encrypted)
        except Exception:
            effective_key = ''
    else:
        effective_key = ''
    perms = await resolve_user_permissions(db, principal.user)
    if principal.user.global_role != 'super_admin' and 'admin.models.manage' not in perms:
        parts = urlsplit(base_url); port = parts.port or (443 if parts.scheme == 'https' else 80)
        try:
            await validate_host_resolution(parts.hostname or '', port, allow_private=False)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='仅模型管理员可探测内网或本机模型地址，请使用公网模型地址') from None
    status_str, msg = await _probe_openai_endpoint(base_url=base_url, api_key=effective_key, model_id=model_id, capability_slot='text_llm', api_protocol=api_protocol)
    if effective_key:
        msg = msg.replace(effective_key, '[REDACTED]')
    response.headers['Cache-Control'] = 'no-store'
    return {'status': status_str, 'message': redact_text(msg)}

def _require_feishu_service(request: Request) -> None:
    cfg = get_settings()
    provided = request.headers.get('x-feishu-service-key', '')
    valid_keys = [k for k in (cfg.effective_hermes_key, cfg.effective_hermes_runtime_key) if k and len(k) >= 32]
    if not valid_keys or not provided or not any(secrets.compare_digest(provided, k) for k in valid_keys):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='内部服务鉴权失败')

@router.get('/internal/runtime-token/{mount_id}')
async def internal_runtime_token(mount_id: uuid.UUID, request: Request, response: Response, db: DB) -> dict:
    """Internal-only: resolve the mount's service token for the multi-mount Feishu bridge."""
    _require_feishu_service(request)
    mount = await db.scalar(select(StewardMount).where(StewardMount.id == mount_id, StewardMount.deleted_at.is_(None)))
    if mount is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Agent 不存在')
    if mount.status != 'active':
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该助手已停用')
    token = await db.scalar(select(AgentToken).where(AgentToken.id == mount.service_agent_token_id, AgentToken.tenant_id == mount.tenant_id))
    if token is None or not token.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='该助手的专用 Token 已失效')
    now = _now()
    if token.expires_at is not None and token.expires_at <= now:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='该助手的专用 Token 已过期')
    if not token.token_secret_encrypted:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该助手的运行时令牌不可用，请重新创建助手')
    try:
        raw = decrypt_secret(token.token_secret_encrypted)
    except Exception:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该助手的加密凭据无法解密，请重新创建助手') from None
    if not raw or hashlib.sha256(raw.encode('utf-8')).hexdigest() != token.token_hash:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该助手的运行时令牌不可用，请删除后重新创建助手')
    response.headers['Cache-Control'] = 'no-store'; response.headers['Pragma'] = 'no-cache'
    return {'mount_id': str(mount.id), 'tenant_id': str(mount.tenant_id), 'token_hash': token.token_hash, 'agent_type': token.agent_type, 'runtime_token': raw}

@router.post('/{mount_id}/feishu/pair-code')
async def create_feishu_pair_code(mount_id: uuid.UUID, request: Request, response: Response, db: DB, principal: Web) -> dict:
    """Create a 5-minute one-time 6-digit code so the mount owner can claim Feishu DM without OAuth."""
    from app.services.event_service import get_redis_client
    mount = await _get_mount(db, principal, mount_id, manage=True)
    if mount.status != 'active':
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该助手已停用，无法生成配对码')
    token = await db.scalar(select(AgentToken).where(AgentToken.tenant_id == principal.tenant_id, AgentToken.id == mount.service_agent_token_id))
    if token is None or not token.is_active:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该助手的专用 Token 已失效')
    if token.user_id != principal.user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='仅该助手拥有者本人可生成私聊配对码；其他员工请创建自己的助手或等待管理员在「管理后台 → 通道与日志」授权')
    code = f'{secrets.randbelow(1_000_000):06d}'
    digest = hashlib.sha256(f'{mount.id}:{code}'.encode('utf-8')).hexdigest()
    redis = get_redis_client()
    await redis.set(f'feishu_pair:{digest}', json.dumps({'tenant_id': str(principal.tenant_id), 'mount_id': str(mount.id), 'user_id': str(principal.user.id)}), ex=300)
    await record_audit(db, action='agent_hub.feishu_pair_code_create', target_type='steward_mount', target_id=mount.id, tenant_id=principal.tenant_id, actor_user_id=principal.user.id, detail_json={'expires_in': 300}, ip_address=request.client.host if request.client else '')
    await db.commit()
    response.headers['Cache-Control'] = 'no-store'
    return {'code': code, 'command': f'/bind {code}', 'expires_in': 300}

@router.post('/internal/feishu-pair')
async def internal_feishu_pair(request: Request, db: DB) -> dict:
    """Internal-only: consume a 6-digit pairing code and bind the sender's Feishu DM to the owner."""
    from app.services.event_service import get_redis_client
    _require_feishu_service(request)
    raw_body = await request.body()
    if len(raw_body) > 4096:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='请求参数不合法')
    try:
        body = json.loads(raw_body or b'{}')
        mount_id = uuid.UUID(str(body.get('mount_id') or ''))
        code = str(body.get('code') or '').strip()
        ext_user_id = str(body.get('external_user_id') or '').strip()
        ext_chat_id = str(body.get('external_chat_id') or '').strip()
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='配对参数不合法') from None
    if not code.isdigit() or len(code) != 6 or not ext_user_id or len(ext_user_id) > 255 or any(ch.isspace() for ch in ext_user_id) or not ext_chat_id or len(ext_chat_id) > 255 or any(ch.isspace() for ch in ext_chat_id):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='配对参数格式不合法')
    redis = get_redis_client()
    fail_key = f'feishu_pair_fail:{mount_id}:{ext_user_id}'
    if int(await redis.get(fail_key) or 0) >= 5:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail='错误尝试次数过多，请 5 分钟后再试')
    digest = hashlib.sha256(f'{mount_id}:{code}'.encode('utf-8')).hexdigest()
    raw_state = await redis.getdel(f'feishu_pair:{digest}')
    if not raw_state:
        fails = await redis.incr(fail_key)
        if fails == 1:
            await redis.expire(fail_key, 300)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='配对码无效或已过期，请在网页「我的助手 → 飞书机器人」重新生成')
    state = json.loads(raw_state)
    tenant_id = uuid.UUID(state['tenant_id'])
    user_id = uuid.UUID(state['user_id'])
    if str(mount_id) != state.get('mount_id'):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='配对码与当前助手不匹配')
    mount = await db.scalar(select(StewardMount).where(StewardMount.id == mount_id, StewardMount.tenant_id == tenant_id, StewardMount.deleted_at.is_(None)))
    user = await db.scalar(select(User).where(User.id == user_id, User.tenant_id == tenant_id, User.status == 'active'))
    if mount is None or mount.status != 'active' or user is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='助手或账号已停用')
    if 'dm' not in (mount.entry_modes_json or ['dm', 'group']):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该助手已关闭私聊入口，请先开启私聊后再配对')
    token = await db.scalar(select(AgentToken).where(AgentToken.id == mount.service_agent_token_id, AgentToken.tenant_id == tenant_id, AgentToken.is_active.is_(True)))
    if token is None or token.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='助手凭证校验失败')
    now = _now()
    existing_link = await db.scalar(select(ExternalIdentityLink).where(ExternalIdentityLink.tenant_id == tenant_id, ExternalIdentityLink.platform == 'feishu_dm', ExternalIdentityLink.external_user_id == ext_user_id))
    if existing_link is not None:
        if existing_link.user_id != user.id:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该飞书账号已绑定其他用户，请先解绑后再试')
        existing_link.verified_at = now
        link = existing_link
    else:
        link = ExternalIdentityLink(tenant_id=tenant_id, user_id=user.id, platform='feishu_dm', external_user_id=ext_user_id, verified_at=now)
        db.add(link); await db.flush()
    assignment = await db.scalar(select(AgentAssignment).where(AgentAssignment.tenant_id == tenant_id, AgentAssignment.mount_id == mount.id, AgentAssignment.user_id == user.id))
    if assignment is None:
        db.add(AgentAssignment(tenant_id=tenant_id, mount_id=mount.id, user_id=user.id, role='owner'))
    active_drawers = (await db.scalars(select(Drawer).where(Drawer.tenant_id == tenant_id, Drawer.status == 'active', Drawer.ai_privacy_mode != 'disabled'))).all()
    accessible_ids: list[str] = []
    for drawer in active_drawers:
        acc = await resolve_drawer_access(db, user, drawer)
        if acc.has_access and not acc.via_audit_ticket:
            accessible_ids.append(str(drawer.id))
    binding = await db.scalar(select(ChannelBinding).where(ChannelBinding.tenant_id == tenant_id, ChannelBinding.platform == 'feishu_dm', ChannelBinding.external_chat_id == ext_chat_id))
    owner_mode = 'self_runtime' if mount.runtime_type == 'self_runtime' else 'external_steward'
    if binding is not None:
        if binding.external_identity_link_id != link.id:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该飞书私聊已绑定其他身份，请联系管理员在「管理后台 → 通道与日志」处理')
        responders = list(binding.responder_mount_ids_json or [])
        if str(mount.id) not in responders:
            responders.append(str(mount.id))
        binding.owner_mode = owner_mode
        binding.responder_mount_ids_json = responders
        binding.bound_drawer_ids_json = list(dict.fromkeys([*(binding.bound_drawer_ids_json or []), *accessible_ids]))
        binding.enabled = True
        if binding.primary_broadcaster_mount_id is None:
            binding.primary_broadcaster_mount_id = mount.id
    else:
        binding = ChannelBinding(tenant_id=tenant_id, platform='feishu_dm', external_chat_id=ext_chat_id, external_identity_link_id=link.id, display_name=f'{user.display_name} 飞书私聊'[:120], bound_drawer_ids_json=accessible_ids, owner_mode=owner_mode, primary_broadcaster_mount_id=mount.id, responder_mount_ids_json=[str(mount.id)], max_agent_hops=2, realtime_broadcast_enabled=False, allow_ingest_files=False, enabled=True)
        db.add(binding)
    await redis.delete(fail_key)
    await record_audit(db, action='agent_hub.feishu_pair_confirm', target_type='steward_mount', target_id=mount.id, tenant_id=tenant_id, actor_user_id=user.id, agent_token_id=token.id, detail_json={'platform': 'feishu_dm', 'external_chat_id': ext_chat_id, 'drawers_count': len(accessible_ids)}, ip_address=request.client.host if request.client else '')
    await db.commit()
    return {'status': 'paired', 'user_name': user.display_name, 'mount_name': mount.name, 'drawers_count': len(accessible_ids)}

@router.delete('/{mount_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent(mount_id: uuid.UUID, request: Request, db: DB, principal: Web) -> Response:
    """Soft-delete an assistant while keeping audit logs, lineage and chat history intact."""
    mount = await _get_mount(db, principal, mount_id, manage=True, lock=True)
    bindings = (await db.scalars(select(ChannelBinding).where(ChannelBinding.tenant_id == principal.tenant_id))).all()
    mount_key = str(mount.id)
    for binding in bindings:
        responders = [str(item) for item in binding.responder_mount_ids_json or []]
        if binding.primary_broadcaster_mount_id == mount.id or mount_key in responders:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该助手仍被群通道绑定引用，请先在通道配置中解除后再删除')
    token = await db.scalar(select(AgentToken).where(AgentToken.tenant_id == principal.tenant_id, AgentToken.id == mount.service_agent_token_id).with_for_update())
    accounts = (await db.scalars(select(AgentChannelAccount).where(AgentChannelAccount.tenant_id == principal.tenant_id, AgentChannelAccount.mount_id == mount.id))).all()
    config = get_settings(); feishu_cleanup_ok: bool | None = None
    if len(config.effective_hermes_key) >= 32 and token is not None:
        for ch_plat, ch_path in (('feishu', '/manage'), ('weixin', '/manage/weixin')):
            if any((row.platform == ch_plat for row in accounts)):
                try:
                    async with httpx.AsyncClient(timeout=8, trust_env=False) as client:
                        unlink_resp = await client.post(config.effective_hermes_url + ch_path, headers={'Authorization': f'Bearer {config.effective_hermes_key}', 'X-Mount-ID': str(mount.id), 'X-Token-Hash': token.token_hash}, json={'action': 'unlink'})
                    feishu_cleanup_ok = unlink_resp.status_code == 200 if ch_plat == 'feishu' else feishu_cleanup_ok
                except httpx.HTTPError:
                    if ch_plat == 'feishu':
                        feishu_cleanup_ok = False
                    logger.warning('hermes-agent %s unlink failed during agent delete mount=%s', ch_plat, mount.id)
    now = _now()
    revoked = await db.execute(update(AgentDelegationGrant).where(AgentDelegationGrant.tenant_id == principal.tenant_id, AgentDelegationGrant.agent_token_id == mount.service_agent_token_id, AgentDelegationGrant.revoked_at.is_(None)).values(is_enabled=False, revoked_at=now))
    if token is not None:
        token.is_active = False; token.token_secret_encrypted = None
    for account in accounts:
        await db.delete(account)
    assignments = (await db.scalars(select(AgentAssignment).where(AgentAssignment.tenant_id == principal.tenant_id, AgentAssignment.mount_id == mount.id))).all()
    for assignment in assignments:
        await db.delete(assignment)
    persona = await db.scalar(select(AgentPersona).where(AgentPersona.tenant_id == principal.tenant_id, AgentPersona.id == mount.persona_id))
    persona_deleted = False
    if persona is not None and persona.owner_scope == 'user_personal' and (persona.deleted_at is None):
        other = await db.scalar(select(StewardMount.id).where(StewardMount.tenant_id == principal.tenant_id, StewardMount.persona_id == persona.id, StewardMount.id != mount.id, StewardMount.deleted_at.is_(None)).limit(1))
        if other is None:
            persona.status = 'disabled'; persona.deleted_at = now; persona_deleted = True
    mount.status = 'disabled'; mount.deleted_at = now
    await record_audit(db, action='agent_hub.agent_delete', target_type='steward_mount', target_id=mount.id, actor_user_id=principal.user.id, tenant_id=principal.tenant_id, detail_json={'name': mount.name, 'mount_scope': mount.mount_scope, 'runtime_type': mount.runtime_type, 'persona_deleted': persona_deleted, 'revoked_grants': int(revoked.rowcount or 0), 'deleted_channel_accounts': [row.platform for row in accounts], 'feishu_cleanup_ok': feishu_cleanup_ok}, ip_address=principal.ip_address)
    await db.commit(); return Response(status_code=status.HTTP_204_NO_CONTENT)

@router.post('/wizard', status_code=status.HTTP_201_CREATED)
async def create_agent_wizard(request: Request, db: DB, principal: Web) -> dict:
    raw_body = await request.body()
    if len(raw_body) > 1000000:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='请求参数不合法')
    try:
        body = AgentWizardRequest.model_validate_json(raw_body)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='请检查助手创建参数') from None
    mount_scope = body.mount_scope; runtime_type = body.runtime_type or 'hermes'
    if mount_scope == 'org_group' and principal.user.global_role != 'super_admin':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='仅租户超管可创建组织 Agent')
    if body.delegation_grants and (not body.confirmed_in_web):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='必须在 Web 页面显式确认授权')
    tenant = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id))
    valid_capability_scopes = {item['scope_key'] for item in get_agent_capability_scopes(tenant=tenant)}
    steward_scope_set = get_steward_scope_keys()
    seen_scopes: set[str] = set(); normalized_grants: list[tuple[WizardGrant, dict]] = []
    for grant in body.delegation_grants:
        if grant.scope_key not in valid_capability_scopes:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'未知权限标识: {grant.scope_key}')
        if grant.scope_key in seen_scopes:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='权限标识不可重复')
        seen_scopes.add(grant.scope_key); normalized_grants.append((grant, _normalize_grant_constraint(grant)))
    effective_allowed_scopes = list(dict.fromkeys(body.allowed_scopes_json))
    for grant, _ in normalized_grants:
        if grant.scope_key in steward_scope_set and grant.scope_key not in effective_allowed_scopes:
            effective_allowed_scopes.append(grant.scope_key)
    tenant = await _get_tenant(db, principal.tenant_id, lock=True)
    if principal.user.global_role != 'super_admin' and (not tenant.allow_employee_create_agent):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='当前租户未允许员工自建 Agent')
    await check_mount_quota(db, principal)
    if body.preferred_model_id is not None:
        preferred_provider = await db.scalar(select(AiModelProvider.id).where(AiModelProvider.tenant_id == principal.tenant_id, AiModelProvider.id == body.preferred_model_id))
        if preferred_provider is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='模型配置不存在')
    if body.model_provider_id is not None:
        provider_id = await db.scalar(select(AiModelProvider.id).where(AiModelProvider.tenant_id == principal.tenant_id, AiModelProvider.id == body.model_provider_id))
        if provider_id is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='模型配置不存在')
    if body.personal_model_id is not None:
        profile = await _load_user_model(db, principal, body.personal_model_id)
        if profile.api_key_encrypted and not tenant.allow_private_model_key:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='租户策略禁止使用私有模型 Key')
        prepared_override = _override_from_profile(profile)
    else:
        prepared_override = _prepare_model_override(body.model_override_json, None, allow_private_key=tenant.allow_private_model_key, preserve_existing_key=False)
    allow_personal_drawers = mount_scope != 'org_group'
    await _validate_drawer_ids(db, principal, list(body.default_drawer_ids_json), allow_personal=allow_personal_drawers)
    for _, constraint in normalized_grants:
        drawer_strings = constraint.get('drawer_ids', [])
        await _validate_drawer_ids(db, principal, [uuid.UUID(item) for item in drawer_strings], allow_personal=allow_personal_drawers)
    persona_created = False
    if body.persona_id is not None:
        persona = await db.scalar(select(AgentPersona).where(AgentPersona.tenant_id == principal.tenant_id, AgentPersona.id == body.persona_id, AgentPersona.deleted_at.is_(None)))
        if persona is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='角色不存在')
        if persona.status != 'active':
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='角色已停用')
        if mount_scope == 'org_group':
            valid_persona = persona.owner_scope == 'org_shared' and persona.owner_user_id is None
        else:
            valid_persona = persona.owner_scope == 'user_personal' and persona.owner_user_id == principal.user.id
        if not valid_persona:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='不可使用该角色')
    else:
        persona_name = body.persona_name or body.name
        persona = AgentPersona(tenant_id=principal.tenant_id, owner_scope='org_shared' if mount_scope == 'org_group' else 'user_personal', owner_user_id=None if mount_scope == 'org_group' else principal.user.id, name=persona_name, avatar=body.avatar, role_preset=body.role_preset, system_prompt=body.system_prompt, bound_skill_ids_json=list(body.bound_skill_ids_json), preferred_model_id=body.preferred_model_id or body.model_provider_id, default_drawer_ids_json=[str(item) for item in body.default_drawer_ids_json], allowed_extension_slots_json=list(body.allowed_extension_slots_json), status='active')
        db.add(persona); await db.flush(); persona_created = True
    selected_provider_id = None if body.personal_model_id is not None else (body.model_provider_id or persona.preferred_model_id)
    if selected_provider_id is not None:
        selected_exists = await db.scalar(select(AiModelProvider.id).where(AiModelProvider.tenant_id == principal.tenant_id, AiModelProvider.id == selected_provider_id))
        if selected_exists is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='模型配置不存在')
    raw_token, token_hash = generate_agent_token()
    expires_at = _now() + timedelta(days=body.token_expires_days) if body.token_expires_days is not None else None
    agent_type = body.token_agent_type or {'hermes': 'hermes', 'muse': 'muse'}.get(runtime_type, 'custom')
    token_name = body.token_name or f'{body.name} 专用令牌'[:120]
    token = AgentToken(tenant_id=principal.tenant_id, user_id=principal.user.id, name=token_name, agent_type=agent_type, token_hash=token_hash, token_secret_encrypted=encrypt_secret(raw_token), is_active=True, expires_at=expires_at)
    db.add(token); await db.flush()
    mount = StewardMount(tenant_id=principal.tenant_id, name=body.name, mount_scope=mount_scope, runtime_type=runtime_type, persona_id=persona.id, service_agent_token_id=token.id, owner_user_id=None if mount_scope == 'org_group' else principal.user.id, model_provider_id=selected_provider_id, model_override_json=prepared_override, entry_modes_json=list(body.entry_modes_json), allowed_scopes_json=effective_allowed_scopes, allowed_extension_slots_json=list(body.allowed_extension_slots_json) if body.allowed_extension_slots_json else list(persona.allowed_extension_slots_json or []), status=body.status)
    db.add(mount)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback(); raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='Agent 创建冲突，请重试') from None
    assignment = AgentAssignment(tenant_id=principal.tenant_id, mount_id=mount.id, user_id=principal.user.id, role='owner', assigned_by=principal.user.id)
    db.add(assignment); created_grants: list[AgentDelegationGrant] = []
    for grant, constraint in normalized_grants:
        row = AgentDelegationGrant(tenant_id=principal.tenant_id, agent_token_id=token.id, user_id=principal.user.id, scope_key=grant.scope_key, constraint_json=constraint, require_passphrase=grant.require_passphrase, confirmed_in_web_at=_now(), is_enabled=True, revoked_at=None)
        db.add(row); created_grants.append(row)
    provider = None
    if mount.model_provider_id is not None:
        provider = await db.scalar(select(AiModelProvider).where(AiModelProvider.tenant_id == principal.tenant_id, AiModelProvider.id == mount.model_provider_id))
    else:
        provider = await db.scalar(select(AiModelProvider).where(AiModelProvider.tenant_id == principal.tenant_id, AiModelProvider.capability_slot == 'text_llm').order_by(AiModelProvider.is_default.desc(), AiModelProvider.updated_at.desc()).limit(1))
    model = _model_summary(mount, provider, prepared_override)
    await record_audit(db, action='agent_hub.wizard_create', target_type='steward_mount', target_id=mount.id, actor_user_id=principal.user.id, tenant_id=principal.tenant_id, agent_token_id=token.id, detail_json={'name': mount.name, 'mount_scope': mount.mount_scope, 'runtime_type': mount.runtime_type, 'persona_id': str(mount.persona_id), 'persona_created': persona_created, 'model_provider_id': str(mount.model_provider_id) if mount.model_provider_id else None, 'model_source': model['source'], 'has_api_key': model['has_api_key'], 'api_key_masked': model['api_key_masked'], 'service_agent_token_id': str(token.id), 'agent_type': token.agent_type, 'allowed_scopes': list(effective_allowed_scopes), 'entry_modes': list(mount.entry_modes_json or []), 'delegation_scopes': [grant.scope_key for grant in created_grants], 'delegation_grant_ids': [str(grant.id) for grant in created_grants]}, ip_address=principal.ip_address)
    await db.commit(); payload = await _serialize_mounts(db, principal, [mount]); return payload[0]

@router.put('/{mount_id}/model')
async def update_agent_model(mount_id: uuid.UUID, request: Request, db: DB, principal: Web) -> dict:
    mount = await _get_mount(db, principal, mount_id, manage=True, lock=True); raw_body = await request.body()
    if len(raw_body) > 1000000:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='请求参数不合法')
    try:
        body = AgentModelUpdate.model_validate_json(raw_body)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='请检查模型配置参数') from None
    tenant = await _get_tenant(db, principal.tenant_id)
    existing_override = mount.model_override_json if isinstance(mount.model_override_json, dict) else {}
    new_provider_id = body.model_provider_id if 'model_provider_id' in body.model_fields_set else mount.model_provider_id
    provider_changed = new_provider_id != mount.model_provider_id
    if new_provider_id is not None:
        provider_exists = await db.scalar(select(AiModelProvider.id).where(AiModelProvider.tenant_id == principal.tenant_id, AiModelProvider.id == new_provider_id))
        if provider_exists is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='模型配置不存在')
    raw_override = dict(body.model_override_json or {})
    for field in ('model_id', 'base_url', 'api_protocol', 'temperature', 'max_tokens', 'top_p'):
        value = getattr(body, field)
        if value is not None:
            raw_override[field] = value
    if body.api_key is not None:
        raw_override['api_key'] = body.api_key.get_secret_value()
    if body.clear_api_key and 'api_key' in raw_override:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='不可同时提交清空与新的私有 Key')
    if body.personal_model_id is not None:
        profile = await _load_user_model(db, principal, body.personal_model_id)
        if profile.api_key_encrypted and not tenant.allow_private_model_key:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='租户策略禁止使用私有模型 Key')
        mount.model_provider_id = None
        mount.model_override_json = _override_from_profile(profile)
        new_provider_id = None
    else:
        explicit_override = bool(raw_override) or body.clear_api_key or 'model_override_json' in body.model_fields_set
        if explicit_override:
            preserve_key = not provider_changed and (not body.clear_api_key)
            mount.model_override_json = _prepare_model_override(raw_override, existing_override, allow_private_key=tenant.allow_private_model_key, preserve_existing_key=preserve_key)
        elif provider_changed:
            mount.model_override_json = {}
        mount.model_provider_id = new_provider_id; provider = None
    if mount.model_provider_id is not None:
        provider = await db.scalar(select(AiModelProvider).where(AiModelProvider.tenant_id == principal.tenant_id, AiModelProvider.id == mount.model_provider_id))
    else:
        provider = await db.scalar(select(AiModelProvider).where(AiModelProvider.tenant_id == principal.tenant_id, AiModelProvider.capability_slot == 'text_llm').order_by(AiModelProvider.is_default.desc(), AiModelProvider.updated_at.desc()).limit(1))
    model = _model_summary(mount, provider, mount.model_override_json)
    await record_audit(db, action='agent_hub.model_update', target_type='steward_mount', target_id=mount.id, actor_user_id=principal.user.id, tenant_id=principal.tenant_id, detail_json={'model_provider_id': str(mount.model_provider_id) if mount.model_provider_id else None, 'model_source': model['source'], 'has_api_key': model['has_api_key'], 'api_key_masked': model['api_key_masked'], 'override_fields': sorted((key for key in model['model_override_json'] if key not in ('has_api_key', 'api_key_masked')))}, ip_address=principal.ip_address)
    await db.commit(); payload = await _serialize_mounts(db, principal, [mount]); return payload[0]

@router.post('/{mount_id}/model/test')
async def test_agent_model(mount_id: uuid.UUID, request: Request, response: Response, db: DB, principal: Web) -> dict:
    """Connectivity probe for an assistant's pool or custom model config without leaking stored keys."""
    mount = await _get_mount(db, principal, mount_id, manage=True); raw_body = await request.body()
    if len(raw_body) > 1000000:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='请求参数不合法')
    try:
        body = AgentModelUpdate.model_validate_json(raw_body) if raw_body.strip() else AgentModelUpdate()
    except ValueError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='请检查模型配置参数') from None
    tenant = await _get_tenant(db, principal.tenant_id)
    existing_override = mount.model_override_json if isinstance(mount.model_override_json, dict) else {}
    raw_override = dict(body.model_override_json or {})
    for field in ('model_id', 'base_url', 'api_protocol', 'temperature', 'max_tokens', 'top_p'):
        value = getattr(body, field)
        if value is not None:
            raw_override[field] = value
    if body.api_key is not None:
        raw_override['api_key'] = body.api_key.get_secret_value()
    if body.clear_api_key and 'api_key' in raw_override:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='不可同时提交清空与新的私有 Key')
    cleaned = _validate_override_values(raw_override)
    plain_input = raw_override.get('api_key')
    if plain_input is not None and (not isinstance(plain_input, str)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='私有模型 Key 参数不合法')
    has_fresh_key = bool(isinstance(plain_input, str) and plain_input.strip() and ('****' not in plain_input))
    is_custom_payload = any((k in cleaned for k in ('base_url', 'model_id', 'api_protocol'))) or has_fresh_key
    fallback_saved_custom = not body.model_fields_set and mount.model_provider_id is None and any((k in existing_override for k in ('base_url', 'model_id')))
    if body.personal_model_id is not None:
        profile = await _load_user_model(db, principal, body.personal_model_id)
        if profile.api_key_encrypted and not tenant.allow_private_model_key:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='租户策略禁止使用私有模型 Key')
        base_url = _validate_url(profile.base_url); model_id = profile.model_id; api_protocol = profile.api_protocol
        effective_key = decrypt_secret(profile.api_key_encrypted) if profile.api_key_encrypted else ''
        perms = await resolve_user_permissions(db, principal.user)
        if principal.user.global_role != 'super_admin' and 'admin.models.manage' not in perms:
            parts = urlsplit(base_url); port = parts.port or (443 if parts.scheme == 'https' else 80)
            try:
                await validate_host_resolution(parts.hostname or '', port, allow_private=False)
            except ValueError:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='仅模型管理员可探测内网或本机模型地址，请使用公网模型地址') from None
    elif is_custom_payload or fallback_saved_custom:
        base_url_raw = cleaned.get('base_url') or existing_override.get('base_url')
        model_id = cleaned.get('model_id') or existing_override.get('model_id')
        api_protocol = cleaned.get('api_protocol') or existing_override.get('api_protocol') or 'openai_chat'
        if not base_url_raw or not model_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='请先填写模型接口地址和模型名称后再检测连通性')
        base_url = _validate_url(base_url_raw)
        if api_protocol not in ('openai_chat', 'openai_responses'):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='API 协议参数不合法')
        if has_fresh_key:
            if not tenant.allow_private_model_key:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='租户策略禁止使用私有模型 Key')
            effective_key = plain_input.strip()
        elif not body.clear_api_key and existing_override.get('api_key_encrypted') and str(existing_override.get('base_url') or '').rstrip('/') == base_url.rstrip('/'):
            # Only reuse a saved private key when probing the exact same endpoint to prevent key exfiltration.
            try:
                effective_key = decrypt_secret(str(existing_override['api_key_encrypted']))
            except Exception:
                effective_key = ''
        else:
            effective_key = ''
        perms = await resolve_user_permissions(db, principal.user)
        if principal.user.global_role != 'super_admin' and 'admin.models.manage' not in perms:
            parts = urlsplit(base_url); port = parts.port or (443 if parts.scheme == 'https' else 80)
            try:
                await validate_host_resolution(parts.hostname or '', port, allow_private=False)
            except ValueError:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='仅模型管理员可探测内网或本机模型地址，请使用公网模型地址') from None
    else:
        provider_id = body.model_provider_id if 'model_provider_id' in body.model_fields_set else mount.model_provider_id
        if provider_id is not None:
            provider = await db.scalar(select(AiModelProvider).where(AiModelProvider.tenant_id == principal.tenant_id, AiModelProvider.id == provider_id))
            if provider is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='模型配置不存在')
            if provider.capability_slot == 'embedding':
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='向量模型不能用于对话助手')
        else:
            provider = await db.scalar(select(AiModelProvider).where(AiModelProvider.tenant_id == principal.tenant_id, AiModelProvider.capability_slot == 'text_llm').order_by(AiModelProvider.is_default.desc(), AiModelProvider.updated_at.desc()).limit(1))
            if provider is None:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='当前租户尚未配置默认文本模型，请先在模型池配置或改用独立自定义 Key')
        base_url = provider.base_url; model_id = provider.model_id; api_protocol = provider.api_protocol
        effective_key = decrypt_secret(provider.api_key_encrypted) if provider.api_key_encrypted else ''
    status_str, msg = await _probe_openai_endpoint(base_url=base_url, api_key=effective_key, model_id=model_id, capability_slot='text_llm', api_protocol=api_protocol)
    if effective_key:
        msg = msg.replace(effective_key, '[REDACTED]')
    response.headers['Cache-Control'] = 'no-store'
    return {'status': status_str, 'message': redact_text(msg)}

async def _get_target_user(db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID) -> User:
    user = await db.scalar(select(User).where(User.tenant_id == tenant_id, User.id == user_id))
    if user is None or user.status != 'active':
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='员工不存在或已停用')
    return user

@router.post('/{mount_id}/assignments', status_code=status.HTTP_201_CREATED)
async def add_assignment(mount_id: uuid.UUID, body: AssignmentWrite, db: DB, principal: Web) -> dict:
    _require_super_admin(principal); mount = await _get_mount(db, principal, mount_id, manage=True, lock=True)
    await _get_target_user(db, principal.tenant_id, body.user_id)
    existing = await db.scalar(select(AgentAssignment).where(AgentAssignment.tenant_id == principal.tenant_id, AgentAssignment.mount_id == mount.id, AgentAssignment.user_id == body.user_id))
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该员工已分配此 Agent')
    assignment = AgentAssignment(tenant_id=principal.tenant_id, mount_id=mount.id, user_id=body.user_id, role=body.role, assigned_by=principal.user.id)
    db.add(assignment)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback(); raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该员工已分配此 Agent') from None
    await record_audit(db, action='agent_hub.assignment_add', target_type='steward_mount', target_id=mount.id, actor_user_id=principal.user.id, tenant_id=principal.tenant_id, detail_json={'assignment_id': str(assignment.id), 'user_id': str(body.user_id), 'role': body.role}, ip_address=principal.ip_address)
    await db.commit(); return _serialize_assignment(assignment)

async def _remove_assignment_impl(db: AsyncSession, principal: AuthPrincipal, mount_id: uuid.UUID, user_id: uuid.UUID) -> None:
    _require_super_admin(principal); mount = await _get_mount(db, principal, mount_id, manage=True, lock=True)
    assignment = await db.scalar(select(AgentAssignment).where(AgentAssignment.tenant_id == principal.tenant_id, AgentAssignment.mount_id == mount.id, AgentAssignment.user_id == user_id).with_for_update())
    if assignment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='分配记录不存在')
    role = assignment.role; await db.delete(assignment)
    await record_audit(db, action='agent_hub.assignment_remove', target_type='steward_mount', target_id=mount.id, actor_user_id=principal.user.id, tenant_id=principal.tenant_id, detail_json={'user_id': str(user_id), 'role': role}, ip_address=principal.ip_address)
    await db.commit()

@router.delete('/{mount_id}/assignments', status_code=status.HTTP_204_NO_CONTENT)
async def remove_assignment(mount_id: uuid.UUID, request: Request, db: DB, principal: Web, user_id: uuid.UUID | None=Query(default=None)) -> None:
    body_user_id: uuid.UUID | None = None; raw_body = await request.body()
    if raw_body.strip():
        try:
            parsed = json.loads(raw_body)
            if not isinstance(parsed, dict) or not (parsed.get('user_id') or parsed.get('employee_id')):
                raise ValueError
            body_user_id = uuid.UUID(str(parsed.get('user_id') or parsed.get('employee_id')))
        except (ValueError, TypeError):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='请提供员工 ID') from None
    target_user_id = user_id or body_user_id
    if target_user_id is None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='请提供员工 ID')
    await _remove_assignment_impl(db, principal, mount_id, target_user_id)

@router.delete('/{mount_id}/assignments/{user_id}', status_code=status.HTTP_204_NO_CONTENT)
async def remove_assignment_by_path(mount_id: uuid.UUID, user_id: uuid.UUID, db: DB, principal: Web) -> None:
    await _remove_assignment_impl(db, principal, mount_id, user_id)

def _normalize_platform(raw: str) -> str:
    platform = CHANNEL_PLATFORMS.get(raw.strip().lower())
    if platform is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='当前仅支持飞书机器人通道')
    return platform

def _ensure_token_usable(token: AgentToken) -> None:
    if not token.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Agent Token 已停用')
    if token.expires_at is not None and token.expires_at <= _now():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Agent Token 已过期')

async def _ensure_channel_quota(db: AsyncSession, tenant_id: uuid.UUID, *, exclude_account_id: uuid.UUID | None=None) -> None:
    tenant = await _get_tenant(db, tenant_id, lock=True)
    stmt = select(func.count()).select_from(AgentChannelAccount).where(AgentChannelAccount.tenant_id == tenant_id, AgentChannelAccount.status.in_(ACTIVE_CHANNEL_STATUSES))
    if exclude_account_id is not None:
        stmt = stmt.where(AgentChannelAccount.id != exclude_account_id)
    active = await db.scalar(stmt) or 0
    if active >= tenant.max_channel_accounts:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='租户通道账号配额已满')

@dataclass(frozen=True)
class _ChannelReservation:
    tenant_id: uuid.UUID; account_id: uuid.UUID; created: bool = False; reserved: bool = False; previous_status: str | None = None

    @property
    def needs_release(self) -> bool:
        return self.created or self.reserved

async def _reserve_channel_slot(db: AsyncSession, *, tenant_id: uuid.UUID, mount_id: uuid.UUID, platform: str) -> _ChannelReservation:
    """Serialize channel slot allocation per tenant and commit before external I/O."""
    try:
        tenant = await _get_tenant(db, tenant_id, lock=True)
    except HTTPException:
        await db.rollback(); raise
    row = await db.scalar(select(AgentChannelAccount).where(AgentChannelAccount.tenant_id == tenant_id, AgentChannelAccount.mount_id == mount_id, AgentChannelAccount.platform == platform).with_for_update().execution_options(populate_existing=True))
    if row is not None and row.status in ACTIVE_CHANNEL_STATUSES:
        account_id = row.id; await db.commit(); return _ChannelReservation(tenant_id=tenant_id, account_id=account_id)
    active = await db.scalar(select(func.count()).select_from(AgentChannelAccount).where(AgentChannelAccount.tenant_id == tenant_id, AgentChannelAccount.status.in_(ACTIVE_CHANNEL_STATUSES))) or 0
    if active >= tenant.max_channel_accounts:
        await db.rollback(); raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='租户通道账号配额已满')
    created = row is None; previous_status = None if created else row.status
    if row is None:
        row = AgentChannelAccount(tenant_id=tenant_id, mount_id=mount_id, platform=platform, account_label='', external_app_id=None, bot_open_id=None, credentials_encrypted='', status='pending')
        db.add(row)
    else:
        row.status = 'pending'
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback(); raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='关联状态已变化，请重新打开机器人设置') from None
    account_id = row.id; await db.commit()
    return _ChannelReservation(tenant_id=tenant_id, account_id=account_id, created=created, reserved=True, previous_status=previous_status)

async def _release_channel_reservation(db: AsyncSession, reservation: _ChannelReservation | None) -> None:
    if reservation is None or not reservation.needs_release:
        return
    try:
        row = await db.scalar(select(AgentChannelAccount).where(AgentChannelAccount.tenant_id == reservation.tenant_id, AgentChannelAccount.id == reservation.account_id).with_for_update().execution_options(populate_existing=True))
        if row is None or row.status != 'pending':
            await db.rollback(); return
        if reservation.created:
            await db.delete(row)
        else:
            row.status = reservation.previous_status or 'unconfigured'
        await db.commit()
    except Exception:
        await db.rollback(); logger.warning('Failed to release channel reservation', exc_info=True)

def _desired_channel_status(command: FeishuCommand, output: FeishuResult) -> str:
    if command.action == 'unlink':
        return 'unconfigured'
    status_map = {'linked': 'connected', 'waiting': 'pending', 'ready': 'pending', 'idle': 'unconfigured'}
    result = status_map[output.state]
    if command.action == 'verify' and command.app_secret is not None and (output.state == 'idle'):
        result = 'pending'
    if command.action == 'cancel' and output.state != 'linked':
        result = 'unconfigured'
    return result

@router.post('/{mount_id}/channels/{platform}/bind')
async def bind_channel(mount_id: uuid.UUID, platform: str, request: Request, response: Response, db: DB, principal: Web) -> FeishuResult | WeixinResult:
    normalized_platform = _normalize_platform(platform); mount = await _get_mount(db, principal, mount_id, manage=True)
    raw_body = await request.body()
    if len(raw_body) > 100000:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='请求参数不合法')
    try:
        command = FeishuCommand.model_validate_json(raw_body)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='请检查飞书操作、应用凭据或扫码会话') from None
    token = await db.scalar(select(AgentToken).where(AgentToken.tenant_id == principal.tenant_id, AgentToken.id == mount.service_agent_token_id))
    if token is None or (token.user_id != principal.user.id and principal.user.global_role != 'super_admin'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='只能管理与本人专用 Token 绑定的 Agent 通道')
    if command.action not in ('status', 'unlink', 'cancel'):
        _ensure_token_usable(token)
    if command.action in RESERVING_CHANNEL_ACTIONS and (not token.token_secret_encrypted):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='该助手的运行时令牌不可用，请删除后重新创建助手再绑定飞书')
    config = get_settings()
    if len(config.effective_hermes_key) < 32:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail='请配置 HERMES_AGENT_KEY 并启动 hermes-agent 服务')
    payload = command.model_dump(mode='json', exclude_none=True)
    if command.app_secret:
        payload['app_secret'] = command.app_secret.get_secret_value()
    tenant_id = principal.tenant_id; mount_uuid = mount.id; token_uuid = token.id; token_hash = token.token_hash
    actor_id = principal.user.id; actor_ip = principal.ip_address
    headers = {'Authorization': f'Bearer {config.effective_hermes_key}', 'X-Mount-ID': str(mount_uuid), 'X-Token-Hash': token_hash}
    reservation: _ChannelReservation | None = None
    if command.action in RESERVING_CHANNEL_ACTIONS:
        reservation = await _reserve_channel_slot(db, tenant_id=tenant_id, mount_id=mount_uuid, platform=normalized_platform)
    else:
        await db.commit()
    try:
        try:
            target_path = '/manage/weixin' if normalized_platform == 'weixin' else '/manage'
            async with httpx.AsyncClient(timeout=35, trust_env=False) as client:
                result = await client.post(config.effective_hermes_url + target_path, headers=headers, json=payload)
            if result.status_code != 200:
                messages = {401: '请核对两个服务的 HERMES_AGENT_KEY', 403: '此 Hermes 服务的专用 Token 与当前挂载不匹配', 409: '关联状态已变化，请重新打开设置', 410: '二维码或确认会话已失效，请重新开始', 422: '平台未能验证机器人，请检查应用凭据、机器人能力和发布状态', 424: '无法读取群列表，请检查群信息权限和应用发布状态后刷新'}
                raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=messages.get(result.status_code, '通道服务暂不可用，请稍后重试'))
            schema_cls = WeixinResult if normalized_platform == 'weixin' else FeishuResult
            output = schema_cls.model_validate(result.json())
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning('hermes-agent call failed platform=%s action=%s err=%s', normalized_platform, command.action, type(exc).__name__)
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail='无法连接 hermes-agent 服务，请检查配置') from None
    except Exception:
        await _release_channel_reservation(db, reservation); raise
    desired_status = _desired_channel_status(command, output)
    existing = await db.scalar(select(AgentChannelAccount).where(AgentChannelAccount.tenant_id == tenant_id, AgentChannelAccount.mount_id == mount_uuid, AgentChannelAccount.platform == normalized_platform))
    should_write = existing is not None or output.state in ('waiting', 'ready', 'linked') or (command.action == 'verify' and command.app_secret is not None)
    channel_status = desired_status
    try:
        if should_write:
            await _get_tenant(db, tenant_id, lock=True)
            row = await db.scalar(select(AgentChannelAccount).where(AgentChannelAccount.tenant_id == tenant_id, AgentChannelAccount.mount_id == mount_uuid, AgentChannelAccount.platform == normalized_platform).with_for_update().execution_options(populate_existing=True))
            if reservation is not None and reservation.created and (desired_status == 'unconfigured'):
                if row is not None:
                    await db.delete(row)
                channel_status = 'unconfigured'
            else:
                target_active = desired_status != 'unconfigured'
                if (row is None or row.status == 'unconfigured') and target_active:
                    await _ensure_channel_quota(db, tenant_id, exclude_account_id=row.id if row is not None else None)
                if row is None:
                    row = AgentChannelAccount(tenant_id=tenant_id, mount_id=mount_uuid, platform=normalized_platform, account_label='', external_app_id=None, bot_open_id=None, credentials_encrypted='', status='unconfigured')
                    db.add(row)
                if desired_status == 'unconfigured':
                    row.status = 'unconfigured'; row.external_app_id = None; row.bot_open_id = None; row.credentials_encrypted = ''
                    row.last_error = None; row.account_label = ''
                else:
                    row.status = desired_status
                    if command.action == 'verify' and command.app_secret is not None:
                        secret_payload = json.dumps({'app_id': command.app_id or '', 'app_secret': command.app_secret.get_secret_value()}, separators=(',', ':'))
                        row.credentials_encrypted = encrypt_secret(secret_payload)
                        if output.app_id or command.app_id:
                            row.external_app_id = output.app_id or command.app_id
                    else:
                        if output.app_id:
                            row.external_app_id = output.app_id
                        elif command.app_id:
                            row.external_app_id = command.app_id
                        if not row.credentials_encrypted and row.external_app_id:
                            row.credentials_encrypted = encrypt_secret(json.dumps({'app_id': row.external_app_id}, separators=(',', ':')))
                    if output.bot_name:
                        row.account_label = output.bot_name[:120]
                    elif output.app_id and (not row.account_label):
                        row.account_label = output.app_id[:120]
                    row.last_error = None
                    if output.online:
                        row.last_heartbeat_at = _now()
                try:
                    await db.flush()
                except IntegrityError:
                    dup_msg = '该微信账号已绑定其他助手' if normalized_platform == 'weixin' else '该飞书应用已绑定其他助手'
                    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=dup_msg) from None
                channel_status = row.status
        # Clean up personal WeChat DM routing when unlinking this mount
        if normalized_platform == 'weixin' and command.action == 'unlink':
            wx_bindings = (await db.scalars(select(ChannelBinding).where(ChannelBinding.tenant_id == tenant_id, ChannelBinding.platform == 'weixin_dm', ChannelBinding.enabled.is_(True)))).all()
            for b in wx_bindings:
                responders = [str(m) for m in (b.responder_mount_ids_json or []) if str(m) != str(mount_uuid)]
                changed = len(responders) != len(b.responder_mount_ids_json or []) or b.primary_broadcaster_mount_id == mount_uuid
                if changed:
                    b.responder_mount_ids_json = responders
                    if b.primary_broadcaster_mount_id == mount_uuid:
                        b.primary_broadcaster_mount_id = uuid.UUID(responders[0]) if responders else None
                    if not responders and b.primary_broadcaster_mount_id is None:
                        b.enabled = False
        # Auto-pair the Web-authenticated owner's personal WeChat DM immediately upon QR confirm
        ext_wx_user = getattr(output, 'external_user_id', None) if normalized_platform == 'weixin' else None
        if command.action == 'confirm' and output.state == 'linked' and ext_wx_user:
            owner_user = await db.scalar(select(User).where(User.id == principal.user.id, User.tenant_id == tenant_id, User.status == 'active'))
            if owner_user is not None:
                now = _now()
                link = await db.scalar(select(ExternalIdentityLink).where(ExternalIdentityLink.tenant_id == tenant_id, ExternalIdentityLink.platform == 'weixin_dm', ExternalIdentityLink.external_user_id == ext_wx_user))
                if link is not None and link.user_id != owner_user.id:
                    try:
                        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
                            await client.post(config.effective_hermes_url + '/manage/weixin', headers=headers, json={'action': 'unlink'})
                    except httpx.HTTPError:
                        pass
                    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该微信账号已绑定其他用户，请先解绑后再试')
                if link is None:
                    link = ExternalIdentityLink(tenant_id=tenant_id, user_id=owner_user.id, platform='weixin_dm', external_user_id=ext_wx_user, verified_at=now)
                    db.add(link); await db.flush()
                else:
                    link.verified_at = now
                wx_assignment = await db.scalar(select(AgentAssignment).where(AgentAssignment.tenant_id == tenant_id, AgentAssignment.mount_id == mount_uuid, AgentAssignment.user_id == owner_user.id))
                if wx_assignment is None:
                    db.add(AgentAssignment(tenant_id=tenant_id, mount_id=mount_uuid, user_id=owner_user.id, role='owner'))
                wx_owner_mode = 'self_runtime' if mount.runtime_type == 'self_runtime' else 'external_steward'
                active_drawers = (await db.scalars(select(Drawer).where(Drawer.tenant_id == tenant_id, Drawer.status == 'active', Drawer.ai_privacy_mode != 'disabled'))).all()
                acc_ids: list[str] = []
                for d in active_drawers:
                    acc = await resolve_drawer_access(db, owner_user, d)
                    if acc.has_access and not acc.via_audit_ticket:
                        acc_ids.append(str(d.id))
                binding = await db.scalar(select(ChannelBinding).where(ChannelBinding.tenant_id == tenant_id, ChannelBinding.platform == 'weixin_dm', ChannelBinding.external_chat_id == ext_wx_user))
                if binding is not None and binding.external_identity_link_id != link.id:
                    try:
                        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
                            await client.post(config.effective_hermes_url + '/manage/weixin', headers=headers, json={'action': 'unlink'})
                    except httpx.HTTPError:
                        pass
                    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该微信私聊已绑定其他身份，请联系管理员在「管理后台 → 通道与日志」处理')
                if binding is None:
                    db.add(ChannelBinding(tenant_id=tenant_id, platform='weixin_dm', external_chat_id=ext_wx_user, external_identity_link_id=link.id, display_name=f'{owner_user.display_name} 个人微信'[:120], bound_drawer_ids_json=acc_ids, owner_mode=wx_owner_mode, primary_broadcaster_mount_id=mount_uuid, responder_mount_ids_json=[str(mount_uuid)], max_agent_hops=2, realtime_broadcast_enabled=False, allow_ingest_files=False, enabled=True))
                else:
                    responders = list(binding.responder_mount_ids_json or [])
                    if str(mount_uuid) not in responders:
                        responders.append(str(mount_uuid))
                    binding.owner_mode = wx_owner_mode
                    if binding.primary_broadcaster_mount_id is None:
                        binding.primary_broadcaster_mount_id = mount_uuid
                    binding.responder_mount_ids_json = responders
                    binding.bound_drawer_ids_json = list(dict.fromkeys([*(binding.bound_drawer_ids_json or []), *acc_ids]))
                    binding.enabled = True
        if command.action not in ('status', 'poll'):
            await record_audit(db, action=f'agent_hub.channel_{command.action}', target_type='steward_mount', target_id=mount_uuid, actor_user_id=actor_id, tenant_id=tenant_id, agent_token_id=token_uuid, detail_json={'platform': normalized_platform, 'feishu_state': output.state, 'channel_status': channel_status}, ip_address=actor_ip)
        await db.commit()
    except HTTPException:
        await db.rollback(); await _release_channel_reservation(db, reservation); raise
    except IntegrityError:
        await db.rollback(); await _release_channel_reservation(db, reservation)
        dup_msg = '该微信账号已绑定其他助手' if normalized_platform == 'weixin' else '该飞书应用已绑定其他助手'
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=dup_msg) from None
    except Exception:
        await db.rollback(); await _release_channel_reservation(db, reservation); raise
    response.headers['Cache-Control'] = 'no-store'; return output
