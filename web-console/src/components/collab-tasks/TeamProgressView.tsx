"use client";
import React, { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Clock, Lock, RefreshCw, Users, Wrench } from "lucide-react";
import { AiMark, Badge, Button, EmptyState, Skeleton, cn } from "@/components/ui";
import type { CollabTasksClient, TeamProgressResponse, TeamProgressTask } from "@/lib/collab-tasks-api";
import { listHarnessRuns, type HarnessRunSummary } from "@/lib/space-chat-api";
import { formatMonthDay, taskStatusBadgeTone, taskStatusLabel } from "./collabTasksLogic";

export interface TeamProgressViewProps {
  drawerId: string;
  token: string;
  client: CollabTasksClient;
  harnessBase?: string;
  onOpenTask: (taskId: string) => void;
  refreshNonce?: number;
}

function hostingLabel(tier?: string | null): string {
  if (tier === "cloud_readonly") return "云电脑 · 只读";
  if (tier === "cloud_auto") return "云电脑 · 自动";
  return "云电脑 · 需确认";
}

function runBadgeMeta(status: string): { label: string; tone: "blue" | "amber" | "green" | "red" | "gray" } {
  if (status === "queued") return { label: "排队中", tone: "gray" };
  if (status === "running") return { label: "AI 执行中", tone: "blue" };
  if (status === "awaiting_approval") return { label: "待人工确认", tone: "amber" };
  if (status === "completed") return { label: "已完成", tone: "green" };
  if (status === "cancelled") return { label: "已停止", tone: "gray" };
  if (status === "failed") return { label: "运行失败", tone: "red" };
  return { label: status, tone: "gray" };
}

function TaskChipRow({ task, onOpenTask }: { task: TeamProgressTask; onOpenTask: (taskId: string) => void }) {
  return (
    <li className="rounded-xl border border-[var(--line-soft)] bg-[var(--fill-subtle)]/50 px-2.5 py-2">
      <div className="flex flex-wrap items-center gap-1.5">
        {task.step_code && (
          <span className="inline-flex h-5 items-center rounded-full bg-[var(--brand)] px-1.5 text-[11px] font-semibold tabular-nums text-white">
            {task.step_code}
          </span>
        )}
        <button
          type="button"
          onClick={() => onOpenTask(task.id)}
          className="min-w-0 flex-1 truncate text-left text-xs font-medium text-[var(--ink-primary)] hover:text-[var(--brand)]"
          title={task.title}
        >
          {task.title}
        </button>
        <Badge tone={taskStatusBadgeTone(task.status)}>{taskStatusLabel(task.status)}</Badge>
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-[var(--ink-tertiary)]">
        <span className="truncate">{task.goal_title}</span>
        {task.skill_name && (
          <span className="inline-flex items-center gap-0.5 text-[var(--brand)]">
            <Wrench className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
            {task.skill_name}
          </span>
        )}
        {task.due_at && (
          <span className={cn("inline-flex items-center gap-0.5 tabular-nums", task.overdue && "text-[var(--danger)]")}>
            <Clock className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
            {formatMonthDay(task.due_at)}
            {task.overdue ? " · 逾期" : ""}
          </span>
        )}
      </div>
      {task.blocked_by_titles.length > 0 && (
        <p className="mt-1 inline-flex items-center gap-1 text-[11px] text-amber-700">
          <AlertTriangle className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
          等待前置：{task.blocked_by_titles.join("、")}
        </p>
      )}
    </li>
  );
}

/**
 * 团队全局 AI 伙伴进度板：按空间成员聚合当前协作空间的全部任务 + 其活跃 AI 运行进度与阻塞。
 * 严格遵循隐私隔离：只读当前 collab 空间，绝不展示任何成员的个人私有空间数据。
 */
