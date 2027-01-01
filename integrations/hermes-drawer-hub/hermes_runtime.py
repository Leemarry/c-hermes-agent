"""Trusted side of the Hermes execution boundary. Never import agent code here."""
import asyncio
import json
import mimetypes
import tempfile
from pathlib import Path
from uuid import UUID

from egress_proxy import PublicEgressProxyServer
from hermes_mcp_proxy import TrustedMcpProxyServer, validate_context
from runtime_layers import BwrapSandboxRunner, LocalDirStateStore

MAX_ARTIFACT_BYTES = 10 * 1024 * 1024
_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"})
_MIME_DB = mimetypes.MimeTypes(filenames=())


def _guess_mime(filename: str) -> str:
    return _MIME_DB.guess_type(filename)[0] or "application/octet-stream"


def _safe_workspace_file(ws_root: Path, rel_path: str) -> Path | None:
    if not isinstance(rel_path, str):
        return None
    cleaned = rel_path.strip().replace("\\", "/")
    if not cleaned or cleaned.startswith("/") or ".." in cleaned.split("/"):
        return None
    if any(part.startswith(".") for part in cleaned.split("/")):
        return None
    root_resolved = ws_root.resolve()
    target = ws_root / cleaned
    try:
        if target.is_symlink() or not target.is_file():
            return None
        resolved = target.resolve(strict=True)
        resolved.relative_to(root_resolved)
        st = resolved.stat(follow_symlinks=False)
        if not 0 < st.st_size <= MAX_ARTIFACT_BYTES:
            return None
        return resolved
    except (OSError, ValueError):
        return None


