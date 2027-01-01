"use client";
import React, { useCallback, useEffect, useState } from "react";
import { Check, Loader2, Lock, Save, ShieldAlert } from "lucide-react";
import { Badge, Button, Card, InfoTip, Skeleton, Switch, cn, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import { roleLabel } from "@/lib/displayLabels";
import type { RbacConfig, User, UserGroup } from "@/lib/types";
interface Props { token: string; users: User[]; groups: UserGroup[]; onRefreshAll?: () => Promise<void>; }
const EDITABLE_ROLES = ["tenant_admin", "sub_admin", "auditor", "employee"] as const;
const GROUP_LABEL: Record<string, string> = { admin: "通用能力 · 管理后台与组织", skill: "通用能力 · 技能与配方库", relay: "通用能力 · 跨部门接力" };
const chipClass = (checked: boolean, locked = false) =>
  cn(
    "flex cursor-pointer items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs transition-colors",
    locked && "cursor-not-allowed opacity-50",
    checked ? "border-[#0071e3]/40 bg-[#0071e3]/10 text-[#111112]" : "border-black/[0.08] text-[#666668] hover:border-black/[0.16]",
  );
function groupMeta(group: string): { title: string; isBiz: boolean } {
  if (group.startsWith("biz:")) return { title: `已启用业务模块 · ${group.slice(4)}`, isBiz: true };
  return { title: GROUP_LABEL[group] || "通用能力", isBiz: false };
}
export function RbacPermissionsCard({ token, users, groups, onRefreshAll }: Props) {
  const toast = useToast();
  const [config, setConfig] = useState<RbacConfig | null>(null);
  const [roles, setRoles] = useState<Record<string, string[]>>({});
  const [groupPerms, setGroupPerms] = useState<Record<string, string[]>>({});
  const [groupMembers, setGroupMembers] = useState<Record<string, string[]>>({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState<string | null>(null);
  const [view, setView] = useState<"roles" | "groups">("roles");
  const applyConfig = useCallback((next: RbacConfig) => {
    setConfig(next);
    setRoles(Object.fromEntries(EDITABLE_ROLES.map((r) => [r, [...(next.roles[r] || [])]])));
    setGroupPerms(Object.fromEntries(groups.map((g) => [g.id, [...(next.groups[g.id] || [])]])));
    setGroupMembers(Object.fromEntries(groups.map((g) => [g.id, [...(g.member_user_ids || [])]])));
  }, [groups]);
  useEffect(() => {
    let alive = true;
    api.getRbacConfig(token).then(
      (data) => { if (!alive) return; applyConfig(data); setLoading(false); },
      (err) => { if (!alive) return; setLoading(false); toast.error((err as Error).message || "加载 RBAC 配置失败"); },
    );
    return () => { alive = false; };
  }, [token, applyConfig, toast]);
  const togglePerm = (list: string[], key: string, checked: boolean) =>
    checked ? Array.from(new Set([...list, key])) : list.filter((k) => k !== key);
  const runSave = (key: string, fallback: string, action: () => Promise<void>) => {
    if (saving) return;
    setSaving(key);
    void (async () => { try { await action(); } catch (err) { toast.error((err as Error).message || fallback); } finally { setSaving(null); } })();
  };
  const saveRole = (role: (typeof EDITABLE_ROLES)[number]) =>
    runSave(`role-${role}`, "保存角色权限失败", async () => {
      const next = await api.updateRoleRbac(token, role, roles[role] || []);
      applyConfig(next);
      toast.success(`已保存「${roleLabel(role)}」权限模板，并写入审计日志`);
    });
  const saveGroup = (group: UserGroup) =>
    runSave(`group-${group.id}`, "保存用户组权限失败", async () => {
      await api.updateGroupMembers(token, group.id, groupMembers[group.id] || []);
      const next = await api.updateGroupRbac(token, group.id, groupPerms[group.id] || []);
      applyConfig(next);
      toast.success(`已保存用户组「${group.name}」成员与权限覆盖，并写入审计日志`);
      await onRefreshAll?.();
    });
  if (loading) {
    return (
      <Card className="space-y-3 p-5">
        <Skeleton className="h-6 w-48" />
        <Skeleton className="h-28 w-full" />
      </Card>
    );
  }
  if (!config) return null;
  const lockedReason = (key: string) =>
    config.catalog.find((item) => item.key === key)?.redline_locked ? "红线锁死：仅总监管拥有，任何模板都无法下放" : "";
  const catalogGroups: Array<{ group: string; title: string; isBiz: boolean; items: RbacConfig["catalog"] }> = [];
  for (const perm of config.catalog) {
    const grp = perm.group || "admin";
    const bucket = catalogGroups.find((item) => item.group === grp);
    if (bucket) bucket.items.push(perm);
    else catalogGroups.push({ group: grp, ...groupMeta(grp), items: [perm] });
  }
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 items-center gap-1.5">
          <h2 className="whitespace-nowrap text-[18px] font-semibold tracking-tight text-[#111112]">角色与菜单权限</h2>
          <InfoTip label="只控制后台菜单与功能入口（全公司范围），不替代文件权限；总监管恒有全部权限，红线项不可下放。改动后写入操作记录。">只控制后台菜单与功能入口（全公司范围），不替代文件权限；总监管恒有全部权限，红线项不可下放。改动后写入操作记录。</InfoTip>
        </div>
        <div className="flex items-center gap-1 rounded-lg border border-[#e5e7eb] bg-[#f6f7f9] p-0.5" role="tablist" aria-label="权限配置视图">
          <button type="button" role="tab" aria-selected={view === "roles"} onClick={() => setView("roles")}
            className={cn("rounded-md px-3 py-1.5 text-[13px] font-medium transition", view === "roles" ? "bg-white text-[#111112] shadow-sm" : "text-[#6b7280] hover:text-[#111112]")}>角色权限</button>
          <button type="button" role="tab" aria-selected={view === "groups"} onClick={() => setView("groups")}
            className={cn("rounded-md px-3 py-1.5 text-[13px] font-medium transition", view === "groups" ? "bg-white text-[#111112] shadow-sm" : "text-[#6b7280] hover:text-[#111112]")}>用户组权限{groups.length > 0 ? ` · ${groups.length}` : ""}</button>
        </div>
      </div>

      <div className="ui-tab-stage h-[calc(100dvh-220px)] min-h-[320px] overflow-y-auto overscroll-contain pr-1">
      {view === "roles" ? (
        <Card className="p-4">
          <div className="flex flex-wrap items-center justify-between gap-2 pb-2">
            <div className="flex items-center gap-1.5">
              <h3 className="flex items-center gap-2 whitespace-nowrap text-[14px] font-semibold text-[#111112]"><ShieldAlert className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} /> 角色权限模板</h3>
              <InfoTip label={`总监管（SuperAdmin）恒拥有全部 ${config.catalog.length} 项 · 悬停权限名称可看说明`}>总监管（SuperAdmin）恒拥有全部 {config.catalog.length} 项 · 悬停权限名称可看说明</InfoTip>
            </div>
          </div>
          <div className="overflow-x-auto">
            <table className="ui-table rbac-table">
              <thead><tr>
                <th scope="col">权限点</th>
                {EDITABLE_ROLES.map((role) => (
                  <th key={role} scope="col" className="text-center">
                    <span className="inline-flex items-center gap-1.5">
                      <span className="whitespace-nowrap">{roleLabel(role)}</span>
                      <button type="button" disabled={saving === `role-${role}`} onClick={() => saveRole(role)}
                        aria-label={`保存${roleLabel(role)}权限`} title={`保存${roleLabel(role)}权限`}
                        className="ui-press inline-flex h-6 w-6 items-center justify-center rounded-md text-[#0071e3] transition hover:bg-[#0071e3]/10 disabled:opacity-50">
                        {saving === `role-${role}` ? <Loader2 className="h-3.5 w-3.5 animate-spin" strokeWidth={1.75} /> : <Check className="h-3.5 w-3.5" strokeWidth={1.75} />}
                      </button>
                    </span>
                  </th>
                ))}
              </tr></thead>
              <tbody>
                {catalogGroups.map((section) => (
                  <React.Fragment key={section.group}>
                    <tr>
                      <td colSpan={EDITABLE_ROLES.length + 1} className="bg-[#f7f7f8] py-0.5 text-[11px] font-semibold text-[#111112]">
                        <span className="inline-flex items-center gap-2">{section.title}<Badge tone={section.isBiz ? "indigo" : "gray"}>{section.isBiz ? "业务模块" : "通用能力"}</Badge></span>
                      </td>
                    </tr>
                    {section.items.map((perm) => (
                      <tr key={perm.key}>
                        <td title={perm.desc}>
                          <div className="flex items-center gap-2 whitespace-nowrap">
                            <span className="font-medium text-[#111112]">{perm.label}</span>
                            <span className="font-mono text-[11px] text-[#8e8e93]">{perm.key}</span>
                            {perm.redline_locked && <span className="inline-flex items-center gap-0.5 text-[11px] font-semibold text-red-600" title={lockedReason(perm.key)}><Lock className="h-3 w-3" strokeWidth={1.75} />红线锁定</span>}
                          </div>
                        </td>
                        {EDITABLE_ROLES.map((role) => {
                          const locked = perm.redline_locked || perm.super_admin_only;
                          return (
                            <td key={role} className="text-center">
                              <Switch size="sm" disabled={locked} checked={!locked && (roles[role] || []).includes(perm.key)}
                                label={`${roleLabel(role)}-${perm.label}`}
                                onChange={(next) => setRoles((prev) => ({ ...prev, [role]: togglePerm(prev[role] || [], perm.key, next) }))} />
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </React.Fragment>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      ) : (
        <Card className="p-4">
          <div className="flex items-center gap-2.5">
            <span className="ui-page-icon"><Save className="h-4 w-4" strokeWidth={1.75} /></span>
            <div className="flex items-center gap-1.5">
              <h3 className="whitespace-nowrap text-[14px] font-semibold text-[#111112]">用户组权限覆盖与成员维护</h3>
              <InfoTip label="用户组权限叠加到组内成员的有效权限上（红线项同样不可开启）；可随时增删成员并保存。">用户组权限叠加到组内成员的有效权限上（红线项同样不可开启）；可随时增删成员并保存。</InfoTip>
            </div>
          </div>
          {groups.length === 0 ? (
            <p className="mt-4 rounded-lg bg-[#f7f8fa] px-3 py-6 text-center text-sm text-[#8e8e93]">暂无用户组</p>
          ) : (
            <div className="mt-3 divide-y divide-black/[0.05]">
              {groups.map((group) => (
                <div key={group.id} className="space-y-3 py-3 first:pt-1 last:pb-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="min-w-0">
                      <span className="text-sm font-semibold text-[#111112]">{group.name}</span>
                    </div>
                    <Button size="xs" variant="primary" loading={saving === `group-${group.id}`} onClick={() => saveGroup(group)}>保存用户组</Button>
                  </div>
                  <div>
                    <div className="mb-1.5 text-[11px] font-semibold text-[#8e8e93]">成员</div>
                    <div className="flex flex-wrap gap-2">
                      {users.map((u) => {
                        const checked = (groupMembers[group.id] || []).includes(u.id);
                        return (
                          <label key={u.id} className={chipClass(checked)}>
                            <input type="checkbox" checked={checked} onChange={(e) => setGroupMembers((prev) => ({ ...prev, [group.id]: togglePerm(prev[group.id] || [], u.id, e.target.checked) }))} />
                            {u.display_name} (@{u.username})
                          </label>
                        );
                      })}
                    </div>
                  </div>
                  <div className="space-y-2">
                    <div className="text-[11px] font-semibold text-[#8e8e93]">权限覆盖</div>
                    {catalogGroups.map((section) => (
                      <div key={section.group} className="space-y-1">
                        <div className="text-[11px] font-medium text-[#666668]">{section.title}</div>
                        <div className="flex flex-wrap gap-2">
                          {section.items.map((perm) => {
                            const locked = perm.redline_locked || perm.super_admin_only;
                            const checked = (groupPerms[group.id] || []).includes(perm.key);
                            return (
                              <label key={perm.key} title={locked ? lockedReason(perm.key) : perm.desc} className={chipClass(checked, locked)}>
                                <input type="checkbox" disabled={locked} checked={!locked && checked} onChange={(e) => setGroupPerms((prev) => ({ ...prev, [group.id]: togglePerm(prev[group.id] || [], perm.key, e.target.checked) }))} />
                                {perm.label}
                              </label>
                            );
                          })}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>
      )}
      </div>
    </div>
  );
}
