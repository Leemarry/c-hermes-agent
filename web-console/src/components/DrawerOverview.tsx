"use client";

import { useState } from "react";
import { ArrowRight, Bell, Building2, FileText, Folder, FolderLock, Plus, Search, Sparkles, Upload } from "lucide-react";
import { formatBytes } from "@/lib/api";
import { accessRoleLabel, eventTypeLabel, EVENT_TYPE_LABELS } from "@/lib/displayLabels";
import type { Drawer, NotificationInboxItem, QuotaSummary } from "@/lib/types";
import { Badge, Button, cn } from "./ui";

const drawerTypes = {
  personal: { label: "私有", icon: FolderLock, badge: "gray", accent: "bg-slate-100 text-slate-700", bar: "bg-slate-500" },
  collab: { label: "协同", icon: Folder, badge: "green", accent: "bg-emerald-50 text-emerald-700", bar: "bg-emerald-500" },
  department: { label: "部门", icon: Building2, badge: "amber", accent: "bg-amber-50 text-amber-700", bar: "bg-amber-500" },
  company_public: { label: "公司公共", icon: Folder, badge: "blue", accent: "bg-blue-50 text-blue-700", bar: "bg-blue-600" },
};

const filters = [
  { key: "all", label: "全部抽屉" },
  { key: "personal", label: "我的私有" },
  { key: "collab", label: "协同小抽屉" },
  { key: "public", label: "部门 / 公司公共" },
] as const;

type DrawerFilter = (typeof filters)[number]["key"];

const isIncluded = (drawer: Drawer, filter: DrawerFilter) =>
  filter === "all" || drawer.drawer_type === filter ||
  (filter === "public" && (drawer.drawer_type === "department" || drawer.drawer_type === "company_public"));

