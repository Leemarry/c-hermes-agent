# 开发 31 · 薄调度壳 + 四端满血开源 Hermes + 200 人并发扩容 + 千万级底座检索与权限精简（最终蓝图）

> **状态**：白皮书 3 条原则已落笔至 `docs/whitepaper/{03,04,09}.md`（v5.3）；M1 / M2 / M3 全部代码、迁移、本机 `qwen3.7` 加密配置、最小行为锁与 13 档全量回归（`PASS=13 FAIL=0 SKIP=0`）已于 2027-01-02 完成验收
> **日期**：2027-01-02（最终修订定案）｜ **上位依据**：[白皮书目录](../whitepaper/README.md)、[AGENTS.md](../../AGENTS.md)
> **关联文档**：[开发 03 · 权限/治理/AI 委托](./03-permissions-governance-delegation.md)｜[开发 04 · 入库/Wiki/联邦检索](./04-ingest-wiki-retrieval.md)｜[开发 10 · 三层独立化计划](./10-three-layer-independence-cleanup-plan.md)｜[开发 16 · Hermes 满血能力与安全沙盒](./16-hermes-full-capabilities-and-isolation-plan.md)｜[开发 25 · 功能锁台账](./25-feature-locks.md)

---

## 0. 文档定位与最终拍板结论汇总（2027-01-02）

本文档综合 2027-01-02 全部架构复盘与边界拍板，作为下一阶段（M1 / M2 / M3）施工与白皮书修订的唯一工程蓝图：

1. **战略定调（不重造轮子，先全线用开源满血栈）**：
   - **现阶段绝不自研重型 Agent 执行引擎**，全面复用开源 **`Hermes Agent`**（`vendor/hermes-agent` 原版只读挂入、零魔改）扛起全部重型执行能力（长期记忆 `memory`、技能生态 `skills`、定时任务 `cronjob`、持久 `/workspace` 云电脑沙盒、终端 `terminal`、跑代码/改图/脚本 `code_execution`、搜公网禁内网、飞书/个人微信回传文件）。
   - **自研完整执行引擎明确留至大后期**，现阶段仅在薄调度壳保留可插拔适配协议，未来可平滑切换。
2. **彻底终结“微信强、网页弱”的割裂（三端合一 + 协作满血）**：
   - **「我的助手」（网页 = 飞书 = 个人微信，三端完全合一）+「协作空间 AI 干活」100% 统一走满血开源 `Hermes Agent` 沙盒 Worker 池**，共享同一份 `<tenant>/<assistant>/{workspace,memories,skills}`，**绝不对「我的助手」做易劈叉的意图分流**（用户在飞书发图让修图，回到网页打开「我的助手」依然记得且文件在同一个工作区）。
3. **两车道清晰边界 + 为后期「快问」预留云电脑扩展口**：
   - **现阶段**：网页 **「快问」** 走零沙盒**快车道**（纯异步协程，单机 500–1000 并发；只读、零跨会话个人记忆、零写权限，专攻企业知识库检索 + 200 轮结构化压缩与 ACL 核验）；
   - **后期演进预留**：由于调度壳与沙盒池采用统一路由契约，**后期若需让网页「快问」接入轻量云电脑做记事本/轻文件整理**，仅需按需路由至**无状态一次性临时沙盒**（继续保持零跨会话个人记忆、写入企业空间须走正常授权），无需推倒重来。
4. **多员工高并发隔离（稳扛 80–200 人同时干活）**：
   - 严禁“一员工一常驻容器”；沿用并升级 **「单服务共享 + 按轮瞬时 `bwrap` 隔离沙盒」**，叠加 **Redis 公平队列 + 单沙盒 cgroups 硬上限 + 共享存储（NAS/MinIO）与 Redis 分布式锁无状态多机 Worker 横扩 + 模型池多 Key 轮询**，从 10 人单机平滑横扩至 200 人同一秒全员重度并发。
5. **千万级知识库索引 100% 归底座 Kernel（全可插拔）**：
   - 知识索引绝不放进开源执行引擎；由 Kernel 抽象 `SearchBackend`（PG 固定维度 HNSW + 中文 BM25 ↔ 千万级一键切 Qdrant / OpenSearch / Milvus，强制前置过滤 ACL）并暴露 **5 个受隐私闸门保护的只读 MCP 工具**，同时喂给满血 Hermes 与网页快问。
   - 向量与精排双轨演进：**阶段一先接 API**（`qwen3.7-text-embedding` + `qwen3.7-text-rerank`，仅服务 `cloud_allowed`，`local_only`/`disabled` 严禁发往外部 API；凭据仅加密存入模型管理台，绝不入代码文档）；**阶段二切生产 GPU 服务器 / 本机 4060 8G 私有推理**（`BGE-M3` + `BGE-Reranker-v2-m3`，`is_local_private=True`）。
6. **权限交互精简（零削弱安全红线）**：
   - 空间成员授权（只读 / 协作 / 管理）与 AI 助手授权（只读顾问 / 日常协作 / 管理助理）统一收口为**「高频三大块一勾即用 + 折叠高级微调」**，底层原子 ACL、SQL 实时校验与审计红线零退让。
7. **三层与独立业务服务绝对隔离**：
   - 独立企业业务服务（如按摩门店）继续保持独立进程、独立数据库与独立页面，严禁携带底座或调度层代码。

---

## 1. 四层清晰分工、不重造轮子边界与可插拔契约

### 1.1 四层职责与防膨胀红线

