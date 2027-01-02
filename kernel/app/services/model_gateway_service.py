"""Kernel-owned model config resolution, mount authorization validation, and Harness HTTP proxy bridge.

Replaces legacy kernel/app/services/steward_runtime_service.py:
- Keeps DB model pool resolution, SSRF/private-provider trust checks, and MCP tool schema/ACL validation in Kernel.
- Delegates live upstream LLM HTTP calls to Harness via /api/harness/internal/llm/raw-proxy when enabled.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decrypt_secret
from app.models import AiModelProvider, StewardMount
from app.schemas.steward import MAX_RUNTIME_TOTAL_CHARS, RuntimeChatRequest, RuntimeImagePart, RuntimeTextPart
from app.services.harness_bridge import delegate_raw_upstream_proxy, should_delegate_to_harness
from app.services.steward_service import StewardAccess

UPSTREAM_TIMEOUT_SECONDS = 75.0
PRIVATE_TOOLS = {'assistant:memory': ('memory',), 'assistant:skills': ('skills_list', 'skill_view', 'skill_manage')}
_ALL_PRIVATE_TOOLS = frozenset(name for names in PRIVATE_TOOLS.values() for name in names)


class RuntimeModelUnavailable(Exception):
    pass


class RuntimeUpstreamError(Exception):
    pass


class RuntimeUpstreamTimeout(Exception):
    pass


@dataclass(frozen=True)
class RuntimeModelConfig:
    model_id: str
    base_url: str
    api_protocol: str
    api_key: str = field(default='', repr=False)
    temperature: float | None = None
    max_tokens: int | None = None
    top_p: float | None = None
    source: str = ''
    is_local_private: bool = False
    display_name: str = ''


@dataclass
class RuntimeModelReply:
    content: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)


def _valid_base_url(value: object) -> str | None:
    text = value.strip() if isinstance(value, str) else ''
    parts = urlsplit(text) if 4 <= len(text) <= 512 else None
    if not parts or parts.scheme not in ('http', 'https') or not parts.hostname or parts.username is not None or parts.password is not None or parts.query or parts.fragment:
        return None
    return text


def _valid_model_id(value: object) -> str | None:
    text = value.strip() if isinstance(value, str) else ''
    return text if 0 < len(text) <= 160 else None


def _bounded_num(raw: object, low: float, high: float, *, integer: bool = False) -> int | float | None:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int if integer else (int, float)):
        raise RuntimeModelUnavailable()
    num = raw if integer else float(raw)
    if not low <= num <= high:
        raise RuntimeModelUnavailable()
    return num


def _merge_parameters(override: dict) -> tuple[float | None, int | None, float | None]:
    return (
        _bounded_num(override.get('temperature'), 0, 2),
        _bounded_num(override.get('max_tokens'), 1, 200000, integer=True),
        _bounded_num(override.get('top_p'), 0, 1),
    )


def _decrypt_override_key(override: dict) -> str | None:
    raw = override.get('api_key_encrypted')
    if raw is None or raw == '':
        return None
    if not isinstance(raw, str):
        raise RuntimeModelUnavailable()
    try:
        plain = decrypt_secret(raw)
    except Exception:
        raise RuntimeModelUnavailable() from None
    if not isinstance(plain, str) or not plain:
        raise RuntimeModelUnavailable()
    return plain


def uses_private_provider(provider: AiModelProvider | None, override: dict | None) -> bool:
    settings = override or {}
    return provider is not None and provider.is_local_private is True and settings.get('base_url') is None and settings.get('is_local_private', True) is True


def _pinned_inference(base_url: str, is_local: bool) -> bool:
    endpoint = os.getenv('DRAWER_INFERENCE_URL')
    if endpoint is None:
        return False
    if not is_local or not endpoint or base_url.rstrip('/') != endpoint.rstrip('/'):
        raise RuntimeModelUnavailable()
    return True


async def resolve_runtime_model(db: AsyncSession, mount: StewardMount) -> RuntimeModelConfig:
    """Resolve model config strictly from the mount and its tenant's model pool."""
    return await resolve_tenant_model(db, mount.tenant_id, mount.model_provider_id, mount.model_override_json)


