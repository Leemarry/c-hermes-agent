# 29 · 第一轮全量闭环施工计划与执行日志（对照开发 28 第一轮）

> **创建日期**：2027-01-01
> **配套总纲**：[`docs/development/28-ai-agency-progress-and-template-discussion.md`](./28-ai-agency-progress-and-template-discussion.md)（第一轮）｜ [`26-auth-gate-simplification-discussion.md`](./26-auth-gate-simplification-discussion.md)（权限门禁基准）｜ [`25-feature-locks.md`](./25-feature-locks.md)（功能锁台账）
> **状态**：**第一轮已完成（`verify-all.ps1` 13 档全绿 exit `0`，本地 Docker 全栈已运行，待用户多账号实测）**。

---

## 1. 目标与边界一眼看清

### 1.1 第一轮交付目标
把「**一句话立目标 / 套模板 → 拆任务依赖图 → 多 AI 并行干活出轻成品（TXT / MD / HTML / SVG，可选 PNG）→ 存回空间保血缘 → 负责人点通过或打回重做 → 自动解锁并可自动接力下游 AI → 团队进度 / 我的筛选 / 到期提醒 → 干完存为模板 → 外部 MCP 领任务交活 → 外通道签名回调闭环**」整条业务主流程 100% 打通，并通过 13 档真库回归 `scripts/verify-all.ps1`（`exit 0`），再拉起本地 Docker 全栈供用户多浏览器窗口多账号实测。

### 1.2 分轮边界（严禁越界）

```mermaid
flowchart LR
    S0["Step 0 (W0)<br/>清垃圾 + 本地安全 commit"] --> S1["Step 1 (W1 核心)<br/>AI 干活 + 并发池 + 停止重试<br/>+ 自动接力 + 轻成品 + 验收"]
    S1 --> S2["Step 2 (W2/3/5/6 + W4)<br/>联调核销 + 我的筛选<br/>+ worker 到期提醒"]
    S2 --> S3["Step 3 (W7)<br/>流程模板（内置2 / 上限5）"]
    S3 --> S4["Step 4 (W8)<br/>MCP 4 工具 + 2 新权限"]
    S4 --> S5["Step 5 (W10)<br/>外通道签名回调接口"]
    S5 --> S6["Step 6 (终检交付)<br/>补锁 + verify-all exit 0<br/>+ 本地 Docker 拉起实测"]
```

- **本计划执行（第一轮）**：`W0`、`W1`、`W2/W3/W5/W6 联调`、`W4 补漏`、`W7`、`W8`、`W10`、本地 Docker 全栈运行。
- **明确不执行（第二轮）**：`W11`（空间 Fork / 外部 Webhook / 离职交接 / 部门群体管理页）、`W12`（底座 8 个老 AI 服务搬家至 Harness + P4 生态）。
- **明确不执行（第三阶段）**：`W9`（桌面端 + 本机 Harness）。
- **红线不碰**：`docs/whitepaper/**` 不改不提交；不 `git push`；不动云服务器；不提交 `Kango/`、`vendor/rea/`、`傻瓜要看懂/`、`视频剪辑/`、`*.local.md`、`.env`；不打印任何密钥/密码/Token。

---

## 2. 已确认的关键设计规则

1. **W1 权限完全按开发 26 标准**：网页真人单条点「让 AI 来做」/「AI 先帮我准备」直接开跑，**不查后台 `AgentDelegationGrant` 委托表**、不弹多余确认窗；底层硬守「实时空间写权限（SQL ACL）+ 空间隐私出口闸门（`disabled` 硬拦 / `local_only` 仅认本地私有模型）」。整目标「一键启动全部就绪 AI 任务」弹一句极简防误触确认。外部机器人走 W8 MCP 仍 100% 严格走 `AgentDelegationGrant` 三重校验。
2. **W1 并发池与自动接力（方案 A）**：Harness 用 `asyncio.Semaphore(N)` 限制并发（`HARNESS_MAX_CONCURRENT_TASK_RUNS`，默认 `3` 可调），超额先落 `queued` 显示「排队中」，支持单任务「停止」与失败「重试」。每条 AI 干完停在「等确认」，负责人点「通过」解锁下游；目标开启 `auto_relay_enabled` 且 `HARNESS_BASE_URL` 可达时，Kernel 非阻塞通知 Harness 将下游就绪的 `cloud_ai` 任务入池（Harness 离线绝不回滚人工验收）。
3. **轻成品与多窗口体验**：支持 `.txt` / `.md` / `.html` / `.svg`（安全清洗防 XSS）及可选 `.png`；Harness 默认超时放宽至 `180s`；前端在存在活跃 Run 或团队进度页时每 4–5 秒静默刷新（打开编辑弹窗时暂停覆盖）。
4. **本地测试与模型**：自动化测试用确定性 mock 锁死逻辑；本地 Docker 全栈拉起后，用户可在本地 Web「模型管理台」填入自己的 DeepSeek v1 API Key 做多账号真机验收（需要时再找用户提供，密钥不入库、不打印）。

