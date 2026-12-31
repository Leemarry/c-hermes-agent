"""One Hermes invocation inside the network and filesystem namespaces."""
import http.client
import json
import os
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Relay(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.send_error(405)

    def do_POST(self):
        # The isolated loopback has exactly one fixed upstream, a per-turn socket.
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= 2097152 or self.path not in ("/mcp", "/v1/chat/completions"):
            self.send_error(400)
            return
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(110)
            sock.connect("/run/hub.sock")
            request = http.client.HTTPConnection("localhost")
            request.sock = sock
            request.request("POST", self.path, body=self.rfile.read(size))
            with request.getresponse() as response:
                data = response.read()
                self.send_response(response.status)
                self.send_header("Content-Type", response.getheader("Content-Type", "application/json"))
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)


def manage(action, value):
    import hashlib
    from tools.memory_tool_store import MemoryStore
    from tools.skill_manager_tool import skill_manage
    from tools.skills_tool import skills_list

    store = MemoryStore()
    store.load_from_disk()
    if action == "add":
        if not value.strip() or len(value) > 1000 or not store.add("memory", value)["success"]:
            raise ValueError("memory not added")
    if action == "uninstall":
        if not json.loads(skill_manage("delete", value))["success"]:
            raise ValueError("skill not removed")
    def entries():
        for target, rows in (("memory", store.memory_entries), ("user", store.user_entries)):
            for text in rows:
                item_id = hashlib.sha256((target + "/" + text).encode()).hexdigest()
                yield {"id": item_id, "target": target, "text": text}
    if action == "forget":
        item = next(item for item in entries() if item["id"] == value)
        if not store.remove(item["target"], item["text"], matched_entry=item["text"])["success"]:
            raise ValueError("memory not removed")
    skills = json.loads(skills_list())["skills"]
    return {"memory": list(entries()), "skills": [s["name"] for s in skills]}


def execute(job):
    from pathlib import Path
    Path("/workspace/.hermes/config.yaml").write_text("tools:\n  tool_search: false\n")
    sys.path.insert(0, "/opt/hermes")
    if "action" in job:
        return manage(job["action"], job["value"])
    from run_agent import AIAgent
    from tools.mcp.manager import register_mcp_servers
    server = ThreadingHTTPServer(("127.0.0.1", 0), Relay)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    scopes = job["scopes"]
    toolsets = []
    if not job["reminder"]:
        if not register_mcp_servers({"drawer_hub": {"url": url + "/mcp"}}):
            raise RuntimeError("MCP unavailable")
        toolsets.append("mcp-drawer_hub")
    if "assistant:memory" in scopes:
        toolsets.append("memory")
    if "assistant:skills" in scopes:
        toolsets.append("skills")
    agent = AIAgent(
        base_url=url + "/v1", api_key="local", model="hub-runtime", provider="custom",
        enabled_toolsets=toolsets, platform=job.get("platform", "feishu"), chat_type="group" if job["group"] else "dm",
        user_id="sender", chat_id="bound", gateway_session_key="drawer:bound",
        cwd="/workspace", skip_context_files=True, skip_memory="assistant:memory" not in scopes,
        skip_background_review=True, quiet_mode=True, max_iterations=12,
    )
    result = agent.run_conversation(job["prompt"], system_message=(
        "你是企业抽屉助手。会话已经验证。只用已提供的工具处理请求，工具失败必须如实说明。"
        "提醒默认按上海时区，未指定重复时只执行一次。不要承诺尚未成功创建的任务。"
    ))
    if not result.get("final_response") or result.get("failed") or result.get("error"):
        raise RuntimeError("Hermes turn failed")
    return result["final_response"]


if __name__ == "__main__":
    output = os.dup(1)
    os.dup2(2, 1)
    content = execute(json.load(sys.stdin))
    with os.fdopen(output, "w") as channel:
        json.dump({"content": content}, channel, ensure_ascii=False)
