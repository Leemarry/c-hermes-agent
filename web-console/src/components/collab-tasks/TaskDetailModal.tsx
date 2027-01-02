"use client";
import React, { useMemo, useState } from "react";
import { Check, ExternalLink, FileText, LockOpen, Pencil, Play, Plus, RotateCcw, Square, Trash2, Wrench, X } from "lucide-react";
import { AiMark, Badge, Button, CloseButton, Field, Input, MenuSelect, Modal, Textarea } from "@/components/ui";
import type {
  CollabTask,
  CollabUserOption,
  TaskDeliverableSubmitPayload,
  TaskEdge,
  TaskExecutorKind,
  TaskOutputFormat,
  TaskPriority,
  TaskReviewAction,
  TaskStatus,
  TaskUpdatePayload,
} from "@/lib/collab-tasks-api";
import type { HarnessRunSummary } from "@/lib/space-chat-api";
import { AssigneePicker } from "./AssigneePicker";
import type { SkillOption } from "./TaskCreateModals";
import {
  TASK_STATUS_ORDER,
  checkDependency,
  executorKindLabel,
  formatAssigneeNames,
  formatDateTime,
  fromDateTimeLocalValue,
  outputFormatLabel,
  taskAssigneeIds,
  taskPriorityBadgeTone,
  taskPriorityLabel,
  taskStatusBadgeTone,
  taskStatusLabel,
  toDateTimeLocalValue,
} from "./collabTasksLogic";

const PRIORITY_VALUES: TaskPriority[] = ["low", "medium", "high", "urgent"];
const EXECUTOR_VALUES: TaskExecutorKind[] = ["cloud_ai", "ai_assist", "human"];
const OUTPUT_FORMAT_VALUES: TaskOutputFormat[] = ["html", "docx", "xlsx", "pdf", "pptx", "xmind", "md", "txt", "svg", "png"];

function sameIds(a: ReadonlyArray<string>, b: ReadonlyArray<string>): boolean {
  return a.length === b.length && a.every((value, index) => value === b[index]);
}

/**
 * 任务详情弹窗：查看完整信息与前后置依赖；有编辑权限时直接改标题 / 说明 / 状态 / 优先级 / 多负责人 / 截止时间，
 * 可删除任务（二次确认）并增删前置 / 后续依赖。所有写操作都走真实 Kernel 接口，失败由外层如实提示并回滚。
 */
