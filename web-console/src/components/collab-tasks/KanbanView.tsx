"use client";
import React, { useMemo, useState } from "react";
import { ChevronDown, ChevronUp, Clock, FileCheck2, LockOpen, Wrench } from "lucide-react";
import { AiMark, Badge, MenuSelect, cn } from "@/components/ui";
import type { CollabTask, CollabUserOption, TaskStatus } from "@/lib/collab-tasks-api";
import {
  TASK_STATUS_ORDER,
  computeKanbanDropIndex,
  executorKindLabel,
  formatAssigneeNames,
  formatMonthDay,
  groupTasksByStatus,
  isTaskOverdue,
  taskAssigneeIds,
  taskPriorityBadgeTone,
  taskPriorityLabel,
  taskStatusDotClass,
  taskStatusLabel,
} from "./collabTasksLogic";

/**
 * 看板视图：按 todo / in_progress / waiting_approval / done / blocked 五列展示。
 * 状态流转支持原生拖拽（卡片拖到目标列的目标位置）与胶囊下拉，列内排序另提供上移 / 下移按钮（键盘 / 触屏可用）；
 * 实际乐观更新与失败回滚由外层 Workspace 负责。
 */
export function KanbanView({
  tasks,
  users,
  unlockedIds,
  movingTaskId,
  onMove,
  onOpenTask,
  now,
  readOnly = false,
}: {
  tasks: CollabTask[];
  users: CollabUserOption[];
  unlockedIds: string[];
  movingTaskId?: string | null;
  onMove: (taskId: string, toStatus: TaskStatus, toIndex?: number) => void;
  onOpenTask: (taskId: string) => void;
  /** 单测用：固定“当前时间”以稳定逾期判断。 */
  now?: number;
  /** 目标已归档或当前账号无编辑权限时整板只读：禁止拖拽、改状态与上下移。 */
  readOnly?: boolean;
}) {
  const columns = useMemo(() => groupTasksByStatus(tasks), [tasks]);
  const unlocked = useMemo(() => new Set(unlockedIds), [unlockedIds]);
  const userById = useMemo(() => new Map(users.map((user) => [user.id, user])), [users]);
  const currentNow = now ?? Date.now();
  // 任一任务正在落盘（或只读）时锁定整块看板的拖拽 / 下拉 / 上下移，避免外层 movingTaskId 守卫把并发操作悄悄吞掉
  const boardBusy = Boolean(movingTaskId) || readOnly;
  const [draggingId, setDraggingId] = useState<string | null>(null);
  const [dragOverStatus, setDragOverStatus] = useState<TaskStatus | null>(null);

  const clearDrag = () => {
    setDraggingId(null);
    setDragOverStatus(null);
  };

  const handleDrop = (event: React.DragEvent<HTMLElement>, status: TaskStatus) => {
    event.preventDefault();
    if (boardBusy) {
      clearDrag();
      return;
    }
    const taskId = event.dataTransfer?.getData("text/plain") || draggingId;
    clearDrag();
    if (!taskId || !tasks.some((task) => task.id === taskId)) return;
    const rects = Array.from(event.currentTarget.querySelectorAll<HTMLElement>("article[data-task-id]"))
      .filter((element) => element.dataset.taskId !== taskId)
      .map((element) => {
        const rect = element.getBoundingClientRect();
        return { top: rect.top, height: rect.height };
      });
    onMove(taskId, status, computeKanbanDropIndex(rects, event.clientY));
  };

  return (
    <div
      className="grid grid-cols-[repeat(5,minmax(244px,1fr))] gap-3 overflow-x-auto pb-2 [contain:paint]"
      data-testid="kanban-board"
    >
      {TASK_STATUS_ORDER.map((status) => {
        const list = columns[status];
        const dragOver = dragOverStatus === status && draggingId !== null;
        return (
          <section
            key={status}
            aria-label={`${taskStatusLabel(status)}列`}
            data-drag-over={dragOver ? "true" : undefined}
            onDragOver={(event) => {
              if (boardBusy) return;
              if (!draggingId && !Array.from(event.dataTransfer?.types ?? []).includes("text/plain")) return;
              event.preventDefault();
              if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
              if (dragOverStatus !== status) setDragOverStatus(status);
            }}
            onDragLeave={(event) => {
              if (event.currentTarget.contains(event.relatedTarget as Node | null)) return;
              if (dragOverStatus === status) setDragOverStatus(null);
            }}
            onDrop={(event) => handleDrop(event, status)}
            className={cn(
              "flex min-h-[320px] flex-col rounded-[18px] bg-[var(--fill-subtle)] p-2 transition-shadow",
              dragOver && "ring-2 ring-inset ring-[var(--brand)]",
            )}
          >
            <header className="flex items-center justify-between px-1.5 pb-2 pt-1">
              <span className="flex items-center gap-1.5 text-[13px] font-semibold text-[var(--ink-primary)]">
                <span className={cn("h-2 w-2 rounded-full", taskStatusDotClass(status))} aria-hidden="true" />
                {taskStatusLabel(status)}
              </span>
              <span className="rounded-full bg-[var(--surface)] px-2 py-0.5 text-[11px] font-semibold tabular-nums text-[var(--ink-secondary)]">{list.length}</span>
            </header>
            <div className="flex flex-1 flex-col gap-2">
              {list.length === 0 && <p className="px-1.5 py-3 text-xs text-[var(--ink-tertiary)]">暂无任务</p>}
              {list.map((task, index) => {
                const busy = movingTaskId === task.id;
                const dragging = draggingId === task.id;
                const assigneeText = formatAssigneeNames(taskAssigneeIds(task), userById, 2);
                const overdue = isTaskOverdue(task, currentNow);
                const isUnlocked = unlocked.has(task.id);
                return (
                  <article
                    key={task.id}
                    data-task-id={task.id}
                    data-dragging={dragging ? "true" : undefined}
                    draggable={!boardBusy}
                    onDragStart={(event) => {
                      if (boardBusy) {
                        event.preventDefault();
                        return;
                      }
                      event.dataTransfer?.setData("text/plain", task.id);
                      if (event.dataTransfer) event.dataTransfer.effectAllowed = "move";
                      setDraggingId(task.id);
                    }}
                    onDragEnd={clearDrag}
                    className={cn(
                      "rounded-[14px] border bg-[var(--surface)] p-2.5 transition-colors",
                      dragging ? "border-[var(--brand)] opacity-50" : busy ? "border-[var(--brand)] opacity-70" : isUnlocked ? "border-[var(--brand)]" : "border-[var(--line-soft)] hover:border-[var(--line)]",
                    )}
                  >
                    <button
                      type="button"
                      onClick={() => onOpenTask(task.id)}
                      className="flex w-full items-start gap-1.5 text-left text-[13px] font-medium leading-5 text-[var(--ink-primary)] transition-colors hover:text-[var(--brand)]"
                    >
                      {task.step_code && (
                        <span className="mt-0.5 inline-flex h-[18px] shrink-0 items-center rounded-full bg-[var(--brand)] px-1.5 text-[11px] font-semibold tabular-nums text-white">
                          {task.step_code}
                        </span>
                      )}
                      <span className="min-w-0 flex-1 break-words">{task.title}</span>
                    </button>
                    <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                      <Badge tone={taskPriorityBadgeTone(task.priority)}>{taskPriorityLabel(task.priority)}优先</Badge>
                      {task.executor_kind && task.executor_kind !== "human" && (
                        <Badge tone="blue">
                          <AiMark className="h-3.5 w-3.5" />
                          {executorKindLabel(task.executor_kind, true)}
                        </Badge>
                      )}
                      {(task.deliverable_asset_id || task.deliverable_note || task.deliverable_link) && (
                        <span className="inline-flex items-center gap-0.5 text-[11px] text-[var(--success)]" title="已有交付物">
                          <FileCheck2 className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
                          已交活
                        </span>
                      )}
                      {overdue && <Badge tone="red">逾期</Badge>}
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
                    <div className="mt-1.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[11px] text-[var(--ink-secondary)]">
                      <span>{assigneeText}</span>
                      {task.due_at && (
                        <span className={cn("inline-flex items-center gap-1 tabular-nums", overdue && "text-[var(--danger)]")}>
                          <Clock className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
                          {formatMonthDay(task.due_at)}
                          {overdue ? " · 已逾期" : ""}
                        </span>
                      )}
                    </div>
                    <div className="mt-2 flex items-center justify-between gap-1 border-t border-[var(--line-soft)] pt-2">
                      <MenuSelect
                        label={`调整「${task.title}」的状态`}
                        value={task.status}
                        onChange={(value) => {
                          if (value !== task.status) onMove(task.id, value as TaskStatus);
                        }}
                        options={TASK_STATUS_ORDER.map((item) => ({ value: item, label: taskStatusLabel(item), disabled: boardBusy }))}
                        className="h-7 px-2 text-[11px]"
                        menuWidth={168}
                      />
                      <span className="flex shrink-0 items-center gap-0.5">
                        <button
                          type="button"
                          className="ui-icon-btn h-7 w-7 disabled:opacity-35"
                          aria-label={`上移「${task.title}」`}
                          title="上移"
                          disabled={boardBusy || index === 0}
                          onClick={() => onMove(task.id, task.status, index - 1)}
                        >
                          <ChevronUp className="h-3.5 w-3.5" strokeWidth={1.75} />
                        </button>
                        <button
                          type="button"
                          className="ui-icon-btn h-7 w-7 disabled:opacity-35"
                          aria-label={`下移「${task.title}」`}
                          title="下移"
                          disabled={boardBusy || index === list.length - 1}
                          onClick={() => onMove(task.id, task.status, index + 1)}
                        >
                          <ChevronDown className="h-3.5 w-3.5" strokeWidth={1.75} />
                        </button>
                      </span>
                    </div>
                  </article>
                );
              })}
            </div>
          </section>
        );
      })}
    </div>
  );
}
