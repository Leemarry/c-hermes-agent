# 26 · 认证门禁简化讨论稿（2027-01-01）

> 状态：**讨论稿，未确认，不改任何代码**。本稿给下一个 AI 接手核对代码、一起判断"改不改、怎么改"。
> 依据：2027-01-01 对工作区 `E:\Amireux\Music\c-p` 的代码走查（分支 `v2-release`，工作区含未提交改动，本稿未动业务代码）。
> 相关文档：`AGENTS.md` 第 3 节红线、`docs/whitepaper/04-security-and-privacy.md`（白皮书未经用户确认不得修改）、`docs/development/03-permissions-governance-delegation.md`。

---

## 1. 我们的目的：要做什么

**一句话：不是取消安全，而是把"到处设卡、每卡一套凭证"简化成"一道登录大门 + 门内身份透传 + 权限集中判断"。**

用户原话的意思：
- 平台很大概率要用户登录，登录就是第一道、也是唯一一道"证明你是谁"的大门；
- 已经登录了，门内很多地方再验一遍身份没必要，反而把系统搞复杂；
- "第一道门做了，后面很多地方其实已经安全"——门内要管的是"你能动什么"（授权），不是反复问"你是谁"（认证）。

**用户新增的硬要求（2027-01-01）：禁止打补丁。**
当前开发状态下，不要用"加个白名单""加个特判""新旧两套并存"来兜底；要改就改结构、删旧路、清干净。每一个简化动作必须同步删掉它对应的配置、表/键、前端入口和测试，不能留半截。

## 2. 总原则与不能动的红线

**可以砍的：** 同一个信任域里重复设的门、重复的凭证、为同一件事造的多套入口、重复写了好几遍的门禁代码。

**不能砍的（底线）：**
1. 每个请求都要验会话/令牌——只是把"反复验证"变成"一次验证 + 透传"，不是不验。
2. 空间 ACL（Fail-Closed、SQL 层绑定 drawer_id + 子分类 ACL）。
3. 企业版/个人版隔离、`ai_privacy_mode` 数据出口把关、离职/停用即时吊销。
4. Agent Token 直连 API/MCP（机器入口）时的 AI 委托三重校验：用户实时权能 + Web 显式勾选且未吊销的 `AgentDelegationGrant` + 高危写保护。
5. 敏感操作要求 `require_web_session`（AI 不能替人点确认）。
6. 飞书等站外渠道的签名链接（外面没有 cookie）。
7. 会返回明文模型 API Key 的内部端点（如 `/api/v1/internal/harness/model-config`）在没做网络隔离前的保护。

**流程硬规则（AGENTS.md）：** 先问清 → 写计划 → 用户确认 → 才改代码；本稿只做讨论分析。

---

## 3. 当前有什么：认证全景（大白话版）

