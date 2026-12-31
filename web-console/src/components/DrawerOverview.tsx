"use client";
import { useState } from "react";
import { ArrowRight, Bell, Building2, FileText, Folder, FolderLock, Plus, Search, Upload } from "lucide-react";
import { formatBytes } from "@/lib/api";
import { accessRoleLabel, eventTypeLabel, EVENT_TYPE_LABELS } from "@/lib/displayLabels";
import type { Drawer, NotificationInboxItem, QuotaSummary } from "@/lib/types";
import { AiMark, Badge, Button, cn } from "./ui";
const drawerTypes = {
  personal: { label: "个人", icon: FolderLock, badge: "gray", accent: "bg-[#f3f4f5] text-[#515154]", bar: "bg-[#1d1d1f]/70" }, collab: { label: "协同", icon: Folder, badge: "gray", accent: "bg-[#f3f4f5] text-[#515154]", bar: "bg-[#1d1d1f]/70" },
  department: { label: "部门", icon: Building2, badge: "gray", accent: "bg-[#f3f4f5] text-[#515154]", bar: "bg-[#1d1d1f]/70" }, company_public: { label: "公共", icon: Folder, badge: "gray", accent: "bg-[#f3f4f5] text-[#515154]", bar: "bg-[#1d1d1f]/70" },
};
const filters = [ { key: "all", label: "全部" }, { key: "personal", label: "个人" }, { key: "collab", label: "协同" }, { key: "public", label: "公共" }, ] as const;
type DrawerFilter = (typeof filters)[number]["key"];
const isIncluded = (drawer: Drawer, filter: DrawerFilter) =>
  filter === "all" || drawer.drawer_type === filter || (filter === "public" && (drawer.drawer_type === "department" || drawer.drawer_type === "company_public"));