class HermesRuntime:
    def __init__(self, data_root, timeout=900, hermes=Path("/opt/hermes"), python_home=None):
        self.store = LocalDirStateStore(Path(data_root))
        self.timeout = timeout
        self.hermes = hermes
        self.python_home = python_home
        self.python = "/opt/python/bin/python3" if python_home else "/usr/local/bin/python3"
        self.locks = {}

    async def capabilities(self):
        if not (self.hermes / "run_agent.py").is_file():
            return {}
        try:
            with tempfile.TemporaryDirectory() as tmp:
                runner = BwrapSandboxRunner(LocalDirStateStore(Path(tmp)), timeout_seconds=20,
                                            hermes=self.hermes, python_home=self.python_home, persistent=())
                code, _, _ = await runner.run("probe", "probe", [self.python, "-I", "-c",
                    "import sys;sys.path.insert(0,'/opt/hermes');"
                    "from run_agent import AIAgent;import mcp;"
                    "from tools.memory_tool_store import MemoryStore;"
                    "from tools.skill_manager_tool import skill_manage;"
                    "from tools.skills_tool import skills_list;"
                    "from tools.mcp.manager import register_mcp_servers"])
                if code == 0:
                    return dict(mcp=True, skill_install=True, memory_write=True)
        except (OSError, ValueError, TimeoutError):
            pass
        return {}

    async def manage(self, tenant_id, mount_id, action, value):
        tenant, mount = str(UUID(tenant_id)), str(UUID(mount_id))
        if action not in ("list", "add", "forget", "uninstall") or not isinstance(value, str) or len(value) > 1000:
            raise ValueError("无效的工位操作")
        async with self.locks.setdefault((tenant, mount), asyncio.Lock()):
            runner = BwrapSandboxRunner(self.store, 40, hermes=self.hermes,
                        entrypoint=Path(__file__).with_name("turn.py"), python_home=self.python_home,
                        persistent=("memories", "skills"))
            code, output, err = await runner.run(tenant, mount, [self.python, "-I", "/opt/turn.py"],
                        stdin=json.dumps(dict(action=action, value=value)).encode())
            if code:
                raise RuntimeError("工位操作未完成")
            return json.loads(output)["content"]

    def read_artifact(self, tenant_id: str, mount_id: str, rel_path: str) -> tuple[bytes, str, str]:
        tenant, mount = str(UUID(tenant_id)), str(UUID(mount_id))
        ws_root = self.store.root(tenant, mount) / "workspace"
        target = _safe_workspace_file(ws_root, rel_path)
        if target is None:
            raise FileNotFoundError("附件不存在或超出允许范围")
        data = target.read_bytes()
        if not 0 < len(data) <= MAX_ARTIFACT_BYTES:
            raise ValueError("附件超过 10 MB 上限")
        mime = _guess_mime(target.name)
        return data, mime, target.name

    async def run_detailed(self, *, tenant_id, context, prompt, hub_url, token, reminder=False) -> dict:
        ctx = validate_context(context)
        mount = str(UUID(ctx["target_mount_id"]))
        tenant = str(UUID(tenant_id))
        if ctx["platform"] not in ("feishu_dm", "feishu_group", "weixin_dm") or not isinstance(prompt, str) or not 0 < len(prompt.strip()) <= 4000:
            raise ValueError("无效的助手请求")
        group = ctx["platform"] == "feishu_group"
        channel_platform = "weixin" if ctx["platform"] == "weixin_dm" else "feishu"
        async with self.locks.setdefault((tenant, mount), asyncio.Lock()):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "hub.sock"
                egress_path = Path(tmp) / "egress.sock"
                proxy = TrustedMcpProxyServer(hub_url, token, ctx, socket_path=str(path), reminder=reminder,
                                              timeout=min(self.timeout, 105))
                egress = None
                try:
                    resolved = await asyncio.to_thread(proxy.forward, {
                        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                        "params": {"name": "steward_resolve_context", "arguments": ctx}})
                    result = resolved["result"]
                    if result.get("isError") is not False:
                        raise PermissionError()
                    access = json.loads(result["content"][0]["text"])
                    if group != (access["mode"] == "group_mode"):
                        raise PermissionError()
                    scopes = [] if group or reminder else access["allowed_extension_slots"]
                    scope_folders = tuple(k for s, k in (("assistant:memory", "memories"), ("assistant:skills", "skills")) if s in scopes)
                    if not group and not reminder:
                        folders = ("workspace", *scope_folders)
                        egress = PublicEgressProxyServer(socket_path=str(egress_path))
                        egress.start()
                    else:
                        folders = scope_folders
                    runner = BwrapSandboxRunner(
                        self.store, self.timeout, hermes=self.hermes,
                        entrypoint=Path(__file__).with_name("turn.py"),
                        proxy_socket=path,
                        egress_socket=egress_path if egress is not None else None,
                        python_home=self.python_home,
                        persistent=folders,
                    )
                    job = dict(prompt=prompt, group=group, platform=channel_platform, scopes=scopes, reminder=reminder)
                    proxy.start()
                    code, output, err = await runner.run(tenant, mount, [self.python, "-I", "/opt/turn.py"],
                                                        stdin=json.dumps(job).encode())
                    if code:
                        raise RuntimeError("沙盒执行失败")
                    parsed = json.loads(output)
                    content = parsed["content"]
                    artifacts = []
                    if not group and not reminder:
                        ws_root = self.store.root(tenant, mount) / "workspace"
                        for rel in (parsed.get("artifacts") or [])[:3]:
                            target = _safe_workspace_file(ws_root, rel)
                            if target is None:
                                continue
                            mime = _guess_mime(target.name)
                            kind = "image" if target.suffix.lower() in _IMAGE_EXTS or mime.startswith("image/") else "file"
                            artifacts.append({
                                "rel_path": rel,
                                "name": target.name,
                                "mime_type": mime,
                                "kind": kind,
                                "size": target.stat(follow_symlinks=False).st_size,
                            })
                    return {"content": content, "artifacts": artifacts}
                finally:
                    if egress is not None:
                        await asyncio.to_thread(egress.close)
                    await asyncio.to_thread(proxy.close)

    async def run(self, *, tenant_id, context, prompt, hub_url, token, reminder=False):
        result = await self.run_detailed(
            tenant_id=tenant_id, context=context, prompt=prompt,
            hub_url=hub_url, token=token, reminder=reminder,
        )
        return result["content"]
