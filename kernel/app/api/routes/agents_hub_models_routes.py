"""Agent Hub personal model profile CRUD and assistant model override/test routes."""
import logging
import uuid
from typing import Annotated
from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import require_internal_service, require_web_session
from app.core.redaction import redact_text
from app.core.security import decrypt_secret, encrypt_secret
from app.db.session import get_db
from app.models import (
    StewardMount, UserModelProfile,
)
from app.services.audit_service import record_audit
from app.services.permission_service import AuthPrincipal

from app.api.routes.agents_hub_helpers import (
    AgentModelUpdate,
    UserModelProfileTest,
    UserModelProfileWrite,
    _decrypt_safe,
    _ensure_provider_exists,
    _ensure_ssrf_safe,
    _err,
    _merge_override_input,
    _model_summary,
    _now,
    _override_from_profile,
    _parse_json_model,
    _prepare_model_override,
    _require_private_key_allowed,
    _resolve_provider_for_mount,
    _serialize_mounts,
    _serialize_user_model,
    _validate_override_values,
    _validate_url,
)

router = APIRouter(tags=['Agents Hub'])
logger = logging.getLogger(__name__)
DB = Annotated[AsyncSession, Depends(get_db)]
Web = Annotated[AuthPrincipal, Depends(require_web_session)]
Svc = Annotated[None, Depends(require_internal_service)]

async def _hub_probe_openai_endpoint(*args, **kwargs):
    import app.api.routes.agents_hub as _hub
    return await _hub._probe_openai_endpoint(*args, **kwargs)


async def _hub_get_mount(*args, **kwargs):
    import app.api.routes.agents_hub as _hub
    return await _hub._get_mount(*args, **kwargs)


async def _hub_get_tenant(*args, **kwargs):
    import app.api.routes.agents_hub as _hub
    return await _hub._get_tenant(*args, **kwargs)


async def _hub_resolve_user_permissions(*args, **kwargs):
    import app.api.routes.agents_hub as _hub
    return await _hub.resolve_user_permissions(*args, **kwargs)


async def _load_user_model(db: AsyncSession, principal: AuthPrincipal, profile_id: uuid.UUID) -> UserModelProfile:
    row = await db.scalar(select(UserModelProfile).where(UserModelProfile.id == profile_id, UserModelProfile.tenant_id == principal.tenant_id, UserModelProfile.owner_user_id == principal.user.id))
    if row is None:
        raise _err(404, '个人自定义模型不存在')
    return row


async def _sync_mounts_for_profile(db: AsyncSession, principal: AuthPrincipal, profile: UserModelProfile, *, deleted: bool = False) -> None:
    target_id = str(profile.id)
    mounts = (await db.scalars(select(StewardMount).where(StewardMount.tenant_id == principal.tenant_id, StewardMount.owner_user_id == principal.user.id, StewardMount.deleted_at.is_(None)))).all()
    for mount in mounts:
        override = mount.model_override_json if isinstance(mount.model_override_json, dict) else {}
        if str(override.get('profile_id') or '') != target_id:
            continue
        if deleted:
            mount.model_override_json = {k: v for k, v in override.items() if k not in ('profile_id', 'profile_name')}
        else:
            mount.model_provider_id = None
            mount.model_override_json = _override_from_profile(profile)


async def _audit_personal_model(db: AsyncSession, principal: AuthPrincipal, action: str, target_id: uuid.UUID, detail: dict) -> None:
    await record_audit(db, action=action, target_type='user_model_profile', target_id=target_id, actor_user_id=principal.user.id, tenant_id=principal.tenant_id, detail_json=detail, ip_address=principal.ip_address)


@router.get('/my-models')
async def list_my_models(db: DB, principal: Web) -> list[dict]:
    rows = (await db.scalars(select(UserModelProfile).where(UserModelProfile.tenant_id == principal.tenant_id, UserModelProfile.owner_user_id == principal.user.id).order_by(UserModelProfile.updated_at.desc(), UserModelProfile.id))).all()
    return [_serialize_user_model(row) for row in rows]


@router.post('/my-models', status_code=status.HTTP_201_CREATED)
async def create_my_model(body: UserModelProfileWrite, db: DB, principal: Web) -> dict:
    tenant = await _hub_get_tenant(db, principal.tenant_id)
    base_url, model_id = _validate_url(body.base_url), body.model_id.strip()
    if not model_id:
        raise _err(400, '模型 ID 不能为空')
    plain_key = body.api_key.get_secret_value().strip() if body.api_key is not None else ''
    encrypted = ''
    if plain_key and '****' not in plain_key:
        _require_private_key_allowed(tenant.allow_private_model_key)
        encrypted = encrypt_secret(plain_key)
    row = UserModelProfile(tenant_id=principal.tenant_id, owner_user_id=principal.user.id, name=body.name.strip(), base_url=base_url, api_key_encrypted=encrypted, api_protocol=body.api_protocol, model_id=model_id, temperature=body.temperature, max_tokens=body.max_tokens)
    db.add(row)
    await db.flush()
    out = _serialize_user_model(row)
    await _audit_personal_model(db, principal, 'agent_hub.personal_model_create', row.id, {'name': row.name, 'model_id': row.model_id, 'has_api_key': out['has_api_key'], 'api_key_masked': out['api_key_masked']})
    await db.commit()
    return out


