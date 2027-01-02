"""State store, sandbox runner and job queue owned by Harness (delegated to shared-libs/cp_shared)."""
from __future__ import annotations

import sys
from pathlib import Path


def _ensure_shared_libs_path() -> None:
    here = Path(__file__).resolve()
    for base in (*here.parents, Path('/app')):
        cand = base / 'shared-libs'
        if (cand / 'cp_shared').is_dir():
            if str(cand) not in sys.path:
                sys.path.insert(0, str(cand))
            return
        if (base / 'cp_shared').is_dir():
            if str(base) not in sys.path:
                sys.path.insert(0, str(base))
            return


_ensure_shared_libs_path()

from cp_shared.runtime_layers import (  # noqa: E402
    DEFAULT_WORKSPACE_QUOTA_BYTES,
    BwrapSandboxRunner,
    GVisorDockerRunner,
    JobQueue,
    LocalDirStateStore,
    MicroVMRunner,
    RedisStreamsJobQueue,
    S3MinioStateStore,
    S3MinioStateStoreImpl,
    SandboxRunner,
    StateStore,
)

__all__ = [
    'DEFAULT_WORKSPACE_QUOTA_BYTES',
    'BwrapSandboxRunner',
    'GVisorDockerRunner',
    'JobQueue',
    'LocalDirStateStore',
    'MicroVMRunner',
    'RedisStreamsJobQueue',
    'S3MinioStateStore',
    'S3MinioStateStoreImpl',
    'SandboxRunner',
    'StateStore',
]
