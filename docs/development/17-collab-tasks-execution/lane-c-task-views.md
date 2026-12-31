# Lane C · 任务三视图与计划对比确认卡（`web-console/`）交接指令

> 指向总纲：[README.md](./README.md) ｜ 契约标准：[01-contracts-spec.md](./01-contracts-spec.md)
> 角色：负责协作空间内的 **看板（Kanban）/ 有向任务连线图（DAG）/ 列表** 三视图切换，以及 **改前 vs 改后计划对比确认卡**。视觉严守 [13-ui-design-system.md](../13-ui-design-system.md)（v4，黑白灰 + `#0071e3`，Lucide 线性图标，禁卡通狗与发光大屏）。

## 1. 给 AI C 的可直接复制开场提示词

```text
你是五会话并行开发中的【Lane C · 协作任务三视图与对比确认卡】。
请先完整阅读 docs/development/17-collab-tasks-execution/README.md、01-contracts-spec.md、docs/development/13-ui-design-system.md 和本文件 lane-c-task-views.md。
只在你自己的独立 git worktree 分支中施工；严禁修改 kernel/、harness/、business-services/、docs/whitepaper/、README.md、其他 lane-*.md，以及群聊/输入框目录（留给 Lane D）。
使用 @xyflow/react（MIT）+ @dagrejs/dagre（MIT），严禁引入 AGPL/EPL 组件，严禁出现任何第三方竞品品牌词。
接口字段严格按 01-contracts-spec.md 第 1、2 节对接（后端未联调时先留干净 API client + Mock fixture）。
每完成一项打钩 [x]，收尾前跑 tsc、相关单测、build 并填第 5、6 节。
```

## 2. 目录边界
- **可改白名单**：`web-console/package.json`（仅增 `@xyflow/react`、`@dagrejs/dagre` 及类型）、`web-console/src/components/collab-tasks/`、`web-console/src/app/spaces/[drawerId]/tasks/`（或按现有路由习惯新建独立子路由，**禁止往 `src/app/page.tsx` 堆代码**）、`web-console/src/lib/collab-tasks-api.ts`、`web-console/src/components/__tests__/CollabTasks.test.mjs`、本文件 `lane-c-task-views.md`
- **禁改黑名单**：`kernel/`、`harness/`、`business-services/`、`web-console/src/components/space-chat/`、`web-console/src/components/composer/`、`web-console/src/components/__tests__/BizBoundary.test.mjs`（禁削弱）、`docs/whitepaper/`

## 3. 任务打钩清单
- [x] 检查 `web-console/package.json` 与现有路由、Token（`globals.css` / `ui.tsx`），不重复造基础按钮/弹窗
  - 复用 `ui.tsx` 的 `Button / Modal / Field / Input / Textarea / MenuSelect / Badge / Tabs / EmptyState / PageHeader / Skeleton / CloseButton / btnClass / useToast` 与 `globals.css` 的 `ui-card / ui-pill / ui-chip / ui-table / ui-icon-btn` 及 `--brand / --line-soft / --fill-subtle / --ink-* / --success / --warning / --danger` token；路由为独立子路由 `src/app/spaces/[drawerId]/tasks/page.tsx`，`src/app/page.tsx` 零改动。
- [x] 安装 `@xyflow/react` 与 `@dagrejs/dagre`（核实 license 为 MIT）
  - 实测解析版本：`@xyflow/react@13.1.0`（MIT，传递依赖 `@xyflow/system@1.0.2`、`classcat@5.0.5`、`zustand@5.1.1` 均 MIT）、`@dagrejs/dagre@3.1.5`（MIT，传递依赖 `@dagrejs/graphlib@4.1.0` MIT）；`package-lock.json` 无 AGPL/GPL/LGPL/EPL/SSPL 条目（已写入测试断言）。
- [x] 实现统一数据层 `collab-tasks-api.ts`（对齐 `01-contracts-spec.md`，含 Mock 开关方便离线验收）
  - 契约类型 + `createCollabTasksApi({ token, drawerId, mock?, fetchImpl?, baseUrl? })`，前缀 `/api/v1/drawers/{drawer_id}/collab`：`GET/POST /goals`、`GET /goals/{id}/graph`、`POST /goals/{id}/tasks`、`PATCH /tasks/{id}`（`expected_version`）、`POST /goals/{id}/edges`、`DELETE /edges/{id}`、`GET/POST /proposals`（无尾斜杠，与 Lane A 实际路由一致）、`POST /proposals/{id}/decide`（`action: approve | counter_propose | reject` + `counter_note`）。
  - Mock 开关：`?mock=1`、`localStorage.dh_collab_mock=1`、`NEXT_PUBLIC_COLLAB_TASKS_MOCK=1`；内存 Mock 覆盖乐观锁 409、过期 409 并置 `expired`、成环 409、`idempotency_key` 幂等、approve 落盘三类变更（中途失败事务回滚）、完成任务自动解锁 blocked 下游并升 version、提案倒序；Mock 整图与提案经 Lane A 冻结 JSON Schema 校验 0 error。
