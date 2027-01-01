# 26 · 认证门禁简化讨论与最终执行方案（2027-01-01）

> **状态**：**已按阶段 A → F 全部落地（2027-01-01），并完成全档回归与文档同步；待另一方 AI 做代码复核与验收**。
> **适用仓库**：`E:\Amireux\Music\c-p`（分支 `v2-release`）。
> **权威依据**：[`docs/whitepaper/04-security-and-privacy.md`](../whitepaper/04-security-and-privacy.md)（未经用户确认不得修改）、[`AGENTS.md`](../../AGENTS.md) §3 红线、[`docs/development/03-permissions-governance-delegation.md`](./03-permissions-governance-delegation.md)、[`docs/development/25-feature-locks.md`](./25-feature-locks.md)。

> **实施口径（2027-01-01）**：§3 是改造前的现状快照；3 处纠偏已核对确认并落地，阶段 D 按用户拍板的「方案 A · 严格不可变」执行；实际迁移 revision、schema 名称、依赖命名与验证结果见文末 **§7 · 落地结果与偏差校准**。

> **本文档修订说明（相比初稿）**：已清理前两轮已作废的猜想与重复讨论，只保留**经代码实证核对的结论**、**3 处关键纠偏与漏项补齐**，以及按阶段落地的 **《第 6 节 · 最终执行方案》**；2027-01-01 落地后已在文末追加 §7 记录实际改动与偏差。

---

## 1. 我们的目的与开发铁律

**一句话：不是取消安全，而是把“到处设卡、每卡一套凭证”收口为“一道登录大门 + 一套内部服务凭证 + 两类清晰机器 Token + 一次聚合权限解析”。**

1. **只砍多余门槛，不碰安全底线**：第一道门（认证）做好之后，门内管的是“你能动什么”（SQL 层授权 + 隐私闸门），不是反复问“你是谁”，也不是把真人网页操作当成外部机器人来拦。
2. **禁止打补丁（开发状态硬要求）**：不加白名单、不加特判、不留新旧双轨兼容。每个简化动作必须同步删掉对应的路由、配置、数据库表/列（通过 Alembic 迁移）、前端入口、测试与过期文档，一次性改干净。
3. **不动白皮书**：经逐条对照 [`docs/whitepaper/04-security-and-privacy.md`](../whitepaper/04-security-and-privacy.md)，本次全部改造**无需修改白皮书任何条款**。

---

## 2. 真正的底线 vs 可重写手段

初稿把“安全底线”和“实现手段”混在一起。拆开后，**真正不可砍的底线只有 3 条**：

| # | 不可砍的底线 | 对应红线 / 说明 |
| --- | --- | --- |
| 1 | **认证 + SQL 层空间 ACL + 离职/停用毫秒级失效** | 所有请求都要验会话/令牌；空间/子分类 ACL 绑定在 SQL 层；**禁止用 TTL 缓存妥协即时失效**。 |
| 2 | **隐私模式出口闸门（`disabled` / `local_only`）** | 判断权永远在 Kernel，返回正文前把关；`collab` / `space_chat` 的 `is_service_call` 语义与 `/internal/harness/model-config` 保护必须保留。 |
| 3 | **外部/无人值守机器入口的越权边界** | 拿 Agent Token（`dh_ag_`）调 API / MCP / 飞书通道时，严格执行三重校验（用户实时权能 + Web 显式确认且未吊销的 `AgentDelegationGrant` + 高危写保护）与 `require_web_session` 防护；站外飞书卡片保留签名 URL。 |

**不属于底线、可以合并/重构/删除的实现手段**：备而不用且默认 503 的 OAuth 双轨、让真人网页聊天也去查 `AgentDelegationGrant`、按 `endpoint.__name__` 维护的白名单补丁、多套同义内部服务密钥与请求头、下游服务每个接口往返鉴权 3 次、各处复制的鉴权 helper、前端散落裸读 `localStorage`。

---

## 3. 现状认证全景（已核对代码）

| 门 | 当前谁在验 / 怎么验 | 凭证 / 关键字段 | 代码位置 |
| --- | --- | --- | --- |
| 网页登录 | Kernel `get_current_principal` | JWT（7 天），前端存 `localStorage["dh_jwt"]`，带 `Authorization: Bearer` | `kernel/app/api/routes/auth.py`、`kernel/app/api/deps.py:158-193`、`web-console/src/app/page.tsx:137,217`、`web-console/src/lib/api.ts:30` |
| 外部 Agent / MCP | Kernel `get_current_principal` | `dh_ag_` Agent Token（无 `token_kind` 列，靠 `outerjoin StewardMount` 临时猜是不是挂载令牌） | `kernel/app/api/deps.py:48-157`、`kernel/app/models/wiki_and_ai.py:81-97`、`kernel/app/api/routes/mcp.py:312` |
| 飞书身份绑定（双轨） | ① 6 位配对码 ② 飞书 OAuth | ① Redis 5 分钟一次性码；② `FEISHU_OAUTH_*` + `ExternalIdentityAuthSession`（默认空，报 503） | ① `kernel/app/api/routes/agents_hub.py:667-736`；② `kernel/app/api/routes/identity.py:76-190` |
| Web 聊天里的挂载助手 | Kernel `chat.py` | 已是 `require_web_session`，却额外借 `service_agent_token_id` 查 `AgentDelegationGrant(file:read)` | `kernel/app/api/routes/chat.py:127-140, 234-251` |
| 挂载运行时接口 | Kernel `get_mount_principal` / `runtime_principal` / 白名单 | `RESTRICTED_MOUNT_ENDPOINTS`（按 `endpoint.__name__` 写死 7 个接口）+ `deps.py` 与 `steward_service.py` 重复查挂载 | `kernel/app/api/deps.py:20-28, 99-146, 217-244`、`channel_runtime.py:57`、`steward_service.py:203-260` |
| 服务间内部调用（多套并行） | ① `X-Service-Token`（`INTERNAL_SERVICE_TOKEN`）<br>② `X-Feishu-Service-Key` / `Authorization: Bearer <hermes_key>`（`HERMES_AGENT_KEY` / `HERMES_FEISHU_KEY` / `HERMES_RUNTIME_KEY`）<br>③ 另有 `X-Mount-ID` + `X-Token-Hash` | 两套服务头、4 个 env 名、多处手写校验，且 `main.py:61` CORS 错误放行了 `X-Service-Token` | `internal_harness.py:38`、`internal_biz.py:32`、`biz_registry.py:110`、`collab_service.py:109`、`agents_hub.py:593,756,1113`、`stewards.py:365`、`assistant_jobs.py:131-197`、`push_throttle_service.py:132-145`、`system.py:147`、`integrations/hermes-drawer-hub/feishu_service.py:398,616-675`、`scripts/hermes-service/service.py:26-82`、`kernel/app/main.py:61` |
| 下游服务鉴权 | Harness `get_caller`；`massage_store` `get_current_principal` | 每次请求调 `/auth/me`，业务服务再调 `/internal/biz/authorize`、`/internal/biz/accessible-drawers`（最多 3 次往返）；`massage_store` 的 `auth_mode` 恒为 `'web_session'` 且全仓只写不读 | `harness/app/dependencies.py:27-35`、`business-services/massage_store/api/deps.py:18-46`、`principal.py:23`、`kernel_client.py:42-60`、`router.py` |
| 站外 / 媒体签名链接 | Kernel `signed_link_service.py` | HMAC 签名 URL（`uid` + `exp` + `sig`） | `assets.py:314-347`、`stewards.py`、`approval_reply_service.py`、`relay_service.py`、`assistant_jobs.py` |
| `auth_mode` 字符串 | 无统一枚举 | `'web_session'` / `'agent_api'` / `'agent_mcp'` / `'signed_link'` 散落多处 | `deps.py`、`audit_service.py`、`assets.py`、`search.py` 等 |

