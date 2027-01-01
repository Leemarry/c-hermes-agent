# WorkBuddy 只读知识任务

在工作台「生态连接」新建独立凭证。勾选 `harness:run` 和 `kb:search` 并将两项的白名单都限制到目标抽屉。不要复用飞书助手凭证。

支持 HTTP MCP 的客户端可直接连接 `https://公司域名/api/v1/mcp`，在受保护的请求头中传入 Bearer 凭证。仅选择 `harness_task_run`，参数是 `drawer_id` 和 `prompt`。权限由中枢再次检查。

支持本机命令的客户端可用 Python 3.12 安装 httpx，注册命令 `python workbuddy.py`。由本机密钥管理器设置 `DRAWER_AGENT_TOKEN`，另设 `DRAWER_HUB_URL`（域名根地址）与 `DRAWER_ID`。从标准输入传入问题，标准输出返回 JSON 答案、出处和状态。输出包含内部资料，仅向获准接收该抽屉数据的客户端开放。失败时返回非零退出码。

## 协作空间领任务与交成品（MCP）

如需让 WorkBuddy 或任意支持 HTTP MCP 的外部 AI 工作台直接读取你的协作任务、汇报进度并回传成品：

1. 在工作台「AI 授权台」为该外部客户端新建独立凭证（`dh_ag_...`），勾选：
   - `collab:task:read`（读取我负责与待我确认的任务详情及验收标准）
   - `collab:task:deliver`（提交任务交付物、回存空间并流转至待确认，及汇报一句进度）
   并将两项的白名单严格限制到目标协作空间（个人私密空间永不开放给外部连接器）。
2. 在外部客户端添加 MCP 地址 `https://<公司域名>/api/v1/mcp`（或本地 `http://127.0.0.1:8100/api/v1/mcp`）并传入 Bearer 凭证。
3. 可直接调用以下 4 个工具：
   - `collab_list_my_tasks`：列出获准协作空间内我负责 / 待我确认的任务；
   - `collab_get_task`：读取任务说明、目标验收标准、前置依赖与已有交付物；
   - `collab_report_task_progress`：写入一句当前进展到任务卡；
   - `collab_submit_deliverable`：提交交付说明、文本/Base64 成品文件或链接，自动存回空间（保 `origin_id`）并将任务置为「待确认」、通知负责人验收。
4. 若外部客户端（如暂未开放 HTTP MCP 的豆包端）无法直连 MCP，请继续使用 `agent-kit/doubao-sync/` 半自动导出上传流程，不伪造自动接入。