- [x] **看板视图（Kanban）**：按 `todo / in_progress / waiting_approval / done / blocked` 列展示，支持状态流转与排序（乐观锁 `expected_version` + 错误回滚）
  - 五列横向滚动（`repeat(5,minmax(244px,1fr))`），根容器加 `[contain:paint]` 防止移动端滚动溢出错传成整页横向滚动；卡片支持原生拖拽跨列 / 列内排序（`computeKanbanDropIndex` 按目标列卡片中线算落点），卡片底部状态下拉 + 上移/下移按钮作为键盘 / 触屏路径；移动计划由纯函数 `planTaskMove` 生成（含原列重新编号），先乐观更新、逐个 PATCH 带 `expected_version`，失败回滚快照，409 时再重拉以服务端为准；任一任务落盘期间整板锁定拖拽/下拉/上下移（防并发被吞）；状态改为 `done` 后重拉 graph 接收后端自动解锁的 blocked 下游（见第 6 节自检返工）。
- [x] **任务连线图视图（DAG）**：基于 React Flow + Dagre 自动分层排版、缩放平移、箭头表示前后依赖、点击任务看详情、上游 `done` 后高亮下游已解锁任务
  - `layoutTaskGraph`（dagre `rankdir=LR`，`nodesep=28`、`ranksep=72`）在 `useMemo` 内计算，并用隐形根节点把全部无前置任务对齐到最左/最上列后等量回收占位（宽度不虚增）；自定义节点 `TaskNode` 按状态/解锁/高亮着色，边用 `smoothstep` + `MarkerType.ArrowClosed`，上游 `done`→下游已解锁的边用 `var(--brand)` 高亮；`fitView`（padding 28px，v13 按 px 解析）、`minZoom=0.15`、`Controls`、`Background(Dots)`、`onNodeClick` 打开 `TaskDetailModal`；`key` 含任务数与边数，新增任务或纯加边后都会重新 fitView。
- [x] **列表视图**：按负责人 / 截止日期 / 状态筛选盘点
  - 三个 `MenuSelect`（负责人 `all | unassigned | userId`、截止日期 `all | overdue | next7 | unscheduled`、状态）可叠加，显示「共 N 项 · 符合 M 项」，可一键清除筛选；表格列为任务 / 负责人 / 截止时间 / 状态 / 优先级，含已解锁、AI 拆解、逾期红字。
- [x] **三视图无缝切换**（共用同一份 `graph` 数据状态，不重复拉两套）
  - `CollabTasksWorkspace` 只持有一份 `graph` state（`goal / tasks / edges / proposals_pending`），Tabs 切换仅换视图组件，不发请求；只有切换目标、点刷新、决定提案、新建任务后才 `refreshGraph`。
- [x] **计划变更对比确认卡**：清晰展示 `before` → `after` 差异标签、截止时间倒计时（到期灰化不可点、提示“已作废，原计划不变”）、两个按钮：`我说怎么改`（展开意见输入框）与 `同意`
  - 每条变更带 op 标签（调整任务 / 新增任务 / 删除任务 / 新增依赖 / 移除依赖）+ 标题 + 「字段：改前（白底描边）→ 改后（品牌淡底）」行；`剩余 mm:ss`（<1 小时）/ `H 小时 M 分` / `D 天 H 小时`；到期整卡 `opacity-60`、`data-expired="true"`、不渲染按钮，`role="status"` 输出「已作废，原计划不变」；「我说怎么改」展开 `Textarea`（必填校验）提交 `counter_propose`，「同意」提交 `approve`；服务端 409 时 toast + `refreshGraph` 同步为已作废。差异行的边标题不依赖后端补 title：按当前任务图、当前边集（`remove_edge` 只给 `before/after.edge_id` 时反查）与同提案 `create_task` 临时 id 映射补全，展示层不包含任何契约外字段。提交「我说怎么改」后原提案转为本次会话只读回执卡（`aria-label="计划变更处理回执"`、`data-decision`、徽章「已反馈」、保留差异与我的修改意见、无按钮/倒计时），不再无声消失；切换目标、手动刷新或 AI 以同 id 重新发出提案时撤掉回执。
- [x] 实证验证：`npx tsc --noEmit`、`node --test` 新增组件测试、`npm run build`
  - 另加跑全量 `node --test src/components/__tests__/*.test.mjs`（含 `BizBoundary.test.mjs`）、`npm run verify:build`、Lane A 冻结 JSON Schema 契约校验与 5 档断点真实浏览器走查，结果见第 5 节。

## 4. 契约异议 / 阻塞
**无阻塞。** 第四轮已逐行核对 Lane A 真实后端实现（worktree `lane-a` 分支 `lane-a`，commit `c3eae76`：`kernel/app/api/routes/collab.py`、`schemas/collab.py`、`services/collab_service.py`、`contracts/collab-goal-task.schema.json`、`contracts/plan-change-proposal.schema.json`），此前 3 处未明约定全部对齐并已返工，不留“待确认”：

