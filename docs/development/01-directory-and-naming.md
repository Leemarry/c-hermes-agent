# 开发 01 · 工程目录与 AI 可读命名

> 状态：现行开发规范；2026-12-31 已完成目录物理迁移与 P2 业务服务独立化，P1 Harness 为「新独立服务 + 旧 Kernel 路由过渡兼容」｜ 上位依据：[白皮书目录](../whitepaper/README.md) ｜ 最后对齐：2026-12-31

## 1.1 当前实测目录（2026-12-31）

```text
c-p/
├── AGENTS.md · README.md
├── compose.yaml                 # db / redis / minio / api(kernel) / worker / harness / massage-store / web / hermes-feishu
├── docs/
│   ├── README.md · whitepaper/（未经用户确认不得修改）· development/
├── contracts/                   # biz-module.schema.json · mcp-tools.yaml · events.schema.json
├── kernel/                      # ① 企业底座（原 backend/，app 包名与 WORKDIR /app 不变）
│   ├── app/
│   │   ├── main.py · worker.py
│   │   ├── api/routes/          # 底座 REST + MCP 网关 + internal_biz / internal_harness / biz_registry
│   │   ├── biz_registry/        # 只读 business-services/*/module.yaml 的注册表（contract / loader，不 import 业务代码）
│   │   ├── core/ · db/ · schemas/
│   │   ├── models/              # 含 registry.py（registered_services 表，无 biz_ 前缀）
│   │   └── services/            # ACL/配额/检索/Wiki/审计 + 旧 Harness 过渡兼容服务（尚未完全迁出）
│   ├── alembic/versions/        # 底座迁移，禁 biz_ 前缀
│   └── tests/                   # 含 test_biz_boundary.py（R1–R4 边界）
├── harness/                     # ② 独立 Agent Harness 最小可用服务（8200，独立库 drawer_hub_harness，alembic_version_harness）
│   ├── app/                     # config · db · models · store(SqlChatStore/MemoryChatStore) · kernel_client(httpx) · llm · main
│   ├── alembic/ · tests/ · Dockerfile · compose.yaml · pyproject.toml
│   └── 尚未落地：web-chat/、旧 Kernel 助手/定时/通道/沙箱服务全量迁出
├── web-console/                 # ① 底座 Web 工作台（原 frontend/，Next.js）
│   └── src/                     # 底座页面 + app/page.tsx 业务菜单薄导航（读 capabilities.biz_modules[].web_entry_url）
│                                # 已删除 src/app/biz、src/biz、scripts/sync-biz-registry.mjs、@biz 别名
├── business-services/           # ③ 行业业务服务集合（原 biz/）
│   ├── README.md · _template/   # 脚手架（下划线前缀不参与注册扫描）
│   └── massage_store/           # 第一个独立样板（FastAPI 8300 + 独立库 drawer_hub_massage）
│       ├── README.md · module.yaml · compose.yaml · Dockerfile · alembic.ini · requirements.txt
│       ├── api/                 # config · db · deps · kernel_client · contract · main · router · service · models · schemas · templates
│       ├── migrations/          # 独立 Alembic，alembic_version_biz_massage_store
│       ├── web/                 # 独立业务页面源码（Vite + React，自带 package.json / vite.config.ts，默认端口 4300）
│       ├── agent/               # prompt.md · tools.py · skills/
│       └── tests/               # 契约单测 + 独立 app 测试；旧 5 个同进程集成测试待移植
├── shared-libs/                 # 原 packages/（drawer-git-sync）
├── integrations/                # 原 plugins/（hermes-drawer-hub、workbuddy-connector）
├── agent-kit/ · desktop/ · scripts/ · tools/ · vendor/ · .agents/ · .claude/
```

> Windows 文件句柄遗留：旧目录 `backend/`、`frontend/`、`biz/`、`packages/`、`plugins/`、`services/`、`pytest-of-Amireux/`、`web-console/src/app/biz/[module]`、`src/biz` 及 `massage_store` 的随机空壳已由管理员 + `handle64` 关闭 Trae CN 句柄后全部删除；`desktop/src-tauri/target/` 的 531 个空目录壳也已清空（2026-12-31 用 .NET `Directory.Delete` 删除，无需关闭 Trae CN）。

## 1.2 顶层目录：名字即身份