---

## 3. 分步施工清单（Step 0 → Step 6）

### Step 0 · W0 开工清障与本地安全存档
- [x] 检查并清理仓库根与 `kernel/` 下的 pytest `tmp*` 残留临时文件（不动受保护目录与白皮书）。
- [x] 精准 `git add` 已全绿的开发 26、开发 27 与定稿后的 `28` / `29` 文档（严格排除 `docs/whitepaper/**` 与禁提目录）→ 做本地安全 `git commit`（`c9db77e`，不 `git push`）。
- **最小校验**：`git status --short` 核对无误提交、无白皮书变更、无禁提目录纳入暂存。

---

### Step 1 · W1 核心：AI 真正干活 + 并发池 + 停止/重试 + 自动接力 + 轻成品 + 交付物与验收

#### 1.1 Kernel 迁移、模型、契约与接口
- [x] **[NEW]** `kernel/alembic/versions/20270107_collab_task_exec.py`（`revision = '20270107_collab_task_exec'`，25 字符 ≤ 32，`down_revision = '20270106_collab_step_skill'`，含完整 `upgrade`/`downgrade`）：
  - `collab_goals` 新增 `auto_relay_enabled boolean NOT NULL DEFAULT false`；
  - `collab_tasks` 新增：
    - `executor_kind varchar(24) NOT NULL DEFAULT 'human'` + `CHECK (executor_kind IN ('cloud_ai','ai_assist','human'))`
    - `output_format varchar(16) NOT NULL DEFAULT 'html'` + `CHECK (output_format IN ('txt','md','html','svg','png'))`
    - `deliverable_note text NOT NULL DEFAULT ''`
    - `deliverable_asset_id uuid NULL REFERENCES asset_nodes(id) ON DELETE SET NULL` + 索引 `ix_collab_tasks_deliverable_asset_id`
    - `deliverable_link varchar(500) NULL`
    - `review_note text NOT NULL DEFAULT ''`
    - `execution_run_id varchar(64) NULL` + 索引 `ix_collab_tasks_execution_run_id`
    - `progress_note varchar(500) NOT NULL DEFAULT ''`
- [x] **[MODIFY]** `kernel/app/models/collab.py`、`kernel/app/schemas/collab.py`：同步 ORM 列/约束/索引及请求响应模型（新增 `TaskDeliverableSubmitIn`、`TaskReviewIn`、`TaskReviewOut`、`TaskAiRunIn`、`TaskAiRunOut`、`GoalBatchRunIn`、`GoalBatchRunOut`）。
- [x] **[MODIFY]** `kernel/app/services/collab_service.py`、`kernel/app/api/routes/collab.py`：
  - `PATCH /tasks/{task_id}` 支持更新 `executor_kind`、`output_format`、`deliverable_*`、`execution_run_id`、`progress_note`（校验 `deliverable_asset_id` 同租户同抽屉且未删）；
  - `POST /tasks/{task_id}/submit-deliverable`：提交交付物（`ai_assist` 传 `keep_status=true` 保持状态不变，其余置 `waiting_approval`），写审计并通知负责人；
  - `POST /tasks/{task_id}/review`：`approve` 置 `done` + 复用 `unlock_downstream_tasks()` + 若目标 `auto_relay_enabled=True` 非阻塞触发 Harness 入池；`reject` 必填 `note`、退回 `in_progress`、写 `review_note` + 通知；
  - `POST /tasks/{task_id}/ai-run`：Web 会话仅验空间写 ACL + 隐私闸门（免 `AgentDelegationGrant`），外部 Agent Token 验 `collab:write` 委托；调 Harness `POST /api/harness/runs`（`mode='task_execute'`），已有活跃 Run 返回 `409`，成功写 `execution_run_id`；
  - `POST /goals/{goal_id}/ai-run-ready`：筛出前置已满足且就绪的 `cloud_ai` 任务按拓扑序批量入池。
