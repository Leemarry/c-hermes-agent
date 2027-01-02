# 开发 03 · 权限 / 治理 / AI 委托（展开设计）

> 状态：现行规范（正文为现行规则；文末「v3 实现注记」段为迁移前的现行实现细节，目标态见 [第 03 章](../whitepaper/03-three-layer-architecture.md) 与 [第 04 章](../whitepaper/04-security-and-privacy.md)）｜ 上位依据：[白皮书目录](../whitepaper/README.md) ｜ 最后对齐：2026-12-31
> 权限交互精简（空间授权与 AI 助手委托「高频三大块一勾即用 + 折叠高级微调」映射规范，不削弱底层原子 ACL）见 [开发 31](./31-enterprise-harness-memory-retrieval-and-acl-ux.md)。

## 1. 两级权限框架（RBAC + ReBAC）

为了同时支撑公司级管控和个人极高灵活度，权限体系分为**平台全局角色**与**抽屉级成员角色**：

### 1.1 平台全局角色与隐私边界（Global Roles & Privacy Boundary）
| 角色 | 职责与权限范围 |
| :--- | :--- |
| **`super_admin`（总监管）** | 管理公司全局配置、员工账号/部门/用户组与主配额发放、管理/新建公司级公共大抽屉、终审全公司公共入库与跨抽屉审批、对分监管操作拥有撤回与兜底干预权、查看全局不可篡改审计日志。<br>**隐私隔离铁律**：总监管默认**不可直接翻看员工个人私有抽屉及私人 1G 协同抽屉里的文件正文与私有 Wiki**（仅可看到配额使用量与操作审计元数据）；仅当**离职交接**或**正式发起并留痕的合规审计工单（`AuditAccessTicket`）**获批后，才可按工单范围穿透查看或移交，全程写入高危审计日志。 |
| **`sub_admin`（分监管）** | 被指派管辖特定部门抽屉或指定公共大抽屉（如仅分管“公共图库”或“华东客户库”）；拥有所辖抽屉的入库初审/终审权、成员加入审批权、分类调整与撤回权、所辖范围审计日志查看权。 |
| **`auditor`（审计监管员，可选）** | 仅拥有全局操作审计日志与血缘链路元数据只读权，无权查看员工私有文件正文、无权修改业务数据或审批业务。 |
| **`employee`（普通员工）** | 拥有自己的个人主配额与私有抽屉，可自由从个人空间划拨额度新建协同抽屉、管理受邀成员、向公共大抽屉投递资料或申请查看受限抽屉。 |

### 1.2 抽屉多主体动态授权、子分类覆盖与单文件分享（高灵活性核心）
每个 `Drawer` 不止支持按单人授权，而是通过**统一授权表 `DrawerGrant`** 实现高度灵活的多主体动态组合：

1. **三类授权主体（Subject Types）**：
   - `user`：指定具体员工账号（支持设置过期时间 `expires_at`，到期自动回收权限）；
   - `department`：整个部门（新人入部门自动继承权限，调离部门自动丧失）；
   - `group`：自定义标签用户组（例如“华东项目组”“设计外包组”）。
2. **预设角色 + 原子能力微调（`atomic_overrides`）**：
   - 预设角色：`owner`、`maintainer`、`editor`、`viewer_download`、`viewer_preview`。
   - **原子权限位微调**：在预设角色基础上，可针对某条授权单独勾选或禁止具体能力位（例如允许 `editor` 上传但**禁止其下载他人原件**，或允许 `viewer` 额外获得**发起评论/提建议**权）。能力位包括：`view_meta`, `preview`, `download`, `upload`, `edit_own`, `edit_any`, `manage_collection`, `invite_member`, `kick_member`, `approve_access`, `manage_quota`。
