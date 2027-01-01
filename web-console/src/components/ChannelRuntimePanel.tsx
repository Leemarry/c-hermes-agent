"use client";
import { useState, type ReactNode } from "react";
import { Inbox, Loader2, RefreshCw, ShieldAlert } from "lucide-react";
import { Badge, Button, Card, EmptyState, InfoTip, MenuSelect, Modal, Skeleton } from "@/components/ui";
import type { ChannelBinding, ChannelDeliveryLog, ChannelRuntimeStatus, DeliveryQuery, StewardMount } from "@/lib/types";
import { mountDisplayName, platformLabel } from "./stewardCenterLogic";
import { RUNTIME_SWITCH_ENV, deliveryBindingName, deliveryKindLabel, deliveryStatsLine, deliveryStatusLabel, deliveryStatusTone, filterDeliveries, formatDeliveryTime, runtimeEnabledLabel, runtimeEnabledTone, runtimePlatformLabels, truncateSummary } from "./channelRuntimeLogic";
export interface ChannelRuntimePanelProps {
  status: ChannelRuntimeStatus | null; deliveries: ChannelDeliveryLog[]; bindings: ChannelBinding[]; mounts?: StewardMount[];
  filterBindingId: string | null; loading: boolean; error: string | null; forbidden?: boolean;
  onFilterChange: (bindingId: string | null) => void; query: DeliveryQuery; onQueryChange: (filters: DeliveryQuery) => void;
  onRefresh: () => void; onOpenBinding?: (bindingId: string) => void; onOpenAuthorization?: () => void;
  onRetryDelivery?: (deliveryId: string) => Promise<void>;
}
const ICON = "h-3.5 w-3.5";
function DetailRow({ label, children }: { label: string; children: ReactNode }) {
  return <><dt className="text-[#8e8e93]">{label}</dt><dd className="min-w-0">{children}</dd></>;
}
function DeliveryTable({ deliveries, bindings, mounts, filtersActive, onOpenBinding, onOpenAuthorization, onRetryDelivery }: {
  deliveries: ChannelDeliveryLog[]; bindings: ChannelBinding[]; mounts?: StewardMount[]; filtersActive: boolean;
  onOpenBinding?: (bindingId: string) => void; onOpenAuthorization?: () => void; onRetryDelivery?: (deliveryId: string) => Promise<void>;
}) {
  const [selected, setSelected] = useState<ChannelDeliveryLog | null>(null);
  const [retryingId, setRetryingId] = useState<string | null>(null);
  const [retryError, setRetryError] = useState<string | null>(null);
  if (deliveries.length === 0) {
    return <EmptyState icon={Inbox}><p className="text-sm">{filtersActive ? "当前筛选条件下暂无投递记录" : "暂无通道投递记录"}</p></EmptyState>;
  }
  const retry = async (id: string) => {
    if (!onRetryDelivery || !window.confirm("确认向原飞书群重试投递这条通知？")) return;
    setRetryingId(id); setRetryError(null);
    try { await onRetryDelivery(id); }
    catch (error) { setRetryError(error instanceof Error ? error.message : "重试失败，请刷新日志后再试。"); }
    finally { setRetryingId(null); }
  };
  return (
    <>
      {retryError && <p role="alert" className="mb-2 text-xs text-red-600">{retryError}</p>}
      <div className="overflow-x-auto">
        <table className="ui-table">
          <caption className="sr-only">通道投递日志</caption>
          <thead><tr>{["时间", "群绑定 / 平台", "事件类型", "状态", "摘要 / 原因", "操作"].map((label) => <th key={label} scope="col">{label}</th>)}</tr></thead>
          <tbody>
            {deliveries.map((log) => {
              const errorText = truncateSummary(log.error);
              const canRetry = onRetryDelivery && log.platform === "feishu_group" && log.kind === "broadcast" && log.status === "failed";
              return (
                <tr key={log.id}>
                  <td className="whitespace-nowrap tabular-nums text-[#8e8e93]">{formatDeliveryTime(log.created_at)}</td>
                  <td className="min-w-32 break-words"><span className="font-medium text-[#111112]">{deliveryBindingName(bindings, log.binding_id)}</span> · {platformLabel(log.platform)}</td>
                  <td><div className="whitespace-nowrap">{deliveryKindLabel(log.kind)}</div>{mounts && <div className="text-[11px] text-[#8e8e93]">{mountDisplayName(mounts, log.mount_id)}</div>}</td>
                  <td><Badge tone={deliveryStatusTone(log.status)}>{deliveryStatusLabel(log.status)}</Badge></td>
                  <td className="min-w-40 max-w-xs"><div className="truncate">{truncateSummary(log.summary) || "—"}</div>{errorText && <div className="mt-1 break-words text-[11px] text-red-600">{errorText}</div>}</td>
                  <td>
                    <div className="flex flex-wrap items-center gap-1">
                      <Button size="xs" variant="outline" onClick={() => setSelected(log)}>详情</Button>
                      {canRetry && <Button size="xs" variant="outline" disabled={retryingId !== null} icon={retryingId === log.id ? <Loader2 className={`${ICON} animate-spin`} strokeWidth={1.75} /> : undefined} onClick={() => void retry(log.id)}>{retryingId === log.id ? "正在重试" : "重试投递"}</Button>}
                      {onOpenBinding && bindings.some((binding) => binding.id === log.binding_id) && <Button size="xs" variant="ghost" onClick={() => onOpenBinding(log.binding_id)}>查看绑定</Button>}
                      {onOpenAuthorization && log.status === "failed" && <Button size="xs" variant="ghost" onClick={onOpenAuthorization}>去授权</Button>}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {selected && <Modal label="投递详情" className="max-w-xl p-6" onClose={() => setSelected(null)}>
        <h4 className="font-semibold text-[#111112]">投递详情</h4>
        <dl className="mt-4 grid grid-cols-[7rem_1fr] gap-x-3 gap-y-2 text-xs">
          <DetailRow label="投递编号"><span className="break-all font-medium">{selected.id}</span></DetailRow>
          <DetailRow label="时间">{formatDeliveryTime(selected.created_at)}</DetailRow>
          <DetailRow label="通道">{deliveryBindingName(bindings, selected.binding_id)} · {platformLabel(selected.platform)}</DetailRow>
          <DetailRow label="会话标识"><span className="break-all">{truncateSummary(selected.external_chat_id, 28)}</span></DetailRow>
          <DetailRow label="类型 / 状态">{deliveryKindLabel(selected.kind)} · {deliveryStatusLabel(selected.status)}</DetailRow>
          <DetailRow label="摘要"><span className="break-words">{selected.summary || "—"}</span></DetailRow>
          <DetailRow label="错误"><span className="break-words">{selected.error || "—"}</span></DetailRow>
          <DetailRow label={selected.status === "sent" ? "送达时间" : "回报时间"}>{selected.delivered_at ? formatDeliveryTime(selected.delivered_at) : "—"}</DetailRow>
          <DetailRow label="执行挂载">{mounts ? mountDisplayName(mounts, selected.mount_id) : "—"}</DetailRow>
        </dl>
        <div className="mt-5 flex justify-end"><Button variant="outline" onClick={() => setSelected(null)}>关闭</Button></div>
      </Modal>}
    </>
  );
}
export function ChannelRuntimePanel({
  status, deliveries, bindings, mounts, filterBindingId, loading, error, forbidden, query,
  onFilterChange, onQueryChange, onRefresh, onOpenBinding, onOpenAuthorization, onRetryDelivery,
}: ChannelRuntimePanelProps) {
  const visible = filterDeliveries(deliveries, filterBindingId);
  const updateQuery = (next: Partial<DeliveryQuery>) => onQueryChange({ ...query, ...next });
  const filterMissing = Boolean(filterBindingId) && !bindings.some((binding) => binding.id === filterBindingId);
  const filtersActive = Boolean(filterBindingId || query.status || query.fromDate || query.toDate);
  const clearFilter = () => { onFilterChange(null); onQueryChange({ status: "", fromDate: "", toDate: "" }); };
  const platforms = runtimePlatformLabels(status);
  return (
    <section aria-label="通道运行与投递日志" className="min-w-0 space-y-3.5" aria-busy={loading || undefined}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-1.5">
          <h2 className="ui-title whitespace-nowrap">通道运行与投递日志</h2>
          <InfoTip label="查看投递结果和失败原因。日志仅展示消息摘要，时间按 UTC 计算。">查看投递结果和失败原因。日志仅展示消息摘要，时间按 UTC 计算。</InfoTip>
        </div>
        <Button variant="outline" size="xs" icon={<RefreshCw className={`${ICON} ${loading ? "animate-spin" : ""}`} strokeWidth={1.75} />} onClick={onRefresh} disabled={loading}>刷新日志</Button>
      </div>
      {loading && !status ? <Skeleton className="h-12 w-full rounded-xl" /> : status ? (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-2xl border border-black/[0.06] bg-white px-3.5 py-2.5 text-xs text-[#666668]">
          <span title={RUNTIME_SWITCH_ENV}><Badge tone={runtimeEnabledTone(status)}>{runtimeEnabledLabel(status)}</Badge></span>
          {platforms.length > 0 && <div className="flex flex-wrap items-center gap-1.5">支持的平台{platforms.map((label) => <Badge key={label} tone="sky">{label}</Badge>)}</div>}
          <span className="ml-auto tabular-nums">{status.active_bindings} 个已启用绑定</span>
        </div>
      ) : error ? <p className="text-xs text-red-600">运行状态暂不可用，请点击下方「重试」重新加载。</p> : null}
      <div role="group" aria-label="筛选投递日志" className="flex flex-wrap items-center gap-2 text-xs text-[#666668]">
        <select aria-label="按通道绑定筛选投递日志" className="ui-input-sm w-auto max-w-full rounded-full sm:max-w-56" value={filterBindingId ?? ""} onChange={(e) => onFilterChange(e.target.value || null)} disabled={loading && bindings.length === 0}>
          <option value="">全部绑定</option>
          {filterMissing && filterBindingId && <option value={filterBindingId}>未知/已移除绑定</option>}
          {bindings.map((binding) => <option key={binding.id} value={binding.id}>{binding.display_name}</option>)}
        </select>
        <MenuSelect label="按投递状态筛选" value={query.status} onChange={(value) => updateQuery({ status: value as DeliveryQuery["status"] })}
          options={[{ value: "", label: "全部状态" }, { value: "claimed", label: "已认领" }, { value: "sent", label: "已送达" }, { value: "failed", label: "失败" }, { value: "skipped", label: "已跳过" }]} className="ui-input-sm" />
        <label className="flex items-center gap-1 rounded-full border border-black/[0.08] bg-white px-3 py-1.5">UTC 开始日期
          <input aria-label="投递 UTC 开始日期" type="date" max={query.toDate || undefined} value={query.fromDate} onChange={(e) => updateQuery({ fromDate: e.target.value })} className="text-[#111112]" />
        </label>
        <label className="flex items-center gap-1 rounded-full border border-black/[0.08] bg-white px-3 py-1.5">UTC 结束日期
          <input aria-label="投递 UTC 结束日期" type="date" min={query.fromDate || undefined} value={query.toDate} onChange={(e) => updateQuery({ toDate: e.target.value })} className="text-[#111112]" />
        </label>
        {filtersActive && <Button variant="ghost" size="xs" onClick={clearFilter}>清除筛选条件</Button>}
      </div>
      <Card className="px-4 pb-2 pt-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1.5">
            <h3 className="whitespace-nowrap text-sm font-semibold text-[#111112]">投递日志</h3>
            <InfoTip label="最近 100 条 · 仅限有通道管理权限的成员查看">最近 100 条 · 仅限有通道管理权限的成员查看</InfoTip>
          </div>
          {!loading && !error && visible.length > 0 && <span className="text-xs text-[#8e8e93]">{deliveryStatsLine(visible)}</span>}
        </div>
        {error && (
          <div role="alert" className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-red-200 px-3 py-2 text-xs text-red-700">
            <span className="flex items-center gap-2"><ShieldAlert className={ICON} strokeWidth={1.75} />{forbidden ? `权限不足：${error}（具备通道管理权限且登录会话有效时可查看组织投递日志）` : error}</span>
            <Button variant="outline" size="xs" icon={<RefreshCw className={ICON} strokeWidth={1.75} />} onClick={onRefresh}>重试</Button>
          </div>
        )}
        {loading ? (
          <div className="mt-3 space-y-2"><Skeleton className="h-10 w-full rounded-lg" /><Skeleton className="h-10 w-full rounded-lg" /><Skeleton className="h-10 w-full rounded-lg" /></div>
        ) : error && deliveries.length === 0 ? null : (
          <DeliveryTable deliveries={visible} bindings={bindings} mounts={mounts} filtersActive={filtersActive} onOpenBinding={onOpenBinding} onOpenAuthorization={onOpenAuthorization} onRetryDelivery={onRetryDelivery} />
        )}
      </Card>
    </section>
  );
}
