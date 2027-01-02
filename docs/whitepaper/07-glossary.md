# 第 07 章 · 术语表（产品叫法 ↔ 代码）

> 状态：现行规范 ｜ 权威依据：[白皮书目录](./README.md) ｜ 最后对齐：2026-12-31

## 7.1 白皮书术语

| 术语 | 含义 |
| --- | --- |
| **企业大云盘** | 企业租户的根容器，不对成员直接授权，权限都在空间上 |
| **空间** | 企业的“仓库”：部门 / 项目 / 协同空间，平级，独立 ACL、配额、治理、隐私模式、版本与 Wiki |
| **个人小云盘** | `drawer_type=personal`，员工私有，与企业空间并列 |
| **部门群体 / 小组** | `departments` / `user_groups`；可作为 `DrawerGrant` 授权主体，与空间多对多 |
| **Agent Harness** | 独立运行的 Agent 运行时（模型循环、工具、技能、记忆、沙箱、通道）；平台自带一套先行，协议可换 |
| **快问 / 我的助手** | 都归 Harness：快问是内置只读助手预设；我的助手是员工个人助手实例 |
| **企业底座 Kernel** | 唯一数据与权限真相源（空间 / 文件 / 版本 / 血缘 / ACL / 委托 / 配额 / 审计 / 检索 / Wiki / MCP / 事件） |
| **企业业务服务** | 每行业独立服务（如按摩门店），自己的库 / 页面 / 规则 / 业务 Agent 资产，只走底座公开接口 |
| **origin_id** | 文件进入系统时分配的不可变源头标识，跨空间流转不变 |
| **Web 委托授权** | `AgentDelegationGrant`：用户在 Web 显式勾选确认后 Agent 才能代操作，未勾选 Fail-Closed |
| **ai_privacy_mode** | 空间隐私模式：`cloud_allowed` / `local_only` / `disabled`，由底座在数据出口把关 |
| **任务连线图（DAG）** | 协作空间内任务的有向无环依赖图（看板 / 连线图 / 列表共用同一份 Kernel 数据源），上游完成后自动点亮并解锁下游任务 |
| **计划变更提案** | AI 修改协作任务计划前提交的改前 / 改后 Diff 确认单（`PlanChangeProposal`），支持同意 / 提出修改意见 / 拒绝与过期自动作废 |
| **执行检查点** | Harness 基于 `LangGraph` + PostgreSQL Checkpointer 保存的 AI 运行断点状态，支持人工审批暂停、跨进程重启与幂等恢复 |
| **待发送队列** | AI 运行期间用户追加的消息排队区（`run_inbox`），支持排队、撤回与「追加到本次」 |
| **四分级证据标签** | 报告与进度卡内对结论来源的分级标注：原文 / 工具直读（`verified`）、确定性推导（`derived`）、合理推断（`inferred`）、未知 / 缺证据（`unknown`） |

## 7.2 产品叫法 ↔ 现有代码对照（避免 AI 读代码时迷路）

| 产品叫法 | 现有代码 / 表 / 字段 | 说明 |
| --- | --- | --- |
| 企业租户 | `tenants`（`slug` 唯一）；`tenant_id` 贯穿所有业务表 | 当前只有默认租户 |
| 企业大云盘 | 租户下的根容器（产品概念，无独立表） | 空间 / 个人小云盘都挂在租户下 |
| 空间 | `drawers`（`drawer_type`: `personal` / `collab` / `department` / `company_public`） | 文档里“抽屉”= 代码里的 `drawer` = 产品里的空间 |
| 个人小云盘 | `drawers` where `drawer_type='personal'` | 与企业空间并列，不进群聊 |
| 部门群体 | `departments` | 树形 |
| 小组 | `user_groups` + `user_group_members` | 员工可自建 / 邀请 |
| 授权主体 | `DrawerGrant.subject_type ∈ {user, department, group}` | 子分类覆盖见 `CollectionGrant` |
| 配额划拨 | `quota_pools`（`quota_pool_id`） | 个人主池 → 协同子池 |
| 版本 / 血缘 | `AssetNode`、`AssetVersion`、`OriginRecord`（`origin_id`、`parent_asset_id`） | 不可变源头 |
| AI 委托 | `AgentDelegationGrant`、`AgentToken`、`StewardMount` | Web 显式勾选 + 三重校验 |
| 快问 / 我的助手 | 现在：`ask_ai_service.py`、`StewardMount`、统一对话 `/chat/assistants`；目标：`harness/` | P1 搬迁 |
| 业务模块（过渡期） | `biz/<id>/`、`backend/app/biz_host/`、`frontend/scripts/sync-biz-registry.mjs`；目标：`business-services/<id>/`、`kernel/app/biz_registry/` | P2 搬迁 |