3. **子分类级覆盖（`CollectionGrant`）**：
   - 默认继承所属抽屉成员权限，但可针对特定子分类（Collection）做**独立放行或收紧（Allow / Deny Override）**——例如：公司大抽屉对市场部整体不可见，但单独开放其中 `图库/产品标准图` 子分类给市场部；或在 1G 协同抽屉中单独屏蔽某个成员看 `内部草稿` 子分类。
   - 放行补充父抽屉权限。匹配到的有效阻止规则优先于父抽屉授权和分类放行，抽屉创建者始终保有访问。规则只作用于所选分类。
   - Web 通过 `GET /api/v1/drawers/collections/{collection_id}/grants` 查看当前分类的规则，使用同一路径的 `POST` 保存指定主体的规则，用 `DELETE /api/v1/drawers/collections/{collection_id}/grants/{grant_id}` 撤销。管理者须在同一租户内拥有父抽屉邀人权限和分类查看权限。规则的有效期可设为 1 至 3650 天，也可长期有效。Agent 写操作另须有效的 `member:manage_owned` Web 委托及抽屉范围。变更递增抽屉 ACL 版本并写审计。
4. **单文件点对点临时分享（`AssetShare`）**：
   - 支持针对单个文件（`asset_id`）向特定公司员工发起点对点只读预览/下载临时授权（可设过期天数，无需把对方拉进整个抽屉）。

| 抽屉基础角色 | 浏览目录/Wiki | 在线预览 | 下载原文件 | 上传/新建分类/触发编译 | 修改他人文件/回滚 | 邀请/踢人/改配额/批申请 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`owner`（抽屉主）** | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| **`maintainer`（抽屉协管）** | ✅ | ✅ | ✅ | ✅ | ✅ | ✅（除解散/踢 Owner） |
| **`editor`（协作者）** | ✅ | ✅ | ✅（可微调禁下） | ✅ | 仅自己或按抽屉策略 | ❌ |
| **`viewer_download`（可读可下）** | ✅ | ✅ | ✅ | ❌ | ❌ | ❌ |
| **`viewer_preview`（仅在线预览）** | ✅ | ✅（叠加水印） | ❌（禁下载原件） | ❌ | ❌ | ❌ |

> **撤销授权与部门调动**：主动移除 `DrawerGrant` 时，同一事务撤销该抽屉内同一主体的所有分类放行、保留阻止规则、递增 `acl_version` 并写审计。成员和分类的授权管理接口只接受当前租户的主体，写入与撤销在同一抽屉的事务行锁下执行。个人移除通知使用 `drawer.member_revoked`。提交后，员工及其 Agent 的新请求不再继承已移除的授权。公开策略、仍有效的其他主体授权和个人 Web 单文件分享各自独立。部门调动与到期分别以当前主体关系和规则有效期计算。

---

## 2. 灵活的抽屉开放与申请审批流

### 2.1 三种典型开放模式
1. **免审直看模式（如公共通知/公共图库大抽屉）**：
   - 设为 `visibility=org_open` + `join_policy=auto_join`，默认赋予公司全体员工 `viewer_download`（或 `viewer_preview`）权限；新员工入职即看，无需任何人审批。
2. **申请-审批模式（如涉密公共客户库、两人共享抽屉）**：
   - 非成员可看到抽屉名称与介绍（或通过分享链接访问），提交申请单 `AccessRequest`（注明：申请理由、期望权限级别、期望有效期，支持通过 Web 或个人 AI Agent 发起）。
   - 审批路由：
     - 协同抽屉 -> 路由给该抽屉的 `owner` / `maintainer`；
     - 公司/部门公共大抽屉 -> 路由给所辖 `sub_admin`（分监管）和/或 `super_admin`（总监管）。
3. **纯邀请制（私密协同）**：
   - 外人不可搜索发现该抽屉，只能由 Owner/Maintainer 主动邀请加入。

