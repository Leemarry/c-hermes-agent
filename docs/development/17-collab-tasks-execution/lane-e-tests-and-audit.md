# Lane E · 安全红线、契约校验与端到端测试（独立挑刺位）交接指令

> 指向总纲：[README.md](./README.md) ｜ 契约标准：[01-contracts-spec.md](./01-contracts-spec.md)
> 角色：**独立质量与安全挑刺官**。写可真实拦截 Bug 与越权的自动化测试（禁止空壳 `assert True` / 只测 Mock 恒真！），并在收尾阶段列出其他 4 条泳道的真实缺陷与返工建议。

## 1. 给 AI E 的可直接复制开场提示词

```text
你是五会话并行开发中的【Lane E · 安全红线、契约与测试】。
请先完整阅读 docs/development/17-collab-tasks-execution/README.md、01-contracts-spec.md 和本文件 lane-e-tests-and-audit.md。
只在你自己的独立 git worktree 分支中施工；严禁修改业务实现代码（除非只加测试 fixture），严禁削弱任何现有安全或边界测试，严禁修改 docs/whitepaper/。
测试数据库只允许连库名含 test 的专用库；写不出的真实联调项必须如实标 SKIPPED，禁止假通过。
每完成一项打钩 [x]，收尾前把实际执行结果和「发现其他泳道的缺陷/返工清单」填进第 5、6 节。
```

## 2. 目录边界
- **可改白名单**：`kernel/tests/test_collab_security_e2e.py`、`harness/tests/test_langgraph_checkpoint_e2e.py`、`web-console/src/components/__tests__/CollabContractAndSafety.test.mjs`、本文件 `lane-e-tests-and-audit.md`
- **禁改黑名单**：任何产品业务源码（`kernel/app/`、`harness/app/`、`web-console/src/components/*.tsx`、`business-services/`、`docs/whitepaper/`）、现有边界测试（只准加强不准删改）

## 3. 测试打钩清单（每条必须真实断言失败路径）
- [x] **契约一致性校验**：对比 `01-contracts-spec.md` 与 `contracts/*.schema.json` 及 A/B/C/D 代码中的字段名/状态枚举/SSE 事件名（自动列出偏差）
  - `kernel/tests/test_collab_security_e2e.py` 4 个静态门禁（契约枚举完整、5 份 `contracts/*.schema.json` 与 kernel/harness/web-console 字段/枚举/路由/SSE 对照并自动列偏差、kernel 零 `langgraph`/harness 依赖、现有边界测试未削弱）+ `CollabContractAndSafety.test.mjs` 的契约/SSE/证据分级/inbox/API 路径/确认卡文案检查。已在「Lane A `c3eae76` + Lane B 最新工作区 + Lane C `0caefee` + Lane D 最新工作区」合并副本真实运行通过。
- [x] **权限与隔离红线**：非空间成员访问目标/任务/提案/群消息返回 403；踢出成员/调离部门/停用账号后下一次请求立刻 403；`drawer_type='personal'` 创建任务或群聊必被拒
  - `test_collab_security_e2e.py` 的 `live_db` DB 集成用例（`live_db` 强制库名含 `_test`/`-test` 且 TCP 可达，否则 skip）：ACL 非成员 403 / 踢人 / 停用账号 / personal 抽屉拒建目标·提案·群聊并验 DB 零行；部门调离即 403。**已连接本机临时 PostgreSQL 16.4 专用测试库 `drawer_hub_test` 真实跑通（无 skip）**。
- [x] **隐私出口闸门**：`disabled` 空间正文绝不返回给 Agent/LangGraph；`local_only` 拒绝外部云端模型；混合空间按最严模式降级
  - Kernel 侧经 `/api/v1/internal/harness/search` 验证 `disabled`、`local_only`（外部模型 vs kernel 默认 `is_local_private=True` 模型）、混合 `drawer_id=None` 降级 `cloud_allowed`，**真库已跑通**；Harness 侧 T3 真实驱动 `build_collab_graph`，隐私闸门返回 `privacy_blocked` 时 run failed、不调用 LLM、零写入，**已跑通**。
