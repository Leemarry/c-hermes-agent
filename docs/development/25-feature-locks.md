# 功能 → 最小验证脚本台账（代码正确性门禁与功能锁）

> 创建日期：2027-01-01（最近全绿更新：2027-01-01 20:29 +08:00）
> 配套一键回归脚本：[`scripts/verify-all.ps1`](../../scripts/verify-all.ps1)（兼容 Windows PowerShell 5.1 与 PowerShell 7+）
> 范围说明：本文只管**代码层验证门禁**（静态检查、类型/构建、单测、契约校验、真实数据库 + Redis 集成测试）；暂不引入 Playwright/Cypress 浏览器点击 E2E。
> 铁律：重构 / 代码压缩前后必须跑同一组锁；测试变红先查实现，禁止靠删断言、改阈值或放宽 `SKIP` 让结果变绿。

## 1. 一键回归命令与退出码语义

```powershell
# 缺真库时运行（必然非 0，汇总标 INCOMPLETE；严禁当通过）
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\verify-all.ps1

# 带专用 *_test PostgreSQL（含 pg_trgm + vector）+ Redis >= 5.0（支持 Streams）全量运行
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\verify-all.ps1 `
  -DatabaseUrl "postgresql+asyncpg://drawer_hub:<pw>@127.0.0.1:5433/drawer_hub_test" `
  -HarnessDatabaseUrl "postgresql+asyncpg://drawer_hub:<pw>@127.0.0.1:5433/drawer_hub_harness_test" `
  -RedisUrl "redis://127.0.0.1:16379/15"
```

退出码：
- `0` = 全档 `PASS`、0 `FAIL`、0 `SKIP`、真库档位 0 意外 skipped
- `1` = 存在 `FAIL`（或真库档位存在意外 skipped）
- `2` = 无 `FAIL` 但存在 `SKIP` / 缺真库（汇总标 `INCOMPLETE`）

> 数据库与 Redis 红线：
> 1. `scripts/verify-all.ps1` 与测试夹具均强制要求库名以 `_test` 或 `-test` 结尾；
> 2. Harness 测试自动使用 `harness\.venv\Scripts\python.exe`，先执行 `alembic -c alembic.ini upgrade head`，并同时注入 `HARNESS_DATABASE_URL`（asyncpg）与 `HARNESS_TEST_DATABASE_URL`（psycopg `postgresql://`）；
> 3. Redis 必须 `>= 5.0`（支持 Streams 命令 `XADD` / `XGROUP` / `XPENDING`）；本机旧版 Windows Redis 3.2.100 实测返回 `ERR unknown command 'XADD'`，不能用于 `test_assistant_jobs.py`。本机 WSL `Ubuntu-22.04` 已配套 PostgreSQL 16.4（`~/lane_e_pg`）与 Redis 7.2.7（`~/lane_e_redis`）。

## 2. 核心功能锁台账

最近一次全量实跑：**2027-01-01 23:28 (+08:00)**，QA 容器 PostgreSQL `cplead1218-db-1:15433` 的专用测试库 `cp_regression_test` + `drawer_hub_harness_test` 与 Redis `127.0.0.1:16380/15`；`scripts/verify-all.ps1` 共 13 档 **`PASS=13 FAIL=0 SKIP=0`，exit `0`**（Kernel 全量 `286 passed`、Harness 含真 PG `57 passed`、业务服务 `10 passed`、web-console `253 passed`）。

