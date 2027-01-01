"use client";
import React, { useState } from "react";
import { Button, CloseButton, Field, Input, MenuSelect, Modal, Textarea } from "@/components/ui";
import type {
  CollabGoal,
  CollabUserOption,
  GoalCreatePayload,
  GoalUpdatePayload,
  TaskCreatePayload,
  TaskPriority,
  TaskStatus,
} from "@/lib/collab-tasks-api";
import { AssigneePicker } from "./AssigneePicker";
import {
  TASK_STATUS_ORDER,
  fromDateTimeLocalValue,
  taskPriorityLabel,
  taskStatusLabel,
  toDateTimeLocalValue,
} from "./collabTasksLogic";

const PRIORITY_VALUES: TaskPriority[] = ["low", "medium", "high", "urgent"];

/** 新建协作目标：只有标题必填，创建后自动选中进入三视图。 */
export function CreateGoalModal({
  onClose,
  onCreate,
}: {
  onClose: () => void;
  onCreate: (payload: GoalCreatePayload) => Promise<boolean>;
}) {
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [dueValue, setDueValue] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = title.trim();
    if (!trimmed || submitting) return;
    setSubmitting(true);
    try {
      const ok = await onCreate({ title: trimmed, description: description.trim(), due_at: fromDateTimeLocalValue(dueValue), status: "active" });
      if (ok) onClose();
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal label="新建协作目标" className="max-w-md p-5" onClose={() => { if (!submitting) onClose(); }}>
      <form onSubmit={submit} className="space-y-4">
        <div className="flex items-center justify-between">
          <h3 className="text-base font-semibold text-[var(--ink-primary)]">新建协作目标</h3>
          <CloseButton onClick={onClose} disabled={submitting} />
        </div>
        <Field label="目标名称">
          <Input value={title} onChange={(event) => setTitle(event.target.value)} maxLength={200} placeholder="例如：企业知识库 2.0 上线准备" disabled={submitting} autoFocus required />
        </Field>
        <Field label="目标说明">
          <Textarea value={description} onChange={(event) => setDescription(event.target.value)} rows={2} placeholder="一句话说明要达成什么结果（可选）" disabled={submitting} />
        </Field>
        <Field label="截止时间（可选）">
          <Input type="datetime-local" value={dueValue} onChange={(event) => setDueValue(event.target.value)} disabled={submitting} />
        </Field>
        <div className="flex items-center justify-end gap-2">
          <Button variant="ghost" size="sm" disabled={submitting} onClick={onClose}>取消</Button>
          <Button type="submit" variant="primary" size="sm" loading={submitting} disabled={!title.trim()}>创建目标</Button>
        </div>
      </form>
    </Modal>
  );
}

/** 编辑协作目标：改标题 / 说明 / 负责人 / 截止时间；归档与恢复走工作区独立入口。 */
export function EditGoalModal({
  goal,
  users,
  onClose,
  onSave,
}: {
  goal: CollabGoal;
  users: CollabUserOption[];
  onClose: () => void;
  onSave: (payload: GoalUpdatePayload) => Promise<boolean>;
}) {
  const initialDue = toDateTimeLocalValue(goal.due_at);
  const [title, setTitle] = useState(goal.title);
  const [description, setDescription] = useState(goal.description ?? "");
  const [owner, setOwner] = useState(goal.owner_user_id || "");
  const [dueValue, setDueValue] = useState(initialDue);
  const [submitting, setSubmitting] = useState(false);
  const ownerOptions = users.some((user) => user.id === goal.owner_user_id)
    ? users.map((user) => ({ value: user.id, label: user.display_name }))
    : goal.owner_user_id
      ? [{ value: goal.owner_user_id, label: "当前负责人" }, ...users.map((user) => ({ value: user.id, label: user.display_name }))]
      : users.map((user) => ({ value: user.id, label: user.display_name }));

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = title.trim();
    if (!trimmed || submitting) return;
    const payload: GoalUpdatePayload = { title: trimmed, description: description.trim() };
    if (owner && owner !== goal.owner_user_id) payload.owner_user_id = owner;
    if (dueValue !== initialDue) payload.due_at = fromDateTimeLocalValue(dueValue);
    setSubmitting(true);
    try {
      const ok = await onSave(payload);
      if (ok) onClose();
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal label="编辑协作目标" className="max-w-md p-5" onClose={() => { if (!submitting) onClose(); }}>
      <form onSubmit={submit} className="space-y-4">
        <div className="flex items-center justify-between">
          <h3 className="text-base font-semibold text-[var(--ink-primary)]">编辑协作目标</h3>
          <CloseButton onClick={onClose} disabled={submitting} />
        </div>
        <Field label="目标名称">
          <Input value={title} onChange={(event) => setTitle(event.target.value)} maxLength={200} disabled={submitting} autoFocus required />
        </Field>
        <Field label="目标说明">
          <Textarea value={description} onChange={(event) => setDescription(event.target.value)} rows={2} placeholder="一句话说明要达成什么结果（可选）" disabled={submitting} />
        </Field>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label="目标负责人">
            <MenuSelect
              label="选择目标负责人"
              value={owner || (ownerOptions[0]?.value ?? "")}
              onChange={setOwner}
              options={ownerOptions.length > 0 ? ownerOptions : [{ value: "", label: "暂无可选成员", disabled: true }]}
              className="h-9 w-full justify-between"
              menuWidth={220}
            />
          </Field>
          <Field label="截止时间（可选）">
            <Input type="datetime-local" value={dueValue} onChange={(event) => setDueValue(event.target.value)} disabled={submitting} />
          </Field>
        </div>
        <div className="flex items-center justify-end gap-2">
          <Button variant="ghost" size="sm" disabled={submitting} onClick={onClose}>取消</Button>
          <Button type="submit" variant="primary" size="sm" loading={submitting} disabled={!title.trim()}>保存修改</Button>
        </div>
      </form>
    </Modal>
  );
}

