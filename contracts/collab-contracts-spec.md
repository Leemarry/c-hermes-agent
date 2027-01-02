# 01 · 冻结接口契约规格（Step 0 单一标准）

> 所有 5 个 AI 会话（A/B/C/D/E）必须严格按本文件的**表名、字段名、状态枚举、API 路径、SSE 事件名**实现，严禁各自起新名。
> 如发现规格真有漏洞，不要私自改字段——写在自己 `lane-*.md` 的「契约异议」栏，由统筹会话在 03:40 / 06:00 统一裁决。

---

## 1. 协作空间目标与任务图（`kernel/` 存储真相）

### 1.1 状态枚举（全栈统一）
- `Goal.status`: `"draft" | "active" | "completed" | "archived"`
- `CollabTask.status`: `"todo" | "in_progress" | "waiting_approval" | "done" | "blocked"`
- `CollabTask.priority`: `"low" | "medium" | "high" | "urgent"`
- `CollabTask.source_kind`: `"manual" | "ai_breakdown"`
- `CollabTask.executor_kind`: `"cloud_ai" | "ai_assist" | "human"`
- `CollabTask.output_format`: `"txt" | "md" | "html" | "svg" | "png" | "docx" | "xlsx" | "pdf" | "xmind" | "pptx"`

### 1.2 核心表（含 `tenant_id`、`drawer_id`，仅挂 `drawer_type='collab'`）
- `collab_goals`:
  - `id` (UUID PK), `tenant_id` (UUID), `drawer_id` (UUID FK drawers.id), `title` (str 200), `description` (text), `owner_user_id` (UUID FK users.id), `due_at` (timestamptz nullable), `status` (str 32), `origin_id` (UUID nullable), `created_at`, `updated_at`
- `collab_tasks`:
  - `id` (UUID PK), `tenant_id` (UUID), `drawer_id` (UUID FK drawers.id), `goal_id` (UUID FK collab_goals.id), `title` (str 240), `description` (text), `assignee_user_id` (UUID nullable FK users.id), `status` (str 32), `priority` (str 16), `due_at` (timestamptz nullable), `kanban_order` (int default 0), `source_kind` (str 24), `origin_id` (UUID nullable), `parent_asset_id` (UUID nullable), `version` (int default 1), `created_by_user_id` (UUID), `created_by_agent_token_id` (UUID nullable), `created_at`, `updated_at`
- `collab_task_edges`（有向依赖：`from_task_id` 必须先于 `to_task_id` 完成）:
  - `id` (UUID PK), `tenant_id` (UUID), `drawer_id` (UUID), `goal_id` (UUID), `from_task_id` (UUID FK collab_tasks.id CASCADE), `to_task_id` (UUID FK collab_tasks.id CASCADE), `UNIQUE(from_task_id, to_task_id)`, `CHECK(from_task_id <> to_task_id)`
  - **硬校验**：服务端新增边必须做 **DAG 环路检测**（拒绝 A→B→A）且两端任务必须同 `tenant_id`、同 `drawer_id`、同 `goal_id`。
  - **自动解锁规则**：当上游任务置为 `done` 时，在同一事务里检查每个直连下游任务 `to_task_id`；若其全部前置任务均为 `done` 且自身为 `blocked` 或 `todo`，发出 `collab.task.unblocked` 事件到 `event_deliveries`（幂等键：`unblock:{to_task_id}:{from_task_id}`）。

### 1.3 REST 接口（前缀 `/api/v1/drawers/{drawer_id}/collab`）
- `GET /goals` · `POST /goals` · `PATCH /goals/{goal_id}`
- `GET /goals/{goal_id}/graph` → `{ goal, tasks: [], edges: [], proposals_pending: [] }`（同时喂给 **看板 / 连线图 DAG / 列表** 三视图）
- `POST /goals/{goal_id}/tasks` · `PATCH /tasks/{task_id}`（支持 `kanban_order` / `status` / `assignee_user_id` / `due_at` / `expected_version` 乐观锁）· `DELETE /tasks/{task_id}`
- `POST /goals/{goal_id}/edges` · `DELETE /edges/{edge_id}`
- **ACL**：全部接口必须实时校验当前主体对该 `drawer_id` 的访问权（踢人毫秒级失效）且拒绝 `drawer_type='personal'`；写操作记录双署名 `audit_logs`。

---

## 2. 计划变更对比确认卡（PlanChangeProposal）

### 2.1 状态枚举
- `status`: `"pending" | "approved" | "counter_proposed" | "rejected" | "expired"`
- `op`: `"create_task" | "update_task" | "delete_task" | "add_edge" | "remove_edge"`

### 2.2 核心表 `plan_change_proposals`
- `id` (UUID PK), `tenant_id` (UUID), `drawer_id` (UUID), `goal_id` (UUID), `run_id` (str 128 nullable), `idempotency_key` (str 160 UNIQUE), `summary` (text), `changes_json` (JSONB array: `[{ op, task_id?, before?, after? }]`), `status` (str 24), `expires_at` (timestamptz NOT NULL), `counter_note` (text default ''), `created_by_user_id` (UUID), `created_by_agent_token_id` (UUID nullable), `delegation_grant_id` (UUID nullable), `decided_by_user_id` (UUID nullable), `decided_at` (timestamptz nullable), `created_at`

