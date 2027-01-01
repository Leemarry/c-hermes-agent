# harness/web-chat · Web 对话侧与 Harness 的对接契约（Lane D）

> 属于 ② AI Harness 层的前端资源目录。
> `index.html` 是 Harness `GET /chat`（`harness/app/main.py`）返回的旧版独立快问页，`harness/tests/test_harness_service.py` 断言该页面 200 且含「Harness 对话」——**本轮未改动它**。
> 新的站内轻群聊 / 进度卡 / 报告预览卡 / 统一输入框组件位于 `web-console/src/components/{space-chat,run-progress,composer}/`，统一经 `web-console/src/lib/space-chat-api.ts` 对接下面的契约（冻结字段见 `docs/development/17-collab-tasks-execution/01-contracts-spec.md` §4）。

## 1. 运行事件流（SSE，契约 §4.2）

- **订阅地址（本 Lane 暂定，待统筹与 Lane B 裁决）**：`GET /api/harness/runs/{run_id}/events`
  - 契约 §4.2 只冻结了事件信封字段与 10 种 `type`，未写明订阅路径；按 §4.3 的 `/api/harness/runs/{run_id}/...` 命名习惯暂定 `/events`（见 `space-chat-api.ts` 的 `runEventsPath`，唯一定义点，改一处即可全量切换）。
  - 请求头：`Accept: text/event-stream`、`Authorization: Bearer <token>`；断线重连带 `Last-Event-ID: <已收到的最大 seq>`。
  - 每条 `data:` 是一行 JSON 信封（示例）：

```json
{
  "event_id": "evt_07",
  "run_id": "run_01abc",
  "thread_id": "drawer:d1:goal:g1:room:r1",
  "seq": 7,
  "type": "awaiting_approval",
  "ts": "2027-01-01T01:00:02.600Z",
  "step_id": "step_await_approval",
  "step_label": "等待确认计划变更",
  "duration_ms": null,
  "status": "waiting",
  "evidence_tier": null,
  "payload": { "proposal_id": "prop_1", "summary": "把「验收」拆成两步并指派给李工" }
}
```

- 前端消费规则（`web-console/src/components/run-progress/runProgressLogic.ts`）：
  - 幂等：重复 `event_id` 或 `seq ≤ 已收最大 seq` 直接忽略（支持 Last-Event-ID 重放）；
  - 坏 JSON / 非事件形状跳过并回调 `onMalformed`，不打断后续事件；`event: ping` / `heartbeat` 忽略。

| `type` | 进度卡表现 |
| --- | --- |
| `run_started` | 状态→执行中，记运行开始时间 |
| `step_started` | 新增/点亮步骤（进行中）；上一轮 `waiting` 步骤自动收口为已完成 |
| `step_completed` | 步骤 done / failed / waiting；`duration_ms`（缺省按 `ts` 差）决定瀑布条长度；`evidence_tier` 决定四分级标签 |
| `tool_call` | 折叠日志 +1 条（`payload.tool_name`、`payload.summary` / `args`）；对应步骤 `toolCount + 1` |
| `awaiting_approval` | 状态→等待确认；`payload.proposal_id / summary`；提示去聊天里的提案确认卡点「同意」或「我说怎么改」 |
| `delivery_check` | 交付自检项 `payload.checks[]`（`id`、`label`、`passed`、`detail`、`evidence_tier`），也兼容 `payload.items` 或单对象 |
| `queue_updated` | 进度卡「待发送 N 条」（`payload.queued_count` / `count`） |
| `report_ready` | 记 `payload.report_asset_id`（或 `asset_id`）与 `payload.title`，聊天里出现 `report_card` 消息 |
| `run_finished` | 状态→已完成；仍未收口的 running / waiting 步骤以本事件 `ts` 收口 |
| `run_failed` | 状态→执行失败；运行中步骤标失败；`payload.error / message` 写入错误条 |

- 四分级证据标签：`verified` 原文 · `derived` 推导 · `inferred` 推断 · `unknown` 未知（文字常显，不靠颜色单独表意）。

## 2. 待发送队列 `run_inbox`（§4.3）

