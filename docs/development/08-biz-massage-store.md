# 开发 08 · 按摩门店业务详规（第一个业务服务样板）

> 状态：现行业务规则；**目录与契约是 P2 迁移前的同进程插件实现基线**（`biz/massage_store/`、`biz_host`、旧 `module.yaml`）——目标态独立服务契约见 [开发 07 · 业务服务契约](./07-business-service-contract.md)，目录与命名见 [开发 01](./01-directory-and-naming.md)。
> 安全红线见 [第 04 章](../whitepaper/04-security-and-privacy.md) 与 [`AGENTS.md`](../../AGENTS.md) §3。
> **本模块的一切代码、数据表、迁移、页面、提示词与文案只允许存在于 `biz/massage_store/`（目标 `business-services/massage_store/`）目录内。**

---

## 1. 业务定位与边界

- **业务场景**：连锁按摩门店运营——店内同时配备**按摩机器人**（顾客扫码体验）与**按摩技师**。
- **本模块负责（员工与总部运营侧）**：门店档案、设备台账、故障报修与 AI 排查辅助、日常巡检打卡、技师档案、总部经营看板，以及「按摩门店企业 Agent」。
- **明确不做**：顾客端扫码下单、在线支付、会员卡务、机器人硬件实时控制（由外部顾客/IoT 系统负责；二期可按需只读接入故障/反馈事件）。

---

## 2. 目录结构与 `module.yaml` 契约

```text
biz/massage_store/
├── module.yaml                 # 模块清单（供底座与前端注册表脚本读取）
├── README.md                   # 给 AI 看的模块说明：对外接口、表、底座依赖
├── backend/
│   ├── __init__.py             # 导出 MODULE: BizModule
│   ├── models.py               # 5 张 biz_massage_* 表（独立 MetaData，均含 tenant_id）
│   ├── schemas.py              # Pydantic 请求/响应模型
│   ├── service.py              # 业务逻辑、门店 SQL ACL 过滤、工单状态机、AI 排查
│   ├── router.py               # FastAPI 路由（由宿主挂在 /api/v1/biz/massage_store/）
│   ├── templates.py            # 巡检清单模板常量（MVP）
│   ├── migrations/             # 独立 Alembic 迁移（版本表 alembic_version_biz_massage_store）
│   └── tests/                  # 模块集成测试（ACL、状态机、MCP 委托拦截、审计、开关隔离）
├── frontend/
│   ├── index.ts                # 导出页面映射 { devices, tickets, inspections, therapists, dashboard }
│   ├── api.ts                  # 调用 /api/v1/biz/massage_store/*
│   ├── DevicesPage.tsx         # 设备台账 + 二维码弹层
│   ├── TicketsPage.tsx         # 报修工单 + AI 排查建议 + 维修流转
│   ├── InspectionsPage.tsx     # 门店巡检打卡（移动端优先）
│   ├── TherapistsPage.tsx      # 技师档案
│   └── DashboardPage.tsx       # 经营看板
└── agent/
    ├── prompt.md               # 按摩门店企业 Agent 人设与操作守则
    ├── tools.py                # 4 个 MCP 工具定义与处理函数
    └── skills/                 # 可选：门店高频排查与巡检技能说明
```

`module.yaml` 示例：

