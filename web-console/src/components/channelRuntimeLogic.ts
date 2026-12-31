import type {
  ChannelBinding,
  ChannelDeliveryKind,
  ChannelDeliveryLog,
  ChannelDeliveryStatus,
  ChannelRuntimeStatus,
  DeliveryQuery,
} from "@/lib/types";
import { errorStatus, isForbiddenError, platformLabel } from "./stewardCenterLogic";

export const DELIVERY_KIND_LABELS: Record<ChannelDeliveryKind, string> = {
  broadcast: "实时播报",
  cron: "定时简报",
  interaction: "交互回复",
  ingest: "归档入库",
};

export const DELIVERY_STATUS_LABELS: Record<ChannelDeliveryStatus, string> = {
  claimed: "已认领",
  sent: "已送达",
  failed: "失败",
  skipped: "已跳过",
};

export const DELIVERY_STATUS_TONES: Record<ChannelDeliveryStatus, string> = {
  claimed: "amber",
  sent: "green",
  failed: "red",
  skipped: "gray",
};

export const RUNTIME_SWITCH_ENV = "ENABLE_CHANNEL_RUNTIME";
export const DELIVERY_SUMMARY_MAX = 120;

export interface ChannelRuntimeApi {
  getChannelRuntimeStatus(token: string): Promise<ChannelRuntimeStatus>;
  listChannelDeliveries(token: string, bindingId?: string | null, limit?: number, filters?: Partial<DeliveryQuery>): Promise<ChannelDeliveryLog[]>;
}

export interface ChannelRuntimeData {
  status: ChannelRuntimeStatus | null;
  deliveries: ChannelDeliveryLog[];
}

export interface ChannelRuntimeLoadOutcome {
  ok: boolean;
  forbidden: boolean;
  error: string | null;
  data: ChannelRuntimeData;
}

export function emptyRuntimeData(): ChannelRuntimeData {
  return { status: null, deliveries: [] };
}

export function deliveryKindLabel(value: ChannelDeliveryKind | string): string {
  return DELIVERY_KIND_LABELS[value as ChannelDeliveryKind] || value;
}

export function deliveryStatusLabel(value: ChannelDeliveryStatus | string): string {
  return DELIVERY_STATUS_LABELS[value as ChannelDeliveryStatus] || value;
}

export function deliveryStatusTone(value: ChannelDeliveryStatus | string): string {
  return DELIVERY_STATUS_TONES[value as ChannelDeliveryStatus] || "gray";
}

export function runtimeEnabledLabel(status: ChannelRuntimeStatus | null): string {
  if (!status) return "未知";
  return status.enabled ? "总开关已开启" : "总开关已关闭（默认）";
}

export function runtimeEnabledTone(status: ChannelRuntimeStatus | null): string {
  return status?.enabled ? "green" : "gray";
}

export function runtimePlatformLabels(status: ChannelRuntimeStatus | null): string[] {
  if (!status || !Array.isArray(status.platforms)) return [];
  return status.platforms.map((platform) => platformLabel(platform));
}

export function truncateSummary(text: string | null | undefined, max = DELIVERY_SUMMARY_MAX): string {
  const normalized = (text || "").replace(/\s+/g, " ").trim();
  if (!normalized) return "";
  return normalized.length > max ? `${normalized.slice(0, max)}…` : normalized;
}

export function filterDeliveries(deliveries: ChannelDeliveryLog[], bindingId: string | null): ChannelDeliveryLog[] {
  if (!bindingId) return deliveries;
  return deliveries.filter((log) => log.binding_id === bindingId);
}

export function deliveryBindingName(bindings: ChannelBinding[], bindingId: string): string {
  return bindings.find((binding) => binding.id === bindingId)?.display_name || "未知/已移除绑定";
}

export function deliveryStatsLine(deliveries: ChannelDeliveryLog[]): string {
  const counts: Record<ChannelDeliveryStatus, number> = { claimed: 0, sent: 0, failed: 0, skipped: 0 };
  for (const log of deliveries) {
    if (log.status in counts) counts[log.status] += 1;
  }
  return `共 ${deliveries.length} 条 · 已送达 ${counts.sent} · 失败 ${counts.failed} · 已认领 ${counts.claimed} · 已跳过 ${counts.skipped}`;
}

export function formatDeliveryTime(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (num: number) => String(num).padStart(2, "0");
  return `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())} ${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())} UTC`;
}

export async function loadChannelRuntimeData(
  apiClient: ChannelRuntimeApi,
  token: string,
  bindingId: string | null = null,
  filters: Partial<DeliveryQuery> = {},
): Promise<ChannelRuntimeLoadOutcome> {
  try {
    const [status, deliveries] = await Promise.all([
      apiClient.getChannelRuntimeStatus(token),
      apiClient.listChannelDeliveries(token, bindingId, 100, filters),
    ]);
    return {
      ok: true,
      forbidden: false,
      error: null,
      data: {
        status,
        deliveries: Array.isArray(deliveries) ? deliveries.slice() : [],
      },
    };
  } catch (err) {
    const message = (err as Error)?.message || "加载通道运行与投递日志失败";
    return {
      ok: false,
      forbidden: isForbiddenError(message, errorStatus(err)),
      error: message,
      data: emptyRuntimeData(),
    };
  }
}
