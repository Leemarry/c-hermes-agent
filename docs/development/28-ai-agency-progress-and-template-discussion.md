# 28 · c-p 总目标与分轮施工总纲（第一轮 / 第二轮 / 第三阶段）

> **这是什么**：2027-01-01 用户拍板的项目总纲 —— 把整个项目还要做的**全部能力**按风险与依赖清晰拆成 **第一轮（核心大流程全打通）**、**第二轮（企业治理 + 底层大重构）**、**第三阶段（桌面端 + 本机 Harness）**。
> **配套分步施工计划与执行日志**：[`docs/development/29-round1-execution-plan.md`](./29-round1-execution-plan.md)（第一轮执行时与本文档一一对照，逐项打勾并记录实测证据）。
> **依据**：白皮书 01–07、09 ｜ 开发 24 / 25 / 26 / 27。
> **执行纪律**：每轮严格按顺序执行，**绝不把第二轮高危重构混进第一轮**；每项做完必须有最小行为锁并登记至 [`25-feature-locks.md`](./25-feature-locks.md)；第一轮收尾跑通 `scripts/verify-all.ps1`（`PASS=13 FAIL=0 SKIP=0`, exit `0`）并在**本地（32G 内存）拉起全套 Docker 服务**供用户多浏览器窗口多账号实测。

---

## 0. 用户目标（一句话）与分轮总览

**以后在 c-p 里，任何人说一句话「我要做 X」，AI 就把活拆成目标 + 任务图 + 截止 + 负责人 + 验收标准；该人做的分给人，能在云电脑里干的 AI 直接并行干完交出成品（轻量 `.txt` / `.md` / `.html` / `.svg` 或可选 `.png`），只能用本机软件的在后期交给装在员工电脑上的「本机 Harness」干完传回空间；负责人点「通过」才算完，并可自动唤醒下游 AI 任务继续接力；谁在干什么进度一眼看得见；干完一单可以存成模板、下次更快。**

### 图 0 · 参考截图：运行位置有「在云端运行 / 在本地电脑运行」两项（第三阶段 W9 落地）

![运行位置选择：在云端运行 / 在本地电脑运行](./28-assets/runtime-selector-cloud-vs-local.png)

> 运行位置选择保留两项 —— 「在云端运行」/「在本地电脑运行」；选本地只允许在桌面端（Web 端诚实提示需在桌面端使用）。名字、图标、界面全部使用自有设计语言（白皮书 09）。

### 图 1 · 总流程：一句话 → 多 AI 并行干完 → 人验收 → 自动接力 → 沉淀模板

```mermaid
flowchart TD
    A["人说一句话：我要做 X（或套模板起手）"] --> B["AI 拆解：目标 + 任务图（含截止、负责人、验收标准、谁来做）"]
    B --> C["改前 / 改后确认卡 → 人点「同意」"]
    C --> D["任务图（看板 / 连线图 / 列表 / 团队进度 同一份数据）"]
    D --> E{"这条任务谁来干？"}
    E -->|"A 类：AI 来做（云电脑）"| F["单条启动或整目标一键开跑 → Harness 并发池（默认 3，超额排队，可停止/重试）"]
    E -->|"B 类：AI 先打底，我来收尾"| G["AI 产出脚本/提纲/清单半成品挂交付物，状态不变，人来收尾"]
    E -->|"C 类：我来做"| H["人工完成并提交交付物"]
    F --> I["轻成品：TXT / MD / HTML / SVG（可选 PNG）→ 存回空间（保 origin_id）→ 挂任务交付物"]
    G --> I
    H --> I
    I --> J{"负责人验收"}
    J -->|"通过"| K["任务完成 → 自动解锁下游；目标开「自动接力」时非阻塞唤醒下游 AI 任务"]
    J -->|"打回 + 意见"| F
    K --> L["进度：按人看 + 我的筛选 + 到期提醒 + 多窗口静默刷新"]
    K --> M["干完一单 → 存成模板（每空间最多 5 个）"]
    M -.->|"下次套用"| B
```

### 图 2 · 两种运行位置：云电脑（第一轮）vs 本机 Harness（第三阶段 W9）

