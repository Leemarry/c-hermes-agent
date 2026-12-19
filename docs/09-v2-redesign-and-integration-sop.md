# 09. v2 二次调整与全链路打通开发 SOP（计划 · 分析 · 执行 · 验收检测）

> 日期：2026-12-19
> 状态：**两人执行中，验收以 v2-stage1-lead-acceptance.md 为准**
> 依据：[AGENTS.md](../AGENTS.md)、[07-active-hub-and-pluggable-agent-architecture.md](07-active-hub-and-pluggable-agent-architecture.md)、[08-ai-team-division-strategy.md](08-ai-team-division-strategy.md)、[v1 复盘](v1-retrospective/README.md) 及 [59 秒参考录屏逐帧分析](v1-retrospective/analysis/SUMMARY.md)。
> **红线提示**：本文档不包含任何密码、Token、API Key 或 OAuth 密钥明文；执行期间禁止在群聊、日志、代码或文档中写入凭据。

---

## 0. 已冻结的决策总表（v2 拍板口径）

以下 7 项已与负责人确认，作为本轮唯一口径，执行过程中如需变更必须先回改本表：

| # | 决策项 | v2 冻结方案 |
| :--- | :--- | :--- |
| 1 | **Agent 生态范围** | 收敛为**统一多角色助手中心**：一等公民跑通 `Hermes` 插件 + 自研运行时 / `harness-agent`（`ENGINE_KIND=self` 为服务器默认；`native` `codexhost` 桥仅在装有 `codexhost` 的宿主运行）；`Muse` / `LangChain` / `Dify` 预留标准 MCP + `custom` 挂载，本轮不另起独立服务。 |
| 2 | **主导航与 Web 对话** | 一级导航收为 5 项：**`工作台`（抽屉/Wiki/搜索） / `对话`（本轮接通站内单聊，Agent 群聊预留二期） / `待办` / `我的助手`（3 步向导 + 管理） / `管理后台`（管理员可见）**。 |
| 3 | **核心架构升级：多租户 + 独立 Agent 实例** | **租户（`Tenant`）= 公司**，数据、Agent、模型配置、通道账号全部严格按租户隔离。**每个 Agent 是完全独立实例**：独立模型配置 + 独立通信通道账号绑定 + 独立人设/Prompt/工具集；同一 Agent 可分配给员工私聊和/或投放入群聊（**模型/人设/工具一致，但权限范围严格按入口隔离，群聊严禁穿透私有抽屉**）。员工可持有多个 Agent，上限由租户管理员策略控制。 |
| 4 | **多租户落地深度** | v2 **一次性打好 `tenant_id` 数据底座**（新增 `tenants` 表 + 迁移 `0008` + 回填默认租户），所有查询/ACL/模型池/通道/审计强绑定 `tenant_id`；运营体验上先跑单租户，不做 SaaS 计费与自助注册门户。 |
| 5 | **两层模型体系** | ① **租户模型池**（厂商预设向导 + 后台知识库解析/识图/向量默认槽位，支持单个多模态模型兼任文本+识图）；② **每 Agent 独立模型绑定**（可从租户池下拉自选，也支持填私有 Key 与参数覆盖；由 `harness-agent` 运行时统一读取，不再重复配环境变量）。 |
| 6 | **权限与首期真机通道** | 租户超管统管创建/分配 Agent 与模型/通道配额；员工使用已分配 Agent（或在配额允许下自建个人 Agent）。v2 首期真机验收只打通 **飞书（独立 Bot 扫码 + 私聊/群聊）**；企微/个人微信/邮箱保留下拉与后台开关待下一批真机接入；QQ/钉钉/元宝标记“敬请期待”。 |
| 7 | **执行协作与验收标准** | 仅 Codex（Lead）和 Qoder CN 两人。Backend-B 与 Frontend-B 是 Qoder CN 分批执行的两组任务。所有开发、构建、测试在 Ubuntu 服务器执行。验收标准：**新账号 3 分钟内完成“登录 → 配/选模型 → 建独立 Agent → 扫码接飞书 → 在 Web 单聊和飞书问抽屉资料均拿到有依据的回答”**。 |

---

## 第一部分：现状分析（Analysis）

### 1.1 已有可复用硬底座（禁止推倒重来）

