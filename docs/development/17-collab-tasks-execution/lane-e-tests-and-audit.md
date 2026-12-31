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
  - 已落盘并真实运行：`kernel/tests/test_collab_security_e2e.py` 的 4 个静态门禁（契约枚举完整、5 份 `contracts/*.schema.json` 与 kernel/harness/web-console 字段/枚举/路由/SSE 对照并自动列偏差、kernel 零 `langgraph`/harness 依赖、现有边界测试未削弱）+ `web-console/src/components/__tests__/CollabContractAndSafety.test.mjs` 的契约枚举/SSE 事件/证据分级/inbox/API 路径/确认卡文案检查。合并快照下全部通过。
- [x] **权限与隔离红线**：非空间成员访问目标/任务/提案/群消息返回 403；踢出成员/调离部门/停用账号后下一次请求立刻 403；`drawer_type='personal'` 创建任务或群聊必被拒
  - 测试已完整落盘（`test_collab_security_e2e.py` 的 `live_db` DB 集成用例：ACL 非成员 403 / 踢人 / 停用账号 / personal 抽屉拒建目标·提案·群聊并验 DB 零行；部门调离即 403；站内轻群聊非成员/踢人/personal 拒绝等）。
  - **本机 SKIPPED**：`live_db` fixture 强制要求库名含 `_test`/`-test` 且 TCP 可达，本机无 PostgreSQL 监听（127.0.0.1:5433 拒绝连接），7 个 DB 集成测试全部 skip，未在本机真跑；需在有 PostgreSQL 专用 `*_test` 库的环境补跑，不得把本机结果当成已通过。
- [x] **隐私出口闸门**：`disabled` 空间正文绝不返回给 Agent/LangGraph；`local_only` 拒绝外部云端模型；混合空间按最严模式降级
  - Kernel 侧：`test_collab_security_e2e.py` 经 `/api/v1/internal/harness/search` 验证 `disabled`、`local_only`（外部模型 vs kernel 默认 `is_local_private=True` 模型）、混合 `drawer_id=None` 降级 `cloud_allowed`（已落盘，本机 SKIPPED，原因同上）。
  - Harness 侧：`harness/tests/test_langgraph_checkpoint_e2e.py` 的动态用例 **真实跑通**（T3：隐私闸门返回 `privacy_blocked` 时 run 置 failed、不调用 LLM、零写入）。
- [x] **DAG 防环路与下游解锁幂等**：A→B→A 必被拒；跨 `drawer_id` / `goal_id` 连边必被拒；上游置 `done` 两次只产生一条解锁事件
  - 测试已落盘：拒重复/自环/环/跨 goal/跨 drawer、`expected_version` 409、U→V 解锁幂等（`event_deliveries` 去重 + payload 幂等键 `unblock:{to}:{from}`）、A/B 同指 C 全 done 才解锁、删边删任务生效。**本机 SKIPPED**（无 PG），需在专用 `*_test` 库补跑。
- [x] **计划提案过期作废与双署名审计**：`expires_at` 已过期后调用 `decide(approve)` 必返回 `409 Conflict` 且原任务字段未变；合法 `approve` 后 `audit_logs` 含 `actor_user_id` + `agent_token_id` + `delegation_grant_id`
  - 测试已落盘：Agent Token 未 Web 确认委托 403 / 自批 403 / 确认后可写且审计三要素齐全 / 撤销即 403；提案过期 approve 409 且任务/版本不变且 status=expired、同 `idempotency_key` 幂等返回同提案、合法 approve 应用 `changes_json` 且审计三要素齐全、重复 decide 409。**本机 SKIPPED**（无 PG），需补跑。
