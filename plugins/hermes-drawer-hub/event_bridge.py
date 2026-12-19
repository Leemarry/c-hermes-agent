"""Restricted SSE bridge and MCP helper for Hermes / Muse steward mounts.

Trusted channel adapters extract exactly four fields from verified platform events:

    {"platform": "feishu_group", "external_chat_id": "oc_demo",
     "sender_external_id": "ou_demo",
     "target_mount_id": "00000000-0000-4000-8000-000000000001"}

Each turn starts with ``steward_resolve_context`` (the four fields as arguments);
every following ``tools/call`` replays the same four fields verbatim inside
``params._meta.steward``. The credential is read only from ``DRAWER_AGENT_TOKEN``,
sent only in the ``Authorization`` header, and never written to templates, logs
or URLs. Only the channel's primary broadcaster connects the restricted SSE stream
or runs cron digest presets.
"""
from __future__ import annotations; import argparse, collections, json, os, sys, urllib.error, urllib.parse, urllib.request, uuid
from collections.abc import Callable, Iterable, Iterator, Mapping; from typing import Any
CONTEXT_FIELDS = ('platform', 'external_chat_id', 'sender_external_id', 'target_mount_id')
PLATFORMS = ('feishu_group', 'wecom_group', 'feishu_dm', 'weixin_dm', 'email'); RESOLVE_TOOL = 'steward_resolve_context'
DEFAULT_HUB_URL = 'http://localhost:8100'
EXAMPLE_CONTEXT: dict[str, str] = {'platform': 'feishu_group', 'external_chat_id': 'oc_demo', 'sender_external_id': 'ou_demo', 'target_mount_id': '00000000-0000-4000-8000-000000000001'}
CallTool = Callable[[str, Mapping[str, Any], Mapping[str, str] | None], Any]

def extract_context(trusted_event: Mapping[str, Any]) -> dict[str, str]:
    """Pick and validate exactly the four contexts fields from a trusted adapter event."""
    if not isinstance(trusted_event, Mapping):
        raise TypeError('可信通道事件必须是包含四字段的映射对象')
    context: dict[str, str] = {}
    for field in CONTEXT_FIELDS:
        value = trusted_event.get(field)
        if not isinstance(value, str) or not value or len(value) > 255 or any((ch.isspace() for ch in value)):
            raise ValueError(f'可信事件缺少合法字段 {field}')
        context[field] = value
    if context['platform'] not in PLATFORMS:
        raise ValueError('platform 不在允许的通道列表中')
    try:
        uuid.UUID(context['target_mount_id'])
    except ValueError as exc:
        raise ValueError('target_mount_id 必须是合法 UUID') from exc
    return context

def build_tool_payload(name: str, arguments: Mapping[str, Any] | None, context: Mapping[str, str] | None=None, request_id: int=1) -> dict[str, Any]:
    """Build a JSON-RPC tools/call payload; subsequent calls carry the same context in _meta.steward."""
    params: dict[str, Any] = {'name': name, 'arguments': dict(arguments or {})}
    if context is not None:
        params['_meta'] = {'steward': dict(context)}
    return {'jsonrpc': '2.0', 'id': request_id, 'method': 'tools/call', 'params': params}

def mcp_url(hub_url: str) -> str:
    base = (hub_url or DEFAULT_HUB_URL).rstrip('/'); return f'{base}/api/v1/mcp'

def build_sse_url(hub_url: str, context: Mapping[str, str]) -> str:
    """Build the restricted SSE URL with only the four context query params (never the token)."""
    ctx = extract_context(context); base = (hub_url or DEFAULT_HUB_URL).rstrip('/')
    query = urllib.parse.urlencode({field: ctx[field] for field in CONTEXT_FIELDS}); return f'{base}/api/v1/events/stream?{query}'

def decode_mcp_result(payload: Mapping[str, Any]) -> Any:
    if 'error' in payload:
        raise RuntimeError(f"MCP 错误: {payload['error']}")
    result = payload.get('result') or {}; content = result.get('content') or []; text = content[0].get('text', '') if content else ''
    if result.get('isError'):
        raise RuntimeError(f'MCP 工具被拒绝或执行失败: {text}')
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError('MCP 返回了无法解析的工具结果') from exc

def post_mcp_request(url: str, token: str, payload: Mapping[str, Any], timeout: float=30.0) -> Any:
    body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    request = urllib.request.Request(url, data=body, headers={'Content-Type': 'application/json', 'Accept': 'application/json', 'Authorization': f'Bearer {token}'}, method='POST')
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode('utf-8', errors='replace')
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f'MCP 请求失败: HTTP {exc.code}') from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f'无法连接中枢: {exc.reason}') from exc
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError('MCP 响应不是合法 JSON') from exc
    return decode_mcp_result(parsed)

