"use client";
import React, { useState } from "react";
import { BookmarkPlus, FileStack, Play, Trash2 } from "lucide-react";
import { Badge, Button, CloseButton, Field, Input, Modal, Textarea } from "@/components/ui";
import type { CollabFlowTemplate, FlowTemplateApplyPayload } from "@/lib/collab-tasks-api";

export const MAX_SPACE_TEMPLATES = 5;

export interface FlowTemplateEmptyCardsProps {
  templates: CollabFlowTemplate[];
  canEdit: boolean;
  onApply: (templateId: string, payload: FlowTemplateApplyPayload) => Promise<boolean>;
}

/** 空态「套模板开工」卡片 + 预填可改草稿弹窗。 */
export function FlowTemplateEmptyCards({ templates, canEdit, onApply }: FlowTemplateEmptyCardsProps) {
  const [selected, setSelected] = useState<CollabFlowTemplate | null>(null);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [autoRelay, setAutoRelay] = useState(true);
  const [busy, setBusy] = useState(false);

  if (templates.length === 0) return null;

  const openDraft = (tpl: CollabFlowTemplate) => {
    setSelected(tpl);
    setTitle(tpl.name);
    setDescription(tpl.note || "");
    setAutoRelay(true);
  };

  return (
    <div className="mt-4 w-full max-w-2xl space-y-2.5 text-left" data-testid="flow-template-empty-cards">
      <div className="flex items-center justify-between text-xs text-[var(--ink-secondary)]">
        <span className="inline-flex items-center gap-1.5 font-medium text-[var(--ink-primary)]">
          <FileStack className="h-3.5 w-3.5 text-[var(--brand)]" strokeWidth={1.75} aria-hidden="true" />
          或直接套模板开工
        </span>
        <span className="text-[11px] tabular-nums text-[var(--ink-tertiary)]">{templates.length}/{MAX_SPACE_TEMPLATES}</span>
      </div>
      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
        {templates.slice(0, 4).map((tpl) => (
          <article key={tpl.id} className="rounded-xl border border-[var(--line-soft)] bg-[var(--surface)] p-3">
            <div className="flex items-center justify-between gap-2">
              <h4 className="truncate text-sm font-semibold text-[var(--ink-primary)]">{tpl.name}</h4>
              <Badge tone={tpl.origin === "builtin" ? "blue" : "gray"}>{tpl.origin === "builtin" ? "内置" : "已保存"}</Badge>
            </div>
            <p className="mt-1 line-clamp-2 text-xs text-[var(--ink-secondary)]">{tpl.note || tpl.deliverable_shape || "预设目标与步骤草稿"}</p>
            <div className="mt-2.5 flex items-center justify-between gap-2 text-[11px] text-[var(--ink-tertiary)]">
              <span className="tabular-nums">{tpl.task_steps.length} 步 · 已用 {tpl.usage_count} 次</span>
              {canEdit && (
                <Button variant="outline" size="xs" icon={<Play className="h-3.5 w-3.5" strokeWidth={1.75} />} onClick={() => openDraft(tpl)}>
                  套用
                </Button>
              )}
            </div>
          </article>
        ))}
      </div>

      {selected && (
        <Modal label="套用流程模板" className="max-w-md p-5" onClose={() => { if (!busy) setSelected(null); }}>
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              if (!title.trim() || busy) return;
              setBusy(true);
              try {
                const ok = await onApply(selected.id, {
                  title: title.trim(),
                  description: description.trim(),
                  auto_relay_enabled: autoRelay,
                });
                if (ok) setSelected(null);
              } finally { setBusy(false); }
            }}
            className="space-y-3.5"
          >
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-base font-semibold text-[var(--ink-primary)]">套用模板「{selected.name}」</h3>
              <CloseButton onClick={() => setSelected(null)} disabled={busy} />
            </div>
            <Field label="目标名称">
              <Input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} disabled={busy} required autoFocus />
            </Field>
            <Field label="目标说明">
              <Textarea value={description} onChange={(e) => setDescription(e.target.value)} rows={2} disabled={busy} />
            </Field>
            <div className="rounded-lg bg-[var(--fill-subtle)] px-3 py-2 text-xs text-[var(--ink-secondary)]">
              将自动生成 {selected.task_steps.length} 条预设任务与依赖连线，创建后可自由增删改。
            </div>
            <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--ink-secondary)]">
              <input type="checkbox" checked={autoRelay} onChange={(e) => setAutoRelay(e.target.checked)} disabled={busy} className="h-4 w-4 accent-[var(--brand)]" />
              <span>开启自动接力（上游通过后自动唤醒下游 AI 任务）</span>
            </label>
            <div className="flex justify-end gap-2">
              <Button variant="ghost" size="sm" disabled={busy} onClick={() => setSelected(null)}>取消</Button>
              <Button type="submit" variant="primary" size="sm" loading={busy} disabled={!title.trim()}>创建目标与任务</Button>
            </div>
          </form>
        </Modal>
      )}
    </div>
  );
}

export interface SaveAsTemplateModalProps {
  goalTitle: string;
  templateCount: number;
  onClose: () => void;
  onSave: (name: string, note: string) => Promise<boolean>;
}