- [x] **`LangGraph` 检查点重启恢复与防重**：`interrupt()` 暂停后销毁实例模拟重启，用 `Command(resume=...)` 恢复；断言写接口调用次数 = `1`（无重复写入）
  - 动态部分已真实跑通：`harness/tests/test_langgraph_checkpoint_e2e.py` 的 T1/T2/T3 用 Lane B 真实 `create_app` + `MemoryRunStore` + `InMemorySaver` 驱动真实 `build_collab_graph`（interrupt 暂停→销毁 app/graph 重建→resume approve 全程写接口恰 1 次、跨用户 404、错 proposal_id 409、重复 resume 409、SSE seq 连续信封合规、重启后历史事件不改写、inbox 状态流转与终态 409、报告含 origin_id 且无 `<script>` 无外链、promoted 内容进报告 cancelled 草稿不进；reject/counter_propose 不产报告不重复写；隐私闸门零写）。
  - T4（真实 `AsyncPostgresSaver` + 真实 `*_test` 库两次全新连接恢复写一次）**本机 SKIPPED**：无 `langgraph-checkpoint-postgres` 测试库/无 PG 连接。
- [x] **前端安全与边界回归**：扫描新增前端代码确保无 `dangerouslySetInnerHTML`、无第三方竞品品牌词、无外网 CDN 脚本；跑 `kernel/tests/test_biz_boundary.py` 与前端 `BizBoundary.test.mjs`（确认 `kernel/` 零 `langgraph` / `harness` / 行业词依赖）
  - `CollabContractAndSafety.test.mjs` 11 项全过（产物落盘、禁 `dangerouslySetInnerHTML/.innerHTML=/eval/new Function/document.write`（剥注释）、iframe 必须 `sandbox`+`srcDoc` 且禁 allow-scripts+allow-same-origin、禁外网 CDN、禁竞品品牌/卡通动物 emoji、契约枚举/SSE/证据分级/inbox/API 路径/确认卡文案、站内轻群聊 6 项边界、依赖 `@xyflow/react`+`@dagrejs/dagre`、`BizBoundary` 未削弱、禁 `langgraph`/`psycopg` 字样、扫描范围非空）。
  - 合并快照下 `test_biz_boundary.py` 全过、`BizBoundary.test.mjs` 3 项全过；kernel 静态门禁确认 kernel 源码零 `langgraph`/`harness` 依赖。

## 4. 契约异议 / 发现的跨泳道缺陷

> 证据来自合并审计副本 `E:\Amireux\Music\c-p\.tmp\audit-merged`（kernel = lane-a `b12f85b`，`collab_service.py` SHA256 前缀 `52C428EA09`；harness = lane-b 最新工作区；web-console = 基线 + lane-c + lane-d 最新工作区）。快照时间约 2026-01-01 01:15–01:20，各泳道仍在并行编辑。

### 4.1 待返工缺陷（活跃）

1. **C-1（Lane C，中风险）提案接口带尾斜杠 `/proposals/`**
   - 位置：`lane-c/web-console/src/lib/collab-tasks-api.ts:259-260`（`listProposals` / `createProposal` 请求 `"/proposals/"`）；kernel 路由为 `/collab/proposals`（无尾斜杠）。
   - 复现/风险：FastAPI 对尾斜杠不匹配会 307 重定向；带 `Authorization` 的请求经代理/CORS 或 fetch 重定向时可能丢头或预检失败（浏览器/网关行为不稳定）。
   - 建议：去掉尾斜杠，改请求 `/proposals`；并补一条前端 API 测试断言无尾斜杠。
2. **B-1（Lane B，高风险）Postgres checkpointer 打开失败时静默回退 InMemorySaver**
   - 位置：`lane-b/harness/app/main.py:49-66`（`except Exception` 仅 `logger.warning('... falling back to in-memory')` 后 `InMemorySaver()`）。
   - 复现/风险：生产环境 `HARNESS_DATABASE_URL` 配置错/库不可达时服务照常起，但重启后所有 interrrupt 中 run 的检查点丢失，重启恢复与防重保证静默失效，日志警告极易被忽略。
   - 建议：生产 fail-fast（启动失败）或显式开关 `HARNESS_ALLOW_INMEMORY_CHECKPOINTER=1` 才允许回退（默认禁止），并在 `/healthz` 暴露 checkpointer 类型（postgres/inmemory）供探活告警。
