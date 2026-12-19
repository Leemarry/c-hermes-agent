# 07. 活的企业智能中枢、多角色协同、可插拔挂载与自研 Agent 运行时架构（v0.4）

> 本文档记录项目从“被动存储型知识柜”向**“活的企业智能中枢 + 多角色同群多机器人协同 + 标准可插拔插件生态 + 员工个人层官方托管平替 + 独立可开关自研全功能 Agent 运行时”**演进的完整架构设计。所有设计严格遵守 [AGENTS.md](../AGENTS.md) 第 3 节六大安全红线。

---

## 1. 核心演进：从“被动网盘”到“活的企业智能中枢”

### 1.1 本质分水岭

仅靠“抽屉 + 分类 + 识图 + LLM Wiki + MCP”，系统仍然偏向**被动存储柜**——员工若不主动打开 Web 或未自行部署个人 Agent，知识库就处于沉默状态。

演进为**活的企业智能中枢**后，系统在保持白盒 Web 强可控的基础上，补齐**“常驻群聊/通道的主动大脑”**与**“零配置个人助手平替”**：

| 维度 | 被动网盘 / 静态知识库 | 活的企业智能中枢（v0.4 目标形态） |
| :--- | :--- | :--- |
| **触达方式** | 员工主动登录浏览器翻目录或搜关键词 | 管家与多角色机器人常驻飞书群 / 微信 / 邮箱，**变更秒级人话播报 + Cron 定时早晚报 + 群内 `@角色` 即问即答** |
| **员工门槛** | 需培训员工自己折腾配置个人 Agent | **彻底零门槛**：公共群进群即用；个人层除兼容自带 Hermes/Muse 外，还提供**中枢一键托管个人 Agent（直连员工飞书）**，免去自己装环境与配 YAML |
| **角色协同** | 单一问答机器人 | **多角色同群多机器人**：同一群内可同时配置「产品经理」「程序员」「设计师」「知识管家」等多个独立角色，各自带人设、专属 Skills 与抽屉视角 |
| **近期上下文感知** | 只看到静态文件列表 | 天然掌握近期新增、版本 Diff、AI 识图/OCR、Wiki 修订、重复冲突与待审批队列 |
| **定位气质** | 冷冰冰的系统告警与后台审批表单 | **“相当于管理员，但感觉不是管理员”**——手握中枢权限尺子与全局动态，但表现得像机灵的团队项目大管家与数字同事 |
| **架构灵活度** | 单体耦合，外部 Agent 难以复用 | 核心底座纯净，可作为标准模块/插件挂给 `hermes-agent`、`Muse` 或任意外部 Agent，也能平滑切到自研 Agent |

### 1.2 双层 Agent 协同模型（含多角色与个人平替双轨）

系统建立**公司公共/群层 + 员工个人层（双轨平替）**互补的立体协同网：

1. **公司公共/群层（多角色公司级管家与数字同事）**：
   - 直接接入公司飞书群、企业微信群、个人微信（私聊）与公司邮箱；
   - **支持同群多角色多机器人驻留**：例如同一个研发项目群可同时驻留「产品经理」「程序员」「知识管家」等多个独立角色机器人，各自拥有独立名称、头像、人设 Prompt、专属 `SKILL.md` 技能集与授权抽屉视角，按 `@角色名` 精准响应或接力协作；
   - 盯住绑定的公共大抽屉与项目协同抽屉：新文件入库/改版时由该群唯一主播报角色提炼人话摘要推群；按 Cron 定时发送本群日报/周报；严格受**群 ↔ 抽屉白名单**约束，绝不触碰员工个人私有抽屉。
2. **员工个人层（BYO 自备 + 官方托管平替双轨制）**：
   - **轨道 A（BYO 外部自备）**：极客或已有个人环境的员工，继续使用自己部署的 `hermes-agent`、`Muse` 等，通过个人 Token + MCP + SSE/Webhook 接入中枢；
   - **轨道 B（官方平替托管 · 零折腾直连飞书）**：由独立模块 `services/channel-agent-runtime/` 为普通员工提供**一键开通的托管个人 Agent**——员工登录 Web 选角色（可配多个个人角色与专属 Skills）→ 一键连接自己的飞书（及微信/邮箱）→ 在 Web 勾选确认开放的 AI 委托权限，无需买服务器、无需配 YAML，直接在飞书私聊里拥有“个人版 Hermes”，可查自己私有抽屉 + 公共库、收实时变动推送、在私聊中自然语言批复审批。

### 1.3 三阶段终极演进路径

- **Stage 1（先用 `hermes-agent` 跑通）**：将本项目核心底座封装为高灵活度的标准插件包（`plugins/hermes-drawer-hub/`），零侵入挂入 `hermes-agent`（并兼容 `Muse`），第一时间复用 `hermes-agent` 现成的飞书插件、微信网关、Cron 与多轮对话能力。
- **Stage 2（多管家自由挂载）**：公司级管家不锁死任何一家运行时——可以挂 `hermes-agent`，也可以挂 `Muse`，还可以同时挂载多个不同职责/密级的外部管家（如“全员图库群管家”、“核心客户群管家”、“部门研发群多角色管家”），全部走同一套开放挂载契约。
- **Stage 3（拥有属于我们自己的全功能可扩展企业版 Agent + 多角色协同 + 个人层托管平替）**：通过独立物理模块 `services/channel-agent-runtime/` + 开关机制，逐步开启自研三通道网关（飞书与飞书群 / 微信 / 邮箱）、多角色可视化装配与同群多机器人协同、员工个人层一键托管平替（直连员工飞书免折腾）、主动播报与定时引擎、多轮 Tool-Calling 推理与隔离记忆，以及安全管控前置的高阶能力槽位，最终与外部 Hermes/Muse 共用同一套挂载协议，支持按通道/按群/按人无缝平滑切换。

