# 开发 09 · 交接文档

> 最近更新：2027-01-02 ｜ 项目路径：`E:\Amireux\Music\c-p` ｜ 上位依据：[白皮书目录](../whitepaper/README.md) ｜ 开发规则：[`AGENTS.md`](../../AGENTS.md)、[开发文档目录](./README.md)

这份文档只做交接：当前做到哪、下一步是什么、怎么跑、哪里有坑。需求与实现细节看同目录 01–08、11、13，大方向看白皮书。

> [!IMPORTANT]
> **2027-01-02 最新状态**：[开发 32 总计划](./32-master-product-and-engineering-plan.md) **Phase 0 → Phase 3 已全部完成**（含桌面端 Tauri Rust 10 层路径护栏 + 安全出站反向桥 + 多账号全链路 E2E 验收）；已验收架构蓝图见 [开发 31](./31-enterprise-harness-memory-retrieval-and-acl-ux.md)。早期一次性计划、执行日志与旧验收记录已清理，历史看 git。

## 0. 2026-12-31 第二轮增量（提交 `4d24e67` 之后）

- **Docker 旧数据已清理**：新增 `scripts/cleanup-legacy-docker.ps1`（默认预演，白名单，卷默认保留）。已执行删除 8 个旧容器（`c-p-*` 6 个 + `program-v2-*` 2 个）、17 个旧镜像（`c-p-*`、`massage-v2-*`、`flexiv_massage:candidate-*`）、悬空镜像与 11.47GB build cache；`docker system df` 镜像由 11.99GB 降至 7.192GB，Build Cache 0B。QA 栈 `cplead1218-*`、其他运行中项目栈与 `c-p_*` 命名卷均保留。
- **Harness 重构**：`harness/app/main.py` 拆为 `schemas.py` + `dependencies.py` + `routes/chat.py` + 装配入口；`llm.py` 增加模型配置解析、URL 归一化、环境变量兜底（`LLM_BASE_URL / LLM_API_KEY / LLM_MODEL_ID`，仅联调用）与 `model_error` 降级提示；`kernel_client.py` 统一转换网络异常。Harness 单测 7 passed（用 `pytest -p no:cacheprovider`）。
- **模型测试与本机默认模型**：新增 `scripts/test-model-connection.ps1`。本机与默认文本模型槽位 `text_llm` 已统一配置并实测验证为 `deepseek-v4.1-flash-1214`（端点 `https://ai.muxllm.com/v1`，`/chat/completions` 与模型管理台 `/test` 均实测 HTTP `200` `ok`）；向量与精排槽位分别为 `qwen3.7-text-embedding` 与 `qwen3.7-text-rerank`。密钥仅加密存库，绝不入库或打印。
- **UI 设计系统 v2**：`web-console/src/app/globals.css` 追加通透玻璃态视觉覆盖层（不破坏旧别名类）；`components/ui.tsx` 重写格式化并升级按钮/徽章/弹层/Toast；`harness/web-chat/index.html` 与 `business-services/massage_store/web/{app.css,ui.tsx,main.tsx}` 同步改版。`web-console` tsc/114 组件测试/`next build` 通过；业务前端 `tsc + vite build` 通过。
- **AI 代码地图**：新增 [开发 11 · AI 代码地图](./11-ai-code-map.md)（历史审查记录 12 号已清理）。
- **未变红线**：白皮书未改；未 push；未部署远端；P1 旧 Kernel 过渡代码与旧 `ChatPanel` 仍保留（见 12 §4）。

## 0.1 2026-12-31 第三轮：UI 设计系统 v4、极端减法与代码减量