const updateTypes = new Set(["drawer.file_published", "asset.updated", "asset.promoted", "wiki.updated", "lineage.source_changed"]);
const dateFormat = new Intl.DateTimeFormat("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });

function DrawerCard({ drawer, onOpen }: { drawer: Drawer; onOpen: (id: string) => void }) {
  const type = drawerTypes[drawer.drawer_type];
  const { quota } = drawer;
  const percent = quota?.quota_limit_bytes > 0 ? Math.min(100, Math.max(0, Math.round(quota.used_bytes / quota.quota_limit_bytes * 100))) : 0;
  return (
    <button
      type="button"
      className="ui-card ui-press flex min-w-0 cursor-pointer flex-col gap-2.5 p-4 text-left hover:border-blue-300 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600"
      onClick={() => onOpen(drawer.id)}
    >
      <span className="flex w-full items-center justify-between gap-2">
        <span className="flex min-w-0 items-center gap-2.5">
          <span className={cn("grid h-8 w-8 shrink-0 place-items-center rounded-lg", type.accent)}>
            <type.icon className="h-4 w-4" aria-hidden="true" />
          </span>
          <span className="break-words text-sm font-semibold text-slate-900">{drawer.name}</span>
        </span>
        <Badge tone={type.badge} className="shrink-0">{type.label}</Badge>
      </span>
      <span className="line-clamp-2 min-h-8 break-words text-xs leading-relaxed text-slate-600">
        {drawer.description || "暂无抽屉简介"}
      </span>
      {quota?.quota_limit_bytes > 0 && (
        <span className="block w-full overflow-hidden rounded-full bg-slate-100" aria-hidden="true">
          <span className={cn("block h-1.5 rounded-full", type.bar)} style={{ width: `${percent}%` }} />
        </span>
      )}
      <span className="flex w-full flex-wrap items-center justify-between gap-x-2 gap-y-1 text-[11px] text-slate-500">
        {quota?.quota_limit_bytes > 0 && <span>已用 {formatBytes(quota.used_bytes)} / {formatBytes(quota.quota_limit_bytes)}</span>}
        <span>{drawer.effective_role === "collection_scoped" ? "仅限授权目录" : drawer.effective_role && accessRoleLabel(drawer.effective_role)}</span>
      </span>
    </button>
  );
}

type Props = {
  drawers: Drawer[];
  discoverable: Drawer[];
  updates: NotificationInboxItem[];
  quota?: QuotaSummary | null;
  onOpen: (id: string) => void;
  onApply: (drawer: Drawer) => void;
  onCreate?: () => void;
  onSearch: () => void;
  onAsk?: () => void;
  onApprovals?: () => void;
  onUpload?: () => void;
  onUpdate?: (item: NotificationInboxItem) => void;
};

export function DrawerOverview({ drawers, discoverable, updates, quota, onOpen, onApply, onCreate, onSearch, onAsk, onApprovals, onUpload, onUpdate }: Props) {
  const [filter, setFilter] = useState<DrawerFilter>("all");
  const drawerById = new Map(drawers.map((drawer) => [drawer.id, drawer]));
  const visibleUpdates = updates.filter((item) => {
    const id = item.payload_json?.drawer_id;
    const drawer = id ? drawerById.get(id) : undefined;
    return !id || (drawer?.effective_role && drawer.effective_role !== "collection_scoped");
  });
  const recent = visibleUpdates.filter((item) => item.payload_json?.drawer_id && updateTypes.has(item.event_type)).slice(0, 4);
  const reminders = visibleUpdates.filter((item) => !updateTypes.has(item.event_type)).slice(0, 4);
  const filteredDrawers = drawers.filter((drawer) => isIncluded(drawer, filter));
  const joinableDrawers = discoverable.filter((drawer) => !drawerById.has(drawer.id) && drawer.join_policy === "approval_required");

  function updateRow(item: NotificationInboxItem, isRecent: boolean) {
    const id = item.payload_json?.drawer_id;
    const label = Object.hasOwn(EVENT_TYPE_LABELS, item.event_type)
      ? eventTypeLabel(item.event_type)
      : item.event_type === "lineage.source_changed" ? "原始资料已更新" : "工作台通知";
    const date = new Date(item.created_at);
    const className = cn(
      "flex w-full items-start gap-2.5 rounded-xl p-2.5 text-left",
      isRecent ? "border border-slate-200 bg-slate-50" : item.payload_json?.urgency === "high" ? "bg-amber-50" : "bg-blue-50",
      onUpdate && "cursor-pointer hover:bg-blue-100 focus-visible:outline-2 focus-visible:outline-blue-600",
    );
    const content = (
      <>
        {isRecent && <FileText className="mt-0.5 h-4 w-4 shrink-0 text-blue-600" aria-hidden="true" />}
        <span className="min-w-0 grow">
          <span className="block break-words text-xs font-medium text-slate-900">{item.payload_json?.summary || label}</span>
          <span className="mt-0.5 block break-words text-[11px] text-slate-500">
            {id ? drawerById.get(id)?.name + " · " : ""}{label}
            {!Number.isNaN(date.getTime()) && <> · <time dateTime={item.created_at}>{dateFormat.format(date)}</time></>}
          </span>
        </span>
        {!item.is_read && <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-blue-600" aria-label="未读" />}
      </>
    );
    return (
      <li key={item.id}>
        {onUpdate ? <button type="button" className={className} onClick={() => onUpdate(item)}>{content}</button> : <div className={className}>{content}</div>}
      </li>
    );
  }

  return (
    <section aria-labelledby="drawer-overview-title" className="space-y-3.5">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 id="drawer-overview-title" className="text-xl font-bold text-slate-900">知识抽屉总览</h1>
          <p className="text-xs leading-relaxed text-slate-500">管理私有、协同和公共抽屉，查找文件与知识页。</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {onCreate && <Button variant="outline" icon={<Plus className="h-3.5 w-3.5" aria-hidden="true" />} onClick={onCreate}>新建抽屉</Button>}
          {onUpload && <Button icon={<Upload className="h-3.5 w-3.5" aria-hidden="true" />} onClick={onUpload}>上传图片 / 文档</Button>}
        </div>
      </header>
      <div className="ui-card flex flex-wrap items-center gap-2 px-3 py-2">
        <button type="button" onClick={onSearch} className="flex min-w-0 grow items-center gap-2 rounded-md px-1 py-1.5 text-left text-xs text-slate-600 hover:text-blue-700 focus-visible:outline-2 focus-visible:outline-blue-600">
          <Search className="h-4 w-4 shrink-0" aria-hidden="true" />
          搜索抽屉中的文件、图片和知识页
        </button>
        {onAsk && <Button variant="indigo-soft" icon={<Sparkles className="h-3.5 w-3.5" aria-hidden="true" />} onClick={onAsk}>问助手</Button>}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <div role="group" aria-label="抽屉分类" className="flex flex-wrap gap-2">
          {filters.map(({ key, label }) => (
            <button
              key={key}
              type="button"
              aria-pressed={key === filter}
              className={cn("cursor-pointer rounded-full border px-2.5 py-1 text-xs focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600", key === filter ? "border-blue-600 bg-blue-600 text-white" : "border-slate-200 bg-white text-slate-700 hover:border-blue-300")}
              onClick={() => setFilter(key)}
            >
              {label} ({drawers.filter((drawer) => isIncluded(drawer, key)).length})
            </button>
          ))}
        </div>
        {quota && <p className="text-xs text-slate-600">个人空间 · 已用 {formatBytes(quota.used_bytes)} / {formatBytes(quota.quota_limit_bytes)} · 已划拨 {formatBytes(quota.allocated_to_children_bytes)}</p>}
      </div>
      {filteredDrawers.length ? (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {filteredDrawers.map((drawer) => <DrawerCard key={drawer.id} drawer={drawer} onOpen={onOpen} />)}
        </div>
      ) : <p className="ui-card p-4 text-sm text-slate-500">此分类暂无可访问的抽屉。</p>}
      {joinableDrawers.length > 0 && (
        <section aria-labelledby="drawer-overview-discovery">
          <h2 id="drawer-overview-discovery" className="mb-2 text-sm font-semibold text-slate-900">可申请加入的抽屉</h2>
          <ul className="grid gap-3 sm:grid-cols-2">
            {joinableDrawers.map((drawer) => (
              <li key={drawer.id} className="ui-card flex min-w-0 items-center justify-between gap-2 px-3 py-2">
                <span className="break-words text-sm text-slate-700">{drawer.name}</span>
                <Button variant="outline" className="shrink-0" aria-label={`申请加入${drawer.name}`} onClick={() => onApply(drawer)}>申请加入</Button>
              </li>
            ))}
          </ul>
        </section>
      )}
      <div className="grid items-start gap-3 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <section aria-labelledby="drawer-overview-recent" className="ui-card min-w-0 space-y-2.5 p-4">
          <h2 id="drawer-overview-recent" className="text-sm font-semibold text-slate-900">最近更新</h2>
          {recent.length ? <ul className="space-y-2">{recent.map((item) => updateRow(item, true))}</ul> : <p className="text-xs text-slate-500">暂无抽屉更新通知。打开抽屉中的文件可查看版本和来源。</p>}
        </section>
        <section aria-labelledby="drawer-overview-reminders" className="ui-card min-w-0 space-y-2.5 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 id="drawer-overview-reminders" className="flex items-center gap-2 text-sm font-semibold text-slate-900">
              <Bell className="h-4 w-4 text-blue-600" aria-hidden="true" />实时动态与待办
            </h2>
            {onApprovals && <Button variant="ghost" onClick={onApprovals}>查看待办<ArrowRight className="h-3.5 w-3.5" aria-hidden="true" /></Button>}
          </div>
          {reminders.length ? <ul className="space-y-2">{reminders.map((item) => updateRow(item, false))}</ul> : <p className="text-xs text-slate-500">暂无新动态。</p>}
        </section>
      </div>
    </section>
  );
}
