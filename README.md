# 企业抽屉式知识协同中枢

本项目是**通用企业知识协同与 AI Agent 底座**：把企业文件柜（空间）、SQL 层实时权限隔离、千万级可插拔混合知识检索、PR/Issue 式审批与协作、不可变 `origin_id` 版本血缘审计、200 轮安全压缩与满血开源 AI 助手能力放在清晰隔离的多层架构中；行业专属能力（如按摩门店、餐饮、银行等）作为**独立业务服务**放在 `business-services/<id>/`，独立库、独立 API、独立页面，严禁携带底座或调度层代码，可整目录替换。

项目大方向、四层职责分工、领域模型与安全红线见 **项目白皮书 [`docs/whitepaper/`](docs/whitepaper/README.md)**（v5.3，未经用户确认不得修改）；详细需求、契约、架构蓝图与交接见 **[`docs/development/`](docs/development/README.md)**（当前总计划见 **[开发 32](docs/development/32-master-product-and-engineering-plan.md)**，已验收架构蓝图见 **[开发 31](docs/development/31-enterprise-harness-memory-retrieval-and-acl-ux.md)**）；开发与 AI 编码代理守则见 **[AGENTS.md](AGENTS.md)**；文档总入口见 [docs/README.md](docs/README.md)。

## 四层清晰分工

| 层 | 目录 | 核心职责 |
| --- | --- | --- |
| ① 企业底座 Kernel | `kernel/` | 唯一数据、权限与千万级知识索引真相源：租户、空间、SQL 层实时 ACL、配额、`origin_id` 血缘、只增审计、可插拔混合检索（`SearchBackend`：`pgvector` 1024 维 HNSW + `pg_trgm` + RRF + 精排 / 千万级外置集群契约）、5 个只读隐私闸门 MCP/HTTP 检索工具、预检接口 `validate-refs`、模型管理台（含 `rerank` 与多 Key 轮询）、业务服务注册表 |
| ② 平台薄调度壳 Harness | `harness/` | 保持极薄的独立 FastAPI 服务（8200，独立库 `drawer_hub_harness`）：团队多任务 DAG 编排（LangGraph + Postgres 检查点）、两车道路由（快问零沙盒快车道 / 我的助手与协作干活经 `HermesAgentAdapter` 派单给满血开源 Hermes）、200 轮 5 槽位结构化压缩 + 工具载荷脱壳 + 每轮开窗前 ACL/版本核验 |
| ③ 开源满血执行栈 Hermes | `integrations/hermes-drawer-hub/` + `vendor/hermes-agent/` | 原版只读挂入、零魔改：统一承接「我的助手」（网页 / 飞书 / 微信三端合一）与「协作任务干活」，单服务共享 + 按轮瞬时 `bwrap` 隔离沙盒（公网代理、物理断内网、cgroups/prlimit 资源上限）、公平并发队列、Redis 分布式锁与可插拔 `S3MinioStateStore` |
| ④ 独立企业业务服务 | `business-services/<id>/` | 每行业独立 FastAPI + 独立库 + 独立迁移 + 独立前端；样板 `massage_store/`（8300，`drawer_hub_massage`），零跨层 import |
| 底座工作台前端 | `web-console/` | Next.js 底座工作台：统一对话、协作任务、空间文件与三档一勾即用 + 折叠高级微调授权；业务菜单薄跳转 `web_entry_url` |
| 契约 / 工具 | `contracts/` · `shared-libs/` | 跨服务 JSON Schema / MCP / 事件契约；无状态客户端（`drawer-git-sync`） |

## 目录导航

| 路径 | 用途 |
| --- | --- |
| [`docs/whitepaper/`](docs/whitepaper/README.md) | **项目白皮书（01–09，未经用户确认不得修改）**：定位、领域模型、三层/四层架构、安全红线、开发总则、路线、术语、理解图、UI 语言 |
| [`docs/development/`](docs/development/README.md) | **开发文档**：目录命名、领域展开、业务服务契约、交接（09）、AI 代码地图（11）、UI 设计系统（13）、功能锁台账（25）、已验收架构蓝图（31）、当前总计划（32） |
| [`kernel/`](kernel/README.md) | 企业底座 Kernel |
| [`harness/`](harness/README.md) | 独立薄调度壳 Harness |
| [`web-console/`](web-console/README.md) | 底座 Web 工作台 |
| [`business-services/`](business-services/README.md) | 行业业务服务集合（`_template/` 脚手架、`massage_store/` 样板） |
| [`contracts/`](contracts/README.md) | `biz-module.schema.json` · `mcp-tools.yaml` · `events.schema.json` · `collab-contracts-spec.md` |
| [`shared-libs/drawer-git-sync/`](shared-libs/README.md) | 抽屉 Git 同步客户端 |
| [`integrations/`](integrations/README.md) | 开源 Hermes 安全外壳与飞书/个人微信桥接 |
| `agent-kit/` · `desktop/` · `scripts/` · `tools/` · `vendor/hermes-agent/` | 接入套件 / 桌面壳 / 验证脚本 / 工具 / 上游只读子模块 |

## 开发与验证

```powershell
# 全量 13 档一键回归（兼容 Windows PowerShell 5.1 与 7+；需真实 *_test PG + Redis >= 5.0）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\verify-all.ps1

# 本机启动整套服务（可选 --profile hermes-agent 启动满血沙盒桥）
docker compose up -d --build
docker compose --profile hermes-agent up -d --build
docker compose config -q

# 前端（在 web-console/ 下）
npx tsc --noEmit
node --test src/components/__tests__/*.test.mjs
npm run build
npm run verify:build

# 分层后端测试（Kernel 集成测试只连库名以 _test/-test 结尾的专用测试库）
kernel\.venv\Scripts\python.exe -m pytest kernel/tests/test_biz_boundary.py -q -p no:cacheprovider
kernel\.venv\Scripts\python.exe -m pytest kernel/tests -q -p no:cacheprovider
harness\.venv\Scripts\python.exe -m pytest harness/tests -q -p no:cacheprovider
kernel\.venv\Scripts\python.exe -m pytest business-services/massage_store/tests -q -p no:cacheprovider
```

当前阶段、服务清单、Alembic 迁移头、功能锁台账与踩坑说明以 [交接文档](docs/development/09-handover.md)、[功能锁台账](docs/development/25-feature-locks.md) 与 [开发 32 总计划](docs/development/32-master-product-and-engineering-plan.md) 为准。
