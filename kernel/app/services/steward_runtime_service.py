"""Runtime model proxy for mounted Agent Tokens (Chat Completions & Responses)."""
import os
import json; from dataclasses import dataclass, field; from typing import Any; from urllib.parse import urlsplit; from uuid import UUID
import httpx; from fastapi import HTTPException; from sqlalchemy import select; from sqlalchemy.ext.asyncio import AsyncSession
from app.core.security import decrypt_secret; from app.models import AiModelProvider, StewardMount
from app.schemas.steward import MAX_RUNTIME_TOTAL_CHARS, RuntimeChatRequest, RuntimeImagePart, RuntimeTextPart
from app.services.steward_service import StewardAccess; UPSTREAM_TIMEOUT_SECONDS = 75.0

class RuntimeModelUnavailable(Exception):
    pass

class RuntimeUpstreamError(Exception):
    pass

class RuntimeUpstreamTimeout(Exception):
    pass

@dataclass(frozen=True)
class RuntimeModelConfig:
    model_id: str; base_url: str; api_protocol: str; api_key: str = field(default='', repr=False); temperature: float | None = None
    max_tokens: int | None = None; top_p: float | None = None; source: str = ''; is_local_private: bool = False; display_name: str = ''

@dataclass
class RuntimeModelReply:
    content: str; tool_calls: list[dict[str, Any]] = field(default_factory=list)

