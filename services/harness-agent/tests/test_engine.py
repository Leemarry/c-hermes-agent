"""Offline tests for the harness steward bridge.

No real hub, no real codexhost process and no real model provider is contacted:
a loopback HTTP server plays the hub MCP endpoint, a throwaway script plays the
native CLI, and a second loopback server plays an OpenAI-compatible provider.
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


def mcp_result(payload):
    return {
        "jsonrpc": "2.0",
        "id": payload.get("id"),
        "result": {
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
            "isError": False,
        },
    }


class HubHandler(BaseHTTPRequestHandler):
    resolved = RESOLVED
    error: dict | None = None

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
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            self._send({"error": {"code": -32001, "message": "unauthorized"}}, 401)
            return
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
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


class ModelHandler(BaseHTTPRequestHandler):
    """First call asks for a tool, second call answers in plain text."""

    calls: ClassVar[list] = []

    def log_message(self, *args):
        return

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        ModelHandler.calls.append(payload)
        rounds = len(ModelHandler.calls)
        auth = self.headers.get("Authorization")
        if rounds == 1:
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
            last_tool = payload["messages"][-1]
            message = {
                "role": "assistant",
                "content": f"自研引擎回答：已读取 {last_tool['content'][:40]}（鉴权 {auth}）",
            }
        raw = json.dumps({"choices": [{"message": message}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


@pytest.fixture()
def hub():
    HubHandler.resolved = dict(RESOLVED)
    HubHandler.error = None
    server, url = serve(HubHandler)
    yield url
    server.shutdown()


@pytest.fixture()
def model():
    ModelHandler.calls = []
    server, url = serve(ModelHandler)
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


def loop_engine(model_url, hub_url, *, tools=("drawer_list_accessible", "drawer_recent_digest")):
    client = MCPClient(hub_url, TOKEN)
    return SelfLoopEngine(
        client,
        CONTEXT,
        tools,
        base_url=model_url,
        api_key="sk-test",
        model="demo-model",
        max_rounds=2,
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


def test_self_loop_uses_only_resolved_tools(hub, model):
    loop = loop_engine(model, hub)
    answer = loop.ask("看看最近有什么")
    assert answer.startswith("自研引擎回答")
    sent_tools = [item["function"]["name"] for item in ModelHandler.calls[0]["tools"]]
    assert set(sent_tools) <= set(RESOLVED["allowed_tools"])
    assert ModelHandler.calls[0]["messages"][-1]["content"] == "看看最近有什么"


def test_self_loop_refuses_a_tool_the_hub_never_authorized(hub, model):
    loop = loop_engine(model, hub, tools=("drawer_recent_digest",))
    sent_tools = set()
    original = loop._complete

    def capture(messages, tools):
        sent_tools.update(item["function"]["name"] for item in tools)
        return original(messages, tools)

    loop._complete = capture
    with pytest.raises(EngineError, match="未授权工具"):
        loop.ask("q")
    assert sent_tools == {"drawer_recent_digest"}


def test_self_loop_stops_at_round_cap(hub, model):
    loop = loop_engine(model, hub, tools=("drawer_list_accessible",))

    def always_tools(messages, tools):
        return {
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

    loop._complete = always_tools
    with pytest.raises(EngineError, match="轮次"):
        loop.ask("q")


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

    HubHandler.error = {"text": "[拒绝] 该上下文没有可用抽屉"}
    with pytest.raises(MCPError) as info:
        HarnessBridge.from_env(base).resolve()
    assert TOKEN not in str(info.value)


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


def test_bridge_ask_runs_native_and_self_end_to_end(hub, model, native_cli, capsys, monkeypatch):
    for key, value in {
        "DRAWER_HUB_URL": hub,
        "DRAWER_AGENT_TOKEN": TOKEN,
        "STEWARD_CONTEXT_JSON": json.dumps(CONTEXT),
        "ENGINE_KIND": "self",
        "AGENT_MODEL_BASE_URL": model,
        "AGENT_MODEL_ID": "demo-model",
        "AGENT_MODEL_API_KEY": "sk-test",
        "AGENT_MAX_ROUNDS": "2",
    }.items():
        monkeypatch.setenv(key, value)

    assert bridge.main(["ask", "--text", "看看最近有什么"]) == 0
    assert "自研引擎回答" in capsys.readouterr().out

    monkeypatch.setenv("ENGINE_KIND", "native")
    monkeypatch.setenv("HARNESS_ENGINE", "codex")
    monkeypatch.setenv("HARNESS_CLI", native_cli)

    assert bridge.main(["probe"]) == 0
    probe = json.loads(capsys.readouterr().out)
    assert probe["engine"] == "native:codex"
    assert probe["engine_ready"] is True
    assert probe["drawers"] == 1