```mermaid
flowchart LR
    U["用户 / 员工"] -->|"☁️ 在云端运行（第一轮打通）"| C["云电脑 Harness（服务沙盒 + 并发池）"]
    U -->|"💻 在本地电脑运行（第三阶段 W9）"| L["本机 Harness（装在员工电脑上）"]
    C --> C1["云电脑能干的：TXT / MD / HTML / SVG 简图 / 报告 / 方案 / 表格"]
    L --> L1["本机能干的：剪映 / PS / ffmpeg / 本机脚本 / 授权文件夹"]
    C1 --> S["存回空间（权限 / 版本 / origin_id / 审计）"]
    L1 -->|"上传回空间（走底座上传接口）"| S
    S --> T["挂到任务交付物 → 人验收"]
```

### 图 3 · 一条任务的一生（沿用现有 5 个状态，不新造）

```mermaid
stateDiagram-v2
    state "待办 todo" as todo
    state "进行中 in_progress" as in_progress
    state "等确认 waiting_approval" as waiting_approval
    state "完成 done" as done
    state "阻塞 blocked" as blocked
    [*] --> todo
    todo --> in_progress: 开始干（人 / AI 入池执行）
    in_progress --> waiting_approval: 交出成品，等验收
    waiting_approval --> done: 负责人点「通过」（解锁下游并可自动接力）
    waiting_approval --> in_progress: 打回 + 修改意见（可让 AI 重跑）
    in_progress --> blocked: 缺材料 / 等上游
    blocked --> in_progress: 条件恢复
    done --> [*]
```

### 图 4 · 清晰分轮施工图（严禁跨轮混做）

```mermaid
flowchart TD
    subgraph R1["第一轮 · 马上做（核心大流程全打通 + 本地 32G 多账号实测）"]
        W0["W0 开工清障：28/29 定稿 + 26/27 本地安全 commit + 清垃圾"] --> W1["W1 核心：AI 真干活 + 并发池 + 停止/重试 + 自动接力 + 轻成品 + 验收"]
        W1 --> W26["W2 / W3 / W5 / W6（27 号已落地，本轮与 W1 联调核销）"]
        W26 --> W4["W4 补漏：我的筛选 + worker 到期/逾期提醒 + 团队进度接 W1"]
        W4 --> W7["W7 流程模板（每空间最多 5 个，内置 2 个）"]
        W7 --> W8["W8 MCP 连接器（外部工作台领任务 + 交成品 + 报进度）"]
        W8 --> W10["W10 外部通道同步卡片与签名回调闭环"]
        W10 --> Z1["第一轮收尾：verify-all.ps1 exit 0 + 本地 Docker 拉起多账号亲测"]
    end

    subgraph R2["第二轮 · 下一阶段（本轮不动）"]
        W11["W11 企业治理 4 项（空间 Fork / Webhook / 离职交接 / 部门群体页）"] --> W12["W12 底座 8 个老 AI 服务搬家至 Harness + P4 生态"]
    end

    subgraph R3["第三阶段 · 后期大件（前两轮不做）"]
        W9["W9 桌面端 + 本机 Harness（剪映 / PS / ffmpeg）"]
    end

    Z1 -.->|"第一轮本地验收满意后开启"| R2
    R2 -.->|"另行拍板开启"| R3
```

| 阶段 | 包含范围 | 一句话定位 | 本轮是否执行 |
| --- | --- | --- | --- |
| **第一轮** | `W0`、`W1`、`W2/W3/W5/W6 联调`、`W4 补漏`、`W7`、`W8`、`W10` | **核心大流程 100% 闭环 + 本地 32G 全栈拉起多账号实测** | **是（立即执行）** |
| **第二轮** | `W11`、`W12` | **大企业治理 4 项 + 底座 8 个老 AI 服务搬家 + P4 生态** | **否（本轮不混做）** |
| **第三阶段** | `W9` | **桌面端 + 本机 Harness（操控本机软件）** | **否（后期大件）** |

---

## 1. 项目一句话与三层边界

**一句话**：GitHub 式的企业知识云盘底座（`kernel/`）+ 独立 Agent Harness（`harness/`）+ 独立行业业务服务（`business-services/<id>/`）+ 统一工作台（`web-console/`）+ 桌面端（`desktop/`）。

