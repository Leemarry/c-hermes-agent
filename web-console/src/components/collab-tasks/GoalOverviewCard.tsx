"use client";
import React from "react";
import { CalendarDays, CheckCircle2, Circle, Target } from "lucide-react";
import { Badge, cn } from "@/components/ui";
import type { AcceptanceCriterion, CollabGoal } from "@/lib/collab-tasks-api";
import { acceptanceProgress, formatMonthDay, goalStatusLabel, goalTypeLabel } from "./collabTasksLogic";

export interface GoalOverviewCardProps {
  goal: CollabGoal;
  taskTotal: number;
  taskDone: number;
  canEdit?: boolean;
  onToggleCriterion?: (criterionId: string, done: boolean) => Promise<void> | void;
}

/**
 * 目标概览卡：展示目标状态、起止时间、目标类型、任务完成度与结构化验收标准清单。
 * 单蓝线性风，只复用共享 Token 与 Badge，不堆多余装饰。
 */
export function GoalOverviewCard({
  goal,
  taskTotal,
  taskDone,
  canEdit = false,
  onToggleCriterion,
}: GoalOverviewCardProps) {
  const criteria: AcceptanceCriterion[] = Array.isArray(goal.acceptance_criteria) ? goal.acceptance_criteria : [];
  const criteriaStats = acceptanceProgress(criteria);
  const startLabel = formatMonthDay(goal.created_at);
  const dueLabel = formatMonthDay(goal.due_at);
  const taskPct = taskTotal > 0 ? Math.round((taskDone / taskTotal) * 100) : 0;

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
            <div className="flex items-center gap-2 text-[11px] font-medium text-[var(--ink-secondary)]">
              <span>验收标准</span>
              <span className="tabular-nums text-[var(--ink-tertiary)]">
                {criteriaStats.done}/{criteriaStats.total} 已达成
              </span>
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
      </div>
    </section>
  );
}