---

## 2. Monorepo 物理隔离架构（避免核心代码变乱）

为保证核心知识中枢干净纯粹、不引入飞书/微信/邮箱 SDK 或复杂 Agent 循环的耦合，同时避免早期多仓库同步成本过高，采用 **Monorepo 多独立模块物理隔离** 形态，且 `plugins/` 与 `services/` 仅通过公开契约（MCP + HTTP/SSE）与 `backend/` 交互，**随时可一键拆分为独立 Git 仓库**：

```text
.
├── backend/                          # 【核心底座】纯粹的企业知识中枢（FastAPI / MCP Server / Worker / ACL / Wiki / 审计）
├── frontend/                         # 【白盒工作台】Next.js Web（文件柜 / 图库 / Wiki / 血缘 / 监管 / AI授权 / 角色工坊与挂载中心）
├── agent-kit/                        # 【员工侧轻量套件】个人自备接入模板（SKILL.md / Hermes & Muse 指引 / SSE 桥接脚本）
├── plugins/
│   └── hermes-drawer-hub/            # 【对外标准插件包】可独立导出安装给 hermes-agent / Muse 等外部 Agent
│       ├── plugin.json               #   插件元数据与能力声明
│       ├── SKILL.md                  #   面向群管家与个人管家的标准技能指令
│       ├── mcp-config.template.yaml  #   MCP Streamable HTTP 连接与工具白名单模板
│       ├── cron-presets.yaml         #   早报 / 晚报 / 超时审批催办 Cron 预设
│       └── event_bridge.py           #   SSE 实时事件 -> 外部 Agent 触发桥接器
└── services/
    ├── channel-agent-runtime/        # 【独立开关模块】独立进程运行，默认关闭（ENABLE_CHANNEL_RUNTIME=false）
    │   ├── gateway/                  #   三通道网关：飞书与飞书群（多 Bot 凭证池）/ 微信（企微+个人微信适配器）/ 邮箱（SMTP+IMAP）
    │   ├── personas/                 #   多角色模板库与自动装配器（人设 Prompt + 专属 Skill 自动安装 + 头像与能力预设）
    │   ├── personal_host/            #   员工个人托管 Agent 多租户宿主（按 user_id 隔离记忆/工作区/个人飞书直连）
    │   ├── proactive/                #   实时事件人话播报器 + 内置 Cron 定时引擎
    │   ├── agent_core/               #   自研多轮 Tool-Calling Loop / 分群分人隔离记忆 / MCP 客户端 / SKILL.md 加载器
    │   └── extensions/               #   高阶能力扩展槽位（容器 Shell 沙箱 / 代码脚本 / 浏览器操控 / Skill 自演化）
    └── harness-agent/                # 【独立进程】原生 Harness Engines 与自研引擎的统一挂载桥（宿主需装 codexhost）
        ├── engine.py                 #   NativeHarnessEngine / SelfLoopEngine / MCP 客户端与工具白名单
        └── bridge.py                 #   steward_resolve_context 守卫 + probe / ask 命令行
```

### 模块边界与职责分层图

```mermaid
flowchart TB
    subgraph CORE["核心知识中枢（backend/ + frontend/，纯净无通道 SDK 耦合）"]
        ACL["数据库层强权限引擎（RBAC/ReBAC + 群抽屉白名单 + Web AI委托校验）"]
        KB["抽屉 / 配额 / Git Diff / 识图OCR / LLM Wiki / 血缘 / Append-Only 审计"]
        MCP["标准 MCP Server + REST API"]
        BUS["企业事件总线（Redis Stream / SSE / Webhook）"]
        WEB["白盒 Web 工作台（含「角色工坊 / 管家挂载中心 / 个人助手一键连飞书」）"]
        ACL --- KB
        KB --- MCP
        KB --- BUS
        WEB --- ACL
    end

    subgraph CONTRACT["统一管家挂载契约（AgentPersona + StewardMount + ChannelBinding，零特权开放协议）"]
        M1["外部 hermes-agent（通过 plugins/hermes-drawer-hub 挂载）"]
        M2["外部 Muse / 其他第三方管家（支持多实例并行挂载）"]
        M3["自研运行时 services/channel-agent-runtime/（多角色群机器人 + 员工个人托管平替，开关控制）"]
    end

    subgraph CHANNELS["企业交互触点（唯一主播报防重 + 同群多角色精准 @ 路由）"]
        FS["飞书应用 & 飞书群（支持同群多角色 Bot：产品经理 / 程序员 / 管家）"]
        WX["微信生态（企业微信群主力 + 个人微信 iLink 私聊适配器）"]
        MAIL["企业邮箱（SMTP 简报发信 + IMAP 收件自动归档）"]
        SELF_AGENT["员工个人触点（自备 Hermes/Muse 或 官方托管个人 Agent 一键连飞书/微信）"]
    end

    MCP <--> M1
    BUS --> M1
    MCP <--> M2
    BUS --> M2
    MCP <--> M3
    BUS --> M3

    M1 <--> FS
    M1 <--> WX
    M2 <--> FS
    M2 <--> SELF_AGENT
    M3 <--> FS
    M3 <--> WX
    M3 <--> MAIL
    M3 <--> SELF_AGENT
```