> **关键拓扑事实**：[`compose.yaml`](../../compose.yaml) 中 `api`（8100）、`harness`（8200）、`massage-store`（8300）均映射了端口（默认绑定 `127.0.0.1`），在明确完成纯内网隔离前，保护 `/internal/harness/model-config`（会返回解密后的模型 API Key）和 `/internal/biz/*` 的内部服务凭证**必须保留 1 套**，且继续与用户 Bearer Token 组合校验。

---

## 4. 八项议题最终结论总表（已对齐）

| 议题 | 最终决定 | 核心理由 / 关键纠偏 | 动白皮书 |
| --- | --- | --- | --- |
| **4.8 重复 helper 与双查** | **改（阶段 A）** | 统一 `require_internal_service`、`require_super_admin_web` / `require_super_admin`、合并 `deps.py` 解析与 `steward_service.py` 重复查挂载。**纠偏**：`biz_registry.py:36` 原本同时要求 `web_session` + `super_admin`，不能错换成只查角色的 `deps.py:257`。 | 不动 |
| **4.1 飞书绑定双轨** | **删 OAuth，留 6 位配对码（阶段 B）** | OAuth 默认 503，且与配对码同写 `ExternalIdentityLink(platform='feishu_dm')`；`ExternalIdentityAuthSession` 仅 `identity.py` 使用。**补齐漏项**：同步删 `system.py` 的 `feishu_oauth_enabled`、前端类型、测试与 `.env.example`。 | 不动 |
| **4.2 Web 聊天查委托授权** | **直接砍（阶段 C）** | 白皮书 04 §4.1 第 2 条只管 **Agent Token（MCP / API）**，不管 Web 真人 JWT 会话。保留归属/分配、SQL ACL、`allowed_scopes`、隐私闸门和“组织共享助手禁读个人盘”；同步重写 `test_web_chat.py:783-839` 并校正 `docs/development/03` 第 122 行。 | 不动 |
| **4.3 Agent Token 混用 + 函数名白名单** | **结构重构（阶段 D）** | **已采纳纠正**：挂载令牌本身也调 `/api/v1/mcp`，且 `agent_type` 已有语义（hermes/muse/custom）。新增不可变列 `AgentToken.token_kind`（`user_agent` / `mount_runtime`），**补齐第 3 个创建点 `skill_library.py:243`**，彻底删 `RESTRICTED_MOUNT_ENDPOINTS`，改为显式依赖声明（默认拒绝 `mount_runtime`，防止挂载解绑后意外提权）。 | 不动 |
| **4.4 多套内部服务凭证** | **服务凭证收成 1 套（阶段 E）** | 统一为 `INTERNAL_SERVICE_TOKEN` + `X-Service-Token`（统一用 `secrets.compare_digest`）；保留 `collab`/`space_chat` 的 `is_service_call` 语义；删 `HERMES_AGENT_KEY`、`HERMES_FEISHU_KEY`、`HERMES_RUNTIME_KEY`、`X-Feishu-Service-Key`、CORS 里的 `X-Service-Token`。**重要纠偏见第 5 节**：保留 `HERMES_RUNTIME_URL` 与防串台指纹 `X-Token-Hash` / `X-Mount-ID`。 | 不动 |
| **4.5 反复鉴权 + 4.6 身份投影与 `auth_mode`** | **聚合接口 + 枚举 + 删死字段（阶段 F）** | 不做缓存（保毫秒级撤权）、不造新透传 Token。新增 `POST /api/v1/internal/biz/context` 一次返回用户 + `permissions` + `accessible_drawer_ids` + `grant_id`（3 次变 1 次）；删除 `massage_store` 只写不读的 `auth_mode`；Kernel `auth_mode` 收为统一枚举。 | 不动 |
| **4.7 网页改 HttpOnly Cookie** | **不做 Cookie 化，只收口前端 token 读取（阶段 F）** | 站外签名 URL 删不干净，Cookie 化反倒新增 CSRF、跨端口与 Next 代理门槛。只删掉前端组件散落的 `localStorage.getItem("dh_jwt")`，统一走 `api.ts`。 | 不动 |
| **另列：AI 授权台粗细** | **不改底层，另开体验优化** | 底层细粒度 `scope` 绑着 MCP 工具权限、审计与测试；不动白皮书，后续独立排期在前端加“常用只读 / 常规协作 / 高危管理”三档预设包，新建助手一步勾选常用只读。 | 不动 |

---

## 5. 3 处实证纠偏（复核确认并已按此落地）

在上一轮双方对齐基础上，落盘前又逐行查了源码，发现 **3 处需要明示给另一方 AI 复核确认的点**；本轮已复核确认无真实冲突、无漏项，全部按下列结论执行：

1. **`X-Token-Hash` 与 `HERMES_RUNTIME_URL` 不能在本轮盲删（重要纠偏）**
   - 核查 `integrations/hermes-drawer-hub/feishu_service.py`（400–415、440–464、534–583、645–667 行）、`weixin_service.py`（191–228、468 行）及 `scripts/hermes-service/service.py`（35–48、70–82 行）后发现：`token_hash` **并非第二套服务认证密钥**，而是写入 `{mount_id}.enc` 磁盘加密档案的**防串台/防旧令牌接管指纹**——用于保证“多挂载共用一个 `hermes-agent` 容器时不会错位控制他人机器人，挂载换 Token 后旧档案也不会被静默复用”。
   - 同时 `HERMES_RUNTIME_URL` 仍用于 Ubuntu `apparmor_restrict_unprivileged_userns=1` 宿主上把沙盒执行与通道容器分离（见 `09-handover.md:33` 和 `scripts/hermes-service/README.md`）。
   - **因此本方案调整为**：① 服务间**认证密钥与认证头**100% 统一为 `INTERNAL_SERVICE_TOKEN` + `X-Service-Token`（删掉 `HERMES_AGENT_KEY`、`HERMES_FEISHU_KEY`、`HERMES_RUNTIME_KEY`、`X-Feishu-Service-Key`/`X-FEISHU-SERVICE-KEY` 以及混用的 `Authorization: Bearer <service_key>`）；② **保留 `HERMES_RUNTIME_URL`**（纯路由地址）；③ **保留 `X-Mount-ID` 与 `X-Token-Hash`**（明确注释为“防串台绑定指纹”，不属于第二套服务密钥）。*(如未来要彻底取消磁盘 `token_hash` 校验，另开专案连同 `feishu_service.py` / `weixin_service.py` 磁盘档案格式一起迁移。)*

