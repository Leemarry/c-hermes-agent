# 24 · 协作闭环与右侧多标签预览工作台 · 全量收口总账（2027-01-01）

> **性质**：最终实证核销总账（含首轮核销与后续全部批准项：清理、安全加固、`next@15.1.12`/`react@19.0.4` 升级、6 项功能补齐、三层代码压缩 ≥15%、白皮书 4 章获批修订、测试服部署与真实无头 Edge E2E）。所有结论均来自实际源码、命令输出、真实 PostgreSQL 16.4、测试服 `https://82.157.113.188/` 数据库与浏览器运行证据。
> **约束核查**：`docs/whitepaper/` 仅改动已获用户确认的 4 章（`02` / `03` / `06` / `07`，共 `+8 / -1` 行）；未执行 `git commit` / `git push`；未触碰受保护目录（`Kango/`、`vendor/rea/`、`傻瓜要看懂/`、`视频剪辑/`、`docs/development/14-ui-layout-handoff/proof/round-workbench-v5/`）；本文档不含任何密码、私钥、API Key 或 Token。
> **基线提交**：分支 `v2-release` @ `df3ec24`（全部改动在工作区未提交，且已部署至测试服 `82.157.113.188`）。

---

## 1. 已批准四项范围（A1–A4）总核销表

| 项 | 范围 | 状态 | 实证结果 |
| --- | --- | --- | --- |
| **A1 清理** | 删 `.tmp/`（2.83 GB，含明文 `admin-token.txt`）、7 份过期开发 md（`12`、`18`、`20`、`21`、`22`、`23-lane-c-canvas`、`23-package-d-video`）、`docs/development/19-task-graph-canvas/`、v4 旧截图、`17-collab-tasks-execution/`（迁出 `01-contracts-spec.md` → `contracts/collab-contracts-spec.md` 并更新 6 处引用）、60 个 Python `tempfile` 残留探针（0B / `blat`） | **已完成** | `.tmp/` 已删除；`Kango/`、`vendor/rea/`、`傻瓜要看懂/`、`视频剪辑/`、`docs/development/14-ui-layout-handoff/proof/round-workbench-v5/`、`contracts/collab-contracts-spec.md` 全部核实完好；60 个 `tmp*`/8 位随机文件经内容校验（`Weird=0`）后清除 |
| **A2 安全与 6 项功能** | ① `/进度汇报` 只读汇总分支；② `bootstrap_seed_demo_users` 默认 `False` + 清除硬编码演示密码；③ 外置 `sw-register.js`（零 `dangerouslySetInnerHTML`）+ 复核 Redis Lua 参数化安全 + CORS 收敛；④ 升级 `next@15.1.6 → 15.1.12`、`react`/`react-dom` `^19.0.0 → ^19.0.4`（修复 `CVE-2025-66478` / `CVE-2025-55182`）；⑤ `/技能` 接已发布技能库 + `@成员` 严格空间 ACL（`GET /drawers/{id}/collab/members`）+ `@文件` 自动 `asset_ref`；⑥ 任务画布拖拽坐标落库（Alembic `20270103_collab_task_canvas_pos`） | **已完成** | 本地全量通过 + 测试服实测全部生效（详见 §3–§4）；`kernel/app/services/runtime_layers.py:207` Redis Lua 脚本已核实仅使用 `KEYS[1]`、`KEYS[2]`、`ARGV[1]`，无拼接注入风险 |
| **A3 代码压缩 ≥15%** | `web-console/src`、`kernel/app`、`harness/app` 每层均压缩 ≥15%，不削弱 ACL、隐私、校验、错误处理、无障碍或边界测试 | **已完成** | 三层总计 **54,853 → 44,663 行（−18.6%，−10,190 行）**；每层均超过 15%（详见 §2） |
| **A4 白皮书更新** | 更新获批的 4 章：`02-domain-model.md`、`03-three-layer-architecture.md`、`06-roadmap.md`、`07-glossary.md` | **已完成** | `git diff --stat -- docs/whitepaper`：`4 files changed, 8 insertions(+), 1 deletion(-)` |

---

## 2. 三层代码压缩实测表（排除测试与迁移目录）