### 2.2 公共大抽屉审批流（按抽屉策略自由组合）
每个公共大抽屉与子分类可独立配置两套正交流程：
1. **审批层级流转（`governance_mode`）**：
   - `none`（免审直通）：无需监管审批即可查看或投递；
   - `single_tier`（单级审批）：所辖**分监管**或**总监管**任一审批通过即生效，兼顾响应效率；
   - `two_tier`（两级串联审批）：必须先经过**分监管初审通过**，再流转给**总监管终审通过**才生效；且总监管永远保留对分监管单据的**一键撤回与兜底改判权**。
2. **投递内容发布时机（`publish_policy`）**：
   - `auto_publish`（免审直发）：投递立即生效、编入公共 Wiki 并广播通知（保留 Git 提交日志，监管可随时一键撤回/移分类）。
   - `post_audit`（先入后审）：先可见可用，同时在监管队列挂“待确认”标签，监管确认归类准确即消单。
   - `pre_audit`（先审后入）：投递后进入**候选区（Candidate / PR 状态）**，AI 先行做好预分类、查重和摘要预览，但**暂不对其他全员公开**；按上述 `single_tier / two_tier` 审批通过后（Web 点击或对话式让 AI 审批通过），正式合入主干、写入公共 Wiki 并触发全员订阅通知。

---

## 3. 核心安全创新：Web 确认式 AI 委托授权网关（AI Delegation Engine）

为了同时做到**“能力全部可以给到 AI，用起来极度省心（比如超管在微信一句话就批准入库或访问申请）”**与**“安全权限不失控（必须用户在 Web 页面明确勾选确认才开放给 AI）”**，系统设计专用的 **AI 委托授权引擎**。

### 3.1 核心设计原则
1. **默认最小权限（Fail-Closed）**：
   - 员工在 Web 生成一把给外部 Agent 用的 Agent Token 时，**默认几乎没有高权限能力**（或仅允许只读检索，绝不默认开放审批、踢人、删除、大额划拨）。
   - 所有能力必须由员工本人在 Web 页面的**【AI Agent 授权管理台】**逐项勾选、查看风险提示并点击**【确认开放】**后，才会写入 `AgentDelegationGrant`。
2. **三重交叉校验（缺一不可）**：
   每次 MCP Tool 或 Agent API 请求到达网关时，执行严格的交集校验：
   $$\text{Effective Permission} = \text{User Own Permission (RBAC/ReBAC)} \;\cap\; \text{Web-Confirmed Agent Scopes} \;\cap\; \text{Policy Guardrails}$$
   - **例 1（防越权）**：哪怕用户在 Web 给自己的 Agent 勾选了“审批公共大抽屉”，如果该用户本身不是总监管/分监管，第 1 层就拒绝。
   - **例 2（防未授权代操）**：超管王总本身有审批全公司抽屉的权力，但如果王总在 Web 授权台**没有勾选开放** `access_request:approve` 给自己的 Hermes Token，则他的 Hermes 只能帮他**汇报“有人申请”**，绝不能替他点通过——必须王总去 Web 确认开放该权限（或去 Web 亲自点同意）。
3. **极高危护栏与常规免回浏览器执行原则**：
   - **常规已授权能力直接生效**：只要用户在 Web 授权台勾选开放了对应能力（含检索、传文件、建协同抽屉、**审批他人加入申请**、入库审批、踢除普通成员等），用户在微信/飞书向自己的 Agent 下达明确指令后，系统**直接执行生效，无需再打开浏览器确认**。
   - **极高危毁灭性操作可选护栏**：针对 `file:delete_permanent`、解散包含多人数据的协同抽屉、批量变更超管权限等极高危能力，默认关闭；即便在 Web 开启，也可附加**单次限额**（如单日最多自动审批 20 次、单次划拨 ≤ 2GB）或**对话二次口令**防 AI 幻觉误删。

### 3.2 可独立勾选开放的 AI 能力清单（Capability Scopes）

