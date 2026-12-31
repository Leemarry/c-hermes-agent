"use client";
import React, { useState } from "react";
import { BellRing, LogOut, Palette, RefreshCw, UserRound } from "lucide-react";
import { Button, CloseButton, InfoTip, Modal, cn, type IconType } from "@/components/ui";
import { NotificationPreferencesCard } from "@/components/NotificationPreferencesCard";
import { formatBytes } from "@/lib/api";
import type { QuotaSummary, User } from "@/lib/types";
export type SettingsSection = "account" | "notifications" | "appearance";
const SECTIONS: ReadonlyArray<{ key: SettingsSection; label: string; icon: IconType }> = [
  { key: "account", label: "账号与配额", icon: UserRound },
  { key: "notifications", label: "通知偏好", icon: BellRing },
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
/** 居中双栏设置弹窗（图 09）：左侧固定导航 + 底部退出；右侧浅灰圆角分组卡片。一期最小可用范围。 */
export function SettingsModal({
  token,
  user,
  roleLabelText,
  quota,
  initialSection = "account",
  sseStatusText,
  sseConnected,
  refreshing,
  onRefresh,
  onLogout,
  onClose,
}: SettingsModalProps) {
  const [active, setActive] = useState<SettingsSection>(initialSection);
  const usedPct =
    quota && quota.quota_limit_bytes > 0
      ? Math.min(100, Math.round(((quota.used_bytes + quota.allocated_to_children_bytes) / quota.quota_limit_bytes) * 100))
      : 0;
  return (
    <Modal label="设置" className="max-w-3xl overflow-hidden p-0" onClose={onClose}>
      <div className="flex h-[min(640px,82vh)] w-full flex-col sm:flex-row">
        <aside className="flex w-full shrink-0 flex-col border-b border-black/[0.06] px-3 py-4 sm:w-[212px] sm:border-b-0 sm:border-r">
          <div className="flex items-center justify-between px-3 pb-3">
            <h2 className="text-base font-bold tracking-tight text-[#1d1d1f]">设置</h2>
            <CloseButton onClick={onClose} className="sm:hidden" />
          </div>
          <nav aria-label="设置分区" className="flex flex-1 flex-wrap gap-0.5 sm:flex-col sm:flex-nowrap">
            {SECTIONS.map(({ key, label, icon: Icon }) => (
              <button
                key={key}
                type="button"
                onClick={() => setActive(key)}
                aria-current={active === key ? "page" : undefined}
                className={cn(
                  "flex h-9 flex-1 items-center gap-2.5 rounded-xl px-3 text-left text-[13px] transition sm:w-full sm:flex-none",
                  active === key
                    ? "bg-black/[0.055] font-semibold text-[#1d1d1f]"
                    : "text-[#6e6e73] hover:bg-black/[0.04] hover:text-[#1d1d1f]",
                )}
              >
                <Icon className="h-4 w-4 shrink-0" />
                {label}
              </button>
            ))}
          </nav>
          <div className="mt-3 border-t border-black/[0.06] pt-3">
            <button type="button" onClick={onLogout} className="flex h-9 w-full items-center gap-2.5 rounded-xl px-3 text-left text-[13px] font-medium text-red-600 transition hover:bg-red-50" >
              <LogOut className="h-4 w-4 shrink-0" />
              退出 / 切换账号
            </button>
          </div>
        </aside>
        <section className="min-h-0 flex-1 overflow-y-auto px-5 py-5 sm:px-7">
          <div className="mb-4 flex items-center justify-between gap-2">
            <h3 className="text-lg font-bold tracking-tight text-[#1d1d1f]"> {SECTIONS.find((item) => item.key === active)?.label} </h3>
            <CloseButton onClick={onClose} className="hidden sm:inline-flex" />
          </div>
          {active === "account" && (
            <div className="space-y-3">
              <div className="flex items-center gap-3 rounded-2xl bg-[#f5f5f7] p-4">
                <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-[#1d1d1f] text-sm font-bold text-white"> {user.display_name.slice(0, 1)} </span>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-semibold text-[#1d1d1f]">{user.display_name}</p>
                  <p className="truncate text-xs text-[#6e6e73]"> @{user.username} · {roleLabelText} </p>
                </div>
                <span className="inline-flex shrink-0 items-center gap-1.5 rounded-full bg-white px-2.5 py-1 text-[11px] font-medium text-[#6e6e73]">
                  <span className={cn("h-1.5 w-1.5 rounded-full", sseConnected ? "bg-emerald-500" : "bg-amber-500")} aria-hidden="true" />
                  {sseStatusText}
                </span>
              </div>
              {quota && (
                <div className="rounded-2xl bg-[#f5f5f7] p-4">
                  <div className="flex items-center justify-between text-xs text-[#6e6e73]">
                    <span className="font-medium text-[#1d1d1f]">个人主配额池</span>
                    <span> {formatBytes(quota.quota_limit_bytes)} · 已用 {usedPct}% </span>
                  </div>
                  <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-black/[0.08]" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={usedPct} aria-label="个人主配额池已使用比例" >
                    <div
                      className={cn( "h-full rounded-full transition-all duration-500", usedPct >= 90 ? "bg-red-500" : usedPct >= 70 ? "bg-amber-500" : "bg-emerald-500", )}
                      style={{ width: `${usedPct}%` }}
                    />
                  </div>
                  <dl className="mt-3 grid grid-cols-3 gap-2 text-center text-[11px] text-[#6e6e73]">
                    <div>
                      <dt>私有已用</dt>
                      <dd className="mt-0.5 text-xs font-semibold text-[#1d1d1f]">{formatBytes(quota.used_bytes)}</dd>
                    </div>
                    <div>
                      <dt>已划拨协同</dt>
                      <dd className="mt-0.5 text-xs font-semibold text-[#1d1d1f]">{formatBytes(quota.allocated_to_children_bytes)}</dd>
                    </div>
                    <div>
                      <dt>剩余可用</dt>
                      <dd className="mt-0.5 text-xs font-semibold text-emerald-600">{formatBytes(quota.available_bytes)}</dd>
                    </div>
                  </dl>
                </div>
              )}
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl bg-[#f5f5f7] p-4">
                <div>
                  <p className="text-sm font-medium text-[#1d1d1f]">刷新工作台数据</p>
                  <p className="mt-0.5 text-[11px] text-[#6e6e73]">重新拉取抽屉、组织、通知与能力配置</p>
                </div>
                <Button variant="outline" size="sm" loading={refreshing} icon={<RefreshCw className="h-3.5 w-3.5" />} onClick={onRefresh} > 刷新数据 </Button>
              </div>
            </div>
          )}
          {active === "notifications" && (
            <div className="rounded-2xl bg-[#f5f5f7] p-2">
              <NotificationPreferencesCard token={token} />
            </div>
          )}
          {active === "appearance" && (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-[#f5f5f7] p-4">
                <div>
                  <p className="flex items-center gap-1 text-sm font-medium text-[#1d1d1f]">模式 <InfoTip label="外观模式说明">当前仅开放浅色；暗色与跟随系统后续版本开放</InfoTip></p>
                </div>
                <div role="group" aria-label="外观模式" className="ui-tabs">
                  <button type="button" role="tab" aria-selected="true" className="ui-tab ui-tab-active"> 浅色 </button>
                  <button type="button" role="tab" aria-selected="false" disabled title="即将开放" className="ui-tab cursor-not-allowed opacity-45"> 暗色 </button>
                  <button type="button" role="tab" aria-selected="false" disabled title="即将开放" className="ui-tab cursor-not-allowed opacity-45"> 跟随系统 </button>
                </div>
              </div>
              <div className="flex items-center justify-between gap-3 rounded-2xl bg-[#f5f5f7] p-4">
                <div>
                  <p className="flex items-center gap-1 text-sm font-medium text-[#1d1d1f]">主题色 <InfoTip label="主题色说明">单一品牌蓝 #0071e3，不提供多主题色</InfoTip></p>
                </div>
                <span className="h-7 w-7 shrink-0 rounded-full bg-[#0071e3] ring-2 ring-white" aria-label="品牌蓝" />
              </div>
            </div>
          )}
        </section>
      </div>
    </Modal>
  );
}
