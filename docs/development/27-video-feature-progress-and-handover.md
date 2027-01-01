# 27 · 原视频对标功能进度总览与会话交接单（2027-01-01）

> **用途**：把上一个超长会话中「原演示视频（`Kango/` 拆解档案）逆向复刻 + 协作闭环 + 代码质量门禁 + 测试服部署」的**真实进度**一次性盘清，供下一任 AI 会话零重新摸底直接接棒继续开发。
> **事实来源**：本文每一项状态均直接核对自仓库当前真实源码（`kernel/`、`harness/`、`web-console/`、`business-services/`、`integrations/`、`desktop/`）、`scripts/verify-all.ps1` 实跑结果及测试服活体验证，**不以旧状态文档代替实查**。
> **合规与保密**：本文档不含任何密码、私钥、API Key 或 Token（测试服账号与 SSH 操作只查本机 gitignore 文件 `docs/TEST-ACCOUNTS.local.md` 与 `docs/TEST-SERVER-DEPLOY.local.md`）；正式界面文案与代码严禁出现对标品牌词，视觉统一守 [`docs/whitepaper/09-ui-design-language.md`](../whitepaper/09-ui-design-language.md)。

---

## 1. 一句话现状与工程基线

项目目标：**GitHub 式企业知识云盘底座（`kernel/`）+ 独立 Agent Harness（`harness/`）+ 独立行业业务服务（`business-services/<id>/`）+ 统一工作台（`web-console/`）**。

对照原始演示视频（参考素材全部保存在本地未入库目录 [`Kango/`](../../Kango/README.md)，含 4 张用户重点截图 + 19 张视频关键帧 + 大白话决策稿 [`Kango/01-plain-guide-and-decisions.md`](../../Kango/01-plain-guide-and-decisions.md)），**代码实现与本地 13 档真库回归已对齐完成（2027-01-01 19:18）**：

- **本轮已补齐并测绿的全部原视频功能项**：目标结构化验收标准 + 步骤编号（`2a/2b`）+ 任务级 `+ Skill`、团队全局 AI 伙伴进度视图、高危外部动作显式确认闸门（`action_gate_card` + `interrupt()`）、工具准备状态提示（`本轮有 N 项可调`）、真实 Token 消耗与诚实费用回传、运行中步骤边界自动插话 & 结束自动续跑待发送队列、悬浮语音胶囊、截图裁剪弹窗、运行轮次角标与显式托管档位、桌面端受控只读本地目录桥代码（待离线/联网 `cargo test` 编译核验）、外部通道飞书/微信协作卡片签名适配模块。
- **尚未收口（显式区分，不冒充已完成）**：① 测试服真机大模型全链路 E2E（`P0-2`，需先确认提交并部署开发 26 + 本批改动及迁移 `20270104`–`20270106` / `0003`）；② 桌面端 `desktop/src-tauri` Cargo 编译与单测（当前环境无离线 `tauri` crate 缓存）；③ 路线图长期项（P1 旧 8 服务迁移、P3 空间级 Fork / 外部 Webhook / 离职交接、Playwright 自动点击 E2E）。

### 当前仓库与环境基线（接手必看）

