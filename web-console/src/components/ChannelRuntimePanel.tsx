"use client";
import React, { useState } from "react";
import { Inbox, Loader2, RefreshCw, ShieldAlert } from "lucide-react";
import { Badge, Button, Card, EmptyState, Modal, Select, Skeleton, cn } from "@/components/ui";
import type { ChannelBinding, ChannelDeliveryLog, ChannelRuntimeStatus, DeliveryQuery, StewardMount } from "@/lib/types";
import { mountDisplayName, platformLabel } from "./stewardCenterLogic";
import {
  RUNTIME_SWITCH_ENV,
  deliveryBindingName,
  deliveryKindLabel,
  deliveryStatsLine,
  deliveryStatusLabel,
  deliveryStatusTone,
  filterDeliveries,
  formatDeliveryTime,
  runtimeEnabledLabel,
  runtimeEnabledTone,
  runtimePlatformLabels,
  truncateSummary,
} from "./channelRuntimeLogic";

export interface ChannelRuntimePanelProps {
  status: ChannelRuntimeStatus | null;
  deliveries: ChannelDeliveryLog[];
  bindings: ChannelBinding[];
  mounts?: StewardMount[];
  filterBindingId: string | null;
  loading: boolean;
  error: string | null;
  forbidden?: boolean;
  onFilterChange: (bindingId: string | null) => void;
  query: DeliveryQuery;
  onQueryChange: (filters: DeliveryQuery) => void;
  onRefresh: () => void;
  onOpenBinding?: (bindingId: string) => void;
  onOpenAuthorization?: () => void;
  onRetryDelivery?: (deliveryId: string) => Promise<void>;
}

