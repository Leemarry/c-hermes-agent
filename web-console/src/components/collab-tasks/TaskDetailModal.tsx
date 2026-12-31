"use client";
import React, { useMemo } from "react";
import { LockOpen } from "lucide-react";
import { Badge, CloseButton, Modal } from "@/components/ui";
import type { CollabTask, CollabUserOption, TaskEdge } from "@/lib/collab-tasks-api";
import {
  formatDateTime,
  taskPriorityBadgeTone,
  taskPriorityLabel,
  taskStatusBadgeTone,
  taskStatusLabel,
} from "./collabTasksLogic";

function RelationList({ title, items }: { title: string; items: CollabTask[] }) {
  return (
    <div className="contents">
      <dt className="text-[var(--ink-tertiary)]">{title}</dt>
      <dd className="mt-1">
        {items.length === 0 ? (
          <span className="text-[var(--ink-tertiary)]">无</span>
        ) : (
          <ul className="space-y-1">
            {items.map((item) => (
              <li key={item.id} className="flex items-center justify-between gap-2 rounded-[10px] bg-[var(--fill-subtle)] px-2.5 py-1.5">
                <span className="min-w-0 truncate text-[13px] text-[var(--ink-primary)]">{item.title}</span>
                <span className="shrink-0 text-[11px] text-[var(--ink-tertiary)]">{taskStatusLabel(item.status)}</span>
              </li>
            ))}
          </ul>
        )}
      </dd>
    </div>
  );
}

/** 任务详情弹窗：在连线图 / 看板 / 列表点击任务后查看完整信息与前后置依赖。 */
export function TaskDetailModal({
  task,
  tasks,
  edges,
  users,
  unlocked,
  onClose,
}: {
  task: CollabTask;
  tasks: CollabTask[];
  edges: TaskEdge[];
  users: CollabUserOption[];
  unlocked: boolean;
  onClose: () => void;
}) {
  const taskById = useMemo(() => new Map(tasks.map((item) => [item.id, item])), [tasks]);
  const upstream = useMemo(() => {
    const ids = new Set(edges.filter((edge) => edge.to_task_id === task.id).map((edge) => edge.from_task_id));
    return [...ids].map((id) => taskById.get(id)).filter((item): item is CollabTask => Boolean(item));
  }, [edges, task.id, taskById]);
  const downstream = useMemo(() => {
    const ids = new Set(edges.filter((edge) => edge.from_task_id === task.id).map((edge) => edge.to_task_id));
    return [...ids].map((id) => taskById.get(id)).filter((item): item is CollabTask => Boolean(item));
  }, [edges, task.id, taskById]);
  const assignee = task.assignee_user_id ? users.find((user) => user.id === task.assignee_user_id) : undefined;

  return (
    <Modal label="任务详情" className="max-w-lg p-5" onClose={onClose}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="text-base font-semibold leading-6 text-[var(--ink-primary)]">{task.title}</h3>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
            <Badge tone={taskStatusBadgeTone(task.status)}>{taskStatusLabel(task.status)}</Badge>
            <Badge tone={taskPriorityBadgeTone(task.priority)}>{taskPriorityLabel(task.priority)}优先</Badge>
            {unlocked && (
              <Badge tone="blue">
                <LockOpen className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
                已解锁
              </Badge>
            )}
          </div>
        </div>
        <CloseButton onClick={onClose} />
      </div>

      <p className="mt-3 whitespace-pre-wrap text-[13px] leading-6 text-[var(--ink-secondary)]">
        {task.description || "暂无说明"}
      </p>

      <dl className="mt-4 grid grid-cols-[76px_1fr] gap-x-3 gap-y-2.5 text-[13px]">
        <dt className="text-[var(--ink-tertiary)]">负责人</dt>
        <dd className="text-[var(--ink-primary)]">{assignee ? assignee.display_name : "未指派"}</dd>
        <dt className="text-[var(--ink-tertiary)]">截止时间</dt>
        <dd className="tabular-nums text-[var(--ink-primary)]">{formatDateTime(task.due_at)}</dd>
        <dt className="text-[var(--ink-tertiary)]">来源</dt>
        <dd className="text-[var(--ink-primary)]">{task.source_kind === "ai_breakdown" ? "AI 拆解" : "手动创建"}</dd>
        <RelationList title="前置任务" items={upstream} />
        <RelationList title="后续任务" items={downstream} />
      </dl>
    </Modal>
  );
}
