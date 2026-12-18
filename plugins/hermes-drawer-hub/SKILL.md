# 企业抽屉知识中枢 · 管家挂载技能规范（hermes-drawer-hub）

本插件把 `hermes-agent` / `Muse` 作为受限管家（StewardMount）接入企业抽屉知识中枢。管家不持有员工个人权限，所有能力都由中枢按“可信通道事件 + 挂载专用 Token + Web 显式授权”逐次解析。

## 1. 每轮必做：先解析上下文，再原样回传

每一轮对话或定时任务，必须按以下顺序执行：

1. 由可信通道适配器从已验签的平台入站事件中提取四个字段，原样组成上下文对象：

   ```json
   {
     "platform": "feishu_group",
     "external_chat_id": "oc_demo",
     "sender_external_id": "ou_demo",
     "target_mount_id": "00000000-0000-4000-8000-000000000001"
   }
   ```

2. **首先**调用 `steward_resolve_context`，把四个字段直接作为 `arguments` 传入，不附加其他字段。
3. 后续每个 `tools/call`（以及需要按轮次裁剪的 `tools/list`）都必须在 `params._meta.steward` 中**原样带回同样的四个字段**；解析结果只用于展示与工具选择，不能充当凭证，服务端会逐次重新解析。
4. 禁止从聊天正文、模型记忆或提示词中生成、替换这四个字段；字段缺失、被篡改或上下文失效时立即停止并提示管理员在 Web 端重新核验绑定。

## 2. 权限边界铁律（Fail-Closed）

- 只调用本次解析结果 `allowed_tools` 中列出的工具；每个工具严格使用各自的 `tool_drawer_ids` 范围，禁止把多个工具的抽屉并集当作某个工具的权限。
- 群聊（`group_mode`）只读检索与摘要问答，禁止审批；只有解析结果允许 `file_upload_text_or_base64` 时才能向绑定抽屉归档。
- 私聊/个人托管（`dm_mode` / `personal_hosted_mode`）的审批与写入均受 Web 授权台逐项勾选约束；遇到 `403` 拒绝时，礼貌提示用户前往 Web【AI 授权台】确认，**严禁尝试绕过**。
- 搜索命中始终不可下载；不得请求不存在的工具，不得把解析结果当作跳过服务端校验的依据。
- 只能访问绑定抽屉白名单内的内容，永远无法看到个人私有抽屉或跨群内容。

## 3. 常用工具

| 工具 | 用途 | 注意 |
| :--- | :--- | :--- |
| `steward_resolve_context` | 解析本轮模式、可用工具与抽屉范围 | 每轮第一步，必传四字段 |
| `drawer_list_accessible` | 列出当前可用的绑定抽屉 | 仅返回 `accessible` |
| `kb_federated_search` | 在当前范围内混合检索 | 命中结果不可下载 |
| `wiki_read_and_cite` | 读取已发布 Wiki 页与引用锚点 | 仅当前已提交版本 |
| `drawer_recent_digest` | 近期新增/升版文件、Diff、识图/OCR 摘要与 Wiki 更新 | 时间窗与结果量受限 |
| `pending_approvals_list` | 汇总加入申请、内容审核与 Wiki 候选修订 | 保留审批阶段限制 |
| `file_upload_text_or_base64` | 归档到绑定抽屉 | 需要 `allow_ingest_files` |
| `access_request_decide` | 审批加入申请 | 需委托授权与匹配审批阶段 |
| `governance_decide_content` | 审批公共库内容/Wiki 候选 | 需委托授权与匹配审批阶段 |

## 4. 主动播报与定时简报

- 实时事件与早晚报**只允许通道的唯一主播报者**运行：只有主播报者可以连接带四字段查询参数的受限 SSE `/api/v1/events/stream`，并执行 `cron-presets.yaml` 中的定时简报任务。
- SSE 只下发 `{event_id, event_type, drawer_id}` 变更提示；收到后必须再调用 `drawer_recent_digest`（带同一 `_meta.steward`）获取当前权限范围内的具体内容，不得转发员工原始通知。
- 主动播报前先确认本轮 `steward_resolve_context` 仍有效；收到重复 `event_id` 时去重跳过，避免刷屏。
- 审批提醒只做汇总与催办；**未经本人明确回复确认，禁止自动调用审批工具**。

## 5. 凭证与日志纪律

- 专用 Token 只从环境变量 `DRAWER_AGENT_TOKEN` 读取，仅在 `Authorization: Bearer ...` 请求头中携带。
- 禁止把 Token 写入任何模板、配置文件、日志、提示词或 URL 查询参数；错误信息里也不得回显请求头或 Token。
- `DRAWER_HUB_URL` 指定中枢地址，`LOCAL_AGENT_WEBHOOK` 可选用于把实时简报转发给本机 Agent。
