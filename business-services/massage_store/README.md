# 门店运营业务服务（`business-services/massage_store`）

> 属于「③ 企业业务服务」层：第一个独立样板。目录名 = `module.yaml` 的 `id`，整目录可删可换；Kernel / Harness / web-console 源码不出现本服务业务词，也不 import 本目录。

## 独立部署件

- `api/`：独立 FastAPI（`api.main:app`，端口 `8300`，挂载前缀 `/api/v1/biz/massage_store`），健康检查 `GET /healthz`；`api/deps.py` 只提取 Bearer 凭证，`api/service.py` 每次请求只调一次 Kernel `POST /api/v1/internal/biz/context`（`X-Service-Token`）拿用户、权限、抽屉 ACL 与可选委托 `grant_id`，之后请求内复用；`api/kernel_client.py` 走 Kernel `/api/v1/internal/biz/*`（`X-Service-Token`）做用户/抽屉/资产校验、审计、事件与门店抽屉开通；`HarnessClient` 走 Harness `/api/v1/chat/ask` 做 AI 排查。
- `migrations/`：独立 Alembic，版本表 `alembic_version_biz_massage_store`，数据库 `DATABASE_URL` 默认 `...@db:5432/drawer_hub_massage`；表名 `biz_massage_*`，无跨库外键。
- `web/`：独立 Vite + React 前端（Dashboard / Devices / Inspections / Therapists / Tickets），自带 `package.json` / `tsconfig.json` / `vite.config.ts`，不依赖 `web-console` 的 `@/lib/api`、`@/biz/types`；本地 `npm run dev` 默认端口 `4300`，并把 `/api/v1/biz` 代理到 `8300`、其余 `/api/v1` 代理到 `8100`。`npm run build` 输出 `dist/`（可用 `VITE_OUT_DIR` 覆盖输出目录）。
- `agent/`：`prompt.md`、`tools.py`、`skills/`（由 Harness 读取与调用）。
- `module.yaml`：向 Kernel 注册的元数据（菜单、权限、委托域、4 个 MCP 工具声明、`chat_agent`、`api_base_url`、`web_entry_url`）。
- `Dockerfile`、`compose.yaml`、`requirements.txt`、`alembic.ini`、`pytest.ini`。

## 接口

- REST：`/api/v1/biz/massage_store/` 下的 stores / devices / tickets / inspections / therapists / dashboard。
- MCP 工具声明：`massage_device_lookup`、`massage_ticket_list`、`massage_ticket_create`、`massage_inspection_summary`（由 Kernel 网关鉴权并派发到 `api_base_url`）。
- 业务 Agent：`store_ops`，声明在 `module.yaml` 的 `chat_agent`。

## 数据表（前缀 `biz_massage_`，独立迁移表 `alembic_version_biz_massage_store`）

- `biz_massage_store`：门店档案，`drawer_id` 与底座抽屉 1:1 绑定（租户内唯一）。
- `biz_massage_device`：设备台账，`code` 租户内唯一。
- `biz_massage_repair_ticket`：报修工单（`open -> assigned -> resolved -> closed`），含 `ai_suggestion`。
- `biz_massage_inspection`：门店巡检记录（4 类模板）。
- `biz_massage_therapist`：技师档案。

## 测试

```powershell
# 在仓库根用 kernel 的 venv：
kernel\.venv\Scripts\python.exe -m pytest business-services/massage_store/tests -q

# 独立前端构建（在 business-services/massage_store/web/ 下）
npm install
npm run build
```

当前默认运行契约单测 `test_contract_unit.py` 与独立 app 测试 `test_standalone_app.py`（共 8 passed）。旧 5 个同进程集成测试（`test_ai_triage` / `test_isolation` / `test_mcp_delegation` / `test_module_switch` / `test_state_machine`）需要真实 Kernel/Harness 与专用 test 数据库，未设 `RUN_BUSINESS_INTEGRATION=1` 时被 `conftest.py` 忽略，尚未移植（见交接文档）。
