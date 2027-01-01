"use client";
import React, { useEffect, useState } from "react";
import { CheckCircle2, Circle, Clock, Cloud, FileText, ListChecks, Wrench, XCircle } from "lucide-react";
import { AiMark, Badge, Button } from "@/components/ui";
import { ActionGateCard } from "./ActionGateCard";
import { EvidenceTag } from "./EvidenceTag";
import { WaterfallTimeline } from "./WaterfallTimeline";
import {
  buildWaterfall,
  formatDuration,
  reduceRunEvents,
  runStatusMeta,
  shortId,
  summarizeRun,
  type RunEvent,
  type RunProgressState,
} from "./runProgressLogic";

export interface RunProgressCardProps {
  /** 原始 SSE 事件（与 state 二选一；同时给出时优先 state）。 */
  events?: readonly RunEvent[];
  state?: RunProgressState;
  /** 固定「当前时间」：测试 / 截图用；不传时进行中的步骤随挂载后计时增长。 */
  nowMs?: number | null;
  title?: string;
  /** 托管标识：本轮默认云电脑（来自 Harness 托管运行）。 */
  runtimeLabel?: string;
  defaultLogsOpen?: boolean;
  onOpenReport?: (assetId: string) => void;
  onActionGateDecide?: (gateId: string, action: "approve" | "reject") => Promise<void> | void;
  actionGateBusy?: boolean;
}

function hostingTierLabel(tier: string, runtimeLabel: string): string {
  if (tier === "cloud_readonly") return `${runtimeLabel} · 只读`;
  if (tier === "cloud_auto") return `${runtimeLabel} · 自动执行`;
  return `${runtimeLabel} · 需确认`;
}

function offsetLabel(tsMs: number, startedAtMs: number | null): string {
  if (startedAtMs === null) return "";
  return `+${formatDuration(Math.max(0, tsMs - startedAtMs))}`;
}

/**
 * AI 执行进度卡：托管标识 + 运行状态 + 横向时间瀑布条 + 分步状态 +
 * delivery_check 交付自检 + 折叠执行过程日志 + 四分级证据标签。
 */
