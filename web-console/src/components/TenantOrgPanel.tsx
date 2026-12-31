"use client";
import React, { useEffect, useState } from "react";
import { ArrowRight, Building2, Cpu, ShieldCheck, UserPlus, Users } from "lucide-react";
import { Badge, Button, Card, Field, Input, Select, Skeleton, useToast } from "@/components/ui";
import type { AdminTabKey } from "@/components/rbacLogic";
import { api, formatBytes } from "@/lib/api";
import { roleLabel } from "@/lib/displayLabels";
import type { Department, SystemCapabilities, User, UserGroup } from "@/lib/types";

const ROLE_OPTIONS: Array<[string, string]> = [
  ["employee", "普通员工"],
  ["sub_admin", "分监管"],
  ["auditor", "审计员"],
  ["tenant_admin", "租户管理员"],
  ["super_admin", "总监管"],
];

interface TenantOrgPanelProps {
  token: string;
  currentUser: User;
  users: User[];
  departments: Department[];
  groups: UserGroup[];
  onRefreshAll?: () => Promise<void>;
  canManageOrg?: boolean;
  canManageModels?: boolean;
  canManageChannels?: boolean;
  onNavigate?: (tab: AdminTabKey) => void;
}

export function TenantOrgPanel({
  token,
  currentUser,
  users,
  departments,
  groups,
  onRefreshAll,
  canManageOrg,
  canManageModels,
  canManageChannels,
  onNavigate,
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

  useEffect(() => {
    if (!deptId && departments.length > 0) setDeptId(departments[0].id);
  }, [departments, deptId]);

  const handleCreateUser = async (e: React.FormEvent) => {
    e.preventDefault();
    if (creating) return;
    setCreating(true);
    try {
      await api.createUser(token, {
        username,
        email,
        password,
        display_name: displayName,
        department_id: deptId || null,
        global_role: role,
        quota_limit_gb: Number(quotaGb),
      });
      toast.success(`员工【${displayName}】创建成功，已自动开通 ${quotaGb} GB 个人空间与私有抽屉`);
      setUsername("");
      setEmail("");
      setDisplayName("");
      setPassword("");
      await onRefreshAll?.();
    } catch (err) {
      toast.error((err as Error).message || "创建员工失败");
    } finally {
      setCreating(false);
    }
  };

  const userInputs: Array<[string, string, string, (v: string) => void]> = [
    [username, "登录用户名 (如 lisi)", "text", setUsername],
    [displayName, "员工姓名 (如 李四)", "text", setDisplayName],
    [email, "企业邮箱 (如 lisi@company.local)", "email", setEmail],
    [password, "初始密码（至少 6 位）", "password", setPassword],
  ];

  useEffect(() => {
    let cancelled = false;
    api
      .systemCapabilities(token)
      .then((data) => {
        if (!cancelled) setCapabilities(data);
      })
      .catch(() => {
        if (!cancelled) setCapabilities(null);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [token]);

  const departmentName = (id: string | null) =>
    (id && departments.find((dept) => dept.id === id)?.name) || "未分配部门";

  return (
    <div className="ui-fade-in space-y-5">
      <Card className="p-5">
        <div className="f fw ic jb gap-3">
          <div>
            <h2 className="f ic g2 text-lg f7 c9">
              <Building2 className="h-5 w-5 cb" /> 租户与组织
            </h2>
            <p className="m1 tm c6">
              当前租户的组织架构、成员配额池与模型/Agent 策略概览。所有配额与创建策略均由后端强制校验。
            </p>
          </div>
          <Badge tone="blue">{roleLabel(currentUser.global_role)}</Badge>
        </div>

        <div className="mt-4 gd gc gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div className="r3 s50 p-4">
            <div className="tx c5">当前租户</div>
            {loading ? (
              <Skeleton className="mt-2 h-5 w-32" />
            ) : (
              <div className="m1 f6 c9">{capabilities?.tenant_name || "当前租户"}</div>
            )}
          </div>
          <div className="r3 s50 p-4">
            <div className="f ic g1 tx c5">
              <Building2 className="hx wx" /> 部门
            </div>
            <div className="m1 text-lg f7 c9">{departments.length}</div>
          </div>
          <div className="r3 s50 p-4">
            <div className="f ic g1 tx c5">
              <Users className="hx wx" /> 成员
            </div>
            <div className="m1 text-lg f7 c9">{users.length}</div>
          </div>
          <div className="r3 s50 p-4">
            <div className="f ic g1 tx c5">
              <ShieldCheck className="hx wx" /> 用户组
            </div>
            <div className="m1 text-lg f7 c9">{groups.length}</div>
          </div>
        </div>

        <div className="mt-4 f fw ic g2">
          <Badge tone={capabilities?.has_default_text_model ? "green" : "amber"}>
            默认文本模型：{capabilities?.has_default_text_model ? "已配置" : "未配置"}
          </Badge>
          <Badge tone={capabilities?.has_default_vision_model ? "green" : "gray"}>
            默认识图模型：{capabilities?.has_default_vision_model ? "已配置" : "未配置"}
          </Badge>
          <Badge tone={capabilities?.has_default_embedding_model ? "green" : "gray"}>
            默认向量模型：{capabilities?.has_default_embedding_model ? "已配置" : "未配置"}
          </Badge>
          <Badge tone={capabilities?.feishu_bot_qr_enabled ? "green" : "gray"}>
            飞书机器人通道：{capabilities?.feishu_bot_qr_enabled ? "已开通" : "待管理员开通"}
          </Badge>
          {onNavigate && canManageModels && (!capabilities?.has_default_text_model || !capabilities?.has_default_vision_model || !capabilities?.has_default_embedding_model) && (
            <Button size="xs" variant="outline" onClick={() => onNavigate("models")}>
              去配置模型池 <ArrowRight className="h-3 w-3" />
            </Button>
          )}
          {onNavigate && canManageChannels && !capabilities?.feishu_bot_qr_enabled && (
            <Button size="xs" variant="outline" onClick={() => onNavigate("channels")}>
              去通道配置 <ArrowRight className="h-3 w-3" />
            </Button>
          )}
        </div>
      </Card>

      {(canManageOrg ?? currentUser.global_role === "super_admin") && (
        <Card className="p-5">
          <form onSubmit={handleCreateUser} className="space-y-3">
            <div className="f fw ic jb gap-2">
              <h3 className="f ic g5 f7 c9">
                <UserPlus className="hx wx cb" /> 新增员工（自动开通个人空间与私有抽屉）
              </h3>
              <span className="tx c5">创建用户选「所属部门 + 全局角色」，不分“公司级/部门级”。</span>
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
              {userInputs.map(([val, ph, type, set]) => (
                <Input
                  key={ph}
                  type={type}
                  value={val}
                  onChange={(e) => set(e.target.value)}
                  disabled={creating}
                  placeholder={ph}
                  required
                  className="py-1.5"
                  autoComplete={type === "password" ? "new-password" : undefined}
                  minLength={type === "password" ? 6 : undefined}
                />
              ))}
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4 lg:items-end">
              <Field label="所属部门">
                <Select
                  value={deptId}
                  onChange={(e) => setDeptId(e.target.value)}
                  disabled={creating}
                  className="ui-input-sm pv"
                >
                  {departments.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.name}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="全局角色">
                <Select
                  value={role}
                  onChange={(e) => setRole(e.target.value)}
                  disabled={creating}
                  className="ui-input-sm pv"
                >
                  {ROLE_OPTIONS.filter(([v]) => v !== "super_admin" || currentUser.global_role === "super_admin").map(
                    ([v, l]) => (
                      <option key={v} value={v}>
                        {l}
                      </option>
                    ),
                  )}
                </Select>
              </Field>
              <Field label="初始个人空间配额 (GB)">
                <Input
                  type="number"
                  value={quotaGb}
                  onChange={(e) => setQuotaGb(e.target.value)}
                  disabled={creating}
                  className="py-1.5"
                />
              </Field>
              <Button type="submit" variant="dark" size="md" className="w-full" loading={creating}>
                {creating ? "正在创建…" : "创建员工账号"}
              </Button>
            </div>
          </form>
        </Card>
      )}

      <Card className="p-5">
        <div className="f ic jb gap-2">
          <h3 className="f ic g2 tm f7 c9">
            <Cpu className="hx wx cb" /> 成员与个人主配额池
          </h3>
          <Badge tone="gray">配额由后端事务锁强校验</Badge>
        </div>
        <p className="m1 tx c5">
          Agent 数量上限、员工自建 Agent 开关、私有模型 Key
          策略由租户配置控制；超出时新建向导或保存配置会给出后端原始提示，不会伪造成功。
        </p>
        <div className="mt-3 oa">
          <table className="wf tx">
            <thead>
              <tr className="border-b b2 tl c5">
                <th className="p2 py-2 f6">成员</th>
                <th className="p2 py-2 f6">角色</th>
                <th className="p2 py-2 f6">部门</th>
                <th className="p2 py-2 f6">个人主配额</th>
                <th className="p2 py-2 f6">已用 / 已划拨 / 可用</th>
              </tr>
            </thead>
            <tbody>
              {users.map((item) => (
                <tr key={item.id} className="border-b b1 tl">
                  <td className="p2 py-2">
                    <div className="fm c9">{item.display_name}</div>
                    <div className="t0 c5">@{item.username}</div>
                  </td>
                  <td className="p2 py-2">
                    <Badge
                      tone={
                        item.global_role === "super_admin"
                          ? "indigo"
                          : item.global_role === "tenant_admin"
                            ? "blue"
                            : "gray"
                      }
                    >
                      {roleLabel(item.global_role)}
                    </Badge>
                  </td>
                  <td className="p2 py-2 c7">{departmentName(item.department_id)}</td>
                  <td className="p2 py-2 tabular-nums">
                    {item.master_quota ? formatBytes(item.master_quota.quota_limit_bytes) : "—"}
                  </td>
                  <td className="p2 py-2 tx c6 tabular-nums">
                    {item.master_quota
                      ? `${formatBytes(item.master_quota.used_bytes)} / ${formatBytes(item.master_quota.allocated_to_children_bytes)} / ${formatBytes(item.master_quota.available_bytes)}`
                      : "—"}
                  </td>
                </tr>
              ))}
              {users.length === 0 && (
                <tr>
                  <td colSpan={5} className="p-5 tcc tx c5">
                    暂无成员数据
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </Card>

      <div className="gd gc gap-5 lg:grid-cols-2">
        <Card className="p-5">
          <h3 className="f6 c9">部门列表</h3>
          <div className="mt-3 space-y-2">
            {departments.map((dept) => (
              <div key={dept.id} className="f ic jb g2 r2 b b2 p3 tx">
                <span className="c8">{dept.name}</span>
                <span className="c5">{users.filter((u) => u.department_id === dept.id).length} 人</span>
              </div>
            ))}
            {departments.length === 0 && <p className="tx c5">暂无部门</p>}
          </div>
        </Card>
        <Card className="p-5">
          <h3 className="f6 c9">用户组</h3>
          <div className="mt-3 space-y-2">
            {groups.map((group) => (
              <div key={group.id} className="r2 b b2 p3">
                <div className="f ic jb g2">
                  <span className="fm c8">{group.name}</span>
                  <Badge tone="gray">{group.member_user_ids.length} 人</Badge>
                </div>
                {group.description && <p className="m1 tx c5">{group.description}</p>}
              </div>
            ))}
            {groups.length === 0 && <p className="tx c5">暂无用户组</p>}
          </div>
        </Card>
      </div>
    </div>
  );
}
