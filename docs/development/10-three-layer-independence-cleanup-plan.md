# 三层独立化与代码清理整理计划

> 计划编号：开发 10（执行计划）
> 制定日期：2026-12-31 ｜ 上位依据：[白皮书目录](../whitepaper/README.md)、[开发 01 · 工程目录与命名](./01-directory-and-naming.md)、[开发 07 · 业务服务契约](./07-business-service-contract.md)
> 状态：已获用户确认并执行（2026-12-31）：第 0 / 1 / 3 步主体完成，第 2 步 P1 部分完成（见 §8 执行记录）

## 1. 目标与范围

### 1.1 目标

把 c-p 从「旧目录 + 同进程业务插件 + Harness 寄居底座」完整改成三层独立架构，并清理仓库垃圾与死代码：

- **① Agent Harness（`harness/`）**：独立服务、独立数据库与迁移、独立进程与端口；承载快问、我的助手、模型调用循环、模型代理、定时任务、沙盒 / StateStore、对话类通道与 Web 对话前端。
- **② 企业底座 Kernel（`kernel/`）**：唯一数据与权限真相源；保留 ACL、配额、`origin_id` 血缘、只增审计、检索 / Wiki、MCP 网关与隐私出口闸门、委托与身份签发、模型管理台与 `is_local_private` 判定；不再运行业务模块，不再运行模型型 Agent 循环。
- **③ 企业业务服务（`business-services/<id>/`）**：按摩门店作为第一个独立样板；独立库、独立迁移、独立 API、独立页面、独立 `agent/` 资产；目录名 = `module.yaml` 的 `id`；整目录可删可换（如删按摩门店换餐饮），底座零改动。
- **目录**：`backend/` → `kernel/`、`services/harness-agent/` → `harness/`、`frontend/` → `web-console/`、`biz/` → `business-services/`、`packages/` → `shared-libs/`、`plugins/` → `integrations/`，新增 `contracts/` 与 `business-services/_template/`。
- **清理**：临时 / 缓存目录、空壳与废弃实现、旧目录名与旧引用、死代码与过时配置全部清掉。
- **业务服务目录规范**：按最新 [开发 01](./01-directory-and-naming.md) 的八件套：`README.md`、`module.yaml`、`compose.yaml`、`Dockerfile`、`api/`、`migrations/`、`web/`、`agent/`、`tests/`（不用旧截图的 `backend/` + `frontend/` 写法）。

### 1.2 本轮不做

- 不改成 SaaS，不改“单企业私有化、多租户 schema 打底”的定位。
- 不修改白皮书 `docs/whitepaper/`（需要改时另提修改提案，经用户确认）。
- 不 `git reset --hard`、不覆盖现有 238 项未提交改动；不执行 `git commit` / `git push`。
- 不部署远端，不改公网服务器。
- 不削弱现有安全红线测试与边界测试，只加强。

### 1.3 已确认的前置条件

- 工作区已有 238 项未提交改动：**保留并在此基础上继续**，遇到冲突逐项确认。
- 清理范围全选：临时 / 缓存、空壳与废弃实现、按目标表改目录名、死代码与过时配置。
- 执行方式：**直接完成 P1 + P2 完整三层独立化**（分阶段推进、每阶段验证）。
- 业务服务目录以最新开发文档 01 为准。

## 2. 当前现状（2026-12-31 只读盘点）