- [x] **[MODIFY]** `contracts/collab-goal-task.schema.json`、`contracts/collab-contracts-spec.md`：同步枚举与字段定义。

#### 1.2 Harness 迁移、并发池、`task_execute` 图与轻成品生成
- [x] **[NEW]** `harness/alembic/versions/0004_harness_task_runs.py`（`revision = '0004_harness_task_runs'`，22 字符 ≤ 32，`down_revision = '0003_harness_run_meta_usage'`）：
  - `harness_runs` 新增 `task_id`、`executor_kind`、`output_format`、`deliverable_asset_id` + 索引 `ix_harness_runs_task_id`；
  - 重建唯一部分索引 `uq_harness_runs_active_thread` 覆盖 `status IN ('queued', 'running', 'awaiting_approval')`。
- [x] **[MODIFY]** `harness/app/{config,models,schemas,run_store,kernel_client}.py`：
  - `config.py` 新增 `max_concurrent_task_runs: int = 3`、`llm_timeout_seconds: float = 180.0`；
  - `schemas.py` `RunCreateRequest.mode` 增加 `'task_execute'`，加 `task_id`、`executor_kind`、`output_format`；
  - `kernel_client.py` 增加 `submit_task_deliverable(...)`、`update_task_progress(...)`。
- [x] **[NEW]** `harness/app/task_artifacts.py`：产出 `.txt` / `.md` / `.html`（复用安全自包含模板）/ `.svg`（严格过滤 `<script>` / `on*` / `javascript:`）/ 可选 `.png`（无生图模型时优雅降级轻量 PNG）。
- [x] **[MODIFY]** `harness/app/{collab_graph,run_manager}.py`、`harness/app/routes/runs.py`：
  - `collab_graph.py` 新增 `task_execute` 五步（`step_task_research` → `step_task_execute` → `step_task_delivery_check` → `step_task_publish` → `step_task_report`），任务级 `thread_id = "{drawer_id}:{goal_id}:task:{task_id}"`，保持 10 个冻结 SSE 事件类型不变；
  - `run_manager.py` 加 `asyncio.Semaphore(max_concurrent_task_runs)` 并发池（`queued` → `running`）与 `cancel_run(...)`；
  - `routes/runs.py` 加 `POST /api/harness/runs/{run_id}/cancel`。

#### 1.3 前端协作任务工作台升级
- [x] **[MODIFY]** `web-console/src/lib/{collab-tasks-api,space-chat-api}.ts`、`web-console/src/components/collab-tasks/collabTasksLogic.ts`：补齐类型与调用函数。
- [x] **[MODIFY]** `TaskDetailModal.tsx`、`TaskCreateModals.tsx`、`GoalOverviewCard.tsx`、`KanbanView.tsx`、`TaskGraphView.tsx`、`TaskListView.tsx`、`CollabTasksWorkspace.tsx`：
  - 目标自动接力开关 + 一键启动按钮（含极简防误触确认）；
  - 任务详情「谁来做」三选一、成品格式选择、按钮按 `executor_kind` 显隐（「让 AI 来做」/「AI 先帮我准备」/ 无按钮）、排队/运行态「停止」与失败「重试」、交付物展示与一键右侧预览、验收「通过 / 打回 + 意见」；
  - 三视图卡片角标（严守 UI v4：无 `text-[10px]`、无 `h-3 w-3`、无竞品词）；
  - 存在活跃 Run 或在团队进度页时每 5 秒静默刷新（编辑弹窗打开时暂停覆盖）。

- **Step 1 最小验证**：
  - `cd kernel; .\.venv\Scripts\python.exe -m pytest tests/test_collab_round1_exec_and_templates.py tests/test_collab_unit.py -q -p no:cacheprovider`
  - `cd harness; .\.venv\Scripts\alembic.exe -c alembic.ini upgrade head; .\.venv\Scripts\python.exe -m pytest tests/test_task_execute_runs.py -q -p no:cacheprovider`
  - `cd web-console; npx tsc --noEmit; node --test src/components/__tests__/Round1CollabExec.test.mjs`

