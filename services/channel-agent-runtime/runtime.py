from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from multiprocessing import get_context
from threading import Lock, Thread
from urllib.parse import urlsplit

import httpx
from channels import create_channel
from event_bridge import EventBridge, extract_context

DIGEST = "drawer_recent_digest"
UPLOAD = "file_upload_text_or_base64"
SHANGHAI = timezone(timedelta(hours=8))


class RuntimeBridge(EventBridge):
    """Claim every outbound digest or inbound archive at the hub before performing it."""

    def __init__(self, *args, webhook_secret: str, **kwargs):
        super().__init__(*args, **kwargs)
        self.channel = None
        self.cron_lock = Lock()
        self._webhook_secret = webhook_secret.encode("utf-8")

    def forward_to_webhook(self, result: dict) -> bool:
        items = [
            {"title": item["title"][:100]} for item in result["digest"]["items"][:10]
        ]
        result = {"event": result["event"], "digest": {"items": items}}
        body = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
        signature = hmac.new(self._webhook_secret, body, hashlib.sha256).hexdigest()
        response = httpx.post(
            self.webhook_url,
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-DrawerHub-Signature": f"sha256={signature}",
                "Idempotency-Key": str(result["event"]["event_id"]),
            },
            timeout=self._request_timeout,
            follow_redirects=False,
        )
        return response.is_success

    def post(self, endpoint, body):
        response = httpx.post(
            f"{self.hub_url}/api/v1/channel-runtime/deliveries/{endpoint}",
            json=body,
            headers={"Authorization": f"Bearer {self._token}"},
            timeout=15,
        )
        if response.status_code in (401, 403):
            raise PermissionError
        return response.raise_for_status().json()

    def ask_brain(
        self,
        context,
        prompt: str,
        *,
        event_id: str,
        hops: int = 0,
        reply_token=None,
    ) -> bool:
        """Route natural-language channel questions through the hub's ACL-bounded runtime/ask proxy."""
        if not isinstance(prompt, str) or not prompt.strip() or not isinstance(event_id, str) or not event_id:
            return False
        if type(hops) is not int or hops < 0:
            return False
        ctx, resolved = self.resolve_first(context)
        policy = resolved["runtime"]
        if hops >= policy["max_agent_hops"]:
            return False
        claim = self.post(
            "claim",
            {
                "binding_id": policy["binding_id"],
                "kind": "interaction",
                "event_id": event_id,
                "dedupe_key": f"interaction:{event_id}:{ctx['target_mount_id']}",
                "summary": prompt.strip()[:120],
            },
        )
        if claim.get("claimed") is not True or claim["status"] != "claimed":
            return False
        report = {"status": "sent"}
        try:
            resp = httpx.post(
                f"{self.hub_url}/api/v1/stewards/runtime/ask",
                json={"context": ctx, "prompt": prompt.strip()},
                headers={"Authorization": f"Bearer {self._token}"},
                timeout=60,
            )
            if resp.status_code in (401, 403):
                raise PermissionError
            data = resp.raise_for_status().json()
            text = str(data.get("content") or "").strip() or "助手未返回可用内容。"
            cites = [c.get("title") for c in (data.get("citations") or [])[:5] if c.get("title")]
            if cites:
                text = f"{text}\n\n参考来源：" + "、".join(cites)
            if self.channel and hasattr(self.channel, "send_text"):
                self.channel.send_text(text, reply_token)
            elif self.channel:
                self.channel.send({"items": [{"title": text[:100]}]}, reply_token)
            elif not self.forward_to_webhook(
                {
                    "event": {"event_id": event_id, "event_type": "interaction", "hops": hops + 1},
                    "digest": {"items": [{"title": text[:100]}]},
                }
            ):
                raise RuntimeError
        except Exception:  # noqa: BLE001 - report provider failures without leaking payloads
            report = {"status": "failed", "error": "问答调用或消息发送失败"}
        self.post(f"{claim['delivery_id']}/report", report)
        return report["status"] == "sent"

    def deliver(
        self,
        context,
        kind,
        event_id,
        *,
        drawer=None,
        hops=0,
        content=None,
        now=None,
        reply_token=None,
        prompt=None,
    ):
        if kind == "interaction" and isinstance(prompt, str) and prompt.strip():
            return self.ask_brain(
                context, prompt, event_id=event_id, hops=hops, reply_token=reply_token
            )
        if (
            not isinstance(event_id, str)
            or not event_id
            or type(hops) is not int
            or hops < 0
        ):
            return False
        ctx, resolved = self.resolve_first(context)
        policy = resolved["runtime"]
        if (
            kind not in {"broadcast", "cron", "interaction", "ingest"}
            or hops >= policy["max_agent_hops"]
        ):
            return False
        if kind == "broadcast" and not policy["realtime_broadcast_enabled"]:
            return False
        if kind == "cron" and not due(policy["cron_digest_expr"], now):
            return False
        tool = UPLOAD if kind == "ingest" else DIGEST
        if tool not in resolved["allowed_tools"]:
            return False
        if drawer and drawer not in resolved["tool_drawer_ids"][tool]:
            return False
        if kind == "ingest" and (not drawer or not content):
            return False
        key = kind + ":" + event_id
        if kind == "interaction":
            key += ":" + ctx["target_mount_id"]
        claim = self.post(
            "claim",
            {
                "binding_id": policy["binding_id"],
                "kind": kind,
                "event_id": event_id,
                "dedupe_key": key,
                "summary": "邮件归档" if kind == "ingest" else "抽屉变更简报",
            },
        )
        if claim.get("claimed") is not True or claim["status"] != "claimed":
            return False
        report = {"status": "sent"}
        try:
            if kind == "ingest":
                self.call_tool(
                    UPLOAD,
                    {
                        "drawer_id": drawer,
                        "filename": f"mail-{event_id}.txt",
                        "text_content": content,
                        "mime_type": "text/plain",
                    },
                    ctx,
                )
            else:
                args = {
                    "since_hours": 1 if kind == "broadcast" else 24,
                    "include_diff": False,
                }
                if drawer:
                    args["drawer_id"] = drawer
                digest = self.call_tool(DIGEST, args, ctx)
                event = {
                    "event_id": event_id,
                    "event_type": kind,
                    "drawer_id": drawer,
                    "hops": hops + 1,
                }
                if self.channel:
                    self.channel.send(digest, reply_token)
                elif not self.forward_to_webhook({"event": event, "digest": digest}):
                    raise RuntimeError
        except Exception:  # noqa: BLE001 - report all provider failures without their payloads
            report = {"status": "failed", "error": "通道投递或工具调用失败"}
        self.post(f"{claim['delivery_id']}/report", report)
        return report["status"] == "sent"

    def handle_event(self, trusted_event, payload, **kwargs):
        if not isinstance(payload, dict) or not payload.get("drawer_id"):
            return False
        return self.deliver(
            trusted_event,
            "broadcast",
            payload.get("event_id"),
            drawer=payload["drawer_id"],
            hops=payload.get("hops", 0),
        )

    def tick(self, context, now):
        if not self.cron_lock.acquire(blocking=False):
            return False
        try:
            return self.deliver(context, "cron", now.strftime("%Y%m%d%H%M"), now=now)
        finally:
            self.cron_lock.release()

    def schedule(self, context):
        while True:
            try:
                self.tick(context, datetime.now(SHANGHAI))
            except (
                OSError,
                RuntimeError,
                ValueError,
                KeyError,
                TypeError,
                httpx.HTTPError,
            ) as exc:
                warn(exc)
            time.sleep(60 - time.time() % 60)


