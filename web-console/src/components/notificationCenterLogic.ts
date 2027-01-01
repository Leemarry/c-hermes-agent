import type {
  Drawer,
  NotificationEndpoint,
  NotificationPreferences,
  NotificationSubscriptionCreate,
  NotificationSubscriptionItem,
} from "@/lib/types";
import { errorStatus, isForbiddenError, validateQuietHours } from "./stewardCenterLogic";
export const DIGEST_CRON_PRESETS = [
  { value: "", label: "不定时（有新消息仍会提醒）" },
  { value: "0 9 * * *", label: "每天 9:00" },
  { value: "0 9 * * 1-5", label: "工作日 9:00" },
  { value: "0 9 * * 1", label: "每周一 9:00" },
  { value: "0 18 * * 1-5", label: "工作日 18:00" },
] as const;
const CRON_BOUNDS: Array<[number, number]> = [ [0, 59], [0, 23], [1, 31], [1, 12], [0, 7], ];
function isCronFieldValid(token: string, lo: number, hi: number): boolean {
  if (!token) return false;
  for (const part of token.split(",")) {
    if (!part) return false;
    const [base, stepRaw, extra] = part.split("/");
    if (extra !== undefined) return false;
    if (stepRaw !== undefined && (!/^\d+$/.test(stepRaw) || Number(stepRaw) < 1)) return false;
    let start: number;
    let end: number;
    if (base === "*") {
      start = lo;
      end = hi;
    } else if (base.includes("-")) {
      const [left, right, more] = base.split("-");
      if (more !== undefined || !/^\d+$/.test(left) || !/^\d+$/.test(right)) return false;
      start = Number(left);
      end = Number(right);
    } else if (/^\d+$/.test(base)) {
      start = Number(base);
      end = stepRaw !== undefined ? hi : start;
    } else {
      return false;
    }
    if (start < lo || end > hi || start > end) return false;
  }
  return true;
}
export function isValidCronExpression(expr: string): boolean {
  if (typeof expr !== "string") return false;
  const trimmed = expr.trim();
  if (!trimmed) return false;
  const parts = trimmed.split(/\s+/);
  if (parts.length !== 5) return false;
  return parts.every((part, idx) => isCronFieldValid(part, CRON_BOUNDS[idx][0], CRON_BOUNDS[idx][1]));
}
export function splitKeywords(raw: string): string[] {
  if (typeof raw !== "string") return [];
  return raw .split(/[,，、;；\n]+/) .map((item) => item.trim()) .filter(Boolean);
}
export function normalizeKeywords(input: string | string[]): string[] {
  const raw = Array.isArray(input) ? input : splitKeywords(input);
  const result: string[] = [];
  for (const item of raw) {
    if (typeof item !== "string") continue;
    const word = item.trim();
    if (word && !result.includes(word)) result.push(word);
  }
  return result;
}
export function validateKeywords(input: string | string[]): string | null {
  const keywords = normalizeKeywords(input);
  if (keywords.some((word) => word.length > 64)) return "单个订阅关键字不能超过 64 个字符";
  if (keywords.length > 20) return "订阅关键字最多 20 个";
  return null;
}
export interface SubscriptionDraft { drawerId: string; keywordsText: string; digestCron: string; }
export function createDefaultSubscriptionDraft(): SubscriptionDraft {
  return { drawerId: "", keywordsText: "", digestCron: "" };
}
export interface DraftValidation { ok: boolean; error: string | null; }
export function validateSubscriptionDraft(draft: SubscriptionDraft): DraftValidation {
  const keywordError = validateKeywords(draft.keywordsText || "");
  if (keywordError) return { ok: false, error: keywordError };
  const cron = (draft.digestCron || "").trim();
  if (cron && (cron.length > 64 || !isValidCronExpression(cron))) {
    return { ok: false, error: "定时格式不对：请按「分 时 日 月 周」填写（上海时间），例如工作日 9 点：0 9 * * 1-5", };
  }
  return { ok: true, error: null };
}
export function buildSubscriptionPayload(draft: SubscriptionDraft): NotificationSubscriptionCreate {
  const cron = (draft.digestCron || "").trim();
  const drawerId = (draft.drawerId || "").trim();
  return {
    drawer_id: drawerId || null,
    keywords_json: normalizeKeywords(draft.keywordsText || ""),
    urgency_threshold: "normal",
    channels_json: ["sse"],
    digest_cron: cron || null,
  };
}
export interface NotificationPreferencesApi {
  listSubscriptions(token: string): Promise<NotificationSubscriptionItem[]>;
  listDrawers(token: string): Promise<{ accessible: Drawer[]; discoverable?: Drawer[] }>;
  createSubscription(token: string, payload: NotificationSubscriptionCreate): Promise<{ id: string }>;
  deleteSubscription(token: string, id: string): Promise<void>; getNotificationPreferences?: (token: string) => Promise<NotificationPreferences>;
  updateNotificationPreferences?: ( token: string, payload: Omit<NotificationPreferences, "feishu_dm_paired">, ) => Promise<NotificationPreferences>;
}
export interface NotificationPreferencesOutcome {
  ok: boolean; forbidden: boolean; error: string | null; subscriptions: NotificationSubscriptionItem[]; drawers: Drawer[];
  preferences: NotificationPreferences;
}
export interface NotificationActionOutcome { ok: boolean; forbidden: boolean; error: string | null; }
export function createDefaultNotificationPreferences(): NotificationPreferences {
  return {
    receive_normal_events: true,
    forward_to_agent: false,
    forward_to_feishu_dm: false,
    muted_drawer_ids_json: [],
    throttle_window_minutes: 15,
    quiet_hours_json: null,
  };
}
export function validateNotificationPreferences(preferences: NotificationPreferences): string | null {
  const minutes = Number(preferences.throttle_window_minutes);
  if (!Number.isInteger(minutes) || minutes < 0 || minutes > 1440) {
    return "合并窗口须为 0–1440 的整数分钟";
  }
  return validateQuietHours(preferences.quiet_hours_json);
}
export function buildNotificationPreferencesPayload(
  preferences: NotificationPreferences,
): Omit<NotificationPreferences, "feishu_dm_paired"> {
  const quiet = preferences.quiet_hours_json;
  return {
    receive_normal_events: Boolean(preferences.receive_normal_events),
    forward_to_agent: Boolean(preferences.forward_to_agent),
    forward_to_feishu_dm: Boolean(preferences.forward_to_feishu_dm),
    muted_drawer_ids_json: Array.from(new Set(preferences.muted_drawer_ids_json || [])),
    throttle_window_minutes: Number(preferences.throttle_window_minutes),
    quiet_hours_json:
      quiet && quiet.enabled ? { enabled: true, start: quiet.start.trim(), end: quiet.end.trim() } : null,
  };
}
export async function loadNotificationPreferences(
  apiClient: NotificationPreferencesApi,
  token: string,
): Promise<NotificationPreferencesOutcome> {
  try {
    const [subscriptions, drawerRes, loadedPreferences] = await Promise.all([
      apiClient.listSubscriptions(token),
      apiClient.listDrawers(token),
      apiClient.getNotificationPreferences ? apiClient.getNotificationPreferences(token) : Promise.resolve(null),
    ]);
    const defaults = createDefaultNotificationPreferences();
    const quiet = loadedPreferences?.quiet_hours_json;
    const preferences: NotificationPreferences = loadedPreferences
      ? {
          ...defaults,
          ...loadedPreferences,
          muted_drawer_ids_json: Array.isArray(loadedPreferences.muted_drawer_ids_json)
            ? loadedPreferences.muted_drawer_ids_json.filter((item): item is string => typeof item === "string")
            : [],
          quiet_hours_json:
            quiet && typeof quiet === "object" && typeof quiet.start === "string" && typeof quiet.end === "string"
              ? { enabled: Boolean(quiet.enabled), start: quiet.start, end: quiet.end }
              : null,
        }
      : defaults;
    return {
      ok: true,
      forbidden: false,
      error: null,
      subscriptions: Array.isArray(subscriptions) ? subscriptions.slice() : [],
      drawers: Array.isArray(drawerRes?.accessible) ? drawerRes.accessible.slice() : [],
      preferences,
    };
  } catch (err) {
    const message = (err as Error)?.message || "加载通知订阅失败";
    return {
      ok: false,
      forbidden: isForbiddenError(message, errorStatus(err)),
      error: message,
      subscriptions: [],
      drawers: [],
      preferences: createDefaultNotificationPreferences(),
    };
  }
}
export async function saveNotificationPreferences(
  apiClient: NotificationPreferencesApi,
  token: string,
  preferences: NotificationPreferences,
): Promise<NotificationActionOutcome> {
  const validationError = validateNotificationPreferences(preferences);
  if (validationError) return { ok: false, forbidden: false, error: validationError };
  if (!apiClient.updateNotificationPreferences) {
    return { ok: false, forbidden: false, error: "当前会话暂不支持保存通知偏好" };
  }
  try {
    await apiClient.updateNotificationPreferences(token, buildNotificationPreferencesPayload(preferences));
    return { ok: true, forbidden: false, error: null };
  } catch (err) {
    const message = (err as Error)?.message || "保存通知偏好失败";
    return { ok: false, forbidden: isForbiddenError(message, errorStatus(err)), error: message };
  }
}
export async function createNotificationSubscription(
  apiClient: NotificationPreferencesApi,
  token: string,
  draft: SubscriptionDraft,
): Promise<NotificationActionOutcome> {
  const check = validateSubscriptionDraft(draft);
  if (!check.ok) return { ok: false, forbidden: false, error: check.error };
  try {
    await apiClient.createSubscription(token, buildSubscriptionPayload(draft));
    return { ok: true, forbidden: false, error: null };
  } catch (err) {
    const message = (err as Error)?.message || "保存通知订阅失败";
    return { ok: false, forbidden: isForbiddenError(message, errorStatus(err)), error: message };
  }
}
export async function removeNotificationSubscription(
  apiClient: NotificationPreferencesApi,
  token: string,
  id: string,
): Promise<NotificationActionOutcome> {
  try {
    await apiClient.deleteSubscription(token, id);
    return { ok: true, forbidden: false, error: null };
  } catch (err) {
    const message = (err as Error)?.message || "删除通知订阅失败";
    return { ok: false, forbidden: isForbiddenError(message, errorStatus(err)), error: message };
  }
}
export function maskEndpointUrl(raw: unknown): string {
  if (typeof raw !== "string" || !raw.trim()) return "***";
  try {
    const parsed = new URL(raw.trim());
    if (!parsed.protocol || !parsed.host) return "***";
    return `${parsed.protocol}//${parsed.host}/***`;
  } catch {
    return "***";
  }
}
export function maskEmail(raw: unknown): string {
  if (typeof raw !== "string" || !raw.trim()) return "未填接收邮箱";
  const trimmed = raw.trim();
  const at = trimmed.indexOf("@");
  if (at <= 0 || at === trimmed.length - 1) return "***";
  return `${trimmed.slice(0, 1)}***@${trimmed.slice(at + 1)}`;
}
export function endpointChannelLabel(channelType: string): string {
  if (channelType === "webhook") return "自定义接收地址";
  if (channelType === "feishu_bot") return "飞书机器人";
  if (channelType === "email") return "企业邮箱";
  return channelType;
}
export function endpointSummary(endpoint: NotificationEndpoint): string {
  const cfg =
    endpoint.target_config_json && typeof endpoint.target_config_json === "object" ? endpoint.target_config_json : {};
  if (endpoint.channel_type === "webhook") {
    return `${endpointChannelLabel(endpoint.channel_type)} · ${maskEndpointUrl(cfg.url)}`;
  }
  if (endpoint.channel_type === "feishu_bot") {
    return `${endpointChannelLabel(endpoint.channel_type)} · ${maskEndpointUrl(cfg.webhook_url ?? cfg.url)}`;
  }
  if (endpoint.channel_type === "email") {
    const host = typeof cfg.smtp_host === "string" && cfg.smtp_host.trim() ? cfg.smtp_host.trim() : "未填发件服务器";
    const port = typeof cfg.smtp_port === "number" && Number.isFinite(cfg.smtp_port) ? `:${cfg.smtp_port}` : "";
    return `${endpointChannelLabel(endpoint.channel_type)} · ${host}${port} → ${maskEmail(cfg.to_email)}`;
  }
  return endpointChannelLabel(endpoint.channel_type);
}
export function deliveryStatusLabel(status: string): string {
  const labels: Record<string, string> = { pending: "待发送", queued: "排队中", delivered: "已送达", failed: "发送失败", skipped: "已跳过", };
  return labels[status] || status;
}
export function deliveryStatusTone(status: string): "green" | "red" | "amber" | "blue" | "gray" {
  if (status === "delivered") return "green";
  if (status === "failed") return "red";
  if (status === "queued") return "blue";
  if (status === "pending") return "amber";
  return "gray";
}
export function notificationChannelLabel(channel: string): string {
  const labels: Record<string, string> = { sse: "站内消息", webhook: "自定义接收地址", feishu_bot: "飞书机器人", email: "邮箱", };
  return labels[channel] || channel;
}
export function subscriptionScopeLabel(
  subscription: Pick<NotificationSubscriptionItem, "drawer_id" | "drawer_name">,
): string {
  if (subscription.drawer_name && subscription.drawer_name.trim()) return subscription.drawer_name.trim();
  if (subscription.drawer_id) return `空间 ${subscription.drawer_id.slice(0, 8)}…`;
  return "全部我有权访问的空间";
}
export function subscriptionKeywordsLabel(keywords: string[] | null | undefined): string {
  const list = normalizeKeywords(keywords || []);
  return list.length > 0 ? list.join("、") : "不限关键字";
}
export function subscriptionChannelsLabel(channels: string[] | null | undefined): string {
  const list = Array.isArray(channels) ? channels.filter(Boolean) : [];
  if (list.length === 0) return "站内消息";
  return list.map(notificationChannelLabel).join("、");
}
export function subscriptionCronLabel(expr: string | null | undefined): string {
  const trimmed = (expr || "").trim();
  if (!trimmed) return "不定时";
  const preset = DIGEST_CRON_PRESETS.find((item) => item.value === trimmed);
  return preset ? `定时 · ${preset.label}` : "自定义定时（上海时间）";
}
