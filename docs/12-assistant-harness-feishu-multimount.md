# 12. 助手、Harness 与多挂载飞书：概念边界、权限与删除说明

> 本文统一回答「点新建助手是不是复制了一份 Harness」「角色卡/人设/模型偏好放在哪」「多个助手怎么各自连飞书」「谁能新建/删除」这几个问题，避免把 `AGENTS.md`、Hermes 运行时容器和数据库里的助手配置混在一起。

---

## 1. 五个概念别混

| 概念 | 是什么 | 存在哪里 | 共用还是独立 |
| :--- | :--- | :--- | :--- |
| **Hermes / Harness 运行时** | 真正跑起来、连飞书 WebSocket、调用 MCP 的进程（如 `c-p-hermes-feishu-1`、`boss-hermes-dashboard`，或员工本机的 Hermes / Muse） | Docker 镜像/容器、进程环境变量、`HERMES_HOME` 目录；未来自研平替在 `services/harness-agent/` | **代码与镜像共用**；进程、记忆目录、`HERMES_HOME` **按实例独立** |
| **助手（Agent）** | 网页上卡片里看到的那个助手，本质是一条挂载记录 `steward_mounts` + 一把专用 Token + 一个角色 | PostgreSQL：`steward_mounts`（`mount_scope` / `runtime_type` / `persona_id` / `service_agent_token_id` / `model_provider_id` / `model_override_json` / `allowed_scopes_json`） | 每个助手有独立 `mount_id`、独立专用 Token、独立通道绑定 |
| **角色卡 / 人设 / 模型偏好** | 名称、头像、`system_prompt`、技能清单、默认抽屉、角色预设、模型选择 | PostgreSQL：`agent_personas`（`system_prompt` / `bound_skill_ids_json` / `default_drawer_ids_json` / `preferred_model_id`） + `steward_mounts.model_provider_id` / `model_override_json`（私有 API Key 加密在 `api_key_encrypted`） | **不存任何 `.md` 文件**；个人角色 `owner_scope=user_personal`，组织角色 `org_shared` |
| **接入凭证** | `dh_ag_...` Bearer Token，用于 MCP / REST 鉴权，决定 Agent 代表谁、能做什么 | 明文只在创建时展示一次；DB `agent_tokens.token_hash`（SHA-256）+ `token_secret_encrypted`（Fernet 加密，仅内部飞书服务可换取）；`last_used_at` 在每次调用时由 `deps.py` 更新 | **每个助手一把独立 Token**，不共享 |
| **`AGENTS.md`** | 给编码 AI / 开发工程师看的项目开发规范与安全红线 | 仓库根目录（以及子目录的同类文件） | 与助手运行时**物理隔离**；不是任何助手的人设，不能当角色卡挂载，也绝不写入 `HERMES_HOME` |

**关键结论：**

1. 在网页点「+ 新建助手」**不是复制 Harness 容器**，而是向 PostgreSQL 写入一组关联记录：`agent_personas`（角色卡）→ `agent_tokens`（专用 Token）→ `steward_mounts`（助手挂载）→ `agent_assignments` / `agent_delegation_grants`（分配与 Web 确认的授权）。
2. `AGENTS.md` 只服务编码阶段；助手的人设永远在数据库里，两者互不影响。若未来为自研 Harness 实例落盘配置文件，每个实例必须使用独立 `HERMES_HOME` 目录，绝不共用。
3. 模型偏好（选了哪个模型、私有 Key、温度等）同样在 DB：`steward_mounts.model_provider_id` 指向 `ai_model_providers`，私有覆盖存 `steward_mounts.model_override_json`，不在 `agent.md` / `SOUL.md`。

---

## 2. 多助手绑定飞书：方案 A（多挂载 / 多机器人路由）

### 2.1 之前为什么会报「专用 Token 与当前挂载不匹配」

旧版 `plugins/hermes-drawer-hub/feishu_service.py` 启动时只读一个环境变量 `DRAWER_AGENT_TOKEN`，全局只维护一份 `bot.enc`。服务器上只有这一把 Token 对应 `公司 Hermes 主助手`，切换到新建的 `我的助手` 点绑定必然被 `403` 拦截。

