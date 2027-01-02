# 开发 11 · AI 代码地图（先读这一页再改代码）

> 2027-01-02 ｜ 目的：让新接手的人或 AI 在 5 分钟内回答「改哪里、查什么、别碰什么」。
> 规则：不要跨层 import；不要新增绕开 Kernel 的数据库直连；任何安全红线以白皮书第 04 章为准。

## 1. 进程与端口（先认边界）

| 服务 | 目录 | 本地端口 | 数据库 / 版本表 | 职责 |
| --- | --- | --- | --- | --- |
| Kernel API | `kernel/app/main.py` | 8100（容器 8000） | `drawer_hub` / `alembic_version` | 唯一数据与权限真相源：租户、抽屉、ACL、配额、版本、审计、检索、模型配置 |
| Kernel Worker | `kernel/app/worker.py` | — | 同上 | 定时摘要、推送、外部事件与助手提醒队列调度（`channel_schedule_bridge.py` + `cp_shared.runtime_layers.RedisStreamsJobQueue`） |
| Agent Harness | `harness/app/main.py` | 8200 | `drawer_hub_harness` / `alembic_version_harness` | 对话、快问、会话存储；只经 `KernelClient`（HTTP）访问 Kernel |
| 业务服务 API | `business-services/<id>/api/main.py`（样板：`massage_store`） | 8300 | `drawer_hub_massage` / `alembic_version_biz_massage_store` | 行业业务表与规则；带 `biz_<短名>_` 表前缀；只读 `module.yaml` 注册 |
| 业务服务 Web | `business-services/<id>/web/` | 4300 | — | 独立 Vite + React |
| Web 控制台 | `web-console/` | 3100 | — | 底座工作台与薄业务入口 |
| 桌面端 Tauri | `desktop/src-tauri/` | 原生壳 | — | 单目录白名单、10 层路径护栏、加密出站反向桥与写/命令原生弹窗确认 |
| Hermes 接线 | `integrations/hermes-drawer-hub/` | compose profile | — | 飞书 + 个人微信通道接线与满血执行栈 |

## 2. 目录 → 职责速查

```text
kernel/
  app/main.py                 FastAPI 装配入口（路由注册顺序都在这里）
  app/api/routes/             各 HTTP 领域路由（见下表）
  app/services/               领域服务（权限、检索、审计、model_gateway_service / web_chat_gateway / channel_schedule_bridge，已按 ≤800 行拆子域，零沙盒/旧 P1 过渡文件）
  app/models/                 SQLAlchemy 表（按领域拆文件）
  app/biz_registry/           module.yaml 只读加载器 + 契约校验（禁止 import 业务代码）
  app/core/                   配置、安全（密钥加解密）、脱敏
  alembic/versions/           Kernel 迁移（新增表必须同步基线测试）
harness/
  app/main.py                 create_app 工厂（注入 store/kernel 供单测）
  app/routes/chat.py          /api/v1/chat/* 路由
  app/dependencies.py         Bearer 校验 + 调 Kernel /auth/me 的身份依赖
  app/llm.py                  Kernel 检索 → 模型调用 → 引用；支持环境变量兜底
  app/kernel_client.py        HTTP-only 客户端（禁止 ORM/asyncpg）
  app/store.py                ChatStore 协议 + SqlChatStore + MemoryChatStore
  web-chat/index.html         自带快问页面（零构建）
  tests/                      单测 + 静态边界测试
business-services/
  _template/                  复制模板（八件套齐备）
  massage_store/
    module.yaml               菜单 / 权限 / 委托范围 / MCP 工具 / 入口 URL
    api/                      独立 FastAPI，config/db/principal/kernel_client 自包含
    migrations/               独立 Alembic（版本表 alembic_version_biz_massage_store）
    web/                      独立 Vite 前端（main.tsx / ui.tsx / app.css / *Page.tsx）
    tests/                    契约测试 + 独立 app 测试
contracts/                    跨层 schema：biz-module / events / mcp-tools
shared-libs/                  无状态工具（cp_shared/skill_spec.py + cp_shared/runtime_layers.py + drawer-git-sync）
scripts/                      dev-fast.ps1（0–2 档日常快测与部署）、verify-all.ps1（3 档全量 13 项回归）、cleanup-legacy-docker.ps1
web-console/src/
  app/page.tsx                工作台壳（登录、导航、各面板切换）
  app/globals.css             设计系统（含 Design System v2 覆盖层）
  components/ui.tsx           设计系统组件（Button/Card/Modal/Tabs/Toast 等）
  components/*Panel.tsx       业务面板（按功能名搜索）
  lib/api.ts                  fetch 封装（同源 /api/v1 代理）
docs/whitepaper/              大方向（未经用户确认不得修改）
docs/development/             需求、契约、实现细节、交接、本代码地图
```