2. **`_require_super_admin` 存在两种不同严格度，不能一刀切**
   - `kernel/app/api/routes/biz_registry.py:36` 依赖的是 `require_web_session`（**强制网页会话 + 总监管**，用于 `:59`、`:74`）。
   - `kernel/app/api/deps.py:257` 的 `require_super_admin` 依赖的是 `get_current_principal`（不拦 Agent Token）。
   - `agents_hub.py:146` 与 `stewards.py:33` 是函数内调用（对应路由本身已注入 `Web = Depends(require_web_session)`）。
   - **因此本方案明确**：统一为 `deps.py` 中的 `require_super_admin_web`（基于 `require_web_session`，供 `biz_registry` / `agents_hub` / `stewards` 复用，不弱化网页会话要求）与保留 `require_super_admin`（若仍有允许 Agent Token 的管理端调用再复用，否则直接删掉重复版本）。

3. **阶段 F 的聚合接口替代范围 & 兼容边界**
   - 经全仓检索，`/api/v1/internal/biz/authorize` 与 `/api/v1/internal/biz/accessible-drawers` 目前**仅**被 `business-services/massage_store/api/kernel_client.py:56,59` 调用。
   - **因此按“禁止留双轨”铁律**：新增 `POST /api/v1/internal/biz/context` 并将 `massage_store` 切换过去后，**同阶段直接删除** `/internal/biz/authorize` 与 `/internal/biz/accessible-drawers`（保留 `/auth/me` 给 Web 前端启动和 Harness `get_caller` 用，或视 Harness 实际需要决定是否也走 `/internal/harness/context`）。
   - 复核确认：Harness 保持只调 1 次 `/auth/me`，不额外造接口（其路由大多只做 1 次 `/auth/me` 鉴权，没有 3 次往返）；`/auth/me` 继续保留给 Web 前端启动和 Harness `get_caller` 使用。

---

## 6. 最终执行方案（拍板后按阶段顺序落地）

### 6.0 执行纪律（贯穿全部阶段）

- **一次只做一个阶段**：每阶段完成 → 跑相关测试 + `scripts/verify-all.ps1`（或明确阶段回归范围，最后阶段必须全档 `exit 0`）→ 单独提交；绝不把多个阶段混成一个大改。
- **禁止打补丁 / 禁止双轨**：删旧路不留 fallback、不留兼容 alias env、不留死代码和旧测试。
- **Alembic 单线递进**：当前 Kernel HEAD 迁移为 [`20270103_collab_task_canvas_pos.py`](../../kernel/alembic/versions/20270103_collab_task_canvas_pos.py)（阶段 B 和阶段 D 各新增 1 个迁移，顺序串联，须含可执行的 `upgrade`/`downgrade` 或明确不可逆说明）。
- **数据库安全红线**：所有真库测试只允许连接库名以 `_test` 或 `-test` 结尾的专用测试库与独立测试 Redis。
- **总门禁基线**：参见 [`25-feature-locks.md`](./25-feature-locks.md)，收尾必跑 `scripts/verify-all.ps1` 并达到 `FAIL=0 SKIP=0 exit 0`（严禁靠删断言或放宽 `SKIP` 变绿）。

---

### 阶段 A · 低风险底座鉴权 helper 收口（对应 4.8）

- **目标**：消除重复鉴权 helper 与同请求双查，为后续阶段提供唯一入口。
- **改动清单**：
  - `kernel/app/api/deps.py`：
    - 新增 `require_internal_service`（统一从 `Header(default='', alias='X-Service-Token')` 读取，使用 `secrets.compare_digest` 校验 `get_settings().internal_service_token`，空配置一律 401）；
    - 新增 `require_super_admin_web`（基于 `require_web_session` + `global_role == 'super_admin'`）；
    - 将 `get_current_principal` / `get_stream_principal` / `get_mount_principal` 收拢为一个共用凭证提取与解析流程（保留 SSE 与运行时路由禁止 URL `?token=` 的检查）；
    - 将挂载校验解析出的 `mount` 挂在 `request.state`（或 `AuthPrincipal` 可选上下文）供本请求内下游直接复用，避免同一请求再次重复查 `StewardMount` + `AgentAssignment`。
  - `kernel/app/api/routes/internal_harness.py:38`、`internal_biz.py:32`、`biz_registry.py:110`：删除各自手写的 `_require_service_token` / 内联比较，统一改为 `Depends(require_internal_service)`。
  - `kernel/app/api/routes/biz_registry.py:36,59,74`、`agents_hub.py:146,946,964`、`stewards.py:33,199-385`：删除三份 `_require_super_admin`，统一改为复用 `deps.py` 的 `require_super_admin_web`（注意：`biz_registry` 仍严格保持 `web_session` + `super_admin`）。
  - `kernel/app/services/collab_service.py:109-115`：保留 `verify_optional_service_token` 的“可选识别内部调用”语义（`collab.py` / `space_chat.py` 依赖它判断是否走 AI 隐私闸门与能否发 `system_event`），改为复用 `deps.py` 中的同一套常量时间比较函数，不出现第二套比较逻辑。
  - `kernel/app/services/steward_service.py:203-260`：复用已解析挂载状态，去掉重复的 `AgentAssignment` / `StewardMount` 预查（**保留**实时 `status` / `deleted_at` / `expires_at` / `ChannelBinding` 校验，确保瞬时失效）。
- **验收**：
  - 全仓检索确认 `def _require_super_admin`、`def _require_service_token` 为 0 处；
  - `kernel` 的 `ruff check` + 边界测试 + `test_biz_registry*` / `test_agents_hub.py` / `test_steward_routes.py` / `test_collab_security_e2e.py` 全过。

---

### 阶段 B · 删除飞书 OAuth 双轨，只留 6 位配对码（对应 4.1）