| 门 | 谁在验 | 凭证是什么 | 主要代码位置 |
| --- | --- | --- | --- |
| 网页登录 | kernel `get_current_principal` | 用户名密码换 JWT（7 天），浏览器 localStorage 存 `dh_jwt`，每请求 `Authorization: Bearer` | `kernel/app/api/routes/auth.py`、`kernel/app/api/deps.py:26-74`、`web-console/src/app/page.tsx:137,217`、`web-console/src/lib/api.ts:30` |
| 外部 Agent / MCP 接入 | kernel `get_current_principal` | `dh_ag_` Agent Token（只存 hash，创建时显示一次） | `kernel/app/core/security.py:20-25`、`deps.py:26-61`、`routes/mcp.py` |
| 飞书身份绑定 | kernel（两套并行） | ① 6 位配对码（Redis 5 分钟一次性）② 飞书 OAuth 授权 code + state | ① `routes/agents_hub.py:667-736`；② `routes/identity.py:76-190`；前端 `AgentFeishuModal.tsx` / `IdentityLinkCard.tsx` |
| 挂载助手（飞书/通道） | kernel `get_mount_principal` + `resolve_steward_context` | 挂载绑定的 Agent Token + 渠道绑定 + 委托授权 | `deps.py:95-105`、`services/steward_service.py:114-211` |
| Web 聊天里的挂载助手 | kernel `chat.py` | 已是登录 JWT，但额外查 service_agent_token + `file:read` 委托授权 | `routes/chat.py:128-141, 234-251` |
| 服务间内部调用 | kernel `_require_service_token` / `_require_feishu_service` | ① `X-Service-Token`（env `INTERNAL_SERVICE_TOKEN`）② `HERMES_AGENT_KEY`（另一个头名 `X-Feishu-Service-Key`），还有可选 `HERMES_RUNTIME_KEY`；外加 `X-Mount-ID`、`X-Token-Hash` | `routes/internal_harness.py:38-42`、`routes/internal_biz.py:32-45`、`routes/agents_hub.py:589-595, 1109`、`compose.yaml` |
| 下游服务自己验身份 | harness `get_caller`、massage_store `get_current_principal` | 每个请求回调 kernel `/auth/me`；业务服务再调 `/internal/biz/authorize`、`/internal/biz/accessible-drawers` | `harness/app/dependencies.py:27-35`、`business-services/massage_store/api/deps.py:18-46`、`api/router.py` 每个接口 `service.authorize` |
| 网页图片/下载/附件 | kernel 签名路由 | HMAC 签名 URL（`uid` + `exp` + `sig`），默认 600 秒 | `services/signed_link_service.py`、`routes/assets.py:314-347`、`routes/stewards.py` |
| 审计里的身份类型 | 各服务自己写字符串 | `web_session` / `agent_api` / `agent_mcp` / `signed_link` / `agent_token`（无统一枚举） | 多处 |

---

## 4. 逐项讨论（大白话 + 现状 + 要不要改 + 怎么改）

> 每项固定回答：**大白话是什么 → 它原本有什么意义 → 问题在哪 → 建议要不要改 → 如果改怎么做 → 留给其他 AI 确认的问题**。

---

### 4.1 飞书身份绑定有两套：OAuth 绑定 + 6 位配对码

**大白话**
飞书发来消息时，平台只知道一个"飞书用户 ID"（open_id），不知道这对应平台里哪个账号，也就不知道该用谁的权限。所以要先"证明一次"——把飞书上的我 = 平台里的我，记到 `ExternalIdentityLink` 里。

现在有两条路证明：
- **配对码**：在网页助手设置里点"生成 6 位配对码" → 在飞书私聊机器人发 `/bind 123456` → 后端把当前飞书用户和你绑上（`agents_hub.py:667-736`，Redis 存 5 分钟，一次性）。
- **飞书 OAuth 绑定**：在个人设置点"绑定飞书" → 跳飞书授权页 → 飞书回调带 code + state → 后端用 `FEISHU_OAUTH_APP_ID/SECRET` 换 open_id 并绑定（`identity.py:76-190`，要配整套飞书开放平台应用凭据、回调地址，Session 表存 state，前端还有专门的 `/identity/feishu/callback` 页和 `IdentityLinkCard`）。

**它原本的意义**
- 配对码解决"不想/不能配飞书开放平台应用，只想把私聊对上号"的场景，是当前主用路径（`AgentFeishuModal` 里直接展示"生成 6 位配对码"）。
- OAuth 是更"正式"的企业身份验证版本，但 `FEISHU_OAUTH_APP_ID` 默认是空的，不配就报 503（`identity.py` 的 `configured()`），属于**备而不用**的第二套。
- 两套最后写的是同一张表：`_upsert_dm_pairing`（`agents_hub.py:601-638`）和 `identity.py` 的 OAuth complete。

**问题在哪**
- 同一件事两套入口、两套前端、两套配置；用户不知道点哪个；多维护一套 OAuth state/回调页/凭据，多一块安全面。
- 典型的"两套并存"，违反"禁止打补丁/不留双轨"。

**建议：删一套，留配对码。**
理由：配对码不需要飞书开放平台配置和回调页，代码闭环，当前已是主路径。
（如果 OAuth 有合规/客户要求，则反过来留 OAuth、删配对码——必须先确认。）

