"use client";

import { useState } from "react";
import { ArrowRight, Database, GitBranch, HardDrive, ShieldCheck } from "lucide-react";
import { Badge, Button, Card, PageHeader, Progress } from "@/components/ui";
import { api, formatBytes } from "@/lib/api";
import type { Drawer, User } from "@/lib/types";

export function AdminStorage({ token, user, drawers, onRefresh, onOpenGit, onOpenAssistants }: {
  token: string;
  user: User;
  drawers: Drawer[];
  onRefresh: () => Promise<void>;
  onOpenGit: () => void;
  onOpenAssistants: () => void;
}) {
  const [quotaDrafts, setQuotaDrafts] = useState<Record<string, string>>({});
  const [savingDrawerId, setSavingDrawerId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const quota = user.master_quota;
  const used = quota ? quota.used_bytes + quota.allocated_to_children_bytes : 0;
  const percent = quota?.quota_limit_bytes
    ? Math.min(100, Math.round((used / quota.quota_limit_bytes) * 100))
    : 0;
  return (
    <div className="space-y-5">
      <PageHeader icon={HardDrive} title="存储与同步" description="查看个人空间用量，进入文件同步和助手状态管理。" />
      <div className="grid gap-3 lg:grid-cols-2">
        <Card className="space-y-4 p-5">
          <div className="flex items-start justify-between gap-3">
            <div><h2 className="text-sm font-semibold text-slate-900">个人空间配额</h2><p className="mt-1 text-xs text-slate-500">用量来自当前账户的主配额池。</p></div>
            <Badge tone="blue">{quota ? formatBytes(quota.quota_limit_bytes) : "未配置"}</Badge>
          </div>
          {quota ? <>
            <Progress value={percent} tone={percent >= 90 ? "red" : percent >= 70 ? "amber" : "blue"} label="个人空间用量" />
            <div className="grid grid-cols-3 gap-2 text-xs">
              <div className="rounded-lg bg-slate-50 p-3"><span className="text-slate-500">已用</span><p className="mt-1 font-semibold text-slate-900">{formatBytes(quota.used_bytes)}</p></div>
              <div className="rounded-lg bg-slate-50 p-3"><span className="text-slate-500">协同划拨</span><p className="mt-1 font-semibold text-slate-900">{formatBytes(quota.allocated_to_children_bytes)}</p></div>
              <div className="rounded-lg bg-slate-50 p-3"><span className="text-slate-500">可用</span><p className="mt-1 font-semibold text-emerald-700">{formatBytes(quota.available_bytes)}</p></div>
            </div>
          </> : <p className="rounded-lg bg-slate-50 p-3 text-sm text-slate-500">当前账户没有可显示的空间配额。</p>}
          <Button size="sm" variant="outline" onClick={onOpenAssistants}><ShieldCheck className="h-4 w-4" />管理助手授权与状态<ArrowRight className="h-3.5 w-3.5" /></Button>
        </Card>
        <Card className="space-y-3 p-5">
          <div className="flex items-start justify-between gap-3">
            <div><h2 className="text-sm font-semibold text-slate-900">可访问抽屉配额</h2><p className="mt-1 text-xs text-slate-500">容量来自抽屉账本。公共或部门池不计入个人可用余额。</p></div>
            <Database className="h-5 w-5 text-indigo-600" aria-hidden="true" />
          </div>
          {drawers.length === 0 ? <p className="rounded-lg bg-slate-50 p-3 text-sm text-slate-500">当前没有可显示配额的抽屉。</p> : <ul className="space-y-2">
            {drawers.map((drawer) => {
              const canResize = drawer.drawer_type === "collab" && (drawer.owner_user_id === user.id || drawer.capabilities.includes("manage_quota"));
              const drawerUsed = drawer.quota.used_bytes + drawer.quota.allocated_to_children_bytes;
              const drawerPercent = drawer.quota.quota_limit_bytes > 0 ? Math.min(100, Math.round(drawerUsed / drawer.quota.quota_limit_bytes * 100)) : 0;
              const draft = quotaDrafts[drawer.id] ?? String(Math.ceil(drawer.quota.quota_limit_bytes / 1048576));
              return <li key={drawer.id} className="rounded-lg border border-slate-200 p-3">
                <div className="flex flex-wrap items-start justify-between gap-2"><div><p className="text-sm font-medium text-slate-900">{drawer.name}</p><p className="mt-1 text-xs text-slate-500">{drawer.drawer_type === "collab" ? "协同池" : drawer.drawer_type === "company_public" ? "公共池" : drawer.drawer_type === "department" ? "部门池" : "个人池"} · 已用 {formatBytes(drawer.quota.used_bytes)} · 可用 {formatBytes(drawer.quota.available_bytes)}</p></div><Badge tone={drawerPercent >= 90 ? "red" : drawerPercent >= 70 ? "amber" : "blue"}>{formatBytes(drawer.quota.quota_limit_bytes)}</Badge></div>
                <Progress className="mt-3" value={drawerPercent} tone={drawerPercent >= 90 ? "red" : drawerPercent >= 70 ? "amber" : "blue"} label={`${drawer.name}配额用量`} />
                {canResize && <form className="mt-3 flex flex-wrap items-end gap-2" onSubmit={async (event) => {
                  event.preventDefault();
                  const target = Number(draft);
                  if (!Number.isInteger(target) || target < 10) { setError("协同抽屉上限至少为 10 MB。"); return; }
                  setSavingDrawerId(drawer.id); setError(null);
                  try { await api.updateDrawer(token, drawer.id, { resize_quota_mb: target }); await onRefresh(); }
                  catch (saveError) { setError((saveError as Error).message || "配额调整失败。"); }
                  finally { setSavingDrawerId(null); }
                }}>
                  <label className="text-xs text-slate-600">协同池上限（MB）<input aria-label={`${drawer.name}协同池上限（MB）`} className="ui-input-sm mt-1 block w-36" type="number" min="10" step="1" value={draft} onChange={(event) => setQuotaDrafts((current) => ({ ...current, [drawer.id]: event.target.value }))} /></label>
                  <Button size="sm" variant="outline" disabled={savingDrawerId !== null}>{savingDrawerId === drawer.id ? "保存中…" : "更新上限"}</Button>
                </form>}
              </li>;
            })}
          </ul>}
          {error && <p role="alert" className="text-xs text-red-700">{error}</p>}
        </Card>
        <Card className="space-y-4 p-5">
          <div className="flex items-start justify-between gap-3">
            <div><h2 className="text-sm font-semibold text-slate-900">文件同步</h2><p className="mt-1 text-xs text-slate-500">文件夹 Git 中枢提供云端同步、变更预审和冲突处理。</p></div>
            <GitBranch className="h-5 w-5 text-blue-600" />
          </div>
          <div className="rounded-lg border border-slate-200 p-3 text-xs leading-5 text-slate-600">同步内容按当前账户可访问的抽屉范围管理。大文件使用对象存储，预审内容先提交到待审目录。</div>
          <Button size="sm" variant="outline" onClick={onOpenGit}>打开文件同步中心<ArrowRight className="h-3.5 w-3.5" /></Button>
          <p className="text-xs text-slate-500">本页不展示本机磁盘、助手家目录或尚未接入的计算节点指标。</p>
        </Card>
      </div>
    </div>
  );
}