- **目标**：飞书私聊身份绑定只保留 6 位配对码一条路径；保留已绑定列表查看与解绑。
- **改动与删除清单**：
  - **后端代码**：
    - `kernel/app/api/routes/identity.py`：保留 `GET /links/me` 与 `DELETE /links/{link_id}`；删除 `OAuthComplete`、`configured()`、`state_hash()`、`exchange_identity()`、`POST /feishu/oauth/start`、`POST /feishu/oauth/complete` 及 `ExternalIdentityAuthSession` 引用；
    - `kernel/app/models/steward.py:288` 与 `kernel/app/models/__init__.py`：删除 `ExternalIdentityAuthSession` 模型及导出；
    - `kernel/app/core/config.py:31-36`：删除 `feishu_oauth_app_id`、`feishu_oauth_app_secret`、`feishu_oauth_redirect_uri`、`feishu_oauth_authorize_url`、`feishu_oauth_api_base`、`identity_oauth_ttl_seconds`；
    - `kernel/app/api/routes/system.py:85,97,145`：删除 `feishu_oauth_enabled` 字段与 `_feishu_oauth_enabled()`；
    - **Alembic 迁移**：新增 `kernel/alembic/versions/20270104_drop_identity_oauth_sessions.py`（`revision = '20270104_drop_oauth_sessions'`，因为既有 `alembic_version.version_num` 为 `varchar(32)`，文件名保留长描述名而 revision id 用 28 字符；`down_revision = '20270103_collab_task_canvas_pos'`），`DROP TABLE IF EXISTS external_identity_auth_sessions`（`downgrade` 重建表结构与索引/外键约束）。
  - **部署与配置**：
    - `compose.yaml`（原 `FEISHU_OAUTH_*` / `IDENTITY_OAUTH_TTL_SECONDS` 行）；
    - `.env.example:62-66`。
  - **前端**：
    - 删除 `web-console/src/app/identity/feishu/callback/page.tsx`（整个回调路由目录）；
    - 精简 `web-console/src/components/IdentityLinkCard.tsx` 与 `identityLinkLogic.ts`：删除 `oauthEnabled` 探测、`startFeishuConnect`、`completeFeishuCallback`、“一键连接我的飞书”按钮及 OAuth 提示；改为直接引导“到「我的助手 → 飞书机器人」生成 6 位配对码”，保留已绑定列表与解绑；
    - `web-console/src/lib/api.ts:8,197-198` 与 `web-console/src/lib/types.ts:200-201,208`：删除 `FeishuOAuthStart`、`FeishuOAuthComplete`、`startFeishuIdentityLink`、`completeFeishuIdentityLink` 及 `feishu_oauth_enabled`。
  - **测试**：
    - `kernel/tests/test_channel_runtime.py`：删掉 OAuth start/complete 与 `ExternalIdentityAuthSession` 用例，保留 `/links/me`、`DELETE /links/{id}`；补充断言 `/feishu/oauth/start` 与 `/feishu/oauth/complete` 返回 404；
    - `kernel/tests/test_system_and_presets.py:35-110`：移除 `feishu_oauth_enabled` 断言及对应 monkeypatch；
    - `web-console/src/components/__tests__/Phase2Frontend.test.mjs`：移除 OAuth/callback/startFeishuIdentityLink/completeFeishuIdentityLink/`feishu_oauth_enabled` 测试，补配对码引导与列表/解绑断言。
- **验收**：
  - 全仓检索 `ExternalIdentityAuthSession`、`external_identity_auth_sessions`、`FEISHU_OAUTH_`、`feishu_oauth_enabled`、`feishu/oauth` 为 0 处（本文档除外）；
  - Alembic 正向迁移在 `_test` 库通过；飞书配对码绑定、解绑、`GET /links/me` 全过；前端 `tsc` / 单测 / `build` / `verify:build` 全过。

---

### 阶段 C · 砍掉 Web 聊天多余的 `AgentDelegationGrant` 门禁（对应 4.2）

- **目标**：真人登录 Web 控制台与自己/已分配的助手对话时，不再借 `service_agent_token_id` 查 `AgentDelegationGrant(file:read)`。
- **改动清单**：
  - `kernel/app/api/routes/chat.py:127-140, 234-251`：
    - 删除 `_require_mount_read_grant` 及调用；
    - **保留全部真安全校验**：`_load_chat_mount`（归属/分配 + `status == 'active'` + persona 匹配）、`allowed_scopes_json` 含 `'file:read'`（助手本身能力声明）、`compute_user_acl_filters`（用户实时 SQL ACL）、`mount_scope == 'org_group'` 时禁读 `personal` 空间、以及 `answer_once` 内的 `ai_privacy_mode` 数据出口闸门；
    - 审计 `web_chat.turn` 保留 `actor_user_id`、`auth_mode='web_session'`、`mount_id`、`drawer_ids`（不再伪挂 `agent_token_id` / `delegation_grant_id`）。
  - `kernel/tests/test_web_chat.py:783-839`：重写原“未确认/已吊销 grant → 403”测试，改为验证：
    - 真人 Web 会话在**无** `AgentDelegationGrant` 情况下可正常与已分配助手聊天（200）；
    - 未分配助手 / 助手已停用 / 助手 `allowed_scopes` 不含 `file:read` / 无抽屉 ACL / 组织共享助手绑定个人盘 → 仍然 403；
    - 含 `disabled` / `local_only` 空间时仍按隐私闸门拦/降级；
    - 同步确认外部 Agent Token 调 MCP / API 时仍严格执行 `AgentDelegationGrant` 三重校验。
  - **文档同步**：校正 [`docs/development/03-permissions-governance-delegation.md`](./03-permissions-governance-delegation.md) 第 122 行“站内快问只用本人名下有效 Token 的单一 `kb:search` 已确认委托”这句与实现不符的旧描述。
- **验收**：
  - 全仓检索 `_require_mount_read_grant` 为 0 处；
  - `kernel/tests/test_web_chat.py` 全过；MCP 委托隔离测试继续全过。

---

### 阶段 D · `AgentToken.token_kind` 显式分类 + 删函数名白名单（对应 4.3）

