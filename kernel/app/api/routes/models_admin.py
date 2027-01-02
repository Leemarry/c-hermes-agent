import time
import uuid
from datetime import datetime, timezone
import httpx
from fastapi import APIRouter, Body, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import require_permission, require_web_session
from app.core.redaction import redact_text, strip_sensitive_keys
from app.core.security import decrypt_secret, encrypt_secret, mask_secret
from app.db.session import get_db
from app.models.wiki_and_ai import AiModelProvider
from app.schemas import AiModelProviderOut, AiModelProviderUpsert
from app.services.audit_service import record_audit
from app.services.model_presets import get_model_presets
from app.services.permission_service import AuthPrincipal
from app.services.prompt_registry_service import (
    MAX_PROMPT_LEN,
    list_tenant_prompts,
    update_tenant_prompt,
)

router = APIRouter(prefix='/admin/models', tags=['AI Model Providers'])


def _normalize_provider_key(raw_provider: str) -> str:
    clean = raw_provider.strip().replace(' ', '_')
    return clean if clean.startswith('custom_') else f'custom_{clean}'


def _serialize_provider(p: AiModelProvider) -> AiModelProviderOut:
    plain_key = decrypt_secret(p.api_key_encrypted) if p.api_key_encrypted else ''
    return AiModelProviderOut(
        id=p.id,
        provider_key=p.provider_key,
        display_name=p.display_name,
        base_url=p.base_url,
        api_key_masked=mask_secret(plain_key),
        api_protocol=p.api_protocol,
        model_id=p.model_id,
        model_name=p.model_name,
        capability_slot=p.capability_slot,
        supports_vision=p.supports_vision,
        is_local_private=p.is_local_private,
        is_default=p.is_default,
        last_test_status=p.last_test_status,
        last_test_message=redact_text(p.last_test_message or ''),
        last_tested_at=p.last_tested_at,
        raw_config_json=strip_sensitive_keys(p.raw_config_json or {}),
    )


async def _probe_openai_endpoint(
    *,
    base_url: str,
    api_key: str,
    model_id: str,
    capability_slot: str,
    api_protocol: str = 'openai_chat',
) -> tuple[str, str]:
    base = base_url.rstrip('/')
    headers = {'Content-Type': 'application/json'}
    if api_key:
        headers['Authorization'] = f'Bearer {api_key}'
    start = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            if capability_slot == 'embedding':
                url = base if base.endswith('/embeddings') else f'{base}/embeddings'
                resp = await client.post(
                    url, headers=headers, json={'model': model_id, 'input': 'ping'}
                )
            elif capability_slot == 'rerank':
                low = base.lower()
                if api_protocol == 'dashscope_native' or ('dashscope' in low and 'services/rerank' in low):
                    url = base if base.endswith('/text-rerank') else (
                        f'{base}/services/rerank/text-rerank/text-rerank' if '/api/v1' in base else f'{base}/api/v1/services/rerank/text-rerank/text-rerank'
                    )
                    payload = {
                        'model': model_id,
                        'input': {'query': 'ping', 'documents': ['ping document']},
                        'parameters': {'top_n': 1, 'return_documents': False},
                    }
                else:
                    url = base if (base.endswith('/rerank') or base.endswith('/reranks')) else f'{base}/rerank'
                    payload = {'model': model_id, 'query': 'ping', 'documents': ['ping document'], 'top_n': 1}
                resp = await client.post(url, headers=headers, json=payload)
            elif api_protocol == 'openai_responses':
                resp = await client.post(
                    f'{base}/responses',
                    headers=headers,
                    json={'model': model_id, 'input': 'ping', 'max_output_tokens': 5},
                )
            else:
                resp = await client.post(
                    f'{base}/chat/completions',
                    headers=headers,
                    json={
                        'model': model_id,
                        'messages': [{'role': 'user', 'content': 'ping'}],
                        'max_tokens': 5,
                    },
                )
            elapsed_ms = int((time.perf_counter() - start) * 1000)
            if 200 <= resp.status_code < 300:
                return ('ok', f'连通成功 ({resp.status_code}, {elapsed_ms} ms)')
            body_text = redact_text(resp.text[:240])
            return ('failed', f'HTTP {resp.status_code}: {body_text}')
    except Exception as exc:
        return ('failed', f'连接异常: {redact_text(str(exc)[:240])}')


