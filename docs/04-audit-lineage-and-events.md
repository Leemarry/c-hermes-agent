# 04. 全链路双账本审计、内容 Diff 与主动事件总线

## 1. 企业级不可篡改双账本设计

系统将“文件内容怎么变的”与“人/AI 干了什么安全动作”拆为两套强关联、只追加不可篡改（Append-Only）的账本。

### 1.1 内容变更与版本账本（Git-Style Version & Diff Ledger）
记录所有资产与 Wiki 知识的演化历史：
* **版本快照（`AssetVersion` / `WikiRevision`）**：
  * 每次文件上传覆盖、分类移动、元信息修改、Wiki 页面编译或人工编辑，生成一条不可变 Commit。
  * 包含字段：`commit_id`, `parent_commit_id`, `drawer_id`, `target_type (asset | wiki_page)`, `author_user_id`, `via_agent_id`, `change_summary`, `diff_payload`。
* **多形态 Diff 对比**：
  * **Markdown / Wiki / 文本类**：完整保存行级 `Unified Diff`，Web 端渲染红绿高亮对比视图，支持任意两版 Diff 与**一键回滚**。
  * **Office / PDF / Excel 类**：除保存完整原文件版本二进制外，保存解析后文本的结构化 Diff + **AI 语义变更一句话摘要**（如：“新增 2 行 SKU 报价，修改付款方式为月结 30 天”）。
  * **图片/图库类**：保留历史版本图片、尺寸/SHA-256 对比及视觉标注变更对比。

### 1.2 安全与操作行为审计账本（Enterprise Security Audit Log）
面向总监管、分监管及抽屉 Owner 的全行为追溯底座（数据库层面禁止应用账号执行 `UPDATE`/`DELETE`）：

* **强制落盘动作全集**：
  * **访问与读取类**：`file.preview`, `file.download`, `file.batch_export`, `wiki.read`, `kb.search`（记录查询关键词与命中范围）；
  * **资产与结构类**：`file.upload`, `file.overwrite`, `file.move`, `file.promote_to_public`, `file.delete_soft`, `wiki.human_edit`, `wiki.ai_compile`, `wiki.rollback`；
  * **空间与协同类**：`drawer.create`, `drawer.dissolve`, `quota.carve`, `quota.reclaim`, `member.invite`, `member.role_change`, `member.kick`, `access.request`, `access.approve`, `access.reject`；
  * **AI 授权与代理类**：`agent_token.create`, `agent_token.revoke`, `delegation.grant_update`（用户在 Web 改了哪些 AI 权限开关！）, `mcp.tool_invoked`。
* **多维双署名身份字段**：
  每条审计记录必须完整携带：
  * `actor_user_id`（责任人主体）
  * `auth_mode`（`web_session` / `agent_mcp` / `agent_api` / `system_worker`）
  * `agent_client_name`（如 `hermes-agent`, `muse`）与 `agent_token_id`
  * `delegation_grant_id`（如果是 AI 代审批或代操作，**精确指向用户在 Web 端签发的那条权限确认记录**！）
  * `source_ip`, `user_agent`, `result (success | denied_rbac | denied_delegation)`。
* **越权拦截日志**：哪怕某个 AI Agent 试图调用一个用户没在 Web 页面勾选开放的接口，系统也会在拦截的同时记入一条 `denied_delegation` 告警日志，用户可在 Web 审计台一眼看见“你的 Agent 刚刚尝试越权执行 XX，已被拦截”。

---

## 2. 主动事件总线与多端实时触达架构

为了实现“员工之间消息互通方便及时、主动性强”，同时兼容员工自带 Agent（可能跑在本地电脑也可能跑在云端），事件系统采取**统一事件标准 + 多通道投递路由器**。

### 2.1 核心事件目录（Event Catalog）