- **设计定调**：经用户明确确认，白皮书新增 [第 09 章 · 界面设计语言](../whitepaper/09-ui-design-language.md)（README 升 v5.2）；[开发 13](./13-ui-design-system.md) 重写为 v4 规范（Token / 动效 / 组件 / 反例 / 行数预算 / 门禁）；`14`、`15` 目录与文档改名去品牌词并重写，历史审计数据留档 `proof/audit-results.prev.json`。
- **品牌词清理**：`web-console/src`、`docs/development`、设计规范与文件名中的 Apple / 苹果 / MUSE 参考词清零；保留协议枚举 `"muse"`（界面统一显示「外部 Agent」）与 `api-muse` 协议示例；白皮书其它历史章节与 `vendor/`、`tools/muse_control` 等第三方工具名未动。
- **前端**：`globals.css` 重写为品牌中立 Token 与统一动效曲线/时长（press / quick / enter / panel / exit，尊重 `prefers-reduced-motion`）；`ui.tsx` 新增复用件 `Icon` / `InfoTip` / `SessionItem`，Toast 加无 Provider 兜底；`ChatPanel` 会话支持新建 / 重命名 / 归档 / 恢复 / 删除 + rAF 丝滑吐字 + 停止生成；桌面 ≥1280 点击条目「聊一聊」以 `ui-split-pane` 动画展开左排（非抽屉），<1280 全屏滑入；删除所有常驻折叠手柄与「旁聊」概念；窄屏改为顶部仅当前项胶囊 + 底部 5 项胶囊主导航；响应式 Web + PWA（`manifest.ts` / `icon-*.png` / `sw.js`）。
- **后端**：`WebChatSession.archived_at` + `PATCH /api/v1/chat/sessions/{id}`（`title` / `archived`），`GET /api/v1/chat/sessions?include_archived=true`；迁移 `20261231_chat_session_archive`（head），基线测试修订列表与 head 同步；`test_web_chat.py` 12 + `test_unified_chat_unit.py` 4 = **16 passed**，`test_v3_database_baseline.py` **5 passed**（QA 专用库 `cp_regression_test`）。
- **代码量**：`web-console/src` 非测试 `.ts/.tsx/.css` 由 **19,033 → 15,772 行（−17.1%）**，低于目标上限 16,178。
- **验收**：工作台 v5 多断点基准截图（旧 UI 交接截图证据已于 2027-01-02 清理，历史见 git）。

## 0.2 2026-12-31 第四轮：隐私出口闸门、飞书 / 个人微信 E2E 收口与 `hermes-agent` 统一命名

- **Harness 隐私出口闸门**：`kernel/app/api/routes/internal_harness.py` 改用 `secrets.compare_digest` 并新增 `POST /api/v1/internal/harness/search`；Kernel 从自身数据库权威判定 `is_local_private`（外部 / 环境变量模型一律上限 `cloud_allowed`），在 SQL 层强过滤 `disabled` 与无权 `local_only` 抽屉并写审计。`harness/app/{kernel_client,llm}.py` 改走该出口并处理隐私拦截提示。
- **飞书 + 个人微信 E2E 与沙盒解耦**：
  - 修复 `kernel/app/services/assistant_jobs.py` 与 `integrations/hermes-drawer-hub/{hermes_runtime,turn}.py` 拦截 `weixin_dm` 入站消息的缺陷；
  - `kernel/app/core/config.py` 新增可选 `HERMES_RUNTIME_URL`（纯路由地址，缺省回退 `HERMES_AGENT_URL`；原另配的独立服务密钥已于 2027-01-01 认证门禁简化中收口为统一 `INTERNAL_SERVICE_TOKEN` + `X-Service-Token`），允许 Ubuntu `apparmor_restrict_unprivileged_userns=1` 主机将沙盒执行交给具名 AppArmor 的 `drawer-hermes-v3` 服务、通道扫码/WS/长轮询交给 `hermes-agent` 容器，无需削弱宿主安全策略；
  - `agents_hub.py` 补齐个人微信跨用户重复扫码 `409 Conflict`（回滚并通知 `hermes-agent` 解绑）及 `unlink` 时同步清理 `ChannelBinding(platform='weixin_dm')`。