export function TeamProgressView({
  drawerId,
  token,
  client,
  harnessBase = "",
  onOpenTask,
  refreshNonce = 0,
}: TeamProgressViewProps) {
  const [data, setData] = useState<TeamProgressResponse | null>(null);
  const [runs, setRuns] = useState<HarnessRunSummary[]>([]);
  const [runsError, setRunsError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    else setRefreshing(true);
    setError(null);
    setRunsError(null);
    try {
      const progress = await client.getTeamProgress();
      setData(progress);
    } catch (err) {
      setError((err as Error)?.message || "加载团队进度失败");
    }
    try {
      const rows = await listHarnessRuns(token, drawerId, { limit: 40 }, harnessBase);
      setRuns(rows);
    } catch (err) {
      setRuns([]);
      setRunsError((err as Error)?.message || "暂未连上 AI 运行服务，仅展示任务进度");
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [client, drawerId, harnessBase, token]);

  useEffect(() => {
    void load(false);
  }, [load, refreshNonce]);

  if (loading && !data) {
    return (
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2" aria-busy="true" aria-label="正在加载团队进度">
        {[0, 1, 2, 3].map((idx) => <Skeleton key={idx} className="h-44 rounded-[18px]" />)}
      </div>
    );
  }

  if (error && !data) {
    return (
      <div className="ui-card flex flex-wrap items-center justify-between gap-3 p-5 text-sm text-[var(--ink-secondary)]">
        <span>{error}</span>
        <Button variant="outline" size="sm" onClick={() => void load(false)}>重试</Button>
      </div>
    );
  }

  if (!data || data.members.length === 0) {
    return (
      <EmptyState icon={Users} className="ui-card py-12">
        <span className="text-sm font-medium text-[var(--ink-primary)]">暂无协作空间成员进度</span>
        <span className="text-xs">拉入空间成员并指派任务后，这里会汇总每个人的任务与 AI 伙伴执行状态。</span>
      </EmptyState>
    );
  }

  const runsByUser = new Map<string, HarnessRunSummary[]>();
  for (const run of runs) {
    const list = runsByUser.get(run.user_id) ?? [];
    list.push(run);
    runsByUser.set(run.user_id, list);
  }
  const activeRunCount = runs.filter((r) => r.status === "queued" || r.status === "running" || r.status === "awaiting_approval").length;
  const taskTitleById = new Map<string, string>();
  for (const m of data.members) for (const t of m.tasks) taskTitleById.set(t.id, t.title);
  for (const t of data.unassigned_tasks) taskTitleById.set(t.id, t.title);

  return (
    <div className="space-y-3" data-testid="team-progress-view">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--ink-secondary)]">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1 font-medium text-[var(--ink-primary)]">
            <Users className="h-3.5 w-3.5 text-[var(--brand)]" strokeWidth={1.75} aria-hidden="true" />
            {data.members.length} 位成员
          </span>
          <span className="ui-chip tabular-nums">已完成 {data.done_tasks}/{data.total_tasks}</span>
          <span className="ui-chip tabular-nums">活跃 AI 运行 {activeRunCount}</span>
          <span className="inline-flex items-center gap-1 text-[11px] text-[var(--ink-tertiary)]">
            <Lock className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
            仅展示本协作空间任务与授权运行摘要，不含个人空间数据
          </span>
        </div>
        <Button variant="ghost" size="xs" icon={<RefreshCw className={cn("h-3.5 w-3.5", refreshing && "collab-spin")} />} onClick={() => void load(true)}>
          刷新
        </Button>
      </div>

      {runsError && (
        <p role="status" className="rounded-xl border border-[var(--line-soft)] bg-[var(--fill-subtle)] px-3 py-2 text-xs text-[var(--ink-secondary)]">
          {runsError}
        </p>
      )}

      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
        {data.members.map((member) => {
          const memberRuns = (runsByUser.get(member.user_id) ?? []).slice(0, 4);
          const activeRuns = memberRuns.filter((r) => r.status === "queued" || r.status === "running" || r.status === "awaiting_approval");
          const shownRuns = activeRuns.length > 0 ? activeRuns : memberRuns.slice(0, 1);
          const initial = (member.display_name || member.username || "?").slice(0, 1).toUpperCase();
          return (
            <article key={member.user_id} className="ui-card flex flex-col gap-3 p-4" data-member-id={member.user_id}>
              <header className="flex flex-wrap items-center gap-2.5">
                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[var(--brand)]/10 text-xs font-semibold text-[var(--brand)]" aria-hidden="true">
                  {initial}
                </span>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-semibold text-[var(--ink-primary)]">{member.display_name || member.username}</p>
                  <p className="text-[11px] tabular-nums text-[var(--ink-tertiary)]">
                    负责 {member.tasks.length} 项 · 完成 {member.counts.done ?? 0} · 进行中 {member.counts.in_progress ?? 0}
                    {member.overdue_count > 0 ? ` · 逾期 ${member.overdue_count}` : ""}
                  </p>
                </div>
                {member.overdue_count > 0 && <Badge tone="red">逾期 {member.overdue_count}</Badge>}
              </header>

              {shownRuns.length > 0 && (
                <div className="space-y-1.5 rounded-xl border border-[var(--line-soft)] bg-white px-3 py-2">
                  {shownRuns.map((run) => {
                    const meta = runBadgeMeta(run.status);
                    return (
                      <div key={run.id} className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
                        <AiMark className="h-3.5 w-3.5 shrink-0 text-[var(--brand)]" />
                        <Badge tone={meta.tone}>{meta.label}</Badge>
                        {run.task_id && taskTitleById.get(run.task_id) && (
                          <button
                            type="button"
                            onClick={() => onOpenTask(run.task_id as string)}
                            className="max-w-[180px] truncate font-medium text-[var(--ink-primary)] hover:text-[var(--brand)]"
                          >
                            {taskTitleById.get(run.task_id)}
                          </button>
                        )}
                        <span className="text-[var(--ink-secondary)]">第 {run.attempt_number ?? 1} 次</span>
                        <span className="text-[11px] text-[var(--ink-tertiary)]">{hostingLabel(run.hosting_tier)}</span>
                        {run.current_step_label && <span className="truncate text-[var(--ink-primary)]">· {run.current_step_label}</span>}
                        {typeof run.total_tokens === "number" && run.total_tokens > 0 && (
                          <span className="ml-auto text-[11px] tabular-nums text-[var(--ink-tertiary)]">{run.total_tokens} tokens</span>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}

              {member.tasks.length === 0 ? (
                <p className="text-xs text-[var(--ink-tertiary)]">当前暂无指派任务。</p>
              ) : (
                <ul className="space-y-1.5">
                  {member.tasks.slice(0, 6).map((task) => (
                    <TaskChipRow key={task.id} task={task} onOpenTask={onOpenTask} />
                  ))}
                  {member.tasks.length > 6 && (
                    <li className="px-1 text-[11px] text-[var(--ink-tertiary)]">还有 {member.tasks.length - 6} 项任务，可切到「列表」查看全部</li>
                  )}
                </ul>
              )}
            </article>
          );
        })}
      </div>

      {data.unassigned_tasks.length > 0 && (
        <section className="ui-card space-y-2 p-4" aria-label="未指派任务">
          <h4 className="text-xs font-semibold text-[var(--ink-secondary)]">未指派任务（{data.unassigned_tasks.length}）</h4>
          <ul className="grid grid-cols-1 gap-1.5 md:grid-cols-2">
            {data.unassigned_tasks.slice(0, 8).map((task) => (
              <TaskChipRow key={task.id} task={task} onOpenTask={onOpenTask} />
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