| 层次 | 定位 | 负责什么（只做不可替代的事） | 明确不干什么（防越界/防重造） |
| --- | --- | --- | --- |
| **① 企业底座 `Kernel`** | **唯一数据、权限与千万级知识索引护城河** | 租户/空间/文件/版本/`origin_id`；SQL 层实时 ACL 与隐私出口闸门；**千万级可插拔混合检索索引**（`SearchBackend` + 双轨向量/精排）与 **5 个只读 MCP 工具**；实时引用核验接口 `validate-refs`；权限三档与双署名只增审计 | 不跑对话循环；不塞行业业务词；不依赖 `harness/` 或 `business-services/` 源码 |
| **② 平台薄调度壳 `harness/`** | **永远保持极薄！只做“包工头 + 安全压缩阀 + 协议路由器”** | 1. 团队多任务 DAG 编排（并发池、审批暂停、打回重跑、验收自动接力）；<br>2. 网页统一入口与两车道路由（快问走快车道；我的助手与协作干活派单给满血 Hermes 池）；<br>3. **200 轮跨多文档结构化压缩 + 工具载荷脱壳 + 每轮开窗前调 Kernel `validate-refs` 核验 ACL 与版本**；<br>4. 可插拔 `ExecutionEngineAdapter` 协议（当前默认对接开源 Hermes，大后期可换自研/其他引擎） | **不自研重造**终端、代码沙盒、Skill 生态、定时执行器、大而全个人记忆引擎 |
| **③ 开源满血执行栈 `Hermes Agent`**（经 `integrations/hermes-drawer-hub` 外套安全壳） | **真正干重活的超级员工引擎（原版只读挂入、零魔改）** | 原生扛起：**个人长期记忆（`memory`，网页工作台白盒读写）、技能生态（`skills`）、定时任务（`cronjob` + 底座验权队列）、持久 `/workspace` 云电脑（`bwrap` 隔离 + 终端 + 写代码/改图/跑脚本 + 搜公网禁内网 + 文件回传）、飞书/个人微信通道**；通过 MCP 挂载底座 5 个千万级检索工具 | 不修改原版开源源码；不直连底座库；不判企业 ACL；物理断内网不可达公司内部服务 |
| **④ 独立企业业务服务** | **每行业独立生命体** | 行业独立库/页面/规则/业务 Agent 提示词与工具声明，仅经 REST/MCP/SSE/Webhook 协同 | 绝不写底座表；绝不携带 Kernel/Harness/Hermes 代码 |

### 1.2 核心架构与双车道总览图

```text
┌──────────────────────────────────────────────────────────────────────────────┐
│                 Web Console（对话/协作/工作台） ｜ 飞书 ｜ 个人微信            │
└───────────────────┬───────────────────────────────────────┬──────────────────┘
                    │                                       │
          【快车道：网页快问】                 【满血执行道：我的助手(三端合一)+协作干活】
       (只读/零个人记忆/单机500~1000并发)          (写代码/改图/TXT/记忆/Skill/定时/搜网)
                    │                                       │
                    ▼                                       ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                 ② 平台薄调度壳 harness/（端口 8200，保持极薄）                 │
│  ┌──────────────────────────┐    ┌────────────────────────────────────────┐  │
│  │ 快问轻异步引擎            │    │ 团队协作包工头(LangGraph DAG/接力) +    │  │
│  │ + 200轮结构化压缩安全壳   │    │ 200轮结构化压缩安全壳 + Redis公平队列   │  │
│  └────────────┬─────────────┘    └───────────────────┬────────────────────┘  │
│               │  (后期预留：快问按需挂载              │  ExecutionEngineAdapter │
│               │   无状态一次性临时沙盒 - - - - - ->) │  (默认 Hermes 适配器)    │
└───────────────┼──────────────────────────────────────┼───────────────────────┘
                │                                      ▼
                │                    ┌─────────────────────────────────────────┐
                │                    │ ③ 开源 Hermes Agent 无状态 Worker 集群   │
                │                    │  单服务共享 + 按轮瞬时 bwrap 沙盒(cgroups)│
                │                    │  共享存储(NAS/MinIO) + Redis 分布式锁    │
                │                    │  原版 /opt/hermes 只读挂入 · 零魔改      │
                │                    │  hub.sock(MCP) + egress.sock(仅公网)     │
                │                    └────────────────────┬────────────────────┘
                │                                         │
                ▼  5个只读检索工具 + validate-refs 核验    ▼  MCP(5个只读检索工具+写空间)
┌──────────────────────────────────────────────────────────────────────────────┐
│                   ① 企业底座 Kernel（唯一数据、权限与千万级索引）              │
│   SQL 层实时 ACL ｜ ai_privacy_mode 出口闸门 ｜ 权限三大块+高级微调 ｜ 审计    │
│   ┌───────────────────────────────────────────────────────────────────────┐  │
│   │ 可插拔检索层：SearchBackend + EmbeddingProvider + RerankProvider       │  │
│   │  默认：PG (pgvector HNSW + 中文 BM25) ｜ 千万级：Qdrant/OpenSearch    │  │
│   │  模型：阶段一 API (qwen3.7) ↔ 阶段二 生产GPU/4060私有 (BGE-M3/Reranker) │  │
│   └───────────────────────────────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────────────────────┘
```

### 1.3 七大可插拔核心契约（全接口化，绝不写死）