async def resolve_tenant_model(db, tenant_id, provider_id=None, override=None) -> RuntimeModelConfig:
    override = override if isinstance(override, dict) else {}
    if provider_id is not None:
        provider = await db.scalar(select(AiModelProvider).where(AiModelProvider.tenant_id == tenant_id, AiModelProvider.id == provider_id))
        if provider is None or provider.capability_slot == 'embedding':
            raise RuntimeModelUnavailable()
    else:
        provider = await db.scalar(
            select(AiModelProvider)
            .where(AiModelProvider.tenant_id == tenant_id, AiModelProvider.capability_slot == 'text_llm')
            .order_by(AiModelProvider.is_default.desc(), AiModelProvider.updated_at.desc())
            .limit(1)
        )
    ov_base, ov_model, ov_proto = override.get('base_url'), override.get('model_id'), override.get('api_protocol')
    if provider is not None and provider.capability_slot == 'embedding':
        raise RuntimeModelUnavailable()
    base_url = _valid_base_url(ov_base if ov_base is not None else getattr(provider, 'base_url', None))
    model_id = _valid_model_id(ov_model if ov_model is not None else getattr(provider, 'model_id', None))
    proto = ov_proto if ov_proto is not None else getattr(provider, 'api_protocol', None)
    if base_url is None or model_id is None or proto not in ('openai_chat', 'openai_responses'):
        raise RuntimeModelUnavailable()
    ov_key = _decrypt_override_key(override)
    if ov_key is not None:
        effective_key = ov_key
    elif ov_base is not None:
        effective_key = ''
    elif provider is not None and provider.api_key_encrypted:
        try:
            effective_key = decrypt_secret(provider.api_key_encrypted)
        except Exception:
            raise RuntimeModelUnavailable() from None
    else:
        effective_key = ''
    temperature, max_tokens, top_p = _merge_parameters(override)
    source = (
        'mount_provider' if (provider is not None and provider_id is not None)
        else ('mount_override' if any(v is not None for v in (ov_base, ov_model, ov_proto, ov_key))
              else ('tenant_default' if provider is not None else 'none'))
    )
    is_local = uses_private_provider(provider, override)
    _pinned_inference(base_url, is_local)
    ov_name, prof_name = override.get('model_name'), override.get('profile_name')
    display_name = (
        (f'{prof_name} · {model_id}' if prof_name else str(ov_name or model_id))
        if source == 'mount_override'
        else str(ov_name or getattr(provider, 'display_name', None) or model_id)
    )
    return RuntimeModelConfig(
        model_id=model_id, base_url=base_url, api_protocol=str(proto), api_key=effective_key,
        temperature=temperature, max_tokens=max_tokens, top_p=top_p, source=source,
        is_local_private=is_local, display_name=display_name,
    )


def _canonical_tool_map() -> dict[str, dict[str, Any]]:
    from app.api.routes.mcp import get_mcp_tools
    return {str(t['name']): t for t in get_mcp_tools()}


def _is_native_sandbox_tool(name: str, canonical: dict[str, dict[str, Any]], access: StewardAccess) -> bool:
    return access.context.mode != 'group_mode' and name not in canonical and name not in _ALL_PRIVATE_TOOLS


def _count_request_chars(body: RuntimeChatRequest) -> int:
    total = 0
    for m in body.messages:
        if isinstance(m.content, str):
            total += len(m.content)
        elif isinstance(m.content, list):
            total += sum(len(p.text) if isinstance(p, RuntimeTextPart) else (len(p.image_url.url) if isinstance(p, RuntimeImagePart) else 0) for p in m.content)
        total += sum(len(c.id) + len(c.function.name) + len(c.function.arguments) for c in (m.tool_calls or ()))
    for tool in body.tools or ():
        total += len(tool.function.name) + len(tool.function.description or '')
        if tool.function.parameters is not None:
            try:
                total += len(json.dumps(tool.function.parameters, ensure_ascii=False, separators=(',', ':')))
            except (TypeError, ValueError):
                raise HTTPException(422, '运行时请求格式不合法') from None
    return total