- **命名与状态对齐**：根 `compose.yaml`、`.env.example`、`README.md`、`integrations/hermes-drawer-hub/README.md`、`kernel/tests/test_hermes_plugin.py` 统一将 `hermes-feishu` 同步为 `hermes-agent`（历史 `HERMES_FEISHU_*` 兼容 env 已于 2027-01-01 删除，只保留 `HERMES_AGENT_URL` / `HERMES_RUNTIME_URL` 路由地址与唯一 `INTERNAL_SERVICE_TOKEN`）；`registered_services` DB 回灌与「管理后台 → 业务模块」租户开关、工作台同源 `<iframe>` 免贴 Token 均已落地并部署至测试服。
- **旧 4 个 P1 过渡文件已彻底清除（2027-01-02 收口）**：原 `kernel/app/services/{ask_ai_service,steward_runtime_service,assistant_jobs,runtime_layers}.py` 均已物理删除，由边界锁 R7（`test_r7_legacy_p1_transition_files_removed_and_sandbox_decoupled`）永久禁止回流：
  - 沙盒 / 状态存储 / Redis Streams 队列基元迁入 `shared-libs/cp_shared/runtime_layers.py`，由 Harness 与 Hermes 镜像共同引用，Kernel 零持有 `BwrapSandboxRunner` / `LocalDirStateStore`；
  - 实时上游 OpenAI Chat/Responses 代理迁入 Harness `POST /api/harness/internal/llm/raw-proxy`（`X-Service-Token`），Kernel 拆为职责单一的 `model_gateway_service.py`（模型池解析 + SSRF/隐私闸门 + Harness 代理桥）、`web_chat_gateway.py`（SQL ACL 历史过滤 + 引用 + 压缩）与 `channel_schedule_bridge.py`（定时任务表 CRUD + Redis Streams 调度 + Hermes HTTP 桥）；
  - 另 4 个非 Agent 领域基础设施（`prompt_registry_service`、`ai_client`、`push_throttle_service`、`digest_service`）保留在 Kernel 内并走 `harness_bridge.py` 委派。

## 0.3 2026-12-31 第五轮：Hermes 满血能力释放、公网/禁内网安全沙盒与 3 账号实证验收

- **解除手铐 & 删除手写补丁**：删除 `steward_runtime_service.py` 手写 `_hermes_tools()` 副本；底座仅强控企业抽屉 MCP 工具白名单与 `drawer_id` ACL，个人私聊自动透传 Hermes 完整原生工具（`file`、`terminal`、`code_execution`、`web`、`todo`、`session_search`、`vision` 等，群聊保持收口）；解除云端模型使用记忆/技能的 403 死拦（严守 `local_only` / `disabled` 抽屉禁止上云红线）；MCP 422 改为指明缺参/多参的自纠错提示；`schedule_tool` 与 `/internal/push` 同步支持 `weixin_dm`。
- **三层“通公网、绝禁内网”安全沙盒 + 200 MB 持久个人工作区**：`BwrapSandboxRunner` 保留 `--unshare-net` 与每助手独立 UID，开放持久 `/workspace`（200 MB 配额）并覆写 `--tmpfs /workspace/.hermes` 保护记忆/技能权限；新增 `egress_proxy.py`（仅放行公网 `is_global` IP + 80/443，阻断一切私网/环回/Docker/CGNAT/云元数据与分流 DNS）；`drawer-hermes-v3.service` 叠加内核级 `IPAddressDeny` 私网黑名单。
- **微信 & 飞书完整文件/图片回传（≤10 MB）**：`turn.py` + `hermes_runtime.py` + `assistant_jobs.py` + MinIO 临时工件与 HMAC 签名路由 `/api/v1/stewards/runtime/artifacts/{id}`；`weixin_service.py` 直接复用官方 `weixin.adapter` 加密上传发送图片/文档/视频，`feishu_service.py` 补齐 `im/v1/files` 通用文件发送。
- **测试服全量实证通过**：`admin` 助手已切 `deepseek-v4.1-flash-1214` 并实证通过定时任务、`note.txt`、`demo.html`（9.3 KB）跨轮持久读写、公网 HTTPS 抓取 + 同轮防打穿内网，以及 `admin`/`subadmin`/`zhangsan` 3 账号跨沙盒/跨抽屉隔离与隐私红线；清理根目录 `.vite/` 并入 `.gitignore`。

## 0.4 2027-01-01 认证门禁简化落地（阶段 A–F）