1. **`add_edge` / `remove_edge` 的 `changes_json` 结构**：冻结 JSON Schema 的 `PlanChangeItem` 顶层 `additionalProperties=false`，只允许 `{ op, task_id?, before?, after? }`。Lane A `validate_proposal_changes` 读 `add_edge.after.from_task_id/to_task_id`、`remove_edge` 读 `before/after.edge_id` 或 `before/after.from_task_id + to_task_id`。本 lane 已 **删掉自造的顶层 `edge_id` 字段**（TS 类型 / Mock / 测试只用契约内字段），差异展示若遇后端不补 `from_title/to_title`，自动从当前任务图、当前边集和同提案 `create_task` 临时 id 映射解析标题；`before/after` 内可选 `from_title/to_title` 仍兼容。
2. **`/proposals` 路径**：Lane A 实际注册的是 `GET/POST /proposals`（无尾斜杠）；Next 代理重建路径时会丢尾斜杠，但直连后端 `/proposals/` 会吃 307。本 lane 客户端已统一改为 `/proposals`，此异议关闭。
3. **`decide` 返回体**：Lane A 返回 `PlanChangeProposalOut`（不是 graph）。本 lane 不依赖返回体业务字段：成功后立即本地移除该待确认提案（刷新失败也不会停留在可重复点击态，并保留回执卡），随后重拉 `GET /goals/{id}/graph` 以服务端为准；失败时同样刷新同步。Mock 返回值同为完整 `PlanChangeProposal`。
4. **真实后端与 Mock 的一处有意差异**：Lane A 的 `getGraph` 只返回**未过期**的 pending 提案；Mock 为了让离线验收能看到「到期灰化」状态，把 `prop_plan_expired` 保留在 `proposals_pending` 中（对其 decide 返回 409 并置 `expired`）。客户端另有 `expires_at` 本地倒计时兜底，真实/演示行为一致。

## 5. 实证验收（严禁虚报）
- 分支 / worktree 路径：分支 `lane-c`（基线 `090ed9d`），worktree `e:\Amireux\Music\c-p-worktrees\lane-c`；改动已提交到本地 `lane-c` 分支（未推送远端、未合入主工作区）；主工作区 `e:\Amireux\Music\c-p` 未触碰。`docs/development/17-collab-tasks-execution/` 是从主工作区复制进 worktree 的未跟踪目录，本 lane 仅添加并编辑 `lane-c-task-views.md`（其他 spec / lane 文件不纳入本次提交）。
- 改动文件清单（全部在 `lane-c` worktree 内，均在白名单范围）：
  - `web-console/package.json`、`web-console/package-lock.json`：仅新增 `@xyflow/react@^13.1.0`、`@dagrejs/dagre@^3.1.5` 两个 dependency，无其他版本改动。
  - `web-console/src/lib/collab-tasks-api.ts`（新建）：统一数据层 + 契约类型 + Mock 开关。
  - `web-console/src/components/collab-tasks/`（新建 10 个文件）：`collabTasksLogic.ts`、`collabTasksMock.ts`、`collab-tasks.css`、`PlanChangeProposalCard.tsx`、`KanbanView.tsx`、`TaskGraphView.tsx`、`TaskListView.tsx`、`TaskDetailModal.tsx`、`TaskCreateModals.tsx`、`CollabTasksWorkspace.tsx`。
  - `web-console/src/app/spaces/[drawerId]/tasks/page.tsx`（新建）：独立路由，支持 `?mock=1`。
  - `web-console/src/components/__tests__/CollabTasks.test.mjs`（新建）：**25 个测试**，覆盖依赖许可、目录/设计系统门禁（含真正执行的 CSS 裸 hex 检查）、契约路径与字段、Mock 契约（含事务回滚与自动解锁）、纯逻辑（看板移动 / 拖拽落点 / 根对齐布局 / 边标题补全 / 筛选 / 倒计时）、三视图 / 确认卡 / 回执卡 / 拖拽锁定 SSR 渲染、稳定性源码门禁。
  - `docs/development/17-collab-tasks-execution/lane-c-task-views.md`（本文件）：打钩与填写第 4–6 节。
  - 未改动：`kernel/`、`harness/`、`business-services/`、`web-console/src/components/space-chat/`、`web-console/src/components/composer/`、`BizBoundary.test.mjs`、`docs/whitepaper/`、`README.md`、其他 `lane-*.md`、`web-console/src/app/page.tsx`、`globals.css`、`ui.tsx`。
- 实际执行命令与通过 / 失败数（均在 `e:\Amireux\Music\c-p-worktrees\lane-c\web-console` 下、**最终代码**状态重跑）：
  - `npx tsc --noEmit` → exit 0，0 error / 0 warning。
  - `node --test src/components/__tests__/CollabTasks.test.mjs` → 25 tests，**25 pass / 0 fail**（第三轮 22 项 → 新增 3 项：自动解锁、Mock 提案事务回滚 + `remove_edge before.edge_id`、稳定性门禁；并修复了第 3 轮 CSS 门禁永远不执行的测试 bug、更新 `/proposals` 与契约字段断言）。过程如实记录：首轮曾 18 pass / 3 fail（测试期望写错，核对实现后修正测试，未削弱实现）；本轮插入新断言后一度 23 pass / 2 fail（负向正则误匹配 `/proposals/{id}/decide`、源码正则少写一个 `)`），均修正测试后重跑通过。
  - `node --test src/components/__tests__/*.test.mjs`（全量 21 个测试文件，含 `BizBoundary.test.mjs`）→ 152 tests，**152 pass / 0 fail**（其中既有测试 127 项 + 本 lane 新增 25 项）。
  - `npm run build`（Next.js 15.1.6）→ exit 0，`✓ Compiled successfully`、类型与页面数据校验通过；新增动态路由 `ƒ /spaces/[drawerId]/tasks`，Size **118 kB / First Load JS 234 kB**（比第三轮各 +1 kB，因新增稳定性/竞态保护与布局辅助）；原有 `/` 仍为 163 kB / 286 kB，无回退。
  - `npm run verify:build` → exit 0：18 个客户端 chunk 中 App Router 运行时各仅 1 份。
  - 依赖许可实测：`@xyflow/react@13.1.0` MIT、`@xyflow/system@1.0.2` MIT、`classcat@5.0.5` MIT、`zustand@5.1.1` MIT、`@dagrejs/dagre@3.1.5` MIT、`@dagrejs/graphlib@4.1.0` MIT。
