"use client";
import React, { useEffect, useState } from "react";
import { CheckCircle2, ChevronDown, ChevronRight, Circle, Clock, Cloud, FileText, ListChecks, Loader2, Wrench, X, XCircle } from "lucide-react";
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
  /** 紧凑折叠条模式：工作台顶部默认收成 1 行，点击展开极简步骤列表，避免把看板挤出屏幕。 */
  compact?: boolean;
  onDismiss?: () => void;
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
  compact = false,
  onDismiss,
  onOpenReport,
  onActionGateDecide,
  actionGateBusy = false,
}: RunProgressCardProps) {
  const state: RunProgressState = stateProp ?? reduceRunEvents(events ?? []);
  const [liveNow, setLiveNow] = useState<number | null>(null);
  const [expanded, setExpanded] = useState(false);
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

  if (compact) {
    const runningStep = state.steps.find((s) => s.status === "running" || s.status === "waiting");
    const headline =
      state.status === "running"
        ? (runningStep ? `AI 执行中 · ${runningStep.label}` : "AI 执行中")
        : state.status === "waiting"
          ? "AI 等待你的确认"
          : state.status === "failed"
            ? "AI 执行失败"
            : state.status === "idle"
              ? "AI 准备中"
              : "AI 已完成";
    const statusIcon =
      state.status === "running" ? (
        <Loader2 className="h-4 w-4 shrink-0 animate-spin text-[var(--brand)]" aria-hidden="true" />
      ) : state.status === "waiting" ? (
        <Clock className="h-4 w-4 shrink-0 text-amber-600" aria-hidden="true" />
      ) : state.status === "failed" ? (
        <XCircle className="h-4 w-4 shrink-0 text-red-600" aria-hidden="true" />
      ) : (
        <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" aria-hidden="true" />
      );

    return (
      <section
        className="ui-card px-3.5 py-2.5"
        aria-label={title}
        data-compact="true"
        data-run-id={state.runId || undefined}
        data-run-status={state.status}
      >
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            aria-expanded={expanded}
            onClick={() => setExpanded((v) => !v)}
            className="flex min-w-0 flex-1 items-center gap-2 text-left text-xs transition-colors hover:opacity-80"
          >
            {statusIcon}
            <span className="truncate font-medium text-[var(--ink-primary)]">{headline}</span>
            <span className="shrink-0 tabular-nums text-[var(--ink-secondary)]">
              {summary.done}/{summary.total} 步 · {formatDuration(layout.totalMs)}
            </span>
            {state.usage && state.usage.totalTokens > 0 && (
              <span className="hidden shrink-0 tabular-nums text-[11px] text-[var(--ink-tertiary)] sm:inline">
                · {state.usage.totalTokens} tokens
              </span>
            )}
            <span className="inline-flex shrink-0 items-center gap-0.5 text-[11px] text-[var(--ink-tertiary)]">
              {expanded ? <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" /> : <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />}
              {expanded ? "收起" : "步骤"}
            </span>
          </button>
          {state.report?.assetId && onOpenReport && (
            <Button variant="soft" size="xs" onClick={() => onOpenReport(state.report?.assetId as string)}>
              查看成品
            </Button>
          )}
          {onDismiss && !active && (
            <button
              type="button"
              className="ui-icon-btn h-6 w-6 shrink-0"
              aria-label="隐藏 AI 执行进度"
              title="隐藏进度"
              onClick={onDismiss}
            >
              <X className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
            </button>
          )}
        </div>

        {state.pendingActionGate && (
          <div className="mt-2.5">
            <ActionGateCard gate={state.pendingActionGate} busy={actionGateBusy} onDecide={onActionGateDecide} />
          </div>
        )}

        {state.pendingApproval && state.status === "waiting" && (
          <div role="status" className="mt-2 flex items-start gap-2 rounded-xl border border-amber-500/20 bg-amber-500/[0.07] px-3 py-2 text-xs text-amber-900">
            <Clock className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span className="min-w-0 break-words">等待确认：{state.pendingApproval.summary}</span>
          </div>
        )}

        {state.status === "failed" && state.errorMessage && (
          <div role="alert" className="mt-2 rounded-xl border border-red-500/20 bg-red-500/[0.06] px-3 py-1.5 text-xs text-red-700">
            执行失败：{state.errorMessage}
          </div>
        )}

        {expanded && (
          <div className="mt-2.5 space-y-2 border-t border-[var(--line-soft)] pt-2.5">
            {layout.bars.length > 0 && (
              <ul className="space-y-1">
                {layout.bars.map((bar) => (
                  <li key={bar.stepId} className="flex items-center justify-between gap-2 rounded-lg px-2 py-1 text-xs hover:bg-[var(--fill-subtle)]/60">
                    <span className="flex min-w-0 items-center gap-2">
                      {bar.status === "done" ? (
                        <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-600" aria-hidden="true" />
                      ) : bar.status === "failed" ? (
                        <XCircle className="h-3.5 w-3.5 shrink-0 text-red-600" aria-hidden="true" />
                      ) : bar.status === "running" ? (
                        <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-[var(--brand)]" aria-hidden="true" />
                      ) : (
                        <Circle className="h-3.5 w-3.5 shrink-0 text-[var(--ink-quaternary)]" aria-hidden="true" />
                      )}
                      <span className="truncate text-[var(--ink-primary)]">{bar.label}</span>
                    </span>
                    <span className="shrink-0 tabular-nums text-[11px] text-[var(--ink-tertiary)]">{formatDuration(bar.durationMs)}</span>
                  </li>
                ))}
              </ul>
            )}

            <details className="rounded-xl border border-[var(--line-soft)] bg-[var(--fill-subtle)]/40 px-3 py-1.5 text-xs">
              <summary className="cursor-pointer select-none text-[11px] text-[var(--ink-secondary)]">
                技术细节（工具 {state.toolsReady?.toolCount ?? 0} · 自检 {deliveryPassed}/{state.deliveryChecks.length} · 日志 {state.logs.length}）
              </summary>
              <div className="mt-2 space-y-2">
                {state.toolsReady && state.toolsReady.tools.length > 0 && (
                  <ul className="flex flex-wrap gap-1">
                    {state.toolsReady.tools.map((tool) => (
                      <li key={tool.name} className="ui-chip text-[11px]">{tool.label}</li>
                    ))}
                  </ul>
                )}
                {state.deliveryChecks.length > 0 && (
                  <ul className="space-y-1">
                    {state.deliveryChecks.map((check) => (
                      <li key={check.id} className="flex items-center gap-1.5 text-[11px] text-[var(--ink-secondary)]">
                        {check.passed ? <CheckCircle2 className="h-3 w-3 text-emerald-600" /> : <XCircle className="h-3 w-3 text-red-600" />}
                        <span>{check.label}</span>
                        {check.detail && <span className="text-[var(--ink-tertiary)]">· {check.detail}</span>}
                      </li>
                    ))}
                  </ul>
                )}
                {state.logs.length > 0 && (
                  <ol className="space-y-1">
                    {state.logs.map((log) => (
                      <li key={log.id} className="flex gap-2 text-[11px] text-[var(--ink-secondary)]">
                        <span className="w-11 shrink-0 tabular-nums text-[var(--ink-tertiary)]">{offsetLabel(log.tsMs, state.startedAtMs)}</span>
                        <span className="min-w-0 break-words">{log.title}{log.detail ? `：${log.detail}` : ""}</span>
                      </li>
                    ))}
                  </ol>
                )}
              </div>
            </details>
          </div>
        )}
      </section>
    );
  }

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
