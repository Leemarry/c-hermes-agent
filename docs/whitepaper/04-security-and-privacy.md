# 第 04 章 · 安全与隐私红线（三层版，不可违背）

> 状态：现行规范 ｜ 权威依据：[白皮书目录](./README.md) ｜ 最后对齐：2027-01-02
> 开发守则里的同一条红线见 [`AGENTS.md`](../../AGENTS.md) §3；两处冲突时以本章为准并同步修 AGENTS。

## 4.1 十条红线

1. **Fail-Closed 与撤权瞬时失效**：任何文件列表、下载、Wiki、关键词 / 向量检索、统一对话，**必须在数据库查询层显式绑定当前主体的实时 `drawer_id` 与子分类 ACL**；禁止内存后过滤，禁止无 ACL 的全局向量表。踢出成员 / 小组、调离部门、停用账号后，本人及其名下所有 Agent Token 的读取、检索、事件订阅毫秒级失效。
2. **AI 权限委托三重校验（Web 显式确认）**：所有 Agent Token（MCP / API）动作必须同时校验：① 用户本人实时权能；② 用户在 Web 授权台显式勾选且未吊销的 `AgentDelegationGrant`（含抽屉白名单 / 额度上限）；③ 高危写操作保护。禁止助手自改授权、密钥、通知偏好或 RBAC 申请。
3. **隐私模式数据出口闸门**（在底座**返回数据的那一刻**执行，Harness 说了不算）：详见 4.2。
4. **不可变 `origin_id` 与版本可回溯**：文件初次进入系统分配不可变 `origin_id`；复制、移动、改版、归档、派生 Wiki 页必须继承 `origin_id` 并记录 `parent_asset_id`；原始文件按版本快照存储，覆盖 / 修改只产生新版本（`AssetVersion`）与 Diff，支持回滚。
5. **Append-Only 双署名审计**：审计表只增不删；Agent 动作同时记录 `actor_user_id` + `agent_token_id`（或外部客户端标识）+ `delegation_grant_id`。
6. **三层隔离铁律**：
   - Kernel 禁止静态 import `harness/` 或 `biz/`；Kernel 源码禁止出现行业业务词；
   - 删除 `harness/` 与 `biz/` 后，Kernel 仍能构建、启动并通过全部底座测试；
   - 业务服务统一 `biz_<短名>_` 表前缀（前缀在 `module.yaml` 声明）与独立迁移表，**禁止修改底座表**；禁止跨服务数据库外键 / Join；
   - 业务服务与 Harness 只能通过 REST / MCP / SSE / Webhook 访问底座，并使用底座签发的凭证；
   - 业务 Agent 的 prompt / skills / 工具声明归业务服务，运行时交 Harness，权限仍由底座校验。
7. **私有空间绝对隔离**：`drawer_type=personal` 永不进群聊、不被公司共享助手 / 业务服务读取；助手记忆仅主人与对应挂载可见。
8. **密钥与 SSRF 防护**：API Key 加密存储、永不回显、日志脱敏；非 `admin.models.manage` 禁探内网 / 环回地址；换 `base_url` 禁复用旧 Key。
9. **红线权限不可下放**：`admin.models.manage`、`admin.rbac.manage` 永远锁在 `NON_DELEGATABLE_KEYS`。
10. **白盒优先（UI Parity）**：凡是 AI / MCP 可执行的核心管理或知识操作，Web 必须能看到结果、来源、变动记录与人工覆盖入口。

### 4.1.1 2027-01-02 补充硬约束（压缩、云端检索与多员工沙盒隔离）

- **（补入 4.1 第 1 条 / 第 3 条细则）压缩状态与云端检索不得绕过实时权限与隐私闸门**：
  - 凡由薄调度壳维护的超长会话结构化压缩状态卡与跨文档台账，每轮组装上下文前必须经 Kernel 实时核验当前主体的 ACL、空间隐私模式与文档最新版本号；成员被撤权或空间切为 `disabled` 时相关缓存条目须瞬时剥离，文档升版时须自动标旧并触发重读新版，严禁借助历史摘要绕过实时权限。
  - 云端向量（Embedding）与精排（Rerank）API 仅可作用于 `cloud_allowed` 空间；`local_only` 空间仅允许 `is_local_private=True` 的内网私有向量/精排模型处理，未配置私有模型时自动降级为本地非模型检索；`disabled` 空间严禁任何模型参与检索或压缩。
