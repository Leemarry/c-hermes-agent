# Contracts（跨服务契约）

> 跨三层共享的静态契约文件，不放实现代码、不放业务逻辑。

- `biz-module.schema.json`：`business-services/<id>/module.yaml` 校验 schema（`id` / `name` / `version` / `table_prefix` / `api_base_url` / `web_entry_url` / `menu` / `permissions` / `delegation_scopes` / `mcp_tools` / `chat_agent` / `events_subscribed` / `agent_assets`）。
- `mcp-tools.yaml`：业务服务 MCP 工具声明规范（读写属性、权限、参数与返回约定）。
- `events.schema.json`：业务服务事件订阅 / 发布信封格式。

## 删除影响

删除 `contracts/` 不会让已编译服务立即崩溃，但业务服务契约测试与换行业校验失去统一依据；不建议删除。