- **跨 lane 契约校验（只读 Lane A worktree，未改动其文件）：**
  - 核对 Lane A `routes/collab.py` 实际注册路径、`services/collab_service.py` 的 `validate_proposal_changes / decide_proposal / auto-unlock` 规则、`schemas/collab.py` 字段与两份冻结 JSON Schema。
  - 用临时脚本 `contract-check-r4.mjs`（会话工作区，未入库）按 Lane A 的 `collab-goal-task.schema.json` 与 `plan-change-proposal.schema.json` 对 `getGraph("goal_launch")` 整图 + `prop_plan_1` / `prop_plan_expired` 逐字段校验 → **`errors: []`**（0 违规；脚本支持 required / additionalProperties=false / enum / anyOf / items）。
- **真实浏览器走查（第四轮最终代码，headless Edge + CDP，脚本 `cdp-check-r4.mjs` / `visual-r4.mjs` 与截图留在会话工作区 `screens/`，未入库）：**
  - 桌面 1440×1200 初始：待办 `[t6,t8]` / 进行中 `[t4]` / 待审批 `[t7]` / 已完成 `[t1,t2,t3]` / 受阻 `[t5]`；待确认卡顺序 `[prop_plan_1, prop_plan_expired]`（与后端 created_at 倒序一致）；「添加目标」按钮 1 个；页面不再出现旧兜底文案；9 个 `select` 均为 MenuSelect 的 `sr-only` 隐藏节点，**可见原生 select = 0**；主 CTA「新建任务」同屏 1 个。截图 `r4-desktop-kanban.png`。
  - 初始连线图：8 节点 / 11 边；根任务 t1、t2 的节点 left 均为 29px（**同列且为最左**）、全部节点在画布内、四边留白 29/29/113/113px、节点溢出 0、已解锁 1、Controls 3、画布高 560px。截图 `r4-desktop-graph-view.png`。
  - **完成后自动解锁端到端**：把 t4「完成权限矩阵与安全评审」状态下拉改为「已完成」→ 待办列变 `[t5,t6,t8]`（t5 带「已解锁」徽章）、进行中 `[]`、已完成 `[t1,t2,t3,t4]`、受阻 `[]`，汇总仍 `8 个任务 · 11 条依赖 · 2 条待确认变更`（Mock 自动解锁 blocked→todo 升 version + 前端完成即重拉）。
  - **同意落盘**：同意 `prop_plan_1` 后 t7 标题变「验收演练与回滚演练」、t9「上线前数据备份演练」落入待办列且立即可解锁（t4 已完成）、待办 `[t5,t6,t8,t9]`、待确认仅剩 `prop_plan_expired`、汇总 `9 个任务 · 12 条依赖 · 1 条待确认变更`；连线图 9 节点 / 12 边、根仍同列最左、节点全在画布内、留白 29/29/96/96px、溢出 0、已解锁 3。
  - **我说怎么改回执**：`[data-decision="counter_propose"]` 回执卡存在、`aria-label="计划变更处理回执"`、按钮数 0、`role=status` 文本为「已提交修改意见，等待 AI 重新拆解。｜我的修改意见：把验收拆成两步，截止顺延到周五」、待确认仅剩过期卡、头部「待确认的计划变更 1」、汇总 `8 个任务 · 11 条依赖 · 1 条待确认变更`。截图 `r4-feedback.png`。
  - **多目标闭环**：点「添加目标」→ 弹窗创建「第二阶段运营准备」→ 弹窗关闭、目标切换按钮显示新目标、出现空状态「这个目标下还没有任务」；空状态新建任务「搭建运营看板」→ 待办 `[task_102]`、汇总 `1 个任务 · 0 条依赖 · 0 条待确认变更`（截图 `r4-new-goal.png`）；再从目标下拉切回「企业知识库 2.0 上线准备」→ 恢复 8 任务与 2 条待确认提案。
  - **设计系统要求的 5 档断点矩阵（页面级实测，每次 reload 取初始态）：**

    | 断点 | 看板整页横向溢出 | 看板列区 | 可见原生 select | 主「新建任务」 | 连线图节点/边 | 根同列最左 | 节点全在画布内/溢出数 | 图四边留白(左/右/上/下) | 图高 | 图整页横向溢出 |
    | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
    | 390×844 | 否（scrollWidth 390） | 可横向滚动（overflow-x auto） | 0 | 1 | 8 / 11 | 是 | 是 / 0 | 30/28/202/202 | 480 | 否 |
    | 768×1024 | 否（758） | 可横向滚动 | 0 | 1 | 8 / 11 | 是 | 是 / 0 | 30/28/155/155 | 480 | 否 |
    | 1024×768 | 否（1014） | 可横向滚动 | 0 | 1 | 8 / 11 | 是 | 是 / 0 | 29/29/166/166 | 560 | 否 |
    | 1366×768 | 否（1356） | 无滚动（5 列放下） | 0 | 1 | 8 / 11 | 是 | 是 / 0 | 30/28/123/123 | 560 | 否 |
    | 1920×1080 | 否（1910） | 无滚动 | 0 | 1 | 8 / 11 | 是 | 是 / 0 | 29/29/112/112 | 560 | 否 |

    （注：断点矩阵脚本里的 `visibleSelects` 曾按 `getClientRects()` 计数把 MenuSelect 的 `sr-only` 隐式 select 也计入（9）；随后用 `visual-r4.mjs` 按 `clip` + 实际宽高复核：9 个 select 全部不可见，**可见原生 select = 0**。移动端确认卡单列宽 358px，桌面 677px；截图 `r4-mobile-kanban.png`、`r4-mobile-graph-view.png`。）
  - 全程 `Runtime.exceptionThrown / console.error|warning / Log.error` 收集为 `problems: []`（0 条）。