3. **D-1（Lane D，低风险）`/events` 路径注释仍写「暂定待与 Lane B 确认」**
   - 位置：`lane-d/web-console/src/lib/space-chat-api.ts:128-133`（注释 `§4.3 ... 暂定 /events，待统筹与 Lane B 确认`）。
   - 现状：Lane B 已实现 `GET /api/harness/runs/{run_id}/events`，路径已落实；建议删除「暂定」表述避免误导后续维护者。
4. **D-2（Lane D，中风险 UX/流程断点）提案 decide 409（过期）后不通知 Harness，run 悬停 `awaiting_approval`**
   - 位置：`lane-d/web-console/src/lib/space-chat-api.ts:253-268`（`decideProposal` 抛错即退出，不调用 `resumeHarnessRun`）。
   - 风险：提案过期后用户在聊天里点通过，Kernel 返回 409，Harness 侧 run 仍停在 `awaiting_approval`，前端只能显示错误，没有收尾/取消动作。
   - 建议：遇 409 也调用 resume（带拒绝/取消动作或新增过期结束事件）关闭 run，并在 UI 提示「提案已过期」；或提供取消 run 入口。
5. **A-1（Lane A，低风险）提案幂等键为全局唯一，未按租户隔离**
   - 位置：`lane-a/kernel/app/models/collab.py:96`（`UniqueConstraint('idempotency_key', name='uq_plan_change_proposals_idempotency_key')`）及迁移 `20270101_collab_tasks_chat.py:105`。
   - 风险：不同租户撞同一 `idempotency_key` 会返回 409/串用幂等语义。
   - 建议：后续迁移改为复合唯一 `(tenant_id, idempotency_key)`。
6. **A-2（Lane A，测试基建低风险）DB 集成测试在无 PostgreSQL 时直接 error 而非 skip**
   - 位置：`lane-a/kernel/tests/test_collab_api_integration.py` 3 个用例（fixture 直接连接 → `ConnectionRefusedError: [WinError 1225]`）。
   - 风险：无 DB 的 CI 上产出 3 个 ERROR 而非 SKIPPED，易被误判为代码故障；建议加类似 `live_db` 的库名 `_test` + 可达性门禁，未满足则 `pytest.skip`。

### 4.2 已修复的瞬态问题（记录留痕，合并前请复核）

- **A-3**：Lane A 早期提交前快照中 `GET /chat/messages` 引用未定义 `body`（NameError→500）；复读 `d8f4607` 及后续 `b12f85b` 已无此问题（已修复）。
- **D-3**：Lane D 01:15 快照中 `SpaceChatAndProgress.test.mjs` 引用未定义 `brandPattern`（ReferenceError），对方 01:15:53 已修复；复跑前端 80/80 通过。

### 4.3 合并注意事项（非缺陷）

- `harness/web-chat/README.md` 由 Lane D 新增，Lane B worktree 的 `harness/web-chat/` 也存在同目录文件；合并时须保留两者文件，不可整目录覆盖。本人审计副本首次只拷 lane-b 时漏掉该 README，导致 Lane D 静态测试 ENOENT，补拷后通过。
- 审计副本同步踩坑：PowerShell `Copy-Item -Recurse src\app dst\app` 在 `dst\app` 已存在时会嵌套成 `dst\app\app` 且旧文件不更新（初次合并副本 kernel app 仍是旧快照，导致误报 Lane A 单测失败）；改为先删目标目录再整目录复制（或 `src\app\*` 通配）后复跑，最终数字见第 5 节。