- [x] **DAG 防环路与下游解锁幂等**：A→B→A 必被拒；跨 `drawer_id` / `goal_id` 连边必被拒；上游置 `done` 两次只产生一条解锁事件
  - 已真库跑通：拒重复/自环/环/跨 goal/跨 drawer、`expected_version` 409、U→V 解锁幂等（`event_deliveries` 去重 + payload 幂等键 `unblock:{to}:{from}`）、A/B 同指 C 全 done 才解锁、删边删任务生效。
- [x] **计划提案过期作废与双署名审计**：`expires_at` 已过期后调用 `decide(approve)` 必返回 `409 Conflict` 且原任务字段未变；合法 `approve` 后 `audit_logs` 含 `actor_user_id` + `agent_token_id` + `delegation_grant_id`
  - 已真库跑通：Agent Token 未 Web 确认委托 403 / 自批 403 / 确认后可写且审计三要素齐全 / 撤销即 403；提案过期 approve 409 且任务/版本不变且 status=expired、同 `idempotency_key` 幂等返回同提案、合法 approve 应用 `changes_json` 且审计三要素齐全、重复 decide 409。
- [x] **`LangGraph` 检查点重启恢复与防重**：`interrupt()` 暂停后销毁实例模拟重启，用 `Command(resume=...)` 恢复；断言写接口调用次数 = `1`（无重复写入）
  - `test_langgraph_checkpoint_e2e.py` 9 项全部真实跑通（0 skip）：T1/T2/T3 用 Lane B 真实 `create_app` + `MemoryRunStore` + `InMemorySaver` 驱动真实 `build_collab_graph`；T4 **使用真实 `AsyncPostgresSaver` + 专用测试库 `drawer_hub_test`**：连接 1 跑图到 `interrupt()`、关闭连接池、全新连接 2 + 全新 compile 图仅从 PostgreSQL 检查点恢复，全程 `create_proposal` 1 次 / `decide` 1 次 / `upload_asset` 1 次、写序列恰为 `create_proposal → decide_proposal → upload_asset → post_chat_message`。
  - 修正点（仅测试文件）：Windows 默认 `ProactorEventLoop` 下 psycopg 异步会报 `InterfaceError: Psycopg cannot use the 'ProactorEventLoop' ...`，T4 已改为在 Windows 临时切换 `WindowsSelectorEventLoopPolicy` + `asyncio.run(...)` 真实连接 PostgreSQL，结束后恢复原 policy。
- [x] **前端安全与边界回归**：扫描新增前端代码确保无 `dangerouslySetInnerHTML`、无第三方竞品品牌词、无外网 CDN 脚本；跑 `kernel/tests/test_biz_boundary.py` 与前端 `BizBoundary.test.mjs`（确认 `kernel/` 零 `langgraph` / `harness` / 行业词依赖）
  - `CollabContractAndSafety.test.mjs` 11 项全过（产物落盘、剥注释禁 `dangerouslySetInnerHTML/.innerHTML=/eval/new Function/document.write`、iframe 必须 `sandbox`+`srcDoc` 且禁 allow-scripts+allow-same-origin、禁外网 CDN、禁竞品品牌/卡通动物 emoji、契约枚举/SSE/证据分级/inbox/API 路径/确认卡文案、站内轻群聊 6 项边界、依赖 `@xyflow/react`+`@dagrejs/dagre`、`BizBoundary` 未削弱、禁 `langgraph`/`psycopg` 字样、扫描范围非空）。
  - 最新合并快照：`test_biz_boundary.py` 全过（并入 kernel 39 passed 套件）；`BizBoundary.test.mjs` 全过（并入前端 85/85）。