export function RunProgressCard({
  events,
  state: stateProp,
  nowMs,
  title = "AI 执行进度",
  runtimeLabel = "云电脑",
  defaultLogsOpen = false,
  onOpenReport,
  onActionGateDecide,
  actionGateBusy = false,
}: RunProgressCardProps) {
  const state: RunProgressState = stateProp ?? reduceRunEvents(events ?? []);
  const [liveNow, setLiveNow] = useState<number | null>(null);
  const active = state.status === "running" || state.status === "waiting";
  useEffect(() => {
    if (nowMs !== undefined && nowMs !== null) return;
    if (!active) {
      // 运行结束后清掉走动时钟，避免残留的旧 nowMs 继续拉长未收口步骤。
      setLiveNow(null);
      return;
    }
    setLiveNow(Date.now());
    const timer = window.setInterval(() => setLiveNow(Date.now()), 500);
    return () => window.clearInterval(timer);
  }, [active, nowMs]);

  const effectiveNow = nowMs ?? liveNow;
  const layout = buildWaterfall(state.steps, { runStartedAtMs: state.startedAtMs, nowMs: effectiveNow });
  const statusMeta = runStatusMeta(state.status);
  const summary = summarizeRun(state);
  const deliveryPassed = state.deliveryChecks.filter((item) => item.passed === true).length;

  return (
    <section className="ui-card p-4" aria-label={title} data-run-id={state.runId || undefined} data-run-status={state.status}>
      <div className="flex flex-wrap items-center gap-2">
        <AiMark className="h-4 w-4 shrink-0 text-[var(--brand)]" />
        <h3 className="ui-title text-[15px]">{title}</h3>
        <Badge tone={statusMeta.tone}>{statusMeta.label}</Badge>
        <span className="ui-chip tabular-nums" title="当前线程执行轮次">第 {state.attemptNumber} 次</span>
        <span className="min-w-0 flex-1" />
        <span className="ui-chip" title={`由 ${runtimeLabel} 执行`}>
          <Cloud className="h-3 w-3" strokeWidth={1.75} aria-hidden="true" />
          托管 · {hostingTierLabel(state.hostingTier, runtimeLabel)}
        </span>
        {state.runId && (
          <span className="text-[11px] tabular-nums text-[var(--ink-tertiary)]" title={`运行编号：${state.runId}`}>
            编号 {shortId(state.runId)}
          </span>
        )}
      </div>

      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-[var(--ink-secondary)]">
        <span>
          已完成 <span className="font-semibold tabular-nums text-[var(--ink-primary)]">{summary.done}/{summary.total}</span> 步
        </span>
        {summary.failed > 0 && <span className="text-red-700">失败 {summary.failed} 步</span>}
        {summary.waiting > 0 && <span className="text-amber-700">等待 {summary.waiting} 步</span>}
        <span>
          累计耗时 <span className="tabular-nums">{formatDuration(layout.totalMs)}</span>
        </span>
        {state.queuedCount !== null && state.queuedCount > 0 && <span>待发送 {state.queuedCount} 条</span>}
        {state.steeringCount > 0 && <span className="text-[var(--brand)]">已插话 {state.steeringCount} 条</span>}
        {state.usage && state.usage.totalTokens > 0 && (
          <span className="tabular-nums text-[var(--ink-tertiary)]">
            已用 {state.usage.totalTokens} tokens
            {state.usage.costCents !== null ? ` · ¥${(state.usage.costCents / 100).toFixed(2)}` : ""}
          </span>
        )}
      </div>

      {state.toolsReady && (
        <details className="mt-2.5 rounded-xl border border-[var(--line-soft)] bg-[var(--fill-subtle)]/50 px-3 py-1.5 text-xs">
          <summary className="flex cursor-pointer select-none items-center gap-1.5 text-[var(--ink-secondary)]">
            <Wrench className="h-3.5 w-3.5 text-[var(--brand)]" strokeWidth={1.75} aria-hidden="true" />
            <span>工具准备 · 本轮有 <strong className="tabular-nums text-[var(--ink-primary)]">{state.toolsReady.toolCount}</strong> 项可调</span>
          </summary>
          {state.toolsReady.tools.length > 0 && (
            <ul className="mt-1.5 flex flex-wrap gap-1.5 pb-1">
              {state.toolsReady.tools.map((tool) => (
                <li key={tool.name} className="ui-chip text-[11px]" title={tool.reason || tool.name}>
                  {tool.label}
                </li>
              ))}
            </ul>
          )}
        </details>
      )}

      {state.pendingActionGate && (
        <div className="mt-3">
          <ActionGateCard
            gate={state.pendingActionGate}
            busy={actionGateBusy}
            onDecide={onActionGateDecide}
          />
        </div>
      )}

      {layout.bars.length > 0 && (
        <div className="mt-3">
          <WaterfallTimeline layout={layout} />
        </div>
      )}

      {state.pendingApproval && state.status === "waiting" && (
        <div role="status" className="mt-3 flex items-start gap-2 rounded-2xl border border-amber-500/20 bg-amber-500/[0.07] px-3 py-2.5 text-xs text-amber-900">
          <Clock className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <div className="min-w-0">
            <p className="break-words font-semibold">等待你确认：{state.pendingApproval.summary}</p>
            <p className="mt-0.5 text-amber-800/80">请在聊天里的提案确认卡上选择「同意」或「我说怎么改」；确认前原计划不会变动。</p>
          </div>
        </div>
      )}

      {state.status === "failed" && state.errorMessage && (
        <div role="alert" className="mt-3 rounded-2xl border border-red-500/20 bg-red-500/[0.06] px-3 py-2 text-xs text-red-700">
          执行失败：{state.errorMessage}
        </div>
      )}

      {state.deliveryChecks.length > 0 && (
        <div className="mt-3">
          <div className="mb-1.5 flex items-center gap-1.5">
            <ListChecks className="h-3.5 w-3.5 text-[var(--ink-tertiary)]" aria-hidden="true" />
            <h4 className="text-xs font-semibold text-[var(--ink-secondary)]">交付自检</h4>
            <span className="text-[11px] tabular-nums text-[var(--ink-tertiary)]">
              通过 {deliveryPassed}/{state.deliveryChecks.length}
            </span>
          </div>
          <ul className="space-y-1">
            {state.deliveryChecks.map((check) => (
              <li key={check.id} className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs">
                {check.passed === true ? (
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-600" aria-hidden="true" />
                ) : check.passed === false ? (
                  <XCircle className="h-3.5 w-3.5 shrink-0 text-red-600" aria-hidden="true" />
                ) : (
                  <Circle className="h-3.5 w-3.5 shrink-0 text-[var(--ink-quaternary)]" aria-hidden="true" />
                )}
                <span className="text-[var(--ink-primary)]">{check.label}</span>
                {check.detail && <span className="text-[var(--ink-tertiary)]">{check.detail}</span>}
                {check.evidenceTier && <EvidenceTag tier={check.evidenceTier} />}
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="mt-3">
        <details open={defaultLogsOpen} className="rounded-2xl border border-[var(--line-soft)] bg-[#fafafa] px-3 py-2">
          <summary className="cursor-pointer select-none text-xs font-semibold text-[var(--ink-secondary)]">
            执行过程日志（{state.logs.length}）
          </summary>
          {state.logs.length === 0 ? (
            <p className="mt-2 text-xs text-[var(--ink-tertiary)]">尚无工具调用或等待确认记录。</p>
          ) : (
            <ol className="mt-2 space-y-1.5">
              {state.logs.map((log) => (
                <li key={log.id} className="grid grid-cols-[44px_1fr] gap-2 text-xs">
                  <span className="tabular-nums text-[var(--ink-tertiary)]">{offsetLabel(log.tsMs, state.startedAtMs)}</span>
                  <span className="min-w-0">
                    <span className="font-medium text-[var(--ink-primary)]">{log.title}</span>
                    {log.stepLabel && <span className="ml-1 text-[var(--ink-tertiary)]">· {log.stepLabel}</span>}
                    {log.evidenceTier && <EvidenceTag tier={log.evidenceTier} className="ml-1.5" />}
                    {log.detail && <span className="block break-words text-[var(--ink-secondary)]">{log.detail}</span>}
                  </span>
                </li>
              ))}
            </ol>
          )}
        </details>
      </div>

      {state.report && (
        <div className="mt-3 flex flex-wrap items-center gap-2 rounded-2xl border border-[var(--line-soft)] px-3 py-2 text-xs">
          <FileText className="h-3.5 w-3.5 shrink-0 text-[var(--brand)]" aria-hidden="true" />
          <span className="min-w-0 flex-1 truncate text-[var(--ink-primary)]">报告已生成：{state.report.title}</span>
          {state.report.assetId && onOpenReport && (
            <Button variant="soft" size="xs" onClick={() => onOpenReport(state.report?.assetId as string)}>
              查看报告
            </Button>
          )}
        </div>
      )}
    </section>
  );
}
