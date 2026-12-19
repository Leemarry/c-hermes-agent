# 08. 三 AI 协同开发分工策略（1 强 + 2 基础）

> 落地对象：[07-active-hub-and-pluggable-agent-architecture.md](07-active-hub-and-pluggable-agent-architecture.md) 的 Phase 1 → Phase 3。
> 核心原则：**强 AI 管“定契约 + 守红线 + 做难点 + 审合并”，基础 AI 管“按契约照做 + 量大但边界清晰的活”。**

---

## 1. 角色定位

| 角色 | 代号 | 定位 | 一句话职责 |
| :--- | :--- | :--- | :--- |
| **强 AI** | `Lead` | 架构师 + 安全负责人 + 总审核 | 写契约、写红线测试、做安全/路由/Agent 核心、审核并合并另外两位的产出 |
| **基础 AI 1** | `Backend-B` | 后端与集成执行者 | 按 `Lead` 定好的契约实现非安全核心的后端接口、插件包模板、通道适配器 |
| **基础 AI 2** | `Frontend-B` | Web 白盒界面执行者 | 按 `Lead` 定好的 API 类型实现 Web 页面、表单、列表、向导与可视化 |

### 为什么这样分
- 项目 6 条红线（Fail-Closed、AI 委托三重校验、Immutable Origin、Append-Only 审计、版本不可变、UI Parity）里，**前 4 条一旦写错就是数据泄露或审计失效**，只能交给 `Lead`。
- 基础 AI 擅长**有明确输入输出、可照模板复制**的工作：CRUD、页面、配置模板、协议适配。
- 前端与后端物理分目录，`Backend-B` 与 `Frontend-B` 可完全并行，互不改对方文件。

---

## 2. 硬性规则（三方都必须遵守）

1. **契约先行**：任何新表、新接口、新 MCP 工具、新事件格式，必须先由 `Lead` 写进契约文件，基础 AI 才能开工。
   - 后端契约：`backend/app/schemas` 中的 Pydantic 模型 + 模型/迁移草案
   - 前端契约：`frontend/src/lib/types.ts` 与 `frontend/src/lib/api.ts` 中的类型与函数签名
2. **文件所有权**：每个文件只有一个“主人”（见第 4 节）。要改别人的文件，提需求给主人，不直接改。
3. **红线代码只归 `Lead`**：`permission_service.py`、`require_agent_delegation`、群/私聊/个人托管三场景鉴权、审计写入、`steward_resolve_context`、播报/交互路由——基础 AI 只能调用，不能修改。
4. **测试门槛**：基础 AI 的每份产出都要带最小测试；`Lead` 负责 5 项红线集成测试（见 [AGENTS.md](../AGENTS.md) 第 6 节）以及本期新增的多角色隔离测试。
5. **合并门禁**：基础 AI 提交 → `Lead` 审核（看权限、看审计、看是否越界改文件）→ 跑 `ruff` + `pytest` + `next build` → 通过才合并。
6. **工作区准备**：仓库已有初始提交。各方从 `lead` 最新提交分别建分支和工作树，禁止共用一个工作树切分支或并发使用同一个测试库。

---

## 3. 分阶段任务分配

### Phase 1：中枢插件化 + 外部 Hermes / Muse 多管家挂载

| 任务 | 负责 | 说明 |
| :--- | :--- | :--- |
| 设计 `AgentPersona` / `StewardMount` / `ChannelBinding` / `ExternalIdentityLink` 模型与 Alembic 迁移 | **Lead** | 含 `primary_broadcaster_mount_id`、`responder_mount_ids_json`、`max_agent_hops`、`mount_scope` 预留字段 |
| 写 Pydantic 契约 + 前端 `types.ts` 契约 | **Lead** | 契约冻结后才放基础 AI 开工 |
| `steward_resolve_context` MCP 工具 + 三场景鉴权（`group_mode` / `dm_mode` / `personal_hosted_mode`） | **Lead** | 红线核心 |
| 红线集成测试：群聊不能查私有抽屉、跨群不串话、私聊受 Web 委托开关约束、个人托管租户隔离 | **Lead** | 必须先于基础 AI 的功能合并 |
| `drawer_recent_digest` MCP 工具 | **Backend-B** | 复用现有资产/版本/Wiki 查询，抽屉范围由 `Lead` 提供的鉴权函数给出 |
| `pending_approvals_list` MCP 工具 | **Backend-B** | 汇总加入申请 + 内容审核 + Wiki 候选修订，同样走 `Lead` 的鉴权函数 |
| 挂载/绑定的 CRUD 接口（登记管家、绑定群与抽屉、导出配置包） | **Backend-B** | 写操作要调 `record_audit`，由 `Lead` 审核 |
| `plugins/hermes-drawer-hub/` 插件包：`plugin.json`、`SKILL.md`、MCP 模板、`cron-presets.yaml`、`event_bridge.py` | **Backend-B** | 以现有 [agent-kit](../agent-kit/) 为蓝本改造 |
| `compose.yaml` 可选 `hermes-bot` 侧车模板 | **Backend-B** | 默认不启用（profile 方式） |
| Web「管家挂载与通道中心」：管家列表、群↔抽屉白名单矩阵、导出配置包按钮 | **Frontend-B** | 仅调用 `api.ts` 中已有签名 |
| 审核合并 + 端到端联调（真实 Hermes 连上 MCP 跑通飞书群问答与 Cron 简报） | **Lead** | Phase 1 验收 |

### Phase 2：独立通道模块 `services/channel-agent-runtime/` + 三通道开关

| 任务 | 负责 | 说明 |
| :--- | :--- | :--- |
| 运行时骨架、`ENABLE_CHANNEL_RUNTIME` 总开关、与中枢的 MCP/SSE 客户端 | **Lead** | 定义通道适配器统一接口（入站消息、出站消息、媒体、卡片回调） |
| 播报/交互分离路由：唯一主播报防重复 + 多 Bot 精准 `@` 路由 + `max_agent_hops` 熔断 | **Lead** | 最容易出“刷屏/死循环”事故，强 AI 负责 |
| 邮箱适配器（SMTP 发信 + IMAP 收件入库） | **Backend-B** | 实现 `Lead` 定义的适配器接口 |
| 飞书适配器（WebSocket 长连接、多 Bot 凭证池、卡片、媒体收发） | **Backend-B** | 凭证存储与加密方式由 `Lead` 审核 |
| 企业微信适配器 + 个人微信 iLink 私聊适配器 | **Backend-B** | 个人微信只做私聊，不做公司大群主力 |
| Cron 定时引擎（防重入锁、会话隔离） | **Backend-B** | 锁实现由 `Lead` 审核 |
| 员工飞书一键 OAuth 绑定流程（后端回调） | **Lead** | 涉及身份映射，属于安全面 |
| Web：通道开关、唯一主播报者切换、同群多角色响应列表、投递日志、“一键连接我的飞书”入口 | **Frontend-B** | |
| 灰度切换演练（外部 Hermes ↔ 自研运行时，确认零重复推送） | **Lead** | Phase 2 验收 |

