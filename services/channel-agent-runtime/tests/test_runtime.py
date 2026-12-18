import hashlib
import hmac
import json
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import MagicMock, patch

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(HERE),
    str(HERE.parents[1] / "plugins" / "hermes-drawer-hub"),
]

from channels import create_channel
from runtime import RuntimeBridge, create_runtime, due, run, serve, subscribe

CONTEXT = {
    "platform": "feishu_group",
    "external_chat_id": "oc_test",
    "sender_external_id": "ou_test",
    "target_mount_id": "00000000-0000-4000-8000-000000000001",
}
SECRET = "test-webhook-secret-with-more-than-32-characters"
BASE_ENV = {
    "ENABLE_CHANNEL_RUNTIME": "true",
    "DRAWER_AGENT_TOKEN": "test-token",
    "STEWARD_CONTEXT_JSON": json.dumps(CONTEXT),
    "LOCAL_AGENT_WEBHOOK": "https://channel.internal/events",
    "CHANNEL_RUNTIME_WEBHOOK_SECRET": SECRET,
}


def test_runtime_stays_off_and_rejects_insecure_or_missing_webhook_credentials():
    with pytest.raises(RuntimeError, match="未启用"):
        create_runtime(BASE_ENV | {"ENABLE_CHANNEL_RUNTIME": "false"})
    with pytest.raises(ValueError, match="HTTPS"):
        create_runtime(
            BASE_ENV | {"LOCAL_AGENT_WEBHOOK": "http://channel.internal/events"}
        )
    with pytest.raises(ValueError, match="HTTPS"):
        create_runtime(BASE_ENV | {"CHANNEL_RUNTIME_WEBHOOK_SECRET": "short"})
    with pytest.raises(ValueError, match="凭证"):
        create_runtime(
            BASE_ENV
            | {"LOCAL_AGENT_WEBHOOK": "https://user:password@channel.internal/events"}
        )


def test_runtime_delivers_only_signed_idempotent_webhook_requests():
    bridge = RuntimeBridge(
        "http://api:8000",
        "never-log-this-token",
        "https://channel.internal/events",
        webhook_secret=SECRET,
    )
    result = {
        "event": {"event_id": "evt_demo", "event_type": "drawer.file_published"},
        "digest": {"items": [{"title": "Quarterly report"}]},
    }
    with patch("runtime.httpx.post") as send:
        send.return_value.is_success = True
        assert bridge.forward_to_webhook(result)
    body = send.call_args.kwargs["content"]
    headers = send.call_args.kwargs["headers"]
    expected = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    assert headers["X-DrawerHub-Signature"] == f"sha256={expected}"
    assert headers["Idempotency-Key"] == "evt_demo"
    assert not send.call_args.kwargs["follow_redirects"]
    assert "never-log-this-token" not in body.decode()
    assert "never-log-this-token" not in repr(bridge)


def test_disabled_and_reconnect(monkeypatch):
    monkeypatch.setenv("ENABLE_CHANNEL_RUNTIME", "false")
    with patch("runtime.create_runtime") as start:
        assert run() == 0
        start.assert_not_called()
    bridge = MagicMock()
    bridge.resolve_first.return_value = (
        CONTEXT,
        {"runtime": {"realtime_broadcast_enabled": True}},
    )
    bridge.stream.side_effect = OSError
    with patch(
        "runtime.time.sleep", side_effect=[None, None, KeyboardInterrupt]
    ) as sleep:
        with pytest.raises(KeyboardInterrupt):
            subscribe(bridge, CONTEXT)
        assert [call.args[0] for call in sleep.call_args_list] == [1, 2, 4]


DIGEST = {"items": [{"title": "受限文件名", "ocr_summary": "private-content"}]}
POLICY = {
    "binding_id": "binding",
    "realtime_broadcast_enabled": True,
    "cron_digest_expr": "0 9 * * *",
    "max_agent_hops": 2,
}
TOOL = "drawer_recent_digest"
EVENT = {"event_id": "evt", "drawer_id": "d"}


def configured():
    bridge, _ = create_runtime(BASE_ENV)
    bridge.channel = MagicMock()
    bridge.post = MagicMock(
        return_value={"claimed": True, "delivery_id": "log", "status": "claimed"}
    )
    resolved = {
        "runtime": POLICY.copy(),
        "allowed_tools": [TOOL],
        "tool_drawer_ids": {TOOL: ["d"]},
    }
    bridge.call_tool = MagicMock(
        side_effect=lambda name, args, ctx: (
            resolved if name == "steward_resolve_context" else DIGEST
        )
    )
    return bridge, resolved