**如果改**
- 删 `identity.py` 的 `/feishu/oauth/start`、`/feishu/oauth/complete` 及仅为此用的 Session state 逻辑；删 `FEISHU_OAUTH_*` 配置项；删前端 `/identity/feishu/callback` 页与 `IdentityLinkCard` 的"绑定飞书"入口（保留"已绑定列表 / 解绑"可复用 `/links/me`、`DELETE /links/{id}`）。
- 排查依赖 OAuth 绑定的功能（如"未绑定飞书用户的通知发送"），改为提示/引导用户走配对码。
- 同步删相关测试，补一条"只有配对码一条绑定路径"的回归验证。
- 验证：飞书私聊配对、群聊绑定、解除绑定、已绑定列表、审计记录跑一遍。

**留给其他 AI 确认**
- OAuth 绑定是历史遗留还是产品/合规要求？有没有真实用户或文档依赖它？
- 开发文档 `03`、`04` 里关于身份绑定的描述怎么写的？

---

### 4.2 Web 聊天里再查一遍"AI 委托授权"

**大白话**
你在网页里已经登录了，选了自己（或分配给你）的助手聊天。按说"是你本人、是你自己的助手"就该放行。但发消息时代码还会查：
1. 这个助手绑定的那个"机器令牌"还在不在、有没有过期；
2. 你有没有在「AI 授权台」勾过 `file:read` 的委托授权（`AgentDelegationGrant`），没勾过就 403 让你先去授权台确认。

而且这个委托授权如果标了 `require_passphrase`，网页聊天也会直接被拒（`_require_mount_read_grant` 要求它为 False）。

**它原本的意义**
这是"AI 委托三重校验"红线（`AGENTS.md` 第 55 条）：① 用户本人实时权能 ② Web 显式勾选且未吊销的授权 ③ 高危写保护。它防的是 **AI 拿着 Agent Token 自己越权**，防止助手自己给自己扩权。

**问题在哪**
- 红线本来防的是"AI 替人跑机器任务"；网页聊天是**真人登录、真人点发送**，却借道"挂载助手的机器令牌"的授权检查。
- 结果变成：我要跟自己助手说话，还得先去授权台勾授权——大门里又设了一道小门。

**建议：先定性，再决定。**
- 建议方向：Web 会话聊天只检查"助手归属/分配 + 用户自己的 ACL + 助手 `allowed_scopes`"；AI 委托三重校验只保留给 Agent Token 直接调 API/MCP（机器入口）。
- 但"AI 委托三重校验"是白皮书/AGENTS 红线。**必须让其他 AI 对照 `docs/whitepaper/04-security-and-privacy.md` 原文确认：红线是否覆盖 Web 会话聊天路径。**
  - 若覆盖：需要用户确认改规则（白皮书提案），再改代码；不能私自破红线。
  - 若不覆盖：按上面方向改，并补"Web 聊天不再要求额外 AgentDelegationGrant"的测试。

**涉及文件**：`kernel/app/api/routes/chat.py:128-141, 234-251`、`services/permission_service.py`、`routes/agents_hub.py`（授权台相关）、`tests`。

**留给其他 AI 确认**
- 白皮书 04 章和 AGENTS.md 第 55 条的原文边界到底怎么写的？
- 有没有测试把"Web 聊天必须要有 file:read 委托授权"锁死了？

---

### 4.3 一个 Agent Token 兼三种身份 + endpoint 白名单补丁

**大白话**
平台有一把"机器钥匙"叫 Agent Token（`dh_ag_` 开头）。它现在同时被当三种用途：
1. 外部 AI 工具/客户端通过 MCP 调平台（`/api/v1/mcp`）；
2. 飞书挂载助手把它当"专用令牌"存在 `StewardMount.service_agent_token_id`（hermes 还会来 kernel 解密取走原始令牌）；
3. 网页聊天里 `_require_mount_read_grant` 也要看这枚令牌。