def due(expr, now):
    if not expr or len(expr.split()) != 5:
        return False
    from croniter import croniter

    return croniter.is_valid(expr) and croniter.match(expr, now)


def warn(exc):
    print(f"[channel-runtime] {type(exc).__name__}", file=sys.stderr)


def create_runtime(
    env: dict[str, str] | None = None,
) -> tuple[RuntimeBridge, dict[str, str]]:
    values = os.environ if env is None else env
    if values.get("ENABLE_CHANNEL_RUNTIME", "false").strip().lower() not in (
        "1",
        "true",
        "yes",
    ):
        raise RuntimeError("自研通道运行时未启用")

    raw_context = values.get("STEWARD_CONTEXT_JSON", "")
    try:
        context = extract_context(json.loads(raw_context))
    except json.JSONDecodeError as exc:
        raise ValueError("STEWARD_CONTEXT_JSON 不是有效 JSON") from exc
    token = (values.get("DRAWER_AGENT_TOKEN") or "").strip()
    if not token:
        raise ValueError("必须通过 DRAWER_AGENT_TOKEN 提供专用 Agent Token")
    hub_url = (values.get("DRAWER_HUB_URL") or "http://api:8000").strip()
    raw_webhook = (values.get("LOCAL_AGENT_WEBHOOK") or "").strip()
    secret = values.get("CHANNEL_RUNTIME_WEBHOOK_SECRET", "")
    hub = urlsplit(hub_url)
    if (
        (
            hub.scheme != "https"
            and not (
                hub.scheme == "http"
                and hub.hostname in {"api", "localhost", "127.0.0.1"}
            )
        )
        or not hub.hostname
        or hub.username is not None
        or hub.query
        or hub.fragment
    ):
        raise ValueError("中枢地址无效")
    if not raw_webhook:
        bridge = RuntimeBridge(hub_url, token, webhook_secret="")
        bridge.channel = create_channel(
            context, json.loads(values.get("CHANNEL_OPTIONS_JSON") or "{}")
        )
        return bridge, context
    target = urlsplit(raw_webhook)
    if (
        target.scheme != "https"
        or not target.hostname
        or target.username is not None
        or target.password is not None
        or target.query
        or target.fragment
        or len(secret) < 32
    ):
        raise ValueError(
            "播报目标须使用 HTTPS、独立环境变量凭证，并且 URL 不得内嵌凭证"
        )

    return (
        RuntimeBridge(
            hub_url,
            token,
            raw_webhook,
            webhook_secret=secret,
        ),
        context,
    )