- **目标**：消灭 `RESTRICTED_MOUNT_ENDPOINTS` 函数名白名单，同时堵掉“挂载解绑/软删后原挂载令牌因 `outerjoin StewardMount` 查空而意外升级为普通 `user_agent` 令牌”的隐蔽漏洞。
- **改动清单**：
  - **模型与迁移**：
    - `kernel/app/models/wiki_and_ai.py:81-97`：给 `AgentToken` 新增不可变非空列 `token_kind: Mapped[str] = mapped_column(String(32), nullable=False, default='user_agent', server_default='user_agent')`，取值严格限定为 **`'user_agent'`** 或 **`'mount_runtime'`**（加 DB `CHECK` 约束；与已有的运行时类型列 `agent_type` 互不混用）。
    - 新增 Alembic 迁移 `kernel/alembic/versions/20270105_agent_token_kind.py`（`revision = '20270105_agent_token_kind'`，`down_revision = '20270104_drop_oauth_sessions'`）：加列 + `CHECK (token_kind IN ('user_agent', 'mount_runtime'))` + 存量回填（凡出现在 `steward_mounts.service_agent_token_id` 中的 token 回填为 `'mount_runtime'`，其余为 `'user_agent'`）。
  - **全部 3 处 `AgentToken(...)` 创建点显式赋值**：
    - `kernel/app/api/routes/agents.py` → 默认 `token_kind='user_agent'`；`AgentTokenCreate` 增加可选 `token_kind: Literal['user_agent', 'mount_runtime'] = 'user_agent'`，**仅 `super_admin` 可签发 `'mount_runtime'`（否则 403）**；`AgentTokenCreatedOut`（实际响应模型名，原稿称 `AgentTokenOut`）返回 `token_kind`；
    - `kernel/app/api/routes/agents_hub.py:837` → `token_kind='mount_runtime'`
    - `kernel/app/api/routes/skill_library.py:243` → `token_kind='mount_runtime'`
  - **方案 A · 严格不可变（2027-01-01 用户拍板，不选首次绑定定型、不废 `POST /stewards/mounts`）**：
    - `token_kind` 是安全凭证类型，创建后不可变；`POST /api/v1/stewards/mounts` 在 `_validate_own_token` 等绑定校验中严格要求 `token.token_kind == 'mount_runtime'`（否则 400/403）且未被任何活动挂载占用（冲突 409），**绝不静默改写 `token_kind`**；`PUT /stewards/mounts/{id}` 原本就禁止更换 Token，天然闭环；
    - 前端：`web-console/src/lib/api.ts` 与 `types.ts` 补 `token_kind`；`AgentsConsole.tsx` 仅对 `super_admin` 展示「凭证类型：普通外部 Agent / 组织群挂载专用」（默认普通）；`stewardCenterLogic.ts` 的 `selectUsableTokens` 只展示 `token_kind === 'mount_runtime'` 的令牌，避免误选；
    - 测试夹具：所有需要绑定/模拟挂载的夹具（API 创建的如 `test_v2_tenant_and_agent_isolation.py`，直接 ORM 插 `StewardMount` 的 `test_steward_routes` / `test_steward_runtime` / `test_steward_security` / `test_steward_tools` / `test_web_chat` / `test_persona_lifecycle` / `test_channel_runtime` 等）统一显式设置 `token_kind='mount_runtime'`；补两条行为测试：① 非超管请求签发 `mount_runtime` → 403；② `POST /stewards/mounts` 传 `user_agent` 令牌 → 400/403 且数据库里的 `token_kind` 不变。
  - **删除白名单，改用显式依赖（Fail-Closed）**：
    - `kernel/app/api/deps.py`：彻底删除 `RESTRICTED_MOUNT_ENDPOINTS` 集合与 `endpoint = request.scope['endpoint'].__name__` 判定；
    - `get_current_principal` **默认拒绝** `token_kind == 'mount_runtime'`（返回 403 并记 `steward.restricted_route` 审计）；
    - 新增明确的 **`get_mcp_or_agent_principal`**（或 `get_principal(allow_mount_runtime=True)` 工厂）与统一 **`get_mount_principal`**，只挂在原本合法的 **7 个入口**上：
      1. `mcp.py:312` `mcp_streamable_http_endpoint`（同时允许 `user_agent`、`mount_runtime` 与按原规则允许的调用）
      2. `notifications.py:190` `stream_user_events`（沿用禁止 URL `?token=`，允许 `web_session` / `user_agent` / `mount_runtime`）
      3. `stewards.py:266` `list_authorized_personas`（允许 `mount_runtime`）
      4. `stewards.py:464` `enqueue_hermes_turn`（仅 `mount_runtime`）
      5. `stewards.py:470` `stewards_runtime_chat`（仅 `mount_runtime`）
      6. `channel_runtime.py:145` `claim_delivery`（仅 `mount_runtime` + `enable_channel_runtime`）
      7. `channel_runtime.py:176` `report_delivery`（仅 `mount_runtime` + `enable_channel_runtime`）
    - 清理 `channel_runtime.py:57` 中重复的 `runtime_principal` 包装，复用 `deps.py` 统一依赖（仅保留 `enable_channel_runtime` 开关校验）。
  - **审计枚举同步**（可选前置到本阶段或阶段 F 统一做）：保持 `auth_mode` 值为 `web_session` / `agent_api` / `agent_mcp` / `signed_link`。
- **禁止打补丁核查**：新加任何普通路由忘记选依赖时，默认挂 `get_current_principal`，自动拒绝 `mount_runtime`（Fail-Closed）；删掉 `steward_mounts` 记录后，`token_kind='mount_runtime'` 依然是受限令牌，绝不提权。
- **验收**：
  - 全仓检索 `RESTRICTED_MOUNT_ENDPOINTS` 与 `scope['endpoint']` 为 0 处；
  - Alembic 迁移与回填测试通过；补一条单测验证：`mount_runtime` 调普通接口（如 `/drawers`、`/agents/tokens`）被 403，调 7 个允许入口正常；挂载解绑/软删后该 token 依然无法调普通接口；`skill_library` 建出的 token 为 `mount_runtime`、`agents.py` 建出的为 `user_agent`。

---

### 阶段 E · 内部服务凭证统一收成 1 套（对应 4.4）

- **目标**：所有服务间调用（Kernel ↔ Harness ↔ 业务服务 ↔ hermes-agent ↔ 宿主 hermes-service）只认**唯一密钥 `INTERNAL_SERVICE_TOKEN` + 唯一认证头 `X-Service-Token`**；删掉浏览器 CORS 中的 `X-Service-Token`；保留 `HERMES_RUNTIME_URL` 与防串台指纹 `X-Mount-ID` / `X-Token-Hash`。
- **改动与删除清单**：
  - **Kernel**：
    - `kernel/app/main.py:61`：从 CORS `allow_headers` 中删除 `'X-Service-Token'`；
    - `kernel/app/core/config.py`：删除 `hermes_agent_key`、`hermes_feishu_key`、`hermes_runtime_key`、`effective_hermes_key`、`effective_hermes_runtime_key`；**保留** `internal_service_token`、`hermes_agent_url`、`hermes_runtime_url`（及 `effective_hermes_url` / `effective_hermes_runtime_url`）；
    - `kernel/app/api/routes/agents_hub.py:593,644,692,751,756,1107,1113`：删除 `_require_feishu_service`，入站 `/internal/runtime-token/{mount_id}` 与 `/internal/feishu-pair` 统一改为 `Depends(require_internal_service)`；出站调 hermes `/manage`、`/manage/weixin` 统一用 `X-Service-Token: settings.internal_service_token`（保留 `X-Mount-ID` 与 `X-Token-Hash` 防串台指纹，并检查 `len(token) >= 32` 或统一校验策略）；
    - `kernel/app/api/routes/stewards.py:360,365`：出站调 hermes `/manage` 改用 `X-Service-Token`；
    - `kernel/app/services/assistant_jobs.py:131-197`：出站调 `/internal/capabilities`、`/internal/workspace`、`/internal/turn`、`/internal/artifact` 统一改用 `X-Service-Token`（保留 `/internal/turn` 与 `/internal/artifact` 上的 `X-Token-Hash`）；
    - `kernel/app/services/push_throttle_service.py:132,145`：出站调 `/internal/push` 统一改用 `X-Service-Token`；
    - `kernel/app/api/routes/system.py:147`：`feishu_bot_qr_enabled` 改为检查 `len(settings.internal_service_token) >= 32`；
    - 确认 `collab_service.py:109` 与 `space_chat.py:103` 的 `is_service_call` 语义完好保留，且 `/internal/harness/model-config` 仍同时要求 `require_internal_service` + 用户 Bearer Token。
  - **Hermes 桥与宿主运行时**：
    - `integrations/hermes-drawer-hub/feishu_service.py:398,616-675`（及 `turn` 等同款处理函数）：启动改为读取 `INTERNAL_SERVICE_TOKEN`（长度 >= 32），入站/出站服务鉴权头统一改为 `X-Service-Token`（`secrets.compare_digest`），**保留** `X-Mount-ID` 与 `X-Token-Hash` 磁盘档案校验；
    - `scripts/hermes-service/service.py:26,40,75`：入站与回查 Kernel 统一改为 `X-Service-Token`（`INTERNAL_SERVICE_TOKEN`），保留 `X-Token-Hash`；
    - `integrations/hermes-drawer-hub/README.md` 与 `scripts/hermes-service/README.md`：同步环境变量与部署说明。
  - **部署配置**：
    - `compose.yaml`：删除 `api` / `worker` / `hermes-agent` 中 `HERMES_AGENT_KEY`、`HERMES_FEISHU_KEY`、`HERMES_RUNTIME_KEY`，统一为 `INTERNAL_SERVICE_TOKEN`（保留 `HERMES_RUNTIME_URL`）；
    - `.env.example:45-48`：删除 `HERMES_AGENT_KEY`、`HERMES_RUNTIME_KEY`，补齐清晰的 `INTERNAL_SERVICE_TOKEN`（保留 `HERMES_RUNTIME_URL`）。
  - **测试**：
    - `kernel/tests/test_agents_hub.py:1426-1428`、`kernel/tests/test_channel_e2e_unit.py:39-42`、`integrations/hermes-drawer-hub/test_feishu_service.py`（全量改用 `INTERNAL_SERVICE_TOKEN` + `X-Service-Token`）；
    - 补充校验：浏览器 CORS 预检不再允许 `X-Service-Token`；错/缺 `X-Service-Token` 调 `/internal/*` 与 `/agents/hub/internal/*` 均 401；`/internal/harness/model-config` 缺任一凭证（用户 Bearer 或 `X-Service-Token`）均 401。