因为一把钥匙开太多门，代码里只好加补丁：
- `deps.py:12` 写死白名单 `RESTRICTED_MOUNT_ENDPOINTS`（按接口函数名，7 个），表示"挂载令牌只能调这些接口"；
- `deps.py:46-61` 再查 `mount_id` 和 `AgentAssignment`；
- `steward_service.py:115` 又比 `principal.mount_id != request.target_mount_id`。

**它原本的意义**
用一枚统一令牌应付"机器代表用户访问平台"的所有场景，最早省事。

**问题在哪**
- 典型的补丁堆叠：新增/改接口名字都要记着维护白名单，漏了或改名就出现权限洞/误拦；后来者（人/AI）很难判断"这个接口挂载令牌能不能调"。
- 一枚令牌泄露影响面大。

**建议：改结构，不打补丁。** 把三种用途拆清楚：
- Web 内助手对话只用登录身份（见 4.2），不再借 Agent Token；
- Agent Token 只留给真正的外部入口：MCP 客户端 / 飞书通道挂载；
- 删掉 `RESTRICTED_MOUNT_ENDPOINTS` 这类按 endpoint 函数名的白名单，改为按"入口/凭证类型"在依赖层自然区分。

**如果改**：涉及 `deps.py`、`chat.py`、`stewards.py`、`steward_service.py`、`agents_hub.py`、hermes 配置与相关测试；要重写而不是叠加测试。禁止"新旧两种校验同时留着"。

**留给其他 AI 确认**
- 外部 MCP 客户端与飞书挂载是否必须共用同一枚 AgentToken？能否拆成"外部客户端 Token / 通道挂载 Token"两类？
- 白名单里 7 个接口各自被谁调用，拆掉后有没有遗漏？

---

### 4.4 三套内部服务凭证并行（没看懂的那条，大白话版）

**大白话**
平台背后不是一台程序，而是几个服务：kernel（底座）、harness（智能体外壳）、massage_store（按摩店业务服务）、hermes-agent（飞书桥）。它们互相调用时得证明"我是自己人"。现在同时有三四套暗号：

1. **`X-Service-Token`**（环境变量 `INTERNAL_SERVICE_TOKEN`）：kernel 的 `internal_harness.py`、`internal_biz.py` 每个内部接口都验；harness、业务服务调 kernel 内部接口时带上（`harness/app/kernel_client.py`、`business-services/massage_store/api/kernel_client.py`）；collab、space_chat、biz_registry 也各自手验。
2. **`HERMES_AGENT_KEY`**：kernel 和 hermes-agent 互相调用时用的 Bearer key；同一把 key 在 kernel 里又换个头名 `X-Feishu-Service-Key` 验一遍（`agents_hub.py:589-595`）；还有可选的第二把 `HERMES_RUNTIME_KEY`（`config.py:36-41`）。
3. **员工 Agent Token（`DRAWER_AGENT_TOKEN`）+ `X-Mount-ID` + `X-Token-Hash`**：hermes 代表助手调 kernel 时，还要带员工的 Agent Token 并做交叉核对（`agents_hub.py:1109`、`integrations/hermes-drawer-hub/feishu_service.py:398`）。

**它原本的意义**
每一套各管一段链路：kernel↔harness/业务服务、kernel↔hermes、hermes 代表助手调 kernel。单看都说得通。

**问题在哪**
- 合起来没人能一眼说清"这个接口到底要带哪些头"；环境变量多、名字像、容易配漏（配错就 401/403，比如之前那条"此 Hermes 服务的专用 Token 与当前挂载不匹配"就是第 2、3 套没对上）。
- 同义的 key 和 header 重复（`HERMES_AGENT_KEY` / `X-Feishu-Service-Key` / `HERMES_RUNTIME_KEY`；`X-Token-Hash`）。
- 还有一处越界：kernel 的 CORS `allow_headers` 里带了 `X-Service-Token`——浏览器其实不该知道这个内部头的存在。

