"""Tenant-scoped AI model provider resolution, multi-Key round-robin/failover, and privacy-gated calls."""
from __future__ import annotations

import base64
import io
import itertools
from typing import Any

import httpx
from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decrypt_secret
from app.core.tenant import get_current_tenant_id
from app.models.wiki_and_ai import AiModelProvider
from app.services.harness_bridge import (
    delegate_embedding,
    delegate_text_completion,
    should_delegate_to_harness,
)

_RR_COUNTERS: dict[tuple[str, str], itertools.count] = {}
_FAILOVER_STATUSES = frozenset({429, 500, 502, 503, 504})


def _rotate_equal_priority(
    rows: list[AiModelProvider], *, tenant_key: str, slot: str
) -> list[AiModelProvider]:
    """Round-robin across multiple active providers of equal priority so 200 concurrent users avoid single-Key 429s."""
    if len(rows) <= 1:
        return list(rows)
    defaults = [r for r in rows if r.is_default]
    others = [r for r in rows if not r.is_default]
    counter = _RR_COUNTERS.setdefault((tenant_key, slot), itertools.count())
    tick = next(counter)
    ordered: list[AiModelProvider] = []
    if len(defaults) > 1:
        shift = tick % len(defaults)
        ordered.extend(defaults[shift:] + defaults[:shift])
    else:
        ordered.extend(defaults)
    if len(others) > 1:
        shift = tick % len(others)
        ordered.extend(others[shift:] + others[:shift])
    else:
        ordered.extend(others)
    return ordered