| 层 | 文件数 | 压缩前总行 | 压缩后总行 | 总行变化 | 压缩前非空行 | 压缩后非空行 | 非空行变化 | 达标（≥15%） |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `web-console/src`（excl. `__tests__`/`node_modules`/`.next`） | 103 | 29,834 | **24,192** | **−18.9%**（−5,642） | 28,898 | **23,508** | −18.7% | 达标（目标 ≤25,358） |
| `kernel/app`（excl. `__pycache__`） | 88 | 20,935 | **17,245** | **−17.6%**（−3,690） | 19,131 | **15,279** | −20.1% | 达标（目标 ≤17,794） |
| `harness/app`（excl. `__pycache__`） | 19 | 4,084 | **3,226** | **−21.0%**（−858） | 3,625 | **2,785** | −23.2% | 达标（目标 ≤3,471） |
| **三层合计** | **210** | **54,853** | **44,663** | **−18.6%（−10,190）** | **51,654** | **41,572** | **−19.5%** | **全部达标** |

---

## 3. 本地自动化验证证据（真实 PostgreSQL 16.4 + `pgvector 0.8.0`）

| 范围 | 命令 | 实测结果 |
| --- | --- | --- |
| 前端类型检查 | `web-console> npx tsc --noEmit` | **exit 0（0 错）** |
| 前端全量单测 | `web-console> node --test src/components/__tests__/*.test.mjs` | **241 / 241 pass，0 fail**（含 `PreviewWorkbench.test.mjs`、`CollabTasks.test.mjs` 39/39、`BizBoundary.test.mjs`） |
| 前端生产构建 | `web-console> npm run build`（`NEXT_PUBLIC_API_BASE=""`，**Next.js 15.1.12**） | **exit 0** |
| 单 Router 校验 | `web-console> npm run verify:build` | **通过**（24 个客户端 chunk 中 App Router 运行时 1 份） |
| Kernel 协作与安全实库套件 | `test_biz_boundary.py`、`test_collab_unit.py`、`test_v3_database_baseline.py`、`test_collab_api_integration.py`、`test_collab_security_e2e.py` | **51 passed / 0 failed / 0 skipped**（84.54s，WSL PG 16.4；更宽 104 项扫描 102/104，见 §5 既有失败说明） |
| Harness 实库全量套件 | `alembic upgrade head` + `pytest tests`（含 `test_langgraph_checkpoint_e2e.py` 使用 `postgresql://`） | **48 passed / 0 failed / 0 skipped**（含新增 `test_progress_report_mode_runs_read_only_without_proposal`） |
| 按摩门店业务边界测试 | `pytest business-services/massage_store/tests` | **8 passed / 0 failed / 0 skipped**（2.24s） |

---

## 4. 测试服部署与真实浏览器 E2E（`https://82.157.113.188/`）

### 4.1 部署与活体核验
- **关键修复**：线上 `compose.yml:74` 原为 `BOOTSTRAP_SEED_DEMO_USERS: "true"`（未配环境变量会导致新 `bootstrap_service.py` 拒绝启动），已在部署脚本中翻转为 `"false"` 并备份至 `rollback-20270101-pre-compress/`。
- **镜像与回滚**：`c-p-web:latest` 基于 `c-p-web:bak-pre-compress` 干净重建（`next_ver= 15.1.12`，容器清单 `sha256:79a62786e0f40d5f3d267508d3786a493008ab324c2def75a59c06b923aa7851`）；Kernel / Harness 代码已同步并重启 `api`、`worker`、`harness`、`web`。
- **在线断言**：
  - Kernel Alembic：`20270103_collab_task_canvas_pos (head)`
  - Harness Alembic：`0002_harness_collab_runs (head)`
  - `members_route= True` · `seed_demo_default= False` · `progress_step= step_progress_report` · `mode_fields= True` · `next_ver= 15.1.12`
  - 公网：`GET /` → `200`；`GET /sw-register.js` → `200`；`GET /harness/healthz` → `200`（`{"status":"ok","service":"harness","version":"0.2.0","checkpointer":"postgres","collab_runs":true}`）；`GET /api/v1/health` → FastAPI JSON `404`（路由直达 `api:8000`）。