def _parse_tool_arguments(raw: str, *, strict_status: int) -> dict:
    if not (text := raw.strip()):
        return {}
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        raise HTTPException(strict_status, '工具调用参数不合法') from None
    if not isinstance(value, dict):
        raise HTTPException(strict_status, '工具调用参数必须为 JSON 对象')
    return value


def _drawer_in_scope(access: StewardAccess, tool_name: str, raw_drawer: object) -> bool:
    if raw_drawer is None:
        return True
    try:
        return isinstance(raw_drawer, str) and UUID(raw_drawer) in set(access.context.tool_drawer_ids.get(tool_name) or [])
    except (TypeError, ValueError):
        return False


def _ensure_tool_allowed(name: str, canonical: dict[str, dict[str, Any]], allowed: set[str], access: StewardAccess, msg: str) -> None:
    if name in canonical or name in _ALL_PRIVATE_TOOLS:
        if name not in allowed:
            raise HTTPException(403, msg)
    elif not _is_native_sandbox_tool(name, canonical, access):
        raise HTTPException(403, msg)


def validate_runtime_request(body: RuntimeChatRequest, access: StewardAccess) -> list[str]:
    """Validate tools and tool round-trips against the fresh authorization context."""
    if _count_request_chars(body) > MAX_RUNTIME_TOTAL_CHARS:
        raise HTTPException(422, '运行时请求内容过长')
    canonical, allowed, exposed_names = _canonical_tool_map(), set(access.context.allowed_tools), []
    if access.context.mode != 'group_mode':
        for scope, names in PRIVATE_TOOLS.items():
            if scope in access.context.allowed_extension_slots and scope in access.scopes:
                allowed.update(names)
    seen_tools: set[str] = set()
    for tool in body.tools or ():
        name = tool.function.name
        if name in seen_tools:
            raise HTTPException(422, '工具列表存在重复项')
        seen_tools.add(name)
        _ensure_tool_allowed(name, canonical, allowed, access, '工具未获得当前挂载或 Web 授权')
        exposed_names.append(name)
    pending_calls, seen_calls, answered = {}, set(), set()
    for m in body.messages:
        if m.role == 'assistant' and m.tool_calls:
            for call in m.tool_calls:
                if call.id in seen_calls:
                    raise HTTPException(422, '工具调用 ID 重复')
                seen_calls.add(call.id)
                _ensure_tool_allowed(call.function.name, canonical, allowed, access, '工具调用未获得当前挂载或 Web 授权')
                args = _parse_tool_arguments(call.function.arguments, strict_status=422)
                if call.function.name in canonical and not _drawer_in_scope(access, call.function.name, args.get('drawer_id')):
                    raise HTTPException(403, '工具调用超出当前抽屉授权范围')
                pending_calls[call.id] = call.function.name
        elif m.role == 'tool':
            if m.tool_call_id not in pending_calls:
                raise HTTPException(422, '工具结果缺少对应的工具调用')
            if m.tool_call_id in answered:
                raise HTTPException(422, '工具结果重复')
            answered.add(m.tool_call_id)
    return exposed_names


def _convert_parts(content: list, *, responses: bool) -> list[dict[str, Any]]:
    parts: list[dict[str, Any]] = []
    for p in content or ():
        if isinstance(p, RuntimeTextPart):
            parts.append({'type': 'input_text' if responses else 'text', 'text': p.text})
        else:
            detail = {'detail': p.image_url.detail} if p.image_url.detail else {}
            parts.append(
                {'type': 'input_image', 'image_url': p.image_url.url, **detail}
                if responses
                else {'type': 'image_url', 'image_url': {'url': p.image_url.url, **detail}}
            )
    return parts