| 契约名 | 归属层 | 默认/当前实现 | 规模化或后期替换实现 | 降级路径 |
| --- | --- | --- | --- | --- |
| `SearchBackend` | Kernel | `PgHybridSearchBackend`（PG 固定维度 HNSW + 中文 BM25） | `QdrantSearchBackend` / `OpenSearchBackend` / `MilvusSearchBackend`（前置 ACL 过滤） | 无向量时退化为纯 BM25 + 文档大纲 |
| `EmbeddingProvider` | Kernel / 模型台 | 阶段一：云端 API（`qwen3.7-text-embedding`） | 阶段二：生产 GPU / 本机 4060 私有（`BGE-M3`，`is_local_private=True`） | `disabled` / `local_only` 无本地模型自动跳过向量 |
| `RerankProvider` | Kernel / 模型台 | 阶段一：云端 API（`qwen3.7-text-rerank`） | 阶段二：生产 GPU / 本机 4060 私有（`BGE-Reranker-v2-m3`，`is_local_private=True`） | 退化为 RRF 融合排序 |
| `ExecutionEngineAdapter` | Harness | `HermesAgentAdapter`（直连满血开源 `Hermes Agent`） | 大后期自研执行引擎或其他开源 Agent 引擎适配器 | 纯只读场景走快车道 |
| `SandboxRunner` | Hermes 安全壳 | `BwrapSandboxRunner`（按轮瞬时 Linux 命名空间 + cgroups） | `GVisorDockerRunner` / `MicroVMRunner`（内核级强隔离） | 探针未通过则拒绝启动沙盒（Fail-Closed，绝不降级裸跑） |
| `StateStore` | Hermes 安全壳 | 单机：`LocalDirStateStore`（`<data_root>/<tenant>/<assistant>`） | 多机横扩：`S3MinioStateStore` / 共享 NAS（跑前同步、跑完回传） | — |
| `ContextCompactor` | Harness | `StructuredSlotCompactor`（5 槽位状态卡 + 增量合并 + ACL/版本核验） | 可按模型上限替换压缩策略模板 | `disabled` 隐私空间走本地规则抽取式降级 |

---

## 2. 企业级 200 轮跨多文档会话安全压缩壳（归薄调度壳 `harness/`）

开源引擎原生不了解企业抽屉的实时权限变动与文档版本号，因此 200 轮跨多文档会话压缩与权限/版本安全阀统一由薄调度壳 `harness/` 托管，**同时护航「网页快问」与「网页我的助手」**。

### 2.1 自适应 Token 窗口预算与双触发压缩

按当前模型的最大上下文上限动态比例分配（适配 64k / 128k / 200k）：

| 区域 | 预算占比 | 装填内容 | 溢出策略 |
| --- | :---: | --- | --- |
| **系统与工具声明** | `10%` | 助手角色约束、安全规范、可用工具 Schema、当前空间范围 | 固定常驻 |
| **个人长期记忆召回** | `5%` | 仅「我的助手」由 Hermes 原生按需注入 Top 相关记忆（「快问」恒为 `0%`） | 按相关度截断 |
| **结构化会话状态卡** | `15%` | 5 槽位 JSON 压缩状态卡（目标红线、已证结论、跨文档台账、待办、阶段脉络） | 超限仅压缩 `stage_timeline`，严禁裁剪 `goals_and_redlines` |
| **热对话窗口** | `45%` | 最近 `6–10` 轮原文 + 当前轮刚查出的文档切片 | 2 轮前工具大载荷自动脱壳；总占用 `>= 75%` 自动触发后台增量压缩 |
| **思考与输出预留** | `25%` | 预留给多步主动检索推理与回答生成 | 硬预留，禁止被历史挤占 |

- **手动触发**：用户随时在输入框执行 `/compact` 或 `/compact 保留xxx重点`，`focus` 参数作为最高保留权重传入压缩器。

### 2.2 工具大载荷自动脱壳外置

- 当前轮及前 1 轮的工具原文切片完整留在上下文中；
- 超过 2 轮的历史工具长返回自动外置到 `harness_tool_payloads` 表，对话流内仅保留 1 行紧凑引用指针（例如 `[外置载荷 ref=tp_8f2a | 文档: 01-2026Q1经营数据简报.txt (v1) 块#0~#2 | 需原文可调 read_asset_slice]`），确保单会话聊满 200 轮、跨 30 份文档也不膨胀爆窗。

### 2.3 五槽位结构化会话状态卡（JSON Schema）

```json
{
  "schema_version": 1,
  "compacted_through_message_id": "uuid",
  "compacted_turns_count": 42,
  "goals_and_redlines": [
    { "id": "g1", "text": "梳理 Q1 华东区异常并形成 Q2 预算调整建议，禁止虚构数字", "pinned": true, "turn_no": 1 }
  ],
  "verified_decisions": [
    {
      "id": "d1",
      "fact": "Q2 增长活动总预算为 36 万元",
      "source_refs": [
        { "drawer_id": "uuid", "asset_id": "uuid", "origin_id": "uuid", "version_num": 1, "chunk_range": [0, 1] }
      ],
      "turn_no": 4
    }
  ],
  "active_doc_ledger": [
    {
      "drawer_id": "uuid",
      "asset_id": "uuid",
      "origin_id": "uuid",
      "title": "02-Q2增长活动预算与风险说明.md",
      "version_num": 1,
      "purpose": "记录 Q2 渠道预算拆分、风控阈值与审批要求",
      "read_chunks": [0, 1, 2],
      "last_used_turn": 19,
      "freshness": "valid"
    }
  ],
  "open_threads": [
    { "id": "o1", "topic": "待补充华南区 3 月对比基线", "owner_hint": "待确认" }
  ],
  "stage_timeline": [
    { "turn_range": [1, 20], "summary": "完成 Q1 异常定位与 Q2 预算核对，确定优先优化客服排班。" }
  ]
}
```