### Phase 3：多角色工坊 + 员工个人托管平替 + 高阶能力槽位

| 任务 | 负责 | 说明 |
| :--- | :--- | :--- |
| 自研多轮 Tool-Calling Agent Loop、按 `(scope_type, scope_id, persona_id)` 隔离记忆 | **Lead** | 核心难点 |
| `personal_host/` 多租户宿主（按 `user_id` 物理隔离记忆、工作区、个人通道凭证） | **Lead** | 租户隔离红线 |
| 五重安全护栏框架（挂载中心开关、双白名单、高危审批挂起、中枢鉴权、全链路审计） | **Lead** | 所有高阶槽位必须先挂到这个框架上 |
| 容器 Shell 沙箱、自主写代码/跑脚本 槽位 | **Lead** | 高危，强 AI 独占 |
| 浏览器操控槽位、Skill 自动改写（走 `candidate_pending` 审批） | **Lead** 设计护栏 → **Backend-B** 实现 | 护栏未就绪前不得开工 |
| `personas/` 预设角色库：默认助手 / 产品经理 / 程序员 / 设计师 / 行业分析师 / 投研助理的人设 Prompt 与专属 `SKILL.md` | **Backend-B** | 内容型工作量大、风险低 |
| 原生 MCP 客户端与 `SKILL.md` 加载器 | **Backend-B** | 按 `Lead` 接口实现 |
| Web「Agent 角色工坊」：角色卡片选择 → 命名 → “配置人设 + 安装 Skills”进度 → 开启对话 | **Frontend-B** | 对齐参考截图体验 |
| Web「站内 Agent 群聊」与「我的个人托管助手」页面 | **Frontend-B** | |
| Web 高阶槽位开关与审批卡片界面 | **Frontend-B** | 开关背后的权限判断由 `Lead` 后端保证 |
| 全量安全回归 + 最终验收 | **Lead** | |

---

## 4. 文件所有权速查

| 路径 | 主人 | 备注 |
| :--- | :--- | :--- |
| `backend/app/services/permission_service.py`、`audit_service.py`、`event_service.py` | Lead | 红线 |
| `backend/app/models/*`、`backend/alembic/versions/*` | Lead | 表结构统一由强 AI 定 |
| `backend/app/schemas*` | Lead | 契约 |
| `backend/app/api/routes/mcp.py` | Lead 定工具清单与鉴权；Backend-B 写具体工具函数 | 新工具函数放独立文件，减少冲突 |
| `backend/app/api/routes/` 中新增的挂载/绑定 CRUD 路由 | Backend-B | |
| `backend/tests/` 红线与隔离测试 | Lead | |
| `backend/tests/` 功能测试 | 写功能的人 | |
| `plugins/hermes-drawer-hub/**` | Backend-B | |
| `services/channel-agent-runtime/` 骨架、`agent_core/`、`personal_host/`、`extensions/` 护栏、路由 | Lead | |
| `services/channel-agent-runtime/gateway/*` 各适配器、`proactive/` Cron、`personas/` 内容 | Backend-B | |
| `frontend/src/lib/types.ts`、`frontend/src/lib/api.ts` | Lead | 契约 |
| `frontend/src/components/**`、`frontend/src/app/**` 页面 | Frontend-B | |
| `docs/**`、`AGENTS.md` | Lead | 设计变更先改文档 |

---

## 5. 协作节奏（每个 Phase 循环一次）

```mermaid
flowchart LR
    A["Lead：写契约与迁移草案"] --> B["Lead：写红线测试（先红）"]
    B --> C["契约冻结"]
    C --> D["Backend-B：实现后端与集成"]
    C --> E["Frontend-B：实现 Web 页面"]
    C --> F["Lead：实现安全核心与路由"]
    D --> G["Lead：审核 + ruff + pytest + next build"]
    E --> G
    F --> G
    G --> H["端到端联调与阶段验收"]
```

1. **开工包**：`Lead` 给每个基础 AI 发一份任务单，写清：要改的文件、可调用的函数、输入输出示例、验收标准、禁止改动的文件。
2. **卡住就上报**：基础 AI 遇到契约不够用、需要改红线文件、或需求有歧义时，停下来问 `Lead`，不自行发挥。
3. **审核清单**（`Lead` 每次合并前检查）：
   - 查询是否在数据库层带了有权限的 `drawer_id` 集合；
   - Agent 发起的写操作是否带 `agent_token_id` + `delegation_grant_id` 写审计；
   - 是否改了不属于自己的文件；
   - 是否有最小测试，测试是否真跑过。

---

## 6. 模型选择建议

| 角色 | 建议 | 理由 |
| :--- | :--- | :--- |
| Lead | 当前可用的最强推理模型 | 需要跨文件理解权限模型、设计契约、发现隐蔽越权 |
| Backend-B / Frontend-B | 速度快、成本低的基础模型 | 任务边界清楚、照契约实现，量大但难度低 |

> 预算紧张时可让 `Lead` 只做“契约 + 红线 + 审核”，把 Phase 3 的 Agent Loop 实现也下放给 `Backend-B`，但**护栏框架、租户隔离、Shell/代码执行槽位不可下放**。

---

## 7. Phase 1 开工包（2026-12-18，已冻结）