| 模块 | 当前位置 | 已有能力 |
| :--- | :--- | :--- |
| 数据层（34 张表，迁移 `0001–0007`） | `backend/app/models/*`、`backend/alembic/versions/` | 抽屉/配额池/动态授权/申请审批、不可变 `origin_id`/版本 Diff/分享、Append-Only 审计/通知投递、`wiki_pages/revisions/citations`、`document_chunks`（pgvector）、`ai_model_providers`、`agent_tokens/delegation_grants`、`agent_personas`、`steward_mounts`、`channel_bindings`、`channel_delivery_logs`、`external_identity_links/auth_sessions` |
| 权限与知识流水线 | `backend/app/services/*` | `permission_service`、`quota_service`、`pipeline_service`、`wiki_service`、`search_service`、`audit_service`、`event_service`、`digest_service`、`steward_service`、`ai_client` |
| 扫码建飞书机器人 | `frontend/src/components/FeishuBotModal.tsx` + `backend/app/api/routes/stewards.py` | `/mounts/{id}/feishu` 已支持扫码新建、关联已有机器人、验证、选群与解除关联（**只是被藏在超管后台深处**） |
| 外部 Hermes 插件 | `plugins/hermes-drawer-hub/` | 插件元数据、SKILL、MCP 模板、Cron 预设、`feishu_service.py`（镜像已可离线测） |
| 自研通道腿 | `services/channel-agent-runtime/` | 飞书/企微长连接（本地有未提交扩写）/个人微信 iLink/邮箱 SMTP+IMAP、Cron 简报、claim/report 防重投递 |
| 自研/原生大脑桥 | `services/harness-agent/` | `ENGINE_KIND=self`（多轮 Tool-Calling 循环）与 `native`（`codexhost` CLI 契约），已带 `steward_resolve_context` 与工具白名单校验 |

### 1.2 造成“乱”和“没打通”的 6 个真实病根

1. **没有多租户层**：`backend/app/models/` 全表 **0 处 `tenant_id`**；`ai_model_providers.provider_key`、`users.username`、`channel_bindings (platform, external_chat_id)`、`external_identity_links (platform, external_user_id)` 全是全局唯一，无法隔离多家公司。
2. **模型与通道未绑定到独立 Agent**：
   - `ai_model_providers` 是全局表，且 `provider` 自动加 `custom_` 前缀同名覆盖；`harness-agent` 只读环境变量 `AGENT_MODEL_*`，不读后台配置；
   - `StewardMount` 目前没有独立模型绑定字段、没有独立多平台通道账号表、没有员工分配关系表。
3. **“飞书”被拆成 3 件互不解释的事**：
   - ① 平台/挂载飞书机器人（`FeishuBotModal.tsx`，藏在超管“管家挂载与通道中心”）；
   - ② 个人飞书 OAuth 身份绑定（`IdentityLinkCard.tsx`，生产没配 `FEISHU_OAUTH_*` 时 `identity.py:45` 抛 `503`，卡片红框 + 右上角红 toast 同时轰炸用户）；
   - ③ Agent Token + Web 显式委托矩阵（`AgentsConsole.tsx`，raw scope 术语直接甩给员工）。
4. **“大脑”和“通道”是两截断开的进程**：
   - `channel-agent-runtime` 只做通道收发和固定“简报 / `/digest`”触发；
   - `harness-agent` 只做单次 `probe`/`ask` CLI，不常驻接通道消息。两者尚未串成“飞书发问 → 通道接收 → 上下文解析 → 调大脑 + MCP 查抽屉/Wiki → 回消息”的闭环。
5. **产品信息架构是工程调试台，不是用户向导**：
   - `frontend/src/app/page.tsx:431-438` 一级导航直接暴露 6 个后台模块词；
   - `AgentsConsole.tsx` 一页塞了 8 块功能；没有参考录屏（`f001–f023`）里的 **“按 Agent 头像切换 → 独立模型/通道双栏 → 新建 3 步向导（选人设 → 选技能与授权 → 自动就绪）”**；
   - **缺少 Web 站内对话页**；
   - `ModelsAdminPanel.tsx` 暴露 `provider / base_url / api_protocol / model.id / capability_slot` 等开发者字段，没有厂商预设。
6. **具体工程 Bug 与基线分叉**：
   - `frontend/src/components/AgentsConsole.tsx:147` 硬编码 `${window.location.hostname}:8100`，生产仅暴露 80 反代，复制的 MCP URL 外网不可达；
   - 登录页关闭演示账号后无引导提示（截图 `05`）；
   - **本地与服务器基线分叉**：`docs/v1-retrospective/README.md` 记录服务器为 `1cb854d`，本地 `lead` 分支已在 `4dcee75`（多了 `harness-agent`），且本地工作区有 4 个未提交改动（`channels.py`、`test_runtime.py`、`stewardCenterLogic.ts`、`services/channel-agent-runtime/README.md`）。

---

## 第二部分：目标架构与计划（Plan）

### 2.1 数据模型增量契约（新增迁移 `0008_multitenant_independent_agents.py`，不改 `0001–0007`）

> 复用现有 `StewardMount` 作为统一“Agent 实例”实体，避免再造一张平行的 `agents` 表造成双轨混乱。

1. **新增 `tenants` 表**：
   - `id`, `slug` (unique), `name`, `status` (`active|disabled`), `max_agents` (int), `max_channel_accounts` (int), `allow_employee_create_agent` (bool), `allow_private_model_key` (bool), `settings_json` (JSONB), `created_at`。
   - 迁移时插入 1 条默认租户（如 `slug='default'`），并回填所有存量记录的 `tenant_id`。
