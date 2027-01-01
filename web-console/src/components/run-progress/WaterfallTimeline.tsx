"use client";
import React from "react";
import { CheckCircle2, Clock, Loader2, XCircle } from "lucide-react";
import { cn } from "@/components/ui";
import type { StepStatus, WaterfallLayout } from "./runProgressLogic";
import { formatDuration } from "./runProgressLogic";
import { EvidenceTag } from "./EvidenceTag";

const BAR_CLS: Record<StepStatus, string> = {
  done: "bg-[#0071e3]",
  running: "bg-[#0071e3]/70 ui-pulse",
  waiting: "bg-amber-500",
  failed: "bg-red-500",
};

function StepIcon({ status }: { status: StepStatus }) {
  if (status === "done") return <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-600" aria-hidden="true" />;
  if (status === "running") return <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-[#0071e3]" aria-hidden="true" />;
  if (status === "waiting") return <Clock className="h-3.5 w-3.5 shrink-0 text-amber-600" aria-hidden="true" />;
  return <XCircle className="h-3.5 w-3.5 shrink-0 text-red-600" aria-hidden="true" />;
}

/**
 * 横向时间瀑布条：每行一个步骤，条的位置 = 起始偏移，条长 = duration_ms 占比；
 * 慢步骤一眼可见（最慢步骤带「最慢」标记），进行中 / 等待中 / 失败用不同颜色区分。
 */
export function WaterfallTimeline({ layout, showTicks = true }: { layout: WaterfallLayout; showTicks?: boolean }) {
  if (layout.bars.length === 0) return null;
  return (
    <div className="space-y-1.5" role="group" aria-label="执行耗时瀑布条">
      {layout.bars.map((bar) => (
        <div key={bar.stepId} className="grid grid-cols-[minmax(76px,27%)_1fr_64px] items-center gap-2">
          <span className="flex min-w-0 items-center gap-1.5" title={bar.label}>
            <StepIcon status={bar.status} />
            <span className="truncate text-xs text-[var(--ink-secondary)]">{bar.label}</span>
          </span>
          <div
            className="relative h-2.5 overflow-hidden rounded-full bg-black/[0.05]"
            role="img"
            aria-label={`${bar.label}：耗时 ${formatDuration(bar.durationMs)}，从 ${formatDuration(bar.offsetMs)} 开始${bar.slowest ? "，最慢步骤" : ""}`}
          >
            <span
              data-step-bar={bar.stepId}
              className={cn("absolute top-0 h-full rounded-full", BAR_CLS[bar.status] ?? BAR_CLS.done)}
              style={{ left: `${(bar.offsetRatio * 100).toFixed(2)}%`, width: `${Math.max(bar.widthRatio * 100, 1.5).toFixed(2)}%` }}
            />
          </div>
          <span className="flex items-center justify-end gap-1 whitespace-nowrap text-[11px] tabular-nums text-[var(--ink-tertiary)]">
            {bar.slowest && <span className="rounded-full bg-amber-500/14 px-1.5 text-[10px] font-semibold text-amber-800">最慢</span>}
            {formatDuration(bar.durationMs)}
          </span>
          {bar.evidenceTier && (
            <span className="col-span-3 -mt-1 flex justify-end">
              <EvidenceTag tier={bar.evidenceTier} />
            </span>
          )}
        </div>
      ))}
      {showTicks && layout.totalMs > 0 && (
        <div className="grid grid-cols-[minmax(76px,27%)_1fr_64px] gap-2 pt-0.5" aria-hidden="true">
          <span />
          <span className="flex justify-between text-[10px] tabular-nums leading-none text-[var(--ink-tertiary)]">
            {layout.ticks.map((tick) => (
              <span key={tick.ratio}>{tick.label}</span>
            ))}
          </span>
          <span />
        </div>
      )}
    </div>
  );
}