@router.put('/my-models/{profile_id}')
async def update_my_model(profile_id: uuid.UUID, body: UserModelProfileWrite, db: DB, principal: Web) -> dict:
    tenant = await _hub_get_tenant(db, principal.tenant_id)
    row = await _load_user_model(db, principal, profile_id)
    plain_key = body.api_key.get_secret_value().strip() if body.api_key is not None else ''
    if body.clear_api_key and plain_key and '****' not in plain_key:
        raise _err(400, '不可同时提交清空与新的私有 Key')
    row.name, row.base_url, row.model_id = body.name.strip(), _validate_url(body.base_url), body.model_id.strip()
    row.api_protocol, row.temperature, row.max_tokens = body.api_protocol, body.temperature, body.max_tokens
    if body.clear_api_key:
        row.api_key_encrypted = ''
    elif plain_key and '****' not in plain_key:
        _require_private_key_allowed(tenant.allow_private_model_key)
        row.api_key_encrypted = encrypt_secret(plain_key)
    row.updated_at = _now()
    await _sync_mounts_for_profile(db, principal, row, deleted=False)
    out = _serialize_user_model(row)
    await _audit_personal_model(db, principal, 'agent_hub.personal_model_update', row.id, {'name': row.name, 'model_id': row.model_id, 'has_api_key': out['has_api_key'], 'api_key_masked': out['api_key_masked']})
    await db.commit()
    return out


