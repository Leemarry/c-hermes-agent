/**
 * 站内轻群聊 / 运行事件流 / 待发送队列 / HTML 报告 的接口客户端（Lane D 单一数据层）。
 * 只按 01-contracts-spec.md 冻结契约对接：
 * - 轻群聊：/api/v1/drawers/{drawer_id}/chat/messages（§3.3）
 * - 提案决策：/api/v1/drawers/{drawer_id}/collab/proposals/{proposal_id}/decide（§2.3）
 * - Harness：/api/harness/runs/{run_id}/inbox | promote | resume（§4.3）与 SSE 事件流（§4.2）
 * - 报告：走现有资产内容 / 上传接口（§5），不新建绕过 ACL 的目录。
 */
import { openSseStream } from "./sse";

export type ChatMsgType = "text" | "asset_ref" | "ai_command" | "proposal_card" | "report_card" | "system_event" | "action_gate_card";
export type ChatSenderType = "user" | "agent" | "system";
export type ProposalAction = "approve" | "counter_propose" | "reject";

export interface SpaceChatMessage {
  id: string;
  room_id?: string;
  drawer_id?: string;
  tenant_id?: string;
  sender_type: ChatSenderType | string;
  sender_user_id?: string | null;
  sender_agent_token_id?: string | null;
  msg_type: ChatMsgType | string;
  content_text: string;
  reply_to_message_id?: string | null;
  payload_json?: Record<string, unknown> | string | null;
  mentions_assistant?: boolean;
  created_at: string;
}

export interface ChatMessageCreateBody {
  content_text: string;
  msg_type: ChatMsgType;
  mentions_assistant?: boolean;
  reply_to_message_id?: string | null;
  payload_json?: Record<string, unknown>;
}

export interface ChatMessagePage {
  messages: SpaceChatMessage[];
  next_cursor: string | null;
}

export interface InboxItem {
  id: string;
  run_id?: string;
  content: string;
  mode?: string;
  status: "queued" | "promoted" | "cancelled" | "consumed" | string;
  created_at?: string;
}

export type RunEventTypeWire =
  | "run_started"
  | "step_started"
  | "step_completed"
  | "tool_call"
  | "awaiting_approval"
  | "delivery_check"
  | "queue_updated"
  | "report_ready"
  | "run_finished"
  | "run_failed";

/** 01-contracts-spec.md §4.2 SSE 事件信封（线上格式，与 runProgressLogic.RunEvent 结构一致）。 */
export interface RunEventWire {
  event_id: string;
  run_id: string;
  thread_id: string;
  seq: number;
  type: RunEventTypeWire;
  ts: string;
  step_id?: string | null;
  step_label?: string | null;
  duration_ms?: number | null;
  status?: string | null;
  evidence_tier?: string | null;
  payload?: Record<string, unknown> | null;
}

export class SpaceChatApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.name = "SpaceChatApiError";
    this.status = status;
  }
}

export const API_BASE = "/api/v1";
export const HARNESS_PREFIX = "/api/harness";

const enc = encodeURIComponent;

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

/* 路径构造 ------------------------------------------------------------------ */

export function chatBase(drawerId: string): string {
  return `${API_BASE}/drawers/${enc(drawerId)}/chat`;
}
export function chatMessagesPath(drawerId: string, opts: { cursor?: string | null; limit?: number } = {}): string {
  const sp = new URLSearchParams();
  if (opts.cursor) sp.set("cursor", opts.cursor);
  sp.set("limit", String(opts.limit ?? 50));
  return `${chatBase(drawerId)}/messages?${sp.toString()}`;
}
export function chatSendPath(drawerId: string): string {
  return `${chatBase(drawerId)}/messages`;
}
export function proposalDecidePath(drawerId: string, proposalId: string): string {
  return `${API_BASE}/drawers/${enc(drawerId)}/collab/proposals/${enc(proposalId)}/decide`;
}
/** Harness 与 Kernel 不同服务：默认同源（网关把 /api/harness 转发到 harness），可注入 baseUrl。 */
export function harnessUrl(path: string, harnessBase = ""): string {
  const base = (harnessBase || "").replace(/\/+$/, "");
  return `${base}${path}`;
}
export function runsPath(): string {
  return `${HARNESS_PREFIX}/runs`;
}
export function inboxPath(runId: string): string {
  return `${HARNESS_PREFIX}/runs/${enc(runId)}/inbox`;
}
export function resumePath(runId: string): string {
  return `${HARNESS_PREFIX}/runs/${enc(runId)}/resume`;
}
/** 冻结契约路径：GET /api/harness/runs/{run_id}/events。 */
export function runEventsPath(runId: string): string {
  return `${HARNESS_PREFIX}/runs/${enc(runId)}/events`;
}
export function assetContentPath(assetId: string): string {
  return `${API_BASE}/assets/${enc(assetId)}/content`;
}
export function drawerAssetsPath(drawerId: string): string {
  return `${API_BASE}/drawers/${enc(drawerId)}/assets`;
}

