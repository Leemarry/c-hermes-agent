"use client";
import React, { useCallback, useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { cn } from "@/components/ui";
export const SPLIT_STATE_KEY = "dh_split_open";
/** 分屏偏好：SSR 首帧固定为收起，挂载后再从 localStorage 读取，避免 Hydration 不一致。 */
export function useSplitState(): [boolean, (next: boolean) => void] {
  const [split, setSplit] = useState(false);
  useEffect(() => {
    try {
      setSplit(window.localStorage.getItem(SPLIT_STATE_KEY) === "1");
    } catch {
      /* localStorage 不可用时保持默认收起 */
    }
  }, []);
  const update = useCallback((next: boolean) => {
    setSplit(next);
    try {
      window.localStorage.setItem(SPLIT_STATE_KEY, next ? "1" : "0");
    } catch {
      /* ignore */
    }
  }, []);
  return [split, update];
}
/** <1280px 时左排会话以全屏页面滑入，portal 到 body，避免被父级布局裁切。 */
function useNarrowViewport(): boolean {
  const [narrow, setNarrow] = useState(false);
  useEffect(() => {
    const query = window.matchMedia("(max-width: 1279.98px)");
    const sync = () => setNarrow(query.matches);
    sync();
    query.addEventListener("change", sync);
    return () => query.removeEventListener("change", sync);
  }, []);
  return narrow;
}
type SplitWorkspaceShellProps = {
  split: boolean;
  onSplitChange: (next: boolean) => void;
  left: React.ReactNode;
  right: React.ReactNode;
  rightLabel: string;
  /** 窄屏全屏滑入会话的 aria-label */
  dialogLabel?: string;
};
export function SplitWorkspaceShell({ split, onSplitChange, left, right, rightLabel, dialogLabel = "引用对话" }: SplitWorkspaceShellProps) {
  const narrow = useNarrowViewport();
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  useEffect(() => {
    if (!split) return;
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") onSplitChange(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [split, onSplitChange]);
  const overlay =
    mounted && split && narrow ? (
      <div className="ui-sheet-up fixed inset-0 z-40 flex flex-col bg-white" role="dialog" aria-modal="true" aria-label={dialogLabel}>
        <div className="flex h-full min-h-0 flex-col bg-white">{left}</div>
      </div>
    ) : null;
  return (
    <div className={cn("flex min-h-[560px] w-full flex-col overflow-hidden lg:h-[calc(100vh-2rem)] xl:h-[calc(100vh-2.5rem)] xl:flex-row")}>
      {/* ≥1280px：点击条目「聊一聊」以布局动画展开双栏（非遮罩空间）；不占位、无常驻折叠图标 */}
      {split && !narrow && (
        <div className="ui-split-pane hidden w-[clamp(380px,38%,460px)] shrink-0 border-r border-black/[0.06] bg-white xl:block"> {left} </div>
      )}
      {overlay && createPortal(overlay, document.body)}
      <section aria-label={rightLabel} className="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
        <div className="min-h-0 flex-1 overflow-y-auto">{right}</div>
      </section>
    </div>
  );
}