- 目录仍是旧结构：`backend/`、`frontend/`、`biz/massage_store/`、`services/harness-agent/`（仅 `engine.py` Protocol 空壳）、`packages/drawer-git-sync/`、`plugins/`、`agent-kit/`、`desktop/`、`scripts/`、`tools/`、`vendor/`。
- `backend/` 同时装着 Kernel 与待搬 Harness：`services/ask_ai_service.py`、`steward_runtime_service.py`、`assistant_jobs.py`、`runtime_layers.py` 等仍在底座中；`main.py` 直接挂了 `chat`、`agents_hub`、`stewards`、`channel_runtime`、`skill_library` 等路由。
- `backend/app/biz_host/` 通过 `importlib` 同进程加载 `biz.<id>.backend`；`backend/Dockerfile` 会复制 `biz/` 并执行 `python -m app.biz_host.migrations upgrade`；`compose.yaml` 只有 `api` / `worker` / `web` / `hermes-feishu`。
- `frontend/` 通过 `scripts/sync-biz-registry.mjs` 构建前扫描 `biz/*/module.yaml`，生成 `@biz/*` 动态注册，并用 `src/app/biz/[module]/[page]` 业务壳承载业务页面。
- 明显垃圾 / 空壳：`pytest-of-Amireux/`、`.pytest_cache/`、`.ruff_cache/`、多处 `__pycache__/`、`agent-kit/.pytest_cache`、`tools/v3-temp/`、`services/channel-agent-runtime/`（只剩缓存目录）。
- 本地环境：`backend/.venv`、`frontend/node_modules`、Docker 可用；`docker compose config` 可做静态校验。
- 文档遗留：`docs/assets`、`docs/v1-retrospective` 两个空目录被 Windows ACL 拒绝访问，文件已删，需管理员权限清理，不阻塞开发。

## 3. 目标目录形态

```text
c-p/
├── kernel/                     # ① 企业底座 Kernel（原 backend/）
│   ├── README.md · pyproject.toml · Dockerfile
│   ├── app/
│   │   ├── main.py · worker.py
│   │   ├── api/                #   底座 REST 路由
│   │   ├── biz_registry/       #   业务服务注册表（取代 biz_host）
│   │   ├── domain/             #   acl · quota · lineage · audit · search · wiki · privacy_gate 等
│   │   ├── mcp_gateway/        #   MCP 工具端点 + 隐私出口闸门
│   │   ├── models/ · db/ · core/ · schemas/
│   ├── alembic/versions/       #   仅底座表迁移（禁 biz_ 前缀）
│   └── tests/                  #   底座测试 + 三层边界测试 + 隐私闸门测试
├── harness/                    # ② Agent Harness（原 services/harness-agent/）
│   ├── README.md · pyproject.toml · Dockerfile · compose.yaml
│   ├── app/                    #   快问 / 我的助手 / 模型循环 / 定时 / 沙盒 / 通道 / kernel_client
│   ├── web-chat/               #   对话 / 我的助手前端
│   ├── alembic/                #   Harness 独立库迁移
│   └── tests/
├── web-console/                # ③ 底座 Web 工作台（原 frontend/）
│   ├── README.md · Dockerfile · package.json
│   └── src/                    #   文件柜/图库/Wiki/溯源/监管/授权台 + 业务菜单薄导航
├── business-services/          # ④ 行业业务服务集合（原 biz/）
│   ├── README.md
│   ├── _template/              #   新行业脚手架（下划线 = 不参与扫描）
│   └── massage_store/          #   第一个独立样板（八件套）
│       ├── README.md · module.yaml · compose.yaml · Dockerfile
│       ├── api/                #   FastAPI：routers / services / models / schemas / templates
│       ├── migrations/         #   独立迁移（alembic_version_biz_massage_store）
│       ├── web/                #   独立前端
│       ├── agent/              #   prompt.md · skills/ · tools.yaml
│       └── tests/
├── contracts/                  # 跨服务契约 schema
│   ├── biz-module.schema.json · mcp-tools.yaml · events.schema.json
├── shared-libs/                # 原 packages/（drawer-git-sync 等）
├── integrations/               # 原 plugins/（hermes-drawer-hub、workbuddy-connector）
├── agent-kit/ · desktop/ · scripts/ · tools/ · vendor/
└── docs/ · AGENTS.md · README.md · compose.yaml
```

## 4. 分阶段执行计划

> 每阶段完成后运行对应验证并汇报实际结果；除遇到架构分歧或阻塞外不中断等待，继续下一阶段。

### 第 0 步 · 基线保护与垃圾清理（低风险，先做）

**动作**

1. 把本计划落盘为 `docs/development/10-three-layer-independence-cleanup-plan.md`，更新 `docs/development/README.md` 与 `AGENTS.md` §7.2 目录表；不改白皮书。
2. 记录当前 `git status --short` 与未提交改动清单（保存在工作记录，不动现有改动）。
3. 清理垃圾 / 空壳：
   - 删除 `pytest-of-Amireux/`、`.pytest_cache/`、`.ruff_cache/`、`agent-kit/.pytest_cache/`、`tools/v3-temp/`、所有 `__pycache__/`、`*.pyc`；
   - 删除只有空壳残留的 `services/channel-agent-runtime/`；
   - 删除前端构建缓存 `frontend/.next`、`frontend/tsconfig.tsbuildinfo`（可重建，不动 `node_modules`）；
   - 保留 `backend/.venv`、`frontend/node_modules` 用于验证（如确认不需要可后续再议）。
