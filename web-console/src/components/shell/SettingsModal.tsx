"use client";
import React, { useEffect, useState } from "react";
import { BellRing, LogOut, Palette, RefreshCw, Sun, UserRound } from "lucide-react";
import { Button, CloseButton, InfoTip, Modal, cn, type IconType } from "@/components/ui";
import { NotificationPreferencesCard } from "@/components/NotificationPreferencesCard";
import { formatBytes } from "@/lib/api";
import type { QuotaSummary, User } from "@/lib/types";

export type SettingsSection = "account" | "notifications" | "appearance";
const SECTIONS: ReadonlyArray<{ key: SettingsSection; label: string; icon: IconType }> = [
  { key: "account", label: "账号", icon: UserRound },
  { key: "notifications", label: "通知", icon: BellRing },
  { key: "appearance", label: "外观", icon: Palette },
];
type SettingsModalProps = {
  token: string;
  user: User;
  roleLabelText: string;
  quota: QuotaSummary | null;
  initialSection?: SettingsSection;
  sseStatusText: string;
  sseConnected: boolean;
  refreshing: boolean;
  onRefresh: () => void;
  onLogout: () => void;
  onClose: () => void;
};
/** 豆包式设置：固定弹窗高度，切分区时外框不跳动；只渲染当前分区，内容过长只滚动右侧。 */
export function SettingsModal({
  token, user, roleLabelText, quota, initialSection = "account", sseStatusText, sseConnected,
  refreshing, onRefresh, onLogout, onClose,
}: SettingsModalProps) {
  const [active, setActive] = useState<SettingsSection>(initialSection);
  useEffect(() => { setActive(initialSection); }, [initialSection]);
  const usedPct = quota && quota.quota_limit_bytes > 0
    ? Math.min(100, Math.round(((quota.used_bytes + quota.allocated_to_children_bytes) / quota.quota_limit_bytes) * 100))
    : 0;
  return (
    <Modal label="设置" className="max-w-4xl overflow-hidden p-0" onClose={onClose}>
      <div className="flex h-[min(620px,88dvh)] w-full flex-col sm:h-[min(600px,86dvh)] sm:flex-row">
        <aside className="flex w-full shrink-0 flex-col border-b border-black/[0.06] px-3 py-3 sm:w-[188px] sm:border-b-0 sm:border-r sm:py-4">
          <div className="flex items-center justify-between px-3 pb-2">
            <h2 className="text-[15px] font-bold tracking-tight text-[#1d1d1f]">设置</h2>
            <CloseButton onClick={onClose} className="sm:hidden" />
          </div>
          <nav aria-label="设置分区" className="flex w-full items-center gap-1 sm:flex-1 sm:flex-col sm:items-stretch sm:gap-0.5">
            {SECTIONS.map(({ key, label, icon: Icon }) => (
              <button
                key={key}
                type="button"
                onClick={() => setActive(key)}
                aria-current={active === key ? "page" : undefined}
                aria-label={label}
                title={label}
                className={cn(
                  "flex h-11 flex-1 items-center justify-center gap-0 rounded-lg px-2 text-[13px] transition sm:h-9 sm:w-full sm:flex-none sm:justify-start sm:gap-2.5 sm:px-3 sm:text-left",
                  active === key
                    ? "bg-[#0071e3]/[0.08] font-semibold text-[#0062c4]"
                    : "text-[#4e5969] hover:bg-black/[0.04] hover:text-[#1d1d1f]",
                )}
              >
                <Icon className="h-[18px] w-[18px] shrink-0 sm:h-4 sm:w-4" strokeWidth={1.75} aria-hidden="true" />
                <span className="hidden whitespace-nowrap sm:inline">{label}</span>
              </button>
            ))}
          </nav>
          <div className="mt-2 hidden border-t border-black/[0.06] pt-2 sm:block">
            <button type="button" onClick={onLogout} className="flex h-9 w-full items-center gap-2.5 rounded-lg px-3 text-left text-[13px] font-medium text-red-600 transition hover:bg-red-50">
              <LogOut className="h-4 w-4 shrink-0" strokeWidth={1.75} />
              退出 / 切换账号
            </button>
          </div>
        </aside>
        <section className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-4 sm:px-6 sm:py-5">
          <div className="mb-3 flex items-center justify-between gap-2">
            <h3 className="text-[17px] font-bold tracking-tight text-[#1d1d1f]">{SECTIONS.find((item) => item.key === active)?.label}</h3>
            <CloseButton onClick={onClose} className="hidden sm:inline-flex" />
          </div>

          {active === "account" && (
            <div className="space-y-3">
              <div className="flex items-center gap-3 rounded-xl bg-[#f5f5f7] p-3.5">
                <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-[#1d1d1f] text-sm font-bold text-white">{user.display_name.slice(0, 1)}</span>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-semibold text-[#1d1d1f]">{user.display_name}</p>
                  <p className="truncate text-xs text-[#6e6e73]">@{user.username} · {roleLabelText}</p>
                </div>
                <span className="inline-flex shrink-0 items-center gap-1.5 rounded-full bg-white px-2.5 py-1 text-[11px] font-medium text-[#6e6e73]">
                  <span className={cn("h-1.5 w-1.5 rounded-full", sseConnected ? "bg-emerald-500" : "bg-amber-500")} aria-hidden="true" />
                  {sseStatusText}
                </span>
              </div>

              {quota && (
                <div className="rounded-xl bg-[#f5f5f7] p-3.5">
                  <div className="flex items-center justify-between text-xs text-[#6e6e73]">
                    <span className="font-medium text-[#1d1d1f]">我的存储空间</span>
                    <span>{formatBytes(quota.quota_limit_bytes)} · 已用 {usedPct}%</span>
                  </div>
                  <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-black/[0.08]" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={usedPct} aria-label="我的存储空间已使用比例">
                    <div className={cn("h-full rounded-full transition-all duration-500", usedPct >= 90 ? "bg-red-500" : usedPct >= 70 ? "bg-amber-500" : "bg-emerald-500")} style={{ width: `${usedPct}%` }} />
                  </div>
                  <dl className="mt-3 grid grid-cols-3 gap-2 text-center text-[11px] text-[#6e6e73]">
                    <div><dt>私有已用</dt><dd className="mt-0.5 text-xs font-semibold text-[#1d1d1f]">{formatBytes(quota.used_bytes)}</dd></div>
                    <div><dt>已划拨协同</dt><dd className="mt-0.5 text-xs font-semibold text-[#1d1d1f]">{formatBytes(quota.allocated_to_children_bytes)}</dd></div>
                    <div><dt>剩余可用</dt><dd className="mt-0.5 text-xs font-semibold text-emerald-600">{formatBytes(quota.available_bytes)}</dd></div>
                  </dl>
                </div>
              )}

              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-[#f5f5f7] p-3.5">
                <div>
                  <div className="flex items-center gap-1.5">
                    <p className="whitespace-nowrap text-[13px] font-medium text-[#1d1d1f]">刷新工作台数据</p>
                    <InfoTip label="重新加载空间、通知和可用功能">重新加载空间、通知和可用功能</InfoTip>
                  </div>
                </div>
                <Button variant="outline" size="sm" loading={refreshing} icon={<RefreshCw className="h-3.5 w-3.5" strokeWidth={1.75} />} onClick={onRefresh}>刷新</Button>
              </div>
            </div>
          )}

          {active === "notifications" && <NotificationPreferencesCard token={token} />}

          {active === "appearance" && (
            <div className="rounded-xl bg-[#f5f5f7] p-4">
              <div className="flex items-center gap-3">
                <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-white text-[#1d1d1f]"><Sun className="h-4 w-4" strokeWidth={1.75} /></span>
                <div className="flex items-center gap-1.5">
                  <p className="whitespace-nowrap text-[13px] font-medium text-[#1d1d1f]">浅色</p>
                  <InfoTip label="当前仅开放浅色；暗色与跟随系统后续版本开放">当前仅开放浅色；暗色与跟随系统后续版本开放</InfoTip>
                </div>
                <span className="ml-auto rounded-full bg-[#0071e3]/10 px-2.5 py-1 text-[11px] font-semibold text-[#0062c4]">使用中</span>
              </div>
            </div>
          )}
          <button type="button" onClick={onLogout} className="mt-4 flex h-10 w-full items-center justify-center gap-2 rounded-lg bg-red-50 text-[13px] font-medium text-red-600 transition active:bg-red-100 sm:hidden">
            <LogOut className="h-4 w-4 shrink-0" strokeWidth={1.75} /> 退出 / 切换账号
          </button>
        </section>
      </div>
    </Modal>
  );
}
