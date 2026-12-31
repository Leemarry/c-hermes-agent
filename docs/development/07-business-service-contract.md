# 开发 07 · 业务服务契约（module.yaml / 换行业 / 目录边界）

> 状态：已落地契约文件与按摩门店独立样板（2026-12-31）｜ 上位依据：[白皮书目录](../whitepaper/README.md) ｜ 最后对齐：2026-12-31
> 目录总图与命名铁律见 [开发 01 · 工程目录与命名](./01-directory-and-naming.md)。

## 7.1 `business-services/<id>/module.yaml`（Kernel 唯一认识的东西）

机器校验规则：`contracts/biz-module.schema.json`；MCP 工具规范：`contracts/mcp-tools.yaml`；事件信封：`contracts/events.schema.json`。

```yaml
id: massage_store                 # 唯一标识；目录名与之一致
name: 按摩门店                     # 菜单显示名
version: 1.0.0
table_prefix: biz_massage_        # 业务表前缀；业务库表名以它开头
api_base_url: http://localhost:8300       # 业务服务 API 根地址
web_entry_url: http://localhost:4300      # Web 底座菜单薄导航跳转地址
icon: building
menu:                             # 菜单项：key / label / icon / permission
  - { key: dashboard, label: 门店运营, icon: LayoutDashboard, permission: biz.massage_store.dashboard }
permissions:                      # 合并进 RBAC 目录，前缀 biz.<id>.*
  - { key: biz.massage_store.read, label: 查看, group: 业务模块 }
delegation_scopes:                # 合并进 Agent 委托域，前缀 biz:<id>:*，默认不勾选
  - { scope_key: biz:massage_store:read, label: 查看, default_enabled: false }
mcp_tools:                        # 声明式 MCP 工具元数据（handler 归业务服务自身）
  - { name: device_lookup, scope_key: biz:massage_store:read, action: read, description: 查询设备 }
chat_agent:                       # 可选：业务 Agent 资产声明，由 Harness 读取
  id: store_ops
  prompt_path: agent/prompt.md
  tools: [device_lookup, ticket_list, ticket_create, inspection_summary]
events_subscribed: []             # 订阅的底座事件类型
agent_assets: { skills: [agent/skills] }
```

Kernel 侧 `kernel/app/biz_registry/loader.py` 启动 / 刷新时只读 `business-services/*/module.yaml`（跳过 `_` 开头目录），不 import 任何业务代码；`visible_biz_modules_for_user()` 输出 `menu` / `api_base_url` / `web_entry_url` 给 `GET /api/v1/system/capabilities` 与 `GET /api/v1/biz-registry/services`。运行中上报可用 `POST /api/v1/biz-registry/services`（`X-Service-Token` + `RegisteredService` 表），当前数据库登记行尚未合并进 loader 运行时缓存（遗留项）。

## 7.2 删掉「银行」换「餐饮」的完整动作（底座零改动）

1. **移除银行**：停掉并删除 `business-services/bank/`（注册表按目录发现，自动不再出现其菜单 / 权限 / 委托域）；归档并删除银行独立数据库。
2. **生成餐饮服务**：复制 `business-services/_template/` 为 `business-services/restaurant/`，改 `module.yaml` 的 `id`、名称、`table_prefix`、`api_base_url`、`web_entry_url`、权限 `biz.restaurant.*`、委托 `biz:restaurant:*`、菜单与 `agent/` 资产；实现自己的 API、独立迁移（`alembic_version_biz_restaurant`）与前端。
3. **独立部署**：在根 `compose.yaml` 增加服务与独立 database（参考 `scripts/postgres-init-service-dbs.sql`），或单独执行 `business-services/restaurant/compose.yaml`（需与 Kernel / Harness 同网络）；前端 `web/` 独立 `npm run build`（Vite，本地 4300，代理 `/api/v1/biz` → 业务 API、其余 `/api/v1` → Kernel；生产前置反代按同路径转发）。
4. **授权**：给角色勾选餐饮权限；在 Web 委托台给助手勾选 `biz:restaurant:*`（默认不勾，Fail-Closed）。
5. **验收**：Kernel / web-console 源码无行业词；空 `business-services/` 时 Kernel 照常导入并通过边界测试；契约测试校验 `module.yaml`；web-console 业务菜单只显示已注册模块并跳转 `web_entry_url`。

## 7.3 必须守住的目录边界

- **底座不认识行业**：`kernel/`、`web-console/` 不得出现 `business-services/` 的 import、`@biz/*` 别名、`sync-biz-registry.mjs` 构建扫描、业务词或业务页面；菜单 / 权限 / 委托 / 工具全走 `biz_registry` 注册表。
- **Harness 不认行业实现**：业务 Agent 的 prompt / skills / 工具声明在 `business-services/<id>/agent/`；Harness 不 import 业务服务、不读业务库。
- **业务服务不碰底座表**：独立进程、独立 database、独立迁移版本表；跨服务只走 HTTP REST / MCP / 事件，无跨库外键与 Join；表名 `biz_<short>_*` 且含 `tenant_id`。身份 / 权限 / 抽屉 / 审计 / 事件通过 Kernel `/api/v1/internal/biz/*`（`X-Service-Token`）与公开 API 校验。
- **共享库不绑层**：`shared-libs/` 只能是无状态纯工具，不 import 三层源码，不含 ORM 模型和业务词。
- **删得掉**：删除任意 `business-services/<id>/` 目录后 Kernel / Harness 构建、启动、测试不受影响；不同企业共用同一套 Kernel / Harness 镜像，只差启用哪些业务服务。