### 2.4 每轮开窗前 Kernel 实时 ACL 与版本号核验铁闸

Kernel 新增内部只读接口 **`POST /internal/harness/validate-refs`**（鉴权：`X-Service-Token` + 用户 Bearer Token + 可选 `X-Harness-Key`）：
1. 每轮组装上下文前，薄调度壳将状态卡中涉及的全部 `(drawer_id, asset_id, version_num)` 一次性批量提交 Kernel 实时校验；
2. **撤权立删（Fail-Closed）**：若成员被踢、调离部门、子分类被拒、或空间切换为 `disabled` / 不满足 `local_only`，开窗前**立刻从状态卡与文档台账中剥离关联条目**，杜绝靠历史压缩缓存绕过权限；
3. **升版标旧**：若某文件已被更新至新版本（`current_version_num > ref.version_num`），自动标记 `[文档已升级至 v{M}，旧摘录已过期]`，触发模型调用 `read_asset_slice` 重读新版；
4. **`disabled` 空间降级**：涉及 `disabled` 空间时走本地规则抽取式压缩，不调用外部模型。

### 2.5 200 轮冷归档回溯（`search_session_history`）

全部 200+ 轮原始问答均落盘在 Harness PG 表并建索引；当用户在后半程追问早已被压出热窗的早期细节时，调用 `search_session_history(query, turn_range?, limit=6)` 精准捞回原话，做到热窗轻量、历史不丢。

---

## 3. 满血开源 `Hermes Agent` 四端打通与 80–200+ 人高并发架构

### 3.1 四端拉齐（彻底消灭“微信强、网页弱”的割裂）

无需改动 `vendor/hermes-agent` 任何一行源码，仅在外层安全壳做 3 项精准接线：

1. **开放全平台入口**：在 `integrations/hermes-drawer-hub/hermes_runtime.py` 的平台白名单中，在现有 `feishu_dm` / `feishu_group` / `weixin_dm` 基础上新增 **`web_dm`（网页我的助手）** 与 **`collab_task`（协作空间 AI 干活）**；
2. **三端合一共享同一份个人云电脑与长期记忆**：
   - 无论员工在**飞书、个人微信还是网页「我的助手」**发文字、发图片要求修图、写 TXT/Python 脚本或查资料，全部进入同一员工助手的隔离目录 `<tenant>/<assistant>/{workspace,memories,skills}`；
   - 网页「我的助手 → 工作台」的「私人记忆 / 技能 / 定时 / 工作区文件」直接白盒读写 Hermes 原生隔离状态（保留增删改查与审计留痕），**绝不在 `harness/` 里另建一套互不相通的假记忆库**；
3. **协作任务真干活**：
   - `harness/` 包工头继续管团队任务 DAG、并发池、审批暂停、打回重跑与自动接力；
   - 每条 AI 任务的实际执行，通过 `HermesAgentAdapter` 派单给满血 Hermes 沙盒（真跑代码、数据处理、画图、写 TXT/HTML/SVG/文档、查公网），产出文件经 `_safe_workspace_file` 安全校验后自动上传回底座对应空间（继承 `origin_id` 与版本）并挂载为任务交付物。
4. **Windows 本机开发实测策略**：
   - 利用本机 Docker Desktop 底层 WSL2 Linux 内核，在本地拉起并验证 `hermes-agent` 满血容器（严格通过 `bwrap` 探针，**绝不以 `--privileged` 或削弱宿主机隔离方式绕过**）；若在无 `bwrap` 能力的受限开发机上运行，明确向前端反馈沙盒未就绪状态并仅开放网页快问，绝不自研假大脑。

### 3.2 多用户隔离机制（为什么绝不是“一员工一个常驻容器”）

沿用并加固 [开发 16](./16-hermes-full-capabilities-and-isolation-plan.md) 经红队三账号实证通过的 **「单服务共享 + 按轮瞬时 `bwrap` 隔离沙盒」**：
- 常驻仅运行轻量的 Worker 守护进程，无人发消息时几乎零内存占用；
- 每次任务/消息到来，几十毫秒内按 `(tenant_id, assistant_id)` 拉起一次性隔离沙盒：
  - **独立目录物理隔离**：仅挂载当前助手的 `workspace/memories/skills`，其他员工目录在沙盒文件系统里根本不存在；
  - **独立非 root 虚拟 UID + 去特权**：按租户与助手哈希计算专属 UID，移除全部 Linux Capabilities（`--cap-drop ALL`）；
  - **独立进程与网络命名空间**（`--unshare-pid --unshare-net --unshare-user --unshare-ipc`）：看不到他人进程，且沙盒内无直连网卡，物理隔绝数据库 / Redis / MinIO / 内网 IP；
  - **每轮一次性安全管道**：`hub.sock`（只携带当前用户实时 ACL 与模型代理，沙盒内无真实 Token/API Key）+ `egress.sock`（强制校验 `is_global` 仅放行公网 80/443，防 302 跳转内网）；
  - **用完即毁、状态留盘**：回合结束沙盒进程秒级销毁释放内存，仅工作区与记忆留盘。

### 3.3 扛住 80–200+ 人同一秒真并发的 4 项硬核扩容设计

**真实资源账**：单个活跃 `bwrap` + `Hermes` 回合轻任务占 `150–250 MB` RAM，运行 Python/改图等重脚本峰值约 `500 MB–1 GB` RAM；80%–90% 耗时在等待上游大模型网络响应（I/O 等待），CPU 尖峰集中在 Python 启动与脚本计算。单机同步直连必然在 80–200 瞬时并发下 OOM 或打爆 CPU，必须靠以下 4 项工程稳扛：

