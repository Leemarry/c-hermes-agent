/**
 * Web 版统一超级输入框纯逻辑：运行环境、权限档位、技能多选、消耗文案、
 * 待发送队列（默认排队：撤回 × 与 追加到本次）与发送负载构造。
 */
import type { ComposerInputValue } from "./structuredComposerLogic";

export type RuntimeEnvId = "cloud" | "local";
export interface RuntimeEnvOption {
  id: RuntimeEnvId;
  label: string;
  hint: string;
  available: boolean;
}
/** 本轮默认云电脑；浏览器下本地电脑保持禁用说明位，Tauri 桌面壳内开放显式授权目录模式。 */
export const RUNTIME_ENVS: readonly RuntimeEnvOption[] = [
  { id: "cloud", label: "云电脑", hint: "在托管云电脑中运行，关掉页面任务也会继续", available: true },
  { id: "local", label: "本地电脑", hint: "仅桌面客户端可用（浏览器端暂未开放）：按你显式授权的本机目录读取", available: false },
];
export function isDesktopLocalAvailable(): boolean {
  if (typeof window === "undefined") return false;
  const win = window as unknown as { __TAURI_INTERNALS__?: { invoke?: unknown } };
  return typeof win.__TAURI_INTERNALS__?.invoke === "function";
}
export function getRuntimeEnvs(localAvailable = false): readonly RuntimeEnvOption[] {
  if (!localAvailable) return RUNTIME_ENVS;
  return [
    RUNTIME_ENVS[0],
    { id: "local", label: "本地电脑", hint: "仅读取你在桌面端显式选择的单个授权目录（不会全盘扫描）", available: true },
  ];
}
export const DEFAULT_RUNTIME_ENV: RuntimeEnvId = "cloud";
export function runtimeEnvOption(id?: string | null): RuntimeEnvOption {
  return RUNTIME_ENVS.find((env) => env.id === id) ?? RUNTIME_ENVS[0];
}

export type PermissionTierId = "read_only" | "ask_before_write" | "auto_write";
export interface PermissionTierOption {
  id: PermissionTierId;
  label: string;
  hint: string;
}
export const PERMISSION_TIERS: readonly PermissionTierOption[] = [
  { id: "read_only", label: "只读", hint: "只查看与检索，不改任务和文件" },
  { id: "ask_before_write", label: "确认后写入", hint: "改任务或写文件前先弹确认卡，等你同意" },
  { id: "auto_write", label: "空间内自动执行", hint: "空间内低风险写入自动完成；高危写保护始终生效，不会改授权、密钥或通知偏好" },
];
export const DEFAULT_PERMISSION_TIER: PermissionTierId = "ask_before_write";
export function permissionTierOption(id?: string | null): PermissionTierOption {
  return PERMISSION_TIERS.find((tier) => tier.id === id) ?? PERMISSION_TIERS[1];
}

/* 技能多选 ---------------------------------------------------------------- */

export function toggleSkill(selected: readonly string[], skillId: string): string[] {
  return selected.includes(skillId) ? selected.filter((id) => id !== skillId) : [...selected, skillId];
}

/**
 * 选项异步到达时的有效值：受控时用外部值；非受控时内部值若已不在选项列表里
 * （例如空间 / 模型列表在挂载后才加载回来）回退到第一项，避免选择为空导致无法发送。
 */
export function resolveOptionId(propValue: string | undefined, innerValue: string, options: readonly { id: string }[]): string {
  // 空字符串按「尚未选定」处理：菜单视觉上会回退展示第一项，发送也应使用同一项，不能显示第一项却按空值拦截。
  if (propValue) return propValue;
  if (innerValue && options.some((option) => option.id === innerValue)) return innerValue;
  return options[0]?.id ?? innerValue;
}

/* 顶部消耗显示 ------------------------------------------------------------- */

export interface ComposerConsumption {
  tokens_in?: number;
  tokens_out?: number;
  cost_cents?: number | null;
}
export function totalTokens(consumption?: ComposerConsumption | null): number {
  const input = Math.max(0, Math.round(consumption?.tokens_in || 0));
  const output = Math.max(0, Math.round(consumption?.tokens_out || 0));
  return input + output;
}
export function formatTokens(count: number): string {
  if (!Number.isFinite(count) || count <= 0) return "0";
  if (count < 1000) return String(Math.round(count));
  if (count < 10000) return `${(count / 1000).toFixed(1)}k`;
  return `${(count / 10000).toFixed(1)}万`;
}
export function formatEstimatedCost(costCents?: number | null): string {
  if (costCents === null || costCents === undefined || !Number.isFinite(costCents) || costCents < 0) return "—";
  return `¥${(costCents / 100).toFixed(2)}`;
}
export function formatConsumptionLine(consumption?: ComposerConsumption | null): string {
  const tokens = totalTokens(consumption);
  const cost = consumption?.cost_cents;
  if (tokens === 0 && (cost === null || cost === undefined)) return "本次尚未消耗 tokens";
  const parts = [`本次已用 ${formatTokens(tokens)} tokens`];
  if (cost !== null && cost !== undefined) parts.push(`约 ${formatEstimatedCost(cost)}`);
  return parts.join(" · ");
}

