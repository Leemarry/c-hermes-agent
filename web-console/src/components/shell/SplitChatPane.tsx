"use client";
import React from "react";
import { ArrowLeft } from "lucide-react";
import { AiMark } from "@/components/ui";
import { ChatPanel } from "@/components/ChatPanel";
import type { Drawer } from "@/lib/types";
export type SplitChatContext = {
  id: string;
  title: string;
  summary?: string;
};
type SplitChatPaneProps = {
  token: string;
  accessibleDrawers: Drawer[];
  discoverableDrawers: Drawer[];
  onApplyDrawer: (drawer: Drawer) => void;
  onOpenAssistants: () => void;
  onOpenModelsAdmin?: () => void;
  onCreateDrawer: () => void;
  onOpenDrawer?: (drawerId: string) => void;
  context: SplitChatContext | null;
  onClearContext: () => void;
  onCollapse: () => void;
  /** 无引用上下文时的面板标题（默认「新会话」）；如概览页问助手传「问助手」 */
  title?: string;
  /** 收起按钮的无障碍文案与提示 */
  collapseLabel?: string;
};
/** 双栏左排会话区：引用条目发起新会话，复用 ChatPanel embedded 形态。 */
export function SplitChatPane({
  token, accessibleDrawers, discoverableDrawers, onApplyDrawer, onOpenAssistants, onOpenModelsAdmin,
  onCreateDrawer, onOpenDrawer, context, onClearContext, onCollapse, title = "新会话", collapseLabel = "返回消息流",
}: SplitChatPaneProps) {
  return (
    <div className="flex h-full min-h-0 flex-col bg-[#fcfcfc]">
      <div className="flex h-12 shrink-0 items-center gap-2 px-3">
        <button type="button" onClick={onCollapse} aria-label={collapseLabel} title={collapseLabel} className="ui-icon-btn h-8 w-8">
          <ArrowLeft className="h-4 w-4" strokeWidth={1.75} />
        </button>
        <span className="flex min-w-0 flex-1 items-center gap-1.5 text-[13px] font-semibold text-[var(--ink-primary)]">
          <AiMark className="h-3.5 w-3.5 text-[var(--brand)]" />
          <span className="truncate">{context ? "关于这条内容的对话" : title}</span>
        </span>
        <span className="inline-flex shrink-0 items-center gap-1.5 text-[11px] text-[var(--ink-tertiary)]">
          <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" aria-hidden="true" /> 在线
        </span>
      </div>
      <div className="min-h-0 flex-1">
        <ChatPanel
          token={token}
          variant="embedded"
          accessibleDrawers={accessibleDrawers}
          discoverableDrawers={discoverableDrawers}
          onApplyDrawer={onApplyDrawer}
          onOpenAssistants={onOpenAssistants}
          onOpenModelsAdmin={onOpenModelsAdmin}
          onCreateDrawer={onCreateDrawer}
          onOpenDrawer={onOpenDrawer}
          context={context}
          onClearContext={onClearContext}
        />
      </div>
    </div>
  );
}
