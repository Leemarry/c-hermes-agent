"use client";
import { useEffect, useState, type ReactNode } from "react";
import { ArrowRight, Database, GitBranch, HardDrive, ShieldCheck, Sliders } from "lucide-react";
import { Badge, Button, Card, InfoTip, PageHeader, Progress } from "@/components/ui";
import { PlatformLimitsCard } from "@/components/PlatformLimitsCard";
import { api, formatBytes } from "@/lib/api";
import type { CollabProjectPolicy, Drawer, User, UserGroup } from "@/lib/types";
function CardHead({ title, hint, children }: { title: string; hint: string; children?: ReactNode }) {
  return <div className="flex items-start justify-between gap-3"><div className="flex min-w-0 items-center gap-1.5"><h2 className="whitespace-nowrap text-sm font-semibold text-[#111112]">{title}</h2><InfoTip label={hint}>{hint}</InfoTip></div>{children}</div>;
}
export function AdminStorage({ token, user, drawers, users = [], groups = [], onRefresh, onOpenGit, onOpenAssistants }: {
  token: string; user: User; drawers: Drawer[]; users?: User[]; groups?: UserGroup[]; onRefresh: () => Promise<void>; onOpenGit: () => void; onOpenAssistants: () => void;
}) {
  const [quotaDrafts, setQuotaDrafts] = useState<Record<string, string>>({});
  const [savingDrawerId, setSavingDrawerId] = useState<string | null>(null); const [error, setError] = useState<string | null>(null);
  const canManageOrg = user.global_role === "super_admin" || (user.permissions || []).includes("admin.org.manage");
  const [policy, setPolicy] = useState<CollabProjectPolicy | null>(null);
  const [defaultLimitDraft, setDefaultLimitDraft] = useState("2048");
  const [revokedUsers, setRevokedUsers] = useState<string[]>([]);
  const [revokedGroups, setRevokedGroups] = useState<string[]>([]);
  const [savingPolicy, setSavingPolicy] = useState(false);
  const [policySaved, setPolicySaved] = useState<string | null>(null);
  useEffect(() => {
    if (!canManageOrg) return;
    void api.getCollabProjectPolicy(token).then((res) => {
      setPolicy(res);
      setDefaultLimitDraft(String(res.default_limit_mb));
      setRevokedUsers(res.revoked_user_ids || []);
      setRevokedGroups(res.revoked_group_ids || []);
    }).catch(() => null);
  }, [canManageOrg, token, drawers.length]);
  const savePolicy = async () => {
    const mb = Number(defaultLimitDraft);
    if (!Number.isInteger(mb) || mb < 16) { setError("默认单项目上限至少为 16 MB。"); return; }
    setSavingPolicy(true); setError(null); setPolicySaved(null);
    try {
      const next = await api.updateCollabProjectPolicy(token, {
        default_limit_mb: mb,
        revoked_user_ids: revokedUsers,
        revoked_group_ids: revokedGroups,
      });
      setPolicy(next);
      setPolicySaved("已保存企业协作项目策略（2 开关即时生效）");
      await onRefresh();
    } catch (e) { setError((e as Error).message || "保存策略失败"); } finally { setSavingPolicy(false); }
  };
  const quota = user.master_quota; const used = quota ? quota.used_bytes + quota.allocated_to_children_bytes : 0;
  const percent = quota?.quota_limit_bytes ? Math.min(100, Math.round((used / quota.quota_limit_bytes) * 100)) : 0;
  const resize = async (drawer: Drawer, draft: string) => {
    const target = Number(draft);
    if (!Number.isInteger(target) || target < 10) { setError("协同空间上限至少为 10 MB。"); return; }
    setSavingDrawerId(drawer.id); setError(null);
    try { await api.updateDrawer(token, drawer.id, { resize_quota_mb: target }); await onRefresh(); }
    catch (saveError) { setError((saveError as Error).message || "配额调整失败。"); } finally { setSavingDrawerId(null); }
  };
  return (
    <div className="space-y-5">
      <PageHeader icon={HardDrive} title="存储与同步" description="查看个人空间用量，进入文件同步和助手状态管理。" />
      <div className="grid gap-3 lg:grid-cols-2">
        <Card className="space-y-4 p-5">
          <CardHead title="个人空间配额" hint="用量来自当前账户的主配额池。"><Badge tone="blue">{quota ? formatBytes(quota.quota_limit_bytes) : "未配置"}</Badge></CardHead>
          {quota ? (<>
            <Progress value={percent} tone={percent >= 90 ? "red" : percent >= 70 ? "amber" : "blue"} label="个人空间用量" />
            <div className="grid grid-cols-3 gap-2 text-xs">{([["已用", formatBytes(quota.used_bytes), "text-[#111112]"], ["协同划拨", formatBytes(quota.allocated_to_children_bytes), "text-[#111112]"], ["可用", formatBytes(quota.available_bytes), "text-emerald-700"]] as const).map(([label, value, tone]) => (
              <div key={label} className="rounded-xl bg-[#f7f7f8] p-3"><span className="text-[#8e8e93]">{label}</span><p className={`mt-1 font-semibold ${tone}`}>{value}</p></div>
            ))}</div>
          </>) : <p className="rounded-xl bg-[#f7f7f8] p-3 text-sm text-[#8e8e93]">当前账户没有可显示的空间配额。</p>}
          <Button size="sm" variant="outline" onClick={onOpenAssistants} icon={<ShieldCheck className="h-4 w-4" strokeWidth={1.75} />}>管理助手授权与状态<ArrowRight className="h-3.5 w-3.5" strokeWidth={1.75} /></Button>
        </Card>
        <Card className="space-y-3 p-5">
          <CardHead title="可访问空间配额" hint="容量来自空间账本。公共或部门池不计入个人可用余额。"><Database className="h-5 w-5 text-[#0071e3]" strokeWidth={1.75} aria-hidden="true" /></CardHead>
          {drawers.length === 0 ? <p className="rounded-xl bg-[#f7f7f8] p-3 text-sm text-[#8e8e93]">当前没有可显示配额的空间。</p> : (
            <ul className="divide-y divide-black/[0.05]">{drawers.map((drawer) => {
              const canResize = drawer.drawer_type === "collab" && (drawer.owner_user_id === user.id || drawer.capabilities.includes("manage_quota"));
              const drawerUsed = drawer.quota.used_bytes + drawer.quota.allocated_to_children_bytes; const drawerPercent = drawer.quota.quota_limit_bytes > 0 ? Math.min(100, Math.round(drawerUsed / drawer.quota.quota_limit_bytes * 100)) : 0;
              const draft = quotaDrafts[drawer.id] ?? String(Math.ceil(drawer.quota.quota_limit_bytes / 1048576));
              const tone = drawerPercent >= 90 ? "red" : drawerPercent >= 70 ? "amber" : "blue";
              return (<li key={drawer.id} className="space-y-2 py-3 first:pt-0 last:pb-0">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div><p className="text-sm font-medium text-[#111112]">{drawer.name}</p><p className="mt-0.5 text-xs text-[#8e8e93]">{drawer.drawer_type === "collab" ? "协同池" : drawer.drawer_type === "company_public" ? "公共池" : drawer.drawer_type === "department" ? "部门池" : "个人池"} · 已用 {formatBytes(drawer.quota.used_bytes)} · 可用 {formatBytes(drawer.quota.available_bytes)}</p></div>
                  <Badge tone={tone}>{formatBytes(drawer.quota.quota_limit_bytes)}</Badge></div>
                <Progress value={drawerPercent} tone={tone} label={`${drawer.name}配额用量`} />
                {canResize && (<form className="flex flex-wrap items-end gap-2" onSubmit={(event) => { event.preventDefault(); void resize(drawer, draft); }}>
                  <label className="text-xs text-[#666668]">协同池上限（MB）<input aria-label={`${drawer.name}协同池上限（MB）`} className="ui-input-sm mt-1 block w-36" type="number" min="10" step="1" value={draft} onChange={(event) => setQuotaDrafts((current) => ({ ...current, [drawer.id]: event.target.value }))} /></label>
                  <Button size="sm" variant="outline" disabled={savingDrawerId !== null}>{savingDrawerId === drawer.id ? "保存中…" : "更新上限"}</Button>
                </form>)}
              </li>);
            })}</ul>
          )}
          {error && <p role="alert" className="text-xs text-red-700">{error}</p>}
        </Card>
        <Card className="space-y-3 p-5">
          <CardHead title="文件同步" hint="文件夹 Git 中枢提供云端同步、变更预审和冲突处理。同步内容按当前账户可访问的空间范围管理。大文件使用对象存储，预审内容先提交到待审目录。本页不展示本机磁盘、助手家目录或尚未接入的计算节点指标。"><GitBranch className="h-5 w-5 text-[#0071e3]" strokeWidth={1.75} /></CardHead>
          <Button size="sm" variant="outline" onClick={onOpenGit}>打开文件同步中心<ArrowRight className="h-3.5 w-3.5" strokeWidth={1.75} /></Button>
        </Card>
        {canManageOrg && policy && (
          <Card className="space-y-4 p-5 lg:col-span-2">
            <CardHead title="协作项目存储治理（企业池 0 预占 · 2 开关）" hint="新建协作项目占 0 字节，上传文件按实际字节计入企业存储总池；管理员只需管「谁能建项」与「单项目上限」。">
              <Sliders className="h-5 w-5 text-[#0071e3]" strokeWidth={1.75} />
            </CardHead>
            <div className="grid gap-4 md:grid-cols-2">
              <div className="space-y-2 rounded-xl bg-[#f7f7f8] p-3.5">
                <p className="text-xs font-semibold text-[#111112]">开关 1 · 单项目空间上限（按实际用量计算）</p>
                <p className="text-[11px] text-[#6e6e73]">
                  企业公共池已用 {formatBytes(policy.org_public_quota.used_bytes)} / 总量 {formatBytes(policy.org_public_quota.quota_limit_bytes)}
                </p>
                <div className="flex items-end gap-2">
                  <label className="text-xs text-[#666668]">
                    新项目默认上限（MB，2048 = 2 GB）
                    <input className="ui-input-sm mt-1 block w-40 bg-white" type="number" min={16} step={64} value={defaultLimitDraft} onChange={(e) => setDefaultLimitDraft(e.target.value)} />
                  </label>
                  <Button size="sm" variant="primary" loading={savingPolicy} onClick={() => void savePolicy()}>保存两项开关</Button>
                </div>
              </div>
              <div className="space-y-2 rounded-xl bg-[#f7f7f8] p-3.5">
                <p className="text-xs font-semibold text-[#111112]">开关 2 · 谁可新建协作项目（默认全员，可勾选收回）</p>
                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <p className="text-[11px] text-[#6e6e73]">收回指定员工建项权</p>
                    <div className="mt-1 max-h-24 space-y-1 overflow-auto rounded-lg border border-black/[0.06] bg-white p-1.5">
                      {users.filter((u) => u.global_role !== "super_admin").map((u) => {
                        const checked = revokedUsers.includes(u.id);
                        return (
                          <label key={u.id} className="flex cursor-pointer items-center gap-1.5 text-[11px] text-[#111112]">
                            <input type="checkbox" checked={checked} onChange={(e) => setRevokedUsers(e.target.checked ? [...revokedUsers, u.id] : revokedUsers.filter((id) => id !== u.id))} />
                            <span className="truncate">{u.display_name}</span>
                          </label>
                        );
                      })}
                    </div>
                  </div>
                  <div>
                    <p className="text-[11px] text-[#6e6e73]">收回指定小组建项权</p>
                    <div className="mt-1 max-h-24 space-y-1 overflow-auto rounded-lg border border-black/[0.06] bg-white p-1.5">
                      {groups.length === 0 ? <p className="text-[11px] text-[#8e8e93]">暂无小组</p> : groups.map((g) => {
                        const checked = revokedGroups.includes(g.id);
                        return (
                          <label key={g.id} className="flex cursor-pointer items-center gap-1.5 text-[11px] text-[#111112]">
                            <input type="checkbox" checked={checked} onChange={(e) => setRevokedGroups(e.target.checked ? [...revokedGroups, g.id] : revokedGroups.filter((id) => id !== g.id))} />
                            <span className="truncate">{g.name}</span>
                          </label>
                        );
                      })}
                    </div>
                  </div>
                </div>
              </div>
            </div>
            {policySaved && <p className="text-xs font-medium text-emerald-700">{policySaved}</p>}
            {policy.projects.length > 0 && (
              <div className="space-y-1.5">
                <p className="text-xs font-semibold text-[#111112]">各协作项目实际占用（共 {policy.projects.length} 个）</p>
                <div className="divide-y divide-black/[0.05] rounded-xl border border-black/[0.06] bg-white px-3">
                  {policy.projects.map((proj) => (
                    <div key={proj.drawer_id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-xs">
                      <div className="min-w-0">
                        <span className="font-medium text-[#111112]">{proj.name}</span>
                        <span className="ml-2 text-[#8e8e93]">负责人：{proj.owner_name} · {proj.pool_type === "collab_project" ? "企业池 0 预占" : "个人划拨"}</span>
                      </div>
                      <span className="tabular-nums text-[#3a3a3c]">{formatBytes(proj.used_bytes)} / {formatBytes(proj.quota_limit_bytes)}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </Card>
        )}
        {canManageOrg && <PlatformLimitsCard token={token} onChanged={onRefresh} />}
      </div>
    </div>
  );
}