## 3. HTTP 路由地图（Kernel，按领域查文件）

| 路由文件 | 前缀 / 主要能力 | 典型调用方 |
| --- | --- | --- |
| `auth.py` / `org.py` / `identity.py` | 登录、当前用户、部门 / 小组 / 飞书身份绑定 | Web Console |
| `drawers.py` / `assets.py` / `governance.py` | 抽屉、文件、版本、配额、入库审批 | Web Console / Harness 检索 |
| `search.py` / `wiki.py` | 联邦混合检索、Wiki 页面与版本 | Harness `KernelClient.search` |
| `audit.py` / `notifications.py` / `relays.py` | 双署审计、通知收件箱、推送/事件 relay | Web Console / worker |
| `models_admin.py` / `insights.py` | 模型提供方配置 / 连通性测试、洞察规则 | Web Console 管理台 |
| `biz_registry.py` / `internal_biz.py` | 业务服务注册、Kernel→业务服务内部桥 | 业务服务 API |
| `internal_harness.py` | Harness 专用内部桥（`X-Service-Token` + `X-Act-As-User-Id`、检索/验证/桌面设备校验与双署名审计） | Harness `KernelClient` |
| `desktop_bridge.py` / `external_mcp.py` | 桌面端设备配对/吊销（单目录红线）、外部 MCP 登记/SSRF 拦截/委托裁剪 | Web Console / Harness |
| `collab.py` + `collab_*_routes.py` / `space_chat.py` | 协作目标/任务 DAG、提案、待办、模板、Webhook 与轻群聊（已拆为 ≤600 行子路由） | Web Console / Harness |
| `chat.py` / `stewards.py` / `agents_hub.py` + `agents_hub_*_routes.py` / `channel_runtime.py` / `skill_library.py` | Web 会话网关、助手挂载/通道/模型池、技能库（模型实时上游推理经 `harness_bridge.py` 委派至 Harness `/api/harness/internal/llm/raw-proxy`） | Web Console / Hermes / Worker |
| `system.py` / `workstation.py` / `mcp.py` | 能力发现、配置限额、功能台账、工作台与 MCP 工具网关 | Web Console / 外部 MCP |

## 4. 关键数据流（改前先画一遍）

### 4.1 快问（Harness）

1. 浏览器 `harness/web-chat/index.html` 调 `POST /api/v1/chat/ask`，带 `Authorization: Bearer <用户 token>`。
2. `harness/app/dependencies.py: get_caller` → `KernelClient.me()` 校验用户与租户；会话按 `user_id` 隔离。
3. `harness/app/llm.py: answer_question`
   - 调 `KernelClient.search()` → Kernel 在 SQL 层做 ACL 与隐私出口闸门，返回命中 hits；
   - `resolve_model_config()`：先读 Kernel `/internal/harness/model-config`（租户默认 `text_llm`），否则读环境变量 `LLM_BASE_URL / LLM_API_KEY / LLM_MODEL_ID`；
   - `_request_completion()`：`chat_completions_url()` 兼容带/不带 `/v1` 的 base URL；失败不抛给用户，降级为检索摘要并返回 `model_error`。