async def resolve_model_providers(
    db: AsyncSession, *, capability_slot: str, ai_privacy_mode: str
) -> list[AiModelProvider]:
    """Return all eligible providers for a slot in round-robin failover order while strictly enforcing privacy."""
    if ai_privacy_mode == 'disabled':
        return []
    tenant_id = get_current_tenant_id()
    stmt = select(AiModelProvider).where(
        AiModelProvider.tenant_id == tenant_id,
        AiModelProvider.capability_slot == capability_slot,
    )
    if ai_privacy_mode == 'local_only':
        stmt = stmt.where(AiModelProvider.is_local_private.is_(True))
    rows = list(
        (
            await db.execute(
                stmt.order_by(AiModelProvider.is_default.desc(), AiModelProvider.updated_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return _rotate_equal_priority(rows, tenant_key=str(tenant_id), slot=capability_slot)


async def resolve_model_provider(
    db: AsyncSession, *, capability_slot: str, ai_privacy_mode: str
) -> AiModelProvider | None:
    """Pick the primary active model provider for a slot while strictly enforcing drawer AI privacy rules."""
    providers = await resolve_model_providers(
        db, capability_slot=capability_slot, ai_privacy_mode=ai_privacy_mode
    )
    return providers[0] if providers else None


async def resolve_vision_provider(
    db: AsyncSession, *, ai_privacy_mode: str
) -> AiModelProvider | None:
    """Prefer dedicated vision_vlm slot, falling back to multimodal text_llm with supports_vision=True."""
    if ai_privacy_mode == 'disabled':
        return None
    dedicated = await resolve_model_provider(
        db, capability_slot='vision_vlm', ai_privacy_mode=ai_privacy_mode
    )
    if dedicated is not None:
        return dedicated
    stmt = select(AiModelProvider).where(
        AiModelProvider.tenant_id == get_current_tenant_id(),
        AiModelProvider.capability_slot == 'text_llm',
        AiModelProvider.supports_vision.is_(True),
    )
    if ai_privacy_mode == 'local_only':
        stmt = stmt.where(AiModelProvider.is_local_private.is_(True))
    rows = (
        (
            await db.execute(
                stmt.order_by(AiModelProvider.is_default.desc(), AiModelProvider.updated_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return rows[0] if rows else None


def _build_headers(provider: AiModelProvider) -> dict[str, str]:
    headers = {'Content-Type': 'application/json'}
    if provider.api_key_encrypted:
        plain = decrypt_secret(provider.api_key_encrypted)
        if plain:
            headers['Authorization'] = f'Bearer {plain}'
    return headers


def _is_dashscope_native_rerank(base_url: str, api_protocol: str = '') -> bool:
    low = (base_url or '').lower()
    return api_protocol == 'dashscope_native' or (
        'dashscope' in low and 'services/rerank' in low
    )


def _rerank_endpoint(base_url: str, api_protocol: str = '') -> str:
    base = (base_url or '').strip().rstrip('/')
    if base.endswith('/text-rerank') or base.endswith('/rerank') or base.endswith('/reranks'):
        return base
    if _is_dashscope_native_rerank(base, api_protocol):
        return f'{base}/services/rerank/text-rerank/text-rerank' if '/api/v1' in base else f'{base}/api/v1/services/rerank/text-rerank/text-rerank'
    return f'{base}/rerank'


def _embedding_endpoint(base_url: str) -> str:
    base = (base_url or '').strip().rstrip('/')
    if base.endswith('/embeddings'):
        return base
    return f'{base}/embeddings'


async def call_text_llm(
    db: AsyncSession,
    *,
    ai_privacy_mode: str,
    system_prompt: str,
    user_prompt: str,
    max_tokens: int = 1800,
) -> str | None:
    providers = await resolve_model_providers(
        db, capability_slot='text_llm', ai_privacy_mode=ai_privacy_mode
    )
    if not providers:
        return None
    messages = [
        {'role': 'system', 'content': system_prompt},
        {'role': 'user', 'content': user_prompt},
    ]
    for provider in providers:
        if should_delegate_to_harness():
            plain_key = decrypt_secret(provider.api_key_encrypted) if provider.api_key_encrypted else ''
            delegated = await delegate_text_completion(
                base_url=provider.base_url,
                api_key=plain_key,
                model_id=provider.model_id,
                messages=messages,
                max_tokens=max_tokens,
                temperature=0.2,
                timeout_seconds=45.0,
            )
            if delegated is not None:
                return delegated
            continue
        base = provider.base_url.rstrip('/')
        try:
            async with httpx.AsyncClient(timeout=45.0) as client:
                resp = await client.post(
                    f'{base}/chat/completions',
                    headers=_build_headers(provider),
                    json={
                        'model': provider.model_id,
                        'messages': messages,
                        'max_tokens': max_tokens,
                        'temperature': 0.2,
                    },
                )
                if resp.status_code in _FAILOVER_STATUSES:
                    continue
                if resp.status_code >= 300:
                    return None
                data: dict[str, Any] = resp.json()
                return data['choices'][0]['message']['content']
        except Exception:
            continue
    return None


def compress_image_for_vision(
    image_bytes: bytes, mime_type: str, *, max_dim: int = 1280, quality: int = 82
) -> tuple[bytes, str, dict[str, Any]]:
    """Create a scaled-down JPEG copy (max side <= 1280px) before sending to VLM while keeping MinIO original intact."""
    orig_len = len(image_bytes)
    if mime_type == 'image/svg+xml':
        return (
            image_bytes,
            mime_type,
            {
                'compressed': False,
                'original_bytes': orig_len,
                'vision_bytes': orig_len,
                'original_dimensions': None,
                'vision_dimensions': None,
                'vision_mime': mime_type,
            },
        )
    try:
        with Image.open(io.BytesIO(image_bytes)) as img_raw:
            img = ImageOps.exif_transpose(img_raw)
            orig_w, orig_h = img.size
            resized = max(orig_w, orig_h) > max_dim
            if resized:
                img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            if img.mode in ('RGBA', 'LA', 'P'):
                rgba = img.convert('RGBA')
                bg = Image.new('RGB', rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[-1])
                rgb = bg
            elif img.mode != 'RGB':
                rgb = img.convert('RGB')
            else:
                rgb = img
            buf = io.BytesIO()
            rgb.save(buf, format='JPEG', quality=quality, optimize=True)
            jpeg_bytes = buf.getvalue()
            if not resized and len(jpeg_bytes) >= orig_len:
                out_bytes = image_bytes
                out_mime = mime_type
            else:
                out_bytes = jpeg_bytes
                out_mime = 'image/jpeg'
            return (
                out_bytes,
                out_mime,
                {
                    'compressed': out_bytes != image_bytes or resized,
                    'original_bytes': orig_len,
                    'vision_bytes': len(out_bytes),
                    'original_dimensions': f'{orig_w}x{orig_h}',
                    'vision_dimensions': f'{rgb.width}x{rgb.height}',
                    'vision_mime': out_mime,
                },
            )
    except Exception:
        return (
            image_bytes,
            mime_type,
            {
                'compressed': False,
                'original_bytes': orig_len,
                'vision_bytes': orig_len,
                'original_dimensions': None,
                'vision_dimensions': None,
                'vision_mime': mime_type,
            },
        )


async def call_vision_vlm(
    db: AsyncSession,
    *,
    ai_privacy_mode: str,
    image_bytes: bytes,
    mime_type: str,
    prompt: str,
    compression_stats_out: dict[str, Any] | None = None,
) -> str | None:
    provider = await resolve_vision_provider(db, ai_privacy_mode=ai_privacy_mode)
    if provider is None:
        return None
    vision_bytes, vision_mime, stats = compress_image_for_vision(image_bytes, mime_type)
    if compression_stats_out is not None:
        compression_stats_out.update(stats)
    b64 = base64.b64encode(vision_bytes).decode('ascii')
    data_uri = f'data:{vision_mime};base64,{b64}'
    base = provider.base_url.rstrip('/')
    try:
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(
                f'{base}/chat/completions',
                headers=_build_headers(provider),
                json={
                    'model': provider.model_id,
                    'messages': [
                        {
                            'role': 'user',
                            'content': [
                                {'type': 'text', 'text': prompt},
                                {'type': 'image_url', 'image_url': {'url': data_uri}},
                            ],
                        }
                    ],
                    'max_tokens': 1000,
                },
            )
            if resp.status_code >= 300:
                return None
            data: dict[str, Any] = resp.json()
            return data['choices'][0]['message']['content']
    except Exception:
        return None


async def call_embedding(
    db: AsyncSession, *, ai_privacy_mode: str, texts: list[str]
) -> list[list[float]] | None:
    if not texts:
        return None
    providers = await resolve_model_providers(
        db, capability_slot='embedding', ai_privacy_mode=ai_privacy_mode
    )
    if not providers:
        return None
    for provider in providers:
        if should_delegate_to_harness():
            plain_key = decrypt_secret(provider.api_key_encrypted) if provider.api_key_encrypted else ''
            delegated = await delegate_embedding(
                base_url=provider.base_url,
                api_key=plain_key,
                model_id=provider.model_id,
                texts=texts,
                timeout_seconds=30.0,
            )
            if delegated is not None:
                return delegated
            continue
        url = _embedding_endpoint(provider.base_url)
        payload: dict[str, Any] = {'model': provider.model_id, 'input': texts}
        # Qwen / text-embedding-v3/v4 compatible APIs support explicit 1024-dim output for HNSW index alignment
        raw_cfg = provider.raw_config_json if isinstance(provider.raw_config_json, dict) else {}
        if raw_cfg.get('dimensions'):
            payload['dimensions'] = int(raw_cfg['dimensions'])
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(url, headers=_build_headers(provider), json=payload)
                if resp.status_code in _FAILOVER_STATUSES:
                    continue
                if resp.status_code >= 300:
                    return None
                data = resp.json()
                items = data.get('data') or []
                if items:
                    return [item['embedding'] for item in items if isinstance(item, dict) and 'embedding' in item]
                # DashScope native fallback shape: output.embeddings[].embedding
                out_embs = (data.get('output') or {}).get('embeddings') or []
                if out_embs:
                    return [item['embedding'] for item in out_embs if isinstance(item, dict) and 'embedding' in item]
        except Exception:
            continue
    return None


async def call_rerank(
    db: AsyncSession,
    *,
    ai_privacy_mode: str,
    query: str,
    documents: list[str],
    top_n: int = 12,
) -> list[tuple[int, float]] | None:
    """Privacy-gated Cross-Encoder rerank (supports DashScope native & OpenAI/Jina/TEI /rerank).

    Returns ``[(doc_index, relevance_score), ...]`` sorted descending, or ``None`` when
    blocked by privacy (disabled / local_only without local_private reranker) or unconfigured.
    """
    if not query.strip() or not documents:
        return None
    providers = await resolve_model_providers(
        db, capability_slot='rerank', ai_privacy_mode=ai_privacy_mode
    )
    if not providers:
        return None
    capped_top_n = max(1, min(len(documents), int(top_n or 12)))
    for provider in providers:
        url = _rerank_endpoint(provider.base_url, provider.api_protocol)
        is_dash = _is_dashscope_native_rerank(url, provider.api_protocol)
        if is_dash:
            payload: dict[str, Any] = {
                'model': provider.model_id,
                'input': {'query': query, 'documents': documents},
                'parameters': {'top_n': capped_top_n, 'return_documents': False},
            }
        else:
            payload = {
                'model': provider.model_id,
                'query': query,
                'documents': documents,
                'top_n': capped_top_n,
            }
        try:
            async with httpx.AsyncClient(timeout=25.0) as client:
                resp = await client.post(url, headers=_build_headers(provider), json=payload)
                if resp.status_code in _FAILOVER_STATUSES:
                    continue
                if resp.status_code >= 300:
                    return None
                data = resp.json()
                raw_results = (
                    (data.get('output') or {}).get('results')
                    if isinstance(data.get('output'), dict)
                    else (data.get('results') or data.get('data'))
                )
                if not isinstance(raw_results, list):
                    continue
                ranked: list[tuple[int, float]] = []
                for item in raw_results:
                    if not isinstance(item, dict):
                        continue
                    idx = item.get('index')
                    score = item.get('relevance_score', item.get('score'))
                    if isinstance(idx, int) and 0 <= idx < len(documents) and score is not None:
                        ranked.append((idx, float(score)))
                if ranked:
                    ranked.sort(key=lambda pair: pair[1], reverse=True)
                    return ranked[:capped_top_n]
        except Exception:
            continue
    return None
