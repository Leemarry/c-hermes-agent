"""Engine drivers shared by the harness steward bridge.

Two drivers answer the same ``ask(prompt) -> str`` contract:

* ``NativeHarnessEngine`` runs one of the codexhost native harness engines
  (``codexhost delegate start`` + ``codexhost thread wait``).
* ``SelfLoopEngine`` is our own multi-round Tool-Calling loop. Model calls go
  through the hub proxy ``POST /api/v1/stewards/runtime/chat`` with the mount
  token and context, and only call the MCP tools the hub resolved for the
  current steward context.

Neither driver may widen its own permissions: the loop calls ``tools/list`` with
``params._meta.steward`` and refuses any tool outside ``allowed_tools``.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx

# codexhost harness list（2026-12）：只允许登记过的原生引擎
NATIVE_HARNESSES = frozenset(
    {
        "antigravity",
        "codex",
        "copilot",
        "cursor-cli",
        "deepseek-harness",
        "devin",
        "doubao",
        "grok",
        "hermes",
        "kimi-code",
        "kiro-cli",
        "minimax-code",
        "omp",
        "opencode",
        "pi",
        "qoder",
        "qoder-cn",
        "qwen-code",
        "workbuddy-cn",
        "zcode",
    }
)
HARNESS_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
MAX_LOOP_ROUNDS_CAP = 8
RUNTIME_CHAT_PATH = "/api/v1/stewards/runtime/chat"
RUNTIME_CONTEXT_FIELDS = (
    "platform",
    "external_chat_id",
    "sender_external_id",
    "target_mount_id",
)


class EngineError(RuntimeError):
    """Raised when an engine cannot produce a trustworthy answer."""


def secure_base_url(value: str, *, allow_loopback: bool = True) -> str:
    """Accept only HTTPS endpoints, or HTTP on loopback for isolated tests."""
    if not isinstance(value, str) or not value or len(value) > 512:
        raise EngineError("模型服务地址无效")
    parts = urlsplit(value)
    if (
        not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
    ):
        raise EngineError("模型服务地址无效")
    if parts.scheme == "https":
        return value.rstrip("/")
    if allow_loopback and parts.scheme == "http" and parts.hostname.lower() in LOOPBACK_HOSTS:
        return value.rstrip("/")
    raise EngineError("模型服务地址必须是 HTTPS，或回环地址上的 HTTP")


class Engine(Protocol):
    name: str

    def available(self) -> bool: ...

    def ask(self, prompt: str) -> str: ...


def _clip(text: str, limit: int = 400) -> str:
    text = text.strip()
    return text if len(text) <= limit else f"{text[:limit]}…"


def _json_payload(raw: str) -> dict[str, Any]:
    raw = raw.strip()
    if not raw:
        raise EngineError("引擎没有输出")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise EngineError("引擎输出不是合法 JSON") from exc
    if not isinstance(payload, dict):
        raise EngineError("引擎输出不是 JSON 对象")
    error = payload.get("error")
    if isinstance(error, dict):
        code = str(error.get("code") or "unknown")
        raise EngineError(f"引擎返回错误: {code}")
    return payload


def _thread_ref(payload: Mapping[str, Any]) -> str:
    for key in ("threadId", "threadRef", "ref", "id"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value
    for key in ("thread", "child", "delegation"):
        value = payload.get(key)
        if isinstance(value, Mapping):
            for inner in ("threadId", "threadRef", "ref", "id"):
                ref = value.get(inner)
                if isinstance(ref, str) and ref:
                    return ref
    raise EngineError("无法从引擎输出中解析线程引用")


def _turn_text(payload: Mapping[str, Any]) -> str:
    turns = payload.get("turns")
    if isinstance(turns, list) and turns:
        for turn in reversed(turns):
            if not isinstance(turn, Mapping):
                continue
            messages = turn.get("messages")
            if not isinstance(messages, list):
                continue
            for message in reversed(messages):
                if not isinstance(message, Mapping):
                    continue
                if message.get("role") not in ("agent", "assistant"):
                    continue
                text = message.get("text") or message.get("content")
                if isinstance(text, str) and text.strip():
                    return text.strip()
    for key in ("result", "text", "output", "message"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    raise EngineError("引擎未返回可用的回答文本")


def cli_argv(cli: str | Sequence[str]) -> list[str]:
    """Split a configured CLI command into an argv prefix (never a shell string)."""
    if not isinstance(cli, str):
        parts = [str(part) for part in cli]
    else:
        raw = cli.strip()
        # 单条可执行文件路径（含空格）直接使用，其余按非 POSIX 引号规则切分
        parts = [raw] if Path(raw).is_file() else shlex.split(raw, posix=False)
        parts = [part.strip('"') for part in parts]
    if not parts or not all(part for part in parts):
        raise EngineError("引擎命令行无效")
    return parts


class NativeHarnessEngine:
    """Run one native harness engine through the codexhost CLI."""

    def __init__(
        self,
        harness: str,
        *,
        cli: str | Sequence[str] = "codexhost",
        cwd: str | None = None,
        timeout: float = 900.0,
        wait_ms: int = 600000,
        run: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        if not isinstance(harness, str) or harness not in NATIVE_HARNESSES:
            raise EngineError("不支持的 Harness 引擎")
        if not HARNESS_ID.fullmatch(harness):
            raise EngineError("Harness 引擎标识不合法")
        self.harness = harness
        self.name = f"native:{harness}"
        self.cli = cli_argv(cli)
        self.cwd = cwd
        self.timeout = max(30.0, float(timeout))
        self.wait_ms = max(1000, min(int(wait_ms), 1_740_000))
        self._run = run or self._default_run

    def _default_run(self, argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            list(argv),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            shell=False,
        )

    def _cli(self, args: Sequence[str], timeout: float | None = None) -> dict[str, Any]:
        argv = [*self.cli, *args]
        try:
            completed = self._run(argv, timeout or self.timeout)
        except subprocess.TimeoutExpired as exc:
            raise EngineError("引擎调用超时") from exc
        except OSError as exc:
            raise EngineError("无法启动引擎命令行") from exc
        if completed.returncode != 0:
            # stderr 可能带内部标识，只报退出码，不复制内容
            raise EngineError(f"引擎调用失败: 退出码 {completed.returncode}")
        return _json_payload(completed.stdout)

    def available(self) -> bool:
        argv = [*self.cli, "harness", "list"]
        try:
            completed = self._run(argv, 30.0)
        except (subprocess.TimeoutExpired, OSError):
            return False
        if completed.returncode != 0:
            return False
        try:
            payload = _json_payload(completed.stdout)
        except EngineError:
            return False
        harnesses = payload.get("harnesses")
        return isinstance(harnesses, list) and self.harness in harnesses

    def ask(self, prompt: str) -> str:
        if not isinstance(prompt, str) or not prompt.strip():
            raise EngineError("问题不能为空")
        task = prompt if len(prompt) <= 262_144 else prompt[:262_144]
        start_args = [
            "delegate",
            "start",
            "--harness",
            self.harness,
            "--task",
            task,
            "--format",
            "json",
            "--watch",
            "false",
        ]
        if self.cwd:
            start_args += ["--cwd", self.cwd]
        started = self._cli(start_args)
        thread = _thread_ref(started)
        waited = self._cli(
            [
                "thread",
                "wait",
                thread,
                "--view",
                "messages",
                "--format",
                "json",
                "--timeout-ms",
                str(self.wait_ms),
            ],
            self.timeout,
        )
        if waited.get("timedOut") is True:
            raise EngineError("引擎执行超时，未取得最终回答")
        return _turn_text(waited)

    def __repr__(self) -> str:
        return f"NativeHarnessEngine(harness={self.harness!r})"


class MCPError(RuntimeError):
    """MCP transport or authorization failure (never carries credentials)."""


class MCPClient:
    """Minimal MCP JSON-RPC client for one steward mount token."""

    def __init__(
        self,
        hub_url: str,
        token: str,
        *,
        timeout: float = 30.0,
        post: Callable[..., Any] | None = None,
    ) -> None:
        if not token:
            raise EngineError("必须通过 DRAWER_AGENT_TOKEN 提供专用 Agent Token")
        base = (hub_url or "").rstrip("/")
        if not base:
            raise EngineError("必须提供 DRAWER_HUB_URL")
        self.url = f"{base}/api/v1/mcp"
        self._token = token
        self.timeout = timeout
        self._post = post or httpx.post

    @property
    def hub_url(self) -> str:
        return self.url.removesuffix("/api/v1/mcp")

    @property
    def runtime_chat_url(self) -> str:
        return f"{self.hub_url}{RUNTIME_CHAT_PATH}"

    def __repr__(self) -> str:
        return f"MCPClient(url={self.url!r})"

    def _rpc(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method}
        if params is not None:
            payload["params"] = dict(params)
        try:
            response = self._post(
                self.url,
                json=payload,
                headers={"Authorization": f"Bearer {self._token}"},
                timeout=self.timeout,
            )
        except httpx.HTTPError as exc:
            raise MCPError("无法连接中枢 MCP") from exc
        if response.status_code >= 400:
            raise MCPError(f"MCP 请求失败: HTTP {response.status_code}")
        try:
            body = response.json()
        except ValueError as exc:
            raise MCPError("MCP 响应不是合法 JSON") from exc
        if not isinstance(body, dict):
            raise MCPError("MCP 响应不是 JSON 对象")
        if "error" in body:
            code = (body.get("error") or {}).get("code")
            raise MCPError(f"MCP 错误: {code}")
        return body.get("result")

    def initialize(self) -> dict[str, Any]:
        result = self._rpc("initialize", {"protocolVersion": "2025-03-26"})
        if not isinstance(result, dict):
            raise MCPError("MCP 初始化响应无效")
        return result

    def list_tools(self, context: Mapping[str, Any]) -> list[dict[str, Any]]:
        result = self._rpc("tools/list", {"_meta": {"steward": dict(context)}})
        tools = (result or {}).get("tools") if isinstance(result, dict) else None
        if not isinstance(tools, list):
            raise MCPError("MCP 工具列表无效")
        return [tool for tool in tools if isinstance(tool, dict) and isinstance(tool.get("name"), str)]

    def call_tool(self, name: str, arguments: Mapping[str, Any], context: Mapping[str, Any]) -> Any:
        params = {"name": name, "arguments": dict(arguments), "_meta": {"steward": dict(context)}}
        result = self._rpc("tools/call", params)
        if not isinstance(result, dict):
            raise MCPError("MCP 工具结果无效")
        content = result.get("content") or []
        text = content[0].get("text", "") if content else ""
        if result.get("isError"):
            raise MCPError(f"工具被拒绝或执行失败: {_clip(text, 120)}")
        if not text:
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise MCPError("MCP 返回了无法解析的工具结果") from exc


def openai_tools(tools: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Convert MCP tool descriptors into OpenAI tool definitions."""
    definitions: list[dict[str, Any]] = []
    for tool in tools:
        name = tool.get("name")
        if not isinstance(name, str) or not name:
            continue
        schema = tool.get("inputSchema")
        if not isinstance(schema, dict):
            schema = {"type": "object", "properties": {}}
        definitions.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": str(tool.get("description") or "")[:1024],
                    "parameters": schema,
                },
            }
        )
    return definitions


