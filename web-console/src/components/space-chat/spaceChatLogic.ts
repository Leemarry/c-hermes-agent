/**
 * 站内轻群聊纯逻辑：6 项边界内的消息类型白名单、出站消息构造、@助手 识别、
 * 回复引用、按天分组、提案倒计时与 403 权限实时失效文案。
 */
import type { ChatMessageCreateBody, SpaceChatMessage } from "@/lib/space-chat-api";

export const CHAT_MSG_TYPES = ["text", "asset_ref", "ai_command", "proposal_card", "report_card", "system_event"] as const;
export type ChatMsgType = (typeof CHAT_MSG_TYPES)[number];

/** 出站只允许这三类：文字 / 文件引用（含回复）/ @助手指令；提案卡、报告卡、系统消息只能由服务端与 Harness 写入。 */
export const OUTGOING_MSG_TYPES: readonly ChatMsgType[] = ["text", "asset_ref", "ai_command"];

/** 站内轻群聊 6 项边界（只做这 6 件事，界面空态如实展示）。 */
export const SPACE_CHAT_BOUNDARIES = [
  "绑定当前协作空间",
  "只发文字、文件引用与回复",
  "需要 AI 时 @助手",
  "卡片直接点「同意」或「我说怎么改」",
  "确认结果回写任务图",
  "权限随空间实时失效",
] as const;

export interface SpaceChatPayload {
  asset_id?: string;
  asset_title?: string;
  proposal_id?: string;
  proposal_summary?: string;
  expires_at?: string;
  proposal_status?: string;
  changes_count?: number;
  report_asset_id?: string;
  report_title?: string;
  run_id?: string;
  mentions_assistant?: boolean;
  [key: string]: unknown;
}

export function isChatMsgType(value: unknown): value is ChatMsgType {
  return typeof value === "string" && (CHAT_MSG_TYPES as readonly string[]).includes(value);
}
export function canSendMessageType(value: unknown): value is ChatMsgType {
  return typeof value === "string" && (OUTGOING_MSG_TYPES as readonly string[]).includes(value);
}
const MSG_TYPE_LABEL: Record<ChatMsgType, string> = {
  text: "文字",
  asset_ref: "文件引用",
  ai_command: "@助手指令",
  proposal_card: "提案确认卡",
  report_card: "报告卡片",
  system_event: "系统消息",
};
export function msgTypeLabel(value: string | null | undefined): string {
  return isChatMsgType(value) ? MSG_TYPE_LABEL[value] : "消息";
}

/** 把 payload_json（对象或 JSON 字符串或 null）安全规整成对象，绝不抛异常。 */
export function normalizeSpaceChatPayload(raw: unknown): SpaceChatPayload {
  if (typeof raw === "string") {
    try {
      const parsed: unknown = JSON.parse(raw);
      return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? (parsed as SpaceChatPayload) : {};
    } catch {
      return {};
    }
  }
  return raw && typeof raw === "object" && !Array.isArray(raw) ? (raw as SpaceChatPayload) : {};
}

export function detectMentionsAssistant(text: string): boolean {
  return typeof text === "string" && text.includes("@助手");
}
export function stripAssistantMention(text: string): string {
  return (text || "").replace(/@助手/g, "").trim();
}
/** 快捷插入 @助手：已有则不动，空草稿直接给「@助手 」，否则前置。 */
export function insertAssistantMention(draft: string): string {
  if (detectMentionsAssistant(draft)) return draft;
  const body = (draft || "").trim();
  return body ? `@助手 ${body}` : "@助手 ";
}

export function isOwnMessage(message: SpaceChatMessage, currentUserId?: string): boolean {
  return message.sender_type === "user" && Boolean(currentUserId) && message.sender_user_id === currentUserId;
}

export function chatSenderName(
  message: SpaceChatMessage,
  options: { currentUserId?: string; displayNameById?: Record<string, string>; agentName?: string } = {},
): string {
  if (message.sender_type === "agent") return options.agentName || "助手";
  if (message.sender_type === "system") return "系统";
  if (isOwnMessage(message, options.currentUserId)) return "我";
  const id = message.sender_user_id || "";
  return options.displayNameById?.[id] || "成员";
}

export function isAssistantMention(message: SpaceChatMessage): boolean {
  const payload = normalizeSpaceChatPayload(message.payload_json);
  return payload.mentions_assistant === true || message.mentions_assistant === true || detectMentionsAssistant(message.content_text || "");
}

export interface OutgoingMessageInput {
  text?: string;
  msgType?: ChatMsgType;
  replyToMessageId?: string | null;
  asset?: { id: string; title?: string } | null;
}