```yaml
id: massage_store
name: 门店运营
version: 0.1.0
table_prefix: biz_massage_
menu:
  - key: devices
    label: 设备台账
    icon: cpu
    permission: biz.massage_store.staff
  - key: tickets
    label: 报修工单
    icon: wrench
    permission: biz.massage_store.staff
  - key: inspections
    label: 门店巡检
    icon: clipboard
    permission: biz.massage_store.staff
  - key: therapists
    label: 技师管理
    icon: users
    permission: biz.massage_store.store_manage
  - key: dashboard
    label: 经营看板
    icon: chart
    permission: biz.massage_store.store_manage
permissions:
  - key: biz.massage_store.admin
    label: 门店运营总管
    desc: 查看全部门店、新建门店、管理设备档案与全局经营看板
    default_roles: [tenant_admin]
  - key: biz.massage_store.store_manage
    label: 店长管理
    desc: 管理本店设备、技师、审核巡检并查看本店看板
    default_roles: []
  - key: biz.massage_store.staff
    label: 门店员工
    desc: 查看本店设备、提交报修与日常巡检
    default_roles: []
  - key: biz.massage_store.repair
    label: 设备维修
    desc: 接单、排查并完成维修工单
    default_roles: []
delegation_scopes:
  - scope_key: biz:massage_store:read
    label: 查询门店设备台账、工单与巡检汇总
    risk: low
    default_enabled: false
  - scope_key: biz:massage_store:write
    label: 代建报修工单与记录排查进展
    risk: medium
    default_enabled: false
```

---

## 3. 角色与数据可见范围（SQL 层 Fail-Closed）

| 角色 | RBAC 权限键 | 可见门店范围（SQL 查询强制过滤） |
| --- | --- | --- |
| 超级管理员 / 总部运营 | `super_admin` 或 `biz.massage_store.admin` | 当前租户全部门店 |
| 店长 | `biz.massage_store.store_manage` | 仅限 `store.drawer_id ∈ 用户可访问抽屉集合` 的门店 |
| 店员 / 技师 | `biz.massage_store.staff` | 仅限 `store.drawer_id ∈ 用户可访问抽屉集合` 的门店 |
| 维修人员 | `biz.massage_store.repair` | `store.drawer_id ∈ 可访问抽屉集合` 的门店，或 `assignee_user_id == 当前用户` 的工单 |

> [!IMPORTANT]
> **门店与底座抽屉 1:1 绑定**：新建门店时关联（或自动创建）一个底座部门/协同抽屉 `store.drawer_id`。该门店的设备说明书、巡检照片、报修照片全部作为 `AssetNode` 存进门店抽屉；员工入店/调店/离职只需在底座调整抽屉成员，**设备、工单、巡检数据的访问权限毫秒级同步生效或失效**。

---

## 4. 第一期功能（MVP）

| 功能 | 详细范围 |
| --- | --- |
| **门店档案** | 门店名称、地址、店长、关联抽屉 `drawer_id`、状态（营业/停业）。 |
| **设备台账** | 每台机器人：唯一编号 `code`（租户内唯一）、型号、序列号、所属门店、状态（`normal` / `fault` / `repairing` / `disabled`）、投放日期、备注；自动生成内部扫码链接（员工扫码查看该机档案、历史工单、一键报修）。 |
| **报修工单 + AI 排查** | ① 提交故障描述 + 可选现场照片（先上传至门店抽屉拿 `asset_id`）；<br>② 系统自动调用底座 `federated_hybrid_search`（严格限定在用户有权限的抽屉范围内检索设备手册/故障库），有默认文本模型时生成结构化排查建议写入 `ai_suggestion`，无模型时优雅降级返回命中手册摘录，绝不报错阻断建单；<br>③ 状态流转：`open`（待接单）→ `assigned`（维修中）→ `resolved`（已修复待店长确认）→ `closed`（已关闭）；<br>④ **设备状态联动**：建单（`open`）自动置设备为 `fault`；指派接单（`assigned`）置为 `repairing`；工单 `resolved`/`closed` 时若该设备无其他未完成工单且非 `disabled`，自动恢复 `normal`。 |
| **门店巡检** | 4 类内置检查模板（`open` 开店 / `close` 闭店 / `hygiene` 卫生 / `device` 设备安全，MVP 放 `templates.py` 常量），每项记录通过/异常 + 备注 + 可选现场照片 `asset_id`；全部通过则 `passed=true`，任一异常则 `passed=false` 并通知店长。 |
| **技师档案** | 姓名、所属门店、可选关联系统账号 `user_id`、资质证书列表 `certificates_json`（名称/编号/到期日）、入职日期、在职状态。 |
| **经营看板** | 按用户可见门店聚合：设备总数与故障率、高频故障机型 TOP5、近 7/30 天巡检合格率与漏检提醒、当前未关闭工单数与平均修复时长。 |