## 4. 契约异议 / 发现的跨泳道缺陷

> 最终核查快照：2027-01-01 约 01:35–01:42。kernel = Lane A `c3eae76`（`collab_service.py` SHA256 前缀 `7EE019EDD2`）；harness = Lane B 最新工作区；web-console = Lane C `0caefee` + 未提交改动 + Lane D 最新工作区。真实数据库验证使用临时本地 PostgreSQL 16.4 + pg_trgm + pgvector 0.8.0，专用测试库 `drawer_hub_test`（127.0.0.1:5433），未触碰任何非 test 库。

### 4.1 待返工缺陷（活跃）

1. **A-1（Lane A，已实证暴露，高优先级）DB 集成测试在干净测试库上 2/3 失败：假设存在未播种的 `lisi` 用户**
   - 位置：`kernel/tests/test_collab_api_integration.py:119`（`login_user(client, 'lisi', 'User@123456')`）与 `:540`；但 `kernel/app/services/bootstrap_service.py` 只播种 `admin` / `subadmin` / `zhangsan`，没有 `lisi`；`conftest.py:28-34` 每个用例都 `DROP SCHEMA public CASCADE` 后重新迁移并只调用 `bootstrap_initial_data`。
   - 实测复现（干净 `drawer_hub_test`）：`pytest tests/test_collab_api_integration.py -q` → **1 passed, 2 failed**：
     - `test_collab_full_lifecycle_dag_unlock_proposals_and_space_chat`：`login_user('lisi')` 返回 401 `{"detail":"用户名或密码错误"}`；
     - `test_collab_realtime_acl_revocation_and_privacy_exit_gate`：同一处 401；
     - `test_collab_migration_schema_parity_downgrade_upgrade_and_append_only` 通过。
   - 风险：这是 Lane A 自己交付的 DB 集成套件，目前无法在干净 `*_test` 库全绿（此前无 PG 时只是 3 errors，掩盖了该缺陷）。
   - 建议：在这两个用例里通过 admin API/ORM fixture 显式创建 `lisi`（例如 `User(username='lisi', ...)` + `hash_password('User@123456')` 或注册接口），不要依赖 bootstrap 未承诺的种子；同时给 `db_session_factory` 加与 `live_db` 相同的可达性 skip 门禁，避免无 PG 时以 error 刷屏。
2. **A-2（Lane A，低风险）提案幂等键为全局唯一，未按租户隔离**
   - 位置：`kernel/app/models/collab.py:96`（`UniqueConstraint('idempotency_key', name='uq_plan_change_proposals_idempotency_key')`）及迁移 `20270101_collab_tasks_chat.py:105`。
   - 风险：不同租户撞同一 `idempotency_key` 会返回 409/串用幂等语义。
   - 建议：后续迁移改为复合唯一 `(tenant_id, idempotency_key)`。
3. **B-1（Lane B，高风险）Postgres checkpointer 打开失败时静默回退 InMemorySaver**
   - 位置：`harness/app/main.py:47-66`（`except Exception` 仅 `logger.warning('LangGraph Postgres checkpointer unavailable (%s); falling back to in-memory')`，随后 `app.state.checkpointer = InMemorySaver()`）。
   - 复现/风险：生产环境 `HARNESS_DATABASE_URL` 配置错/库不可达时服务照常起，但重启后所有 `interrupt()` 中 run 的检查点丢失，重启恢复与防重保证静默失效，只留一条 warning。额外实测：psycopg 异步在 Windows 默认 `ProactorEventLoop` 下会报 `InterfaceError: Psycopg cannot use the 'ProactorEventLoop' to run in async mode`——若服务在 Windows 默认 Proactor 事件循环下启动，会直接触发该回退，真实 Postgres 检查点从不启用。
   - 建议：生产 fail-fast（默认启动失败）或显式开关 `HARNESS_ALLOW_INMEMORY_CHECKPOINTER=1` 才允许回退；`/healthz` 暴露 checkpointer 类型（postgres / inmemory）供探活告警；Windows 启动路径确认事件循环策略。