def _chat_messages(body: RuntimeChatRequest) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for m in body.messages:
        if m.role == 'system':
            result.append({'role': 'system', 'content': m.content})
        elif m.role == 'user':
            result.append({'role': 'user', 'content': m.content if isinstance(m.content, str) else _convert_parts(m.content, responses=False)})
        elif m.role == 'assistant':
            item: dict[str, Any] = {'role': 'assistant', 'content': m.content if m.content is not None else ''}
            if m.tool_calls:
                item['tool_calls'] = [{'id': c.id, 'type': 'function', 'function': {'name': c.function.name, 'arguments': c.function.arguments or '{}'}} for c in m.tool_calls]
            result.append(item)
        else:
            result.append({'role': 'tool', 'tool_call_id': m.tool_call_id, 'content': m.content})
    return result


def _responses_input(body: RuntimeChatRequest) -> tuple[str | None, list[dict[str, Any]]]:
    system_parts: list[str] = []
    items: list[dict[str, Any]] = []
    for m in body.messages:
        if m.role == 'system' and isinstance(m.content, str) and m.content:
            system_parts.append(m.content)
        elif m.role == 'user':
            items.append({'role': 'user', 'content': [{'type': 'input_text', 'text': m.content}] if isinstance(m.content, str) else _convert_parts(m.content, responses=True)})
        elif m.role == 'assistant':
            if m.content:
                items.append({'role': 'assistant', 'content': [{'type': 'input_text', 'text': m.content}]})
            items.extend({'type': 'function_call', 'call_id': c.id, 'name': c.function.name, 'arguments': c.function.arguments or '{}'} for c in (m.tool_calls or ()))
        elif m.role == 'tool':
            items.append({'type': 'function_call_output', 'call_id': m.tool_call_id, 'output': m.content})
    return ('\n\n'.join(system_parts) if system_parts else None, items)


def _canonical_tools(exposed_names: list[str], protocol: str, body: RuntimeChatRequest | None = None) -> list[dict[str, Any]]:
    if not exposed_names:
        return []
    specs, supplied = _canonical_tool_map(), ({t.function.name: t.function for t in (body.tools or [])} if body is not None else {})
    tools: list[dict[str, Any]] = []
    for name in exposed_names:
        if (spec := specs.get(name)) is not None:
            desc, params = spec.get('description', ''), spec.get('inputSchema', {})
        elif (fn := supplied.get(name)) is not None:
            desc, params = fn.description or '', (fn.parameters if isinstance(fn.parameters, dict) else {'type': 'object', 'properties': {}})
        else:
            continue
        tools.append(
            {'type': 'function', 'name': name, 'description': desc, 'parameters': params}
            if protocol == 'openai_responses'
            else {'type': 'function', 'function': {'name': name, 'description': desc, 'parameters': params}}
        )
    return tools