| 层 | 目录 | 管什么 |
| --- | --- | --- |
| 底座 Kernel | `kernel/` | 唯一数据 / 权限真相源：租户、空间、ACL、配额、`origin_id` 血缘、只增审计、检索 / Wiki、MCP、隐私出口闸门、模型管理台、协作任务真相源与模板 |
| Agent Harness | `harness/` | 模型调用、LangGraph 协作运行（拆解 / 进度报告 / 高危动作确认 / **第一轮新增：任务执行 `task_execute` 与并发池**）、进度事件 SSE、轻成品生成；只经 HTTP 调 Kernel |
| 业务服务 | `business-services/massage_store/` | 按摩门店样板（独立库 / 页面 / 迁移），不许写回底座 |
| 工作台 | `web-console/` | Next.js；协作空间四视图（连线图/看板/列表/团队进度）、群聊、多标签预览工作台、统一输入框、进度卡、模板面板 |
| 桌面端 | `desktop/src-tauri/` | Tauri 壳 + 本地同步窗口 + 只读目录安全桥（完整本机 Harness 归第三阶段 W9） |
| 外部接线 | `integrations/` | 飞书 / 个人微信通道与协作卡片签名回调适配；WorkBuddy 连接器 |

**红线（详见白皮书 04，一个字都不能破）**：ACL 在 SQL 层、撤权瞬时失效；外部 Agent Token 三重校验（Web 真人操作按开发 26 规则不加多余机器委托门槛）；隐私出口闸门（`disabled` / `local_only` / 混合最严，由底座把关）；`origin_id` 不可变 + 版本可回溯；Append-Only 双署名审计；三层隔离（kernel 不 import harness/biz、无行业词、删 biz 与 harness 后 kernel 仍过测）；`personal` 永久隔离；密钥与 SSRF；`admin.models.manage` / `admin.rbac.manage` 永不下放；白盒优先。

---

## 2. 现状核对（2027-01-01 19:18 实测基线，以代码为准）

### 2.1 已完成并已锁死的能力（13 档 `verify-all.ps1` 全绿：`PASS=13 FAIL=0 SKIP=0`, exit `0`）

- **开发 26（认证门禁简化，阶段 A–F + §7.4 独立复核补漏）**：已全部落地工作区并随全仓回归测绿（唯一内部服务凭证 `INTERNAL_SERVICE_TOKEN` + `X-Service-Token`、删飞书 OAuth 双轨、Web 聊天免多余委托、`AgentToken.token_kind` 严格不可变、`/internal/biz/context` 单次往返、`dh_jwt` 收口 `api.ts`）。待 W0 做本地安全 commit。
- **开发 27（原视频交互与契约补齐，对应原 28 号的 W2 / W3 / W4部分 / W5 / W6）**：已全部落地并锁进 [`25-feature-locks.md`](./25-feature-locks.md)（Kernel `280 passed`、Harness `51 passed`、业务 `10 passed`、`web-console` `248 passed`、`test_collab_card_sync.py` `3 passed`）：
  - **W2 已落地**：`collab_goals.goal_type` + `acceptance_criteria`、`collab_tasks.step_code` + `skill_package_id`（迁移 `20270106_collab_step_skill`）、`GoalOverviewCard.tsx`、弹窗与三视图展示；
  - **W3 已落地**：步骤边界自动插话（`_drain_step_steering`）、结束后 FIFO 自动续跑（`_maybe_auto_continue_queue`）、排队/插话单条切换、真实 Token 用量与诚实费用（迁移 `0003_harness_run_meta_usage`）、进度卡「第 N 次执行」角标与显式托管档位、输入框截图裁剪（`ScreenshotCropModal.tsx`）；
  - **W4 部分已落地**：团队全局按人进度板（`TeamProgressView.tsx` + `GET /collab/team-progress` + `GET /api/harness/runs` 实时 ACL，严格隔离个人私有盘）；
  - **W5 已落地**：高危外部动作显式确认闸门（`STEP_PREPARE_ACTION_GATE` / 纯同步 `STEP_AWAIT_ACTION_GATE` / `STEP_EXECUTE_ACTION_GATE`、`ActionGateCard.tsx`、`action_gate_card`）、工具准备状态条（`GET /collab/tools` + `_emit_tools_ready`）；
  - **W6 已落地**：悬浮语音胶囊（`FloatingVoiceCapsule.tsx`）。
  - **外通道基础已落地**：独立签名适配模块 `integrations/hermes-drawer-hub/collab_card_sync.py`（HMAC-SHA256 签名/验签、飞书卡片与微信文本生成）。

### 2.2 第一轮真正还差、必须做完的清单