/** 将当前协作目标保存为空间流程模板（每空间最多 5 个）。 */
export function SaveAsTemplateModal({ goalTitle, templateCount, onClose, onSave }: SaveAsTemplateModalProps) {
  const [name, setName] = useState(goalTitle.slice(0, 60));
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const full = templateCount >= MAX_SPACE_TEMPLATES;

  return (
    <Modal label="存为流程模板" className="max-w-md p-5" onClose={() => { if (!busy) onClose(); }}>
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          if (!name.trim() || busy || full) return;
          setBusy(true);
          try {
            const ok = await onSave(name.trim(), note.trim());
            if (ok) onClose();
          } finally { setBusy(false); }
        }}
        className="space-y-3.5"
      >
        <div className="flex items-center justify-between gap-2">
          <h3 className="inline-flex items-center gap-1.5 text-base font-semibold text-[var(--ink-primary)]">
            <BookmarkPlus className="h-4 w-4 text-[var(--brand)]" strokeWidth={1.75} aria-hidden="true" />
            存为流程模板
          </h3>
          <CloseButton onClick={onClose} disabled={busy} />
        </div>
        <p className="text-xs text-[var(--ink-secondary)]">
          当前空间已有 <span className="font-semibold tabular-nums">{templateCount}/{MAX_SPACE_TEMPLATES}</span> 个模板。
          {full ? "已达上限，请先在「模板管理」中删除不用的模板。" : "保存后会记住当前目标的验收标准、任务步骤、执行方式与依赖结构。"}
        </p>
        <Field label="模板名称">
          <Input value={name} onChange={(e) => setName(e.target.value)} maxLength={120} disabled={busy || full} required autoFocus />
        </Field>
        <Field label="适用说明（可选）">
          <Textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} placeholder="写清什么场景适合套用这个模板" disabled={busy || full} />
        </Field>
        <div className="flex justify-end gap-2">
          <Button variant="ghost" size="sm" disabled={busy} onClick={onClose}>取消</Button>
          <Button type="submit" variant="primary" size="sm" loading={busy} disabled={full || !name.trim()}>保存模板</Button>
        </div>
      </form>
    </Modal>
  );
}

export interface ManageTemplatesModalProps {
  templates: CollabFlowTemplate[];
  canEdit: boolean;
  onClose: () => void;
  onApply: (templateId: string, payload: FlowTemplateApplyPayload) => Promise<boolean>;
  onDelete: (templateId: string) => Promise<boolean>;
}

/** 空间流程模板管理弹窗：套用、删除与上限展示。 */
export function ManageTemplatesModal({ templates, canEdit, onClose, onApply, onDelete }: ManageTemplatesModalProps) {
  const [busyId, setBusyId] = useState<string | null>(null);
  return (
    <Modal label="流程模板管理" className="max-w-lg p-5" onClose={onClose}>
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-base font-semibold text-[var(--ink-primary)]">
          空间流程模板（{templates.length}/{MAX_SPACE_TEMPLATES}）
        </h3>
        <CloseButton onClick={onClose} />
      </div>
      <div className="mt-3 space-y-2">
        {templates.length === 0 ? (
          <p className="py-6 text-center text-xs text-[var(--ink-tertiary)]">暂无流程模板</p>
        ) : (
          templates.map((tpl) => (
            <div key={tpl.id} className="flex items-center justify-between gap-3 rounded-xl border border-[var(--line-soft)] bg-[var(--fill-subtle)]/50 px-3 py-2.5">
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5">
                  <span className="truncate text-sm font-medium text-[var(--ink-primary)]">{tpl.name}</span>
                  <Badge tone={tpl.origin === "builtin" ? "blue" : "gray"}>{tpl.origin === "builtin" ? "内置" : "自定义"}</Badge>
                </div>
                <p className="mt-0.5 truncate text-xs text-[var(--ink-tertiary)]">
                  {tpl.task_steps.length} 步 · 已套用 {tpl.usage_count} 次{tpl.deliverable_shape ? ` · ${tpl.deliverable_shape}` : ""}
                </p>
              </div>
              {canEdit && (
                <div className="flex shrink-0 items-center gap-1.5">
                  <Button
                    variant="outline"
                    size="xs"
                    loading={busyId === tpl.id}
                    onClick={async () => {
                      setBusyId(tpl.id);
                      try {
                        const ok = await onApply(tpl.id, { title: tpl.name, auto_relay_enabled: true });
                        if (ok) onClose();
                      } finally { setBusyId(null); }
                    }}
                  >
                    套用
                  </Button>
                  <button
                    type="button"
                    aria-label={`删除模板 ${tpl.name}`}
                    disabled={busyId === tpl.id}
                    className="ui-icon-btn h-7 w-7 text-[var(--danger)]"
                    onClick={async () => {
                      setBusyId(tpl.id);
                      try { await onDelete(tpl.id); } finally { setBusyId(null); }
                    }}
                  >
                    <Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
                  </button>
                </div>
              )}
            </div>
          ))
        )}
      </div>
    </Modal>
  );
}
