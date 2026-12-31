"use client";
import React from "react";
import { Search, X } from "lucide-react";
import { cn } from "@/components/ui";
type SecondaryNavProps = {
  label: string;
  /** 移动端覆盖式二级导航是否打开（<1024px）；桌面端始终常驻，不提供折叠手柄 */
  mobileOpen: boolean;
  onCloseMobile: () => void;
  onSearch: () => void;
  searchLabel?: string;
  headerExtra?: React.ReactNode;
  footer?: React.ReactNode;
  children: React.ReactNode;
};
export function SecondaryNav({
  label,
  mobileOpen,
  onCloseMobile,
  onSearch,
  searchLabel = "搜索",
  headerExtra,
  footer,
  children,
}: SecondaryNavProps) {
  return (
    <aside aria-label={label} className={cn( "app-l2 z-40 w-[252px] max-w-[86vw] shrink-0 flex-col border-r border-black/[0.06] bg-white lg:static lg:flex lg:shadow-none", mobileOpen ? "ui-sheet-in fixed inset-y-0 left-0 flex shadow-[var(--shadow-float)]" : "hidden", )} >
      <div className="flex shrink-0 items-center gap-1.5 px-3 pb-2 pt-3">
        <button type="button" onClick={onSearch} className="flex h-9 min-w-0 flex-1 items-center gap-2 rounded-full bg-[#f3f4f5] px-3 text-[13px] text-[#86868b] transition hover:bg-[#ececee] hover:text-[#111112] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0071e3]/40" >
          <Search className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
          <span className="truncate">{searchLabel}</span>
        </button>
        {headerExtra}
        {mobileOpen && (
          <button type="button" onClick={onCloseMobile} aria-label="关闭二级导航" title="关闭" className="ui-icon-btn h-8 w-8 shrink-0 lg:hidden" >
            <X className="h-4 w-4" strokeWidth={1.75} />
          </button>
        )}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-2.5 pb-3">{children}</div>
      {footer && <div className="shrink-0 px-2.5 pb-3">{footer}</div>}
    </aside>
  );
}