1. **W1（核心引擎）**：任务的「谁来做 / 轻成品格式 / 交付物 / 验收」、单条启动 + 整目标一键启动 + 并发池（默认 3，可排队/停止/重试）+ 上游通过非阻塞自动接力下游 `cloud_ai` 任务、`task_execute` 执行图与轻成品生成（`.txt`/`.md`/`.html`/`.svg`/可选 `.png`）、多浏览器窗口 4–5 秒静默刷新 —— **核心缺口**。
2. **W2 / W3 / W5 / W6 与 W1 联调核销**：单任务挂载 `+ Skill` 注入 `task_execute`、390px 窄屏体验复查。
3. **W4 补漏**：「我的」快捷筛选（我负责的 / 等我确认的 / 快到期或已逾期）+ 逾期警示徽章 + 复用 `kernel/app/worker.py::_run_scheduled_tick` 实现每日去重到期/逾期提醒 + `TeamProgressView` 接入 W1 运行态。
4. **W7（流程模板）**：`collab_flow_templates` 表、2 个通用内置模板、每空间最多 5 个、空态套用与「存为模板」。
5. **W8（MCP 连接器）**：新增 `collab:task:read` / `collab:task:deliver` 权限 key + 4 个 MCP 工具（`collab_list_my_tasks` / `collab_get_task` / `collab_submit_deliverable` / `collab_report_task_progress`）+ 更新 WorkBuddy / Agent-Kit 文档。
6. **W10（外部通道回调接口闭环）**：Kernel 新增 `POST /api/v1/drawers/{drawer_id}/collab/external-callback`（验签 + 防重放幂等 + 路由站内提案/动作确认），与 `collab_card_sync.py` 跑通本地端到端单测。
7. **本地 32G 全栈拉起**：`compose.yaml` 放宽 `LLM_TIMEOUT_SECONDS=180` + 并发配置，执行 `docker compose up -d --build` 并交付用户多账号亲测（用户在 Web 模型管理台填入 DeepSeek API Key 即可真跑）。

### 2.3 第二轮与第三阶段（明确不混进第一轮）

- **第二轮（W11 + W12）**：空间级 Fork、外部 Webhook/SSE 事件订阅、员工离职/转岗交接全流程、部门/小组群体管理页；底座 8 个老 AI 服务搬家至 Harness（P1 彻底收尾）+ Hermes 适配器 / BYO / 本地私有模型登记（P4 生态）。
- **第三阶段（W9）**：桌面端 + 本机 Harness（剪映 / PS / ffmpeg / 本机授权目录执行）。

### 2.4 永远不做（白皮书 6.4）

- 不得重新引入 `workspace_mode` / 个人版界面 / 价格规划页 / 三端架构页（`drawer_type="personal"` 保留）；
- 不得把业务词或业务实现写回底座；不得把业务页面打包进底座前端；
- 不得在无确认下改白皮书或削弱现有安全红线与边界测试。

---

## 3. 第一轮施工清单（与 [`29-round1-execution-plan.md`](./29-round1-execution-plan.md) 严格一一对应）

### W0 · 开工清障与本地安全存档

- [x] 核对工作区状态，清掉根目录与 `kernel/` 残留 pytest `tmp*` 垃圾（**不碰白皮书与禁提目录**）。
- [x] 将已 13 档全绿的「开发 26 + 开发 27 + 定稿版 28 + 29 计划」做一次干净的**本地 `git commit`**（`c9db77e`，不 `git push`，跳过 `docs/whitepaper/**` 与 `Kango/`、`vendor/rea/`、`傻瓜要看懂/`、`视频剪辑/`、`*.local.md`、`.env`）。
- [x] 在 `docs/development/29-round1-execution-plan.md` 持续逐项打勾并写入真实命令与测试结果。

### W1 · 核心：AI 真正干活 + 并发池 + 停止/重试 + 自动接力 + 轻成品 + 交付物与验收

