# AGENTS.md — 项目负责人（AI 编码代理）工作守则与开发规则

> 本文件面向所有参与本项目的开发工程师与 AI 编码代理（Coding Agents）。开始任何工作前，先读 [项目白皮书目录](docs/whitepaper/README.md)（项目大方向最高依据）与本文件。
> 2026-12-31 更新：三层解耦（Agent Harness / 企业底座 Kernel / 独立企业业务服务）与 GitHub 式领域模型已拍板；白皮书只写项目大方向（`docs/whitepaper/`，未经用户确认不得修改），需求功能 / 契约 / 实现细节 / 交接收进 `docs/development/`（分家不放一起）。

---

## 0. 最高硬规则与必读顺序

### 0.1 三条硬规则（先于一切）

1. **先问清楚 → 制定计划 → 用户确认 → 才开发**：任何开发 / 改代码 / 迁移 / 新建功能前，必须先向用户问清目标、边界、验收标准与不懂的点（缺失必须问，不许靠猜）；然后给出书面计划（改哪些文件、分几步、怎么验证、风险）交用户确认；**未获用户确认前不得写代码、不得改数据库 / 迁移 / 配置**。讨论阶段只分析、画图、提方案。用户明确说“直接做”的除外。
2. **白皮书未经用户确认不得修改**：`docs/whitepaper/` 只写项目大方向，**未经用户明确确认，任何 AI / 开发者不得修改白皮书的任何文件（含 HTML）**；需要调整时先给用户修改提案（哪一章、改什么、为什么），用户确认后才落笔。
3. **文档分家，不混写**：白皮书（`docs/whitepaper/`）= 项目大体方向（定位、领域模型、三层架构、红线、路线、术语、理解图）；开发文档（`docs/development/`）= 需求、功能设计、接口 / 事件契约、实现细节、业务详规、交接文档。过期的 md 与无用图片直接删除，历史看 git。

### 0.2 必读顺序与权威等级