4. **D-1（Lane D，低风险）`/events` 路径注释仍写「暂定待与 Lane B 确认」**
   - 位置：`web-console/src/lib/space-chat-api.ts:129`（注释 `§4.3 ... 暂定 /events，待统筹与 Lane B 确认`）。
   - 现状：Lane B 已实现 `GET /api/harness/runs/{run_id}/events`，路径已落实；建议删除「暂定」表述避免误导。
5. **D-2（Lane D，中风险 UX/流程断点）提案 decide 409（过期）后不通知 Harness，run 悬停 `awaiting_approval`**
   - 位置：`web-console/src/lib/space-chat-api.ts:253-268`（`decideProposalAndResume` 先 `decideProposal`，抛错即退出，不调用 `resumeHarnessRun`）。
   - 风险：提案过期后用户在聊天里点通过，Kernel 返回 409，Harness 侧 run 仍停在 `awaiting_approval`，前端只显示错误、没有收尾/取消动作。
   - 建议：遇 409 也调用 resume（带拒绝/取消动作或新增过期结束事件）关闭 run，并在 UI 提示「提案已过期」；或提供取消 run 入口。

### 4.2 已修复 / 已确认关闭的问题（留痕）

- **C-1（Lane C，已修复）提案接口尾斜杠**：此前 `collab-tasks-api.ts:259-260` 请求 `"/proposals/"`；Lane C 在提交 `0caefee` 中改为 `"/proposals"`（现 `collab-tasks-api.ts:265-266`，无尾斜杠），最新前端测试 85/85 通过。
- **A-3**：Lane A 早期提交前快照中 `GET /chat/messages` 引用未定义 `body`（NameError→500）；`d8f4607` 及后续已修复，最终 `c3eae76` 真库跑通我的群聊测试。
- **D-3**：Lane D 01:15 快照中 `SpaceChatAndProgress.test.mjs` 引用未定义 `brandPattern`（ReferenceError）；对方已修复，最新前端 85/85 通过。

### 4.3 合并与复跑注意（非产品缺陷）

- 合并时 `harness/web-chat/README.md`（Lane D 新增）与 Lane B 的 `harness/web-chat/` 同目录，须保留两者文件，不可整目录覆盖。
- `Copy-Item -Recurse src\app dst\app` 在目标已存在时会嵌套成 `dst\app\app` 且不覆盖旧文件；同步审计副本须先删目标目录再整目录复制（或使用 `src\app\*`）。本轮审计副本已用 robocopy `/MIR`（排除 `.venv`/`__pycache__`）刷新为 Lane A `c3eae76` 与 Lane B 最新工作区，最终数字均来自刷新后的副本。
- 临时 PostgreSQL 16.4 是在本机无 PG 二进制、无 Docker daemon（`com.docker.service=Stopped`）、无管理员权限的前提下，于 WSL Ubuntu-22.04 用户目录临时编译/启动的（含 contrib `pg_trgm` 与 `pgvector 0.8.0`，数据目录在 WSL 家目录，仅监听本机 127.0.0.1:5433）；仅用于本次联调，不随仓库交付，集成 CI 应在正规 PostgreSQL 专用 `*_test` 库复跑。