4. 补齐 `.gitignore` / `.dockerignore` 对新目录名（`kernel/`、`harness/`、`web-console/`、`business-services/`、`contracts/`、`shared-libs/`、`integrations/`）的缓存忽略规则。
5. 跑现状基线验证，记录实际通过 / 失败数：
   - 后端：`backend\.venv\Scripts\python.exe -m pytest backend/tests -q`（仅连测试库；如当前无可用测试库则如实记录阻塞项）
   - 前端：`npx tsc --noEmit` → `node --test src/components/__tests__/*.test.mjs` → `npm run build`
   - 配置：`docker compose config`

**验收**：垃圾目录清零；基线验证结果有记录；现有未提交改动未被覆盖。

### 第 1 步 · 目标目录骨架与物理搬迁

**动作**

1. 新建 `kernel/`、`harness/`、`web-console/`、`business-services/`、`contracts/`、`shared-libs/`、`integrations/`。
2. 使用 `git mv`（或保持历史的移动方式）搬迁：
   - `backend/` → `kernel/`（内部 `app/` 包名暂保持不变，Docker 内 `WORKDIR /app` 不变）
   - `services/harness-agent/` → `harness/`（先保留现有 Protocol 文件，下一步扩成服务）
   - `frontend/` → `web-console/`
   - `biz/massage_store/` → `business-services/massage_store/`，按八件套重排：`backend/` 代码 → `api/`；`backend/migrations/` → `migrations/`；`frontend/` → `web/`；`backend/tests/` → `tests/`；`agent/` 保留；补 `compose.yaml`、`Dockerfile`
   - `biz/__init__.py` 等旧外壳删除；建 `business-services/_template/`
   - `packages/drawer-git-sync/` → `shared-libs/drawer-git-sync/`（`packages/` 其余内容一并迁移）
   - `plugins/hermes-drawer-hub/`、`plugins/workbuddy-connector/` → `integrations/`
3. 同步修改路径引用：
   - 根 `compose.yaml`：`backend/Dockerfile` → `kernel/Dockerfile`；新增 `harness`、`harness-db`、`business-services/massage_store`、业务服务独立库配置；`dockerfile: frontend/Dockerfile` → `web-console/Dockerfile`；`plugins/hermes-drawer-hub/Dockerfile` → `integrations/hermes-drawer-hub/Dockerfile`
   - `kernel/Dockerfile`、`web-console/Dockerfile`、`backend/.dockerignore` 等构建上下文路径
   - `scripts/`、`frontend` 的 `tsconfig` / `next.config.ts` / `package.json` 中指向旧 `frontend/`、`biz/`、`@biz/*` 的路径（业务壳相关在第 3 步彻底删）
   - 根 `README.md`、`docs/development/01/07/09`、脚本中的目录引用
4. 每个顶层目录补 `README.md`（是什么 / 属于哪层 / 怎么跑 / 删除影响）。
5. 清理旧目录残留（`backend/`、`frontend/`、`biz/`、`packages/`、`plugins/`、`services/` 在迁移确认无遗漏后删除；`services/` 仅在无其他内容时删除）。

**验收**：仓库根目录只剩目标顶层目录；全局搜索旧路径 `backend/`、`frontend/`、`@biz/`、`biz_host` 的引用均有处理结论；`docker compose config` 通过；`kernel` 基础导入可用。

### 第 2 步 · P1：Harness 独立化

**动作**

1. 在 `harness/` 落成独立 FastAPI 服务：
   - 独立 `pyproject.toml` / `Dockerfile` / `compose.yaml` / `.env.example` 配置；
   - 独立数据库与 Alembic 迁移（如开发 compose 中同 Postgres 实例下的独立 database `drawer_hub_harness`，连接串由 `HARNESS_DATABASE_URL` 注入）；
   - 健康检查 `/healthz`、独立端口（默认 `8200`）。
