# 项目白皮书 · 企业抽屉式知识协同中枢

> **版本**：v5.3 · 2027-01-02 增补执行栈可插拔、安全压缩与授权分层原则
> **地位**：`docs/whitepaper/` 是项目**大方向**的唯一最高依据——定位、领域模型、三层架构、安全红线、路线、术语与理解图。细节功能实现不写在这里，写到 [`../development/`](../development/README.md)。
> **修改权限（硬规则）**：**未经用户明确确认，任何 AI / 开发者不得修改本文件夹内任何文件（含 HTML）**。需要改动时先向用户提交修改提案（哪一章、改什么、为什么），用户明确确认后才能落笔；规则见 [`AGENTS.md`](../../AGENTS.md) §0。
> **配套**：开发规则见 [`AGENTS.md`](../../AGENTS.md)；需求功能 / 契约 / 实现细节 / 交接见 [开发文档目录](../development/README.md)；理解图（HTML）见 [第 08 章 · 三层解耦理解图](./08-three-layer-diagrams.html)，在线版：[三层解耦理解图](https://4m0ewjuwybq92.doubao.link/app/app_17n0ftu6nbw)。

## 怎么读（这本书的结构）

| 章 | 文件 | 讲什么（只写大方向） |
| --- | --- | --- |
| 01 | [01-positioning.md](./01-positioning.md) | 项目定位、边界、六大目标、四个场景、明确不做、部署形态 |
| 02 | [02-domain-model.md](./02-domain-model.md) | GitHub 式领域模型：企业大云盘 / 空间 / 个人小云盘 / 部门群体 / 小组 / 六机制 / 离职交接 |
| 03 | [03-three-layer-architecture.md](./03-three-layer-architecture.md) | 三层架构：Kernel / Harness / 业务服务职责、落地方式、模型归属、现状资产对照 |
| 04 | [04-security-and-privacy.md](./04-security-and-privacy.md) | 十条安全与隐私红线、`ai_privacy_mode` 数据出口闸门、当前代码落点 |
| 05 | [05-development-rules.md](./05-development-rules.md) | 开发与设计总则：先问清再计划、白皮书的修改门槛、文档先行、依赖方向、测试门禁、协作习惯 |
| 06 | [06-roadmap.md](./06-roadmap.md) | P0–P4 迁移路线、P1 开工前前置设计、未来功能池、永久禁做 |
| 07 | [07-glossary.md](./07-glossary.md) | 术语表 + 产品叫法 ↔ 代码表 / 字段对照 |
| 08 | [08-three-layer-diagrams.html](./08-three-layer-diagrams.html) | 6 张理解图与 2026-12-31 全部拍板（在线版同链接） |
| 09 | [09-ui-design-language.md](./09-ui-design-language.md) | 系统级界面设计语言定调：气质、色彩 / 图标 / 文案纪律、动效标准、去后台化红线、组件复用与代码减法、手机端 Web/PWA 策略 |

细节章节已移出白皮书，放到 [`docs/development/`](../development/README.md)：

- [开发 01 · 工程目录与 AI 可读命名](../development/01-directory-and-naming.md)
- [开发 02 · 抽屉 / 配额 / 血缘](../development/02-domain-drawer-quota-lineage.md)
- [开发 03 · 权限 / 治理 / AI 委托](../development/03-permissions-governance-delegation.md)
- [开发 04 · 入库 / Wiki / 检索](../development/04-ingest-wiki-retrieval.md)
- [开发 05 · 审计 / 事件](../development/05-audit-events.md)
- [开发 06 · 上传审核与通知](../development/06-upload-review-notification.md)
- [开发 07 · 业务服务契约](../development/07-business-service-contract.md)
- [开发 08 · 按摩门店业务详规](../development/08-biz-massage-store.md)
- [开发 09 · 交接文档](../development/09-handover.md)

## 维护规则（只维护对应的那一份 md）

1. **白皮书只写大方向**：定位、领域模型、三层架构、安全红线、迁移路线、术语；具体需求、功能设计、契约、实现细节与交接一律放 `docs/development/`。
2. **白皮书修改门槛**：未经用户明确确认不得修改白皮书；AI 只能提修改提案，用户确认后才落笔；每次拍板在对应章节留日期与结论并更新本页变更记录。
3. **一个主题只在它对应的一章里维护**：别处需要时只写链接、不复制正文；`AGENTS.md` 只放执行守则与索引。
4. **开发文档同步**：开发中的细节改动写入 `docs/development/` 对应章节；涉及大方向时先向用户提出白皮书修订提案，不擅自改白皮书。
5. **不保留过期“前朝文件”**：被取代的文档与无用图片直接删除，不留在 `docs/` 里误导后续 AI；需要历史可查 git 记录。
6. **不写“已废弃方案”**：只写现行规范；现行实现与目标态的差异用「现状 / 目标」两栏写明。

## 变更记录

- 2026-12-31 v4：三层解耦（同仓库多服务过渡）、GitHub 式领域模型、六机制全要、个人盘并列 + 离职交接、平台自带 Harness 先行、快问 / 我的助手归 Harness、隐私模式数据出口闸门。
- 2026-12-31 v4.1：AI 可读命名（`kernel/` · `harness/` · `web-console/` · `business-services/` · `contracts/` · `shared-libs/` · `integrations/`）+ 命名铁律 + 旧名映射；补充部署形态（多租户 schema 就绪的私有化单实例，非 SaaS）。
- 2026-12-31 v5：白皮书拆成 `docs/whitepaper/` 按书分章（01–16），旧 `WHITEPAPER.md`、`00`、`20`、`V3-BLUEPRINT`、`11`、`22`、`backlog`、`v1-retrospective` 等散落 / 过期文档删除；`01–04`、`16`、`21` 收编为第 09–14 章。
- 2026-12-31 v5.1：白皮书只保留项目大方向（01–07 + 08 理解图）；原第 08–15 章细化为 `docs/development/` 01–08，新增交接文档 09；明确「白皮书未经用户确认不得修改」与「开发前必须先问清并制定计划」，过期空目录清理收尾。
- 2026-12-31 v5.2：按用户指令新增 [第 09 章 · 界面设计语言](./09-ui-design-language.md)——系统级视觉与体验定调（克制 / 留白 / 秩序 / 温度、去后台化 100%、动效 Token 化、组件复用与前端源码减量 ≥15%、「旁聊」即新会话、桌面双栏非抽屉、手机端响应式 Web + PWA 为唯一基线）；界面与文档禁用品牌对标文案。
- 2027-01-02 v5.3：经用户批准增补第 03 章 §3.6（现阶段全线复用开源 Hermes 执行栈、两车道与四端拉齐、多员工按轮沙盒高并发横扩、千万级索引归 Kernel 全可插拔）、第 04 章 §4.1.1（压缩状态实时 ACL/版本核验、云端向量/精排隐私闸门、多员工沙盒隔离与个人记忆边界）、第 09 章 §9.4.5（授权高频三大块一勾即用 + 折叠高级微调）。
