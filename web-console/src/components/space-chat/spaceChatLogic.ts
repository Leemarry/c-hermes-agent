/**
 * 站内轻群聊纯逻辑：6 项边界内的消息类型白名单、出站消息构造、@助手 识别、
 * 回复引用、按天分组、提案倒计时与 403 权限实时失效文案。
 */
import type { ChatMessageCreateBody, SpaceChatMessage } from "@/lib/space-chat-api";
import { DEFAULT_SLASH_COMMANDS } from "../composer/structuredComposerLogic";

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
  mentions?: unknown[];
  commands?: unknown[];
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

/**
 * 是否展示「@助手」标记：优先认结构化 mentions / commands：
 * - 结构化提及里明确有 assistant Token → 是；
 * - 只有结构化斜杠命令 / 技能 → 否（它们唤起 AI 但不冒充 @助手；旧后端会把 ai_command 的
 *   payload.mentions_assistant 补成 true，所以不能让那个兼容字段盖过结构化 commands）；
 * - 没有结构化数据的历史消息 → 回退 mentions_assistant 字段。
 * 手打 / 粘贴在正文里的「@助手」只是普通文字，不算提及。
 */
export function isAssistantMention(message: SpaceChatMessage): boolean {
  const payload = normalizeSpaceChatPayload(message.payload_json);
  const structuredMentions = Array.isArray(payload.mentions) ? payload.mentions : [];
  if (structuredMentions.length > 0) {
    return structuredMentions.some((item) => {
      if (!item || typeof item !== "object") return false;
      const token = item as { id?: unknown; kind?: unknown };
      return token.kind === "assistant" || token.id === "assistant";
    });
  }
  if (Array.isArray(payload.commands) && payload.commands.length > 0) return false;
  return payload.mentions_assistant === true || message.mentions_assistant === true;
}

export interface StructuredMentionInput {
  id: string;
  kind: string;
  label: string;
  trigger?: string;
}
export interface StructuredCommandInput extends StructuredMentionInput {
  invokesAssistant?: boolean;
}
export interface OutgoingStructuredInput {
  mentions?: readonly StructuredMentionInput[];
  commands?: readonly StructuredCommandInput[];
  assistantMentioned?: boolean;
  invokesAssistant?: boolean;
}

export interface OutgoingMessageInput {
  text?: string;
  msgType?: ChatMsgType;
  replyToMessageId?: string | null;
  asset?: { id: string; title?: string } | null;
  /** 只有输入框里选中了「@助手」原子 Token 才为 true；不再从正文里正则猜。 */
  mentionsAssistant?: boolean;
  /** 结构化输入值（提及 / 命令摘要），原样记入 payload_json 供下游审计与 Harness 读取。 */
  structured?: OutgoingStructuredInput;
}

const CHAT_TOKEN_KINDS = new Set(["assistant", "member", "file", "skill", "command"]);

function sanitizeStructuredToken(raw: StructuredMentionInput): { id: string; kind: string; label: string; trigger: string } | null {
  if (!raw || typeof raw !== "object") return null;
  const id = String(raw.id || "").trim().slice(0, 160);
  const label = String(raw.label || "").trim().slice(0, 160);
  if (!id || !label) return null;
  const kind = CHAT_TOKEN_KINDS.has(String(raw.kind)) ? String(raw.kind) : "member";
  const trigger = raw.trigger === "/" ? "/" : "@";
  return { id, kind, label, trigger };
}

/**
 * 构造 POST /messages 请求体（只允许出站白名单类型）：
 * - 带 asset → asset_ref；
 * - 结构化「@助手」Token → ai_command 且 mentions_assistant=true；
 * - 结构化「/命令 /技能」→ ai_command（默认唤起 AI），正文仍保持可读的 `/命令`；
 * - 只提及成员 / 文件或纯文字（包括手打 @助手）→ text，不触发 AI；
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
  const structuredMentions = (input.structured?.mentions || [])
    .map(sanitizeStructuredToken)
    .filter((token): token is { id: string; kind: string; label: string; trigger: string } => Boolean(token));
  const structuredCommands = (input.structured?.commands || [])
    .map((raw) => {
      const token = sanitizeStructuredToken(raw);
      if (!token) return null;
      return { ...token, invokes_assistant: raw.invokesAssistant !== false };
    })
    .filter((token): token is { id: string; kind: string; label: string; trigger: string; invokes_assistant: boolean } => Boolean(token));
  const explicitAiCommand = input.msgType === "ai_command";
  const mentionsAssistant =
    Boolean(input.mentionsAssistant) ||
    Boolean(input.structured?.assistantMentioned) ||
    (explicitAiCommand && structuredCommands.length === 0);
  const invokesAssistant =
    mentionsAssistant ||
    Boolean(input.structured?.invokesAssistant) ||
    structuredCommands.some((command) => command.invokes_assistant);
  const fileMentions = structuredMentions.filter((token) => token.kind === "file");
  const primaryFile = fileMentions[0] ?? null;
  const type: ChatMsgType = input.msgType ?? (invokesAssistant ? "ai_command" : primaryFile ? "asset_ref" : "text");
  if (type === "asset_ref" && !primaryFile) return null;
  const payload: Record<string, unknown> = { mentions_assistant: mentionsAssistant };
  if (structuredMentions.length > 0) payload.mentions = structuredMentions;
  if (structuredCommands.length > 0) payload.commands = structuredCommands;
  if (primaryFile) {
    payload.asset_id = primaryFile.id;
    payload.asset_title = primaryFile.label;
    if (fileMentions.length > 1) payload.asset_ids = fileMentions.map((f) => f.id);
  }
  return {
    content_text: text,
    msg_type: type,
    mentions_assistant: mentionsAssistant,
    ...(reply ? { reply_to_message_id: reply } : {}),
    payload_json: payload,
  };
}

/** 识别 Harness 协作运行模式：仅当选中结构化 /progress-report 命令时走只读进度汇报分支。 */
export function detectRunMode(payloadJson?: unknown): "breakdown" | "progress_report" {
  const payload = normalizeSpaceChatPayload(payloadJson);
  const rawCommands = Array.isArray(payload.commands) ? payload.commands : [];
  return rawCommands.some((raw) => raw && typeof raw === "object" && (raw as { id?: unknown }).id === "progress-report")
    ? "progress_report"
    : "breakdown";
}