### 2.3 REST 接口（前缀 `/api/v1/drawers/{drawer_id}/collab/proposals`）
- `GET /` · `POST /`（起草变更；`idempotency_key` 重复时幂等返回已有提案）
- `POST /{proposal_id}/decide` body: `{ action: "approve" | "counter_propose" | "reject", counter_note?: string }`
  - **硬校验**：`now() > expires_at` 或 `status != "pending"` 时返回 `409 Conflict`（过期置为 `expired`，原计划纹丝不动）；`approve` 在单事务内按 `changes_json` 应用变更 + 双署名写入 `audit_logs` + 发 `collab.proposal.decided` 事件。

---

## 3. 站内轻群聊（SpaceChat — 严格 6 项边界）

### 3.1 消息类型枚举
- `msg_type`: `"text" | "asset_ref" | "ai_command" | "proposal_card" | "report_card" | "system_event" | "action_gate_card"`

### 3.2 核心表
- `space_chat_rooms`: `id` (UUID PK), `tenant_id`, `drawer_id` (UUID UNIQUE FK drawers.id), `created_at`（严格一协作空间一轻群聊，`drawer_type='personal'` 禁止建房）
- `space_chat_messages`: `id` (UUID PK), `tenant_id`, `room_id` (UUID FK), `drawer_id` (UUID), `sender_type` (`"user" | "agent" | "system"`), `sender_user_id` (UUID nullable), `sender_agent_token_id` (UUID nullable), `msg_type` (str 24), `content_text` (text), `reply_to_message_id` (UUID nullable), `payload_json` (JSONB: 引用文件 `asset_id` / `proposal_id` / `report_asset_id` / `run_id`), `created_at`

### 3.3 REST 接口（前缀 `/api/v1/drawers/{drawer_id}/chat`）
- `GET /messages?cursor=...&limit=50`
- `POST /messages`（支持 `@助手` 标记 `mentions_assistant: true`；发后由 `harness/` 经 SSE/回调写回进度与产物卡片）
- **禁止**添加：音视频通话、朋友圈/动态、表情包、已读动画、独立 IM 好友表。

---

## 4. Harness 运行事件流（AG-UI 风格 SSE）与瀑布流

### 4.1 四分级证据标签（`evidence_tier`）
- `"verified"`（原文/工具直读证据）
- `"derived"`（确定性计算推导）
- `"inferred"`（合理推断）
- `"unknown"`（未查到/缺证据）

### 4.2 SSE 事件信封（每条 `data: <json>\n\n`）
```json
{
  "event_id": "evt_01...",
  "run_id": "run_01...",
  "thread_id": "drawer:<id>:goal:<id>:room:<id>",
  "seq": 1,
  "type": "run_started | step_started | step_completed | tool_call | awaiting_approval | delivery_check | queue_updated | report_ready | run_finished | run_failed",
  "ts": "2027-01-01T01:00:00Z",
  "step_id": "step_breakdown",
  "step_label": "拆解任务依赖",
  "duration_ms": 840,
  "status": "running | done | waiting | failed",
  "evidence_tier": "verified | derived | inferred | unknown",
  "payload": {}
}
```
> `step_started` + `step_completed` + `duration_ms` 直接驱动前端进度卡的**横向时间瀑布条**与折叠工具日志。

### 4.3 `run_inbox`（默认排队「待发送」）
- 状态枚举: `"queued" | "promoted" | "cancelled" | "consumed"`
- 接口（`harness/`）:
  - `GET /api/harness/runs/{run_id}/inbox`
  - `POST /api/harness/runs/{run_id}/inbox` body: `{ content: string, mode?: "queue" }`（默认 `"queue"`）
  - `POST /api/harness/runs/{run_id}/inbox/{item_id}/promote`（追加到本次）
  - `DELETE /api/harness/runs/{run_id}/inbox/{item_id}`（撤回）
- 恢复接口（`harness/`）:
  - `POST /api/harness/runs/{run_id}/resume` body: `{ proposal_id: string, action: "approve" | "counter_propose" | "reject", counter_note?: string }` → 调 `LangGraph` `Command(resume=...)`

---

## 5. 单页 HTML 报告产物契约
- `harness/` 生成**自包含单页 HTML**（不引外网 CDN 脚本），标注来源 `origin_id` / `evidence_tier` 摘要；
- 存回 `kernel/` 时走现有资产上传/版本接口（`AssetVersion`），不新建绕过 ACL 的文件目录；
- 前端**必须**使用 `<iframe sandbox="allow-downloads" srcDoc={...}>`（或受限同源无 `allow-scripts` 预览；如交互图表必需脚本则禁 `allow-same-origin`），严禁 `dangerouslySetInnerHTML` 直接插入宿主页。