| 目录 | 是什么 | 能独立部署 | 删除影响 |
| --- | --- | --- | --- |
| `kernel/` | ① 企业底座 Kernel 服务（原 `backend/`） | 能（api + worker） | 系统失去真相源，不能删 |
| `harness/` | ② 平台自带 Agent Harness 服务（原 `services/harness-agent/`） | 能 | 对话/助手/定时/沙箱消失，底座照常 |
| `web-console/` | ① 底座 Web 工作台（原 `frontend/`） | 能 | 没有底座界面，API 照常 |
| `business-services/` | ③ 行业业务服务集合（原 `biz/`），一个子目录 = 一个独立服务 | 每个子目录都能 | 只少一个行业功能，底座与 Harness 照常 |
| `contracts/` | 跨服务契约 schema（module / MCP / 事件信封），只有 schema 与说明 | — | 契约校验失效 |
| `shared-libs/` | 无状态纯工具库（原 `packages/`），禁止依赖三层 | — | 引用它的服务受影响 |
| `integrations/` | 外部系统连接器（原 `plugins/`） | — | 对应外部通道断开 |
| `agent-kit/` · `desktop/` · `docs/` · `scripts/` · `tools/` · `vendor/` | 接入套件 / 桌面壳 / 文档 / 脚本 / 工具 / 上游子模块 | — | 各自独立 |

顶层每个目录都带 `README.md`（是什么 / 属于哪层 / 怎么跑 / 删除影响）。

## 1.3 目录与文件命名铁律（给 AI 看的，永久有效）

- **用角色名，不用方位词或泛词**：不要 `backend` / `frontend` / `services` / `common` / `utils` / `misc` / `temp`；服务级目录一律叫 `kernel` / `harness` / `web-console` / `business-services/<id>`。
- **每个顶层目录必须有 `README.md`**，开头四句：是什么 · 属于哪层 · 怎么启动/测试 · 删掉会怎样。
- **文档也按书的章节命名**：白皮书在 `docs/whitepaper/`（只写项目大体方向），开发文档在 `docs/development/`（需求功能 / 契约 / 实现细节 / 交接）；章节文件名 `NN-主题.md`，一个主题只维护对应一份 md，别处只链接不复制。白皮书未经用户确认不得修改，规则见 [`AGENTS.md`](../../AGENTS.md) §0。
- **业务服务目录名 == `module.yaml` 的 `id`**，内部固定八件套（`README.md`、`module.yaml`、`compose.yaml`、`Dockerfile`、`api/`、`migrations/`、`web/`、`agent/`、`tests/`）；`_template/` 前缀下划线表示脚手架，不参与注册扫描。
- **文件名用能力命名**：`privacy_gate.py`、`biz_registry.py`、`acl.py`；测试用 `test_<能力>_<场景>.py`。
- **行业词只允许出现在 `business-services/<id>/`**：`kernel/`、`harness/`、`web-console/`、`contracts/`、`shared-libs/` 的目录名、文件名、代码、注释、配置里都不得出现银行 / 餐饮 / 按摩等业务词。

## 1.4 业务服务目录规范、删除与替换

见 [开发 07 · 业务服务契约](./07-business-service-contract.md)：`module.yaml` 字段、删掉「银行」换「餐饮」的五步、必须守住的目录边界。

## 1.5 部署形态：现在不是 SaaS

- **现状（2026-12-31 实测）**：`compose.yaml` 起一套 db（初始化 `drawer_hub` / `drawer_hub_harness` / `drawer_hub_massage` 三个 database）/ redis / minio / api / worker / harness / massage-store / web / hermes-feishu；默认只有一个「默认租户」；没有租户注册 / 自助开通 / 计费接口。→ **当前形态 = 单实例单企业私有化部署，不是 SaaS 产品**。
- **目标交付两种形态（同一套代码）**：
  - **私有化**：一家企业一套部署，默认租户就是这家企业；
  - **SaaS**：一套平台多租户共用 Kernel + Harness 镜像，按租户启用 `business-services/<id>`；还需补租户自助注册 / 开通、订阅与计费、租户隔离策略、平台控制面。
- 一句话：**现在不是 SaaS，是「多租户 schema 就绪的私有化单实例」，目标形态同时兼容私有化与 SaaS。**
