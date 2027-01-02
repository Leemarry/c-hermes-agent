"use client";
import React, { useMemo, useState } from "react";
import { FolderOpen, Save } from "lucide-react";
import { Button, CloseButton, Field, Input, Modal, Select, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import type { Drawer } from "@/lib/types";

export function SaveChatArtifactModal({
  token,
  content,
  defaultTitle,
  sessionId,
  messageId,
  accessibleDrawers,
  onClose,
  onSaved,
}: {
  token: string;
  content: string;
  defaultTitle?: string;
  sessionId?: string | null;
  messageId?: string | null;
  accessibleDrawers: Drawer[];
  onClose: () => void;
  onSaved?: (drawerId: string) => void;
}) {
  const toast = useToast();
  const writableDrawers = useMemo(
    () =>
      accessibleDrawers.filter(
        (d) =>
          d.drawer_type === "personal"
          || d.capabilities.includes("upload")
          || d.effective_role === "owner"
          || d.effective_role === "maintainer"
          || d.effective_role === "editor",
      ),
    [accessibleDrawers],
  );
  const personalDrawer = writableDrawers.find((d) => d.drawer_type === "personal") || writableDrawers[0] || null;
  const [targetDrawerId, setTargetDrawerId] = useState(personalDrawer?.id || "");
  const cleanDefaultName = (defaultTitle || "对话产物").replace(/[\\/:*?"<>|\r\n]+/g, "_").slice(0, 40) || "对话产物";
  const [format, setFormat] = useState<"md" | "docx" | "xlsx" | "pdf" | "pptx" | "xmind" | "html" | "txt">("md");
  const [filename, setFilename] = useState(`${cleanDefaultName}.md`);
  const [saving, setSaving] = useState(false);

  const FORMAT_OPTIONS: ReadonlyArray<{ value: typeof format; label: string; mime: string }> = [
    { value: "md", label: "Markdown (.md)", mime: "text/markdown" },
    { value: "docx", label: "Word 文档 (.docx)", mime: "application/vnd.openxmlformats-officedocument.wordprocessingml.document" },
    { value: "xlsx", label: "Excel 表格 (.xlsx)", mime: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" },
    { value: "pdf", label: "PDF 文档 (.pdf)", mime: "application/pdf" },
    { value: "pptx", label: "PPT 演示稿 (.pptx)", mime: "application/vnd.openxmlformats-officedocument.presentationml.presentation" },
    { value: "xmind", label: "XMind 思维导图 (.xmind)", mime: "application/vnd.xmind.workbook" },
    { value: "html", label: "网页报告 (.html)", mime: "text/html" },
    { value: "txt", label: "纯文本 (.txt)", mime: "text/plain" },
  ];

  const handleFormatChange = (next: typeof format) => {
    setFormat(next);
    setFilename((prev) => {
      const stem = prev.replace(/\.[^.]+$/, "").trim() || cleanDefaultName;
      return `${stem}.${next}`;
    });
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!targetDrawerId || !filename.trim() || saving) return;
    setSaving(true);
    try {
      const activeMime = FORMAT_OPTIONS.find((item) => item.value === format)?.mime || "text/markdown";
      const res = await api.saveChatArtifactToDrawer(token, {
        drawer_id: targetDrawerId,
        filename: filename.trim(),
        content,
        mime_type: activeMime,
        session_id: sessionId || null,
        message_id: messageId || null,
      });
      toast.success(`已保存到【${res.drawer_name}】：${res.title}`);
      onSaved?.(res.drawer_id);
      onClose();
    } catch (err) {
      toast.error((err as Error).message || "保存产物失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal label="保存对话产物到空间" className="max-w-md rounded-2xl bg-white p-5" onClose={() => { if (!saving) onClose(); }}>
      <form onSubmit={handleSave} className="space-y-4">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <span className="flex h-8 w-8 items-center justify-center rounded-full bg-[#0071e3]/10 text-[#0071e3]">
              <FolderOpen className="h-4 w-4" strokeWidth={1.75} />
            </span>
            <div>
              <h3 className="text-sm font-semibold text-[#111112]">保存到云盘或协作项目</h3>
              <p className="text-xs text-[#6e6e73]">产物将保留来源血缘，按目标空间权限归档</p>
            </div>
          </div>
          <CloseButton onClick={onClose} disabled={saving} />
        </div>
        {writableDrawers.length === 0 ? (
          <p className="rounded-xl bg-amber-50 p-3 text-xs text-amber-800">当前没有可写入的空间，请先获得空间编辑权限。</p>
        ) : (
          <>
            <Field label="成品格式">
              <Select value={format} onChange={(e) => handleFormatChange(e.target.value as typeof format)} disabled={saving}>
                {FORMAT_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>{opt.label}</option>
                ))}
              </Select>
            </Field>
            <Field label="文件名">
              <Input value={filename} onChange={(e) => setFilename(e.target.value)} disabled={saving} maxLength={120} required autoFocus />
            </Field>
            <Field label="保存到哪个空间">
              <Select value={targetDrawerId} onChange={(e) => setTargetDrawerId(e.target.value)} disabled={saving}>
                {writableDrawers.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.drawer_type === "personal" ? "我的个人盘" : d.drawer_type === "collab" ? "协作项目" : "公共/部门盘"} · {d.name}
                  </option>
                ))}
              </Select>
            </Field>
            <div className="flex justify-end gap-2 pt-1">
              <Button type="button" variant="outline" size="sm" onClick={onClose} disabled={saving}>取消</Button>
              <Button type="submit" size="sm" loading={saving} icon={<Save className="h-3.5 w-3.5" />}>
                {saving ? "保存中…" : "确认保存"}
              </Button>
            </div>
          </>
        )}
      </form>
    </Modal>
  );
}