- **（补入 4.1 第 7 条细则）多员工沙盒隔离与个人长期记忆边界**：
  - 多员工共享执行节点必须满足按轮瞬时隔离：独立磁盘目录物理隔离、非 root 去特权、独立进程与网络命名空间（`--unshare-net` 物理断内网）、公网专用防 SSRF 出口代理与单沙盒 cgroups 资源硬上限；未通过安全隔离探针不得降级裸跑。
  - 个人长期记忆与工作区严格按 `(tenant_id, assistant_id)` 物理隔离，仅主人及对应助手三端合一可见且网页工作台白盒可管，永不进入公共群聊、永不跨用户串号、永不暴露给业务服务；团队与项目知识沉淀统一写入底座空间文件与 Wiki，受空间 ACL 治理。
- **（补入 4.1 第 1 / 2 / 5 / 7 条细则）协作任务 AI 按负责人最小权限执行与禁自审**：
  - 协作空间 AI 任务必须绑定明确真人负责人；无论由本人点击、整目标一键开跑还是上游自动接力触发，检索、读文件、回存产物与沙盒挂载均按**任务负责人**的实时 SQL ACL（含子目录限制）、隐私出口闸门及对应助手显式授权范围执行，严禁借用触发者或上游的高权限，审计同时留存负责人与触发者。
  - AI 执行产物只能转入待确认状态；验收通过强制要求真人 Web 会话，严禁外部 Agent Token、内部服务凭证或自动流程自审通过。
  - 个人私有盘开关默认关闭；用户对其本人专属个人助手显式勾选开启时按本人勾选生效（个人盘本身仍永不建群、不被他人、公司共享助手或行业业务服务读取）。

## 4.2 隐私模式数据出口闸门（大白话版）

空间 `ai_privacy_mode` 三档（`drawers.ai_privacy_mode`，默认 `cloud_allowed`）：

| 档位 | 谁能读正文 | 谁能调模型 | 员工本人 |
| --- | --- | --- | --- |
| `cloud_allowed` | 按正常 ACL 授权的 Harness / 业务服务 | 平台模型池任意合规模型 | 正常使用 |
| `local_only` | 只允许底座认可的本地私有模型 Harness 读正文（`is_local_private=True` 且无外部自定义 `base_url` 绕过） | 仅本地私有模型；云端 / BYO 只拿元数据或被拒 | 正常使用 |
| `disabled` | 不向任何 LLM 型 Agent 返回正文（MCP 工具与 `agent_token` 文件接口直接拒绝或只给元数据） | 模型不参与该空间内容 | 可在 Web 做关键词检索与人工查看 |

- **混合多空间查询**按最严模式降级：`disabled` > `local_only` > `cloud_allowed`；
- **平台自带 Harness** 的模型从平台模型池解析，底座知道其是否本地；**BYO 客户端**默认只能读 `cloud_allowed` 空间，`local_only` 须先登记为本地模型接入；
- 判断权永远在底座（**底座知道“调用方是谁、用的模型在哪跑”**），不能交给 Harness 自报。

## 4.3 当前代码里的隐私逻辑（改造起点，保持有效）

- `drawers.ai_privacy_mode` 字段三档，默认 `cloud_allowed`；
- `backend/app/services/ai_client.py::resolve_model_provider`：`disabled` 返回 `None` 不调模型；`local_only` 只挑 `is_local_private=True` 的 provider；`cloud_allowed` 按槽位正常选；
- `backend/app/services/ask_ai_service.py::answer_once`：混合空间取最严模式；含 `disabled` 不调模型只返回检索摘录；含 `local_only` 而模型非本地 → 退化为摘录；
- `backend/app/services/search_service.py::federated_hybrid_search`：查询改写 / 向量化按最严模式决定是否可用模型；
- `backend/app/api/routes/stewards.py`（运行时）：上下文含 `local_only` 且模型非本地 → 403；有私人记忆 / 技能扩展槽时只允许本地模型；
- `backend/app/api/routes/mcp.py`（`harness_task_run`）与 `backend/app/api/routes/assets.py`：`agent_token` 访问 `disabled` 空间 → 403；
- `backend/app/services/steward_runtime_service.py::uses_private_provider`：`is_local_private` 判定须无外部 `base_url` 覆盖。

**拆分后新增要求**：底座 MCP / 资产接口必须识别调用方 Harness 的「模型信任级别」（平台自带 Harness 由模型池配置判定；BYO 登记接入），并按上表执行；不得把判断权交给 Harness 自报。