| 事件类型 | 触发时机 | 默认受众 |
| :--- | :--- | :--- |
| `drawer.file_published` | 公共大抽屉或协同抽屉有新文件/新版本发布 | 订阅该抽屉/分类的成员与对应 Agent |
| `drawer.wiki_updated` | LLM Wiki 增量编译完成关键知识页更新 | 订阅该主题的成员 |
| `access.request_created` | 有人申请加入协同抽屉或受限公共大抽屉 | 目标抽屉 Owner / 分监管 / 超管（带快捷审批负载） |
| `access.request_decided` | 申请被批准或驳回 | 申请人与申请人的 Agent |
| `governance.candidate_pending` | 公共大抽屉有新投稿待分监管/总监管审核 | 对应分监管 / 总监管（带摘要 Diff 与快捷审批负载） |
| `drawer.member_revoked` | 成员被踢除出协同抽屉 | 被踢成员通知 + **内部检索/SSE强制断链指令** |
| `alert.conflict_detected` | 检测到上传文件与已有有效文件发生内容冲突 | 上传者 + 抽屉管理员 / 分监管 |
| `digest.periodic` | 每日早报/周报汇总 | 各员工按个人偏好订阅 |

### 2.2 员工订阅自定义规则（`NotificationSubscription`）
员工可在 Web 个人通知中心（或通过已授权 Agent）精细设置接收规则：
* **按抽屉与分类订阅**：比如“3人协同抽屉：实时推送每条变更”；“公司公共客户大抽屉：只实时推送标签包含 `重点客户` 的更新，其余进每日 18:00 汇总”。
* **免打扰与级别门槛**：设置紧急通知（审批请求、`@我`、权限变更、冲突预警）永远即时送达，普通动态可合并降噪。

### 2.3 双轨推送路由器（Push Dispatcher，企业级异步解耦）

因为员工的 Hermes / Muse 部署位置各不相同，且外部 Webhook/SMTP 绝不能阻塞业务请求事务，系统采用**“SSE 即时发布 + 外部通道异步队列”**：
- **Web 浏览器 & Agent SSE 秒级直推**：核心业务事务提交的同时，事件写入 `event_deliveries`（含 `is_read` 未读状态）并毫秒级发布至 Redis Pub/Sub `user_events:{user_id}`；Web 工作台通过带 `Authorization: Bearer` 头部的流式 `fetch` 自动重连实时弹窗、更新红点角标与刷新页面（禁止把 JWT 放入 URL 查询参数，避免进入访问日志）；
- **“与我相关”精确路由（零越权扩散）**：除审批流事件推给总监管/分监管/抽屉主外，协同抽屉改动、文件流转（`promote`）、Wiki 更新、分类调整会自动通知**当前仍有权访问该目标的抽屉成员、最源头上传人（`origin_uploader_id`）、历史版本编辑者及点对点分享接收人**（实时校验 ACL 防止越权泄露；公共全员抽屉默认仅推给订阅者/监管/贡献者避免群发噪声）；
- **外部通道异步投递队列（`drawer:notify_queue`）**：Webhook（HMAC-SHA256）、飞书机器人与 SMTP 邮件投递由后台 `worker` 异步消费执行（带失败重试与状态回写），彻底避免慢外部网络拖垮 API 接口响应。

---

## 3. “无需打开浏览器”的对话式动作闭环协议

每一条推送给 Agent 的**可交互事件（Actionable Event）**，都会在 JSON Payload 中附带结构化的建议动作与上下文 ID：

```json
{
  "event_id": "evt_982341",
  "event_type": "access.request_created",
  "summary": "员工【张三】申请加入【核心客户大抽屉】(权限: 仅在线预览, 理由: 跟进华南Q4项目)",
  "context": {
    "request_id": "req_4421",
    "drawer_id": "drw_public_vip",
    "applicant_name": "张三",
    "requested_role": "viewer_preview"
  },
  "suggested_actions": [
    {
      "action": "approve",
      "mcp_tool": "governance_decide_access_request",
      "required_scope": "governance:approve_access"
    },
    {
      "action": "reject",
      "mcp_tool": "governance_decide_access_request",
      "required_scope": "governance:approve_access"
    }
  ]
}
```

当用户的 Agent（如 Hermes）把这条摘要转发到用户的微信或飞书后，用户口头回复“同意给 7 天”，Agent 读取 `context.request_id` 并调用对应 MCP Tool 即可瞬间闭环——**同时若该用户未在 Web 页开放 `required_scope`，Agent 会直接收到明确引导提示：“请先登录 Web 授权台开启对应权限，或前往 Web 待办审批”**，绝不盲目越权。
