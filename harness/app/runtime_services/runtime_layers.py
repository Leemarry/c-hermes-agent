"""State store, sandbox runner and job queue abstractions owned by Harness."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


class StateStore(Protocol):
    def root(self, tenant_id: str, mount_id: str) -> Path: ...
    def ensure(self, tenant_id: str, mount_id: str) -> Path: ...


class LocalDirStateStore:
    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir).resolve()

    def root(self, tenant_id: str, mount_id: str) -> Path:
        safe_t = ''.join(c for c in tenant_id if c.isalnum() or c in ('-', '_')) or 'default'
        safe_m = ''.join(c for c in mount_id if c.isalnum() or c in ('-', '_')) or 'mount'
        target = (self.base_dir / safe_t / safe_m).resolve()
        if not str(target).startswith(str(self.base_dir)):
            raise ValueError('State path escapes base directory')
        return target

    def ensure(self, tenant_id: str, mount_id: str) -> Path:
        path = self.root(tenant_id, mount_id)
        path.mkdir(parents=True, exist_ok=True)
        return path


@dataclass(frozen=True)
class SandboxResult:
    exit_code: int
    stdout: str
    stderr: str


class SandboxRunner(Protocol):
    async def run(self, argv: list[str], *, cwd: Path, timeout_seconds: int = 30) -> SandboxResult: ...


class JobQueue(Protocol):
    async def enqueue(self, stream: str, payload: dict[str, Any]) -> str: ...