| 功能 | 守它的最小脚本 / 测试文件 | 最小命令 | 最近一次实跑结果（2027-01-01） |
| --- | --- | --- | --- |
| **登录与空间权限**（个人私密抽屉隔离、越权 403、成员踢除瞬时失效、跨租户隔离、RBAC 红线） | `kernel/tests/test_phase1_invariants.py`<br>`kernel/tests/test_v2_tenant_and_agent_isolation.py`<br>`kernel/tests/test_v3_collection_grants.py`<br>`kernel/tests/test_admin_rbac.py`<br>`kernel/tests/test_collab_security_e2e.py`（`test_acl_non_member_kick_deactivate_and_personal_isolation`、`test_department_transfer_revokes_collab_access_immediately`） | `cd kernel; .\.venv\Scripts\python.exe -m pytest tests/test_phase1_invariants.py tests/test_v2_tenant_and_agent_isolation.py tests/test_v3_collection_grants.py tests/test_admin_rbac.py -q`（需 `DATABASE_URL=*_test`） | **PASS**（含在 Kernel 全量 `280/280` 中，0 失败 / 0 跳过） |
| **协作任务三视图**（目标 / 任务 / 连线图 / 看板 / 列表、DAG 防环、下游解锁幂等、画布坐标与迁移） | `kernel/tests/test_collab_unit.py`<br>`kernel/tests/test_collab_api_integration.py`<br>`kernel/tests/test_v3_database_baseline.py`<br>`web-console/src/components/__tests__/CollabTasks.test.mjs`<br>`web-console/src/components/__tests__/CollabContractAndSafety.test.mjs` | `cd kernel; .\.venv\Scripts\python.exe -m pytest tests/test_collab_unit.py tests/test_collab_api_integration.py tests/test_v3_database_baseline.py -q`<br>`cd web-console; node --test src/components/__tests__/CollabTasks.test.mjs src/components/__tests__/CollabContractAndSafety.test.mjs` | **PASS**（Kernel `280/280` + `web-console` `248/248`） |
| **轻群聊 + 提案确认 + 检查点恢复**（@助手、`/进度汇报` 只读、提案 approve/reject/counter_propose、LangGraph 暂停重启恢复防重、SSE 契约） | `kernel/tests/test_collab_security_e2e.py`（DAG 防环、提案过期 409、轻群聊权限与消息契约）<br>`harness/tests/test_collab_runs_postgres.py`（3 条真 PG）<br>`harness/tests/test_langgraph_checkpoint_e2e.py`（`test_langgraph_postgres_checkpointer_resume_across_new_connection_writes_once`）<br>`web-console/src/components/__tests__/SpaceChatAndProgress.test.mjs`<br>`web-console/src/components/__tests__/StructuredComposer.test.mjs` | `cd harness; .\.venv\Scripts\alembic.exe -c alembic.ini upgrade head; .\.venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider`（需 `HARNESS_DATABASE_URL` + `HARNESS_TEST_DATABASE_URL`）<br>`cd web-console; node --test src/components/__tests__/SpaceChatAndProgress.test.mjs src/components/__tests__/StructuredComposer.test.mjs` | **PASS**：Harness `51 passed / 0 failed / 0 skipped`（真 PG 全部跑通）；Kernel + `web-console` 全过 |
| **原视频对标补齐**（目标 `goal_type` + `acceptance_criteria`、任务 `step_code` + 已发布 `+ Skill`、工具准备 `tools_ready`、真实 Token/诚实费用回传、步骤边界插话与队列自动续跑、团队进度视图、高危外部动作确认闸门 `action_gate_card`、悬浮语音胶囊、截图裁剪、桌面端只读工作区安全边界代码） | `kernel/tests/test_collab_video_parity.py`（1 条全链路集成）<br>`harness/tests/test_video_parity_features.py`（3 条：usage/cost、tools_ready+steering+auto_continue、action_gate）<br>`web-console/src/components/__tests__/VideoParityFeatures.test.mjs`（4 条逻辑与 UI v4 守卫）<br>`kernel/tests/test_collab_unit.py`（`20270106_collab_step_skill` 迁移与索引 DDL 校验）<br>`kernel/tests/test_collab_security_e2e.py`（`contracts/collab-contracts-spec.md` 与 `space-chat.schema.json` 的 `action_gate_card` 一致性） | `cd kernel; .\.venv\Scripts\python.exe -m pytest tests/test_collab_video_parity.py tests/test_collab_unit.py tests/test_collab_security_e2e.py -q`<br>`cd harness; .\.venv\Scripts\python.exe -m pytest tests/test_video_parity_features.py -q -p no:cacheprovider`<br>`cd web-console; node --test src/components/__tests__/VideoParityFeatures.test.mjs` | **PASS**（含在 Kernel `281/281`、Harness `54/54`、`web-console` `251/251` 中；桌面端 `desktop/src-tauri` Cargo 单测因离线无 `tauri` crate 缓存暂未跑） |
| **第一轮全流程闭环（W1 / W4 / W7 / W8 / W10）**（AI 任务执行 `cloud_ai`/`ai_assist`/`human`、轻成品 `.txt`/`.md`/`.html`/`.svg` 防 XSS/`.png`、并发池 `queued` 与 `cancel`、打回重跑与方案 A 非阻塞自动接力、Web 按 26 号免多余委托 + 隐私出口闸门、W4 快捷筛选与按天幂等到期提醒、W7 通用流程模板内置 2 个/每空间上限 5 个、W8 外部 MCP 4 工具严守委托白名单与双署名审计、W10 外通道 HMAC-SHA256 验签与防重放回调） | `kernel/tests/test_collab_round1_exec_and_templates.py`（1 条全链路真库集成）<br>`harness/tests/test_task_execute_runs.py`（3 条：轻成品+SVG 防 XSS、`cloud_ai`/`ai_assist`、`Semaphore` 排队与取消）<br>`web-console/src/components/__tests__/Round1CollabExec.test.mjs`（3 条：执行人/产物标签、W4 快捷筛选、UI v4 与工作流守卫）<br>`integrations/hermes-drawer-hub/test_collab_card_sync.py`（4 条：卡片同步与外通道回调验签）<br>`kernel/tests/test_v3_database_baseline.py`（同步 `20270107_collab_task_exec`、`20270108_collab_flow_tpl` 迁移与外键索引） | `cd kernel; .\.venv\Scripts\python.exe -m pytest tests/test_collab_round1_exec_and_templates.py tests/test_v3_database_baseline.py -q`<br>`cd harness; .\.venv\Scripts\python.exe -m pytest tests/test_task_execute_runs.py -q -p no:cacheprovider`<br>`cd web-console; node --test src/components/__tests__/Round1CollabExec.test.mjs`<br>`cd integrations/hermes-drawer-hub; ..\..\kernel\.venv\Scripts\python.exe -m pytest test_collab_card_sync.py -q` | **PASS**（含在 Kernel `281/281`、Harness `54/54`、`web-console` `251/251` 中；`test_collab_card_sync.py` 独立实跑 `4 passed`） |
| **快问检索排序、完整正文、角标体验、推理预算与紧凑进度条**（跨空间 SQL 关键词命中计数+相似度排序与 900 字窗口摘录、直接命中跳过多余扩词与喂给模型 1000 字完整摘录、单空间会话严格排除多空间会话、前端 `[1]` 角标气泡与编号出处胶囊、Harness `fallback_recent` 隐私兜底+`excerpt` 消费+瞬断 SSL 重试+推理模型 `max_tokens` 截断自动加额重试、看板拖拽至 `done` 自动接力、`RunProgressCard` 紧凑 1 行折叠条） | `kernel/tests/test_search_and_chat_fixes.py`（5 条真库回归）<br>`harness/tests/test_task_execute_runs.py`（6 条：含 `excerpt` 消费、SSL 重试、推理模型 `max_tokens` 自动加额重试）<br>`web-console/src/components/__tests__/ChatUnified.test.mjs`（单空间隔离 + 角标渲染守卫）<br>`web-console/src/components/__tests__/SpaceChatAndProgress.test.mjs`（`compact` 折叠模式 SSR 守卫） | `cd kernel; .\.venv\Scripts\python.exe -m pytest tests/test_search_and_chat_fixes.py -q`（需 `DATABASE_URL=*_test`）<br>`cd harness; .\.venv\Scripts\python.exe -m pytest tests/test_task_execute_runs.py -q -p no:cacheprovider`<br>`cd web-console; node --test src/components/__tests__/ChatUnified.test.mjs src/components/__tests__/SpaceChatAndProgress.test.mjs` | **PASS**（Kernel `5/5` 含在全量 `286/286`、Harness `6/6` 含在全量 `57/57`、`web-console` 含在全量 `253/253`） |
| **右侧多标签预览安全**（MD/HTML/TXT/MP4/IMG/PDF/Binary 识别、`SafeMarkdown` 防 XSS、受限 iframe `sandbox="allow-downloads"`、拦 `javascript:`/`data:`） | `web-console/src/components/__tests__/PreviewWorkbench.test.mjs`<br>`web-console/src/components/__tests__/CollabContractAndSafety.test.mjs` | `cd web-console; node --test src/components/__tests__/PreviewWorkbench.test.mjs src/components/__tests__/CollabContractAndSafety.test.mjs` | **PASS**（含在 `web-console` `248/248` 中） |
| **隐私出口闸门**（`disabled` 禁 AI 读正文、`local_only` 仅认 `is_local_private=True`、混合多空间按最严降级、个人抽屉禁群播报、`denied_privacy` 审计） | `kernel/tests/test_internal_harness_privacy.py`<br>`kernel/tests/test_collab_security_e2e.py::test_privacy_exit_gate_blocks_agent_on_collab_drawers_and_degrades_mixed_query`<br>`kernel/tests/test_insight_service.py::test_privacy_disabled_personal_group_hard_block_and_acl_denied` | `cd kernel; .\.venv\Scripts\python.exe -m pytest tests/test_internal_harness_privacy.py tests/test_insight_service.py tests/test_collab_security_e2e.py -k privacy -q` | **PASS**（含 `test_insight_service.py` 隐私硬拦截全部跑通，Kernel `280/280`） |
| **AI 委托、运行时代理与前后端向导契约**（未勾选 Fail-Closed、禁自改授权、红线权限不可下放、`/runtime` 防伪造模型与超限 422、真实 TS 序列化器联调、双署名审计） | `kernel/tests/test_phase1_invariants.py::test_web_confirmed_ai_delegation_and_conversational_approval`<br>`kernel/tests/test_steward_security.py`<br>`kernel/tests/test_collab_security_e2e.py::test_agent_token_requires_web_confirmed_delegation_and_double_signature`<br>`kernel/tests/test_agents_hub.py`<br>`kernel/tests/test_steward_runtime.py`<br>`kernel/tests/test_wizard_roundtrip.py` | `cd kernel; .\.venv\Scripts\python.exe -m pytest tests/test_steward_security.py tests/test_agents_hub.py tests/test_steward_runtime.py tests/test_wizard_roundtrip.py -q` | **PASS**（含 Node 24 直跑 `web-console/src/components/agentHubLogic.ts` 的全栈联调，Kernel `280/280`） |
| **认证门禁简化**（内部服务单凭证 `X-Service-Token` + CORS 不放行、飞书仅配对码、Web 聊天免多余委托、`AgentToken.token_kind` 严格不可变 + 默认拒绝 `mount_runtime`、`POST /internal/biz/context` 单次往返、`dh_jwt` 只走 `api.ts`） | `kernel/tests/test_auth_gate_simplification.py`<br>`kernel/tests/test_web_chat.py`<br>`kernel/tests/test_steward_routes.py`<br>`kernel/tests/test_steward_security.py`<br>`kernel/tests/test_agents_hub.py`<br>`kernel/tests/test_channel_runtime.py`<br>`kernel/tests/test_v3_database_baseline.py`<br>`business-services/massage_store/tests/test_standalone_app.py`<br>`web-console/src/components/__tests__/Phase2Frontend.test.mjs`<br>`web-console/src/components/__tests__/StewardCenter.test.mjs` | `cd kernel; .\.venv\Scripts\python.exe -m pytest tests/test_auth_gate_simplification.py tests/test_web_chat.py tests/test_steward_routes.py tests/test_steward_security.py -q`（需 `DATABASE_URL=*_test`）<br>`cd business-services/massage_store; ..\..\kernel\.venv\Scripts\python.exe -m pytest tests/test_standalone_app.py -q`<br>`cd web-console; node --test src/components/__tests__/Phase2Frontend.test.mjs src/components/__tests__/StewardCenter.test.mjs` | **PASS**（含在 Kernel 全量 `280/280`、业务服务 `10/10`、web-console `248/248` 中） |
| **定时提醒与 Redis Streams 幂等投递**（重试幂等、崩溃续跑不重复、吊销委托后即时阻断） | `kernel/tests/test_assistant_jobs.py` | `cd kernel; .\.venv\Scripts\python.exe -m pytest tests/test_assistant_jobs.py -q`（需 `DATABASE_URL=*_test` + Redis `>= 5.0`） | **PASS**（5/5 全过，真 Redis 7.2.7 Streams） |
| **三层隔离边界、代码规范与构建单 Router**（R1–R5 防跨层 import 与行业词、Kernel `ruff` 0 错、App Router 运行时仅 1 份） | `kernel/tests/test_biz_boundary.py`<br>`kernel/pyproject.toml`（`ruff check`）<br>`web-console/src/components/__tests__/BizBoundary.test.mjs`<br>`web-console/scripts/verify-build-single-router.mjs`<br>`business-services/massage_store/tests/` | `cd kernel; .\.venv\Scripts\ruff.exe check app tests --statistics --no-cache; .\.venv\Scripts\python.exe -m pytest tests/test_biz_boundary.py -q`<br>`cd web-console; npm run verify:build`<br>`cd business-services/massage_store; ..\..\kernel\.venv\Scripts\python.exe -m pytest tests -q` | **PASS**：Kernel ruff `0 errors`；边界 `6/6`；业务服务 `10/10` + Vite 构建；`web-console` `tsc` / `248/248` / `next build` / `verify:build` 全过 |

