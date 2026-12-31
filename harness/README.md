# Harness（Agent Harness 服务）

> 属于「② Agent Harness」层：独立 FastAPI 服务（原 `services/harness-agent/` 改名并扩充）。只经 HTTP 调 Kernel，不 import Kernel 源码、不直连 Kernel 数据库；权限与隐私出口闸门由 Kernel 把关。

## 当前能力（2026-12-31 第二轮整理）

- 独立端口 `8200`，健康检查 `GET /healthz`、`GET /api/v1/healthz`。
- 自带 Web 对话页 `GET /chat`（源码 `web-chat/index.html`）：填写 Token 后即可发起快问、查看会话与引用；模型降级时显示原因。
- 独立数据库：`HARNESS_DATABASE_URL`（默认 `postgresql+asyncpg://drawer_hub:drawer_hub_secret@db:5432/drawer_hub_harness`），Alembic 版本表 `alembic_version_harness`，表 `harness_chat_sessions` / `harness_chat_messages`。
- 接口：`GET /api/v1/chat/assistants`（内置只读快问）、`GET/POST/DELETE /api/v1/chat/sessions...`、`POST /api/v1/chat/ask`。
- 身份：每个请求需 `Authorization: Bearer <token>`，`app/dependencies.py` 先调 Kernel `GET /api/v1/auth/me` 得到用户与租户；会话按 `user_id` 隔离。
- 问答：`app/llm.py` 先经 Kernel `POST /api/v1/search` 取隐私过滤后的 hits；模型配置优先经 Kernel 内部端点 `/api/v1/internal/harness/model-config`（带 `X-Service-Token`）获取；无可用模型或调用失败时降级为检索摘要 + citations，`model_used` 标 `search-only` 并在 `model_error` 给出原因。
- 本地联调可设 `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL_ID` 作为 Kernel 模型台缺省兜底（仅当 Kernel 未配置默认文本模型时生效，密钥不落库不写日志）。
- 源码结构：`app/main.py`（create_app 装配）｜`app/routes/chat.py`（HTTP 编排）｜`app/dependencies.py`（身份依赖）｜`app/schemas.py`（请求响应模型）｜`app/llm.py`（模型调用与降级）｜`app/kernel_client.py`（HTTP-only 客户端）｜`app/store.py`（SQL/内存存储）。
- `engine.py` 保留原 Engine Protocol 空壳定义，供后续适配。

## 运行与验证

```powershell
cd harness
alembic upgrade head
uvicorn app.main:app --host 0.0.0.0 --port 8200
# 或在仓库根（本机建议禁用 cacheprovider，避免 .pytest_cache 句柄导致收尾挂起）：
kernel\.venv\Scripts\python.exe -m pytest harness/tests -q -p no:cacheprovider
```

## 尚未迁入（见 docs/development/09-handover.md）

旧 Kernel 的我的助手 / 模型循环 / 定时 / 沙盒 / 通道 / skill 库路由与服务仍在过渡兼容；`web-console` 的旧对话入口尚未切到本服务的 `/chat`。删除 `harness/` 不影响 Kernel 导入与边界测试，但会失去新快问服务。

## 删除影响

删除 `harness/` 只影响独立 Harness 服务与快问，Kernel / 业务服务核心照常（旧 Kernel 过渡路由除外，见交接文档）。