1. **快慢车道物理分流**：
   - 网页「快问」（只读查库）走零沙盒轻异步协程，单机稳扛 **500–1000 路并发**，完全不挤占 Hermes 沙盒资源；
   - 「我的助手」（三端合一）+「协作干活」100% 走满血 Hermes 沙盒 Worker 池，不阉割、不劈叉。
2. **Redis 公平队列 + 背压槽位 + 单沙盒 Linux cgroups 硬上限**：
   - 所有沙盒执行请求经 `harness/` 投入 Redis 队列，按**员工维度公平轮转**（防单个员工狂发 20 个并发任务堵死全公司）；
   - 每台 Hermes Worker 按硬件容量配置并发槽位信号量（Semaphore），并给**每个 `bwrap` 沙盒施加 cgroups 硬上限**（默认 `1–2 vCPU / 1–2 GB RAM / 200 MB 磁盘配额`），单个异常脚本仅熔断自身回合，绝不拖垮整台机器；
   - 队列排队位次与预计等待实时推送前端可见。
3. **无状态多机 Worker 横扩（共享存储 + Redis 分布式锁）**：
   - `StateStore` 从单机 `LocalDirStateStore` 支持切换为共享存储（企业 NAS/NFS 或 `S3MinioStateStore` 跑前增量同步、跑完回传）；
   - 防同一员工并发写乱记忆的锁从单机内存 `asyncio.Lock` 升级为 **Redis 分布式锁**（`lock:assistant:{tenant}:{mount}`），不同员工可无锁分散到任意 Worker 节点真正并行执行；
   - **容量规划参考**：
     - **1 台 16C 32G Worker**：稳扛 **25–30 路**重沙盒同时执行 + **500 路**快车道 → 足够支撑 **50–100 人公司日常办公**；
     - **3 台 16C 32G Worker**：稳扛 **80 人**同一秒全员重沙盒并发；
     - **7–8 台 16C 32G（或 3–4 台 32C 64G）Worker**：稳扛 **200 人**同一秒全员重度跑代码/改图/干活；
   - **高危强隔离扩展位**：经已预留的 `SandboxRunner` 接口，高合规客户可将底层 `bwrap` 无缝替换为 `GVisorDockerRunner` 或 `MicroVMRunner`（微虚拟机内核级隔离），上层零改动。
4. **模型管理台多 Key / 多端点轮询与熔断重试**：
   - 支持同一能力槽位（`text_llm` / `embedding` / `rerank`）配置多路 API Key 或多台私有推理节点轮询分摊，避免 200 人并发撞死在单一 Key 的 `429` 限流上。

### 3.4 后期演进预留：网页「快问」按需接入轻量临时云电脑

- **现阶段**：网页「快问」严格保持零沙盒快车道、只读、零跨会话个人记忆、零写权限；
- **后期规划**：当需要网页「快问」也能顺手处理临时记事本、轻量文档整理或临时文件导出时，通过薄调度壳路由为其挂载**无状态一次性临时沙盒**（每次会话独立临时目录、用完自动清理、不绑定个人长期记忆，且若需写入企业空间仍须走常规授权流程），架构完全平滑兼容。

---

## 4. 底座 Kernel 上千万级可插拔混合检索与 5 个只读 MCP 工具

**铁律：上千万文档的知识库索引 100% 归企业底座 Kernel 拥有与治理，绝不存入开源执行引擎。**

### 4.1 入库升级：结构感知切块 + 文档骨架大纲

1. **结构感知切块（Structure-Aware Chunking）**：按 Markdown 标题层级、表格完整行组、代码函数/类边界、自然段切分；每个 `DocumentChunk.metadata_json` 记录 `section_path`、`start_line`、`end_line`、`page_num`、`chunk_index`、`has_prev`、`has_next`，支持相邻块无损续读；
2. **文档骨架大纲索引**：入库同步沉淀每份文件的标题、标签、一句话摘要、章节标题树、总块数、总行数与当前版本号。

### 4.2 `SearchBackend` 两档规模演进（严守前置 ACL 过滤）

| 规模档位 | 适用数据量 | `SearchBackend` 驱动 | 索引能力 | ACL 与隐私过滤（红线 #1） |
| --- | --- | --- | --- | --- |
| **档位 1（默认内置）** | ≤ 100 万分片 | `PgHybridSearchBackend` | 固定维度 `pgvector HNSW`（如 `1024d`）+ 中文 BM25 倒排（`pg_search` / `pgroonga`，无扩展回退分词 + `pg_trgm`）+ `(tenant_id, drawer_id)` 复合索引 | SQL `WHERE` 子句实时绑定 `tenant_id`、`allowed_drawer_ids`、`allowed_collection_ids` 与 `max_privacy_mode` |
| **档位 2（超大规模外置）** | 100 万 → 上千万文档（亿级分片） | `QdrantSearchBackend` / `OpenSearchBackend` / `MilvusSearchBackend` | 分布式 BM25 + 分布式 HNSW 向量索引 + 异步 Worker 双写切换 | **强制检索前置过滤（Pre-Filter）**：每条索引记录携带 `tenant_id`、`drawer_id`、`collection_id`、`ai_privacy_mode` 字段，查询前由 Kernel 计算 ACL 条件直接下推过滤；**严禁无 ACL 检索后内存过滤** |

### 4.3 向量与精排双轨槽位（API 先行 ↔ 后期本地/服务器私有部署）

