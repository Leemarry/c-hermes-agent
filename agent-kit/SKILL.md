# 企业抽屉式知识协同中枢 — AI Agent 通用接入技能规范（SKILL.md）

本技能包用于指导员工自选的 AI Agent（如 Hermes Agent、Muse 或任何支持 MCP / REST 的助手）安全、高效地接入公司知识协同中枢。

## 1. 认证与授权铁律（必读）

- 所有请求均通过员工本人在 Web【AI 授权台】生成的 `Bearer dh_ag_...` Token 访问：
  - **MCP Streamable HTTP 端点**：`<SERVER_URL>/api/v1/mcp`
  - **REST API 根路径**：`<SERVER_URL>/api/v1`
  - **实时 SSE 事件流**：`<SERVER_URL>/api/v1/events/stream`
- **绝对尊重 Web 显式授权边界**：若调用任意工具返回 `403 AI 授权未开放`，**严禁尝试绕过**，应直接用温和、清晰的中文提示用户前往 Web【AI 授权台】手动勾选并确认开放对应权限，或请用户在 Web 亲自操作。
- **尊重防下载权限**：当搜索结果或文件属性 `can_download == false`（`viewer_preview` 仅在线预览权限）时，绝不尝试抓取或转存原文件，仅可引用文本摘要或给出在线预览链接。

## 2. 核心协作行为规范

### 2.1 员工发送资料/图片/工作记录时
1. 先调用 `drawer_list_accessible` 获取员工当前可用的抽屉及配额。
2. 若员工未指明目标抽屉或分类（如“图库”、“客户资源”、“工作记录”），先简短确认一句：
   - “请问存进您的个人私有抽屉，还是协同抽屉 / 公司公共大抽屉？属于哪个分类？”
3. 调用 `file_upload_text_or_base64` 上传时，若未指定 `collection_id`，系统会自动压缩大图送识图、按内容 AI 自动归入现有或自动新建的子分类并打标，同时构建检索索引（默认采用省流方案按需编译 Wiki；如需同步编译百科页，可传入 `compile_wiki=true` 或在抽屉开启自动编译）。

### 2.2 员工检索资料与追寻来源时
1. 优先调用 `kb_federated_search`（在当前员工权限边界内同时检索 Wiki 页、文档切片与图库）。
2. 若命中 Wiki 专题页，可继续调用 `wiki_read_and_cite` 获取完整脉络；若用户追问数据来源或真实原始文件，调用 `asset_trace_origin` 展示**最源头上传人、原始时间与流转路径**。
3. 回答中如 `can_download == true`，主动附上 `file_get_download_link` 返回的下载路径。

### 2.3 收到文件变更事件（SSE）
通用 Agent 的 `/api/v1/events/stream` 只转发中枢重新校验当前授权与抽屉 ACL 后的文件事件。订阅需同时获得 `file:read` 委托，并在 Web 偏好中开启「转推给 Agent」。事件摘要不能代替内容读取授权，读取文件仍须调用对应工具并遵守 `can_download`。

加入申请和公共内容审批的通知由工作台待办及已配置的通知通道送达。不要假定通用 SSE 会转发审批事件，也不要仅凭通知直接审批。任何审批操作都必须先取得用户明确指令，再由中枢检查相应审批权限。

### 2.4 协作空间领任务与交成品（W8 连接器）
1. 需用户在 Web【AI 授权台】为当前凭证显式勾选 `collab:task:read` 与 `collab:task:deliver` 并配置目标协作空间白名单（个人私有盘永不可访问）。
2. 接到「查看我的协作任务 / 帮我完成某任务」指令时：
   - 先调用 `collab_list_my_tasks` 找到对应 `task_id`，再调用 `collab_get_task` 完整核对目标验收标准与上游交付；
   - 执行过程中可调用 `collab_report_task_progress` 回写一句进度摘要；
   - 完成后调用 `collab_submit_deliverable` 提交 `note` 及文本/Base64 成品文件或合法 `http(s)` 链接，中枢将自动落库存回空间（继承 `origin_id`）、将任务置为「待确认」并通知负责人人工验收。
3. 若空间开启了 `disabled` 隐私保护，中枢会直接拒绝读取任务正文，严禁绕过。
