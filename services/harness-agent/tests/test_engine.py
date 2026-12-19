"""Offline tests for the harness steward bridge.

No real hub, no real codexhost process and no real model provider is contacted:
a loopback HTTP server plays the hub MCP and runtime-chat endpoints, and a
throwaway script plays the native CLI.
"""

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE)]

import bridge
import engine as engine_module
from bridge import HarnessBridge, load_context
from engine import (
    EngineError,
    MCPClient,
    MCPError,
    NativeHarnessEngine,
    SelfLoopEngine,
    secure_base_url,
)

CONTEXT = {
    "platform": "feishu_group",
    "external_chat_id": "oc_test",
    "sender_external_id": "ou_test",
    "target_mount_id": "00000000-0000-4000-8000-000000000001",
}
TOKEN = "test-token-never-printed"
RESOLVED = {
    "mode": "group_mode",
    "drawer_ids": ["00000000-0000-4000-8000-0000000000aa"],
    "allowed_tools": ["drawer_list_accessible", "drawer_recent_digest"],
    "tool_drawer_ids": {"drawer_list_accessible": ["00000000-0000-4000-8000-0000000000aa"]},
    "allowed_extension_slots": [],
}
TOOLS = [
    {
        "name": "drawer_list_accessible",
        "description": "列出可访问抽屉",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "drawer_recent_digest",
        "description": "近期变更简报",
        "inputSchema": {"type": "object", "properties": {"since_hours": {"type": "integer"}}},
    },
]


class HubHandler(BaseHTTPRequestHandler):
    resolved = RESOLVED
    error: dict | None = None
    runtime_calls: ClassVar[list] = []
    mcp_calls: ClassVar[list] = []
    runtime_script = None
    runtime_status = 200

    def log_message(self, *args):  # silence test output
        return

    def _send(self, body, status=200):
        raw = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        path = self.path.split("?", 1)[0]
        if path == "/api/v1/stewards/runtime/chat":
            self._handle_runtime(payload)
            return
        if path != "/api/v1/mcp":
            self._send({"detail": "not found"}, 404)
            return
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            self._send({"error": {"code": -32001, "message": "unauthorized"}}, 401)
            return
        method = payload.get("method")
        if method == "initialize":
            self._send(
                {
                    "jsonrpc": "2.0",
                    "id": payload.get("id"),
                    "result": {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}}},
                }
            )
            return
        if method == "tools/list":
            meta = (payload.get("params") or {}).get("_meta") or {}
            names = self.resolved.get("allowed_tools") if "steward" in meta else []
            tools = [{**tool, "name": tool["name"]} for tool in TOOLS if tool["name"] in names]
            self._send({"jsonrpc": "2.0", "id": payload.get("id"), "result": {"tools": tools}})
            return
        params = payload.get("params") or {}
        HubHandler.mcp_calls.append({"method": method, "params": params})
        name = params.get("name")
        if self.error is not None and name == "steward_resolve_context":
            self._send(
                {
                    "jsonrpc": "2.0",
                    "id": payload.get("id"),
                    "result": {
                        "content": [{"type": "text", "text": self.error["text"]}],
                        "isError": True,
                    },
                }
            )
            return
        if name == "steward_resolve_context":
            self._send(
                {
                    "jsonrpc": "2.0",
                    "id": payload.get("id"),
                    "result": {
                        "content": [
                            {"type": "text", "text": json.dumps(self.resolved, ensure_ascii=False)}
                        ],
                        "isError": False,
                    },
                }
            )
            return
        if name in (self.resolved.get("allowed_tools") or []):
            self._send(
                {
                    "jsonrpc": "2.0",
                    "id": payload.get("id"),
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    {"tool": name, "args": params.get("arguments")},
                                    ensure_ascii=False,
                                ),
                            }
                        ],
                        "isError": False,
                    },
                }
            )
            return
        self._send(
            {
                "jsonrpc": "2.0",
                "id": payload.get("id"),
                "result": {"content": [{"type": "text", "text": "未授权工具"}], "isError": True},
            }
        )

    def _handle_runtime(self, payload):
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            self._send({"detail": "unauthorized"}, 401)
            return
        HubHandler.runtime_calls.append(
            {
                "path": self.path,
                "headers": dict(self.headers),
                "body": payload,
            }
        )
        if HubHandler.runtime_status != 200:
            self._send({"detail": "runtime-status"}, HubHandler.runtime_status)
            return
        index = len(HubHandler.runtime_calls) - 1
        script = HubHandler.runtime_script
        if callable(script):
            message = script(payload, index)
        elif isinstance(script, list) and script:
            message = script[min(index, len(script) - 1)]
        elif index == 0:
            message = {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call-1",
                        "type": "function",
                        "function": {"name": "drawer_list_accessible", "arguments": "{}"},
                    }
                ],
            }
        else:
            messages = payload.get("messages") or []
            last_tool = messages[-1] if messages else {}
            content = str(last_tool.get("content") or "")
            message = {"role": "assistant", "content": f"自研引擎回答：已读取 {content[:40]}"}
        self._send({"choices": [{"message": message}]})


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