/**
 * 构造 POST /messages 请求体（只允许出站白名单类型）：
 * - 带 asset → asset_ref；提到 @助手 → ai_command 且 mentions_assistant=true；其余 → text；
 * - 显式传入禁止类型（proposal_card / report_card / system_event）或空文本 → 返回 null，调用方不得发送。
 */
export function buildOutgoingMessage(input: OutgoingMessageInput): ChatMessageCreateBody | null {
  if (input.msgType && !canSendMessageType(input.msgType)) return null;
  const reply = input.replyToMessageId ? input.replyToMessageId : null;
  if (input.asset) {
    if (input.msgType && input.msgType !== "asset_ref") return null;
    const title = (input.asset.title || "").trim();
    const text = (input.text || "").trim() || `引用了文件「${title || input.asset.id}」`;
    const payload: Record<string, unknown> = { asset_id: input.asset.id };
    if (title) payload.asset_title = title;
    return {
      content_text: text,
      msg_type: "asset_ref",
      mentions_assistant: false,
      ...(reply ? { reply_to_message_id: reply } : {}),
      payload_json: payload,
    };
  }
  const text = (input.text || "").trim();
  if (!text) return null;
  const mention = detectMentionsAssistant(text);
  const type: ChatMsgType = input.msgType ?? (mention ? "ai_command" : "text");
  if (type === "asset_ref") return null;
  const mentionsAssistant = mention || type === "ai_command";
  return {
    content_text: text,
    msg_type: type,
    mentions_assistant: mentionsAssistant,
    ...(reply ? { reply_to_message_id: reply } : {}),
    payload_json: { mentions_assistant: mentionsAssistant },
  };
}

export function messagePreview(message: SpaceChatMessage, max = 46): string {
  const payload = normalizeSpaceChatPayload(message.payload_json);
  let text = (message.content_text || "").replace(/\s+/g, " ").trim();
  if (message.msg_type === "proposal_card") text = `[提案确认卡] ${String(payload.proposal_summary || text || "")}`.trim();
  else if (message.msg_type === "report_card") text = `[报告卡片] ${String(payload.report_title || text || "")}`.trim();
  else if (message.msg_type === "asset_ref") text = `[文件引用] ${String(payload.asset_title || text || "")}`.trim();
  if (text.length <= max) return text;
  return `${text.slice(0, max)}…`;
}

export function compareMessages(a: SpaceChatMessage, b: SpaceChatMessage): number {
  const at = a.created_at || "";
  const bt = b.created_at || "";
  // 混用 "…Z" / "…+08:00" / 无时区本地时间时，先按真实时刻比较，避免字符串排序错位。
  const am = Date.parse(at);
  const bm = Date.parse(bt);
  if (Number.isFinite(am) && Number.isFinite(bm) && am !== bm) return am - bm;
  if (at !== bt) return at < bt ? -1 : 1;
  return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
}

/** 合并消息（按 id 去重，后到的覆盖先到的），再按 created_at 升序排列。 */
export function mergeMessages(existing: readonly SpaceChatMessage[], incoming: readonly SpaceChatMessage[]): SpaceChatMessage[] {
  const map = new Map<string, SpaceChatMessage>();
  for (const message of [...existing, ...incoming]) {
    if (message && typeof message.id === "string" && message.id) map.set(message.id, message);
  }
  return Array.from(map.values()).sort(compareMessages);
}

export function findReplyTarget(messages: readonly SpaceChatMessage[], replyToMessageId: string | null | undefined): SpaceChatMessage | null {
  if (!replyToMessageId) return null;
  return messages.find((message) => message.id === replyToMessageId) || null;
}

/* 按天分组 ------------------------------------------------------------------ */

function pad2(value: number): string {
  return String(value).padStart(2, "0");
}
function localDayKey(date: Date): string {
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`;
}
function localClockLabel(ms: number): string {
  const date = new Date(ms);
  return `${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
}
/** 按本地时区取日期 key；纯日期字符串（YYYY-MM-DD）原样保留。 */
export function dayKeyOf(value: string | null | undefined): string {
  if (typeof value === "string" && value) {
    if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
    const ms = Date.parse(value);
    if (Number.isFinite(ms)) return localDayKey(new Date(ms));
    const head = /^(\d{4}-\d{2}-\d{2})/.exec(value);
    if (head) return head[1];
  }
  return "unknown";
}
export function dayLabel(key: string, nowMs: number): string {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(key)) return "更早";
  const today = localDayKey(new Date(nowMs));
  const yesterdayDate = new Date(nowMs);
  yesterdayDate.setDate(yesterdayDate.getDate() - 1);
  if (key === today) return "今天";
  if (key === localDayKey(yesterdayDate)) return "昨天";
  const [year, month, day] = key.split("-");
  return `${Number(year)}年${Number(month)}月${Number(day)}日`;
}