`ai_model_providers` 统一管理 `embedding` 与新增 `rerank` 槽位（支持 `openai_compatible` / `dashscope_native` / `local_tei_vllm` 协议）：

| 阶段 | `embedding` 槽位 | `rerank` 槽位 | `is_local_private` | 隐私空间生效规则（铁律） |
| --- | --- | --- | :---: | --- |
| **阶段一（当前）** | 云端 API：`qwen3.7-text-embedding` | 云端 API：`qwen3.7-text-rerank` | `False` | 仅对 `cloud_allowed` 空间开放云端向量化、语义召回与精排；`local_only` 与 `disabled` 空间**严禁调用外部云端 API**，自动降级为本地 BM25 + SQL ACL |
| **阶段二（后期私有化）** | 生产 GPU 服务器或本机 4060 8G 私有推理：`BGE-M3`（1024 维） | 同节点私有推理：`BGE-Reranker-v2-m3` | `True` | 同时服务 `cloud_allowed` 与 `local_only` 空间（机密数据不出内网）；`disabled` 空间依然严禁模型介入 |
| **无向量/无精排降级** | 未配置或暂不可用 | 未配置或暂不可用 | — | 自动降级为 BM25 + 文档骨架大纲 + 5 工具主动检索，持续可用不报错 |

- **混合召回 + 精排流程**：BM25 稀疏 Top 50 + 向量 HNSW 稠密 Top 50 → RRF 融合 Top 30 →（若 `rerank` 可用且符合最严隐私档位）Cross-Encoder 精排输出 Top 8–12；
- **凭据安全规范**：所有 API Key 仅在运行期经模型管理台加密写入 `ai_model_providers.api_key_encrypted`，永不回显、永不入库 Git、永不写入文档或日志。

### 4.4 底座暴露的 5 个受权只读 MCP / HTTP 检索工具

Kernel 在 `/internal/harness/tools/*` 与 MCP 网关暴露 5 个受 `X-Service-Token` + SQL ACL + 隐私出口闸门 + 双署名审计四重保护的只读工具，**同时注入满血开源 Hermes 沙盒与网页快问**：

| 工具名 | 作用 | 典型价值 |
| --- | --- | --- |
| `list_catalog` | 列出有权限的空间、子分类、文件名、标签、版本号与一句话摘要 | 先看“书架全貌”，适合盘点、代码仓与大空间定位 |
| `search_hybrid` | 执行 BM25 + 向量 HNSW + RRF + Rerank 混合精排检索 | 上千万中文非结构化文档跨词语义精准定位 |
| `search_exact` | 精确子串 / 正则 / 合同号 / 金额 / 报错码 / 代码符号定位 | 精准查编号与代码符号，零语义幻觉 |
| `get_asset_outline` | 获取单份文件的章节大纲树、总块数、总行数与最新版本号 | 长文档先看目录再精读指定段落 |
| `read_asset_slice` | 按 `asset_id` + `chunk_start..chunk_end`（或 `line_start..line_end`）读原文 | **彻底消灭“文档截断所以不知道”**，支持顺着相邻块无损续读 |

- 满血 Hermes 原生具备多步工具调用推理能力，接入这 5 个企业级工具后即刻拥有上千万文档主动检索能力；网页快问在快车道通过轻量有界循环（`max_steps=6`，简单问题 1 步直出）同样享有完整主动检索能力。

---

## 5. 权限交互精简：三大块一勾即用 + 折叠高级微调

前端将日常 95% 场景收敛为一眼看懂的**三大块预设**，将细粒度规则收进默认折叠的 **「高级微调」** 面板；底层数据库表结构、SQL 层实时 ACL 过滤、AI 委托三重校验与审计红线**零变更、零削弱**。

### 5.1 空间成员授权（`web-console/src/components/DrawerWorkspace.tsx`）

| 一级三大块（默认一屏展示，单选即用） | 对应底座 `DrawerGrant.role` | 普通用户白话说明 | 折叠区「高级微调」（按需展开） |
| --- | --- | --- | --- |
| **只读** | `viewer_download` | 可看目录、在线预览、下载资料 | ① 降级为「仅在线预览（水印防下载）」(`viewer_preview`)<br>② 切换为「仅限指定子目录」(`collection_scoped`)<br>③ 子目录 `CollectionGrant` 单独放行/屏蔽覆写<br>④ 设置授权过期天数 `expires_at` |
| **协作** | `editor` | 可上传、改版编辑、在空间内使用 AI 查与协作 | ① 原子能力位微调（如允许编辑但禁止下载他人原件）<br>② 子目录 `CollectionGrant` 单独屏蔽敏感目录<br>③ 设置授权过期天数 |
| **管理** | `maintainer` | 可拉人/踢人、审批加入与内容、管理配额与空间设置 | ① 子目录审批与屏蔽覆写<br>② 过期天数（空间创建者 `owner` 依然单独标识、不可被协管踢除） |

> 回显规范：若成员含非标准微调（如 `viewer_preview` 或子目录拒绝规则），卡片高亮对应大类并附 `只读 · 已微调` 徽章，点击即可展开核对。

### 5.2 AI 助手委托授权（`AgentHubPanel.tsx` / `agentHubLogic.ts`）