## 5. 实证验收（严禁虚报）
- 分支 / worktree 路径：分支 `lane-e`，worktree `e:\Amireux\Music\c-p-worktrees\lane-e`，基线 `090ed9d`。
- 改动文件清单（仅白名单 4 个）：
  1. `kernel/tests/test_collab_security_e2e.py`（新）：4 个静态门禁 + 7 个 `live_db` DB 集成测试（库名 `_test`/`-test` 且 TCP 可达才执行）；`_iter_mounted_routes` 递归展开 FastAPI 0.168 惰性 `_IncludedRouter`；支持 `LANE_E_AUDIT_REPO_ROOT` 只读审计；前端路径检查感知前缀拼接；personal 提案请求体补齐为合法完整体。
  2. `harness/tests/test_langgraph_checkpoint_e2e.py`（新）：5 个静态测试 + 3 个内存动态测试（T1/T2/T3）+ 1 个真实 `AsyncPostgresSaver` 检查点测试（T4，Windows 下切 SelectorEventLoop 运行）。
  3. `web-console/src/components/__tests__/CollabContractAndSafety.test.mjs`（新）：11 个 `node:test`（剥注释禁危险 DOM/eval；iframe `sandbox`+`srcDoc` 且禁 allow-scripts+allow-same-origin；禁外网 CDN；禁竞品品牌/卡通动物 emoji；契约枚举/SSE/证据分级/inbox/API 路径/确认卡文案；站内轻群聊 6 项边界；依赖 `@xyflow/react`+`@dagrejs/dagre`；`BizBoundary` 未削弱；禁 `langgraph`/`psycopg`；扫描范围非空）。
  4. `docs/development/17-collab-tasks-execution/lane-e-tests-and-audit.md`（本文件）。
- 实际执行命令与通过/失败/跳过数（2027-01-01 约 01:33–01:42，合并审计副本 `E:\Amireux\Music\c-p\.tmp\audit-merged`，快照：Lane A `c3eae76`、Lane B 最新工作区、Lane C `0caefee`+未提交、Lane D 最新工作区；`$env:TEMP=$env:TMP="E:\Amireux\Music\c-p\.tmp"`、`$env:PYTHONDONTWRITEBYTECODE="1"`、pytest 加 `-p no:cacheprovider`、`DATABASE_URL="postgresql+asyncpg://drawer_hub:drawer_hub_secret@127.0.0.1:5433/drawer_hub_test"`、`HARNESS_TEST_DATABASE_URL="postgresql://drawer_hub:drawer_hub_secret@127.0.0.1:5433/drawer_hub_test"`）：
  - **Kernel（我的文件单跑）**：`python -m pytest tests\test_collab_security_e2e.py -q -p no:cacheprovider` → **11 passed, 0 skipped, 0 failed**（4 静态 + 7 真库集成，约 49s）。
  - **Kernel（我的文件 + 现有边界 + Lane A 单测）**：`python -m pytest tests\test_collab_security_e2e.py tests\test_biz_boundary.py tests\test_collab_unit.py -q -p no:cacheprovider` → **39 passed, 0 skipped, 0 failed**。
  - **Kernel（Lane A 自己的 DB 集成测试）**：干净 `drawer_hub_test` 上 `python -m pytest tests\test_collab_api_integration.py -q -p no:cacheprovider` → **1 passed, 2 failed**（失败原因均为 `login_user('lisi')` 401，见 A-1，非我的文件）。
  - **Harness（我的文件单跑）**：`lane-b\harness\.venv\Scripts\python.exe -m pytest tests\test_langgraph_checkpoint_e2e.py -q -p no:cacheprovider` → **9 passed, 0 skipped, 0 failed**（含 T4 真 `AsyncPostgresSaver`）。
  - **Harness（我的文件 + Lane B 套件）**：`pytest tests\test_collab_runs.py tests\test_langgraph_checkpoint_e2e.py -q -p no:cacheprovider` → **29 passed, 0 skipped, 0 failed**。
  - **Frontend**：`node --test src/components/__tests__/CollabContractAndSafety.test.mjs src/components/__tests__/BizBoundary.test.mjs src/components/__tests__/CollabTasks.test.mjs src/components/__tests__/SpaceChatAndProgress.test.mjs` → **85 tests, 85 pass, 0 fail, 0 skipped**（含我的 11 项）。
  - **SKIPPED 情况**：我的三份测试在本次启用临时 PostgreSQL 专用测试库后 **0 项 SKIPPED**；此前无 PG 时的「4 passed/7 skipped」「8 passed/1 skipped」已作废，不再作为最终结论。

