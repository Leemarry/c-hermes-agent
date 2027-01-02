"use client";
import React, { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Bell, Settings } from "lucide-react";
import { AiMark, cn, type IconType } from "@/components/ui";
export type RailSseStatus = "idle" | "connected" | "reconnecting";
export type RailItem = {
  key: string;
  label: string;
  /** 左栏图标下方显示的 2 字短标签（缺省取 label 前两字） */
  shortLabel?: string;
  icon: IconType;
  active: boolean;
  onClick: () => void;
  /** 红色计数角标（如待办数量） */
  badge?: number;
  /** 蓝色未读小圆点（如对话有新回复） */
  dot?: boolean;
  /** 附加类名（如仅窄屏显示的后台导航入口） */
  className?: string;
};
export type RailMenuEntry =
  | {
      kind: "item";
      key: string;
      label: string;
      icon: IconType;
      hint?: string;
      badge?: number;
      danger?: boolean;
      onClick: () => void;
    }
  | { kind: "divider"; key: string };
type IconRailProps = {
  user: { initial: string; name: string; meta: string };
  /** 头像浮层内容（配额条、设置、切换账号等）；参数 close 用于关闭浮层 */
  userPopover: (close: () => void) => React.ReactNode;
  items: RailItem[];
  menu: RailMenuEntry[];
  sseStatus: RailSseStatus;
  sseStatusText: string;
  unreadCount: number;
  inboxOpen: boolean;
  onToggleInbox: () => void;
  onCloseInbox?: () => void;
  onBrandClick?: () => void;
  className?: string;
};
export function IconRail({
  user,
  userPopover,
  items,
  menu,
  sseStatus,
  sseStatusText,
  unreadCount,
  inboxOpen,
  onToggleInbox,
  onCloseInbox,
  onBrandClick,
  className,
}: IconRailProps) {
  const [openPopover, setOpenPopover] = useState<"avatar" | "menu" | null>(null);
  const [tip, setTip] = useState<{ label: string; top: number } | null>(null);
  const [mounted, setMounted] = useState(false);
  const rootRef = useRef<HTMLElement | null>(null);
  const navRef = useRef<HTMLElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => setMounted(true), []);
  const activeKey = items.find((item) => item.active)?.key;
  useEffect(() => {
    if (!activeKey || !navRef.current) return;
    if (!window.matchMedia("(max-width: 1023.98px)").matches) return;
    navRef.current.querySelector<HTMLElement>('button[aria-current="page"]')?.scrollIntoView({ inline: "center", block: "nearest" });
  }, [activeKey]);
  useEffect(() => {
    if (!openPopover) return;
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Node | null;
      if (!target) return;
      if (rootRef.current?.contains(target) || popoverRef.current?.contains(target)) return;
      setOpenPopover(null);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpenPopover(null);
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [openPopover]);
  const avatarPopover =
    mounted && openPopover === "avatar"
      ? createPortal(
          <div ref={popoverRef} role="dialog" aria-label="账号与配额" className="ui-fade-in fixed left-3 right-3 top-16 z-50 max-w-[320px] rounded-2xl border border-black/[0.06] bg-white p-4 shadow-[var(--shadow-float)] lg:bottom-3 lg:left-[76px] lg:right-auto lg:top-auto lg:w-[292px] lg:max-w-none" >
            <div className="mb-3 flex items-center gap-3">
              <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-[#1d1d1f] text-sm font-bold text-white"> {user.initial} </span>
              <div className="min-w-0">
                <p className="truncate text-sm font-semibold text-[#1d1d1f]">{user.name}</p>
                <p className="truncate text-xs text-[#6e6e73]">{user.meta}</p>
              </div>
            </div>
            {userPopover(() => setOpenPopover(null))}
          </div>,
          document.body,
        )
      : null;
  const menuPopover =
    mounted && openPopover === "menu"
      ? createPortal(
          <div ref={popoverRef} role="menu" aria-label="更多菜单" className="ui-fade-in fixed bottom-16 left-3 z-50 w-[min(280px,calc(100vw-1.5rem))] rounded-2xl border border-black/[0.06] bg-white p-1.5 shadow-[var(--shadow-float)] lg:bottom-14 lg:left-[76px] lg:w-[272px]" >
            {sseStatus !== "connected" && (
              <div className="mx-1 mb-1 flex items-center gap-2 rounded-xl bg-amber-50 px-2.5 py-2 text-[11px] font-medium text-amber-800">
                <span className={cn( "h-1.5 w-1.5 shrink-0 rounded-full", sseStatus === "reconnecting" ? "animate-pulse bg-amber-500" : "bg-slate-300", )} aria-hidden="true" />
                {sseStatusText}
              </div>
            )}
            {menu.map((entry) =>
              entry.kind === "divider" ? (
                <div key={entry.key} role="separator" className="my-1 h-px bg-black/[0.06]" />
              ) : (
                <button key={entry.key} type="button" role="menuitem" onClick={() => { setOpenPopover(null); entry.onClick(); }} className={cn( "flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-[13px] transition hover:bg-black/[0.045]", entry.danger ? "text-red-600" : "text-[#1d1d1f]", )} >
                  <entry.icon className={cn("h-4 w-4 shrink-0", entry.danger ? "text-red-500" : "text-[#6e6e73]")} />
                  <span className="min-w-0 flex-1 truncate">{entry.label}</span>
                  {entry.hint && <span className="shrink-0 text-[11px] text-[#86868b]">{entry.hint}</span>}
                  {!!entry.badge && entry.badge > 0 && (
                    <span className="flex h-4 min-w-4 shrink-0 items-center justify-center rounded-full bg-red-500 px-1 text-[10px] font-bold leading-none text-white tabular-nums">
                      {entry.badge}
                    </span>
                  )}
                </button>
              ),
            )}
          </div>,
          document.body,
        )
      : null;
  const tipHandlers = (label: string) => ({
    onMouseEnter: (event: React.MouseEvent<HTMLElement>) => {
      const rect = event.currentTarget.getBoundingClientRect();
      setTip({ label, top: rect.top + rect.height / 2 });
    },
    onMouseLeave: () => setTip(null),
    onFocus: (event: React.FocusEvent<HTMLElement>) => {
      const rect = event.currentTarget.getBoundingClientRect();
      setTip({ label, top: rect.top + rect.height / 2 });
    },
    onBlur: () => setTip(null),
  });
  return (
    <aside ref={rootRef} className={cn( "app-sidebar app-rail relative z-30 flex shrink-0 flex-col border-b border-black/[0.06] bg-white text-[#1d1d1f] lg:h-screen lg:w-[72px] lg:border-b-0 lg:border-r", className, )} >
      <div className="app-rail-top flex shrink-0 items-center justify-center px-1.5 py-2 lg:pb-1 lg:pt-3.5">
        <button
          type="button"
          onClick={() => {
            setOpenPopover(null);
            if (inboxOpen) onCloseInbox?.();
            onBrandClick?.();
          }}
          aria-label="企业知识与 AI 协作工作台"
          title="返回对话"
          {...tipHandlers("企业知识与 AI 协作工作台")}
          className="ui-press flex h-11 w-11 shrink-0 items-center justify-center rounded-[14px] bg-[#eaf3ff] text-[#0071e3] transition-colors hover:bg-[#dcebff]"
        >
          <AiMark className="h-[22px] w-[22px]" strokeWidth={1.9} />
        </button>
      </div>
      <nav ref={navRef} aria-label="主导航" className="app-sidebar-nav flex min-h-0 flex-1 flex-col items-center gap-1 overflow-x-hidden overflow-y-auto px-1.5 py-1 lg:gap-2.5 lg:py-3" >
        {items.map((item) => {
          const shortText = item.shortLabel || item.label.slice(0, 2);
          return (
          <button
            key={item.key}
            type="button"
            onClick={item.onClick}
            aria-label={item.label}
            title={item.label}
            aria-current={item.active ? "page" : undefined}
            {...tipHandlers(item.label)}
            className={cn(
              "app-nav-btn ui-press relative flex h-11 w-11 shrink-0 flex-col items-center justify-center gap-1 rounded-[14px] transition-colors lg:h-[54px] lg:w-[54px]",
              item.className,
              item.active
                ? "bg-[#eaf3ff] font-semibold text-[#0071e3]"
                : "text-[#4e5969] hover:bg-[#f4f6f9] hover:text-[#1d1d1f]",
            )}
          >
            <item.icon className="h-[20px] w-[20px] shrink-0" strokeWidth={1.75} />
            <span className="max-w-[50px] truncate text-[11px] leading-none">{shortText}</span>
            {item.dot && (
              <span className="absolute right-2.5 top-2 h-2 w-2 rounded-full bg-[#0071e3]" aria-hidden="true" />
            )}
            {!!item.badge && item.badge > 0 && (
              <span className="absolute right-1 top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-red-500 px-1 text-[10px] font-bold leading-none text-white tabular-nums">
                {item.badge}
              </span>
            )}
          </button>
          );
        })}
      </nav>
      <div className="app-rail-bottom flex shrink-0 items-center justify-center gap-1.5 px-1.5 py-2 lg:flex-col lg:gap-2 lg:pb-3.5">
        <span className="mb-0.5 hidden h-px w-7 bg-black/[0.08] lg:block" aria-hidden="true" />
        <button
          type="button"
          onClick={() => {
            setOpenPopover(null);
            onToggleInbox();
          }}
          aria-label={`消息中心 · ${sseStatusText}`}
          title="消息中心"
          aria-expanded={inboxOpen}
          {...tipHandlers("消息中心")}
          className={cn(
            "app-nav-btn ui-press relative flex h-10 w-10 shrink-0 items-center justify-center rounded-[14px] transition-colors",
            inboxOpen ? "bg-[#eaf3ff] text-[#0071e3]" : "text-[#4e5969] hover:bg-[#f4f6f9] hover:text-[#1d1d1f]",
          )}
        >
          <Bell className="h-[19px] w-[19px] shrink-0" strokeWidth={1.75} />
          {sseStatus === "connected" && (
            <span className="absolute bottom-2 right-2 h-1.5 w-1.5 rounded-full bg-emerald-500" aria-hidden="true" />
          )}
          {unreadCount > 0 && (
            <span className="absolute right-0.5 top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-red-500 px-1 text-[10px] font-bold leading-none text-white tabular-nums">
              {unreadCount}
            </span>
          )}
        </button>
        <button
          type="button"
          onClick={() => {
            setOpenPopover((prev) => (prev === "menu" ? null : "menu"));
            if (inboxOpen) onCloseInbox?.();
          }}
          aria-label="更多菜单"
          title="设置与更多"
          aria-haspopup="menu"
          aria-expanded={openPopover === "menu"}
          {...tipHandlers("设置与更多")}
          className={cn(
            "app-nav-btn ui-press relative flex h-10 w-10 shrink-0 items-center justify-center rounded-[14px] transition-colors",
            openPopover === "menu"
              ? "bg-[#eaf3ff] text-[#0071e3]"
              : "text-[#4e5969] hover:bg-[#f4f6f9] hover:text-[#1d1d1f]",
          )}
        >
          <Settings className="h-[19px] w-[19px]" strokeWidth={1.75} />
          {sseStatus === "reconnecting" && (
            <span className="absolute right-1.5 top-1.5 h-2 w-2 animate-pulse rounded-full bg-amber-500" aria-hidden="true" />
          )}
        </button>
        <button
          type="button"
          onClick={() => {
            setOpenPopover((prev) => (prev === "avatar" ? null : "avatar"));
            if (inboxOpen) onCloseInbox?.();
          }}
          aria-label={`账号：${user.name}（${user.meta}）· ${sseStatusText}`}
          aria-haspopup="dialog"
          aria-expanded={openPopover === "avatar"}
          {...tipHandlers(`${user.name} · 账号与配额`)}
          className="app-rail-avatar ui-press relative mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[#1d1d1f] text-xs font-bold text-white"
        >
          {user.initial}
          {sseStatus === "connected" && (
            <span className="absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full border-2 border-white bg-emerald-500" aria-hidden="true" />
          )}
          {sseStatus === "reconnecting" && (
            <span className="absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 animate-pulse rounded-full border-2 border-white bg-amber-500" aria-hidden="true" />
          )}
        </button>
      </div>
      {tip && (
        <span role="tooltip" className="app-rail-tip pointer-events-none" style={{ top: tip.top }} >
          {tip.label}
        </span>
      )}
      {avatarPopover}
      {menuPopover}
    </aside>
  );
}