---

### Step 2 · W2 / W3 / W5 / W6 联调收口 + W4 补漏
- [x] **[MODIFY]** `CollabTasksWorkspace.tsx`、`TeamProgressView.tsx`：增加「我的」快捷筛选条（全部 / 我负责的 / 等我确认的 / 快到期或已逾期）+ 逾期警示徽章；团队进度视图接入 W1 实时任务运行态（严禁个人盘泄露）。
- [x] **[NEW]** `kernel/app/services/collab_due_reminder.py` + **[MODIFY]** `kernel/app/worker.py`：在 `_run_scheduled_tick` 中挂入 `run_due_collab_task_reminders(db, now)`，按 `collab_due:{task_id}:{YYYY-MM-DD}:{overdue|soon}` 每日幂等去重推送提醒。
- [x] 联调单任务 `+ Skill` 注入 `task_execute`；检查任务三视图/群聊/预览在 390px 窄屏的响应式溢出并修复。
- **Step 2 最小验证**：Kernel 到期提醒去重测试 + Web 组件筛选测试全绿。

---

### Step 3 · W7 流程模板（底稿 / 起手式）
- [x] **[NEW]** `kernel/alembic/versions/20270108_collab_flow_tpl.py`（`revision = '20270108_collab_flow_tpl'`，24 字符 ≤ 32，`down_revision = '20270107_collab_task_exec'`）：新建 `collab_flow_templates` 表 + 索引 `ix_collab_flow_templates_drawer_id`。
- [x] **[MODIFY]** `kernel/app/models/collab.py`、`schemas/collab.py`、`services/collab_service.py`、`api/routes/collab.py`：
  - 首次拉取自动幂等 seed 2 个通用内置模板（「经营分析报告」「活动执行方案」，零行业词）；
  - `GET/POST/PATCH/DELETE /templates` + `POST /templates/{tpl_id}/apply`（每空间硬上限 **5 个**，超限拒绝并提示，`usage_count` 自增）。
- [x] **[NEW]** `web-console/src/components/collab-tasks/FlowTemplatePanel.tsx` + **[MODIFY]** `CollabTasksWorkspace.tsx`：空态套模板预填草稿、已有目标「存为模板」、模板管理弹层。
- **Step 3 最小验证**：模板内置 seed / 套用 / 存为模板 / 第 6 个被拒的 Kernel 与前端测试全绿。

---

### Step 4 · W8 外部工作台 MCP 连接器
- [x] **[MODIFY]** `kernel/app/services/permission_service.py`：`AGENT_CAPABILITY_SCOPES` 新增 `collab:task:read`、`collab:task:deliver`（默认关闭，支持抽屉白名单）。
- [x] **[MODIFY]** `kernel/app/api/routes/mcp.py`：`MCP_TOOLS` 新增并实现 4 个工具（严守实时 ACL + `AgentDelegationGrant` 空间白名单 + 禁 `personal` + 隐私出口闸门 + 双署名审计）：
  - `collab_list_my_tasks`
  - `collab_get_task`
  - `collab_submit_deliverable`
  - `collab_report_task_progress`
- [x] **[MODIFY]** `integrations/workbuddy-connector/README.md`、`agent-kit/SKILL.md`：补全领任务与交成品指引（豆包不支持 MCP 时诚实说明走 `doubao-sync` 半自动）。
- **Step 4 最小验证**：4 个 MCP 工具的 ACL / 未勾选 403 / 白名单 / 隐私拦截 / 提交交付物测试全绿。

---

### Step 5 · W10 外部通道协作卡片同步与签名回调闭环
- [x] **[MODIFY]** `kernel/app/core/config.py`、`kernel/app/api/routes/collab.py`、`integrations/hermes-drawer-hub/collab_card_sync.py`：
  - 新增配置 `collab_external_callback_secret`（默认空时回调路由拒收 503）；
  - 新增 `POST /api/v1/drawers/{drawer_id}/collab/external-callback`（`require_internal_service` + 用户 Bearer + HMAC-SHA256 验签 + 防重放幂等 + 路由至站内 `decide_proposal` 或高危动作执行 + 双署名审计）；
  - 补齐 `integrations/hermes-drawer-hub/test_collab_card_sync.py` 端到端模拟验签、防重放与篡改拒绝断言。
