"use client";
import React, { useState } from "react";
import { Plus, X } from "lucide-react";
import { Button, CloseButton, Field, Input, MenuSelect, Modal, Textarea } from "@/components/ui";
import type {
  AcceptanceCriterion,
  CollabGoal,
  CollabUserOption,
  GoalCreatePayload,
  GoalType,
  GoalUpdatePayload,
  TaskCreatePayload,
  TaskExecutorKind,
  TaskOutputFormat,
  TaskPriority,
  TaskStatus,
} from "@/lib/collab-tasks-api";
import { AssigneePicker } from "./AssigneePicker";
import {
  TASK_STATUS_ORDER,
  executorKindLabel,
  fromDateTimeLocalValue,
  goalTypeLabel,
  outputFormatLabel,
  taskPriorityLabel,
  taskStatusLabel,
  toDateTimeLocalValue,
} from "./collabTasksLogic";

const PRIORITY_VALUES: TaskPriority[] = ["low", "medium", "high", "urgent"];
const GOAL_TYPE_VALUES: GoalType[] = ["completion", "milestone", "ongoing"];
const EXECUTOR_VALUES: TaskExecutorKind[] = ["cloud_ai", "ai_assist", "human"];
const OUTPUT_FORMAT_VALUES: TaskOutputFormat[] = ["html", "docx", "xlsx", "pdf", "pptx", "xmind", "md", "txt", "svg", "png"];

export interface SkillOption {
  id: string;
  name: string;
  hint?: string;
}

