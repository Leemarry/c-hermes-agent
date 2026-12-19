"use client";
import React, { useEffect, useState } from "react";
import { Building2, Cpu, ShieldCheck, Users } from "lucide-react";
import { Badge, Card, Skeleton } from "@/components/ui";
import { api, formatBytes } from "@/lib/api";
import { roleLabel } from "@/lib/displayLabels";
import type { Department, SystemCapabilities, User, UserGroup } from "@/lib/types";

interface TenantOrgPanelProps {
  token: string;
  currentUser: User;
  users: User[];
  departments: Department[];
  groups: UserGroup[];
}

export function TenantOrgPanel({ token, currentUser, users, departments, groups }: TenantOrgPanelProps) {
  const [capabilities, setCapabilities] = useState<SystemCapabilities | null>(null);
  const [loading, setLoading] = useState(true);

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
            {loading ? <Skeleton className="mt-2 h-5 w-32" /> : <div className="m1 f6 c9">{capabilities?.tenant_name || "当前租户"}</div>}
          </div>
          <div className="r3 s50 p-4">
            <div className="f ic g1 tx c5"><Building2 className="hx wx" /> 部门</div>
            <div className="m1 text-lg f7 c9">{departments.length}</div>
          </div>
          <div className="r3 s50 p-4">
            <div className="f ic g1 tx c5"><Users className="hx wx" /> 成员</div>
            <div className="m1 text-lg f7 c9">{users.length}</div>
          </div>
          <div className="r3 s50 p-4">
            <div className="f ic g1 tx c5"><ShieldCheck className="hx wx" /> 用户组</div>
            <div className="m1 text-lg f7 c9">{groups.length}</div>
          </div>
        </div>

        <div className="mt-4 f fw g2">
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
        </div>
      </Card>

      <Card className="p-5">
        <div className="f ic jb gap-2">
          <h3 className="f ic g2 tm f7 c9">
            <Cpu className="hx wx cb" /> 成员与个人主配额池
          </h3>
          <Badge tone="gray">配额由后端事务锁强校验</Badge>
        </div>
        <p className="m1 tx c5">
          Agent 数量上限、员工自建 Agent 开关、私有模型 Key 策略由租户配置控制；超出时新建向导或保存配置会给出后端原始提示，不会伪造成功。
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
                    <Badge tone={item.global_role === "super_admin" ? "indigo" : item.global_role === "tenant_admin" ? "blue" : "gray"}>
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
                  <td colSpan={5} className="p-5 tcc tx c5">暂无成员数据</td>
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
