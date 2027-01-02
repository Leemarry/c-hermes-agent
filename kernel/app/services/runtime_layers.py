"""Per-assistant state, isolated execution and at-least-once job delivery."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from redis.asyncio import Redis


class StateStore(Protocol):
    def root(self, tenant_id: str, assistant_id: str) -> Path: ...
    def ensure(self, tenant_id: str, assistant_id: str) -> Path: ...


class S3MinioStateStore(StateStore, Protocol):
    async def sync_down(self, tenant_id: str, assistant_id: str) -> Path: ...
    async def sync_back(self, tenant_id: str, assistant_id: str) -> None: ...


def _load_default_workspace_quota_bytes() -> int:
    try:
        from app.core.platform_limits import default_limit
        return default_limit('assistant_workspace_quota_mb') * 1024 * 1024
    except Exception:
        pass
    env_mb = os.environ.get('PLATFORM_LIMIT_ASSISTANT_WORKSPACE_QUOTA_MB', '').strip()
    if env_mb.isdigit():
        return max(50, min(10240, int(env_mb))) * 1024 * 1024
    here = Path(__file__).resolve()
    for base in (here.parent, *here.parents, Path('/app'), Path('/opt/bridge')):
        cfg = base / 'config' / 'platform-defaults.json'
        if cfg.is_file():
            try:
                mb = int(json.loads(cfg.read_text(encoding='utf-8'))['limits']['assistant_workspace_quota_mb']['default'])
                return mb * 1024 * 1024
            except Exception:
                break
    return 200 * 1024 * 1024


DEFAULT_WORKSPACE_QUOTA_BYTES = _load_default_workspace_quota_bytes()


@dataclass(frozen=True)
class S3MinioStateStoreImpl:
    """Stateless multi-worker StateStore backed by MinIO/S3 with local cache + symlink & quota guards."""

    cache_root: Path
    bucket: str
    object_client: Any
    prefix: str = 'assistants'
    quota_bytes: int = DEFAULT_WORKSPACE_QUOTA_BYTES

    def _local(self) -> LocalDirStateStore:
        return LocalDirStateStore(self.cache_root)

    def root(self, tenant_id: str, assistant_id: str) -> Path:
        return self._local().root(tenant_id, assistant_id)

    def ensure(self, tenant_id: str, assistant_id: str) -> Path:
        return self._local().ensure(tenant_id, assistant_id)

    def _object_prefix(self, tenant_id: str, assistant_id: str) -> str:
        self.root(tenant_id, assistant_id)
        return f'{self.prefix.strip("/")}/{tenant_id}/{assistant_id}/'

    async def sync_down(self, tenant_id: str, assistant_id: str) -> Path:
        base = self.ensure(tenant_id, assistant_id)
        obj_prefix = self._object_prefix(tenant_id, assistant_id)
        keys = await asyncio.to_thread(self.object_client.list_keys, self.bucket, obj_prefix)
        for key in keys:
            rel = str(key)[len(obj_prefix):].lstrip('/')
            if not rel or '..' in rel.split('/'):
                continue
            target = (base / rel).resolve()
            if not str(target).startswith(str(base.resolve())):
                continue
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            data = await asyncio.to_thread(self.object_client.get_bytes, self.bucket, key)
            target.write_bytes(data)
        return base

    async def sync_back(self, tenant_id: str, assistant_id: str) -> None:
        base = self.ensure(tenant_id, assistant_id)
        if _dir_size_bytes(base, self.quota_bytes) > self.quota_bytes:
            raise ValueError('助手状态目录超过配额上限，拒绝同步回对象存储')
        obj_prefix = self._object_prefix(tenant_id, assistant_id)
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            dirnames[:] = [d for d in dirnames if not (Path(dirpath) / d).is_symlink()]
            for fname in filenames:
                fp = Path(dirpath) / fname
                if fp.is_symlink() or not fp.is_file():
                    continue
                rel = fp.relative_to(base).as_posix()
                await asyncio.to_thread(
                    self.object_client.put_bytes,
                    self.bucket,
                    f'{obj_prefix}{rel}',
                    fp.read_bytes(),
                )


@dataclass(frozen=True)
class LocalDirStateStore:
    data_root: Path

    def root(self, tenant_id: str, assistant_id: str) -> Path:
        path = self.data_root.resolve()
        for key in (tenant_id, assistant_id):
            if not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', key):
                raise ValueError('租户或助手标识不合法')
            path /= key
            if path.is_symlink() or path.resolve() != path:
                raise ValueError('助手目录不允许使用链接')
        return path

    def ensure(self, tenant_id: str, assistant_id: str) -> Path:
        path = self.root(tenant_id, assistant_id)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.mkdir(mode=0o700, exist_ok=True)
        for name in ('.hermes', '.skillhub', 'uploads'):
            child = path / name
            if child.is_symlink() or child.resolve() != child:
                raise ValueError('助手工作目录不允许使用链接')
            child.mkdir(mode=0o700, exist_ok=True)
        return path


class SandboxRunner(Protocol):
    async def run(self, tenant_id: str, assistant_id: str, argv: list[str], *,
                  stdin: bytes = b'') -> tuple[int, str, str]: ...


class GVisorDockerRunner(SandboxRunner, Protocol):
    image: str


class MicroVMRunner(SandboxRunner, Protocol):
    kernel: Path


def _dir_size_bytes(root: Path, limit: int) -> int:
    """Compute regular-file byte total without following symlinks; stop early once above limit."""
    total = 0
    if not root.exists():
        return 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if not (Path(dirpath) / d).is_symlink()]
        for fname in filenames:
            fp = Path(dirpath) / fname
            try:
                if fp.is_symlink():
                    continue
                total += fp.stat(follow_symlinks=False).st_size
                if total > limit:
                    return total
            except OSError:
                continue
    return total


@dataclass(frozen=True)
class BwrapSandboxRunner:
    state_store: StateStore
    timeout_seconds: int = 900
    hermes: Path | None = None
    entrypoint: Path | None = None
    proxy_socket: Path | None = None
    egress_socket: Path | None = None
    python_home: Path | None = None
    persistent: tuple[str, ...] | None = None
    workspace_quota_bytes: int = DEFAULT_WORKSPACE_QUOTA_BYTES
    cpu_seconds_limit: int = 300
    memory_limit_mb: int = 1536
    pids_limit: int = 128
    enforce_rlimits: bool = False

    def resource_limit_prefix(self) -> list[str]:
        """Optional Linux per-sandbox resource cap wrapper (cgroups v2 systemd-run or prlimit)."""
        if not self.enforce_rlimits:
            return []
        prlimit_bin = shutil.which('prlimit')
        if prlimit_bin:
            mem_bytes = max(128, int(self.memory_limit_mb)) * 1024 * 1024
            cpu_sec = max(10, int(self.cpu_seconds_limit))
            return [
                prlimit_bin,
                f'--cpu={cpu_sec}',
                f'--as={mem_bytes}',
                f'--nproc={max(16, int(self.pids_limit))}',
                '--',
            ]
        return []

    def command(self, tenant_id: str, assistant_id: str, argv: list[str]) -> list[str]:
        if not argv or not all(isinstance(a, str) and a and '\x00' not in a for a in argv):
            raise ValueError('沙盒命令不合法')
        if self.timeout_seconds <= 0:
            raise ValueError('任务超时应大于零')
        root = self.state_store.ensure(tenant_id, assistant_id)
        # Each task owns a new user namespace. The host never runs a task as root.
        uid = str(10001 + int(hashlib.sha256(f'{tenant_id}/{assistant_id}'.encode()).hexdigest()[:7], 16))
        cmd = [shutil.which('bwrap') or '/usr/bin/bwrap', '--die-with-parent', '--new-session',
               '--unshare-user', '--uid', uid, '--gid', uid, '--unshare-pid', '--unshare-net',
               '--unshare-ipc', '--unshare-uts', '--cap-drop', 'ALL', '--clearenv',
               '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp', '--dir', '/run']
        for folder in ('/usr/bin', '/usr/lib', '/usr/lib64', '/usr/local/bin', '/usr/local/lib',
                       '/usr/share/zoneinfo', '/usr/share/ca-certificates', '/etc/ssl/certs',
                       '/lib', '/lib64', '/bin'):
            if Path(folder).exists():
                cmd.extend(['--ro-bind', folder, folder])
        if Path('/etc/ssl/openssl.cnf').is_file():
            cmd.extend(['--ro-bind', '/etc/ssl/openssl.cnf', '/etc/ssl/openssl.cnf'])
        for source, target in ((self.hermes, '/opt/hermes'), (self.entrypoint, '/opt/turn.py'),
                               (self.python_home, '/opt/python'), (self.proxy_socket, '/run/hub.sock'),
                               (self.egress_socket, '/run/egress.sock')):
            if source is not None:
                cmd.extend(['--ro-bind', str(source.resolve(strict=True)), target])
        path_val = '/opt/python/bin:/usr/local/bin:/usr/bin:/bin' if self.python_home else '/usr/local/bin:/usr/bin:/bin'
        for key, value in {'HOME': '/workspace', 'HERMES_HOME': '/workspace/.hermes',
                           'PATH': path_val, 'LANG': 'C.UTF-8',
                           'SSL_CERT_DIR': '/etc/ssl/certs',
                           'SSL_CERT_FILE': '/etc/ssl/certs/ca-certificates.crt',
                           'PYTHONDONTWRITEBYTECODE': '1'}.items():
            cmd.extend(['--setenv', key, value])
        if self.persistent is None:
            cmd.extend(['--bind', str(root), '/workspace'])
        else:
            valid_persistent = ('memories', 'skills', 'workspace')
            for name in self.persistent:
                if name not in valid_persistent:
                    raise ValueError('未知助手状态目录')
            if 'workspace' in self.persistent:
                ws_dir = root / 'workspace'
                if ws_dir.is_symlink() or ws_dir.resolve() != ws_dir:
                    raise ValueError('助手工作目录不允许使用链接')
                ws_dir.mkdir(mode=0o700, exist_ok=True)
                if _dir_size_bytes(ws_dir, self.workspace_quota_bytes) > self.workspace_quota_bytes:
                    raise ValueError('助手工作区超过 200 MB 配额上限，请先清理不需要的文件')
                cmd.extend(['--bind', str(ws_dir), '/workspace', '--tmpfs', '/workspace/.hermes'])
            else:
                cmd.extend(['--tmpfs', '/workspace', '--dir', '/workspace/.hermes'])
            for name in self.persistent:
                if name == 'workspace':
                    continue
                folder = root / '.hermes' / name
                if folder.is_symlink() or folder.resolve() != folder:
                    raise ValueError('私有状态不允许链接')
                folder.mkdir(mode=0o700, exist_ok=True)
                cmd.extend(['--bind', str(folder), '/workspace/.hermes/' + name])
        return [*self.resource_limit_prefix(), *cmd, '--chdir', '/workspace', '--', *argv]

    async def run(self, tenant_id: str, assistant_id: str, argv: list[str], *,
                  stdin: bytes = b'') -> tuple[int, str, str]:
        cmd = self.command(tenant_id, assistant_id, argv)
        if hasattr(os, 'geteuid') and os.geteuid() == 0:
            raise PermissionError('必须使用非特权的运行时账户')
        proc = await asyncio.create_subprocess_exec(*cmd, env={}, close_fds=True, stdin=asyncio.subprocess.PIPE,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            async def read_limited(stream, limit):
                data = bytearray()
                while chunk := await stream.read(16384):
                    if len(data) + len(chunk) > limit:
                        raise ValueError('沙盒输出超过限制')
                    data.extend(chunk)
                return bytes(data)

            async def communicate():
                proc.stdin.write(stdin)
                proc.stdin.close()
                return await asyncio.gather(read_limited(proc.stdout, 1048576),
                                            read_limited(proc.stderr, 262144), proc.wait())

            out, err, _ = await asyncio.wait_for(communicate(), self.timeout_seconds)
        except BaseException:
            if proc.returncode is None:
                proc.kill()
            await proc.communicate()
            raise
        return proc.returncode, out.decode(errors='replace'), err.decode(errors='replace')


class JobQueue(Protocol):
    async def enqueue(self, stream: str, payload: dict[str, Any], *, message_id: str) -> str: ...
    async def consume(self, stream: str, consumer: str, handle) -> bool: ...


@dataclass
class RedisStreamsJobQueue:
    redis: Redis
    group: str = 'assistant-workers'
    retry_ms: int = 960000
    max_attempts: int = 3

    async def enqueue(self, stream: str, payload: dict[str, Any], *, message_id: str) -> str:
        if not stream or not message_id or stream.startswith('internal:'):
            raise ValueError('队列或事件标识不合法')
        # Persist dedupe marker and XADD atomically, including on producer retries.
        key = stream + ':once:' + hashlib.sha256(message_id.encode()).hexdigest()
        return await self.redis.eval("""
            local prior = redis.call('GET', KEYS[2])
            if prior then return prior end
            local id = redis.call('XADD', KEYS[1], '*', 'body', ARGV[1])
            redis.call('SET', KEYS[2], id, 'EX', 172800)
            return id
        """, 2, stream, key, json.dumps(payload, ensure_ascii=False))

    async def consume(self, stream: str, consumer: str, handle) -> bool:
        from redis.exceptions import ResponseError
        try:
            await self.redis.xgroup_create(stream, self.group, id='0', mkstream=True)
        except ResponseError as exc:
            if 'BUSYGROUP' not in str(exc):
                raise
        claimed = await self.redis.xautoclaim(stream, self.group, consumer, self.retry_ms, '0-0', count=1)
        rows = claimed[1]
        if not rows:
            result = await self.redis.xreadgroup(self.group, consumer, {stream: '>'}, count=1, block=1000)
            if not result:
                return False
            rows = result[0][1]
        key, fields = rows[0]
        pending = await self.redis.xpending_range(stream, self.group, key, key, 1)
        if not pending:
            return False
        pipe = self.redis.pipeline(transaction=True)
        try:
            await handle(json.loads(fields['body']), key)
        except Exception as exc:
            if pending[0]['times_delivered'] < self.max_attempts:
                raise
            pipe.xadd(stream + ':dead', {'original': key, 'body': fields['body'], 'reason': type(exc).__name__})
        pipe.xack(stream, self.group, key)
        pipe.xdel(stream, key)
        await pipe.execute()
        return True