@pytest.fixture()
def hub():
    HubHandler.resolved = dict(RESOLVED)
    HubHandler.error = None
    HubHandler.runtime_calls = []
    HubHandler.mcp_calls = []
    HubHandler.runtime_script = None
    HubHandler.runtime_status = 200
    server, url = serve(HubHandler)
    yield url
    server.shutdown()


def fake_cli(tmp_path: Path) -> str:
    script = tmp_path / "fake_codexhost.py"
    script.write_text(
        "\n".join(
            [
                "import json, sys",
                f"SHIM={str(script)!r}",
                "args = sys.argv[1:]",
                "if args[:2] == ['harness', 'list']:",
                "    print(json.dumps({'harnesses': ['codex', 'doubao', 'hermes']}))",
                "elif args[:2] == ['delegate', 'start']:",
                "    print(json.dumps({'threadId': 'thread-1', 'cwd': args[-1]}))",
                "elif args[:2] == ['thread', 'wait']:",
                "    print(json.dumps({'timedOut': False, 'turns': [{'messages': [",
                "        {'role': 'agent', 'text': '原生 Harness 回答：' + SHIM[:0]},",
                "    ]}]}))",
                "else:",
                "    print(json.dumps({'error': {'code': 'BAD_ARGS'}}), file=sys.stderr)",
                "    sys.exit(3)",
            ]
        ),
        encoding="utf-8",
    )
    return f"{sys.executable} {script}"


@pytest.fixture()
def native_cli(tmp_path):
    return fake_cli(tmp_path)


def loop_engine(
    hub_url,
    *,
    tools=("drawer_list_accessible", "drawer_recent_digest"),
    context=None,
    max_rounds=2,
):
    client = MCPClient(hub_url, TOKEN)
    return SelfLoopEngine(
        client,
        context or CONTEXT,
        tools,
        max_rounds=max_rounds,
    )


def test_context_requires_exactly_the_four_trusted_fields():
    raw = json.dumps(CONTEXT)
    assert load_context(raw) == CONTEXT
    with pytest.raises(EngineError, match="STEWARD_CONTEXT_JSON"):
        load_context(None)
    with pytest.raises(EngineError, match="target_mount_id"):
        load_context(json.dumps({**CONTEXT, "target_mount_id": "not-a-uuid"}))
    with pytest.raises(EngineError, match="external_chat_id"):
        load_context(json.dumps({**CONTEXT, "external_chat_id": "bad chat"}))


def test_secure_base_url_rejects_insecure_or_credentialed_endpoints():
    assert secure_base_url("https://model.internal/v1") == "https://model.internal/v1"
    assert secure_base_url("http://127.0.0.1:9000/v1") == "http://127.0.0.1:9000/v1"
    for value in ("http://model.internal/v1", "https://user:pw@model.internal", "https://m/v1?k=1"):
        with pytest.raises(EngineError):
            secure_base_url(value)


def test_native_engine_only_accepts_known_harnesses():
    for harness in ("codex", "doubao", "workbuddy-cn"):
        assert NativeHarnessEngine(harness).harness == harness
    for bad in ("../codex", "codex; rm", "unknown-engine", "CODEX"):
        with pytest.raises(EngineError):
            NativeHarnessEngine(bad)


def test_native_engine_runs_delegate_and_reads_final_reply(native_cli):
    calls = []

    def run(argv, timeout):
        calls.append(list(argv))

        class Done:
            returncode = 0
            stdout = json.dumps(
                {"threadId": "thread-1"}
                if "delegate" in argv
                else {"timedOut": False, "turns": [{"messages": [{"role": "agent", "text": "完成"}]}]}
            )

        return Done()

    engine_obj = NativeHarnessEngine("codex", cli=native_cli, run=run)
    assert engine_obj.available() is False  # harness list parsed through the same runner
    calls.clear()
    assert engine_obj.ask("总结本群上新") == "完成"
    assert calls[0][1].endswith("fake_codexhost.py")
    assert calls[0][2:6] == ["delegate", "start", "--harness", "codex"]
    assert calls[0][-2:] == ["--watch", "false"]
    assert calls[1][2:4] == ["thread", "wait"] and calls[1][4] == "thread-1"


