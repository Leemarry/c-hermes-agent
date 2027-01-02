"""Trusted side of the Hermes execution boundary. Never import agent code here."""
import asyncio
from collections import deque
from contextlib import asynccontextmanager
import json
import mimetypes
import os
import secrets
import tempfile
from pathlib import Path
from uuid import UUID

from egress_proxy import PublicEgressProxyServer
from hermes_mcp_proxy import TrustedMcpProxyServer, validate_context
from runtime_layers import BwrapSandboxRunner, LocalDirStateStore

from platform_limits import default_limit

MAX_ARTIFACT_BYTES = default_limit('max_runtime_artifact_mb', 10) * 1024 * 1024
_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"})
_MIME_DB = mimetypes.MimeTypes(filenames=())
ALLOWED_PLATFORMS = frozenset({"feishu_dm", "feishu_group", "weixin_dm", "web_dm", "collab_task"})
_CHANNEL_PLATFORM_MAP = {
    "weixin_dm": "weixin",
    "web_dm": "web",
    "collab_task": "collab",
}
_REDIS_UNLOCK_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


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


class FairAssistantQueue:
    """Bounded concurrency slot pool with per-assistant round-robin fairness.

    Prevents a single heavy user from starving other employees when 80-200 users
    run sandbox turns simultaneously.
    """

    def __init__(self, max_concurrent: int = 8) -> None:
        self.max_concurrent = max(1, int(max_concurrent))
        self._active = 0
        self._order: deque[str] = deque()
        self._queues: dict[str, deque[asyncio.Future[None]]] = {}

    def pending_count(self) -> int:
        return sum(len(q) for q in self._queues.values())

    @asynccontextmanager
    async def slot(self, fairness_key: str):
        if self._active < self.max_concurrent and not self._order:
            self._active += 1
        else:
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[None] = loop.create_future()
            bucket = self._queues.get(fairness_key)
            if bucket is None:
                bucket = deque()
                self._queues[fairness_key] = bucket
                self._order.append(fairness_key)
            bucket.append(fut)
            try:
                await fut
            except BaseException:
                if fut in bucket:
                    bucket.remove(fut)
                if not bucket:
                    self._queues.pop(fairness_key, None)
                    try:
                        self._order.remove(fairness_key)
                    except ValueError:
                        pass
                raise
        try:
            yield
        finally:
            self._release()

    def _release(self) -> None:
        while self._order:
            key = self._order.popleft()
            bucket = self._queues.get(key)
            if not bucket:
                self._queues.pop(key, None)
                continue
            fut = bucket.popleft()
            if bucket:
                self._order.append(key)
            else:
                self._queues.pop(key, None)
            if not fut.done():
                fut.set_result(None)
                return
        self._active = max(0, self._active - 1)


class DistributedAssistantLock:
    """Per-assistant mutual exclusion across workers (Redis lock when REDIS_URL is set, local Lock otherwise)."""

    def __init__(self, redis_url: str = "", ttl_seconds: int = 960) -> None:
        self.redis_url = (redis_url or "").strip()
        self.ttl_ms = max(30, int(ttl_seconds)) * 1000
        self._local_locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._redis = None

    def _get_redis(self):
        if not self.redis_url:
            return None
        if self._redis is None:
            try:
                import redis.asyncio as aioredis
                self._redis = aioredis.from_url(self.redis_url, decode_responses=True)
            except Exception:
                return None
        return self._redis

    @asynccontextmanager
    async def acquire(self, tenant_id: str, mount_id: str):
        local = self._local_locks.setdefault((tenant_id, mount_id), asyncio.Lock())
        async with local:
            client = self._get_redis()
            if client is None:
                yield
                return
            lock_key = f"lock:assistant:{tenant_id}:{mount_id}"
            token = secrets.token_hex(16)
            acquired = False
            try:
                while True:
                    ok = await client.set(lock_key, token, nx=True, px=self.ttl_ms)
                    if ok:
                        acquired = True
                        break
                    await asyncio.sleep(0.15)
            except Exception:
                # If Redis is transiently unreachable, keep local per-process mutual exclusion.
                yield
                return
            try:
                yield
            finally:
                if acquired:
                    try:
                        await client.eval(_REDIS_UNLOCK_LUA, 1, lock_key, token)
                    except Exception:
                        pass


class HermesRuntime:
    def __init__(
        self,
        data_root,
        timeout=900,
        hermes=Path("/opt/hermes"),
        python_home=None,
        *,
        max_concurrent: int | None = None,
        redis_url: str | None = None,
        enforce_rlimits: bool = True,
    ):
        self.store = LocalDirStateStore(Path(data_root))
        self.timeout = timeout
        self.hermes = hermes
        self.python_home = python_home
        self.python = "/opt/python/bin/python3" if python_home else "/usr/local/bin/python3"
        self.locks = {}
        env_conc = int(os.getenv("HERMES_MAX_CONCURRENT_TURNS", "8") or "8")
        self.fair_queue = FairAssistantQueue(max_concurrent if max_concurrent is not None else env_conc)
        self.dist_lock = DistributedAssistantLock(
            redis_url if redis_url is not None else os.getenv("REDIS_URL", ""),
            ttl_seconds=timeout + 60,
        )
        self.enforce_rlimits = enforce_rlimits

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
        async with self.dist_lock.acquire(tenant, mount):
            runner = BwrapSandboxRunner(self.store, 40, hermes=self.hermes,
                        entrypoint=Path(__file__).with_name("turn.py"), python_home=self.python_home,
                        persistent=("memories", "skills"), enforce_rlimits=self.enforce_rlimits)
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
        if ctx["platform"] not in ALLOWED_PLATFORMS or not isinstance(prompt, str) or not 0 < len(prompt.strip()) <= 4000:
            raise ValueError("无效的助手请求")
        group = ctx["platform"] == "feishu_group"
        channel_platform = _CHANNEL_PLATFORM_MAP.get(ctx["platform"], "feishu")
        fairness_key = f"{tenant}:{mount}"
        async with self.fair_queue.slot(fairness_key):
            async with self.dist_lock.acquire(tenant, mount):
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
                            enforce_rlimits=self.enforce_rlimits,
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