/** 新建任务：进入当前目标，负责人可多选，优先级 / 状态 / 截止时间均可稍后再改。 */
export function CreateTaskModal({
  users,
  onClose,
  onCreate,
}: {
  users: CollabUserOption[];
  onClose: () => void;
  onCreate: (payload: TaskCreatePayload) => Promise<boolean>;
}) {
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [assigneeIds, setAssigneeIds] = useState<string[]>([]);
  const [priority, setPriority] = useState<TaskPriority>("medium");
  const [status, setStatus] = useState<TaskStatus>("todo");
  const [dueValue, setDueValue] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = title.trim();
    if (!trimmed || submitting) return;
    setSubmitting(true);
    try {
      const ok = await onCreate({
        title: trimmed,
        description: description.trim(),
        assignee_user_ids: assigneeIds,
        priority,
        status,
        due_at: fromDateTimeLocalValue(dueValue),
      });
      if (ok) onClose();
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal label="新建任务" className="max-w-lg p-5" onClose={() => { if (!submitting) onClose(); }}>
      <form onSubmit={submit} className="space-y-4">
        <div className="flex items-center justify-between">
          <h3 className="text-base font-semibold text-[var(--ink-primary)]">新建任务</h3>
          <CloseButton onClick={onClose} disabled={submitting} />
        </div>
        <Field label="任务名称">
          <Input value={title} onChange={(event) => setTitle(event.target.value)} maxLength={240} placeholder="例如：完成权限矩阵与安全评审" disabled={submitting} autoFocus required />
        </Field>
        <Field label="任务说明">
          <Textarea value={description} onChange={(event) => setDescription(event.target.value)} rows={2} placeholder="交付标准或注意事项（可选）" disabled={submitting} />
        </Field>
        <AssigneePicker users={users} value={assigneeIds} onChange={setAssigneeIds} disabled={submitting} />
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <Field label="优先级">
            <MenuSelect
              label="选择优先级"
              value={priority}
              onChange={(value) => setPriority(value as TaskPriority)}
              options={PRIORITY_VALUES.map((value) => ({ value, label: taskPriorityLabel(value) }))}
              className="h-9 w-full justify-between"
              menuWidth={160}
            />
          </Field>
          <Field label="初始状态">
            <MenuSelect
              label="选择初始状态"
              value={status}
              onChange={(value) => setStatus(value as TaskStatus)}
              options={TASK_STATUS_ORDER.map((value) => ({ value, label: taskStatusLabel(value) }))}
              className="h-9 w-full justify-between"
              menuWidth={180}
            />
          </Field>
          <Field label="截止时间（可选）">
            <Input type="datetime-local" value={dueValue} onChange={(event) => setDueValue(event.target.value)} disabled={submitting} />
          </Field>
        </div>
        <div className="flex items-center justify-end gap-2">
          <Button variant="ghost" size="sm" disabled={submitting} onClick={onClose}>取消</Button>
          <Button type="submit" variant="primary" size="sm" loading={submitting} disabled={!title.trim()}>创建任务</Button>
        </div>
      </form>
    </Modal>
  );
}
