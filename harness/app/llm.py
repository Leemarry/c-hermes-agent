"""Model loop: Kernel provides privacy-filtered search hits and model provider config.

Model provider resolution order:
1. Kernel 模型管理台（按租户 + 默认 text_llm，密钥由 Kernel 解密后仅在内网返回）
2. 进程环境变量 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL_ID（用于本地联调或独立测试，不落库）

任何情况下只向模型发送 Kernel 已按 ACL / 隐私出口闸门过滤后的检索片段。
"""
from __future__ import annotations

import asyncio
import logging
import re
import ssl
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import get_harness_settings
from app.kernel_client import KernelClient, KernelClientError

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = (
    '你是企业知识库快问助手。只依据给定来源回答，不确定时明确说明，'
    '并在句末用 [编号] 引用来源。'
)
_VERSION_SEGMENT = re.compile(r'/(?:api/)?v\d+(?:\.\d+)?$', re.IGNORECASE)


@dataclass(frozen=True)
class ModelConfig:
    base_url: str
    model_id: str
    source: str
    api_key: str = ''
    api_protocol: str = 'openai_chat'
    is_local_private: bool = False


def _completion_text_or_error(data: Any, *, max_tokens: int) -> tuple[str | None, str | None]:
    """Extract assistant text from an OpenAI-compatible response, with truthful errors."""
    choices = data.get('choices') or []
    if not choices:
        return None, '模型响应为空'
    choice = choices[0]
    message = choice.get('message') or {}
    content = message.get('content')
    if isinstance(content, list):
        content = ''.join(str(part.get('text') or '') for part in content if isinstance(part, dict))
    text = str(content).strip() if content else ''
    if text:
        return text, None
    finish_reason = str(choice.get('finish_reason') or '')
    if finish_reason == 'length':
        suffix = '（推理模型把输出预算耗在思维链上，未产出正文）' if message.get('reasoning_content') else ''
        return None, f'模型输出被 max_tokens={max_tokens} 截断，未返回正文{suffix}'
    return None, '模型没有返回正文'


def chat_completions_url(base_url: str) -> str:
    """Normalize a user-supplied OpenAI-compatible base URL into a chat endpoint."""
    base = (base_url or '').strip().rstrip('/')
    if not base:
        raise ValueError('模型 base_url 为空')
    if base.endswith('/chat/completions'):
        return base
    if _VERSION_SEGMENT.search(base):
        return f'{base}/chat/completions'
    return f'{base}/v1/chat/completions'


def format_sources(hits: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for idx, hit in enumerate(hits, start=1):
        title = hit.get('title') or hit.get('asset_name') or hit.get('name') or f'来源 {idx}'
        snippet = str(hit.get('snippet') or hit.get('content') or hit.get('text') or '')
        if len(snippet) > 1200:
            snippet = snippet[:1200] + '…'
        lines.append(f'[{idx}] {title}: {snippet}')
    return '\n'.join(lines)


def build_citations(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            'title': hit.get('title') or hit.get('asset_name') or hit.get('name') or '',
            'asset_id': hit.get('asset_id') or hit.get('id'),
            'drawer_id': hit.get('drawer_id'),
            'wiki_page_id': hit.get('wiki_page_id'),
            'snippet': hit.get('snippet') or hit.get('content') or hit.get('text') or '',
        }
        for hit in hits
    ]


async def resolve_kernel_model_config(kernel: KernelClient, token: str) -> ModelConfig | None:
    """Strict Kernel-only model config lookup used by collaboration runs.

    Unlike ``resolve_model_config`` this never swallows Kernel errors as "unconfigured":
    callers get a KernelClientError so a broken model console is reported truthfully
    instead of being disguised as a missing model.
    """
    config = await kernel.model_config(token)
    if config.get('configured') and config.get('base_url') and config.get('model_id'):
        return ModelConfig(
            base_url=str(config['base_url']),
            api_key=str(config.get('api_key') or ''),
            model_id=str(config['model_id']),
            api_protocol=str(config.get('api_protocol') or 'openai_chat'),
            source='kernel-provider',
            is_local_private=bool(config.get('is_local_private', False)),
        )
    return None