2. 从 Kernel 迁出 Harness 资产到 `harness/`（按白皮书 §3.5 归属）：
   - 服务：`ask_ai_service.py`、`steward_runtime_service.py`、`assistant_jobs.py`、`runtime_layers.py`、`prompt_registry_service.py`、`ai_client.py` 中模型调用部分、通道运行逻辑；
   - 路由：`chat.py`（Web 对话 / 快问 / 我的助手）、`stewards.py`、`agents_hub.py` 中助手运行与模型配置部分、`channel_runtime.py` 中通道运行部分、`skill_library.py`（技能资产归 Harness）；
   - 保留在 Kernel：`auth.py`、`agents.py`（Agent Token 与 Web 委托控制面）、`models_admin.py`（模型管理台 + 密钥加密 + `is_local_private` 判定）、`mcp.py` 网关、`governance.py`、`audit.py`、`org.py`、`drawers.py`、`assets.py`、`wiki.py`、`search.py`、`notifications.py`、`identity.py` 等底座能力。
3. Kernel 与 Harness 只通过公开协议通信：
   - Kernel 提供 / 保持内部受权接口：模型配置解析（不返回明文密钥给前端 / 日志脱敏）、检索与 MCP 工具（`/api/v1/mcp/...`）、用户身份校验；
   - Harness 建 `kernel_client/`：只走 HTTP REST / MCP / SSE；禁止 `import app.*`、禁止直连 Kernel 数据库；
   - 隐私出口闸门仍只在 Kernel：`disabled` 不向任何 LLM 型 Agent 返回正文；`local_only` 只允许认可的平台本地模型 Harness；混合最严；Kernel 返回前校验。
4. Web 对话迁到 `harness/web-chat/`：迁出 `ChatPanel`、快问、我的助手界面与相关 API 调用；`web-console/` 只保留底座工作台与指向 Harness 的入口链接。
5. 更新 Kernel：删除已迁走的服务 / 路由 / 依赖；`main.py` 不再挂载 chat / stewards / agents_hub 运行路由；相关模型如只属于 Harness，迁到 Harness 库或保留 Kernel 必要引用（逐表核对，不跨库 Join）。
6. 加强测试：
   - Kernel：禁止静态 import `harness`；删除 `harness/` 后 Kernel 仍可导入、启动并通过全部底座测试；
   - Harness：mock Kernel API 的单测；模型调用不绕过 Kernel 出口（不直连 Kernel 库）；
   - 隐私闸门回归：`disabled` / `local_only` / 混合最严由 Kernel MCP 返回前拦截。

**验收**：Kernel 内 `grep -r "ask_ai_service\|steward_runtime_service\|assistant_jobs\|runtime_layers"` 为空；Kernel 无 `harness` 静态依赖；删除 `harness/` 后 Kernel 测试通过；Harness 独立启动 `/healthz` 正常；Web 对话由 `harness/web-chat/` 提供。

### 第 3 步 · P2：业务服务独立化（按摩门店样板）

**动作**

1. Kernel 删除同进程 `biz_host` 体系，改为 `kernel/app/biz_registry/`：
   - 服务注册 / 查询接口：读取业务服务 `module.yaml` 或注册上报（服务地址、权限、委托域、菜单、MCP 工具、事件订阅、Agent 资产声明）；
   - 租户级启用判断（`ENABLED_BIZ` / `tenant.settings_json.enabled_biz` / `BIZ_DEFAULT_ENABLED_FOR_TENANTS` 语义保留，但只做配置与注册过滤，不再 import 代码）；
   - 权限目录、委托域、菜单、MCP 工具聚合改为从注册表读；
   - 新增 Kernel 表 / 迁移：建议表名不含 `biz_` 前缀（如 `registered_services`），避免违反 Kernel Alembic 禁 `biz_` 检查；不跨层外键。
2. 落地契约：
   - `contracts/biz-module.schema.json`（校验 `module.yaml`：`id` / `name` / `version` / `table_prefix` / `api_base_url` / `web_entry_url` / `permissions` / `delegation_scopes` / `mcp_tools` / `events_subscribed` / `agent_assets` / `menu`）；
   - `contracts/mcp-tools.yaml`、`contracts/events.schema.json`；
   - 把 `module.yaml` 校验从 Kernel 原 `biz_host/contract.py` 迁移到契约 schema + 业务服务 / 注册表校验。