---

## 3. 统一「管家挂载契约 (`StewardMount`)」、多角色模型与防越权机制

### 3.1 零特权开放挂载

在核心中枢视角下，**外部 `hermes-agent`、`Muse`、其他部门第三方管家，以及未来的自研多角色/个人托管运行时完全平等**，全部注册为统一实体 `StewardMount`，通过 **MCP（主动查询/操作）+ SSE/Webhook（被动实时收事件）** 双向对接，禁止为自研运行时开“直连数据库绕过权限”的后门。

### 3.2 三场景锁死权限（Fail-Closed）

针对企业群聊与多租户托管场景，强制实行**三场景硬隔离**：

1. **群聊场景 (`group_mode`) —— 强锁群绑定抽屉白名单**：
   - 每个飞书群 / 企业微信群在 Web 后台绑定明确的抽屉白名单（`chat_id -> drawer_ids`，仅允许绑定 `company_public` / `department` / 显式授权的 `collab` 抽屉）；
   - 同群即使挂载了多个角色机器人（如产品经理 + 程序员），每个角色在群内的提问、搜索与摘要**在数据库查询层都只能限定在该群绑定的 `drawer_ids`（或其子集）内**，永远碰不到任何员工的个人私有抽屉，也不跨群串话（防提示词注入越权）；
   - 群聊默认仅开放只读检索、摘要问答与（可选的）向当前绑定抽屉归档文件，高危管理与审批动作默认禁止在公共大群直接执行。
2. **私聊场景 (`dm_mode`) —— 员工身份映射 + Web 确认委托**：
   - 通过 `ExternalIdentityLink` 将外部通道账号（`feishu_open_id`、`wecom_userid`、`wx_id`、`email`）绑定到系统内部 `User`；
   - 私聊请求自动映射为该员工本人上下文，严格执行 **三层校验**：① 员工本人 RBAC/ReBAC 抽屉权限 → ② 该员工在 Web 授权台显式确认开放的 Capability Scope → ③ 高危操作二次确认策略。
3. **员工个人托管场景 (`personal_hosted_mode`) —— 租户级绝对隔离红线**：
   - 员工一键开通的官方托管个人 Agent，按 `user_id` 物理隔离对话上下文、长期记忆、自定义角色列表与个人飞书/微信连接凭证；
   - 访问中枢一律走该员工本人受控 Agent Token + Web 确认式 AI 委托开关（Fail-Closed）；
   - **员工 A 的托管个人 Agent 永远无法读取员工 B 的私有抽屉或个人记忆；总监管同样遵循既有隐私红线，无法偷窥员工个人私有抽屉与个人 Agent 记忆**。

### 3.3 中枢侧新增数据模型与 MCP 增量契约（Phase 1）

#### 新增核心实体概念

| 实体 | 核心字段 | 用途 |
| :--- | :--- | :--- |
| `AgentPersona` | `id`, `owner_scope` (`org_shared` / `user_personal`), `owner_user_id`, `name`, `avatar`, `role_preset` (`default` / `pm` / `developer` / `designer` / `analyst` / `research` / `custom`), `system_prompt`, `bound_skill_ids_json`, `preferred_model_id`, `default_drawer_ids_json`, `allowed_extension_slots_json` | 多角色模板与实例定义：支撑“选预设/自定义人设 → 自动装载专属 Skills → 一键就绪”，同时服务公司群角色与员工个人角色 |
| `StewardMount` | `id`, `name`, `mount_scope` (`org_group` / `user_personal_hosted` / `user_personal_byo`), `runtime_type` (`hermes` / `muse` / `custom` / `self_runtime`), `persona_id`, `service_agent_token_id`, `allowed_scopes_json`, `allowed_extension_slots_json`, `status`, `last_heartbeat_at` | 统一登记所有挂载到中枢的管家/角色实例（外部自备、公司群多角色 Bot、员工托管个人 Agent）及在线心跳 |
| `ChannelBinding` | `id`, `platform` (`feishu_group` / `feishu_dm` / `wecom_group` / `weixin_dm` / `email`), `external_chat_id`, `display_name`, `bound_drawer_ids_json`, `owner_mode` (`external_steward` / `self_runtime`), `primary_broadcaster_mount_id`, `responder_mount_ids_json`, `max_agent_hops`, `realtime_broadcast_enabled`, `cron_digest_expr`, `allow_ingest_files`, `enabled` | 绑定外部群/邮箱与中枢抽屉白名单；区分**唯一主播报者**与**同群多角色响应列表**，并配置多角色接力跳数上限 |
| `ExternalIdentityLink` | `id`, `user_id`, `platform`, `external_user_id`, `verified_at` | 映射员工账号与飞书/企微/微信/邮箱身份，用于私聊鉴权、个人托管 Agent 直连飞书与归档署名 |

#### MCP 工具增量补强（在现有 13 个工具基础上新增）

现有 [mcp.py](../backend/app/api/routes/mcp.py) 已具备 13 个核心工具。为支撑“近况感知 + 主动巡检 + 同群多角色防越权”，新增 3 个标准工具：