### 4.2 真实无头 Edge CDP E2E
- **SW 外置脚本**：`/` 页面存在 `<script src="/sw-register.js">`，无内联 `serviceWorker.register` 脚本，`/sw-register.js` 返回 HTTP `200`。
- **ACL `@成员` 与 `/` 技能菜单**：
  - `GET /api/v1/drawers/{id}/collab/members` → `200`（3 名成员）；输入框 `@` 候选仅显示 `@助手`、`@张三（员工）`、`@李分管（分监管）` 及当前空间文件（4 个真实资产）。
  - `GET /api/v1/skill-library/packages?status=published` → `200`（当前线上 0 个已发布技能包，故 `/` 菜单干净展示 3 项内置命令）。
- **真实 `/进度汇报` 只读汇总链路（零提案、零兜底）**：
  - 发送用户消息 `e2646348-1acb-43ba-acb6-f12631f2133a`（`payload_json.mentions_assistant = false`，无误标 `@助手`）。
  - Harness 真实运行 `run_c8fcab81ae5c4d4690c2d0ce` 直接走 `step_progress_report` 分支 → **`PROPOSALS: []`（零新增提案）** → 聊天室自动写入 `report_card`（`40f813bd-a702-4e0e-ad28-d17e42bd089d`）→ 空间自动保存 HTML 资产 `6cd35f60-a1f4-4c1a-8eee-873016ef9994`（`ai-collab-progress-...html`，8,532 字节，`AI 协作进度汇报` 标题命中、无 `fallback_breakdown` / 离线模板）。
  - 点击 `右侧预览`：在受限沙箱 `iframe[sandbox="allow-downloads"]`（`referrerpolicy="no-referrer"`）内正常展示「共 12 项任务，完成率 33% / 已完成 4 项 / 进行中 1 项 / 待办 7 项」等真实统计，聊天流内联 `iframe = 0`。
- **任务画布拖拽坐标跨刷新持久化**：
  - `/spaces/.../tasks` 连线图渲染 `12` 节点 / `10` 边。
  - 真实鼠标拖拽节点 `d58a6b6a-81d0-435e-a195-c248069fe688`（`translate(392px, 16px)` → `PATCH /collab/tasks/d58a6b6a-...` 提交 `{"canvas_x":446.47,"canvas_y":50.05}`）→ 整页刷新后核验 **`transformAfterReload: "translate(446.47px, 50.05px)"`**，数据库持久化确认生效 → 已用 `PATCH {"canvas_x":null,"canvas_y":null}`（HTTP `200`）恢复演示画布默认排版。
- **浏览器错误**：全程 `consoleErrors = []`，`exceptions = []`。

---

## 5. 跳过项、既有问题与风险说明

1. **既有无关单测失败（未擅改）**：Kernel 宽范围扫描 104 项中 102 项通过，`kernel/tests/test_agents_hub.py:254` 在基线 `HEAD` 即存在——断言 `POST /agents/hub/{id}/channels/wechat/bind` 返回 `400`，但 `CHANNEL_PLATFORMS` 已将 `'wechat'` 映射为 `'weixin'`（测试环境无外网触发 `ConnectError` → `502`）。需另行确认是更新断言还是回退映射。
2. **`npm audit` 受镜像限制**：当前配置 `npmmirror.com` 未实现 `/-/npm/v1/security/advisories/bulk`（返回 `404`），已按官方公告直接将 `next` 升至 `15.1.12`、`react`/`react-dom` 升至 `^19.0.4`。
3. **Windows 构建包备注**：`web-dist.tgz` 源自 Windows 构建，内含 `sharp-win32-x64.node`（纯 JS `node server.js` 正常；若启用容器端 `next/image` 运行时优化建议在 Linux CI 构建）。
4. **代码风格备注**：`kernel/app` 非协作 17 个压缩文件中存在部分较宽单行表达式（均通过 `ruff --select F,E9` 与全部测试），未用分号强塞语句。
5. **待用户确认操作**：`git commit` 与 `git push` 尚未执行；本轮 E2E 新增的只读消息 `e2646348-...` 与汇报资产 `6cd35f60-...` 受只增留痕约定保留在演示空间；未做只读员工账号真机浏览器手测与超大视频（>200MB）HTTP `Range` 分片。