2. **全核心表加 `tenant_id` 外键（NOT NULL + 索引）并改复合唯一键**：
   - 涉及：`departments`, `users`, `user_groups`, `sub_admin_scopes`, `audit_penetration_tickets`, `quota_pools`, `drawers`, `access_requests`, `collections`, `origin_records`, `asset_nodes`, `asset_versions`, `asset_shares`, `promotion_requests`, `audit_logs`, `notification_subscriptions`, `user_notification_endpoints`, `event_deliveries`, `ai_model_providers`, `agent_tokens`, `agent_delegation_grants`, `wiki_pages`, `wiki_revisions`, `wiki_citations`, `document_chunks`, `agent_personas`, `steward_mounts`, `external_identity_links`, `external_identity_auth_sessions`, `channel_bindings`, `channel_delivery_logs`。
   - 关键唯一约束改为租户作用域：
     - `users`: `UNIQUE(tenant_id, username)`
     - `ai_model_providers`: `UNIQUE(tenant_id, provider_key)`
     - `external_identity_links`: `UNIQUE(tenant_id, platform, external_user_id)`
     - `channel_bindings`: `UNIQUE(tenant_id, platform, external_chat_id)`
     - `wiki_pages`: 保持 `(drawer_id, slug)`，但查询必须联带 `tenant_id` 校验
   - **`audit_logs` 保持只增不删（Append-Only）**，迁移回填 `tenant_id` 需先临时关闭/或在无保护的初始化迁移中完成，迁移后立即恢复触发器/权限保护。
3. **扩展 `steward_mounts`（升级为“独立 Agent 实例”）**：
   - `owner_user_id`（可空：公司级为 NULL，个人级必填，且校验同租户）；
   - `model_provider_id`（FK `ai_model_providers.id`，nullable → 为空时回退租户默认 `text_llm`）；
   - `model_override_json`（JSONB：允许存 `model_id` / `base_url` / `api_protocol` / `temperature` / `max_tokens` 与加密后的私有 `api_key_encrypted`——**任何 GET 接口绝不回显明文 Key，仅返回 `has_api_key: bool` 与掩码**）；
   - `entry_modes_json`（JSONB，如 `["dm", "group"]`，控制该 Agent 允许私聊、群聊还是两者皆可）。
4. **新增 4 张轻量业务表**：
   - `agent_assignments`：`(tenant_id, mount_id, user_id, role, assigned_by, created_at)`，UNIQUE `(mount_id, user_id)` — 控制哪些员工可使用/配置该 Agent；
   - `agent_channel_accounts`：`(id, tenant_id, mount_id, platform, account_label, external_app_id, bot_open_id, credentials_encrypted, status, last_heartbeat_at, last_error, created_at, updated_at)`，UNIQUE `(mount_id, platform)` 及 `(tenant_id, platform, external_app_id)` — **让每个 Agent 独立持有自己的飞书/企微/微信账号凭证**；
   - `web_chat_sessions`：`(id, tenant_id, user_id, mount_id, title, created_at, updated_at)`；
   - `web_chat_messages`：`(id, tenant_id, session_id, role, content, citations_json, tool_calls_json, audit_log_id, created_at)`。

> **扩展说明**：如需要“租户模型池默认项”与“Agent 私有模型配置”并存，`ai_model_providers` 保持作为租户模型池（增 `scope='tenant_pool'|'agent_private'` 可选字段，或私有 Key 仅存 `steward_mounts.model_override_json`）；建议 **私有 Key 直接存 `steward_mounts.model_override_json` 加密列**，避免污染租户模型池列表。

### 2.2 API 契约与链路打通设计

1. **能力探测端点（消除前端红字 `503`）**：
   - `GET /api/v1/system/capabilities`（仅返回非敏感布尔值）：`{ feishu_oauth_enabled, feishu_bot_qr_enabled, channel_runtime_enabled, has_default_text_model, has_default_vision_model, has_default_embedding_model, demo_accounts_enabled, tenant_name }`。
   - 未开启的能力，前端展示灰态“待管理员开通”或折叠隐藏，**严禁弹红色报错/toast**。