1. **`drawer_recent_digest`**：入参 `drawer_id`（或绑定的抽屉集合）、`since_hours`（默认 24）、`include_diff`；返回该窗口内的新增/升版文件列表、文本改动 Diff 摘要、AI 识图/OCR 摘要、Wiki 更新记录与可点击 Web 溯源链接，直接支撑**实时群播报**与 **Cron 早晚报**。
2. **`pending_approvals_list`**：按当前身份权限返回所有待处理的抽屉加入申请、公共库内容发布审核（`pending_stage1/2`）与 Wiki 待审候选修订（`candidate_pending`），便于管家定时催办或监管在对话中逐条批复。
3. **`steward_resolve_context`**：供多群、多角色挂载的管家在每轮对话前传入 `platform`、`external_chat_id`、`sender_external_id`、`target_mount_id`，由中枢服务端权威返回本次会话的模式（`group_mode` / `dm_mode` / `personal_hosted_mode`）、允许操作的 `drawer_ids`、允许调用的 MCP 工具及高阶槽位白名单，杜绝客户端绕过。

### 3.4 Phase 1 实施约定

成功的挂载 MCP 调用（含上下文解析）、受限 SSE 订阅、可见事件与通过重新鉴权的 SSE 保活会更新 `last_heartbeat_at`。普通握手、缺少通道上下文的列表和被拒绝的调用不更新心跳。写操作在分发前校验目标抽屉和实际委托。审批按申请或资产 ID 在工具授权范围内锁定目标并核对审批阶段，不能用客户端提供的抽屉代替。简报与待办仅对通过通道鉴权的挂载开放。

迁移 `0005_steward_mounts` 接在 `0004_enterprise_notif_perf` 后。四表使用 UUID 主键、带时区时间和 JSONB 字符串数组。`agent_personas` 的组织模板无个人属主，个人模板必须有属主，模型槽位引用 `ai_model_providers.id`。`steward_mounts` 以唯一 `service_agent_token_id` 指向员工 Token，个人租户从 Token 所有人推导。停用挂载保留绑定，禁止删行或换 Token 让旧凭证恢复为普通 Token。`channel_bindings` 唯一键为 `(platform, external_chat_id)`，`max_agent_hops` 为 1–8，默认 2。`external_identity_links` 唯一键为 `(platform, external_user_id)`，未验证时 `verified_at` 为空。私聊绑定还须以 `external_identity_link_id` 指向已验证的同平台身份，群聊此字段为空。只有可信配对流程能标记已验证。审计表沿用现有字段，用数据库触发器拒绝更新、删除和清空。

回退到 `0004` 会移除四表、审计触发器并停用已挂载 Token，避免降级后凭证失去通道限制。降级前先备份配置，重新上线时重新签发专用凭证。

**管理接口**统一位于 `/api/v1/stewards`，要求本人 Web 会话。Phase 1 管理页只开放总监管管理组织角色与群绑定，禁止列出其他员工个人配置。`GET /personas`、`POST /personas` 提供角色选择和登记，`/mounts`、`/bindings` 支持 GET 列表、POST 新增、PUT /{id} 全量替换、DELETE /{id} 停用。`POST /mounts/{id}/export` 返回 JSON 文件包，模板用环境变量引用一次性签发的 Token。接口、日志和导出均不得回显密钥。正文见 `app.schemas.steward` 和 `frontend/src/lib/types.ts`。

**MCP 调用**使用专属 Bearer Token。`steward_resolve_context` 的四个参数由受信通道适配器从已校验的入站事件填入。后续每个 `tools/call` 由适配器在 `params._meta.steward` 附上相同四字段，禁止由模型生成或指定会话，服务端每次重新解析。解析结果只供展示，不能充当凭证。一个运行时可管理多个群，跨信任域须分配独立挂载与 Token。平台事件验签由接入方负责，中枢不能单凭四个 ID 证明外部事件真实。挂载 Token 缺少上下文、挂载停用、冒用目标角色、未绑定、未知工具均拒绝，禁止回退到通用 REST 或原有 MCP 权限。

| 会话 | 身份与抽屉边界 | Phase 1 工具上限 |
| --- | --- | --- |
| `group_mode` | 飞书群或企微群，`org_group` + 组织角色，限绑定的公司、部门、显式授权协同抽屉，禁止个人和合规穿透 | 列表、检索、已发布 Wiki、近期简报，`allow_ingest_files` 开启才可归档，禁止审批 |
| `dm_mode` | 飞书私聊、微信私聊或邮箱，`user_personal_byo`，绑定身份、发送者、Token 属主、个人角色属主一致 | 只读与可选归档，另可按委托查待审、处理加入申请和内容审批 |
| `personal_hosted_mode` | 私聊规则另加 `user_personal_hosted` 与 `self_runtime`，禁止读取他人个人抽屉，监管工单不传递给挂载 | 同私聊 |

每次取启用通道的抽屉白名单、角色默认范围（空表示不再收窄）、当前主体实时权限、挂载 scopes 与有效 Web 委托的交集。绑定抽屉或挂载 scopes 为空时无权。Web 约束省略 `drawer_ids` 表示不另限，显式空数组不授权，格式错误、需口令而未确认、未勾选、过期或撤销均拒绝。返回 `mode`、`drawer_ids`、`allowed_tools`、`tool_drawer_ids` 和 `allowed_extension_slots`。各工具独立使用自己的范围，禁止把合集当作每项权限。Phase 1 无高阶执行授权，槽位返回空。聚合查询必须在 SQL 内带入允许的抽屉与子分类，不能补回跨范围的单文件分享、候选稿或审计数据。成功和拒绝均留痕，关联员工、Token、挂载与命中授权。