> **外部通道补充实跑（不在 `verify-all.ps1` 内）**：
> - Hermes 桥 `integrations/hermes-drawer-hub/test_feishu_service.py` 与 `test_weixin_service.py` 在 WSL Ubuntu 的 Python 3.14 隔离环境（`vendor/hermes-agent` + 官方 `hermes-official-plugins` 的 `feishu`/`weixin` 插件，对应 Dockerfile 依赖）跑出 **20 passed**（含本轮 `X-Service-Token` / `INTERNAL_SERVICE_TOKEN` 改造后的认证、推送与解绑用例）。Windows 原生 Python 因 `socketserver.ThreadingUnixStreamServer` 仅 Unix 可用，不能作为该桥测试环境。
> - 协作卡片签名适配 `integrations/hermes-drawer-hub/test_collab_card_sync.py`（用 `kernel\.venv` 直跑）：**4 passed**（覆盖 HMAC-SHA256 签名校验/篡改拒绝、飞书卡片/微信文本不泄密、提案/高危动作回调路由与拒绝拦截及 Kernel 统一外通道签名回调）。
> - 桌面端受控只读工作区桥 `desktop/src-tauri/src/main.rs::local_workspace_blocks_traversal_and_secrets`：**未运行**（当前环境离线无 `tauri` crate 缓存，未擅自联网下载依赖）。