**建议**
- 目标：一套内部服务身份（一个 header + 一个 env）；或者在网络层做到内部端口不对外之后，只保留最必要的一层；删掉同义多 key（`X-Token-Hash`、`HERMES_RUNTIME_KEY`）。
- 底线：`/api/v1/internal/harness/*`（`model-config` 会返回明文模型 API Key）和 `/api/v1/internal/biz/*`，在搬到纯内网前**不能**去掉服务凭证。
- 分两步：① 先统一成一个内部调用头；② 再评估网络隔离后是否还需保留。

**留给其他 AI 确认**
- 线上部署拓扑：kernel / harness / massage_store 端口是否只在内网？有没有反向代理把 `/api/v1/internal/*` 暴露到公网？（这决定内部凭证能简化到什么程度）
- `HERMES_RUNTIME_KEY` 现在还有谁在用？`X-Token-Hash` 的交叉校验实际防的是什么攻击？
- CORS 允许 `X-Service-Token` 是否必要？

---

### 4.5 每个请求反复"问一遍你是谁"

**大白话**
你在网页点一次操作，最外层内核收到请求时已经验过你的登录了。但请求传到 harness（或业务服务）时，它不认这张脸：
- 每收到一个请求就先打电话回内核 `/auth/me`："这 token 是谁？"（`harness/app/dependencies.py:27-35`、`massage_store/api/deps.py:18-46`）；
- 后面 harness 每调一次内核（搜索、取模型配置、列知识库……）又带着你的 token 再验一遍；
- 业务服务更重：每个接口先 `/auth/me`，再 `/internal/biz/authorize`（算你能干嘛），再 `/internal/biz/accessible-drawers`（算你能看哪些空间），`api/router.py` 里每个接口都 `await service.authorize`。

结果：**一次页面点击可能触发 2–4 次内核鉴权往返**。

**它原本的意义**
下游服务不信任"未经内核确认"的 token，本身没错；问题在"每次都重问"。

**问题在哪**
- 重复网络往返 + 重复数据库查询；
- 每个服务都自己实现一遍"验 token → 拿用户"。

**建议：一次验证 + 身份透传。**
- 方案 A（透传）：底座验完后，把一份短时效、可验证的身份上下文随调用传给下游，下游直接信任；
- 方案 B（合并）：下游把一次请求内的多次鉴权合并；
- 方案 C（缓存）：下游对 `/auth/me` + 权限结果做短 TTL 缓存——**要先确认红线**：白皮书要求"停用/离职后毫秒级失效"，TTL 缓存可能违规；若违规就不能用缓存。

**留给其他 AI 确认**
- "停用/离职毫秒级失效"红线是否允许短 TTL 缓存？不允许的话只能做请求内合并或签名透传。

---

### 4.6 各服务自己拼 principal，已经拼歪一处

**大白话**
内核验完身份，手里有一个完整的"身份对象" `AuthPrincipal`（user + auth_mode + agent_token + mount_id + tenant_id，`permission_service.py:24-25`）。
但 harness 和 massage_store 没有这个对象，它们自己调 `/auth/me` 拿一份 `UserOut`，再自己拼一张"简化版身份卡"：
- harness 的 `Caller` 只有 token / user_id / tenant_id，没有任何"身份类型"字段；
- massage_store 的 `AuthPrincipal` 是自己镜像的类（`api/principal.py`），`deps.py:42` 这样判断身份类型：

  ```python
  auth_mode = 'agent_token' if me.get('auth_mode') == 'agent_token' or me.get('token_type') == 'agent' else 'web_session'
  ```

  可是 `/auth/me` 返回的是 `UserOut`（`routes/auth.py:43-45`，字段只有 id、tenant_id、username、email、display_name、department_id、global_role、status、created_at、master_quota、permissions），**根本没有 `auth_mode` / `token_type`**。所以这个判断恒为 False，所有请求都被当成 `web_session`。

**问题在哪**
- 真正的授权还在内核 `/internal/biz/authorize`，所以目前未必造成越权；但这证明"各服务自己抄字段、猜字段"一定会走偏。
- `auth_mode` 字符串散落各处且没有统一枚举：`web_session` / `agent_api` / `agent_mcp` / `signed_link` / `agent_token`。