2. **模型预设与统一解析**：
   - `GET /api/v1/admin/models/presets`：内置 `DeepSeek`、`腾讯云混元`、`通义千问 / Qwen-VL`、`Ollama 本地`、`自定义 OpenAI 兼容` 预设（仅模板 URL 与推荐模型名，不含 Key）；
   - 唯一运行时模型入口为 `POST /api/v1/stewards/runtime/chat`，仅挂载专用 Bearer 可用。请求为 `{context, messages, tools?}`。context 复用 StewardResolveContextIn 的 platform、external_chat_id、sender_external_id、target_mount_id。messages 使用 Chat Completions 消息格式，支持受限的工具往返。tools 仅允许服务端确认可用的函数。限制消息、工具数量和内容长度，拒绝额外字段、客户端指定模型、地址或密钥。
   - 每轮重新调用 resolve_steward_context，校验当前租户、目标挂载、启停状态、分配、群聊或私聊身份、Web 授权及各工具的抽屉范围。禁止向模型传递已撤权或关闭 AI 处理的抽屉资料，工具结果须由可信来源校验。代理不授予工具执行权，执行仍走受限 MCP。
   - 模型只从当前挂载的配置和本租户模型池解析。显式配置失效不得静默改用其他模型。私有覆盖与模型池的密钥各自独立，禁止把池密钥转发到覆盖地址。返回 `{choices:[{message:{role:"assistant",content,tool_calls?}}]}`，仅保留授权工具。未认证 401，权限不足 403，格式错误 422，无可用模型 503，上游失败 502 或超时 504。审计只记主体、挂载、模型标识及结果，响应、日志和审计不回显密钥、原始请求和上游错误正文。
   - 连通检测、文本、视觉与工具回合按 openai_chat 或 openai_responses 统一分流，适配多轮调用与工具结果，向量维持独立 embeddings 路径。自研引擎默认经中枢，不要求重复配置 AGENT_MODEL_*。验收用隔离库和模拟上游。
   - 对外部 `native`（`codexhost`）挂载，仍保持只传上下文与 MCP 白名单，不向外泄露中枢存的模型 Key。
3. **Agent 统一中心接口（整合 Persona + Mount + Assignment + Model + Channel）**：
   - `GET /api/v1/agents/hub`：当前员工可见的 Agent 列表（自己拥有 + 管理员分配给自己的），含人设、技能、绑定模型摘要（脱敏）、通道接入状态（已接入/未接入/待开通）、可用入口（`dm`/`group`）；
   - `POST /api/v1/agents/hub/wizard`：3 步向导原子创建 Agent（创建/选 Persona + 初始化 `StewardMount` + 绑定模型/继承默认 + 创建受限 `AgentToken` 与员工勾选的 `AgentDelegationGrant` 场景模板 + 校验租户 `max_agents` 配额），全程双署名写审计；
   - `PUT /api/v1/agents/hub/{mount_id}/model`：切换/覆盖该 Agent 独立模型（校验 `allow_private_model_key` 策略）；
   - `POST /api/v1/agents/hub/{mount_id}/channels/{platform}/bind`：复用现有 `FeishuBotModal` 状态机（`status/scan/poll/verify/confirm/cancel/chats/unlink`），读写 `agent_channel_accounts`，校验租户 `max_channel_accounts` 配额；
   - `POST/DELETE /api/v1/agents/hub/{mount_id}/assignments`：租户超管分配/收回员工使用权。
4. **Web 站内单聊接口**：
   - `GET/POST /api/v1/chat/sessions`、`GET /api/v1/chat/sessions/{id}/messages`、`POST /api/v1/chat/sessions/{id}/messages`（SSE 流式或同步返回），后端走同一套 `steward_resolve_context(dm_mode)` → 调 `harness-agent` `SelfLoopEngine`（复用同一库代码）→ 调受限 MCP → 返回带抽屉/Wiki 引用的回答 + 记录审计日志。
5. **“通道 + 大脑”闭环接线**：
   - 在 `services/channel-agent-runtime/` 内新增轻量 `brain_client`（通过 HTTP 调中枢 `/api/v1/stewards/runtime/ask` 或本地 import `harness-agent` `SelfLoopEngine` 走中枢 MCP）：
     - 飞书群 `@机器人` / 飞书私聊消息 → 不再只匹配“简报 / `/digest`”，而是走：
       `事件校验 → 匹配对应 agent_channel_accounts 的 mount_id → steward_resolve_context → 调大脑循环（带 allowed_tools 与该 Agent 独立模型）→ 查抽屉/Wiki/待办 → 原会话回复`。
     - 保留原有“简报 / `/digest`”与 Cron 主动播报，继续严格走 `channel_delivery_logs` 原子 `claim/report` 防重。
6. **修复历史 Bug**：
   - `AgentsConsole.tsx:147` 改为 `window.location.origin`（同源反代 `/api/v1/mcp`）或 `NEXT_PUBLIC_PUBLIC_API_BASE`；
   - 登录页补充静态提示：“账号由企业管理员发放，如需开通或重置密码请联系管理员”。

### 2.3 目标 Web 信息架构（对齐录屏 `f001–f023`）