挂载的 `tools/list` 未带 `params._meta.steward` 时仅展示解析工具，带上后按本轮许可展示工具。适配器每轮可直接使用解析结果，不能假定跨轮缓存仍有效。挂载的 `drawer_list_accessible` 仅返回 `accessible` 中的 `id`、`name`、`drawer_type`，`discoverable` 为空。搜索命中始终标记 `can_download=false`，不提供员工下载权限、未发布资料或汇总各子分类的 Wiki 目录及日志。挂载审批仅允许对待审对象执行通过或拒绝。两级审核先由分监管初审、再由总监管终审，撤回或例外干预走 Web。委托写入要求显式布尔值 `confirmed_in_web: true`。验证口令的流程上线前，一律拒绝 `require_passphrase` 授权。

`drawer_recent_digest` 按 `file:read` 取已发布内容，`pending_approvals_list` 按 `access:approve_owned`、`governance:approve_access` 和 `governance:approve_content` 分别裁剪。两个工具已注册，仅开放给完成挂载校验的调用。挂载的 `GET /api/v1/events/stream` 使用 Bearer 和四个同名查询参数，仅向启用实时播报的唯一主播报者发送有权抽屉的变更提示 `{event_id, event_type, drawer_id}`，收到后通过受限简报工具获取内容，不转发员工原始通知。

#### 飞书群机器人接入

`POST /api/v1/stewards/mounts/{id}/feishu` 只允许总监管在 Web 管理本人 Hermes 组织群挂载。操作为 `status / scan / poll / verify / cancel / confirm / chats / unlink`。扫码新建使用 Hermes 飞书设备授权，已有应用使用 App ID、App Secret 验证。两条路径均先展示机器人身份，再由管理员确认关联。临时会话有唯一编号和有效期。取消、过期、关闭未确认的页面都不能自动关联。响应禁止缓存，校验错误、审计与配置导出不得含密钥、设备码或二维码。撤销 Token 后仍可解除关联。

可选 `hermes-feishu` 独立服务使用固定内网地址、独立服务密钥及专用 Token 摘要校验，一个实例服务一个挂载、一个应用和多个群。凭据仅由该服务加密持久化。机器人身份验证、长连接在线、群授权分别展示。选群只预填草稿，已有绑定保留原授权，禁止自动开启抽屉、播报或归档。群内仅接受飞书长连接收到的用户文本和显式 @ 本机器人，按群及真实发送者调用 MCP 解析与受限检索。拒绝时静默。停用挂载或禁用群绑定立即阻断取数，解除关联停止连接并清除本地凭据，保留 Web 授权与飞书应用。

---

## 4. 独立通道开关与同群多角色防打架路由机制

为同时满足“**前期先用外部 `hermes-agent` / `Muse`，中后期平滑切到自研模块**”以及“**同一个群里可以同时有产品经理、程序员等多个机器人协作**”，实行**总开关 + 播报/交互分离路由**：

### 4.1 二级开关与同群多角色防打架规则

1. **模块级总开关**：`ENABLE_CHANNEL_RUNTIME=false`（默认关闭）。
   - 关闭时：`services/channel-agent-runtime/` 完全不启动，零资源占用，零通道连接，100% 由外部 `hermes-agent` / `Muse` 接管。
2. **播报与交互分离的路由规则（既支持同群多机器人，又绝不重复刷屏）**：
   - **主动事件播报 / Cron 定时简报（无 `@` 触发）**：每个群聊严格只绑定**唯一主播报负责方 (`primary_broadcaster_mount_id`)**。抽屉发生变更或定时早报触发时，只由这 1 个角色发出人话播报，从根上杜绝同一条消息在群里推两遍。
   - **群内交互对话（支持同群多角色共存）**：`responder_mount_ids_json` 允许同一个群同时挂载多个不同角色的机器人（例如 `@产品经理`、`@程序员`、`@设计师`、`@知识管家`），每个角色对应独立飞书 Bot 应用凭证或独立角色名：
     - **精准 `@` 路由**：群成员 `@产品经理` 时，仅产品经理角色响应；`@程序员` 时仅程序员角色响应，互不抢答；
     - **可控多角色接力协作**：支持明确协作指令（如“@产品经理 结合客户库最新纪要写 PRD 草案，完成后 @程序员 评估接口影响”），通过 `max_agent_hops`（默认 `2`）实行循环熔断，防止两个机器人无限互相 `@` 死循环；
     - **同角色槽位灰度切换**：同一个角色槽位从外部 Hermes 切到自研运行时，仍保持“单角色唯一运行时归属”，切完即停旧，零重复回复。

### 4.2 灰度平滑迁移路径

- **阶段 A（纯外部 Hermes 阶段）**：`ENABLE_CHANNEL_RUNTIME=false`，全部飞书群由外部 `hermes-agent`（加载 `plugins/hermes-drawer-hub`）接管问答与 Cron 早晚报。
- **阶段 B（混合互补阶段）**：开启 `ENABLE_CHANNEL_RUNTIME=true`，先在自研运行时中仅启用 **邮箱通道（SMTP/IMAP）** 与 **飞书群 3 秒实时变更播报**，飞书群 `@对话` 主负责方仍保持为外部 `hermes-agent`。
- **阶段 C（多角色扩展与个人平替上线）**：逐步在试点项目群启用自研多角色机器人（如产品经理 + 程序员同群协作），同时向普通员工开放**「一键托管个人 Agent 直连飞书」**平替能力；极客员工的外部 Hermes/Muse 仍可继续并行挂载。

### 4.3 三通道工程边界与微信适配说明

