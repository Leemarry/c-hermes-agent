import base64
import hashlib
import imaplib
import json
import logging
import re
import secrets
import smtplib
import ssl
import threading
import time
import uuid
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from urllib.parse import urlsplit

import httpx

WECOM_WS_URL = "wss://openws.work.weixin.qq.com"
WECOM_RECV_TIMEOUT = 0.5
WECOM_HEARTBEAT_SECONDS = 30
WECOM_REQUEST_TIMEOUT = 10
WEIXIN_API_BASE = "https://ilinkai.weixin.qq.com/ilink/bot/"


def secure_url(value, default, schemes, loopback_schemes=()):
    raw = default if value in (None, "") else value
    if not isinstance(raw, str) or not raw or len(raw) > 512:
        raise ValueError("通道地址无效")
    parts = urlsplit(raw)
    if (
        not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
    ):
        raise ValueError("通道地址无效")
    if parts.scheme in schemes or (
        parts.scheme in loopback_schemes
        and parts.hostname.lower() in ("127.0.0.1", "localhost", "::1")
    ):
        return raw.rstrip("/")
    raise ValueError("通道地址无效")


def render(digest):
    titles = ["• " + " ".join(i["title"].split())[:100] for i in digest["items"][:10]]
    return "抽屉变更简报\n" + ("\n".join(titles) or "暂无更新")


def request(url, body, headers=None):
    response = httpx.post(
        url, json=body, headers=headers, timeout=45, follow_redirects=False
    )
    data = response.raise_for_status().json()
    if any(data.get(k, 0) != 0 for k in ("code", "ret", "errcode")):
        raise RuntimeError("通道拒绝请求")
    return data


class Channel:
    def __init__(self, context, options):
        self.ctx = context
        self.chat = context["external_chat_id"]
        self.sender = context["sender_external_id"]
        self.opts = options
        if not all(
            isinstance(options.get(k), str) and options[k].strip()
            for k in self.required
        ):
            raise ValueError("通道配置不完整")


class Feishu(Channel):
    required = ("app_id", "app_secret", "bot_open_id")
    base = "https://open.feishu.cn/open-apis"

    def receive(self, data, deliver):
        msg = data.event.message
        sender = data.event.sender
        group = self.ctx["platform"] == "feishu_group"
        if (
            msg.chat_id != self.chat
            or msg.chat_type != ("group" if group else "p2p")
            or sender.sender_type != "user"
            or msg.message_type != "text"
        ):
            return
        uid = sender.sender_id.open_id
        if not uid or (not group and uid != self.sender):
            return
        text = json.loads(msg.content)["text"]
        if group:
            keys = [
                m.key
                for m in msg.mentions or []
                if m.id and m.id.open_id == self.opts["bot_open_id"]
            ]
            if len(keys) != 1 or keys[0] not in text:
                return
            text = text.replace(keys[0], "")
        cleaned = text.strip()
        if cleaned in ("简报", "/digest"):
            deliver(
                self.ctx | {"sender_external_id": uid}, "interaction", msg.message_id
            )
        elif cleaned:
            deliver(
                self.ctx | {"sender_external_id": uid},
                "interaction",
                msg.message_id,
                prompt=cleaned,
            )

    def listen(self, deliver):
        import lark_oapi as lark

        # Keep SDK connection URLs and untrusted callbacks out of the logs.
        logging.disable(logging.CRITICAL)
        handler = (
            lark.EventDispatcherHandler.builder("", "")
            .register_p2_im_message_receive_v1(lambda data: self.receive(data, deliver))
            .build()
        )
        lark.ws.Client(
            self.opts["app_id"], self.opts["app_secret"], event_handler=handler
        ).start()

    def send_text(self, text, reply_token=None):
        auth = request(
            self.base + "/auth/v3/tenant_access_token/internal",
            {key: self.opts[key] for key in ("app_id", "app_secret")},
        )
        group = self.ctx["platform"] == "feishu_group"
        data = request(
            self.base
            + "/im/v1/messages?receive_id_type="
            + ("chat_id" if group else "open_id"),
            {
                "receive_id": self.chat if group else self.sender,
                "msg_type": "text",
                "content": json.dumps({"text": str(text)[:4000]}, ensure_ascii=False),
            },
            {"Authorization": "Bearer " + auth["tenant_access_token"]},
        )
        if data.get("code") != 0:
            raise RuntimeError

    def send(self, digest, reply_token=None):
        auth = request(
            self.base + "/auth/v3/tenant_access_token/internal",
            {key: self.opts[key] for key in ("app_id", "app_secret")},
        )
        elements = [
            {"tag": "div", "text": {"tag": "plain_text", "content": render(digest)}}
        ]
        if self.opts.get("image_key"):
            elements.append(
                {
                    "tag": "img",
                    "img_key": self.opts["image_key"],
                    "alt": {"tag": "plain_text", "content": "简报配图"},
                }
            )
        group = self.ctx["platform"] == "feishu_group"
        data = request(
            self.base
            + "/im/v1/messages?receive_id_type="
            + ("chat_id" if group else "open_id"),
            {
                "receive_id": self.chat if group else self.sender,
                "msg_type": "interactive",
                "content": json.dumps({"elements": elements}, ensure_ascii=False),
            },
            {"Authorization": "Bearer " + auth["tenant_access_token"]},
        )
        if data.get("code") != 0:
            raise RuntimeError