```text
一级导航（左侧精简至 5 项）：
├── 工作台          # 抽屉树 / 文件与图库 / LLM Wiki / 全库检索（保留现有核心资产）
├── 对话            # 站内单聊：左侧 Agent 头像列表 + 会话列表（“Agent 群聊”标“二期预留”）
│                   # 中间干净对话框 + 3 条快捷提问 + 引用溯源卡片
├── 待办            # 加入申请 / 内容审核 / Wiki 候选修订（沿用现有 Approvals）
├── 我的助手        # 主区按 Agent 头像横排切换（+ 新建助手）
│   ├── 提示条      # “当前配置仅作用于【XX助手】，不影响其他助手”
│   ├── 左栏：模型   # 下拉选租户池预设 / “独立自定义 Key”折叠区 → 一键测试并启用
│   ├── 右栏：通道   # 飞书（已可用：扫码新建 / 关联已有 / 已接入群列表）；
│   │               # 企微/个人微信/邮箱（未开通灰态）；QQ/钉钉/元宝（敬请期待）
│   ├── 它能做什么   # 4 个白话场景卡片（查资料 / 读知识库 / 建协同空间 / 代审批），
│   │               # 勾选并点确认即落盘 AgentDelegationGrant（Fail-Closed 红线不放松）
│   └── 折叠：高级   # 底层权限矩阵、MCP JSON 片段（已修同源 URL）、飞书个人 OAuth 绑定、
│                   # 通知偏好、Webhook/SMTP、投递日志（仅在管理员或展开后可见）
└── 管理后台        # 仅 tenant_admin / super_admin 可见
    ├── 租户与组织   # 部门/用户/组/配额池/Agent 配额与创建策略
    ├── 模型池       # 厂商预设向导 + 后台知识库默认（文本/识图/向量）+ 高级 JSON 模式
    ├── 通道与日志   # 全局开关、群↔抽屉白名单矩阵、唯一主播报者、运行与投递日志、外部挂载导出
    └── 审计与血缘   # Append-Only 审计账本 + 穿透工单
```

**新建助手 3 步向导（直接对应录屏 `#002–#014`）**：
1. **第 1 步「你想让我成为谁？」**：起名 + 选预设角色卡片（默认助手、产品经理、程序员、设计师、行业分析师、投研助理、自定义），选中自动填入名字与默认提示词。
2. **第 2 步「技能、抽屉与授权」**：默认勾选角色专属技能 + 选择默认模型（默认继承租户推荐模型，可当场切）+ **用白话勾选“允许它帮我做什么”和可访问抽屉（显式确认 Web 委托）**。
3. **第 3 步「自动就绪」**：分步进度反馈（创建人设 → 绑定模型 → 初始化授权与技能）→ 出现 **`已就绪！`** → 双按钮：**`开启对话`** / **`继续配置通道`**（直跳飞书扫码弹窗）。

### 2.4 七大安全红线（`AGENTS.md` 六条 + 新增租户硬隔离）

1. **租户硬隔离（新增 #7，Fail-Closed）**：所有 SQL 查询（含检索、向量 `document_chunks`、Wiki、模型池、Agent、通道账号、审计）必须显式带 `tenant_id = current_tenant_id`，禁止跨租户读写或内存过滤。
2. **抽屉 ACL 与检索原子绑定**：保留原有 `drawer_id` SQL 层强过滤；被踢出成员与其名下 Agent 毫秒级失效。
3. **同 Agent 双入口隔离**：同一 Agent 即使在私聊和群聊共用模型/人设/工具，**`group_mode` 必须仅限群↔抽屉白名单，绝对禁止读取拥有者或提问者的个人私有抽屉**；`dm_mode` 严格取“提问者本人权能 ∩ Web 显式委托”。
4. **AI 委托三重校验 + Web 显式确认**：白话场景卡片只是展示封装，后端仍严格落盘 `AgentDelegationGrant`，未勾选一律拦截。
5. **凭据零泄露**：`agent_channel_accounts.credentials_encrypted`、`model_override_json.api_key_encrypted`、`AgentToken` 原文、OAuth `code/state` 禁止回显在 GET、日志、报错串、URL 或导出模板中。
6. **血缘不可断链 + 审计 Append-Only + 原始文件不可变**：全链路保留。
7. **白盒 UI 对等**：任何 AI/MCP/通道自动动作在 Web「待办 / 审计 / 投递日志 / 对话引用」均可查看来源并人工干预。

### 2.5 明确不做（v2 Non-Goals，防范围蔓延）

- 不做 SaaS 自助注册租户、子域名路由、多租户计费结算界面；
- 不在本轮真机接入 QQ / 钉钉 / 元宝，不强求本轮真机验收企微 / 个人微信 / 邮箱（保留现有骨架与开关）；
- 不在本轮上线 Web 多角色“Agent 群聊”房间（先做单聊闭环，侧边栏仅留二期占位）；
- 不在本轮开发 LangChain / Dify 专用插件包（统一走标准 MCP + `custom` 挂载文档）；
- 不在本轮开启容器 Shell 沙箱、浏览器操控、自动改写 Skill 等高危扩展槽位。