| 方法 | 路径 | 请求体 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/harness/runs/{run_id}/inbox` | — | 返回 `{ items: [...] }`（也兼容数组 / `{inbox}`） |
| POST | `/api/harness/runs/{run_id}/inbox` | `{"content": "...", "mode": "queue"}` | 运行中默认排队「待发送」，不打断当前运行 |
| POST | `/api/harness/runs/{run_id}/inbox/{item_id}/promote` | — | 对应输入框队列项的「追加到本次」 |
| DELETE | `/api/harness/runs/{run_id}/inbox/{item_id}` | — | 对应队列项的「× 撤回」 |

## 3. 提案确认 → 恢复运行（§2.3 + §4.3）

前端在消息内的提案确认卡上点「同意」或「我说怎么改」时（`decideProposalAndResume`）：

1. 先调 Kernel 真相源 `POST /api/v1/drawers/{drawer_id}/collab/proposals/{proposal_id}/decide`，body `{action, counter_note?}`；
   过期或非 pending 返回 **409** → 卡片置灰并显示「已作废，原计划不变」，**不会**走到 Harness。
2. 成功后若消息 payload 带 `run_id`，再调 `POST /api/harness/runs/{run_id}/resume`，body `{proposal_id, action, counter_note?}`；
   resume 失败不回滚已生效的决策，只在面板上提示「计划已确认，但通知 AI 继续执行失败」。

## 4. 单页 HTML 报告安全约束（§5）

- Harness 产出的报告是**自包含单页 HTML**：不引外网 CDN / 远程脚本，也不依赖 Harness 自身的 Cookie。
- 前端只在 `<iframe sandbox="allow-downloads" srcDoc={html} referrerPolicy="no-referrer">` 里预览（`ReportPreviewCard.tsx` 的 `REPORT_IFRAME_SANDBOX = "allow-downloads"`）；
  **任何位置禁止 `dangerouslySetInnerHTML`**，沙箱不开放脚本执行、同源访问与顶层跳转，报告脚本即使存在也不会执行、读不到宿主 DOM 与登录态。
- 报告正文：`GET /api/v1/assets/{report_asset_id}/content`（带 `Authorization: Bearer <token>`，走底座 ACL 与隐私出口闸门）；
- 回存空间：`POST /api/v1/drawers/{drawer_id}/assets`（multipart `file=<title>.html`，复用现有上传 / `AssetVersion` 通道，不新建绕过 ACL 的目录）；一键下载走浏览器端 Blob + `a[download]`，不发网络请求。

## 5. 轻群聊刷新、更早消息与实时接入（`SpaceChatPanel`）

- **首次加载 / 刷新最新**：`GET /api/v1/drawers/{drawer_id}/chat/messages?limit=50`；面板头部（有 `token` 时）有「刷新消息」按钮，`pollIntervalMs`（毫秒，可选）可打开定时刷新，用来看到 `@助手` 之后 AI 异步写回的回复、提案卡与报告卡。
- **加载更早消息**：列表接口返回 `next_cursor` 时，消息流顶部出现「加载更早消息」按钮，调用 `GET .../chat/messages?cursor=<next_cursor>&limit=50`，按 `id` 去重合并。
- **外部实时推送**：接入方（WebSocket / SSE 回调 / 轮询）拿到新消息后，通过 `incomingMessages` prop 传入即可按 `id` 去重并入消息流；`initialMessages` 变化也会合并。
- **权限实时失效**：列表、刷新、加载更早、发送、提案确认、报告读取、回存空间任意一个返回 403，面板立刻切到无权限态（不再显示输入框与消息）。
- **`harnessBase`**：`SpaceChatPanel` 与 `UnifiedComposer` 都接收 `harnessBase`（默认同源），`decide` 成功后的 `/resume` 与 `inbox` 队列调用会透传该前缀。

## 6. 待发送队列的恢复

- `UnifiedComposer` 在未受控（不传 `queue` prop）且带 `token` + `runId` 时，挂载 / 切换 run 会先 `GET /api/harness/runs/{run_id}/inbox` 拉回已有队列并按 `id` 与本地已入队项合并；受控模式下完全以 `queue` prop 为准（由页面调用 `listInbox` 维护）。

## 7. 部署前提

- Kernel `/api/v1/*` 沿用现有 Next 代理；`/api/harness/*` 需要网关或反向代理转发到 Harness 服务。
- `space-chat-api.ts` 的所有 Harness 调用都接受 `harnessBase` 参数（默认同源），可按部署注入前缀；`UnifiedComposer`、`SpaceChatPanel` 原样透传。