- **A · 鉴权 helper 收口**：`kernel/app/api/deps.py` 新增唯一 `require_internal_service`（`X-Service-Token` + `secrets.compare_digest`）与 `require_super_admin_web`；`internal_harness` / `internal_biz` / `biz_registry` / `agents_hub` / `stewards` 改用统一依赖；`AuthPrincipal.mount_context` 复用同请求已解析挂载，`collab` / `space_chat` 的 `is_service_call` 语义保持。
- **B · 删除飞书 OAuth 双轨**：飞书身份绑定只剩 6 位配对码 + `GET /links/me` + `DELETE /links/{id}`；删除 `ExternalIdentityAuthSession` 模型、`FEISHU_OAUTH_*` / `IDENTITY_OAUTH_TTL_SECONDS` 配置、`feishu_oauth_enabled`、前端回调页与 OAuth API。新增迁移 **`20270104_drop_identity_oauth_sessions.py`，revision `20270104_drop_oauth_sessions`**（`alembic_version.version_num` 仅 `varchar(32)`），`down_revision = '20270103_collab_task_canvas_pos'`。
- **C · Web 聊天免多余委托**：`chat.py` 删除 `_require_mount_read_grant`（不再借 `service_agent_token_id` 查 `AgentDelegationGrant`），保留归属/分配、`active`、角色匹配、`allowed_scopes` 含 `file:read`、SQL ACL、`org_group` 禁读个人盘与隐私出口闸门；审计不再伪挂 `agent_token_id` / `delegation_grant_id`（拒绝结果键为 `denied_scope`）；同步修正 `docs/development/03` 第 122 行。
- **D · `AgentToken.token_kind` + 删白名单**：新增列 `token_kind ∈ {'user_agent','mount_runtime'}` + DB CHECK，迁移 **`20270105_agent_token_kind.py`，revision `20270105_agent_token_kind`**（`down_revision = '20270104_drop_oauth_sessions'`，回填出现在 `steward_mounts.service_agent_token_id` 的令牌为 `mount_runtime`）。按用户拍板**方案 A 严格不可变**：`POST /api/v1/agents/tokens` 仅 `super_admin` 可签 `mount_runtime`（否则 403），`AgentTokenCreatedOut` 返回 `token_kind`；`POST /stewards/mounts` 只接受 `mount_runtime` 且未占用（否则 400/403/409），绝不改写 kind。删除 `RESTRICTED_MOUNT_ENDPOINTS`，默认依赖 `get_current_principal` 拒绝 `mount_runtime`（403 + `steward.restricted_route` 审计），仅显式声明依赖的 MCP / SSE / Steward 运行时 / 通道运行时入口允许。
- **E · 单一内部服务凭证**：全链路统一 `INTERNAL_SERVICE_TOKEN` + `X-Service-Token`（Kernel、Hermes 桥 `feishu_service.py`、`scripts/hermes-service/service.py`、`compose.yaml`、`.env.example`、前端 `AgentHubModals.tsx` 飞书开通命令卡片）；删除 `HERMES_AGENT_KEY` / `HERMES_FEISHU_KEY` / `HERMES_RUNTIME_KEY` / `X-Feishu-Service-Key` 及 `effective_hermes_key` / `effective_hermes_runtime_key`；`main.py` CORS 不再放行 `X-Service-Token`；保留路由地址 `HERMES_RUNTIME_URL` 与挂载防串台指纹 `X-Mount-ID` / `X-Token-Hash`。
- **F · 聚合上下文 + 枚举 + 前端收口**：Kernel 新增 `POST /api/v1/internal/biz/context`（`require_internal_service` + `get_current_principal`），`massage_store` 每次请求只在首次鉴权时调一次 `/context` 并在请求内复用，删除恒假字段 `auth_mode`；同阶段删除 `/internal/biz/authorize` 与 `/internal/biz/accessible-drawers`（`/auth/me` 保留给 Web 前端和 Harness）；新增 `kernel/app/core/auth_modes.py::AuthMode` 统一核心 `auth_mode`；`web-console/src/lib/api.ts` 成为 `dh_jwt` 唯一读写入口（`getStoredToken` / `setStoredToken` / `clearStoredToken`），`business-services/massage_store/web/main.tsx` 改读 `massage_store_token`，不做 Cookie 化。
- **迁移与验证**：本轮新增两条 Kernel 迁移，Kernel 测试基线修订列表/head 已随启动迁移验证至 `20270105_agent_token_kind`；最小行为锁见 [开发 25](./25-feature-locks.md)。`scripts/verify-all.ps1` 最终全档 `PASS=13 FAIL=0 SKIP=0 exit 0`（Kernel `279 passed`、Harness 含真 PG `48 passed`、业务服务 `9 passed`、web-console `244 passed`）。Hermes 桥 `test_feishu_service.py` + `test_weixin_service.py` 需在 Linux 环境（官方镜像等价 Python 3.14 + 官方 `feishu`/`weixin` 插件 + `vendor/hermes-agent`）运行，20 条全部通过。QA 测试实例 `cplead1218-db-1:15433` 已补建 `_test` 专用库 `drawer_hub_harness_test` 供全档验证使用。