---

## 第三部分：分阶段执行 SOP（Execution — 两人分工）

### Stage 0：基线对齐与止血（开干前必做，`Lead` 负责）

- [x] 在 Ubuntu 服务器 `/home/ubuntu/projects/c-p` 执行只读核查：`git status`、`git log -n 10 --oneline`、`.env` 权限（确认 `600`）、`docker compose ps`（**严禁触碰 TDengine 三个容器**）。
- [x] 对比服务器 `1cb854d` 与本地 Windows `4dcee75` 及 4 个未提交改动（`channels.py`、`test_runtime.py`、`stewardCenterLogic.ts`、`README.md`）：决定合并/留存并推到唯一权威 `lead` 分支，打基线 tag `v1-baseline`。
- [x] 执行数据库逻辑备份（`pg_dump` 保存到服务器备份目录，不进 Git）。
- [x] 从权威 `lead` 拉出独立工作树：`backend-b` 与 `frontend-b`（禁止共享工作树切分支，禁止并发共用同一测试库）。

### Stage 1：契约与隔离测试（Lead 终审，按接口分批冻结）

- [x] 更新 `docs/06`（表结构）、`docs/07`（多租户与独立 Agent 实例契约）与本 SOP 变更记录。
- [x] 编写迁移 `backend/alembic/versions/0008_multitenant_independent_agents.py` 与对应 SQLAlchemy 模型（`tenants`、全表 `tenant_id`、`steward_mounts` 扩展、`agent_assignments`、`agent_channel_accounts`、`web_chat_sessions/messages`）。
- [ ] 冻结后端 Pydantic 契约（`backend/app/schemas/`）与前端契约（`frontend/src/lib/types.ts`、`frontend/src/lib/api.ts`）。
- [ ] 编写先红安全测试 `backend/tests/test_v2_tenant_and_agent_isolation.py`：跨租户越权读写/检索/模型/通道/审计全部拦截；同 Agent 群聊无法读私有抽屉；未确认委托 Fail-Closed；私有 API Key 不回显。

### Stage 2：两人并行开发

| 角色 | 独占文件范围 | 核心任务清单 |
| :--- | :--- | :--- |
| **Codex（Lead）** | 契约文档、独立边界测试、集成工作树及部署 | 冻结契约、审查红线、复验、退回、合并、部署与回滚验证。 |
| **Qoder CN（核心模块，分批交付）** | `backend/app/models/*`, `backend/alembic/*`, `backend/app/schemas/*`, `backend/app/api/deps.py`, `backend/app/services/{permission,audit,steward,event}_service.py`, `backend/app/api/routes/{mcp,stewards(核心鉴权)}.py`, `services/harness-agent/*`, `services/channel-agent-runtime/runtime.py`, `frontend/src/lib/{types,api}.ts`, 对应模块测试 | 1. 在鉴权依赖注入 `current_tenant_id`，全 SQL 层强带 `tenant_id`（含 `search_service` 向量召回与 `wiki_service`）；<br>2. 实现 `/api/v1/stewards/runtime/chat`（内部模型解析代理，API Key 不出中枢）与 `steward_resolve_context` 返回独立模型/通道元信息；<br>3. 打通 `channel-agent-runtime` → 大脑循环（`SelfLoopEngine`）→ 受限 MCP → 原飞书会话回复的完整闭环；<br>4. 实现 Web 单聊接口 `/api/v1/chat/*`（SSE 或同步 + 引用溯源 + 审计）；<br>5. 保持 `native` `codexhost` 桥向后兼容。 |
| **Qoder CN · `Backend-B`** | `backend/app/api/routes/{models_admin,agents_hub,system}.py`（新路由）、`backend/app/services/model_presets.py`、`services/channel-agent-runtime/channels.py`（飞书交互回复钩子）及对应单测 | 1. `GET /api/v1/system/capabilities`（能力布尔开关，无敏感信息）；<br>2. `GET /api/v1/admin/models/presets`（DeepSeek/混元/通义千问/Ollama/自定义预设）；<br>3. `agents_hub` CRUD：`/hub` 列表、`/hub/wizard` 原子创建（含配额检查与调 `record_audit`）、`/hub/{id}/model`、`/hub/{id}/assignments`、`/hub/{id}/channels/{platform}/bind`（复用现有飞书状态机读写 `agent_channel_accounts`）；<br>4. 单测覆盖配额上限、参数校验、脱敏返回（无明文 Key）。 |
| **Qoder CN · `Frontend-B`** | `frontend/src/app/page.tsx`、`frontend/src/components/**`（不改 `types.ts`/`api.ts`） | 1. 重排 5 项主导航（`工作台 / 对话 / 待办 / 我的助手 / 管理后台`）；<br>2. 实现「新建助手 3 步向导」（选角色→技能与白话授权确认→进度就绪→开启对话/接飞书）；<br>3. 实现「我的助手」主视图：顶部头像切换 + 左栏模型（预设下拉 + 独立自定义折叠） + 右栏通道（直接挂载 `FeishuBotModal` 扫码流；未开通灰态；QQ/钉钉/元宝敬请期待） + 白话授权卡片 + 折叠高级区；<br>4. 新建站内「对话」单聊视图（带 3 条推荐提问、抽屉/Wiki 引用卡片）；<br>5. 重做管理后台「模型池」预设向导，高级 JSON 折叠；<br>6. **修复 `AgentsConsole.tsx:147` `:8100` 硬编码**；屏蔽未配置 `503` 红框/红 toast；登录页加管理员发放密码提示。 |