class WeCom(Channel):
    required = ("bot_id", "secret")

    def __init__(self, context, options):
        super().__init__(context, options)
        self.url = secure_url(
            options.get("ws_url"),
            WECOM_WS_URL,
            ("wss",),
            ("ws",),
        )
        self._ws = None
        self._deliver = None
        self._acks = {}
        self._awaiting_ping = set()
        self._missed_pings = 0
        self._lock = threading.RLock()

    @staticmethod
    def _clean(digest):
        return re.sub(r"[<>@\[\]()*`#_]", " ", render(digest))

    @staticmethod
    def _command(text):
        text = text.strip()
        while text.startswith("@"):
            parts = text.split(None, 1)
            if len(parts) < 2:
                return ""
            text = parts[1].lstrip()
        return text if text in ("简报", "/digest") else ""

    def receive(self, frame, deliver):
        if frame.get("cmd") != "aibot_msg_callback":
            return
        headers = frame.get("headers") or {}
        body = frame.get("body") or {}
        req_id = headers.get("req_id")
        msgid = body.get("msgid")
        sender = body.get("from")
        text = body.get("text")
        if (
            self.ctx.get("platform") != "wecom_group"
            or body.get("chattype") != "group"
            or body.get("chatid") != self.chat
            or body.get("msgtype") != "text"
            or not isinstance(req_id, str)
            or not req_id
            or not isinstance(sender, dict)
            or not isinstance(sender.get("userid"), str)
            or not sender["userid"]
            or isinstance(msgid, bool)
            or not isinstance(msgid, (str, int))
            or not str(msgid)
            or not isinstance(text, dict)
            or not isinstance(text.get("content"), str)
            or not self._command(text["content"])
        ):
            return
        deliver(
            self.ctx | {"sender_external_id": sender["userid"]},
            "interaction",
            str(msgid),
            reply_token=req_id,
        )

    def _handle_frame(self, frame, deliver):
        if frame.get("cmd") == "aibot_msg_callback":
            self.receive(frame, deliver)

    def _handle_ack(self, frame):
        headers = frame.get("headers") or {}
        rid = headers.get("req_id")
        if "cmd" not in frame and rid in self._awaiting_ping:
            self._awaiting_ping.discard(rid)
            if frame.get("errcode") == 0:
                self._missed_pings = 0

    def _send_frame(self, ws, cmd, body, req_id=None, deliver=None):
        rid = req_id or uuid.uuid4().hex
        ws.send(json.dumps({"cmd": cmd, "headers": {"req_id": rid}, "body": body}))
        handler = deliver if deliver is not None else self._deliver
        deadline = time.monotonic() + WECOM_REQUEST_TIMEOUT
        while True:
            cached = self._acks.pop(rid, None)
            if cached is not None:
                if cached.get("errcode") != 0:
                    raise RuntimeError("通道拒绝请求")
                return cached
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            raw = ws.recv(timeout=remaining)
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8")
            frame = json.loads(raw)
            self._handle_ack(frame)
            headers = frame.get("headers") or {}
            if "cmd" not in frame:
                if headers.get("req_id") == rid:
                    if frame.get("errcode") != 0:
                        raise RuntimeError("通道拒绝请求")
                    return frame
                if headers.get("req_id"):
                    self._acks[headers["req_id"]] = frame
                continue
            if handler is not None and frame.get("cmd") == "aibot_msg_callback":
                self._handle_frame(frame, handler)

    def _payload(self, digest, reply_token):
        text = self._clean(digest)
        if reply_token:
            return (
                "aibot_respond_msg",
                reply_token,
                {
                    "msgtype": "stream",
                    "stream": {
                        "id": uuid.uuid4().hex,
                        "finish": True,
                        "content": text,
                    },
                },
            )
        return (
            "aibot_send_msg",
            None,
            {
                "chatid": self.chat,
                "msgtype": "markdown",
                "markdown": {"content": text},
            },
        )

    def send(self, digest, reply_token=None):
        from websockets.sync.client import connect

        cmd, req_id, body = self._payload(digest, reply_token)
        with self._lock:
            if self._ws is not None:
                self._send_frame(self._ws, cmd, body, req_id)
                return
            with connect(
                self.url, open_timeout=10, ping_interval=None, close_timeout=5
            ) as ws:
                self._send_frame(
                    ws,
                    "aibot_subscribe",
                    {k: self.opts[k] for k in self.required},
                    deliver=None,
                )
                self._send_frame(ws, cmd, body, req_id, deliver=None)

    def listen(self, deliver):
        from websockets.exceptions import WebSocketException
        from websockets.sync.client import connect

        delay = 1
        while True:
            try:
                with connect(
                    self.url, open_timeout=10, ping_interval=None, close_timeout=5
                ) as ws:
                    with self._lock:
                        self._acks.clear()
                        self._awaiting_ping.clear()
                        self._missed_pings = 0
                        self._deliver = deliver
                        self._send_frame(
                            ws,
                            "aibot_subscribe",
                            {k: self.opts[k] for k in self.required},
                            deliver=deliver,
                        )
                        self._ws = ws
                    last_ping = time.monotonic()
                    while True:
                        with self._lock:
                            try:
                                raw = ws.recv(timeout=WECOM_RECV_TIMEOUT)
                            except TimeoutError:
                                raw = None
                            if raw is not None:
                                if isinstance(raw, bytes):
                                    raw = raw.decode("utf-8")
                                frame = json.loads(raw)
                                self._handle_ack(frame)
                                if frame.get("cmd") == "aibot_msg_callback":
                                    self._handle_frame(frame, deliver)
                            now = time.monotonic()
                            if now - last_ping >= WECOM_HEARTBEAT_SECONDS:
                                if self._missed_pings >= 2:
                                    raise ConnectionError("通道心跳超时")
                                self._missed_pings += 1
                                ping_id = uuid.uuid4().hex
                                self._awaiting_ping.add(ping_id)
                                ws.send(
                                    json.dumps(
                                        {
                                            "cmd": "ping",
                                            "headers": {"req_id": ping_id},
                                        }
                                    )
                                )
                                last_ping = now
            except KeyboardInterrupt:
                raise
            except (WebSocketException, OSError, ValueError, RuntimeError):
                pass
            finally:
                with self._lock:
                    self._ws = None
                    self._deliver = None
            time.sleep(delay)
            delay = min(delay * 2, 30)