## 3. 本轮清零记录（2027-01-01，无削弱任何安全红线）

1. **`Kernel ruff 检查`（2,132 errors → `0 errors`）**
   - 保护 `kernel/app/db/session.py` 的副作用导入 `from app.db import tenant_guard  # noqa: E402, F401`（绝不删除，确保 SQLAlchemy 租户隔离监听生效）；
   - 将 `kernel/app/services/governance_service.py` 歧义变量 `l` 改为 `log`，给 `test_assistant_jobs.py` 位于 `pytest_plugins` 后的导入加 `# noqa: E402`，清理 `test_relay_flow.py` 2 处无用局部变量及未用导入；
   - 对 62 个含 `E702` 分号压缩的文件执行 `ruff format --config 'format.quote-style = "preserve"'`，展开为多行规范 Python，其余干净文件未触碰。
2. **4 条代码/测试错位 + 1 条跳过项逐一修通（均为测试落后于在役功能，未改业务逻辑）**
   - `kernel/tests/test_agents_hub.py`：守助手外部通道绑定状态机与非法平台拦 400。因 `5c6cf1c` 正式接入微信并把 `'wechat'` 映射为 `'weixin'`，测试的非法平台样例从 `'wechat'` 改为真正不支持的 `'telegram'`。
   - `kernel/tests/test_channel_e2e_unit.py`：守个人微信私聊 (`weixin_dm`) 三边接线与 `owner_mode`。因 `agents_hub.py` 重构抽出公共函数 `_upsert_dm_pairing`，测试从死盯旧变量名 `wx_owner_mode` 改为校验 `_upsert_dm_pairing`、`owner_mode` 表达式与 `platform='weixin_dm'` 调用。
   - `kernel/tests/test_insight_service.py`：守个人抽屉 `disabled` 隐私硬拦截与禁群播报红线。测试构造 `InsightRule` 时误把登录返回的 `str` 类型 `user['tenant_id']` 直接赋给 `UUID` 字段，被 `tenant_guard.py` 正常拦截；改为 `uuid.UUID(str(...))` 后红线测试真实跑通。
   - `kernel/tests/test_steward_runtime.py`：守 `/runtime` 代理防伪造参数与超限 422。因 `2774dea` 接入 Hermes 完整工具调用时将 `MAX_RUNTIME_MESSAGES` / `MAX_RUNTIME_TOOLS` 合法调高到 `96` / `64`，测试改为直接引用 schema 常量测 `MAX + 1`（97 / 65 / 120001）。
   - `kernel/tests/test_wizard_roundtrip.py`（原唯一 `SKIP`）：守前端真实 TS 序列化器 `agentHubLogic.ts` 到后端 `/wizard` 的全栈契约。旧路径 `'frontend'` 改为 `'web-console'` 后恢复真实运行并通过。
3. **Redis 7.2.7 测试环境补齐**：实证 `D:\Redis-x64-3.2.100` 返回 `ERR unknown command 'XADD'`（3.2 缺 Streams），在 WSL `~/lane_e_redis` 编译 Redis 7.2.7，使 `test_assistant_jobs.py` 全部 5 条测试真实跑通。

## 4. 改代码 / 压缩优化时的最小回归流程

1. 改完代码先跑受影响功能的最小命令（见第 2 节）；
2. 合并或提测前必须带真 PG（`_test` 库）与 Redis `>= 5.0` 跑 `scripts\verify-all.ps1`，确认 **exit `0`**；
3. 遇到 `INCOMPLETE`（exit `2`）或 `FAIL`（exit `1`）不得宣称通过；
4. 若因需求调整导致契约或上限变化，先经用户确认，再同步更新实现、测试与本台账。