function DeliveryTable({
  deliveries,
  bindings,
  mounts,
  filtersActive,
  onOpenBinding,
  onOpenAuthorization,
  onRetryDelivery,
}: {
  deliveries: ChannelDeliveryLog[];
  bindings: ChannelBinding[];
  mounts?: StewardMount[];
  filtersActive: boolean;
  onOpenBinding?: (bindingId: string) => void;
  onOpenAuthorization?: () => void;
  onRetryDelivery?: (deliveryId: string) => Promise<void>;
}) {
  const [selected, setSelected] = useState<ChannelDeliveryLog | null>(null);
  const [retryingId, setRetryingId] = useState<string | null>(null);
  const [retryError, setRetryError] = useState<string | null>(null);
  if (deliveries.length === 0) {
    if (filtersActive) {
      return (
        <EmptyState icon={Inbox}>
          <p className="tm">当前筛选条件下暂无投递记录。</p>
        </EmptyState>
      );
    }
    return (
      <EmptyState icon={Inbox}>
        <p className="tm">暂无通道投递记录（总开关关闭或尚未产生播报 / 简报时属正常）。</p>
      </EmptyState>
    );
  }
  return (
    <>
      {retryError && <p role="alert" className="mb-2 tx text-red-600">{retryError}</p>}
      <div className="overflow-x-auto">
        <table className="wf border-separate border-spacing-x-0 border-spacing-y-2 text-left tx">
          <caption className="sr-only">通道投递日志</caption>
          <thead className="bg-slate-100 c6 whitespace-nowrap">
            <tr>
              <th scope="col" className="rounded-l-lg px-3 y2 fm">时间</th>
              <th scope="col" className="px-3 y2 fm">群绑定 / 平台</th>
              <th scope="col" className="px-3 y2 fm">事件类型</th>
              <th scope="col" className="px-3 y2 fm">状态</th>
              <th scope="col" className="px-3 y2 fm">摘要 / 原因</th>
              <th scope="col" className="rounded-r-lg px-3 y2 fm">操作</th>
            </tr>
          </thead>
          <tbody className="[&_td]:border-y [&_td]:border-slate-100">
            {deliveries.map((log) => {
              const summary = truncateSummary(log.summary);
              const errorText = truncateSummary(log.error);
              return (
                <tr key={log.id} className="hover:bg-slate-50">
                  <td className="rounded-l-lg border-l px-3 y2 whitespace-nowrap tabular-nums c5">{formatDeliveryTime(log.created_at)}</td>
                  <td className="px-3 y2 min-w-32 break-words">
                    <span className="fm c9">{deliveryBindingName(bindings, log.binding_id)}</span> · {platformLabel(log.platform)}
                  </td>
                  <td className="px-3 y2">
                    <div className="whitespace-nowrap">{deliveryKindLabel(log.kind)}</div>
                    {mounts && <div className="t1 c5">{mountDisplayName(mounts, log.mount_id)}</div>}
                  </td>
                  <td className="px-3 y2">
                    <Badge tone={deliveryStatusTone(log.status)}>{deliveryStatusLabel(log.status)}</Badge>
                  </td>
                  <td className="px-3 y2 min-w-40 max-w-xs">
                    <div className="tr">{summary || "—"}</div>
                    {errorText && <div className="mt-1 t1 break-words text-red-600">{errorText}</div>}
                  </td>
                  <td className="rounded-r-lg border-r px-3 y2">
                    <div className="f fw ic g1">
                      <Button size="xs" variant="outline" onClick={() => setSelected(log)}>详情</Button>
                      {onRetryDelivery && log.platform === "feishu_group" && log.kind === "broadcast" && log.status === "failed" && <Button size="xs" variant="outline" disabled={retryingId !== null} icon={retryingId === log.id ? <Loader2 className="hy wy animate-spin" /> : undefined} onClick={() => {
                        if (!window.confirm("确认向原飞书群重试投递这条通知？")) return;
                        setRetryingId(log.id);
                        setRetryError(null);
                        void onRetryDelivery(log.id).catch((error: unknown) => setRetryError(error instanceof Error ? error.message : "重试失败，请刷新日志后再试。"))
                          .finally(() => setRetryingId(null));
                      }}>{retryingId === log.id ? "正在重试" : "重试投递"}</Button>}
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
      {selected && <Modal label="投递详情" className="max-w-xl r4 bw p-6" onClose={() => setSelected(null)}>
        <h4 className="f7 c9">投递详情</h4>
        <dl className="mt-4 grid grid-cols-[7rem_1fr] gap-x-3 gap-y-2 tx">
          <dt className="c5">投递编号</dt><dd className="break-all fm">{selected.id}</dd>
          <dt className="c5">时间</dt><dd>{formatDeliveryTime(selected.created_at)}</dd>
          <dt className="c5">通道</dt><dd>{deliveryBindingName(bindings, selected.binding_id)} · {platformLabel(selected.platform)}</dd>
          <dt className="c5">会话标识</dt><dd className="break-all">{truncateSummary(selected.external_chat_id, 28)}</dd>
          <dt className="c5">类型 / 状态</dt><dd>{deliveryKindLabel(selected.kind)} · {deliveryStatusLabel(selected.status)}</dd>
          <dt className="c5">摘要</dt><dd className="break-words">{selected.summary || "—"}</dd>
          <dt className="c5">错误</dt><dd className="break-words">{selected.error || "—"}</dd>
          <dt className="c5">{selected.status === "sent" ? "送达时间" : "回报时间"}</dt><dd>{selected.delivered_at ? formatDeliveryTime(selected.delivered_at) : "—"}</dd>
          <dt className="c5">执行挂载</dt><dd>{mounts ? mountDisplayName(mounts, selected.mount_id) : "—"}</dd>
        </dl>
        <div className="mt-5 f justify-end"><Button variant="outline" onClick={() => setSelected(null)}>关闭</Button></div>
      </Modal>}
    </>
  );
}

export function ChannelRuntimePanel({
  status,
  deliveries,
  bindings,
  mounts,
  filterBindingId,
  loading,
  error,
  forbidden,
  query,
  onFilterChange,
  onQueryChange,
  onRefresh,
  onOpenBinding,
  onOpenAuthorization,
  onRetryDelivery,
}: ChannelRuntimePanelProps) {
  const visible = filterDeliveries(deliveries, filterBindingId);
  const updateQuery = (next: Partial<DeliveryQuery>) => {
    onQueryChange({ ...query, ...next });
  };
  const filterMissing = Boolean(filterBindingId) && !bindings.some((binding) => binding.id === filterBindingId);
  const filtersActive = Boolean(filterBindingId || query.status || query.fromDate || query.toDate);
  const clearFilter = () => {
    onFilterChange(null);
    onQueryChange({ status: "", fromDate: "", toDate: "" });
  };
  const platforms = runtimePlatformLabels(status);
  return (
    <section aria-label="通道运行与投递日志" className="min-w-0 space-y-3.5" aria-busy={loading || undefined}>
      <div className="f fw ic jb gap-3">
        <div>
          <h2 className="text-xl f7 c9">通道运行与投递日志</h2>
          <p className="tx c5">查看投递结果和失败原因。日志仅展示消息摘要，时间按 UTC 计算。</p>
        </div>
        <Button
          variant="outline"
          size="xs"
          icon={<RefreshCw className={cn("hy wy", loading && "animate-spin")} />}
          onClick={onRefresh}
          disabled={loading}
        >
          刷新日志
        </Button>
      </div>

      {loading && !status ? (
        <Skeleton className="h-12 wf r2" />
      ) : status ? (
        <Card className="f fw ic gap-x-3 gap-y-2 px-3.5 py-3 tx c6">
          <span title={RUNTIME_SWITCH_ENV}>
            <Badge tone={runtimeEnabledTone(status)}>{runtimeEnabledLabel(status)}</Badge>
          </span>
          {platforms.length > 0 && (
            <div className="f fw ic g1">
              支持的平台
              {platforms.map((label) => <Badge key={label} tone="sky">{label}</Badge>)}
            </div>
          )}
          <span className="ml-auto tabular-nums">{status.active_bindings} 个已启用绑定</span>
        </Card>
      ) : error ? (
        <p className="tx text-red-600">运行状态暂不可用，请点击下方「重试」重新加载。</p>
      ) : null}

      <div role="group" aria-label="筛选投递日志" className="f fw ic g2 tx c6">
        <Select
          aria-label="按通道绑定筛选投递日志"
          className="ui-input-sm w-auto max-w-full rounded-full sm:max-w-56"
          value={filterBindingId ?? ""}
          onChange={(e) => onFilterChange(e.target.value || null)}
          disabled={loading && bindings.length === 0}
        >
          <option value="">全部绑定</option>
          {filterMissing && filterBindingId && <option value={filterBindingId}>未知/已移除绑定</option>}
          {bindings.map((binding) => (
            <option key={binding.id} value={binding.id}>{binding.display_name}</option>
          ))}
        </Select>
        <Select className="ui-input-sm w-auto rounded-full" aria-label="按投递状态筛选" value={query.status} onChange={(e) => updateQuery({ status: e.target.value as DeliveryQuery["status"] })}>
          <option value="">全部状态</option>
          <option value="claimed">已认领</option><option value="sent">已送达</option><option value="failed">失败</option><option value="skipped">已跳过</option>
        </Select>
        <label className="f ic g1 rounded-full b b2 bw px-3 py-1.5">
          UTC 开始日期
          <input aria-label="投递 UTC 开始日期" type="date" max={query.toDate || undefined} value={query.fromDate} onChange={(e) => updateQuery({ fromDate: e.target.value })} className="c9" />
        </label>
        <label className="f ic g1 rounded-full b b2 bw px-3 py-1.5">
          UTC 结束日期
          <input aria-label="投递 UTC 结束日期" type="date" min={query.fromDate || undefined} value={query.toDate} onChange={(e) => updateQuery({ toDate: e.target.value })} className="c9" />
        </label>
        {filtersActive && <Button variant="ghost" size="xs" onClick={clearFilter}>清除筛选条件</Button>}
      </div>

      <Card className="px-3.5 pt-3.5 pb-1.5">
        <div className="f fw ic jb g2">
          <h3 className="tm f7 c9">投递日志（最近 100 条 · 仅限有通道管理权限的成员查看）</h3>
          {!loading && !error && visible.length > 0 && <span className="tx c5">{deliveryStatsLine(visible)}</span>}
        </div>

        {error && (
          <div role="alert" className="m3 f fw ic jb g2 r2 b border-red-200 y2 tm text-red-700">
            <span className="f ic g2">
              <ShieldAlert className="h3 w3" />
              {forbidden ? `权限不足：${error}（具备通道管理权限且登录会话有效时可查看组织投递日志）` : error}
            </span>
            <Button variant="outline" size="xs" icon={<RefreshCw className="hy wy" />} onClick={onRefresh}>
              重试
            </Button>
          </div>
        )}

        {loading ? (
          <div className="m3 v2">
            <Skeleton className="h-10 wf r2" />
            <Skeleton className="h-10 wf r2" />
            <Skeleton className="h-10 wf r2" />
          </div>
        ) : error && deliveries.length === 0 ? null : (
          <DeliveryTable
            deliveries={visible}
            bindings={bindings}
            mounts={mounts}
            filtersActive={filtersActive}
            onOpenBinding={onOpenBinding}
            onOpenAuthorization={onOpenAuthorization}
            onRetryDelivery={onRetryDelivery}
          />
        )}
      </Card>
    </section>
  );
}