- **Step 5 最小验证**：`.\kernel\.venv\Scripts\python.exe -m pytest integrations/hermes-drawer-hub/test_collab_card_sync.py -q -p no:cacheprovider` + Kernel 回调单测全绿。

---

### Step 6 · 全量锁同步、13 档真库回归与本地 Docker 拉起运行
- [x] **[MODIFY]** `kernel/tests/test_v3_database_baseline.py`、`test_collab_unit.py`、`test_collab_api_integration.py`、`test_collab_security_e2e.py`：同步最新迁移链 `20270108_collab_flow_tpl` 与契约枚举校验（零削弱断言）。
- [x] **[NEW]** 最小行为锁并登记至 `docs/development/25-feature-locks.md`：
  - `kernel/tests/test_collab_round1_exec_and_templates.py`
  - `harness/tests/test_task_execute_runs.py`
  - `web-console/src/components/__tests__/Round1CollabExec.test.mjs`
- [x] **[MODIFY]** `compose.yaml`：将 Harness `LLM_TIMEOUT_SECONDS` 默认值调至 `180`，增加 `HARNESS_MAX_CONCURRENT_TASK_RUNS=${HARNESS_MAX_CONCURRENT_TASK_RUNS:-3}`。
- [x] 运行全量 13 档真库门禁至 **`PASS=13 FAIL=0 SKIP=0`, exit `0`**：
  ```powershell
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\verify-all.ps1
  ```
- [x] 拉起本地全套 Docker 服务（无损备份旧 V2 演示库为 `drawer_hub_v2_backup_20261218`，创建干净 V3 三库，绝不动云服务器）：
  ```powershell
  docker compose up -d --build
  ```
  校验 `api:8100/healthz`、`harness:8200/healthz`、`massage-store:8300/healthz`、`web:3100`、`worker` 全部健康且数据库迁移到最新 head（`20270108_collab_flow_tpl` / `0004_harness_task_runs`）。
- [x] 填完本文档执行日志与 [`28`](./28-ai-agency-progress-and-template-discussion.md) 第一轮《执行回执》，清理临时文件，交由用户本地多账号实测。

---

## 4. 本地多账号真机实测剧本（拉起后供你亲自点看验收）

1. **配置模型**：浏览器窗口 A 用 `admin` 登录 `http://127.0.0.1:3100` → 进入「模型管理台」填入你的 DeepSeek v1 API Key 并点连通性测试（如需要我协助排查配置，测试前随时告诉我）。
2. **多账号协同验证**：浏览器无痕窗口 B 用 `zhangsan` 登录 `http://127.0.0.1:3100`。
3. **场景 A（模板 + 并行干活 + 轻成品 + 打回重跑 + 自动接力）**：
   - 窗口 A 新建协作空间并邀请 `zhangsan` → 套用内置模板建目标（勾选「上游通过后自动接力」）→ 设 2 条前置任务为 `AI 来做`（一个选 `HTML`，一个选 `TXT` 或 `SVG`），1 条下游为 `AI 来做`，1 条为 `AI 先打底`；
   - 点「一键启动就绪 AI 任务」→ 确认防误触弹窗 → 观察并发池运行/排队，窗口 B 在 4–5 秒内自动刷新看到进度与产物；
   - 窗口 A 点击成品在右侧多标签工作台预览 → 先点「打回」写修改意见重跑一次 → 再点「通过」观察下游 AI 任务自动唤醒开跑；
   - 验证「AI 先打底」任务产出半成品后不改任务状态、「我来做」任务无 AI 执行按钮。
4. **场景 B（W4 筛选 + 团队进度 + W7 存模板）**：切换「团队进度」核对按人汇总且不含个人盘；点「我的 / 等我确认 / 快到期」筛选；将目标「存为模板」并验证第 6 个上限拦截。
5. **场景 C（W8 MCP 联调）**：在「AI 授权台」建独立凭证，勾选 `collab:task:read` + `collab:task:deliver` 并限制到该空间，通过本地脚本调用 MCP `collab_list_my_tasks` → `collab_submit_deliverable`，核对任务自动挂交付物并进入「等确认」。