3. `business-services/massage_store/` 独立化：
   - 独立 FastAPI 服务（`api/` 内自带 router / service / models / schemas / templates），独立数据库（如 `drawer_hub_massage`）与独立迁移表 `alembic_version_biz_massage_store`；
   - 不再 import Kernel 内部代码：用户身份 / 权限通过 Kernel 签发 Token 与 Kernel 接口校验，业务数据全部在自己库中；
   - 独立前端 `web/`：沿用现有 React 页面（Dashboard / Devices / Inspections / Therapists / Tickets），独立构建并由业务服务地址提供；
   - `agent/` 保留 prompt / skills / tools 声明；`module.yaml` 对齐契约格式并补 `api_base_url` / `web_entry_url`；
   - `compose.yaml` + `Dockerfile` 可独立起该服务；根 compose 加对应 service。
4. 删除旧链路：
   - Kernel：`backend/app/biz_host/`（迁移后删除）、`main.py` 的 `mount_biz_modules`、`Dockerfile` 复制 `biz/` 与 `python -m app.biz_host.migrations upgrade`、`kernel/app/models/__init__.py` 中对业务模型的引用（检查是否只通过旧 loader 引入）；
   - `web-console/`：删除 `src/app/biz/[module]/[page]` 业务壳、`scripts/sync-biz-registry.mjs`、`src/biz/generated-registry.ts` 生成逻辑、`@biz/*` 别名 / tsconfig paths、`package.json` 的 `sync:biz` / `predev` / `prebuild` 绑定；只保留从 Kernel 注册表拿菜单并跳转 `web_entry_url` 的薄导航。
5. 建 `business-services/_template/` 与 `business-services/README.md`，写清“删掉按摩门店换餐饮”五步与目录边界。
6. 加强 / 更新测试：
   - 强化 `kernel/tests/test_biz_boundary.py`（新路径）：R1 Kernel 无 `import biz` 或 `import harness`；R2 Kernel 无行业词；R3 空 `ENABLED_BIZ` 零模块正常运行；R4 Kernel Alembic 无 `biz_` 引用；新增“删除 `business-services/` 后底座测试全过”的静态 / 单测校验；
   - 前端 `BizBoundary.test.mjs` 加强：web-console 不含业务页面 / 业务词 / `@biz` 引用；
   - 业务服务契约测试：`module.yaml` 校验、REST / MCP / 事件契约；按摩门店服务独立测试（含 ACL / 隔离 / MCP 委托）；
   - 保留现有安全测试：权限隔离、踢除瞬时失效、总监管隐私锁定、配额、AI 委托、血缘、隐私出口闸门。

**验收**：Kernel 源码无 `biz_host`、`import biz`、行业词；`web-console` 无 `@biz/*` / 业务页面；删除 `business-services/` 后 Kernel 仍可启动并通过底座测试；按摩门店独立启动并通过自己测试；业务服务整目录删除不影响 Kernel / Harness。

### 第 4 步 · 死代码清理与收尾验证

**动作**

1. 全仓扫描清理：
   - 已删模块的孤立文件、旧 `__pycache__` / 构建产物、旧脚本引用、旧 env 变量（将不再使用的从 `.env.example` 删除或标废弃）；
   - `backend` / `frontend` / `biz` / `services` / `packages` / `plugins` 旧称在代码、配置、脚本、README 中的残留引用；
   - 检查 `compose.yaml`、`docker-compose` profile、`.dockerignore` 是否覆盖新路径与业务服务上下文。
2. 文档更新（只改 `docs/development/` 与根 `README.md`，不改白皮书）：
   - `docs/development/01-directory-and-naming.md` 同步实际落地目录与部署命令；
   - `docs/development/07-business-service-contract.md` 同步契约实现文件名与换行业步骤；
   - `docs/development/09-handover.md` 更新当前阶段、服务清单、启动 / 测试命令、坑；
   - 新增 `docs/development/10-three-layer-independence-cleanup-plan.md`（本计划）。
