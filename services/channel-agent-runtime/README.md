# 独立通道运行时

服务默认关闭。以下步骤会连接已配置的真实通道。离线验收只运行末尾的测试。

1. 在中枢执行 `alembic upgrade head`，确认迁移到 `0006_channel_runtime`。Compose 的 API 在启动时自动迁移。先配置独立数据库、密钥及网络访问范围。
2. 在 Web 授权台为每个挂载创建专用 Agent Token，明确授权目标抽屉和所需工具。读取简报需要 `file:read`。邮件入库还需要文件上传权限和绑定的入库开关。选择自研挂载与自研通道，指定唯一主播报和响应机器人。私聊须先验证本人外部身份。
3. 在部署环境设置 `ENABLE_CHANNEL_RUNTIME=true`，并按下文配置凭证。不要将真实凭证提交到 Git 或写进日志。飞书 OAuth 另在 API 配置 `FEISHU_OAUTH_APP_ID`、`FEISHU_OAUTH_APP_SECRET` 和指向 Web 的 `FEISHU_OAUTH_REDIRECT_URI`，回调路径为 `/identity/feishu/callback`。
4. 在仓库根目录运行 `docker compose --profile channel-runtime up -d --build api channel-runtime`。启动时若中枢不返回挂载策略，进程拒绝连接外部通道。停用时先运行 `docker compose --profile channel-runtime stop channel-runtime`，再关闭总开关并重建 API 容器。

## 配置

单挂载使用 `CHANNEL_RUNTIME_AGENT_TOKEN`、`CHANNEL_RUNTIME_CONTEXT_JSON` 和 `CHANNEL_RUNTIME_OPTIONS_JSON`。后两项分别对应下例的 context 与 options。多挂载只填 `CHANNEL_RUNTIME_POOL_JSON`，每个条目对应一个子进程，以下值均为占位符。

```json
[
  {
    "context": {
      "platform": "feishu_group",
      "external_chat_id": "<会话 ID>",
      "sender_external_id": "<外部用户 ID>",
      "target_mount_id": "<挂载 UUID>"
    },
    "token": "<该挂载的专用令牌>",
    "options": {
      "app_id": "<应用 ID>",
      "app_secret": "<应用密钥>",
      "bot_open_id": "<机器人 open_id>"
    }
  }
]
```

| platform | options 字段 | 当前能力 |
| --- | --- | --- |
| feishu_group、feishu_dm | app_id、app_secret、bot_open_id，可选 image_key | 群内准确提及机器人或本人私聊发送“简报”或 /digest。卡片可用已上传的静态图片 |
| wecom_group | bot_id、secret，可选 ws_url（仅测试覆盖） | 长连接订阅并每 30 秒心跳，群内 @ 机器人发送“简报”或 /digest 后回复流式消息；主动推送 Markdown 简报 |
| weixin_dm | bot_token，可选 api_base（仅测试覆盖） | 个人微信 iLink 私聊：轮询 getupdates、群发前校验目标与回复令牌，发送“简报”或 /digest 回复简报 |
| email | smtp_host、account、password，入库另配 imap_host、folder、drawer_id | SMTP SSL 发送。IMAP 每分钟从本人邮箱指定文件夹最多检查 25 封小于 1 MiB 的未读邮件，只取纯文本，成功后标记已读 |

单挂载还可改用 `CHANNEL_RUNTIME_WEBHOOK_URL` 和至少 32 字符的 `CHANNEL_RUNTIME_WEBHOOK_SECRET`。只接受 HTTPS，不跟随重定向。接收端按原始请求体校验 `X-DrawerHub-Signature` 的 HMAC-SHA256，按 `Idempotency-Key` 去重。请求仅含事件元数据和最多十条标题。

## 验收与排查

Cron 使用上海时间和五段表达式。投递前复核权限，按绑定和去重键领取。领取后进程中断可能漏发，禁止自动重发。总监管可在“运行与投递日志”查看 claimed、sent、failed、skipped，结合审计记录核对挂载和授权。

在安装了 Dockerfile 中的依赖和 pytest 的环境中，从仓库根目录运行 `python -m pytest services/channel-agent-runtime/tests -q`。测试使用模拟接口（含本地 WebSocket/HTTP 模拟通道），不连接真实飞书、企业微信、微信或邮箱；真实通道和 OAuth 仍需在授权的测试租户联调。`ws_url` / `api_base` 仅允许从部署环境覆盖为官方安全协议地址或回环地址，用于隔离联调，不会进入 Web 表单、日志或审计。
