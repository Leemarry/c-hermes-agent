"use client";
import React, { useEffect, useState } from "react";
import { BookOpen, Check, ClipboardList, FileCheck, Inbox, ShieldCheck, UserPlus, Users, X } from "lucide-react";
import { Badge, Button, Card, EmptyState, Field, Input, Select, Skeleton, cn, useBusy, useToast } from "@/components/ui";
import { api, formatBytes } from "@/lib/api";
import { accessRoleLabel, governanceModeLabel, roleLabel, statusLabel } from "@/lib/displayLabels";
import type { AccessRequest, AuditEntry, Department, PendingGovernanceData, User } from "@/lib/types";
interface ApprovalsProps { token: string; eventTick?: number; onRefreshAll: () => Promise<void>; }
interface OrgAuditProps { token: string; currentUser: User; users: User[]; departments: Department[]; onRefreshAll: () => Promise<void>; }
const STATUS_TONE: Record<string, string> = {
pending: "amber", pending_stage1: "amber", pending_stage2: "orange", approved: "green",
published: "green", rejected: "red", retracted: "gray", success: "green", denied: "red",
};
const StatusBadge = ({ status }: { status: string }) => (
<Badge tone={STATUS_TONE[status] || "gray"}>{statusLabel(status)}</Badge>
);
const AUTH_MODE_LABEL: Record<string, string> = { web_session: "Web 本人", agent_token: "AI 代理", system_worker: "后台任务" };
const ROLE_STYLE: Record<string, string> = {
super_admin: "br50 text-red-700", sub_admin: "ba50 ca8", auditor: "bi50 ci7", employee: "s1 c7",
};
const ROLE_OPTIONS: Array<[string, string]> = [["employee", "普通员工"], ["sub_admin", "分监管"], ["auditor", "审计员"], ["super_admin", "总监管"]];
const DIFF_CLS = "m2 max-h-32 oa rd s9 p-2 t1 ce3";
export function ApprovalsPanel({ token, eventTick = 0, onRefreshAll }: ApprovalsProps) {
const toast = useToast();
const { busy, run } = useBusy("审批操作失败");
const [requests, setRequests] = useState<AccessRequest[]>([]);
const [govData, setGovData] = useState<PendingGovernanceData>({ pending_assets: [], pending_wiki_revisions: [] });
const [loading, setLoading] = useState(true);
const load = async (silent = false) => {
if (!silent) setLoading(true);
try {
const [reqs, gov] = await Promise.all([api.listPendingRequests(token), api.listPendingGovernance(token)]);
setRequests(reqs);
setGovData(gov);
} catch (err) { toast.error((err as Error).message || "加载待审批事项失败"); } finally { setLoading(false); }
};
useEffect(() => { void load(); }, []);
useEffect(() => { if (eventTick > 0) void load(true); }, [eventTick]);
const decideAccess = (req: AccessRequest, decision: "approve" | "reject") =>
run(`access-${req.id}-${decision}`, async () => {
const res = await api.decideAccessRequest(token, req.id, { decision, note: decision === "approve" ? "Web 审批通过" : "Web 审批驳回" });
toast.success(`访问申请单已处理：${statusLabel(res.status)}`);
await load(true);
await onRefreshAll();
});
const decideAsset = (assetId: string, decision: "approve" | "reject") =>
run(`asset-${assetId}-${decision}`, async () => {
await api.decideGovernanceAsset(token, assetId, decision, `Web 内容审核：${decision}`);
toast.success(decision === "approve" ? "已批准发布该内容" : "已驳回该投稿内容");
await load(true);
await onRefreshAll();
});
const decideWiki = (revId: string, decision: "approve" | "reject") =>
run(`wiki-${revId}-${decision}`, async () => {
await api.decideWikiCandidate(token, revId, decision, `Web Wiki 审核：${decision}`);
toast.success(decision === "approve" ? "已合入该 Wiki 候选修订" : "已驳回该 Wiki 候选修订");
await load(true);
await onRefreshAll();
});
const governanceTotal = govData.pending_assets.length + govData.pending_wiki_revisions.length;
const pair = (keyPrefix: string, onDecide: (d: "approve" | "reject") => void, labels: [string, string], icon?: React.ReactNode, size: "xs" | "sm" = "sm") => {
const [apKey, rjKey] = [`${keyPrefix}-approve`, `${keyPrefix}-reject`];
return (
<div className="f g2">
<Button variant="success" size={size} icon={icon} loading={busy === apKey} disabled={busy === rjKey} onClick={() => onDecide("approve")}>{labels[0]}</Button>
<Button variant="danger-outline" size={size} loading={busy === rjKey} disabled={busy === apKey} onClick={() => onDecide("reject")}>{labels[1]}</Button>
</div>
);
};
return (
<div className="ui-fade-in v5">
<Card className="p-6">
<h2 className="f ic g2 text-lg f7 c9">
<ClipboardList className="h-5 w-5 cb" /> 抽屉访问申请审批 ({requests.length})
</h2>
<p className="m1 tx c5">若您已在【AI 授权台】确认开放审批权限给自己的 Agent，也可直接在微信或飞书回复 Agent 一句话完成审批。</p>
<div className="m4 dv ds1">
{loading ? (
<div className="v3 y2"><Skeleton className="h-14 wf r2" /><Skeleton className="h-14 wf r2" /></div>
) : requests.length === 0 ? (
<EmptyState icon={Inbox}>暂无待审批访问申请</EmptyState>
) : requests.map((r) => (
<div key={r.id} className="-mx-2 f fw ic jb g3 r2 p2 py-3.5 tc hb7">
<div>
<div className="f fw ic g2">
<span className="f6 c9">{r.applicant_name}</span>
<span className="tx c5">申请访问</span>
<Badge tone="blue">{r.drawer_name}</Badge>
<StatusBadge status={r.status} />
</div>
<p className="m1 tx c6">
期望权限：{accessRoleLabel(r.requested_role)} {r.requested_expires_days ? `(${r.requested_expires_days}天)` : "(长期)"} · 理由：{r.reason || "无"}
</p>
</div>
{pair(`access-${r.id}`, (d) => void decideAccess(r, d), ["通过", "驳回"], <Check className="h3 w3" />)}
</div>
))}
</div>
</Card>
<Card className="p-6">
<h3 className="f ic g2 text-base f7 c9">
<FileCheck className="h-5 w-5 ci6" /> 公共大抽屉入库与 Wiki 候选审核 ({governanceTotal})
</h3>
<div className="m4 v3">
{loading ? (
<div className="space-y-2"><Skeleton className="h-16 wf r2" /><Skeleton className="h-16 wf r2" /></div>
) : governanceTotal === 0 ? (
<EmptyState icon={Inbox}>暂无待监管审核的文件投稿或 Wiki 候选改写</EmptyState>
) : (
<>
{govData.pending_assets.map((a) => (
<div key={a.id} className="f fw ic jb g3 r2 b b2 p-3 tm tc hb3">
<div>
<div className="f fw ic g2">
<span className="f6 c9">《{a.title}》</span>
<StatusBadge status={a.publish_status} />
<Badge tone="gray">{a.drawer_name}</Badge>
</div>
<p className="m1 tx c5">投稿人：{a.creator_name} · 抽屉策略：{governanceModeLabel(a.governance_mode)}</p>
</div>
{pair(`asset-${a.id}`, (d) => void decideAsset(a.id, d), ["批准发布", "驳回"])}
</div>
))}
{govData.pending_wiki_revisions.map((w) => (
<div key={w.revision_id} className="r2 b border-indigo-200 bg-indigo-50/40 p-3 tx">
<div className="f fw ic jb g2">
<div className="f ic g2">
<BookOpen className="hx wx ci6" />
<span className="f6 c9">Wiki 候选修订：{w.page_title} (v{w.revision_num})</span>
<Badge tone="gray">{w.drawer_name}</Badge>
</div>
{pair(`wiki-${w.revision_id}`, (d) => void decideWiki(w.revision_id, d), ["合入主干", "驳回"], undefined, "xs")}
</div>
<p className="m1 c6">{w.change_summary}</p>
{w.diff_patch && <pre className={DIFF_CLS}>{w.diff_patch}</pre>}
</div>
))}
</>
)}
</div>
</Card>
</div>
);
}
export function OrgAuditPanel({ token, currentUser, users, departments, onRefreshAll }: OrgAuditProps) {
const toast = useToast();
const [logs, setLogs] = useState<AuditEntry[]>([]);
const [logsLoading, setLogsLoading] = useState(true);
const [username, setUsername] = useState("");
const [email, setEmail] = useState("");
const [displayName, setDisplayName] = useState("");
const [password, setPassword] = useState("");
const [deptId, setDeptId] = useState(departments[0]?.id || "");
const [role, setRole] = useState("employee");
const [quotaGb, setQuotaGb] = useState("10");
const [creating, setCreating] = useState(false);
useEffect(() => { if (!deptId && departments.length > 0) setDeptId(departments[0].id); }, [departments, deptId]);
const loadLogs = async (silent = false) => {
if (!silent) setLogsLoading(true);
try { setLogs(await api.listAuditLogs(token, 100)); }
catch (err) { toast.error((err as Error).message || "加载审计日志失败"); }
finally { setLogsLoading(false); }
};
useEffect(() => { void loadLogs(); }, []);
const handleCreateUser = async (e: React.FormEvent) => {
e.preventDefault();
if (creating) return;
setCreating(true);
try {
await api.createUser(token, { username, email, password, display_name: displayName, department_id: deptId || null, global_role: role, quota_limit_gb: Number(quotaGb) });
toast.success(`员工【${displayName}】创建成功，已自动开通 ${quotaGb} GB 个人空间与私有抽屉`);
setUsername("");
setEmail("");
setDisplayName("");
setPassword("");
await onRefreshAll();
await loadLogs(true);
} catch (err) { toast.error((err as Error).message || "创建员工失败"); } finally { setCreating(false); }
};
const userInputs: Array<[string, string, string, (v: string) => void]> = [
[username, "登录用户名 (如 lisi)", "text", setUsername], [displayName, "员工姓名 (如 李四)", "text", setDisplayName],
[email, "企业邮箱 (如 lisi@company.local)", "email", setEmail], [password, "初始密码（至少 6 位）", "password", setPassword],
];
return (
<div className="ui-fade-in v5">
{currentUser.global_role === "super_admin" && (
<div className="gd gc gap-5 lg:grid-cols-3">
<Card className="p-5">
<form onSubmit={handleCreateUser} className="space-y-3">
<h3 className="f ic g5 f7 c9"><UserPlus className="hx wx cb" /> 新增员工（自动分配配额）</h3>
{userInputs.map(([val, ph, type, set]) => (
<Input key={ph} type={type} value={val} onChange={(e) => set(e.target.value)} disabled={creating} placeholder={ph} required className="py-1.5" autoComplete={type === "password" ? "new-password" : undefined} minLength={type === "password" ? 6 : undefined} />
))}
<div className="gd grid-cols-2 g2">
<Select value={deptId} onChange={(e) => setDeptId(e.target.value)} disabled={creating} className="ui-input-sm pv">
{departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
</Select>
<Select value={role} onChange={(e) => setRole(e.target.value)} disabled={creating} className="ui-input-sm pv">
{ROLE_OPTIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
</Select>
</div>
<Field label="初始个人空间配额 (GB)">
<Input type="number" value={quotaGb} onChange={(e) => setQuotaGb(e.target.value)} disabled={creating} className="py-1.5" />
</Field>
<Button type="submit" variant="dark" size="md" className="w-full" loading={creating}>{creating ? "正在创建…" : "创建员工账号"}</Button>
</form>
</Card>
<Card className="p-5 lg:col-span-2">
<h3 className="f ic g5 f7 c9"><Users className="hx wx cb" /> 组织成员与配额概览 ({users.length})</h3>
<div className="mt-3 max-h-80 space-y-0.5 overflow-y-auto overflow-x-hidden">
{users.map((u) => (
<div key={u.id} className="flex flex-wrap ic justify-between gap-x-2 gap-y-1 rounded-lg px-2 py-2.5 text-sm transition-colors hover:bg-slate-50">
<div className="flex min-w-0 items-center">
<span className="font-semibold text-slate-900">{u.display_name}</span>
<span className="ml-2 text-xs text-slate-500">@{u.username}</span>
<span className={cn("ml-2 shrink-0 rounded-full px-2 py-0.5 text-xs", ROLE_STYLE[u.global_role] || ROLE_STYLE.employee)}>{roleLabel(u.global_role)}</span>
</div>
{u.master_quota && (
<div className="text-xs leading-5 text-slate-600">
总额 {formatBytes(u.master_quota.quota_limit_bytes)} · 已划拨协同 {formatBytes(u.master_quota.allocated_to_children_bytes)} · 剩余 {formatBytes(u.master_quota.available_bytes)}
</div>
)}
</div>
))}
</div>
</Card>
</div>
)}
<Card className="p-5">
<div className="f ic jb g2">
<h3 className="f ic g2 f7 c9"><ShieldCheck className="h-5 w-5 text-emerald-600" /> 企业级不可篡改审计账本（Append-Only）</h3>
<Button variant="outline" loading={logsLoading} onClick={() => void loadLogs()}>刷新日志</Button>
</div>
<div className="mt-3 max-h-[420px] oa">
<table className="wf tl tx">
<thead className="border-b b2 c5">
<tr>{["时间", "操作人", "渠道 / Agent", "动作", "结果", "最源头 Origin / 详情"].map((h) => <th key={h} className="y2 pr-3 last:pr-0">{h}</th>)}</tr>
</thead>
<tbody className="dv ds1">
{logsLoading ? (
[0, 1, 2, 3].map((i) => <tr key={i}><td colSpan={6} className="py-2.5"><Skeleton className="hx wf" /></td></tr>)
) : logs.length === 0 ? (
<tr><td colSpan={6} className="py-8 tcc c4">暂无审计日志</td></tr>
) : logs.map((l) => (
<tr key={l.id} className="tc hb7">
<td className="whitespace-nowrap y2 pr-3 c5">{new Date(l.occurred_at).toLocaleString()}</td>
<td className="y2 pr-3 fm c9">{l.actor_name}</td>
<td className="y2 pr-3">
<span className="rd s1 p1 y1 f0" title={l.auth_mode}>{AUTH_MODE_LABEL[l.auth_mode] || l.auth_mode}</span>
</td>
<td className="y2 pr-3 f0 c8">{l.action}</td>
<td className="y2 pr-3"><StatusBadge status={l.result} /></td>
<td className="y2 f0 t1 c5">
{l.origin_id ? `origin:${l.origin_id.slice(0, 8)} ` : ""}
{JSON.stringify(l.detail_json)}
</td>
</tr>
))}
</tbody>
</table>
</div>
</Card>
</div>
);
}