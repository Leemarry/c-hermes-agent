"""Offline platform fixtures. Uses the installed Hermes adapter and real QR renderer."""

import hashlib
import json
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import feishu_service as fs
import httpx


class FeishuTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.file = Path(temp.name) / "bot.enc"
        self.headers = {
            "Authorization": "Bearer " + "k" * 40,
            "X-Mount-ID": str(uuid.uuid4()),
            "X-Token-Hash": hashlib.sha256(b"fixture").hexdigest(),
        }
        env = patch.dict(os.environ, HERMES_FEISHU_KEY="k" * 40, DRAWER_AGENT_TOKEN="fixture")
        env.start()
        self.addCleanup(env.stop)
        self.client = self.make_client()
        probe = patch.object(
            fs.hermes,
            "_probe_bot_http",
            return_value={
                "bot_name": "Bot",
                "bot_open_id": "ou_bot",
            },
        )
        self.probe = probe.start()
        self.addCleanup(probe.stop)
        for method in ("connect", "disconnect"):
            mock = patch.object(fs.GroupBot, method, new=AsyncMock(return_value=True))
            mock.start()
            self.addCleanup(mock.stop)

    def make_client(self):
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=fs.create_app(self.file)), base_url="http://test"
        )
        self.addAsyncCleanup(client.aclose)
        return client

    async def post(self, action, status=200, **data):
        response = await self.client.post(
            "/manage", headers=self.headers, json={"action": action, **data}
        )
        self.assertEqual(response.status_code, status, response.text)
        self.assertNotIn("hidden", response.text)
        return response.json()

    async def test_manual_confirm_reload_and_unlink(self):
        creds = {"app_id": "cli_1", "app_secret": "hidden"}
        ready = await self.post("verify", **creds)
        self.assertFalse(self.file.exists())
        self.assertEqual(ready["state"], "ready")
        await self.post("confirm", 410, session_id=str(uuid.uuid4()))
        linked = await self.post("confirm", session_id=ready["session_id"])
        self.assertEqual(linked["state"], "linked")
        self.assertNotIn(b"hidden", self.file.read_bytes())
        self.client = self.make_client()
        self.assertEqual((await self.post("status"))["bot_name"], "Bot")
        await self.post("verify", 409, **creds)
        await self.post("unlink")
        self.assertFalse(self.file.exists())
        self.probe.return_value = None
        await self.post("verify", 422, **creds)

    async def test_qr_cancel_expiry_and_poll(self):
        begin = {
            "device_code": "hidden",
            "qr_url": "https://accounts.feishu.cn/verify?code=test",
            "interval": 3,
            "expire_in": 300,
        }
        with (
            patch.object(fs.hermes, "_init_registration"),
            patch.object(fs.hermes, "_begin_registration", return_value=begin),
            patch.object(
                fs.hermes,
                "_post_registration",
                return_value={"client_id": "cli_1", "client_secret": "hidden"},
            ),
        ):
            qr = await self.post("scan")
            self.assertTrue(qr["qr_png"].startswith("iVBOR"))
            await self.post("cancel", session_id=qr["session_id"])
            await self.post("poll", 410, session_id=qr["session_id"])
            qr = await self.post("scan")
            with patch.object(fs, "monotonic", return_value=fs.monotonic() + 400):
                await self.post("poll", 410, session_id=qr["session_id"])
            qr = await self.post("scan")
            with patch.object(fs, "monotonic", return_value=fs.monotonic() + 6):
                ready = await self.post("poll", session_id=qr["session_id"])
            self.assertEqual(ready["state"], "ready")
            self.assertFalse(self.file.exists())
            await self.post("confirm", session_id=qr["session_id"])

    async def test_service_auth_and_token_match(self):
        self.headers["X-Token-Hash"] = "x"
        await self.post("status", 403)
        self.headers["Authorization"] = "Bearer bad"
        await self.post("status", 401)

    async def test_human_mention_only(self):
        bot = fs.GroupBot(
            {
                "app_id": "cli_1",
                "app_secret": "hidden",
                "bot_open_id": "ou_bot",
                "mount_id": self.headers["X-Mount-ID"],
            }
        )
        bot.send = AsyncMock()
        mention = NS(id=NS(open_id="ou_bot"), key="@_user_1")
        message = NS(
            chat_type="group",
            chat_id="oc_group",
            message_id="om_1",
            message_type="text",
            mentions=[mention],
            content=json.dumps({"text": "@_user_1 oc_fake"}),
        )
        sender = NS(sender_type="user", sender_id=NS(open_id="ou_user"))
        data = NS(event=NS(message=message, sender=sender))
        with patch.object(
            fs.EventBridge,
            "call_authorized",
            return_value={"hits": [{"title": "t", "excerpt": "ok"}]},
        ) as tool:
            for key, value in [("chat_type", "p2p"), ("mentions", []), ("message_type", "image")]:
                with patch.object(message, key, value):
                    await bot._handle_message_event_data(data)
            with patch.object(sender, "sender_type", "app"):
                await bot._handle_message_event_data(data)
            tool.assert_not_called()
            await bot._handle_message_event_data(data)
            await bot._handle_message_event_data(data)
            self.assertEqual(tool.call_count, 1)
            self.assertEqual(tool.call_args.args[0]["external_chat_id"], "oc_group")
            self.assertEqual(tool.call_args.args[0]["sender_external_id"], "ou_user")
            self.assertEqual(tool.call_args.args[1], "kb_federated_search")
            bot.send.assert_awaited_once()

    async def test_chats_pages_and_failed_permission(self):
        async def send(client, request, **kwargs):
            if request.method == "POST":
                return httpx.Response(200, json={"tenant_access_token": "tenant"}, request=request)
            self.assertEqual(request.headers["Authorization"], "Bearer tenant")
            page2 = request.url.params.get("page_token")
            data = {
                "has_more": not page2,
                "page_token": "second",
                "items": [
                    {"chat_id": "oc_2" if page2 else "oc_1", "name": "Group"},
                    {"chat_id": "oc_dm", "chat_mode": "p2p"},
                ],
            }
            return httpx.Response(200, json={"code": 0, "data": data}, request=request)

        creds = {"app_id": "cli_test", "app_secret": "hidden"}
        with patch.object(httpx.AsyncClient, "send", send):
            self.assertEqual([g["chat_id"] for g in await fs.list_chats(creds)], ["oc_1", "oc_2"])
        sid = (await self.post("verify", **creds))["session_id"]
        await self.post("confirm", session_id=sid)
        with patch.object(fs, "list_chats", side_effect=ValueError("hidden")):
            await self.post("chats", 424)
        self.assertEqual((await self.post("status"))["state"], "linked")

    async def test_confirm_rejects_other_mount_then_accepts_original(self):
        creds = {"app_id": "cli_1", "app_secret": "hidden"}
        ready = await self.post("verify", **creds)
        mount_a = self.headers["X-Mount-ID"]
        self.headers["X-Mount-ID"] = str(uuid.uuid4())
        await self.post("confirm", 410, session_id=ready["session_id"])
        self.assertFalse(self.file.exists())
        self.headers["X-Mount-ID"] = mount_a
        linked = await self.post("confirm", session_id=ready["session_id"])
        self.assertEqual(linked["state"], "linked")
        self.assertTrue(self.file.exists())

    async def test_second_verify_invalidates_previous_session(self):
        first = await self.post("verify", app_id="cli_1", app_secret="hidden")
        second = await self.post("verify", app_id="cli_2", app_secret="hidden")
        await self.post("confirm", 410, session_id=first["session_id"])
        self.assertFalse(self.file.exists())
        linked = await self.post("confirm", session_id=second["session_id"])
        self.assertEqual(linked["state"], "linked")
        self.assertEqual(linked["app_id"], "cli_2")
        self.assertTrue(self.file.exists())
