"use client";
import React from "react";
import { Activity, Inbox, RefreshCw, ShieldAlert } from "lucide-react";
import { Badge, Button, Card, EmptyState, Select, Skeleton, cn } from "@/components/ui";
import type {
  ChannelBinding,
  ChannelDeliveryLog,
  ChannelRuntimeStatus,
  StewardMount,
} from "@/lib/types";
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
  onRefresh: () => void;
}

function DeliveryTable({
  deliveries,
  bindings,
  mounts,
  filtered,
  onClearFilter,
}: {
  deliveries: ChannelDeliveryLog[];
  bindings: ChannelBinding[];
  mounts?: StewardMount[];
  filtered: boolean;
  onClearFilter: () => void;
}) {
  if (deliveries.length === 0) {
    if (filtered) {
      return (
        <EmptyState icon={Inbox}>
          <p className="tm">当前筛选的通道绑定暂无投递记录。</p>
          <Button variant="outline" size="xs" onClick={onClearFilter}>
            查看全部绑定
          </Button>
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
      <div className="m2 tx c5">{deliveryStatsLine(deliveries)}</div>
      <div className="mt-1 overflow-auto r2 b b2">
        <table className="wf text-left tx">
          <caption className="sr-only">通道投递日志</caption>
          <thead className="bg-slate-50 c6">
            <tr>
              <th className="px-3 y2 fm">时间</th>
              <th className="px-3 y2 fm">群绑定 / 平台</th>
              <th className="px-3 y2 fm">类型</th>
              <th className="px-3 y2 fm">状态</th>
              <th className="px-3 y2 fm">摘要 / 错误</th>
              <th className="px-3 y2 fm">执行挂载</th>
            </tr>
          </thead>
          <tbody className="dv ds1">
            {deliveries.map((log) => {
              const summary = truncateSummary(log.summary);
              const errorText = truncateSummary(log.error);
              const delivered = log.delivered_at ? `送达于 ${formatDeliveryTime(log.delivered_at)}` : "";
              return (
                <tr key={log.id}>
                  <td className="px-3 y2 whitespace-nowrap tabular-nums">
                    {formatDeliveryTime(log.created_at)}
                  </td>
                  <td className="px-3 y2">
                    <div className="fm c9">{deliveryBindingName(bindings, log.binding_id)}</div>
                    <div className="t1 c5">
                      {platformLabel(log.platform)} ·{" "}
                      <code className="t0">{truncateSummary(log.external_chat_id, 28)}</code>
                    </div>
                  </td>
                  <td className="px-3 y2 whitespace-nowrap">{deliveryKindLabel(log.kind)}</td>
                  <td className="px-3 y2">
                    <Badge tone={deliveryStatusTone(log.status)}>{deliveryStatusLabel(log.status)}</Badge>
                    {delivered && <div className="m1 t0 c5 whitespace-nowrap">{delivered}</div>}
                  </td>
                  <td className="px-3 y2 max-w-xs">
                    <div className="tr">{summary || "—"}</div>
                    {errorText && (
                      <div className="mt-1 t1 break-words text-red-600">{errorText}</div>
                    )}
                  </td>
                  <td className="px-3 y2 whitespace-nowrap">
                    {mounts ? mountDisplayName(mounts, log.mount_id) : "—"}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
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
  onFilterChange,
  onRefresh,
}: ChannelRuntimePanelProps) {
  const visible = filterDeliveries(deliveries, filterBindingId);
  const filterMissing =
    Boolean(filterBindingId) && !bindings.some((binding) => binding.id === filterBindingId);
  const clearFilter = () => onFilterChange(null);
  return (
    <>
      <Card className="p-5" aria-busy={loading || undefined}>
        <div className="f fw is jb gap-3">
          <div>
            <h3 className="f ic g2 f7 c9">
              <Activity className="hx wx cb" /> 通道运行与投递日志
            </h3>
            <p className="tx c5">
              总开关 <code className="fm">{RUNTIME_SWITCH_ENV}</code> 默认关闭；关闭时自研运行时不启动、零外部连接与推送。投递记录由唯一主播报与幂等 claim 产生，仅展示纯文本摘要，不包含任何密钥或原始消息正文。
            </p>
          </div>
          <Button
            variant="outline"
            size="md"
            icon={<RefreshCw className={cn("h3 w3", loading && "animate-spin")} />}
            onClick={onRefresh}
            disabled={loading}
          >
            刷新日志
          </Button>
        </div>
        {loading && !status ? (
          <div className="m3 grid grid-cols-1 gap-3 md:grid-cols-3">
            <Skeleton className="hx wf r2" />
            <Skeleton className="hx wf r2" />
            <Skeleton className="hx wf r2" />
          </div>
        ) : status ? (
          <div className="m3 grid grid-cols-1 gap-3 md:grid-cols-3">
            <div className="r2 b b2 p-3">
              <div className="t1 c5">运行时总开关</div>
              <div className="m1 f fw ic g2">
                <Badge tone={runtimeEnabledTone(status)}>{runtimeEnabledLabel(status)}</Badge>
                <span className="t1 c5">
                  {status.enabled ? "独立运行时进程可启动" : "不启动运行时、不连接任何通道"}
                </span>
              </div>
            </div>
            <div className="r2 b b2 p-3">
              <div className="t1 c5">已接入通道平台</div>
              <div className="m1 f fw ic gap-1">
                {runtimePlatformLabels(status).length === 0 ? (
                  <Badge tone="gray">未配置平台</Badge>
                ) : (
                  runtimePlatformLabels(status).map((label) => (
                    <Badge key={label} tone="sky">
                      {label}
                    </Badge>
                  ))
                )}
              </div>
            </div>
            <div className="r2 b b2 p-3">
              <div className="t1 c5">自研运行时启用绑定</div>
              <div className="m1 f ic g2">
                <span className="f7 tabular-nums c9">{status.active_bindings}</span>
                <span className="t1 c5">个 owner_mode=self_runtime 的启用绑定</span>
              </div>
            </div>
          </div>
        ) : error ? (
          <p className="m3 tm text-red-600">运行状态暂不可用，请点击下方「重试」重新加载。</p>
        ) : null}
      </Card>

      <Card className="p-5" aria-busy={loading || undefined}>
        <div className="f fw ic jb g2">
          <div>
            <h3 className="f6 c9">投递日志（最近 100 条）</h3>
            <p className="tx c5">
              唯一主播报防重复由后端 (binding_id, dedupe_key) 约束保证；状态由运行时 claim / report 回报，筛选会按所选通道绑定向服务端重新查询。
            </p>
          </div>
          <Select
            aria-label="按通道绑定筛选投递日志"
            className="w-56"
            value={filterBindingId ?? ""}
            onChange={(e) => onFilterChange(e.target.value || null)}
            disabled={loading && bindings.length === 0}
          >
            <option value="">全部绑定</option>
            {filterMissing && filterBindingId && (
              <option value={filterBindingId}>未知/已移除绑定</option>
            )}
            {bindings.map((binding) => (
              <option key={binding.id} value={binding.id}>
                {binding.display_name}
              </option>
            ))}
          </Select>
        </div>

        {error && (
          <div
            role="alert"
            className="m3 f fw ic jb g2 r2 b border-red-200 y2 tm text-red-700"
          >
            <span className="f ic g2">
              <ShieldAlert className="h3 w3" />
              {forbidden
                ? `权限不足：${error}（仅总监管 super_admin 且登录会话有效时可查看组织投递日志）`
                : error}
            </span>
            <Button
              variant="outline"
              size="xs"
              icon={<RefreshCw className="hy wy" />}
              onClick={onRefresh}
            >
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
            filtered={Boolean(filterBindingId)}
            onClearFilter={clearFilter}
          />
        )}
      </Card>
    </>
  );
}