export function TaskDetailModal({
  task,
  tasks,
  edges,
  users,
  skills = [],
  unlocked,
  canEdit = false,
  activeRun = null,
  onClose,
  onUpdate,
  onDelete,
  onAddEdge,
  onDeleteEdge,
  onTriggerAiRun,
  onCancelAiRun,
  onSubmitDeliverable,
  onReviewTask,
  onPreviewDeliverable,
}: {
  task: CollabTask;
  tasks: CollabTask[];
  edges: TaskEdge[];
  users: CollabUserOption[];
  skills?: SkillOption[];
  unlocked: boolean;
  /** 有编辑权限且目标未归档时才展示编辑 / 删除 / 依赖增删入口（后端仍会独立校验 ACL 与归档状态）。 */
  canEdit?: boolean;
  activeRun?: HarnessRunSummary | null;
  onClose: () => void;
  onUpdate?: (taskId: string, payload: TaskUpdatePayload) => Promise<boolean>;
  onDelete?: (taskId: string) => Promise<boolean>;
  onAddEdge?: (fromTaskId: string, toTaskId: string) => Promise<boolean>;
  onDeleteEdge?: (edgeId: string) => Promise<boolean>;
  onTriggerAiRun?: (taskId: string, outputFormat?: TaskOutputFormat) => Promise<boolean>;
  onCancelAiRun?: (runId: string) => Promise<boolean>;
  onSubmitDeliverable?: (taskId: string, payload: TaskDeliverableSubmitPayload) => Promise<boolean>;
  onReviewTask?: (taskId: string, action: TaskReviewAction, note?: string) => Promise<boolean>;
  onPreviewDeliverable?: (assetId: string, title?: string | null) => void;
}) {
  const taskById = useMemo(() => new Map(tasks.map((item) => [item.id, item])), [tasks]);
  const userById = useMemo(() => new Map(users.map((user) => [user.id, user])), [users]);
  const assigneeIds = taskAssigneeIds(task);

  const upstreamEdges = useMemo(() => edges.filter((edge) => edge.to_task_id === task.id), [edges, task.id]);
  const downstreamEdges = useMemo(() => edges.filter((edge) => edge.from_task_id === task.id), [edges, task.id]);
  const upstream = useMemo(
    () => upstreamEdges.map((edge) => ({ edge, target: taskById.get(edge.from_task_id) })).filter((item): item is { edge: TaskEdge; target: CollabTask } => Boolean(item.target)),
    [upstreamEdges, taskById],
  );
  const downstream = useMemo(
    () => downstreamEdges.map((edge) => ({ edge, target: taskById.get(edge.to_task_id) })).filter((item): item is { edge: TaskEdge; target: CollabTask } => Boolean(item.target)),
    [downstreamEdges, taskById],
  );

  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(task.title);
  const [stepCode, setStepCode] = useState(task.step_code ?? "");
  const [skillId, setSkillId] = useState(task.skill_package_id ?? "");
  const [executorKind, setExecutorKind] = useState<TaskExecutorKind>(task.executor_kind ?? "human");
  const [outputFormat, setOutputFormat] = useState<TaskOutputFormat>(task.output_format ?? "html");
  const [description, setDescription] = useState(task.description ?? "");
  const [status, setStatus] = useState<TaskStatus>(task.status);
  const [priority, setPriority] = useState<TaskPriority>(task.priority);
  const [editAssigneeIds, setEditAssigneeIds] = useState<string[]>(assigneeIds);
  const [dueValue, setDueValue] = useState(() => toDateTimeLocalValue(task.due_at));
  const [saving, setSaving] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [relationBusy, setRelationBusy] = useState(false);
  const [aiBusy, setAiBusy] = useState(false);
  const [showDeliverForm, setShowDeliverForm] = useState(false);
  const [deliverNote, setDeliverNote] = useState(task.deliverable_note ?? "");
  const [deliverLink, setDeliverLink] = useState(task.deliverable_link ?? "");
  const [deliverBusy, setDeliverBusy] = useState(false);
  const [showRejectBox, setShowRejectBox] = useState(false);
  const [rejectNote, setRejectNote] = useState("");
  const [reviewBusy, setReviewBusy] = useState(false);

  const canEditBasics = canEdit && Boolean(onUpdate);
  const canDelete = canEdit && Boolean(onDelete);
  const canEditRelations = canEdit && Boolean(onAddEdge) && Boolean(onDeleteEdge);

  const startEdit = () => {
    setTitle(task.title);
    setStepCode(task.step_code ?? "");
    setSkillId(task.skill_package_id ?? "");
    setExecutorKind(task.executor_kind ?? "human");
    setOutputFormat(task.output_format ?? "html");
    setDescription(task.description ?? "");
    setStatus(task.status);
    setPriority(task.priority);
    setEditAssigneeIds(taskAssigneeIds(task));
    setDueValue(toDateTimeLocalValue(task.due_at));
    setConfirmDelete(false);
    setEditing(true);
  };

  const cancelEdit = () => {
    if (saving) return;
    setEditing(false);
    setConfirmDelete(false);
  };

  const submitEdit = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = title.trim();
    if (!trimmed || saving || !onUpdate) return;
    const payload: TaskUpdatePayload = {};
    if (trimmed !== task.title) payload.title = trimmed;
    if (description.trim() !== (task.description ?? "")) payload.description = description.trim();
    if (status !== task.status) payload.status = status;
    if (priority !== task.priority) payload.priority = priority;
    if (dueValue !== toDateTimeLocalValue(task.due_at)) payload.due_at = fromDateTimeLocalValue(dueValue);
    if (stepCode.trim() !== (task.step_code ?? "")) payload.step_code = stepCode.trim() || null;
    if ((skillId || null) !== (task.skill_package_id ?? null)) payload.skill_package_id = skillId || null;
    if (executorKind !== (task.executor_kind ?? "human")) payload.executor_kind = executorKind;
    if (outputFormat !== (task.output_format ?? "html")) payload.output_format = outputFormat;
    if (!sameIds(editAssigneeIds, assigneeIds)) payload.assignee_user_ids = editAssigneeIds;
    if (Object.keys(payload).length === 0) {
      setEditing(false);
      return;
    }
    setSaving(true);
    try {
      const ok = await onUpdate(task.id, payload);
      if (ok) setEditing(false);
    } finally {
      setSaving(false);
    }
  };

  const submitDelete = async () => {
    if (deleting || !onDelete) return;
    setDeleting(true);
    try {
      const ok = await onDelete(task.id);
      // 删除成功后由外层关闭弹窗并刷新任务图；失败则留在弹窗里，可重试或取消。
      if (!ok) setDeleting(false);
    } catch {
      setDeleting(false);
    }
  };

  const addRelation = async (fromTaskId: string, toTaskId: string) => {
    if (!onAddEdge || relationBusy || !fromTaskId || !toTaskId) return;
    setRelationBusy(true);
    try {
      await onAddEdge(fromTaskId, toTaskId);
    } finally {
      setRelationBusy(false);
    }
  };

  const removeRelation = async (edgeId: string) => {
    if (!onDeleteEdge || relationBusy) return;
    setRelationBusy(true);
    try {
      await onDeleteEdge(edgeId);
    } finally {
      setRelationBusy(false);
    }
  };

  const linkedPredecessorIds = new Set(upstream.map((item) => item.target.id));
  const linkedSuccessorIds = new Set(downstream.map((item) => item.target.id));
  const predecessorOptions = [
    { value: "", label: "添加前置任务…" },
    ...tasks
      .filter((item) => item.id !== task.id && !linkedPredecessorIds.has(item.id) && checkDependency(edges, item.id, task.id).ok)
      .map((item) => ({ value: item.id, label: item.title, hint: taskStatusLabel(item.status) })),
  ];
  const successorOptions = [
    { value: "", label: "添加后续任务…" },
    ...tasks
      .filter((item) => item.id !== task.id && !linkedSuccessorIds.has(item.id) && checkDependency(edges, task.id, item.id).ok)
      .map((item) => ({ value: item.id, label: item.title, hint: taskStatusLabel(item.status) })),
  ];

  const renderRelationList = (
    titleText: string,
    items: Array<{ edge: TaskEdge; target: CollabTask }>,
    direction: "upstream" | "downstream",
    addOptions: Array<{ value: string; label: string; hint?: string }>,
  ) => (
    <div className="contents">
      <dt className="text-[var(--ink-tertiary)]">{titleText}</dt>
      <dd className="mt-1 space-y-1.5">
        {items.length === 0 ? (
          <span className="text-[var(--ink-tertiary)]">无</span>
        ) : (
          <ul className="space-y-1">
            {items.map(({ edge, target }) => (
              <li key={edge.id} className="flex items-center justify-between gap-2 rounded-[10px] bg-[var(--fill-subtle)] px-2.5 py-1.5">
                <span className="min-w-0 truncate text-[13px] text-[var(--ink-primary)]">{target.title}</span>
                <span className="flex shrink-0 items-center gap-1.5">
                  <span className="text-[11px] text-[var(--ink-tertiary)]">{taskStatusLabel(target.status)}</span>
                  {canEditRelations && (
                    <button
                      type="button"
                      disabled={relationBusy}
                      aria-label={`移除${titleText}「${target.title}」`}
                      title="移除依赖"
                      className="ui-icon-btn h-7 w-7 disabled:opacity-40"
                      onClick={() => void removeRelation(edge.id)}
                    >
                      <X className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
                    </button>
                  )}
                </span>
              </li>
            ))}
          </ul>
        )}
        {canEditRelations && (
          <MenuSelect
            label={`${titleText}：选择要新增的任务`}
            value=""
            onChange={(value) => {
              if (!value) return;
              if (direction === "upstream") void addRelation(value, task.id);
              else void addRelation(task.id, value);
            }}
            options={addOptions}
            icon={Plus}
            className="h-8 w-full justify-between text-xs"
            menuWidth={280}
          />
        )}
      </dd>
    </div>
  );

  const skillOptions = [
    { value: "", label: "不挂载技能" },
    ...skills.map((skill) => ({ value: skill.id, label: skill.name, hint: skill.hint })),
  ];
  const resolvedSkillLabel = task.skill_name || skills.find((s) => s.id === task.skill_package_id)?.name || null;

  return (
    <Modal label="任务详情" className="max-h-[calc(100vh-2rem)] max-w-xl overflow-y-auto p-5" onClose={() => { if (!saving && !deleting) onClose(); }}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="flex items-center gap-2 text-base font-semibold leading-6 text-[var(--ink-primary)]">
            {!editing && task.step_code && (
              <span className="inline-flex h-5 shrink-0 items-center rounded-full bg-[var(--brand)] px-2 text-[11px] font-semibold tabular-nums text-white">
                {task.step_code}
              </span>
            )}
            <span className="min-w-0 truncate">{editing ? "编辑任务" : task.title}</span>
          </h3>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
            <Badge tone={taskStatusBadgeTone(task.status)}>{taskStatusLabel(task.status)}</Badge>
            <Badge tone={taskPriorityBadgeTone(task.priority)}>{taskPriorityLabel(task.priority)}优先</Badge>
            {resolvedSkillLabel && (
              <Badge tone="blue">
                <Wrench className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
                {resolvedSkillLabel}
              </Badge>
            )}
            {unlocked && (
              <Badge tone="blue">
                <LockOpen className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
                已解锁
              </Badge>
            )}
            {task.source_kind === "ai_breakdown" && <span className="text-[11px] text-[var(--ink-tertiary)]">AI 拆解</span>}
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {!editing && canEditBasics && (
            <Button variant="outline" size="xs" icon={<Pencil className="h-3.5 w-3.5" strokeWidth={1.75} />} onClick={startEdit}>
              编辑
            </Button>
          )}
          {!editing && canDelete && !confirmDelete && (
            <Button
              variant="danger-outline"
              size="xs"
              icon={<Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} />}
              onClick={() => setConfirmDelete(true)}
            >
              删除
            </Button>
          )}
          <CloseButton onClick={onClose} disabled={saving || deleting} />
        </div>
      </div>

      {editing ? (
        <form onSubmit={submitEdit} className="mt-4 space-y-3.5">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-[110px_1fr]">
            <Field label="步骤编号">
              <Input value={stepCode} onChange={(event) => setStepCode(event.target.value)} maxLength={24} placeholder="如 2a" disabled={saving} />
            </Field>
            <Field label="任务名称">
              <Input value={title} onChange={(event) => setTitle(event.target.value)} maxLength={240} disabled={saving} autoFocus required />
            </Field>
          </div>
          <Field label="任务说明">
            <Textarea value={description} onChange={(event) => setDescription(event.target.value)} rows={3} placeholder="交付标准或注意事项（可选）" disabled={saving} />
          </Field>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <Field label="状态">
              <MenuSelect
                label="选择任务状态"
                value={status}
                onChange={(value) => setStatus(value as TaskStatus)}
                options={TASK_STATUS_ORDER.map((value) => ({ value, label: taskStatusLabel(value) }))}
                className="h-9 w-full justify-between"
                menuWidth={180}
              />
            </Field>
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
            <Field label="截止时间（可选）">
              <Input type="datetime-local" value={dueValue} onChange={(event) => setDueValue(event.target.value)} disabled={saving} />
            </Field>
          </div>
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
            <Field label="成品格式">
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
            <AssigneePicker users={users} value={editAssigneeIds} onChange={setEditAssigneeIds} disabled={saving} />
            <Field label="+ Skill（挂载技能）">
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
          {users.length === 0 && assigneeIds.length > 0 && (
            <p className="text-xs text-[var(--ink-tertiary)]">当前负责人：{formatAssigneeNames(assigneeIds, userById, 5)}（成员列表未加载，仍保留原负责人，保存不会清空）</p>
          )}
          <div className="flex items-center justify-end gap-2">
            <Button variant="ghost" size="sm" disabled={saving} onClick={cancelEdit}>
              取消
            </Button>
            <Button type="submit" variant="primary" size="sm" loading={saving} disabled={!title.trim()}>
              保存修改
            </Button>
          </div>
        </form>
      ) : (
        <>
          <p className="mt-3 whitespace-pre-wrap text-[13px] leading-6 text-[var(--ink-secondary)]">
            {task.description || "暂无说明"}
          </p>

          {/* W1：AI 执行入口（仅 cloud_ai / ai_assist 展示；human 不展示） */}
          {canEdit && (task.executor_kind === "cloud_ai" || task.executor_kind === "ai_assist") && (
            <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--line-soft)] bg-[var(--fill-subtle)]/60 px-3 py-2.5" data-testid="task-ai-exec-bar">
              <div className="flex min-w-0 items-center gap-2 text-xs">
                <AiMark className="h-4 w-4 shrink-0 text-[var(--brand)]" />
                <span className="font-medium text-[var(--ink-primary)]">{executorKindLabel(task.executor_kind)}</span>
                <span className="text-[11px] text-[var(--ink-tertiary)]">· {outputFormatLabel(task.output_format)}</span>
                {activeRun && (activeRun.status === "queued" || activeRun.status === "running") && (
                  <Badge tone={activeRun.status === "running" ? "blue" : "gray"}>
                    {activeRun.status === "queued" ? "排队中" : "AI 执行中"}
                  </Badge>
                )}
                {activeRun && activeRun.status === "failed" && <Badge tone="red">上次失败</Badge>}
              </div>
              <div className="flex shrink-0 items-center gap-1.5">
                {activeRun && (activeRun.status === "queued" || activeRun.status === "running") && onCancelAiRun ? (
                  <Button
                    variant="danger-outline"
                    size="xs"
                    loading={aiBusy}
                    icon={<Square className="h-3.5 w-3.5" strokeWidth={1.75} />}
                    onClick={async () => {
                      setAiBusy(true);
                      try { await onCancelAiRun(activeRun.id); } finally { setAiBusy(false); }
                    }}
                  >
                    停止
                  </Button>
                ) : onTriggerAiRun && task.status !== "done" ? (
                  <Button
                    variant="primary"
                    size="xs"
                    loading={aiBusy}
                    icon={activeRun?.status === "failed" ? <RotateCcw className="h-3.5 w-3.5" strokeWidth={1.75} /> : <Play className="h-3.5 w-3.5" strokeWidth={1.75} />}
                    onClick={async () => {
                      setAiBusy(true);
                      try { await onTriggerAiRun(task.id, task.output_format); } finally { setAiBusy(false); }
                    }}
                  >
                    {activeRun?.status === "failed"
                      ? "重试 AI 执行"
                      : task.executor_kind === "ai_assist"
                        ? "AI 先帮我准备"
                        : "让 AI 来做"}
                  </Button>
                ) : null}
              </div>
            </div>
          )}

          {/* W1：交付物区 */}
          <section className="mt-3 rounded-xl border border-[var(--line-soft)] bg-[var(--surface)] p-3" aria-label="任务交付物" data-testid="task-deliverable-section">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--ink-primary)]">
                <FileText className="h-3.5 w-3.5 text-[var(--brand)]" strokeWidth={1.75} aria-hidden="true" />
                交付物
              </span>
              {canEdit && onSubmitDeliverable && task.status !== "done" && (
                <Button variant="ghost" size="xs" onClick={() => { setDeliverNote(task.deliverable_note ?? ""); setDeliverLink(task.deliverable_link ?? ""); setShowDeliverForm((v) => !v); }}>
                  {showDeliverForm ? "收起" : "提交交付物"}
                </Button>
              )}
            </div>
            {task.deliverable_note || task.deliverable_asset_id || task.deliverable_link ? (
              <div className="mt-2 space-y-1.5 text-xs">
                {task.deliverable_note && <p className="whitespace-pre-wrap text-[var(--ink-secondary)]">{task.deliverable_note}</p>}
                <div className="flex flex-wrap items-center gap-2">
                  {task.deliverable_asset_id && (
                    <button
                      type="button"
                      data-testid="task-deliverable-preview-btn"
                      onClick={() => onPreviewDeliverable?.(task.deliverable_asset_id!, task.deliverable_asset_title)}
                      className="ui-press inline-flex items-center gap-1 rounded-lg border border-[var(--line)] bg-[var(--fill-subtle)] px-2.5 py-1 text-xs font-medium text-[var(--brand)] hover:bg-[var(--brand)]/10"
                    >
                      <FileText className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
                      {task.deliverable_asset_title || "查看空间成品文件"}
                    </button>
                  )}
                  {task.deliverable_link && /^https?:\/\//i.test(task.deliverable_link) && (
                    <a
                      href={task.deliverable_link}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 text-xs text-[var(--brand)] underline"
                    >
                      <ExternalLink className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
                      打开交付链接
                    </a>
                  )}
                </div>
              </div>
            ) : (
              <p className="mt-1.5 text-xs text-[var(--ink-tertiary)]">暂未提交交付物</p>
            )}
            {task.progress_note && (
              <p className="mt-1.5 text-[11px] text-[var(--ink-secondary)]">最新进展：{task.progress_note}</p>
            )}
            {showDeliverForm && onSubmitDeliverable && (
              <div className="mt-2.5 space-y-2 border-t border-[var(--line-soft)] pt-2.5">
                <Textarea value={deliverNote} onChange={(e) => setDeliverNote(e.target.value)} rows={2} placeholder="一句话说明交付内容（可选填交付链接）" disabled={deliverBusy} />
                <Input value={deliverLink} onChange={(e) => setDeliverLink(e.target.value)} placeholder="交付链接（可选，仅支持 http:// 或 https://）" disabled={deliverBusy} />
                <div className="flex justify-end gap-2">
                  <Button variant="ghost" size="xs" disabled={deliverBusy} onClick={() => setShowDeliverForm(false)}>取消</Button>
                  <Button
                    variant="primary"
                    size="xs"
                    loading={deliverBusy}
                    disabled={!deliverNote.trim() && !deliverLink.trim() && !task.deliverable_asset_id}
                    onClick={async () => {
                      setDeliverBusy(true);
                      try {
                        const ok = await onSubmitDeliverable(task.id, {
                          deliverable_note: deliverNote.trim(),
                          deliverable_link: deliverLink.trim() || null,
                        });
                        if (ok) setShowDeliverForm(false);
                      } finally { setDeliverBusy(false); }
                    }}
                  >
                    提交并转待确认
                  </Button>
                </div>
              </div>
            )}
          </section>

          {/* W1：验收区 */}
          {(task.review_note || (task.status === "waiting_approval" && canEdit && onReviewTask)) && (
            <section className="mt-3 rounded-xl border border-[var(--line-soft)] bg-[var(--fill-subtle)]/50 p-3" aria-label="任务验收" data-testid="task-review-section">
              {task.review_note && (
                <p className="text-xs text-[var(--ink-secondary)]">
                  <span className="font-medium text-[var(--ink-primary)]">上次验收意见：</span>
                  {task.review_note}
                </p>
              )}
              {task.status === "waiting_approval" && canEdit && onReviewTask && (
                <div className="mt-2 space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-xs font-medium text-[var(--ink-primary)]">负责人验收</span>
                    <div className="flex items-center gap-1.5">
                      <Button
                        variant="outline"
                        size="xs"
                        disabled={reviewBusy}
                        onClick={() => setShowRejectBox((v) => !v)}
                      >
                        打回修改
                      </Button>
                      <Button
                        variant="primary"
                        size="xs"
                        loading={reviewBusy}
                        icon={<Check className="h-3.5 w-3.5" strokeWidth={1.75} />}
                        onClick={async () => {
                          setReviewBusy(true);
                          try { await onReviewTask(task.id, "approve"); } finally { setReviewBusy(false); }
                        }}
                      >
                        通过
                      </Button>
                    </div>
                  </div>
                  {showRejectBox && (
                    <div className="space-y-2 pt-1">
                      <Textarea value={rejectNote} onChange={(e) => setRejectNote(e.target.value)} rows={2} placeholder="写清需要修改的地方（打回必填）" disabled={reviewBusy} />
                      <div className="flex justify-end gap-2">
                        <Button variant="ghost" size="xs" disabled={reviewBusy} onClick={() => setShowRejectBox(false)}>取消</Button>
                        <Button
                          variant="danger"
                          size="xs"
                          loading={reviewBusy}
                          disabled={!rejectNote.trim()}
                          onClick={async () => {
                            setReviewBusy(true);
                            try {
                              const ok = await onReviewTask(task.id, "reject", rejectNote.trim());
                              if (ok) { setRejectNote(""); setShowRejectBox(false); }
                            } finally { setReviewBusy(false); }
                          }}
                        >
                          确认打回
                        </Button>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </section>
          )}

          <dl className="mt-4 grid grid-cols-[76px_1fr] gap-x-3 gap-y-2.5 text-[13px]">
            <dt className="text-[var(--ink-tertiary)]">执行方式</dt>
            <dd className="text-[var(--ink-primary)]">{executorKindLabel(task.executor_kind)} · {outputFormatLabel(task.output_format)}</dd>
            <dt className="text-[var(--ink-tertiary)]">负责人</dt>
            <dd className="text-[var(--ink-primary)]">{formatAssigneeNames(assigneeIds, userById, 6)}</dd>
            <dt className="text-[var(--ink-tertiary)]">截止时间</dt>
            <dd className="tabular-nums text-[var(--ink-primary)]">{formatDateTime(task.due_at)}</dd>
            <dt className="text-[var(--ink-tertiary)]">来源</dt>
            <dd className="text-[var(--ink-primary)]">{task.source_kind === "ai_breakdown" ? "AI 拆解" : "手动创建"}</dd>
            <dt className="text-[var(--ink-tertiary)]">技能</dt>
            <dd className="flex flex-wrap items-center gap-2 text-[var(--ink-primary)]">
              {resolvedSkillLabel ? (
                <span className="inline-flex items-center gap-1 rounded-full bg-[var(--brand)]/10 px-2.5 py-0.5 text-xs font-medium text-[var(--brand)]">
                  <Wrench className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
                  {resolvedSkillLabel}
                </span>
              ) : (
                <span className="text-[var(--ink-tertiary)]">未挂载</span>
              )}
              {canEditBasics && skills.length > 0 && (
                <Button variant="ghost" size="xs" onClick={startEdit}>
                  {resolvedSkillLabel ? "更换 Skill" : "+ Skill"}
                </Button>
              )}
            </dd>
            {renderRelationList("前置任务", upstream, "upstream", predecessorOptions)}
            {renderRelationList("后续任务", downstream, "downstream", successorOptions)}
          </dl>

          {confirmDelete && (
            <div role="alertdialog" aria-label="确认删除任务" className="mt-4 rounded-xl border border-[color-mix(in_srgb,var(--danger)_35%,var(--line))] bg-[color-mix(in_srgb,var(--danger)_6%,var(--surface))] p-3.5 text-xs leading-5">
              <p className="font-medium text-[var(--ink-primary)]">确认删除「{task.title}」？</p>
              <p className="mt-1 text-[var(--ink-secondary)]">删除后任务及其前后置依赖会一并解除，无法恢复。</p>
              <div className="mt-3 flex flex-wrap items-center justify-end gap-2">
                <Button variant="ghost" size="sm" disabled={deleting} onClick={() => setConfirmDelete(false)}>
                  取消
                </Button>
                <Button variant="danger" size="sm" loading={deleting} onClick={() => void submitDelete()}>
                  确认删除
                </Button>
              </div>
            </div>
          )}
        </>
      )}
    </Modal>
  );
}
