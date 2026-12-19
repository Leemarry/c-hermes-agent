# 17. 夜间 `/goal` 开发规格书：RBAC 完整权限 + `docs/14` 五大企业级功能

> **创建时间**：2026-12-20  
> **基准提交**：本地 `e:\Amireux\Music\c-p`（分支 `v2-release`）+ GitHub (`origin/v2-release`) + 测试服 `ubuntu@82.157.113.188:/home/ubuntu/projects/c-p` 均对齐 **`7208a7b`**  
> **当前 Alembic HEAD**：`0010_push_throttle_and_preferences`（本任务新增迁移统一编号为 **`0011_enterprise_features`**）  
> **执行策略**：**今晚跳过所有手工测试（`docs/15` 测试 ②–⑥ 顺延到明天）**。本轮目标是按本文件逐项完成设计、开发、自动化单测、`tsc --noEmit`、构建校验并部署到测试服 `http://82.157.113.188/`，留待明天统一验收测试。

---

## 0. 执行总览与范围边界

| 编号 | 模块 | 今晚动作 | 交付物 |
| :--- | :--- | :---: | :--- |
| **A** | **RBAC 菜单与功能权限模板** | **全量开发上线** | 后端 `admin_rbac_service.py` + `require_permission` + `/auth/me` 权限下发 + 修复 2 个现存权限 Bug + 拆分 `提示词模板` 独立菜单 + 角色/用户组勾选 UI + 单测 |
| **B (#1)** | **竞品能力补齐（RAGFlow / Dify / Notion AI / 飞书文档）** | **只做评估，不写功能代码** | 产出 [`docs/18-competitor-gap-assessment.md`](./18-competitor-gap-assessment.md) 源码级差距报告与最小高回报路线图 |
| **C (#2)** | **技能库 + 一键「蒸馏」克隆岗位助手** | **全量开发上线** | `skill_packages` 表 + 脱敏预检器 + 审批流 + 一键克隆（权限从零重算）+ Web 技能与模板库 UI + 单测 |
| **D (#3)** | **即时洞察 + 活的定时巡检** | **全量开发上线** | `insight_rules` / `insight_runs` 表 + 事件驱动即时洞察 + `worker.py` 周期巡检兜底 + 每日预算熔断 + 接入 `push_throttle_service.py` + 卡片式规则 UI + 单测 |
| **E (#4)** | **跨部门受控接力协同（飞书卡片一键投递/采纳/撤回）** | **补齐剩余闭环并上线** | 基于现有 `promote`/`shares`/`lineage` 补齐 `asset_relays`、采纳/反馈/转发/撤回、单文件分享撤回、改版/撤回联动下游提醒、飞书接力交互卡片、向下血缘接力视图 + 单测 |
| **F (#5)** | **白盒助手工位（透明成长档案）** | **全量开发上线** | 聚合接口 + `AgentWorkstationPanel.tsx` 五板块工位（身份与范围 / 技能栏 / 日程与巡检 / 记忆本 / 值班日志）+ 预留 `HarnessAdapter` v1 接缝 + 单测 |

### 明确禁止今晚顺手做的事（防跑偏）
1. **不要要求用户做手工测试**；`docs/15` 的测试 ②–⑥ 和新飞书机器人 `cli_abac1e91ac789bef` 开发者后台确认全部留到明天。
2. **不要为 `#1 竞品补齐` 写业务功能代码**，只输出评估文档 `docs/18-competitor-gap-assessment.md`。
3. **不要做 `#6 AI 预审助手`（无人值守全自动审批）**，AI 永远只打分/评估/提示，不自动放行。
4. **不要碰 `vendor/hermes-agent` 上游子模块或真实容器沙盒**（Phase 2/3），但要在工位/技能/巡检接口里留出清晰的适配器边界。
5. **严禁动 TDengine 容器、严禁在生产库跑 `pytest`、严禁输出或提交任何 `.env` / 密码 / API Key / Token**。
6. **严禁破坏 `AGENTS.md` §3 安全红线**（详见文末第 8 节）。

---

## 1. 模块 A：RBAC 菜单与功能权限模板（全量实现）

### 1.1 现状与已核实的 2 个 Bug（必须顺手修掉）
- `frontend/src/app/page.tsx:454` 写死 `const isAdmin = user.global_role === "super_admin" || user.global_role === "tenant_admin";`，但 `backend/app/api/routes/models_admin.py` 全量使用 `require_super_admin`，导致 `tenant_admin` 看到「管理后台」点进去报 403。
- `backend/app/api/routes/audit.py:16` 允许 `auditor`（审计员）查看租户全量审计日志，但前端 `isAdmin` 把 `管理后台 → 审计与血缘` 对 `auditor` 隐藏了。
- `backend/app/api/routes/models_admin.py:39-43` 把全局提示词模板与模型 API Key 绑在同一个 `require_super_admin` 上，且页面嵌在「模型池」里，导致分监管/授权用户组无法只管理提示词而不碰密钥。

### 1.2 架构设计：双层权限，零新表（复用 `Tenant.settings_json` + `UserGroup`）
- **第一层（保持不变）**：数据层 ACL（`DrawerGrant` / `CollectionGrant` / `SubAdminScope` / `AssetShare`）依然是唯一数据访问裁决者。**拥有菜单权限 ≠ 拥有未授权抽屉的数据权限**。
- **第二层（本次新增）**：功能与菜单权限（RBAC Templates），存储在 `Tenant.settings_json['rbac_templates']`（改写时必须赋值新 `dict` 拷贝以触发 SQLAlchemy JSONB 变更追踪；**零迁移**）：
  ```json
  {
    "roles": {
      "tenant_admin": ["admin.panel.view", "admin.org.manage", "admin.prompts.manage", "admin.audit.view", "skill.library.review", "relay.manage_org"],
      "sub_admin": ["admin.panel.view", "skill.library.submit", "skill.library.review"],
      "auditor": ["admin.panel.view", "admin.audit.view"],
      "employee": ["skill.library.submit"]
    },
    "groups": {
      "<group_uuid>": ["admin.panel.view", "admin.prompts.manage"]
    }
  }
  ```

### 1.3 权限点清单（共 10 个固定 Key）与红线锁定

| Permission Key | 中文名称 | 控制范围 | 默认授予角色 |
| :--- | :--- | :--- | :--- |
| `admin.panel.view` | 进入管理后台 | 显示左侧「管理后台」入口 | `super_admin`（锁死）, `tenant_admin`, `sub_admin`, `auditor` |
| `admin.org.manage` | 组织与成员管理 | `管理后台 → 租户与组织`（新建部门/用户/用户组/分配分监管） | `super_admin`（锁死）, `tenant_admin` |
| `admin.prompts.manage` | 全局提示词模板管理 | 独立子标签 `管理后台 → 提示词模板`（读写 5 个全局模板） | `super_admin`（锁死）, `tenant_admin`（可按需勾给 `sub_admin`/组） |
| `admin.models.manage` | 模型池与密钥配置 | `管理后台 → 模型池`（API Key / BaseURL / 预设） | **仅 `super_admin` 默认，受高危提示保护，不可放给 `employee`/`auditor`** |
| `admin.channels.manage` | 通道与群白名单配置 | `管理后台 → 通道与日志`（群绑定、播报者、运行日志） | `super_admin`（锁死）, `tenant_admin` |
| `admin.audit.view` | 审计与血缘查看 | `管理后台 → 审计与血缘`（数据范围仍受 `audit.py` ACL 限制） | `super_admin`（锁死）, `tenant_admin`, `auditor` |
| `admin.rbac.manage` | 角色与菜单权限管理 | 修改 `rbac_templates` | **仅 `super_admin`（红线锁死，不可下放）** |
| `skill.library.submit` | 蒸馏并提交技能包 | 从本人助手蒸馏技能/角色提交到公司技能库审核 | 全部激活角色默认开启 |
| `skill.library.review` | 审核与下架技能包 | 批准/驳回/归档技能库投稿 | `super_admin`（锁死）, `tenant_admin`, `sub_admin` |
| `relay.manage_org` | 管理跨部门接力策略 | 查看租户内接力统计/合规强制撤回（不穿透私有抽屉正文） | `super_admin`（锁死）, `tenant_admin` |

**红线锁死规则（服务端强制校验，任何模板篡改都无法绕过）**：
1. `super_admin` 恒拥有全部权限且不可被移除 `admin.rbac.manage`；
2. `admin.rbac.manage`、`admin.models.manage`（查看/改写密钥）、创建/提权 `super_admin`、`AuditPenetrationTicket`（穿透私人抽屉）、AI 委托授权开关（必须本人在 Web 手动确认）、删改 `audit_logs`（Append-Only）——**永不可通过 RBAC 模板下放给普通组或越权放开**。
3. **`sub_admin` 编辑 `admin.prompts.manage` 时**：若要严格限定“分监管只改自己负责抽屉的 `review_prompt` 还是也可改全局模板”，默认策略设为：
   - 分监管在 **待办页** 可随时改自己有 `approve_access` 权限抽屉的 `review_prompt`（`drawers.py` 已实现，保留不变）；
   - 全局 5 模板默认**只给 `super_admin` 与 `tenant_admin`**，但 `super_admin` 可在 RBAC 配置台勾选 `admin.prompts.manage` 给 `sub_admin` 角色或指定用户组——既满足“管理员按需勾给分监管”，又默认稳妥防误改全局！
4. **最终生效权限计算公式**：
   - `permissions = DEFAULT_LOCKED(user.global_role) ∪ tenant.rbac_templates.roles[user.global_role] ∪ ⋃_{g ∈ user.group_ids} tenant.rbac_templates.groups[g]`
   - 减去 `NON_DELEGATABLE_KEYS`（若 `user.global_role != 'super_admin'`）。
   - 注意：`tenant_id` 严格隔离，跨租户无效。

### 1.4 后端改动文件清单
1. **新建 `backend/app/services/admin_rbac_service.py`**：
   - 定义 `PERMISSION_CATALOG`（key / label / desc / group / redline_locked / super_admin_only）、`DEFAULT_ROLE_TEMPLATES`、`NON_DELEGATABLE_KEYS`；
   - `resolve_user_permissions(db, user) -> list[str]`（排序稳定、去重、服务端强过滤红线 Key）；
   - `get_rbac_config(db, tenant_id) -> dict`；
   - `update_role_template(db, tenant_id, role_name, perm_keys, actor)` & `update_group_template(db, tenant_id, group_id, perm_keys, actor)`（校验合法 Key、拒绝非 `super_admin`、拒绝下放 `NON_DELEGATABLE_KEYS`、写 `audit_logs` `admin.rbac_update`）。
2. **修改 `backend/app/api/deps.py`**：
   - 新增 `require_permission(perm_key: str)` 依赖工厂（调用 `resolve_user_permissions`；`web_session` 与 Agent Token 均适用，且管理写操作叠加 `require_web_session`）；拒绝时返回 403 中文提示及缺少的权限名，并记 `audit_logs` `auth.permission_denied`。
3. **修改 `backend/app/schemas/__init__.py` & `backend/app/api/routes/auth.py`**：
   - `UserOut` 增加 `permissions: list[str] = Field(default_factory=list)`；
   - `build_user_out` 填充 `permissions`（`/auth/login` 与 `/auth/me` 自动带出，旧前端向后兼容）。
4. **修改各路由鉴权守卫**：
   - `backend/app/api/routes/models_admin.py`：
     - `GET/PUT /admin/models/prompts*` 改为 `Depends(require_permission('admin.prompts.manage'))` + `Depends(require_web_session)`；
     - 其余模型池/密钥接口保持 `require_permission('admin.models.manage')`（默认仅 `super_admin`）+ `require_web_session`；
   - `backend/app/api/routes/org.py`：
     - `POST /departments`、`POST /users`、`POST /groups`、`POST /sub-admins/{uid}/drawers/{did}` 改为 `require_permission('admin.org.manage')` + `require_web_session`；**禁止非 `super_admin` 创建/提权 `super_admin`**；
     - `POST /penetration-tickets` **保持死锁 `require_super_admin`**；
     - 新增：`GET /org/rbac`（需 `admin.rbac.manage`）、`PUT /org/rbac/roles/{role_name}`（需 `admin.rbac.manage` + `require_web_session`）、`PUT /org/rbac/groups/{group_id}`（需 `admin.rbac.manage` + `require_web_session`）。
     - 若前端需要 `GET /org/users` 支持在组织页显示成员分组，可保留现有返回；确保 `POST /groups` 外补 `PUT /org/groups/{group_id}/members` 或复用已有逻辑方便维护用户组成员。
   - `backend/app/api/routes/stewards.py` & `channel_runtime.py`：
     - 通道绑定/群日志接口改为 `require_permission('admin.channels.manage')`（默认 `super_admin`、`tenant_admin`）；
   - `backend/app/api/routes/audit.py`：
     - 校验 `admin.audit.view` 才放行跨人查询，否则只看自己 `actor_user_id == user.id` 或自己名下抽屉（保持原有 `sub_admin` / `employee` 收窄规则！）。
5. **前端改动**：
   - `frontend/src/lib/types.ts`：`User` 增加 `permissions?: string[]`；新增 `RbacConfig` / `PermissionMeta`；
   - `frontend/src/lib/api.ts`：新增 `getRbacConfig`、`updateRoleRbac`、`updateGroupRbac`、`updateGroupMembers`；
   - `frontend/src/app/page.tsx`：
     - `const perms = new Set(user.permissions || []);`
     - `const can = (k: string) => user.global_role === "super_admin" || perms.has(k);`
     - `管理后台` 导航仅当 `can("admin.panel.view")` 显示（**自动修复 `auditor` 看不到菜单！**）；
     - `adminTabs` 按权限动态过滤并默认切到第一个有权限的 tab：
       - `tenant_org`（`租户与组织`，`admin.org.manage`）
       - `prompts`（**新拆出的独立子标签 `提示词模板`**，`admin.prompts.manage`）
       - `models`（`模型池`，`admin.models.manage`）
       - `channels`（`通道与日志`，`admin.channels.manage`）
       - `audit`（`审计与血缘`，`admin.audit.view`）
   - `frontend/src/components/ModelsAdminPanel.tsx`：移除内嵌的 `<PromptTemplatesCard />`，只保留模型池与密钥配置；`<PromptTemplatesCard />` 直接挂到 `管理后台 → 提示词模板`；
   - **新建 `frontend/src/components/RbacPermissionsCard.tsx`**（挂在 `管理后台 → 租户与组织` 下方，仅 `can("admin.rbac.manage")` 可见）：
     - 角色模板矩阵表（`tenant_admin` / `sub_admin` / `auditor` / `employee` × 权限点复选框；红线锁死项置灰并写中文原因）；
     - 用户组权限覆盖表（每个 `UserGroup` 一行复选框，随时增删成员与勾选权限）；
     - 一键保存 + 中文成功/失败提示 + 审计可追溯提示。

### 1.5 模块 A 验收单测
- `backend/tests/test_admin_rbac.py`：
  - `super_admin` 恒有全部权限且无法被降权/剥离；
  - `tenant_admin` 默认可进 `org`/`prompts`/`channels`/`audit`，不可碰 `admin.models.manage` 与 `admin.rbac.manage`（返回 403，不再误放或误封）；
  - `auditor` 默认拥有 `admin.panel.view` + `admin.audit.view`，可查审计但不能改组织/提示词/模型；
  - `sub_admin` 在未勾 `admin.prompts.manage` 时调全局提示词报 403，被勾选后（或加入授权组后）立刻返回 200；但仍无法改 `ai_model_providers`（403）；
  - 非 `super_admin` 即使伪造请求调 `PUT /org/rbac/*` 或 `POST /org/users` 创建 `super_admin` 均返回 403；
  - `require_web_session` 拦截 Agent Token 修改 RBAC / 提示词 / 组织；
  - 前端 `agentHubLogic` / `RbacMenu.test.mjs` 断言 `auditor` 能看到 `审计与血缘`、`tenant_admin` 看不到 `模型池` 但能看到 `提示词模板`、`sub_admin` 仅授权后看到 `提示词模板`。

---

## 2. 模块 B（`docs/14 #1`）：竞品能力补齐评估（**只出报告，不写功能代码**）

夜间 `/goal` 代理必须扫描真实仓库代码，对照四大标杆写出 **`docs/18-competitor-gap-assessment.md`**，包含：
1. **源码级盘点表**：针对 `RAGFlow`、`Dify`、`Notion AI`、`飞书文档`，逐项核对 `c-p` 当前真实文件（给出具体 `file:line`）：
   - 复杂文档解析 / PDF 表格 / OCR / 坐标级可点击溯源引用
   - 可视化工作流 / 表单卡片式自动化编排
   - LLM Wiki 在线块编辑 / 双向链接图谱 / 表格·画廊·时间线视图
   - 多人行内评论 / `@同事` / `@助手`
   - 权限 / 血缘 / 审计 / IM 机器人 / MCP（我方优势复核）
2. **「自建 vs 外接插件」决策表**：明确列出哪些该自己写（ACL 强绑定层、引用高亮、卡片式规则）、哪些该以适配器外接（重型扫描件 PDF 解析，如 RAGFlow 解析接口 / 专用 OCR）。
3. **ROI 排序路线图**：按 `工作量 / 用户感知 / 安全性 / 依赖关系` 排成 Batch 1 / Batch 2 / Batch 3，给出每批的预计改动文件清单与数据表草案，供明天拍板后再开发。
4. **硬约束**：不要在本轮编写任何 RAGFlow/Dify/Wiki 富文本编辑器代码。

---

## 3. 模块 C（`docs/14 #2`）：技能库 + 一键「蒸馏」克隆岗位助手（全量实现）

### 3.1 目标体验
老员工（如资深法务、金牌销售）调教好了自己的助手后，点 **「蒸馏并提交到公司技能库」** → 系统自动剥离所有私有数据/记忆/密钥，并高亮扫描手机号/邮箱/密钥/疑似客户名供员工人工确认删改 → 提交管理员审核 → 上架公司「技能与模板库」 → 新同事点 **「克隆同款助手」**，1 分钟得到一个独立的新岗位助手（**权限从零按克隆者本人重新计算，绝不继承原作者抽屉权限与密钥**）。

### 3.2 数据表设计（纳入迁移 `0011_enterprise_features.py`）

**表 1：`skill_packages`**（继承 `TenantScopedMixin`）
| 字段 | 类型 | 约束/说明 |
| :--- | :--- | :--- |
| `id` | `UUID PK` | `uuid4` |
| `tenant_id` | `UUID FK tenants` | 租户强隔离，加索引 |
| `slug` | `String(120)` | 租户内唯一 `(tenant_id, slug)` |
| `name` | `String(120)` | 技能/岗位包名称 |
| `category` | `String(40)` | `legal` / `sales` / `rd` / `design` / `ops` / `general` |
| `summary` | `String(400)` | 一句话用途描述 |
| `source_mount_id` | `UUID nullable` | 来源助手（不加级联删除，原助手删除后包仍可留存） |
| `author_user_id` | `UUID FK users` | 投稿人 |
| `role_preset` | `String(32)` | `default/pm/developer/designer/analyst/research/custom` |
| `role_md_template` | `Text` | 脱敏后的 `ROLE.md` / `system_prompt` 模板 |
| `skills_json` | `JSONB` | `[{"id": "contract_check", "title": "...", "content_md": "..."}]` |
| `quick_prompts_json` | `JSONB` | `["帮我检查这份合同的违约条款", ...]`（最多 10 条） |
| `patrol_templates_json` | `JSONB` | 可选定时/洞察规则模板列表（**克隆后一律默认 `is_enabled=False`**） |
| `recommended_model_slot` | `String(32)` | 如 `text_llm`（**绝不存 `api_key` 或 `base_url`**） |
| `redaction_report_json` | `JSONB` | 脱敏扫描结果：`{"stripped_fields": [...], "findings": [{"type": "phone", "excerpt": "...", "line": 3}], "confirmed_by_author": true}` |
| `status` | `String(24)` | `CheckConstraint`: `draft` / `pending_review` / `published` / `rejected` / `archived` |
| `reviewer_user_id` | `UUID FK users nullable` | 审核人 |
| `review_note` | `Text` | 驳回/通过意见 |
| `version_num` | `Integer` | 默认 1 |
| `clone_count` | `Integer` | 默认 0（每次成功克隆原子 +1） |
| `tags_json` | `JSONB` | 标签数组 |
| `created_at` / `updated_at` / `published_at` | `DateTime(tz)` | 时间戳 |

### 3.3 脱敏扫描与安全剥离器（`backend/app/services/skill_library_service.py`）
1. **强制剥离（永远不进入 `skill_packages`）**：
   - 原助手绑定抽屉 ID 列表（`default_drawer_ids_json`）、个人私有抽屉内容、`USER.md`/`MEMORY.md` 长期记忆、任何 `api_key`/`token`/`secret`/`app_id`/`app_secret`/`bot_open_id`/`external_chat_id`、`AgentToken`、`StewardMount.model_override_json`、`service_agent_token_id`。
   - `redaction_report_json.stripped_fields` 如实列出被自动剥离的字段名，白盒展示给提交人。
2. **正则敏感词预检（`scan_sensitive_text(text)`）**：
   - 中国大陆手机号 `1[3-9]\d{9}`（脱敏掩码展示）
   - 电子邮箱地址
   - 疑似密钥 / Token：`sk-[A-Za-z0-9_-]{16,}`、`AKIA[0-9A-Z]{16}`、`Bearer\s+[A-Za-z0-9._-]{16,}`、`ghp_[A-Za-z0-9]{20,}`、`cli_[a-f0-9]{12,}`
   - 内网 IP / 带密码 URL（`://[^:/\s]+:[^@/\s]+@`）
   - 自定义敏感词（可选读取 `Tenant.settings_json['skill_sensitive_keywords']`）
   - **阻断策略**：若检测到 `secret_key` / `token` / `url_with_creds`，**禁止提交为 `pending_review`**，必须先手动清除或点「自动替换脱敏占位符」；手机号/邮箱等中风险项要求勾选 `confirm_redacted=true` 才允许提交。
3. **克隆零继承规则（红线）**：
   - 调用克隆接口时，校验 `tenant.allow_employee_create_agent`（及租户 `max_agents` 上限），为 **调用者本人** 新建：
     - 独立 `AgentPersona`（`owner_scope='user_personal'`, `owner_user_id=caller.id`, `default_drawer_ids_json=[]`）
     - 独立 `AgentToken`（新生成随机 Token）
     - 独立 `StewardMount`（`owner_user_id=caller.id`, `mount_scope='user_personal_byo'` 或按现有规则创建，**不复制原 `AgentAssignment`、不复制原飞书凭证、不复制原 `AgentDelegationGrant`、不复制原 `model_override_json`**！）
     - 若模板含 `patrol_templates_json`，为用户写入 `insight_rules` 草稿，但 **`is_enabled=False` 且 `drawer_id=None`**，必须由克隆者自己绑定有权限的抽屉并手动启用。
   - **全链路审计**：`skill.package_create` / `skill.package_submit` / `skill.package_review` / `skill.package_archive` / `skill.package_clone`。
   - **同步预留 `HarnessAdapter` v1 字段**：`skills_json` 里的每项结构与标准 `SKILL.md` 对齐（`id`, `title`, `content_md`），Phase 2 接入外部 Hermes 时可直接落盘到 `<mount_id>/skills/<id>/SKILL.md`。

### 3.4 API 接口清单（新建路由 `backend/app/api/routes/skill_library.py`）
挂在 `/api/v1/skill-library` 下（注册到 `backend/app/main.py`）：
- `POST /distill-preview`（`require_web_session` + `skill.library.submit`）：传 `mount_id`（必须本人拥有或有管理权限），返回自动组装的草稿、`stripped_fields`、`findings` 及 `has_blocking_secret` 布尔值。
- `POST /packages`（`require_web_session` + `skill.library.submit`）：保存草稿或直接提交审核（`submit_for_review=true` 时校验 `has_blocking_secret == False` 且 `confirm_redacted == True`）。
- `GET /packages`：列表与筛选（`status` 默认只返 `published`，投稿人可加 `mine=true` 看自己的草稿/驳回，审核员加 `status=pending_review` 看待审；支持 `category`、`q` 关键词）。
- `GET /packages/{package_id}`：详情（非 `published` 仅作者或 `skill.library.review` 可看）。
- `POST /packages/{package_id}/review`（`require_web_session` + `skill.library.review`）：`decision: approve|reject|archive` + `note`（加 `with_for_update()` 行锁防并发！通过时置 `published` + `published_at`，并给作者发站内通知）。
- `POST /packages/{package_id}/clone`（`require_web_session`）：只能克隆 `published` 状态的包；接受 `assistant_name`、`preferred_model_id?`；事务内新建个人助手 + 零授权 + 可选停用态巡检草稿 + `clone_count += 1` + 写审计；返回新 `mount_id` 与向导下一步提示（“去选授权抽屉 / 去绑飞书 / 去开启巡检”）。
- `DELETE /packages/{package_id}`：仅作者删自己的 `draft`/`rejected`，或审核员归档。

### 3.5 前端 UI（最小增量，融入现有 `我的助手`）
- **新建 `frontend/src/components/SkillLibraryPanel.tsx`**，作为 `AgentHubPanel.tsx` 里的新顶层子标签 **`技能与模板库`**（以及在每张助手卡片操作菜单加 **`蒸馏为模板`** 按钮）：
  - 筛选栏：搜索框、岗位分类胶囊（全部/法务/销售/研发/设计/运营/通用）、只看我的投稿 / 待审核（按 `skill.library.review` 显示）；
  - 卡片网格：包名、岗位徽标、一句话简介、含几份技能/快捷指令/巡检模板、克隆次数、`预览详情` 与 `一键克隆` 按钮；
  - **蒸馏提交弹窗**：选来源助手 → 自动拉 `/distill-preview` → 勾选要带的 `ROLE.md`/技能/快捷指令/巡检模板 → 醒目展示「已自动剥离的私密项」与「脱敏扫描告警」（支持一键脱敏替换，含密钥红灯禁提交）→ `存草稿` 或 `提交审核`；
  - **克隆向导弹窗**：输入新助手名 + 可选模型槽位 → 明确告知「不会继承原作者的任何文件、记忆或飞书账号」→ 一键克隆后直接跳去该助手的「授权抽屉 / 工位」视图。
- 在 `ApprovalsAndAuditPanel.tsx`（`待办` 页）增加一段轻量「技能库待审核投稿（N）」卡片（仅 `skill.library.review` 可见）。

### 3.6 模块 C 验收单测
- `backend/tests/test_skill_library.py`：
  - 敏感词扫描准确命中手机号/邮箱/`sk-...`/`AKIA...`/带密码 URL，密钥命中时强制阻断提交；
  - 蒸馏自动剥离 `default_drawer_ids_json`/`model_override_json`/飞书凭证/token；
  - 审批带 `with_for_update()` 与状态校验（`published` 不可再驳回为 `rejected` 回滚并发冲突，仅 `pending_review` 可批/驳）；
  - 克隆后的新助手：`owner_user_id == cloner.id`、`default_drawer_ids_json == []`、`AgentDelegationGrant` 为空、`insight_rules` 默认 `is_enabled=False`、不复用原作者 `AgentToken`；
  - 跨租户不可见不可克隆。

---

## 4. 模块 D（`docs/14 #3`）：即时洞察 + 活的定时巡检（全量实现）

### 4.1 痛点与设计定位（避免重复造定时表单）
- **不要再制造第四个让人懵的定时输入框**。与现有能力清晰划界：
  - 现有 `NotificationSubscription.digest_cron`：纯文件变动列表汇总（无 AI 判定）；
  - 现有 `ChannelBinding.cron_digest_expr`：群内固定播报计划（未来由 Harness 接管）；
  - **本次新增「洞察与巡检规则（`insight_rules`）」**：唯一带有 **“AI 内容核查 + 异常才提醒（无事不吵）+ 每日预算熔断”** 的双引擎：
    1. **即时洞察（`trigger_type='event'`）**：上传/改版/Wiki 更新/冲突检测一发生，秒/分钟级自动核查；符合风险才推。
    2. **活的定时巡检（`trigger_type='cron'`）**：在 `backend/app/worker.py` 每分钟 tick 内兜底巡检（如每天 09:00 检查超期/未处理/新增重点文件）；`skip_if_empty=True` 无新异常绝不吵人。
- **统一出口**：发现结果**一律走现有 `push_throttle_service.py`**（高危 `urgency='high'` 可穿透冷却窗口；普通洞察走用户/群合并窗口 + 静音时段 + flush 前 Fail-Closed ACL 二次校验）。

### 4.2 数据表设计（纳入迁移 `0011_enterprise_features.py`）

**表 2：`insight_rules`**（继承 `TenantScopedMixin`）
| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | `UUID PK` | `uuid4` |
| `tenant_id` | `UUID FK tenants` | 租户隔离 |
| `owner_user_id` | `UUID FK users` | 规则归属人（执行时严格按此人当前 ACL 查抽屉！） |
| `mount_id` | `UUID FK steward_mounts` | 负责核查的助手 |
| `name` | `String(120)` | 规则名称，如「合同违约金即时核查」 |
| `trigger_type` | `String(16)` | `event` / `cron` |
| `event_types_json` | `JSONB` | `["asset.uploaded","asset.new_version","drawer.file_published","alert.conflict_detected"]` |
| `cron_expr` | `String(64) nullable` | 五段 Cron，用现有 `digest_service.validate_cron` 校验 |
| `drawer_ids_json` | `JSONB` | 监控的抽屉 UUID 列表（为空且为草稿时禁用；启用时必 ≥1） |
| `keywords_json` | `JSONB` | 快速预筛关键词列表（先廉价文本匹配再调 LLM，大幅省 Token！） |
| `prompt_instruction` | `Text` | 告诉助手查什么（最长 1000 字），如「重点标注违约金>20%、自动续约条款」 |
| `skill_id` | `String(120) nullable` | 可选引用该助手绑定的技能 ID |
| `severity_threshold` | `String(16)` | `info` / `warning` / `high`（低于阈值保持静默） |
| `skip_if_empty` | `Boolean` | 默认 `true`（无发现不发消息） |
| `notify_channels_json` | `JSONB` | `["in_app", "feishu_dm"]`（可选加 `group_binding_id` 仅允许非 `personal` 抽屉！） |
| `target_group_binding_id` | `UUID nullable` | 若需播报群，校验 `drawer_type != 'personal'` 且 `allow_proactive_broadcast=True` |
| `cooldown_minutes` | `Integer` | 同一规则对同一文件冷却期，默认 `30` |
| `daily_max_runs` | `Integer` | 单规则每日触发上限，默认 `20`（防批量上传烧爆 Token） |
| `is_enabled` | `Boolean` | 默认 `false`（安全优先，新建/克隆需显式启用） |
| `last_run_at` / `last_finding_at` | `DateTime(tz) nullable` | 上次运行 / 上次产出异常时间 |
| `last_run_status` | `String(24)` | `never` / `silent` / `alerted` / `budget_capped` / `error` |
| `created_at` / `updated_at` | `DateTime(tz)` | 时间戳 |

**表 3：`insight_runs`**（继承 `TenantScopedMixin`，用于白盒历史 & 每日预算计数）
| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | `UUID PK` | `uuid4` |
| `tenant_id` | `UUID FK tenants` | 租户隔离 |
| `rule_id` | `UUID FK insight_rules ON DELETE CASCADE` | 所属规则（建索引 `(rule_id, created_at)`） |
| `mount_id` | `UUID FK steward_mounts` | 归属助手（方便工位值班日志查询） |
| `owner_user_id` | `UUID FK users` | 规则主人 |
| `trigger_source` | `String(16)` | `event` / `cron` / `manual_test` |
| `asset_id` / `drawer_id` | `UUID nullable` | 触发资产与抽屉 |
| `status` | `String(24)` | `silent` / `alerted` / `budget_capped` / `acl_denied` / `skipped_privacy` / `error` |
| `severity` | `String(16)` | `none` / `info` / `warning` / `high` |
| `finding_summary` | `Text` | 中文结论（最多 500 字，绝不存完整原文） |
| `estimated_tokens` | `Integer` | 估算消耗 Token |
| `created_at` | `DateTime(tz)` | 触发时间（按上海时区自然日统计每日预算） |

### 4.3 执行引擎细节（`backend/app/services/insight_service.py`）
1. **廉价前置漏斗（省 Token + 绝对安全）**：
   - 规则必须 `is_enabled=True` 且 `mount.status=='active'` 且未软删；
   - **ACL 重校验**：检查 `owner_user` 当前对该 `drawer_id`（以及 `asset_id`）是否仍有 `view_meta`/`preview` 权；无权直接记 `insight_runs.status='acl_denied'` 停止；
   - **隐私开关尊重**：若 `drawer.ai_privacy_mode == 'disabled'`，严禁外发云端 LLM，仅跑规则关键词匹配（若命中直接出规则提醒，或记 `skipped_privacy`）；
   - **目标群隐私红线**：若 `drawer.drawer_type == 'personal'`，**严禁**推送到任何飞书群，哪怕用户误配了 `target_group_binding_id` 也在运行层硬拦截；
   - **每日预算熔断**：统计上海时区当日 `COUNT(insight_runs)`：单规则超 `rule.daily_max_runs` 或租户超 `tenant.settings_json.get('daily_insight_cap', 200)` → 记 `status='budget_capped'`，当日每规则仅提醒主人 1 次「今日洞察预算已满，已自动暂停防爆量」。
   - **关键词预筛**：若 `keywords_json` 非空且资产标题/摘要/OCR 未命中任何词 → 记 `silent`（0 Token）。
   - **冷却去重**：Redis Key `insight:cd:{tenant_id}:{rule_id}:{asset_id}` TTL `cooldown_minutes * 60`，冷却期内不重复烧模型。
2. **结构化 LLM 核查（附确定性兜底）**：
   - 把 `<rule_instruction>`、`<asset_excerpt>`（截断 ≤2500 字，防注入隔离）交给该助手绑定的模型（复用 `agent_chat_service` / `review_assessment_service` 的模型调用封装）；
   - 要求返回严格 JSON：`{"has_finding": bool, "severity": "none|info|warning|high", "summary": "<=120字中文", "evidence": "<=80字", "action_hint": "<=80字"}`；
   - 模型不可用或解析失败时回退为关键词命中规则判定（绝不崩溃也不静默吞掉高危关键词）。
   - **无事不吵**：`has_finding=False` 或 `severity < severity_threshold` 且 `skip_if_empty=True` → 记 `insight_runs.status='silent'`，**不发任何通知**。
   - 命中异常 → 记 `alerted` → 经 `publish_event` + `push_throttle_service`（`severity=='high'` 设 `urgency='high'`）推入站内铃铛 + 用户已授权飞书私聊（或合法白名单群）。
3. **挂接现有流水线（极小侵入）**：
   - `backend/app/services/pipeline_service.py`（发布/冲突/新版本完成处）：通过 Redis 队列 `INSIGHT_QUEUE_KEY`（如 `queue:insight`）异步投递轻量事件 `{tenant_id, event_type, drawer_id, asset_id}`，**绝不阻塞上传主链路**！
   - `backend/app/worker.py`：
     - `blpop` 队列列表加入 `INSIGHT_QUEUE_KEY` 处理即时洞察任务；
     - 每分钟 slot tick 里追加 `await run_due_patrol_rules(db, now=now, redis_client=redis_conn)`（扫描 `trigger_type='cron'`, `is_enabled=True` 且 `cron_due(rule.cron_expr, now)` 的规则；只扫描 `updated_at > last_run_at` 的增量资产，最多 10 份；无变更直接记 `silent`）。
   - 同步确保未通过审核的文件（`pending_stage1`/`rejected`/`retracted`）不会被他人洞察规则偷窥！只有拥有审核权限或文件创建者本人才能看到未发布资产的洞察。

### 4.4 API 接口清单（新建 `backend/app/api/routes/insights.py`）
挂在 `/api/v1/insights`：
- `GET /rules`（支持 `?mount_id=`，仅看本人拥有的规则；`super_admin`/`auditor` 可加 `?scope=tenant` 只看元数据汇总不含私有内容）
- `POST /rules`（`require_web_session`，校验 `mount` 归属、`cron_expr`、`drawer_ids` 必须本人可访问、`personal` 抽屉禁止绑群）
- `PUT /rules/{rule_id}` / `POST /rules/{rule_id}/toggle` / `DELETE /rules/{rule_id}`（严格校验 owner）
- `POST /rules/{rule_id}/run-now`（`require_web_session`，手动试跑一次，仍受预算/ACL 约束，立刻返回 `InsightRun` 供明天测试直观看到效果！）
- `GET /runs`（按 `rule_id` / `mount_id` 分页查最近 100 条运行记录 + 今日预算已用/上限）

### 4.5 前端 UI（卡片式傻瓜表单，不画复杂 Dify 画布）
- 在 `AgentHubPanel.tsx` 或工位「日程与巡检」里复用 **`frontend/src/components/InsightRulesPanel.tsx`**：
  - 顶部预算条：`今日已自动运行 X / Y 次`；
  - 卡片式向导新建/编辑规则：**4 句大白话**：
    1. **什么时候触发**：即时洞察（文件上传/改版/冲突）/ 定时巡检（预设：每天 9 点、工作日早 9 点、每周五 17 点、自定义 Cron）
    2. **盯着哪个抽屉**：多选自己有权访问的抽屉（选到个人抽屉时自动隐藏群播报选项并提示）
    3. **让助手查什么**：选关键词（可选）+ 写核查要求 + 提醒阈值（一般/警告/高危）+「无事不吵」开关
    4. **有异常怎么通知我**：站内铃铛（默认开）/ 飞书私聊 / 授权群（非个人抽屉）+ 每日上限
  - 每条规则卡片直接带：**启用开关、`立即试跑` 按钮、最近状态徽标、展开看运行记录**。

### 4.6 模块 D 验收单测
- `backend/tests/test_insight_service.py`：
  - 预算熔断：超过 `daily_max_runs` 或租户上限立即返回 `budget_capped`，不调 LLM；
  - 关键词不命中直接 `silent`（0 LLM 调用）；
  - `skip_if_empty=True` 无发现不触发 `publish_event`；
  - `drawer.ai_privacy_mode='disabled'` 不外发云端 LLM；
  - `personal` 抽屉即使强塞群 ID 也禁止推群；
  - 中途失去抽屉权限后，运行记录为 `acl_denied` 且不泄露内容；
  - `cron_due` 到点执行且只扫 `updated_at > last_run_at` 的增量文件。

---

## 5. 模块 E（`docs/14 #4`）：跨部门受控接力协同（先核查现状，再补齐闭环）

### 5.1 仓库现状核查结论（2026-12-20 实查）

| 能力 | 当前状态 | 证据位置 |
| :--- | :---: | :--- |
| 跨抽屉 PR 式分支投递、防重复、同源升版、保留 `origin_id` | **已完成** | `backend/app/api/routes/assets.py:368-466`（`promote-check` / `promote`） |
| 单文件点对点限时分享与「分享给我」列表 | **已完成** | `backend/app/api/routes/assets.py:303-334`（`POST /shares`, `GET /shared-with-me`） |
| 向上追溯最源头血缘链（隐私抽屉自动脱敏） | **已完成** | `backend/app/api/routes/assets.py:468-498`（`GET /lineage`） |
| 对话中问到无权文件时的友好中文风险提醒 | **已完成** | `backend/app/services/agent_chat_service.py` |
| 审核用飞书交互卡片（通过/驳回/缩略图/要点） | **已完成** | `plugins/hermes-drawer-hub/feishu_service.py:19-79` |
| **跨部门「推荐接力单」（附推荐语 + 风险等级 + 推送给 B 部门同事）** | **未做** | 仓库无 `relay` 模型/路由/UI |
| **飞书「接力交互卡片」+ 按钮：已采纳 / 提修改意见 / 转发本部门** | **未做** | `feishu_service.py` 仅支持审核 `CARD_CMD_MAP` |
| **接收方 `采纳 (adopt)` / `提修改意见 (feedback)` 回传闭环** | **未做** | 无对应 API / 状态机 / 回传通知 |
| **单文件分享撤回接口** | **未做** | `assets.py` 无 `DELETE /assets/{id}/shares/{share_id}` |
| **源文件改版或撤回时联动提醒所有下游分支/接收方** | **未做** | `assets.py:165` 与 `governance_service.py` 未扫下游同 `origin_id` 节点 |
| **向下血缘接力视图（流转去了哪些部门抽屉、谁采纳了）** | **未做** | `GET /lineage` 只有 `ancestry_chain` |

### 5.2 今晚要补齐的最小完整闭环

**表 4：`asset_relays`**（纳入迁移 `0011_enterprise_features.py`，继承 `TenantScopedMixin`）
| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | `UUID PK` | `uuid4` |
| `tenant_id` | `UUID FK tenants` | 租户隔离 |
| `short_code` | `String(12)` | 短码（租户内唯一，供飞书文本回复，如 `r3a9f1`） |
| `source_asset_id` | `UUID FK asset_nodes` | 源资产 |
| `source_version_num` | `Integer` | 发送时版本号 |
| `origin_id` | `UUID FK origin_records` | 不可变最源头血缘 |
| `source_drawer_id` | `UUID FK drawers` | 来源抽屉（向无权接收人展示时脱敏为 `[受隐私保护抽屉]`） |
| `sender_user_id` | `UUID FK users` | 发起人 A |
| `recipient_user_id` | `UUID FK users` | 接收人 B（多选接收人时每人一条记录，状态独立互不干扰！） |
| `target_drawer_id` | `UUID nullable` | 若 B 选择转发至本部门抽屉，记录目标抽屉 |
| `forwarded_asset_id` | `UUID nullable` | 若已转发，记录生成的分支 `AssetNode` ID |
| `relay_mode` | `String(24)` | `temp_share`（临时分享）/ `public_promote`（投公共池）/ `dept_handoff`（点对点接力） |
| `risk_level` | `String(16)` | `low` / `medium` / `high`（来自个人/部门私有抽屉默认 ≥ `medium`，提示风险） |
| `recommendation_note` | `Text` | A 附上的推荐语（≤500 字） |
| `status` | `String(24)` | `sent` / `adopted` / `changes_requested` / `forwarded` / `retracted` |
| `feedback_note` | `Text` | B 的修改意见或采纳备注（≤500 字） |
| `share_id` | `UUID nullable` | 关联自动生成的 `AssetShare.id`（撤回时同步撤销临时分享！） |
| `created_at` / `responded_at` / `retracted_at` | `DateTime(tz)` | 时间戳 |

### 5.3 后端改动清单
1. **新建 `backend/app/services/relay_service.py`** + **`backend/app/api/routes/relays.py`**（挂 `/api/v1/relays`）：
   - `POST /relays`（`require_web_session`）：校验 A 对源资产有 `download` 或 `invite_member`/创建者权限；校验 `source_drawer_type` 计算 `risk_level`（个人私有强提醒并要求确认）；按 `recipient_user_ids`（≤20 人）为每人创建 `AssetRelay` +（`temp_share`/`dept_handoff` 时）限时 `AssetShare`（默认 7 天可配、可随时撤回）；写 `audit_logs` `relay.sent`；调用 `push_throttle_service` 推送 **飞书接力卡片 + 站内铃铛**（带来源血缘摘要、推荐语、风险等级、短时签章预览链 `/signed-preview`）。
   - `GET /relays/inbox` & `GET /relays/sent`（接收箱 / 已发接力列表；无权看来源抽屉名时自动脱敏）。
   - `POST /relays/{relay_id}/adopt`（仅接收人 B，加 `with_for_update()` 行锁，校验非 `retracted`）：置 `adopted` + 回传站内/飞书提醒给 A + 写 `audit_logs` `relay.adopted`。
   - `POST /relays/{relay_id}/feedback`（仅接收人 B，行锁）：置 `changes_requested` + 存 `feedback_note` + 回传给 A + 写 `audit_logs` `relay.feedback`。
   - `POST /relays/{relay_id}/forward`（仅接收人 B，行锁）：复用 `assets.py` 的 `promote` 逻辑把文件投递进 B 有上传权的目标抽屉（保留 `origin_id` 和 `parent_asset_id`），置 `forwarded` + 记录 `forwarded_asset_id` + 通知 A + 写 `audit_logs` `relay.forwarded`。
   - `POST /relays/{relay_id}/retract`（发起人 A 或 `relay.manage_org` 管理员，行锁）：置 `retracted` + 同步删除/过期对应 `AssetShare` + 若有下游已转发资产则通知 B「源头已撤回，请核查本部门副本」+ 写 `audit_logs` `relay.retracted`。
2. **补充 `DELETE /api/v1/assets/{asset_id}/shares/{share_id}`**（在 `backend/app/api/routes/assets.py`）：允许 `shared_by`、文件创建者、`invite_member` 角色或 `super_admin` 撤回单文件分享，写 `audit_logs` `asset.share_revoked`。
3. **改版/撤回联动下游提醒**：
   - 在 `assets.py` 上传新版（`asset.new_version`）和 `governance_service.py` 撤回（`retract`）及 `assets.py` 删除草稿时，调用 `relay_service.notify_downstream_change(db, source_node, change_kind, actor)`：查所有同 `origin_id` 且非自身的 `AssetNode`（通知各抽屉主/相关成员）以及未撤回的 `AssetRelay`（通知接收人 B）；**严守 ACL：只通知“源头已更新至 vN / 已撤回”，绝不泄露对方无权抽屉名或私有正文**。
4. **增强 `GET /api/v1/assets/{asset_id}/lineage`**：
   - 保留现有全部 `ancestry_chain` 字段不变；
   - 新增 `downstream_nodes`（同 `origin_id` 的其他分支节点，无权限查看的抽屉/标题严格脱敏为 `[受隐私保护抽屉]` / `[受隐私保护文件]`）和 `relays`（当前用户作为发送人、接收人或 `relay.manage_org` 可见的接力状态条目）。
5. **飞书接力交互卡片**：
   - 在 `plugins/hermes-drawer-hub/feishu_service.py` 新增 `build_relay_card(card: dict)`（与 `build_approval_card` 风格一致，独立 `card_type='relay'`）；
   - 按钮：`已采纳`（`relay_adopt`）/ `提修改意见`（`relay_feedback` 引导回复文本 `意见 <short_code> 内容`）/ `看预览短链`（`relay_preview`）/ `提示：网页可转发本部门抽屉`；
   - 在 `CARD_CMD_MAP` 与 `backend/app/services/approval_reply_service.py`（或新增轻量 `relay_reply_service.py` 并在飞书消息入站分流里按 `r[0-9a-f]{5}` 前缀或按钮 `relay_*` 处理）打通：点飞书卡片直接调用 `relay_service` 完成采纳/回传并回复确认语！**群聊仍严禁触发私有接力确认**。

### 5.4 前端 UI 改动
1. **`frontend/src/components/DrawerWorkspace.tsx`**：
   - 在现有 `投递到大抽屉` 旁增设 **`接力推荐`** 按钮（弹出接力模态框：选接收人多选 + 方式「临时分享 7 天 / 点对点接力」+ 推荐语 + 来源风险提示确认）；
   - 升级 **血缘溯源弹窗**：新增「向下流转与接力状态」区块（展示目标抽屉/接收人、`已发送/已采纳/待修改/已转发/已撤回` 状态徽标）。
2. **`frontend/src/components/ApprovalsAndAuditPanel.tsx`**（`待办` 页）：
   - 增加 **`跨部门接力收件箱 & 我发出的接力`** 折叠/标签卡：支持 `已采纳`、`提修改意见`（输入备注）、`转发到本部门抽屉`、`撤回`。

### 5.5 模块 E 验收单测
- `backend/tests/test_relay_flow.py`：
  - 发起接力创建 `AssetRelay` + 限时 `AssetShare`，个人抽屉发起时风险等级 ≥ `medium`；
  - 采纳 / 反馈 / 转发 / 撤回均校验操作人身份（非接收人不能采纳，非发送人不能撤回）且带 `with_for_update()`；
  - 撤回同步清理关联 `AssetShare`（立即失效！）；
  - `DELETE /assets/{id}/shares/{share_id}` 立即吊销分享；
  - 源资产上传新版/撤回时触发下游通知（且脱敏无权抽屉名）；
  - `GET /lineage` 下游节点对无权限抽屉严格脱敏；
  - 飞书接力卡片单测加到 `plugins/hermes-drawer-hub/test_feishu_service.py`（验证按钮 payload 和文本转义防注入）。

---

## 6. 模块 F（`docs/14 #5`）：白盒助手工位（透明成长档案，全量实现）

### 6.1 产品定位
点开任何一个助手的 **「查看工位」**，不是翻枯燥开发日志，而是像看一位**真实员工的工位档案**：一眼看懂它“是谁、会什么、每天在干嘛、记住了什么、替我干了哪些活”，并且随时可以停用、忘记记忆、调规则、去克隆。

### 6.2 后端聚合接口（新建 `backend/app/api/routes/workstation.py` 或并入 `agents_hub.py`）
挂在 `GET /api/v1/agents-hub/{mount_id}/workstation`（严格校验：必须本人拥有、被分配使用，或拥有 `admin.audit.view` 且仅看元数据；跨租户 404）：
返回 5 大固定板块结构（**严禁返回任何 API Key / Token 原文 / 飞书 Secret**）：
1. `identity`（身份与范围）：
   - `mount_id`, `name`, `mount_scope`, `runtime_type`, `status`, `last_heartbeat_at`, `feishu_status`（仅状态/遮蔽 `app_id` 后 4 位）, `role_preset`, `avatar`, `role_md_summary`（`persona.system_prompt` 前 400 字）, `model_label`, `model_source`, `isolation_level`（当前诚实返回 `'logical_mount_dir'` 或 `'shared_hub'`，不假称已开启容器沙盒！）, `authorized_drawers`（仅返回调用者自己也有权看到的抽屉名与角色）。
2. `skills`（技能栏）：
   - 聚合 `persona.bound_skill_ids_json` + 若由技能库克隆则标注来源（可在 `persona` 或 `steward_mount` 元数据/`audit_logs` 中回溯 `skill.package_clone`）；
   - 每项含 `id`, `title`, `source`（`builtin` / `cloned` / `custom`）, `adapter_status`（`'external_harness_pending'` 诚实提示外部 Hermes 技能穿透在 P1）；
   - 支持 `PUT /api/v1/agents-hub/{mount_id}/workstation/skills` 增删/开关技能 ID（写 `audit_logs`）。
3. `schedules`（日程与巡检）：
   - 直接聚合该 `mount_id` 关联的 `insight_rules`（含今日已跑/上限、下次定时估算、最近状态与结论摘要）+ 绑定的 `channel_bindings.cron_digest_expr`（只读展示，附跳转「通道与日志」入口）。
4. `memories`（记忆本 — **严格仅 `owner_user_id == caller.id` 可见，其他人包括 `super_admin` 无穿透票据也只返回 `restricted: true, items: []`**）：
   - 存储位置（零新表）：复用 `StewardMount.model_override_json` 以外——**别污染 `model_override_json`！** 在 `0011` 迁移里给 `steward_mounts` 加一个干净的 `workstation_notes_json JSONB NOT NULL DEFAULT '[]'`（存 `[{"id": "...", "text": "...", "source": "user|assistant", "created_at": "..."}]`），并附字段 `external_memory_status: "not_connected"`（诚实写明「尚未接入外部 Hermes 的 USER.md / MEMORY.md，待 P1 适配器穿透」）；
   - 支持 `POST /api/v1/agents-hub/{mount_id}/workstation/memories` 新增记忆与 `DELETE .../memories/{note_id}` **一键忘记**（写 `audit_logs` `workstation.memory_forget`）。
5. `duty_logs`（值班日志 — 白盒审计）：
   - 查询 `audit_logs` 中 `(agent_token_id == mount.service_agent_token_id OR (target_type='steward_mount' AND target_id == mount.id))`（非本人仅看脱敏后且无私有抽屉标题的记录），最近 50 条；
   - 映射为中文操作名（如「检索知识库」「发起对话」「拦截越权请求」「触发洞察巡检」「忘记一条记忆」），按结果高亮 `success` / `denied_*`；
   - 附今日 `insight_runs` 次数与估算 Token 汇总卡片。

### 6.3 前端 UI（`frontend/src/components/AgentWorkstationPanel.tsx`）
- 在 `AgentHubPanel.tsx` 每张助手卡片上加醒目按钮 **`查看工位`**（点击打开宽屏抽屉或切换全宽工位页，Apple/Muse 风格克制清爽排版，不堆冗余工程术语）；
- 顶部工牌头：头像、助手名、在线点、隔离档位、`蒸馏为模板` 快捷按钮、`返回助手列表`；
- 5 个固定标签页：`身份与范围` / `技能栏` / `日程与巡检` / `记忆本` / `值班日志`（标签直接复用 #3 `InsightRulesPanel` 嵌入「日程与巡检」）；
- **诚实展示未接入项**：凡外部 Hermes 尚未穿透的项（`SKILL.md` 文件正文、`USER.md`/`MEMORY.md`、外部原生 cron），一律用浅灰胶囊标「待 P1 适配器接入」，绝不造假数据。

### 6.4 模块 F 验收单测
- `backend/tests/test_workstation.py`：
  - 记忆本权限铁律：非 `owner`（含 `super_admin`）访问他人助手工位时 `memories` 返回 `restricted=True, items=[]`，调新增/忘记报 403；
  - 响应 JSON 全文不含 `api_key` / `token` / `app_secret` / `password_hash`；
  - 无权抽屉不出现在 `authorized_drawers` 和 `duty_logs` 详情里；
  - `DELETE .../memories/{note_id}` 精准删除并写审计；
  - 前端 `Workstation.test.mjs` 验证 5 板块渲染与受限态展示。

---

## 7. 数据库迁移合并方案（`0011_enterprise_features.py`）

为了减少迁移碎片，**仅新建 1 个 Alembic 迁移文件**：`backend/alembic/versions/0011_enterprise_features.py`（`down_revision = '0010_push_throttle_and_preferences'`）：
1. 建表 `skill_packages`（含 `tenant_id` 索引、`(tenant_id, slug)` 唯一约束、`status` CheckConstraint）；
2. 建表 `insight_rules` 与 `insight_runs`（含 `(rule_id, created_at)` 索引、`trigger_type`/`status`/`severity` CheckConstraint）；
3. 建表 `asset_relays`（含 `(tenant_id, short_code)` 唯一约束、`(recipient_user_id, status)` 与 `(origin_id)` 索引、`status` CheckConstraint）；
4. `steward_mounts` 新增列 `workstation_notes_json JSONB NOT NULL DEFAULT '[]'::jsonb`；
5. 在 `backend/app/models/__init__.py` 登记新增 ORM 模型（可新建 `backend/app/models/enterprise.py` 收口 `SkillPackage`、`InsightRule`、`InsightRun`、`AssetRelay`），确保 Alembic `autogenerate` 与运行时全部识别；
6. 写好完整 `downgrade()` 回滚逻辑。

> **零迁移部分**：RBAC（`Tenant.settings_json['rbac_templates']`）、`提示词模板`（`Tenant.settings_json['prompt_templates']`）和抽屉审阅提示词（`Drawer.wiki_schema_json['review_prompt']`）**均不需要改表**。

---

## 8. 不可违背的安全红线与验收门禁

1. **DB 层 Fail-Closed ACL**：`skill_packages`、`insight_rules`、`insight_runs`、`asset_relays` 与工位聚合查询全部必须显式带 `tenant_id` + 主体权限条件；严禁内存全库召回后过滤。
2. **隐私铁律**：
   - `group_mode` 与群播报永远排除所有 `personal` 抽屉（含超管），群聊禁审批与私有接力确认；
   - `memories`（记忆本）仅助手主人本人可见；
   - `GET /lineage` 向下血缘与下游变更提醒严禁泄露无权抽屉名与正文。
3. **克隆与蒸馏零继承**：蒸馏永远剥离私密文件/记忆/密钥，命中密钥阻断提交；克隆后新助手权限/飞书凭证/委托开关从零开始，巡检模板默认停用。
4. **成本与防爆熔断**：`insight_rules` 必须走关键词预筛 + 冷却去重 + 单规则/租户每日预算上限，并统一经 `push_throttle_service.py` 节流。
5. **Web 显式确认与 Append-Only**：RBAC、提示词、模型密钥、蒸馏提交、技能审核、接力发起均要求 `require_web_session`；所有写操作与越权拦截均写 `audit_logs`。

### 今晚自动执行顺序（推荐 `/goal` 严格按此顺序）
1. **阶段 1 — 模块 A（RBAC）**：写 `admin_rbac_service.py` → 改 `deps.py`/`auth.py`/`models_admin.py`/`org.py`/`stewards.py`/`channel_runtime.py`/`audit.py` → 拆出 `提示词模板` 独立 tab + `RbacPermissionsCard.tsx` → 跑 `test_admin_rbac.py` + `tsc --noEmit`。
2. **阶段 2 — 模块 B（`docs/18` 评估报告）**：扫描真实代码写出 `docs/18-competitor-gap-assessment.md`（不写代码）。
3. **阶段 3 — 统一迁移 `0011` & ORM**：新建 `backend/app/models/enterprise.py`、登记 `__init__.py`、写 `0011_enterprise_features.py`（核对 `upgrade`/`downgrade` 语法）。
4. **阶段 4 — 模块 C（技能库 + 蒸馏克隆）**：后端服务/路由 + 前端 `SkillLibraryPanel.tsx` + `test_skill_library.py`。
5. **阶段 5 — 模块 D（即时洞察 + 活的定时巡检）**：后端 `insight_service.py`/`insights.py` + 挂接 `pipeline_service.py`/`worker.py` + 前端 `InsightRulesPanel.tsx` + `test_insight_service.py`。
6. **阶段 6 — 模块 E（跨部门接力闭环）**：后端 `relay_service.py`/`relays.py` + `DELETE /shares/{id}` + 下游通知 + `GET /lineage` 增强 + 飞书 `build_relay_card` + 前端接力弹窗/收件箱/向下血缘 + `test_relay_flow.py` + `test_feishu_service.py`。
7. **阶段 7 — 模块 F（白盒助手工位）**：后端 `workstation.py` + 前端 `AgentWorkstationPanel.tsx` + `test_workstation.py`。
8. **阶段 8 — 集成校验、提交、推送并部署测试服**：
   - 本地跑：`py_compile` 全量修改文件、`pytest` 所有新增纯单测（不连生产库）、`cd frontend; npx tsc --noEmit`、前端相关 `node --test`；
   - `git status` 检查确认未提交 `frontend/tsconfig.tsbuildinfo` 或任何密钥文件；
   - 推送 GitHub `origin/v2-release`（经本地代理 `127.0.0.1:7990`）；
   - 打包 bundle 上传 `ubuntu@82.157.113.188:/home/ubuntu/projects/c-p`（用 `$env:USERPROFILE\.ssh\id_ed25519_cp_test`），执行 `alembic upgrade head`（确认从 `0010` 升到 `0011`），`docker compose up -d --build` 重建 `api` / `worker` / `web`（及 `hermes-feishu`），验证 `GET http://82.157.113.188/` = 200、`/api/v1/healthz` ok、容器内 `test_feishu_service.py` 全过、新路由未登录返回 401；
   - 更新本文件末尾或新增简明早间验收清单（列明新增页面入口、提交 SHA、迁移状态、已跑过的自动检查、**以及明天需用户实测的清单**）。

---

## 9. 可直接粘贴到新会话的 `/goal` 启动指令

```text
/goal 请严格阅读并按 docs/17-overnight-goal-rbac-and-enterprise-features.md 执行今晚全部任务。

关键约束：
1. 今晚不要做手工测试，也不要停下来等我测试 docs/15 的 ②–⑥（全部留到明天）；
2. 模块 A（RBAC 完整权限 + 拆出「提示词模板」独立子标签 + 修 tenant_admin 403 / auditor 缺菜单）、模块 C（技能库与一键蒸馏克隆）、模块 D（即时洞察与活的定时巡检）、模块 E（跨部门接力闭环 + 采纳/反馈/撤回/飞书卡片/向下血缘）、模块 F（白盒助手工位）全部开发上线；
3. 模块 B（docs/14 #1 竞品能力补齐）只输出源码级评估报告 docs/18-competitor-gap-assessment.md，不写功能代码；
4. 不要做 #6 AI 预审助手（无人值守自动放行），不要挂 vendor/hermes-agent 子模块；
5. 统一只新增一个迁移 0011_enterprise_features.py，严格遵守文内所有安全红线（DB 层 ACL、红线权限锁死、密钥阻断蒸馏、克隆零继承、记忆本仅主人可见、群聊排除个人抽屉且禁审批、每日预算熔断）；
6. 每完成一个模块就跑对应单测与类型检查，修完报错再继续；全部完成后推送 origin/v2-release 并部署到 82.157.113.188，执行 Alembic 升级到 0011 并冒烟校验健康状态；
7. 严禁输出任何 .env 密码/密钥/Token，严禁动 TDengine 或在生产库跑 pytest；完成后给我一份简洁的早间验收清单（提交 SHA、新增入口、已验证单测、明天待测项及任何未完成风险）。
```

---

## 10. 早间验收清单（2026-12-20 自动生成）

### 提交与部署
- 功能提交：`e790301` `feat(enterprise): RBAC center, skill library, insight patrol, cross-dept relay and white-box workstation`（已推送 `origin/v2-release`；本文档清单补充另起一个纯文档提交）。
- 测试服：`82.157.113.188:/home/ubuntu/projects/c-p` 已快进到 `e790301`；`api / worker / web / hermes-feishu` 已重建启动。
- 数据库迁移：仅新增 `backend/alembic/versions/0011_enterprise_features.py`；api 容器内 `alembic upgrade head` 成功，`alembic current` = `0011_enterprise_features (head)`。
- 冒烟结果：`GET /` = 200；`GET /api/v1/healthz` = `{"status":"ok","version":"0.2.0"}`；`/api/v1/insights/rules`、`/api/v1/insights/runs`、`/api/v1/relays/inbox`、`/api/v1/relays/sent`、`/api/v1/skill-library/packages`、`/api/v1/agents-hub/{id}/workstation` 未登录均 401；api / worker / hermes-feishu 启动日志无 error/traceback；hermes-feishu 容器内 `test_feishu_service.py` 16/16 OK。

### 新增页面入口
1. **管理后台**：拆出独立「提示词模板」子标签；新增「角色与菜单权限」RBAC 配置卡（仅 `admin.rbac.manage` 可操作）；`tenant_admin` 不再被错误 403，`auditor` 可见审计与血缘菜单。
2. **待办**：新增「技能库待审核投稿」（`skill.library.review` 可见，通过/驳回）、「跨部门接力收件箱」（采纳/提修改意见/转发到目标抽屉）、「我发出的接力」（撤回）。
3. **我的助手**：新增「技能与模板库」与「白盒工位」两个标签；选中助手区域提供「查看工位」「蒸馏为模板」快捷入口。
4. **白盒工位**：身份与范围 / 技能栏 / 日程与巡检（内嵌 4 步洞察规则向导、今日预算条、立即试跑、运行记录）/ 记忆本（仅主人可见可增删，非主人受限态）/ 值班日志。
5. **抽屉工作台**：文件行新增「接力推荐」按钮（个人抽屉高风险确认）；血缘溯源弹窗新增「向下流转与接力状态」与「接力推荐记录」。

### 已执行自动检查（本地隔离环境）
- `frontend`: `npx tsc --noEmit` 通过（exit 0）；`node --test src/components/__tests__/*.test.mjs` **66 passed / 0 failed**（含新增 `RbacMenu.test.mjs`、`EnterpriseFrontend.test.mjs`；同步修正了随模块 A/历史交互演进过期的 3 处源码断言）。
- `backend`: 全部新增/修改文件 `py_compile` 通过；`SKIP_STARTUP_BOOTSTRAP=1 python -c "import app.main"` 成功（29 条路由）；不依赖 PostgreSQL 的纯单测 **7 passed**（技能库脱敏/阻断/巡检 Cron 降级、洞察 JSON/提示隔离/上海日界、接力指令解析/风险分级）。
- `plugins/hermes-drawer-hub`: 容器内 `python -m unittest test_feishu_service -v` **16/16 OK**（含新增 `test_build_relay_card_and_push`：短码校验、转义防注入、三按钮 payload、`/internal/push` 带 `relay_card` 走交互卡片）。

### 明天待用户/隔离库实测
1. **docs/15 测试 ②–⑥（原样顺延）**：节流合并、静默/静音、群主动播报隐私锁、踢人 ACL 二次校验、跨部门友好风险提示。
2. **需要真实 PostgreSQL 的集成单测**（今晚未在本地/生产库执行，须在隔离测试库运行）：`test_admin_rbac.py`、`test_skill_library.py`、`test_insight_service.py`（3 项集成）、`test_relay_flow.py`（2 项集成）、`test_workstation.py`。
3. **新功能手工验收**：RBAC 三角色菜单与 403 修复；技能库蒸馏脱敏/阻断/审核/克隆零继承；洞察规则事件+定时实测、每日预算熔断、隐私抽屉跳过；跨部门接力全链路（发起→飞书卡片/私聊回复采纳/意见/预览→网页转发→撤回限时分享失效→源改版/撤回下游脱敏通知→向下血缘）；助手工位记忆本仅主人可见及响应无密钥；飞书卡片按钮真实回调需在飞书开放平台后台确认回调地址与权限。

### 已知未完成 / 风险
- 本地无 Docker/PostgreSQL，所有数据库集成单测仅完成编写与静态编译，未在今晚实际跑通；部署后只做了健康与未登录 401 冒烟，未在生产库跑 pytest（遵守红线）。
- 外部 Hermes 技能与记忆目录接入仍按计划留待 P1 `HarnessAdapter`，工位已诚实标注「待 P1 适配器接入」。
- 单文件分享撤回已提供后端 `DELETE /assets/{id}/shares/{share_id}` 与前端 API 方法；现有工作台无独立「分享列表」UI，暂未新增可视化的撤销按钮，明天可按需补入口。
- 飞书群聊/私聊中接力卡片按钮的真实外网回调（`relay_adopt/relay_feedback/relay_preview`）仅完成离线单测，需明天在真实飞书后台点按验证。