| 维度 | 真实状态（2027-01-01 核对） |
| --- | --- |
| **Git 分支与提交** | `v2-release` @ `12b3fea`（本地有 7 个模块级已提交 commit `de7c96c`..`12b3fea`，**尚未 `git push`**） |
| **工作区未提交改动（重要！）** | ① 另一并行会话刚在工作区落地 **[开发 26 · 认证门禁简化（阶段 A–F）](./26-auth-gate-simplification-discussion.md)**，包含 2 条新 Kernel 迁移（`20270104_drop_identity_oauth_sessions.py`、`20270105_agent_token_kind.py`）、`kernel/app/core/auth_modes.py`、`web-console/src/components/GlobalSearchModal.tsx` 等，**尚未提交、也尚未部署测试服**；<br>② `docs/whitepaper/{02,03,06,07}.md` 有 earlier 待确认修订（`+8/-1` 行），未获用户明确拍板前禁止改动或提交；<br>③ `kernel/` 与仓库根目录残留数十个 pytest 生成的 `tmp*`/8 位随机临时文件（未入库，整理前先核对内容）；<br>④ 禁止提交的本地目录：`Kango/`、`vendor/rea/`（769 MB 完整克隆，非浅克隆）、`傻瓜要看懂/`、`视频剪辑/`、`*.local.md`、`.env` |
| **本地代码门禁** | `scripts/verify-all.ps1` 13 档全绿（2027-01-01 19:18 实跑 **`PASS=13 FAIL=0 SKIP=0`, exit `0`**：Kernel `ruff 0 错` + `280/280` 真 PG/Redis、Harness `51/51` 含真 PG、业务 `10/10` + Vite、web-console `tsc` + `248/248` + `next build` + `verify:build`）；另直跑 `integrations/hermes-drawer-hub/test_collab_card_sync.py` `3 passed`；缺真库时强制 exit `2`（`INCOMPLETE`），详见 [`25-feature-locks.md`](./25-feature-locks.md) |
| **测试服现状** | `https://82.157.113.188/` 已部署 `12b3fea`（10 容器全 `Up` + 宿主机 `drawer-hermes-v3` `active`；Kernel 迁移在 `20270103_collab_task_canvas_pos`，Harness 在 `0002_harness_collab_runs`，按摩门店在 `0001_massage_store`；已按方案 A 对齐 `admin` / `subadmin` / `zhangsan` 3 账号并保留演示数据）。注意：**主前端已切换为 Next.js standalone 容器 `c-p-web:latest`（反代 `web:3000`），不再是旧静态 `./site` 导出** |

---

## 2. 原视频功能逐项核对总表（真实源码口径）

> 状态定义：**已完成** = 主体落地且有自动化测试锁；**部分完成** = 主路径已通但对照原视频仍有明确缺口；**未开始** = 代码中尚无对应实现。