def _valid_base_url(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not 4 <= len(text) <= 512:
        return None
    parts = urlsplit(text)
    if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username is not None or (parts.password is not None) or parts.query or parts.fragment:
        return None
    return text

def _valid_model_id(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip(); return text if 0 < len(text) <= 160 else None

def _override_value(override: dict, key: str) -> object | None:
    if key not in override:
        return None
    return override.get(key)

def _merge_parameters(override: dict) -> tuple[float | None, int | None, float | None]:
    temperature = None; max_tokens = None; top_p = None; raw_temp = _override_value(override, 'temperature')
    if raw_temp is not None:
        if isinstance(raw_temp, bool) or not isinstance(raw_temp, (int, float)):
            raise RuntimeModelUnavailable()
        temperature = float(raw_temp)
        if not 0 <= temperature <= 2:
            raise RuntimeModelUnavailable()
    raw_max = _override_value(override, 'max_tokens')
    if raw_max is not None:
        if isinstance(raw_max, bool) or not isinstance(raw_max, int):
            raise RuntimeModelUnavailable()
        if not 1 <= raw_max <= 200000:
            raise RuntimeModelUnavailable()
        max_tokens = raw_max
    raw_top_p = _override_value(override, 'top_p')
    if raw_top_p is not None:
        if isinstance(raw_top_p, bool) or not isinstance(raw_top_p, (int, float)):
            raise RuntimeModelUnavailable()
        top_p = float(raw_top_p)
        if not 0 <= top_p <= 1:
            raise RuntimeModelUnavailable()
    return (temperature, max_tokens, top_p)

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
    return (provider is not None and provider.is_local_private is True
            and settings.get('base_url') is None and settings.get('is_local_private', True) is True)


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
    provider: AiModelProvider | None = None
    if provider_id is not None:
        provider = await db.scalar(select(AiModelProvider).where(AiModelProvider.tenant_id == tenant_id, AiModelProvider.id == provider_id))
        if provider is None or provider.capability_slot == 'embedding':
            raise RuntimeModelUnavailable()
    else:
        provider = await db.scalar(select(AiModelProvider).where(AiModelProvider.tenant_id == tenant_id, AiModelProvider.capability_slot == 'text_llm').order_by(AiModelProvider.is_default.desc(), AiModelProvider.updated_at.desc()).limit(1))
    override_base = _override_value(override, 'base_url'); override_model = _override_value(override, 'model_id')
    override_protocol = _override_value(override, 'api_protocol')
    base_raw = override_base if override_base is not None else getattr(provider, 'base_url', None)
    model_raw = override_model if override_model is not None else getattr(provider, 'model_id', None)
    protocol_raw = override_protocol if override_protocol is not None else getattr(provider, 'api_protocol', None)
    if provider is not None and provider.capability_slot == 'embedding':
        raise RuntimeModelUnavailable()
    base_url = _valid_base_url(base_raw); model_id = _valid_model_id(model_raw)
    if base_url is None or model_id is None:
        raise RuntimeModelUnavailable()
    if protocol_raw not in ('openai_chat', 'openai_responses'):
        raise RuntimeModelUnavailable()
    api_protocol = str(protocol_raw); override_key = _decrypt_override_key(override)
    if override_key is not None:
        effective_key = override_key
    elif override_base is not None:
        effective_key = ''
    elif provider is not None and provider.api_key_encrypted:
        try:
            effective_key = decrypt_secret(provider.api_key_encrypted)
        except Exception:
            raise RuntimeModelUnavailable() from None
    else:
        effective_key = ''
    temperature, max_tokens, top_p = _merge_parameters(override)
    if provider is not None and provider_id is not None:
        source = 'mount_provider'
    elif override_base is not None or override_model is not None or override_protocol is not None or (override_key is not None):
        source = 'mount_override'
    elif provider is not None:
        source = 'tenant_default'
    else:
        source = 'none'
    is_local = uses_private_provider(provider, override)
    _pinned_inference(base_url, is_local)
    ov_name = _override_value(override, 'model_name'); prof_name = _override_value(override, 'profile_name')
    if source == 'mount_override':
        display_name = f'{prof_name} · {model_id}' if prof_name else str(ov_name or model_id)
    else:
        display_name = str(ov_name or getattr(provider, 'display_name', None) or model_id)
    return RuntimeModelConfig(model_id=model_id, base_url=base_url, api_protocol=api_protocol, api_key=effective_key, temperature=temperature, max_tokens=max_tokens, top_p=top_p, source=source, is_local_private=is_local, display_name=display_name)

PRIVATE_TOOLS = {'assistant:memory': ('memory',), 'assistant:skills': ('skills_list', 'skill_view', 'skill_manage')}
_ALL_PRIVATE_TOOLS = frozenset(name for names in PRIVATE_TOOLS.values() for name in names)


def _canonical_tool_map() -> dict[str, dict[str, Any]]:
    from app.api.routes.mcp import get_mcp_tools; return {str(tool['name']): tool for tool in get_mcp_tools()}


def _is_native_sandbox_tool(name: str, canonical: dict[str, dict[str, Any]], access: StewardAccess) -> bool:
    """Personal DMs allow Hermes-native sandbox tools (terminal/file/web/code) without hand-maintained patches."""
    return access.context.mode != 'group_mode' and name not in canonical and name not in _ALL_PRIVATE_TOOLS

def _count_request_chars(body: RuntimeChatRequest) -> int:
    total = 0
    for message in body.messages:
        if isinstance(message.content, str):
            total += len(message.content)
        elif isinstance(message.content, list):
            for part in message.content:
                if isinstance(part, RuntimeTextPart):
                    total += len(part.text)
                elif isinstance(part, RuntimeImagePart):
                    total += len(part.image_url.url)
        if message.tool_calls:
            for call in message.tool_calls:
                total += len(call.id) + len(call.function.name) + len(call.function.arguments)
    if body.tools:
        for tool in body.tools:
            total += len(tool.function.name) + len(tool.function.description or '')
            if tool.function.parameters is not None:
                try:
                    total += len(json.dumps(tool.function.parameters, ensure_ascii=False, separators=(',', ':')))
                except (TypeError, ValueError):
                    raise HTTPException(422, '运行时请求格式不合法') from None
    return total

def _parse_tool_arguments(raw: str, *, strict_status: int) -> dict:
    text = raw.strip()
    if not text:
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
    if not isinstance(raw_drawer, str):
        return False
    try:
        drawer_id = UUID(raw_drawer)
    except (TypeError, ValueError):
        return False
    allowed = access.context.tool_drawer_ids.get(tool_name) or []; return drawer_id in set(allowed)

def validate_runtime_request(body: RuntimeChatRequest, access: StewardAccess) -> list[str]:
    """Validate tools and tool round-trips against the fresh authorization context."""
    if _count_request_chars(body) > MAX_RUNTIME_TOTAL_CHARS:
        raise HTTPException(422, '运行时请求内容过长')
    canonical = _canonical_tool_map(); allowed = set(access.context.allowed_tools); exposed_names: list[str] = []
    if access.context.mode != 'group_mode':
        for scope, names in PRIVATE_TOOLS.items():
            if scope in access.context.allowed_extension_slots and scope in access.scopes:
                allowed.update(names)
    seen_tools: set[str] = set()
    if body.tools is not None:
        for tool in body.tools:
            name = tool.function.name
            if name in seen_tools:
                raise HTTPException(422, '工具列表存在重复项')
            seen_tools.add(name)
            if name in canonical or name in _ALL_PRIVATE_TOOLS:
                if name not in allowed:
                    raise HTTPException(403, '工具未获得当前挂载或 Web 授权')
            elif not _is_native_sandbox_tool(name, canonical, access):
                raise HTTPException(403, '工具未获得当前挂载或 Web 授权')
            exposed_names.append(name)
    pending_calls: dict[str, str] = {}; seen_call_ids: set[str] = set(); answered_calls: set[str] = set()
    for message in body.messages:
        if message.role == 'assistant' and message.tool_calls:
            for call in message.tool_calls:
                if call.id in seen_call_ids:
                    raise HTTPException(422, '工具调用 ID 重复')
                seen_call_ids.add(call.id); name = call.function.name
                if name in canonical or name in _ALL_PRIVATE_TOOLS:
                    if name not in allowed:
                        raise HTTPException(403, '工具调用未获得当前挂载或 Web 授权')
                elif not _is_native_sandbox_tool(name, canonical, access):
                    raise HTTPException(403, '工具调用未获得当前挂载或 Web 授权')
                args = _parse_tool_arguments(call.function.arguments, strict_status=422)
                if name in canonical and not _drawer_in_scope(access, name, args.get('drawer_id')):
                    raise HTTPException(403, '工具调用超出当前抽屉授权范围')
                pending_calls[call.id] = name
        elif message.role == 'tool':
            call_id = message.tool_call_id
            if call_id not in pending_calls:
                raise HTTPException(422, '工具结果缺少对应的工具调用')
            if call_id in answered_calls:
                raise HTTPException(422, '工具结果重复')
            answered_calls.add(call_id)
    return exposed_names

def _chat_messages(body: RuntimeChatRequest) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for message in body.messages:
        if message.role == 'system':
            result.append({'role': 'system', 'content': message.content})
        elif message.role == 'user':
            if isinstance(message.content, str):
                result.append({'role': 'user', 'content': message.content})
            else:
                parts: list[dict[str, Any]] = []
                for part in message.content or []:
                    if isinstance(part, RuntimeTextPart):
                        parts.append({'type': 'text', 'text': part.text})
                    else:
                        image: dict[str, Any] = {'url': part.image_url.url}
                        if part.image_url.detail:
                            image['detail'] = part.image_url.detail
                        parts.append({'type': 'image_url', 'image_url': image})
                result.append({'role': 'user', 'content': parts})
        elif message.role == 'assistant':
            item: dict[str, Any] = {'role': 'assistant', 'content': message.content if message.content is not None else ''}
            if message.tool_calls:
                item['tool_calls'] = [{'id': call.id, 'type': 'function', 'function': {'name': call.function.name, 'arguments': call.function.arguments or '{}'}} for call in message.tool_calls]
            result.append(item)
        else:
            result.append({'role': 'tool', 'tool_call_id': message.tool_call_id, 'content': message.content})
    return result

def _responses_input(body: RuntimeChatRequest) -> tuple[str | None, list[dict[str, Any]]]:
    system_parts: list[str] = []; items: list[dict[str, Any]] = []
    for message in body.messages:
        if message.role == 'system':
            if isinstance(message.content, str) and message.content:
                system_parts.append(message.content)
        elif message.role == 'user':
            if isinstance(message.content, str):
                content: list[dict[str, Any]] = [{'type': 'input_text', 'text': message.content}]
            else:
                content = []
                for part in message.content or []:
                    if isinstance(part, RuntimeTextPart):
                        content.append({'type': 'input_text', 'text': part.text})
                    else:
                        image: dict[str, Any] = {'type': 'input_image', 'image_url': part.image_url.url}
                        if part.image_url.detail:
                            image['detail'] = part.image_url.detail
                        content.append(image)
            items.append({'role': 'user', 'content': content})
        elif message.role == 'assistant':
            if message.content:
                items.append({'role': 'assistant', 'content': [{'type': 'input_text', 'text': message.content}]})
            if message.tool_calls:
                for call in message.tool_calls:
                    items.append({'type': 'function_call', 'call_id': call.id, 'name': call.function.name, 'arguments': call.function.arguments or '{}'})
        else:
            items.append({'type': 'function_call_output', 'call_id': message.tool_call_id, 'output': message.content})
    instructions = '\n\n'.join(system_parts) if system_parts else None; return (instructions, items)

def _canonical_tools(exposed_names: list[str], protocol: str, body: RuntimeChatRequest | None = None) -> list[dict[str, Any]]:
    if not exposed_names:
        return []
    specs = _canonical_tool_map()
    supplied = {tool.function.name: tool.function for tool in (body.tools or [])} if body is not None else {}
    tools: list[dict[str, Any]] = []
    for name in exposed_names:
        spec = specs.get(name)
        if spec is not None:
            desc = spec.get('description', '')
            params = spec.get('inputSchema', {})
        else:
            fn = supplied.get(name)
            if fn is None:
                continue
            desc = fn.description or ''
            params = fn.parameters if isinstance(fn.parameters, dict) else {'type': 'object', 'properties': {}}
        if protocol == 'openai_responses':
            tools.append({'type': 'function', 'name': name, 'description': desc, 'parameters': params})
        else:
            tools.append({'type': 'function', 'function': {'name': name, 'description': desc, 'parameters': params}})
    return tools

def _extract_content(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        pieces: list[str] = []
        for part in value:
            if isinstance(part, str):
                pieces.append(part)
            elif isinstance(part, dict):
                text = part.get('text')
                if isinstance(text, str):
                    pieces.append(text)
        return ''.join(pieces)
    return ''

def _filter_tool_calls(candidates: list[tuple[Any, Any, Any]], access: StewardAccess, exposed_names: list[str]) -> list[dict[str, Any]]:
    exposed = set(exposed_names); canonical = _canonical_tool_map(); result: list[dict[str, Any]] = []; seen_ids: set[str] = set()
    for raw_id, raw_name, raw_args in candidates:
        if not isinstance(raw_name, str) or raw_name not in exposed:
            continue
        if not isinstance(raw_id, str) or not raw_id.strip() or len(raw_id) > 128:
            continue
        if raw_id in seen_ids:
            continue
        if isinstance(raw_args, str):
            args_text = raw_args
        elif isinstance(raw_args, dict):
            try:
                args_text = json.dumps(raw_args, ensure_ascii=False, separators=(',', ':'))
            except (TypeError, ValueError):
                continue
        elif raw_args is None:
            args_text = '{}'
        else:
            continue
        if len(args_text) > 120000:
            continue
        try:
            args_obj = _parse_tool_arguments(args_text, strict_status=422)
        except HTTPException:
            continue
        if raw_name in canonical and not _drawer_in_scope(access, raw_name, args_obj.get('drawer_id')):
            continue
        seen_ids.add(raw_id)
        result.append({'id': raw_id, 'type': 'function', 'function': {'name': raw_name, 'arguments': args_text or '{}'}})
    return result

def _parse_chat_reply(data: dict[str, Any], access: StewardAccess, exposed_names: list[str]) -> RuntimeModelReply:
    choices = data.get('choices')
    if not isinstance(choices, list) or not choices or (not isinstance(choices[0], dict)):
        raise RuntimeUpstreamError()
    message = choices[0].get('message')
    if not isinstance(message, dict):
        raise RuntimeUpstreamError()
    raw_calls = message.get('tool_calls')
    if raw_calls is None:
        raw_calls = []
    if not isinstance(raw_calls, list):
        raise RuntimeUpstreamError()
    candidates: list[tuple[Any, Any, Any]] = []
    for item in raw_calls:
        if not isinstance(item, dict):
            continue
        function = item.get('function')
        if not isinstance(function, dict):
            continue
        candidates.append((item.get('id'), function.get('name'), function.get('arguments')))
    return RuntimeModelReply(content=_extract_content(message.get('content')), tool_calls=_filter_tool_calls(candidates, access, exposed_names))

def _parse_responses_reply(data: dict[str, Any], access: StewardAccess, exposed_names: list[str]) -> RuntimeModelReply:
    output = data.get('output')
    if output is None and isinstance(data.get('choices'), list):
        return _parse_chat_reply(data, access, exposed_names)
    if not isinstance(output, list):
        raise RuntimeUpstreamError()
    pieces: list[str] = []; candidates: list[tuple[Any, Any, Any]] = []
    for item in output:
        if not isinstance(item, dict):
            continue
        kind = item.get('type')
        if kind in (None, 'message'):
            pieces.append(_extract_content(item.get('content')))
        elif kind in ('function_call', 'tool_call'):
            candidates.append((item.get('call_id') or item.get('id'), item.get('name'), item.get('arguments')))
    top_text = data.get('output_text')
    if isinstance(top_text, str) and top_text and (not any(pieces)):
        pieces.append(top_text)
    return RuntimeModelReply(content=''.join(pieces), tool_calls=_filter_tool_calls(candidates, access, exposed_names))

async def _post_upstream(model: RuntimeModelConfig, payload: dict[str, Any]) -> dict[str, Any]:
    pinned = _pinned_inference(model.base_url, model.is_local_private)
    suffix = '/responses' if model.api_protocol == 'openai_responses' else '/chat/completions'
    url = f"{model.base_url.rstrip('/')}{suffix}"; headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    if model.api_key:
        headers['Authorization'] = f'Bearer {model.api_key}'
    try:
        async with httpx.AsyncClient(timeout=95 if pinned else UPSTREAM_TIMEOUT_SECONDS,
                                     trust_env=not pinned, follow_redirects=False) as client:
            response = await client.post(url, headers=headers, json=payload)
    except httpx.TimeoutException:
        raise RuntimeUpstreamTimeout() from None
    except Exception:
        raise RuntimeUpstreamError() from None
    if not 200 <= response.status_code < 300:
        raise RuntimeUpstreamError()
    try:
        data = response.json()
    except Exception:
        raise RuntimeUpstreamError() from None
    if not isinstance(data, dict):
        raise RuntimeUpstreamError()
    return data

async def call_runtime_model(model: RuntimeModelConfig, body: RuntimeChatRequest, access: StewardAccess, exposed_names: list[str]) -> RuntimeModelReply:
    tools = _canonical_tools(exposed_names, model.api_protocol, body)
    if model.api_protocol == 'openai_responses':
        instructions, input_items = _responses_input(body); payload: dict[str, Any] = {'model': model.model_id, 'input': input_items}
        if instructions:
            payload['instructions'] = instructions
        if model.temperature is not None:
            payload['temperature'] = model.temperature
        if model.max_tokens is not None:
            payload['max_output_tokens'] = model.max_tokens
        if model.top_p is not None:
            payload['top_p'] = model.top_p
        if tools:
            payload['tools'] = tools
    else:
        payload = {'model': model.model_id, 'messages': _chat_messages(body)}
        if model.temperature is not None:
            payload['temperature'] = model.temperature
        if model.max_tokens is not None:
            payload['max_tokens'] = model.max_tokens
        if model.top_p is not None:
            payload['top_p'] = model.top_p
        if tools:
            payload['tools'] = tools
    data = await _post_upstream(model, payload)
    if model.api_protocol == 'openai_responses':
        return _parse_responses_reply(data, access, exposed_names)
    return _parse_chat_reply(data, access, exposed_names)
