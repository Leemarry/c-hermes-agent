"use client";
import React, { useState } from "react";
import { CalendarDays, CheckCircle2, Circle, Play, Repeat, Target } from "lucide-react";
import { Badge, Button, Modal, cn } from "@/components/ui";
import type { AcceptanceCriterion, CollabGoal } from "@/lib/collab-tasks-api";
import { acceptanceProgress, formatMonthDay, goalStatusLabel, goalTypeLabel } from "./collabTasksLogic";

export interface GoalOverviewCardProps {
  goal: CollabGoal;
  taskTotal: number;
  taskDone: number;
  readyAiCount?: number;
  batchBusy?: boolean;
  canEdit?: boolean;
  onToggleCriterion?: (criterionId: string, done: boolean) => Promise<void> | void;
  onToggleAutoRelay?: (enabled: boolean) => Promise<void> | void;
  onBatchRunReady?: () => Promise<void> | void;
}

/**
 * 目标概览卡：展示目标状态、起止时间、目标类型、自动接力开关、整目标一键启动与验收标准清单。
 * 单蓝线性风，只复用共享 Token 与 Badge，不堆多余装饰。
 */
export function GoalOverviewCard({
  goal,
  taskTotal,
  taskDone,
  readyAiCount = 0,
  batchBusy = false,
  canEdit = false,
  onToggleCriterion,
  onToggleAutoRelay,
  onBatchRunReady,
}: GoalOverviewCardProps) {
  const [confirmBatch, setConfirmBatch] = useState(false);
  const criteria: AcceptanceCriterion[] = Array.isArray(goal.acceptance_criteria) ? goal.acceptance_criteria : [];
  const criteriaStats = acceptanceProgress(criteria);
  const startLabel = formatMonthDay(goal.created_at);
  const dueLabel = formatMonthDay(goal.due_at);
  const taskPct = taskTotal > 0 ? Math.round((taskDone / taskTotal) * 100) : 0;
  const autoRelay = Boolean(goal.auto_relay_enabled);

  return (
    <section
      className="ui-card flex flex-col gap-3 px-4 py-3.5 sm:flex-row sm:items-start sm:justify-between"
      aria-label="目标概览"
      data-testid="goal-overview-card"
    >
      <div className="min-w-0 flex-1 space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1 text-[11px] font-semibold tracking-wide text-[var(--brand)]">
            <Target className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
            目标概览
          </span>
          <Badge tone={goal.status === "completed" ? "green" : goal.status === "archived" ? "gray" : "blue"}>
            {goalStatusLabel(goal.status)}
          </Badge>
          <span className="ui-chip text-[11px]">类型：{goalTypeLabel(goal.goal_type)}</span>
          {canEdit && onToggleAutoRelay ? (
            <button
              type="button"
              aria-pressed={autoRelay}
              onClick={() => void onToggleAutoRelay(!autoRelay)}
              className={cn(
                "ui-press inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium transition-colors",
                autoRelay
                  ? "border-[var(--brand)] bg-[var(--brand)]/10 text-[var(--brand)]"
                  : "border-[var(--line)] bg-[var(--surface)] text-[var(--ink-secondary)] hover:bg-[var(--fill-subtle)]",
              )}
              title="开启后，负责人点通过验收时会自动唤醒下游已就绪的 AI 任务"
            >
              <Repeat className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
              {autoRelay ? "自动接力：开" : "自动接力：关"}
            </button>
          ) : autoRelay ? (
            <Badge tone="blue">自动接力</Badge>
          ) : null}
          {(startLabel || dueLabel) && (
            <span className="inline-flex items-center gap-1 text-[11px] tabular-nums text-[var(--ink-tertiary)]">
              <CalendarDays className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
              {startLabel ? `创建 ${startLabel}` : ""}
              {startLabel && dueLabel ? " · " : ""}
              {dueLabel ? `截止 ${dueLabel}` : ""}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <h3 className="text-[15px] font-semibold leading-snug text-[var(--ink-primary)]">{goal.title}</h3>
          {goal.description && (
            <p className="min-w-0 max-w-2xl text-xs leading-5 text-[var(--ink-secondary)]">{goal.description}</p>
          )}
        </div>

        {criteria.length > 0 && (
          <div className="space-y-1.5 pt-0.5">
            <div className="flex flex-wrap items-center gap-2 text-[11px] font-medium text-[var(--ink-secondary)]">
              <span>目标结项清单</span>
              <span className="tabular-nums text-[var(--ink-tertiary)]">
                {criteriaStats.done}/{criteriaStats.total} 已达成
              </span>
              <span className="font-normal text-[var(--ink-tertiary)]">（供负责人最终把关勾选，任务全完成后可一键结项）</span>
            </div>
            <ul className="grid grid-cols-1 gap-1 sm:grid-cols-2">
              {criteria.map((item) => {
                const interactive = Boolean(canEdit && onToggleCriterion);
                const content = (
                  <>
                    {item.done ? (
                      <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--success)]" strokeWidth={1.75} aria-hidden="true" />
                    ) : (
                      <Circle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--ink-quaternary)]" strokeWidth={1.75} aria-hidden="true" />
                    )}
                    <span className={cn("min-w-0 flex-1 break-words text-xs leading-5", item.done ? "text-[var(--ink-tertiary)] line-through" : "text-[var(--ink-primary)]")}>
                      {item.text}
                    </span>
                  </>
                );
                return (
                  <li key={item.id}>
                    {interactive ? (
                      <button
                        type="button"
                        onClick={() => void onToggleCriterion?.(item.id, !item.done)}
                        aria-pressed={item.done}
                        className="ui-press flex w-full items-start gap-1.5 rounded-lg px-1.5 py-1 text-left transition-colors hover:bg-[var(--fill-subtle)]"
                      >
                        {content}
                      </button>
                    ) : (
                      <div className="flex items-start gap-1.5 px-1.5 py-1">{content}</div>
                    )}
                  </li>
                );
              })}
            </ul>
          </div>
        )}
      </div>

      <div className="flex shrink-0 items-center gap-3 border-t border-[var(--line-soft)] pt-2.5 sm:min-w-[148px] sm:flex-col sm:items-end sm:gap-1.5 sm:border-l sm:border-t-0 sm:pl-4 sm:pt-0">
        <span className="text-[11px] text-[var(--ink-tertiary)]">任务完成度</span>
        <span className="text-lg font-semibold tabular-nums leading-none text-[var(--ink-primary)]">{taskPct}%</span>
        <div className="h-1.5 w-28 overflow-hidden rounded-full bg-[var(--fill-subtle)]" aria-hidden="true">
          <div className="h-full rounded-full bg-[var(--brand)] transition-all" style={{ width: `${taskPct}%` }} />
        </div>
        <span className="text-[11px] tabular-nums text-[var(--ink-tertiary)]">
          已完成 {taskDone}/{taskTotal}
        </span>
        {canEdit && onBatchRunReady && readyAiCount > 0 && (
          <Button
            variant="primary"
            size="xs"
            loading={batchBusy}
            icon={<Play className="h-3.5 w-3.5" strokeWidth={1.75} />}
            onClick={() => setConfirmBatch(true)}
          >
            一键启动 AI（{readyAiCount}）
          </Button>
        )}
      </div>

      {confirmBatch && (
        <Modal label="确认批量启动 AI 任务" className="max-w-md p-5" onClose={() => { if (!batchBusy) setConfirmBatch(false); }}>
          <h4 className="text-base font-semibold text-[var(--ink-primary)]">并行启动 {readyAiCount} 条就绪 AI 任务？</h4>
          <p className="mt-2 text-xs leading-5 text-[var(--ink-secondary)]">
            这些任务将进入云电脑并发池执行（超出并发上限会自动排队），生成的成品会存回本空间并停在「待确认」，均需负责人点「通过」才算完成。
          </p>
          <div className="mt-4 flex items-center justify-end gap-2">
            <Button variant="ghost" size="sm" disabled={batchBusy} onClick={() => setConfirmBatch(false)}>取消</Button>
            <Button
              variant="primary"
              size="sm"
              loading={batchBusy}
              onClick={async () => {
                setConfirmBatch(false);
                await onBatchRunReady?.();
              }}
            >
              确认启动
            </Button>
          </div>
        </Modal>
      )}
    </section>
  );
}
