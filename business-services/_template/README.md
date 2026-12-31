# 业务服务模板（_template）

复制本目录为 `business-services/<new_id>/`（目录名 = `module.yaml` 的 `id`），按下表替换占位内容。本目录以下划线开头，不参与 Kernel 注册表扫描。

1. 改 `module.yaml`：`id` / `name` / `table_prefix` / `api_base_url` / `web_entry_url` / `menu` / `permissions` / `delegation_scopes` / `mcp_tools` / `chat_agent` / `events_subscribed`。
2. 改 `api/main.py` 的标题、端口与业务路由，把 `api_base_url` 指向它。
3. 写 `migrations/`：独立 Alembic，`version_table = alembic_version_biz_<new_id>`，表名 `biz_<short>_*`，只连自己的 database。
4. 写 `web/`：独立业务前端；Kernel `web-console` 只按 `web_entry_url` 做薄导航跳转，不要把页面搬进底座。
5. 写 `agent/` 与 `tests/`，并在根 `compose.yaml` 增加该服务（可参考 `massage_store` 样板）。

约束：不 import `app.*`（Kernel / Harness 源码），不直接连接 Kernel 数据库；身份、权限、抽屉、审计、事件通过 Kernel 的内部受权接口校验。