> **协作约定**：Qoder CN 按已冻结契约在对应工作树分批提交。契约不足或权限歧义先交 Codex 定案。仅 Codex 合并和部署。

### Stage 3：审核合并与服务器联调部署（`Lead` 负责）

- [ ] 逐个 PR/分支审查：确认无越界改动、无硬编码 Key/IP/端口、所有 SQL 带 `tenant_id`、写操作均双署名 `record_audit`、未提交 `frontend/tsconfig.tsbuildinfo`。
- [ ] 在 Ubuntu 服务器一次性测试库跑通 `alembic upgrade head`（确认 `0001 → 0008` 幂等且存量数据无损）。
- [ ] 合并进 `lead` 后重建：`docker compose up -d --build api worker web`（及启用飞书时 `--profile channel-runtime` 或 `--profile hermes-feishu`）。
- [ ] 在管理后台配置 **1 个真实模型（`text_llm`，支持视觉优先）** + **1 个飞书测试群自建应用机器人**，不接真实企微/个人微信/邮件。

---

## 两人交接与变更记录

阶段证据、未通过项及复测范围见 [云端验收记录](v2-stage1-lead-acceptance.md)。

2026-12-19 起只有 Codex 与 Qoder CN。上表是工作范围。Codex 负责契约终审、前端衔接、独立边界测试、集成及部署。Qoder CN 负责核心模块实现与返修，按批次接手后续向导和对话任务。每批交付提交号、改动范围与测试结果。双方在不同服务器工作树操作，禁止并发复用测试库。

- 服务器 lead 及 v1-baseline 指向 1cb854d。本机 4dcee75 与四处改动保留在原处，服务器已有对应运行时与界面改动。V2 先进入 v2-redesign 集成验证。
- 迁移文件使用 §2.1 的文件名，实际 Alembic revision 为 0008_multitenant_agents。
- 系统能力仅供 Web 登录用户，预设仅供 Web 超管。预设数组字段为 id、name、base_url、api_protocol、model_id。候选模型与实际解析规则一致，优先默认项，其次选最近更新项。
- 真实外部通道及 OAuth 未获授权，Stage 3 相关操作保持待验。禁止在未获授权时发送消息或调用真实外部服务。
- 复盘与参考素材在原始交接目录，未随服务器代码分支打包。

---

## 第四部分：后续检测与验收门禁（Verification & Gates）

### A. 自动化质量门禁（全部通过方可合并/上线）

```bash
# 1. 从云端集成工作树运行。仅在已注入一次性测试容器连接信息的独立 shell 执行
# conftest 会清表。禁止加载生产 .env，禁止连接生产 DB 或 Redis
cd /home/ubuntu/projects/c-p-worktrees/v2-redesign
: "${DATABASE_URL:?请先配置独立临时数据库}" "${REDIS_URL:?请先配置独立临时 Redis}"
(cd backend && ruff check app tests && pytest -q)
# 迁移往返由 test_v2_tenant_and_agent_isolation.py 在额外创建的测试库内执行
# test_wizard_roundtrip.py 需完整前端树和 Node 22.6+，验收时不得跳过

# 2. 通道运行时 & 大脑桥 & Hermes 插件
ruff check services/channel-agent-runtime services/harness-agent
python -m pytest services/channel-agent-runtime/tests -q
python -m pytest services/harness-agent/tests -q

# 3. 前端
(cd frontend && node --test src/components/__tests__/*.mjs && npx tsc --noEmit --incremental false && npm run build)

# 4. 硬编码与敏感信息静态巡检
git grep -l ":8100" -- frontend/src/  # 仅服务端代理的 localhost 回退可保留
git status --short  # 确认无 .env、密钥、tsconfig.tsbuildinfo
```

### B. 安全红线必测矩阵（8 项全绿）