- **验收**：
  - 全仓检索 `HERMES_AGENT_KEY`、`HERMES_FEISHU_KEY`、`HERMES_RUNTIME_KEY`、`X-Feishu-Service-Key`、`X-FEISHU-SERVICE-KEY`、`effective_hermes_key`、`effective_hermes_runtime_key` 为 0 处（本文档/历史记录除外）；
  - `kernel` + `integrations/hermes-drawer-hub` 单测全过；`compose.yaml` 配置校验通过。

> **关于 `INTERNAL_SERVICE_TOKEN` 最小长度**：`hermes-agent` 与 `agents_hub` 原先强要求长度 ≥ 32，而 `compose.yaml` 默认开发值 `dev-internal-service-token-change-me` 为 36 字符，正好满足 `>= 32`；阶段 E 实施时请顺手在 `config.py` / `require_internal_service` 核对测试夹具值长度，避免因长度检查误拦单测。

---

### 阶段 F · 聚合下游鉴权往返 + `auth_mode` 枚举 + 前端 `dh_jwt` 收口（对应 4.5 + 4.6 + 4.7）

- **目标**：业务服务每次请求从 3 次 Kernel 往返压到 1 次（零缓存、零新透传 Token）；删除死字段；统一 `auth_mode` 枚举；前端收口到唯一 client。
- **改动与删除清单**：
  - **统一 `auth_mode` 枚举**：
    - `kernel/app/core/auth_modes.py` 定义 `AuthMode(str, Enum)`（`WEB_SESSION` / `AGENT_API` / `AGENT_MCP` / `SIGNED_LINK`），替换 `permission_service.py`、`deps.py`、`audit_service.py` 及核心路径上的裸字符串（`web-console` 展示字段继续兼容）。
  - **聚合内部业务上下文接口**：
    - `kernel/app/api/routes/internal_biz.py`：新增 `POST /api/v1/internal/biz/context`，受 `require_internal_service` + `get_current_principal` 保护，一次往返返回：
      `{ user: { id, tenant_id, username, display_name, global_role, status }, permissions: [...], accessible_drawer_ids: [...], grant_id: str | null }`（仅当请求带 `scope_key` 时校验委托并返回 `grant_id`）；
    - `business-services/massage_store/api/kernel_client.py`、`deps.py`、`principal.py`、`service.py`、`router.py`：
      - 切换为单次调 `/internal/biz/context`（由 `service.authorize` / `require_any` 在请求内首次鉴权时加载一次并在 `principal` 上复用，不再先调 `/auth/me`、再调 `/authorize`、再调 `/accessible-drawers`；`deps.get_current_principal` 只解析 Bearer）；
      - **删除** `massage_store/api/principal.py:23` 与 `deps.py:42` 中恒假且全仓无读取的 `auth_mode` 字段与判断；
    - **删旧路**：在 `massage_store` 及其测试切换完毕后，**删除** `kernel/app/api/routes/internal_biz.py` 中已无调用方的 `/authorize` 与 `/accessible-drawers`（保留 `/auth/me` 供 Web 前端与 Harness `get_caller` 使用）。
  - **前端 `dh_jwt` 读取收口（不做 Cookie 化）**：
    - 在 `web-console/src/lib/api.ts` 导出唯一的 `getStoredToken` / `setStoredToken` / `clearStoredToken` 封装 `localStorage["dh_jwt"]`；
    - `web-console/src/app/page.tsx:137,138,217,222`、`web-console/src/components/collab-tasks/CollabTasksWorkspace.tsx:90`、`web-console/src/components/space-chat/SpaceChatWorkspace.tsx:91`、`web-console/src/components/collab-tasks/SpaceStandaloneShell.tsx` 全部改为调用 `api.ts` helper（`callback/page.tsx` 已在阶段 B 删除）；`business-services/massage_store/web/main.tsx` 不再裸读 `dh_jwt`，只读本服务存储 `massage_store_token`（由工作台通过 URL hash 注入）；
    - 更新 `web-console/src/components/__tests__/AuditFixesFrontend.test.mjs` 与 `MenuCleanup.test.mjs` / `V2Frontend.test.mjs` 对应断言；
- **验收**：
  - 全仓检索 `dh_jwt` 仅出现在 `web-console/src/lib/api.ts` 与前端测试中；
  - 全仓检索 `/internal/biz/authorize`、`/internal/biz/accessible-drawers` 为 0 处（本文档除外）；
  - `massage_store` 单测中统计单个业务接口对 Kernel 的 HTTP 请求数 = **1 次**（需要 validate_user/drawer/assets/audit/publish_event 的写操作除外）；
  - `massage_store`、`harness`、`kernel`、`web-console`（含 `tsc` / 单测 / `build` / `verify:build`）全过。

---

### 独立排期项（不混入上述 A–F 阶段）

- **AI 授权台前端 3 档预设包**：底层 `AgentDelegationGrant` 细粒度 `scope` 保持不动（不动白皮书、不动 MCP 契约）；后续独立在前端授权台与新建助手引导中增加 **「常用只读」/「常规协作」/「高危管理」** 一键勾选预设包，解决日常配置繁琐感。

---

### 总收口验收与文档同步（阶段 F 完成后必做）

