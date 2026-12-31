"""One read-only Drawer Hub task, suitable for a WorkBuddy command tool."""
import json
import os
import sys
from uuid import UUID

import httpx


def ask(hub, token, drawer_id, prompt, *, transport=None):
    url = httpx.URL(hub)
    if (not url.host or url.userinfo or url.query or url.fragment or
            not (url.scheme == "https" or url.scheme == "http" and url.host in ("127.0.0.1", "::1", "localhost"))):
        raise ValueError("请使用 HTTPS 或本机中枢地址")
    if not token.strip() or not prompt.strip() or len(prompt) > 2000:
        raise ValueError("请设置凭证并输入 1 到 2000 字的问题")
    args = {"drawer_id": str(UUID(drawer_id)), "prompt": prompt.strip()}
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "harness_task_run", "arguments": args}}
    with httpx.Client(transport=transport, trust_env=False, follow_redirects=False, timeout=90) as client:
        response = client.post(hub.rstrip("/") + "/api/v1/mcp", json=body,
                               headers={"Authorization": "Bearer " + token}).raise_for_status()
    envelope = response.json()
    if envelope.get("id") != 1 or envelope.get("jsonrpc") != "2.0" or "error" in envelope:
        raise ValueError("无效的 MCP 响应")
    result = envelope["result"]
    if result["isError"] is not False:
        raise ValueError("任务未完成，请检查抽屉授权")
    data = json.loads(result["content"][0]["text"])
    if not isinstance(data["content"], str) or not isinstance(data["citations"], list):
        raise ValueError("无效的问答结果")
    return {key: data[key] for key in ("content", "citations", "status")}


if __name__ == "__main__":
    try:
        answer = ask(os.environ["DRAWER_HUB_URL"], os.environ["DRAWER_AGENT_TOKEN"],
                     os.environ["DRAWER_ID"], sys.stdin.read(2001))
    except (httpx.HTTPError, KeyError, ValueError, IndexError, TypeError, AttributeError):
        sys.exit("知识任务失败，请检查地址、授权与问题长度。")
    print(json.dumps(answer, ensure_ascii=False))