**第二期规划（不在本次 W4 实施）**：技师培训自动出题考核、顾客扫码体验反馈只读接入、机器人 IoT 异常告警只读接入、自定义可视化巡检模板编辑器。

---

## 5. 数据表设计（前缀 `biz_massage_`，独立迁移表 `alembic_version_biz_massage_store`）

所有表必须包含 `id (UUID PK)`、`tenant_id (UUID, NOT NULL, INDEX)`、`created_at`、`updated_at`（遵循 `TenantScopedMixin` 规范）：

| 表名 | 关键字段与约束 |
| --- | --- |
| `biz_massage_store` | `name`, `address`, `manager_user_id (UUID NULL)`, `drawer_id (UUID NOT NULL, UNIQUE per tenant)`, `status ('active'\|'inactive')` |
| `biz_massage_device` | `store_id (FK biz_massage_store)`, `code (VARCHAR, UNIQUE(tenant_id, code))`, `model`, `serial_no`, `status ('normal'\|'fault'\|'repairing'\|'disabled')`, `installed_at (DATE NULL)`, `note` |
| `biz_massage_repair_ticket` | `device_id (FK biz_massage_device)`, `store_id (FK biz_massage_store)`, `reporter_user_id (UUID NOT NULL)`, `assignee_user_id (UUID NULL)`, `title`, `description`, `photo_asset_ids (JSONB default [])`, `ai_suggestion (TEXT NULL)`, `status ('open'\|'assigned'\|'resolved'\|'closed')`, `resolution (TEXT NULL)`, `closed_at (TIMESTAMPTZ NULL)` |
| `biz_massage_inspection` | `store_id (FK biz_massage_store)`, `inspector_user_id (UUID NOT NULL)`, `kind ('open'\|'close'\|'hygiene'\|'device')`, `items_json (JSONB NOT NULL)`, `photo_asset_ids (JSONB default [])`, `passed (BOOLEAN NOT NULL)` |
| `biz_massage_therapist` | `store_id (FK biz_massage_store)`, `name`, `user_id (UUID NULL)`, `certificates_json (JSONB default [])`, `hired_at (DATE NULL)`, `active (BOOLEAN default true)` |

- **跨表外键约定**：业务表之间可使用外键（如 `device.store_id -> biz_massage_store.id`）；引用底座实体（`tenant_id`、`drawer_id`、`*_user_id`、`asset_id`）存 UUID 并由服务层校验租户一致性，**不修改底座表**，便于未来独立卸载模块。
- **审计**：所有新增/修改/指派/修复/关闭操作必须调用底座 `record_audit`，`action` 前缀统一为 `biz.massage_store.*`（如 `biz.massage_store.ticket_created`），自动带双署名。

---

## 6. REST 接口（由宿主挂载于 `/api/v1/biz/massage_store/`）