| 通道 | 落地形态 | 能力范围与真实工程边界 |
| :--- | :--- | :--- |
| **飞书 / 飞书群** | 飞书企业自建应用 + **多 Bot 凭证池**（WebSocket 长连接免公网域名 + Webhook 兜底） | **团队大群与个人平替主力**：支持同一群内挂载多个独立头像/名称的角色机器人（产品经理、程序员等）、原生图片/文件收发、交互审批卡片、3 秒实时播报、Cron 定时简报，以及员工**一键授权直连个人飞书私聊**。 |
| **微信生态** | **双适配器解耦**：① 企业微信（WeCom）适配器；② 个人微信适配器（参考 Hermes 腾讯 iLink Bot API / 长轮询扫码） | **企微适配器**承担微信侧团队群聊多角色 `@交互` 与审批回调；**个人微信适配器**承担个人私聊极速提醒、查库与私聊归档（注：个人微信 iLink 协议在普通群聊 `@事件` 侧受腾讯平台限制，不依赖个人微信号做公司大群主力）。 |
| **企业邮箱** | SMTP（发信）+ IMAP（收信监听） | 支持定时发日报/周报/高优告警邮件，以及向指定项目收件箱转发邮件与附件时自动入库归档、触发 AI 分类与血缘溯源。 |

---

## 5. 全功能可扩展自研 Agent 运行时蓝图（安全管控前置）

当 `services/channel-agent-runtime/` 演进至最终形态时，它既是**支持多角色同群协作的公司级 Agent 平台**，也是**让普通员工零折腾直连飞书的个人 Agent 官方平替**。

### 5.1 整体口径

> **全功能可扩展自研 Agent（安全管控前置）**：内置飞书/群 + 微信（企微 + 个人微信适配器）+ 邮箱三通道网关、**多角色可视化装配与同群多机器人协同**、**员工个人层官方托管平替（一键连飞书免折腾）**、事件实时播报 + Cron 定时引擎、多轮 Tool-Calling 对话与分群/分人隔离记忆、原生兼容 MCP 与 `SKILL.md`；支持容器 Shell 沙箱、自主写代码/跑脚本、浏览器操控、自动改写 Skill，全部能力通过**挂载中心、白名单、审批流、中枢权限与审计**统一管控。

### 5.2 分层能力构成

#### 5.2.1 多角色可视化装配与同群多机器人协同 (`personas/`)
- **预设角色市场 + 自由定制**：内置常用岗位预设（默认助手、产品经理、程序员、设计师、行业分析师、投研助理等），并支持企业/员工自定义新角色；
- **向导式一键就绪**：选定角色或自定义名称/头像后，系统自动完成两步装配——① 加载角色人设 Prompt 与个性化参数，② 自动安装并激活该角色对应的专属 `Agent Skills`（如程序员自动装载代码检索/接口评审 Skill，产品经理自动装载需求拆解/PRD 模板 Skill，知识管家自动装载抽屉巡检/日报 Skill）；
- **独立配置与同群协作**：每个角色可独立绑定偏好的模型槽位、重点关注的抽屉/子分类范围与独立记忆空间；既支持在 Web 站内的 **「Agent 群聊」** 中拉多个角色一起讨论，也支持映射到外部飞书群/企微群，实现同群多机器人精准 `@` 协同。

#### 5.2.2 员工个人层官方托管平替 (`personal_host/`，一键连飞书免折腾）
- **解决核心痛点**：现实中绝大多数非技术员工不会自己买服务器、配 Python 环境或维护 `hermes-agent` / `Muse`；
- **三步零配置开通**：
  1. 员工登录公司 Web 工作台，在「我的个人 Agent」中选择默认助手或自定义多个个人角色（如私人秘书、写作助手）；
  2. 点击 **「一键连接我的飞书」**（飞书企业应用 OAuth / 私聊配对码绑定，后续同样支持微信/邮箱一键绑定）；
  3. 在 Web「AI 授权台」勾选确认开放给个人 Agent 的能力范围（如查私有抽屉、传文件、收审批提醒并代批复）；
- **无缝双轨互换**：员工随时可在「官方托管个人 Agent」与「自带外部 Hermes/Muse」之间平滑切换，底层中枢抽屉、Wiki、血缘与审计账本 100% 通用无损。

#### 5.2.3 内置通道、主动引擎与核心 Loop (`gateway/` + `proactive/` + `agent_core/`)
- **三通道统一网关**：统一抽象消息入站/出站、多 Bot 凭证路由、媒体下载/上传、交互审批卡片回调；
- **企业主动大脑**：实时监听中枢事件流（3 秒内经大模型润色输出人话播报推群）+ 内置 Cron 定时引擎（每日早报/晚报/周报/超时未审批催办，带防重入锁与会话隔离）；
- **多轮 Agent Loop 与隔离记忆**：复用中枢已配置的 OpenAI 兼容模型底座（遵守抽屉 `ai_privacy_mode`），按 `(scope_type, scope_id, persona_id)` 物理隔离短期会话与长期记忆，原生兼容外部 MCP 服务器与标准 `SKILL.md` 加载。

#### 5.2.4 高阶可扩展能力槽位 (`extensions/`，可按需热插拔启停)
- **容器 Shell 沙箱**：在隔离无特权容器内执行命令、批量文件转换、数据清洗与诊断（禁止直接触碰宿主机）；
- **自主写代码 / 跑脚本**：按需求自动编写并运行脚本（如汇总抽屉内多份表格生成图表/Excel 并自动回传归档）；
- **浏览器操控**：在受控无头浏览器中完成网页调研、竞品信息采集、截图取证与受权表单操作；
- **自动改写与沉淀 Skill**：将团队高频多步工作流总结沉淀为可复用的 `SKILL.md` 草案，并在反复执行中持续迭代优化。

