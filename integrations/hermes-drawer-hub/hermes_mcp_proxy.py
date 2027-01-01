"""Small trusted MCP proxy used by the per-mount Hermes runtime.

Hermes knows how to call an MCP server, but it does not know the verified
Feishu identity that must accompany every mounted call.  This proxy keeps the
Hub token and the four trusted fields outside the model context and injects
them on the wire for ``tools/list`` and ``tools/call``.
"""
from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler
from socketserver import ThreadingUnixStreamServer
from typing import Any, Mapping

CONTEXT_FIELDS = ("platform", "external_chat_id", "sender_external_id", "target_mount_id")
BLOCKED_HOSTS = {"169.254.169.254", "metadata.google.internal", "metadata.azure.internal"}


def validate_hub_url(value: str) -> str:
    parsed = urllib.parse.urlsplit((value or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username or parsed.password:
        raise ValueError("Hub 地址必须是带协议的 HTTP(S) 地址，且不得包含用户凭证")
    hostname = (parsed.hostname or "").lower().rstrip(".")
    if hostname in BLOCKED_HOSTS or hostname.startswith("169.254."):
        raise ValueError("禁止访问云元数据地址")
    if parsed.query or parsed.fragment:
        raise ValueError("Hub 地址不得包含查询参数或片段")
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", ""))


def validate_context(context: Mapping[str, str]) -> dict[str, str]:
    if not isinstance(context, Mapping):
        raise TypeError("可信通道上下文必须是映射对象")
    result: dict[str, str] = {}
    for field in CONTEXT_FIELDS:
        value = context.get(field)
        if not isinstance(value, str) or not value or len(value) > 255 or any(ch.isspace() for ch in value):
            raise ValueError(f"可信通道上下文字段无效: {field}")
        result[field] = value
    return result


def inject_steward_metadata(payload: Mapping[str, Any], context: Mapping[str, str]) -> dict[str, Any]:
    """Return a copy with trusted metadata.  Caller supplied values are ignored."""
    body = json.loads(json.dumps(payload, ensure_ascii=False))
    method = body.get("method")
    if method not in {"tools/call", "tools/list"}:
        return body
    params = body.setdefault("params", {})
    if not isinstance(params, dict):
        raise ValueError("MCP params 必须是对象")
    meta = params.setdefault("_meta", {})
    if not isinstance(meta, dict):
        raise ValueError("MCP _meta 必须是对象")
    meta["steward"] = validate_context(context)
    if method == "tools/call" and params.get("name") == "steward_resolve_context":
        params["arguments"] = dict(meta["steward"])
    return body


class _RejectRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _ProxyHandler(BaseHTTPRequestHandler):
    server: "TrustedMcpProxyServer"

    def log_message(self, _format: str, *_args: Any) -> None:
        return

    def do_GET(self):
        self.send_error(405)

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0].rstrip("/")
        if path not in {"/mcp", "/v1/chat/completions"}:
            self.send_error(404)
            return
        self.connection.settimeout(115)
        try:
            length = int(self.headers.get("content-length", "0"))
            if length <= 0 or length > self.server.max_body_bytes:
                raise ValueError("MCP 请求体大小不合法")
            raw = self.rfile.read(length)
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("MCP 请求必须是 JSON 对象")
            if path == "/mcp":
                forwarded = inject_steward_metadata(payload, self.server.context)
                if forwarded["method"] in ("tools/list", "tools/call") and self.server.reminder:
                    raise PermissionError()
                if forwarded["method"] == "notifications/initialized":
                    self.send_response(202)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                response = self.server.forward(forwarded)
                if forwarded["method"] == "tools/list":
                    # Resolution happens before the process starts. Never prompt for identity.
                    response["result"]["tools"] = [
                        t for t in response["result"]["tools"] if t["name"] != "steward_resolve_context"]
            else:
                response = self.server.forward_model(payload)
            streaming = path != "/mcp" and payload.get("stream") is True
            if streaming:
                item = response["choices"][0]
                delta = item["message"]
                for pos, call in enumerate(delta.get("tool_calls", [])):
                    call["index"] = pos
                response["object"] = "chat.completion.chunk"
                response["choices"] = [{"index": 0, "delta": delta, "finish_reason": item["finish_reason"]}]
                encoded = ("data: " + json.dumps(response) + "\n\ndata: [DONE]\n\n").encode()
            else:
                encoded = json.dumps(response, ensure_ascii=False).encode("utf-8")
        except Exception:
            streaming = False
            encoded = json.dumps(
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32603, "message": "MCP 代理请求失败"}},
                ensure_ascii=False,
            ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream" if streaming else "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


