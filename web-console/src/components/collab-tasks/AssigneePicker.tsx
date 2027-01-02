"use client";
import React from "react";
import { Check, User as UserIcon } from "lucide-react";
import { cn } from "@/components/ui";
import type { CollabUserOption } from "@/lib/collab-tasks-api";

/** 与 Kernel `MAX_TASK_ASSIGNEES` 保持一致：单个任务最多指派 20 位负责人。 */
export const MAX_TASK_ASSIGNEES = 20;

/**
 * 任务负责人多选器（新建 / 编辑共用）：成员以可点选胶囊展示，选中顺序即负责人顺序（首位为主负责人）。
 * 不用原生 select；成员列表为空时给出提示但不阻塞其它字段保存。
 */
export function AssigneePicker({
  users,
  value,
  onChange,
  disabled = false,
  label = "负责人（可多选）",
  nonMemberIds,
}: {
  users: CollabUserOption[];
  value: string[];
  onChange: (next: string[]) => void;
  disabled?: boolean;
  label?: string;
  nonMemberIds?: ReadonlySet<string>;
}) {
  const selected = new Set(value);
  const toggle = (id: string) => {
    if (disabled) return;
    if (selected.has(id)) {
      onChange(value.filter((item) => item !== id));
      return;
    }
    if (value.length >= MAX_TASK_ASSIGNEES) return;
    onChange([...value, id]);
  };

  return (
    <div>
      <div className="flex items-center justify-between gap-2">
        <span className="ui-label">{label}</span>
        <span className="text-[11px] tabular-nums text-[var(--ink-tertiary)]">
          {value.length > 0 ? `已选 ${value.length} 人` : "未指派"}
        </span>
      </div>
      {users.length === 0 ? (
        <p className="mt-1 text-xs text-[var(--ink-tertiary)]">暂无成员可选（成员列表未能加载，不影响保存其它字段）</p>
      ) : (
        <div role="group" aria-label={label} className="mt-1 flex flex-wrap gap-1.5">
          {users.map((user) => {
            const active = selected.has(user.id);
            const atLimit = !active && value.length >= MAX_TASK_ASSIGNEES;
            return (
              <button
                key={user.id}
                type="button"
                aria-pressed={active}
                aria-label={`${active ? "取消负责人" : "指派负责人"}：${user.display_name}`}
                disabled={disabled || atLimit}
                title={atLimit ? `最多指派 ${MAX_TASK_ASSIGNEES} 位负责人` : user.display_name}
                onClick={() => toggle(user.id)}
                className={cn(
                  "ui-press inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-45",
                  active
                    ? "border-[var(--brand)] bg-[var(--brand-soft)] font-medium text-[var(--brand)]"
                    : "border-[var(--line-soft)] bg-[var(--surface)] text-[var(--ink-secondary)] hover:border-[var(--line)]",
                )}
              >
                {active ? (
                  <Check className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                ) : (
                  <UserIcon className="h-3.5 w-3.5 shrink-0 opacity-60" strokeWidth={1.75} aria-hidden="true" />
                )}
                {user.display_name}
                {nonMemberIds?.has(user.id) && (
                  <span className="rounded bg-amber-100 px-1 py-0.5 text-[11px] font-medium text-amber-800">待拉入</span>
                )}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