def test_native_engine_reports_timeout_without_leaking_stderr(tmp_path):
    def run(argv, timeout):
        raise __import__("subprocess").TimeoutExpired(argv, timeout)

    with pytest.raises(EngineError, match="超时") as info:
        NativeHarnessEngine("codex", cli="codexhost", run=run).ask("q")
    assert TOKEN not in str(info.value)


def test_self_loop_uses_hub_runtime_and_only_resolved_tools(hub):
    loop = loop_engine(hub)
    answer = loop.ask("看看最近有什么")
    assert answer.startswith("自研引擎回答")
    calls = HubHandler.runtime_calls
    assert len(calls) == 2
    for call in calls:
        assert call["path"] == "/api/v1/stewards/runtime/chat"
        assert call["headers"].get("Authorization") == f"Bearer {TOKEN}"
        body = call["body"]
        assert set(body) == {"context", "messages", "tools"}
        assert body["context"] == CONTEXT
        serialized = json.dumps(body, ensure_ascii=False)
        assert TOKEN not in serialized
        for forbidden in ("model", "base_url", "api_key", "tool_choice"):
            assert forbidden not in serialized
    first_body = calls[0]["body"]
    sent_tools = {item["function"]["name"] for item in first_body["tools"]}
    assert sent_tools <= set(RESOLVED["allowed_tools"])
    assert first_body["messages"][-1] == {"role": "user", "content": "看看最近有什么"}
    second_messages = calls[1]["body"]["messages"]
    assert second_messages[-2]["role"] == "assistant"
    assert second_messages[-2]["tool_calls"][0]["id"] == "call-1"
    assert second_messages[-1]["role"] == "tool"
    assert second_messages[-1]["tool_call_id"] == "call-1"
    assert "drawer_list_accessible" in second_messages[-1]["content"]
    tool_calls = [
        call
        for call in HubHandler.mcp_calls
        if call["method"] == "tools/call"
        and call["params"].get("name") == "drawer_list_accessible"
    ]
    assert len(tool_calls) == 1
    assert TOKEN not in answer


def test_self_engine_filters_context_fields_and_requires_valid_context(hub):
    loop = loop_engine(
        hub,
        context={**CONTEXT, "user_id": "forged-user", "drawer_id": "forged-drawer"},
    )
    loop.ask("q")
    assert HubHandler.runtime_calls[0]["body"]["context"] == CONTEXT
    with pytest.raises(EngineError, match="运行时上下文"):
        loop_engine(hub, context={**CONTEXT, "platform": ""})
    with pytest.raises(EngineError, match="运行时上下文"):
        loop_engine(hub, context={k: v for k, v in CONTEXT.items() if k != "platform"})


def test_self_loop_refuses_a_tool_the_hub_never_authorized(hub):
    HubHandler.runtime_script = [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "call-x",
                    "type": "function",
                    "function": {"name": "drawer_recent_digest", "arguments": "{}"},
                }
            ],
        }
    ]
    loop = loop_engine(hub, tools=("drawer_list_accessible",))
    with pytest.raises(EngineError, match="未授权工具"):
        loop.ask("q")
    sent_tools = {
        item["function"]["name"]
        for item in HubHandler.runtime_calls[0]["body"]["tools"]
    }
    assert sent_tools == {"drawer_list_accessible"}
    executed = [
        call
        for call in HubHandler.mcp_calls
        if call["method"] == "tools/call"
        and call["params"].get("name") == "drawer_recent_digest"
    ]
    assert executed == []


def test_self_loop_stops_at_round_cap(hub):
    HubHandler.runtime_script = [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "call-x",
                    "type": "function",
                    "function": {"name": "drawer_list_accessible", "arguments": "{}"},
                }
            ],
        }
    ]
    loop = loop_engine(hub, tools=("drawer_list_accessible",), max_rounds=2)
    with pytest.raises(EngineError, match="轮次"):
        loop.ask("q")
    assert len(HubHandler.runtime_calls) == 2


