# WorkBuddy 只读知识任务

在工作台「生态连接」新建独立凭证。勾选 `harness:run` 和 `kb:search` 并将两项的白名单都限制到目标抽屉。不要复用飞书助手凭证。

支持 HTTP MCP 的客户端可直接连接 `https://公司域名/api/v1/mcp`，在受保护的请求头中传入 Bearer 凭证。仅选择 `harness_task_run`，参数是 `drawer_id` 和 `prompt`。权限由中枢再次检查。

支持本机命令的客户端可用 Python 3.12 安装 httpx，注册命令 `python workbuddy.py`。由本机密钥管理器设置 `DRAWER_AGENT_TOKEN`，另设 `DRAWER_HUB_URL`（域名根地址）与 `DRAWER_ID`。从标准输入传入问题，标准输出返回 JSON 答案、出处和状态。输出包含内部资料，仅向获准接收该抽屉数据的客户端开放。失败时返回非零退出码。
