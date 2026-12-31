"use client";
import React from "react";
import { Bell, FileText, Lightbulb, MessageCircle, Sparkles } from "lucide-react";
import { Badge, Button, cn } from "@/components/ui";
import type { WorkspaceFeedEntry } from "@/components/shell/workspaceFeed";
const KIND_ICON = { notification: Bell, governance: FileText, insight: Sparkles, draft: Lightbulb } as const;
const SEVERITY_TONE: Record<string, string> = { high: "red", warning: "amber", info: "gray", none: "gray" };
const SEVERITY_LABEL: Record<string, string> = { high: "高优先级", warning: "需关注" };
function formatTime(value?: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
}
type WorkspaceFeedCardProps = {
  entry: WorkspaceFeedEntry;
  activeContext?: boolean;
  onChat: (entry: WorkspaceFeedEntry) => void;
  onOpenSource?: (entry: WorkspaceFeedEntry) => void;
};
export function WorkspaceFeedCard({ entry, activeContext = false, onChat, onOpenSource }: WorkspaceFeedCardProps) {
  const Icon = KIND_ICON[entry.kind];
  const severity = entry.severity && entry.severity !== "info" && entry.severity !== "none" ? entry.severity : null;
  const canOpenSource = Boolean(onOpenSource) && entry.kind !== "draft" && Boolean(entry.notification || entry.drawerId);
  return (
    <article className={cn("ui-row group flex gap-3 px-3 py-3.5", activeContext && "bg-[#0071e3]/[0.06]")}>
      <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[#f3f4f5] text-[#111112]">
        <Icon className="h-[18px] w-[18px]" strokeWidth={1.75} aria-hidden="true" />
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <h3 className="text-[15px] font-semibold leading-6 tracking-tight text-[#111112]">{entry.title}</h3>
          {severity && (
            <Badge tone={SEVERITY_TONE[severity] || "gray"} className="text-[11px]"> {SEVERITY_LABEL[severity] || severity} </Badge>
          )}
          {entry.drawerName && <span className="ui-chip">{entry.drawerName}</span>}
          <span className="ml-auto shrink-0 text-[11px] tabular-nums text-[#8e8e93]">{formatTime(entry.createdAt)}</span>
        </div>
        <p className="mt-1 line-clamp-[5] whitespace-pre-line break-words text-[13px] leading-6 text-[#666668]">{entry.body}</p>
        <div className="mt-2.5 flex flex-wrap items-center gap-2">
          <span className="text-[11px] text-[#8e8e93]">{entry.sourceLabel}</span>
          <div className="ml-auto flex items-center gap-1 transition-opacity sm:opacity-0 sm:group-hover:opacity-100 sm:group-focus-within:opacity-100">
            {canOpenSource && (
              <Button variant="ghost" size="xs" onClick={() => onOpenSource?.(entry)}> 查看来源 </Button>
            )}
            <Button variant="soft" size="xs" icon={<MessageCircle className="h-3.5 w-3.5" />} onClick={() => onChat(entry)}> 聊一聊 </Button>
          </div>
        </div>
      </div>
    </article>
  );
}