class SelfLoopEngine:
    """Our own multi-round Tool-Calling loop routed through the hub runtime proxy."""

    def __init__(
        self,
        client: MCPClient,
        context: Mapping[str, Any],
        allowed_tools: Sequence[str],
        *,
        persona: str = "",
        max_rounds: int = 4,
        timeout: float = 60.0,
        post: Callable[..., Any] | None = None,
    ) -> None:
        self.name = "self:hub"
        self.client = client
        runtime_context: dict[str, str] = {}
        for field in RUNTIME_CONTEXT_FIELDS:
            value = context.get(field)
            if (
                not isinstance(value, str)
                or not value
                or len(value) > 255
                or any(ch.isspace() for ch in value)
            ):
                raise EngineError(f"运行时上下文缺少合法字段 {field}")
            runtime_context[field] = value
        self.context = runtime_context
        self.runtime_url = client.runtime_chat_url
        self.allowed_tools = tuple(allowed_tools)
        self.persona = persona.strip()
        rounds = int(max_rounds)
        if rounds < 1 or rounds > MAX_LOOP_ROUNDS_CAP:
            raise EngineError("工具调用轮次上限必须在 1–8 之间")
        self.max_rounds = rounds
        if float(timeout) <= 0:
            raise EngineError("运行时超时时间必须大于 0")
        self.timeout = float(timeout)
        self._post = post

    def __repr__(self) -> str:
        return f"SelfLoopEngine(route='hub', rounds={self.max_rounds})"

    def available(self) -> bool:
        return bool(self.runtime_url)

    def _tools(self) -> list[dict[str, Any]]:
        listed = self.client.list_tools(self.context)
        return openai_tools([tool for tool in listed if tool["name"] in self.allowed_tools])

    def _complete(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"context": dict(self.context), "messages": messages}
        if tools:
            body["tools"] = tools
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.client._token}",
        }
        post = self._post or httpx.post
        try:
            response = post(
                self.runtime_url,
                json=body,
                headers=headers,
                timeout=self.timeout,
            )
        except httpx.TimeoutException as exc:
            raise EngineError("中枢模型请求超时") from exc
        except httpx.HTTPError as exc:
            raise EngineError("无法连接中枢运行时") from exc
        if response.status_code == 401:
            raise EngineError("中枢运行时认证失败")
        if response.status_code == 403:
            raise EngineError("中枢拒绝当前运行时上下文或授权")
        if response.status_code == 422:
            raise EngineError("中枢运行时请求格式不合法")
        if response.status_code == 503:
            raise EngineError("当前挂载暂无可用模型")
        if response.status_code >= 400:
            raise EngineError(f"中枢模型服务返回 HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise EngineError("中枢模型响应不是合法 JSON") from exc
        choices = payload.get("choices") if isinstance(payload, dict) else None
        if not isinstance(choices, list) or not choices:
            raise EngineError("中枢模型响应缺少 choices")
        message = (choices[0] or {}).get("message")
        if not isinstance(message, dict):
            raise EngineError("中枢模型响应缺少 message")
        return message

    def ask(self, prompt: str) -> str:
        if not isinstance(prompt, str) or not prompt.strip():
            raise EngineError("问题不能为空")
        tools = self._tools()
        messages: list[dict[str, Any]] = []
        system = "你是公司知识中枢的挂载管家，只能使用本次会话允许的工具。"
        if self.persona:
            system = f"{system}人设：{self.persona[:800]}"
        messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        for _round in range(self.max_rounds):
            message = self._complete(messages, tools)
            calls = message.get("tool_calls")
            if isinstance(calls, list) and calls:
                messages.append(
                    {
                        "role": "assistant",
                        "content": message.get("content") or "",
                        "tool_calls": calls,
                    }
                )
                for call in calls:
                    messages.append(self._tool_message(call))
                continue
            text = message.get("content")
            if isinstance(text, str) and text.strip():
                return text.strip()
            raise EngineError("模型没有返回可用的回答")
        raise EngineError("超过最大工具调用轮次")

    def _tool_message(self, call: Mapping[str, Any]) -> dict[str, Any]:
        function = call.get("function") if isinstance(call, Mapping) else None
        name = function.get("name") if isinstance(function, Mapping) else None
        call_id = call.get("id") if isinstance(call, Mapping) else None
        if not isinstance(name, str) or not name:
            raise EngineError("模型返回了非法的工具调用")
        if name not in self.allowed_tools:
            raise EngineError("模型尝试调用未授权工具")
        raw_args = function.get("arguments", "{}")
        if isinstance(raw_args, str):
            try:
                arguments = json.loads(raw_args or "{}")
            except json.JSONDecodeError as exc:
                raise EngineError("工具参数不是合法 JSON") from exc
        elif isinstance(raw_args, dict):
            arguments = raw_args
        else:
            raise EngineError("工具参数格式非法")
        if not isinstance(arguments, dict):
            raise EngineError("工具参数必须是对象")
        try:
            result = self.client.call_tool(name, arguments, self.context)
        except MCPError as exc:
            raise EngineError(_clip(str(exc), 200)) from exc
        payload = json.dumps(result, ensure_ascii=False)
        if len(payload) > 16_384:
            payload = payload[:16_384]
        return {"role": "tool", "tool_call_id": call_id or "call", "content": payload}


def build_engine(
    kind: str,
    *,
    client: MCPClient,
    context: Mapping[str, Any],
    allowed_tools: Sequence[str],
    env: Mapping[str, str],
) -> Engine:
    """Build the engine named by ``ENGINE_KIND`` (native / self)."""
    kind = (kind or "").strip().lower()
    if kind == "native":
        harness = (env.get("HARNESS_ENGINE") or "").strip()
        return NativeHarnessEngine(
            harness,
            cli=(env.get("HARNESS_CLI") or "codexhost").strip() or "codexhost",
            cwd=(env.get("HARNESS_CWD") or "").strip() or None,
            timeout=float(env.get("HARNESS_TIMEOUT_SECONDS") or 900),
            wait_ms=int(env.get("HARNESS_WAIT_MS") or 600000),
        )
    if kind == "self":
        return SelfLoopEngine(
            client,
            context,
            allowed_tools,
            persona=(env.get("AGENT_PERSONA") or "").strip(),
            max_rounds=int(env.get("AGENT_MAX_ROUNDS") or 4),
            timeout=float(env.get("AGENT_RUNTIME_TIMEOUT_SECONDS") or 60),
        )
    raise EngineError("ENGINE_KIND 必须是 native 或 self")


def main(argv: Sequence[str] | None = None) -> int:  # pragma: no cover - CLI shim
    print("请通过 bridge.py 运行；engine.py 只提供适配层。", file=sys.stderr)
    return 2


__all__ = [
    "NATIVE_HARNESSES",
    "Engine",
    "EngineError",
    "MCPClient",
    "MCPError",
    "NativeHarnessEngine",
    "SelfLoopEngine",
    "build_engine",
    "cli_argv",
    "openai_tools",
    "secure_base_url",
]