#### 5.2.5 原生 Harness / 自研引擎统一挂载桥 (`services/harness-agent/`)
- **一个契约两种引擎**：同一套 `StewardMount` 契约下，`ENGINE_KIND=native` 走 `codexhost delegate start --harness <id>` + `thread wait` 复用 codexhost 的 20 个原生 Harness Engines（codex / doubao / qoder-cn / workbuddy-cn / hermes 等）；`ENGINE_KIND=self` 走自带的多轮 Tool-Calling 循环（OpenAI 兼容端点 + 中枢 MCP 工具），不依赖任何外部 CLI；
- **权限不分叉**：两条路径都在每轮先 `steward_resolve_context`，中枢拒绝即整体拒绝；工具清单只取中枢返回的 `allowed_tools`（自研循环还会对 `tools/list` 结果再过滤一次），模型调用未授权工具直接报错；
- **零通道耦合**：本桥只负责推理与工具调用，飞书/微信/邮箱收发、Cron、去重与 claim/report 仍由 `services/channel-agent-runtime` 承担；原生引擎以 argv 数组 + `shell=False` 启动，harness ID 白名单校验，stderr 不落日志；
- **离线可测**：`services/harness-agent/tests` 用假中枢 + 假 CLI + 假模型端点覆盖上下文校验、白名单、轮次熔断、`resolve` 失败即关闭与 `probe`/`ask` 两条端到端路径。

### 5.3 安全管控前置铁律（五重护栏）

所有基础能力、多角色协同、个人托管实例与高阶扩展槽位，全部统一受控于五重前置护栏：

| 护栏 | 管控机制 | 典型拦截示例 |
| :--- | :--- | :--- |
| **1. 挂载中心总控** | 每个角色实例与高阶槽位（Shell / 脚本 / 浏览器 / Skill 改写）在挂载中心独立注册与开关，按需启用 | 未开启“浏览器操控”槽位的角色，模型侧完全看不到该工具定义 |
| **2. 抽屉与工具双白名单** | 群聊锁死抽屉白名单与允许的工具集；高阶执行能力默认在公共大群关闭，仅向授权角色或专用工作流群开放 | 公共全员群里的产品经理/程序员角色默认仅开放绑定抽屉只读与文档协作工具，屏蔽宿主机/高危写工具 |
| **3. 高危审批流前置** | 容器出网/写外部系统、外发群邮件、自动改写生产 Skill、批量删除或变更权限等高危动作，**执行前自动挂起**并推送审批卡片/待办 | Agent 生成的新版 Skill 草案默认进入 `candidate_pending`，经管理员审批合入后才生效 |
| **4. 中枢统一权限鉴权** | 任何文件读取、下载、上传、审批与组织操作必须通过核心中枢 RBAC/ReBAC + Web 确认式 AI 委托开关校验（Fail-Closed） | 员工未在 Web 勾选“审批加入申请”权限时，即使在飞书私聊命令托管个人 Agent 审批也会被中枢拒绝 |
| **5. 全链路不可篡改审计** | 工具调用入参、角色身份、容器 Shell 命令与退出码、脚本产出、浏览器访问摘要、Skill 改写 Diff 及审批人，全部双署名写入中枢 Append-Only 审计账本 | 事后可一键回溯“谁触发、哪个角色/挂载实例执行、命中哪条授权与审批、产出了哪份文件” |

---

## 6. 白盒 Web 管理面规划（UI Parity）

延续项目“拒绝黑盒”原则，在现有 Web 工作台新增/扩展以下白盒管理界面：

1. **「Agent 角色工坊」**（对齐可视化向导体验）：
   - 卡片式选择预设角色（默认助手 / 产品经理 / 程序员 / 设计师 / 行业分析师 / 投研助理 / 自定义）→ 命名与人设微调 → 自动展示“配置人设 + 安装专属 Agent Skills”就绪进度 → 一键开启对话或挂载进群。
2. **「站内 Agent 群聊」与「我的个人托管助手」**：
   - 员工在 Web 左侧直接看到自己可用的多角色列表与站内「Agent 群聊」（可把产品经理 + 程序员拉到同一个站内话题协同）；
   - 提供 **「一键连接我的飞书」**（以及微信/邮箱）卡片，让普通员工零折腾激活个人托管 Agent，旁附 **「或接入自带 Hermes / Muse」** 切换入口。
3. **「管家挂载与通道中心」**（管理员视图）：
   - 统一展示所有外部挂载（Hermes / Muse / 部门管家）与自研角色实例的心跳状态、受限 Token 与能力槽位；
   - 一键导出 `plugins/hermes-drawer-hub` 配置包（含受限 Token、抽屉白名单、`config.yaml`、Cron 模板）；
   - 群聊绑定矩阵：清晰配置每个飞书群/企微群/邮箱的**抽屉白名单**、**唯一主播报负责方**、**同群多角色响应成员列表**、接力最大跳数 `max_agent_hops` 及高阶槽位开关，并可查阅白盒投递日志。

---

## 7. 分阶段落地路线图（Roadmap）

