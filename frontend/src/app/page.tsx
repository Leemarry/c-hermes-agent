"use client";
import React, { useEffect, useRef, useState } from "react";
import { Bell, Bot, Building2, Check, ClipboardCheck, Eye, EyeOff, FolderLock, HardDrive, Lock, LogOut, MessageSquare, PanelLeftClose, PanelLeftOpen, Plug, Plus, RefreshCw, Search, Shield, User as UserIcon, Users, } from "lucide-react";
import { AgentHubPanel } from "@/components/AgentHubPanel";
import { ApprovalsPanel, OrgAuditPanel } from "@/components/ApprovalsAndAuditPanel";
import { ChatPanel } from "@/components/ChatPanel";
import { DrawerWorkspace } from "@/components/DrawerWorkspace";
import { parseDrawerLink } from "@/components/drawerLink";
import { ModelsAdminPanel } from "@/components/ModelsAdminPanel";
import { PromptTemplatesCard } from "@/components/PromptTemplatesCard";
import { RbacPermissionsCard } from "@/components/RbacPermissionsCard";
import { canViewAdminPanel, resolveAdminTab, visibleAdminTabs } from "@/components/rbacLogic";
import { NotificationPreferencesCard } from "@/components/NotificationPreferencesCard";
import { SearchPanel } from "@/components/SearchPanel";
import { StewardCenter } from "@/components/StewardCenter";
import { TenantOrgPanel } from "@/components/TenantOrgPanel";
import { Badge, Button, CloseButton, Field, Input, Modal, PageHeader, Select, Skeleton, Spinner, StatTile, Tabs, Textarea, cn, useToast, type IconType } from "@/components/ui";
import { api, formatBytes } from "@/lib/api";
import { eventTypeLabel, roleLabel } from "@/lib/displayLabels";
import type { Department, Drawer, FeishuChat, NotificationInboxItem, NotificationSummary, User, UserGroup } from "@/lib/types";
type NavSection = "workbench" | "chat" | "approvals" | "assistants" | "admin";
type WorkbenchTab = "drawer" | "search";
type AdminTab = "tenant_org" | "prompts" | "models" | "channels" | "audit";
const DEMO_ACCOUNTS = [
{ label: "总监管 (admin)", username: "admin", password: "Admin@123456", badge: "全局配置 + 公共终审" },
{ label: "分监管 (subadmin)", username: "subadmin", password: "SubAdmin@123", badge: "公共大抽屉初审/治理" },
{ label: "普通员工 (zhangsan)", username: "zhangsan", password: "User@123456", badge: "10G 个人 + 1G 协同" },];
const SHOW_DEMO_ACCOUNTS = process.env.NEXT_PUBLIC_SHOW_DEMO_ACCOUNTS === "true";
const AUTH_FAILURE_RE = /凭证|令牌|401|账号已被禁用/;
function BootScreen({ label }: { label: string }) {
return (
<div className="f min-h-screen flex-col ic jc gap-4 bg-gradient-to-br from-slate-900 via-slate-800 to-blue-950">
<div className="f h-12 w-12 ic jc r4 bg-white/10 cw shadow-lg"><HardDrive className="h-6 w-6" /></div>
<div className="f ic g2 tm c3"><Spinner /> {label}</div>
<Skeleton className="h-1.5 w-44 bg-white/10" />
</div>);}
function Pane({ active, mounted, children }: { active: boolean; mounted: boolean; children: React.ReactNode }) {
if (!mounted) return null;
return <div aria-hidden={!active} className={active ? "ui-pane ui-pane-active" : "hidden"}>{children}</div>;}
function UserCheckList({ users, selfId, selected, onChange, tone = "blue" }: { users: User[]; selfId: string; selected: string[]; onChange: (ids: string[]) => void; tone?: "blue" | "indigo" }) {
return (
<div className="m1 max-h-28 space-y-0.5 oa r2 b b2 p-2">
{users.filter((u) => u.id !== selfId).map((u) => {
const checked = selected.includes(u.id);
return (
<label key={u.id} className={cn("f cp ic g2 rd p2 py-1 tx tc", checked ? (tone === "indigo" ? "bi50 ci8" : "bb text-blue-800") : "hover:bg-slate-50")}>
<input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked ? [...selected, u.id] : selected.filter((id) => id !== u.id))} />
<span>{u.display_name} (@{u.username})</span>
</label>);})}
</div>);}
export default function HomePage() {
const toast = useToast();
const mainRef = useRef<HTMLElement | null>(null);
const [token, setToken] = useState<string | null>(null);
const [user, setUser] = useState<User | null>(null);
const [booting, setBooting] = useState(true);
const [bootError, setBootError] = useState<string | null>(null);
const [refreshing, setRefreshing] = useState(false);
const [username, setUsername] = useState("");
const [password, setPassword] = useState("");
const [showPassword, setShowPassword] = useState(false);
const [loginError, setLoginError] = useState<string | null>(null);
const [loggingIn, setLoggingIn] = useState<string | null>(null);
const [section, setSection] = useState<NavSection>("workbench");
const [workbenchTab, setWorkbenchTab] = useState<WorkbenchTab>("drawer");
const [adminTab, setAdminTab] = useState<AdminTab>("tenant_org");
const [pendingGroupBind, setPendingGroupBind] = useState<{ chat: FeishuChat; mountId: string } | null>(null);
const [visited, setVisited] = useState<string[]>(["workbench", "workbench:drawer"]);
const viewKey = section === "admin" ? `admin:${adminTab}` : section === "workbench" ? `workbench:${workbenchTab}` : section;
const alive = (key: string) => key === section || key === viewKey || visited.includes(key);
useEffect(() => { setVisited((prev) => (prev.includes(viewKey) ? prev : [...prev, viewKey])); }, [viewKey]);
useEffect(() => {
mainRef.current?.scrollTo({ top: 0, behavior: "auto" });
}, [section]);
const [accessibleDrawers, setAccessibleDrawers] = useState<Drawer[]>([]);
const [discoverableDrawers, setDiscoverableDrawers] = useState<Drawer[]>([]);
const [selectedDrawerId, setSelectedDrawerId] = useState<string | null>(null);
const [wikiJumpTarget, setWikiJumpTarget] = useState<{ drawerId: string; pageId: string; nonce: number } | null>(null);
const [assetJumpTarget, setAssetJumpTarget] = useState<{ drawerId: string; assetId: string } | null>(null);
const [users, setUsers] = useState<User[]>([]);
const [departments, setDepartments] = useState<Department[]>([]);
const [groups, setGroups] = useState<UserGroup[]>([]);
// 划拨配额创建协同抽屉
const [showCreateCollab, setShowCreateCollab] = useState(false);
const [collabName, setCollabName] = useState("");
const [collabDesc, setCollabDesc] = useState("");
const [carveMb, setCarveMb] = useState("1024");
const [collabJoinPolicy, setCollabJoinPolicy] = useState<"invite_only" | "approval_required">("invite_only");
const [collabVisibility, setCollabVisibility] = useState<"hidden" | "discoverable">("hidden");
const [selectedInvitees, setSelectedInvitees] = useState<string[]>([]);
const [inviteeRole, setInviteeRole] = useState("editor");
const [creatingCollab, setCreatingCollab] = useState(false);
// 申请加入可发现抽屉
const [applyTarget, setApplyTarget] = useState<Drawer | null>(null);
const [applyReason, setApplyReason] = useState("");
const [applyRole, setApplyRole] = useState("viewer_download");
const [applying, setApplying] = useState(false);
// 超管新建公司/部门公共项目大抽屉
const [showCreatePublic, setShowCreatePublic] = useState(false);
const [pubName, setPubName] = useState("");
const [pubDesc, setPubDesc] = useState("");
const [pubType, setPubType] = useState<"company_public" | "department">("company_public");
const [pubAccessPreset, setPubAccessPreset] = useState<"open" | "approval" | "invite">("approval");
const [pubGovMode, setPubGovMode] = useState<"none" | "single_tier" | "two_tier">("two_tier");
const [pubPublishPolicy, setPubPublishPolicy] = useState<"auto_publish" | "post_audit" | "pre_audit">("pre_audit");
const [pubAiPrivacy, setPubAiPrivacy] = useState<"cloud_allowed" | "local_only" | "disabled">("cloud_allowed");
const [pubAutoWiki, setPubAutoWiki] = useState(false);
const [pubCollectionsText, setPubCollectionsText] = useState("项目方案, 合同与报价, 交付验收");
const [pubSubAdmins, setPubSubAdmins] = useState<string[]>([]);
const [pubMembers, setPubMembers] = useState<string[]>([]);
const [pubMemberRole, setPubMemberRole] = useState("editor");
const [creatingPublic, setCreatingPublic] = useState(false);
// 企业级实时 SSE 推送与站内消息中心
const [sseStatus, setSseStatus] = useState<"idle" | "connected" | "reconnecting">("idle");
const [eventTick, setEventTick] = useState(0);
const [inboxOpen, setInboxOpen] = useState(false);
const [prefsModalOpen, setPrefsModalOpen] = useState(false);
const [railExpanded, setRailExpanded] = useState(false);
const [notifSummary, setNotifSummary] = useState<NotificationSummary>({ unread_count: 0, pending_approvals_count: 0, items: [] });
const refreshRef = useRef<(activeToken?: string) => Promise<void>>(async () => {});
const toggleRail = () => setRailExpanded((v) => { const next = !v; window.localStorage.setItem("dh_rail_expanded", next ? "1" : "0"); return next; });
useEffect(() => {
if (window.localStorage.getItem("dh_rail_expanded") === "1") setRailExpanded(true);
const mq = window.matchMedia("(max-width: 1023px)");
const collapse = () => { if (mq.matches) setRailExpanded(false); };
collapse();
mq.addEventListener("change", collapse);
return () => mq.removeEventListener("change", collapse);
}, []);
useEffect(() => {
const saved = window.localStorage.getItem("dh_jwt");
if (saved) setToken(saved);
else setBooting(false);
}, []);
const loadNotifSummary = async (activeToken?: string) => {
const t = activeToken || token;
if (!t) return;
try { setNotifSummary(await api.getNotificationSummary(t, 30)); } catch { /* ignore transient notification fetch errors */ }};
const refreshAll = async (activeToken?: string) => {
const t = activeToken || token;
if (!t) return;
setRefreshing(true);
try {
const [me, drawerData, userList, deptList, groupList, summary] = await Promise.all([
api.me(t), api.listDrawers(t), api.listUsers(t), api.listDepartments(t), api.listGroups(t), api.getNotificationSummary(t, 30).catch(() => null),]);
setUser(me);
setBootError(null);
setAccessibleDrawers(drawerData.accessible);
setDiscoverableDrawers(drawerData.discoverable);
setUsers(userList);
setDepartments(deptList);
setGroups(groupList);
if (summary) setNotifSummary(summary);
const url = new URL(window.location.href);
if (url.searchParams.has("asset_id") || url.searchParams.has("wiki_page_id")) {
  const target = parseDrawerLink(url.search, drawerData.accessible);
  for (const key of ["drawer_id", "tab", "asset_id", "wiki_page_id"]) url.searchParams.delete(key);
  window.history.replaceState(window.history.state, "", url);
  if (target) {
    setSection("workbench");
    setWorkbenchTab("drawer");
    setSelectedDrawerId(target.drawerId);
    if (target.pageId) setWikiJumpTarget({ drawerId: target.drawerId, pageId: target.pageId, nonce: Date.now() });
    if (target.assetId) setAssetJumpTarget({ drawerId: target.drawerId, assetId: target.assetId });
    return;}
  toast.error("链接无效或没有访问该抽屉的权限");}
setSelectedDrawerId((id) => drawerData.accessible.some((d) => d.id === id) ? id : drawerData.accessible[0]?.id ?? null);
} catch (err) {
const msg = (err as Error).message || "网络异常，请稍后重试";
if (AUTH_FAILURE_RE.test(msg)) {
window.localStorage.removeItem("dh_jwt");
setToken(null);
setUser(null);
toast.error("登录已失效，请重新登录");
} else if (!user) {
setBootError(`恢复工作台失败：${msg}`);
toast.error(msg);
} else toast.error(`刷新数据失败：${msg}`);
} finally {
setRefreshing(false);
setBooting(false);}};
refreshRef.current = refreshAll;
useEffect(() => {
if (token) void refreshAll(token);
}, [token]);
// Persistent real-time SSE connection with automatic exponential-backoff reconnect (zero polling)
useEffect(() => {
if (!token) { setSseStatus("idle"); return; }
let closed = false;
let controller: AbortController | null = null;
let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
let backoffMs = 2000;
const scheduleReconnect = () => {
if (closed || reconnectTimer) return;
setSseStatus("reconnecting");
const delay = backoffMs;
backoffMs = Math.min(15000, Math.round(backoffMs * 1.6));
reconnectTimer = setTimeout(() => {
reconnectTimer = null;
void connect();
}, delay);};
const connect = async () => {
if (closed) return;
controller = new AbortController();
try {
await api.streamEvents(token, controller.signal, (eventName, data) => {
if (eventName === "connected") {
backoffMs = 2000;
setSseStatus("connected");
return;}
if (eventName !== "drawer_event") return;
try {
const payload = JSON.parse(data) as { event_type?: string; summary?: string; urgency?: string };
const et = payload.event_type || "";
const text = payload.summary || "收到新的实时协同动态";
if (payload.urgency === "high" || et.startsWith("access.") || et.startsWith("governance.") || et.startsWith("alert.")) toast.info(`实时提醒：${text}`);
else toast.success(`抽屉动态：${text}`);
setEventTick((n) => n + 1);
void loadNotifSummary(token);
if (["access.request_decided", "drawer.member_granted", "drawer.member_revoked", "drawer.file_published", "asset.promoted"].includes(et)) void refreshRef.current(token);
} catch { /* ignore malformed event */ }});
if (!closed) scheduleReconnect();
} catch (err) {
if (closed) return;
if ((err as { status?: number }).status === 401) {
window.localStorage.removeItem("dh_jwt");
setToken(null);
setUser(null);
toast.error("登录已失效，请重新登录");
return;}
scheduleReconnect();}};
void connect();
const onVisible = () => { if (document.visibilityState === "visible") void loadNotifSummary(token); };
document.addEventListener("visibilitychange", onVisible);
return () => {
closed = true;
document.removeEventListener("visibilitychange", onVisible);
if (reconnectTimer) clearTimeout(reconnectTimer);
if (controller) controller.abort();};
}, [token]);
const doLogin = async (key: string, u: string, p: string) => {
if (loggingIn) return;
setUsername(u);
setPassword(p);
setLoginError(null);
setBootError(null);
setLoggingIn(key);
try {
const res = await api.login(u.trim(), p);
window.localStorage.setItem("dh_jwt", res.access_token);
setBooting(false);
setToken(res.access_token);
setUser(res.user);
setPassword("");
setShowPassword(false);
} catch (err) {
setLoginError((err as Error).message || "登录失败，请稍后重试");
} finally {
setLoggingIn(null);}};
const handleLogout = () => {
window.localStorage.removeItem("dh_jwt");
setToken(null);
setUser(null);
setUsername("");
setPassword("");
setShowPassword(false);
setLoginError(null);
setBootError(null);
setSection("workbench");
setWorkbenchTab("drawer");
setAdminTab("tenant_org");};
const handleCreateCollab = async (e: React.FormEvent) => {
e.preventDefault();
if (!token || creatingCollab) return;
if (!collabName.trim()) return toast.error("请填写协同抽屉名称");
setCreatingCollab(true);
try {
const created = await api.createDrawer(token, {
name: collabName.trim(), description: collabDesc, drawer_type: "collab", carve_quota_mb: Number(carveMb),
visibility_mode: collabVisibility, join_policy: collabJoinPolicy, initial_member_ids: selectedInvitees, initial_member_role: inviteeRole,});
setShowCreateCollab(false);
setCollabName("");
setCollabDesc("");
setSelectedInvitees([]);
toast.success(`已从您的个人空间划拨 ${carveMb} MB 创建协同抽屉【${created.name}】`);
await refreshAll();
setSelectedDrawerId(created.id);
setSection("workbench");
setWorkbenchTab("drawer");
} catch (err) {
toast.error((err as Error).message || "创建协同抽屉失败");
} finally {
setCreatingCollab(false);}};
const handleApplySubmit = async (e: React.FormEvent) => {
e.preventDefault();
if (!token || !applyTarget || applying) return;
setApplying(true);
try {
await api.requestDrawerAccess(token, applyTarget.id, { requested_role: applyRole, reason: applyReason });
toast.success(`已向【${applyTarget.name}】提交访问申请，等待管理员或已授权 AI 代理审批`);
setApplyTarget(null);
setApplyReason("");
} catch (err) {
toast.error((err as Error).message || "提交申请失败");
} finally {
setApplying(false);}};
const handleCreatePublicDrawer = async (e: React.FormEvent) => {
e.preventDefault();
if (!token || creatingPublic) return;
if (!pubName.trim()) return toast.error("请填写公共/部门项目库名称");
const vis = pubAccessPreset === "open" ? "org_open" : pubAccessPreset === "approval" ? "discoverable" : "hidden";
const join = pubAccessPreset === "open" ? "auto_join" : pubAccessPreset === "approval" ? "approval_required" : "invite_only";
const initialCols = pubCollectionsText.split(/[,，、\n]+/).map((s) => s.trim()).filter(Boolean);
setCreatingPublic(true);
try {
const created = await api.createDrawer(token, {
name: pubName.trim(), description: pubDesc, drawer_type: pubType, visibility_mode: vis, join_policy: join,
governance_mode: pubGovMode, publish_policy: pubPublishPolicy, ai_privacy_mode: pubAiPrivacy, auto_compile_wiki: pubAutoWiki,
initial_collections: initialCols, sub_admin_ids: pubSubAdmins, initial_member_ids: pubMembers, initial_member_role: pubMemberRole,});
setShowCreatePublic(false);
setPubName("");
setPubDesc("");
setPubSubAdmins([]);
setPubMembers([]);
toast.success(`已创建公司/部门项目大抽屉【${created.name}】`);
await refreshAll();
setSelectedDrawerId(created.id);
setSection("workbench");
setWorkbenchTab("drawer");
} catch (err) {
toast.error((err as Error).message || "创建公共大抽屉失败");
} finally {
setCreatingPublic(false);}};
const handleOpenNotificationItem = async (item: NotificationInboxItem) => {
if (!token) return;
if (!item.is_read) {
setNotifSummary((prev) => ({
...prev, unread_count: Math.max(0, prev.unread_count - 1),
items: prev.items.map((x) => (x.event_id === item.event_id ? { ...x, is_read: true } : x)),
}));
void api.markNotificationsRead(token, { event_ids: [item.event_id] });}
setInboxOpen(false);
const et = item.event_type || "";
const targetDrawerId = item.payload_json?.drawer_id;
if (et === "access.request_created" || et === "governance.candidate_pending") setSection("approvals");
else if (targetDrawerId && accessibleDrawers.some((d) => d.id === targetDrawerId)) {
setSelectedDrawerId(targetDrawerId);
setWorkbenchTab("drawer");
setSection("workbench");
} else setSection("assistants");};
const handleMarkAllRead = async () => {
if (!token) return;
setNotifSummary((prev) => ({ ...prev, unread_count: 0, items: prev.items.map((x) => ({ ...x, is_read: true })) }));
await api.markNotificationsRead(token, { mark_all: true });};
if (booting) return <BootScreen label="正在准备工作台…" />;
if (token && !user && !bootError) return <BootScreen label="正在恢复工作台…" />;
if (!token || !user) {
return (
<div className="ui-auth-bg f min-h-screen ic jc p-4">
<div className="ui-slide-up wf max-w-md space-y-4">
<form onSubmit={(e) => { e.preventDefault(); void doLogin("form", username, password); }} className="ui-login-card v5 r4 p-8">
<div>
<div className="inline-flex ic g2 rf bb p3 py-1 tx f6 cb7">
<HardDrive className="h3 w3" /> Enterprise Drawer & LLM Wiki Hub
</div>
<h1 className="mt-3 text-2xl f7 c9">企业抽屉式知识协同中枢</h1>
<p className="m1 tm c5">白盒可视管理 · 最源头血缘 · Web 确认 AI 委托</p>
</div>
{bootError && <div className="ui-fade-in r2 b border-amber-200 ba50 p-3 tx ca8">{bootError}</div>}
{loginError && (
<div key={loginError} role="alert" className="ui-shake r2 b border-red-200 br50 p-3 tx text-red-700">{loginError}</div>)}
<div className="space-y-3">
<div>
<label className="ui-label" htmlFor="login-username">用户名</label>
<div className="relative m1">
<UserIcon className="pe absolute left-3.5 top-1/2 hx wx -translate-y-1/2 c4" />
<Input id="login-username" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} placeholder="请输入用户名" disabled={loggingIn !== null} className="r3 py-2.5 pl-10" autoFocus required />
</div>
</div>
<div>
<label className="ui-label" htmlFor="login-password">密码</label>
<div className="relative m1">
<Lock className="pe absolute left-3.5 top-1/2 hx wx -translate-y-1/2 c4" />
<Input id="login-password" type={showPassword ? "text" : "password"} autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="请输入登录密码" disabled={loggingIn !== null} className="r3 py-2.5 pl-10 pr-11" required />
<button type="button" tabIndex={-1} onClick={() => setShowPassword((v) => !v)} aria-label={showPassword ? "隐藏密码" : "显示密码"} title={showPassword ? "隐藏密码" : "显示密码"}
className="ui-press absolute right-2.5 top-1/2 -translate-y-1/2 r2 p-1.5 c4 hb1 ht6">
{showPassword ? <EyeOff className="hx wx" /> : <Eye className="hx wx" />}
</button>
</div>
</div>
</div>
<Button type="submit" size="lg" loading={loggingIn === "form"} className="wf r3 y3 f6">
{loggingIn === "form" ? "登录中…" : "登录工作台"}
</Button>
<p className="tx c5">账号由企业管理员发放，如需开通或重置密码请联系管理员。</p>
{SHOW_DEMO_ACCOUNTS && (
<div className="border-t b1 pt-4">
<div className="mb-2 tx f6 c5">本地体验账号（一键切换 3 种角色）：</div>
<div className="space-y-1.5">
{DEMO_ACCOUNTS.map((acc) => {
const isBusy = loggingIn === acc.username;
return (
<button key={acc.username} type="button" disabled={loggingIn !== null} onClick={() => void doLogin(acc.username, acc.username, acc.password)}
className={cn("f wf ic jb g3 r3 b p3 y2 tl tx ta d1",
isBusy ? "border-blue-400 bb" : "b2 hover:border-blue-400 hbb active:scale-[0.99]", loggingIn !== null && !isBusy && "opacity-50")}>
<span className="f6 c8">{acc.label}</span>
{isBusy ? <span className="f ic g5 cb7"><Spinner className="h3 w3" /> 登录中…</span> : <span className="text-slate-500">{acc.badge}</span>}
</button>);})}
</div>
</div>)}
</form>
</div>
</div>);}
const personalDrawers = accessibleDrawers.filter((d) => d.drawer_type === "personal");
const collabDrawers = accessibleDrawers.filter((d) => d.drawer_type === "collab");
const publicDrawers = accessibleDrawers.filter((d) => d.drawer_type === "company_public" || d.drawer_type === "department");
const activeDrawer = accessibleDrawers.find((d) => d.id === selectedDrawerId) || null;
const perms = new Set(user.permissions || []);
const can = (k: string) => user.global_role === "super_admin" || perms.has(k);
const isAdmin = canViewAdminPanel(user) || user.global_role === "super_admin";
const navItems: Array<{ key: NavSection; label: string; icon: IconType }> = [
{ key: "workbench", label: "工作台", icon: Search },
{ key: "chat", label: "对话", icon: MessageSquare },
{ key: "approvals", label: "待办", icon: ClipboardCheck },
{ key: "assistants", label: "我的助手", icon: Bot },
...(isAdmin ? [{ key: "admin" as NavSection, label: "管理后台", icon: Shield }] : []),];
const adminTabs = visibleAdminTabs(user);
const activeAdminTab = resolveAdminTab(user, adminTab) as AdminTab;
const statusText = sseStatus === "connected" ? "实时事件流已连接（秒级推送）" : sseStatus === "reconnecting" ? "实时通道重连中…" : "实时推送未连接";
const statusShort = sseStatus === "connected" ? "实时推送已连接" : sseStatus === "reconnecting" ? "实时通道重连中…" : "实时推送未连接";
const statusDot = sseStatus === "connected" ? "bg-emerald-500" : sseStatus === "reconnecting" ? "bg-amber-500 animate-pulse" : "bg-slate-300";
const unread = notifSummary.unread_count;
const pendingCount = notifSummary.pending_approvals_count;
const openInbox = () => { setInboxOpen((v) => !v); void loadNotifSummary(); };
const drawerBtn = (d: Drawer, Icon: IconType, tone: string) => {
const active = section === "workbench" && workbenchTab === "drawer" && selectedDrawerId === d.id;
return (
<button key={d.id} type="button" onClick={() => { setSelectedDrawerId(d.id); setWorkbenchTab("drawer"); setSection("workbench"); }}
className={cn("flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs transition", active ? "bg-slate-100 font-semibold text-slate-900" : "text-slate-500 hover:bg-slate-50 hover:text-slate-800")}>
<Icon className={cn("h-3.5 w-3.5 shrink-0", tone)} /><span className="truncate">{d.name}</span>
</button>);};
const quota = user.master_quota;
const usedPct = quota && quota.quota_limit_bytes > 0 ? Math.min(100, Math.round(((quota.used_bytes + quota.allocated_to_children_bytes) / quota.quota_limit_bytes) * 100)) : 0;
const railIcon = "ui-press relative flex h-9 w-9 items-center justify-center rounded-xl text-slate-500 transition hover:bg-slate-100 hover:text-slate-800 disabled:opacity-60";
const drawerGroups = [
{ title: "我的私有抽屉", items: personalDrawers, Icon: FolderLock, tone: "text-amber-500" },
{ title: "协同办公抽屉", items: collabDrawers, Icon: Users, tone: "text-emerald-500", empty: "可从 10G 中划出 1G 建协同", action: { label: "划空间建", title: "从个人空间划出配额新建协同抽屉", onClick: () => setShowCreateCollab(true), cls: "bg-blue-50 text-blue-600 hover:bg-blue-100" } },
{ title: "公司公共大抽屉", items: publicDrawers, Icon: Building2, tone: "text-blue-500", action: user.global_role === "super_admin" ? { label: "建项目库", title: "以总监管权限新建公司级或部门级公共项目库", onClick: () => setShowCreatePublic(true), cls: "bg-indigo-50 text-indigo-600 hover:bg-indigo-100" } : undefined },];
const shellStyle = { "--sidebar-w": railExpanded ? "232px" : "64px" } as React.CSSProperties;
const unreadBadge = unread > 0 ? <span className="absolute -right-0.5 -top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-red-500 px-1 text-[9px] font-bold leading-none text-white tabular-nums">{unread}</span> : null;
return (
<div className="flex h-screen flex-col overflow-hidden bg-[var(--bg-canvas)] lg:flex-row" style={shellStyle}>
{refreshing && <div className="ui-top-progress" aria-hidden="true" />}
<aside className={cn("app-sidebar relative z-30 flex shrink-0 flex-col border-b border-slate-200/80 bg-white/95 text-slate-700 shadow-[1px_0_0_rgba(15,23,42,0.03)] backdrop-blur transition-[width] duration-200 lg:h-screen lg:border-b-0 lg:border-r", railExpanded ? "w-full lg:w-[232px]" : "w-full lg:w-16")}>
<div className={cn("app-sidebar-head flex h-14 shrink-0 items-center border-b border-slate-100", railExpanded ? "justify-between gap-2 px-3" : "justify-center gap-2 px-2")}>
{railExpanded ? (<>
<div className="flex min-w-0 items-center gap-2"><span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-blue-600 to-indigo-600 text-white shadow-sm shadow-blue-600/25"><HardDrive className="h-4 w-4" /></span><span className="truncate text-sm font-bold tracking-tight text-slate-900">Drawer Wiki Hub</span></div>
<button type="button" onClick={toggleRail} title="折叠侧边栏" aria-label="折叠侧边栏" className="ui-press flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"><PanelLeftClose className="h-4 w-4" /></button></>
) : (<>
<button type="button" onClick={toggleRail} title="展开侧边栏" aria-label="展开侧边栏" className="ui-press flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-blue-600 to-indigo-600 text-white shadow-sm shadow-blue-600/25"><PanelLeftOpen className="h-4 w-4" /></button></>)}
</div>
<div className={cn("app-sidebar-body flex min-h-0 flex-1 flex-col", railExpanded ? "gap-3 p-3" : "items-center gap-2 px-2 py-3")}>
{railExpanded ? (
<div className="rounded-2xl border border-slate-100 bg-slate-50/80 p-2.5">
<div className="flex items-center gap-2">
<span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-slate-900 text-xs font-bold text-white">{user.display_name.slice(0, 1)}</span>
<div className="min-w-0 flex-1"><p className="truncate text-xs font-semibold text-slate-900">{user.display_name}</p><p className="truncate text-[10px] text-slate-500">@{user.username} · {roleLabel(user.global_role)}</p></div>
</div>
{quota && (
<div className="mt-2.5">
<div className="flex items-center justify-between text-[10px] text-slate-500"><span>个人主配额池 {formatBytes(quota.quota_limit_bytes)}</span><span>{usedPct}%</span></div>
<div className="mt-1 h-1.5 overflow-hidden rounded-full bg-slate-200" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={usedPct} aria-label="个人主配额池已使用比例"><div className={cn("h-full rounded-full transition-all duration-500", usedPct >= 90 ? "bg-red-500" : usedPct >= 70 ? "bg-amber-500" : "bg-emerald-500")} style={{ width: `${usedPct}%` }} /></div>
<div className="mt-1.5 flex items-center justify-between text-[10px] text-slate-400"><span>私有 {formatBytes(quota.used_bytes)} · 协同 {formatBytes(quota.allocated_to_children_bytes)}</span><span className="font-medium text-emerald-600">余 {formatBytes(quota.available_bytes)}</span></div>
</div>)}
</div>
) : (
<button type="button" onClick={toggleRail} title={`${user.display_name} (@{user.username}) · ${roleLabel(user.global_role)}（点击展开侧边栏）`} className="app-sidebar-user flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-slate-900 text-xs font-bold text-white">{user.display_name.slice(0, 1)}</button>)}
<nav className={cn("app-sidebar-nav flex w-full flex-col gap-1", !railExpanded && "items-center")} aria-label="主导航">
{navItems.map(({ key, label, icon: Icon }) => {
const active = section === key;
return (
<button key={key} type="button" onClick={() => setSection(key)} aria-current={active ? "page" : undefined} title={railExpanded ? undefined : label}
className={cn("app-nav-btn ui-press relative flex items-center rounded-xl text-sm transition-colors", railExpanded ? "h-9 w-full gap-2.5 px-3" : "h-10 w-10 justify-center", active ? "bg-blue-50 font-semibold text-blue-700" : "text-slate-500 hover:bg-slate-100/80 hover:text-slate-900")}>
<Icon className="h-4 w-4 shrink-0" />{railExpanded ? <span className="flex-1 truncate text-left">{label}</span> : <span className="app-nav-label">{label}</span>}
{key === "approvals" && pendingCount > 0 && <span className={railExpanded ? "rounded-full bg-red-500 px-1.5 py-0.5 text-[10px] font-bold leading-none text-white tabular-nums" : "absolute right-1 top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-red-500 px-1 text-[9px] font-bold leading-none text-white"}>{pendingCount}</span>}
</button>);})}
</nav>
{railExpanded && section === "workbench" && (
<div className="min-h-0 flex-1 space-y-3 overflow-y-auto border-t border-slate-100 pt-3">
{drawerGroups.map(({ title, items, Icon, tone, empty, action }) => (
<div key={title}>
<div className="flex items-center justify-between px-2 pb-1"><p className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">{title}</p>{action && <button type="button" onClick={action.onClick} title={action.title} className={cn("ui-press inline-flex items-center gap-0.5 rounded-md px-1.5 py-0.5 text-[10px] font-semibold", action.cls)}><Plus className="h-3 w-3" />{action.label}</button>}</div>
<div className="space-y-0.5">{items.length === 0 && empty ? <p className="px-2 py-1.5 text-[10px] text-slate-400">{empty}</p> : items.map((d) => drawerBtn(d, Icon, tone))}</div>
</div>
))}
{discoverableDrawers.length > 0 && (
<div><p className="px-2 pb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">可申请加入的抽屉</p><div className="space-y-0.5">
{discoverableDrawers.map((d) => (
<button key={d.id} type="button" onClick={() => setApplyTarget(d)} className="flex w-full items-center justify-between gap-2 rounded-lg border border-slate-100 px-2 py-1.5 text-left text-xs text-slate-600 transition hover:border-slate-200 hover:bg-slate-50"><span className="flex min-w-0 items-center gap-1.5"><Lock className="h-3.5 w-3.5 shrink-0 text-amber-500" /><span className="truncate">{d.name}</span></span><span className="shrink-0 text-[10px] font-medium text-blue-600">申请</span></button>
))}
</div></div>)}
</div>)}
</div>
<div className={cn("app-sidebar-foot shrink-0 border-t border-slate-100", railExpanded ? "space-y-2 p-3" : "flex flex-col items-center gap-1.5 px-2 py-3")}>
{railExpanded ? (<>
<button type="button" onClick={openInbox} className="flex w-full items-center gap-2 rounded-xl border border-slate-200/80 bg-slate-50/70 px-2.5 py-2 text-left transition hover:bg-slate-100">
<span className={cn("h-2 w-2 shrink-0 rounded-full", statusDot)} /><span className="min-w-0 flex-1"><span className="block text-[11px] font-semibold text-slate-700">{statusShort}</span><span className="block text-[10px] text-slate-400">实时消息中心 · 点击查看通知</span></span>
<span className="relative flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-slate-500"><Bell className="h-4 w-4" />{unreadBadge}</span>
</button>
<div className="flex items-center gap-1">
<button type="button" onClick={() => void refreshAll()} disabled={refreshing} title="刷新全部数据" aria-label="刷新全部数据" className="ui-press flex h-8 flex-1 items-center justify-center gap-1 rounded-lg border border-slate-200/80 text-[11px] font-medium text-slate-500 hover:bg-slate-50 hover:text-slate-800 disabled:opacity-60"><RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} />刷新</button>
<button type="button" onClick={handleLogout} className="ui-press flex h-8 flex-1 items-center justify-center gap-1 rounded-lg border border-slate-200/80 text-[11px] font-medium text-slate-500 hover:bg-slate-50 hover:text-slate-800"><LogOut className="h-3.5 w-3.5" />切换账号</button>
</div></>
) : (<>
<button type="button" onClick={openInbox} title={`实时通知 · ${statusText}`} aria-label={`实时通知 · ${statusText}`} className={railIcon}><Bell className="h-4 w-4" />{unreadBadge}<span className={cn("absolute right-1 top-1 h-1.5 w-1.5 rounded-full", statusDot)} /></button>
<span className="app-sidebar-status -mt-1 text-[9px] font-medium leading-none text-slate-400">{sseStatus === "connected" ? "在线" : sseStatus === "reconnecting" ? "重连中" : "离线"}</span>
<button type="button" onClick={() => void refreshAll()} disabled={refreshing} title="刷新全部数据" aria-label="刷新全部数据" className={railIcon}><RefreshCw className={cn("h-4 w-4", refreshing && "animate-spin")} /></button>
<button type="button" onClick={handleLogout} title="切换账号" aria-label="切换账号" className={railIcon}><LogOut className="h-4 w-4" /></button></>)}
</div>
</aside>
{prefsModalOpen && (
<Modal onClose={() => setPrefsModalOpen(false)} label="接收与转推偏好" className="max-w-3xl rounded-2xl bg-white p-5">
  <div className="mb-3 flex items-center justify-between gap-2">
    <div>
      <h3 className="text-base font-bold text-slate-900">接收与转推偏好</h3>
      <p className="text-xs text-slate-500">控制站内提醒、外部助手 SSE 转推、飞书私聊主动推送与合并防刷屏窗口</p>
    </div>
    <CloseButton onClick={() => setPrefsModalOpen(false)} />
  </div>
  <NotificationPreferencesCard token={token} />
</Modal>)}
{inboxOpen && (
<div className="ui-slide-up fixed left-3 right-3 top-16 z-50 w-auto rounded-2xl border border-slate-200 bg-white p-3.5 shadow-2xl lg:left-[calc(var(--sidebar-w)+12px)] lg:right-auto lg:top-3 lg:w-[min(360px,calc(100vw-5.5rem))]">
<div className="flex items-start justify-between gap-2 border-b border-slate-100 pb-2.5">
<div className="min-w-0">
<p className="text-sm font-bold text-slate-900">实时消息中心</p>
<p className="mt-1 flex items-center gap-1.5 text-[11px] text-slate-500"><span className={cn("h-1.5 w-1.5 shrink-0 rounded-full", statusDot)} />{statusText}</p>
</div>
<div className="flex shrink-0 items-center gap-2">
<button type="button" onClick={() => { setInboxOpen(false); setPrefsModalOpen(true); }} className="text-xs font-medium text-slate-600 hover:text-blue-600 hover:underline">通知偏好</button>
{unread > 0 && <button type="button" onClick={() => void handleMarkAllRead()} className="flex items-center gap-1 text-xs font-medium text-blue-600 hover:underline"><Check className="h-3.5 w-3.5" />全部已读</button>}
<CloseButton onClick={() => setInboxOpen(false)} />
</div>
</div>
<div className="mt-2 max-h-80 divide-y divide-slate-100 overflow-auto">
{notifSummary.items.length === 0 ? (
<div className="py-8 text-center text-xs text-slate-400">暂无实时推送记录</div>
) : (
notifSummary.items.map((item) => (
<button key={item.id} type="button" onClick={() => void handleOpenNotificationItem(item)}
className={cn("flex w-full items-start gap-2.5 rounded-lg px-2 py-2.5 text-left text-xs text-slate-700 transition hover:bg-slate-50", !item.is_read && "bg-blue-50/50")}>
<span className={cn("mt-1.5 h-2 w-2 shrink-0 rounded-full", item.is_read ? "bg-transparent" : "bg-blue-600")} />
<div className="min-w-0 flex-1">
<div className="flex items-center justify-between gap-2">
<Badge tone={item.payload_json?.urgency === "high" ? "amber" : "blue"}>{eventTypeLabel(item.event_type)}</Badge>
<span className="text-[10px] text-slate-400">{new Date(item.created_at).toLocaleTimeString()}</span>
</div>
<p className="mt-1 break-words leading-relaxed text-slate-700">{item.payload_json?.summary || eventTypeLabel(item.event_type)}</p>
</div>
</button>)))}
</div>
</div>)}
<main ref={mainRef} className="min-w-0 flex-1 overflow-y-auto overflow-x-hidden p-3 lg:p-4 xl:p-5">
<Pane active={section === "workbench"} mounted={alive("workbench")}>
<div className="space-y-4">
  <PageHeader icon={Search} title="工作台" description="切换文件、图库与 LLM Wiki，或使用全库联邦检索快速定位资料。">
    <div className="flex flex-wrap items-center gap-2">
      {accessibleDrawers.length > 0 && (
        <Select aria-label="切换抽屉" className="ui-input-sm max-w-[180px] lg:hidden" value={selectedDrawerId || ""} onChange={(e) => { setSelectedDrawerId(e.target.value); setWorkbenchTab("drawer"); }}>
          {accessibleDrawers.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </Select>)}
      <Tabs<WorkbenchTab> label="工作台视图" value={workbenchTab} onChange={setWorkbenchTab}
        items={[{ key: "drawer", label: "抽屉与知识库" }, { key: "search", label: "全库联邦检索" }]} />
    </div>
  </PageHeader>
  <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
    <StatTile label="可访问抽屉" value={accessibleDrawers.length} hint={`个人 ${personalDrawers.length} · 协同 ${collabDrawers.length} · 公共 ${publicDrawers.length}`} />
    <StatTile label="当前抽屉" value={activeDrawer?.name || "未选择"} hint={activeDrawer ? "可在左侧抽屉树随时切换" : "等待管理员授权或申请加入"} tone="indigo" />
    <StatTile label="待处理审批" value={notifSummary.pending_approvals_count} hint="点击顶部待办统一处理" tone="amber" />
    <StatTile label="未读通知" value={notifSummary.unread_count} hint="SSE 实时事件流推送" tone="green" />
  </div>
  <Pane active={workbenchTab === "search"} mounted={alive("workbench:search")}>
    <SearchPanel token={token} accessibleDrawers={accessibleDrawers} onOpenDrawer={(id) => { setSelectedDrawerId(id); setWorkbenchTab("drawer"); setSection("workbench"); }} />
  </Pane>
  <Pane active={workbenchTab === "drawer"} mounted={alive("workbench:drawer")}>
    {activeDrawer ? (
      <DrawerWorkspace
        key={`${activeDrawer.id}:${wikiJumpTarget?.drawerId === activeDrawer.id ? wikiJumpTarget.nonce : 0}`}
        token={token}
        currentUser={user}
        drawer={activeDrawer}
        allAccessibleDrawers={accessibleDrawers}
        users={users}
        departments={departments}
        groups={groups}
        eventTick={eventTick}
        initialTab={wikiJumpTarget?.drawerId === activeDrawer.id ? "wiki" : "files"}
        initialWikiPageId={wikiJumpTarget?.drawerId === activeDrawer.id ? wikiJumpTarget.pageId : null}
        initialAssetId={assetJumpTarget?.drawerId === activeDrawer.id ? assetJumpTarget.assetId : null}
        onAssetJumpHandled={() => setAssetJumpTarget(null)}
        onJumpToWiki={(drawerId, pageId) => {
          setWikiJumpTarget({ drawerId, pageId, nonce: Date.now() });
          setSelectedDrawerId(drawerId);
          setWorkbenchTab("drawer");
          setSection("workbench");}}
        onRefreshAll={() => refreshAll()}/>
    ) : (
      <div className="ui-card p-8 text-center text-sm text-slate-500">暂无可访问的抽屉。你可以等待管理员授权，或在发现可申请抽屉后提交加入申请。</div>)}
  </Pane>
</div>
</Pane>
<Pane active={section === "chat"} mounted={alive("chat")}>
  <ChatPanel token={token} accessibleDrawers={accessibleDrawers} onGoAssistants={() => setSection("assistants")} />
</Pane>
<Pane active={section === "approvals"} mounted={alive("approvals")}>
  <ApprovalsPanel token={token} eventTick={eventTick} accessibleDrawers={accessibleDrawers} currentUser={user} onRefreshAll={() => refreshAll()} />
</Pane>
<Pane active={section === "assistants"} mounted={alive("assistants")}>
  <AgentHubPanel
    token={token}
    currentUser={user}
    users={users}
    accessibleDrawers={accessibleDrawers}
    onOpenChat={() => setSection("chat")}
    onConfigureGroup={(chat, mountId) => {
      setPendingGroupBind({ chat, mountId });
      setAdminTab("channels");
      setSection("admin");}}/>
</Pane>
{isAdmin && (
<Pane active={section === "admin"} mounted={alive("admin")}>
<div className="space-y-4">
  <PageHeader icon={Shield} title="管理后台" description="按角色与菜单权限动态展示：租户与组织、提示词模板、模型池、通道与日志、审计与血缘。">
    {adminTabs.length > 0 && <Tabs<AdminTab> label="管理后台分区" value={activeAdminTab} onChange={setAdminTab} items={adminTabs} />}
  </PageHeader>
  {adminTabs.length === 0 ? (
    <div className="ui-card p-6 text-sm text-slate-500">当前角色拥有「进入管理后台」权限，但尚未勾选任何管理子标签。请联系总监管在「角色与菜单权限」中授权。</div>
  ) : (<>
  <Pane active={activeAdminTab === "tenant_org"} mounted={alive("admin:tenant_org")}>
    <div className="space-y-5">
      <TenantOrgPanel token={token} currentUser={user} users={users} departments={departments} groups={groups} onRefreshAll={() => refreshAll()} canManageOrg={can("admin.org.manage")} />
      {can("admin.rbac.manage") && <RbacPermissionsCard token={token} users={users} groups={groups} onRefreshAll={() => refreshAll()} />}
    </div>
  </Pane>
  <Pane active={activeAdminTab === "prompts"} mounted={alive("admin:prompts")}>
    <PromptTemplatesCard token={token} />
  </Pane>
  <Pane active={activeAdminTab === "models"} mounted={alive("admin:models")}>
    <ModelsAdminPanel token={token} />
  </Pane>
  <Pane active={activeAdminTab === "channels"} mounted={alive("admin:channels")}>
    {can("admin.channels.manage") ? (
      <div className="space-y-3">
        <PageHeader icon={Plug} title="管家挂载与通道中心" description="全局通道开关、飞书群↔抽屉白名单矩阵、唯一主播报者、运行与投递日志、外部挂载导出。" />
        <StewardCenter
          token={token}
          currentUserId={user.id}
          onOpenAuthorization={() => setSection("assistants")}
          pendingGroupBind={pendingGroupBind}
          onPendingGroupBindHandled={() => setPendingGroupBind(null)}/>
      </div>
    ) : (
      <div className="ui-card p-5 text-sm text-slate-600">需要「通道与群白名单配置」权限才能管理全局通道。</div>)}
  </Pane>
  <Pane active={activeAdminTab === "audit"} mounted={alive("admin:audit")}>
    <OrgAuditPanel token={token} currentUser={user} users={users} departments={departments} onRefreshAll={() => refreshAll()} />
  </Pane></>)}
</div>
</Pane>)}
</main>
{showCreateCollab && (
<Modal label="从个人主空间划拨配额创建协同抽屉" className="max-w-lg r4 bw p-6" onClose={() => { if (!creatingCollab) setShowCreateCollab(false); }}>
<form onSubmit={handleCreateCollab} className="space-y-4">
<div className="f ic jb">
<h3 className="text-lg f7 c9">从个人主空间划拨配额创建协同抽屉</h3>
<CloseButton onClick={() => setShowCreateCollab(false)} disabled={creatingCollab} />
</div>
<Input value={collabName} onChange={(e) => setCollabName(e.target.value)} placeholder="协同抽屉名称（如：华东项目 3 人组）" disabled={creatingCollab} autoFocus required />
<Input value={collabDesc} onChange={(e) => setCollabDesc(e.target.value)} placeholder="用途说明" disabled={creatingCollab} />
<div className="gd grid-cols-2 g3">
<Field label="划拨配额 (MB，1024 = 1GB)">
<Input type="number" min={10} value={carveMb} onChange={(e) => setCarveMb(e.target.value)} disabled={creatingCollab} required />
</Field>
<Field label="初始成员权限">
<Select value={inviteeRole} onChange={(e) => setInviteeRole(e.target.value)} disabled={creatingCollab}>
<option value="editor">协作者 (可读可传)</option>
<option value="viewer_download">只读可下载</option>
<option value="viewer_preview">仅在线预览 (禁下载)</option>
</Select>
</Field>
</div>
<div className="gd grid-cols-2 g3">
<Field label="外部可见性">
<Select value={collabVisibility} onChange={(e) => setCollabVisibility(e.target.value as typeof collabVisibility)} disabled={creatingCollab}>
<option value="hidden">隐藏（仅成员可见）</option>
<option value="discoverable">可发现（允许他人申请）</option>
</Select>
</Field>
<Field label="加入策略">
<Select value={collabJoinPolicy} onChange={(e) => setCollabJoinPolicy(e.target.value as typeof collabJoinPolicy)} disabled={creatingCollab}>
<option value="invite_only">仅受邀加入</option>
<option value="approval_required">需我或 AI 审批加入</option>
</Select>
</Field>
</div>
<div>
<span className="ui-label">邀请协同成员（可随时增删/踢除）</span>
<UserCheckList users={users} selfId={user.id} selected={selectedInvitees} onChange={setSelectedInvitees} />
</div>
<Button type="submit" size="lg" loading={creatingCollab} className="wf f6">{creatingCollab ? "正在划拨并创建…" : "确认划拨并创建"}</Button>
</form>
</Modal>)}
{applyTarget && (
<Modal label={`申请访问 ${applyTarget.name}`} className="max-w-md r4 bw p-6" onClose={() => { if (!applying) setApplyTarget(null); }}>
<form onSubmit={handleApplySubmit} className="space-y-4">
<div className="f ic jb">
<h3 className="f7 c9">申请访问【{applyTarget.name}】</h3>
<CloseButton onClick={() => setApplyTarget(null)} disabled={applying} />
</div>
<Select value={applyRole} onChange={(e) => setApplyRole(e.target.value)} disabled={applying}>
<option value="viewer_preview">申请：仅在线预览</option>
<option value="viewer_download">申请：只读可下载</option>
<option value="editor">申请：协作者（可上传）</option>
</Select>
<Textarea value={applyReason} onChange={(e) => setApplyReason(e.target.value)} rows={3} disabled={applying} required placeholder="请填写申请理由（将会推送给管理员或抽屉主的 AI Agent 审批）" />
<Button type="submit" size="lg" loading={applying} className="wf f6">{applying ? "提交中…" : "提交访问申请"}</Button>
</form>
</Modal>)}
{showCreatePublic && user.global_role === "super_admin" && (
<Modal label="新建公司 / 部门项目大抽屉" className="max-h-[90vh] max-w-2xl oa r4 bw p-6" onClose={() => { if (!creatingPublic) setShowCreatePublic(false); }}>
<form onSubmit={handleCreatePublicDrawer} className="space-y-4">
<div className="f ic jb">
<div>
<h3 className="text-lg f7 c9">新建公司 / 部门项目大抽屉</h3>
<p className="tx c5">总监管可按项目、部门或制度体系无限创建公共抽屉，支持分级审核与指派分监管。</p>
</div>
<CloseButton onClick={() => setShowCreatePublic(false)} disabled={creatingPublic} />
</div>
<div className="gd gc g3 sm:grid-cols-2">
<Field label="项目/大抽屉名称">
<Input value={pubName} onChange={(e) => setPubName(e.target.value)} placeholder="如：2026华南交付项目库 / 研发技术规范库" disabled={creatingPublic} autoFocus required />
</Field>
<Field label="空间层级">
<Select value={pubType} onChange={(e) => setPubType(e.target.value as typeof pubType)} disabled={creatingPublic}>
<option value="company_public">公司级公共项目大抽屉</option>
<option value="department">部门级公共抽屉</option>
</Select>
</Field>
</div>
<Field label="用途说明">
<Input value={pubDesc} onChange={(e) => setPubDesc(e.target.value)} placeholder="说明此项目库存放的资料范围与协同规则" disabled={creatingPublic} />
</Field>
<div className="gd gc g3 sm:grid-cols-3">
<Field label="可见与准入方式">
<Select value={pubAccessPreset} onChange={(e) => setPubAccessPreset(e.target.value as typeof pubAccessPreset)} disabled={creatingPublic}>
<option value="open">全员免申请直看</option>
<option value="approval">全员可发现 · 需审批进入</option>
<option value="invite">隐藏 · 仅指定人员进入</option>
</Select>
</Field>
<Field label="监管审批层级">
<Select value={pubGovMode} onChange={(e) => setPubGovMode(e.target.value as typeof pubGovMode)} disabled={creatingPublic}>
<option value="two_tier">二级监管（分监管初审→超管终审）</option>
<option value="single_tier">单级监管（抽屉主/监管一步批）</option>
<option value="none">无额外监管</option>
</Select>
</Field>
<Field label="内容发布策略">
<Select value={pubPublishPolicy} onChange={(e) => setPubPublishPolicy(e.target.value as typeof pubPublishPolicy)} disabled={creatingPublic}>
<option value="pre_audit">先审后发（入库需审核）</option>
<option value="post_audit">先发后审（默认发布）</option>
<option value="auto_publish">自动直接发布</option>
</Select>
</Field>
</div>
<div className="gd gc g3 sm:grid-cols-2">
<Field label="AI 数据隐私开关">
<Select value={pubAiPrivacy} onChange={(e) => setPubAiPrivacy(e.target.value as typeof pubAiPrivacy)} disabled={creatingPublic}>
<option value="cloud_allowed">允许已配置模型分析识图</option>
<option value="local_only">仅允许标记为内网合规的模型</option>
<option value="disabled">禁用外部 AI（仅关键词检索）</option>
</Select>
</Field>
<Field label="附加初始子分类（逗号分隔）">
<Input value={pubCollectionsText} onChange={(e) => setPubCollectionsText(e.target.value)} placeholder="如：项目方案, 合同报价" disabled={creatingPublic} />
</Field>
</div>
<label className="f cp ic g2 r2 b b2 s50 p3 y2 tx c7">
<input type="checkbox" checked={pubAutoWiki} onChange={(e) => setPubAutoWiki(e.target.checked)} />
上传时自动增量编译 LLM Wiki（默认关闭以节省 Token，可随时切换）
</label>
<div className="gd gc g3 sm:grid-cols-2">
<div>
<span className="ui-label">指派分监管（可审核成员加入与投稿）</span>
<UserCheckList users={users} selfId={user.id} selected={pubSubAdmins} onChange={setPubSubAdmins} tone="indigo" />
</div>
<div>
<div className="f ic jb">
<span className="ui-label">初始授权成员</span>
<select value={pubMemberRole} onChange={(e) => setPubMemberRole(e.target.value)} className="rd b b2 p1 y1 t1">
<option value="editor">协作者</option>
<option value="viewer_download">可读可下</option>
<option value="viewer_preview">仅在线预览</option>
</select>
</div>
<UserCheckList users={users} selfId={user.id} selected={pubMembers} onChange={setPubMembers} />
</div>
</div>
<Button type="submit" size="lg" loading={creatingPublic} className="wf f6">{creatingPublic ? "创建项目库中…" : "确认创建公司/部门项目大抽屉"}</Button>
</form>
</Modal>)}
</div>);}