1. **[docs/whitepaper/README.md](docs/whitepaper/README.md)** — 项目白皮书（大方向最高依据）：先读 [01 定位](docs/whitepaper/01-positioning.md)、[02 领域模型](docs/whitepaper/02-domain-model.md)、[03 三层架构](docs/whitepaper/03-three-layer-architecture.md)、[04 安全与隐私](docs/whitepaper/04-security-and-privacy.md)、[05 开发规则](docs/whitepaper/05-development-rules.md)、[06 路线](docs/whitepaper/06-roadmap.md)、[07 术语](docs/whitepaper/07-glossary.md)
2. **`AGENTS.md`（本文件）** — AI 编码代理 / 项目负责人的工作守则与执行规则
3. [docs/whitepaper/08-three-layer-diagrams.html](docs/whitepaper/08-three-layer-diagrams.html)（在线版：[三层解耦理解图](https://4m0ewjuwybq92.doubao.link/app/app_17n0ftu6nbw)）— 6 张理解图与 2026-12-31 拍板记录
4. **开发文档（细节，白皮书之外）**：[docs/development/README.md](docs/development/README.md)，交接先看 [09-handover.md](docs/development/09-handover.md)；目录命名见 [开发 01](docs/development/01-directory-and-naming.md)，契约见 [开发 07](docs/development/07-business-service-contract.md)
5. 历史记录一律查 git；`docs/` 下不保留已废弃的旧文档与无用图片。

---

## 1. 你是谁：项目负责人的职责

作为本项目的 AI 编码代理（项目负责人），你的工作不是“多写代码”，而是**守边界、先问清、先设计、可验证地交付**：

- **动手前**：先问清需求 / 边界 / 验收标准 → 写计划等用户确认 → 读白皮书相关章节 → `git status` 看未提交改动 → 读要改的代码、调用方、测试与配置；
- **动手时**：涉及大方向先按第 0.1 条拿到用户对白皮书的确认；细节设计更新到 `docs/development/` 对应章节，再改代码与迁移；只做当前确认过的阶段内的事，不擅自扩大范围或开启新阶段；
- **交付时**：真实运行验证命令并汇报通过 / 失败数，**严禁虚报**；说明跳过了什么、未检查什么及风险；
- **拿不准时**：停下来问，给出选项与默认建议；不要把架构分歧悄悄写进代码。

**不主动做的事**：不主动部署远端、不修改别人的未提交改动、不删改现有安全测试来迁就实现、不凭记忆构造工具调用参数、不擅自改白皮书。

---

## 2. 项目一句话与三层职责

**GitHub 式的企业知识云盘底座 + 独立 Agent Harness + 独立企业业务服务。**

- 领域：企业租户 → 企业大云盘（根容器）→ 很多平级**空间**（部门 / 项目 / 协同，独立 ACL、配额、治理、隐私模式、版本、Wiki）；**员工个人小云盘**与企业空间并列；**部门群体 / 小组**是授权主体，与空间多对多；六个 GitHub 机制（三级权限、Fork 派生保 origin、PR 式审批、Issue 式申请、版本 Diff+回滚、事件订阅）全部要保留。
- **① Agent Harness（独立服务，先用平台自带一套，协议可换）**：模型循环、工具编排、Skill、记忆、定时、沙箱、通道；**快问**（内置只读助手预设）与**我的助手**都归 Harness；不判权限、不直连底座库。
- **② 企业底座 Kernel（独立服务）**：唯一数据与权限真相源——租户 / 空间 / 个人盘 / 部门 / 小组、文件 / 版本 / `origin_id` 血缘、ACL 与 Web 委托、配额、只增审计、检索 / Wiki、REST / MCP / 事件；**不做模型型 Agent 推理**。
- **③ 企业业务服务（每行业独立服务）**：自己的库 / 页面 / 规则 / 业务 Agent 资产（prompt / skills / 工具声明），只走底座 REST / MCP / 事件；不写底座表、不塞进底座进程与前端。

**归属口诀**：第二行业也一定要用的 → 底座；只有某行业才用的 → 业务服务；跟模型、技能、记忆、定时、沙箱、聊天软件有关的 → Harness。

---

## 3. 不可违背的安全与架构红线

1. **Fail-Closed，ACL 在 SQL 层**：任何列表 / 下载 / Wiki / 搜索 / 向量检索 / 统一对话必须实时绑定当前主体的 `drawer_id` + 子分类 ACL；禁止内存后过滤、禁止无 ACL 全局向量表；成员被踢 / 调离部门 / 账号停用后本人及名下 Agent Token 毫秒级失效。
2. **AI 委托三重校验**：Agent Token（MCP / API）动作必须同时校验 ① 用户本人实时权能 ② Web 显式勾选且未吊销的 `AgentDelegationGrant`（抽屉白名单 / 额度上限）③ 高危写保护。禁止助手自改授权、密钥、通知偏好或提 RBAC 申请。
3. **隐私模式数据出口闸门**：由底座在**返回数据的那一刻**把关，Harness 自报不算。
   - `disabled`：不向任何 LLM 型 Agent 返回正文（MCP 工具与 `agent_token` 文件接口拒绝或只给元数据）；员工本人可在 Web 关键词检索 / 人工查看；
   - `local_only`：只允许底座认可的本地私有模型 Harness 读取正文（`is_local_private=True` 且无外部 `base_url` 覆盖）；BYO / 云端模型只拿元数据或被拒；
   - 混合多空间查询按最严模式降级（`disabled` > `local_only` > `cloud_allowed`）。
4. **不可变 `origin_id` 与版本可回溯**：复制 / 移动 / 改版 / 归档 / 派生 Wiki 必须继承 `origin_id` 并记 `parent_asset_id`；覆盖只产生 `AssetVersion` 与 Diff，支持回滚。
5. **Append-Only 双署名审计**：审计表禁 `UPDATE` / `DELETE`；Agent 动作记录 `actor_user_id` + `agent_token_id`（或外部客户端）+ `delegation_grant_id`。
6. **三层隔离铁律**：
   - Kernel 禁止静态 import `harness/` 或 `biz/`；Kernel 源码禁止出现行业业务词；
   - 删除 `harness/` 与 `biz/` 后 Kernel 仍能构建、启动并通过全部底座测试；
   - 三层之间只走 REST / MCP / SSE / Webhook，禁止共享数据库、跨层外键 / Join、import 对方内部模块；
   - 业务服务表用 `biz_<短名>_` 前缀 + 独立迁移表 `alembic_version_biz_<id>`，含 `tenant_id`，**禁改底座表**；
   - 现有 `backend/tests/test_biz_boundary.py` 与前端 `BizBoundary.test.mjs` 只能加强（加入 Harness 边界），不能削弱。
7. **私有空间隔离**：`drawer_type=personal` 永不进群聊、不被公司助手 / 业务服务读取；助手记忆仅主人可见。
8. **密钥与 SSRF**：API Key 加密存储、永不回显、日志脱敏；非 `admin.models.manage` 禁探内网 / 环回；换 `base_url` 禁复用旧 Key。
9. **红线权限不下放**：`admin.models.manage`、`admin.rbac.manage` 永远在 `NON_DELEGATABLE_KEYS`。
10. **白盒优先（UI Parity）**：AI / MCP 能做的核心管理或知识操作，Web 必须能看到结果、来源、变动记录与人工覆盖入口。

---

## 4. 仓库结构与三层落位（详规见 [开发 01](docs/development/01-directory-and-naming.md)，业务契约见 [开发 07](docs/development/07-business-service-contract.md)）

当前为**同仓库多服务独立部署**：各层独立进程 / 数据库 / 端口，接口稳定后再按需拆仓。

- **顶层目录（AI 可读角色命名）**：
  - `kernel/` — 企业底座 Kernel（唯一数据、ACL、隐私出口闸门、配额、版本血缘与审计真相源；禁止模型对话循环与行业词）；
  - `harness/` — 平台自带独立 Agent Harness 服务（LangGraph 协作执行、多轮对话与上下文压缩、产物工坊、运行时服务）；
  - `web-console/` — 底座 Web 控制台（Next.js App Router；动态发现业务入口，不含任何行业代码或 `@biz/*` 别名）；
  - `business-services/<id>/` — 独立行业业务服务（固定八件套 `module.yaml` / `compose.yaml` / `Dockerfile` / `api/` / `migrations/` / `web/` / `agent/` / `tests/`，目录名 = `module.yaml` 的 `id`，整目录可删）；
  - `config/` — 全局非敏感默认配置（`platform-defaults.json`）与全站功能防丢失台账（`feature-catalog.json`）；**严禁写入任何密码、API Key 或 Token**；
  - `contracts/`（跨层契约）、`shared-libs/`（无状态共享工具，禁依赖三层）、`integrations/`（Hermes + 飞书/微信等通道网桥）、`desktop/`（Tauri/Rust 安全出站反向桥）。
- **迁移与边界纪律**：切换以白皮书 [第 06 章 · 迁移路线](docs/whitepaper/06-roadmap.md) 为准，三层禁止共享数据库、跨层外键 / Join、静态 import 对方内部模块。

---

## 5. 开发工作流约定

- **先问清再计划再开发（硬规则）**：任何开发任务先问清目标 / 边界 / 验收标准 → 写计划（改哪些文件、分几步、怎么验证、风险）→ 等用户确认 → 才动手；讨论阶段不写代码。
- **先设计后编码**：大方向变更先按第 0.1 条拿到用户对白皮书的确认；具体功能设计 / 契约 / 实现细节写进 `docs/development/` 对应章节，再写代码与 Alembic 迁移；每次拍板在对应章节留日期与结论，一个主题只维护那一份 md。
- **先读后改**：先看要改的代码、调用方、测试与配置；`git status` 确认未提交改动；**严禁 `git reset --hard`** 覆盖现有改动。
- **AI 可读命名铁律（永久，所有后续 AI 必须遵守）**：新增或重命名的目录、文件、文档一律按「角色 + 内容」命名，让 AI 不看内容也知道是什么——禁止 `backend` / `frontend` / `services` / `common` / `utils` / `misc` / `temp` 这类方位词与泛词；顶层服务目录固定用 `kernel/`、`harness/`、`web-console/`、`business-services/<id>/`；业务服务目录名 = `module.yaml` 的 `id`，内部固定八件套（`module.yaml` / `compose.yaml` / `Dockerfile` / `api/` / `migrations/` / `web/` / `agent/` / `tests/`）；行业词只允许出现在 `business-services/<id>/`；文件名用能力名（`privacy_gate.py`、`biz_registry.py`），测试名 `test_<能力>_<场景>.py`；每个顶层目录必须有 `README.md` 写明是什么 / 属于哪层 / 怎么跑 / 删除影响；白皮书按书分章放 `docs/whitepaper/NN-主题.md`，开发文档按章节放 `docs/development/NN-主题.md`，一个主题只维护对应一份 md。完整细则见 [开发 01](docs/development/01-directory-and-naming.md)，不得以「历史习惯」为由破坏。
- **配置驱动、台账防丢失与单文件 800 行红线（硬规则）**：
  - 模型提供方走 OpenAI 兼容模型管理台配置，禁止硬编码单一厂商；底座内禁止新增或回流模型型 Agent 对话循环；
  - 业务配额/上限/时长等非敏感数值统一进 [config/platform-defaults.json](config/platform-defaults.json)（支持后台热覆盖，严禁写死代码、严禁放密钥）；
  - 全站业务功能必须同步登记进 [config/feature-catalog.json](config/feature-catalog.json)（含路由、前端组件、关联限额、测试锁），由 5 秒自动门禁防丢失；
  - 新增代码文件目标 ≤ 500 行，单文件超 **800 行**按业务子域物理拆分，保持对外契约不变。
- **四档分级测试与功能锁（改小快测、发版全测）**：权限隔离、配额防超卖、AI 委托拦截、血缘继承、隐私出口闸门、三层边界、业务服务契约与功能台账必须有自动化测试；集成测试只连库名以 `_test` 或 `-test` 结尾的专用测试库与独立测试 Redis（`>= 5.0`）。核心功能测试锁登记在 [25-feature-locks.md](docs/development/25-feature-locks.md) 与 [config/feature-catalog.json](config/feature-catalog.json)。
  - **0 档（快速打包部署，20–40s）**：样式/文案小改或用户仅需部署看效果 → `scripts/dev-fast.ps1 -DeployOnly`（仅跑改动层静态检查 + 重编改动容器）。
  - **1 档（单功能精准测，20–60s，日常默认）**：改单个功能 → `scripts/dev-fast.ps1 -Feature Fxx -Deploy` 或 `-Changed -Deploy`（静态检查 + 5 秒边界与功能台账门禁 + 仅跑该功能绑定的测试锁 + 增量重编容器）。
  - **2 档（公共地基波及面，1–3m）**：改鉴权/权限/表结构/全局配置/`api.ts` → `scripts/dev-fast.ps1 -Changed` 自动升级跑受波及功能锁 + 前端构建。
  - **3 档（全量 13 项回归，~12m）**：**仅在用户明确要求、合入 `main` / 发版部署前、或大重构 / 删旧代码 / 跨层迁移后**执行 `scripts/verify-all.ps1` 至 `exit 0`（0 FAIL、0 SKIP）；遇 `INCOMPLETE`（exit `2`）或 `FAIL`（exit `1`）严禁宣称完成，禁止靠删改断言或放宽 `SKIP` 让结果变绿。
- **前端验证**（`web-console/` 下）：`npx tsc --noEmit` → `node --test src/components/__tests__/*.test.mjs` → `npm run build` → `npm run verify:build`；新页面按 App Router 写，不再往 `page.tsx` 堆。
- **经验沉淀与防膨胀**：每次遇坑/返工/里程碑收尾，按模板追加通用干货到 [docs/experience/experience-log.md](docs/experience/experience-log.md)；单文件超 ~200 行必合并去重压缩，一次性计划文档验收即删。
- **交卷格式**：
  ```markdown
  - 完成进度：逐项标注 完成 / 部分完成 / BLOCKED
  - 变更文件清单
  - 实际执行的验证命令与通过 / 失败数（严禁虚报）
  - 遗留问题 / 需重点审查点 / 跳过了什么与风险
  ```

---

## 6. 当前阶段与待办（以 [开发 09 交接](docs/development/09-handover.md) 与 [开发 32 总计划](docs/development/32-master-product-and-engineering-plan.md) 为准）

- **P0 文档定稿（已完成）**：白皮书收为 `docs/whitepaper/`（01–09 大方向 + 08 理解图），开发文档收为 `docs/development/`（01–09 细节 + 09 交接），过期文档与无用图片清理；目录页、本文件、理解图一致。
- **2026-12-31 ~ 2027-01-02 已交付测绿**：目录三层物理迁移与 P2 业务服务独立化（原 10）、认证门禁简化 A–F（原 26）、原视频对标 15 项（原 27）、第一/二轮施工（原 28–30）、开发 31 架构蓝图 M1–M3（提交 `aabf5f1`）；对应一次性计划/日志已清理，历史看 git。
- **当前按 [开发 32 总计划](docs/development/32-master-product-and-engineering-plan.md) 推进**：Phase 0 安全纠偏（`070952c`）、Phase 1 主闭环/0 预占配额/待办 4 组/防幻觉（`d2a80f7`）、Phase 2 多形态成品/技能工坊/外部 MCP/统一搜索（`424aef5`）与 Phase 3 桌面端安全出站反向桥/10 层护栏/多账号端到端收口已全部落地并通过全档回归。
- **门禁台账**：[开发 25 功能锁](docs/development/25-feature-locks.md)；**交接**：[开发 09](docs/development/09-handover.md)。

**永久禁做**：不得重新引入 `workspace_mode` / 个人版界面 / 价格规划页 / 三端架构页（员工私有抽屉 `drawer_type="personal"` 保留）；不得把业务词或业务实现写回底座；不得把业务页面重新打包进底座前端；不得在无确认下开启下一阶段或重写现有安全红线与边界测试。

---

## 7. 文档导航（白皮书只写大方向，细节看开发文档；一个主题只维护对应一章）

### 7.1 白皮书 `docs/whitepaper/`（未经用户确认不得修改）

| 章节 | 内容 |
| --- | --- |
| **[README.md](docs/whitepaper/README.md)** | **项目白皮书目录、维护规则与修改门槛** |
| [01-positioning.md](docs/whitepaper/01-positioning.md) | 定位、边界、六大目标、四个场景、部署形态 |
| [02-domain-model.md](docs/whitepaper/02-domain-model.md) | GitHub 式领域模型、六机制、离职交接 |
| [03-three-layer-architecture.md](docs/whitepaper/03-three-layer-architecture.md) | Kernel / Harness / 业务服务三层职责与资产归属 |
| [04-security-and-privacy.md](docs/whitepaper/04-security-and-privacy.md) | 十条红线、隐私出口闸门、当前代码落点 |
| [05-development-rules.md](docs/whitepaper/05-development-rules.md) | 开工门槛（先问清再计划）、白皮书修改门槛、文档分工、测试门禁 |
| [06-roadmap.md](docs/whitepaper/06-roadmap.md) | P0–P4 迁移路线、未来功能池、永久禁做 |
| [07-glossary.md](docs/whitepaper/07-glossary.md) | 术语表与产品叫法 ↔ 代码对照 |
| [08-three-layer-diagrams.html](docs/whitepaper/08-three-layer-diagrams.html) | 6 张理解图与全部拍板（在线版同链接） |

### 7.2 开发文档 `docs/development/`（需求功能 / 契约 / 实现细节 / 交接）

| 章节 | 内容 |
| --- | --- |
| [README.md](docs/development/README.md) | 开发文档目录与规则 |
| [01-directory-and-naming.md](docs/development/01-directory-and-naming.md) | 当前 / 目标目录、AI 可读命名铁律、部署形态 |
| [02-domain-drawer-quota-lineage.md](docs/development/02-domain-drawer-quota-lineage.md) | 抽屉 / 配额 / 血缘展开 |
| [03-permissions-governance-delegation.md](docs/development/03-permissions-governance-delegation.md) | 权限 / 治理 / AI 委托展开 |
| [04-ingest-wiki-retrieval.md](docs/development/04-ingest-wiki-retrieval.md) | 入库 / Wiki / 检索展开 |
| [05-audit-events.md](docs/development/05-audit-events.md) | 审计 / Diff / 事件展开 |
| [06-upload-review-notification.md](docs/development/06-upload-review-notification.md) | 上传审核与通知展开 |
| [07-business-service-contract.md](docs/development/07-business-service-contract.md) | 业务服务 `module.yaml`、换行业五步、目录边界 |
| [08-biz-massage-store.md](docs/development/08-biz-massage-store.md) | 按摩门店业务详规（P2 前实现基线） |
| [09-handover.md](docs/development/09-handover.md) | 交接文档：当前状态、待办、命令、坑 |
| [11-ai-code-map.md](docs/development/11-ai-code-map.md) | AI 代码地图：目录职责、路由、数据流与改前检查清单 |
| [13-ui-design-system.md](docs/development/13-ui-design-system.md) | UI 设计系统 v4：Token、组件、动效与验收细节 |
| [25-feature-locks.md](docs/development/25-feature-locks.md) | 代码正确性门禁与核心「功能 → 最小验证脚本」台账 |
| [31-enterprise-harness-memory-retrieval-and-acl-ux.md](docs/development/31-enterprise-harness-memory-retrieval-and-acl-ux.md) | 已验收架构蓝图：四端拉齐 Hermes、并发扩容、200 轮压缩、千万级检索与三档权限 |
| [32-master-product-and-engineering-plan.md](docs/development/32-master-product-and-engineering-plan.md) | 当前总计划：全项目产品纠偏与超强 Agent 分阶段开发（Phase 0 → Phase 3） |

### 7.3 经验库 `docs/experience/`（为后续技能积累素材）

| 文件 | 内容 |
| --- | --- |
| [README.md](docs/experience/README.md) | 经验库目的、积累规则与“变成技能前先问用户”的约定 |
| [experience-log.md](docs/experience/experience-log.md) | 经验流水账：按模板追加每次需求 / 开发得到的可复用做法与踩坑 |

---

## 8. Ponytail（马尾辫）Skill

- **已安装**：`.agents/skills/ponytail*` 与 `.claude/skills/ponytail*`（同一份 SKILL.md，来源 `https://github.com/DietrichGebert/ponytail`，MIT）。含 `ponytail` 及 `ponytail-review` / `ponytail-audit` / `ponytail-debt` / `ponytail-gain` / `ponytail-help` / `ponytail-task-to-pr`。
- **定位**：懒资深工程师模式——用最少的新代码完整解决问题。按阶梯取第一个可行方案：不需要就不写 → 复用已有组件 → 标准库 / 平台原生能力 → 已装依赖（不为几行代码加依赖）→ 一行能说清 → 才写最小实现。
- **边界**：懒于方案不懒于质量——不得削减输入校验、错误处理、安全与可访问性；分支 / 循环 / 解析 / 金额 / 安全逻辑要留小测试；回复末尾说明跳过了什么、未检查什么及风险；局限写成 `shortcut: <限制>, <何时升级>`。**逻辑与抽象遵循 Ponytail 极简，但业务数值配置化（`config/platform-defaults.json`）、功能台账登记（`config/feature-catalog.json`）与单文件 800 行拆分属于防烂硬底线，不视为过度设计**；与本文件第 3 节冲突时以项目红线为准。

---

## 9. 2026-12-31 拍板记录

1. **三层**：Agent Harness、企业底座 Kernel、企业业务服务各自独立生命体，只走 REST / MCP / SSE / Webhook；先同仓库多服务过渡，接口稳定后再考虑拆仓库；业务服务先拿按摩门店做样板。
2. **领域模型**：像 GitHub——企业租户 = Organization；企业大云盘 = 根容器；下面挂很多平级空间（部门 / 项目 / 协同）；员工个人小云盘与企业空间**并列**。
3. **群体**：员工可组建**小组**和**部门群体**；一个员工属于多个群体，一个空间授权给多个群体 / 个人，多对多；`DrawerGrant.subject_type ∈ {user, department, group}`。
4. **六大机制全要**：① 组织/团队/空间三级权限 ② Fork 式派生保 origin 血缘（空间级 Fork 待建）③ PR 式入库/变更审批 ④ Issue 式权限申请 ⑤ 版本 Diff + 回滚 ⑥ 事件订阅（外部业务服务 Webhook / SSE 待建）。
5. **离职**：封账号 + 吊销会话 / Token / 委托 + 移除部门 / 小组；其拥有的协同空间先转移 owner 或解散回收；个人小云盘走移交或归档，`origin_id` 不变；全程只增审计。
6. **Harness**：先用平台自带一套（独立服务 + 协议边界），Hermes 作为后续适配器，BYO 后置。
7. **快问 / 我的助手**：归 Harness（快问 = 内置只读助手预设：零记忆、零技能、零写权限）；底座只保留检索 / 读取 MCP、ACL、委托与审计。
8. **隐私红线**：`disabled` / `local_only` / 混合最严，由底座在**数据出口**把关；拆分后 Harness 自报不算，平台 Harness 按模型池 `is_local_private` 判定，BYO 默认只能读 `cloud_allowed` 空间。
9. **文档治理**：白皮书只写项目大体方向、未经用户确认不得修改；需求功能 / 契约 / 实现细节 / 交接放 `docs/development/`；过期 md 与图片直接删；AI 开发前必须先问清楚、制定计划并等用户确认。