### 2.2 现在的实现（同一个桥接容器，多挂载独立路由）

- 桥接服务按请求头 `X-Mount-ID` 维护多个 `Connector`，每个助手独立加密凭据文件：`/data/hermes/bots/<mount_id>.enc`；旧的单文件 `/data/hermes/bot.enc` 启动时自动迁移到 `bots/<mount_id>.enc`。
- 每个挂载的请求头 `X-Token-Hash` 必须与该挂载已保存凭据里的 `token_hash` 一致；不匹配返回 `403`。一个助手的 Token 无法操作另一个助手的机器人。
- 每个助手可各自绑定一个飞书机器人应用（AppID + AppSecret / 扫码），互不影响；同一个飞书**个人账号**可以同时私聊多个助手。
- 同一个飞书机器人应用（AppID）同一租户内只允许绑定一个助手（`uq_agent_channel_app` 约束，避免同一应用被两条长连接抢占）。
- 「1 个机器人后面挂多个助手按指令切换角色」属于后续可选扩展，当前按「1 助手 = 1 飞书机器人 = 1 把独立 Token」落地。

### 2.3 每个挂载的运行时 Token 怎么获取

飞书机器人收到群 @ 消息时，需要用「该助手自己的 Token」调用 MCP：

1. `feishu_service.py` 通过内部接口 `GET /api/v1/agents/hub/internal/runtime-token/{mount_id}` 获取明文 Token，请求头携带 `X-FEISHU-SERVICE-KEY: <HERMES_FEISHU_KEY>`；接口只在服务间 Docker 网络可达，响应带 `Cache-Control: no-store`，不写日志、不回显到任何列表接口。
2. API 从 `agent_tokens.token_secret_encrypted` 解密校验 `token_hash` 后返回；Token 已停用 / 过期 / 助手已停用均拒绝。
3. 历史数据中只有 hash 的旧版令牌，由桥接服务启动时通过 `POST /api/v1/agents/hub/internal/legacy-token` 用环境变量 `DRAWER_AGENT_TOKEN` 自动回填为加密密文；该过程仅存在于服务端，前端不展示旧 Token / 迁移类提示，测试环境直接清理旧助手数据。
4. 新增助手（`POST /agents/hub/wizard`）与新建外部 Token（`POST /agents/tokens`）时同时写入 `token_secret_encrypted`；`GET /agents/hub` 仍返回 `runtime_token_ready` 供内部诊断使用。

---

## 3. 权限口径（以最新需求为准）

- **员工与公司/管理员都可以新建多个助手**（不做「仅管理员可建」限制）；是否允许员工自建由租户字段 `allow_employee_create_agent` 控制，`super_admin` 不受限。
- **员工**新建的助手只能是 `user_personal_hosted` / `user_personal_byo`；`org_group`（公司级/群级）**仅 `super_admin` 可创建**，`create_agent_wizard` 后端硬校验。
- 新建时 `_validate_drawer_ids` 按创建者**当前真实抽屉权限**校验默认抽屉与授权抽屉；普通员工不能把看不到的抽屉（公司机密或别人的私有抽屉）挂进自己的助手。
- 运行时 `resolve_steward_context`（`backend/app/services/steward_service.py`）每次调用重新计算：Token 属主实时权限 ∩ Web 确认的 `agent_delegation_grants` ∩ 挂载 `allowed_scopes_json` ∩ 通道绑定允许的抽屉；群聊还会排除个人私有抽屉与非公开协同抽屉。权限 Fail-Closed，不靠前端隐藏。
- 管理员（`super_admin`）/助手拥有者可配置模型、通道、绑定飞书、删除助手；员工只能管理自己的助手；外部 Hermes / Muse 走 `/api/v1/mcp` + 自己的 `dh_ag_...` Token（「外部接入 / 克隆 (MCP)」页已展示 `agent_type` 与「最近调用：last_used_at」）。
- 管理员绑定公司级助手的飞书时允许 `super_admin` 跨 Token 属主操作（仍校验 `hermes_feishu_key` 与挂载存在）。