def iter_sse_messages(lines: Iterable[str | bytes]) -> Iterator[tuple[str, str]]:
    """Parse SSE blocks into (event_name, data_text) pairs."""
    event_name = ''; data_lines: list[str] = []
    for raw_line in lines:
        line = raw_line.decode('utf-8', errors='replace') if isinstance(raw_line, bytes) else raw_line; line = line.rstrip('\r\n')
        if not line:
            if data_lines:
                yield (event_name or 'message', '\n'.join(data_lines))
            event_name, data_lines = ('', []); continue
        if line.startswith(':'):
            continue
        if line.startswith('event:'):
            event_name = line[6:].strip()
        elif line.startswith('data:'):
            data_lines.append(line[5:].lstrip())
    if data_lines:
        yield (event_name or 'message', '\n'.join(data_lines))

class EventBridge:
    """Bridges restricted steward SSE events into digest calls for a local agent webhook."""

    def __init__(self, hub_url: str, token: str, webhook_url: str='', *, seen_limit: int=512, call_tool: CallTool | None=None, request_timeout: float=30.0) -> None:
        if not token:
            raise ValueError('必须通过环境变量 DRAWER_AGENT_TOKEN 提供专用 Agent Token')
        self.hub_url = (hub_url or DEFAULT_HUB_URL).rstrip('/'); self._token = token; self.webhook_url = webhook_url.strip()
        self._seen_limit = max(1, seen_limit); self._seen: collections.OrderedDict[str, None] = collections.OrderedDict()
        self._call_tool = call_tool; self._request_timeout = request_timeout

    def __repr__(self) -> str:
        webhook = 'set' if self.webhook_url else 'unset'; return f'EventBridge(hub_url={self.hub_url!r}, webhook={webhook})'

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None=None) -> EventBridge:
        source = os.environ if env is None else env; token = (source.get('DRAWER_AGENT_TOKEN') or '').strip()
        if not token:
            raise ValueError('请设置环境变量 DRAWER_AGENT_TOKEN（禁止写入模板、日志或 URL）')
        hub_url = (source.get('DRAWER_HUB_URL') or DEFAULT_HUB_URL).strip() or DEFAULT_HUB_URL
        webhook = (source.get('LOCAL_AGENT_WEBHOOK') or '').strip(); return cls(hub_url=hub_url, token=token, webhook_url=webhook)

    def call_tool(self, name: str, arguments: Mapping[str, Any], context: Mapping[str, str] | None=None, request_id: int=1) -> Any:
        if self._call_tool is not None:
            return self._call_tool(name, arguments, context)
        payload = build_tool_payload(name, arguments, context, request_id=request_id)
        return post_mcp_request(mcp_url(self.hub_url), self._token, payload, timeout=self._request_timeout)

    def _remember(self, event_id: str) -> bool:
        if event_id in self._seen:
            return False
        self._seen[event_id] = None
        while len(self._seen) > self._seen_limit:
            self._seen.popitem(last=False)
        return True

    def resolve_first(self, trusted_event: Mapping[str, Any]) -> tuple[dict[str, str], dict[str, Any]]:
        context = extract_context(trusted_event); resolved = self.call_tool(RESOLVE_TOOL, context, None)
        if not isinstance(resolved, dict):
            raise TypeError('steward_resolve_context 返回无效结果')
        return (context, resolved)

    def handle_event(self, trusted_event: Mapping[str, Any], payload: Mapping[str, Any], *, since_hours: int=1, include_diff: bool=True, on_result: Callable[[dict[str, Any]], None] | None=None) -> dict[str, Any] | None:
        """Resolve context first, fetch a digest, and remember event_id only after delivery succeeds."""
        context = extract_context(trusted_event); event_id = payload.get('event_id') if isinstance(payload, Mapping) else None
        if not isinstance(event_id, str) or not event_id:
            return None
        if event_id in self._seen:
            return None
        drawer_id = payload.get('drawer_id'); resolved = self.call_tool(RESOLVE_TOOL, context, None)
        if not isinstance(resolved, dict):
            return None
        if 'drawer_recent_digest' not in (resolved.get('allowed_tools') or []):
            return None
        arguments: dict[str, Any] = {'since_hours': since_hours, 'include_diff': include_diff}
        if isinstance(drawer_id, str) and drawer_id:
            arguments['drawer_id'] = drawer_id
        digest = self.call_tool('drawer_recent_digest', arguments, context)
        result: dict[str, Any] = {'event': {'event_id': event_id, 'event_type': payload.get('event_type'), 'drawer_id': drawer_id}, 'digest': digest}
        if on_result is not None:
            on_result(result); self._remember(event_id); return result
        if self.forward_to_webhook(result):
            self._remember(event_id); return result
        return None

    def call_authorized(self, trusted_event: Mapping[str, Any], tool: str, arguments: Mapping[str, Any] | None=None) -> Any:
        """Resolve a fresh context for the trusted platform event before each operation."""
        context, resolved = self.resolve_first(trusted_event)
        if tool not in (resolved.get('allowed_tools') or []):
            raise PermissionError(f'当前上下文不允许调用 {tool}')
        return self.call_tool(tool, dict(arguments or {}), context)

    def ask_runtime(self, trusted_event: Mapping[str, Any], prompt: str) -> dict[str, Any]:
        """Call Hub's ACL-bounded LLM endpoint (/api/v1/stewards/runtime/ask) for a channel turn."""
        context = extract_context(trusted_event)
        text = (prompt or '').strip()[:4000]
        if not text:
            raise ValueError('问题内容不能为空')
        url = f'{self.hub_url}/api/v1/stewards/runtime/ask'
        body = json.dumps({'context': context, 'prompt': text}, ensure_ascii=False).encode('utf-8')
        request = urllib.request.Request(
            url,
            data=body,
            headers={'Content-Type': 'application/json', 'Accept': 'application/json', 'Authorization': f'Bearer {self._token}'},
            method='POST',
        )
        try:
            with urllib.request.urlopen(request, timeout=max(self._request_timeout, 60.0)) as response:
                raw = response.read().decode('utf-8', errors='replace')
        except urllib.error.HTTPError as exc:
            detail = ''
            try:
                err_body = json.loads(exc.read().decode('utf-8', errors='replace'))
                if isinstance(err_body, dict) and isinstance(err_body.get('detail'), str):
                    detail = err_body['detail'][:120]
            except (ValueError, OSError):
                detail = ''
            if exc.code in (401, 403):
                raise PermissionError(detail or f'通道或身份未授权（HTTP {exc.code}）') from exc
            raise RuntimeError(detail or f'中枢问答请求失败（HTTP {exc.code}）') from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f'无法连接中枢: {exc.reason}') from exc
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError('中枢问答响应不是合法 JSON') from exc
        if not isinstance(parsed, dict):
            raise RuntimeError('中枢问答响应格式无效')
        return parsed

    def run_digest(self, trusted_event: Mapping[str, Any], tool: str='drawer_recent_digest', arguments: Mapping[str, Any] | None=None) -> Any:
        return self.call_authorized(trusted_event, tool, arguments)

    def forward_to_webhook(self, result: Mapping[str, Any]) -> bool:
        event = result.get('event') or {}
        if not self.webhook_url:
            print(f"[steward-bridge] event {event.get('event_id')} {event.get('event_type')}"); return True
        body = json.dumps(result, ensure_ascii=False).encode('utf-8')
        request = urllib.request.Request(self.webhook_url, data=body, headers={'Content-Type': 'application/json'}, method='POST')
        try:
            with urllib.request.urlopen(request, timeout=self._request_timeout):
                pass
            print(f"[steward-bridge] forwarded event {event.get('event_id')}"); return True
        except (OSError, ValueError) as exc:
            print(f'[steward-bridge] webhook forward failed: {type(exc).__name__}'); return False

    def stream(self, trusted_event: Mapping[str, Any], *, since_hours: int=1, include_diff: bool=True, max_events: int | None=None) -> None:
        """Consume the restricted primary-broadcaster SSE stream and forward digests."""
        context = extract_context(trusted_event)
        request = urllib.request.Request(build_sse_url(self.hub_url, context), headers={'Authorization': f'Bearer {self._token}', 'Accept': 'text/event-stream'}, method='GET')
        print(f"[steward-bridge] connecting restricted SSE for mount {context['target_mount_id']}")
        with urllib.request.urlopen(request, timeout=90) as response:
            handled = 0
            for event_name, data_text in iter_sse_messages(response):
                if event_name != 'drawer_event':
                    continue
                try:
                    payload = json.loads(data_text)
                except json.JSONDecodeError:
                    continue
                self.handle_event(context, payload, since_hours=since_hours, include_diff=include_diff); handled += 1
                if max_events is not None and handled >= max_events:
                    break