**关键规则（已与开发 26 彻底对齐）**
- **权限对齐 26 号**：网页端真人点击单条「让 AI 来做」/「AI 先帮我准备」**直接开跑，不弹多余确认窗、不查后台 `AgentDelegationGrant` 委托表**；底层硬守「实时空间写权限（SQL ACL）+ 空间隐私出口闸门（`disabled` 硬拦 / `local_only` 仅认本地私有模型）」。整目标「一键启动全部就绪 AI 任务」展示极简防误触确认提示。外部 Agent Token 调用仍严格走 `AgentDelegationGrant` 三重校验。
- **并发池与自动接力（方案 A）**：
  - Harness 用 `asyncio.Semaphore(N)` 限制同时运行的任务数（`HARNESS_MAX_CONCURRENT_TASK_RUNS`，默认 `3` 可调），超额先落 `queued` 显示「排队中」；提供 `POST /api/harness/runs/{run_id}/cancel` 停止与失败重试；
  - `task_execute` 使用任务级 `thread_id = "{drawer_id}:{goal_id}:task:{task_id}"`，同目标下多任务真并行，同任务原子 `409` 防重；
  - 每条 `cloud_ai` 干完均停在「等确认」；负责人点「通过」→ Kernel 置 `done` 并解锁下游 → 若目标开启 `auto_relay_enabled` 且 `HARNESS_BASE_URL` 可达，**非阻塞**通知 Harness 将新解锁的 `cloud_ai` 任务入池（Harness 不可达绝不回滚人工验收，保持三层隔离）。
- **轻成品与多窗口体验**：
  - `output_format ∈ {'txt', 'md', 'html', 'svg', 'png'}`，文本模型即可稳定产出 `.txt`/`.md`/`.html`/`.svg` 矢量简图（严格清洗防 XSS）并在右侧多标签工作台秒开预览；配了生图模型也兼容 `.png`；
  - `compose.yaml` 将 `LLM_TIMEOUT_SECONDS` 默认值放宽至 `180`；
  - 前端在存在活跃 AI Run 或停留在团队进度页时，每 4–5 秒静默刷新任务图状态（打开编辑弹窗时暂停覆盖），支持多浏览器窗口多账号实时协作验证。

**落地项**
- [x] Kernel 迁移 `20270107_collab_task_exec.py`（revision ≤ 32 字符）+ ORM / Schema / Contracts 同步；
- [x] Kernel 接口：`PATCH /tasks/{id}`、`POST /tasks/{id}/submit-deliverable`、`POST /tasks/{id}/review`、`POST /tasks/{id}/ai-run`、`POST /goals/{id}/ai-run-ready`；
- [x] Harness 迁移 `0004_harness_task_runs.py` + `task_artifacts.py` + `collab_graph.py`（`task_execute` 5 步，保持冻结 10 个 SSE 事件不变）+ `run_manager.py`（并发信号量 / `cancel_run`）+ `POST /api/harness/runs/{run_id}/cancel`；
- [x] 前端：`TaskDetailModal`、`TaskCreateModals`、`GoalOverviewCard`、三视图卡片角标、5 秒静默刷新；
- [x] 最小行为锁：`kernel/tests/test_collab_round1_exec_and_templates.py`、`harness/tests/test_task_execute_runs.py`、`web-console/src/components/__tests__/Round1CollabExec.test.mjs`。

### W2 / W3 / W5 / W6 · 已落地能力核销与 W1 联调

- [x] W2 目标类型/验收标准/步骤编号/任务 `+ Skill` / `GoalOverviewCard`（27 号已落地，本轮联调 `+ Skill` 注入 `task_execute`）
- [x] W3 步骤边界插话/队列自动续跑/真实 Token/第 N 次执行角标/托管档位/截图裁剪（27 号已落地）
- [x] W5 高危动作显式确认闸门 + 工具准备状态条（27 号已落地）
- [x] W6 悬浮语音胶囊（27 号已落地）
- [x] 联调收口：单任务 `+ Skill` 传入 `task_execute` + 窄屏换行布局检查。

### W4 · 进度看得见（补漏）

- [x] 「按人看」团队进度板 `TeamProgressView`（27 号已落地，严禁 `personal` 私有盘进入）
- [x] 「我的」快捷筛选（全部 / 我负责的 / 等我确认的 / 快到期或已逾期）+ 逾期警示标 + `TeamProgressView` 接入 W1 实时任务运行态；
- [x] 到期 / 逾期提醒：`kernel/app/services/collab_due_reminder.py` 接入 `kernel/app/worker.py::_run_scheduled_tick`，按天幂等去重通知负责人与目标 owner；补行为锁。

### W7 · 流程模板（底稿 / 起手式）