async def resolve_model_config(kernel: KernelClient, token: str, *, allow_environment: bool = True) -> ModelConfig | None:
    """Pick the tenant's default model, falling back to process-level test settings.

    Collaboration runs pass ``allow_environment=False`` so they use only the system
    「模型管理台」OpenAI-compatible configuration (never a stray process env provider).
    """
    try:
        config = await kernel.model_config(token)
    except KernelClientError:
        config = {}
    if config.get('configured') and config.get('base_url') and config.get('model_id'):
        return ModelConfig(
            base_url=str(config['base_url']),
            api_key=str(config.get('api_key') or ''),
            model_id=str(config['model_id']),
            api_protocol=str(config.get('api_protocol') or 'openai_chat'),
            source='kernel-provider',
            is_local_private=bool(config.get('is_local_private', False)),
        )
    if not allow_environment:
        return None
    settings = get_harness_settings()
    if settings.llm_base_url and settings.llm_model_id:
        return ModelConfig(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            model_id=settings.llm_model_id,
            source='environment',
            is_local_private=False,
        )
    return None


def _http_client(timeout: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout)


_RETRYABLE_STATUS_CODES = {502, 503, 504}
_LLM_RETRY_ATTEMPTS = 3
_LLM_RETRY_BASE_DELAY = 0.5


async def _post_llm_with_retry(
    url: str,
    *,
    headers: dict[str, str],
    body: dict[str, Any],
    timeout: float,
) -> tuple[httpx.Response | None, str | None]:
    """POST to an OpenAI-compatible endpoint with bounded retry on transient TLS/network/5xx errors."""
    last_exc: Exception | None = None
    for attempt in range(1, _LLM_RETRY_ATTEMPTS + 1):
        try:
            async with _http_client(timeout) as client:
                resp = await client.post(url, headers=headers, json=body)
        except (httpx.TransportError, ssl.SSLError, OSError) as exc:
            last_exc = exc
            logger.warning('LLM transport error on attempt %s/%s: %s', attempt, _LLM_RETRY_ATTEMPTS, type(exc).__name__)
            if attempt < _LLM_RETRY_ATTEMPTS:
                await asyncio.sleep(_LLM_RETRY_BASE_DELAY * attempt)
                continue
            return None, '模型服务连接波动或超时，请稍后重试'
        except httpx.HTTPError as exc:
            logger.warning('LLM request failed: %s', type(exc).__name__)
            return None, '模型服务连接失败或超时'
        if resp.status_code in _RETRYABLE_STATUS_CODES and attempt < _LLM_RETRY_ATTEMPTS:
            logger.warning('LLM endpoint returned transient HTTP %s (attempt %s/%s)', resp.status_code, attempt, _LLM_RETRY_ATTEMPTS)
            await asyncio.sleep(_LLM_RETRY_BASE_DELAY * attempt)
            continue
        return resp, None
    logger.warning('LLM request exhausted retries: %s', type(last_exc).__name__ if last_exc else 'unknown')
    return None, '模型服务连接波动或超时，请稍后重试'


async def _request_completion(
    config: ModelConfig,
    prompt: str,
    sources: str,
    *,
    state_card_text: str = '',
    history_messages: list[dict[str, str]] | None = None,
) -> tuple[str | None, str | None]:
    try:
        url = chat_completions_url(config.base_url)
    except ValueError as exc:
        return None, str(exc)
    headers = {'Content-Type': 'application/json'}
    if config.api_key:
        headers['Authorization'] = f'Bearer {config.api_key}'
    sys_content = _SYSTEM_PROMPT
    if state_card_text.strip():
        sys_content = f'{sys_content}\n\n【本会话结构化状态卡（已通过实时权限与版本核验）】\n{state_card_text.strip()[:2600]}'
    messages: list[dict[str, str]] = [{'role': 'system', 'content': sys_content}]
    for item in (history_messages or [])[-12:]:
        role = item.get('role')
        txt = str(item.get('content') or '').strip()
        if role in ('user', 'assistant') and txt:
            messages.append({'role': role, 'content': txt[:1200]})
    messages.append({'role': 'user', 'content': f'问题：{prompt}\n\n来源：\n{sources or "（无命中）"}'})
    body = {
        'model': config.model_id,
        'messages': messages,
        'max_tokens': 800,
    }
    timeout = get_harness_settings().llm_timeout_seconds
    resp, req_error = await _post_llm_with_retry(url, headers=headers, body=body, timeout=timeout)
    if req_error or resp is None:
        return None, req_error or '模型服务连接失败或超时'
    if resp.status_code >= 400:
        logger.warning('LLM endpoint returned HTTP %s', resp.status_code)
        return None, f'模型服务返回 HTTP {resp.status_code}'
    try:
        data = resp.json()
    except ValueError:
        return None, '模型服务返回了非 JSON 响应'
    return _completion_text_or_error(data, max_tokens=800)


