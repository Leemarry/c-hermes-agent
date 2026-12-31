# 企业抽屉式知识协同中枢

本项目是**通用企业知识协同与 AI Agent 底座**，把企业文件柜（抽屉）、权限隔离、知识检索、审批、版本血缘审计与助手放在同一套平台中；行业专属能力（如按摩门店、餐饮、银行等）作为**独立业务服务**放在 `business-services/<id>/`，独立库、独立 API、独立页面，可整目录替换。

项目最新定位、三层解耦架构、领域模型与开发设计规则见 **项目白皮书 [`docs/whitepaper/`](docs/whitepaper/README.md)**（只写项目大方向，未经用户确认不得修改）；需求功能、契约、实现细节与交接见 **[`docs/development/`](docs/development/README.md)**；开发与 AI 编码代理守则见 **[AGENTS.md](AGENTS.md)**；文档总入口见 [docs/README.md](docs/README.md)。

> 2026-12-31 起目录已迁为 `kernel/`（原 `backend/`）、`harness/`、`web-console/`（原 `frontend/`）、`business-services/`（原 `biz/`）、`contracts/`、`shared-libs/`（原 `packages/`）、`integrations/`（原 `plugins/`）。当前 P1 Harness 处于「新独立服务已落地 + 旧 Kernel 路由过渡兼容」状态，详见 [交接文档](docs/development/09-handover.md)。

## V3 公网测试

历史部署说明：公网测试环境 <https://82.157.113.188/>（HTTPS 由云端 Caddy 管理，HTTP 80 为旧版）；本机不主动部署远端。测试账号见本机 `docs/TEST-ACCOUNTS.local.md`（不入库）。

## 三层架构

| 层 | 目录 | 职责 |
| --- | --- | --- |
| ① 企业底座 Kernel | `kernel/` | 唯一数据 / 权限真相源：租户、抽屉、ACL、配额、`origin_id` 血缘、只增审计、检索 / Wiki、MCP 网关与隐私出口闸门、模型管理台、业务服务注册表 `app/biz_registry/` |
| ② Agent Harness | `harness/` | 独立 FastAPI 服务（8200，独立库 `drawer_hub_harness`）：快问 / 我的助手 / 模型调用 / 定时 / 沙箱 / 通道；只经 HTTP 调 Kernel，不读 Kernel 库（当前为最小可用服务，完整迁移见遗留说明） |
| ③ 企业业务服务 | `business-services/<id>/` | 独立 FastAPI + 独立库 + 独立迁移 + 独立前端；第一个样板 `massage_store/`（8300，`drawer_hub_massage`） |
| 底座前端 | `web-console/` | Next.js 底座工作台；业务菜单只做薄导航，跳转业务服务 `web_entry_url` |
| 契约 / 工具 / 连接器 | `contracts/` · `shared-libs/` · `integrations/` | 跨服务 schema；无状态客户端；Hermes / 飞书等外部接线 |

## 目录

| 路径 | 用途 |
| --- | --- |
| [`docs/whitepaper/`](docs/whitepaper/README.md) | **项目白皮书（未经用户确认不得修改）**：定位、领域模型、三层架构、红线、开发总则、路线、术语（01–07 + 08 理解图） |
| [`docs/development/`](docs/development/README.md) | **开发文档**：目录命名、领域展开、业务服务契约、按摩门店详规、交接、三层独立化清理计划（01–10） |
| [`kernel/`](kernel/README.md) | 企业底座 Kernel（原 `backend/`） |
| [`harness/`](harness/README.md) | 独立 Agent Harness 服务 |
| [`web-console/`](web-console/README.md) | 底座 Web 工作台 |
| [`business-services/`](business-services/README.md) | 行业业务服务集合（`_template/` 脚手架、`massage_store/` 样板） |
| [`contracts/`](contracts/README.md) | `biz-module.schema.json` · `mcp-tools.yaml` · `events.schema.json` |
| [`shared-libs/drawer-git-sync/`](shared-libs/README.md) | 抽屉 Git 同步客户端 |
| [`integrations/`](integrations/README.md) | Hermes / 飞书等外部连接器 |
| `agent-kit/` · `desktop/` · `scripts/` · `tools/` · `vendor/hermes-agent/` | 接入套件 / 桌面壳 / 脚本 / 工具 / 上游子模块 |

## 开发与验证

```powershell
# 一键回归（默认跑全量；快速模式加 -SkipKernelFull）
pwsh -NoProfile -File scripts\verify-all.ps1

docker compose up -d --build
docker compose --profile hermes-feishu up -d --build
docker compose config -q

# 前端（在 web-console/ 下）
npx tsc --noEmit
node --test src/components/__tests__/*.test.mjs
npm run build

# 业务服务独立前端（在 business-services/massage_store/web/ 下）
npm run build

# 后端测试（Kernel 集成测试只能连库名含 test 的专用测试库）
kernel\.venv\Scripts\python.exe -m pytest kernel/tests/test_biz_boundary.py -q
kernel\.venv\Scripts\python.exe -m pytest kernel/tests -q
kernel\.venv\Scripts\python.exe -m pytest harness/tests -q
kernel\.venv\Scripts\python.exe -m pytest business-services/massage_store/tests -q
```

当前阶段、服务清单、待办、命令与 Windows 文件句柄 / 权限坑以 [交接文档](docs/development/09-handover.md) 与 [开发 10 执行计划](docs/development/10-three-layer-independence-cleanup-plan.md) 为准；目录规范见 [开发 01](docs/development/01-directory-and-naming.md)。