- 跳过了什么 / 未验证什么：
  - **未启动真实后端做运行时 HTTP 联调**：本机 Python 环境无 fastapi / sqlalchemy / pydantic 与测试库，且后端在 Lane A 独立 worktree；本轮已改为只读核对 Lane A 源码 + 用其冻结 JSON Schema 校验 Mock 整图与提案（0 error），真实 HTTP 往返仍需合并后在带库环境补一次联调（重点复核 `listUsers` 权限/返回结构与真实 `decide` 后的刷新）。
  - **未加侧栏 / 工作台入口**：壳层与 `src/app/page.tsx` 不在本 lane 白名单，当前只能直接访问 `/spaces/{drawerId}/tasks?mock=1`，入口需统筹合入时补。
  - **浏览器走查只用 Chromium 内核 headless Edge**：Safari / Firefox、真机触屏（含触屏拖拽，当前触屏用下拉 + 上下移）与系统高对比度模式未实测。
  - **设计系统行数预算门禁未达标（全局问题，如实记录）**：v4 §8.5 要求 `web-console/src` 非测试源码 ≤ 16,178 行；本 worktree 基线 `090ed9d` 已 15,868 行，Lane C 新增约 2,957 行（三视图 + Mock fixture + 确认卡 + 样式），当前实测 **18,825 行**，超预算 2,647 行。本 lane 白名单只允许新增这几个文件、禁改其他源码，无法独自消化该全局预算，需统筹在合并时统一核减或调整预算；本 lane 代码已尽量复用 `ui.tsx` 与纯函数，无重复造按钮/弹窗。
  - Mock 的决策状态只存页面内存、刷新还原（真实后端联调时复核持久化）；toast 固定右上角短暂盖住页头按钮是共享 `ui.tsx` 全局定位（不在本 lane 白名单，3 秒自动消失可关闭）。
  - **未部署远端**；未改动 `BizBoundary.test.mjs`。

## 6. 价值反思与自检返工（必填）
- **视觉和交互是否真符合设计系统 v4、清晰不花哨？**
  - 静态核对通过：无裸 hex（画布与组件全部走 `--brand / --brand-soft / --line / --line-soft / --fill-subtle / --ink-* / --surface / --danger` 变量，React Flow 用 `--xy-*` 映射 token）；无渐变、无 emoji / 机器人图标、无大标题装饰；基础按钮、弹窗、输入框、下拉、Tabs、EmptyState、PageHeader 全部复用 `ui.tsx`，未重复造轮子；页标题由 `PageHeader` 统一 22px。
  - 自检抓出并已返工的点：① 两处 Lucide 图标 `strokeWidth` 不是 1.75（登录提示 `ListTodo` 1.5、「同意」按钮 `Check` 2）→ 已统一改为 1.75；② 两处裸写 `bg-black/[0.028]`、`bg-black/[0.05]` → 改为 `bg-[var(--fill-subtle)]`；并把「图标 strokeWidth 必须 1.75、不得裸写 bg-black/white 透明度底色」写进 `CollabTasks.test.mjs` 门禁，防止回退。
  - 交互上确认卡只保留两个决策动作（`我说怎么改` 展开输入框、`同意`），过期后无任何可点按钮、只留一行灰字，不用弹窗二次确认，避免花哨。
  - 第一轮自检仅为源码与静态渲染核对；第二轮已补真实浏览器走查（见下），此前「未真实浏览器目测」的缺口已关闭。