**建议**
- 底座统一给一份标准"身份投影"（user_id、tenant_id、auth_mode、mount_id、permissions），下游直接用，不再各自抄/猜；
- `auth_mode` 做成统一枚举/常量写进契约；
- massage_store 那条恒假判断：要么修对，要么删掉（先确认它原本想干什么）。

**留给其他 AI 确认**
- massage_store 的 `auth_mode` 具体用在哪？它是否需要区分机器令牌和网页会话？
- harness 的 `Caller` 是否需要 auth_mode/mount_id 来做权限判断？

---

### 4.7 网页端两套凭证：localStorage JWT + 签名 URL

**大白话**
- 网页登录成功后，浏览器把 `dh_jwt` 这一串字符存在 localStorage（`web-console/src/app/page.tsx:137,217`），每次请求由 JS 手动把它放进 `Authorization: Bearer` 头（`web-console/src/lib/api.ts:30`）。这叫第一套凭证。
- 可是浏览器自带的 `<img src=...>` 加载图片、点链接下载、EventSource 订阅推送，**不会**自己加这个头。于是代码又造了第二套凭证：带 HMAC 签名的网址（`signed_link_service.py`，网址里带 `uid`、`exp`、`sig`，过期就失效；`assets.py:314-347` 的 signed-preview / signed-thumbnail / signed-download，stewards runtime artifacts 也一样），外加自己用 `fetch` 读 SSE 流的 `openSseStream`（`lib/sse.ts`）。
- 前端还有好多组件各自 `localStorage.getItem("dh_jwt")`（collab-tasks-api、space-chat-api、CollabTasksWorkspace、SpaceChatWorkspace 等）。

**它原本的意义**
签名 URL 确实解决了"没法加 header 的访问"；而且**飞书推送、站外卡片没有 cookie，必须用它**（`approval_reply_service.py:216`、`relay_reply_service.py:104`、`relay_service.py:98`、`assistant_jobs.py:204`）。这部分要保留。

**问题在哪**
- 网页端等于有两套凭证（JWT + 签名 URL），签名逻辑要单独签发/验签/过期/审计；
- SSE 不能用原生 EventSource，被迫手写 fetch 流解析；
- 组件各自读 token，散。

**建议（大改动，单独排期）**
网页登录态改成 **HttpOnly Cookie**（或 Next 同源代理下发 cookie）：浏览器自动带，`<img>`、下载、SSE 共用同一个登录态。这样**网页端**的签名 URL 可以删掉，只保留给站外渠道（飞书/机器人卡片）。同时前端收成一个统一 api client，不再各组件读 localStorage。

**风险与成本**
- 需要配套 CSRF 防护（SameSite + CSRF token）；
- 跨端口 / CORS 要处理（当前 web 3100、api 8100、harness 8200 分别暴露）；
- Next 代理路由 `web-console/src/app/api/v1/[...path]/route.ts`、`app/api/harness/[...path]/route.ts` 要透传 cookie；
- 现有前端测试大量用 Bearer，需要改。

**留给其他 AI 确认**
- 是否愿意做这个架构级改动？线上是否同源部署（同源的话 cookie 化更顺）？
- CSRF 现状如何？

---

### 4.8 低风险清理项（同一件事写了好几遍，可直接收）

| # | 现状 | 位置 | 建议 |
| --- | --- | --- | --- |
| 1 | `_require_super_admin` 在三处各写一遍 | `agents_hub.py:142`、`biz_registry.py:36`、`stewards.py:32`（`deps.py:113` 已有 `require_super_admin`） | 统一用 `deps.py` 的依赖 |
| 2 | `_require_service_token` 两份 + collab/space_chat/biz_registry 各自手验 `X-Service-Token` | `internal_harness.py:38`、`internal_biz.py:32` 等 | 收成一个公共依赖 `require_internal_service` |
| 3 | 同一请求里 mount + assignment 查两遍 | `deps.py:49-58` 查过一次；`steward_service.py:114-140` 又 join 六张表重查 | 合并成一次解析 |
| 4 | `get_current_principal` / `get_stream_principal` / `get_mount_principal` 三个依赖大段复制 | `deps.py:76-105` | 收成一个解析器 + 模式参数 |