| 方法与路径 | 用途 | 最低 RBAC 权限 |
| --- | --- | --- |
| `GET /stores`, `POST /stores`, `PATCH /stores/{id}` | 门店列表/创建/更新 | 查：`staff`；写：`admin` |
| `GET /devices`, `POST /devices`, `PATCH /devices/{id}` | 设备台账查询/新增/修改 | 查：`staff`；写：`store_manage` |
| `GET /devices/by-code/{code}` | 扫码按编号查设备档案与近 5 条工单 | `staff` |
| `GET /tickets`, `POST /tickets` | 报修工单列表 / 提交报修（含 AI 排查） | `staff` |
| `POST /tickets/{id}/assign` | 指派维修人员（`open -> assigned`） | `store_manage` 或 `repair` |
| `POST /tickets/{id}/resolve` | 填写维修结果（`assigned -> resolved`） | `repair` 或 `store_manage` |
| `POST /tickets/{id}/close` | 店长验收关闭（`resolved -> closed`） | `store_manage` |
| `GET /inspections/templates` | 获取 4 类巡检检查清单模板 | `staff` |
| `GET /inspections`, `POST /inspections` | 巡检记录查询与提交 | `staff` |
| `GET /therapists`, `POST /therapists`, `PATCH /therapists/{id}` | 技师档案管理 | `store_manage` |
| `GET /dashboard` | 门店/总部经营看板汇总指标 | `store_manage` |

---

## 7. 按摩门店企业 Agent（`biz/massage_store/agent/`）

- **`prompt.md`**：定义门店运营助手角色——仅依据权限内设备手册、故障库和门店制度给出排查步骤；无法确认时不编造，直接引导提交报修工单；执行写操作前向员工确认设备编号与故障现象。
- **MCP 工具**（通过 `BizModule.mcp_tools` 注册进底座 `/api/v1/mcp`，同时兼容直连 Agent Token 与 Hermes 挂载管家）：

| 工具名 | 所需 Web 委托域 | 用途 |
| --- | --- | --- |
| `massage_device_lookup` | `biz:massage_store:read` | 按设备编号/门店查设备状态、型号与最近维修记录 |
| `massage_ticket_list` | `biz:massage_store:read` | 查询当前权限内待处理/历史报修工单 |
| `massage_ticket_create` | `biz:massage_store:write` | 代员工提交报修工单、自动触发知识库排查并通知维修 |
| `massage_inspection_summary` | `biz:massage_store:read` | 查询今日/近 7 天门店巡检完成与异常摘要 |

- **典型对话闭环**：本模块企业 Agent 通过 `biz_host` 自动接入底座**统一对话页**的「对话对象」下拉（不另建独立聊天页），同时也支持通过飞书/MCP 使用。例如店员问「3 号机腿部不按了」→ 助手调 `massage_device_lookup` + 底座 `kb_federated_search` 查手册给排查步骤 → 店员回复「试了还是不行，帮我报修」→ 助手调 `massage_ticket_create` 建单并推送维修员。

---

## 8. 前端页面（`biz/massage_store/frontend/`）

- 通过底座动态路由 `/biz/massage_store/<page>` 挂载（`devices` / `tickets` / `inspections` / `therapists` / `dashboard`）。
- **移动端优先**：门店店长、技师、维修员主要用手机操作，设备扫码、拍照报修、巡检逐项勾选与看板卡片须在窄屏（375px）单列流畅可用，不出现横向溢出。

---

## 9. 必须覆盖的自动化测试（`biz/massage_store/backend/tests/`）

1. **跨门店与跨租户隔离（Fail-Closed）**：A 门店店员查 B 门店设备/工单/巡检返回空或 403；移出门店抽屉后权限毫秒级失效。
2. **工单状态机与设备状态联动**：`open -> assigned -> resolved -> closed` 全链路验证设备 `normal -> fault -> repairing -> normal`，非法跳步返回 400/409。
3. **AI 报修排查安全边界**：建单触发排查只检索用户有权限的抽屉，无模型配置时优雅降级且不阻断建单。
4. **MCP 委托三重校验**：Agent Token 未在 Web 勾选 `biz:massage_store:write` 时调 `massage_ticket_create` 被拒绝（403 + 记 `denied_delegation` 审计）；勾选后成功建单并落双署名 `audit_logs`。
5. **模块开关隔离**：租户未开通 `massage_store` 或部署级 `ENABLED_BIZ=""` 时，`/api/v1/biz/massage_store/*` 全部返回 404，且 `capabilities.biz_modules` 不含该模块。