/* 待发送队列（默认排队「待发送」） ------------------------------------------ */

export type InboxStatus = "queued" | "promoted" | "cancelled" | "consumed";
export interface PendingQueueItem {
  id: string;
  content: string;
  status: InboxStatus | string;
  mode?: string;
  created_at?: string;
}

export const DEFAULT_SEND_MODE = "queue" as const;

export function visibleQueue<T extends PendingQueueItem>(items: readonly T[]): T[] {
  return items.filter((item) => item.status === "queued");
}
export function nextQueuedItem<T extends PendingQueueItem>(items: readonly T[]): T | null {
  return items.find((item) => item.status === "queued") ?? null;
}
export function queueCountLabel(count: number): string {
  return count > 0 ? `待发送 ${count} 条` : "";
}
export function makeLocalQueueItem(content: string, seq: number, nowMs?: number): PendingQueueItem {
  const stamp = nowMs ?? Date.now();
  return { id: `queued-${stamp}-${seq}`, content: content.trim(), status: "queued", mode: DEFAULT_SEND_MODE, created_at: new Date(stamp).toISOString() };
}
export function addQueuedItem<T extends PendingQueueItem>(items: readonly T[], item: T): T[] {
  return [...items, item];
}
/** × 撤回：从可见队列移除。 */
export function removeQueuedItem<T extends PendingQueueItem>(items: readonly T[], id: string): T[] {
  return items.filter((item) => item.id !== id);
}
/** 追加到本次：标记为 promoted（不再停留在待发送队列）。 */
export function promoteQueuedItem<T extends PendingQueueItem>(items: readonly T[], id: string): T[] {
  return items.map((item) => (item.id === id ? ({ ...item, status: "promoted" } as T) : item));
}
/** 切换单条待发送消息模式：排队（本轮结束后自动续跑）↔ 插话（下一步骤边界自动注入）。 */
export function nextQueueMode(mode?: string | null): "queue" | "steer" {
  return mode === "steer" ? "queue" : "steer";
}
export function setQueuedItemMode<T extends PendingQueueItem>(items: readonly T[], id: string, mode: "queue" | "steer"): T[] {
  return items.map((item) => (item.id === id ? ({ ...item, mode } as T) : item));
}

/* 发送负载 ----------------------------------------------------------------- */

export interface ComposerSendPayload {
  content_text: string;
  space_id: string;
  runtime_env: RuntimeEnvId;
  permission_tier: PermissionTierId;
  skill_ids: string[];
  model_id: string;
  /** 结构化输入才带：是否选中 @助手 Token（不代表斜杠命令）。 */
  mentions_assistant?: boolean;
  mentions?: Array<{ id: string; kind: string; label: string; trigger: string }>;
  commands?: Array<{ id: string; kind: string; label: string; trigger: string; invokes_assistant: boolean }>;
  /** 是否因结构化 @助手 或默认唤起 AI 的斜杠命令/技能而进入 AI 流程。 */
  invokes_assistant?: boolean;
}

export function buildComposerSendPayload(input: {
  text: string;
  spaceId: string;
  runtimeEnv?: RuntimeEnvId;
  permissionTier?: PermissionTierId;
  skillIds?: readonly string[];
  modelId: string;
  structured?: ComposerInputValue | null;
}): ComposerSendPayload | null {
  const text = (input.text || "").trim();
  const spaceId = (input.spaceId || "").trim();
  if (!text || !spaceId) return null;
  const payload: ComposerSendPayload = {
    content_text: text,
    space_id: spaceId,
    runtime_env: input.runtimeEnv ?? DEFAULT_RUNTIME_ENV,
    permission_tier: input.permissionTier ?? DEFAULT_PERMISSION_TIER,
    skill_ids: [...(input.skillIds || [])],
    model_id: input.modelId,
  };
  const structured = input.structured;
  if (structured) {
    const mentions = (structured.mentions || []).map((token) => ({
      id: token.id,
      kind: token.kind,
      label: token.label,
      trigger: token.trigger,
    }));
    const commands = (structured.commands || []).map((token) => ({
      id: token.id,
      kind: token.kind,
      label: token.label,
      trigger: token.trigger,
      invokes_assistant: token.invokesAssistant !== false,
    }));
    if (mentions.length > 0) {
      payload.mentions = mentions;
      payload.mentions_assistant = Boolean(structured.assistantMentioned);
    }
    if (commands.length > 0) payload.commands = commands;
    if (mentions.length > 0 || commands.length > 0) payload.invokes_assistant = Boolean(structured.invokesAssistant);
  }
  return payload;
}
