import base64
import hashlib
import imaplib
import json
import logging
import re
import secrets
import smtplib
import ssl
import time
import uuid
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser

import httpx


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
        if text.strip() in ("简报", "/digest"):
            deliver(
                self.ctx | {"sender_external_id": uid}, "interaction", msg.message_id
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

    def send(self, digest, reply_token=None):
        from websockets.sync.client import connect

        with connect("wss://openws.work.weixin.qq.com", open_timeout=10) as ws:

            def exchange(cmd, body):
                rid = uuid.uuid4().hex
                ws.send(
                    json.dumps({"cmd": cmd, "headers": {"req_id": rid}, "body": body})
                )
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    reply = json.loads(ws.recv(timeout=10))
                    if reply.get("headers", {}).get("req_id") == rid:
                        if reply.get("errcode") != 0:
                            raise RuntimeError
                        return
                raise TimeoutError

            exchange("aibot_subscribe", {k: self.opts[k] for k in self.required})
            text = re.sub(r"[<>@\[\]()*`#_]", " ", render(digest))
            exchange(
                "aibot_send_msg",
                {
                    "chatid": self.chat,
                    "msgtype": "markdown",
                    "markdown": {"content": text},
                },
            )


class Weixin(Channel):
    required = ("bot_token",)

    def api(self, endpoint, payload):
        return request(
            "https://ilinkai.weixin.qq.com/ilink/bot/" + endpoint,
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
        while True:
            try:
                data = self.api("getupdates", {"get_updates_buf": cursor})
            except httpx.ReadTimeout:
                continue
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
