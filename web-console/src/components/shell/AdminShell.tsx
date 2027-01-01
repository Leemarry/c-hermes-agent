"use client";
import React from "react";
import {
  ArrowLeft, Blocks, Cable, ChevronRight, Cpu, Database, FileText, KeyRound, LayoutDashboard, Radar,
  ScrollText, Send, ShieldCheck, UserCog, Users,
} from "lucide-react";
import type { AdminTabKey } from "@/components/rbacLogic";
import type { IconType } from "@/components/ui";

type AdminTabGroup = { key: string; label: string; items: Array<{ key: AdminTabKey; label: string }> };
const ICON: Record<AdminTabKey, IconType> = {
  overview: LayoutDashboard,
  models: Cpu,
  channels: Cable,
  delivery: Send,
  grants: KeyRound,
  storage: Database,
  insights: Radar,
  tenant_org: Users,
  rbac: UserCog,
  biz_modules: Blocks,
  prompts: FileText,
  audit: ScrollText,
};

/** 独立标准后台壳体：左侧单列文字菜单 + 顶部面包屑；与前台豆包式工作台完全分开。 */
export function AdminShell({
  user,
  groups,
  active,
  refreshing = false,
  onSelect,
  onBack,
  children,
}: {
  user: { initial: string; name: string; role: string };
  groups: AdminTabGroup[];
  active: AdminTabKey | null;
  refreshing?: boolean;
  onSelect: (key: AdminTabKey) => void;
  onBack: () => void;
  children: React.ReactNode;
}) {
  const activeLabel = groups.flatMap((group) => group.items).find((item) => item.key === active)?.label ?? "管理后台";
  return (
    <div className="admin-shell">
      <aside className="admin-sidebar" aria-label="管理后台菜单">
        <div className="admin-brand">
          <span className="admin-brand-logo"><ShieldCheck className="h-4 w-4" strokeWidth={1.9} /></span>
          <div>
            <strong>知识空间</strong>
            <span>管理后台</span>
          </div>
        </div>
        <nav className="admin-menu" aria-label="后台功能导航">
          {groups.map((group) => (
            <div key={group.key} className="admin-menu-group">
              {group.key !== "overview" && <p className="admin-menu-group-title">{group.label}</p>}
              {group.items.map((item) => {
                const Icon = ICON[item.key] ?? ShieldCheck;
                return (
                  <button
                    key={item.key}
                    type="button"
                    onClick={() => onSelect(item.key)}
                    aria-current={active === item.key ? "page" : undefined}
                    className="admin-menu-item"
                  >
                    <Icon className="h-4 w-4 shrink-0" strokeWidth={1.75} />
                    <span>{item.label}</span>
                  </button>
                );
              })}
            </div>
          ))}
        </nav>
        <div className="admin-sidebar-foot">
          <button type="button" onClick={onBack}>
            <ArrowLeft className="h-4 w-4" strokeWidth={1.75} /> 返回工作台
          </button>
        </div>
      </aside>
      <div className="admin-main">
        <header className="admin-topbar">
          <div className="admin-breadcrumb" aria-label="当前位置">
            <span>管理后台</span>
            <ChevronRight className="h-3.5 w-3.5 text-[#b6bcc7]" strokeWidth={1.75} />
            <strong>{activeLabel}</strong>
          </div>
          <div className="admin-topbar-meta">
            {refreshing && <span className="text-[#0071e3]">正在刷新…</span>}
            <span className="admin-user-pill">
              <span className="admin-user-avatar">{user.initial}</span>
              {user.name} · {user.role}
            </span>
          </div>
        </header>
        <main className="admin-content">
          <div className="admin-content-inner">{children}</div>
        </main>
      </div>
      {refreshing && <div className="ui-top-progress" aria-hidden="true" />}
    </div>
  );
}