---

## 4. 删除助手（软删除，保留审计与血缘）

接口：`DELETE /api/v1/agents/hub/{mount_id}`（拥有者或 `super_admin`，其他账号 403；已删除 404）。

执行内容（同一事务 + `agent_hub.agent_delete` 审计）：

1. 若已被 `channel_bindings.primary_broadcaster_mount_id` 或 `responder_mount_ids_json` 引用，返回 `409`，提示先在「通道与日志」解除绑定。
2. 尽力调用飞书桥接 `/manage` 的 `unlink` 停掉长连接并删除该挂载的 `bots/<mount_id>.enc`；随后删除 DB `agent_channel_accounts` 行释放通道配额。
3. `agent_tokens`：`is_active=False`，清空 `token_secret_encrypted`（Token 立即失效）。
4. `agent_delegation_grants`：`is_enabled=False`、`revoked_at=now`（保留行，不删审计轨迹）。
5. `agent_assignments` 删除；个人专属 `agent_personas` 在没有其他未删除挂载使用时置 `disabled` + `deleted_at`（组织共享角色不删）。
6. `steward_mounts`：`status='disabled'`、`deleted_at=now`，Hub 列表与所有挂载查询（`agents_hub.py` / `stewards.py`）均过滤 `deleted_at IS NULL`；租户 Agent 配额按未删除数量计算，删除后可重新创建。
7. **不删除**：`audit_logs`（Append-Only）、`origin_records`（文件血缘）、`web_chat_sessions`（站内对话历史）。

前端：`AgentHubPanel.tsx` 底部新增「危险操作 · 删除助手」卡片与二次确认弹窗（需拥有者/管理员）。

---

## 5. 文件 / 目录共用与独立对照

| 路径 / 对象 | 共用还是独立 | 说明 |
| :--- | :--- | :--- |
| `plugins/hermes-drawer-hub/` 代码、Docker 镜像 | 共用 | 所有挂载共用同一个桥接服务镜像 |
| `c-p-hermes-feishu-1` 进程 | 共用（进程内多路由） | 一个进程内按 `mount_id` 管理多个独立机器人连接；每个机器人一个 WebSocket |
| `/data/hermes/bots/<mount_id>.enc` | **按助手独立** | Fernet 加密（`HERMES_FEISHU_KEY` 派生），只存该助手的飞书 App 凭据与 `token_hash`，不存 Agent Token 明文 |
| `/data/hermes/bot.enc` | 旧版遗留 | 启动时自动迁移到 `bots/<mount_id>.enc`，无则忽略 |
| `HERMES_HOME`（外部 Hermes 实例） | **按实例独立** | 记忆/会话文件不共用；自研 `services/harness-agent/` 同理 |
| `agent_personas` / `steward_mounts` / `agent_tokens` / `agent_delegation_grants` | PostgreSQL 独立行 | 按 `tenant_id` + `mount_id` 隔离，不落本地 `.md` |
| `AGENTS.md` | 仓库共用 | 仅编码规范；不进 `HERMES_HOME`、不当角色卡 |
| 角色卡 / 人设 / 模型偏好 | DB 字段 | `agent_personas` + `steward_mounts.model_*`；无独立角色 `.md` 文件 |

---

## 6. 迁移与部署

- 新增 Alembic 迁移 `0009_agent_delete_feishu_multimount`：`agent_tokens.token_secret_encrypted`、`steward_mounts.deleted_at`。
- 需重建并重启 `c-p-api-1`、`c-p-worker-1`、`c-p-hermes-feishu-1`、`c-p-web-1`；升级前在 `c-p-api-1` 内执行 `alembic upgrade head`。
- 环境变量 `HERMES_FEISHU_KEY` 仍必需（≥32 字符）；`DRAWER_AGENT_TOKEN` 仅保留作为历史环境变量的一次性回填种子，多挂载运行不再依赖单一 Token。