---

## 5. 建议的推进顺序与流程

**第一阶段（先定性，不改码）**
1. 其他 AI 按本稿逐项核对代码与红线，回答每个议题下面的"留给其他 AI 确认"。
2. 重点先答：4.2（Web 聊天委托授权是否属红线）、4.4（部署拓扑/内部端点暴露面）、4.3（令牌要不要拆）、4.5（能否缓存）。

**第二阶段（最易落地的结构简化）**
- 4.1 删掉一套飞书绑定
- 4.6 统一身份投影、修/删恒假判断
- 4.8 清理重复 helper

**第三阶段（改动大，单独排期）**
- 4.3 拆 Agent Token 用途、删 endpoint 白名单
- 4.4 收拢内部服务凭证
- 4.5 身份透传 / 合并鉴权
- 4.7 网页 Cookie 化（最后做）

**每个议题的固定流程**
1. 讨论确认：本稿 + 其他 AI 意见 → 是否改、改到什么程度；
2. 出改动计划（改哪些文件、删哪些文件/配置/表、测试怎么改）；
3. 用户确认；
4. 小步实施，**一次只做一个议题，禁止双轨/补丁**；
5. 跑相关测试 + 真实启动验证（401/403 行为符合预期）；
6. 更新 `docs/development/` 对应文档与 `09-handover.md`；
7. 拍板结论留日期，写回对应章节。

---

## 6. 待其他 AI 一起确认的问题清单

1. 飞书 OAuth 身份绑定是历史遗留还是合规/客户要求？删掉会不会影响已有绑定和通知？
2. `AGENTS.md` 第 55 条"AI 委托三重校验"是否覆盖 Web 会话下的挂载助手对话？白皮书 04 章原文怎么写的？
3. 外部 MCP 客户端 Token 与飞书挂载专用 Token 是否必须共用一枚 AgentToken？拆成两类会破坏什么？
4. 线上 kernel / harness / massage_store 的端口是否只在内网？`/api/v1/internal/*` 有没有被反向代理暴露公网？
5. `HERMES_RUNTIME_KEY` 现在还有谁在用？`X-Token-Hash` 的交叉校验实际防什么攻击？CORS 允许 `X-Service-Token` 是否必要？
6. "停用/离职毫秒级失效"红线是否允许身份查询做短 TTL 缓存？不允许的话只能做请求内合并或签名透传。
7. 网页 Cookie 化能否接受跨端口/同源代理改造？CSRF 现状如何？
8. 是否同意"删旧路、不留兼容"（禁止打补丁）的改法？

---

## 7. 附录：本次审查依据

- 审查时间：2027-01-01；仓库分支：`v2-release`；工作区有未提交改动（本稿未改任何业务代码）。
- 主要代码：
  - kernel：`app/api/deps.py`、`app/api/routes/{auth,identity,chat,agents_hub,stewards,internal_harness,internal_biz,mcp,channel_runtime,space_chat}.py`、`app/services/{permission_service,steward_service,collab_service,signed_link_service}.py`、`app/core/{security,config}.py`、`app/main.py`
  - harness：`app/{dependencies,main,kernel_client}.py`、`app/routes/{chat,runs}.py`
  - business-services：`massage_store/api/{deps,principal,kernel_client,router,service}.py`
  - web-console：`src/app/page.tsx`、`src/lib/{api,sse}.ts`、`src/components/{AgentFeishuModal,IdentityLinkCard,StewardsConsole,AgentsConsole}.tsx`
  - integrations：`hermes-drawer-hub/{feishu_service,hermes_mcp_proxy,event_bridge}.py`
  - 配置：`compose.yaml`
- 统计：kernel `api/routes` 共约 207 个路由，其中 102 处依赖 `require_web_session`、70 处依赖 `get_current_principal`。