| # | 原视频功能点（参考帧 / 截图） | 归属层 | 当前状态 | 已落地的真实代码与测试锁 | 离原视频 100% 落地还差什么 |
| --- | --- | --- | --- | --- | --- |
| **1** | **协作办公空间入口**（从个人配额划 1G 建空间，内嵌任务/群聊/文件不跳页） | `kernel/` + `web-console/` | **已完成** | `CollabSpaceHub.tsx`、`kernel/app/services/quota_service.py`、`drawers.py`；三页签原地切换 + 独立深链 `/spaces/[id]/{tasks,chat}` | 空间到期自动归档（`drawers.expires_at`，按需再加） |
| **2** | **协作任务依赖图 DAG + 看板 + 列表 + 团队进度视图**（`user_01` / `00:27` / `00:36` / `01:06`） | `kernel/` + `harness/` + `web-console/` | **已完成** | `CollabTasksWorkspace.tsx`、`TaskGraphView.tsx`、`KanbanView.tsx`、`TaskListView.tsx`、`TeamProgressView.tsx`、`TaskDetailModal.tsx`、`AiBreakdownModal.tsx`；已补齐 `step_code` 编号角标、`+ Skill` 挂载（仅同租户已发布技能）、流光活跃连线（遵守 `prefers-reduced-motion`）与 4th tab `团队进度`；锁：`CollabTasks.test.mjs`、`VideoParityFeatures.test.mjs`、`test_collab_api_integration.py`、`test_collab_video_parity.py` | 主观视觉质感可按用户真实浏览反馈持续微调 |
| **3** | **目标概览卡与编号子任务卡**（`02:06` / `02:09`） | `kernel/` + `web-console/` | **已完成** | 迁移 `20270106_collab_step_skill.py`（`goal_type`、`acceptance_criteria`、`step_code`、`skill_package_id`），`GoalOverviewCard.tsx`、`TaskCreateModals.tsx`、`TaskDetailModal.tsx`；契约已同步 `contracts/collab-goal-task.schema.json`；锁：`test_collab_video_parity.py`、`VideoParityFeatures.test.mjs` | 待部署测试服后真实体验验收 |
| **4** | **计划变更提案 Diff 审批卡（含到期作废 + 打回重算）**（`user_03` / `01:00`） | `kernel/` + `harness/` + `web-console/` | **已完成** | `PlanChangeProposalCard.tsx`、`ProposalRefCard.tsx`、`kernel/app/services/collab_service.py`（创建提案自动发 `proposal_card` 到群聊、审批同步卡片状态、到期 409 作废、双署名审计）、`harness/app/collab_graph.py`（LangGraph `interrupt()` + `AsyncPostgresSaver` 断点重启恢复防重，`counter_propose` 自动修订重算，无 `fallback_breakdown` 静默兜底）；锁：`test_collab_runs_postgres.py`、`test_langgraph_checkpoint_e2e.py`、`test_collab_security_e2e.py` | 待在测试服真实大模型浏览器链路走完一遍「`@助手` 拆解 → `我说怎么改` 重算 → `同意` 写回任务图」全流程验证 |
| **5** | **站内轻群聊（绑定空间 + `@助手`/`@成员`/`@文件`/`/进度汇报`/`/技能` + 群内确认卡）**（`02:03`） | `kernel/` + `web-console/` | **已完成** | `SpaceChatWorkspace.tsx`、`SpaceChatPanel.tsx`、`SpaceChatMessageItem.tsx`、`StructuredComposerInput.tsx`、`kernel/app/api/routes/space_chat.py`；已支持 `action_gate_card` 与自适应轮询（活跃 3s / 空闲 8s），契约同步 `contracts/space-chat.schema.json` 与 `contracts/collab-contracts-spec.md`；锁：`SpaceChatAndProgress.test.mjs`、`StructuredComposer.test.mjs`、`test_collab_security_e2e.py` | 多人超大并发场景后续可按需升轻量 SSE |
| **6** | **AI 执行进度卡（分步瀑布流 + 托管标识 + 计时 + 交付自检 + 过程日志 + Evidence 四分级 + 轮次/消耗）**（`user_02` / `00:51`） | `harness/` + `web-console/` | **已完成** | `RunProgressCard.tsx`、`runProgressLogic.ts`、`harness/alembic/versions/0003_harness_run_meta_usage.py`、`harness/app/run_manager.py`；已补齐 `attempt_number`（第 N 次执行）、`hosting_tier` 显式托管档位、工具准备计数、真实 `tokens_in`/`tokens_out` 与诚实费用（单价为 0 时保持 `None`）、`steeringCount`、`pendingActionGate`；锁：`test_video_parity_features.py`、`VideoParityFeatures.test.mjs` | 移动端 390px 实战体验需部署后真机再复查 |
| **7** | **单页交互式 HTML 产物 + 右侧多标签预览工作台**（`00:09` / `01:54` / `02:00`） | `harness/` + `kernel/` + `web-console/` | **已完成** | `PreviewWorkbench.tsx`、`SafeMarkdown.tsx`、`previewLogic.ts`、`harness/app/collab_report.py`；自动生成自包含 HTML 报告并回存空间（保 `origin_id`）且发 `report_card`；右侧多标签工作台支持 MD / HTML / TXT / MP4 / 图片 / PDF 多开、最大化、下载、回存空间；HTML 强制 `iframe[sandbox="allow-downloads"]` + `referrerpolicy="no-referrer"` 防 XSS；锁：`PreviewWorkbench.test.mjs`、`CollabContractAndSafety.test.mjs` | 已知 `shortcut`：MP4/PDF 目前整文件拉 Blob URL，超 200MB 大视频后续需后端 HTTP `Range` 分片 |
| **8** | **待发送消息队列 + 运行中插话（Queue & Steering）**（`user_04` / `00:06` / `01:45`） | `harness/` + `web-console/` | **已完成** | `harness/app/run_store.py`、`collab_graph.py`、`run_manager.py`、`routes/runs.py`（`PATCH /runs/{id}/inbox/{item_id}` 切换 `queue/steer`）；已在 `step_breakdown`/`step_draft_proposal`/`step_progress_report` 边界自动读取注入 `steer`/`promoted` 消息，Run 完成后自动按 FIFO 续跑剩余 `queued` 项（含上限保护 `collab_max_auto_continue`）；前端 `UnifiedComposer.tsx` 开放「排队 / 插话」切换；锁：`test_video_parity_features.py`、`VideoParityFeatures.test.mjs` | 待部署测试服后真实长任务手测体验 |
| **9** | **统一超级输入框（Web 云电脑 + 桌面端本地电脑 + 技能/权限/模型/语音/消耗/截图裁剪）**（`user_05` / `user_06` / `00:06`） | `web-console/` + `desktop/` + `harness/` | **已完成（桌面待编译验证）** | `UnifiedComposer.tsx`、`composerLogic.ts`、`ScreenshotCropModal.tsx`、`harness/app/llm.py`（真实 token 提取 + 诚实费用估算）、`desktop/src-tauri/src/main.rs`（`pick_local_workspace` / `list_local_workspace_files` / `read_local_workspace_file` 单目录只读安全桥 + 防穿越与禁读秘钥段）；Web 端已按 `isDesktopLocalAvailable()` 诚实门控「本地电脑」并接通真实 token/费用显示与截图裁剪；锁：`VideoParityFeatures.test.mjs`、`test_video_parity_features.py` | ① `desktop/src-tauri` Cargo 编译与单测 `local_workspace_blocks_traversal_and_secrets` 待在有 `tauri` crate 缓存/联网环境跑通；② 桌面端「本地写执行」仍需显式目录授权设计与用户确认后再开放 |
| **10** | **团队全局 AI 伙伴进度板（按人看每个员工 + 其 AI 伙伴活跃进度与阻塞）**（用户重点要求） | `kernel/` + `harness/` + `web-console/` | **已完成** | `kernel/app/services/collab_service.py::build_team_progress`、`GET /api/v1/drawers/{drawer_id}/collab/team-progress`、`harness/app/routes/runs.py`（`GET /api/harness/runs` 带实时 Kernel ACL 校验）、`TeamProgressView.tsx`；严格限协作空间、隔离个人私有盘，汇总成员任务、活跃 AI 运行进度与上游阻塞；锁：`test_collab_video_parity.py`、`VideoParityFeatures.test.mjs` | 待部署测试服后多人并发场景实测 |
| **11** | **高危外部动作显式确认闸门**（`01:57`：建群/群发/外发消息前停下等人确认） | `kernel/` + `harness/` + `web-console/` | **已完成** | `harness/app/collab_graph.py`（`mode='action_gate'`，纯同步 `step_await_action_gate` 仅调 `interrupt()`）、`POST /api/harness/runs/{run_id}/action-gate`、`kernel/app/api/routes/collab.py`（`POST /action-gates/execute`，支持 `space_chat_broadcast` / `task_batch_notify` + 实时 ACL + `audit_logs`）、`ActionGateCard.tsx`、`SpaceChatMessageItem.tsx`；锁：`test_video_parity_features.py`、`test_collab_video_parity.py`、`VideoParityFeatures.test.mjs` | 后续若新增外部写动作类型需同步补齐白名单与审计 |
| **12** | **工具准备状态条**（`01:36`：`本轮有 N 项可调`，按授权裁剪） | `harness/` + `kernel/` + `web-console/` | **已完成** | `kernel/app/services/collab_service.py::build_authorized_collab_tools`、`GET /api/v1/drawers/{drawer_id}/collab/tools`（按 `ctx.access.capabilities` + `AgentDelegationGrant` + `ai_privacy_mode` 裁剪）、`harness/app/collab_graph.py::_emit_tools_ready`、`RunProgressCard.tsx`；锁：`test_collab_video_parity.py`、`test_video_parity_features.py`、`VideoParityFeatures.test.mjs` | 待测试服真机验收 |
| **13** | **悬浮语音胶囊**（`01:39`：`正在听你说 · 00:04` / 展开 / 静音 / 挂断） | `web-console/` | **已完成** | `FloatingVoiceCapsule.tsx`、`UnifiedComposer.tsx`（含 `voiceMutedRef` 防止静音误关闭识别、实时计时、展开/静音/挂断、识别文本实时落输入框，严格遵循 UI v4 单蓝线性风）；锁：`VideoParityFeatures.test.mjs` | 需在支持 Web Speech API 的真机浏览器（Chrome/Edge）体验核对 |
| **14** | **行业实时经营大屏**（`01:12` / `01:18`） | `business-services/<id>/` | **已完成样板** | `business-services/massage_store/web/DashboardPage.tsx`（独立 Vite + React 服务，测试服 `/massage/`） | 按摩门店已有经营看板样板；后续若做其他行业（电商/零售等），按 `business-services/_template/` 独立新建，**绝不进底座** |
| **15** | **外部通道适配器同步协作卡片**（飞书 / 个人微信 ↔ 站内提案确认） | `integrations/hermes-drawer-hub/` | **已完成适配层** | 新增可选独立模块 `integrations/hermes-drawer-hub/collab_card_sync.py`（飞书卡片 / 微信文本格式化、HMAC-SHA256 `sign_callback_token` / `verify_callback_token` 时效签名、`forward_signed_callback`）；不改动现有 `feishu_service.py` / `weixin_service.py`；锁：`test_collab_card_sync.py`（`3 passed`） | 尚未接进线上飞书/微信真实 Webhook 回调入口（需配置渠道签名密钥并经用户确认联调） |

