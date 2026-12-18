"""One optional, private Hermes process per organization mount. No Hub database access."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
import qrcode
from cryptography.fernet import Fernet
from event_bridge import EventBridge
from gateway.config import PlatformConfig
from plugins.platforms.feishu import adapter as hermes
from qrcode.image.pure import PyPNGImage
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route


class GroupBot(hermes.FeishuAdapter):
    """Reuse Hermes WebSocket, identity, deduplication and send, with only one inbound event."""

    def __init__(self, credentials):
        super().__init__(
            PlatformConfig(
                enabled=True,
                extra={
                    "app_id": credentials["app_id"],
                    "app_secret": credentials["app_secret"],
                    "domain": "feishu",
                    "connection_mode": "websocket",
                },
            )
        )
        self.mount = credentials["mount_id"]
        self.identity = credentials["bot_open_id"]
        self.bridge = EventBridge.from_env()
        self.enabled = True

    def _build_event_handler(self):
        return (
            hermes.EventDispatcherHandler.builder("", "")
            .register_p2_im_message_receive_v1(self._on_message_event)
            .build()
        )

    async def _handle_message_event_data(self, data):
        event = data.event
        message, sender = event.message, event.sender
        if (
            not self.enabled
            or not message
            or not sender
            or sender.sender_type != "user"
            or not sender.sender_id
            or not sender.sender_id.open_id
            or message.chat_type != "group"
            or message.message_type != "text"
            or not message.chat_id
            or not message.message_id
        ):
            return
        keys = [
            m.key
            for m in message.mentions or []
            if m.id and m.id.open_id == self.identity and m.key
        ]
        if not keys or self._is_duplicate(message.message_id):
            return
        context = {
            "platform": "feishu_group",
            "external_chat_id": message.chat_id,
            "sender_external_id": sender.sender_id.open_id,
            "target_mount_id": self.mount,
        }
        try:
            query = json.loads(message.content)["text"]
            for key in keys:
                query = query.replace(key, "")
            query = query.strip()[:256]
            if not query:
                return
            result = await asyncio.to_thread(
                self.bridge.call_authorized,
                context,
                "kb_federated_search",
                {"query": query, "limit": 3},
            )
            hits = result["hits"][:3]
            reply = "\n\n".join(f"《{hit['title']}》\n{hit['excerpt']}" for hit in hits)
        except (RuntimeError, ValueError, PermissionError, KeyError, TypeError, OSError):
            # Unbound groups and revoked grants must not get a reply, even an error message.
            return
        if self.enabled:
            # Avoid creating live Feishu mentions from untrusted document text.
            reply = reply.replace("<", "＜").replace(">", "＞").replace("@", "＠")
            await self.send(
                message.chat_id,
                reply or "在本群授权的抽屉中未找到相关资料。",
                reply_to=message.message_id,
            )


async def list_chats(credentials):
    async with httpx.AsyncClient(
        base_url="https://open.feishu.cn/open-apis/", timeout=10
    ) as client:
        auth = await client.post(
            "auth/v3/tenant_access_token/internal",
            json={key: credentials[key] for key in ("app_id", "app_secret")},
        )
        headers = {
            "Authorization": "Bearer " + auth.raise_for_status().json()["tenant_access_token"]
        }
        params = {"page_size": 100}
        chats = {}
        seen = set()
        while True:
            page = await client.get("im/v1/chats", headers=headers, params=params)
            body = page.raise_for_status().json()
            if body["code"] != 0:
                raise ValueError
            data = body["data"]
            for chat in data.get("items") or []:
                if chat.get("chat_mode") == "p2p" or chat.get("chat_status") in (
                    "dissolved",
                    "closed",
                ):
                    continue
                cid = chat["chat_id"]
                chats[cid] = {"chat_id": cid, "name": chat.get("name") or cid}
            if not data.get("has_more"):
                return list(chats.values())
            cursor = data["page_token"]
            if not cursor or cursor in seen:
                raise ValueError
            seen.add(cursor)
            params["page_token"] = cursor


def begin_scan():
    hermes._init_registration("feishu")
    info = hermes._begin_registration("feishu")
    url = urlsplit(info["qr_url"])
    if url.scheme != "https" or url.hostname not in {"open.feishu.cn", "accounts.feishu.cn"}:
        raise ValueError
    image = io.BytesIO()
    qrcode.make(info["qr_url"], image_factory=PyPNGImage).save(image)
    return info, base64.b64encode(image.getvalue()).decode("ascii")


def reply(status=200, **body):
    return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})


class Connector:
    def __init__(self, path, key, token_hash):
        self.path = path
        self.token_hash = token_hash
        self.cipher = Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest()))
        self.saved = json.loads(self.cipher.decrypt(path.read_bytes())) if path.exists() else None
        if self.saved and self.saved["token_hash"] != token_hash:
            raise RuntimeError("Stored Feishu connection belongs to another mount token")
        self.bot = self.pending = None
        self.lock = asyncio.Lock()

    def expire(self, sid):
        if self.pending and self.pending["id"] == sid and self.pending["expires"] <= monotonic():
            self.pending = None

    async def start(self):
        if self.saved:
            self.bot = GroupBot(self.saved)
            if not await self.bot.connect():
                await self.stop()

    async def stop(self):
        if self.bot:
            self.bot.enabled = False
            await self.bot.disconnect()
            self.bot = None

    def status(self, **extra):
        if not self.saved:
            return reply(state="idle")
        ws = getattr(self.bot, "_ws_client", None)
        return reply(
            state="linked",
            app_id=self.saved["app_id"],
            bot_name=self.saved["bot_name"],
            online=getattr(ws, "_conn", None) is not None,
            **extra,
        )

    async def manage(self, mount, command):
        action = command["action"]
        if self.saved and self.saved["mount_id"] != mount:
            return reply(403)
        if action == "status":
            return self.status()
        if action == "unlink":
            await self.stop()
            self.path.unlink(missing_ok=True)
            self.saved = self.pending = None
            return self.status()
        if self.saved:
            if action != "chats":
                return reply(409)
            try:
                chats = await asyncio.wait_for(list_chats(self.saved), timeout=25)
            except (TimeoutError, httpx.HTTPError, KeyError, ValueError, TypeError):
                return reply(424)
            return self.status(chats=chats)

        if action in ("scan", "verify"):
            self.pending = None
            sid = str(uuid4())
            if action == "scan":
                info, png = await asyncio.to_thread(begin_scan)
                ttl = min(int(info["expire_in"]), 600)
                interval = max(2, int(info["interval"]))
                asyncio.get_running_loop().call_later(ttl + 1, self.expire, sid)
                self.pending = {
                    "id": sid,
                    "mount": mount,
                    "expires": monotonic() + ttl,
                    "next_poll": monotonic() + interval,
                    "interval": interval,
                    "device_code": info["device_code"],
                }
                return reply(
                    state="waiting", session_id=sid, qr_png=png, expires_in=ttl, interval=interval
                )
            return await self.verify(sid, mount, command["app_id"], command["app_secret"])

        session = self.pending
        if not session or session["id"] != command.get("session_id") or session["mount"] != mount:
            return reply(410)
        if monotonic() >= session["expires"]:
            self.pending = None
            return reply(410)
        if action == "cancel":
            self.pending = None
            return self.status()
        if action == "confirm" and "credentials" in session:
            credentials = session["credentials"]
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_bytes(self.cipher.encrypt(json.dumps(credentials).encode()))
            tmp.replace(self.path)
            self.saved, self.pending = credentials, None
            await self.start()
            return self.status()
        if action != "poll" or "device_code" not in session:
            return reply(409)
        if monotonic() >= session["next_poll"]:
            result = await asyncio.to_thread(
                hermes._post_registration,
                hermes._accounts_base_url("feishu"),
                {"action": "poll", "device_code": session["device_code"], "tp": "ob_app"},
            )
            if monotonic() >= session["expires"] or result.get("error") in (
                "expired_token",
                "access_denied",
            ):
                self.pending = None
                return reply(410)
            if result.get("client_id") and result.get("client_secret"):
                self.pending = None
                return await self.verify(
                    session["id"], mount, result["client_id"], result["client_secret"]
                )
            if result.get("error") == "slow_down":
                session["interval"] += 5
            session["next_poll"] = monotonic() + session["interval"]
        return reply(
            state="waiting",
            session_id=session["id"],
            interval=session["interval"],
            expires_in=max(0, int(session["expires"] - monotonic())),
        )

    async def verify(self, sid, mount, app_id, secret):
        # Avoid cached SDK tenant tokens when testing a newly supplied App Secret.
        info = await asyncio.to_thread(hermes._probe_bot_http, app_id, secret, "feishu")
        if not info or not info.get("bot_open_id"):
            return reply(422)
        name = info.get("bot_name") or app_id
        asyncio.get_running_loop().call_later(301, self.expire, sid)
        self.pending = {
            "id": sid,
            "mount": mount,
            "expires": monotonic() + 300,
            "credentials": {
                "app_id": app_id,
                "app_secret": secret,
                "mount_id": mount,
                "bot_name": name,
                "bot_open_id": info["bot_open_id"],
                "token_hash": self.token_hash,
            },
        }
        return reply(state="ready", session_id=sid, bot_name=name, app_id=app_id, expires_in=300)


def create_app(path=None):
    key = os.getenv("HERMES_FEISHU_KEY", "")
    token = os.getenv("DRAWER_AGENT_TOKEN", "").strip()
    if len(key) < 32 or not token:
        raise RuntimeError("Configure HERMES_FEISHU_KEY and DRAWER_AGENT_TOKEN")
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    connector = Connector(path or Path(os.environ["HERMES_HOME"]) / "bot.enc", key, token_hash)

    @asynccontextmanager
    async def lifespan(app):
        await connector.start()
        try:
            yield
        finally:
            await connector.stop()

    async def manage(request):
        headers = request.headers
        if not secrets.compare_digest(headers.get("authorization", ""), "Bearer " + key):
            return reply(401)
        if not secrets.compare_digest(headers.get("x-token-hash", ""), token_hash):
            return reply(403)
        try:
            mount = str(UUID(headers["x-mount-id"]))
            body = await request.json()
            async with connector.lock:
                return await connector.manage(mount, body)
        except Exception:  # noqa: BLE001
            # Platform exceptions can contain credentials or device authorization data.
            return reply(502)

    return Starlette(routes=[Route("/manage", manage, methods=["POST"])], lifespan=lifespan)
