"""Trusted side of the Hermes execution boundary. Never import agent code here."""
import asyncio
import json
import tempfile
from pathlib import Path
from uuid import UUID

from hermes_mcp_proxy import TrustedMcpProxyServer, validate_context
from runtime_layers import BwrapSandboxRunner, LocalDirStateStore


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

    async def run(self, *, tenant_id, context, prompt, hub_url, token, reminder=False):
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
                proxy = TrustedMcpProxyServer(hub_url, token, ctx, socket_path=str(path), reminder=reminder,
                                              timeout=min(self.timeout, 105))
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
                    folders = tuple(k for s, k in (("assistant:memory", "memories"), ("assistant:skills", "skills")) if s in scopes)
                    runner = BwrapSandboxRunner(self.store, self.timeout, hermes=self.hermes,
                                entrypoint=Path(__file__).with_name("turn.py"), proxy_socket=path,
                                python_home=self.python_home, persistent=folders)
                    job = dict(prompt=prompt, group=group, platform=channel_platform, scopes=scopes, reminder=reminder)
                    proxy.start()
                    code, output, err = await runner.run(tenant, mount, [self.python, "-I", "/opt/turn.py"],
                                                        stdin=json.dumps(job).encode())
                    if code:
                        raise RuntimeError("沙盒执行失败")
                    return json.loads(output)["content"]
                finally:
                    await asyncio.to_thread(proxy.close)