### 顺带同步：原视频之外但关联紧的 4 项工程进度

1. **认证门禁简化（开发 26，阶段 A–F）**：另一会话刚在工作区落地并全档测绿（Kernel `279/279`），**未提交、未部署测试服**；部署前必须先提交并执行 2 条新迁移（`20270104_drop_oauth_sessions` → `20270105_agent_token_kind`）。
2. **P1 Harness 彻底独立化收尾**：`kernel/` 内 8 个旧过渡服务（`ask_ai_service`、`steward_runtime_service`、`assistant_jobs`、`runtime_layers` 等）与 `web-console` 旧 `ChatPanel` 仍在服务飞书/微信和旧聊天入口，尚未整迁（见 [`09-handover.md`](./09-handover.md) §1）。
3. **白皮书 4 处修订提案**：`docs/whitepaper/{02,03,06,07}.md`（`+8/-1` 行）已在工作区起草，用户明确要求「看到完整效果后再拍板是否纳入白皮书」，**未经确认不得改写或提交**。
4. **产品演示视频（`视频剪辑/`）**：已产出 6 分钟配音文案（`01`）、分镜脚本（`02`）、生成脚本（`03`）、SRT 字幕（`04`）和 108s 无配音样片，待用户选定 AI 配音方案后合成。

---

