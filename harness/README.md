# Harness（独立薄调度壳服务）

> 属于「② 平台薄调度壳」层：独立 FastAPI 服务，只经 HTTP 调 Kernel 与满血开源 `Hermes Agent`，不 import Kernel 源码、不直连 Kernel 数据库；权限与隐私出口闸门由 Kernel 权威把关。完整架构见 [开发 31](../docs/development/31-enterprise-harness-memory-retrieval-and-acl-ux.md)。

## 当前能力（2027-01-02 · 开发 31 落地）

- **独立端口与健康检查**：端口 `8200`，`GET /healthz`、`GET /api/v1/healthz`（显式回报 PostgreSQL Checkpointer 状态与协作运行开关）。
- **两车道路由与真实 `ExecutionEngineAdapter`**：
  - **快车道（`mode=quick`）**：只读、零个人记忆、有界多步主动检索（`max_steps=6`，调用 Kernel 5 个只读检索工具 `list_catalog` / `search_hybrid` / `search_exact` / `get_asset_outline` / `read_asset_slice`）；
  - **满血执行道（`mode=assistant` 与协作任务 `task_execute`）**：通过 `adapters/hermes/adapter.py::HermesAgentAdapter`（实现 `ExecutionEngineAdapter` 协议）经 `X-Service-Token` + `X-Token-Hash` 调度开源 `Hermes Agent`（`HERMES_AGENT_URL/internal/turn`），支持 `web_dm` 与 `collab_task` 及沙盒工件拉取，离线时诚实降级并标注引擎来源。
- **200 轮企业级结构化压缩安全壳（`app/compaction.py`）**：
  - 自适应窗口预算（`10% / 5% / 15% / 45% / 25%`）、`>=75%` 自动增量压缩与 `/compact [focus]` 手动触发；
  - 5 槽位 JSON 状态卡（保护 `goals_and_redlines`、支持工具大载荷外置 `harness_tool_payloads`）；
  - 每轮开窗前调 Kernel `POST /api/v1/internal/harness/validate-refs` 实时核验 ACL 与版本（撤权瞬时剥离、升版自动标 `stale`）；
  - 200+ 轮冷归档回溯 `GET /api/v1/chat/sessions/{id}/history-search`。
- **团队协作 DAG 编排**：LangGraph + `AsyncPostgresSaver` 检查点（`app/collab_graph.py`、`app/run_manager.py`、`app/routes/runs.py`），支持提案暂停/打回重跑、高危动作门闸、并发池排队与自动接力。
- **独立数据库与迁移**：`HARNESS_DATABASE_URL`（默认 `drawer_hub_harness`），版本表 `alembic_version_harness`（head `0005_harness_compaction_payloads`），表含 `harness_chat_sessions`、`harness_chat_messages`、`harness_tool_payloads`、`harness_runs`、`harness_run_events`、`run_inbox`。
- **内置 BYO 网关与 8 个独立运行时模块**：`app/routes/byo.py`（强锁 `model_source=external`）、`app/runtime_services/` 与 `/api/harness/internal/*`。

## 运行与验证

```powershell
cd harness
.\.venv\Scripts\alembic.exe -c alembic.ini upgrade head
.\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8200

# 单测与真 PG 回归（Windows 建议加 -p no:cacheprovider）
.\.venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider
```

## 删除影响

删除 `harness/` 不影响 Kernel 独立启动与 R1–R6 边界测试，但会停用独立薄调度壳、协作 DAG 运行与 200 轮压缩服务。
