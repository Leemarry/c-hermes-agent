"use client";
import React, { useEffect, useState } from "react";
import { ArrowRight, Building2, Cpu, ShieldCheck, Trash2, UserMinus, UserPlus, Users } from "lucide-react";
import { Badge, Button, Field, InfoTip, Input, Modal, Select, Skeleton, useToast } from "@/components/ui";
import type { AdminTabKey } from "@/components/rbacLogic";
import { api, formatBytes } from "@/lib/api";
import { roleLabel } from "@/lib/displayLabels";
import type { Department, SystemCapabilities, User, UserGroup } from "@/lib/types";
const ROLE_OPTIONS: Array<[string, string]> = [ ["employee", "普通员工"], ["sub_admin", "分监管"], ["auditor", "审计员"], ["tenant_admin", "租户管理员"], ["super_admin", "总监管"], ];
interface TenantOrgPanelProps {
  token: string; currentUser: User; users: User[]; departments: Department[]; groups: UserGroup[];
  onRefreshAll?: () => Promise<void>; canManageOrg?: boolean; canManageModels?: boolean; canManageChannels?: boolean;
  onNavigate?: (tab: AdminTabKey) => void;
}
export function TenantOrgPanel({
  token, currentUser, users, departments, groups, onRefreshAll, canManageOrg, canManageModels, canManageChannels, onNavigate,
}: TenantOrgPanelProps) {
  const toast = useToast();
  const [capabilities, setCapabilities] = useState<SystemCapabilities | null>(null);
  const [loading, setLoading] = useState(true);
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [deptId, setDeptId] = useState(departments[0]?.id || "");
  const [role, setRole] = useState("employee");
  const [quotaGb, setQuotaGb] = useState("10");
  const [creating, setCreating] = useState(false);
  const [newGroupName, setNewGroupName] = useState("");
  const [newGroupDesc, setNewGroupDesc] = useState("");
  const [groupBusy, setGroupBusy] = useState<string | null>(null);
  const [editingGroupId, setEditingGroupId] = useState<string | null>(null);
  const [editingMemberIds, setEditingMemberIds] = useState<string[]>([]);
  const [offboardTarget, setOffboardTarget] = useState<User | null>(null);
  const [offboardReason, setOffboardReason] = useState("员工离职交接");
  const [offboardCollabAction, setOffboardCollabAction] = useState<"transfer" | "dissolve">("transfer");
  const [offboardCollabTargetId, setOffboardCollabTargetId] = useState("");
  const [offboardPersonalAction, setOffboardPersonalAction] = useState<"archive" | "transfer">("archive");
  const [offboardPersonalTargetId, setOffboardPersonalTargetId] = useState("");
  const [offboarding, setOffboarding] = useState(false);
  const [deptSavingId, setDeptSavingId] = useState<string | null>(null);
  const canEditOrg = canManageOrg ?? currentUser.global_role === "super_admin";
  const activeSuccessors = users.filter((u) => u.status === "active" && (!offboardTarget || u.id !== offboardTarget.id));
  useEffect(() => { if (!deptId && departments.length > 0) setDeptId(departments[0].id); }, [departments, deptId]);
  useEffect(() => {
    let cancelled = false;
    api.systemCapabilities(token) .then((data) => { if (!cancelled) setCapabilities(data); }, () => { if (!cancelled) setCapabilities(null); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [token]);
  const handleCreateUser = async (e: React.FormEvent) => {
    e.preventDefault();
    if (creating) return;
    setCreating(true);
    try {
      await api.createUser(token, { username, email, password, display_name: displayName, department_id: deptId || null, global_role: role, quota_limit_gb: Number(quotaGb), });
      toast.success(`员工【${displayName}】创建成功，已自动开通 ${quotaGb} GB 个人空间与私有空间`);
      setUsername(""); setEmail(""); setDisplayName(""); setPassword("");
      await onRefreshAll?.();
    } catch (err) {
      toast.error((err as Error).message || "创建员工失败");
    } finally {
      setCreating(false);
    }
  };
  const handleCreateGroup = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newGroupName.trim() || groupBusy) return;
    setGroupBusy("create-group");
    try {
      await api.createGroup(token, { name: newGroupName.trim(), description: newGroupDesc.trim(), member_user_ids: [] });
      toast.success(`用户组【${newGroupName.trim()}】创建成功`);
      setNewGroupName(""); setNewGroupDesc("");
      await onRefreshAll?.();
    } catch (err) {
      toast.error((err as Error).message || "创建用户组失败");
    } finally {
      setGroupBusy(null);
    }
  };
  const handleSaveGroupMembers = async (groupId: string) => {
    if (groupBusy) return;
    setGroupBusy(`save-${groupId}`);
    try {
      await api.updateGroupMembers(token, groupId, editingMemberIds);
      toast.success("用户组成员已更新");
      setEditingGroupId(null);
      await onRefreshAll?.();
    } catch (err) {
      toast.error((err as Error).message || "更新小组成员失败");
    } finally {
      setGroupBusy(null);
    }
  };
  const handleDeleteGroup = async (group: UserGroup) => {
    if (groupBusy) return;
    setGroupBusy(`del-${group.id}`);
    try {
      await api.deleteGroup(token, group.id);
      toast.success(`已删除用户组【${group.name}】并清理对应空间授权`);
      if (editingGroupId === group.id) setEditingGroupId(null);
      await onRefreshAll?.();
    } catch (err) {
      toast.error((err as Error).message || "删除用户组失败");
    } finally {
      setGroupBusy(null);
    }
  };
  const handleDeptChange = async (userId: string, nextDeptId: string) => {
    if (deptSavingId) return;
    setDeptSavingId(userId);
    try {
      await api.updateUserDepartment(token, userId, nextDeptId || null);
      toast.success("部门调动已生效并写入审计日志");
      await onRefreshAll?.();
    } catch (err) {
      toast.error((err as Error).message || "部门调动失败");
    } finally {
      setDeptSavingId(null);
    }
  };
  const openOffboardModal = (target: User) => {
    const fallback = users.find((u) => u.status === "active" && u.id !== target.id)?.id || "";
    setOffboardTarget(target);
    setOffboardReason("员工离职交接");
    setOffboardCollabAction("transfer");
    setOffboardCollabTargetId(fallback);
    setOffboardPersonalAction("archive");
    setOffboardPersonalTargetId(fallback);
  };
  const handleOffboardSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!offboardTarget || offboarding) return;
    setOffboarding(true);
    try {
      const res = await api.offboardUser(token, offboardTarget.id, {
        reason: offboardReason.trim() || "员工离职交接",
        collab_action: offboardCollabAction,
        collab_target_user_id: offboardCollabAction === "transfer" ? offboardCollabTargetId || null : null,
        personal_action: offboardPersonalAction,
        personal_target_user_id: offboardPersonalAction === "transfer" ? offboardPersonalTargetId || null : null,
        remove_from_department: true,
      });
      toast.success(`已完成【${offboardTarget.display_name}】离职交接：吊销 ${res.revoked_tokens} 个 Token、${res.revoked_grants} 项委托，处理 ${res.collab_drawers_handled.length} 个协同空间`);
      setOffboardTarget(null);
      await onRefreshAll?.();
    } catch (err) {
      toast.error((err as Error).message || "离职交接失败");
    } finally {
      setOffboarding(false);
    }
  };
  const userInputs: Array<[string, string, string, (v: string) => void]> = [
    [username, "登录用户名 (如 lisi)", "text", setUsername], [displayName, "员工姓名 (如 李四)", "text", setDisplayName],
    [email, "企业邮箱 (如 lisi@company.local)", "email", setEmail], [password, "初始密码（至少 6 位）", "password", setPassword],
  ];
  const departmentName = (id: string | null) => (id && departments.find((dept) => dept.id === id)?.name) || "未分配部门";
  const stats: Array<{ label: string; value?: string | number | null; icon?: typeof Building2 }> = [
    { label: "当前租户", value: loading ? null : capabilities?.tenant_name || "当前租户" },
    { label: "部门", value: departments.length, icon: Building2 },
    { label: "成员", value: users.length, icon: Users },
    { label: "用户组", value: groups.length, icon: ShieldCheck },
  ];
  const capBadges: Array<[string, boolean, string, string, string, string]> = [
    ["默认文本模型", !!capabilities?.has_default_text_model, "已配置", "未配置", "green", "amber"],
    ["默认识图模型", !!capabilities?.has_default_vision_model, "已配置", "未配置", "green", "gray"],
    ["默认向量模型", !!capabilities?.has_default_embedding_model, "已配置", "未配置", "green", "gray"],
    ["飞书机器人通道", !!capabilities?.feishu_bot_qr_enabled, "已开通", "待管理员开通", "green", "gray"],
  ];
  const modelsMissing = !capabilities?.has_default_text_model || !capabilities?.has_default_vision_model || !capabilities?.has_default_embedding_model;
  return (
    <div className="ui-fade-in space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-3">
          <span className="ui-page-icon"><Building2 className="h-4 w-4" strokeWidth={1.75} /></span>
          <div className="flex min-w-0 items-center gap-1.5">
            <h2 className="ui-title whitespace-nowrap">租户与组织</h2>
            <InfoTip label="当前企业的组织架构、成员配额与助手/模型策略概览。配额与创建规则由系统统一校验。">当前企业的组织架构、成员配额与助手/模型策略概览。配额与创建规则由系统统一校验。</InfoTip>
          </div>
        </div>
        <Badge tone="blue">{roleLabel(currentUser.global_role)}</Badge>
      </div>
      <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
        {stats.map(({ label, value, icon: Icon }) => (
          <div key={label} className="ui-stat">
            <p className="flex items-center gap-1.5 text-xs text-[#8e8e93]">{Icon && <Icon className="h-3.5 w-3.5" strokeWidth={1.75} />} {label}</p>
            {value === null ? <Skeleton className="mt-2 h-6 w-32" /> : <p className="mt-1 truncate text-lg font-semibold text-[#111112]">{value}</p>}
          </div>
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {capBadges.map(([label, ok, on, off, toneOn, toneOff]) => (
          <Badge key={label} tone={ok ? toneOn : toneOff}>{label}：{ok ? on : off}</Badge>
        ))}
        {onNavigate && canManageModels && modelsMissing && (
          <Button size="xs" variant="outline" onClick={() => onNavigate("models")}>去配置模型池 <ArrowRight className="h-3.5 w-3.5" strokeWidth={1.75} /></Button>
        )}
        {onNavigate && canManageChannels && !capabilities?.feishu_bot_qr_enabled && (
          <Button size="xs" variant="outline" onClick={() => onNavigate("channels")}>去通道配置 <ArrowRight className="h-3.5 w-3.5" strokeWidth={1.75} /></Button>
        )}
      </div>
      {(canManageOrg ?? currentUser.global_role === "super_admin") && (
        <form onSubmit={handleCreateUser} className="space-y-2 border-t border-black/[0.06] pt-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="flex items-center gap-2 whitespace-nowrap text-sm font-semibold text-[#111112]">
              <UserPlus className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} /> 新增员工
              <InfoTip label="新增员工（自动开通个人空间与私有空间）。创建用户选「所属部门 + 全局角色」，不分“公司级/部门级”。">新增员工（自动开通个人空间与私有空间）。创建用户选「所属部门 + 全局角色」，不分“公司级/部门级”。</InfoTip>
            </h3>
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
            {userInputs.map(([val, ph, type, set]) => (
              <Input key={ph} type={type} value={val} onChange={(e) => set(e.target.value)} disabled={creating} placeholder={ph} required className="py-1.5" autoComplete={type === "password" ? "new-password" : undefined} minLength={type === "password" ? 6 : undefined} />
            ))}
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4 lg:items-end">
            <Field label="所属部门">
              <Select value={deptId} onChange={(e) => setDeptId(e.target.value)} disabled={creating} className="ui-input-sm py-1.5">
                {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
              </Select>
            </Field>
            <Field label="全局角色">
              <Select value={role} onChange={(e) => setRole(e.target.value)} disabled={creating} className="ui-input-sm py-1.5">
                {ROLE_OPTIONS.filter(([v]) => v !== "super_admin" || currentUser.global_role === "super_admin").map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </Select>
            </Field>
            <Field label="初始个人空间配额 (GB)">
              <Input type="number" value={quotaGb} onChange={(e) => setQuotaGb(e.target.value)} disabled={creating} className="py-1.5" />
            </Field>
            <Button type="submit" variant="dark" size="md" className="w-full" loading={creating}>{creating ? "正在创建…" : "创建员工账号"}</Button>
          </div>
        </form>
      )}
      <section className="space-y-2 border-t border-black/[0.06] pt-3">
        <div className="flex flex-wrap items-center gap-1.5">
          <h3 className="flex items-center gap-2 whitespace-nowrap text-sm font-semibold text-[#111112]"><Cpu className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} /> 成员与个人主配额池</h3>
          <InfoTip label="配额与创建规则由系统统一校验，不会超卖。助手数量上限、员工自建助手开关、私有模型 Key 策略由企业配置控制；超出时会明确提示原因。">配额与创建规则由系统统一校验，不会超卖。助手数量上限、员工自建助手开关、私有模型 Key 策略由企业配置控制；超出时会明确提示原因。</InfoTip>
        </div>
        <div className="overflow-x-auto">
          <table className="ui-table">
            <thead><tr>{["成员", "状态", "角色", "部门", "个人主配额", "已用 / 已划拨 / 可用", ...(canEditOrg ? ["操作"] : [])].map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead>
            <tbody>
              {users.map((item) => (
                <tr key={item.id}>
                  <td><div className="font-medium text-[#111112]">{item.display_name} <span className="ml-1 text-[11px] font-normal text-[#8e8e93]">@{item.username}</span></div></td>
                  <td><Badge tone={item.status === "active" ? "green" : "red"}>{item.status === "active" ? "在职" : "已停用"}</Badge></td>
                  <td>
                    <Badge tone={item.global_role === "super_admin" ? "indigo" : item.global_role === "tenant_admin" ? "blue" : "gray"}>{roleLabel(item.global_role)}</Badge>
                  </td>
                  <td className="text-[#666668]">
                    {canEditOrg && item.status === "active" ? (
                      <Select aria-label={`${item.display_name} 部门`} value={item.department_id || ""} disabled={deptSavingId === item.id} onChange={(e) => void handleDeptChange(item.id, e.target.value)} className="ui-input-sm py-1 text-xs">
                        <option value="">未分配部门</option>
                        {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                      </Select>
                    ) : departmentName(item.department_id)}
                  </td>
                  <td className="tabular-nums">{item.master_quota ? formatBytes(item.master_quota.quota_limit_bytes) : "—"}</td>
                  <td className="text-xs tabular-nums text-[#666668]">
                    {item.master_quota ? `${formatBytes(item.master_quota.used_bytes)} / ${formatBytes(item.master_quota.allocated_to_children_bytes)} / ${formatBytes(item.master_quota.available_bytes)}` : "—"}
                  </td>
                  {canEditOrg && (
                    <td>
                      {item.status === "active" && item.id !== currentUser.id && (item.global_role !== "super_admin" || currentUser.global_role === "super_admin") ? (
                        <Button size="xs" variant="danger-outline" onClick={() => openOffboardModal(item)} icon={<UserMinus className="h-3 w-3" strokeWidth={1.75} />}>离职交接</Button>
                      ) : <span className="text-xs text-[#8e8e93]">—</span>}
                    </td>
                  )}
                </tr>
              ))}
              {users.length === 0 && <tr><td colSpan={canEditOrg ? 7 : 6} className="py-6 text-center text-sm text-[#8e8e93]">暂无成员数据</td></tr>}
            </tbody>
          </table>
        </div>
      </section>
      <div className="grid gap-4 border-t border-black/[0.06] pt-3 lg:grid-cols-2">
        <section>
          <h3 className="ui-group-label mb-2">部门列表</h3>
          <div className="divide-y divide-black/[0.05]">
            {departments.map((dept) => (
              <div key={dept.id} className="ui-row flex items-center justify-between gap-2 px-2 py-1.5 text-sm">
                <span className="text-[#111112]">{dept.name}</span>
                <span className="text-xs text-[#8e8e93]">{users.filter((u) => u.department_id === dept.id).length} 人</span>
              </div>
            ))}
            {departments.length === 0 && <p className="px-2 py-2 text-sm text-[#8e8e93]">暂无部门</p>}
          </div>
        </section>
        <section>
          <h3 className="ui-group-label mb-2">用户组（小组授权主体）</h3>
          {canEditOrg && (
            <form onSubmit={handleCreateGroup} className="mb-2 flex flex-wrap gap-2">
              <Input value={newGroupName} onChange={(e) => setNewGroupName(e.target.value)} placeholder="新小组名称（如 增长突击队）" required className="min-w-[140px] flex-1 py-1 text-xs" disabled={groupBusy !== null} />
              <Input value={newGroupDesc} onChange={(e) => setNewGroupDesc(e.target.value)} placeholder="小组说明（可选）" className="min-w-[140px] flex-1 py-1 text-xs" disabled={groupBusy !== null} />
              <Button type="submit" size="xs" variant="dark" loading={groupBusy === "create-group"}>新建小组</Button>
            </form>
          )}
          <div className="divide-y divide-black/[0.05]">
            {groups.map((group) => {
              const isEditing = editingGroupId === group.id;
              return (
                <div key={group.id} className="ui-row px-2 py-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <span className="text-sm font-medium text-[#111112]">{group.name}</span>
                      <Badge tone="gray" className="ml-2">{group.member_user_ids.length} 人</Badge>
                    </div>
                    {canEditOrg && (
                      <div className="flex items-center gap-1.5">
                        <Button size="xs" variant="outline" disabled={groupBusy !== null} onClick={() => {
                          if (isEditing) setEditingGroupId(null);
                          else { setEditingGroupId(group.id); setEditingMemberIds(group.member_user_ids); }
                        }}>{isEditing ? "取消" : "成员管理"}</Button>
                        <Button size="xs" variant="danger-outline" loading={groupBusy === `del-${group.id}`} disabled={groupBusy !== null && groupBusy !== `del-${group.id}`} icon={<Trash2 className="h-3 w-3" strokeWidth={1.75} />} onClick={() => void handleDeleteGroup(group)}>删除</Button>
                      </div>
                    )}
                  </div>
                  {group.description && <p className="mt-1 text-xs text-[#8e8e93]">{group.description}</p>}
                  {isEditing && (
                    <div className="mt-2 space-y-2 rounded-xl border border-black/[0.08] bg-slate-50/70 p-2.5">
                      <div className="grid max-h-36 grid-cols-2 gap-1 overflow-y-auto text-xs">
                        {users.filter((u) => u.status === "active").map((u) => (
                          <label key={u.id} className="flex cursor-pointer items-center gap-1.5 text-slate-700">
                            <input type="checkbox" checked={editingMemberIds.includes(u.id)} onChange={(e) => setEditingMemberIds((prev) => e.target.checked ? Array.from(new Set([...prev, u.id])) : prev.filter((id) => id !== u.id))} />
                            <span className="truncate">{u.display_name}</span>
                          </label>
                        ))}
                      </div>
                      <div className="flex justify-end">
                        <Button size="xs" variant="primary" loading={groupBusy === `save-${group.id}`} onClick={() => void handleSaveGroupMembers(group.id)}>保存小组成员</Button>
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
            {groups.length === 0 && <p className="px-2 py-2 text-sm text-[#8e8e93]">暂无用户组</p>}
          </div>
        </section>
      </div>
      {offboardTarget && (
        <Modal label="员工离职交接" onClose={() => { if (!offboarding) setOffboardTarget(null); }} className="max-w-md rounded-2xl bg-white p-6">
          <h4 className="text-base font-bold text-slate-900">离职交接与瞬时吊销：{offboardTarget.display_name}</h4>
          <p className="mt-1 text-xs leading-relaxed text-slate-500">提交后将原子停用账号，毫秒级失效其登录会话、Agent Token、AI 委托、挂载助手与通道绑定，并写入不可篡改审计日志。</p>
          <form onSubmit={handleOffboardSubmit} className="mt-3 space-y-3">
            <Field label="协同空间处置（其担任 Owner 的空间）">
              <Select value={offboardCollabAction} onChange={(e) => setOffboardCollabAction(e.target.value as "transfer" | "dissolve")} disabled={offboarding}>
                <option value="transfer">移交 Owner 给在职接手人</option>
                <option value="dissolve">解散并回收协同空间</option>
              </Select>
            </Field>
            {offboardCollabAction === "transfer" && (
              <Field label="协同空间接手人">
                <Select value={offboardCollabTargetId} onChange={(e) => setOffboardCollabTargetId(e.target.value)} disabled={offboarding}>
                  <option value="">请选择接手人…</option>
                  {activeSuccessors.map((u) => <option key={u.id} value={u.id}>{u.display_name} (@{u.username})</option>)}
                </Select>
              </Field>
            )}
            <Field label="个人私有空间资料处置">
              <Select value={offboardPersonalAction} onChange={(e) => setOffboardPersonalAction(e.target.value as "archive" | "transfer")} disabled={offboarding}>
                <option value="archive">原地归档只读（自动停用 AI）</option>
                <option value="transfer">移交已发布资料给接手人（保留原 Origin 血缘）</option>
              </Select>
            </Field>
            {offboardPersonalAction === "transfer" && (
              <Field label="个人资料接手人">
                <Select value={offboardPersonalTargetId} onChange={(e) => setOffboardPersonalTargetId(e.target.value)} disabled={offboarding}>
                  <option value="">请选择接手人…</option>
                  {activeSuccessors.map((u) => <option key={u.id} value={u.id}>{u.display_name} (@{u.username})</option>)}
                </Select>
              </Field>
            )}
            <Field label="离职 / 交接说明"><Input value={offboardReason} onChange={(e) => setOffboardReason(e.target.value)} required disabled={offboarding} /></Field>
            <div className="flex justify-end gap-2 pt-2">
              <Button type="button" variant="outline" disabled={offboarding} onClick={() => setOffboardTarget(null)}>取消</Button>
              <Button type="submit" variant="danger" loading={offboarding}>确认执行离职交接</Button>
            </div>
          </form>
        </Modal>
      )}
    </div>
  );
}
