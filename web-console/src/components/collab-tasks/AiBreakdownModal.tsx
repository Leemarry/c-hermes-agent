"use client";
import React, { useState } from "react";
import { AiMark, Button, CloseButton, Field, Modal, Textarea } from "@/components/ui";

/**
 * 任务页直接触发 AI 拆解的小弹窗：补充要求选填，提交后真实启动 Harness 运行，
 * 进度在任务页顶部由 RunProgressCard 展示；AI 先给出计划变更提案，用户确认后才会写入任务图。
 */
export function AiBreakdownModal({
  goalTitle,
  onClose,
  onStart,
}: {
  goalTitle?: string;
  onClose: () => void;
  onStart: (instruction: string) => Promise<boolean>;
}) {
  const [instruction, setInstruction] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (submitting) return;
    setSubmitting(true);
    try {
      const ok = await onStart(instruction.trim());
      if (ok) onClose();
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal label="AI 拆解任务" className="max-w-md p-5" onClose={() => { if (!submitting) onClose(); }}>
      <form onSubmit={submit} className="space-y-4">
        <div className="flex items-center justify-between">
          <h3 className="flex items-center gap-1.5 text-base font-semibold text-[var(--ink-primary)]">
            <AiMark className="h-4 w-4 shrink-0 text-[var(--brand)]" />
            让 AI 拆解任务
          </h3>
          <CloseButton onClick={onClose} disabled={submitting} />
        </div>
        <p className="text-xs leading-5 text-[var(--ink-secondary)]">
          AI 会读取{goalTitle ? `目标「${goalTitle}」` : "当前目标"}与已有任务，拆出可执行子任务和依赖，先给出计划变更提案；你确认后才会写入任务图。
        </p>
        <Field label="补充要求（可选）">
          <Textarea
            value={instruction}
            onChange={(event) => setInstruction(event.target.value)}
            rows={3}
            maxLength={500}
            placeholder="例如：先做权限与安全评审再排上线演练，两周内完成，每条任务都要有负责人。"
            disabled={submitting}
            autoFocus
          />
        </Field>
        <div className="flex items-center justify-end gap-2">
          <Button variant="ghost" size="sm" disabled={submitting} onClick={onClose}>
            取消
          </Button>
          <Button type="submit" variant="primary" size="sm" loading={submitting}>
            开始拆解
          </Button>
        </div>
      </form>
    </Modal>
  );
}