def _cli_context(context_json: str) -> dict[str, str]:
    raw = context_json or os.getenv('STEWARD_CONTEXT_JSON', '')
    if not raw:
        raise ValueError('请通过 --context-json 或 STEWARD_CONTEXT_JSON 提供可信事件四字段上下文')
    try:
        event = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError('上下文 JSON 无法解析') from exc
    return extract_context(event)

def main(argv: list[str] | None=None) -> int:
    parser = argparse.ArgumentParser(description='企业抽屉知识中枢 · 管家 SSE/MCP 桥接器')
    parser.add_argument('command', choices=['stream', 'digest', 'pending']); parser.add_argument('--context-json', default='')
    parser.add_argument('--since-hours', type=int, default=24)
    parser.add_argument('--include-diff', action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument('--drawer-id', default=''); options = parser.parse_args(argv)
    try:
        context = _cli_context(options.context_json); bridge = EventBridge.from_env(); since_hours = min(720, max(1, options.since_hours))
        if options.command == 'stream':
            bridge.stream(context, since_hours=since_hours, include_diff=options.include_diff); return 0
        if options.command == 'digest':
            arguments: dict[str, Any] = {'since_hours': since_hours, 'include_diff': options.include_diff}
            if options.drawer_id:
                arguments['drawer_id'] = options.drawer_id
            result = bridge.run_digest(context, 'drawer_recent_digest', arguments)
        else:
            result = bridge.run_digest(context, 'pending_approvals_list', {})
        print(json.dumps(result, ensure_ascii=False, indent=2)); return 0
    except (TypeError, ValueError, PermissionError, RuntimeError, OSError) as exc:
        print(f'[steward-bridge] {exc}', file=sys.stderr); return 1
if __name__ == '__main__':
    raise SystemExit(main())
