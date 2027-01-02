"""One Hermes invocation inside the network and filesystem namespaces."""
import http.client
import json
import os
import select
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from platform_limits import default_limit

_MAX_ARTIFACT_BYTES = default_limit('max_runtime_artifact_mb', 10) * 1024 * 1024
_SKIP_DIRS = frozenset({".hermes", ".cache", ".local", ".npm", ".venv", "__pycache__", "node_modules"})
_NATIVE_PERSONAL_TOOLSETS = ("file", "terminal", "code_execution", "web", "todo", "session_search", "vision")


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


def _start_egress_bridge(unix_path: str = "/run/egress.sock") -> str | None:
    """Expose the host-side public-only egress Unix socket as a local HTTP_PROXY inside --unshare-net."""
    if not Path(unix_path).exists():
        return None
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(32)
    port = listener.getsockname()[1]

    def _pipe(client: socket.socket) -> None:
        upstream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            upstream.connect(unix_path)
            client.setblocking(False)
            upstream.setblocking(False)
            socks = [client, upstream]
            while socks:
                readable, _, errored = select.select(socks, [], socks, 45)
                if not readable or errored:
                    break
                for src in readable:
                    dst = upstream if src is client else client
                    try:
                        chunk = src.recv(32768)
                    except OSError:
                        return
                    if not chunk:
                        return
                    try:
                        dst.setblocking(True)
                        dst.settimeout(45)
                        dst.sendall(chunk)
                        dst.setblocking(False)
                    except OSError:
                        return
        except OSError:
            pass
        finally:
            for s in (client, upstream):
                try:
                    s.close()
                except OSError:
                    pass

    def _accept_loop() -> None:
        while True:
            try:
                client, _ = listener.accept()
            except OSError:
                break
            threading.Thread(target=_pipe, args=(client,), daemon=True).start()

    threading.Thread(target=_accept_loop, daemon=True).start()
    return f"http://127.0.0.1:{port}"


def _snapshot_workspace(root: Path) -> dict[str, tuple[int, int]]:
    snap: dict[str, tuple[int, int]] = {}
    if not root.is_dir():
        return snap
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = Path(dirpath).relative_to(root)
        dirnames[:] = [
            d for d in dirnames
            if d not in _SKIP_DIRS and not d.startswith(".") and not (Path(dirpath) / d).is_symlink()
        ]
        if len(rel_dir.parts) > 4:
            dirnames[:] = []
            continue
        for fname in filenames:
            if fname.startswith("."):
                continue
            fp = Path(dirpath) / fname
            try:
                if fp.is_symlink():
                    continue
                st = fp.stat(follow_symlinks=False)
                if 0 < st.st_size <= _MAX_ARTIFACT_BYTES:
                    rel = fp.relative_to(root).as_posix()
                    snap[rel] = (st.st_mtime_ns, st.st_size)
            except OSError:
                continue
    return snap


def _collect_new_artifacts(before: dict[str, tuple[int, int]], after: dict[str, tuple[int, int]]) -> list[str]:
    changed: list[tuple[int, str]] = []
    for rel, (mtime_ns, size) in after.items():
        if before.get(rel) != (mtime_ns, size):
            changed.append((mtime_ns, rel))
    changed.sort(key=lambda item: item[0], reverse=True)
    return [rel for _, rel in changed[:3]]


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
    hermes_dir = Path("/workspace/.hermes")
    hermes_dir.mkdir(parents=True, exist_ok=True)
    (hermes_dir / "config.yaml").write_text(
        "tools:\n  tool_search: false\nterminal:\n  backend: local\n  cwd: /workspace\n",
        encoding="utf-8",
    )
    sys.path.insert(0, "/opt/hermes")
    if "action" in job:
        return {"content": manage(job["action"], job["value"]), "artifacts": []}

    proxy_url = _start_egress_bridge("/run/egress.sock")
    if proxy_url:
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
            os.environ[key] = proxy_url
        os.environ["NO_PROXY"] = "127.0.0.1,localhost"
        os.environ["no_proxy"] = "127.0.0.1,localhost"

    from run_agent import AIAgent
    from tools.mcp.manager import register_mcp_servers
    from toolsets import TOOLSETS

    server = ThreadingHTTPServer(("127.0.0.1", 0), Relay)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    scopes = job["scopes"]
    toolsets = []
    if not job["reminder"]:
        if not register_mcp_servers({"drawer_hub": {"url": url + "/mcp"}}):
            raise RuntimeError("MCP unavailable")
        toolsets.append("mcp-drawer_hub")
        if not job["group"]:
            for name in _NATIVE_PERSONAL_TOOLSETS:
                if name in TOOLSETS:
                    toolsets.append(name)
    if "assistant:memory" in scopes:
        toolsets.append("memory")
    if "assistant:skills" in scopes:
        toolsets.append("skills")

    workspace_root = Path("/workspace")
    before_files = _snapshot_workspace(workspace_root) if (not job["group"] and not job["reminder"]) else {}

    system_msg = (
        "你是企业知识与协作助手（运行在员工专属隔离云端工作空间 /workspace 中）。会话已经验证。\n"
        "1. 查企业资料请优先使用 drawer_hub MCP 的 5 个检索工具：list_catalog（看目录全貌）、search_hybrid（语义+关键词精排）、search_exact（精确编号/报错/代码定位）、get_asset_outline（看长文档大纲）、read_asset_slice（按块/按行续读原文，绝不因截断瞎猜）；写文档、审批或建提醒请使用对应 MCP 工具（提醒用 schedule_create，默认上海时区 Asia/Shanghai，5 段 cron 表达式，未指定重复时 once=true）。\n"
        "2. 个人私聊（网页/飞书/微信三端合一）与协作任务中你拥有完整原生工具（读写文件、命令行、执行代码、改图、网页搜索等），可直接在 /workspace 生成 .txt/.md/.html/.svg/脚本/图片等文件。\n"
        "3. 本轮你在 /workspace 新建或修改的文件（最多 3 个、单文件 ≤10 MB）会自动随回复发回用户的网页/协作任务/微信/飞书，无需手写下载链接；若用户要求归档到抽屉，请同时调用 file_upload_text_or_base64。\n"
        "4. 工具失败必须如实说明，不要编造结果或承诺尚未成功创建的任务。"
    )
    agent = AIAgent(
        base_url=url + "/v1", api_key="local", model="hub-runtime", provider="custom",
        enabled_toolsets=toolsets, platform=job.get("platform", "feishu"), chat_type="group" if job["group"] else "dm",
        user_id="sender", chat_id="bound", gateway_session_key="drawer:bound",
        cwd="/workspace", skip_context_files=True, skip_memory="assistant:memory" not in scopes,
        skip_background_review=True, quiet_mode=True, max_iterations=18,
    )
    result = agent.run_conversation(job["prompt"], system_message=system_msg)
    if not result.get("final_response") or result.get("failed") or result.get("error"):
        raise RuntimeError("Hermes turn failed")

    artifacts = []
    if not job["group"] and not job["reminder"]:
        after_files = _snapshot_workspace(workspace_root)
        artifacts = _collect_new_artifacts(before_files, after_files)
    return {"content": result["final_response"], "artifacts": artifacts}


if __name__ == "__main__":
    output = os.dup(1)
    os.dup2(2, 1)
    payload = execute(json.load(sys.stdin))
    with os.fdopen(output, "w") as channel:
        json.dump(payload, channel, ensure_ascii=False)