## 6. 价值反思与自检返工（必填）
- **哪些测试真拦住了危险问题？哪些还是纸面检查？**
  - 真跑真验证的：
    - Kernel 7 个真库用例全部通过：ACL 非成员 403/踢人/停用账号/personal 抽屉零写入、部门调离立刻 403、Agent Token 未确认委托 403/自批 403/确认后可写且双署名审计三要素齐全/撤销即 403、DAG 防环与跨 goal/drawer 拒连、`expected_version` 409、解锁幂等（`event_deliveries` + payload 幂等键）、A/B 同指 C 全 done 才解锁、过期提案 approve 409 且任务/版本不变并置 expired、同 `idempotency_key` 幂等回放、合法 approve 原子应用并写审计、重复 decide 409、隐私出口闸门三模式（含混合降级）、站内轻群聊边界。
    - Harness T1–T4 全部通过：T4 真实 `AsyncPostgresSaver` 两次独立连接跨重启恢复，写接口恰 1 次；T1–T3 覆盖 interrupt 暂停/恢复、404/409、SSE seq、inbox 状态机与终态 409、报告自包含与 promoted/cancelled 过滤、隐私 `privacy_blocked` 零写。
    - 审计过程中真抓出：Lane A DB 集成测试在干净库 2/3 失败（A-1，此前因无 PG 显示 3 errors 被掩盖）；Lane C 尾斜杠 C-1（已修复）；Lane B 静默回退 B-1（并实测暴露 Windows Proactor 下 psycopg 不兼容会触发回退）；Lane D D-1/D-2。
  - 仍属静态或环境相关的：
    - 静态门禁（契约/路径/关键词/iframe 安全等）和前端 11 项仍是源码级扫描 + 纯函数契约，不含浏览器真实渲染/iframe 沙箱运行时验证。
    - 本机 PG 是临时在 WSL 构建的 PostgreSQL 16.4 + pgvector 0.8.0 + pg_trgm，验证了真实 PG 行为；集成 CI 仍应在团队标准 PostgreSQL 镜像/专用 `*_test` 库上复跑上述命令（本次结果不代表 MinIO/对象存储等未启用依赖也端到端跑过，`TEST_REAL_MINIO` 未开启，`asset_storage` 仍用内存替身）。
    - 审计副本是并行编辑中的快照，合并最终状态后需再全量复跑。
- **03:40 / 06:00 统筹必须优先打回返工的 Top 3 隐患：**
  1. **Lane A 的 DB 集成套件不能全绿（A-1）+ 幂等键未按租户隔离（A-2）**：干净 `*_test` 库上 2/3 失败（缺失 `lisi` 种子），必须在 Lane A 内修测试 fixture 并重跑全绿；同时建议把 `plan_change_proposals.idempotency_key` 唯一约束改为 `(tenant_id, idempotency_key)`。
  2. **Lane B 静默回退 InMemorySaver（B-1，`harness/app/main.py:47-66`）**：生产配置/连接异常时启动不报错，重启恢复与防重保证悄悄失效；Windows 默认 ProactorEventLoop 下实测 psycopg 异步不可用会直接触发回退。改为默认 fail-fast 或显式环境开关，并在 `/healthz` 暴露 checkpointer 类型。
  3. **Lane D 过期提案流程断点（D-2，`space-chat-api.ts:253-268`）+ 过时 `/events` 注释（D-1）**：Kernel decide 409 后不调用 resume，Harness run 永久停在 `awaiting_approval`；建议 409 时也触发收尾/取消并提示「提案已过期」，同时删除「暂定」注释。Lane C 尾斜杠 C-1 已在 `0caefee` 修复，无需再返工。