def _extract_content(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return ''.join(p if isinstance(p, str) else (p['text'] if isinstance(p, dict) and isinstance(p.get('text'), str) else '') for p in value)
    return ''


def _filter_tool_calls(candidates: list[tuple[Any, Any, Any]], access: StewardAccess, exposed_names: list[str]) -> list[dict[str, Any]]:
    exposed, canonical, result, seen = set(exposed_names), _canonical_tool_map(), [], set()
    for raw_id, raw_name, raw_args in candidates:
        if not isinstance(raw_name, str) or raw_name not in exposed or not isinstance(raw_id, str) or not raw_id.strip() or len(raw_id) > 128 or raw_id in seen:
            continue
        try:
            args_text = raw_args if isinstance(raw_args, str) else ('{}' if raw_args is None else (json.dumps(raw_args, ensure_ascii=False, separators=(',', ':')) if isinstance(raw_args, dict) else None))
            if args_text is None or len(args_text) > 120000:
                continue
            args_obj = _parse_tool_arguments(args_text, strict_status=422)
        except (TypeError, ValueError, HTTPException):
            continue
        if raw_name in canonical and not _drawer_in_scope(access, raw_name, args_obj.get('drawer_id')):
            continue
        seen.add(raw_id)
        result.append({'id': raw_id, 'type': 'function', 'function': {'name': raw_name, 'arguments': args_text or '{}'}})
    return result


def _parse_chat_reply(data: dict[str, Any], access: StewardAccess, exposed_names: list[str]) -> RuntimeModelReply:
    choices = data.get('choices')
    msg = choices[0].get('message') if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
    raw_calls = msg.get('tool_calls') if isinstance(msg, dict) else None
    if not isinstance(msg, dict) or (raw_calls is not None and not isinstance(raw_calls, list)):
        raise RuntimeUpstreamError()
    candidates = [(i.get('id'), i['function'].get('name'), i['function'].get('arguments')) for i in (raw_calls or []) if isinstance(i, dict) and isinstance(i.get('function'), dict)]
    return RuntimeModelReply(content=_extract_content(msg.get('content')), tool_calls=_filter_tool_calls(candidates, access, exposed_names))


def _parse_responses_reply(data: dict[str, Any], access: StewardAccess, exposed_names: list[str]) -> RuntimeModelReply:
    output = data.get('output')
    if output is None and isinstance(data.get('choices'), list):
        return _parse_chat_reply(data, access, exposed_names)
    if not isinstance(output, list):
        raise RuntimeUpstreamError()
    pieces, candidates = [], []
    for item in output:
        if not isinstance(item, dict):
            continue
        if item.get('type') in (None, 'message'):
            pieces.append(_extract_content(item.get('content')))
        elif item.get('type') in ('function_call', 'tool_call'):
            candidates.append((item.get('call_id') or item.get('id'), item.get('name'), item.get('arguments')))
    if isinstance(top := data.get('output_text'), str) and top and not any(pieces):
        pieces.append(top)
    return RuntimeModelReply(content=''.join(pieces), tool_calls=_filter_tool_calls(candidates, access, exposed_names))


async def _post_upstream(model: RuntimeModelConfig, payload: dict[str, Any]) -> dict[str, Any]:
    pinned = _pinned_inference(model.base_url, model.is_local_private)
    timeout_sec = 95.0 if pinned else UPSTREAM_TIMEOUT_SECONDS
    if not pinned and should_delegate_to_harness():
        data, err = await delegate_raw_upstream_proxy(
            base_url=model.base_url,
            api_key=model.api_key,
            api_protocol=model.api_protocol,
            payload=payload,
            timeout_seconds=timeout_sec,
            trust_env=not pinned,
        )
        if data is not None:
            return data
        if err == 'timeout':
            raise RuntimeUpstreamTimeout() from None
        if err == 'upstream':
            raise RuntimeUpstreamError() from None
        # Standalone fallback only when Harness container is unreachable (e.g. unit/standalone tests)
    url = f"{model.base_url.rstrip('/')}{'/responses' if model.api_protocol == 'openai_responses' else '/chat/completions'}"
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json', **({'Authorization': f'Bearer {model.api_key}'} if model.api_key else {})}
    try:
        async with httpx.AsyncClient(timeout=timeout_sec, trust_env=not pinned, follow_redirects=False) as client:
            resp = await client.post(url, headers=headers, json=payload)
    except httpx.TimeoutException:
        raise RuntimeUpstreamTimeout() from None
    except Exception:
        raise RuntimeUpstreamError() from None
    if not 200 <= resp.status_code < 300:
        raise RuntimeUpstreamError()
    try:
        data = resp.json()
    except Exception:
        raise RuntimeUpstreamError() from None
    if not isinstance(data, dict):
        raise RuntimeUpstreamError()
    return data


async def call_runtime_model(model: RuntimeModelConfig, body: RuntimeChatRequest, access: StewardAccess, exposed_names: list[str]) -> RuntimeModelReply:
    is_resp = model.api_protocol == 'openai_responses'
    tools = _canonical_tools(exposed_names, model.api_protocol, body)
    if is_resp:
        instructions, input_items = _responses_input(body)
        payload: dict[str, Any] = {'model': model.model_id, 'input': input_items, **({'instructions': instructions} if instructions else {})}
    else:
        payload = {'model': model.model_id, 'messages': _chat_messages(body)}
    for k, v in (('temperature', model.temperature), ('max_output_tokens' if is_resp else 'max_tokens', model.max_tokens), ('top_p', model.top_p), ('tools', tools or None)):
        if v is not None:
            payload[k] = v
    data = await _post_upstream(model, payload)
    return _parse_responses_reply(data, access, exposed_names) if is_resp else _parse_chat_reply(data, access, exposed_names)