def subscribe(bridge, context):
    delay = 1
    while True:
        try:
            _, resolved = bridge.resolve_first(context)
            if not resolved["runtime"]["realtime_broadcast_enabled"]:
                time.sleep(60)
                continue
            bridge.stream(context, include_diff=False)
            delay = 1
        except (
            OSError,
            RuntimeError,
            ValueError,
            KeyError,
            TypeError,
            httpx.HTTPError,
        ) as exc:
            warn(exc)
        time.sleep(delay)
        delay = min(delay * 2, 30)


def serve(bridge, context):
    # Verify the mount with the hub before connecting any external transport.
    _, resolved = bridge.resolve_first(context)
    if not resolved.get("runtime"):
        raise PermissionError
    Thread(target=bridge.schedule, args=(context,), daemon=True).start()
    if not hasattr(bridge.channel, "listen"):
        subscribe(bridge, context)
    else:
        Thread(target=subscribe, args=(bridge, context), daemon=True).start()
        bridge.channel.listen(bridge.deliver)


def worker(entry):
    os.environ.pop("CHANNEL_RUNTIME_POOL_JSON", None)
    try:
        env = {
            "ENABLE_CHANNEL_RUNTIME": os.environ["ENABLE_CHANNEL_RUNTIME"],
            "DRAWER_HUB_URL": os.environ.get("DRAWER_HUB_URL", "http://api:8000"),
            "STEWARD_CONTEXT_JSON": json.dumps(entry["context"]),
            "DRAWER_AGENT_TOKEN": entry["token"],
            "CHANNEL_OPTIONS_JSON": json.dumps(entry["options"]),
        }
        serve(*create_runtime(env))
    except (
        OSError,
        RuntimeError,
        ValueError,
        KeyError,
        TypeError,
        httpx.HTTPError,
    ) as exc:
        warn(exc)
        raise SystemExit(1) from None


def run():
    if os.getenv("ENABLE_CHANNEL_RUNTIME", "").strip().lower() not in (
        "true",
        "1",
        "yes",
    ):
        return 0
    try:
        pool = os.environ.get("CHANNEL_RUNTIME_POOL_JSON")
        if not pool:
            serve(*create_runtime())
            return 1
        entries = json.loads(pool)
        if not isinstance(entries, list) or not entries:
            raise ValueError
        processes = []
        ctx = get_context("spawn")
        try:
            for entry in entries:
                process = ctx.Process(target=worker, args=(entry,), daemon=True)
                process.start()
                processes.append(process)
            while all(p.is_alive() for p in processes):
                time.sleep(2)
        finally:
            for p in processes:
                if p.is_alive():
                    p.terminate()
                p.join()
    except (
        OSError,
        RuntimeError,
        ValueError,
        KeyError,
        TypeError,
        httpx.HTTPError,
    ) as exc:
        warn(exc)
    return 1


if __name__ == "__main__":
    raise SystemExit(run())
