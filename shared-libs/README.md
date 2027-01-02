# Shared Libs（无状态共享工具库）

> 原 `packages/` 改名而来。只放无状态工具库（如 `drawer-git-sync/`），禁止依赖 Kernel / Harness / 业务服务任意一层源码或数据库。

## 内容

- `cp_shared/`：无状态共享基础模块（`skill_spec.py` 技能 4 件套与脱敏校验单一真源；`runtime_layers.py` 沙盒/状态存储/Redis Streams 队列基元），被 Kernel / Harness / Hermes 镜像按需引用。
- `drawer-git-sync/`：本地文件与抽屉的同步客户端，含 `desktop_ui.py`、`sync.py` 与单测。

## 验证

```powershell
python -m pytest shared-libs/drawer-git-sync -q
```

## 删除影响

删除 `shared-libs/` 只影响对应客户端同步能力，不影响 Kernel / Harness / 业务服务运行。