| 能力域 | Scope 标识 | 说明 | 风险等级 | 默认状态 |
| :--- | :--- | :--- | :---: | :---: |
| **知识与文件检索** | `kb:search`, `file:read` | 搜索并读取本人有权限抽屉的 Wiki 与文件文本摘要 | 低 | 建议开启（需Web确认） |
| **原文件获取** | `file:download_url` | 生成原文件临时下载链接发给用户 | 中 | 需 Web 显式勾选 |
| **上传与个人归档** | `file:upload_personal`, `collection:manage` | 上传文件至个人抽屉并自动建/改分类与 Wiki | 中 | 需 Web 显式勾选 |
| **向公共大抽屉投递** | `file:submit_public` | 代表用户向公共大抽屉提交/分享文件 | 中 | 需 Web 显式勾选 |
| **申请加入抽屉** | `access:request_join` | 代表用户提交加入可发现且开放申请的抽屉请求；按目标抽屉白名单约束 | 中 | 默认关闭，需 Web 显式勾选 |
| **配额划拨与建协同抽屉** | `drawer:create_collab` | 从个人主池划拨空间创建协同抽屉（可配单次上限如 `≤1GB`） | 中高 | 默认关闭，需 Web 勾选 |
| **协同/共享抽屉审批** | `access:approve_owned` | 代用户批准/拒绝别人加入用户名下抽屉（如 1G 协同空间）的申请 | 中高 | 默认关闭，需 Web 勾选 |
| **成员管理（邀请/踢除）** | `member:manage_owned` | 代用户邀请新成员或踢除其名下协同抽屉成员 | 高 | 默认关闭，需 Web 勾选 |
| **监管审批（分/总监管专属）** | `governance:approve_access`, `governance:approve_content` | **超管/分监管专属**：代为通过公共大抽屉访问申请、审核公共入库候选单 | 高 | 默认关闭，需 Web 勾选 |
| **高危销毁操作** | `file:delete`, `drawer:dissolve` | 软删除/销毁文件或解散协同抽屉 | 极高 | 默认强禁用（可设二次口令） |

### 3.3 对话式远程审批端到端链路（零浏览器完成审批）

以**超管用自己的 Hermes Agent 在微信审批“张三申请看核心客户大抽屉”**为例：
1. **前置**：超管已在公司 Web 页的【AI 授权台】确认勾选开放 `governance:approve_access` 给自己的 Hermes Token（可限定作用域：仅限非涉密/指定大抽屉，或全量）。
2. **触发**：张三提交加入申请 -> 公司系统写入 `AccessRequest(pending)` -> 事件总线推送给超管的 Hermes Agent（通过 SSE 长连接或 Webhook）。
3. **触达**：超管的 Hermes 在微信给超管发消息：
   > “【待审批】员工 **张三（华南销售）** 申请加入 **《核心客户资源大抽屉》**（权限：仅在线预览，理由：跟进 Q4 渠道合作）。是否通过？”
4. **对话决策**：超管在手机微信直接回复 Hermes：
   > “通过，有效期设 30 天。”
5. **鉴权执行**：超管的 Hermes 调用 MCP 工具 `governance_decide_access_request(request_id, decision="approve", role="viewer_preview", expires_days=30)`：
   - 网关验证超管身份 + Web 授权列表包含 `governance:approve_access` -> **立即执行批准**！
6. **闭环与双审计**：
   - 张三及张三的 Agent 秒级收到“申请已通过”通知并立刻获得访问与检索权限；
   - 审计日志永久记入：`操作人=超管, 渠道=MCP(Hermes), 使用授权单=Grant#108, 动作=批准张三加入核心客户大抽屉(viewer_preview, 30天)`。
   - **员工自己的 `1G` 协同空间同理**：一旦用户在 Web 授权开启 `access:approve_owned`，任何人申请查看该 `1G` 空间，用户只需跟自己的微信/飞书 Agent 说一句“同意”，即刻放行！

## v3 快问与通道隔离

