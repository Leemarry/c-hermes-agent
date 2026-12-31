# Kernel（企业底座）

> 属于「① 企业底座 Kernel」层：唯一数据与权限真相源。原 `backend/` 改名而来（`app/` 包名与 Docker `WORKDIR /app` 保持不变）。

- **负责**：租户 / 空间 / 个人盘 / 部门 / 小组、文件 / 版本 / `origin_id` 血缘、ACL 与 Web 委托、配额、只增审计、检索 / Wiki、MCP 网关与隐私出口闸门、模型管理台（`is_local_private`）、业务服务注册表 `app/biz_registry/`。
- **不负责**：同进程执行业务模块（`biz_host` 已删除）；业务表；业务页面。
- **现状（2026-12-31）**：`biz_registry` 从 `business-services/*/module.yaml` 只读发现，提供 `/api/v1/biz-registry/services` 与内部受权桥 `/api/v1/internal/biz/*`、`/api/v1/internal/harness/model-config`。旧 Harness 路由（`chat` / `stewards` / `agents_hub` / `channel_runtime` / `skill_library`）与服务仍暂留 Kernel 作为过渡兼容，尚未全部迁出，详见 [`docs/development/09-handover.md`](../docs/development/09-handover.md)。

## 运行与验证

```powershell
# 依赖已在 kernel\.venv；测试只允许连库名含 test 的专用测试库
kernel\.venv\Scripts\python.exe -m pytest kernel/tests/test_biz_boundary.py -q
kernel\.venv\Scripts\python.exe -m pytest kernel/tests -q
```

Docker 构建上下文为仓库根，`dockerfile: kernel/Dockerfile`。服务端口 `8000`，健康检查 `GET /healthz`。

## 删除影响

Kernel 是整个平台底座，不可删除。删除 `harness/`、`business-services/`、`web-console/` 不影响 Kernel 导入与边界测试（已在独立副本验证）。注意：`kernel/alembic/versions/` 禁止出现 `biz_` 前缀表/版本表；源码禁止出现行业业务词。