## 0.5 2027-01-02 开发 31 全量落地（M1 / M2 / M3 架构纠偏、200 人并发、千万级检索与权限精简）

- **M1 · 四端拉齐开源 Hermes + 200 轮结构化压缩与 ACL 核验**：
  - 开放 `web_dm` 与 `collab_task` 通道（`kernel/app/schemas/steward.py`、`steward_service.py`、`integrations/hermes-drawer-hub/{event_bridge,hermes_runtime,turn}.py`），`collab_task` 严格仅限 `collab` 空间并物理隔离个人盘；
  - `harness/adapters/hermes/adapter.py` 升级为真实 `ExecutionEngineAdapter`（`HermesAgentAdapter`），经 `/internal/capabilities`、`/internal/turn`、`/internal/artifact` 调度满血开源 Hermes，`collab_graph.py::step_task_execute` 与 `kernel/app/api/routes/chat.py` 均优先接入满血沙盒并在离线时诚实降级；
  - Kernel 新增 `POST /api/v1/internal/harness/validate-refs` 与 `mount-context`；Harness 新增迁移 `0005_harness_compaction_payloads`、`app/compaction.py`（5 槽位状态卡 + 工具载荷外置 + 200 轮冷归档回溯 `history-search` + 预检剥离撤权条目与标旧 `stale`）。
- **M2 · 80–200 人并发扩容基座 + 千万级可插拔混合检索 + `qwen3.7` API + 5 工具**：
  - `hermes_runtime.py` 增加 `FairAssistantQueue` 公平并发槽位与 `DistributedAssistantLock`（Redis 分布式锁）；`runtime_layers.py` 增加 `BwrapSandboxRunner` 资源上限包装与具体 `S3MinioStateStoreImpl`；`ai_client.py` 升级为多 Key/多端点轮询与 429/5xx 故障切换；
  - Kernel 新增迁移 `20270112_retrieval_hnsw_outline`（`(tenant_id, drawer_id)` 复合索引 + 1024 维 `pgvector` 部分表达式 HNSW 索引，兼容低维单测向量）；`pipeline_service.py` 升级结构感知切块与文档骨架大纲；新增 `search_backend.py`（`SearchBackend` 协议 + `PgHybridSearchBackend` RRF + Rerank + 外置集群 ACL 前置过滤契约）；模型台新增 `rerank`（语义精排）槽位并实测接入本机 `qwen3.7-text-embedding`（1024d）与 `qwen3.7-text-rerank`（仅服务 `cloud_allowed`，`local_only`/`disabled` 硬阻断）；
  - `retrieval_tools_service.py` 提供 5 个受隐私闸门保护的只读检索工具（`list_catalog` / `search_hybrid` / `search_exact` / `get_asset_outline` / `read_asset_slice`），同时暴露至 `/api/v1/internal/harness/tools/*`（赋能快问有界多步检索）与 `/api/v1/mcp`（自动注入 Hermes 沙盒）。
- **M3 · 权限「三大块一勾即用 + 折叠高级微调」**：
  - `DrawerWorkspace.tsx` 空间成员授权收敛为「只读 / 协作 / 管理」三档卡片 + `已微调` 徽章 + 折叠「高级微调」；
  - `agentHubLogic.ts` + `AgentHubPanel.tsx` AI 助手委托收敛为「只读顾问 / 日常协作 / 管理助理」三档卡片 + `已微调` 徽章 + 折叠「高级微调」，底层原子授权与 `NON_DELEGATABLE_KEYS` 零削弱。

## 0.6 2027-01-02 开发 31 验收与开发 32 推进