def test_self_runtime_errors_are_sanitized_and_do_not_leak_token(hub):
    loop = loop_engine(hub)
    for status, message in (
        (401, "认证失败"),
        (403, "拒绝"),
        (422, "格式"),
        (503, "暂无可用模型"),
        (502, "HTTP 502"),
    ):
        HubHandler.runtime_status = status
        with pytest.raises(EngineError, match=message) as exc:
            loop.ask("q")
        assert TOKEN not in str(exc.value)
        assert "runtime-status" not in str(exc.value)


def test_self_runtime_timeout_is_sanitized(hub):
    client = MCPClient(hub, TOKEN)

    def timeout_post(*args, **kwargs):
        raise engine_module.httpx.ReadTimeout("timeout-secret")

    loop = SelfLoopEngine(
        client,
        CONTEXT,
        ("drawer_list_accessible",),
        post=timeout_post,
    )
    with pytest.raises(EngineError, match="超时") as exc:
        loop.ask("q")
    assert TOKEN not in str(exc.value)
    assert "timeout-secret" not in str(exc.value)


def test_bridge_probe_is_fail_closed(hub, native_cli, monkeypatch):
    base = {
        "DRAWER_HUB_URL": hub,
        "DRAWER_AGENT_TOKEN": TOKEN,
        "STEWARD_CONTEXT_JSON": json.dumps(CONTEXT),
        "ENGINE_KIND": "native",
        "HARNESS_ENGINE": "codex",
        "HARNESS_CLI": native_cli,
    }
    bridge_obj = HarnessBridge.from_env(base)
    info = bridge_obj.probe()
    assert info["mode"] == "group_mode"
    assert info["allowed_tools"] == RESOLVED["allowed_tools"]
    assert info["engine"] == "native:codex"
    assert HubHandler.runtime_calls == []

    HubHandler.error = {"text": "[拒绝] 该上下文没有可用抽屉"}
    with pytest.raises(MCPError) as info:
        HarnessBridge.from_env(base).resolve()
    assert TOKEN not in str(info.value)


def test_self_bridge_probe_uses_hub_without_model_env(hub):
    info = HarnessBridge.from_env(
        {
            "DRAWER_HUB_URL": hub,
            "DRAWER_AGENT_TOKEN": TOKEN,
            "STEWARD_CONTEXT_JSON": json.dumps(CONTEXT),
            "ENGINE_KIND": "self",
        }
    ).probe()
    assert info["engine"] == "self:hub"
    assert info["engine_ready"] is True
    assert info["drawers"] == 1
    assert HubHandler.runtime_calls == []


def test_bridge_rejects_context_without_drawers(hub):
    HubHandler.resolved = {**RESOLVED, "drawer_ids": []}
    with pytest.raises(EngineError, match="抽屉"):
        HarnessBridge.from_env(
            {
                "DRAWER_HUB_URL": hub,
                "DRAWER_AGENT_TOKEN": TOKEN,
                "STEWARD_CONTEXT_JSON": json.dumps(CONTEXT),
                "ENGINE_KIND": "self",
            }
        ).resolve()


def test_bridge_ask_runs_native_and_self_end_to_end(hub, native_cli, capsys, monkeypatch):
    for key, value in {
        "DRAWER_HUB_URL": hub,
        "DRAWER_AGENT_TOKEN": TOKEN,
        "STEWARD_CONTEXT_JSON": json.dumps(CONTEXT),
        "ENGINE_KIND": "self",
        "AGENT_MAX_ROUNDS": "2",
        "AGENT_MODEL_BASE_URL": "http://127.0.0.1:1/v1",
        "AGENT_MODEL_ID": "legacy-ignored",
        "AGENT_MODEL_API_KEY": "sk-legacy-ignored",
    }.items():
        monkeypatch.setenv(key, value)

    assert bridge.main(["ask", "--text", "看看最近有什么"]) == 0
    output = capsys.readouterr().out
    assert "自研引擎回答" in output
    assert len(HubHandler.runtime_calls) == 2
    serialized = json.dumps(HubHandler.runtime_calls, ensure_ascii=False)
    assert "legacy-ignored" not in serialized
    assert "sk-legacy-ignored" not in serialized

    monkeypatch.setenv("ENGINE_KIND", "native")
    monkeypatch.setenv("HARNESS_ENGINE", "codex")
    monkeypatch.setenv("HARNESS_CLI", native_cli)

    assert bridge.main(["probe"]) == 0
    probe = json.loads(capsys.readouterr().out)
    assert probe["engine"] == "native:codex"
    assert probe["engine_ready"] is True
    assert probe["drawers"] == 1
    assert len(HubHandler.runtime_calls) == 2
