"""Outbound SSE subscriber for a personal Agent. No incoming port is required."""
import json
import os
import sys
from uuid import UUID

import httpx


def endpoint(value, *, callback=False):
    url = httpx.URL(value)
    local = url.host in ("127.0.0.1", "::1")
    if (not url.host or url.userinfo or url.fragment or url.query or
            url.scheme not in ("https", "http") or
            (callback and not local) or (url.scheme == "http" and not local and url.host != "localhost")):
        raise ValueError("请使用 HTTPS 中枢和本机回调")
    return value.rstrip("/")


def events(lines):
    name, data = "", []
    for line in lines:
        if line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
        elif not line:
            if name == "drawer_event" and data:
                event = json.loads("\n".join(data))
                UUID(event["drawer_id"])
                UUID(event["context"]["asset_id"])
                yield event
            name, data = "", []


def listen(hub, token, callback, *, transport=None):
    if not token.startswith("dh_ag_"):
        raise ValueError("需要外部助手凭证")
    url = endpoint(hub) + "/api/v1/events/stream"
    if callback:
        endpoint(callback, callback=True)
    with httpx.Client(trust_env=False, follow_redirects=False, transport=transport) as client:
        headers = {"Authorization": "Bearer " + token, "Accept": "text/event-stream"}
        with client.stream("GET", url, headers=headers, timeout=90) as response:
            response.raise_for_status()
            if response.headers.get("content-type", "").partition(";")[0] != "text/event-stream":
                raise ValueError("非事件流响应")
            for event in events(response.iter_lines()):
                if callback:
                    client.post(callback, json=event, timeout=5).raise_for_status()
                print("收到已授权的文件事件", flush=True)


if __name__ == "__main__":
    try:
        listen(os.environ["DRAWER_HUB_URL"], os.environ["DRAWER_AGENT_TOKEN"],
               os.getenv("LOCAL_AGENT_WEBHOOK"))
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, TypeError, KeyError, AttributeError) as exc:
        sys.exit(f"事件流异常 ({type(exc).__name__})，请检查连接、凭证和本机接收端。")
    sys.exit("事件流已关闭，请重新连接。")