- **第二轮自审（全部源码复读 + headless 浏览器实测）发现并返工的问题：**
  1. **任务节点高度不够**：两行标题 + 状态行 + 负责人行 + 内边距实际约 94px，原 `TASK_NODE_HEIGHT = 76` 会溢出 → 改为 `96`，dagre 布局与测试同步断言节点高度 ≥ 92 且等于常量；实测所有节点 `overflowX/Y=false`。
  2. **点选残留蓝框**：React Flow 选中态会在关闭详情弹窗后留在节点上 → 加 `elementsSelectable={false}`、`nodesFocusable={false}`，删掉 `.collab-task-node-selected` 样式；实测 `onNodeClick` 不受影响（仍可点开详情）。
  3. **改前值看不见**：确认卡「改前」chip 与所在行同用 `--fill-subtle`，对比度不足几乎隐身 → 改前 chip 改为白底描边 `bg-[var(--surface)] border border-[var(--line-soft)]`，chips 圆角统一 10px；截图确认改前/改后两侧均清晰。
  4. **长说明 diff 被吞**：`describeProposalChange` 原先按截断后（48 字）的格式化值比较，两段长说明前 48 字相同时会判定无差异 → 改为先比较原始值（`rawTaskField`），截断后相同再回退完整文本（`formatFieldValueFull`）；测试补长说明场景。
  5. **Mock 数据序号撞车**：`prop_plan_1` 的 `create_task` 写死 `kanban_order: 1`，与已有任务 `t8` 冲突 → 去掉显式序号，批准时走 `nextOrderFor` 得 2；测试断言批准后 `t9.kanban_order === 2`。
  6. **提案卡被拉伸**：确认卡两列 grid 里过期短卡被拉到与有效长卡等高产生大块空白 → grid 加 `items-start`（实测过期卡 230px、有效卡 601px）。
  7. **同意提案后新节点在视口外**：`TaskGraphView` 加 `key={`${graph.goal.id}:${tasks.length}`}`，任务数变化重挂载并重新 `fitView`（实测 `t9` 在可视区内）。
  8. **小字号与小图标**：节点与多处文字 `text-[10px]` → `text-[11px]`，`h-3 w-3` → `h-3.5 w-3.5`；测试门禁加入禁 `text-[10px]`、禁 `h-3 w-3`、禁 CSS 裸 hex。
  9. **`fitView` padding 语义踩坑（v13 破坏性变更）**：第一轮截图发现最左/最右节点贴住画布边缘被裁切；查 `@xyflow/system` 源码确认 v13 的 `padding` 数字按 **px** 解析（原 0.18 按 v11 比例直觉写成 0.18px≈0 → 零留白）→ 改为 `padding: 28`（px），实测节点到画布左右 29px、上下 105/70px 留白，不再裁切；测试门禁禁止小数比例写法（只允许正像素数或百分比字符串）。
  10. **走查发现、评估后处理的两点**：① toast 在右上角会短暂盖住页头按钮——是共享 `ui.tsx` `ToastProvider` 的全局固定定位，不在本 lane 白名单，所有页面一致行为，约 3 秒自动消失且可手动关闭；② 点「我说怎么改」提交后确认卡立即消失、仅 toast 提示——第三轮已返工为保留只读回执卡（见下）。
- **第三轮补完（用户追问“到底哪些没完成”后继续闭环，不把可做的事留成“待裁决”）：**
  1. **「我说怎么改」提交后卡片无声消失 → 已反馈只读回执卡**：`PlanChangeProposalCard` 新增可选 `decision` 属性；`CollabTasksWorkspace` 在提交成功后把原提案保留为 `proposalFeedback` 列表（`data-testid="proposal-feedback-list"`），渲染「已反馈」徽章 + 原差异 + `role=status`「已提交修改意见，等待 AI 重新拆解。」+「我的修改意见：…」，不再有按钮/倒计时/已作废；切换目标、手动刷新或 AI 以同 id 重新发出提案时自动撤掉。浏览器实测回执卡存在、按钮数 0、`role=status` 文本含意见原文。
  2. **看板补原生鼠标拖拽（零新增依赖）**：卡片 `draggable` + `onDragStart/onDragEnd`，列 `onDragOver/onDragLeave/onDrop`；落点下标由纯函数 `computeKanbanDropIndex` 按目标列卡片中线计算（空列=0、越过末尾=length）；拖拽中目标列内嵌品牌色 `ring-inset` + `data-drag-over="true"`、被拖卡片 `data-dragging="true"` 半透明；保留下拉与上/下移按钮作为键盘 / 触屏路径。浏览器实测：dragstart 写入 `text/plain=t1` → dragover 列高亮 → drop 后 t1 进入进行中 `[t4,t1]`；下拉把 t8 移入进行中 `[t4,t8]` 同样通过。
  3. **移动端 390×844 实测抓出并修掉两处真实缺陷**：① 看板横向滚动容器的列溢出把文档 `scrollWidth` 撑到 1059、`window.innerWidth` 被撑宽（整页可能横滑）→ 给看板根容器加 `[contain:paint]`，`overflow-x:auto` 仍可横向滚动、页面宽度回到 390，`pageOverflow=false`；② 连线图 `minZoom={0.35}` 导致 358px 窄屏 fitView 时最左/最右节点各溢出 78px → 降到 `minZoom={0.15}`，实测移动端画布高 480px、节点左右留白 30/28px、全图可见可缩放；测试门禁补 `minZoom ≤ 0.2`。
  4. **浏览器补测「新建任务」弹窗**：打开弹窗 → 填标题 → 创建按钮可用 → 提交后弹窗关闭、新任务进入待办列末尾、汇总计数 +1、卡片可见；无 console 报错。
  5. 新增单测「看板拖拽落点」（`CollabTasks.test.mjs` 21→22 项），并给看板 SSR 断言 `draggable="true"`、回执卡 SSR 断言 `data-decision="counter_propose"` 与无按钮；最终 `tsc` exit 0、22/22、全量 149/149、`build` exit 0（117 kB / 233 kB）、`verify:build` exit 0。
  6. **仍需外部条件的边界（非本 lane 源码缺口）**：真实后端联调（当时本分支 `kernel/` 无 Collab 路由；第四轮已只读核对 Lane A 实现与其冻结 JSON Schema，见下）；侧栏/工作台入口（禁止改 `page.tsx` 与壳层）；Safari/Firefox 与真机触屏实测。