class TrustedMcpProxyServer:
    def __init__(self, hub_url: str, token: str, context: Mapping[str, str], *, socket_path: str, reminder: bool, timeout: float = 60.0) -> None:
        self.hub_url = validate_hub_url(hub_url)
        if not token:
            raise ValueError("MCP 代理缺少 Hub Token")
        self.token = token
        self.context = validate_context(context)
        self.timeout = timeout
        self.max_body_bytes = 2 * 1024 * 1024
        self._server = ThreadingUnixStreamServer(socket_path, _ProxyHandler)
        self._server.reminder = reminder
        self._server.daemon_threads = True
        self._server.context = self.context
        self._server.max_body_bytes = self.max_body_bytes
        self._server.forward = self.forward
        self._server.forward_model = self.forward_model
        self._client = urllib.request.build_opener(urllib.request.ProxyHandler({}), _RejectRedirects())
        self._thread: threading.Thread | None = None

    def forward(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            f"{self.hub_url}/api/v1/mcp",
            data=body,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with self._client.open(request, timeout=self.timeout) as response:
                parsed = json.loads(response.read().decode("utf-8", errors="replace"))
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, socket.timeout) as exc:
            raise RuntimeError("Hub MCP 请求失败") from exc
        if not isinstance(parsed, dict):
            raise RuntimeError("Hub MCP 响应格式无效")
        return parsed

    def forward_model(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        messages = payload.get("messages")
        if not isinstance(messages, list) or not messages:
            raise ValueError("模型请求缺少 messages")
        prefix = "mcp__drawer_hub__"
        cleaned = []
        for item in messages:
            row = {k: v for k, v in item.items() if k in ("role","content","tool_calls","tool_call_id")}
            for call in row.get("tool_calls") or []:
                call["function"]["name"] = call["function"]["name"].removeprefix(prefix)
            cleaned.append(row)
        body = {"context": self.context, "messages": cleaned}
        names: dict[str, str] = {}
        tools_out: list[dict[str, Any]] = []
        hub_names: set[str] = set()
        if not self._server.reminder:
            for tool in payload.get("tools") or []:
                fn = tool.get("function") if isinstance(tool, dict) else None
                if not isinstance(fn, dict) or not isinstance(fn.get("name"), str):
                    continue
                raw_name = fn["name"]
                if raw_name.startswith(prefix):
                    clean_name = raw_name.removeprefix(prefix)
                    if not clean_name or clean_name in names:
                        continue
                    names[clean_name] = raw_name
                    hub_names.add(clean_name)
                    tools_out.append({"type": "function", "function": {"name": clean_name}})
            for tool in payload.get("tools") or []:
                fn = tool.get("function") if isinstance(tool, dict) else None
                if not isinstance(fn, dict) or not isinstance(fn.get("name"), str):
                    continue
                raw_name = fn["name"]
                if raw_name.startswith(prefix):
                    continue
                if not raw_name or raw_name in hub_names or raw_name in names:
                    continue
                names[raw_name] = raw_name
                entry: dict[str, Any] = {"name": raw_name}
                desc = fn.get("description")
                if isinstance(desc, str) and desc:
                    entry["description"] = desc[:16000]
                params = fn.get("parameters")
                if isinstance(params, dict):
                    entry["parameters"] = params
                tools_out.append({"type": "function", "function": entry})
        if tools_out:
            body["tools"] = tools_out
        request = urllib.request.Request(
            f"{self.hub_url}/api/v1/stewards/runtime/chat",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with self._client.open(request, timeout=self.timeout) as response:
                parsed = json.loads(response.read().decode("utf-8", errors="replace"))
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, socket.timeout) as exc:
            raise RuntimeError("Hub 模型请求失败") from exc
        if not isinstance(parsed, dict):
            raise RuntimeError("Hub 模型响应格式无效")
        item = parsed["choices"][0]
        calls = item["message"].get("tool_calls", [])
        for call in calls:
            call["function"]["name"] = names[call["function"]["name"]]
        item.update(index=0, finish_reason="tool_calls" if calls else "stop")
        parsed.update(id="chatcmpl-hub", object="chat.completion", created=0, model="hub-runtime")
        return parsed

    def start(self) -> "TrustedMcpProxyServer":
        if self._thread is None:
            self._thread = threading.Thread(target=self._server.serve_forever, args=(.05,), name="drawer-hub-mcp-proxy", daemon=True)
            self._thread.start()
        return self

    def close(self) -> None:
        if self._thread is not None:
            self._server.shutdown()
        self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None