## 5. 实证验收（严禁虚报）
- 分支 / worktree 路径：分支 `lane-e`，worktree `e:\Amireux\Music\c-p-worktrees\lane-e`，基线 `090ed9d`。
- 改动文件清单（仅白名单 4 个）：
  1. `kernel/tests/test_collab_security_e2e.py`（新）：4 个静态门禁 + 7 个 `live_db` DB 集成测试（`live_db` 要求库名含 `_test`/`-test` 且 TCP 可达，否则 skip）；支持 `LANE_E_AUDIT_REPO_ROOT` 指向只读审计副本；`_iter_mounted_routes` 递归展开 FastAPI 0.168 惰性 `_IncludedRouter`；前端 API 路径检查感知前缀拼接；personal 提案请求体补齐为合法完整体避免先被 422 拦住。
  2. `harness/tests/test_langgraph_checkpoint_e2e.py`（新）：5 个静态测试（pyproject 含 langgraph 1.x/langgraph-checkpoint-postgres/psycopg 且 kernel 不含、harness 零 kernel 表名、默认库 `drawer_hub_harness`、AST 检查 `interrupt()` 所在函数无写副作用、SSE/状态/证据分级/inbox/`AsyncPostgresSaver`/`Command(`/`interrupt(`/harness 路由、HTML 报告自包含含 origin_id/evidence_tier）+ 3 个真实动态测试（T1/T2/T3）+ 1 个 `AsyncPostgresSaver` 测试（T4，本机 SKIPPED）。
  3. `web-console/src/components/__tests__/CollabContractAndSafety.test.mjs`（新）：11 个 `node:test`（扫描 Lane C/D 新增目录与 lib 文件；剥注释禁危险 DOM/eval；iframe `sandbox`+`srcDoc` 且禁 allow-scripts+allow-same-origin（支持同文件常量如 `REPORT_IFRAME_SANDBOX`）；禁外网 CDN；禁竞品品牌/卡通动物 emoji；契约枚举/SSE 事件/证据分级/inbox/API 路径/确认卡文案；站内轻群聊 6 项边界；依赖 `@xyflow/react`+`@dagrejs/dagre`；`BizBoundary` 未削弱；禁 `langgraph`/`psycopg`；扫描范围非空）。
  4. `docs/development/17-collab-tasks-execution/lane-e-tests-and-audit.md`（本文件）。
- 实际执行命令与通过/失败/跳过数：
  - 环境：Windows PowerShell，`$env:TEMP=$env:TMP="E:\Amireux\Music\c-p\.tmp"`、`$env:PYTHONDONTWRITEBYTECODE="1"`、pytest 加 `-p no:cacheprovider`、`$env:DATABASE_URL="postgresql+asyncpg://drawer_hub:drawer_hub_secret@127.0.0.1:5433/drawer_hub_test"`；kernel 用 `E:\Amireux\Music\c-p\kernel\.venv\Scripts\python.exe`，harness 用 `lane-b\harness\.venv\Scripts\python.exe`（含 langgraph 1.3.6 等），node v22.23.2。
  - **lane-e 基线（尚未合入其他泳道产物时，预期红灯）**：kernel 3 passed / 7 skipped / 1 failed（契约门禁红）；harness 4 failed / 1 passed / 2 skipped；frontend 6 pass / 5 fail（C/D 产物未落盘）。仅作对照，不代表最终状态。
  - **合并审计副本（`E:\Amireux\Music\c-p\.tmp\audit-merged`，快照 01:15–01:20）最终实测**：
    - Kernel：`pytest tests/test_collab_security_e2e.py tests/test_biz_boundary.py tests/test_collab_unit.py tests/test_collab_api_integration.py -q -p no:cacheprovider` → **30 passed, 7 skipped, 3 errors**。其中我的文件单跑 `pytest tests/test_collab_security_e2e.py -q -p no:cacheprovider` → **4 passed, 7 skipped**；7 skipped 全是我的 `live_db` 门禁；3 errors 是 Lane A 自己的 3 个 DB 集成测试在无 PG fixture 中 `ConnectionRefusedError`（非我的文件，见 A-2）。`test_biz_boundary.py` 全过，Lane A `test_collab_unit.py` 全过（针对最新 `b12f85b`）。
    - Harness：`pytest tests/test_collab_runs.py tests/test_langgraph_checkpoint_e2e.py -q -p no:cacheprovider`（lane-b 早期快照）→ **21 passed, 1 skipped**；我的文件单跑 `pytest tests/test_langgraph_checkpoint_e2e.py -q -p no:cacheprovider` → **8 passed, 1 skipped**（skip 为 `test_langgraph_postgres_checkpointer_resume_across_new_connection_writes_once`，本机无 PostgreSQL / 无 `langgraph-checkpoint-postgres` 专用 `*_test` 库）。
    - Frontend：`node --test src/components/__tests__/CollabContractAndSafety.test.mjs src/components/__tests__/BizBoundary.test.mjs src/components/__tests__/CollabTasks.test.mjs src/components/__tests__/SpaceChatAndProgress.test.mjs` → **80 tests, 80 pass, 0 fail**（我的 11 + `BizBoundary` 3 + Lane C/D 66）。
  - **如实标注 SKIPPED**：kernel 7 个安全红线 DB 集成测试（ACL/踢人/停用/personal 拒绝、部门调离、Agent Token 委托与三要素审计、DAG 防环与解锁幂等、提案过期与原子 approve/重复 decide、隐私出口闸门 DB 路径、站内轻群聊服务端边界）与 harness T4 `AsyncPostgresSaver` 重启恢复，在本机无 PostgreSQL 二进制/监听端口、无 Docker daemon（`com.docker.service=Stopped`）、云主机 `vm` 也无 postgres，因此均未执行；测试已落盘，需在有 PostgreSQL 专用 `*_test` 库的环境补跑，禁止视为已通过。