const updateTypes = new Set(["drawer.file_published", "asset.updated", "asset.promoted", "wiki.updated", "lineage.source_changed"]);
const dateFormat = new Intl.DateTimeFormat("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
function DrawerCard({ drawer, onOpen }: { drawer: Drawer; onOpen: (id: string) => void }) {
  const type = drawerTypes[drawer.drawer_type];
  const { quota } = drawer;
  const percent = quota?.quota_limit_bytes > 0 ? Math.min(100, Math.max(0, Math.round(quota.used_bytes / quota.quota_limit_bytes * 100))) : 0;
  return (
    <button type="button" onClick={() => onOpen(drawer.id)} className="ui-card ui-press flex min-w-0 cursor-pointer flex-col gap-2.5 p-4 text-left hover:border-[#0071e3]/30 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0071e3]">
      <span className="flex w-full items-center justify-between gap-2">
        <span className="flex min-w-0 items-center gap-2.5"><span className={cn("grid h-8 w-8 shrink-0 place-items-center rounded-lg", type.accent)}><type.icon className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" /></span><span className="break-words text-sm font-semibold text-[#111112]">{drawer.name}</span></span>
        <Badge tone={type.badge} className="shrink-0">{type.label}</Badge>
      </span>
      <span className="line-clamp-2 min-h-8 break-words text-xs leading-relaxed text-[#666668]">{drawer.description || "暂无抽屉简介"}</span>
      {quota?.quota_limit_bytes > 0 && <span className="block w-full overflow-hidden rounded-full bg-[#f2f2f7]" aria-hidden="true"><span className={cn("block h-1.5 rounded-full", type.bar)} style={{ width: `${percent}%` }} /></span>}
      <span className="flex w-full flex-wrap items-center justify-between gap-x-2 gap-y-1 text-[11px] text-[#8e8e93]">
        {quota?.quota_limit_bytes > 0 && <span>已用 {formatBytes(quota.used_bytes)} / {formatBytes(quota.quota_limit_bytes)}</span>}<span>{drawer.effective_role === "collection_scoped" ? "仅限授权目录" : drawer.effective_role && accessRoleLabel(drawer.effective_role)}</span>
      </span>
    </button>
  );
}
type Props = {
  drawers: Drawer[]; discoverable: Drawer[]; updates: NotificationInboxItem[]; quota?: QuotaSummary | null;
  onOpen: (id: string) => void; onApply: (drawer: Drawer) => void; onCreate?: () => void; onSearch: () => void;
  onAsk?: () => void; onApprovals?: () => void; onUpload?: () => void; onUpdate?: (item: NotificationInboxItem) => void;
};
export function DrawerOverview({ drawers, discoverable, updates, quota, onOpen, onApply, onCreate, onSearch, onAsk, onApprovals, onUpload, onUpdate }: Props) {
  const [filter, setFilter] = useState<DrawerFilter>("all");
  const drawerById = new Map(drawers.map((drawer) => [drawer.id, drawer]));
  const visibleUpdates = updates.filter((item) => {
    const id = item.payload_json?.drawer_id, drawer = id ? drawerById.get(id) : undefined;
    return !id || (drawer?.effective_role && drawer.effective_role !== "collection_scoped");
  });
  const recent = visibleUpdates.filter((item) => item.payload_json?.drawer_id && updateTypes.has(item.event_type)).slice(0, 4);
  const reminders = visibleUpdates.filter((item) => !updateTypes.has(item.event_type)).slice(0, 4);
  const filteredDrawers = drawers.filter((drawer) => isIncluded(drawer, filter));
  const joinableDrawers = discoverable.filter((drawer) => !drawerById.has(drawer.id) && drawer.join_policy === "approval_required");
  const updateRow = (item: NotificationInboxItem, isRecent: boolean) => {
    const id = item.payload_json?.drawer_id;
    const label = Object.hasOwn(EVENT_TYPE_LABELS, item.event_type) ? eventTypeLabel(item.event_type) : item.event_type === "lineage.source_changed" ? "原始资料已更新" : "工作台通知";
    const date = new Date(item.created_at);
    const className = cn("flex w-full items-start gap-2.5 rounded-xl p-2.5 text-left",
      isRecent ? "border border-black/[0.06] bg-[#f7f7f8]" : item.payload_json?.urgency === "high" ? "bg-amber-50" : "bg-blue-50/60",
      onUpdate && "cursor-pointer hover:bg-[#0071e3]/[0.07] focus-visible:outline-2 focus-visible:outline-[#0071e3]");
    const content = (
      <>
        {isRecent && <FileText className="mt-0.5 h-4 w-4 shrink-0 text-[#0071e3]" strokeWidth={1.75} aria-hidden="true" />}
        <span className="min-w-0 grow">
          <span className="block break-words text-xs font-medium text-[#111112]">{item.payload_json?.summary || label}</span>
          <span className="mt-0.5 block break-words text-[11px] text-[#8e8e93]">{id ? drawerById.get(id)?.name + " · " : ""}{label}{!Number.isNaN(date.getTime()) && <> · <time dateTime={item.created_at}>{dateFormat.format(date)}</time></>}</span>
        </span>
        {!item.is_read && <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[#0071e3]" aria-label="未读" />}
      </>
    );
    return <li key={item.id}>{onUpdate ? <button type="button" className={className} onClick={() => onUpdate(item)}>{content}</button> : <div className={className}>{content}</div>}</li>;
  };
  return (
    <section aria-labelledby="drawer-overview-title" className="space-y-3.5">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 id="drawer-overview-title" className="ui-title-xl">知识抽屉</h1>
          <p className="mt-0.5 text-xs leading-relaxed text-[#8e8e93]">文件和团队知识，都在这里。</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {onCreate && <Button variant="outline" icon={<Plus className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />} onClick={onCreate}>新建抽屉</Button>}{onUpload && <Button icon={<Upload className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />} onClick={onUpload}>上传图片 / 文档</Button>}
        </div>
      </header>
      <div className="ui-composer flex flex-wrap items-center gap-2 py-1.5 pl-4 pr-1.5">
        <button type="button" onClick={onSearch} className="flex min-w-0 grow items-center gap-2 py-2 text-left text-[13px] text-[#8e8e93] transition hover:text-[#1d1d1f] focus-visible:outline-2 focus-visible:outline-[#0071e3]"><Search className="h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />搜索文件、图片和知识页</button>
        {onAsk && <button type="button" onClick={onAsk} className="ui-press inline-flex h-9 shrink-0 items-center gap-1.5 rounded-full bg-[#0071e3] px-3.5 text-xs font-semibold text-white transition hover:bg-[#0077ed] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0071e3]"><AiMark className="h-3.5 w-3.5" />问助手</button>}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <div role="group" aria-label="抽屉分类" className="flex flex-wrap gap-1.5">
          {filters.map(({ key, label }) => (
            <button key={key} type="button" aria-pressed={key === filter} onClick={() => setFilter(key)} className={cn("ui-press cursor-pointer rounded-full px-3 py-1.5 text-xs font-medium transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0071e3]", key === filter ? "bg-[#0071e3] text-white" : "bg-black/[0.045] text-[#3a3a3c] hover:bg-black/[0.07]")}>{label}<span className="ml-1 text-[11px] tabular-nums opacity-60">{drawers.filter((drawer) => isIncluded(drawer, key)).length}</span></button>
          ))}
        </div>
        {quota && <p className="text-xs tabular-nums text-[#8e8e93]">已用 {formatBytes(quota.used_bytes)} / {formatBytes(quota.quota_limit_bytes)}{quota.allocated_to_children_bytes > 0 ? ` · 已划拨 ${formatBytes(quota.allocated_to_children_bytes)}` : ""}</p>}
      </div>
      {filteredDrawers.length ? <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3"> {filteredDrawers.map((drawer) => <DrawerCard key={drawer.id} drawer={drawer} onOpen={onOpen} />)} </div> : <p className="ui-card p-4 text-sm text-[#8e8e93]">这里还没有内容。</p>}
      {joinableDrawers.length > 0 && (
        <section aria-labelledby="drawer-overview-discovery">
          <h2 id="drawer-overview-discovery" className="mb-2 text-sm font-semibold text-[#111112]">可申请加入的抽屉</h2>
          <ul className="grid gap-3 sm:grid-cols-2">
            {joinableDrawers.map((drawer) => (
              <li key={drawer.id} className="ui-card flex min-w-0 items-center justify-between gap-2 px-3 py-2"><span className="break-words text-sm text-[#3a3a3c]">{drawer.name}</span><Button variant="outline" className="shrink-0" aria-label={`申请加入${drawer.name}`} onClick={() => onApply(drawer)}>申请加入</Button></li>
            ))}
          </ul>
        </section>
      )}
      <div className="grid items-start gap-3 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <section aria-labelledby="drawer-overview-recent" className="ui-card min-w-0 space-y-2.5 p-4">
          <h2 id="drawer-overview-recent" className="text-sm font-semibold text-[#111112]">最近更新</h2>
          {recent.length ? <ul className="space-y-2">{recent.map((item) => updateRow(item, true))}</ul> : <p className="text-xs text-[#8e8e93]">暂无更新。</p>}
        </section>
        <section aria-labelledby="drawer-overview-reminders" className="ui-card min-w-0 space-y-2.5 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 id="drawer-overview-reminders" className="flex items-center gap-2 text-sm font-semibold text-[#111112]"><Bell className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} aria-hidden="true" />实时动态与待办</h2>
            {onApprovals && <Button variant="ghost" onClick={onApprovals}>查看待办<ArrowRight className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" /></Button>}
          </div>
          {reminders.length ? <ul className="space-y-2">{reminders.map((item) => updateRow(item, false))}</ul> : <p className="text-xs text-[#8e8e93]">暂无新动态。</p>}
        </section>
      </div>
    </section>
  );
}