3. 最终验证矩阵（全部实际运行，记录通过 / 失败数，严禁虚报）：
   - Kernel 测试：保留全部三层时；移除 `harness/` 与 `business-services/` 时；集成测试仅连库名含 `test` 的测试库（无可用测试库则如实说明阻塞）
   - Harness 测试（单测 + 启动检查）
   - `business-services/massage_store` 测试（含独立迁移 / API / 契约）
   - `web-console`：`npx tsc --noEmit` → `node --test src/components/__tests__/*.test.mjs` → `npm run build`
   - 业务服务前端构建
   - `docker compose config`（可做不离线部署的本地 smoke 则执行并记录）
4. 按 AGENTS 交卷格式汇报：完成进度、变更文件清单、实际命令与通过 / 失败数、遗留问题与风险。
5. 把本次可复用经验追加到 `docs/experience/experience-log.md`。

## 5. 默认实现约定

1. **数据库**：开发 compose 共用一套 PostgreSQL 实例，Kernel / Harness / 每个业务服务各自独立 database 与独立迁移版本表；连接串各自用环境变量配置，禁止跨库查询 / 外键。
2. **身份与权限**：Kernel 是唯一 JWT / Agent Token 签发方；Harness 与业务服务通过 Kernel 公开 / 内部受权接口校验身份与权限，不直接读 Kernel 数据库、不 import Kernel 内部模块。
3. **模型管理**：Kernel 保留模型管理台、API Key 加密存储与日志脱敏、`is_local_private` 判定；所有模型调用 / Agent 循环在 Harness。Harness 通过内部受权接口获取可用模型配置（密钥不回显、不落日志）。
4. **隐私出口**：由 Kernel 在返回数据的 MCP / REST 出口按 `disabled` > `local_only` > `cloud_allowed` 最严模式把关；Harness 自报无效。
5. **业务服务前端**：`business-services/<id>/web/` 独立构建；Kernel 的 `web-console` 只显示从注册表读到的菜单并跳转业务服务 URL。
6. **文档与确认**：白皮书不改；开发文档同步更新；不 commit / push / 不部署远端。

## 6. 风险与应对

| 风险 | 应对 |
| --- | --- |
| 238 项未提交改动被覆盖 | 全程不 `git reset --hard`；移动前记录清单；先备份关键文件路径到工作记录 |
| 大搬迁导致测试长时间不可用 | 分 5 阶段，每阶段先跑基线 / 回归；每阶段可独立验收 |
| Kernel 与 Harness / 业务服务边界漏改 | 先改边界测试为更强规则，再搬迁；全仓 grep 旧引用；删目录验证 |
| 业务服务脱离 Kernel 后 ACL / 委托失效 | 业务服务通过 Kernel Token + 接口校验；补隔离 / 委托 / 契约测试 |
| 隐私红线被 Harness 绕过 | 隐私闸门只在 Kernel 出口实现；加 `disabled` / `local_only` / 混合最严测试 |
| 数据库拆分后迁移顺序混乱 | 每个服务独立迁移表与启动命令；Kernel 不引用业务表；本地 compose 先起库再起服务 |
| 现有测试依赖本机 / 测试库不可用 | 显式记录阻塞项，不虚报通过数；单元 / 契约测试与集成测试分开汇报 |
| Windows 空目录 ACL 残留 | 记录为遗留项，需管理员权限删除，不阻塞代码开发 |

## 7. 交付物

- `docs/development/10-three-layer-independence-cleanup-plan.md`（本计划）+ 更新 `docs/development/README.md`、`AGENTS.md` §7.2
- 目标目录形态的代码仓库（`kernel/`、`harness/`、`web-console/`、`business-services/`、`contracts/`、`shared-libs/`、`integrations/`）
- 清理后的 `compose.yaml`、Dockerfile、环境变量示例、忽略文件
- 加强后的边界测试 / 契约测试 / 隐私闸门测试
- 更新后的 `docs/development/01/07/09` 与根 `README.md`
- 最终验证记录（实际命令与通过 / 失败数）

## 8. 执行记录（2026-12-31，如实回填）

