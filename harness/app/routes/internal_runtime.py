"""Internal service-to-service LLM & runtime proxy routes owned by Harness.

Protected by constant-time X-Service-Token verification against INTERNAL_SERVICE_TOKEN.
Kernel delegates live LLM inference here over HTTP so Kernel stays decoupled from LLM orchestration.
"""
from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field

from app.config import get_harness_settings
from app.runtime_services import MIGRATED_RUNTIME_MODULES
from app.runtime_services.ai_client import complete_chat, create_embeddings
from app.runtime_services.steward_runtime import RuntimeModelConfig, call_runtime_model


def require_service_token(
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
) -> None:
    expected = get_harness_settings().internal_service_token
    if not x_service_token or not expected or not hmac.compare_digest(x_service_token, expected):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='无效的内部服务凭证 (X-Service-Token)',
        )


router = APIRouter(
    prefix='/api/harness/internal',
    tags=['Internal Harness Runtime'],
    dependencies=[Depends(require_service_token)],
)


class InternalCompleteRequest(BaseModel):
    base_url: str = Field(min_length=4, max_length=512)
    api_key: str = ''
    model_id: str = Field(min_length=1, max_length=256)
    messages: list[dict[str, Any]] = Field(min_length=1)
    max_tokens: int = Field(default=1800, ge=1, le=32768)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    timeout_seconds: float = Field(default=60.0, ge=1.0, le=300.0)


class InternalEmbedRequest(BaseModel):
    base_url: str = Field(min_length=4, max_length=512)
    api_key: str = ''
    model_id: str = Field(min_length=1, max_length=256)
    texts: list[str] = Field(min_length=1)
    timeout_seconds: float = Field(default=30.0, ge=1.0, le=180.0)


class InternalRuntimeTurnRequest(BaseModel):
    base_url: str = Field(min_length=4, max_length=512)
    api_key: str = ''
    model_id: str = Field(min_length=1, max_length=256)
    messages: list[dict[str, Any]] = Field(min_length=1)
    system_prompt: str | None = None
    max_tokens: int = Field(default=2048, ge=1, le=32768)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)


@router.get('/capabilities')
async def internal_runtime_capabilities():
    return {
        'service': 'harness',
        'migrated_modules': list(MIGRATED_RUNTIME_MODULES),
        'count': len(MIGRATED_RUNTIME_MODULES),
    }


@router.post('/llm/complete')
async def internal_llm_complete(body: InternalCompleteRequest):
    try:
        return await complete_chat(
            base_url=body.base_url,
            api_key=body.api_key,
            model_id=body.model_id,
            messages=body.messages,
            max_tokens=body.max_tokens,
            temperature=body.temperature,
            timeout_seconds=body.timeout_seconds,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f'Harness 上游模型调用失败：{type(exc).__name__}',
        ) from exc


@router.post('/llm/embed')
async def internal_llm_embed(body: InternalEmbedRequest):
    try:
        vectors = await create_embeddings(
            base_url=body.base_url,
            api_key=body.api_key,
            model_id=body.model_id,
            texts=body.texts,
            timeout_seconds=body.timeout_seconds,
        )
        return {'embeddings': vectors}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f'Harness 向量模型调用失败：{type(exc).__name__}',
        ) from exc


class InternalUpstreamProxyRequest(BaseModel):
    base_url: str = Field(min_length=4, max_length=512)
    api_key: str = ''
    api_protocol: str = Field(default='openai_chat', max_length=32)
    payload: dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: float = Field(default=75.0, ge=1.0, le=300.0)
    trust_env: bool = True


@router.post('/llm/raw-proxy')
async def internal_llm_raw_proxy(body: InternalUpstreamProxyRequest):
    """Protocol-preserving OpenAI Chat Completions / Responses proxy owned by Harness."""
    import httpx

    endpoint = '/responses' if body.api_protocol == 'openai_responses' else '/chat/completions'
    url = f"{body.base_url.rstrip('/')}{endpoint}"
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    if body.api_key:
        headers['Authorization'] = f'Bearer {body.api_key}'
    try:
        async with httpx.AsyncClient(
            timeout=body.timeout_seconds,
            trust_env=body.trust_env,
            follow_redirects=False,
        ) as client:
            resp = await client.post(url, headers=headers, json=body.payload)
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail='Harness 上游模型响应超时',
        ) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f'Harness 上游模型调用失败：{type(exc).__name__}',
        ) from exc
    if not 200 <= resp.status_code < 300:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f'Harness 上游模型返回异常状态码 ({resp.status_code})',
        )
    try:
        data = resp.json()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail='Harness 上游模型返回非 JSON 响应',
        ) from exc
    if not isinstance(data, dict):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail='Harness 上游模型返回非法结构',
        )
    return data


@router.post('/runtime/turn')
async def internal_runtime_turn(body: InternalRuntimeTurnRequest):
    cfg = RuntimeModelConfig(
        base_url=body.base_url,
        api_key=body.api_key,
        model_id=body.model_id,
        max_tokens=body.max_tokens,
        temperature=body.temperature,
    )
    try:
        reply = await call_runtime_model(
            cfg, messages=body.messages, system_prompt=body.system_prompt
        )
        return {
            'content': reply.content,
            'usage': reply.usage,
            'finish_reason': reply.finish_reason,
        }
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f'Harness 运行时调用失败：{type(exc).__name__}',
        ) from exc