- **开发 31 M1–M3 已验收落地**：提交 `aabf5f1`；白皮书获批修订落笔提交 `5f838b9`。
- **按 [开发 32 总计划](./32-master-product-and-engineering-plan.md) 推进**：Phase 0 安全纠偏（`070952c`）、Phase 1 入口/导航/0 预占配额/待办 4 组/防幻觉（`d2a80f7`）、Phase 2 多形态成品/技能工坊/外部 MCP/全站统一搜索（`424aef5`）与 **Phase 3 桌面端安全出站反向桥/10 层护栏/多账号全链路 E2E** 均已落地；同步细化了 Phase 2 `PreviewWorkbench` 视觉自检徽章接线、`ProjectFilesPane` 直接下载及 `shared-libs`/`integrations` 路径残留。
- **2027-01-02 文档清理**：删除根目录 `视频剪辑/`、已完成使命的一次性开发文档 / 截图（原 10、14+proof、15、16、24、26、27、28+assets、29、30）以及 `scripts/hermes-isolation/2026-12-30.md`、`agent-kit/muse-setup.md`；当前开发文档只剩 01–09、11、13、25、31、32。

## 1. 当前阶段

- **P0 文档定稿：已完成**（2026-12-31）。
- **目录清理 + 三层目录物理迁移 + P2 业务服务独立化：已完成**（2026-12-31，计划文档已清理，历史见 git）：
  - 顶层目录为 `kernel/`、`harness/`、`web-console/`、`business-services/`、`contracts/`、`shared-libs/`、`integrations/`；旧 `backend/`、`frontend/`、`biz/`、`packages/`、`plugins/`、`services/` 与 ACL 空目录壳已全部清理。
  - Kernel 已删除 `biz_host`，改为 `app/biz_registry/` 只读 `business-services/*/module.yaml`；新增 `registered_services` 表与迁移 `20261231_registered_services`、`/api/v1/biz-registry/services`、内部受权桥 `/api/v1/internal/biz/*` 与 `/api/v1/internal/harness/model-config`。
  - `harness/` 为独立 FastAPI 服务（8200，独立库 `drawer_hub_harness`，Alembic `alembic_version_harness`），提供 `/healthz`、快问、会话 CRUD 与 `/chat` 页面。
  - `business-services/massage_store` 已拆为独立 FastAPI（8300）+ 独立库 + 独立 Alembic + 独立 Vite 前端（4300）。
  - `web-console` 已删除业务壳与 `@biz/*` 别名，业务菜单改为 `capabilities.biz_modules[].web_entry_url` 新窗口薄跳转。
- **第一轮 / 第二轮施工：已完成**（原 28/29/30，文档已清理，历史见 git）：2027-01-01 第一轮（AI 真干活、并发池、自动接力、轻成品、验收、模板、MCP 连接器、外通道回调）与 2027-01-02 第二轮（空间级 Fork、外部业务服务事件订阅、离职交接、部门/小组入口、Harness 运行时收口与 P4 生态）均已提交并纳入 [开发 25 功能锁](./25-feature-locks.md)。
- **开发 31 M1–M3：已完成**（提交 `aabf5f1`），详细架构见 [开发 31](./31-enterprise-harness-memory-retrieval-and-acl-ux.md)。
- **开发 32 总计划：Phase 0 → Phase 3 全部完成**——Phase 0（`070952c`）、Phase 1（`d2a80f7`）、Phase 2（`424aef5`）与 Phase 3（桌面端 Tauri `cargo test` 6/6、Kernel `20270115_p3_desktop_devices`、Harness 出站反向桥、Web Console 设备绑定与 3 步向导、WSL `bwrap 0.6.1` 隔离实测与多账号 E2E）均已落地测绿。随后完成全仓工程治理收口：四档分级测试工具 `scripts/dev-fast.ps1`、技能四件套与运行时基元抽离至 `shared-libs/cp_shared/`、7 个超 1,100 行大文件全量拆至 ≤800 行、4 个旧 P1 过渡文件物理删除并补 R7 边界锁。

## 2. 服务清单（2026-12-31）