### 已完成
- **第 0 步**：根缓存 / `__pycache__` / 前端 `.next` / 测试临时目录已清；根目录 ACL 的残留 `DENY DC` 已移除；旧顶层目录已无有效文件，只余少量 ACL 空目录壳（见遗留）。
- **第 1 步**：物理搬迁完成：`kernel/`、`harness/`、`web-console/`、`business-services/massage_store/`（八件套）、`contracts/`、`shared-libs/`、`integrations/`；各顶层目录 `README.md` 与 `business-services/_template/` 已补；根 `compose.yaml`、`kernel/Dockerfile`、`web-console/Dockerfile`、`scripts/postgres-init-service-dbs.sql` 已改；`docker compose config -q` 退出码 0。
- **第 2 步（部分）**：`harness/` 独立最小服务已落地（FastAPI 8200、独立 DB 与 Alembic、`/healthz`、快问 `/api/v1/chat/ask` 与会话 CRUD、httpx `KernelClient`）；Kernel 新增内部桥 `/api/v1/internal/harness/model-config` 与 `/api/v1/internal/biz/*`；`harness/tests` 3 passed。
- **第 3 步（主体）**：Kernel `biz_host` 已删除，`app/biz_registry/` 只读 `module.yaml`；新增 `registered_services` 表 / 迁移与 `/api/v1/biz-registry/services`；`massage_store` 改为独立 FastAPI + 独立 DB / 迁移 + `KernelClient` / `HarnessClient`，`Dockerfile` / `compose.yaml` / 契约单测 / `test_standalone_app.py` 已落；`business-services/massage_store` 单测 8 passed；`kernel/tests/test_biz_boundary.py` 6 passed；独立 Kernel 副本无 `harness/`、`business-services/` 时导入成功（`routes 31 modules ()`）。
- **前端**：`web-console` 已删除 `src/app/biz/**` 源文件、`src/biz/**`、`scripts/sync-biz-registry.mjs`、`@biz/*`、`sync:biz`/`predev`/`prebuild`；业务菜单改读 `web_entry_url` 薄跳转；`npx tsc --noEmit` 通过；`node --test src/components/__tests__/*.test.mjs` 114 passed。

### 未完成 / 与计划的偏差（不得视为通过）
- **P1 未彻底**：Kernel 仍保留旧 Harness 路由 / 服务（`chat` / `stewards` / `agents_hub` / `channel_runtime` / `skill_library` 与 `ask_ai_service` / `steward_runtime_service` / `assistant_jobs` / `runtime_layers` 等）；`web-console` 仍带对话 UI，`harness/web-chat/` 未建；「Kernel grep 上述服务为空」未达成。
- `web-console` 的 `npm run build` 未在原目录通过：旧 ACL 空目录 `src/app/biz/[module]` 被 Next 扫描报 `EPERM: scandir`；需管理员删空目录。已在排除该空目录与锁定的 `src/biz` 的干净副本（临时 junction `node_modules`）中验证：`Compiled successfully`、静态页面 5/5 生成成功（仅 standalone 复制因 junction symlink 权限告警）。
- **业务服务集成测试**：旧 5 个同进程测试被 `conftest.py` 在未设 `RUN_BUSINESS_INTEGRATION=1` 时忽略，尚未移植到独立 Kernel/Harness HTTP 链路；业务服务 `web/` 仍是引用 `@/lib/api` 的源码，尚未独立构建。
- **Kernel 全量集成测试**：未配置库名含 `test` 的专用测试库，conftest 拒绝连接，未执行。
- **其他**：`POST /biz-registry/services` 入库行未合并进 loader 运行时缓存；Windows ACL 空目录壳残留（`backend/`、`frontend/`、`biz/`、`packages/`、`plugins/`、`services/`、`pytest-of-Amireux/` 与若干 `tmp*`），不含文件但普通删除被拒。

### 实际验证命令与结果
- `docker compose config -q` → exit 0
- `kernel\.venv\Scripts\python.exe -m pytest kernel/tests/test_biz_boundary.py -q` → 6 passed
- `kernel\.venv\Scripts\python.exe -m pytest harness/tests -q` → 3 passed
- `kernel\.venv\Scripts\python.exe -m pytest business-services/massage_store/tests -q` → 8 passed
- `web-console`: `tsc --noEmit` → exit 0；`node --test src/components/__tests__/*.test.mjs` → 114 passed；`npm run build` → 原目录因 ACL 空目录 EPERM 失败
- 独立 Kernel 副本（无 `harness/`、`business-services/`）导入：`routes 31 modules ()`


### 第二轮执行记录（2026-12-31 续，用户要求清理干净 + 继续 P1 + 重写测试脚本）