@router.get('/prompts')
async def get_prompt_templates(
    principal: AuthPrincipal = Depends(require_permission('admin.prompts.manage')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    return await list_tenant_prompts(db, principal.tenant_id)


@router.put('/prompts/{prompt_key}')
async def save_prompt_template(
    prompt_key: str,
    payload: dict = Body(...),
    principal: AuthPrincipal = Depends(require_permission('admin.prompts.manage')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    raw_text = str(payload.get('text') or '')
    if len(raw_text) > MAX_PROMPT_LEN:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f'提示词长度不能超过 {MAX_PROMPT_LEN} 字',
        )
    try:
        item = await update_tenant_prompt(db, principal.tenant_id, prompt_key, raw_text)
    except KeyError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='提示词模板不存在')
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    await record_audit(
        db,
        action='admin.prompt_template_update',
        target_type='prompt_template',
        actor_user_id=principal.user.id,
        detail_json={
            'key': prompt_key,
            'source': item['source'],
            'length': len(item['custom_text']),
        },
        ip_address=principal.ip_address,
    )
    await db.commit()
    return item


@router.get('/presets')
async def list_model_presets(
    _: AuthPrincipal = Depends(require_permission('admin.models.manage')),
    __: AuthPrincipal = Depends(require_web_session),
):
    return get_model_presets()


@router.get('', response_model=list[AiModelProviderOut])
async def list_model_providers(
    principal: AuthPrincipal = Depends(require_permission('admin.models.manage')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        (
            await db.execute(
                select(AiModelProvider)
                .where(AiModelProvider.tenant_id == principal.tenant_id)
                .order_by(AiModelProvider.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [_serialize_provider(r) for r in rows]


@router.post('/test-connection')
async def test_connection_inline(
    body: AiModelProviderUpsert,
    _: AuthPrincipal = Depends(require_permission('admin.models.manage')),
    __: AuthPrincipal = Depends(require_web_session),
):
    """Hermes-style pre-save connectivity probe."""
    status_str, msg = await _probe_openai_endpoint(
        base_url=body.base_url,
        api_key=body.api_key,
        model_id=body.model_id,
        capability_slot=body.capability_slot,
        api_protocol=body.api_protocol,
    )
    return {'status': status_str, 'message': msg}


@router.post('', response_model=AiModelProviderOut, status_code=status.HTTP_201_CREATED)
async def create_or_update_model_provider(
    body: AiModelProviderUpsert,
    principal: AuthPrincipal = Depends(require_permission('admin.models.manage')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    if body.capability_slot not in ('text_llm', 'vision_vlm', 'embedding', 'rerank'):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='capability_slot 仅支持 text_llm / vision_vlm / embedding / rerank',
        )
    provider_key = _normalize_provider_key(body.provider)
    if body.is_default:
        others = (
            (
                await db.execute(
                    select(AiModelProvider).where(
                        AiModelProvider.tenant_id == principal.tenant_id,
                        AiModelProvider.capability_slot == body.capability_slot,
                        AiModelProvider.is_default.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
        for o in others:
            o.is_default = False
    existing = (
        await db.execute(
            select(AiModelProvider).where(
                AiModelProvider.tenant_id == principal.tenant_id,
                AiModelProvider.provider_key == provider_key,
            )
        )
    ).scalar_one_or_none()
    raw_cfg = strip_sensitive_keys(
        body.raw_config_json
        or {
            'provider': provider_key,
            'base_url': body.base_url,
            'api_protocol': body.api_protocol,
            'model': {'id': body.model_id, 'name': body.model_name},
            'capability_slot': body.capability_slot,
            'supports_vision': body.supports_vision,
            'is_local_private': body.is_local_private,
        }
    )
    raw_cfg.pop('api_key', None)
    raw_cfg.pop('api_key_encrypted', None)
    if existing:
        existing.display_name = body.model_name
        if existing.base_url.rstrip('/') != body.base_url.rstrip('/'):
            existing.api_key_encrypted = ''
        existing.base_url = body.base_url
        existing.last_test_status = 'untested'
        existing.last_test_message = ''
        existing.last_tested_at = None
        if body.api_key and '****' not in body.api_key:
            existing.api_key_encrypted = encrypt_secret(body.api_key)
        existing.api_protocol = body.api_protocol
        existing.model_id = body.model_id
        existing.model_name = body.model_name
        existing.capability_slot = body.capability_slot
        existing.supports_vision = body.supports_vision
        existing.is_local_private = body.is_local_private
        existing.is_default = body.is_default
        existing.raw_config_json = raw_cfg
        row = existing
    else:
        row = AiModelProvider(
            provider_key=provider_key,
            display_name=body.model_name,
            base_url=body.base_url,
            api_key_encrypted=encrypt_secret(body.api_key),
            api_protocol=body.api_protocol,
            model_id=body.model_id,
            model_name=body.model_name,
            capability_slot=body.capability_slot,
            supports_vision=body.supports_vision,
            is_local_private=body.is_local_private,
            is_default=body.is_default,
            raw_config_json=raw_cfg,
            created_by=principal.user.id,
        )
        db.add(row)
    await db.flush()
    await record_audit(
        db,
        action='admin.model_provider_upsert',
        target_type='ai_model_provider',
        actor_user_id=principal.user.id,
        target_id=row.id,
        detail_json={
            'provider_key': provider_key,
            'slot': body.capability_slot,
            'is_default': body.is_default,
        },
        ip_address=principal.ip_address,
    )
    await db.commit()
    return _serialize_provider(row)


@router.post('/import-json', response_model=AiModelProviderOut, status_code=status.HTTP_201_CREATED)
async def import_model_json(
    payload: dict = Body(...),
    principal: AuthPrincipal = Depends(require_permission('admin.models.manage')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    """Support pasting Hermes-style JSON directly."""
    model_obj = payload.get('model') or {}
    upsert = AiModelProviderUpsert(
        provider=str(payload.get('provider') or 'custom_openai'),
        base_url=str(payload.get('base_url') or ''),
        api_key=str(payload.get('api_key') or ''),
        api_protocol=str(payload.get('api_protocol') or payload.get('protocol') or 'openai_chat'),
        model_id=str(payload.get('model_id') or model_obj.get('id') or ''),
        model_name=str(
            payload.get('model_name') or model_obj.get('name') or payload.get('model_id') or 'Model'
        ),
        capability_slot=str(payload.get('capability_slot') or 'text_llm'),
        supports_vision=bool(payload.get('supports_vision', True)),
        is_local_private=bool(payload.get('is_local_private', False)),
        is_default=bool(payload.get('is_default', False)),
        raw_config_json=payload,
    )
    return await create_or_update_model_provider(upsert, principal, principal, db)


@router.post('/{provider_id}/test', response_model=AiModelProviderOut)
async def test_saved_provider(
    provider_id: uuid.UUID,
    principal: AuthPrincipal = Depends(require_permission('admin.models.manage')),
    __: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    row = (
        await db.execute(
            select(AiModelProvider).where(
                AiModelProvider.tenant_id == principal.tenant_id, AiModelProvider.id == provider_id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='模型配置不存在')
    plain_key = decrypt_secret(row.api_key_encrypted) if row.api_key_encrypted else ''
    status_str, msg = await _probe_openai_endpoint(
        base_url=row.base_url,
        api_key=plain_key,
        model_id=row.model_id,
        capability_slot=row.capability_slot,
        api_protocol=row.api_protocol,
    )
    row.last_test_status = status_str
    row.last_test_message = redact_text(msg)
    row.last_tested_at = datetime.now(timezone.utc)
    await db.commit()
    return _serialize_provider(row)


@router.post('/{provider_id}/set-default', response_model=AiModelProviderOut)
async def set_default_provider(
    provider_id: uuid.UUID,
    principal: AuthPrincipal = Depends(require_permission('admin.models.manage')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    row = (
        await db.execute(
            select(AiModelProvider).where(
                AiModelProvider.tenant_id == principal.tenant_id, AiModelProvider.id == provider_id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='模型配置不存在')
    peers = (
        (
            await db.execute(
                select(AiModelProvider).where(
                    AiModelProvider.tenant_id == principal.tenant_id,
                    AiModelProvider.capability_slot == row.capability_slot,
                )
            )
        )
        .scalars()
        .all()
    )
    for p in peers:
        p.is_default = p.id == row.id
    await record_audit(
        db,
        action='admin.model_provider_set_default',
        target_type='ai_model_provider',
        actor_user_id=principal.user.id,
        target_id=row.id,
        detail_json={'slot': row.capability_slot, 'provider_key': row.provider_key},
        ip_address=principal.ip_address,
    )
    await db.commit()
    return _serialize_provider(row)
