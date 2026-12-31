## 豆包导出文件

如需把豆包中由你选定的笔记存入抽屉，请导出 Markdown 或纯文本到专用中转目录，再按 [doubao-sync](./doubao-sync/README.md) 上传。中转工具不读取账号 Cookie 或聊天记录。

## SSE 主动提醒

请在 Web「AI 授权台」为 Muse 创建独立 Agent Token，并开启 `file:read`，将抽屉白名单限制到需要接收事件的范围。然后在 Web 通知偏好中开启「转推给 Agent」。当前 SSE 没有单独的 `events.stream` 委托 scope，订阅仍会由中枢按 `file:read`、用户状态和抽屉分类 ACL 逐条复核。

在 Muse 所在机器配置环境变量，令牌只放在本机环境中：

```sh
export DRAWER_HUB_URL="https://公司域名"
export DRAWER_AGENT_TOKEN="dh_ag_..."
export LOCAL_AGENT_WEBHOOK="http://127.0.0.1:8765/events" # 可选，本机 Agent 的回调地址
python agent-kit/sse_bridge.py
```

桥接器只会把中枢授权后的文件事件转给回环地址 `127.0.0.1` 或 `::1` 上的回调。回调服务需要由本机 Muse 集成提供，且应只接收并处理文件事件。不要把 Token 放进 URL、配置模板或聊天记录。