@router.delete('/my-models/{profile_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_my_model(profile_id: uuid.UUID, db: DB, principal: Web) -> Response:
    row = await _load_user_model(db, principal, profile_id)
    name = row.name
    await _sync_mounts_for_profile(db, principal, row, deleted=True)
    await db.delete(row)
    await _audit_personal_model(db, principal, 'agent_hub.personal_model_delete', profile_id, {'name': name})
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _probe_and_respond(response: Response, *, base_url: str, api_key: str, model_id: str, api_protocol: str) -> dict:
    status_str, msg = await _hub_probe_openai_endpoint(base_url=base_url, api_key=api_key, model_id=model_id, capability_slot='text_llm', api_protocol=api_protocol)
    if api_key:
        msg = msg.replace(api_key, '[REDACTED]')
    response.headers['Cache-Control'] = 'no-store'
    return {'status': status_str, 'message': redact_text(msg)}


@router.post('/my-models/test')
async def test_my_model(body: UserModelProfileTest, response: Response, db: DB, principal: Web) -> dict:
    tenant = await _hub_get_tenant(db, principal.tenant_id)
    saved = await _load_user_model(db, principal, body.profile_id) if body.profile_id else None
    base_url_raw = body.base_url or (saved.base_url if saved else None)
    model_id = (body.model_id or (saved.model_id if saved else '')).strip()
    api_protocol = body.api_protocol or (saved.api_protocol if saved else 'openai_chat')
    if not base_url_raw or not model_id:
        raise _err(400, '请先填写模型接口地址和模型名称后再检测连通性')
    base_url = _validate_url(base_url_raw)
    plain_key = body.api_key.get_secret_value().strip() if body.api_key is not None else ''
    if plain_key and '****' not in plain_key:
        _require_private_key_allowed(tenant.allow_private_model_key)
        effective_key = plain_key
    elif saved and saved.api_key_encrypted and saved.base_url.rstrip('/') == base_url.rstrip('/'):
        effective_key = _decrypt_safe(saved.api_key_encrypted)
    else:
        effective_key = ''
    await _ensure_ssrf_safe(db, principal, base_url)
    return await _probe_and_respond(response, base_url=base_url, api_key=effective_key, model_id=model_id, api_protocol=api_protocol)



@router.put('/{mount_id}/model')
async def update_agent_model(mount_id: uuid.UUID, request: Request, db: DB, principal: Web) -> dict:
    mount = await _hub_get_mount(db, principal, mount_id, manage=True, lock=True)
    body: AgentModelUpdate = await _parse_json_model(request, AgentModelUpdate, '请检查模型配置参数')
    tenant = await _hub_get_tenant(db, principal.tenant_id)
    existing_override = mount.model_override_json if isinstance(mount.model_override_json, dict) else {}
    new_provider_id = body.model_provider_id if 'model_provider_id' in body.model_fields_set else mount.model_provider_id
    provider_changed = new_provider_id != mount.model_provider_id
    await _ensure_provider_exists(db, principal.tenant_id, new_provider_id)
    raw_override = _merge_override_input(body)
    if body.personal_model_id is not None:
        profile = await _load_user_model(db, principal, body.personal_model_id)
        if profile.api_key_encrypted:
            _require_private_key_allowed(tenant.allow_private_model_key)
        mount.model_provider_id, mount.model_override_json = None, _override_from_profile(profile)
    else:
        if raw_override or body.clear_api_key or 'model_override_json' in body.model_fields_set:
            mount.model_override_json = _prepare_model_override(raw_override, existing_override, allow_private_key=tenant.allow_private_model_key, preserve_existing_key=not provider_changed and not body.clear_api_key)
        elif provider_changed:
            mount.model_override_json = {}
        mount.model_provider_id = new_provider_id
    provider = await _resolve_provider_for_mount(db, principal.tenant_id, mount.model_provider_id)
    model = _model_summary(mount, provider, mount.model_override_json)
    await record_audit(db, action='agent_hub.model_update', target_type='steward_mount', target_id=mount.id, actor_user_id=principal.user.id, tenant_id=principal.tenant_id, detail_json={'model_provider_id': str(mount.model_provider_id) if mount.model_provider_id else None, 'model_source': model['source'], 'has_api_key': model['has_api_key'], 'api_key_masked': model['api_key_masked'], 'override_fields': sorted(k for k in model['model_override_json'] if k not in ('has_api_key', 'api_key_masked'))}, ip_address=principal.ip_address)
    await db.commit()
    return (await _serialize_mounts(db, principal, [mount]))[0]


@router.post('/{mount_id}/model/test')
async def test_agent_model(mount_id: uuid.UUID, request: Request, response: Response, db: DB, principal: Web) -> dict:
    """Connectivity probe for an assistant's pool or custom model config without leaking stored keys."""
    mount = await _hub_get_mount(db, principal, mount_id, manage=True)
    body: AgentModelUpdate = await _parse_json_model(request, AgentModelUpdate, '请检查模型配置参数', allow_empty=True)
    tenant = await _hub_get_tenant(db, principal.tenant_id)
    existing_override = mount.model_override_json if isinstance(mount.model_override_json, dict) else {}
    raw_override = _merge_override_input(body)
    cleaned = _validate_override_values(raw_override)
    plain_input = raw_override.get('api_key')
    if plain_input is not None and not isinstance(plain_input, str):
        raise _err(400, '私有模型 Key 参数不合法')
    has_fresh_key = bool(isinstance(plain_input, str) and plain_input.strip() and '****' not in plain_input)
    is_custom = any(k in cleaned for k in ('base_url', 'model_id', 'api_protocol')) or has_fresh_key
    fallback_custom = not body.model_fields_set and mount.model_provider_id is None and any(k in existing_override for k in ('base_url', 'model_id'))
    if body.personal_model_id is not None:
        profile = await _load_user_model(db, principal, body.personal_model_id)
        if profile.api_key_encrypted:
            _require_private_key_allowed(tenant.allow_private_model_key)
        base_url, model_id, api_protocol = _validate_url(profile.base_url), profile.model_id, profile.api_protocol
        effective_key = decrypt_secret(profile.api_key_encrypted) if profile.api_key_encrypted else ''
        await _ensure_ssrf_safe(db, principal, base_url)
    elif is_custom or fallback_custom:
        base_url_raw = cleaned.get('base_url') or existing_override.get('base_url')
        model_id = cleaned.get('model_id') or existing_override.get('model_id')
        api_protocol = cleaned.get('api_protocol') or existing_override.get('api_protocol') or 'openai_chat'
        if not base_url_raw or not model_id:
            raise _err(400, '请先填写模型接口地址和模型名称后再检测连通性')
        base_url = _validate_url(base_url_raw)
        if api_protocol not in ('openai_chat', 'openai_responses'):
            raise _err(400, 'API 协议参数不合法')
        if has_fresh_key:
            _require_private_key_allowed(tenant.allow_private_model_key)
            effective_key = plain_input.strip()
        elif not body.clear_api_key and existing_override.get('api_key_encrypted') and str(existing_override.get('base_url') or '').rstrip('/') == base_url.rstrip('/'):
            # Only reuse a saved private key when probing the exact same endpoint to prevent key exfiltration.
            effective_key = _decrypt_safe(existing_override['api_key_encrypted'])
        else:
            effective_key = ''
        await _ensure_ssrf_safe(db, principal, base_url)
    else:
        provider_id = body.model_provider_id if 'model_provider_id' in body.model_fields_set else mount.model_provider_id
        provider = await _resolve_provider_for_mount(db, principal.tenant_id, provider_id)
        if provider is None:
            raise _err(404 if provider_id is not None else 400, '模型配置不存在' if provider_id is not None else '当前租户尚未配置默认文本模型，请先在模型池配置或改用独立自定义 Key')
        if provider_id is not None and provider.capability_slot == 'embedding':
            raise _err(400, '向量模型不能用于对话助手')
        base_url, model_id, api_protocol = provider.base_url, provider.model_id, provider.api_protocol
        effective_key = decrypt_secret(provider.api_key_encrypted) if provider.api_key_encrypted else ''
    return await _probe_and_respond(response, base_url=base_url, api_key=effective_key, model_id=model_id, api_protocol=api_protocol)