## 3. 下一任 AI 接手后的推荐推进顺序（严格先问用户确认再动手）

> 遵守 `AGENTS.md` 硬规则：**先问清本轮要做哪几项 → 给书面计划（改哪些文件、怎么验证、风险）→ 等用户点头再写代码**。

### 第 0 步 · 开工前先收口工作区现状（5 分钟对齐）
1. 核对并向用户确认：工作区里另一会话完成的「开发 26 认证门禁简化」改动是否直接提交并部署到测试服（同步 2 条新迁移至 `20270105_agent_token_kind`）；同时清理 `kernel/` 和根目录残留的 pytest `tmp*` 探针文件。
2. 明确不碰 `docs/whitepaper/` 未确认改动，也不提交 `Kango/`、`vendor/rea/`、`视频剪辑/`、`傻瓜要看懂/`。

### 优先级 P0 · 把已做 70%+ 的原视频核心闭环补成 100% 实证可用
1. **待发送队列 + 自动插话完整闭环**（`harness/app/{collab_graph,run_manager,schemas}.py` + `UnifiedComposer.tsx`）：
   - 在 `step_research` / `step_breakdown` / `step_draft_proposal` 边界读取并注入 `promoted` / `steer` 消息；
   - 当前 Run `completed` 后若 `run_inbox` 仍有 `queued` 条目，自动按 FIFO 启动下一轮或给出清晰续跑机制；
   - 补真 PG 测试锁并登记进 `25-feature-locks.md`。
2. **测试服真实大模型完整闭环 E2E 验收**：
   - 在测试服真实浏览器跑通：`@助手 拆解目标` → 真实 LLM 生成提案并落 `proposal_card` → 点击 `我说怎么改` 修订一轮 → 点击 `同意` 回写任务图 → 完成上游任务自动解锁下游 → 报告生成并在右侧多标签沙箱预览；
   - 用普通员工账号 `zhangsan` 核验只读 / ACL / 隐私拦截。
3. **补齐目标验收标准 + 编号子任务 + 单任务 `+ Skill` + 真实 Token 消耗回传**：
   - `CollabGoal` 补 `goal_type` / `acceptance_criteria`（含 Alembic 迁移并同步 `test_v3_database_baseline.py`）；
   - `CollabTask` 补 `step_code`（如 `2a/2b`）与 `skill_package_id`（可选挂载技能）；
   - Harness `run_finished` / SSE 回传真实 `usage_tokens` 给 `UnifiedComposer` 顶部消耗栏。