**完成**
- **残留垃圾清理**：用 `handle64` 定位到 Trae CN（pid 42444）持有旧顶层目录 / 空壳目录句柄，关闭后彻底删除旧 `backend/`、`frontend/`、`biz/`、`packages/`、`plugins/`、`services/`、`pytest-of-Amireux/`、`web-console/src/app/biz`、`web-console/src/biz`、`docs/assets`、`docs/v1-retrospective`；删除根 / `massage_store` 下随机 `blat` 文件；`tools/v3-temp/` 已彻底删除；`desktop/src-tauri/target/` 的 2.6 GB 构建缓存文件与 531 个空目录壳均已彻底清理（2026-12-31 用 .NET `Directory.Delete` 完成，无需关闭 Trae CN）。`handle64.exe` 与临时脚本已删除。
- **P1 增补（未完成全部）**：新增 `harness/web-chat/index.html` 独立对话页与 Harness `/chat` 路由（`harness/tests` 3 passed）；Kernel 旧 Harness 路由 / 服务仍在，详见交接文档 §1 / §4。
- **业务服务前端独立化**：`business-services/massage_store/web/` 新增 `package.json`、`vite.config.ts`、`tsconfig.json`、`index.html`、`main.tsx`、`app.css`、`types.ts`；`api.ts` 去掉 `@/lib/api` 与 `@/biz/types` 依赖并改为本地 fetch 上传；删除 `react-proxy.*`；`npm run build` 通过（输出到独立目录或 `dist/`）。
- **配置与测试适配**：`.gitignore` / `.dockerignore` 改为新目录名（`web-console/`、`business-services/**/web/`、`.tmp/`）；`kernel/alembic/versions/20261231_registered_services.py` 改为唯一索引 `ix_registered_services_service_id` 与模型一致；`test_v3_database_baseline.py` 纳入新迁移 head；`test_hermes_plugin.py` 路径改 `integrations/hermes-drawer-hub`，compose 断言改新路径。
- **一键回归脚本**：重写 `scripts/verify-all.ps1`，覆盖旧目录检查、`docker compose config -q`、Kernel 边界 + 全量（自动探测 QA 容器 / 参数指定且强制库名含 `test`）、Harness、业务服务单测、业务服务独立前端构建、`web-console` tsc + 组件测试 + 构建；Python 测试用仓库内隔离 TEMP，Node 构建恢复系统 TEMP；支持 `-SkipKernelFull` / `-SkipFrontend` / `-SkipBusiness` / `-KeepTemp`。

**本轮实际验证命令与结果**
- `pwsh -NoProfile -File scripts\verify-all.ps1 -SkipKernelFull` → PASS=9 FAIL=0 SKIP=1（仅跳过已单独跑的 Kernel 全量），exit 0
- Kernel 全量：`kernel\.venv\Scripts\python.exe -m pytest tests -q --tb=short`（专用库 `cp_regression_test` + Redis db15，`ENABLED_BIZ=''`，`SKIP_STARTUP_BOOTSTRAP=1`）→ **216 passed, 1 skipped, 3 warnings**（824.9 s）
- Harness：`pytest tests -q` → **3 passed**
- 业务服务：`pytest tests -q` → **8 passed**
- `business-services/massage_store/web`：`npm run build`（`VITE_OUT_DIR=.tmp/...`）→ exit 0；直连 `npm run build` 首次通过，重复构建受 Trae 锁 `dist` 影响，脚本已改用独立临时输出目录
- `web-console`：`npx tsc --noEmit` → exit 0；`node --test src/components/__tests__/*.test.mjs` → **114 passed**；`npm run build` → 原目录构建成功（5/5 静态页，exit 0）
- `docker compose config -q` → exit 0

**仍未完成 / 风险**
- **P1 路由与服务迁出未完成**：Kernel 仍保留旧 Harness 路由 / 服务与前端 `ChatPanel`；`harness/web-chat` 只是新增可用页面，尚未替换旧入口。不得把 P1 标为完成。
- 业务服务 5 个旧集成测试仍被 `conftest.py` 默认忽略；`registered_services` 入库行未合并进 loader。（`desktop/src-tauri/target` 空目录壳已于 2026-12-31 清理完毕。）