/* 底层请求 ------------------------------------------------------------------ */

async function errorFromResponse(resp: Response): Promise<SpaceChatApiError> {
  let msg = `请求失败 (${resp.status})`;
  try {
    const body = await resp.json();
    if (body?.detail) msg = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
  } catch {
    /* non-json error body */
  }
  return new SpaceChatApiError(resp.status, msg);
}

async function request<T>(url: string, token: string | null | undefined, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers || {});
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const isForm = typeof FormData !== "undefined" && init.body instanceof FormData;
  if (init.body && !isForm && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  let resp: Response;
  try {
    resp = await fetch(url, { ...init, headers });
  } catch {
    throw new SpaceChatApiError(0, "无法连接服务，请检查网络后重试");
  }
  if (!resp.ok) throw await errorFromResponse(resp);
  if (resp.status === 204) return undefined as T;
  // 200/201 空响应体（例如某些实现里 DELETE 返回 200 无 body）不能当 JSON 解析失败误报。
  const text = await resp.text();
  if (!text.trim()) return undefined as T;
  try {
    return JSON.parse(text) as T;
  } catch {
    throw new SpaceChatApiError(resp.status, "服务返回的数据无法解析");
  }
}

/* 响应规整 ------------------------------------------------------------------ */

export function normalizeChatMessagePage(raw: unknown): ChatMessagePage {
  const obj = asRecord(raw);
  const list: unknown[] = Array.isArray(raw) ? raw : Array.isArray(obj.messages) ? obj.messages : Array.isArray(obj.items) ? obj.items : [];
  const cursor = typeof obj.next_cursor === "string" ? obj.next_cursor : typeof obj.nextCursor === "string" ? obj.nextCursor : null;
  return {
    messages: list.filter((item): item is SpaceChatMessage => Boolean(item) && typeof asRecord(item).id === "string"),
    next_cursor: cursor || null,
  };
}

export function normalizeInboxItems(raw: unknown): InboxItem[] {
  const obj = asRecord(raw);
  const list: unknown[] = Array.isArray(raw) ? raw : Array.isArray(obj.items) ? obj.items : Array.isArray(obj.inbox) ? obj.inbox : [];
  return list.filter((item): item is InboxItem => Boolean(item) && typeof asRecord(item).id === "string");
}

export function isRunEventWire(raw: unknown): raw is RunEventWire {
  const obj = asRecord(raw);
  return typeof obj.type === "string" && obj.type.length > 0 && typeof obj.run_id === "string";
}

/* 站内轻群聊 ---------------------------------------------------------------- */

export async function listChatMessages(
  token: string,
  drawerId: string,
  opts: { cursor?: string | null; limit?: number } = {},
): Promise<ChatMessagePage> {
  const raw = await request<unknown>(chatMessagesPath(drawerId, opts), token, { method: "GET" });
  return normalizeChatMessagePage(raw);
}

/** 读取空间内最近的计划变更提案：群聊提案卡落库后不可改写，用它同步真实状态（已同意/已改/已拒绝/已过期）。 */
export async function listSpaceProposals(
  token: string,
  drawerId: string,
): Promise<Array<{ id: string; status: string }>> {
  const raw = await request<unknown>(`${API_BASE}/drawers/${enc(drawerId)}/collab/proposals?limit=100`, token, { method: "GET" });
  const list: unknown[] = Array.isArray(raw) ? raw : [];
  return list
    .map((item) => {
      const obj = asRecord(item);
      return { id: typeof obj.id === "string" ? obj.id : "", status: typeof obj.status === "string" ? obj.status : "" };
    })
    .filter((item) => Boolean(item.id) && Boolean(item.status));
}