- **第四轮质量把关（用户追问“质量有没有把关”后，对照 Lane A 真实后端与设计系统 5 档断点继续返工）：**
  1. **跨 lane 契约核对抓出 3 处真实偏差并已修复**：① 客户端原先调用 `/proposals/`（带尾斜杠），而 Lane A `routes/collab.py` 实际注册 `/proposals`（无尾斜杠）→ 客户端改为 `/proposals`（Next 代理此前只是碰巧把尾斜杠拼丢，直连后端会吃 307）；② 冻结 JSON Schema 的 `PlanChangeItem` 顶层 `additionalProperties=false`，本 lane 先前自造的 `TaskChange.edge_id?` 违约且 lane A 会丢弃该字段 → 删除顶层 `edge_id`，Mock/测试改用 `before/after.edge_id` 或 `from_task_id+to_task_id`；③ 真实后端提案不保证带 `from_title/to_title`，原差异展示会把同提案新建任务的临时 id、或只给 `edge_id` 的移除依赖显示成空箭头/裸 id → `describeProposalChange` 增加上下文：按当前任务图、当前边集（`edgeById`）与同提案 `create_task` 临时 id 映射补全标题，并补单测覆盖。另补齐 `TaskEdge.created_at?`、`GoalCreatePayload.owner_user_id?/origin_id?`、`TaskCreatePayload.origin_id?/parent_asset_id?` 等契约可选字段类型。用 Lane A 冻结 JSON Schema 校验 Mock 整图 + 两份提案 = 0 error。
  2. **Mock 与真实后端规则对齐**：核对 Lane A `collab_service` 发现任务置 `done` 会自动解锁全部前置完成的 `blocked` 下游并升 version；此前 Mock 和 Workspace 都没做，导致真实联调后下游停在受阻列、且本地旧 version 下次移动必吃 409 → Mock `updateTask`/`applyChanges` 增加 `unlockDownstream`（blocked→todo、version+1；todo 不升版、waiting_approval 不动）；Workspace `handleMoveTask` 在目标含 `done` 时落盘后 `await refreshGraph()` 以服务端为准。Mock 同意提案改为快照式事务：中途任何一条缺失任务/边/成环/重名依赖都抛 409/422 并整体回滚 tasks/edges，提案保持 pending（此前静默 continue 会半落盘）；Mock pending 提案改为按 created_at 倒序（与后端一致，未过期有效卡优先）；`createProposal` 补空 key/summary/changes 422 校验。浏览器实测：把 t4 改为已完成 → t5 自动从受阻进待办并显示已解锁，随后同意提案 t9 入待办立即解锁。
  3. **异步竞态与重复操作保护**：`handleMoveTask` / `handleDecide` / `refreshGraph` 用 `goalIdRef` 校验目标是否已切换，切换目标或切换期间返回不把旧目标的 graph/回执写进新目标；「同意 / 我说怎么改」成功后先把该提案从本地 `proposals_pending` 移除再刷新，避免 decide 已成功但 refresh 失败时卡片仍可重复点击；看板任一任务落盘中（`boardBusy`）锁定整板拖拽/下拉/上下移并在 `handleDrop` 再守卫，避免外层 `movingTaskId` 直接 return 把并发操作悄悄吞掉（此前只锁被移动的那张卡片）。
  4. **加载/错误态与目标入口补全**：此前初始加载或切换目标时 `loadingGraph` 晚一拍置真，会闪一帧「暂时没有读到任务数据」兜底文案 → 删除 `loadingGraph` 状态机，`!graph && !graphError` 一律显示骨架屏，失败改为内联错误卡 + 可点「重试」按钮（同时保留 toast）；此前 `CreateGoalModal` 只在 0 目标空状态可达，已有目标后无法再建新目标 → 目标行右侧补低干扰 ghost 按钮「添加目标」（不占用主 CTA，主「新建任务」仍唯一），并验证创建新目标→建任务→切回旧目标全链路。
  5. **连线图语义与布局质量**：dagre 默认按总边长最小化，会把无前置的根任务 t2「梳理历史资料与目录结构」漂到中间列、看起来像依赖了同列任务 → `layoutTaskGraph` 挂隐形根节点以高权重把全部入度 0 任务拉齐到最左/最上列，布局后移除隐形节点并等量回收 `1px + ranksep` 占位，宽度不虚增；单测断言两根同列、不重叠、最左仍 16px 边距、总宽不虚增；浏览器实测 5 档断点下 t1/t2 left 均相等且为最左。`TaskGraphView` key 从 `goal.id:tasks.length` 扩为含 `edges.length`，纯加边提案同意后也会重新 fitView。
  6. **测试与门禁自查**：发现第 3 轮加的 CSS 裸 hex 断言实际嵌在 `if (name.endsWith(".tsx"))` 里永远不执行 → 移出后真正校验 `.css`（通过：样式全走 token）；新增 3 个测试（自动解锁、Mock 事务回滚 + `remove_edge before.edge_id`、稳定性源码门禁 + 看板落盘整板锁定 SSR），测试总数 22→**25**、全量 149→**152**；补 5 档断点浏览器矩阵（390×844 / 768×1024 / 1024×768 / 1366×768 / 1920×1080），所有断点整页无横向溢出、可见原生 select 0、主新建 CTA 1、连线图节点全在画布内且无溢出、根同列最左；全程 `problems: []`。
