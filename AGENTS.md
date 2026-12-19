# AGENTS.md — 企业抽屉式知识协同中枢（Enterprise Drawer & LLM Wiki Hub）

> 本文件为所有参与本项目的开发工程师与 AI 编码代理（Coding Agents）提供项目定位、架构边界、安全红线、目录规划与开发规范。开始任何开发前，请先阅读本文件及 [docs/](./docs/) 下的设计文档。

---

## 1. 项目定位与核心目标

本项目是一个**企业级可组合文件抽屉、Git 式变更监听、LLM Wiki 知识编译、全链路溯源审计与 AI Agent 开放协同中枢**。

它**不是**黑盒式的“纯聊天机器人”，也不是死板的传统树形网盘。它必须同时满足**人类白盒可视可控**与**员工自带 AI Agent 高效协同**：

1. **白盒 Web 工作台（拒绝黑盒）**：所有文件、图库、目录、LLM Wiki 知识页、协同配额、加入申请、血缘溯源图、Git 式改动 Diff、审计日志以及 AI 授权开关，都必须有清晰、直观、可预览/可下载/可人工干预的 Web 管理界面。
2. **高度灵活的抽屉与空间模型**：用同一套可组合 `Drawer（抽屉）` 引擎同时支撑：
   - 员工个人私有抽屉（严格隔离，外人不可见不可搜）；
   - 多个公司/部门公共大抽屉（可按抽屉策略配置“无需申请全员直看”或“分监管/总监管审核进入”）；
   - 点对点/小圈子协同抽屉（如两人共享需别人申请加入；或员工从自己 `10 GB` 配额中划出 `1 GB` 空间建 3 人协同抽屉，并可随时邀请、调整权限、踢除成员或收回空间）。
3. **Git 式监听 + LLM Wiki 增量知识库 + 混合检索**：
   - 上传文件即触发变更监听，自动完成文本/表格抽取、图库多模态视觉识图与 OCR、分类归档、向量化；
   - 基于 **LLM Wiki** 思路把零散原始资料编译成结构化、跨引用、人可读的 Markdown 知识页，同时辅以权限强隔离的向量 + 全文混合检索。
4. **最源头血缘追踪与不可篡改双账本**：
   - 任何文件无论跨抽屉流转多少次、改名改版多少次、被 AI 总结引用多少次，均可一键追寻至**最原始上传人、原始抽屉、原始时间与原始文件指纹**；
   - 保留完整内容版本 Diff 日志（支持回滚）与 Append-Only 企业安全审计日志（区分“人类本人操作”与“通过哪款 Agent 代操作”）。
5. **员工自带 AI Agent 开放对接 + Web 显式授权门控**：
   - 不强制员工使用哪一款 AI 助手或聊天软件（员工可自行用 **Hermes Agent**、**Muse** 或其他兼容客户端连微信/飞书，项目提供推荐接法与接入套件）；
   - 本项目对外提供全能力 **MCP Server + Skill 技能包 + REST API + Webhook/SSE 事件流**；
   - **安全铁律：Web 确认开放才给 AI**——系统全能力均可暴露给 AI，但某位员工（或超管/分监管）的 Agent Token 到底能替他干什么（查文件、传文件、划拨配额、审批他人加入申请、踢人、监管审批），**必须由用户在 Web 授权页面显式勾选确认后才生效**。一旦授权开放，超管或抽屉主即可直接在微信/飞书里回复自己的 Agent 完成审批，无需再打开浏览器点点点。
6. **六大能力重心**：**好检索、好分类、好自定义、好消息互通、好及时接收、主动性强**。

---

## 2. 技术栈选型（计划底座）

- **数据与向量存储**：`PostgreSQL 17` + `pgvector` + `pg_trgm`（事务内完成权限 ACL、配额账本、血缘 DAG、审计日志、Wiki 内容与向量检索，确保权限绝对强一致）
- **对象存储**：`MinIO`（S3 兼容，存原文件、历史版本、图库缩略图，支持内容寻址去重与预签名直传/直下）
- **缓存与事件队列**：`Redis`（事件总线 Pub/Sub + Stream、异步解析/编译任务队列、配额分布式锁、SSE 在线通道）
- **后端核心与 MCP 服务**：`Python 3.12+` / `FastAPI` / `FastMCP` / `SQLAlchemy (async)` / `Alembic` / 异步 AI Worker
- **前端 Web 工作台**：`Next.js` (App Router, TypeScript) + `Tailwind CSS` + `shadcn/ui`
- **容器编排**：根目录 `compose.yaml`（Docker Compose 一键拉起基础设施与服务）

---

## 3. 工程不可违背的安全与架构红线（Invariants）

任何开发任务与 PR 都必须严格校验以下 6 条红线：

1. **权限与检索原子强绑定（Fail-Closed）**：
   - 任何文件列表、下载、Wiki 读取、关键词搜索、向量 RAG 检索，**必须在数据库查询层显式带入当前主体有权限的 `drawer_id` 集合**。禁止在内存中先全库召回再过滤，禁止无 ACL 标记的全局向量表。
   - 一旦成员被踢出抽屉，其本人及其名下所有 Agent Token 的读取、检索与事件订阅权限必须**毫秒级同步失效**。