---

## 5. 关键避坑与红线清单

- **Alembic revision 长度**：`alembic_version.version_num` 仅 `varchar(32)`，新增 revision 名均已控在 ≤ 25 字符（`20270107_collab_task_exec`、`20270108_collab_flow_tpl`、`0004_harness_task_runs`）。
- **基线全量结构守卫**：`kernel/tests/test_v3_database_baseline.py` 严格比对所有表/列/可空性/索引/外键与 revision 列表，每次新增迁移必须同步。
- **LangGraph `interrupt()` 静态规则**：`test_interrupt_nodes_have_no_write_or_message_side_effects` 禁止在调用 `interrupt()` 的函数内做写操作，新增 `task_execute` 节点严格遵守。
- **契约一致性守卫**：`test_collab_security_e2e.py` 会交叉比对 `contracts/collab-contracts-spec.md`、`contracts/*.schema.json`、Kernel/Harness/前端源码枚举，新增字段/枚举必须三处同步。
- **UI v4 静态红线**：前端组件禁止 `text-[10px]`、禁止 `h-3 w-3`（统一 `text-[11px]`、`h-3.5 w-3.5 strokeWidth={1.75}`）、禁止 `dangerouslySetInnerHTML`、禁止 `<select>`、禁止竞品词。

---

## 6. 第一轮逐项执行日志（开工后逐步填写）

| 步骤 | 状态 | 改动文件摘要 | 实跑命令与通过/失败数 | 备注 / 风险 |
| --- | --- | --- | --- | --- |
| Step 0 (W0) | 完成 | 本地提交 `c9db77e`（26 + 27 + 定稿 28/29） | `git status --short` 无白皮书/禁提目录 | 未 push |
| Step 1 (W1 核心) | 完成 | Kernel `20270107_collab_task_exec.py` + 5 路由；Harness `0004_harness_task_runs.py` + `task_artifacts.py` + `task_execute` 5 步 + 并发池/取消；Web 协作全组件与 5s 静默刷新；Contracts + `compose.yaml` | `test_task_execute_runs.py` 3/3；`Round1CollabExec.test.mjs` 3/3；`test_collab_round1_exec_and_templates.py` 全通 | 网页端按 26 号免多余委托，硬守 ACL + 隐私闸门 |
| Step 2 (W2/3/5/6 + W4) | 完成 | `CollabTasksWorkspace.tsx` 快捷筛选、`TeamProgressView.tsx` 实时 Run、`collab_due_reminder.py` + `worker.py`、单任务 `+ Skill` 注入 `task_execute` | 含在 Kernel 281/281 + Web 251/251 | 已修复 `payload_json.context.dedupe_key` 幂等去重 |
| Step 3 (W7 模板) | 完成 | `20270108_collab_flow_tpl.py`、内置 2 通用模板 + 上限 5 硬拦截、`FlowTemplatePanel.tsx` | 含在 Kernel 281/281 + Web 251/251 | 补齐 `tenant_id ON DELETE RESTRICT` 过基线锁 |
| Step 4 (W8 MCP) | 完成 | `permission_service.py` 2 新 scope、`mcp.py` 4 工具、`workbuddy-connector/README.md`、`agent-kit/SKILL.md` | 含在 `test_collab_round1_exec_and_templates.py` 全通 | 严格走 `AgentDelegationGrant` + 空间白名单 + 双署名审计 |
| Step 5 (W10 回调) | 完成 | `config.py`、`collab.py` `POST /external-callback`（HMAC-SHA256 + Redis 防重放）、`collab_card_sync.py` | `test_collab_card_sync.py` 4/4；Kernel 篡改 403/重放 409 全通 | 默认未配密钥返 503，不影响站内独立运转 |
| Step 6 (终检与本地拉起) | 完成 | 登记 `25-feature-locks.md`、更新 `28`/`29`、本地 `docker compose up -d --build` | `scripts\verify-all.ps1` **PASS=13 FAIL=0 SKIP=0**（exit `0`）；`:8100/:8200/:8300/:3100` 全 200 | 旧 V2 库无损保留为 `drawer_hub_v2_backup_20261218`；真实 DeepSeek 端到端待本地填 Key 实测 |