def extract_usage(data: Any) -> dict[str, int]:
    """Extract real token usage counts from an OpenAI-compatible response (0 when omitted)."""
    usage = data.get('usage') if isinstance(data, dict) else None
    if not isinstance(usage, dict):
        return {'tokens_in': 0, 'tokens_out': 0, 'total_tokens': 0}

    def _int_val(key: str) -> int:
        try:
            return max(0, int(usage.get(key) or 0))
        except (TypeError, ValueError):
            return 0

    tokens_in = _int_val('prompt_tokens') or _int_val('input_tokens')
    tokens_out = _int_val('completion_tokens') or _int_val('output_tokens')
    total = _int_val('total_tokens') or (tokens_in + tokens_out)
    return {'tokens_in': tokens_in, 'tokens_out': tokens_out, 'total_tokens': total}


def estimate_cost_cents(tokens_in: int, tokens_out: int, *, settings: Any = None) -> int | None:
    """Estimate cost in CNY cents only when operator configured explicit token rates."""
    cfg = settings or get_harness_settings()
    in_rate = float(getattr(cfg, 'llm_input_cost_per_1m_cents', 0.0) or 0.0)
    out_rate = float(getattr(cfg, 'llm_output_cost_per_1m_cents', 0.0) or 0.0)
    if in_rate <= 0.0 and out_rate <= 0.0:
        return None
    raw = (max(0, int(tokens_in)) * in_rate + max(0, int(tokens_out)) * out_rate) / 1_000_000.0
    return max(0, int(round(raw)))


async def complete_text_with_usage(
    config: ModelConfig,
    *,
    system_prompt: str,
    user_prompt: str,
    max_tokens: int = 1200,
    temperature: float = 0.2,
) -> tuple[str | None, str | None, dict[str, int]]:
    """OpenAI-compatible chat completion returning ``(text, error, usage)``."""
    empty_usage = {'tokens_in': 0, 'tokens_out': 0, 'total_tokens': 0}
    try:
        url = chat_completions_url(config.base_url)
    except ValueError as exc:
        return None, str(exc), empty_usage
    headers = {'Content-Type': 'application/json'}
    if config.api_key:
        headers['Authorization'] = f'Bearer {config.api_key}'
    body = {
        'model': config.model_id,
        'messages': [
            {'role': 'system', 'content': system_prompt},
            {'role': 'user', 'content': user_prompt},
        ],
        'max_tokens': max_tokens,
        'temperature': temperature,
    }
    timeout = get_harness_settings().llm_timeout_seconds
    current_max = max_tokens
    for budget_attempt in range(2):
        body['max_tokens'] = current_max
        resp, req_error = await _post_llm_with_retry(url, headers=headers, body=body, timeout=timeout)
        if req_error or resp is None:
            return None, req_error or '模型服务连接失败或超时', empty_usage
        if resp.status_code >= 400:
            logger.warning('LLM endpoint returned HTTP %s', resp.status_code)
            return None, f'模型服务返回 HTTP {resp.status_code}', empty_usage
        try:
            data = resp.json()
        except ValueError:
            return None, '模型服务返回了非 JSON 响应', empty_usage
        text, error = _completion_text_or_error(data, max_tokens=current_max)
        if text or budget_attempt > 0 or current_max >= 8192:
            return text, error, extract_usage(data)
        choice0 = (data.get('choices') or [{}])[0] if isinstance(data, dict) else {}
        msg0 = choice0.get('message') if isinstance(choice0, dict) else {}
        if str(choice0.get('finish_reason') or '') == 'length' and isinstance(msg0, dict) and msg0.get('reasoning_content'):
            current_max = min(8192, max(current_max * 2, 4096))
            logger.warning('Reasoning model exhausted max_tokens=%s; retrying with max_tokens=%s', max_tokens, current_max)
            continue
        return text, error, extract_usage(data)
    return None, '模型没有返回正文', empty_usage


async def complete_text(
    config: ModelConfig,
    *,
    system_prompt: str,
    user_prompt: str,
    max_tokens: int = 1200,
    temperature: float = 0.2,
) -> tuple[str | None, str | None]:
    """Generic OpenAI-compatible chat completion for Harness flows (no vendor hardcoding).

    Reuses the same ``_http_client`` hook as quick-ask so tests can inject a mock transport.
    Returns ``(text, error)`` and never logs the API key.
    """
    text, error, _usage = await complete_text_with_usage(
        config, system_prompt=system_prompt, user_prompt=user_prompt,
        max_tokens=max_tokens, temperature=temperature,
    )
    return text, error