| 一级三大块（默认一屏展示，一勾即用） | 自动勾选的 `SCENARIO_CARDS` | 对应底层 `AgentDelegationGrant.scope_key` | 折叠区「高级微调」（按需展开） |
| --- | --- | --- | --- |
| **只读顾问** | `lookup` + `knowledge` + `memory` | `file:read`、`kb:search`、`assistant:memory` | ① 展开全部 10 项原子场景开关逐项增减<br>② 指定允许访问的空间白名单（`constraint_json.drawer_ids`）<br>③ 划拨协同空间配额上限（`max_carve_bytes`）<br>④ 高危写操作二次口令保护（`require_passphrase`） |
| **日常协作** | 含「只读顾问」全部 + `edit` + `schedule` + `skills` | 追加 `file:upload_personal`、`assistant:schedule`、`assistant:skills` | 同上（支持在套餐基础上关闭任意单项） |
| **管理助理** | 含「日常协作」全部 + `collab` + `approve` + `submit` + `request` | 追加 `drawer:create_collab`、`access:approve_owned`、`governance:approve_access`、`governance:approve_content`、`file:submit_public`、`access:request_join` | 同上；高危写与审批保留风险提示与二次确认闸门 |

### 5.3 安全红线不变性检查清单

- **SQL 层 Fail-Closed**：所有查询仍由 `compute_user_acl_filters` 在 SQL 层执行，绝不因前端三档收口放宽后端校验；
- **红线权限永不下放**：`admin.models.manage`、`admin.rbac.manage` 永久锁在 `NON_DELEGATABLE_KEYS`，任何三档套餐均不包含；
- **Web 显式委托确认**：三档勾选保存等价于对应原子 `AgentDelegationGrant` 的 Web 显式确认，全量记入只增 `audit_logs`；
- **三层与业务隔离**：行业业务角色继续隔离在独立业务服务内，Kernel 不引入任何行业词。

---

## 6. 分期施工路线（M1 / M2 / M3）与自动化验收门禁

本蓝图定稿获批后，按 **3 个独立可验收里程碑** 顺序实施，每阶段收尾均须通过全量自动化门禁后方进入下一阶段：

| 里程碑 | 核心交付内容 | 必须新增的最小功能锁（登记至 `25-feature-locks.md`） |
| --- | --- | --- |
| **M1 · 四端拉齐满血开源 Hermes + 薄壳 200 轮 ACL 压缩与队列限额** | 1. 开放 `hermes_runtime.py` `web_dm` 与 `collab_task`，网页「我的助手」（三端合一）与协作任务全面接通满血开源 Hermes（工作台白盒读写 Hermes 记忆/Skill/定时）；<br>2. 在本机 WSL2 Docker 验证 `hermes-agent` `bwrap` 隔离跑通；<br>3. 薄调度壳 `harness/` 上线 200 轮 5 槽位结构化压缩 + 工具脱壳 + 冷归档回溯 + Kernel `POST /internal/harness/validate-refs` 实时 ACL/版本核验；<br>4. 上线 Redis 公平任务队列、Worker 并发槽位与单沙盒 Linux cgroups 硬上限。 | - 网页/飞书/协作同助手共享隔离工作区与防串号锁；<br>- 200 轮会话压缩 5 槽位完整性与脱壳锁；<br>- 成员被踢/空间切 `disabled` 后缓存条目瞬时剥离锁；<br>- 文档升 v2 后状态卡自动标 `stale` 锁；<br>- Redis 公平队列背压与 cgroups 限额行为锁。 |
| **M2 · 底座千万级可插拔混合检索 + `qwen3.7` API 双轨接入 + 5 工具 MCP 注入** | 1. Kernel 抽象 `SearchBackend` / `EmbeddingProvider` / `RerankProvider`；<br>2. 升级结构感知切块 + 文档骨架大纲 + PG 固定维度 `pgvector HNSW` + 中文 BM25；<br>3. 模型台新增 `rerank` 槽位，加密配置 `qwen3.7-text-embedding` 与 `qwen3.7-text-rerank` API，严格阻断 `local_only` / `disabled` 发往云端 API；<br>4. 暴露 5 个只读检索工具并经 MCP 注入满血 Hermes 沙盒，同时赋能网页快问多步主动检索。 | - `SearchBackend` 协议契约与前置 ACL 过滤锁；<br>- `local_only` / `disabled` 空间拦截云端向量/精排 API 回归锁；<br>- 长文截断场景经 `read_asset_slice` 自动补读准确作答锁；<br>- 满血 Hermes 与网页快问调用 5 工具的跨文档检索锁。 |
| **M3 · 权限「三大块一勾即用 + 高级微调」+ 多机横扩基座** | 1. 重构 `DrawerWorkspace.tsx` 空间成员授权三档卡片 + 折叠高级微调；<br>2. 重构 `AgentHubPanel.tsx` / `agentHubLogic.ts` AI 助手三档卡片 + 折叠高级微调；<br>3. 落地多机无状态 Worker 横扩基座（Redis 分布式助手锁、`S3MinioStateStore` 同步适配、模型池多 Key 轮询与熔断）；<br>4. 多断点界面核验与全量回归。 | - 三档预设 ↔ 原子 `DrawerGrant` / `AgentDelegationGrant` 映射单测与 `NON_DELEGATABLE_KEYS` 回归锁；<br>- Redis 分布式锁防同助手并发踩踏 + 多助手并行锁；<br>- 模型池多 Key 轮询/429 降级锁；<br>- 390 / 768 / 1024 / 1366 / 1920 断点核验。 |

**强制硬门禁**：每个里程碑收尾必须带真实测试 PG（`*_test`）+ Redis（`>= 5.0`）运行 `scripts/verify-all.ps1` 至 **`PASS=13 FAIL=0 SKIP=0`（exit `0`）**，严禁靠删改断言或放宽 `SKIP` 让结果变绿。