1. **全档硬门禁回归**（真 PG `_test` 库 + Redis `>= 5.0`）：
   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\verify-all.ps1
   ```
   必须 **`PASS=全部、FAIL=0、SKIP=0、exit 0`**。
2. **补充跑 Hermes 桥测试**：确认 `integrations/hermes-drawer-hub/test_feishu_service.py` 与 `test_weixin_service.py` 全过。
3. **文档与经验同步**：
   - 更新 [`docs/development/03-permissions-governance-delegation.md`](./03-permissions-governance-delegation.md)（快问描述 + 统一服务头说明）
   - 更新 [`docs/development/09-handover.md`](./09-handover.md)（环境变量变更：`INTERNAL_SERVICE_TOKEN`、`FEISHU_OAUTH_*` 删除、`HERMES_*_KEY` 删除、新增迁移 `20270104`/`20270105`）
   - 核对 [`docs/development/25-feature-locks.md`](./25-feature-locks.md) 是否需增补最小行为锁（Web 聊天免委托、`mount_runtime` 拒绝普通接口、单一内部服务头、单次 `/internal/biz/context`）
   - 把本次状态更新为“已落地”，并按规则将通用经验沉淀至 [`docs/experience/experience-log.md`](../experience/experience-log.md)。

---

## 7. 落地结果与偏差校准（2027-01-01）

### 7.1 结论与状态

阶段 A → F 已按顺序全部落地，用户拍板的 **`token_kind` 方案 A（严格不可变）** 已完整落实到后端、前端与测试夹具，未动 `docs/whitepaper/`，未保留旧路 / 兼容 env / 白名单补丁。独立排期项「AI 授权台前端 3 档预设包」按约定未做；`AgentDelegationGrant` 细粒度 `scope` 保持不变。

### 7.2 与原稿的实际偏差（均为事实校准，不改变方案结论）

1. **迁移 revision id 长度**：既有 `alembic_version.version_num` 为 `varchar(32)`，阶段 B 迁移文件名 `20270104_drop_identity_oauth_sessions.py` 保留描述名，但实际 `revision = '20270104_drop_oauth_sessions'`（28 字符）；阶段 D `20270105_agent_token_kind.py` 的 `revision = '20270105_agent_token_kind'`、`down_revision = '20270104_drop_oauth_sessions'`。两迁移均实现 `upgrade` / `downgrade`，`test_collab_api_integration.py` 的真实 PG 降级再升级验证通过。
2. **Schema 名称**：创建响应模型实名为 `AgentTokenCreatedOut`（原稿写的 `AgentTokenOut` 不存在）；请求模型 `AgentTokenCreate` 增加 `token_kind: Literal['user_agent', 'mount_runtime'] = 'user_agent'`。列表/创建响应均返回 `token_kind`。
3. **阶段 D 显式依赖函数名**：实际落地为 `get_mcp_principal`（MCP，允许 `user_agent` + `mount_runtime`）、`get_stream_principal`（SSE 通知，保留禁止 URL `?token=`）、`get_agent_or_web_principal`（`list_authorized_personas`）、`get_mount_principal`（Steward `enqueue_hermes_turn` / `stewards_runtime_chat` / `channel_runtime` 投递认领与回报，仅 `mount_runtime` 且受 `enable_channel_runtime` 开关约束）；默认 `get_current_principal` 拒绝 `mount_runtime` 并记 `steward.restricted_route` 审计。挂载解析带 `mount_context` 请求内复用，仍实时校验 `status` / `deleted_at` / `expires_at` / `ChannelBinding`。
4. **阶段 F 枚举文件与覆盖范围**：`AuthMode` 实际定义在 `kernel/app/core/auth_modes.py`，取值 `web_session` / `agent_api` / `agent_mcp` / `signed_link` / `system_worker`（后台管线、Wiki 编译审计使用 `SYSTEM_WORKER`，亦纳入统一枚举）；`workstation.py` 仅保留面向旧审计值的只读展示映射（`agent_token` → `assistant_delegate`）作展示兼容。
5. **`massage_store` 单次 `/context` 的真实落点**：`deps.get_current_principal` 只解析 Bearer，不发 HTTP；每次业务请求由 `api/service.py` 的 `authorize` / `require_any` 在首个鉴权守卫处懒加载一次 `POST /api/v1/internal/biz/context` 并缓存在请求级 `AuthPrincipal`，后续守卫直接复用（`_accessible_drawer_ids` 读缓存），因此每个业务接口恰好 1 次 Kernel 往返。`AuthPrincipal` 已彻底删除 `auth_mode` 字段。新增行为测试 `test_single_business_endpoint_calls_kernel_context_once` 断言 `/stores` 与 `/tickets` 每请求只调 1 次 `/context`、无其他 Kernel 调用。
6. **前端 `dh_jwt` 收口补漏**：除原稿三处外，`web-console/src/components/collab-tasks/SpaceStandaloneShell.tsx` 也裸读过 `dh_jwt`，已一并改用 `api.ts` helper；`business-services/massage_store/web/main.tsx` 去掉 `localStorage.getItem("dh_jwt")`，只读 `massage_store_token`，`web-console` 的 `page.tsx` 改由 `activeBizOpenUrl` 通过 URL hash 向业务页注入 token（`buildBizEntryUrl` 拆出同源/跨源统一注入）。全仓 `web-console/src` 与 `business-services` 代码中 `dh_jwt` 仅存在于 `web-console/src/lib/api.ts` 唯一常量；测试文件中的引用按契约保留或改为断言 helper。
7. **阶段 E 测试环境事实**：Hermes 桥 `test_feishu_service.py` + `test_weixin_service.py` 在 Windows 原生 Python 下因 `socketserver.ThreadingUnixStreamServer` 仅 Unix 可用且镜像依赖 Python 3.14 + 官方插件，不能直接跑；本轮在 WSL Ubuntu 临时隔离环境按 `integrations/hermes-drawer-hub/Dockerfile` 同款依赖（Python 3.14 + `uv export --extra mcp --extra feishu --no-deps --require-hashes` + 官方固定 sha 的 `feishu` / `weixin` 插件目录 + `vendor/hermes-agent`）真实跑通 **20 passed**。未修改仓库依赖声明，临时目录已清理。
8. **复核补漏（收尾自查，已重新跑全档）**：① `web-console/src/components/AgentHubModals.tsx` 飞书开通命令卡片仍写着已删除的 `HERMES_AGENT_KEY`，已改为 `INTERNAL_SERVICE_TOKEN=<你的32位以上随机密钥>` 并在 `V2Frontend.test.mjs` 增加防回归断言（禁止再出现旧 KEY 名）；② `steward_service.py` 的 `('agent_api','agent_mcp')` 裸串比较与 `wiki_service.py` 的 `'web_session'` 默认参数统一改为 `AuthMode` 枚举值，`AuthMode` 现覆盖全部应用层审计模式。

### 7.3 真实验证结果（2027-01-01 18:04 +08:00 最终全档，含复核补漏后重跑）

- **总门禁**：`powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\verify-all.ps1` → **`PASS=13 FAIL=0 SKIP=0`，exit `0`**（最终全档，无跳过）。
  - Kernel ruff `0 errors`；边界测试 `6 passed`；Kernel 全量 `279 passed / 0 failed / 0 skipped / 0 errors`（专用测试库 `cp_regression_test`，Redis `127.0.0.1:16380/15`）。
  - Harness 真 PG 迁移 `PASS`（`drawer_hub_harness_test`，本轮为 QA 测试实例补建该 `_test` 专用库）；Harness 测试 `48 passed / 0 failed / 0 skipped`（含 4 条真 PG）。
  - 业务服务 `massage_store` 测试 `9 passed` + 独立 Vite 前端构建 `PASS`。
  - `web-console`：`tsc` `PASS`；26 个测试文件 `244 passed`；`next build` `PASS`；`verify:build` 单 Router 运行时校验通过（21 个客户端 chunk 各 1 份）。
- **Hermes 桥补充**：WSL Ubuntu Python 3.14 隔离环境运行 `python -m unittest -v test_feishu_service.py test_weixin_service.py` → **`Ran 20 tests ... OK`**。
- **迁移实测**：`test_collab_migration_schema_parity_downgrade_upgrade_and_append_only` 与 `test_v3_database_baseline.py` 通过（含迁移降级到 `20261231_chat_session_archive` 再升级到 head、以及基线降级受保护事务回滚后版本保持 `20270105_agent_token_kind`）。
- **旧标识清零核对**：`RESTRICTED_MOUNT_ENDPOINTS`、`scope['endpoint']`、`_require_mount_read_grant`、`HERMES_AGENT_KEY` / `HERMES_FEISHU_KEY` / `HERMES_RUNTIME_KEY` / `X-Feishu-Service-Key` / `X-FEISHU-SERVICE-KEY` / `effective_hermes_key` / `effective_hermes_runtime_key` 在源码/配置/测试夹具中为 0 处（仅剩 `V2Frontend.test.mjs` 禁止旧 KEY 名回归的负向断言字符串）；`/internal/biz/authorize`、`/internal/biz/accessible-drawers`、`FEISHU_OAUTH_` / `feishu_oauth_enabled` / `ExternalIdentityAuthSession`（新迁移与历史负向/404 断言、旧基线 SQL 除外）、`massage_store` 代码中的 `auth_mode`、`web-console/src` 与 `business-services` 中的 `dh_jwt`（`api.ts` 唯一常量除外）均为 0 处；保留的 `HERMES_RUNTIME_URL`、`X-Mount-ID`、`X-Token-Hash` 属有意保留的路由地址/防串台指纹。
- **已知未做 / 边界**：未执行 `alembic downgrade` 独立命令逐级手工回放（已由集成测试在事务内验证 `20261231_chat_session_archive` 降级再升级与基线不可降级保护）；未对真实线上环境做部署验证；独立排期项「AI 授权台前端 3 档预设包」未做；未 `git commit`（遵循不擅自提交/不动他人未提交改动）。

### 7.4 独立复核与优化补漏（2027-01-01）

逐项复核阶段 A–F 落地代码与零残留检查后，发现并修复了 **5 处真实隐患 / 清理项**（未改动 `docs/whitepaper/` 与他人并发协作改动）：

1. **挂载/角色停用与软删即时拦截补漏**（`kernel/app/api/deps.py`）：`disable_mount` 不停用 `AgentToken`，而原 `_resolve_principal` 未过滤 `StewardMount` / `AgentPersona` 的 `status == 'active'` 与 `deleted_at.is_(None)`；现已补齐这 4 个条件，确保停用/删除的挂载与角色在全部 7 个挂载允许入口均于认证层即时返回 `403`。同步收紧 `kernel/tests/test_steward_security.py` 中 5 处停用/删除挂载与角色调用断言为显式 `http_403=True`（不再仅靠 MCP JSON-RPC `isError` 兜底）。
2. **内部路由先验服务凭证、零 DB 拦截**（`kernel/app/api/routes/internal_biz.py`、`internal_harness.py`）：将 `require_internal_service` 提升为 router 级 `dependencies=[Depends(require_internal_service)]`，拒绝无/错 `X-Service-Token` 请求时不再先打数据库执行 `get_current_principal`，并删除 10 个路由上重复的依赖参数。
3. **业务服务请求内缓存改为按 `scope_key` Fail-Closed**（`business-services/massage_store/api/principal.py`、`service.py`、`tests/test_standalone_app.py`）：原实现只判 `context_loaded`，同请求内若先验 `SCOPE_READ` 再验 `SCOPE_WRITE` 会复用旧 `grant_id`；现改为 `checked_scopes` 字典按 `scope_key` 缓存（现有单次路由仍保持 1 次往返），同时删除死函数 `_unused_current_token` 并新增 `test_authorize_rechecks_kernel_when_scope_changes`。
4. **阻止向无关外域透传 JWT Hash**（`web-console/src/app/page.tsx`）：收紧 `buildBizEntryUrl`，仅在同源或同协议同主机名（如 `localhost:3100 → localhost:4300`）时附加 `#token=<JWT>`。
5. **超管依赖统一**（`kernel/app/api/routes/system.py`）：`overview` 已要求 `require_web_session`，改为统一调用 `require_super_admin_web(principal)`（`org.py:375` 仍保留原 `require_super_admin`）。