| 服务 | 目录 | 端口 | 数据库 / 迁移版本表 | 说明 |
| --- | --- | --- | --- | --- |
| Kernel API/worker | `kernel/` | 8000 | `drawer_hub` / `alembic_version`（head `20270115_p3_desktop_devices`） | 底座真相源 + 千万级混合检索 + 5 只读工具 + 外部 MCP 治理 + 桌面设备绑定与双署名审计 |
| Harness | `harness/` | 8200 | `drawer_hub_harness` / `alembic_version_harness`（head `0005_harness_compaction_payloads`） | 薄调度壳：协作 DAG + 快车道 + `HermesAgentAdapter` + 200 轮结构化压缩 |
| Web Console | `web-console/` | 3100（容器 3000） | — | 底座工作台 + 业务菜单薄跳转 |
| 业务服务 `massage_store` API | `business-services/massage_store/api` | 8300 | `drawer_hub_massage` / `alembic_version_biz_massage_store` | 独立样板；无跨层 import |
| 业务服务 `massage_store` 前端 | `business-services/massage_store/web` | 4300 | — | 独立 Vite + React，`npm run build` 输出 `dist/` |
| Hermes 通道服务 | `integrations/hermes-drawer-hub/` | — | — | 飞书 + 个人微信扫码/WS/长轮询，compose profile `hermes-agent` |
| Git 同步客户端 | `shared-libs/drawer-git-sync/` | — | — | 原有客户端 |

根 `compose.yaml` 使用 `kernel/Dockerfile`、`harness/Dockerfile`、`web-console/Dockerfile`、`business-services/massage_store/Dockerfile`、`integrations/hermes-drawer-hub/Dockerfile`；`scripts/postgres-init-service-dbs.sql` 初始化 3 个 database（`drawer_hub`、`drawer_hub_harness`、`drawer_hub_massage`）。

## 3. 常用命令

```powershell
# 一键回归（默认自动探测本机 QA 容器 cplead1218-db-1 / redis-1 与专用库 cp_regression_test）
pwsh -NoProfile -File scripts\verify-all.ps1
# 快速（跳过 ~14 分钟的 Kernel 全量数据库回归）
pwsh -NoProfile -File scripts\verify-all.ps1 -SkipKernelFull
# 可显式指定测试库/Redis（库名必须含 test，脚本会拒绝非 test 库）
pwsh -NoProfile -File scripts\verify-all.ps1 -DatabaseUrl "postgresql+asyncpg://drawer_hub:<pw>@127.0.0.1:15433/cp_regression_test" -RedisUrl "redis://127.0.0.1:16380/15"

# 本地整套服务
docker compose up -d --build
docker compose --profile hermes-agent up -d --build
docker compose config -q

# 旧容器/镜像/构建缓存清理（默认预演；确认后加 -Execute；卷默认保留）
pwsh -NoProfile -File scripts\cleanup-legacy-docker.ps1 -IncludeLegacyCandidates -PruneDangling -PruneBuildCache
pwsh -NoProfile -File scripts\cleanup-legacy-docker.ps1 -Execute -IncludeLegacyCandidates -PruneDangling -PruneBuildCache

# 模型连通性检查（密钥只走环境变量，不回显）
# $env:CP_TEST_LLM_BASE_URL / CP_TEST_LLM_API_KEY / CP_TEST_LLM_MODEL_ID
pwsh -NoProfile -File scripts\test-model-connection.ps1 -Json

# 前端验证（web-console/ 下）
npx tsc --noEmit
node --test src/components/__tests__/*.test.mjs
npm run build

# 业务服务独立前端（business-services/massage_store/web/ 下）
npm install
npm run build
# 本地开发：npm run dev（4300，代理 /api/v1/biz -> 8300、/api/v1 -> 8100）

# 分层单测（kernel\.venv 复用已装依赖）
kernel\.venv\Scripts\python.exe -m pytest kernel/tests/test_biz_boundary.py -q
kernel\.venv\Scripts\python.exe -m pytest harness/tests -q -p no:cacheprovider
kernel\.venv\Scripts\python.exe -m pytest business-services/massage_store/tests -q
```

> Kernel 全量测试参考本轮实测：使用 QA 容器 `cplead1218-db-1:15433` 的专用库 `cp_regression_test`、`cplead1218-redis-1:16380/15`，并设置 `ENABLED_BIZ=''`、`SKIP_STARTUP_BOOTSTRAP=1`、`TEMP/TMP` 指向仓库内 `.tmp\pytest`；实测 **216 passed, 1 skipped**。

