"use client";
import React, { useEffect, useState } from "react";
import { ArrowRight, Building2, Cpu, ShieldCheck, UserPlus, Users } from "lucide-react";
import { Badge, Button, Field, InfoTip, Input, Select, Skeleton, useToast } from "@/components/ui";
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
      toast.success(`员工【${displayName}】创建成功，已自动开通 ${quotaGb} GB 个人空间与私有抽屉`);
      setUsername(""); setEmail(""); setDisplayName(""); setPassword("");
      await onRefreshAll?.();
    } catch (err) {
      toast.error((err as Error).message || "创建员工失败");
    } finally {
      setCreating(false);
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
            <InfoTip label="当前租户的组织架构、成员配额池与模型/Agent 策略概览。所有配额与创建策略均由后端强制校验。">当前租户的组织架构、成员配额池与模型/Agent 策略概览。所有配额与创建策略均由后端强制校验。</InfoTip>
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
              <InfoTip label="新增员工（自动开通个人空间与私有抽屉）。创建用户选「所属部门 + 全局角色」，不分“公司级/部门级”。">新增员工（自动开通个人空间与私有抽屉）。创建用户选「所属部门 + 全局角色」，不分“公司级/部门级”。</InfoTip>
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
          <InfoTip label="配额由后端事务锁强校验。Agent 数量上限、员工自建 Agent 开关、私有模型 Key 策略由租户配置控制；超出时新建向导或保存配置会给出后端原始提示，不会伪造成功。">配额由后端事务锁强校验。Agent 数量上限、员工自建 Agent 开关、私有模型 Key 策略由租户配置控制；超出时新建向导或保存配置会给出后端原始提示，不会伪造成功。</InfoTip>
        </div>
        <div className="overflow-x-auto">
          <table className="ui-table">
            <thead><tr>{["成员", "角色", "部门", "个人主配额", "已用 / 已划拨 / 可用"].map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead>
            <tbody>
              {users.map((item) => (
                <tr key={item.id}>
                  <td><div className="font-medium text-[#111112]">{item.display_name} <span className="ml-1 text-[11px] font-normal text-[#8e8e93]">@{item.username}</span></div></td>
                  <td>
                    <Badge tone={item.global_role === "super_admin" ? "indigo" : item.global_role === "tenant_admin" ? "blue" : "gray"}>{roleLabel(item.global_role)}</Badge>
                  </td>
                  <td className="text-[#666668]">{departmentName(item.department_id)}</td>
                  <td className="tabular-nums">{item.master_quota ? formatBytes(item.master_quota.quota_limit_bytes) : "—"}</td>
                  <td className="text-xs tabular-nums text-[#666668]">
                    {item.master_quota ? `${formatBytes(item.master_quota.used_bytes)} / ${formatBytes(item.master_quota.allocated_to_children_bytes)} / ${formatBytes(item.master_quota.available_bytes)}` : "—"}
                  </td>
                </tr>
              ))}
              {users.length === 0 && <tr><td colSpan={5} className="py-6 text-center text-sm text-[#8e8e93]">暂无成员数据</td></tr>}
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
          <h3 className="ui-group-label mb-2">用户组</h3>
          <div className="divide-y divide-black/[0.05]">
            {groups.map((group) => (
              <div key={group.id} className="ui-row px-2 py-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-sm font-medium text-[#111112]">{group.name}</span>
                  <Badge tone="gray">{group.member_user_ids.length} 人</Badge>
                </div>
                {group.description && <p className="mt-1 text-xs text-[#8e8e93]">{group.description}</p>}
              </div>
            ))}
            {groups.length === 0 && <p className="px-2 py-2 text-sm text-[#8e8e93]">暂无用户组</p>}
          </div>
        </section>
      </div>
    </div>
  );
}
