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
| 11 | [11-ai-code-map.md](./11-ai-code-map.md) | **AI 代码地图**：进程/端口/目录职责、路由地图、数据流、表隔离、代码查询姿势与改前检查清单 |
| 13 | [13-ui-design-system.md](./13-ui-design-system.md) | UI 设计系统 v4（系统级设计语言）：Design Token、动效曲线、组件复用、去后台化负面清单与验收门禁 |
| 25 | [25-feature-locks.md](./25-feature-locks.md) | **功能 → 最小验证脚本台账（代码正确性门禁）**：核心功能锁、实跑基线与已知失败/跳过清单 |
| 31 | [31-enterprise-harness-memory-retrieval-and-acl-ux.md](./31-enterprise-harness-memory-retrieval-and-acl-ux.md) | 已验收的架构蓝图：开源 Hermes 四端拉齐、200 人并发、200 轮压缩、千万级混合检索与三档权限交互（M1–M3 已落地） |
| 32 | [32-master-product-and-engineering-plan.md](./32-master-product-and-engineering-plan.md) | **当前总计划（可编辑定稿版）**：全项目产品纠偏与超强 Agent 分阶段计划（Phase 0 → Phase 3 全部落地） |

> 编号留空代表该篇已完成使命并清理（历史见 git）；2027-01-02 清理了原 10 / 14（含 proof 截图）/ 15 / 16 / 24 / 26 / 27 / 28（含 28-assets）/ 29 / 30。当前只保留常驻规范（01–09、11、13）、功能锁台账（25）、已验收架构蓝图（31）与当前总计划（32）。

## 规则

1. **白皮书不能擅改**：`docs/whitepaper/` 只写项目大方向（定位、领域模型、三层架构、红线、路线、术语），**未经用户明确确认，任何 AI 不得修改白皮书的任何文件**；需要改时先给用户修改提案（哪章、改什么、为什么），用户确认后才落笔。
2. **细节写这里**：需求、功能设计、接口 / 事件契约、实现细节、业务详规、交接都写在 `docs/development/`；一个主题只维护对应一份 md，别处只链接不复述。
3. **先问清再计划再开发**：任何开发任务先问清目标 / 边界 / 验收标准，再写计划交用户确认，确认后才能动代码；讨论阶段只分析、画图、提方案，不写代码。
4. **命名**：新文档用 `NN-主题.md`（英文 kebab-case，AI 能直接读懂）；过时文档直接删除，历史看 git，不保留“前朝文件”。
5. **交接**：当前阶段、已完成 / 待办、坑与环境命令统一维护在 [09-handover.md](./09-handover.md)，不散落到其他文件。
6. **一次性计划用完即删**：阶段施工计划、执行日志、进度交接单、验收截图证据在阶段收尾或完成后直接删除（历史看 git），不长期堆在 `docs/development/`。