4. `store.add_message()` 保存用户与助手消息；响应包含 `citations / model_used / model_error`。

### 4.2 业务服务注册与菜单

1. `business-services/<id>/module.yaml` 描述权限、菜单、委托范围、MCP 工具、`web_entry_url`。
2. Kernel `biz_registry/loader.py` 只读解析 YAML 并校验契约，`refresh_registry_from_db()` 自动合并 `registered_services` 数据库登记行并按租户开关控制可见性。
3. Web Console 调 `/api/v1/system/capabilities` 取 `biz_modules`，点击菜单新窗口打开 `web_entry_url`。
4. 业务服务 API 通过 `api/kernel_client.py` 调 Kernel `/api/v1/internal/biz/*` 拿用户与权限上下文；不 import Kernel 代码。

### 4.3 模型配置

- 管理台：`web-console` 模型面板 → Kernel `models_admin.py`（`AiModelProvider`，API Key 用 `MODEL_ENCRYPTION_KEY` 加密，返回仅掩码）。
- Harness：只通过 `internal_harness.py` 拿明文 Key（要求共享 `INTERNAL_SERVICE_TOKEN` + 用户 Bearer），绝不写日志。
- 环境变量兜底仅用于本地联调；生产优先使用租户模型管理台。

## 5. 表归属与隔离

| 数据库 | 迁移版本表 | 表/前缀 | 所有者 |
| --- | --- | --- | --- |
| `drawer_hub` | `alembic_version` | 租户、组织、抽屉、资产、ACL、审计、`ai_model_providers`、`registered_services` 等 | Kernel 独占 |
| `drawer_hub_harness` | `alembic_version_harness` | `harness_chat_sessions`、`harness_chat_messages` | Harness 独占 |
| `drawer_hub_massage` | `alembic_version_biz_massage_store` | `biz_massage_*` | `business-services/massage_store` 独占 |

新增业务服务：复制 `business-services/_template/` → 改 `module.yaml` 的 `id` → 建独立迁移版本表 `alembic_version_biz_<id>` → 表名只用 `biz_<id>_` 前缀 → 不在 Kernel 任何文件中出现行业词。

## 6. 查询代码的推荐姿势

```powershell
# 找所有 Kernel 路由定义
rg -n "@router\.(get|post|put|patch|delete)" kernel/app/api/routes

# 找某业务词是否泄漏到 Kernel（应为空）
rg -n "massage|门店|技师" kernel/app kernel/tests

# 找 Harness 是否 import 了 Kernel 内部模块（应为空）
rg -n "from app\.(api|services|models|biz_registry)|import app\.(api|services|models)" harness/app kernel/tests/test_biz_boundary.py

# 找某个前端面板
rg -n "export function .*Panel|function .*Panel" web-console/src/components

# 找所有测试入口
rg --files kernel/tests harness/tests business-services/massage_store/tests web-console/src/components/__tests__
```

## 7. 改动检查清单

- 改 Kernel 路由/服务：先 `rg` 调用方 + 旧过渡依赖（见 §3 遗留表）；补回归测试。
- 改 Harness：保持 `app/routes` 只做 HTTP 编排，`llm.py` 不泄露密钥/不绕过 Kernel 检索；跑 `pytest tests -p no:cacheprovider`。
- 改业务服务：只动 `business-services/<id>/` 内文件；同步 `module.yaml` 与独立迁移；跑契约测试与前端 `npm run build`。
- 改 UI：设计令牌在 `web-console/src/app/globals.css`（Design System v2 区块）与业务 `web/app.css`；组件统一走 `ui.tsx`。
- 新增/修改 Docker 清理：只改 `scripts/cleanup-legacy-docker.ps1` 白名单，先 `-Json` 预演再 `-Execute`。
- 收尾：跑 `pwsh -NoProfile -File scripts\verify-all.ps1 -SkipKernelFull`；Kernel 全量需 QA 测试库（见交接文档）。