def test_claim_before_digest_and_duplicate_suppression():
    bridge, _ = configured()
    assert bridge.handle_event(CONTEXT, EVENT)
    assert bridge.call_tool.call_args_list[0].args == (
        "steward_resolve_context",
        CONTEXT,
        None,
    )
    assert bridge.call_tool.call_args.args == (
        TOOL,
        {"drawer_id": "d", "since_hours": 1, "include_diff": False},
        CONTEXT,
    )
    bridge.channel.send.assert_called_once_with(DIGEST, None)
    assert bridge.post.call_args.args == ("log/report", {"status": "sent"})
    bridge.post.return_value = {"claimed": False}
    assert not bridge.handle_event(CONTEXT, EVENT)
    assert bridge.channel.send.call_count == 1
    assert "private-content" not in str(bridge.post.call_args_list)


def test_failed_delivery_is_reported_without_provider_payload():
    bridge, _ = configured()
    bridge.channel.send.side_effect = OSError("secret")
    assert not bridge.handle_event(CONTEXT, EVENT)
    assert bridge.post.call_args.args[1]["status"] == "failed"
    assert "secret" not in str(bridge.post.call_args_list)


def test_scope_hop_and_broadcaster_rejections():
    bridge, resolved = configured()
    for bad in ({"drawer_id": "other"}, {"hops": 2}, {"hops": -1}, {"hops": True}):
        assert not bridge.handle_event(CONTEXT, EVENT | bad)
    resolved["runtime"]["realtime_broadcast_enabled"] = False
    assert not bridge.handle_event(CONTEXT, EVENT)
    resolved["allowed_tools"] = []
    assert not bridge.deliver(CONTEXT, "interaction", "x")
    bridge.post.assert_not_called()


def test_cron_lock_minute_identity_and_fresh_context():
    bridge, _ = configured()
    now = datetime(2026, 12, 18, 9)
    with bridge.cron_lock:
        assert not bridge.tick(CONTEXT, now)
    bridge.call_tool.assert_not_called()
    with patch("runtime.due", return_value=True):
        assert bridge.tick(CONTEXT, now)
        assert (
            bridge.post.call_args_list[0].args[1]["dedupe_key"] == "cron:202612180900"
        )
        other = CONTEXT | {"sender_external_id": "other"}
        assert bridge.tick(other, now)
        assert bridge.call_tool.call_args.args[-1] == other


def test_feishu_mention_and_card():
    bot = create_channel(
        CONTEXT,
        {"app_id": "id", "app_secret": "s", "bot_open_id": "bot", "image_key": "pic"},
    )
    sender = Obj(sender_type="user", sender_id=Obj(open_id="user"))
    msg = Obj(
        message_type="text",
        chat_type="group",
        chat_id="oc_test",
        mentions=[],
        message_id="m",
        content=json.dumps({"text": "@_user_1 简报"}),
    )
    data = Obj(event=Obj(sender=sender, message=msg))
    deliver = MagicMock()
    bot.receive(data, deliver)
    msg.mentions = [Obj(key="@_user_1", id=Obj(open_id="bot"))]
    sender.sender_type = "app"
    bot.receive(data, deliver)
    deliver.assert_not_called()
    sender.sender_type = "user"
    bot.receive(data, deliver)
    deliver.assert_called_once_with(
        CONTEXT | {"sender_external_id": "user"}, "interaction", "m"
    )
    with patch(
        "channels.request", side_effect=[{"tenant_access_token": "t"}, {"code": 0}]
    ) as send:
        bot.send(DIGEST)
    body = send.call_args.args[1]
    assert body["receive_id"] == "oc_test" and "private-content" not in body["content"]
    assert json.loads(body["content"])["elements"][1]["img_key"] == "pic"


def test_weixin_target_and_reply_token():
    ctx = CONTEXT | {"platform": "weixin_dm"}
    bot = create_channel(ctx, {"bot_token": "private"})
    msg = {
        "message_type": 1,
        "message_id": 32,
        "from_user_id": "other",
        "context_token": "session",
        "item_list": [{"type": 1, "text_item": {"text": "简报"}}],
    }
    deliver = MagicMock()
    bot.receive(msg, deliver)
    deliver.assert_not_called()
    bot.receive(msg | {"from_user_id": "ou_test"}, deliver)
    deliver.assert_called_once_with(ctx, "interaction", "32", reply_token="session")
    with patch("channels.request") as send:
        bot.send(DIGEST, "session")
    assert send.call_args.args[1]["msg"]["to_user_id"] == "ou_test"
    assert "private" not in send.call_args.args[0]