| # | 检测项 | 预期结果（Fail-Closed） |
| :--- | :--- | :--- |
| 1 | **跨租户硬隔离** | 租户 B 用户/Agent 查询、向量检索、Wiki、模型池、通道账号、审计、飞书绑定，均返回空或 `403/404`，零串租户数据 |
| 2 | **同 Agent 双入口隔离** | 同一 Agent 配有员工私聊和公司群聊：群聊内 `@` 它问“某员工私有抽屉文件名”，必须拒答/搜不到；私聊内可正常回答 |
| 3 | **成员踢出瞬时失效** | 将员工移出协同抽屉后，其本人与名下所有 Agent Token、飞书私聊立即无法读取/搜索/收推送 |
| 4 | **配额防超卖** | 超过租户 `max_agents` 或 `max_channel_accounts` 或抽屉 `10G→1G` 限额时，原子拒绝并提示 |
| 5 | **Web 委托显式确认** | 未在「它能做什么」勾选“代审批”时，无论在 Web 对话还是飞书私聊发出审批指令，中枢必须拒绝并记审计 |
| 6 | **凭据零泄露** | API GET、页面 HTML、错误弹窗、后端日志、导出模板中均无明文 API Key、`app_secret`、`AgentToken`、`open_id` 越权暴露 |
| 7 | **未配置优雅降级** | 关闭 `FEISHU_OAUTH_*` / 企微 / 个人微信 / 邮箱时，员工打开页面**零红色 `503` 报错、零红色 toast**，仅显示灰态“待管理员开通” |
| 8 | **最源头血缘 + 审计双署名** | 经 Agent/Web/飞书触发的文件访问或审批均写入 Append-Only `audit_logs`（含 `tenant_id`、`actor_user_id`、`agent_token_id`、`delegation_grant_id`）且 `UPDATE/DELETE` 被拒 |

### C. 新账号 3 分钟端到端真机验收脚本（Go / No-Go）

在 Ubuntu 测试服务器 `http://82.157.113.188/`（或后续域名 HTTPS）使用全新员工账号实走一遍并计时：

1. **[0:00–0:20] 登录与无报错检查**：登录页可见“密码由管理员发放”提示；登录后首页无红框、无红 toast、无“实时通道重连中”异常常驻（验证同源 SSE）。
2. **[0:20–0:50] 租户模型池（管理员一次配置）**：管理后台 → 模型池 → 选预设（如 DeepSeek）→ 填 Key → 点“测试连通并设为默认” → 显示 `应用中`。
3. **[0:50–1:40] 创建两个独立 Agent 验证模型隔离**：
   - Agent A（知识助手）：用向导 3 步创建，选默认模型 A，勾选“查指定抽屉 + 读知识库”；
   - Agent B（备用助手）：绑定另一模型 B（或不同参数覆盖），确认修改 B 的模型/提示词不影响 A。
4. **[1:40–2:10] 独立飞书扫码绑定**：在 Agent A 右栏选「飞书」→ 扫码/关联测试机器人 → 绑定 1 个测试群并设置抽屉白名单 → 状态显示“已接入”。
5. **[2:10–2:40] 双端真实提问闭环**：
   - 在 **Web「对话」** 选中 Agent A 问一个抽屉内真实文件内容问题 → 拿到回答并带可点击的文件/Wiki 引用；
   - 在 **飞书测试群 `@` Agent A 机器人**（以及私聊）问同一问题 → 拿到真实基于抽屉内容的回答；
   - 在飞书测试群问员工私有抽屉内容 → 必须无法查到；
   - 取消该 Agent 的某项授权 → 立刻再问，必须立即拒绝。
6. **[2:40–3:00] 白盒回溯检查**：管理后台 → 审计与投递日志，可见上述 Web 对话与飞书交互记录、对应 `tenant_id` / Agent / 授权 ID，且状态为 `sent`。
7. **测后清理与复查**：若产生临时测试数据/机器人绑定，按需停用或清理；确认 `docker compose ps` 六个核心容器 healthy、TDengine 三个容器未被触碰、`/api/v1/healthz` 返回 `ok`、`.env` 权限为 `600`。

### D. 回滚预案

- 代码回滚：`git checkout v1-baseline` 后重建受影响容器；
- 数据库回滚：恢复 Stage 0 的 `pg_dump` 备份（测试阶段禁止手工乱改已发布迁移 `0001–0007`）；
- 通道急停：设 `ENABLE_CHANNEL_RUNTIME=false` 并 `docker compose --profile channel-runtime stop channel-runtime`，再在管理后台停用对应 `steward_mounts` 与吊销 Token。

### E. Go / No-Go 放行条件

- **Go**：A 自动化全绿 + B 8 项红线全绿 + C 真机 3 分钟闭环跑通 + 零未解释 `503`/明文凭据。
- **No-Go（任一命中即打回）**：存在未带 `tenant_id` 的 SQL 查询；群聊可命中私有抽屉；API 响应出现明文 Key/Secret；前端残留 `:8100` 硬编码；员工页面因可选能力未配而弹出红色 `503`；`codexhost` 宿主缺位导致服务器 `self` 引擎不可用。