function CriteriaEditor({
  items,
  onChange,
  disabled,
}: {
  items: AcceptanceCriterion[];
  onChange: (next: AcceptanceCriterion[]) => void;
  disabled?: boolean;
}) {
  const [draft, setDraft] = useState("");
  const add = () => {
    const clean = draft.trim();
    if (!clean) return;
    const id = `ac_${Date.now().toString(36)}_${items.length}`;
    onChange([...items, { id, text: clean.slice(0, 400), done: false }]);
    setDraft("");
  };
  return (
    <div className="space-y-1.5">
      {items.length > 0 && (
        <ul className="space-y-1">
          {items.map((item) => (
            <li key={item.id} className="flex items-center gap-2 rounded-lg bg-[var(--fill-subtle)] px-2.5 py-1 text-xs">
              <span className="min-w-0 flex-1 truncate text-[var(--ink-primary)]">{item.text}</span>
              <button
                type="button"
                disabled={disabled}
                aria-label={`移除验收标准：${item.text}`}
                onClick={() => onChange(items.filter((it) => it.id !== item.id))}
                className="ui-icon-btn h-6 w-6"
              >
                <X className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="flex items-center gap-1.5">
        <Input
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              add();
            }
          }}
          placeholder="输入一条验收标准后点添加（可选）"
          maxLength={400}
          disabled={disabled}
        />
        <Button type="button" variant="outline" size="xs" icon={<Plus className="h-3.5 w-3.5" />} disabled={disabled || !draft.trim()} onClick={add}>
          添加
        </Button>
      </div>
    </div>
  );
}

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
  const [goalType, setGoalType] = useState<GoalType>("completion");
  const [criteria, setCriteria] = useState<AcceptanceCriterion[]>([]);
  const [autoRelay, setAutoRelay] = useState(false);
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
        goal_type: goalType,
        acceptance_criteria: criteria,
        auto_relay_enabled: autoRelay,
        due_at: fromDateTimeLocalValue(dueValue),
        status: "active",
      });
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
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label="目标类型">
            <MenuSelect
              label="选择目标类型"
              value={goalType}
              onChange={(value) => setGoalType(value as GoalType)}
              options={GOAL_TYPE_VALUES.map((value) => ({ value, label: goalTypeLabel(value) }))}
              className="h-9 w-full justify-between"
              menuWidth={180}
            />
          </Field>
          <Field label="截止时间（可选）">
            <Input type="datetime-local" value={dueValue} onChange={(event) => setDueValue(event.target.value)} disabled={submitting} />
          </Field>
        </div>
        <Field label="验收标准（可选）">
          <CriteriaEditor items={criteria} onChange={setCriteria} disabled={submitting} />
        </Field>
        <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--ink-secondary)]">
          <input
            type="checkbox"
            checked={autoRelay}
            onChange={(event) => setAutoRelay(event.target.checked)}
            disabled={submitting}
            className="h-4 w-4 accent-[var(--brand)]"
          />
          <span>上游验收通过后，自动唤醒下游「AI 来做」任务继续执行</span>
        </label>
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
  const [goalType, setGoalType] = useState<GoalType>(goal.goal_type ?? "completion");
  const [criteria, setCriteria] = useState<AcceptanceCriterion[]>(() => Array.isArray(goal.acceptance_criteria) ? goal.acceptance_criteria : []);
  const [autoRelay, setAutoRelay] = useState(Boolean(goal.auto_relay_enabled));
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
    const payload: GoalUpdatePayload = {
      title: trimmed,
      description: description.trim(),
      goal_type: goalType,
      acceptance_criteria: criteria,
      auto_relay_enabled: autoRelay,
    };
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
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <Field label="目标类型">
            <MenuSelect
              label="选择目标类型"
              value={goalType}
              onChange={(value) => setGoalType(value as GoalType)}
              options={GOAL_TYPE_VALUES.map((value) => ({ value, label: goalTypeLabel(value) }))}
              className="h-9 w-full justify-between"
              menuWidth={180}
            />
          </Field>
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
        <Field label="验收标准（可选）">
          <CriteriaEditor items={criteria} onChange={setCriteria} disabled={submitting} />
        </Field>
        <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--ink-secondary)]">
          <input
            type="checkbox"
            checked={autoRelay}
            onChange={(event) => setAutoRelay(event.target.checked)}
            disabled={submitting}
            className="h-4 w-4 accent-[var(--brand)]"
          />
          <span>上游验收通过后，自动唤醒下游「AI 来做」任务继续执行</span>
        </label>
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
  nonMemberIds,
  skills = [],
  onClose,
  onCreate,
}: {
  users: CollabUserOption[];
  nonMemberIds?: ReadonlySet<string>;
  skills?: SkillOption[];
  onClose: () => void;
  onCreate: (payload: TaskCreatePayload) => Promise<boolean>;
}) {
  const [title, setTitle] = useState("");
  const [stepCode, setStepCode] = useState("");
  const [skillId, setSkillId] = useState("");
  const [executorKind, setExecutorKind] = useState<TaskExecutorKind>("human");
  const [outputFormat, setOutputFormat] = useState<TaskOutputFormat>("html");
  const [description, setDescription] = useState("");
  const [assigneeIds, setAssigneeIds] = useState<string[]>([]);
  const [priority, setPriority] = useState<TaskPriority>("medium");
  const [status, setStatus] = useState<TaskStatus>("todo");
  const [dueValue, setDueValue] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const skillOptions = [
    { value: "", label: "不挂载技能" },
    ...skills.map((skill) => ({ value: skill.id, label: skill.name, hint: skill.hint })),
  ];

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
        step_code: stepCode.trim() || null,
        skill_package_id: skillId || null,
        executor_kind: executorKind,
        output_format: outputFormat,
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
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-[110px_1fr]">
          <Field label="步骤编号">
            <Input value={stepCode} onChange={(event) => setStepCode(event.target.value)} maxLength={24} placeholder="如 2a" disabled={submitting} />
          </Field>
          <Field label="任务名称">
            <Input value={title} onChange={(event) => setTitle(event.target.value)} maxLength={240} placeholder="例如：完成权限矩阵与安全评审" disabled={submitting} autoFocus required />
          </Field>
        </div>
        <Field label="任务说明">
          <Textarea value={description} onChange={(event) => setDescription(event.target.value)} rows={2} placeholder="交付标准或注意事项（可选）" disabled={submitting} />
        </Field>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label="谁来做">
            <MenuSelect
              label="选择任务执行方式"
              value={executorKind}
              onChange={(value) => setExecutorKind(value as TaskExecutorKind)}
              options={EXECUTOR_VALUES.map((value) => ({ value, label: executorKindLabel(value) }))}
              className="h-9 w-full justify-between"
              menuWidth={240}
            />
          </Field>
          <Field label="成品格式（AI 执行时）">
            <MenuSelect
              label="选择交付产物格式"
              value={outputFormat}
              onChange={(value) => setOutputFormat(value as TaskOutputFormat)}
              options={OUTPUT_FORMAT_VALUES.map((value) => ({ value, label: outputFormatLabel(value) }))}
              className="h-9 w-full justify-between"
              menuWidth={220}
            />
          </Field>
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="space-y-1.5">
            <AssigneePicker users={users} value={assigneeIds} onChange={setAssigneeIds} nonMemberIds={nonMemberIds} disabled={submitting} />
            {nonMemberIds && assigneeIds.some((id) => nonMemberIds.has(id)) && (
              <p className="rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-[11px] leading-4 text-amber-900">
                所选同事中有非本项目成员（标有「待拉入」），点击创建时将顺带拉入本项目并授予协作者权限。
              </p>
            )}
          </div>
          <Field label="+ Skill（可选挂载已发布技能）">
            <MenuSelect
              label="选择任务挂载技能"
              value={skillId}
              onChange={setSkillId}
              options={skillOptions}
              className="h-9 w-full justify-between"
              menuWidth={260}
            />
          </Field>
        </div>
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