## 6. 价值反思与自检返工（必填）
- **哪些测试真拦住了危险问题？哪些还是纸面检查？**
  - 真拦住/真验证的：
    - `test_langgraph_checkpoint_e2e.py` T1/T2/T3 真实驱动 Lane B 的 FastAPI app + 真实 `build_collab_graph`：interrupt 暂停→销毁重建→resume 写接口恰 1 次、跨用户 404、错 proposal_id 409、重复 resume 409、SSE seq 连续、重启后历史事件不改写、inbox 状态机与终态 409、隐私闸门 `privacy_blocked` 零写、报告无 `<script>` 无外链——这些是端到端行为断言，不是 Mock 恒真。
    - 前端 `CollabContractAndSafety.test.mjs` 与 kernel 4 个静态门禁真实扫描源码（含剥注释、解析同文件常量、FastAPI 0.168 惰性路由展开、`BizBoundary` 未削弱、kernel 零 langgraph/harness 依赖），基线阶段确实红灯、合入后转绿。
    - 审计过程靠「运行对方测试 + 读源码」抓到了 C-1/B-1/D-1/D-2/A-1/A-2 等真实问题，以及两处瞬态缺陷（A-3 `body` NameError、D-3 `brandPattern` ReferenceError，后者由复跑对方测试抓出）。
  - 仍是纸面/静态或本机未真跑的：
    - kernel 7 个 DB 安全红线测试本机全部 SKIPPED，只证明了静态门禁与测试代码存在，**没有在本机真跑过 ACL/隐私/DAG/提案审计的数据库路径**；静态路径检查也没拦住 C-1 尾斜杠（靠人工审计发现，后续可加强为禁止 `/proposals/` 尾斜杠断言）。
    - 前端 11 项主要是源码静态扫描 + 纯函数契约，不含浏览器真渲染/iframe 沙箱运行时验证。
    - 审计副本是并行编辑中的快照，Lane B/C 在我审计期间仍有测试文件更新，最终集成后必须重新同步并全量复跑。
- **03:40 / 06:00 统筹必须优先打回返工的 Top 3 隐患：**
  1. **无 PostgreSQL 导致 7 个 kernel 安全红线 DB 测试 + Harness T4 `AsyncPostgresSaver` 重启恢复全程 SKIPPED**：这几条恰是「ACL 即时失效 / 委托未确认拦截 / 提案过期 409 + 双署名审计 / 解锁幂等 / 真实 Postgres 检查点」最高危红线，必须在有 PostgreSQL 专用 `*_test` 库的环境补跑通过后才算验收。
  2. **Lane B 静默回退 InMemorySaver（`harness/app/main.py:49-66`）**：生产配置异常时启动不报错，重启恢复/防重保证悄悄失效；改为生产 fail-fast 或显式开关 + `/healthz` 暴露 checkpointer 类型。
  3. **Lane C `/proposals/` 尾斜杠（`collab-tasks-api.ts:259-260`）+ Lane D 提案过期 409 后不通知 Harness（`space-chat-api.ts:253-268`）**：前端主链路可能在代理/重定向下失败，过期提案会让 run 永久停在 `awaiting_approval`；两处须返工后再合并验收。