- [x] Kernel 迁移 `20270108_collab_flow_tpl.py` 新建 `collab_flow_templates` 表；
- [x] 内置 2 个通用底稿（「经营分析报告」「活动执行方案」，零行业词，首次进入自动幂等 seed）；
- [x] REST CRUD + `POST /templates/{id}/apply`（**硬限制每空间最多 5 个**，超限拒绝并明确提示，`usage_count` 自增）；
- [x] 前端 `FlowTemplatePanel.tsx`：空态套模板预填草稿（可改再建）、已有目标「存为模板」、模板管理弹层；补行为锁。

### W8 · 外部工作台 MCP 连接器（WorkBuddy / 通用 MCP 客户端）

- [x] `kernel/app/services/permission_service.py` 新增可委托 scope：`collab:task:read`、`collab:task:deliver`；
- [x] `kernel/app/api/routes/mcp.py` 新增 4 个工具：`collab_list_my_tasks`、`collab_get_task`、`collab_submit_deliverable`、`collab_report_task_progress`（严格走用户实时 ACL + `AgentDelegationGrant` 空间白名单 + 禁个人盘 + 隐私出口闸门 + 双署名审计）；
- [x] 更新 `integrations/workbuddy-connector/README.md` 与 `agent-kit/SKILL.md`（豆包不支持 MCP 时诚实写明走 `doubao-sync` 半自动）；补行为锁。

### W10 · 外部通道协作卡片同步与签名回调接口

- [x] Kernel 新增 `POST /api/v1/drawers/{drawer_id}/collab/external-callback`（`require_internal_service` + 用户 Bearer + HMAC-SHA256 `COLLAB_EXTERNAL_CALLBACK_SECRET` 验签 + 防重放幂等 + 路由至站内 `decide_proposal` / 高危动作执行）；
- [x] 对接 `integrations/hermes-drawer-hub/collab_card_sync.py` 并补强单测；拔掉外部通道站内 100% 独立运转。

---

## 4. 第二轮（已完成）与第三阶段清单

### 第二轮 · 企业治理与底层架构收尾（2027-01-02 已全部完成，详见 [`30-round2-execution-plan.md`](./30-round2-execution-plan.md) 与 [`25-feature-locks.md`](./25-feature-locks.md)）

#### W11 · 领域补齐（白皮书 P3 四项）
- [x] **空间级 Fork**：`POST /api/v1/drawers/{id}/fork` + `drawer_fork_service.py` 派生新空间（保留不可变 `origin_id` / `parent_asset_id` 血缘、独立配额与 ACL、禁非总监管放宽隐私模式、写 `drawer.fork` 审计）+ 前端 `DrawerWorkspace.tsx` 派生入口。
- [x] **外部业务服务事件订阅**：`external_event_subscriptions` / `external_event_deliveries` 表（`20270109_p3_fork_events`）+ HMAC-SHA256 签名投递、指数退避重试 worker 与 SSE 流（个人盘硬禁发、`disabled` 空间自动脱敏）+ 前端 `AdminBizModulesPanel.tsx` 订阅管理。
- [x] **离职 / 转岗交接全流程**：`POST /api/v1/org/users/{id}/offboard` + `PATCH /api/v1/org/users/{id}/department`（原子封号 + 立即吊销会话/Token/委托/挂载/通道绑定/穿透票据 + 协同空间 owner 移交或解散回收 + 个人盘归档禁 AI 或交接保 `origin_id` + 全程只增审计）+ 前端 `TenantOrgPanel.tsx` 调部门与离职交接弹窗。
- [x] **部门 / 小组群体入口显式化**：`DELETE /api/v1/org/groups/{id}`（同步清理关联 `DrawerGrant`/`CollectionGrant` 与审计）+ 前端 `TenantOrgPanel.tsx` 小组新建/成员编辑/删除 + `DrawerWorkspace.tsx` 个人/部门/小组显式授权。

#### W12 · Harness 独立化残留（P1）+ 生态开放（P4）
- [x] **P1 残留收口**：8 个 AI/运行时模块落入独立 `harness/app/runtime_services/` 并暴露受 `X-Service-Token` 保护的 `/api/harness/internal/*`；Kernel 新增 HTTP-only `harness_bridge.py`（`compose.yaml` 开启 `KERNEL_DELEGATE_LLM_TO_HARNESS=true` 委派推理，同时保留无 `harness/` 独立构建测试通过能力）；`test_biz_boundary.py` 补齐 R5/R6 边界锁。
- [x] **P4 生态开放**：`harness_registrations` 表（`20270110_p4_harness_reg`）+ `/api/v1/harness-registry` 管理接口（BYO 强封顶 `cloud_allowed`、改 `endpoint_url` 自动轮换密钥）+ `internal_harness.py` `X-Harness-Key` 权威隐私出口闸门 + 独立 `harness/adapters/hermes/` 适配器 + `POST /api/v1/byo/chat/completions`（强制 `model_source='external'`）+ 前端 `AdminBizModulesPanel.tsx` Harness 节点管理卡片。
- [x] **全量 13 档验证全绿**：`scripts/verify-all.ps1` 实跑 **`PASS=13 FAIL=0 SKIP=0`，exit `0`**（Kernel `294 passed`、Harness `59 passed`、业务服务 `10 passed`、`web-console` `257 passed`）。

