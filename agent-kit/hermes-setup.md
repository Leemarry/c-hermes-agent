# Hermes Agent 接入指南（推荐：微信 / 飞书协同闭环）

## 1. 在公司 Web 控制台获取凭证与确认授权
1. 登录公司工作台（默认 `http://localhost:3100`），进入左侧 **【AI 授权与接入台】**。
2. 新建一个 Agent Token（例如命名为 `Hermes-微信办公`），复制生成的一次性 Token（`dh_ag_...`）。
3. 在下方 **【Web 权限确认矩阵】** 中按需勾选允许 Hermes 代办的能力（如检索、上传归档、`1G` 空间审批、或监管专属审批），点击 **【我已确认并开放所选权限】**。

## 2. 配置 MCP Server
在 Hermes Agent 的 MCP 配置中加入以下 HTTP MCP 服务：

```json
{
  "mcpServers": {
    "company-drawer-hub": {
      "transport": "streamable-http",
      "url": "http://localhost:8100/api/v1/mcp",
      "headers": {
        "Authorization": "Bearer <你的_dh_ag_token>"
      }
    }
  }
}
```

同时将本目录下的 [SKILL.md](./SKILL.md) 导入 Agent 的 Skill/指令配置中。

## 3. 开启主动消息触达（二选一或双开）
- **方案 A（推荐，兼容内网/本机电脑）**：运行配套的 [sse_bridge.py](./sse_bridge.py) 监听公司 SSE 长连接，将收到的申请审批、公共大抽屉更新实时转发到您的 Hermes 本地回调或微信/飞书机器人。
- **方案 B（Web 个人直推兜底）**：直接在 Web【AI 授权与接入台】配置您的 **飞书机器人 Webhook** 或 **企业邮箱**，即便您的个人电脑关机也不会遗漏重要审批与公告。
