"use client";
import React, { useCallback, useEffect, useState } from "react";
import { Lock, Save, ShieldAlert } from "lucide-react";
import { Badge, Button, Card, Skeleton, cn, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import { roleLabel } from "@/lib/displayLabels";
import type { RbacConfig, User, UserGroup } from "@/lib/types";
interface Props { token: string; users: User[]; groups: UserGroup[]; onRefreshAll?: () => Promise<void>; }
const EDITABLE_ROLES = ["tenant_admin", "sub_admin", "auditor", "employee"] as const;
const GROUP_LABEL: Record<string, string> = { admin: "底座通用 · 管理后台与组织", skill: "底座通用 · 技能与配方库", relay: "底座通用 · 跨部门接力" };
const chipClass = (checked: boolean, locked = false) =>
  cn(
    "flex cursor-pointer items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs transition-colors",
    locked && "cursor-not-allowed opacity-50",
    checked ? "border-[#0071e3]/40 bg-[#0071e3]/10 text-[#111112]" : "border-black/[0.08] text-[#666668] hover:border-black/[0.16]",
  );
function groupMeta(group: string): { title: string; isBiz: boolean } {
  if (group.startsWith("biz:")) return { title: `已启用业务模块 · ${group.slice(4)}（仅本企业已开通展示，停用即隐藏）`, isBiz: true };
  return { title: GROUP_LABEL[group] || "底座通用权限", isBiz: false };
}
export function RbacPermissionsCard({ token, users, groups, onRefreshAll }: Props) {
  const toast = useToast();
  const [config, setConfig] = useState<RbacConfig | null>(null);
  const [roles, setRoles] = useState<Record<string, string[]>>({});
  const [groupPerms, setGroupPerms] = useState<Record<string, string[]>>({});
  const [groupMembers, setGroupMembers] = useState<Record<string, string[]>>({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState<string | null>(null);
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
    <div className="space-y-5">
      <Card className="p-5">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="flex items-start gap-3">
            <span className="ui-page-icon"><ShieldAlert className="h-4 w-4" strokeWidth={1.75} /></span>
            <div>
              <h3 className="ui-title">角色与菜单权限模板</h3>
              <p className="ui-subtitle mt-0.5">主体：角色 / 用户组 · 作用：仅控制后台页面与功能入口（租户级），不替代抽屉文件数据 ACL；与「AI 授权与通知」中的 Agent 委托开关互不混淆。总监管恒拥有全部权限，红线项不可下放。</p>
            </div>
          </div>
          <Badge tone="indigo">仅总监管可修改 · 全程审计</Badge>
        </div>
        <div className="mt-4 overflow-x-auto">
          <table className="ui-table">
            <thead><tr>
              <th scope="col">权限点（底座通用与业务模块已分组）</th>
              {EDITABLE_ROLES.map((role) => <th key={role} scope="col" className="text-center">{roleLabel(role)}</th>)}
            </tr></thead>
            <tbody>
              {catalogGroups.map((section) => (
                <React.Fragment key={section.group}>
                  <tr>
                    <td colSpan={EDITABLE_ROLES.length + 1} className="bg-[#f7f7f8] py-1.5 text-[11px] font-semibold text-[#111112]">
                      <span className="inline-flex items-center gap-2">{section.title}<Badge tone={section.isBiz ? "indigo" : "gray"}>{section.isBiz ? "业务模块" : "通用底座"}</Badge></span>
                    </td>
                  </tr>
                  {section.items.map((perm) => (
                    <tr key={perm.key}>
                      <td>
                        <div className="font-medium text-[#111112]">{perm.label}</div>
                        <div className="text-[11px] text-[#8e8e93]">{perm.desc} <span className="text-[#666668]">({perm.key})</span></div>
                        {perm.redline_locked && <div className="mt-1 text-[11px] font-semibold text-red-600"><Lock className="mr-1 inline h-3 w-3" strokeWidth={1.75} />{lockedReason(perm.key)}</div>}
                      </td>
                      {EDITABLE_ROLES.map((role) => {
                        const locked = perm.redline_locked || perm.super_admin_only;
                        return (
                          <td key={role} className="text-center">
                            <input type="checkbox" aria-label={`${roleLabel(role)}-${perm.label}`} disabled={locked} checked={!locked && (roles[role] || []).includes(perm.key)}
                              onChange={(e) => setRoles((prev) => ({ ...prev, [role]: togglePerm(prev[role] || [], perm.key, e.target.checked) }))} />
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </React.Fragment>
              ))}
            </tbody>
            <tfoot><tr>
              <td className="text-xs text-[#8e8e93]">总监管（SuperAdmin）恒拥有当前全部 {config.catalog.length} 项权限，不可被降权或剥离；保存后立即生效并写入审计日志。</td>
              {EDITABLE_ROLES.map((role) => (
                <td key={role} className="text-center"><Button size="xs" variant="primary-soft" loading={saving === `role-${role}`} onClick={() => saveRole(role)}>保存</Button></td>
              ))}
            </tr></tfoot>
          </table>
        </div>
      </Card>
      <Card className="p-5">
        <div className="flex items-center gap-3">
          <span className="ui-page-icon"><Save className="h-4 w-4" strokeWidth={1.75} /></span>
          <div>
            <h3 className="ui-title">用户组权限覆盖与成员维护</h3>
            <p className="ui-subtitle mt-0.5">用户组权限会叠加到组内成员的有效权限上（红线项同样不可勾选）；可随时增删成员并一键保存。</p>
          </div>
        </div>
        {groups.length === 0 ? (
          <p className="mt-4 text-sm text-[#8e8e93]">暂无用户组。可先在组织管理中创建用户组后回到这里配置权限覆盖。</p>
        ) : (
          <div className="mt-4 divide-y divide-black/[0.05]">
            {groups.map((group) => (
              <div key={group.id} className="space-y-3 py-4 first:pt-0 last:pb-0">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="min-w-0">
                    <span className="text-sm font-semibold text-[#111112]">{group.name}</span>
                    {group.description && <span className="ml-2 text-xs text-[#8e8e93]">{group.description}</span>}
                  </div>                  <Button size="xs" variant="primary" loading={saving === `group-${group.id}`} onClick={() => saveGroup(group)}>保存用户组</Button>
                </div>
                <div>
                  <div className="mb-1.5 text-[11px] font-semibold text-[#8e8e93]">成员（点击勾选）</div>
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
                  <div className="text-[11px] font-semibold text-[#8e8e93]">权限覆盖（已按底座通用 / 业务模块分组）</div>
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
    </div>
  );
}