契约基线 `lead@a4c6c48`，含迁移 `0005_steward_mounts`、[Pydantic](../backend/app/schemas/steward.py)、[types.ts](../frontend/src/lib/types.ts)、[api.ts](../frontend/src/lib/api.ts) 和先红测试。请从包含后续鉴权实现的最新 `lead` 分支开发。通道身份和每次调用的边界见 [07 第 3.4 节](07-active-hub-and-pluggable-agent-architecture.md#34-phase-1-实施约定)。如需改契约，带具体输入输出找 Lead，禁止自行扩字段或放宽校验。

### 7.1 Backend-B 任务单

联调前先在专用 PostgreSQL 17 + pgvector 数据库执行 `alembic upgrade head`。pytest 的 `db_session_factory` 会重建表，务必另设一次性测试库和独立 Redis。`tests/test_steward_security.py` 的 `setup_mount` 展示了如何用 Web 签发测试 Token、建立绑定和验证每次调用。`tools/list` 也要传 `params._meta.steward` 才会展示本轮允许的业务工具。

1. 新建 `backend/app/api/routes/stewards.py`，在 `backend/app/main.py` 注册该路由。使用 `Depends(require_web_session)` 并校验 `super_admin`，`get_db` 提供事务，变更及导出调用 `record_audit` 后提交。只管理组织角色、本人专用 Token 的 `org_group` 挂载和群绑定。检查 Token 归属、有效期、运行时、角色、挂载及抽屉外键和白名单，调用 `resolve_drawer_access` 核验权限。协同抽屉只允许属主明确绑定，禁止个人抽屉和穿透工单。数组按 JSON 字符串 ID 保存，关联列保持 UUID。PUT 不得更换 Token，DELETE 仅停用。禁止新建委托、代签验证身份或返回密钥。

| 路径（前缀 `/api/v1/stewards`） | 请求 | 响应 |
| --- | --- | --- |
| `/personas` | GET、POST `AgentPersonaCreate` | `AgentPersonaOut[]`、201 `AgentPersonaOut` |
| `/mounts`、`/mounts/{id}` | GET、POST/PUT `StewardMountWrite`、DELETE | `StewardMountOut[]`、201/200 `StewardMountOut`、204 |
| `/bindings`、`/bindings/{id}` | GET、POST/PUT `ChannelBindingWrite`、DELETE | `ChannelBindingOut[]`、201/200 `ChannelBindingOut`、204 |
| `/mounts/{id}/export` | POST，无请求体 | 200 `StewardExport`，仅 Hermes/Muse，`files` 是文件名到 UTF-8 文本的映射 |

2. 在 `backend/app/api/routes/steward_tools.py` 实现两个异步函数 `drawer_recent_digest(db, access, body: DrawerRecentDigestIn) -> DrawerRecentDigestOut` 和 `pending_approvals_list(db, access, body: PendingApprovalsIn) -> PendingApprovalsOut`。Lead 在合并时负责 MCP 注册、解析参数、传入 `app.services.steward_service.StewardAccess` 和调用审计。`access.drawer_ids_for(scope)` 返回 UUID 集合，`await access.collection_filter(db, model, scope)` 返回可用于 `where` 的抽屉与分类 SQL 条件。请求指定抽屉只可进一步取交集。简报用 `file:read`、已发布资产、已提交修订，限制时间窗和结果量。待办按 `access:approve_owned` / `governance:approve_access` 查加入申请，按 `governance:approve_content` 查内容和 Wiki，保留审批阶段限制。输入 `{"since_hours":24,"include_diff":true}` 或 `{}`，空结果统一 `{"items":[]}`，非空逐项符合 `DigestItem` / `PendingApproval`。
3. 从 `agent-kit/` 复用示例，新建 `plugins/hermes-drawer-hub/{plugin.json,SKILL.md,mcp-config.template.yaml,cron-presets.yaml,event_bridge.py}`，在 `compose.yaml` 增加默认关闭的 `hermes-bot` profile。桥接器从可信事件取四字段，先调 `steward_resolve_context`，后续调用在 `params._meta.steward` 原样带回。示例 `{"platform":"feishu_group","external_chat_id":"oc_demo","sender_external_id":"ou_demo","target_mount_id":"00000000-0000-4000-8000-000000000001"}`。只由主播报者使用带四字段的受限 SSE 和定时简报，凭证读 `DRAWER_AGENT_TOKEN`，禁止写入模板、日志和 URL。
4. 自带 `backend/tests/test_steward_routes.py`、`test_steward_tools.py` 和插件冒烟测试。覆盖成功、非 Web/非管理员拒绝、重复 409、跨用户 Token、私有抽屉、无权限分类、停用、无密钥导出和重复事件。提交 Ruff、pytest、`docker compose config --quiet` 结果。仅改本单文件，禁止改模型、迁移、schemas、`mcp.py`、鉴权、审计、事件、红线测试、前端和文档。

### 7.2 Frontend-B 任务单

1. 在 `frontend/src/components/StewardCenter.tsx` 新建「管家挂载与通道中心」，由 `frontend/src/app/page.tsx` 增加总监管入口。复用 `ui.tsx` 和 `api.listDrawers`、`listAgentTokens`、`listAgentScopes`。只显示可用组织角色、本人 Token、可绑定公共/部门抽屉及本人有权授权的协同抽屉，禁止个人和仅可发现的抽屉。
2. 调用 `api.listAgentPersonas/createAgentPersona`、`listStewardMounts/createStewardMount/updateStewardMount/disableStewardMount`、`listChannelBindings/createChannelBinding/updateChannelBinding/disableChannelBinding`，呈现角色、挂载状态与心跳、群白名单矩阵、唯一主播报者、响应角色和接力上限。新增默认停用、无授权、无归档，显示 Web 授权台入口。PUT 只提交完整 Write 字段，禁止回传 id、心跳等只读字段。停用须确认，失败保留用户输入。
3. 示例 `api.createAgentPersona(t, {name:"产品经理", owner_scope:"org_shared", role_preset:"pm"})` 返回含 `id` 的 `AgentPersona`。`api.exportStewardMount(t, id)` 返回形如 `{"mount_id":"00000000-0000-4000-8000-000000000001","runtime_type":"hermes","files":{"config.yaml":"token_env: DRAWER_AGENT_TOKEN"}}` 的 JSON 文件包。提供下载和环境变量提示，不保存或展示原始 Token。
4. 在前端自有目录补最小测试，覆盖空列表、加载失败、无权访问、白名单选择、多角色单主播、保存与停用刷新、导出和键盘操作，提交 `tsc --noEmit` 与 `npm run build` 结果。仅改页面、组件及相应测试。禁止改 `src/lib/*`、代理、后端、插件、编排和文档，禁止直接 fetch 绕过契约。

两方分别提交变更清单与实测结果。Lead 负责审核文件边界、SQL 范围、委托和双署名审计，运行全套门禁后再合并，最后用真实 Hermes、飞书测试群和 Cron 验收。

## 8. 飞书群机器人回归任务（2026-12-18）

本轮只做下列两份小任务，无需重做第 7 节。两人分别在自己的工作树根目录运行 PowerShell 命令。每人只在指定测试文件追加两个用例，沿用现有夹具，不改业务代码、原断言、依赖或配置。禁止使用真实凭据或向群发消息。只提交该文件到本人分支，回报提交号和测试结果。若发现失败，保留失败用例并说明预期与实际，交 Lead 排查。

### 8.1 Backend-B · 关联会话隔离

在 `backend-b` 的 `plugins/hermes-drawer-hub/test_feishu_service.py` 中复用 `FeishuTests.post` 和模拟凭据。

1. 挂载 A 执行 verify，换成另一个有效 UUID 的 X-Mount-ID 后用原会话 confirm，应返回 410 且未写文件。切回 A 后同一会话仍能确认。
2. 同一挂载连续 verify 两次。第一次的会话 confirm 应返回 410 且未写文件，第二次可以确认并写入文件。

```powershell
docker run --rm --network none -v "${PWD}/plugins/hermes-drawer-hub:/opt/feishu:ro" cplead1218-hermes-feishu:latest python -B -m unittest -q test_feishu_service
```

### 8.2 Frontend-B · 群绑定草稿隔离

在 `frontend-b` 的 `frontend/src/components/__tests__/StewardCenter.test.mjs` 中复用 `binding()`，直接调用 `logic.feishuBindingEditor`。

1. 已有企微群与选中飞书群的外部 ID 相同。断言新建飞书草稿、未启用、无抽屉、无主播、仅列出本次所选响应挂载。明确断言各值，避免用默认值函数生成预期。
2. 选中已有飞书群，给草稿的抽屉和响应挂载数组分别追加一项，断言原绑定的两个数组内容保持不变。

```powershell
$env:NODE_PATH = (Resolve-Path ../c-p/frontend/node_modules).Path
node --test frontend/src/components/__tests__/StewardCenter.test.mjs
```

### 8.3 Lead 验收记录

交接前已通过后端 50 项测试、前端 12 项测试、TypeScript 检查、Next.js 构建、Hermes 环境 5 项离线测试及 Compose 配置校验。已验证扫码出码和取消，已有应用关联及群消息使用模拟数据。真实群问答及 Cron 投递待管理员关联机器人并指定获准测试群后验收。

## 9. Phase 2 开工包（契约冻结，2026-12-18）

> 分工（避免文件冲突）：**Codex** 在 `lead` 负责 `services/channel-agent-runtime/**`、`compose.yaml`、`.env.example`、`docs/07`、后端通道鉴权与迁移/接口实现（`backend/**`）。**Qoder CN** 负责 `docs/08`、`frontend/src/lib/{types,api}.ts`、`frontend/src/components/**`、`frontend/src/app/identity/**` 与前端测试，不改 `backend/**`、`compose.yaml`、`docs/07`。需要变更契约时先在群里说明并更新本节；前端按本节字段名/路径/状态码对接，后端不得擅自改名。

### 9.1 红线与总则

- 总开关 `ENABLE_CHANNEL_RUNTIME` 默认 `false`：关闭时运行时不启动、零通道连接、零推送；投递 claim 接口返回 403（Fail-Closed）。
- 运行时不得直连中枢数据库、Redis 或 MinIO；只能通过 MCP（`/api/v1/mcp`，每轮先 `steward_resolve_context` 并透传 `params._meta.steward`）、受限 SSE（`/api/v1/events/stream`）与本节的 claim/report 接口访问中枢。
- 凭证只从环境变量读取，不得进入模板、日志、URL、导出包或审计 detail；任何接口响应不得回传密钥、设备码、二维码或原始消息正文。
- 投递去重与幂等由 `channel_delivery_logs` 唯一键 `(binding_id, dedupe_key)` 保证：运行时发送前必须先 claim，仅 `claimed=true` 才可发送，发送后必须 report（at-most-once，防重复刷屏）。
- 唯一主播报：`broadcast` / `cron` 仅 `binding.primary_broadcaster_mount_id` 对应的 `self_runtime` 挂载且 `owner_mode=self_runtime` 可 claim；`interaction` 仅 `responder_mount_ids_json`（未配置响应者时允许主播报者）可 claim；`ingest` 需 `allow_ingest_files=true` 且为响应者之一。其余一律 403。
- 投递 claim/report 仅接受「已挂载的专用 Agent Token」：`auth_mode` 为 agent 模式、`mount_id` 非空、Token 即该挂载的 `service_agent_token_id`、挂载与绑定均启用。Web JWT 与普通未挂载 Agent Token 一律 403。`deps.py` 的挂载 Token 端点白名单仅需新增本组 `/api/v1/channel-runtime/*`，并在路由内做更严格校验；不得放开其他业务端点。
- 审计按现有 Append-Only 双署名规则记录：`channel.delivery_claim`（仅新建记录时）、`channel.delivery_report`（状态迁移时）、`steward.identity_oauth_start`、`steward.identity_link_verified`、`steward.identity_unlink`。

### 9.2 后端契约（Codex 实现）

**迁移 `0006_channel_runtime`（接 `0005_steward_mounts`）**

- `channel_delivery_logs`：`id UUID PK`、`binding_id UUID FK channel_bindings.id`、`mount_id UUID FK steward_mounts.id`、`platform VARCHAR(32)`、`external_chat_id VARCHAR(255)`、`kind VARCHAR(16)`（`broadcast|cron|interaction|ingest`）、`event_id VARCHAR(128) NULL`、`dedupe_key VARCHAR(255)`、`status VARCHAR(16)` 默认 `claimed`（`claimed|sent|failed|skipped`）、`summary VARCHAR(500)` 默认 `''`、`error VARCHAR(500) NULL`、`created_at TIMESTAMPTZ NOT NULL`、`delivered_at TIMESTAMPTZ NULL`；`UNIQUE (binding_id, dedupe_key)`；索引 `(binding_id, created_at)`。
- `external_identity_auth_sessions`：`id UUID PK`、`user_id UUID FK users.id`、`platform VARCHAR(32)`（当前仅 `feishu_dm`）、`state_hash VARCHAR(64) UNIQUE`（只存 SHA-256，绝不存原始 state）、`expires_at TIMESTAMPTZ NOT NULL`、`consumed_at TIMESTAMPTZ NULL`、`created_at TIMESTAMPTZ NOT NULL`；索引 `(user_id)`。
- `downgrade()` 只删除上述两张新表，不动 0005 四表与审计触发器。

**运行时投递接口（前缀 `/api/v1/channel-runtime`，挂载专用 Agent Token）**

- `POST /deliveries/claim`，请求 `{binding_id: uuid, kind, dedupe_key: 非空白 1..255, event_id?: 1..128, summary?: ≤500}`（`extra=forbid`）。
  - 200：`{claimed: bool, delivery_id: uuid, status: "claimed"|"sent"|"failed"|"skipped"}`。新建记录时 `claimed=true, status="claimed"`；同 `(binding_id, dedupe_key)` 已存在（任意状态）返回 `claimed=false` 与已有 `delivery_id/status`，不重复写审计。
  - 403：总开关关闭 / 非挂载 Token / 非本挂载专用 Token / 挂载停用 / 绑定停用 / `owner_mode != self_runtime` / 角色校验失败（见 9.1）/ `broadcast` 且 `realtime_broadcast_enabled=false` / `cron` 且未配置 `cron_digest_expr` / `ingest` 且 `allow_ingest_files=false`。404：`binding_id` 不存在。
- `POST /deliveries/{delivery_id}/report`，请求 `{status: "sent"|"failed"|"skipped", error?: ≤500}`。
  - 200：`{delivery_id, status, delivered_at}`。仅 `log.mount_id == 当前挂载` 可上报（否则 404）；仅 `claimed` 可迁移到终态，终态重复上报幂等返回当前值；`failed` 保存 `error`，`sent/skipped` 置空 error；迁移时写 `delivered_at` 与审计。400：非法状态。

**管理员白盒接口（前缀 `/api/v1/stewards`，Web 会话 + `super_admin`，其他角色 403）**

- `GET /deliveries?binding_id=<uuid>&limit=50`（`limit` 1..200，默认 50）→ `ChannelDeliveryLog[]`，按 `created_at DESC, id DESC`。字段与上表同名同序：`id, binding_id, mount_id, platform, external_chat_id, kind, event_id, dedupe_key, status, summary, error, created_at, delivered_at`（`event_id`/`error`/`delivered_at` 可为 null）。`summary` 仅为运行时传入的纯文本摘要，前端按纯文本转义展示。
- `GET /channel-runtime` → `{enabled: bool, platforms: ["feishu_group","wecom_group","feishu_dm","weixin_dm","email"], active_bindings: int}`；`enabled` 读配置 `ENABLE_CHANNEL_RUNTIME`（默认 false）；`active_bindings` = 启用且 `owner_mode=self_runtime` 的通道绑定数。

**员工飞书身份绑定接口（前缀 `/api/v1/stewards/identity`，任意已登录 Web 会话；Agent Token 403）**

- `GET /links/me` → `ExternalIdentityLink[]`（仅当前用户；`platform` 为 `ChannelPlatform`，`verified_at` 可为 null）。
- `POST /feishu/oauth/start`（无请求体）→ 200 `{authorize_url: string, expires_at: ISO8601}`。
  - 新增配置：`FEISHU_OAUTH_APP_ID`、`FEISHU_OAUTH_APP_SECRET`、`FEISHU_OAUTH_REDIRECT_URI`（前端回调页为 `{web_origin}/identity/feishu/callback`）、`FEISHU_OAUTH_AUTHORIZE_URL`（默认 `https://accounts.feishu.cn/open-apis/authen/v1/authorize`）、`FEISHU_OAUTH_API_BASE`（默认 `https://open.feishu.cn/open-apis`）、`IDENTITY_OAUTH_TTL_SECONDS`（默认 600）。未配置前三项时返回 503 且不泄露配置值。
  - 生成 ≥32 字节随机 state，仅存 `sha256(state)`，绑定当前 `user_id` 与 `platform='feishu_dm'`；`authorize_url` 查询参数 `client_id`、`redirect_uri`、`response_type=code`、`state`。审计不含原始 state。
- `POST /feishu/oauth/complete`，请求 `{code: 1..512, state: 16..256}` → `ExternalIdentityLink`。
  - 校验会话存在、属于当前用户、未过期、未消费，原子消费（并发仅一次成功）；否则 400/409/410（前端统一展示后端 detail）。调飞书 `POST {base}/authen/v2/oauth/token`（`grant_type=authorization_code, client_id, client_secret, code, redirect_uri`）取 user access token，再 `GET {base}/authen/v1/user_info` 取 `data.open_id`（非空、无空白、≤255）。
  - 若 `(feishu_dm, open_id)` 已绑定其他用户 → 409；否则 upsert 当前用户的 `ExternalIdentityLink(platform='feishu_dm', external_user_id=open_id, verified_at=now)` 并返回。飞书侧失败统一 502，不回传飞书响应体或令牌。
- `DELETE /links/{id}` → 204。仅本人链接可解除（否则 404）；保留行并将 `verified_at` 置空（所有引用该身份的私聊通道鉴权立即失败，外部 ID 不被他人抢占）。

**运行时（Codex）**：`services/channel-agent-runtime/` 独立进程；`compose.yaml` 增加可选服务（`profiles` 或 `ENABLE_CHANNEL_RUNTIME` 门控，默认不启动）；内部模块至少含：MCP/SSE 客户端、路由与 `max_agent_hops` 熔断、claim/report 幂等发送、飞书群（WebSocket 多机器人凭据池 + 卡片/图片）、企微群、邮箱 SMTP/IMAP、个人微信 iLink DM、Cron 定时引擎（防重入锁 + 会话隔离）。离线单测 + 真实通道 mock，不触达真实飞书/邮箱/微信。

### 9.3 前端白盒界面（Qoder CN）

1. `frontend/src/lib/types.ts` / `api.ts` 按 9.2 增加：`ChannelDeliveryKind`、`ChannelDeliveryStatus`、`ChannelDeliveryLog`、`ChannelRuntimeStatus`、`FeishuOAuthStart`、`FeishuOAuthComplete`；`api.getChannelRuntimeStatus`、`api.listChannelDeliveries`、`api.listMyIdentityLinks`、`api.startFeishuIdentityLink`、`api.completeFeishuIdentityLink`、`api.unlinkIdentityLink`。
2. 管家挂载与通道中心新增第三个 Tab「运行与投递日志」（`centerTab = "runtime"`）：展示总开关状态、平台、自研运行时启用绑定数；投递日志列表（绑定筛选、刷新、类型/状态/时间/摘要/错误，纯文本转义），含加载/空/失败/无权重试状态。
3. 「AI 授权与推送台」新增「我的通道身份绑定」卡片（所有登录用户可见）：列出本人在各平台的外部身份（脱敏展示外部 ID、验证时间/未验证），「一键连接我的飞书」调用 start 并校验 `authorize_url` 为 `https://*.feishu.cn` 后跳转；解除绑定带确认框。
4. 新增回调页 `frontend/src/app/identity/feishu/callback/page.tsx`：从 `localStorage["dh_jwt"]` 取会话，读取 `code/state` 查询参数调用 complete，成功/失败/未登录三态白盒展示并可返回工作台；不持久化 code。
5. 新增 `channelRuntimeLogic.ts`、`identityLinkLogic.ts` 纯逻辑与 `frontend/src/components/__tests__/Phase2Frontend.test.mjs`（`node --test`，不新增依赖）。

### 9.4 验收门禁

- 后端：`ruff check app tests` + 全量 `pytest`（仅指向一次性 `lead_test` 库）；新增红线测试：非挂载 Token/跨挂载/普通 Token 访问 claim 403、角色与总开关校验、重复 dedupe 返回 `claimed=false`、跨挂载 report 拒绝、终态幂等、非超管读投递日志 403、OAuth state 重放/换用户/过期拒绝、跨用户 open_id 409、解除后 `verified_at` 为空。
- 运行时：`ENABLE_CHANNEL_RUNTIME=false` 不启动；路由/去重/hop 熔断/Cron 防重入离线单测通过。
- 前端：`node --test frontend/src/components/__tests__/*.test.mjs`、`npx tsc --noEmit`、`npm run build`。
- 编排：`docker compose config --quiet`。真实外部通道（飞书群/OAuth/邮箱/微信）验收须管理员显式配置凭据并授权测试目标；未授权前不得发送任何真实消息。

## 10. Phase 3 开工包：Agent 角色工坊最小纵切（契约冻结，2026-12-19）

> 范围：预设/自定义角色 CRUD、启停与软删除、挂载 `persona_id` 校验、Web 会话写与 Agent 只读已授权角色、停用或删除后的挂载 Fail-Closed（MCP / SSE / 投递 claim / 导出）、追加式审计与跨主体隔离测试。不接真实外部通道、不改 TDengine、不新增运行时依赖。

### 10.1 迁移 `0007_persona_lifecycle`（接 `0006_channel_runtime`）

- `agent_personas` 新增：
  - `status VARCHAR(16) NOT NULL DEFAULT 'active'`，检查约束 `ck_persona_status`：`status IN ('active','disabled')`。
  - `deleted_at TIMESTAMPTZ NULL`（软删除时间；有值即视为已删除）。
- `downgrade()` 只移除 `ck_persona_status`、`deleted_at`、`status` 三处变更，不动其他表与审计触发器。
- 既有 `role_preset` 枚举不变：`default|pm|developer|designer|analyst|research|custom`。预设角色即上述预设值；自定义角色使用 `role_preset='custom'`（或任意预设配合自定义人设/名称），不新增预设内容表。

### 10.2 契约模型（`app.schemas.steward`）

- `AgentPersonaStatus = Literal["active", "disabled"]`。
- `AgentPersonaOut`：在既有 `AgentPersonaCreate` 字段与 `id` 基础上新增 `status: AgentPersonaStatus`；只返回未软删除行。
- `AgentPersonaCreate` 不变（`extra=forbid`）；`POST` 创建时服务端固定 `status='active'`，不接受客户端传入 `status`。
- `AgentPersonaUpdate`（PUT 全量替换写模型，`extra=forbid`，不含 `owner_scope`/`owner_user_id`/`id`/`deleted_at`）：
  `{name, avatar?, role_preset?, system_prompt?, bound_skill_ids_json?, preferred_model_id?, default_drawer_ids_json?, allowed_extension_slots_json?, status}`；其中 `status` 必填，`name` 规则同 `AgentPersonaCreate`，可选内容字段默认值与创建模型一致。
- `PersonalPersonaCreate`：同 `AgentPersonaCreate` 但移除 `owner_scope`/`owner_user_id`（`extra=forbid`，禁止伪造属主）；`PersonalPersonaUpdate` 与 `AgentPersonaUpdate` 相同。
- 引用校验沿用 `_validate_persona_refs`：`preferred_model_id` 必须存在（404）；`default_drawer_ids_json` 逐项按既有可绑定抽屉规则校验（个人/仅可发现/他人协同/无权抽屉 403/404）。

### 10.3 角色管理接口（前缀 `/api/v1/stewards`）

**组织共享角色（Web 会话 + `super_admin`；其他角色 403，Agent Token 403）**

- `GET /personas` → `AgentPersonaOut[]`：`owner_scope='org_shared'` 且 `deleted_at IS NULL`，按 `name, id` 排序；**包含已停用但未删除角色**。既有返回行为保持兼容，仅新增 `status`。
- `POST /personas` → 201 `AgentPersonaOut`：既有限制不变，仅允许 `owner_scope='org_shared'` 且 `owner_user_id=null`（否则 403）；创建 `status='active'`；校验引用后写审计 `steward.persona_create`（`target_type='agent_persona'`，detail 含 `owner_scope='org_shared'`, `owner_user_id=null`, `name`, `role_preset`, `default_drawer_ids`, `status='active'`）。
- `PUT /personas/{persona_id}` → 200 `AgentPersonaOut`：仅可更新 `owner_scope='org_shared'` 且未软删除角色；不存在/个人角色/已删除一律 404（不泄露个人角色存在性）。全量替换内容与 `status` 并校验引用；写审计 `steward.persona_update`（detail 含 `owner_scope`, `name`, `role_preset`, `default_drawer_ids`, `status`）。
- `DELETE /personas/{persona_id}` → 204：仅组织共享且未删除角色，否则 404；软删除（`status='disabled'`, `deleted_at=now`），保留行使既有挂载 Fail-Closed；写审计 `steward.persona_delete`（detail 含 `owner_scope`, `name`, `status='disabled'`, `deleted=true`）。再次 GET 不再返回，再次 PUT/DELETE 返回 404。

**员工个人角色（任意有效 Web 会话；Agent Token 403；仅属主本人）**

- `GET /personas/mine` → 200 `AgentPersonaOut[]`：仅当前用户 `owner_scope='user_personal'` 且未软删除，按 `name, id` 排序（含已停用）。
- `POST /personas/mine` → 201 `AgentPersonaOut`：请求体 `PersonalPersonaCreate`；服务端固定 `owner_scope='user_personal'`, `owner_user_id=当前用户.id`, `status='active'`；校验引用；写审计 `steward.persona_create`（detail 含 `owner_scope='user_personal'`, `owner_user_id`, `name`, `role_preset`, `default_drawer_ids`, `status='active'`）。
- `PUT /personas/mine/{persona_id}` → 200 `AgentPersonaOut`：仅属主本人未删除个人角色；他人个人角色/组织角色/不存在/已删除一律 404（跨主体隔离）；全量替换内容与 `status` 并校验引用；写审计 `steward.persona_update`。
- `DELETE /personas/mine/{persona_id}` → 204：仅属主本人未删除个人角色，否则 404；软删除（`status='disabled'`, `deleted_at=now`）；写审计 `steward.persona_delete`。`super_admin` 的 `/personas` 管理接口不得列出或修改任何个人角色。

**Agent 只读已授权角色（Web 会话或 Agent Token；挂载 Token 仅额外放行本只读端点）**

- `GET /personas/authorized` → 200 `AgentPersonaOut[]`：
  - Web 会话 / 未挂载 Agent Token：返回所有 `status='active'` 且 `deleted_at IS NULL` 的 `org_shared` 角色 + 当前用户自己的 `user_personal` 活跃角色；按 `name, id` 排序；不返回停用/删除角色，不返回任何其他用户的个人角色。
  - 已挂载专用 Agent Token：只返回其自身挂载绑定的那一个角色 `[AgentPersonaOut]`，且必须同时满足：`StewardMount.id == token 的 mount_id`、`StewardMount.status='active'`、`StewardMount.service_agent_token_id == 当前 Token.id`、`AgentPersona.status='active'`、`AgentPersona.deleted_at IS NULL`，且角色属主范围与挂载匹配（`org_group` → `org_shared` 且 `owner_user_id IS NULL`；`user_personal_hosted` / `user_personal_byo` → `user_personal` 且 `owner_user_id == Token 所属用户.id`）。任一条件不满足（含角色停用、软删除、挂载停用、跨挂载）返回 403，Fail-Closed。
- `deps.py` 挂载 Token 端点白名单仅新增 `list_authorized_personas`；其余角色写接口仍由 `require_web_session` 拒绝 Agent Token（403）。挂载 Token 访问任何角色写接口仍先被挂载白名单拦截并审计 `steward.restricted_route`（403）。

### 10.4 挂载 `persona_id` 校验与停用/删除即时失效

- `POST /mounts`、`PUT /mounts/{mount_id}` 的 `_ensure_org_persona` 必须校验：不存在或已软删除 → 404 `角色不存在`；非组织共享（个人角色等）→ 403 `只能使用组织共享角色`；`status != 'active'` → 403 `角色已停用，禁止绑定挂载`。停用角色不能新建或被更新挂载引用。
- `resolve_steward_context`（MCP `steward_resolve_context` 与全部工具调用、SSE `steward_event`、`channel-runtime` claim/report）联表查询必须追加 `AgentPersona.status='active'` 且 `AgentPersona.deleted_at IS NULL`；停用或软删除后下一次请求立即 403（不缓存、不延迟），已生效挂载即时 Fail-Closed。
- `POST /mounts/{mount_id}/export`：绑定角色已停用或已软删除时返回 403 `绑定角色已停用或已删除，无法导出配置包`，不得生成包含该角色信息的配置包。
- 审计仍为只增不删：所有角色写操作在 Web 会话下以 `actor_user_id` + `auth_mode='web_session'` 记录 `steward.persona_create` / `steward.persona_update` / `steward.persona_delete`，`target_type='agent_persona'`，不记录任何凭证/密钥。

### 10.5 前端白盒界面（Qoder CN）

1. `frontend/src/lib/types.ts`：新增 `AgentPersonaStatus = "active" | "disabled"`、`AgentPersonaUpdate`、`AgentPersona.status`；`frontend/src/lib/api.ts` 新增 `updateAgentPersona(t, id, body)`（PUT `/stewards/personas/{id}`）与 `deleteAgentPersona(t, id)`（DELETE `/stewards/personas/{id}`）。
2. `StewardCenter` 的「Agent 角色工坊 · 组织角色库」：展示角色 `status`（启用中/已停用）、预设/自定义徽标；支持登记（创建）与编辑（PUT 全量替换，保留未在表单展示的既有字段）、启停切换（PUT `status`）、删除（确认框 + DELETE 软删除）；失败保留表单输入，403/401 走无权限态。
3. 管家挂载编辑器与校验：仅允许选择 `status='active'` 的组织共享角色；下拉中已停用角色明确标注且不可选；`validateMountDraft` 在给出 personas 上下文时拦截停用角色；挂载卡片显示绑定角色若已停用/缺失时提示「角色已停用/未知角色 · 挂载 Fail-Closed」。
4. 新增/补充 `node --test` 测试覆盖：角色编辑全量写字段、启停/删除调用与刷新、停用角色挂载校验与界面状态。

### 10.6 验收门禁

- 后端：`ruff check app tests` + 全量 `pytest`（独立临时 PostgreSQL/Redis，不触碰 TDengine 与其他租户容器）：验证预设/自定义角色 CRUD 与启停/软删除、非超管 403、Agent Token 写 403、跨用户个人角色 404 隔离、`GET /personas/authorized` 仅返回活跃已授权角色、挂载 Token 仅见自身角色且停用/删除后 403、停用或删除后 MCP 上下文/导出/投递立即 403、审计动作与 `web_session` 署名、审计 append-only。
- 前端：`node --test frontend/src/components/__tests__/*.test.mjs`、`npx tsc --noEmit`、`npm run build`。
- 不接真实外部通道、不发任何真实消息、不改 TDengine。

## 11. Phase 4 补强包：通知安全脱敏、订阅校验与自动定时简报（契约冻结，2026-12-19）

> 范围：补齐 docs/03/04 已承诺但尚未闭环的「个人通知偏好 + 周期简报自动触发」，同时修复通知端点的凭证回显与订阅越权风险。不新增数据表与外部依赖，不连接真实外部通道，不改 `docs/07` 与 `compose.yaml`。

### 11.1 安全与权限红线

- 通知端点与订阅均为**本人 Web 会话专属**配置：`GET/POST/DELETE /notifications/endpoints`、`GET/POST/DELETE /notifications/subscriptions`、`POST /notifications/digest/run` 仅接受 `auth_mode='web_session'`；Agent Token 与挂载 Token 一律 403（Fail-Closed）。`/notifications/summary`、`/notifications/read`、`/notifications/deliveries` 维持既有主体读取本人数据能力用于 SSE/Agent 待办，不暴露端点配置。
- `GET /notifications/endpoints` 永不回显明文密钥：`target_config_json` 中的 `secret`/`password`/`token` 等敏感键统一替换为 `"***"`；`url`/`webhook_url` 仅保留 `scheme://host/***`。创建端点校验：`webhook`/`feishu_bot` 必须为 `https` 且主机不得为 loopback/私网/链路本地 IP 或 `localhost`；`email` 需合法 `smtp_host` 与 `to_email`。
- 创建订阅必须实时校验抽屉/分类访问权（当前主体无法访问 → 404，不泄露存在性），防止订阅他人私有抽屉；`keywords_json` 去空去重、最多 20 个且每个 ≤64 字符；`channels_json` 仅允许 `sse|webhook|feishu_bot|email`；`digest_cron` 为空或合法五段 Cron（分 时 日 月 周，支持 `*`、列表、区间、步长），否则 400。
- 简报内容一律在 SQL 层带 ACL 与分类拒绝规则生成：`compute_user_acl_filters` + `collection_acl_clause(AssetNode, acl_map)`；仅包含 `published` 或本人上传的未发布文件，绝不包含他人待审/驳回内容与无权子分类。待办审批计数严格限定在当前主体可审批抽屉内（含 Wiki 候选修订）。

### 11.2 后端契约

- `GET /notifications/subscriptions` 在既有字段外新增只读 `drawer_name`（可为 null）；`POST /notifications/subscriptions` 沿用既有路径与字段。
- 新增服务 `app/services/digest_service.py`：
  - `validate_cron(expr)` / `cron_due(expr, now)`：上海时间（UTC+8）五段 Cron 解析与匹配；
  - `build_user_digest(db, user, scopes, since_hours=24)`：按订阅范围（`(drawer_id|None, collection_id|None)` 列表，`None` 表示全部有权抽屉）聚合近 24 小时已发布/本人文件与可审批待办数，返回 `{summary, count, pending_approvals_count, accessible_scopes}`；
  - `run_due_digests(db, now=None, redis_client=None)`：worker 每分钟调用；查询启用且 `digest_cron` 命中的活跃用户订阅，按用户合并范围并实时重算 ACL；若该用户无任何可见抽屉则跳过；用 Redis `SET NX EX` 键 `drawer:digest_scheduled:{user_id}:{YYYYMMDDHHMM}`（上海时间）+ 当分钟已有 `digest.periodic` 投递记录双重防重；通过 `publish_event` 走既有 SSE/外部通道队列发送 `digest.periodic`，返回本轮成功生成条数。
- `worker.py` 在消费队列的同一事件循环内每分钟至多触发一次 `run_due_digests`；单次异常不得中断队列消费。
- `POST /notifications/digest/run` 复用 `build_user_digest` 的 ACL/分类拒绝/发布态过滤，保留原有的全量可访问范围与 `digest.periodic` 事件输出。

### 11.3 前端白盒界面（Qoder CN）

1. `frontend/src/lib/types.ts`：`NotificationSubscriptionItem` 增加可选 `drawer_name`；新增 `NotificationSubscriptionCreate` 与 `NotificationDeliveryStatus` 等只读类型；`frontend/src/lib/api.ts` 的 `createSubscription` 接受完整订阅请求体。
2. 新增 `notificationCenterLogic.ts`：Cron 五段校验、关键字规范化、订阅草稿校验、订阅范围/端点摘要/投递状态中文展示等纯函数。
3. 新增 `NotificationPreferencesCard.tsx` 并接入「AI 授权与推送台」：列出本人订阅（抽屉名、关键字、定时 Cron、立即删除），支持新建订阅（抽屉范围、关键字、Cron），具备加载/空/失败/无权限重试状态；`AgentsConsole` 端点列表改为展示脱敏后的中文摘要（不再 `JSON.stringify` 原始配置），投递状态中文化。
4. 新增 `Phase4Notifications.test.mjs`：覆盖 Cron 校验、关键字规范化、草稿校验、端点摘要不含密钥、回调/组件渲染及 API 路径。

### 11.4 验收门禁

- 后端：`ruff check app tests` + 全量 `pytest`（独立临时 PostgreSQL/Redis，不改 TDengine）；新增测试覆盖端点脱敏与仅 Web 会话、端点 URL 校验、订阅 ACL/字段校验、Cron 匹配、到期简报 ACL 与发布态过滤、同分钟防重、待办计数范围。
- 前端：`node --test frontend/src/components/__tests__/*.test.mjs`、`npx tsc --noEmit`、`npm run build`。
- 部署：重建 `api`、`worker`、`web` 镜像并验证健康检查、页面可达与接口脱敏；不发送真实外部消息。

## 12. SSE 凭证头部化安全整改（2026-12-19）

> 范围：关闭 `GET /api/v1/events/stream` 通过 URL 查询参数传递 Token 的通道，避免完整凭证进入 Uvicorn 访问日志、反向代理日志与浏览器历史；不改变四字段挂载上下文查询参数。

### 12.1 后端契约

- 新增 `deps.get_stream_principal`：`GET /api/v1/events/stream` 仅接受 `Authorization: Bearer <Web JWT 或 Agent Token>` 请求头；缺少请求头或出现 `token` 查询参数一律 401（即使同时携带合法头部也拒绝），错误信息不回显凭证。
- Web JWT、未挂载 Agent Token、已挂载 Agent Token 的既有挂载白名单、四字段上下文 `StewardResolveContextIn` 校验与逐消息 ACL 复检保持不变；其余业务路由的既有认证行为不变。
- `agent-kit/sse_bridge.py` 与 `plugins/hermes-drawer-hub/event_bridge.py` 已使用 `Authorization` 头部与四字段查询参数，无需改动。

### 12.2 前端白盒契约（Qoder CN）

- 移除 `api.eventStreamUrl` 与 `new EventSource`；新增 `frontend/src/lib/sse.ts` 的 `createSseParser` 与 `openSseStream`，使用 `fetch` + `Authorization: Bearer` + `Accept: text/event-stream` + `AbortSignal` 读取流式响应并解析 `event:`/`data:` 分块。
- 工作台 SSE 自动重连、指数退避、`connected`/`drawer_event` 处理、页面可见时刷新通知摘要保持不变；401 时清理本地会话并提示重新登录。
- 测试：后端新增 SSE 查询参数 Token 拒绝、缺失头部拒绝、头部+查询参数混用拒绝；前端新增 SSE 分块解析、请求 URL 不含 `token=`、`Authorization` 头部与 401 错误传播断言。

### 12.3 验收门禁

- 后端 `ruff check app tests` + 全量 `pytest`；前端 `node --test`、`npx tsc --noEmit`、`npm run build`。
- 重建并重启 `api`、`web`（以及同镜像 `worker`）后验证健康检查与 `/api/v1/events/stream` 认证行为；不修改 TDengine，不接真实外部通道。
