"use client";
import React, { useState } from "react";
import { PenLine } from "lucide-react";
import { Button, Input, Textarea, useToast } from "@/components/ui";
import { createLocalPost, type LocalWorkspacePost } from "@/components/shell/workspaceFeed";
type WorkspacePublishBoxProps = {
  scope: "idea" | "feed";
  author: string;
  placeholderTitle: string;
  placeholderBody: string;
  onPublished: (post: LocalWorkspacePost) => void;
};
export function WorkspacePublishBox({ scope, author, placeholderTitle, placeholderBody, onPublished }: WorkspacePublishBoxProps) {
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const label = scope === "idea" ? "发布灵感" : "发布动态";
  const close = () => {
    setOpen(false);
    setTitle("");
    setBody("");
  };
  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    const t = title.trim();
    const b = body.trim();
    if (!t || !b) {
      toast.error("请填写标题和正文");
      return;
    }
    // 本地草稿只写入浏览器 localStorage，不伪造后端发布成功
    const post = createLocalPost({ scope, title: t, body: b, author });
    onPublished(post);
    toast.success("已保存为本地草稿");
    close();
  };
  if (!open) {
    return (
      <button type="button" onClick={() => setOpen(true)} className="ui-press flex h-12 w-full items-center gap-2.5 rounded-full border border-black/[0.07] bg-white px-4 text-left text-[13px] text-[#8e8e93] transition hover:border-black/[0.14] hover:text-[#1d1d1f]" >
        <PenLine className="h-4 w-4 shrink-0 text-[#0071e3]" aria-hidden="true" />
        {label}…
      </button>
    );
  }
  return (
    <form onSubmit={submit} className="space-y-3 rounded-[22px] border border-black/[0.08] bg-white p-4 shadow-[var(--shadow-pill)]">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-[#111112]">{label}</h3>
        <span className="rounded-full bg-amber-500/12 px-2.5 py-0.5 text-[11px] font-medium text-amber-800">本地草稿</span>
      </div>
      <Input value={title} onChange={(event) => setTitle(event.target.value)} placeholder={placeholderTitle} maxLength={80} aria-label={`${label}标题`} autoFocus />
      <Textarea value={body} onChange={(event) => setBody(event.target.value)} placeholder={placeholderBody} rows={4} maxLength={2000} aria-label={`${label}正文`} />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-[11px] leading-5 text-[#8e8e93]">仅保存在当前浏览器，其他人暂时看不到。</p>
        <div className="flex items-center gap-2">
          <Button variant="ghost" size="sm" onClick={close}> 取消 </Button>
          <Button type="submit" size="sm" disabled={!title.trim() || !body.trim()}> 保存 </Button>
        </div>
      </div>
    </form>
  );
}