/**
 * Harness 提示词：结构化斜杠命令/技能把预置指令附在用户消息前，正文（群聊展示）保持不变。
 * 没有结构化命令时原样使用用户正文，不做任何模板兜底。
 */
export function buildHarnessPrompt(contentText: string, payloadJson?: unknown): string {
  const base = (contentText || "").trim();
  const payload = normalizeSpaceChatPayload(payloadJson);
  const rawCommands = Array.isArray(payload.commands) ? payload.commands : [];
  const instructions: string[] = [];
  const seen = new Set<string>();
  for (const raw of rawCommands) {
    if (!raw || typeof raw !== "object") continue;
    const id = String((raw as { id?: unknown }).id || "");
    if (!id || seen.has(id)) continue;
    seen.add(id);
    const command = DEFAULT_SLASH_COMMANDS.find((item) => item.id === id);
    if (command?.instruction) instructions.push(command.instruction);
  }
  if (instructions.length === 0) return base;
  return `${instructions.join("\n")}\n\n用户消息：${base}`;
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

/** 群聊消息落库后不可改写，提案卡片的真实状态以 collab_proposals 为准；按本地已知状态覆盖消息里的 pending。 */
export function applyProposalStatusOverrides(
  messages: readonly SpaceChatMessage[],
  overrides: Record<string, string>,
): SpaceChatMessage[] {
  if (Object.keys(overrides).length === 0) return messages as SpaceChatMessage[];
  let changed = false;
  const next = messages.map((message) => {
    if (message.msg_type !== "proposal_card") return message;
    const payload = normalizeSpaceChatPayload(message.payload_json);
    const proposalId = typeof payload.proposal_id === "string" ? payload.proposal_id : "";
    const status = proposalId ? overrides[proposalId] : undefined;
    if (!status || payload.proposal_status === status) return message;
    changed = true;
    return { ...message, payload_json: { ...payload, proposal_status: status } };
  });
  return changed ? next : (messages as SpaceChatMessage[]);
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

/** 时间戳转本地 HH:mm（带 Z / 偏移时不截 UTC 字符串）；消息时间与提案到期共用。 */
export function messageTimeLabel(iso: string | null | undefined): string {
  if (!iso) return "";
  const ms = Date.parse(iso);
  if (Number.isFinite(ms)) return localClockLabel(ms);
  const match = /T(\d{2}:\d{2})/.exec(iso);
  return match ? match[1] : "";
}

export const expiryClockLabel = messageTimeLabel;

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
    const mins = Math.floor(remaining / 60000);
    return { expired: false, remainingMs: remaining, label: `还剩 ${Math.floor(mins / 60)} 小时 ${mins % 60} 分` };
  }
  if (remaining >= 60000) {
    const secs = Math.floor(remaining / 1000);
    return { expired: false, remainingMs: remaining, label: `还剩 ${Math.floor(secs / 60)} 分 ${secs % 60} 秒` };
  }
  return { expired: false, remainingMs: remaining, label: `还剩 ${Math.max(0, Math.ceil(remaining / 1000))} 秒` };
}

export function isProposalExpired(expiresAt: string | null | undefined, nowMs: number): boolean {
  const expiresMs = typeof expiresAt === "string" ? Date.parse(expiresAt) : NaN;
  return Number.isFinite(expiresMs) && nowMs >= expiresMs;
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

export function accessErrorMeta(status?: number | null, detail?: string | null): AccessNoticeMeta {
  if (status === 401) return { kind: "unauthorized", title: "登录已过期", message: "请重新登录后再进入协作群聊。" };
  if (status === 403) {
    const cleanDetail = typeof detail === "string" ? detail.trim() : "";
    // 403 不只有“被移出空间”：隐私出口闸门（disabled / local_only + 云端模型）也会返回 403，
    // 必须把后端原因原样告诉用户，不能误导成权限被移出。
    if (cleanDetail && /隐私|禁止\s*AI|AI\s*读取|内网|私有模型|local_only|disabled/i.test(cleanDetail)) {
      return { kind: "forbidden", title: "当前空间限制了 AI 读取", message: cleanDetail };
    }
    return { kind: "forbidden", title: "无法访问这个协作空间", message: "你可能已被移出该空间，或当前账号没有访问权限。权限变更会实时生效。" };
  }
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
