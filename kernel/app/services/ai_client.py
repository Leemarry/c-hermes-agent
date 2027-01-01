import base64
import io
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


async def resolve_model_provider(
    db: AsyncSession, *, capability_slot: str, ai_privacy_mode: str
) -> AiModelProvider | None:
    """Pick the active model provider for a slot while strictly enforcing drawer AI privacy rules."""
    if ai_privacy_mode == 'disabled':
        return None
    stmt = select(AiModelProvider).where(
        AiModelProvider.tenant_id == get_current_tenant_id(),
        AiModelProvider.capability_slot == capability_slot,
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


async def call_text_llm(
    db: AsyncSession,
    *,
    ai_privacy_mode: str,
    system_prompt: str,
    user_prompt: str,
    max_tokens: int = 1800,
) -> str | None:
    provider = await resolve_model_provider(
        db, capability_slot='text_llm', ai_privacy_mode=ai_privacy_mode
    )
    if provider is None:
        return None
    messages = [
        {'role': 'system', 'content': system_prompt},
        {'role': 'user', 'content': user_prompt},
    ]
    if should_delegate_to_harness():
        plain_key = decrypt_secret(provider.api_key_encrypted) if provider.api_key_encrypted else ''
        return await delegate_text_completion(
            base_url=provider.base_url,
            api_key=plain_key,
            model_id=provider.model_id,
            messages=messages,
            max_tokens=max_tokens,
            temperature=0.2,
            timeout_seconds=45.0,
        )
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
            if resp.status_code >= 300:
                return None
            data: dict[str, Any] = resp.json()
            return data['choices'][0]['message']['content']
    except Exception:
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
    provider = await resolve_model_provider(
        db, capability_slot='embedding', ai_privacy_mode=ai_privacy_mode
    )
    if provider is None:
        return None
    if should_delegate_to_harness():
        plain_key = decrypt_secret(provider.api_key_encrypted) if provider.api_key_encrypted else ''
        return await delegate_embedding(
            base_url=provider.base_url,
            api_key=plain_key,
            model_id=provider.model_id,
            texts=texts,
            timeout_seconds=30.0,
        )
    base = provider.base_url.rstrip('/')
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f'{base}/embeddings',
                headers=_build_headers(provider),
                json={'model': provider.model_id, 'input': texts},
            )
            if resp.status_code >= 300:
                return None
            data = resp.json()
            return [item['embedding'] for item in data.get('data', [])]
    except Exception:
        return None
