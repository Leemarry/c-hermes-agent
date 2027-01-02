# docs · 文档总入口

本目录文档分三家，**白皮书与开发文档不混放**：

| 路径 | 用途 |
| --- | --- |
| [`whitepaper/`](./whitepaper/README.md) | 项目白皮书：**只写项目大方向**（定位 / 领域模型 / 三层与执行栈架构 / 红线 / 路线 / 术语 / 理解图 / UI 设计语言），01–09 章（v5.3）；**未经用户明确确认不得修改** |
| [`development/`](./development/README.md) | 开发文档：**需求功能、契约、实现细节、业务详规、交接与当前计划**，常驻 01–09、11、13、25、31、32（09 为 [交接文档](./development/09-handover.md)、25 为 [功能锁台账](./development/25-feature-locks.md)、31 为 [已验收架构蓝图](./development/31-enterprise-harness-memory-retrieval-and-acl-ux.md)、32 为 [当前总计划](./development/32-master-product-and-engineering-plan.md)） |
| [`experience/`](./experience/README.md) | 经验积累区：为后续制作可复用技能攒素材，按 [经验流水账](./experience/experience-log.md) 模板追加条目 |
| `agent-architecture-study/` | 超强 Agent 架构学习与对标档案（4 份，洁净室代号，本地参考未入库；当前总计划 32 的对照依据） |
| [`TEST-ACCOUNTS.local.md`](./TEST-ACCOUNTS.local.md) | 本地测试账号（不入库，不随 Git 分发） |

## 规则

- **先问清再计划再开发**：任何开发任务先问清目标 / 边界 / 验收标准 → 写计划等用户确认 → 才动手；讨论阶段不写代码（详见 [`AGENTS.md`](../AGENTS.md) §0）。
- **白皮书不能擅改**：改白皮书前必须先给用户修改提案（哪章、改什么、为什么），用户明确确认后才能落笔。
- **找规范**：大方向先读 [`whitepaper/README.md`](./whitepaper/README.md)，细节实现读 [`development/README.md`](./development/README.md)，交接读 [`development/09-handover.md`](./development/09-handover.md)。
- **维护**：一个主题只改对应那一份 md，别处链接不复述；过时文档与无用图片直接删除，历史看 git。
- **经验沉淀**：每次需求 / 开发 / 返工结束，把可复用的做法按模板追加到 [`experience/experience-log.md`](./experience/experience-log.md)；等用户明确要求时再据此制作技能，不提前创建。
- 已删除的旧文档（2026-12-31）：`00-overview-and-vision`、`11-boss-hermes-deployment`、`20-kernel-and-biz-modules`、`22-functional-organization-review`、`V3-BLUEPRINT`、`WHITEPAPER`、`backlog/`、`v1-retrospective/`、`assets/` 等——内容已并入白皮书 / 开发文档对应章节或已过时，不再保留。
- 2027-01-02 清理：根目录 `视频剪辑/` 已删；开发文档中已完成使命的一次性计划 / 执行日志 / 进度交接单 / 旧 UI 截图证据（原 10、14 及 proof、15、16、24、26、27、28 及 28-assets、29、30）、`scripts/hermes-isolation/2026-12-30.md` 与 `agent-kit/muse-setup.md` 已删除，有效结论保留在 09 交接、25 功能锁、31 蓝图与 32 总计划，完整历史看 git。