class Weixin(Channel):
    required = ("bot_token",)

    def __init__(self, context, options):
        super().__init__(context, options)
        self.base = (
            secure_url(
                options.get("api_base"),
                WEIXIN_API_BASE,
                ("https",),
                ("http",),
            )
            + "/"
        )

    def api(self, endpoint, payload):
        return request(
            self.base + endpoint,
            payload | {"base_info": {"channel_version": "2.2.0"}},
            {
                "Authorization": "Bearer " + self.opts["bot_token"],
                "AuthorizationType": "ilink_bot_token",
                "X-WECHAT-UIN": base64.b64encode(
                    str(secrets.randbits(32)).encode()
                ).decode(),
                "iLink-App-Id": "bot",
                "iLink-App-ClientVersion": str(0x020200),
            },
        )

    def receive(self, msg, deliver):
        if (
            msg.get("message_type") != 1
            or msg.get("from_user_id") != self.sender
            or not msg.get("context_token")
        ):
            return
        if any(
            item.get("type") == 1
            and item["text_item"]["text"].strip() in ("简报", "/digest")
            for item in msg.get("item_list", [])
        ) and msg.get("message_id"):
            deliver(
                self.ctx,
                "interaction",
                str(msg["message_id"]),
                reply_token=msg["context_token"],
            )

    def listen(self, deliver):
        cursor = ""
        delay = 1
        while True:
            try:
                data = self.api("getupdates", {"get_updates_buf": cursor})
            except httpx.ReadTimeout:
                continue
            except (httpx.HTTPError, RuntimeError, ValueError):
                time.sleep(delay)
                delay = min(delay * 2, 30)
                continue
            delay = 1
            for msg in data.get("msgs", []):
                self.receive(msg, deliver)
            cursor = data.get("get_updates_buf", cursor)

    def send(self, digest, reply_token=None):
        msg = {
            "from_user_id": "",
            "to_user_id": self.sender,
            "client_id": uuid.uuid4().hex,
            "message_type": 2,
            "message_state": 2,
            "item_list": [{"type": 1, "text_item": {"text": render(digest)}}],
        }
        if reply_token:
            msg["context_token"] = reply_token
        self.api("sendmessage", {"msg": msg})


