"use client";

import React from "react";
import type { BizPageProps } from "./types";
import { bizApi, type Dashboard } from "./api";
import { btnGhost, Card, ErrorBanner } from "./ui";

function fmtRate(value: number | null): string {
  return value === null ? "—" : `${value}%`;
}

export default function DashboardPage({ token }: BizPageProps) {
  const [data, setData] = React.useState<Dashboard | null>(null);
  const [error, setError] = React.useState("");
  const [loading, setLoading] = React.useState(true);

  const load = React.useCallback(async () => {
    setLoading(true);
    try {
      setData(await bizApi.getDashboard(token));
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载经营看板失败");
    } finally {
      setLoading(false);
    }
  }, [token]);

  React.useEffect(() => {
    void load();
  }, [load]);

  if (loading && !data) return <div className="text-sm text-slate-500">正在加载经营看板…</div>;

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-2">
        <h1 className="text-lg font-semibold text-slate-900">经营看板</h1>
        <button type="button" className={btnGhost} onClick={() => void load()}>
          刷新
        </button>
      </div>
      <ErrorBanner message={error} />
      {!data ? (
        <div className="text-sm text-slate-500">暂无可展示数据</div>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Card>
              <div className="text-xs text-slate-500">可见门店</div>
              <div className="mt-1 text-2xl font-semibold text-slate-900">{data.store_count}</div>
            </Card>
            <Card>
              <div className="text-xs text-slate-500">设备总数 / 故障率</div>
              <div className="mt-1 text-2xl font-semibold text-slate-900">
                {data.device_total} <span className="text-sm font-medium text-rose-600">{data.fault_rate}%</span>
              </div>
              <div className="mt-1 text-xs text-slate-500">故障/维修中 {data.fault_device_count} 台</div>
            </Card>
            <Card>
              <div className="text-xs text-slate-500">未关闭工单</div>
              <div className="mt-1 text-2xl font-semibold text-slate-900">{data.open_ticket_count}</div>
            </Card>
            <Card>
              <div className="text-xs text-slate-500">平均修复时长</div>
              <div className="mt-1 text-2xl font-semibold text-slate-900">
                {data.avg_repair_hours === null ? "—" : `${data.avg_repair_hours}h`}
              </div>
            </Card>
          </div>

          <div className="grid gap-3 md:grid-cols-2">
            <Card>
              <div className="text-sm font-semibold text-slate-900">近 7 / 30 天巡检合格率</div>
              <div className="mt-3 grid grid-cols-2 gap-3 text-center">
                <div className="rounded-lg bg-slate-50 p-3">
                  <div className="text-xs text-slate-500">近 7 天</div>
                  <div className="mt-1 text-xl font-semibold text-slate-900">{fmtRate(data.inspection_pass_rate_7d)}</div>
                  <div className="text-[11px] text-slate-500">{data.inspection_total_7d} 次巡检</div>
                </div>
                <div className="rounded-lg bg-slate-50 p-3">
                  <div className="text-xs text-slate-500">近 30 天</div>
                  <div className="mt-1 text-xl font-semibold text-slate-900">{fmtRate(data.inspection_pass_rate_30d)}</div>
                  <div className="text-[11px] text-slate-500">{data.inspection_total_30d} 次巡检</div>
                </div>
              </div>
            </Card>

            <Card>
              <div className="text-sm font-semibold text-slate-900">高频故障机型 TOP5</div>
              {data.top_fault_models.length === 0 ? (
                <div className="mt-2 text-xs text-slate-500">暂无报修记录</div>
              ) : (
                <ol className="mt-2 space-y-1.5 text-sm text-slate-700">
                  {data.top_fault_models.map((item, index) => (
                    <li key={item.model} className="flex items-center justify-between gap-2">
                      <span className="min-w-0 truncate">
                        {index + 1}. {item.model}
                      </span>
                      <span className="shrink-0 text-xs text-slate-500">{item.ticket_count} 单</span>
                    </li>
                  ))}
                </ol>
              )}
            </Card>
          </div>

          <Card>
            <div className="text-sm font-semibold text-slate-900">今日漏检提醒（开店 / 闭店）</div>
            {data.missed_today.length === 0 ? (
              <div className="mt-2 text-xs text-emerald-700">今日各门店均已打卡</div>
            ) : (
              <ul className="mt-2 space-y-2">
                {data.missed_today.map((item) => (
                  <li key={item.store_id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-amber-50 px-2 py-1.5 text-xs text-amber-800">
                    <span>{item.store_name}</span>
                    <span>待完成：{item.missing_kinds.map((kind) => (kind === "open" ? "开店检查" : "闭店检查")).join("、")}</span>
                  </li>
                ))}
              </ul>
            )}
          </Card>
          <div className="text-right text-[11px] text-slate-400">更新时间：{data.generated_at.slice(0, 19).replace("T", " ")}</div>
        </>
      )}
    </div>
  );
}
