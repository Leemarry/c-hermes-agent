"use client";
import React, { useCallback, useEffect, useState } from "react";
import { Lock, Save, ShieldAlert } from "lucide-react";
import { Badge, Button, Card, Skeleton, cn, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import { roleLabel } from "@/lib/displayLabels";
import type { RbacConfig, User, UserGroup } from "@/lib/types";

interface Props {
  token: string;
  users: User[];
  groups: UserGroup[];
  onRefreshAll?: () => Promise<void>;
}

const EDITABLE_ROLES = ["tenant_admin", "sub_admin", "auditor", "employee"] as const;
const GROUP_LABEL: Record<string, string> = {
  admin: "底座通用 · 管理后台与组织",
  skill: "底座通用 · 技能与配方库",
  relay: "底座通用 · 跨部门接力",
};

function groupMeta(group: string): { title: string; isBiz: boolean } {
  if (group.startsWith("biz:")) {
    const modId = group.slice(4);
    return { title: `已启用业务模块 · ${modId}（仅本企业已开通展示，停用即隐藏）`, isBiz: true };
  }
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

  const applyConfig = useCallback(
    (next: RbacConfig) => {
      setConfig(next);
      setRoles(Object.fromEntries(EDITABLE_ROLES.map((r) => [r, [...(next.roles[r] || [])]])));
      setGroupPerms(Object.fromEntries(groups.map((g) => [g.id, [...(next.groups[g.id] || [])]])));
      setGroupMembers(Object.fromEntries(groups.map((g) => [g.id, [...(g.member_user_ids || [])]])));
    },
    [groups],
  );

  useEffect(() => {
    let alive = true;
    api.getRbacConfig(token).then(
      (data) => {
        if (alive) {
          applyConfig(data);
          setLoading(false);
        }
      },
      (err) => {
        if (alive) {
          setLoading(false);
          toast.error((err as Error).message || "加载 RBAC 配置失败");
        }
      },
    );
    return () => {
      alive = false;
    };
  }, [token, applyConfig, toast]);

  const togglePerm = (list: string[], key: string, checked: boolean) =>
    checked ? Array.from(new Set([...list, key])) : list.filter((k) => k !== key);

  const saveRole = async (role: (typeof EDITABLE_ROLES)[number]) => {
    if (saving) return;
    setSaving(`role-${role}`);
    try {
      const next = await api.updateRoleRbac(token, role, roles[role] || []);
      applyConfig(next);
      toast.success(`已保存「${roleLabel(role)}」权限模板，并写入审计日志`);
    } catch (err) {
      toast.error((err as Error).message || "保存角色权限失败");
    } finally {
      setSaving(null);
    }
  };

  const saveGroup = async (group: UserGroup) => {
    if (saving) return;
    setSaving(`group-${group.id}`);
    try {
      await api.updateGroupMembers(token, group.id, groupMembers[group.id] || []);
      const next = await api.updateGroupRbac(token, group.id, groupPerms[group.id] || []);
      applyConfig(next);
      toast.success(`已保存用户组「${group.name}」成员与权限覆盖，并写入审计日志`);
      await onRefreshAll?.();
    } catch (err) {
      toast.error((err as Error).message || "保存用户组权限失败");
    } finally {
      setSaving(null);
    }
  };

  if (loading) {
    return (
      <Card className="p-5">
        <Skeleton className="h-6 w-48" />
        <Skeleton className="mt-3 h-28 wf" />
      </Card>
    );
  }
  if (!config) return null;

  const lockedReason = (key: string) => {
    const meta = config.catalog.find((item) => item.key === key);
    return meta?.redline_locked ? "红线锁死：仅总监管拥有，任何模板都无法下放" : "";
  };

  const catalogGroups: Array<{ group: string; title: string; isBiz: boolean; items: typeof config.catalog }> = [];
  for (const perm of config.catalog) {
    const grp = perm.group || "admin";
    let bucket = catalogGroups.find((item) => item.group === grp);
    if (!bucket) {
      const meta = groupMeta(grp);
      bucket = { group: grp, title: meta.title, isBiz: meta.isBiz, items: [] };
      catalogGroups.push(bucket);
    }
    bucket.items.push(perm);
  }

  return (
    <div className="space-y-5">
      <Card className="p-5">
        <div className="f fw ic jb g2">
          <div>
            <h3 className="f ic g2 text-base f7 c9">
              <ShieldAlert className="hx wx cb" /> 角色与菜单权限模板
            </h3>
            <p className="m1 tx c5">
              主体：角色 / 用户组 · 作用：仅控制后台页面与功能入口（租户级），不替代抽屉文件数据 ACL；与「AI 授权与通知」中的 Agent 委托开关互不混淆。总监管恒拥有全部权限，红线项不可下放。
            </p>
          </div>
          <Badge tone="indigo">仅总监管可修改 · 全程审计</Badge>
        </div>
        <div className="mt-4 oa">
          <table className="wf tx">
            <thead>
              <tr className="border-b b2 tl c5">
                <th className="p2 py-2 f6">权限点（底座通用与业务模块已分组）</th>
                {EDITABLE_ROLES.map((role) => (
                  <th key={role} className="p2 py-2 f6 text-center">
                    {roleLabel(role)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {catalogGroups.map((section) => (
                <React.Fragment key={section.group}>
                  <tr className={section.isBiz ? "bg-indigo-50/70" : "bg-slate-50"}>
                    <td colSpan={EDITABLE_ROLES.length + 1} className="p2 py-1.5 text-[11px] font-semibold text-slate-700">
                      <span className="inline-flex items-center gap-2">
                        <span>{section.title}</span>
                        <Badge tone={section.isBiz ? "indigo" : "gray"}>{section.isBiz ? "业务模块" : "通用底座"}</Badge>
                      </span>
                    </td>
                  </tr>
                  {section.items.map((perm) => (
                    <tr key={perm.key} className="border-b b1 tl">
                      <td className="p2 py-2">
                        <div className="fm c9">{perm.label}</div>
                        <div className="t0 c5">
                          {perm.desc} <span className="text-slate-400">({perm.key})</span>
                        </div>
                        {perm.redline_locked && (
                          <div className="m1 t0 font-semibold text-red-600">
                            <Lock className="mr-1 inline h-3 w-3" />
                            {lockedReason(perm.key)}
                          </div>
                        )}
                      </td>
                      {EDITABLE_ROLES.map((role) => {
                        const checked = (roles[role] || []).includes(perm.key);
                        const locked = perm.redline_locked || perm.super_admin_only;
                        return (
                          <td key={role} className="p2 py-2 text-center">
                            <input
                              type="checkbox"
                              aria-label={`${roleLabel(role)}-${perm.label}`}
                              disabled={locked}
                              checked={!locked && checked}
                              onChange={(e) =>
                                setRoles((prev) => ({
                                  ...prev,
                                  [role]: togglePerm(prev[role] || [], perm.key, e.target.checked),
                                }))
                              }
                            />
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </React.Fragment>
              ))}
            </tbody>
            <tfoot>
              <tr>
                <td className="p2 py-3 tx c5">
                  总监管（SuperAdmin）恒拥有当前全部 {config.catalog.length} 项权限，不可被降权或剥离；保存后立即生效并写入审计日志。
                </td>
                {EDITABLE_ROLES.map((role) => (
                  <td key={role} className="p2 py-3 text-center">
                    <Button
                      size="xs"
                      variant="primary-soft"
                      loading={saving === `role-${role}`}
                      onClick={() => void saveRole(role)}
                    >
                      保存
                    </Button>
                  </td>
                ))}
              </tr>
            </tfoot>
          </table>
        </div>
      </Card>

      <Card className="p-5">
        <div className="f fw ic jb g2">
          <div>
            <h3 className="f ic g2 text-base f7 c9">
              <Save className="hx wx cb" /> 用户组权限覆盖与成员维护
            </h3>
            <p className="m1 tx c5">
              用户组权限会叠加到组内成员的有效权限上（红线项同样不可勾选）；可随时增删成员并一键保存。
            </p>
          </div>
        </div>
        {groups.length === 0 ? (
          <p className="m4 tx c5">暂无用户组。可先在组织管理中创建用户组后回到这里配置权限覆盖。</p>
        ) : (
          <div className="m4 space-y-4">
            {groups.map((group) => (
              <div key={group.id} className="r3 b b2 p-4">
                <div className="f fw ic jb g2">
                  <div>
                    <span className="f6 c9">{group.name}</span>
                    {group.description && <span className="ml-2 tx c5">{group.description}</span>}
                  </div>
                  <Button
                    size="xs"
                    variant="primary"
                    loading={saving === `group-${group.id}`}
                    onClick={() => void saveGroup(group)}
                  >
                    保存用户组
                  </Button>
                </div>
                <div className="mt-3">
                  <div className="mb-1 t1 f6 c5">成员（点击勾选）</div>
                  <div className="f fw g2">
                    {users.map((u) => {
                      const checked = (groupMembers[group.id] || []).includes(u.id);
                      return (
                        <label
                          key={u.id}
                          className={cn(
                            "f cp ic g1.5 r2 b px-2 py-1 tx",
                            checked ? "border-blue-300 bg-blue-50 text-blue-800" : "b2 text-slate-600",
                          )}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={(e) =>
                              setGroupMembers((prev) => ({
                                ...prev,
                                [group.id]: togglePerm(prev[group.id] || [], u.id, e.target.checked),
                              }))
                            }
                          />
                          {u.display_name} (@{u.username})
                        </label>
                      );
                    })}
                  </div>
                </div>
                <div className="mt-3 space-y-2">
                  <div className="t1 f6 c5">权限覆盖（已按底座通用 / 业务模块分组）</div>
                  {catalogGroups.map((section) => (
                    <div key={section.group} className="space-y-1">
                      <div className="text-[11px] font-medium text-slate-500">{section.title}</div>
                      <div className="f fw g2">
                        {section.items.map((perm) => {
                          const locked = perm.redline_locked || perm.super_admin_only;
                          const checked = (groupPerms[group.id] || []).includes(perm.key);
                          return (
                            <label
                              key={perm.key}
                              title={locked ? lockedReason(perm.key) : perm.desc}
                              className={cn(
                                "f cp ic g1.5 r2 b px-2 py-1 tx",
                                locked && "cursor-not-allowed opacity-50",
                                checked ? "border-indigo-300 bg-indigo-50 text-indigo-800" : "b2 text-slate-600",
                              )}
                            >
                              <input
                                type="checkbox"
                                disabled={locked}
                                checked={!locked && checked}
                                onChange={(e) =>
                                  setGroupPerms((prev) => ({
                                    ...prev,
                                    [group.id]: togglePerm(prev[group.id] || [], perm.key, e.target.checked),
                                  }))
                                }
                              />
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