站内快问与 Web 对话直接以当前登录员工的实时身份执行（`web_session`）：快问不借用个人密钥；挂载助手校验归属/分配、启用状态、角色匹配、`allowed_scopes` 含 `file:read`，再取当前抽屉及子分类 ACL 的交集，不再借服务令牌查 `AgentDelegationGrant`（外部 Agent Token 调 MCP/API 仍走三重委托校验）。历史回答展示前重新验证全部引用，失权后隐藏整条回答。每轮仅将本次命中的资料交给符合抽屉隐私策略的模型。群聊只经通道绑定的 MCP 上下文，不提供通用问答代理。

### 组织与通道权限

只有总监管能创建总监管或租户管理员。租户管理员沿用后台角色模板，不能借组织管理权限提升自己的权限。助手的定时委托要求通道、指定助手、有效的 Web 授权和当前用户的可读抽屉相交。群聊不得使用个人抽屉。飞书桥只接受中枢为当前挂载签发且摘要匹配的凭据。

### 服务间认证与机器令牌分类（2027-01-01）

服务间认证只保留一套共享密钥：`INTERNAL_SERVICE_TOKEN` + 请求头 `X-Service-Token`（Kernel、Harness 桥、业务服务、`integrations/hermes-drawer-hub`、`scripts/hermes-service` 统一使用 `secrets.compare_digest` 常数时间比较；`main.py` 的浏览器 CORS 不再放行 `X-Service-Token`）。`HERMES_RUNTIME_URL` 仅作 AppArmor 拆分路由地址保留；`X-Mount-ID` 与 `X-Token-Hash` 是挂载防串台/防旧令牌接管的绑定指纹，不是第二套服务密钥，不要当认证头删改。`collab` / `space_chat` 的 `is_service_call` 语义与 `/internal/harness/model-config` 的“服务凭证 + 用户 Bearer”双校验保持不变。

`AgentToken.token_kind` 自 2027-01-01 起把机器令牌显式分为 `user_agent`（普通外部 Agent / MCP）与 `mount_runtime`（组织群挂载专用），创建后严格不可变（DB `CHECK` 约束；`POST /api/v1/agents/tokens` 仅 `super_admin` 可签发 `mount_runtime` 否则 403；`POST /api/v1/stewards/mounts` 只接受 `mount_runtime` 且未占用的令牌，绝不改写 `token_kind`）。路由默认依赖 `get_current_principal` 自动拒绝 `mount_runtime`（403 + `steward.restricted_route` 审计），仅 MCP、SSE 通知、Steward 运行时/授权人格、通道运行时等显式声明依赖的入口放行；已删除 `RESTRICTED_MOUNT_ENDPOINTS` 函数名白名单。Web 真人聊天不再查 `AgentDelegationGrant`，但外部 Agent Token（`user_agent`）调 API/MCP 仍严格执行三重委托校验。

下游业务服务（`massage_store`）每次业务请求只调用一次 `POST /api/v1/internal/biz/context` 聚合加载用户、权限、可访问抽屉与委托 `grant_id`，请求内复用且零缓存以保证即时撤权；旧的 `/internal/biz/authorize`、`/internal/biz/accessible-drawers` 已删除，`auth_mode` 统一由 Kernel `app/core/auth_modes.py` 的 `AuthMode` 枚举提供。

### 全能助手的个人授权和资源上限

向导、克隆、组织挂载都在同一租户行锁内检查租户总数和当前用户持有的 owner 分配数。租户设置 max_assistants_per_user 默认 3，0 禁止新增，删除后释放。
只有个人私聊可按已确认的 assistant:memory 和 assistant:skills 分别启用 Hermes 原生记忆与技能工具。执行器只持久挂载本次获准的目录，群聊用临时目录。模型入口只接受已授权工具名，固定服务端定义。调度唤醒不挂载私人状态或开放写工具。插件内部接口要求服务鉴权、挂载令牌摘要、租户与通道绑定，缺失执行环境时关闭相关能力。工位仅主人可检查和清除私有状态、停止本人提醒。