2. **AI 权限委托三重校验（Web 显式确认原则）**：
   - 当请求来自 Agent Token（MCP / API）时，鉴权中间件必须同时校验：
     1. **用户本人权能**：当前用户是否拥有目标抽屉的相应角色权限（RBAC/ReBAC）；
     2. **Web 授权范围**：当前用户在 Web 授权台是否明确勾选并确认开放了对应 Capability Scope（及抽屉白名单/额度上限）；
     3. **高危风险策略**：高危操作（如批量删除、解散抽屉、变更超管权限）默认受保护或需二次确认策略。
3. **最源头血缘不可断链（Immutable Origin）**：
   - 文件初次进入系统即分配不可变的 `origin_id`。跨抽屉转发、复制、改版、归档或派生 Wiki 页时，必须继承 `origin_id` 并记录 `parent_asset_id`。不允许通过“伪造新建”抹除原始上传人信息。
4. **审计账本只增不删（Append-Only Audit）**：
   - 审计日志表禁止 `UPDATE` / `DELETE` 操作；所有通过 AI Agent 执行的动作必须双署名记录：`actor_user_id` + `agent_client / token_id` + `delegation_grant_id`。
5. **原始文件不可变与版本可回溯**：
   - 原始上传文件按版本快照存储，覆盖或修改只产生新版本（`AssetVersion`）与 Diff 记录，支持随时查看改动对比与回滚。
6. **白盒优先（UI Parity）**：
   - 凡是通过 AI/MCP 可执行的核心管理或知识操作，Web 页面必须能看到其结果、来源、变动记录与人工覆盖入口。

---

## 4. 规划仓库目录结构

```text
.
├── AGENTS.md                   # 本指南：项目定位、红线与开发规范
├── compose.yaml                # 全栈服务编排（Postgres/pgvector, MinIO, Redis, API, Worker, Web）
├── docs/                       # 完整架构与模块设计文档（当前架构版本 v0.4）
│   ├── 00-overview-and-vision.md
│   ├── 01-domain-and-drawer-model.md
│   ├── 02-permissions-governance-and-ai-delegation.md
│   ├── 03-llm-wiki-retrieval-and-pipeline.md
│   ├── 04-audit-lineage-and-events.md
│   ├── 05-web-ui-and-agent-integration.md
│   ├── 06-tech-stack-data-model-and-roadmap.md
│   ├── 07-active-hub-and-pluggable-agent-architecture.md
│   └── 08-ai-team-division-strategy.md
├── backend/                    # FastAPI 核心服务、MCP Server、异步解析与 Wiki 编译 Worker
├── frontend/                   # Next.js 白盒 Web 工作台（文件柜/图库/Wiki/溯源/监管/AI授权台）
├── agent-kit/                  # 员工侧轻量接入套件（通用 SKILL.md、Hermes/Muse 对接模板、SSE 桥接脚本）
├── plugins/                    # [规划待开发] 对外标准插件包（如 hermes-drawer-hub，可独立导出给外部 Agent）
└── services/                   # [规划待开发] 独立进程与开关启停的扩展服务（如 channel-agent-runtime 通道与自研 Agent 运行时）
```

---

## 5. 文档导航（开发必读，当前架构版本 `v0.4`）