> **当前状态（2026-12-18）**：Phase 1 已落地。Phase 2 按 [08 第 9 节](08-ai-team-division-strategy.md) 对接。独立进程默认关闭，复用受限 SSE 和 MCP，每次先解析上下文，再按工具授权取简报。外发前由中枢复核挂载、通道、角色、员工权限及 Web 委托，在 `channel_delivery_logs` 以绑定和去重键原子领取，只有首次领取可以发送。终态回报仅限原挂载。进程在领取后中断可能漏发，保留 claimed 供总监管排查，禁止自动重发。
>
> 员工用本人 Web 会话启动飞书 OAuth。`external_identity_auth_sessions` 只存 state 哈希、用户、平台和时效，先原子消费再交换身份。解除后保留归属、清空验证时间，私聊立即失去授权。迁移 `0006_channel_runtime` 仅增加这两张表。

配置步骤、能力范围及离线验收见[运行说明](../services/channel-agent-runtime/README.md)。

独立运行时通过 `steward_resolve_context` 得到当前挂载的 `runtime` 字段，仅在中枢总开关开启时对自研挂载返回，运行时启动时若未取得该字段则拒绝连接外部通道。包含 `binding_id`、`max_agent_hops`、`realtime_broadcast_enabled` 和 `cron_digest_expr`，后两项仅对主播报挂载生效。私聊目标和群聊目标均由可信事件与绑定匹配，运行时不得从消息正文指定目标。外部管家的 MCP 四字段输入和返回契约保持原样。

### Phase 1：中枢插件化 + 外部 `hermes-agent` / `Muse` 生产级多管家挂载
- **核心中枢补强（`backend/`）**：
  - 新增 `AgentPersona`、`StewardMount`、`ChannelBinding`（预留 `primary_broadcaster_mount_id`、`responder_mount_ids_json`、`max_agent_hops`）与 `ExternalIdentityLink` 数据模型与 Alembic 迁移；
  - 补齐 `drawer_recent_digest`、`pending_approvals_list`、`steward_resolve_context` 三个标准 MCP 工具，并落实群聊抽屉白名单与个人托管隔离 Fail-Closed 校验；
  - 补齐自动化集成测试（验证群聊无法越权查私有抽屉、同群多角色上下文隔离、私聊严格受 Web 委托开关约束）。
- **白盒 Web 管理面（`frontend/`）**：
  - 上线「管家挂载与通道中心」基础版，支持登记多个外部管家、配置群↔抽屉白名单、一键导出 Hermes/Muse 配置包。
- **标准插件包（`plugins/hermes-drawer-hub/`）**：
  - 封装可独立导出的 Hermes 插件包（`plugin.json`、`SKILL.md`、MCP 模板、Cron 早晚报模板、SSE 事件桥接器）与 `compose.yaml` 可选 `hermes-bot` 侧车模板，优先跑通飞书群实时问答 + 定时简报闭环。

### Phase 2：独立通道模块 `services/channel-agent-runtime/` 骨架与三通道开关
- 搭建完全物理隔离的 `services/channel-agent-runtime/` 独立服务与 `ENABLE_CHANNEL_RUNTIME` 总开关；
- 实现与中枢联动的**播报/交互分离路由**（唯一主播报防重复推送 + 同群多 Bot 凭证池精准 `@` 路由）；
- 落地三通道网关：
  - **飞书应用与飞书群**（WebSocket 长连接、多角色 Bot 凭证池、交互卡片、媒体收发、3 秒实时 AI 人话播报、员工个人飞书一键 OAuth 绑定）；
  - **企业邮箱**（SMTP 定时简报/告警 + IMAP 收件自动入库归档）；
  - **微信双适配器**（企业微信群适配器 + 个人微信 iLink 私聊适配器）；
- 落地内置 Cron 定时引擎（防重入锁、会话隔离与 Web 白盒管理）。

### Phase 3：多角色工坊、员工个人层官方平替与安全管控前置高阶能力槽位
- 落地 **「Agent 角色工坊」**（预设/自定义多角色 + 自动安装专属 Skills）与 **站内/外部同群多机器人协同**（精准 `@` 路由 + `max_agent_hops` 接力熔断）；
- 落地 **员工个人层官方托管平替 (`personal_host/`)**，实现普通员工 Web 一键选角色 + 一键连接个人飞书，免折腾替代自建个人 Agent，并支持与自带 Hermes/Muse 无缝互换；
- 落地自研多轮 Tool-Calling Agent Loop、分群/分人物理隔离记忆、原生 MCP 客户端与 `SKILL.md` 加载器；
- 在五重安全护栏前置就绪的前提下，分步接入可热插拔的高阶能力槽位：
  1. **容器 Shell 沙箱**（受限容器执行 + 命令与输出全审计）；
  2. **自主写代码 / 跑脚本**（数据处理与报表自动生成回存入库）；
  3. **浏览器操控**（受控网页检索、截图取证与受权交互）；
  4. **自动改写与沉淀 Skill**（强制走 `candidate_pending` 审批合入流与版本 Diff）。

## V2 独立助手契约（2026-12-19）

同一租户内，挂载关联独立人设、模型、入口、员工分配与通道账号。个人助手按属主隔离，公司助手按分配控制使用权。分配不替代员工的 Web 委托或抽屉权限，私聊与群聊分别求权限交集。旧管理界面保存挂载时省略的模型与入口字段保持原值。

能力探测与模型预设的字段、向导和对话接口见 [SOP 第 2.2 节](09-v2-redesign-and-integration-sop.md)。默认模型可用表示存在符合解析规则的候选项，连通性另行检测。模型凭据始终留在中枢。