export interface MessageDayGroup {
  dayKey: string;
  label: string;
  messages: SpaceChatMessage[];
}

export function groupMessagesByDay(messages: readonly SpaceChatMessage[], nowMs: number): MessageDayGroup[] {
  const sorted = messages.slice().sort(compareMessages);
  const groups: MessageDayGroup[] = [];
  for (const message of sorted) {
    const key = dayKeyOf(message.created_at);
    const last = groups[groups.length - 1];
    if (last && last.dayKey === key) last.messages.push(message);
    else groups.push({ dayKey: key, label: dayLabel(key, nowMs), messages: [message] });
  }
  return groups;
}

/** 消息时间 HH:mm：按本地时区显示（带 Z / 时区偏移的时间戳不直接截 UTC 字符串）。 */
export function messageTimeLabel(createdAt: string | null | undefined): string {
  if (!createdAt) return "";
  const ms = Date.parse(createdAt);
  if (Number.isFinite(ms)) return localClockLabel(ms);
  const match = /T(\d{2}:\d{2})/.exec(createdAt);
  return match ? match[1] : "";
}

/* 提案确认倒计时 ------------------------------------------------------------ */

export interface ProposalCountdown {
  expired: boolean;
  remainingMs: number;
  label: string;
}

export function proposalCountdown(expiresAt: string | null | undefined, nowMs: number): ProposalCountdown {
  const expiresMs = typeof expiresAt === "string" ? Date.parse(expiresAt) : NaN;
  if (!Number.isFinite(expiresMs)) return { expired: false, remainingMs: 0, label: "有效期未知" };
  const remaining = expiresMs - nowMs;
  if (remaining <= 0) return { expired: true, remainingMs: 0, label: "已作废，原计划不变" };
  if (remaining >= 3600000) {
    const totalMinutes = Math.floor(remaining / 60000);
    return { expired: false, remainingMs: remaining, label: `还剩 ${Math.floor(totalMinutes / 60)} 小时 ${totalMinutes % 60} 分` };
  }
  if (remaining >= 60000) {
    const totalSeconds = Math.floor(remaining / 1000);
    return { expired: false, remainingMs: remaining, label: `还剩 ${Math.floor(totalSeconds / 60)} 分 ${totalSeconds % 60} 秒` };
  }
  return { expired: false, remainingMs: remaining, label: `还剩 ${Math.max(0, Math.ceil(remaining / 1000))} 秒` };
}

export function isProposalExpired(expiresAt: string | null | undefined, nowMs: number): boolean {
  const expiresMs = typeof expiresAt === "string" ? Date.parse(expiresAt) : NaN;
  return Number.isFinite(expiresMs) && nowMs >= expiresMs;
}

/** 提案到期时刻 HH:mm：按本地时区显示，与倒计时文案保持一致口径。 */
export function expiryClockLabel(expiresAt: string | null | undefined): string {
  if (!expiresAt) return "";
  const ms = Date.parse(expiresAt);
  if (Number.isFinite(ms)) return localClockLabel(ms);
  const match = /T(\d{2}:\d{2})/.exec(expiresAt);
  return match ? match[1] : "";
}

/* 空间与权限 ---------------------------------------------------------------- */

/** 站内轻群聊只绑定 collab 协作空间；个人空间 / 部门 / 全公司空间不得建房。 */
export function spaceChatEligible(drawerType: string | null | undefined): boolean {
  return drawerType === "collab";
}

export interface AccessNoticeMeta {
  kind: "unauthorized" | "forbidden" | "not_found" | "network" | "error";
  title: string;
  message: string;
}

export function accessErrorMeta(status?: number | null): AccessNoticeMeta {
  if (status === 401) return { kind: "unauthorized", title: "登录已过期", message: "请重新登录后再进入协作群聊。" };
  if (status === 403) return { kind: "forbidden", title: "无法访问这个协作空间", message: "你可能已被移出该空间，或当前账号没有访问权限。权限变更会实时生效。" };
  if (status === 404) return { kind: "not_found", title: "协作空间不存在", message: "该空间可能已解散，或你打开的链接有误。" };
  if (status === 0) return { kind: "network", title: "无法连接服务", message: "请检查网络后重试。" };
  return { kind: "error", title: "加载失败", message: "消息暂时无法加载，请稍后重试。" };
}

export function statusFromError(err: unknown): number | null {
  if (err && typeof err === "object") {
    const status = (err as { status?: unknown }).status;
    if (typeof status === "number" && Number.isFinite(status)) return status;
  }
  return null;
}