- **三视图切换、过期灰化、长任务图性能有没有隐患？**
  - 三视图共用 `CollabTasksWorkspace` 的同一份 `graph` state，Tabs 切换零请求；连线图 `key` 含目标 id、任务数与边数，在切目标或数量变化（如同意新增任务 / 纯加边）时重建并重新 `fitView`，不会把上一个目标的视口带到新目标，新节点/新边也不会落在视口外。
  - **已做的性能/健壮性缓解**：dagre 布局放在 `useMemo`；React Flow 开启 `onlyRenderVisibleElements`（只渲染可视区域节点）、`nodesDraggable={false}` / `nodesConnectable={false}`（避免误拖改布局，节点数组无需双向同步）；边集由布局结果一次性生成、用 `MarkerType.ArrowClosed` 固定箭头。
  - **残余隐患（如实说明）**：dagre 布局依赖 `tasks / edges` 引用，每次 `refreshGraph` 或提案落盘都会重算一次；当前个位数~几十任务毫秒级无感，**任务量到数百或低端移动端**时可能掉帧，届时升级为布局缓存 / Web Worker（`shortcut: 当前规模够用，>200 任务卡顿再升级`）。
  - **过期灰化的边界**：`PlanChangeProposalCard` 每秒 tick，`now >= expires_at` 或 `status !== "pending"` 即锁定；SSR 用 `fixedNow` 在 `useState` 初始化时生效（测试覆盖到期前 65 秒「剩余 01:05」与到期后 `data-expired="true"`、`opacity-60`、无按钮、`已作废，原计划不变`）；即使本机休眠跨过过期点，下一次 tick 即锁定，且服务端/Mock 最终以 409 兜底并 `refreshGraph` 同步为已作废。
  - **自检返工的一处一致性隐患**：`handleMoveTask` 多次 PATCH 中若前几条已落盘、后面一条 409 失败，仅回滚本地快照会与服务端分叉 → 已在 catch 中针对 409 补一次 `refreshGraph()` 以服务端为准重拉（非 409 网络错误仍直接回滚本地快照）。
- **需要返工或交由 03:40 / 06:00 统筹裁决的点：**
  1. ~~第 4 节的 `add/remove_edge` 的 `changes_json` 字段约定与 `/proposals/` 尾斜杠兼容，需 Lane A 后端确认。~~ **第四轮已核对 Lane A 真实实现与冻结 JSON Schema 并完成对齐（见第 4 节与第四轮第 1 条），关闭。**
  2. 任务页入口：侧栏 / 空间工作台里的跳转入口不在本 lane 白名单（禁改 `page.tsx` 与壳层），合入时由统筹补一个指向 `/spaces/{drawerId}/tasks` 的入口（演示用 `?mock=1`）。
  3. 看板鼠标拖拽已补（原生 HTML5 DnD，零新依赖，浏览器实测通过）；触屏设备没有 hover 拖拽，移动端用状态下拉 + 上下移按钮（实测可用），若需触屏拖拽需另做 Pointer Events 版本，待产品确认是否必要。
  4. 真实后端运行时 HTTP 联调（含 `kernelApi.listUsers` 权限与返回结构）：第四轮已只读核对 Lane A 源码 + 冻结 JSON Schema 校验 Mock（0 error），但本机没有后端运行依赖与测试库，未做真实 HTTP 往返；合并后需在带库环境跑一次。Mock 的决策状态只存页面内存、刷新还原，真实模式下由后端持久化，联调时需复核「我说怎么改 / 拒绝」后的回执与列表回显。
  5. **全局行数预算超门禁**：设计系统 v4 §8.5 要求 `web-console/src` 非测试源码 ≤ 16,178 行，本 worktree 基线 15,868 行 + Lane C 新增约 2,957 行 = **18,825 行**（超 2,647 行）。本 lane 禁改其他文件无法独自消化，需统筹在合并时统一核减/调整预算；该项已如实写在第 5 节“跳过了什么”。