class Mail(Channel):
    required = ("smtp_host", "account", "password")

    def send(self, digest, reply_token=None):
        message = EmailMessage()
        message["From"] = self.opts["account"]
        message["To"] = self.sender
        if (
            len(message["To"].addresses) != 1
            or message["To"].addresses[0].addr_spec != self.sender
        ):
            raise ValueError
        message["Subject"] = "抽屉变更简报"
        message.set_content(render(digest))
        with smtplib.SMTP_SSL(
            self.opts["smtp_host"],
            465,
            context=ssl.create_default_context(),
            timeout=20,
        ) as smtp:
            smtp.login(self.opts["account"], self.opts["password"])
            smtp.send_message(message, to_addrs=[self.sender])

    def poll(self, deliver):
        # Archive a configured folder of the verified owner's mailbox. Never trust From.
        if self.opts["account"] != self.sender or not self.opts["folder"].isalnum():
            raise ValueError
        with imaplib.IMAP4_SSL(
            self.opts["imap_host"], ssl_context=ssl.create_default_context(), timeout=20
        ) as inbox:
            inbox.login(self.opts["account"], self.opts["password"])
            if inbox.select(self.opts["folder"])[0] != "OK":
                raise RuntimeError
            validity = inbox.response("UIDVALIDITY")[1][0]
            status, rows = inbox.uid("search", None, "UNSEEN", "SMALLER", "1048576")
            if status != "OK" or not validity:
                raise RuntimeError
            for uid in rows[0].split()[:25]:
                status, data = inbox.uid("fetch", uid, "(BODY.PEEK[])")
                if status != "OK" or not isinstance(data[0], tuple):
                    continue
                msg = BytesParser(policy=policy.default).parsebytes(data[0][1])
                part = msg.get_body(preferencelist=("plain",))
                if part is None:
                    continue
                key = hashlib.sha256(
                    self.opts["folder"].encode() + b":" + validity + b":" + uid
                ).hexdigest()
                if deliver(
                    self.ctx,
                    "ingest",
                    key,
                    drawer=self.opts["drawer_id"],
                    content=part.get_content(),
                ):
                    inbox.uid("store", uid, "+FLAGS.SILENT", "(\\Seen)")

    def listen(self, deliver):
        while True:
            if (
                self.opts.get("imap_host")
                and self.opts.get("drawer_id")
                and self.opts.get("folder")
            ):
                self.poll(deliver)
            time.sleep(60)


def create_channel(context, options):
    adapter = {
        "feishu_group": Feishu,
        "feishu_dm": Feishu,
        "wecom_group": WeCom,
        "weixin_dm": Weixin,
        "email": Mail,
    }[context["platform"]]
    return adapter(context, options)