| 文档 | 核心内容 |
| :--- | :--- |
| [00-overview-and-vision.md](docs/00-overview-and-vision.md) | 总体愿景、公司中枢与员工 Agent 边界、六大核心目标、端到端典型场景 |
| [01-domain-and-drawer-model.md](docs/01-domain-and-drawer-model.md) | 统一 Drawer 抽象、10G 划拨 1G 动态配额池、分支快照流转与最源头血缘 DAG、踢人与解散规则 |
| [02-permissions-governance-and-ai-delegation.md](docs/02-permissions-governance-and-ai-delegation.md) | 多主体动态授权（个人/部门/组+子分类覆盖+单文件分享+原子位微调）、SuperAdmin 隐私边界、公共大抽屉审批流、**Web 确认式 AI 委托授权网关** |
| [03-llm-wiki-retrieval-and-pipeline.md](docs/03-llm-wiki-retrieval-and-pipeline.md) | Git 式监听流水线、**Hermes 风格 OpenAI 兼容多模型槽位配置与抽屉隐私开关**、企业版 LLM Wiki 编译、混合联邦检索 |
| [04-audit-lineage-and-events.md](docs/04-audit-lineage-and-events.md) | Git 内容 Diff 账本、不可篡改安全审计日志、主动事件总线与 SSE/Webhook/飞书/邮箱三通道推送路由 |
| [05-web-ui-and-agent-integration.md](docs/05-web-ui-and-agent-integration.md) | Web 白盒页面原型结构（含 AI 权限确认台与 Hermes 风格模型管理台）、MCP 工具集、Skill 规范 |
| [06-tech-stack-data-model-and-roadmap.md](docs/06-tech-stack-data-model-and-roadmap.md) | 技术选型、数据库 ER 与核心表设计（v0.2 完整契约）、分阶段开发路线图 |
| [07-active-hub-and-pluggable-agent-architecture.md](docs/07-active-hub-and-pluggable-agent-architecture.md) | **活的企业智能中枢演进（v0.4）**、Monorepo 物理隔离、统一管家挂载契约（兼容 Hermes/Muse/自研）、**多角色同群多机器人协同**、**员工个人层官方托管平替（一键连飞书免折腾）**、三通道开关防重路由与**安全管控前置的全功能可扩展自研 Agent 蓝图** |
| [08-ai-team-division-strategy.md](docs/08-ai-team-division-strategy.md) | **三 AI 协同开发分工（1 强 + 2 基础）**：契约先行、文件所有权、红线代码归强 AI、Phase 1–3 任务分配与合并门禁 |
| [12-assistant-harness-feishu-multimount.md](docs/12-assistant-harness-feishu-multimount.md) | **助手 / Harness / 角色卡 / Token / AGENTS.md 五概念边界**、多挂载飞书方案 A、权限口径与删除助手软删除规则 |
| [13-harness-adapter-cron-push-plan.md](docs/13-harness-adapter-cron-push-plan.md) | **优先开发文档（P0–P2）**：逻辑独立 `ROLE.md` 目录与按需沙盒、`HarnessAdapter` 统一转换器、节流防抖合并摘要、飞书 DM 主动推送与安全克隆 |
| [14-enterprise-roadmap-benchmark-and-backlog.md](docs/14-enterprise-roadmap-benchmark-and-backlog.md) | **竞品评估与后期 5 项待办**：RAGFlow/Dify/Notion/飞书对标、技能蒸馏克隆、即时洞察活巡检、跨部门受控接力、白盒助手工位 |
| [15-p0-test-status-and-handoff.md](docs/15-p0-test-status-and-handoff.md) | **P0 测试进度与交接**：测试 ① 已完成（附 5 项缺陷）、测试 ②–⑥ 待测手册、新会话压缩交接摘要 |
| [16-upload-and-notification-design.md](docs/16-upload-and-notification-design.md) | **上传审核与通知推送设计（v3 已拍板）**：状态机、防重复编译、检索防污染、飞书 `1/2/3/4` 审阅与短时签名链接 |
| [backlog/README.md](docs/backlog/README.md) | **待开发功能清单**：汇聚竞品对标与后期 5 项 + 第 6 项「AI 预审助手」 |

---

## 6. 开发工作流约定

- **先设计后编码**：涉及数据库结构、权限模型、MCP 接口或事件格式变更时，先同步更新对应 `docs/` 文档，再编写代码与 Alembic 迁移。
- **配置驱动与模型解耦**：后台文件整理、多模态识图、LLM Wiki 编译与向量化模型通过**Hermes 风格 OpenAI 兼容模型管理台**配置（支持 `provider` / `base_url` / `api_key` / `api协议` / `model.id` / `model.name`、`JSON/表单双模式` 与 `连通性检测`；统一兼容 DeepSeek / 混元 / 通义千问 VL / Ollama 等），禁止硬编码单一厂商。
- **先写测试再过关**：权限隔离（含按子分类覆盖、踢除瞬时失效、总监管隐私锁定）、配额防超卖、AI 委托权限未勾选拦截（Fail-Closed）、最源头血缘继承这 5 项必须具备自动化集成测试。

---

## 7. Ponytail（马尾辫）Skill

- **已安装**：官方技能包位于 `.agents/skills/ponytail*` 与 `.claude/skills/ponytail*`（同一份 SKILL.md，供不同编码 Agent 自动发现），来源 `https://github.com/DietrichGebert/ponytail`（MIT）。包含主技能 `ponytail` 及 `ponytail-review`、`ponytail-audit`、`ponytail-debt`、`ponytail-gain`、`ponytail-help`、`ponytail-task-to-pr`。
- **定位**：懒资深工程师模式——用最少的新代码完整解决问题。动手前先读改动涉及的代码、调用方、测试与配置；再按阶梯取第一个可行方案：不需要就不写 → 复用仓库已有组件/助手 → 标准库或平台原生能力 → 已安装依赖（不为几行代码加新依赖）→ 一行能说清就一行 → 否则才写最小可用实现。
- **用法**：Claude Code 用 `/ponytail [lite|full|ultra|off]`、`/ponytail-review`、`/ponytail-audit` 等；Codex 用 `$ponytail:ponytail` 等；其他 Agent 可直接读取对应的 `SKILL.md`。默认 `full`，说 `stop ponytail` 或 `normal mode` 退出。
- **边界**：懒于方案，不懒于质量——不得削减输入校验、错误处理、安全与可访问性；有分支、循环、解析、金额或安全逻辑的新代码要留一个小测试；回复末尾用一两行说明跳过了什么、未检查什么及风险；有意保留的局限写成 `shortcut: <限制>, <何时升级>` 注释。若与本文件第 3 节安全红线或测试要求冲突，以项目红线为准。