---

## 7. 白皮书修订逐字提案归档（已于 2027-01-02 获批落笔至 `docs/whitepaper/{03,04,09}.md`）

> **落笔记录**：以下 3 处宪法级增补已于 2027-01-02 获用户明确批准，并精准落笔至 `docs/whitepaper/03-three-layer-architecture.md`（§3.6）、`docs/whitepaper/04-security-and-privacy.md`（§4.1.1）、`docs/whitepaper/09-ui-design-language.md`（§9.4.5）及 `docs/whitepaper/README.md`（v5.3 变更记录），工作区既有的 `02/06/07` 及 `03` 原有未提交改动完整保留。

### 提案 1：拟增补至 `docs/whitepaper/03-three-layer-architecture.md`（新增 `3.6` 节）

```markdown
## 3.6 执行栈策略、两车道分工与核心能力可插拔原则（2027-01-02 拍板）

1. **现阶段全线复用开源执行栈，自研引擎留至大后期**：个人长期记忆、技能生态、定时任务、隔离云电脑沙盒（终端、代码与文件脚本执行、搜公网禁内网）及飞书/微信通道，现阶段统一复用原版只读挂入、零魔改的开源 `Hermes Agent` 能力栈；平台层 `harness/` 永远保持极薄，仅承载团队多任务 DAG 编排、网页统一入口路由、200 轮跨多文档结构化压缩安全阀与可插拔引擎适配协议，不重造重型 Agent 轮子，大后期如需自研或更换执行引擎仅替换适配器。
2. **两车道清晰边界与四端拉齐**：
   - **快车道（零沙盒轻异步）**：现阶段专供网页「快问」（只读、零跨会话个人记忆、零写权限），保障高并发极速查库；架构预留后期按需为「快问」挂载无状态一次性临时沙盒做轻干活（如临时记事本整理）的扩展口，仍不绑定跨会话个人记忆。
   - **满血执行道（统一开源 Hermes 沙盒 Worker 池）**：「我的助手」（网页 / 飞书 / 个人微信三端完全合一，共享同一隔离工作区与长期记忆，绝不做易劈叉的意图分流）与「协作空间 AI 干活」100% 统一进入满血沙盒池，消除跨端能力割裂。
3. **多员工高并发弹性扩容**：严禁“一员工一常驻容器”；采用「单服务共享 + 按轮瞬时沙盒」起步，通过 Redis 公平队列、单沙盒资源硬上限、共享存储（NAS/对象存储）与分布式锁平滑横扩至多台无状态 Worker 节点，线性支撑百人级同时高并发干活；底层沙盒与存储均通过抽象接口支持按需升级（如 gVisor / MicroVM）。
4. **千万级知识库索引 100% 归底座 Kernel（全可插拔）**：文档结构化切块、大纲、混合检索引擎（`SearchBackend`，支持从 PostgreSQL 混合索引无缝扩展至分布式向量/全文集群）、双轨向量与精排模型（云端 API ↔ 内网/本机私有推理无缝切换，无模型自动降级）及对外只读 MCP 检索工具全部归底座 Kernel 拥有，统一赋能开源执行引擎与网页快问，且与独立业务服务保持零代码耦合。
```

### 提案 2：拟增补至 `docs/whitepaper/04-security-and-privacy.md`（增补至 `4.1` 红线细则）

```markdown
- **（补入 4.1 第 1 条 / 第 3 条细则）压缩状态与云端检索不得绕过实时权限与隐私闸门**：
  - 凡由薄调度壳维护的超长会话结构化压缩状态卡与跨文档台账，每轮组装上下文前必须经 Kernel 实时核验当前主体的 ACL、空间隐私模式与文档最新版本号；成员被撤权或空间切为 `disabled` 时相关缓存条目须瞬时剥离，文档升版时须自动标旧并触发重读新版，严禁借助历史摘要绕过实时权限。
  - 云端向量（Embedding）与精排（Rerank）API 仅可作用于 `cloud_allowed` 空间；`local_only` 空间仅允许 `is_local_private=True` 的内网私有向量/精排模型处理，未配置私有模型时自动降级为本地非模型检索；`disabled` 空间严禁任何模型参与检索或压缩。
- **（补入 4.1 第 7 条细则）多员工沙盒隔离与个人长期记忆边界**：
  - 多员工共享执行节点必须满足按轮瞬时隔离：独立磁盘目录物理隔离、非 root 去特权、独立进程与网络命名空间（`--unshare-net` 物理断内网）、公网专用防 SSRF 出口代理与单沙盒 cgroups 资源硬上限；未通过安全隔离探针不得降级裸跑。
  - 个人长期记忆与工作区严格按 `(tenant_id, assistant_id)` 物理隔离，仅主人及对应助手三端合一可见且网页工作台白盒可管，永不进入公共群聊、永不跨用户串号、永不暴露给业务服务；团队与项目知识沉淀统一写入底座空间文件与 Wiki，受空间 ACL 治理。
```

### 提案 3：拟增补至 `docs/whitepaper/09-ui-design-language.md`（增补至 `9.4` 节第 5 条）

```markdown
5. **授权交互分层（高频一勾即用 + 折叠高级微调）**：空间成员授权与 AI 助手委托授权第一屏统一收敛为三大块预设（只读 / 协作 / 管理），满足高频场景一步完成；细粒度子目录覆写、防下载预览、原子能力开关、空间白名单与高危口令收进可按需展开的「高级微调」区。界面简化不得削弱底层原子 ACL、委托三重校验与审计白盒。
```
