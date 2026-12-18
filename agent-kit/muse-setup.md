# Muse Agent 接入指南

## 1. Token 与权限确认
登录 Web 控制台 **【AI 授权与接入台】** 创建 `Muse` 类型 Token 并勾选确认您允许 Muse 代为执行的权限范围。

## 2. 接入方式
- **支持 MCP 的 Muse 版本**：直接配置 Streamable HTTP MCP 端点 `http://localhost:8100/api/v1/mcp`（附 `Authorization: Bearer dh_ag_...`）。
- **REST API 接入**：直接调用 `http://localhost:8100/api/v1/search`、`POST /api/v1/drawers/{id}/assets` 等标准 REST 接口，所有请求同样受 Web 确认授权门控。
- **实时主动提醒**：配合运行 `sse_bridge.py` 或在 Web 配置 Webhook 回调接收 `wechat-ilink-muse-bridge` 转发事件。