**复核后实测结果**：
- 独立临时测试库 `cp_review_tmp_test` + Redis DB 14（测后自动删库）：Kernel `ruff check app tests --statistics --no-cache` `0 errors`；`test_steward_security.py` + `test_steward_routes.py` + `test_channel_runtime.py` + `test_internal_harness_privacy.py` + `test_auth_gate_simplification.py` + `test_biz_boundary.py` → **`46 passed`**；`test_v3_database_baseline.py` 单独重跑 → **`5 passed`**。
- `business-services/massage_store/tests` → **`10 passed`**（含新增按 `scope_key` 重检测试）。
- `web-console`：`npx tsc --noEmit` `PASS`；`V2Frontend.test.mjs` + `BizBoundary.test.mjs` → **`19 passed`**。
- 全仓 `scripts/verify-all.ps1` 首轮（`PASS=10 FAIL=3 SKIP=0`）中 `compose-config`、`business-web-build`、`web-build`、`web-verify-build`（单 Router 运行时）均 `PASS`；其中 3 处失败均来自工作区正在并发推进的协作任务/Harness 改动（`20270106_collab_step_skill.py`、`harness` 迁移 `0003_harness_run_meta_usage` 多出 `harness.tools_ready` 事件、`GoalOverviewCard.tsx` `h-3 w-3`、`resumeActionGate` 导入、`runtimeEnvOption("local")` 文案），未越界改动他人代码，待并发改动收敛后需再补跑一次全档 `scripts/verify-all.ps1` 至 `exit 0`。
- **跳过 / 未重跑**：复核改动未涉及 Hermes 桥、OAuth 删除、Web 聊天逻辑，未重跑 WSL Hermes 桥 20 项测试；受并发协作改动阻塞，未在收敛前获得本次修复后的全仓 `verify-all.ps1 exit 0`。