### 第三阶段 · 后期大件（前两轮不做，待整体复盘确认后启动）

#### W9 · 桌面端 + 本机 Harness
- 桌面端「运行位置」下拉切换云电脑 / 本机电脑；首次引导启停本机 Harness、显式选授权目录（禁全盘）、选允许软件；断线显示「等本机上线」（不自动改派云电脑）；首批能力覆盖授权目录读写 + 受控命令 + 上传回空间（剪映 / PS 走本机技能）；依然严守底座隐私出口闸门。

---

## 5. 工程授权与质量硬门禁

1. **可以做**：清理垃圾/重复实现、按步骤小步本地 `git commit`、同步开发文档与契约 schema、补充测试锁。
2. **绝不能动**：`docs/whitepaper/**`（未确认不改不提交）、十条红线、现有安全与边界测试（只准加强不准删弱）、不 `git push`、不动云服务器、不触碰用户本地目录（`Kango/`、`vendor/rea/`、`视频剪辑/`、`傻瓜要看懂/`、`*.local.md`、`.env`）。
3. **第一轮完成标准**：
   - 每步新增最小行为锁并登记至 [`25-feature-locks.md`](./25-feature-locks.md)；
   - 跑通 `scripts/verify-all.ps1` 至 **`PASS=13 FAIL=0 SKIP=0`, exit `0`**；
   - 本地 `docker compose up -d --build` 拉起全套服务并验证全部容器健康与最新迁移，交由用户在本地 32G 机器上用多浏览器窗口多账号 + Web 模型管理台（配置 DeepSeek API Key）亲测。

---

## 6. 执行回执（由执行 AI 填报）

### 第一轮（本轮交付）

| 编号 | 状态（完成 / 未完成 / 跳过） | 证据（命令 / 测试数 / 文件） | 备注 |
| --- | --- | --- | --- |
| W0 开工清障与本地安全 commit | 完成 | 本地提交 `c9db77e`（跳过白皮书与禁提目录，未 push） | 26 + 27 + 28/29 干净存档 |
| W1 AI 真干活 + 并发池 + 接力 + 轻成品 + 验收 | 完成 | `20270107_collab_task_exec.py`、`0004_harness_task_runs.py`、`task_artifacts.py`、`test_collab_round1_exec_and_templates.py`、`test_task_execute_runs.py`（3 passed）、`Round1CollabExec.test.mjs`（3 passed） | 按 26 号网页免多余委托 + 严格隐私闸门；方案 A 非阻塞自动接力 |
| W2 / W3 / W5 / W6 联调收口 | 完成 | `+ Skill` 注入 `step_task_execute`；`CollabTasks.test.mjs` + `VideoParityFeatures.test.mjs` + `Round1CollabExec.test.mjs` 全过 | 27 号能力与 W1 完整联通 |
| W4 补漏（我的筛选 + 到期提醒） | 完成 | `collab_due_reminder.py` 接入 `worker.py`；按 `payload_json.context.dedupe_key` 每日幂等去重；前端 4 个快捷筛选与 `TeamProgressView` 实时运行态 | 真 PG 幂等断言通过 |
| W7 流程模板 | 完成 | `20270108_collab_flow_tpl.py`、2 个通用内置模板、上限 5 个硬拦截、`FlowTemplatePanel.tsx` | 零行业词，支持套用与存为模板 |
| W8 MCP 连接器 | 完成 | `permission_service.py`（`collab:task:read`/`deliver`）、`mcp.py` 4 工具、`integrations/workbuddy-connector/README.md`、`agent-kit/SKILL.md` | 严格走 `AgentDelegationGrant` + 白名单 + 隐私闸门 + 双署名审计 |
| W10 外部通道同步与回调验签 | 完成 | `POST /api/v1/drawers/{drawer_id}/collab/external-callback`（HMAC-SHA256 + Redis 防重放）+ `test_collab_card_sync.py`（4 passed） | 篡改 403 / 重放 409 已锁死 |
| 全量门禁 `verify-all.ps1` | 完成 | exit `0`，**PASS=13 / FAIL=0 / SKIP=0**（Kernel 281 passed、Harness 54 passed、业务服务 10 passed、web-console 251 passed） | 真实测试 PG + Redis 7 全量跑通 |
| 本地 Docker 全栈拉起与健康校验 | 完成 | `docker compose up -d --build` 全套健康；`:8100/healthz`、`:8200/healthz`（`checkpointer=postgres`）、`:8300/healthz`、`:3100` 均 200；Alembic heads `20270108_collab_flow_tpl` / `0004_harness_task_runs` | 原 V2 演示库已无损重命名保留为 `drawer_hub_v2_backup_20261218` |

