"use client";
import React, { useMemo, useState } from "react";
import { CalendarDays, FileCheck2, ListFilter, LockOpen, User as UserIcon, Wrench } from "lucide-react";
import { AiMark, Badge, Button, EmptyState, MenuSelect, cn } from "@/components/ui";
import type { CollabTask, CollabUserOption } from "@/lib/collab-tasks-api";
import {
  DEFAULT_TASK_FILTERS,
  TASK_STATUS_ORDER,
  executorKindLabel,
  filterTasks,
  formatAssigneeNames,
  formatDateTime,
  isFilterActive,
  isTaskOverdue,
  sortTasksForList,
  taskAssigneeIds,
  taskPriorityBadgeTone,
  taskPriorityLabel,
  taskStatusBadgeTone,
  taskStatusLabel,
  type DueFilter,
  type TaskListFilters,
} from "./collabTasksLogic";

const DUE_OPTIONS: ReadonlyArray<{ value: DueFilter; label: string }> = [
  { value: "all", label: "全部截止时间" },
  { value: "overdue", label: "已逾期" },
  { value: "next7", label: "7 天内到期" },
  { value: "unscheduled", label: "未设置截止" },
];

/**
 * 列表视图：按负责人 / 截止日期 / 状态筛选盘点，点任务标题看详情。
 * 与看板、连线图共用同一份 graph 数据（由外层 Workspace 传入），不重复请求。
 */
export function TaskListView({
  tasks,
  users,
  unlockedIds,
  onOpenTask,
  now,
}: {
  tasks: CollabTask[];
  users: CollabUserOption[];
  unlockedIds: string[];
  onOpenTask: (taskId: string) => void;
  /** 单测用：固定“当前时间”以稳定逾期与 7 天内判定。 */
  now?: number;
}) {
  const [filters, setFilters] = useState<TaskListFilters>(DEFAULT_TASK_FILTERS);
  const currentNow = now ?? Date.now();
  const unlocked = useMemo(() => new Set(unlockedIds), [unlockedIds]);
  const userById = useMemo(() => new Map(users.map((user) => [user.id, user])), [users]);
  const rows = useMemo(() => sortTasksForList(filterTasks(tasks, filters, currentNow)), [tasks, filters, currentNow]);
  const active = isFilterActive(filters);

  const assigneeOptions = useMemo(
    () => [
      { value: "all", label: "全部负责人" },
      { value: "unassigned", label: "未指派" },
      ...users.map((user) => ({ value: user.id, label: user.display_name })),
    ],
    [users],
  );
  const statusOptions = useMemo(
    () => [{ value: "all", label: "全部状态" }, ...TASK_STATUS_ORDER.map((status) => ({ value: status, label: taskStatusLabel(status) }))],
    [],
  );
  const clearFilters = () => setFilters(DEFAULT_TASK_FILTERS);

  return (
    <div className="space-y-3" data-testid="task-list">
      <div className="flex flex-wrap items-center gap-2">
        <MenuSelect
          label="按负责人筛选"
          icon={UserIcon}
          value={filters.assignee}
          onChange={(value) => setFilters((prev) => ({ ...prev, assignee: value }))}
          options={assigneeOptions}
          className="h-8 px-3 text-xs"
          menuWidth={196}
        />
        <MenuSelect
          label="按截止日期筛选"
          icon={CalendarDays}
          value={filters.due}
          onChange={(value) => setFilters((prev) => ({ ...prev, due: value as DueFilter }))}
          options={[...DUE_OPTIONS]}
          className="h-8 px-3 text-xs"
          menuWidth={196}
        />
        <MenuSelect
          label="按状态筛选"
          icon={ListFilter}
          value={filters.status}
          onChange={(value) => setFilters((prev) => ({ ...prev, status: value }))}
          options={statusOptions}
          className="h-8 px-3 text-xs"
          menuWidth={180}
        />
        <span className="ml-auto text-xs tabular-nums text-[var(--ink-secondary)]">
          共 {tasks.length} 项{active ? ` · 符合 ${rows.length} 项` : ""}
        </span>
        {active && (
          <Button variant="ghost" size="xs" onClick={clearFilters}>
            清除筛选
          </Button>
        )}
      </div>

      {rows.length === 0 ? (
        <EmptyState icon={ListFilter}>
          <span className="text-sm font-medium text-[var(--ink-primary)]">没有符合条件的任务</span>
          <span className="text-xs">换一个负责人、截止日期或状态试试。</span>
          {active && (
            <Button variant="outline" size="xs" onClick={clearFilters}>
              清除筛选
            </Button>
          )}
        </EmptyState>
      ) : (
        <div className="ui-card overflow-x-auto">
          <table className="ui-table min-w-[760px]">
            <thead>
              <tr>
                <th>任务</th>
                <th>负责人</th>
                <th>截止时间</th>
                <th>状态</th>
                <th>优先级</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((task) => {
                const assigneeText = formatAssigneeNames(taskAssigneeIds(task), userById, 3);
                const overdue = isTaskOverdue(task, currentNow);
                const isUnlocked = unlocked.has(task.id);
                return (
                  <tr key={task.id} data-task-id={task.id}>
                    <td>
                      <button
                        type="button"
                        onClick={() => onOpenTask(task.id)}
                        className="inline-flex items-center gap-1.5 text-left text-[13px] font-medium text-[var(--ink-primary)] transition-colors hover:text-[var(--brand)]"
                      >
                        {task.step_code && (
                          <span className="inline-flex h-[18px] shrink-0 items-center rounded-full bg-[var(--brand)] px-1.5 text-[11px] font-semibold tabular-nums text-white">
                            {task.step_code}
                          </span>
                        )}
                        <span>{task.title}</span>
                      </button>
                      <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
                        {task.executor_kind && task.executor_kind !== "human" && (
                          <Badge tone="blue">
                            <AiMark className="h-3.5 w-3.5" />
                            {executorKindLabel(task.executor_kind, true)}
                          </Badge>
                        )}
                        {(task.deliverable_asset_id || task.deliverable_note || task.deliverable_link) && (
                          <span className="inline-flex items-center gap-0.5 text-[11px] text-[var(--success)]">
                            <FileCheck2 className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
                            有交付物
                          </span>
                        )}
                        {task.skill_name && (
                          <span className="inline-flex items-center gap-0.5 rounded-full bg-[var(--brand)]/10 px-1.5 py-0.5 text-[11px] font-medium text-[var(--brand)]">
                            <Wrench className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
                            {task.skill_name}
                          </span>
                        )}
                        {isUnlocked && (
                          <Badge tone="blue">
                            <LockOpen className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
                            已解锁
                          </Badge>
                        )}
                        {task.source_kind === "ai_breakdown" && <span className="text-[11px] text-[var(--ink-tertiary)]">AI 拆解</span>}
                      </div>
                    </td>
                    <td className="whitespace-nowrap text-[var(--ink-secondary)]" title={assigneeText}>{assigneeText}</td>
                    <td className={cn("whitespace-nowrap tabular-nums", overdue ? "text-[var(--danger)]" : "text-[var(--ink-secondary)]")}>
                      {formatDateTime(task.due_at)}
                      {overdue ? " · 已逾期" : ""}
                    </td>
                    <td>
                      <Badge tone={taskStatusBadgeTone(task.status)}>{taskStatusLabel(task.status)}</Badge>
                    </td>
                    <td>
                      <Badge tone={taskPriorityBadgeTone(task.priority)}>{taskPriorityLabel(task.priority)}</Badge>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
