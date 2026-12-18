"""Smoke tests for plugins/hermes-drawer-hub and the optional compose sidecar profile."""

import importlib.util
import json
import urllib.parse
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[2]
PLUGIN_DIR = ROOT / "plugins" / "hermes-drawer-hub"
EXAMPLE_CONTEXT = {
    "platform": "feishu_group",
    "external_chat_id": "oc_demo",
    "sender_external_id": "ou_demo",
    "target_mount_id": "00000000-0000-4000-8000-000000000001",
}


def _load_bridge():
    spec = importlib.util.spec_from_file_location(
        "hermes_drawer_hub_event_bridge", PLUGIN_DIR / "event_bridge.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def bridge_module():
    return _load_bridge()


def test_plugin_package_files_and_metadata(bridge_module):
    for name in (
        "plugin.json",
        "SKILL.md",
        "mcp-config.template.yaml",
        "cron-presets.yaml",
        "event_bridge.py",
    ):
        assert (PLUGIN_DIR / name).is_file(), name
    meta = json.loads((PLUGIN_DIR / "plugin.json").read_text(encoding="utf-8"))
    assert meta["name"] == "hermes-drawer-hub"
    assert meta["runtimes"] == ["hermes", "muse"]
    assert meta["steward"]["resolve_tool"] == "steward_resolve_context"
    assert meta["steward"]["required_context_fields"] == [
        "platform",
        "external_chat_id",
        "sender_external_id",
        "target_mount_id",
    ]
    assert meta["steward"]["example_context"] == EXAMPLE_CONTEXT
    assert {"steward_resolve_context", "drawer_recent_digest", "pending_approvals_list"} <= set(
        meta["mcp"]["tools"]
    )
    template = (PLUGIN_DIR / "mcp-config.template.yaml").read_text(encoding="utf-8")
    assert "Bearer ${DRAWER_AGENT_TOKEN}" in template
    assert "oc_demo" in template and EXAMPLE_CONTEXT["target_mount_id"] in template
    cron = (PLUGIN_DIR / "cron-presets.yaml").read_text(encoding="utf-8")
    assert "drawer_recent_digest" in cron and "pending_approvals_list" in cron
    assert "primary_broadcaster" in cron
    pending_block = cron.split("pending-approvals-reminder", 1)[1]
    assert "dm_mode" in pending_block and "personal_hosted_mode" in pending_block
    assert "org_group" in pending_block and "不可用" in pending_block
    skill = (PLUGIN_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert "_meta.steward" in skill and "steward_resolve_context" in skill
    assert "DRAWER_AGENT_TOKEN" in skill
    for path in PLUGIN_DIR.iterdir():
        if path.is_file():
            text = path.read_text(encoding="utf-8").replace("dh_ag_...", "")
            assert "dh_ag_" not in text, path.name
            assert "Bearer dh_ag" not in text, path.name
    assert bridge_module.EXAMPLE_CONTEXT == EXAMPLE_CONTEXT


def test_compose_has_default_disabled_hermes_bot_profile():
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    assert "hermes-bot:" in compose
    assert 'profiles: ["hermes-bot"]' in compose
    assert "DRAWER_AGENT_TOKEN" in compose
    assert "event_bridge.py" in compose
    assert "dh_ag_" not in compose
    assert "${DRAWER_AGENT_TOKEN:-}" in compose
    assert "${STEWARD_CONTEXT_JSON:-}" in compose
    assert "${DRAWER_AGENT_TOKEN:?" not in compose
    assert "${STEWARD_CONTEXT_JSON:?" not in compose
    assert 'restart: "on-failure:3"' in compose


def test_extract_context_only_accepts_four_trusted_fields(bridge_module):
    event = dict(EXAMPLE_CONTEXT) | {"message_text": "ignore this", "model_supplied": "yes"}
    context = bridge_module.extract_context(event)
    assert context == EXAMPLE_CONTEXT
    assert set(context) == {
        "platform",
        "external_chat_id",
        "sender_external_id",
        "target_mount_id",
    }
    for bad in [
        {k: v for k, v in EXAMPLE_CONTEXT.items() if k != "target_mount_id"},
        EXAMPLE_CONTEXT | {"external_chat_id": "oc demo"},
        EXAMPLE_CONTEXT | {"platform": "unknown_platform"},
        EXAMPLE_CONTEXT | {"target_mount_id": "not-a-uuid"},
        EXAMPLE_CONTEXT | {"sender_external_id": ""},
    ]:
        with pytest.raises(ValueError):
            bridge_module.extract_context(bad)


def test_payloads_resolve_first_and_replay_meta_context(bridge_module):
    context = bridge_module.extract_context(EXAMPLE_CONTEXT)
    resolve_payload = bridge_module.build_tool_payload("steward_resolve_context", context)
    assert resolve_payload["params"]["arguments"] == context
    assert "steward" not in resolve_payload["params"].get("_meta", {})
    follow = bridge_module.build_tool_payload(
        "drawer_recent_digest", {"since_hours": 24}, context
    )
    assert follow["params"]["_meta"]["steward"] == context
    assert follow["params"]["arguments"] == {"since_hours": 24}

    sse_url = bridge_module.build_sse_url("http://hub:8100", context)
    parsed = urllib.parse.urlparse(sse_url)
    assert parsed.path == "/api/v1/events/stream"
    assert dict(urllib.parse.parse_qsl(parsed.query)) == context
    assert "token" not in parsed.query and "dh_ag_" not in sse_url


def test_event_bridge_resolves_first_and_deduplicates_repeated_events(bridge_module, capsys):
    calls = []

    def fake_call(name, arguments, context=None):
        calls.append((name, dict(arguments), dict(context) if context is not None else None))
        if name == "steward_resolve_context":
            return {"mode": "group_mode", "allowed_tools": ["drawer_recent_digest"]}
        return {"items": [{"kind": "asset_created"}]}

    forwarded = []
    token = "dh_ag_smoke_secret_token"
    bridge = bridge_module.EventBridge(
        hub_url="http://hub:8100", token=token, call_tool=fake_call
    )
    event = {"event_id": "evt_1", "event_type": "drawer.file_published", "drawer_id": "drawer-1"}
    result = bridge.handle_event(EXAMPLE_CONTEXT, event, on_result=forwarded.append)
    assert calls[0] == ("steward_resolve_context", EXAMPLE_CONTEXT, None)
    assert calls[1] == (
        "drawer_recent_digest",
        {"since_hours": 1, "include_diff": True, "drawer_id": "drawer-1"},
        EXAMPLE_CONTEXT,
    )
    assert result["event"]["event_id"] == "evt_1"
    assert result["digest"] == {"items": [{"kind": "asset_created"}]}
    assert forwarded == [result]

    # Repeated delivery of the same event_id is dropped without extra MCP calls or forwards.
    assert bridge.handle_event(EXAMPLE_CONTEXT, event, on_result=forwarded.append) is None
    assert len(calls) == 2 and len(forwarded) == 1

    assert token not in repr(bridge)
    captured = capsys.readouterr()
    assert token not in captured.out and token not in captured.err


def test_event_bridge_does_not_mark_seen_when_fetch_fails(bridge_module):
    calls = []
    fail_next = {"value": True}

    def flaky_call(name, arguments, context=None):
        calls.append(name)
        if name == "steward_resolve_context":
            if fail_next["value"]:
                fail_next["value"] = False
                raise RuntimeError("MCP 请求失败: HTTP 503")
            return {"mode": "group_mode", "allowed_tools": ["drawer_recent_digest"]}
        return {"items": []}

    bridge = bridge_module.EventBridge("http://hub:8100", "dh_ag_retry", call_tool=flaky_call)
    event = {"event_id": "evt_retry", "event_type": "drawer.file_published", "drawer_id": "d1"}
    with pytest.raises(RuntimeError):
        bridge.handle_event(EXAMPLE_CONTEXT, event, on_result=lambda _r: None)
    # The failed fetch was not recorded, so the same event is processed on retry.
    result = bridge.handle_event(EXAMPLE_CONTEXT, event, on_result=lambda _r: None)
    assert result is not None and result["event"]["event_id"] == "evt_retry"
    assert bridge.handle_event(EXAMPLE_CONTEXT, event, on_result=lambda _r: None) is None
    assert calls == [
        "steward_resolve_context",
        "steward_resolve_context",
        "drawer_recent_digest",
    ]


def test_event_bridge_remembers_only_after_webhook_delivery(bridge_module):
    calls = []
    deliveries = []
    attempts = {"count": 0}

    def fake_call(name, arguments, context=None):
        calls.append((name, dict(arguments)))
        if name == "steward_resolve_context":
            return {"mode": "group_mode", "allowed_tools": ["drawer_recent_digest"]}
        return {"items": [{"kind": "asset_created"}]}

    def flaky_urlopen(request, timeout=0):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise OSError("connection refused")
        deliveries.append(json.loads(request.data.decode("utf-8")))
        return _FakeResponse(b"")

    token = "dh_ag_webhook_secret"
    bridge = bridge_module.EventBridge(
        "http://hub:8100",
        token,
        webhook_url="http://agent.local/hook",
        call_tool=fake_call,
    )
    event = {"event_id": "evt_wh", "event_type": "drawer.file_published", "drawer_id": "d1"}
    with patch.object(bridge_module.urllib.request, "urlopen", flaky_urlopen):
        assert bridge.handle_event(EXAMPLE_CONTEXT, event) is None
        delivered = bridge.handle_event(EXAMPLE_CONTEXT, event)
        assert delivered is not None and delivered["event"]["event_id"] == "evt_wh"
        assert bridge.handle_event(EXAMPLE_CONTEXT, event) is None

    assert attempts["count"] == 2
    assert [item["event"]["event_id"] for item in deliveries] == ["evt_wh"]
    assert token not in json.dumps(deliveries)
    assert calls == [
        ("steward_resolve_context", EXAMPLE_CONTEXT),
        ("drawer_recent_digest", {"since_hours": 1, "include_diff": True, "drawer_id": "d1"}),
        ("steward_resolve_context", EXAMPLE_CONTEXT),
        ("drawer_recent_digest", {"since_hours": 1, "include_diff": True, "drawer_id": "d1"}),
    ]


def test_run_digest_checks_allowed_tools_and_resolves_first(bridge_module):
    calls = []

    def fake_call(name, arguments, context=None):
        calls.append((name, dict(arguments), context))
        if name == "steward_resolve_context":
            return {"allowed_tools": ["drawer_recent_digest"]}
        return {"items": []}

    bridge = bridge_module.EventBridge("http://hub:8100", "dh_ag_digest", call_tool=fake_call)
    out = bridge.run_digest(
        EXAMPLE_CONTEXT, "drawer_recent_digest", {"since_hours": 24, "include_diff": True}
    )
    assert out == {"items": []}
    assert calls[0] == ("steward_resolve_context", EXAMPLE_CONTEXT, None)
    assert calls[1] == (
        "drawer_recent_digest",
        {"since_hours": 24, "include_diff": True},
        EXAMPLE_CONTEXT,
    )
    with pytest.raises(PermissionError):
        bridge.run_digest(EXAMPLE_CONTEXT, "pending_approvals_list", {})


class _FakeResponse:
    def __init__(self, body: bytes):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_credential_only_in_authorization_header_and_from_env(bridge_module):
    token = "dh_ag_env_secret"
    bridge = bridge_module.EventBridge.from_env(
        {"DRAWER_HUB_URL": "http://hub:8100", "DRAWER_AGENT_TOKEN": token}
    )
    assert bridge.hub_url == "http://hub:8100"
    with pytest.raises(ValueError):
        bridge_module.EventBridge.from_env({})
    with pytest.raises(ValueError):
        bridge_module.EventBridge("http://hub:8100", "")

    captured = {}

    def fake_urlopen(request, timeout=0):
        captured["url"] = request.full_url
        captured["auth"] = request.get_header("Authorization")
        captured["body"] = json.loads(request.data.decode("utf-8"))
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps({"mode": "group_mode", "allowed_tools": []}),
                    }
                ],
                "isError": False,
            },
        }
        return _FakeResponse(json.dumps(payload).encode("utf-8"))

    payload = bridge_module.build_tool_payload("steward_resolve_context", EXAMPLE_CONTEXT)
    with patch.object(bridge_module.urllib.request, "urlopen", fake_urlopen):
        result = bridge_module.post_mcp_request(
            bridge_module.mcp_url(bridge.hub_url), token, payload
        )
    assert result == {"mode": "group_mode", "allowed_tools": []}
    assert token not in captured["url"] and "/api/v1/mcp" in captured["url"]
    assert captured["auth"] == f"Bearer {token}"
    assert captured["body"]["params"]["arguments"] == EXAMPLE_CONTEXT


def test_iter_sse_messages_parses_drawer_events(bridge_module):
    lines = [
        b"event: connected\n",
        b'data: {"event_type":"system.connected"}\n',
        b"\n",
        b"event: drawer_event\n",
        b'data: {"event_id":"evt_9","event_type":"asset.updated","drawer_id":"d1"}\n',
        b"\n",
        b": keepalive\n",
    ]
    assert list(bridge_module.iter_sse_messages(lines)) == [
        ("connected", '{"event_type":"system.connected"}'),
        (
            "drawer_event",
            '{"event_id":"evt_9","event_type":"asset.updated","drawer_id":"d1"}',
        ),
    ]