export async function sendChatMessage(
  token: string,
  drawerId: string,
  body: ChatMessageCreateBody,
): Promise<SpaceChatMessage> {
  const raw = await request<unknown>(chatSendPath(drawerId), token, { method: "POST", body: JSON.stringify(body) });
  const obj = asRecord(raw);
  return (obj.message && typeof asRecord(obj.message).id === "string" ? obj.message : raw) as SpaceChatMessage;
}

/* 计划变更提案：决策回写任务图 + 恢复 Harness 运行 --------------------------- */

export async function decideProposal(
  token: string,
  drawerId: string,
  proposalId: string,
  action: ProposalAction,
  counterNote?: string,
): Promise<unknown> {
  const body: Record<string, unknown> = { action };
  if (action === "counter_propose" && counterNote) body.counter_note = counterNote;
  return request<unknown>(proposalDecidePath(drawerId, proposalId), token, { method: "POST", body: JSON.stringify(body) });
}

export async function resumeHarnessRun(
  token: string,
  runId: string,
  payload: { proposal_id: string; action: ProposalAction; counter_note?: string },
  harnessBase = "",
): Promise<unknown> {
  const body: Record<string, unknown> = { proposal_id: payload.proposal_id, action: payload.action };
  if (payload.counter_note) body.counter_note = payload.counter_note;
  return request<unknown>(harnessUrl(resumePath(runId), harnessBase), token, { method: "POST", body: JSON.stringify(body) });
}

export interface DecideAndResumeResult {
  decision: unknown;
  resumed: boolean;
  resumeError: string | null;
}

/** 先调 Kernel decide（真相源）。409（如提案过期）且带 runId 时通知 Harness 收尾，避免 run 停在 awaiting_approval，随后仍原样抛出 409。 */
export async function decideProposalAndResume(
  token: string,
  drawerId: string,
  proposalId: string,
  action: ProposalAction,
  opts: { counterNote?: string; runId?: string | null; harnessBase?: string } = {},
): Promise<DecideAndResumeResult> {
  let decision: unknown;
  try {
    decision = await decideProposal(token, drawerId, proposalId, action, opts.counterNote);
  } catch (err) {
    if (err instanceof SpaceChatApiError && err.status === 409 && opts.runId) {
      try {
        await resumeHarnessRun(
          token,
          opts.runId,
          { proposal_id: proposalId, action, counter_note: opts.counterNote },
          opts.harnessBase || "",
        );
      } catch {
        /* 保持 Kernel 409 为主错误返回 */
      }
    }
    throw err;
  }
  if (!opts.runId) return { decision, resumed: false, resumeError: null };
  try {
    await resumeHarnessRun(token, opts.runId, { proposal_id: proposalId, action, counter_note: opts.counterNote }, opts.harnessBase || "");
    return { decision, resumed: true, resumeError: null };
  } catch (err) {
    return { decision, resumed: false, resumeError: (err as Error)?.message || "恢复运行失败" };
  }
}

export interface StartHarnessRunBody {
  drawer_id: string;
  goal_id: string;
  room_id?: string | null;
  mode?: "breakdown" | "progress_report" | "action_gate";
  permission_tier?: "read_only" | "ask_before_write" | "auto_write";
  skill_ids?: string[];
  prompt: string;
  action_request?: {
    action_type: "space_chat_broadcast" | "task_batch_notify";
    title: string;
    summary: string;
    target_label?: string;
    message?: string;
    recipient_user_ids?: string[];
    report_asset_id?: string | null;
  };
}