async def _bounded_agentic_enrich_hits(
    *,
    kernel: Any,
    token: str,
    hits: list[dict[str, Any]],
    model_source: str,
    max_steps: int = 6,
) -> list[dict[str, Any]]:
    """Bounded multi-step Agentic Search enrichment (max_steps<=6): inspect outlines & read full slices.

    Eliminates truncated-document blind spots without exceeding the Fast Lane latency budget.
    Safely no-ops when the kernel adapter is a minimal test fake without tool_* methods.
    """
    outline_fn = getattr(kernel, 'tool_get_asset_outline', None)
    slice_fn = getattr(kernel, 'tool_read_asset_slice', None)
    if outline_fn is None or slice_fn is None or not hits:
        return hits

    steps_used = 0
    enriched = [dict(h) for h in hits]
    seen_assets: set[str] = set()
    for item in enriched[:3]:
        if steps_used >= max_steps - 1:
            break
        aid = str(item.get('asset_id') or '').strip()
        if not aid or aid in seen_assets:
            continue
        seen_assets.add(aid)
        snippet = str(item.get('snippet') or item.get('excerpt') or '')
        if len(snippet) < 280:
            continue
        try:
            outline = await outline_fn(token, aid, model_source=model_source)
            steps_used += 1
            total_chunks = int(outline.get('total_chunks') or 0)
            if total_chunks > 1 and steps_used < max_steps:
                c_idx = int(item.get('chunk_index') or 0)
                c_start = max(0, c_idx)
                c_end = min(total_chunks - 1, c_start + 2)
                sliced = await slice_fn(
                    token, aid, chunk_start=c_start, chunk_end=c_end, model_source=model_source
                )
                steps_used += 1
                slices = sliced.get('slices') or []
                if slices:
                    combined = '\n'.join(str(s.get('content') or '') for s in slices if isinstance(s, dict)).strip()
                    if combined:
                        item['snippet'] = combined[:2400]
                        item['excerpt'] = combined[:2400]
                        item['version_num'] = sliced.get('version_num') or item.get('version_num') or 1
        except Exception:
            continue
    return enriched


async def answer_question(
    *,
    kernel: KernelClient,
    token: str,
    prompt: str,
    drawer_id: str | None = None,
    state_card_text: str = '',
    history_messages: list[dict[str, str]] | None = None,
    max_steps: int = 6,
) -> dict[str, Any]:
    settings = get_harness_settings()
    config = await resolve_model_config(kernel, token)
    model_source = 'kernel_default' if (config is not None and config.source == 'kernel-provider') else 'external'
    try:
        search_payload = await kernel.search(
            token, prompt, limit=settings.max_search_hits, drawer_id=drawer_id, model_source=model_source,
        )
    except TypeError:
        search_payload = await kernel.search(token, prompt, limit=settings.max_search_hits, drawer_id=drawer_id)

    raw_hits = list(search_payload.get('hits') or [])
    can_read_local = bool(config and config.source == 'kernel-provider' and config.is_local_private and search_payload.get('is_local_private', True))
    # Defense-in-depth: never forward disabled or unpermitted local_only hits to an LLM.
    hits = [
        h for h in raw_hits
        if h.get('ai_privacy_mode') != 'disabled'
        and (h.get('ai_privacy_mode') != 'local_only' or can_read_local)
    ]
    hits = await _bounded_agentic_enrich_hits(
        kernel=kernel, token=token, hits=hits, model_source=model_source, max_steps=max_steps
    )
    sources = format_sources(hits)
    citations = build_citations(hits)

    if search_payload.get('privacy_blocked') and not hits:
        reason = str(search_payload.get('blocked_reason') or '当前抽屉隐私级别不允许本次 AI 读取。')
        return {
            'content': reason,
            'status': 'ok',
            'citations': [],
            'expanded_terms': [],
            'model_used': 'privacy-blocked',
            'model_error': reason,
        }

    content: str | None = None
    model_error: str | None = None
    if config is None:
        model_error = '未配置可用语言模型'
    else:
        content, model_error = await _request_completion(
            config,
            prompt,
            sources,
            state_card_text=state_card_text,
            history_messages=history_messages,
        )

    model_used = 'search-only'
    if content is None:
        if hits and config is None:
            content = '（未配置可用语言模型，以下为权限内检索结果摘要）\n' + sources
        elif hits:
            content = '（语言模型暂时不可用，以下为权限内检索结果摘要）\n' + sources
        else:
            content = '当前权限范围内没有检索到可用资料，且未配置可用语言模型。'
    elif config is not None:
        model_used = config.model_id

    return {
        'content': content,
        'status': 'ok',
        'citations': citations,
        'expanded_terms': search_payload.get('expanded_terms') or [],
        'model_used': model_used,
        'model_error': model_error,
    }