### 优先级 P1 · 原视频还没开工的高价值体验项（按需挑着做）
1. **团队全局 AI 伙伴进度板**：协作空间内新增「按人 / 团队进度」视图，展示每个成员的任务 + 其名下活跃 Harness Run 进度 + 阻塞关系（严格过滤 `personal` 私有盘）。
2. **高危外部动作显式确认闸门 + 工具准备状态条**：在 Harness 抽象通用写动作 `interrupt()` 闸门，并把按 `AgentDelegationGrant` 裁剪后的可用工具数推到 `RunProgressCard`。
3. **悬浮语音胶囊**：把 `SpeechRecognition` 升级为带实时计时、静音、展开、挂断的独立悬浮语音条。
4. **画布视觉二次精修**（若用户对当前 `TaskGraphView.tsx` 仍不满意）：参考 `Kango/images/user_01_workflow_dag.jpg` 与 UI 设计系统 v4 打磨卡片层级、流光动效与无限画布手感。

### 优先级 P2 · 长期扩展（按用户节奏排期）
1. **桌面端「本地电脑」模式**（`desktop/src-tauri/` + `UnifiedComposer` 放开 `local` 环境，必须显式目录授权、禁默认全盘放开）；
2. **飞书 / 微信双向同步协作提案卡**（`integrations/hermes-drawer-hub/`）；
3. **P1 Harness 彻底独立化收尾** & **P3 空间级 Fork / 外部 Webhook / 离职交接全流程**；
4. **Playwright/Cypress 自动点击 E2E**（用户已明确拍板：等主要功能全部定型后再引入，现阶段不做）。

---

## 4. 新会话防踩坑必读清单

1. **必读顺序**：[`AGENTS.md`](../../AGENTS.md) → [`docs/whitepaper/README.md`](../whitepaper/README.md) → 本文档（`27`）→ [`25-feature-locks.md`](./25-feature-locks.md) → 涉及原视频细节再看 [`Kango/README.md`](../../Kango/README.md) 与 [`Kango/01-plain-guide-and-decisions.md`](../../Kango/01-plain-guide-and-decisions.md)。
2. **重构/改代码硬门禁（缺真库绝不算过）**：
   - 本地 WSL `Ubuntu-22.04` 已装好用户态 **PostgreSQL 16.4**（`~/lane_e_pg/pgfull/bin/postgres`，含 `pg_trgm` + `pgvector 0.8.0`，端口 `5433`，库 `drawer_hub_test` & `drawer_hub_harness_test`）和 **Redis 7.2.7**（`~/lane_e_redis/bin/redis-server`，支持 Streams；**不要用 `D:\Redis-x64-3.2.100`，3.2 缺 `XADD`**）；
   - 任何新功能验收后必须加最小行为锁并登记到 `docs/development/25-feature-locks.md`；压缩或重构前后必须带真库跑 `scripts/verify-all.ps1` 至 **exit `0`（0 FAIL、0 SKIP）**。
3. **Shell 与编码坑**：
   - 本机是 **Windows PowerShell 5.1**（无 `pwsh`、`&&`、`head`、`rm -rf`）；
   - 新增 Kernel Alembic 迁移时：`alembic_version.version_num` 仅 `varchar(32)`（revision 名 ≤32 字符），且必须同步更新 `kernel/tests/test_v3_database_baseline.py`；
   - 跑 pytest 前务必把 `TEMP/TMP` 指向仓库 `.tmp/pytest`（避免在 `kernel/` 留下成堆 `tmp*` 随机探针文件）。
4. **测试服部署坑**：
   - SSH 私钥与主机信息只查 `docs/TEST-SERVER-DEPLOY.local.md`；三账号对齐密码只查 `docs/TEST-ACCOUNTS.local.md`；
   - 通过 Python `subprocess.run` 给远程 `ssh bash -s` 喂脚本时，**必须传 UTF-8 `bytes`（且转 `\n`）**，不要传 `text=True`（否则 Windows CRLF 会导致 `bash: $'\r': command not found`）；
   - 主前端已改为 Next.js standalone 容器 `c-p-web:latest`（不是旧文档 §4 写的静态 `./site`），更新前端需重建镜像并重启 `web` 容器。