工位记忆的唯一数据源为授权助手的 Hermes MemoryStore。0015 删除旧数据库便签列，迁移遇到已有便签时中止以免丢失用户资料。技能与记忆不进入克隆包，管理 API 只允许同租户主人，审计只记录操作和不含原文的条目标识。连接失败时不得在数据库另存本地副本。

### v3 同步、检索与工作区模式

- Agent 每次授权复核同时检查令牌归属、有效期、启用状态和 Web 确认。搜索、引用和下载不继承监管穿透票据、个人分享或 AI 禁用抽屉权限，响应不发放用户签名链接。
- 代用户提交加入抽屉申请使用独立 `access:request_join` Web 委托授权。授权台可单独开启并选择已访问或可发现的目标抽屉白名单。知识检索授权不隐含申请权限。MCP 工具描述会展示所需 scope。
- 待审申请在 SQL 中限定当前租户、有效抽屉和可见范围。员工只能看到自己的申请及本人可审批抽屉中的待审项；Agent 另须对审批目标具有相应 Web 委托和抽屉白名单。
- Git 同步初始化读取 `GET /drawers/{id}/sync-policy`，独立要求 `file:read` 与 `file:download_url`，复用两项委托共同约束的抽屉白名单，并通过用户角色和 SQL ACL 确认抽屉当前可见；不依赖通用抽屉发现的 `kb:search`。清单只返回当前抽屉 ID 和发布策略。文件清单仍使用 `GET /drawers/{id}/assets?sync=true`，同时要求 `file:read` 和 `file:download_url`，仅返回 SQL 筛选的已发布可下载文件。提交待审期间停止同步，恢复发布后才可继续。
- 跨抽屉移动同时记录源与目标授权，已发布切片随资产在同一事务更新位置，待审时删除切片。目标可见范围内已有相同内容时提示合并，不自动删版本。
- 个人版 / `workspace_mode` 已于 2026-12-30 废除并删除（W1 已完成；员工私有空间 `drawer_type="personal"` 保留）。

### v3 外部接入与模式
授权台按能力独立保留抽屉白名单、精确字节上限与二次确认要求。空白名单拒绝全部，只有主动选择全部可访问抽屉才能解除限制。外部只读任务要求同一抽屉同时开放 harness:run 和 kb:search。
（原 `PUT /api/v1/system/workspace-mode` 接口已在 W1 删除。）

后台总览仅向 Web 超管开放。GET /api/v1/system/overview 在 SQL 中限定当前租户，返回已配置模型数、启用且未删除的 Hermes 挂载数、近 24 小时创建的已发送和失败投递数。没有投递样本时不计算成功率。待审列表沿用当前账号的审批接口和权限边界。官方 Dashboard 仅提供本机回环隧道入口，不代理凭据。

### 助手能力与移动契约

桥在临时沙盒执行 Hermes 启动检查，分别检查 MCP 客户端、原生记忆和技能管理。中枢只显示已通过检查且在挂载工具清单中有完整实现的能力。能力指示不授予权限，每次调用继续检查 Web 委托、绑定与角色。MCP 的 asset_move 在移动请求体以外必须提供 asset_id。doc_read 同时返回获准访问的当前 drawer_id，供提交移动时校验来源。

### 跨抽屉投递与来源可见性

投递预检和复制均要求源文件允许下载、目标允许上传。Agent 需要源抽屉的读取与下载授权、目标抽屉的读取与对应写入授权。查重只查询本人能看的已发布文件或本人可见投稿。合并升版、同内容调整分类和接力升版都必须能编辑原目标。单文件分享列表限本人 Web 会话。血缘保留不可变来源与关联，受限节点的名称、版本和创建人由 SQL 遮罩，Agent 查询不附带接力会话。