## 4. 坑与遗留

- **白皮书未经用户确认不得修改**；不 `git reset --hard`；不 push；不部署远端（是否 commit 以用户当轮明确要求为准）。
- **Windows 文件句柄 / 权限坑**：
  - 旧目录删除失败不是 ACL 问题，而是 Trae CN 对工作区目录持有 File 句柄；用 Sysinternals `handle64.exe -a <路径>` + `-c <句柄> -p <pid> -y` 关闭后可删。本次清理后 `handle64.exe` 与临时脚本已删除。
  - `desktop/src-tauri/target/` 残留的 531 个空目录壳已彻底删除（2026-12-31：`Remove-Item -Recurse` 报“目录不是空的”后，改用 `[System.IO.Directory]::Delete(path, $true)` 成功删除，无需关闭 Trae CN）。`tools/v3-temp/` 已彻底删除。
  - 系统默认 `TEMP` 对 pytest 不可用（会导致 pytest 在仓库根写随机 `blat` 文件），脚本已统一把 Python 测试的 `TEMP/TMP` 指到 `.tmp/verify/pytest`，并在 Node/Next 构建前恢复系统 TEMP。
  - Windows 编辑器索引器会锁旧构建目录（如 `massage_store/web/dist`），本地验证脚本用 `VITE_OUT_DIR` 输出到独立临时目录避开；正常服务器/容器 `npm run build` 仍默认输出 `dist/`。
- **P1 过渡说明**：Kernel 仍保留同名旧 Harness 路由 / 服务（`api/routes/{chat,stewards,agents_hub,channel_runtime,skill_library}.py` 与 8 个 `services/*` 模块）作为无 `harness/` 独立构建时的降级路径，且 `web-console` 保留旧 `ChatPanel`；删除前需确认所有调用方已切到 `harness/` HTTP 桥。
- **业务服务测试已清理零跳过**：拆服前旧同进程集成测试（5 个文件 + `helpers.py`）已删除，`business-services/massage_store/tests/` 当前 10 个独立契约与 app 测试全部常跑、0 skipped。
- **运行中注册回灌（已完成）**：`POST /api/v1/biz-registry/services` 写入 `registered_services` 后，`biz_registry/loader.py` 已通过 `refresh_registry_from_db()` 合并磁盘与数据库登记行，并由「管理后台 → 业务模块」按租户开关。
- **业务服务前端代理仅本地开发配置**：Vite `server.proxy` 把 `/api/v1/biz` 转到 8300、其余 `/api/v1` 转到 8100；生产部署需在前置网关按同路径反代到业务服务与 Kernel。
- **`kernel/app/services/insight_service.py`** 已切至 `model_gateway_service.py`，原 `steward_runtime_service.py` 等 4 个旧 P1 文件已物理删除。
- **脚本内已配置 `kernel/tests/test_v3_database_baseline.py`** 与 `test_hermes_plugin.py` 适配新目录与新迁移；任何后续新增迁移必须同步基线测试的修订列表与 head 断言。

## 5. 下一步建议

1. 本地浏览器按多账号实测 Phase 0–3 全部闭环（登录直达对话 → 协作项目 0 预占拆解与多形态成品预览 → 待办 4 组验收 → 技能工坊与外部 MCP → 生态页桌面端多设备绑定与 3 步向导），汇总体验微调清单后再决定是否部署测试服。
2. 生产 Linux 宿主开启真实 `bwrap` 隔离时使用 `scripts/hermes-service/drawer-hermes-v3` 具名 AppArmor 策略（本机 WSL2 Ubuntu-22.04 已实测 `bubblewrap 0.6.1` `--unshare-all` 退出码 `0`；Windows Docker Desktop 容器默认 seccomp 禁止非特权 userns 属预期宿主机差异）。
3. 遗留坑：业务服务生产前置反代配置按需在上线前补齐；`search_service.py`（968 行）、`massage_store/api/service.py`（956 行）、`collabTasksLogic.ts`（872 行）如后续继续扩展功能时优先按子域拆至 800 行以内。