def test_wecom_auth_and_ack():
    bot = create_channel(
        CONTEXT | {"platform": "wecom_group"}, {"bot_id": "id", "secret": "secret"}
    )
    with patch("websockets.sync.client.connect") as connect:
        ws = connect.return_value.__enter__.return_value
        ws.recv.side_effect = lambda timeout: json.dumps(
            {"headers": json.loads(ws.send.call_args.args[0])["headers"], "errcode": 0}
        )
        bot.send(DIGEST)
        frames = [json.loads(c.args[0]) for c in ws.send.call_args_list]
        assert [f["cmd"] for f in frames] == ["aibot_subscribe", "aibot_send_msg"]
        assert frames[-1]["body"]["chatid"] == "oc_test"


def test_mailbox_uses_verified_target_and_peek():
    ctx = CONTEXT | {"platform": "email", "sender_external_id": "owner@example.org"}
    opts = {
        "account": ctx["sender_external_id"],
        "password": "password",
        "smtp_host": "smtp",
        "imap_host": "imap",
        "folder": "Archive",
        "drawer_id": "d",
    }
    bot = create_channel(ctx, opts)
    with patch("channels.smtplib.SMTP_SSL") as smtp:
        bot.send(DIGEST)
        smtp.return_value.__enter__.return_value.send_message.assert_called_once()
    with patch("channels.imaplib.IMAP4_SSL") as imap:
        inbox = imap.return_value.__enter__.return_value
        inbox.select.return_value = ("OK", [])
        inbox.response.return_value = ("UIDVALIDITY", [b"100"])
        inbox.uid.side_effect = [
            ("OK", [b"7"]),
            ("OK", [(b"7", b"From: unknown@example.org\r\n\r\nnotes")]),
        ]
        deliver = MagicMock(return_value=False)
        bot.poll(deliver)
        assert inbox.uid.call_count == 2
        assert deliver.call_args.args[:2] == (ctx, "ingest")
        assert deliver.call_args.kwargs == {"drawer": "d", "content": "notes"}


def test_missing_policy():
    bridge, resolved = configured()
    del resolved["runtime"]
    with pytest.raises(PermissionError):
        serve(bridge, CONTEXT)
    bridge.channel.listen.assert_not_called()


def test_sse_webhook_excludes_private_fields():
    bridge, _ = configured()
    bridge.channel = None
    with (
        patch("event_bridge.urllib.request.urlopen") as stream,
        patch("runtime.httpx.post") as send,
    ):
        stream.return_value.__enter__.return_value = [
            "event: drawer_event",
            "data: " + json.dumps(EVENT),
            "",
        ]
        bridge.stream(CONTEXT)
    assert bridge.post.call_args_list[0].args[0] == "claim"
    assert bridge.post.call_args.args == ("log/report", {"status": "sent"})
    data = json.loads(send.call_args.kwargs["content"])
    assert data["digest"]["items"] == [{"title": "受限文件名"}]


@pytest.mark.parametrize("failed", [True, False])
def test_archive_only_once(failed):
    bridge, resolved = configured()
    upload = "file_upload_text_or_base64"
    resolved["allowed_tools"] = [upload]
    resolved["tool_drawer_ids"] = {upload: ["d"]}

    def call(name, args, ctx):
        if name == upload and failed:
            raise RuntimeError("private mail")
        return resolved

    bridge.call_tool.side_effect = call
    assert bridge.deliver(CONTEXT, "ingest", "uid", drawer="d", content="mail") == (
        not failed
    )
    assert bridge.post.call_args.args[1]["status"] == ("failed" if failed else "sent")
    bridge.post.return_value = {"claimed": False}
    assert not bridge.deliver(CONTEXT, "ingest", "uid", drawer="d", content="mail")
    assert sum(c.args[0] == upload for c in bridge.call_tool.call_args_list) == 1
    bridge.channel.send.assert_not_called()


def test_cron_five_fields():
    now = datetime(2026, 12, 18, 9)
    assert due("0 9 * * *", now)
    assert not due("1 9 * * *", now)
    assert not due("0 9 * * * *", now)
