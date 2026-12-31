# 业务服务集合（business-services）

> 属于「③ 企业业务服务」层：一个行业一个独立服务，独立数据库、独立迁移、独立 API 与前端；与 Kernel / Harness 只走 HTTP REST / MCP / 事件，不共享数据库、不跨层外键、不 import 对方内部模块。

当前样板：`massage_store/`（按摩门店），目录名即 `module.yaml` 的 `id`。

## 每个服务的固定八件套

| 路径 | 作用 |
| --- | --- |
| `README.md` | 服务定位、启动与测试命令、删除影响 |
| `module.yaml` | 向 Kernel 注册的元数据：id / name / version / table_prefix / api_base_url / web_entry_url / menu / permissions / delegation_scopes / mcp_tools / chat_agent / events_subscribed / agent_assets |
| `compose.yaml` · `Dockerfile` | 独立部署入口（外部需可达 Kernel 与 Harness） |
| `api/` | 独立 FastAPI：router / service / models / schemas / kernel_client / deps |
| `migrations/` | 独立 Alembic 迁移，版本表 `alembic_version_biz_<id>`，表名 `biz_<short>_*` |
| `web/` | 独立业务前端页面（不打包进 `web-console`） |
| `agent/` | prompt / skills / tools 声明（由 Harness 调用） |
| `tests/` | 契约单测 + 独立服务测试 |

## 五步换行业（例如删按摩门店换餐饮）

1. 删除 `business-services/massage_store/`（Kernel 注册表按目录动态发现，删掉即不再注册其权限 / 菜单 / 工具）。
2. 复制 `business-services/_template/` 为 `business-services/<new_id>/`，目录名与 `module.yaml` 的 `id` 一致。
3. 改 `<new_id>/module.yaml` 的名称、表前缀、端口、菜单、权限、委托域、MCP 工具、事件订阅与 `api_base_url` / `web_entry_url`。
4. 在 `api/` / `migrations/` / `web/` / `agent/` 写该行业业务与独立迁移（外键只在本库；用户/抽屉/权限/审计通过 Kernel 的 `/api/v1/internal/biz/*` 与公开 API 校验）。
5. 在根 `compose.yaml` 增加该服务与独立 database 初始化（参考 `scripts/postgres-init-service-dbs.sql`），启动后查看 `GET /api/v1/biz-registry/services` 是否发现。

> 业务服务整目录删除不影响 Kernel / Harness。`_template/` 以下划线开头，不参与注册表扫描。