export interface HarnessRunSummary {
  id: string;
  run_id: string;
  thread_id: string;
  user_id: string;
  drawer_id: string;
  goal_id: string;
  room_id?: string | null;
  prompt?: string;
  mode?: string;
  attempt_number?: number;
  hosting_tier?: string;
  tokens_in?: number;
  tokens_out?: number;
  total_tokens?: number;
  cost_cents?: number | null;
  tool_count?: number;
  pending_action_json?: Record<string, unknown> | null;
  status: string;
  proposal_id?: string | null;
  task_id?: string | null;
  executor_kind?: string | null;
  output_format?: string | null;
  deliverable_asset_id?: string | null;
  decision?: string | null;
  report_asset_id?: string | null;
  current_step_label?: string;
  error?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export async function listHarnessRuns(
  token: string,
  drawerId: string,
  opts: { goalId?: string | null; activeOnly?: boolean; limit?: number } = {},
  harnessBase = "",
): Promise<HarnessRunSummary[]> {
  const sp = new URLSearchParams({ drawer_id: drawerId });
  if (opts.goalId) sp.set("goal_id", opts.goalId);
  if (opts.activeOnly) sp.set("active_only", "true");
  if (opts.limit) sp.set("limit", String(opts.limit));
  const raw = await request<unknown>(harnessUrl(`${runsPath()}?${sp.toString()}`, harnessBase), token, { method: "GET" });
  const obj = asRecord(raw);
  const rows = Array.isArray(obj.runs) ? obj.runs : [];
  return rows.filter((item): item is HarnessRunSummary => Boolean(item) && typeof asRecord(item).id === "string");
}

export async function resumeActionGate(
  token: string,
  runId: string,
  payload: { gate_id: string; action: "approve" | "reject"; note?: string },
  harnessBase = "",
): Promise<unknown> {
  return request<unknown>(harnessUrl(`${runsPath()}/${enc(runId)}/action-gate`, harnessBase), token, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function cancelHarnessRun(
  token: string,
  runId: string,
  harnessBase = "",
): Promise<HarnessRunSummary> {
  return request<HarnessRunSummary>(harnessUrl(`${runsPath()}/${enc(runId)}/cancel`, harnessBase), token, {
    method: "POST",
  });
}

export interface StartHarnessRunResult {
  id: string;
  status?: string;
}

export async function startHarnessRun(
  token: string,
  body: StartHarnessRunBody,
  harnessBase = "",
): Promise<StartHarnessRunResult> {
  const raw = await request<unknown>(harnessUrl(runsPath(), harnessBase), token, {
    method: "POST",
    body: JSON.stringify(body),
  });
  const obj = asRecord(raw);
  const runId = typeof obj.id === "string" ? obj.id : typeof obj.run_id === "string" ? obj.run_id : "";
  if (!runId) throw new SpaceChatApiError(500, "协作助手运行启动失败，未返回 run_id");
  return { id: runId, status: typeof obj.status === "string" ? obj.status : undefined };
}

/* 待发送队列（run_inbox） ---------------------------------------------------- */

export function buildInboxCreateBody(content: string, mode: "queue" | "steer" = "queue"): { content: string; mode: "queue" | "steer" } {
  return { content, mode };
}

export async function listInbox(token: string, runId: string, harnessBase = ""): Promise<InboxItem[]> {
  const raw = await request<unknown>(harnessUrl(inboxPath(runId), harnessBase), token, { method: "GET" });
  return normalizeInboxItems(raw);
}

export async function enqueueInboxItem(
  token: string,
  runId: string,
  content: string,
  harnessBase = "",
  mode: "queue" | "steer" = "queue",
): Promise<InboxItem | null> {
  const raw = await request<unknown>(harnessUrl(inboxPath(runId), harnessBase), token, { method: "POST", body: JSON.stringify(buildInboxCreateBody(content, mode)) });
  const obj = asRecord(raw);
  const item = obj.item && typeof asRecord(obj.item).id === "string" ? obj.item : raw;
  return typeof asRecord(item).id === "string" ? (item as InboxItem) : null;
}

export async function updateInboxMode(
  token: string,
  runId: string,
  itemId: string,
  mode: "queue" | "steer",
  harnessBase = "",
): Promise<InboxItem | null> {
  const raw = await request<unknown>(harnessUrl(`${inboxPath(runId)}/${enc(itemId)}`, harnessBase), token, {
    method: "PATCH",
    body: JSON.stringify({ mode }),
  });
  const obj = asRecord(raw);
  const item = obj.item && typeof asRecord(obj.item).id === "string" ? obj.item : raw;
  return typeof asRecord(item).id === "string" ? (item as InboxItem) : null;
}

export async function promoteInboxItem(token: string, runId: string, itemId: string, harnessBase = ""): Promise<InboxItem | null> {
  const raw = await request<unknown>(harnessUrl(`${inboxPath(runId)}/${enc(itemId)}/promote`, harnessBase), token, { method: "POST" });
  const obj = asRecord(raw);
  const item = obj.item && typeof asRecord(obj.item).id === "string" ? obj.item : raw;
  return typeof asRecord(item).id === "string" ? (item as InboxItem) : null;
}

export async function cancelInboxItem(token: string, runId: string, itemId: string, harnessBase = ""): Promise<void> {
  await request<unknown>(harnessUrl(`${inboxPath(runId)}/${enc(itemId)}`, harnessBase), token, { method: "DELETE" });
}

/* 运行事件 SSE 流 ----------------------------------------------------------- */

export interface StreamRunEventsOptions {
  token: string;
  runId: string;
  signal: AbortSignal;
  harnessBase?: string;
  lastEventId?: number;
  onEvent: (event: RunEventWire) => void;
  onMalformed?: (raw: string) => void;
}

/** 订阅 Harness 运行事件流（AG-UI 风格 SSE）；坏 JSON / 未知形状直接跳过，不打断后续事件。 */
export async function streamRunEvents(options: StreamRunEventsOptions): Promise<void> {
  const headers: Record<string, string> = { Accept: "text/event-stream" };
  if (options.token) headers.Authorization = `Bearer ${options.token}`;
  if (options.lastEventId && options.lastEventId > 0) headers["Last-Event-ID"] = String(options.lastEventId);
  await openSseStream(harnessUrl(runEventsPath(options.runId), options.harnessBase || ""), {
    headers,
    signal: options.signal,
    onEvent: (sse) => {
      if (sse.event === "ping" || sse.event === "heartbeat") return;
      let parsed: unknown;
      try {
        parsed = JSON.parse(sse.data);
      } catch {
        options.onMalformed?.(sse.data);
        return;
      }
      if (isRunEventWire(parsed)) options.onEvent(parsed);
      else options.onMalformed?.(sse.data);
    },
  });
}

/* 单页 HTML 报告：读取 / 下载 / 回存空间 ------------------------------------- */

export async function fetchReportHtml(token: string, assetId: string): Promise<string> {
  let resp: Response;
  try {
    resp = await fetch(assetContentPath(assetId), { method: "GET", headers: { Authorization: `Bearer ${token}` }, cache: "no-store" });
  } catch {
    throw new SpaceChatApiError(0, "无法连接服务，请检查网络后重试");
  }
  if (!resp.ok) throw await errorFromResponse(resp);
  return await resp.text();
}

export function safeReportFileName(title: string): string {
  const base = (title || "report").replace(/[\\/:*?"<>|\r\n]+/g, " ").trim().slice(0, 80) || "report";
  return /\.html?$/i.test(base) ? base : `${base}.html`;
}

export async function saveReportToSpace(
  token: string,
  drawerId: string,
  report: { html: string; title: string; collectionId?: string | null },
): Promise<{ asset_id?: string }> {
  const form = new FormData();
  form.append("file", new Blob([report.html], { type: "text/html;charset=utf-8" }), safeReportFileName(report.title));
  if (report.collectionId) form.append("collection_id", report.collectionId);
  const raw = await request<Record<string, unknown>>(drawerAssetsPath(drawerId), token, { method: "POST", body: form });
  const obj = asRecord(raw);
  const id = typeof obj.id === "string" ? obj.id : typeof obj.asset_id === "string" ? obj.asset_id : undefined;
  return id ? { asset_id: id } : {};
}

/** 浏览器端一键下载（Blob + a[download]，不发网络请求、不依赖服务端）。 */
export function downloadHtmlFile(title: string, html: string): boolean {
  if (typeof document === "undefined" || typeof URL === "undefined" || typeof Blob === "undefined") return false;
  const blob = new Blob([html], { type: "text/html;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = safeReportFileName(title);
  link.rel = "noopener";
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  if (typeof window !== "undefined") window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  return true;
}
