# 开发文档 · 目录与规则

本文件夹放**除项目大方向以外的一切开发文档**：需求、功能设计、接口契约、实现细节、业务详规与交接文档。项目大方向只在 [`../whitepaper/`](../whitepaper/README.md)，两边不混写。

## 目录

| 编号 | 文件 | 讲什么 |
| --- | --- | --- |
| 01 | [01-directory-and-naming.md](./01-directory-and-naming.md) | 当前实测目录、目标工程目录、旧名→新名、AI 可读命名铁律、部署形态（非 SaaS） |
| 02 | [02-domain-drawer-quota-lineage.md](./02-domain-drawer-quota-lineage.md) | 抽屉属性、配额池划拨、分类体系、最源头血缘 DAG、成员踢除与离职归属 |
| 03 | [03-permissions-governance-delegation.md](./03-permissions-governance-delegation.md) | RBAC + ReBAC、多主体授权、分级监管、审批流、Web 确认式 AI 委托网关 |
| 04 | [04-ingest-wiki-retrieval.md](./04-ingest-wiki-retrieval.md) | 上传监听流水线、LLM Wiki、混合联邦检索、主动智能、模型隐私判定 |
| 05 | [05-audit-events.md](./05-audit-events.md) | 双账本审计、Diff、事件目录与推送路由、对话式动作闭环、v3 实现注记 |
| 06 | [06-upload-review-notification.md](./06-upload-review-notification.md) | 上传审核状态机、驳回处置、通知分层、发布 / 入库 / 通知规则 |
| 07 | [07-business-service-contract.md](./07-business-service-contract.md) | 业务服务 `module.yaml`、删银行换餐饮五步、目录边界 |
| 08 | [08-biz-massage-store.md](./08-biz-massage-store.md) | 按摩门店业务详规（P2 前的同进程实现基线） |
| 09 | [09-handover.md](./09-handover.md) | 交接文档：当前状态、已完成 / 待办、环境与命令、已知问题与坑 |
| 10 | [10-three-layer-independence-cleanup-plan.md](./10-three-layer-independence-cleanup-plan.md) | 已确认执行计划：三层独立化（P1 Harness + P2 业务服务）与代码清理整理 |
| 11 | [11-ai-code-map.md](./11-ai-code-map.md) | **AI 代码地图**：进程/端口/目录职责、路由地图、数据流、表隔离、代码查询姿势与改前检查清单 |
| 13 | [13-ui-design-system.md](./13-ui-design-system.md) | UI 设计系统 v4（系统级设计语言）：Design Token、动效曲线、组件复用、去后台化负面清单与代码减量预算 |
| 14 | [14-ui-layout-handoff/README.md](./14-ui-layout-handoff/README.md) | 界面壳体（一级 Rail / 二级导航 / 双排联动）现状与 v5 基准截图索引 |
| 15 | [15-workspace-feature-notes.md](./15-workspace-feature-notes.md) | 工作台后续功能池（本轮不实现） |
| 16 | [16-hermes-full-capabilities-and-isolation-plan.md](./16-hermes-full-capabilities-and-isolation-plan.md) | Hermes 满血能力释放、公网/禁内网安全云电脑沙盒与 3 账号防串号实证验收 |
| 24 | [24-collab-full-closure-audit-2027-01-01.md](./24-collab-full-closure-audit-2027-01-01.md) | **协作闭环全量核销与精简总汇总（2027-01-01）**：契约见 [`../../contracts/collab-contracts-spec.md`](../../contracts/collab-contracts-spec.md) |
| 25 | [25-feature-locks.md](./25-feature-locks.md) | **功能 → 最小验证脚本台账（代码正确性门禁）**：核心功能锁、实跑基线与已知失败/跳过清单 |
| 26 | [26-auth-gate-simplification-discussion.md](./26-auth-gate-simplification-discussion.md) | 认证门禁简化讨论、8 项议题拍板与阶段 A–F 落地结果 |
| 27 | [27-video-feature-progress-and-handover.md](./27-video-feature-progress-and-handover.md) | **原视频对标功能进度总览与会话交接单（2027-01-01）**：15 项能力真实进度、待办优先级与防踩坑交接 |
| 28 | [28-ai-agency-progress-and-template-discussion.md](./28-ai-agency-progress-and-template-discussion.md) | **总目标与全量施工图（一次性做完）**：终局目标 + 4 张流程图（总流程 / 云电脑 vs 本机 / 任务状态机 / 施工顺序）+ W0–W12 全量清单（AI 真去干活、交付验收、模板、**W8 连接器先做**（WorkBuddy / 豆包）、W9 桌面端本机 Harness 后期不做、外部同步、P3/P4）+ 工程授权 + 执行回执（图在 `28-assets/`） |
| 29 | [29-round1-execution-plan.md](./29-round1-execution-plan.md) | 第一轮全量闭环施工计划与执行日志（对照开发 28 第一轮，已完成） |
| 30 | [30-round2-execution-plan.md](./30-round2-execution-plan.md) | 第二轮施工计划与执行日志（W11 企业治理四项 + W12 Harness 独立收口与 P4 生态，已完成） |
| 31 | [31-enterprise-harness-memory-retrieval-and-acl-ux.md](./31-enterprise-harness-memory-retrieval-and-acl-ux.md) | **薄调度壳 + 四端满血开源 Hermes + 200 人并发扩容 + 千万级底座检索与权限精简（最终蓝图）**：开源 Hermes 零魔改四端拉齐（我的助手三端合一+协作干活）、快问快车道与后期临时云电脑预留、80–200 人并发扩容与真账、200 轮结构化压缩+实时 ACL/版本核验、底座千万级可插拔检索与 API↔本地双轨向量/精排、权限三档+高级微调、M1–M3 路线与白皮书逐字修订提案草稿 |
| 32 | [32-master-product-and-engineering-plan.md](./32-master-product-and-engineering-plan.md) | **全项目产品纠偏与超强 Agent 分阶段开发总计划（可编辑定稿版）**：全项目 7 大短板体检、AI 按任务负责人最小权限执行安全纠偏（Phase 0）、登录/对话闭环+删灵感动态+协作项目 0 预占按量走企业池与管理员 2 开关+待办 4 组+防幻觉支柱（Phase 1）、真成品引擎与自建技能飞轮+全站搜索（Phase 2）、Tauri 桌面端安全反向桥（Phase 3）、白皮书 3 处拟微调草案与拍板表 |

## 规则

1. **白皮书不能擅改**：`docs/whitepaper/` 只写项目大方向（定位、领域模型、三层架构、红线、路线、术语），**未经用户明确确认，任何 AI 不得修改白皮书的任何文件**；需要改时先给用户修改提案（哪章、改什么、为什么），用户确认后才落笔。
2. **细节写这里**：需求、功能设计、接口 / 事件契约、实现细节、业务详规、交接都写在 `docs/development/`；一个主题只维护对应一份 md，别处只链接不复述。
3. **先问清再计划再开发**：任何开发任务先问清目标 / 边界 / 验收标准，再写计划交用户确认，确认后才能动代码；讨论阶段只分析、画图、提方案，不写代码。
4. **命名**：新文档用 `NN-主题.md`（英文 kebab-case，AI 能直接读懂）；过时文档直接删除，历史看 git，不保留“前朝文件”。
5. **交接**：当前阶段、已完成 / 待办、坑与环境命令统一维护在 [09-handover.md](./09-handover.md)，不散落到其他文件。