### 第二轮与第三阶段（本轮不执行）

| 编号 | 排期 | 说明 |
| --- | --- | --- |
| W11 领域补齐（P3 四项） | 第二轮·本轮不做 | 空间 Fork / 外部 Webhook / 离职交接 / 部门群体页 |
| W12 Harness 独立化残留 + P4 生态 | 第二轮·本轮不做 | 底座 8 个老 AI 服务搬家 + Hermes/BYO/私模生态 |
| W9 桌面端 + 本机 Harness | 第三阶段·后期不做 | 保留设计，前两轮不写本机节点执行代码 |

**《白皮书修改提案》**：本轮未修改任何白皮书文件；工作区原有 4 份未确认白皮书变更保持原样未暂存。

**《遗留与风险》**：
- 自动化测试中的大模型调用使用确定性 mock；**真实 DeepSeek v1 模型端到端产出质量与耗时**需你在本地 `http://127.0.0.1:3100`「模型管理台」填入 API Key 后用多浏览器窗口实测验证；
- `c-p-db-1` 原有 2026-12-18 的旧 V2 库（`0015_native_memory`）已无损保留为 `drawer_hub_v2_backup_20261218`，当前运行的 `drawer_hub` 为干净 V3 库；
- 桌面端 `desktop/src-tauri` Cargo 单测因离线无 crate 缓存仍未运行，留待第三阶段 W9 一并验证。

---

## 附 · 技术锚点（改前必查）

| 模块 | 文件位置 |
| --- | --- |
| 协作模型与迁移 | `kernel/app/models/collab.py`、`kernel/alembic/versions/`（当前 head `20270106_collab_step_skill`；第一轮新增 `20270107_collab_task_exec`、`20270108_collab_flow_tpl`） |
| 协作路由与服务 | `kernel/app/api/routes/collab.py`、`kernel/app/services/collab_service.py`、`kernel/app/worker.py` |
| 委托权限与 MCP | `kernel/app/services/permission_service.py`（`AGENT_CAPABILITY_SCOPES`）、`kernel/app/api/routes/mcp.py`（`MCP_TOOLS`） |
| Harness 执行图与迁移 | `harness/app/{collab_graph,run_manager,run_store,schemas,config,models,kernel_client}.py`、`harness/alembic/versions/`（当前 head `0003_harness_run_meta_usage`；第一轮新增 `0004_harness_task_runs`） |
| 前端协作与通用组件 | `web-console/src/components/collab-tasks/`、`composer/`、`run-progress/`、`preview/`、`space-chat/`、`web-console/src/lib/{collab-tasks-api,space-chat-api}.ts` |
| 外部连接器与通道 | `integrations/workbuddy-connector/README.md`、`agent-kit/SKILL.md`、`integrations/hermes-drawer-hub/collab_card_sync.py` |
| 契约与门禁 | `contracts/{collab-goal-task.schema.json,space-chat.schema.json,collab-contracts-spec.md}`、`scripts/verify-all.ps1`、`docs/development/25-feature-locks.md` |
| 背景档案 | [`26-auth-gate-simplification-discussion.md`](./26-auth-gate-simplification-discussion.md)、[`27-video-feature-progress-and-handover.md`](./27-video-feature-progress-and-handover.md)、[`29-round1-execution-plan.md`](./29-round1-execution-plan.md)、`Kango/01-plain-guide-and-decisions.md` |
