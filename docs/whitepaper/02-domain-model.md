# 第 02 章 · 领域模型（GitHub 式）

> 状态：现行规范 ｜ 权威依据：[白皮书目录](./README.md) ｜ 最后对齐：2027-01-02
> 展开设计（开发文档）：[开发 02 · 抽屉 / 配额 / 血缘](../development/02-domain-drawer-quota-lineage.md)、[开发 03 · 权限 / 治理 / AI 委托](../development/03-permissions-governance-delegation.md)

## 2.1 层级总览

```text
企业租户（≈ GitHub Organization）
└── 企业大云盘（根容器，本身不直接挂成员权限）
    ├── 空间 A · 部门空间   ← 独立成员 / 角色 / ACL / 配额 / 审批 / 隐私模式 / Wiki
    ├── 空间 B · 项目空间   ← 独立成员 / 角色 / ACL / 配额 / 审批 / 隐私模式 / Wiki
    ├── 空间 C · 协同 / 项目空间 ← 默认归企业大池按实际用量计费（0 预占，默认仅成员可见，管理员管控谁可建项与单项目上限）；另保留从个人配额划拨子池建私人共享盘为可选方式
    └── ……（更多空间，互相平级）

员工 Alice ── 个人小云盘（personal，默认仅本人可见，独立配额）── 与企业空间并列，不在大云盘里面

群体：
  部门群体（Department，树形，管理员维护）
  小组（UserGroup，员工可自建 / 邀请制，如 3 人协同小组）
  一个员工可同时属于多个部门 / 小组；一个空间可同时授权给多个部门、多个小组、多个人（多对多）
```

## 2.2 关键实体与规则

| 实体 | 说明 |
| --- | --- |
| **企业租户** | 一个企业一个租户；多租户共享云与客户独立部署用同一套代码与镜像，差异只有配置与启用的业务服务 |
| **企业大云盘** | 企业的根容器；不直接承载权限，权限挂在空间上 |
| **空间** | 企业的“仓库”：部门空间、项目空间、协同空间等，互相平级；每个空间独立 ACL、配额池、可见性、加入策略、治理审批、AI 隐私模式、版本与 Wiki |
| **个人小云盘** | `drawer_type=personal`，属于员工本人，默认 `hidden + private`；外人不可见不可搜，不进群聊、不被公司助手读取；可划出子配额建协同空间 |
| **部门群体** | `departments`（树形）；组织架构由管理员维护 |
| **小组** | `user_groups` + `user_group_members`（多对多）；员工可自建 / 邀请；3 人协同小组可从个人配额划拨空间 |
| **授权主体** | `DrawerGrant.subject_type ∈ {user, department, group}`；成员关系实时计算，踢出小组 / 调离部门 / 撤权后下一次请求立即失效 |
| **协作闭环实体（`collab` 单空间隔离）** | `CollabGoal`（目标）、`CollabTask`（任务，支持多负责人与画布坐标持久化）、`CollabTaskEdge`（有向无环依赖边 DAG）、`PlanChangeProposal`（计划变更提案，含改前/改后 Diff 与过期作废）、`SpaceChatRoom` / `SpaceChatMessage`（绑空间轻群聊）；严格限定在单个 `collab` 协作空间内，`personal` 空间禁止进入。协作项目默认 0 预占走企业总存储池按实际用量计费、默认 `hidden + invite_only` 仅项目成员可见，由管理员控制「谁可建项」与「单项目上限」 |

> 术语映射（产品叫法 ↔ 代码表 / 字段）：空间 = `drawers`（`drawer_type ∈ personal / collab / department / company_public`）；部门群体 = `departments`；小组 = `user_groups` + `user_group_members`。详见 [第 07 章 术语表](./07-glossary.md)。

## 2.3 六个 GitHub 机制（全部保留，2026-12-31 拍板 1–2–3–4–5–6 全要）

| # | 机制 | 在本项目的对应 | 现状 |
| --- | --- | --- | --- |
| ① | 组织 / 团队 / 空间三级权限 | 租户 → 部门 / 小组 → 空间 ACL + 空间角色 + 两级监管 | 已有基础（`departments`、`user_groups`、`DrawerGrant`、`SubAdminScope`）；待把群体入口在 Web 显式化 |
| ② | Fork 式派生，保留最源头血缘 | 文件级：复制 / 移动继承 `origin_id` + `parent_asset_id`；**空间级：派生新空间（复制目录结构，文件带 origin 指回源头）** | 文件级已有；**空间级 Fork 待建** |
| ③ | PR 式入库 / 变更审批 | `PromotionRequest`、`pending_stage1/2`、`pre_audit / post_audit`、两级治理 | 已有，保持 |
| ④ | Issue 式权限申请 | `AccessRequest`（申请加入空间）、`PermissionRequest`（功能权限申请） | 已有，保持 |
| ⑤ | 版本历史 Diff + 回滚 | `AssetVersion`、版本 Diff、rollback；AI 改文档产生新版本 | 已有，保持 |
| ⑥ | 事件订阅（Actions 式） | 空间 / 文件 / 审批 / 成员变更事件；订阅方可是业务服务或 Harness | 站内通知、EventDelivery、SSE 已有；**对外部独立业务服务的 Webhook / SSE 订阅待建** |

## 2.4 员工离职与交接（配合“个人盘与企业盘并列”）

**原则**：企业空间归企业（租户），个人小云盘归员工；访问企业空间靠「成员关系」而不是「个人归属」。

离职（停用账号）是一个原子流程，由管理员在 Web 或由被授权的 Agent 执行：

1. **封账号**：禁用登录、吊销全部会话、Agent Token、Web 委托授权（`AgentDelegationGrant`）、个人 API Token；停止其个人助手与定时任务。
2. **清成员关系**：从所有部门 / 小组移除。ACL 在每次请求时实时按当前成员关系计算，移除后**毫秒级失效**，不依赖缓存清理。
3. **处理其拥有的协同空间**：必须先转移 `owner` 给同事，或由管理员接管；无人接管的协同空间走解散 + 配额回收。
4. **个人小云盘交接**（管理员或接手人二选一）：
   - **移交**：文件复制 / 移动到接手人个人盘或指定部门空间，`origin_id` 不变，原始上传人仍留在源头记录；
   - **归档**：按租户策略保留只读或软删除，释放员工配额。
5. **全程写只增审计**（谁执行了交接、转给谁、处置方式）。
