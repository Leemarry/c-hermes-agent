"use client";
import React, { useEffect, useRef, useState } from "react";
import {
  Activity, ArrowLeft, Bell, BellRing, Building2, Check, ClipboardCheck, ExternalLink, Eye, EyeOff, FolderLock,
  FolderOpen, GitBranch, HardDrive, House, Library, Lightbulb, ListTodo, Lock, LogOut, MessageSquare, MessagesSquare,
  Plug, Plus, RefreshCw, Search, Settings, Shield, User as UserIcon, UserRound, Users,
} from "lucide-react";
import { AgentHubPanel } from "@/components/AgentHubPanel";
import { PermissionRequestModal } from "@/components/AgentHubModals";
import { AdminBizModulesPanel } from "@/components/AdminBizModulesPanel";
import { AdminOverview } from "@/components/AdminOverview";
import { AdminStorage } from "@/components/AdminResources";
import { AgentsConsole } from "@/components/AgentsConsole";
import { ApprovalsPanel, OrgAuditPanel } from "@/components/ApprovalsAndAuditPanel";
import { ChatPanel } from "@/components/ChatPanel";
import { CollabSpaceHub, type CollabHubTab } from "@/components/collab-tasks/CollabSpaceHub";
import { DrawerOverview } from "@/components/DrawerOverview";
import { DrawerWorkspace } from "@/components/DrawerWorkspace";
import { EcosystemPanel, GitSyncPanel, LocalDocumentsPanel } from "@/components/FigmaCenters";
import { InsightRulesPanel } from "@/components/InsightRulesPanel";
import { ModelsAdminPanel } from "@/components/ModelsAdminPanel";
import { PromptTemplatesCard } from "@/components/PromptTemplatesCard";
import { RbacPermissionsCard } from "@/components/RbacPermissionsCard";
import { canViewAdminPanel, resolveAdminTab, visibleAdminTabGroups, visibleAdminTabs, type AdminTabKey as AdminTab } from "@/components/rbacLogic";
import { SearchPanel } from "@/components/SearchPanel";
import { SkillLibraryPanel } from "@/components/SkillLibraryPanel";
import { AdminShell } from "@/components/shell/AdminShell";
import { FeedPanel } from "@/components/shell/FeedPanel";
import { IconRail, type RailItem, type RailMenuEntry } from "@/components/shell/IconRail";
import { IdeasPanel } from "@/components/shell/IdeasPanel";
import { SecondaryNav } from "@/components/shell/SecondaryNav";
import { SettingsModal, type SettingsSection } from "@/components/shell/SettingsModal";
import { SplitChatPane } from "@/components/shell/SplitChatPane";
import { SplitWorkspaceShell } from "@/components/shell/SplitWorkspaceShell";
import { WorkspaceShell } from "@/components/shell/WorkspaceShell";
import { StewardCenter } from "@/components/StewardCenter";
import { TenantOrgPanel } from "@/components/TenantOrgPanel";
import {
  AiMark, Badge, Button, CloseButton, Field, InfoTip, Input, Modal, PageHeader, Select, Skeleton, Spinner, Tabs, Textarea, cn, useToast, type IconType,
} from "@/components/ui";
import { api, formatBytes } from "@/lib/api";
import { parseDrawerLink } from "@/components/drawerLink";
import { eventTypeLabel, roleLabel } from "@/lib/displayLabels";
import type { Department, Drawer, FeishuChat, NotificationInboxItem, NotificationSummary, SystemCapabilities, User, UserGroup } from "@/lib/types";
type NavSection = "workbench" | "collab" | "chat" | "approvals" | "assistants" | "skills" | "documents" | "git" | "ecosystem" | "biz" | "admin" | "ideas" | "feed";
type NavItem = { key: NavSection; label: string; icon: IconType; sub?: boolean };
type NavGroup = { label: string; items: NavItem[]; modules?: NonNullable<SystemCapabilities["biz_modules"]> };
type WorkbenchTab = "overview" | "drawer" | "search";
const AUTH_FAILURE_RE = /凭证|令牌|401|账号已被禁用/;
const NAV_BTN = "flex h-9 w-full items-center gap-2.5 rounded-xl px-2.5 text-left text-[13px] transition-colors";
const NAV_ON = "bg-black/[0.055] font-semibold text-[#1d1d1f]";
const NAV_OFF = "text-[#6e6e73] hover:bg-black/[0.04] hover:text-[#1d1d1f]";
function buildBizEmbedUrl(entryUrl: string, token: string): string | null {
  try {
    const base = typeof window !== "undefined" ? window.location.origin : "http://localhost";
    const parsed = new URL(entryUrl, base);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
    parsed.searchParams.set("embed", "1");
    if (typeof window !== "undefined" && token && parsed.origin !== window.location.origin) parsed.hash = `token=${encodeURIComponent(token)}`;
    return parsed.toString();
  } catch {
    return null;
  }
}
function BootScreen({ label }: { label: string }) {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-4 bg-[#fafafa]">
      <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-[#1d1d1f] text-white shadow-sm"><HardDrive className="h-6 w-6" /></div>
      <div className="flex items-center gap-2 text-sm text-[#6e6e73]"><Spinner /> {label}</div>
      <Skeleton className="h-1.5 w-44" />
    </div>
  );
}
function Pane({ active, mounted, children }: { active: boolean; mounted: boolean; children: React.ReactNode }) {
  return mounted ? <div aria-hidden={!active} className={active ? "ui-pane ui-pane-active" : "hidden"}>{children}</div> : null;
}
function NavBtn({ active, onClick, icon: Icon, children }: { active: boolean; onClick: () => void; icon: IconType; children: React.ReactNode }) {
  return <button type="button" onClick={onClick} aria-current={active ? "page" : undefined} className={cn(NAV_BTN, active ? NAV_ON : NAV_OFF)}><Icon className="h-4 w-4 shrink-0" /><span className="flex-1 truncate">{children}</span></button>;
}
function Picker<T extends string>({ label, value, options, onChange, disabled }: {
  label: string; value: T; options: ReadonlyArray<readonly [T, string]>; onChange: (value: T) => void; disabled?: boolean;
}) {
  return (
    <Field label={label}><Select value={value} onChange={(e) => onChange(e.target.value as T)} disabled={disabled}>{options.map(([v, text]) => <option key={v} value={v}>{text}</option>)}</Select></Field>
  );
}
function UserCheckList({ users, selfId, selected, onChange, tone = "blue" }: {
  users: User[]; selfId: string; selected: string[]; onChange: (ids: string[]) => void; tone?: "blue" | "indigo";
}) {
  return (
    <div className="mt-1 max-h-28 space-y-0.5 overflow-auto rounded-lg border border-slate-200 p-2">
      {users.filter((u) => u.id !== selfId).map((u) => {
        const checked = selected.includes(u.id);
        return (
          <label key={u.id} className={cn("flex cursor-pointer items-center gap-2 rounded px-2 py-1 text-xs transition-colors", checked ? (tone === "indigo" ? "bg-[#0071e3]/10 text-[#0062c4]" : "bg-blue-50 text-blue-800") : "hover:bg-slate-50")}>
            <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked ? [...selected, u.id] : selected.filter((id) => id !== u.id))} /><span>{u.display_name} (@{u.username})</span>
          </label>
        );
      })}
    </div>
  );
}
export default function HomePage() {
  const toast = useToast();
  const mainRef = useRef<HTMLDivElement | null>(null);
  const [token, setToken] = useState<string | null>(null); const [user, setUser] = useState<User | null>(null);
  const [booting, setBooting] = useState(true); const [bootError, setBootError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState(""); const [showPassword, setShowPassword] = useState(false);
  const [loginError, setLoginError] = useState<string | null>(null); const [loggingIn, setLoggingIn] = useState<string | null>(null);
  const [section, setSection] = useState<NavSection>("workbench"); const [activeBizModuleId, setActiveBizModuleId] = useState<string | null>(null);
  const [bizReloadNonce, setBizReloadNonce] = useState(0);
  const [workbenchTab, setWorkbenchTab] = useState<WorkbenchTab>("overview"); const [approvalsTab, setApprovalsTab] = useState<"todo" | "relay">("todo");
  const [adminTab, setAdminTab] = useState<AdminTab>("overview"); const [systemCaps, setSystemCaps] = useState<SystemCapabilities | null>(null);
  const [pendingGroupBind, setPendingGroupBind] = useState<{ chat: FeishuChat; mountId: string } | null>(null);
  const [assistantsFocusTab, setAssistantsFocusTab] = useState<{ tab: "overview" | "permissions"; nonce: number } | null>(null);
  const [grantsFocusNonce, setGrantsFocusNonce] = useState(0); const [visited, setVisited] = useState<string[]>(["workbench"]);
  const viewKey = section === "admin" ? `admin:${user ? resolveAdminTab(user, adminTab) : adminTab}` : section === "workbench" ? `workbench:${workbenchTab}` : section;
  const alive = (key: string) => key === section || key === viewKey || visited.includes(key);
  useEffect(() => { setVisited((prev) => (prev.includes(viewKey) ? prev : [...prev, viewKey])); }, [viewKey]);
  useEffect(() => { mainRef.current?.scrollTo({ top: 0, behavior: "auto" }); }, [section]);
  const [accessibleDrawers, setAccessibleDrawers] = useState<Drawer[]>([]); const [discoverableDrawers, setDiscoverableDrawers] = useState<Drawer[]>([]);
  const [selectedDrawerId, setSelectedDrawerId] = useState<string | null>(null);
  const [selectedCollabId, setSelectedCollabId] = useState<string>("");
  const [collabTab, setCollabTab] = useState<CollabHubTab>("tasks");
  const [wikiJumpTarget, setWikiJumpTarget] = useState<{ drawerId: string; pageId: string; nonce: number } | null>(null);
  const [assetJumpTarget, setAssetJumpTarget] = useState<{ drawerId: string; assetId: string } | null>(null);
  const [documentJumpCount, setDocumentJumpCount] = useState(0); const [users, setUsers] = useState<User[]>([]);
  const [departments, setDepartments] = useState<Department[]>([]); const [groups, setGroups] = useState<UserGroup[]>([]);
  // 划拨配额创建协同抽屉
  const [showCreateCollab, setShowCreateCollab] = useState(false); const [collabName, setCollabName] = useState("");
  const [collabDesc, setCollabDesc] = useState(""); const [carveMb, setCarveMb] = useState("1024");
  const [collabJoinPolicy, setCollabJoinPolicy] = useState<"invite_only" | "approval_required">("invite_only");
  const [collabVisibility, setCollabVisibility] = useState<"hidden" | "discoverable">("hidden");
  const [selectedInvitees, setSelectedInvitees] = useState<string[]>([]); const [inviteeRole, setInviteeRole] = useState("editor");
  const [creatingCollab, setCreatingCollab] = useState(false);
  // 申请加入可发现抽屉
  const [applyTarget, setApplyTarget] = useState<Drawer | null>(null); const [applyReason, setApplyReason] = useState("");
  const [applyRole, setApplyRole] = useState("viewer_download"); const [applying, setApplying] = useState(false);
  // 超管新建公司/部门公共项目大抽屉
  const [showCreatePublic, setShowCreatePublic] = useState(false); const [pubName, setPubName] = useState("");
  const [pubDesc, setPubDesc] = useState(""); const [pubType, setPubType] = useState<"company_public" | "department">("company_public");
  const [pubAccessPreset, setPubAccessPreset] = useState<"open" | "approval" | "invite">("approval");
  const [pubGovMode, setPubGovMode] = useState<"none" | "single_tier" | "two_tier">("two_tier");
  const [pubPublishPolicy, setPubPublishPolicy] = useState<"auto_publish" | "post_audit" | "pre_audit">("pre_audit");
  const [pubAiPrivacy, setPubAiPrivacy] = useState<"cloud_allowed" | "local_only" | "disabled">("cloud_allowed");
  const [pubAutoWiki, setPubAutoWiki] = useState(false); const [pubCollectionsText, setPubCollectionsText] = useState("项目方案, 合同与报价, 交付验收");
  const [pubSubAdmins, setPubSubAdmins] = useState<string[]>([]); const [pubMembers, setPubMembers] = useState<string[]>([]);
  const [pubMemberRole, setPubMemberRole] = useState("editor"); const [creatingPublic, setCreatingPublic] = useState(false);
  // 企业级实时 SSE 推送与站内消息中心
  const [sseStatus, setSseStatus] = useState<"idle" | "connected" | "reconnecting">("idle"); const [eventTick, setEventTick] = useState(0);
  const [inboxOpen, setInboxOpen] = useState(false);
  const [permReqOpen, setPermReqOpen] = useState(false);
  const [mobileL2Open, setMobileL2Open] = useState(false); const [settingsOpen, setSettingsOpen] = useState(false);
  const [isNarrowSurface, setIsNarrowSurface] = useState(false);
  const [settingsSection, setSettingsSection] = useState<SettingsSection>("account");
  const [searchFocusNonce, setSearchFocusNonce] = useState(0);
  const [askOpen, setAskOpen] = useState(false);
  useEffect(() => { if (section !== "workbench" || workbenchTab !== "overview") setAskOpen(false); }, [section, workbenchTab]);
  const [notifSummary, setNotifSummary] = useState<NotificationSummary>({ unread_count: 0, pending_approvals_count: 0, items: [] });
  const refreshRef = useRef<(activeToken?: string) => Promise<void>>(async () => {});
  useEffect(() => {
    const mq = window.matchMedia("(min-width: 1024px)");
    const syncRail = () => { if (mq.matches) setMobileL2Open(false); };
    mq.addEventListener("change", syncRail);
    return () => mq.removeEventListener("change", syncRail);
  }, []);
  useEffect(() => {
    // 三端分工：手机端只做轻量操作，管理后台等 Web 重配置入口只在平板/桌面宽度出现。
    const narrowQuery = window.matchMedia("(max-width: 1023.98px)");
    const syncSurface = () => setIsNarrowSurface(narrowQuery.matches);
    syncSurface();
    narrowQuery.addEventListener("change", syncSurface);
    return () => narrowQuery.removeEventListener("change", syncSurface);
  }, []);
  useEffect(() => { const saved = window.localStorage.getItem("dh_jwt"); if (saved) setToken(saved); else setBooting(false); }, []);
  const loadNotifSummary = async (activeToken?: string) => {
    const t = activeToken || token;
    if (!t) return;
    try { setNotifSummary(await api.getNotificationSummary(t, 30)); } catch { /* ignore transient notification fetch errors */ }
  };
  const refreshAll = async (activeToken?: string) => {
    const t = activeToken || token;
    if (!t) return;
    setRefreshing(true);
    try {
      const [me, drawerData, userList, deptList, groupList, summary, capabilities] = await Promise.all([
        api.me(t), api.listDrawers(t), api.listUsers(t), api.listDepartments(t), api.listGroups(t),
        api.getNotificationSummary(t, 30).catch(() => null), api.systemCapabilities(t).catch(() => null),
      ]);
      setUser(me); setBootError(null);
      setAccessibleDrawers(drawerData.accessible); setDiscoverableDrawers(drawerData.discoverable);
      setUsers(userList); setDepartments(deptList); setGroups(groupList);
      if (capabilities) setSystemCaps(capabilities);
      if (summary) setNotifSummary(summary);
      const url = new URL(window.location.href);
      if (url.searchParams.has("asset_id") || url.searchParams.has("wiki_page_id")) {
        const target = parseDrawerLink(url.search, drawerData.accessible);
        for (const key of ["drawer_id", "tab", "asset_id", "wiki_page_id"]) url.searchParams.delete(key);
        window.history.replaceState(window.history.state, "", url);
        if (target) {
          setSection("workbench"); setWorkbenchTab("drawer"); setSelectedDrawerId(target.drawerId);
          if (target.pageId) setWikiJumpTarget({ drawerId: target.drawerId, pageId: target.pageId, nonce: Date.now() });
          if (target.assetId) setAssetJumpTarget({ drawerId: target.drawerId, assetId: target.assetId });
          return;
        }
        toast.error("链接无效或没有访问该抽屉的权限");
      }
      setSelectedDrawerId((id) => (drawerData.accessible.some((d) => d.id === id) ? id : (drawerData.accessible[0]?.id ?? null)));
    } catch (err) {
      const msg = (err as Error).message || "网络异常，请稍后重试";
      if (AUTH_FAILURE_RE.test(msg)) { window.localStorage.removeItem("dh_jwt"); setToken(null); setUser(null); toast.error("登录已失效，请重新登录"); }
      else if (!user) { setBootError(`恢复工作台失败：${msg}`); toast.error(msg); }
      else toast.error(`刷新数据失败：${msg}`);
    } finally { setRefreshing(false); setBooting(false); }
  };
  refreshRef.current = refreshAll;
  useEffect(() => { if (token) void refreshAll(token); }, [token]);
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
      reconnectTimer = setTimeout(() => { reconnectTimer = null; void connect(); }, delay);
    };
    const connect = async () => {
      if (closed) return;
      controller = new AbortController();
      try {
        await api.streamEvents(token, controller.signal, (eventName, data) => {
          if (eventName === "connected") { backoffMs = 2000; setSseStatus("connected"); return; }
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
          } catch { /* ignore malformed event */ }
        });
        if (!closed) scheduleReconnect();
      } catch (err) {
        if (closed) return;
        if ((err as { status?: number }).status === 401) { window.localStorage.removeItem("dh_jwt"); setToken(null); setUser(null); toast.error("登录已失效，请重新登录"); return; }
        scheduleReconnect();
      }
    };
    void connect();
    const onVisible = () => { if (document.visibilityState === "visible") void loadNotifSummary(token); };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      closed = true;
      document.removeEventListener("visibilitychange", onVisible);
      if (reconnectTimer) clearTimeout(reconnectTimer);
      if (controller) controller.abort();
    };
  }, [token]);
  const doLogin = async (key: string, u: string, p: string) => {
    if (loggingIn) return;
    setUsername(u); setPassword(p); setLoginError(null); setBootError(null); setLoggingIn(key);
    try {
      const res = await api.login(u.trim(), p);
      window.localStorage.setItem("dh_jwt", res.access_token);
      setBooting(false); setToken(res.access_token); setUser(res.user); setPassword(""); setShowPassword(false);
    } catch (err) { setLoginError((err as Error).message || "登录失败，请稍后重试"); }
    finally { setLoggingIn(null); }
  };
  const handleLogout = () => {
    window.localStorage.removeItem("dh_jwt");
    setToken(null); setUser(null);
    setUsername("");
    setPassword("");
    setShowPassword(false);
    setLoginError(null); setBootError(null); setSection("workbench"); setWorkbenchTab("overview"); setAdminTab("overview");
    setInboxOpen(false); setSettingsOpen(false); setMobileL2Open(false); setAskOpen(false);
  };
  const handleCreateCollab = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token || creatingCollab) return;
    if (!collabName.trim()) return toast.error("请填写协同抽屉名称");
    setCreatingCollab(true);
    try {
      const created = await api.createDrawer(token, {
        name: collabName.trim(), description: collabDesc, drawer_type: "collab", carve_quota_mb: Number(carveMb),
        visibility_mode: collabVisibility, join_policy: collabJoinPolicy, initial_member_ids: selectedInvitees, initial_member_role: inviteeRole,
      });
      setShowCreateCollab(false); setCollabName(""); setCollabDesc(""); setSelectedInvitees([]);
      toast.success(`已从您的个人空间划拨 ${carveMb} MB 创建协同抽屉【${created.name}】`);
      await refreshAll(); setSelectedDrawerId(created.id); setSection("workbench"); setWorkbenchTab("drawer");
    } catch (err) { toast.error((err as Error).message || "创建协同抽屉失败"); }
    finally { setCreatingCollab(false); }
  };
  const handleApplySubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token || !applyTarget || applying) return;
    setApplying(true);
    try {
      await api.requestDrawerAccess(token, applyTarget.id, { requested_role: applyRole, reason: applyReason });
      toast.success(`已向【${applyTarget.name}】提交访问申请，等待管理员或已授权 AI 代理审批`);
      setApplyTarget(null); setApplyReason("");
    } catch (err) { toast.error((err as Error).message || "提交申请失败"); }
    finally { setApplying(false); }
  };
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
        initial_collections: initialCols, sub_admin_ids: pubSubAdmins, initial_member_ids: pubMembers, initial_member_role: pubMemberRole,
      });
      setShowCreatePublic(false); setPubName(""); setPubDesc(""); setPubSubAdmins([]); setPubMembers([]);
      toast.success(`已创建公司/部门项目大抽屉【${created.name}】`);
      await refreshAll(); setSelectedDrawerId(created.id); setSection("workbench"); setWorkbenchTab("drawer");
    } catch (err) { toast.error((err as Error).message || "创建公共大抽屉失败"); }
    finally { setCreatingPublic(false); }
  };
  const handleOpenNotificationItem = async (item: NotificationInboxItem) => {
    if (!token) return;
    if (!item.is_read) {
      setNotifSummary((prev) => ({ ...prev, unread_count: Math.max(0, prev.unread_count - 1), items: prev.items.map((x) => (x.event_id === item.event_id ? { ...x, is_read: true } : x)) }));
      void api.markNotificationsRead(token, { event_ids: [item.event_id] }).catch((err) => {
        setNotifSummary((prev) => ({ ...prev, unread_count: prev.unread_count + 1, items: prev.items.map((x) => (x.event_id === item.event_id ? { ...x, is_read: false } : x)) }));
        toast.error((err as Error).message || "标记消息已读失败");
      });
    }
    setInboxOpen(false);
    const et = item.event_type || "";
    const targetDrawerId = item.payload_json?.drawer_id;
    if (et === "access.request_created" || et === "governance.candidate_pending") setSection("approvals");
    else if (targetDrawerId && accessibleDrawers.some((d) => d.id === targetDrawerId)) { setSelectedDrawerId(targetDrawerId); setWorkbenchTab("drawer"); setSection("workbench"); }
    else setSection("assistants");
  };
  const handleMarkAllRead = async () => {
    if (!token) return;
    const before = notifSummary;
    setNotifSummary((prev) => ({ ...prev, unread_count: 0, items: prev.items.map((x) => ({ ...x, is_read: true })) }));
    try {
      await api.markNotificationsRead(token, { mark_all: true });
    } catch (err) {
      setNotifSummary(before);
      toast.error((err as Error).message || "标记全部已读失败");
    }
  };
  if (booting) return <BootScreen label="正在准备工作台…" />;
  if (token && !user && !bootError) return <BootScreen label="正在恢复工作台…" />;
  if (!token || !user) {
    return (
      <div className="ui-auth-bg flex min-h-screen items-center justify-center p-4">
        <div className="auth-shell ui-slide-up">
          <section className="auth-intro">
            <strong><HardDrive size={20} /> 知识抽屉</strong>
            <h2>团队资料，随手可取。</h2>
            <p>整理工作文件，和同事共享最新版本。</p>
            <svg aria-hidden="true" viewBox="0 0 400 258" fill="none">
              <defs><linearGradient id="case" x2=".85" y2="1"><stop stopColor="#6295ff" /><stop offset="1" stopColor="#2550cb" /></linearGradient>
                <linearGradient id="paper" x2="0" y2="1"><stop stopColor="white" /><stop offset="1" stopColor="#dae6ff" /></linearGradient></defs>
              <ellipse cx="202" cy="231" rx="143" ry="14" fill="#1b51b0" opacity=".12" />
              <path d="M68 100V56Q68 42 82 42H158L178 62H317Q331 62 331 76V206H68Z" fill="#345aca" />
              <g transform="rotate(-10 165 165)"><rect x="99" y="26" width="145" height="158" rx="10" fill="url(#paper)" stroke="#b5caf9" /><path d="M119 53H175M119 71H218M119 85H218M119 99H192" stroke="#99b6f1" strokeWidth="7" strokeLinecap="round" /></g>
              <g transform="rotate(10 260 114)"><rect x="202" y="44" width="112" height="103" rx="10" fill="white" stroke="#bbcdf0" /><rect x="214" y="56" width="88" height="69" rx="6" fill="#b6e6ee" /><circle cx="278" cy="74" r="10" fill="#fff4bd" /><path d="M214 113L244 81L266 103L282 91L302 111V125H214Z" fill="#49b1ab" /></g>
              <path d="M60 128Q57 114 73 114H327Q343 114 340 128L326 211Q324 227 308 227H92Q76 227 74 211Z" fill="url(#case)" stroke="#98baff" strokeWidth="2" />
              <rect x="157" y="146" width="86" height="24" rx="9" fill="#214db6" /><path d="M169 153H231" stroke="#eff6ff" strokeWidth="7" strokeLinecap="round" />
            </svg>
          </section>
          <form onSubmit={(e) => { e.preventDefault(); void doLogin("form", username, password); }} className="ui-login-card space-y-5 rounded-2xl p-8">
            <div><h1 className="text-2xl font-bold text-slate-900">登录工作台</h1><p className="mt-2 text-sm text-slate-500">使用企业账号进入你的知识抽屉</p></div>
            {bootError && <div className="ui-fade-in rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-800">{bootError}</div>}
            {loginError && <div key={loginError} role="alert" className="ui-shake rounded-lg border border-red-200 bg-red-50 p-3 text-xs text-red-700">{loginError}</div>}
            <div className="space-y-3">
              <div>
                <label className="ui-label" htmlFor="login-username">用户名</label><div className="relative mt-1">
                  <UserIcon className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" />
                  <Input id="login-username" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} placeholder="请输入用户名" disabled={loggingIn !== null} className="rounded-xl py-2.5 pl-10" autoFocus required />
                </div>
              </div>
              <div>
                <label className="ui-label" htmlFor="login-password">密码</label><div className="relative mt-1">
                  <Lock className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" />
                  <Input id="login-password" type={showPassword ? "text" : "password"} autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="请输入登录密码" disabled={loggingIn !== null} className="rounded-xl py-2.5 pl-10 pr-11" required />
                  <button type="button" onClick={() => setShowPassword((v) => !v)} aria-label={showPassword ? "隐藏密码" : "显示密码"} title={showPassword ? "隐藏密码" : "显示密码"} className="ui-press absolute right-2.5 top-1/2 -translate-y-1/2 rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-600">
                    {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                  </button>
                </div>
              </div>
            </div>
            <Button type="submit" size="lg" loading={loggingIn === "form"} className="w-full rounded-xl py-3 font-semibold">{loggingIn === "form" ? "登录中…" : "登录工作台"}</Button>
            <p className="text-xs text-slate-500">账号由企业管理员发放，如需开通或重置密码请联系管理员。</p>
          </form>
        </div>
      </div>
    );
  }
  const activeDrawer = accessibleDrawers.find((d) => d.id === selectedDrawerId) || null;
  const perms = new Set(user.permissions || []);
  const can = (k: string) => user.global_role === "super_admin" || perms.has(k);
  const isAdmin = canViewAdminPanel(user) || user.global_role === "super_admin";
  const skillLibraryEnabled = Boolean(systemCaps?.assistant_features?.skill_install);
  const bizModules = systemCaps?.biz_modules ?? [];
  const activeBizModule = bizModules.find((mod) => mod.id === activeBizModuleId) ?? (section === "biz" ? (bizModules[0] ?? null) : null);
  const activeBizEmbedUrl = activeBizModule?.web_entry_url ? buildBizEmbedUrl(activeBizModule.web_entry_url, token) : null;
  const navGroups: NavGroup[] = [
    {
      label: "日常办公",
      items: [
        { key: "workbench", label: "首页", icon: House },
        { key: "chat", label: "对话", icon: MessageSquare },
        { key: "approvals", label: "待办", icon: ClipboardCheck },
        { key: "ideas", label: "灵感", icon: Lightbulb },
        { key: "feed", label: "动态", icon: Activity },
      ],
    },
    {
      label: "AI 助手",
      items: [
        { key: "assistants", label: "我的助手", icon: AiMark },
        ...(skillLibraryEnabled ? [{ key: "skills" as NavSection, label: "技能与配方库", icon: Library, sub: true }] : []),
        { key: "git", label: "本地同步", icon: GitBranch, sub: true },
        { key: "ecosystem", label: "生态连接", icon: Plug, sub: true },
      ],
    },
    ...(bizModules.length > 0 ? [{ label: "业务模块", items: [], modules: bizModules }] : []),
    ...(isAdmin ? [{ label: "系统管理", items: [{ key: "admin" as NavSection, label: "管理后台", icon: Shield }] }] : []),
  ];
  const adminTabs = visibleAdminTabs(user);
  const adminTabGroups = visibleAdminTabGroups(user);
  const activeAdminTab = resolveAdminTab(user, adminTab);
  const hasAdminTab = (key: AdminTab) => adminTabs.some((t) => t.key === key);
  const openAdminTab = (key: AdminTab) => () => { setAdminTab(key); setSection("admin"); };
  const openModelsAdmin = hasAdminTab("models") ? openAdminTab("models") : undefined;
  const openPromptsAdmin = hasAdminTab("prompts") ? openAdminTab("prompts") : undefined;
  const openAuditAdmin = hasAdminTab("audit") ? openAdminTab("audit") : undefined;
  const openChannelsAdmin = hasAdminTab("channels") ? openAdminTab("channels") : undefined;
  const openDeliveryAdmin = hasAdminTab("delivery") ? openAdminTab("delivery") : undefined;
  const statusText = sseStatus === "connected" ? "实时事件流已连接（秒级推送）" : sseStatus === "reconnecting" ? "实时通道重连中…" : "实时推送未连接";
  const statusShort = sseStatus === "connected" ? "实时推送已连接" : sseStatus === "reconnecting" ? "实时通道重连中…" : "实时推送未连接";
  const statusDot = sseStatus === "connected" ? "bg-emerald-500" : sseStatus === "reconnecting" ? "bg-amber-500 animate-pulse" : "bg-slate-300";
  const unread = notifSummary.unread_count;
  const pendingCount = notifSummary.pending_approvals_count;
  const openInbox = () => { setInboxOpen((v) => !v); void loadNotifSummary(); };
  const drawerBtn = (d: Drawer, Icon: IconType, tone: string) => (
    <button key={d.id} type="button" onClick={() => { setSelectedDrawerId(d.id); setWorkbenchTab("drawer"); setSection("workbench"); setMobileL2Open(false); }}
      className={cn("flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs transition", section === "workbench" && workbenchTab === "drawer" && selectedDrawerId === d.id ? NAV_ON : NAV_OFF)}>
      <Icon className={cn("h-3.5 w-3.5 shrink-0", tone)} /><span className="truncate">{d.name}</span>
    </button>
  );
  const quota = user.master_quota;
  const usedPct = quota && quota.quota_limit_bytes > 0 ? Math.min(100, Math.round(((quota.used_bytes + quota.allocated_to_children_bytes) / quota.quota_limit_bytes) * 100)) : 0;
  const drawerGroups = [
    { title: "个人", items: accessibleDrawers.filter((d) => d.drawer_type === "personal"), Icon: FolderLock, tone: "text-[#6e6e73]" },
    { title: "协同", items: accessibleDrawers.filter((d) => d.drawer_type === "collab"), Icon: Users, tone: "text-[#6e6e73]", empty: "还没有协同抽屉",
      action: { label: "划空间建", title: "从个人空间划出配额新建协同抽屉", onClick: () => setShowCreateCollab(true), cls: "bg-black/[0.05] text-[#6e6e73] hover:bg-black/[0.08]" } },
    { title: "公共", items: accessibleDrawers.filter((d) => d.drawer_type === "company_public" || d.drawer_type === "department"), Icon: Building2, tone: "text-[#6e6e73]",
      action: user.global_role === "super_admin" ? { label: "建项目库", title: "以总监管权限新建公司级或部门级公共项目库", onClick: () => setShowCreatePublic(true), cls: "bg-[#0071e3]/10 text-[#0071e3] hover:bg-[#0071e3]/15" } : undefined },
  ];
  const isAssistantsGroup = ["assistants", "skills", "git", "ecosystem"].includes(section);
  const navLabel = (key: NavSection) => navGroups.flatMap((group) => group.items).find((item) => item.key === key)?.label ?? "";
  const assistantNavItems = navGroups.flatMap((group) => group.items).filter((item) => ["assistants", "skills", "git", "ecosystem"].includes(item.key));
  const openL2IfNarrow = () => { if (typeof window !== "undefined" && window.matchMedia("(max-width: 1023.98px)").matches) setMobileL2Open(true); };
  const enterAdmin = () => { if (user.global_role === "super_admin") setAdminTab("overview"); setInboxOpen(false); setMobileL2Open(false); setSection("admin"); };
  const openSearch = () => { setSection("workbench"); setWorkbenchTab("search"); setSearchFocusNonce((n) => n + 1); setMobileL2Open(false); };
  const openSettings = (nextSection: SettingsSection = "account") => { setSettingsSection(nextSection); setSettingsOpen(true); };
  const goPrimary = (key: "chat" | "collab" | "files" | "approvals" | "assistants" | "ideas" | "feed") => {
    if (key === "files") { setSection("workbench"); if (workbenchTab === "search") setWorkbenchTab("overview"); openL2IfNarrow(); return; }
    if (key === "collab") {
      const firstCollab = accessibleDrawers.find((d) => d.drawer_type === "collab");
      if (!selectedCollabId && firstCollab) setSelectedCollabId(firstCollab.id);
      setSection("collab"); openL2IfNarrow(); return;
    }
    if (key === "ideas" || key === "feed" || key === "chat" || key === "assistants") { setMobileL2Open(false); setSection(key); return; }
    setSection(key); openL2IfNarrow();
  };
  const railItems: RailItem[] = [
    { key: "chat", label: navLabel("chat") || "对话", icon: MessageSquare, active: section === "chat", dot: unread > 0, onClick: () => goPrimary("chat") },
    { key: "collab", label: "协作办公", icon: MessagesSquare, active: section === "collab", onClick: () => goPrimary("collab") },
    { key: "search", label: "搜索", icon: Search, active: section === "workbench" && workbenchTab === "search", onClick: openSearch },
    { key: "files", label: "文件", icon: FolderOpen, active: section === "workbench" && workbenchTab !== "search", onClick: () => goPrimary("files") },
    { key: "ideas", label: navLabel("ideas") || "灵感", icon: Lightbulb, active: section === "ideas", onClick: () => goPrimary("ideas") },
    { key: "feed", label: navLabel("feed") || "动态", icon: Activity, active: section === "feed", onClick: () => goPrimary("feed") },
    { key: "approvals", label: navLabel("approvals") || "待办", icon: ClipboardCheck, active: section === "approvals", badge: pendingCount, onClick: () => goPrimary("approvals") },
    { key: "assistants", label: navLabel("assistants") || "我的助手", icon: AiMark, active: isAssistantsGroup, onClick: () => goPrimary("assistants") },
    ...bizModules .filter((mod) => mod.web_entry_url)
      .map((mod) => ({ key: `biz:${mod.id}`, label: mod.name, icon: Building2, active: section === "biz" && activeBizModule?.id === mod.id, onClick: () => { setActiveBizModuleId(mod.id); setSection("biz"); setMobileL2Open(false); } })),
  ];
  const railMenu: RailMenuEntry[] = [
    ...(isAdmin && !isNarrowSurface ? [{ kind: "item" as const, key: "admin", label: "管理后台", icon: Shield, onClick: enterAdmin }] : []),
    { kind: "item", key: "inbox", label: "通知中心", icon: Bell, badge: unread, onClick: openInbox },
    { kind: "item", key: "refresh", label: "刷新数据", icon: RefreshCw, onClick: () => void refreshAll() },
    { kind: "item", key: "prefs", label: "通知设置", icon: BellRing, onClick: () => openSettings("notifications") },
    { kind: "item", key: "settings", label: "设置", icon: Settings, hint: "配额 · 外观", onClick: () => openSettings("account") },
    { kind: "divider", key: "d1" },
    { kind: "item", key: "logout", label: "切换账号 / 退出", icon: LogOut, danger: true, onClick: handleLogout },
  ];
  const avatarPopover = (close: () => void) => (
    <div className="space-y-3">
      {quota && (
        <div>
          <div className="flex items-center justify-between text-[11px] text-[#6e6e73]"><span>个人主配额池 {formatBytes(quota.quota_limit_bytes)}</span><span>{usedPct}%</span></div>
          <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-black/[0.06]" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={usedPct} aria-label="个人主配额池已使用比例">
            <div className={cn("h-full rounded-full transition-all duration-500", usedPct >= 90 ? "bg-red-500" : usedPct >= 70 ? "bg-amber-500" : "bg-emerald-500")} style={{ width: `${usedPct}%` }} />
          </div>
          <div className="mt-1.5 flex items-center justify-between text-[11px] text-[#6e6e73]">
            <span>私有 {formatBytes(quota.used_bytes)} · 协同 {formatBytes(quota.allocated_to_children_bytes)}</span><span className="font-medium text-emerald-600">余 {formatBytes(quota.available_bytes)}</span>
          </div>
        </div>
      )}
      <div className="flex items-center gap-1.5">
        <Button variant="soft" size="sm" className="flex-1" icon={<Settings className="h-3.5 w-3.5" />} onClick={() => { close(); openSettings("account"); }}>设置</Button>
        <Button variant="outline" size="sm" className="flex-1" icon={<LogOut className="h-3.5 w-3.5" />} onClick={() => { close(); handleLogout(); }}>切换账号</Button>
      </div>
    </div>
  );
  const collabDrawers = accessibleDrawers.filter((d) => d.drawer_type === "collab");
  const activeCollabDrawer = collabDrawers.find((d) => d.id === selectedCollabId) ?? collabDrawers[0] ?? null;
  const l2Active = section === "workbench" || section === "collab" || section === "approvals" || isAssistantsGroup;
  const l2Label =
    section === "workbench" ? "文件导航" : section === "collab" ? "协作办公" : section === "approvals" ? "待办导航" : "AI 助手导航";
  const filesFooter = (
    <button type="button" onClick={() => openSettings("account")} title="查看配额与系统文件" className="flex w-full items-center gap-2.5 rounded-2xl bg-[#f5f5f7] px-3 py-2.5 text-left transition hover:bg-black/[0.06]">
      <HardDrive className="h-4 w-4 shrink-0 text-[#6e6e73]" />
      <span className="min-w-0 flex-1">
        <span className="block truncate text-xs font-semibold text-[#1d1d1f]">系统文件</span>
        <span className="block truncate text-[11px] text-[#6e6e73]">{quota ? `已用 ${usedPct}% · 余 ${formatBytes(quota.available_bytes)}` : "查看配额与账号"}</span>
      </span>
    </button>
  );
  const adminPanes = adminTabs.length === 0 ? (
    <div className="admin-panel flex flex-wrap items-center justify-between gap-3 p-6 text-sm text-slate-500">
      <span>当前角色尚未开通任何管理功能，可向总监管申请需要的功能权限。</span>
      <Button size="sm" variant="primary-soft" onClick={() => setPermReqOpen(true)}>向总监管申请功能权限</Button>
    </div>
  ) : (
    <>
      <Pane active={activeAdminTab === "overview"} mounted={activeAdminTab === "overview"}>
        {user.global_role === "super_admin" && <AdminOverview token={token} onNavigate={setAdminTab} onOpenEcosystem={() => setSection("ecosystem")} />}
      </Pane>
      <Pane active={activeAdminTab === "tenant_org"} mounted={activeAdminTab === "tenant_org"}>
        <TenantOrgPanel token={token} currentUser={user} users={users} departments={departments} groups={groups} onRefreshAll={() => refreshAll()} canManageOrg={can("admin.org.manage")} canManageModels={hasAdminTab("models")} canManageChannels={hasAdminTab("channels")} onNavigate={setAdminTab} />
      </Pane>
      <Pane active={activeAdminTab === "rbac"} mounted={activeAdminTab === "rbac"}>
        {can("admin.rbac.manage") && <RbacPermissionsCard token={token} users={users} groups={groups} onRefreshAll={() => refreshAll()} />}
      </Pane>
      <Pane active={activeAdminTab === "biz_modules"} mounted={activeAdminTab === "biz_modules"}>
        {user.global_role === "super_admin" && <AdminBizModulesPanel token={token} onChanged={() => void refreshAll()} />}
      </Pane>
      <Pane active={activeAdminTab === "prompts"} mounted={activeAdminTab === "prompts"}>
        <div className="space-y-4">
          <div className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-1.5"><InfoTip label="管理全公司 AI 提示词模板；审批统一在前台「待办」处理。">管理全公司 AI 提示词模板；审批统一在前台「待办」处理。</InfoTip><span className="whitespace-nowrap text-sm text-slate-600">审批在「待办」处理</span></span>
            <Button size="sm" variant="outline" onClick={() => setSection("approvals")}>打开待办</Button>
          </div>
          <PromptTemplatesCard token={token} />
        </div>
      </Pane>
      <Pane active={activeAdminTab === "models"} mounted={activeAdminTab === "models"}><ModelsAdminPanel token={token} /></Pane>
      <Pane active={activeAdminTab === "channels"} mounted={activeAdminTab === "channels"}>
        {can("admin.channels.manage") ? (
          <StewardCenter token={token} currentUserId={user.id} feishuBotQrEnabled={systemCaps?.feishu_bot_qr_enabled ?? null} pendingGroupBind={pendingGroupBind} onPendingGroupBindHandled={() => setPendingGroupBind(null)}
            onOpenAuthorization={() => { setAdminTab("grants"); setSection("admin"); setGrantsFocusNonce((n) => n + 1); }}
            onOpenAssistants={() => { setAssistantsFocusTab({ tab: "overview", nonce: Date.now() }); setSection("assistants"); }} />
        ) : <div className="admin-panel p-5 text-sm text-slate-600">需要「通道与群白名单配置」权限才能管理全局通道。</div>}
      </Pane>
      <Pane active={activeAdminTab === "delivery"} mounted={activeAdminTab === "delivery"}>
        {can("admin.channels.manage") && <StewardCenter token={token} currentUserId={user.id} initialTab="runtime" onOpenAuthorization={() => { setAdminTab("grants"); setSection("admin"); setGrantsFocusNonce((n) => n + 1); }} />}
      </Pane>
      <Pane active={activeAdminTab === "audit"} mounted={activeAdminTab === "audit"}>
        <OrgAuditPanel token={token} currentUser={user} users={users} departments={departments} onRefreshAll={() => refreshAll()} />
      </Pane>
      <Pane active={activeAdminTab === "grants"} mounted={activeAdminTab === "grants"}>
        <AgentsConsole token={token} mode="all" focusMatrixNonce={grantsFocusNonce} hidePersonal />
      </Pane>
      <Pane active={activeAdminTab === "storage"} mounted={activeAdminTab === "storage"}>
        <AdminStorage token={token} user={user} drawers={accessibleDrawers} onRefresh={() => refreshAll()} onOpenGit={() => setSection("git")} onOpenAssistants={() => setSection("assistants")} />
      </Pane>
      <Pane active={activeAdminTab === "insights"} mounted={activeAdminTab === "insights"}>
        <InsightRulesPanel token={token} accessibleDrawers={accessibleDrawers} canManageGroupBroadcast={can("admin.channels.manage")} />
      </Pane>
    </>
  );
  if (section === "admin" && isAdmin) {
    return (
      <AdminShell
        user={{ initial: user.display_name.slice(0, 1), name: user.display_name, role: roleLabel(user.global_role) }}
        groups={adminTabGroups}
        active={activeAdminTab}
        refreshing={refreshing}
        onSelect={(key) => setAdminTab(key)}
        onBack={() => { setInboxOpen(false); setMobileL2Open(false); setWorkbenchTab("overview"); setSection("workbench"); }}
      >
        {adminPanes}
        {permReqOpen && <PermissionRequestModal token={token} onClose={() => setPermReqOpen(false)} />}
      </AdminShell>
    );
  }
  return (
    <WorkspaceShell
      rail={
        <IconRail
          user={{ initial: user.display_name.slice(0, 1), name: user.display_name, meta: `@${user.username} · ${roleLabel(user.global_role)}` }}
          userPopover={avatarPopover} items={railItems} menu={railMenu} sseStatus={sseStatus} sseStatusText={statusText}
          unreadCount={unread} inboxOpen={inboxOpen} onToggleInbox={openInbox} onCloseInbox={() => setInboxOpen(false)}
        />
      }
      secondary={
        l2Active ? (
          <SecondaryNav label={l2Label} mobileOpen={mobileL2Open} onCloseMobile={() => setMobileL2Open(false)} footer={section === "workbench" ? filesFooter : undefined}>
            {section === "workbench" && (
              <div className="space-y-1">
                <NavBtn active={workbenchTab === "overview"} onClick={() => setWorkbenchTab("overview")} icon={House}>首页</NavBtn>
                <div className="app-sidebar-drawers space-y-3 pt-2">
                  {drawerGroups.map(({ title, items, Icon, tone, empty, action }) => (
                    <div key={title}>
                      <div className="flex items-center justify-between px-2 pb-1">
                        <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">{title}</p>
                        {action && (
                          <button type="button" onClick={action.onClick} title={action.title} aria-label={action.label} className={cn("ui-press group relative inline-flex h-6 items-center gap-0.5 rounded-full px-1.5 text-[11px] font-medium transition", action.cls)}>
                            <Plus className="h-3 w-3 shrink-0" strokeWidth={2} />
                            <span>新建</span>
                            <span className="pointer-events-none absolute right-0 top-7 z-50 whitespace-nowrap rounded-full border border-black/[0.06] bg-white px-2 py-0.5 text-[11px] font-medium text-[#1d1d1f] opacity-0 shadow-[var(--shadow-card)] transition group-hover:opacity-100 group-focus-visible:opacity-100">{action.title}</span>
                          </button>
                        )}
                      </div>
                      <div className="space-y-0.5">{items.length === 0 && empty ? <p className="px-2 py-1.5 text-[11px] text-[#86868b]">{empty}</p> : items.map((d) => drawerBtn(d, Icon, tone))}</div>
                    </div>
                  ))}
                  {discoverableDrawers.length > 0 && (
                    <div>
                      <p className="px-2 pb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-500">可申请加入的抽屉</p>
                      <div className="space-y-0.5">
                        {discoverableDrawers.map((d) => (
                          <button key={d.id} type="button" onClick={() => setApplyTarget(d)} className="flex w-full items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-left text-xs text-[#6e6e73] transition hover:bg-black/[0.04] hover:text-[#1d1d1f]">
                            <span className="flex min-w-0 items-center gap-1.5"><Lock className="h-3.5 w-3.5 shrink-0 text-amber-500" /><span className="truncate">{d.name}</span></span>
                            <span className="shrink-0 text-[11px] font-medium text-[#0071e3]">申请</span>
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              </div>
            )}
{section === "collab" && (
              <div className="space-y-3">
                <div className="flex items-center justify-between px-2">
                  <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">协作空间</p>
                  <button type="button" onClick={() => setShowCreateCollab(true)} title="从个人空间划出配额新建协作空间" aria-label="新建协作空间" className="ui-press inline-flex h-6 items-center gap-0.5 rounded-full bg-black/[0.05] px-1.5 text-[11px] font-medium text-[#6e6e73] transition hover:bg-black/[0.08]">
                    <Plus className="h-3 w-3 shrink-0" strokeWidth={2} />
                    <span>新建</span>
                  </button>
                </div>
                <div className="space-y-0.5">
                  {collabDrawers.length === 0 ? (
                    <p className="px-2 py-1.5 text-[11px] text-[#86868b]">还没有协作空间，点右上角新建</p>
                  ) : (
                    collabDrawers.map((d) => (
                      <button
                        key={d.id}
                        type="button"
                        onClick={() => { setSelectedCollabId(d.id); setSection("collab"); setMobileL2Open(false); }}
                        className={cn("flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs transition", activeCollabDrawer?.id === d.id ? NAV_ON : NAV_OFF)}
                      >
                        <Users className="h-3.5 w-3.5 shrink-0 text-[#6e6e73]" />
                        <span className="truncate">{d.name}</span>
                      </button>
                    ))
                  )}
                </div>
                {activeCollabDrawer && (
                  <div className="space-y-0.5 border-t border-black/[0.06] pt-2">
                    <p className="px-2 pb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-500">当前空间视图</p>
                    <NavBtn active={collabTab === "tasks"} onClick={() => { setCollabTab("tasks"); setMobileL2Open(false); }} icon={ListTodo}>协作任务</NavBtn>
                    <NavBtn active={collabTab === "chat"} onClick={() => { setCollabTab("chat"); setMobileL2Open(false); }} icon={MessageSquare}>空间轻群聊</NavBtn>
                    <NavBtn active={false} onClick={() => { setSelectedDrawerId(activeCollabDrawer.id); setWorkbenchTab("drawer"); setSection("workbench"); setMobileL2Open(false); }} icon={FolderOpen}>空间文件</NavBtn>
                  </div>
                )}
              </div>
            )}
{section === "approvals" && (
              <div className="pt-0.5">
                <Tabs<"todo" | "relay"> label="待办视图" value={approvalsTab} onChange={setApprovalsTab} items={[{ key: "todo", label: "待办审批" }, { key: "relay", label: "跨部门接力" }]} />
              </div>
            )}
            {isAssistantsGroup && (
              <div className="space-y-0.5">
                {assistantNavItems.map(({ key, label, icon: Icon }) => <NavBtn key={key} active={section === key} onClick={() => setSection(key)} icon={Icon}>{label}</NavBtn>)}
              </div>
            )}
          </SecondaryNav>
        ) : undefined
      }
    >
      {permReqOpen && <PermissionRequestModal token={token} onClose={() => setPermReqOpen(false)} />}
      {inboxOpen && (
        <div className="ui-slide-up fixed bottom-16 left-3 right-3 z-50 w-auto rounded-2xl border border-slate-200 bg-white p-3.5 shadow-2xl lg:bottom-16 lg:left-[74px] lg:right-auto lg:w-[min(360px,calc(100vw-5.5rem))]">
          <div className="flex items-start justify-between gap-2 border-b border-slate-100 pb-2.5">
            <div className="min-w-0">
              <p className="text-sm font-bold text-slate-900">实时消息中心</p>
              <p className="mt-1 flex items-center gap-1.5 text-[11px] text-slate-500"><span className={cn("h-1.5 w-1.5 shrink-0 rounded-full", statusDot)} />{statusText}</p>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <button type="button" onClick={() => { setInboxOpen(false); openSettings("notifications"); }} className="text-xs font-medium text-slate-600 hover:text-blue-600 hover:underline">通知设置</button>
              {unread > 0 && (
                <button type="button" onClick={() => void handleMarkAllRead()} className="flex items-center gap-1 text-xs font-medium text-blue-600 hover:underline"><Check className="h-3.5 w-3.5" />全部已读</button>
              )}
              <CloseButton onClick={() => setInboxOpen(false)} />
            </div>
          </div>
          <div className="mt-2 max-h-80 divide-y divide-slate-100 overflow-auto">
            {notifSummary.items.length === 0 ? <div className="py-8 text-center text-xs text-slate-500">暂无实时推送记录</div> : notifSummary.items.map((item) => (
              <button key={item.id} type="button" onClick={() => void handleOpenNotificationItem(item)} className={cn("flex w-full items-start gap-2.5 rounded-lg px-2 py-2.5 text-left text-xs text-slate-700 transition hover:bg-slate-50", !item.is_read && "bg-blue-50/50")}>
                <span className={cn("mt-1.5 h-2 w-2 shrink-0 rounded-full", item.is_read ? "bg-transparent" : "bg-blue-600")} />
                <div className="min-w-0 flex-1">
                  <div className="flex items-center justify-between gap-2">
                    <Badge tone={item.payload_json?.urgency === "high" ? "amber" : "blue"}>{eventTypeLabel(item.event_type)}</Badge>
                    <span className="text-[11px] text-slate-500">{new Date(item.created_at).toLocaleTimeString()}</span>
                  </div>
                  <p className="mt-1 break-words leading-relaxed text-slate-700">{item.payload_json?.summary || eventTypeLabel(item.event_type)}</p>
                </div>
              </button>
            ))}
          </div>
        </div>
      )}
      <main className="flex min-h-0 min-w-0 flex-1 overflow-hidden">
        <div ref={mainRef} className="ui-mobile-safe min-w-0 flex-1 overflow-y-auto overflow-x-hidden p-3 lg:p-4 xl:p-5">
          {refreshing && <div className="ui-top-progress" aria-hidden="true" />}
          <Pane active={section === "workbench"} mounted={alive("workbench")}>
            <div className={workbenchTab === "overview" ? undefined : "space-y-4"}>
              {workbenchTab === "overview" && (
                <SplitWorkspaceShell
                  split={askOpen}
                  onSplitChange={setAskOpen}
                  rightLabel="知识抽屉"
                  dialogLabel="问助手"
                  left={
                    <SplitChatPane
                      token={token}
                      accessibleDrawers={accessibleDrawers}
                      discoverableDrawers={discoverableDrawers}
                      onApplyDrawer={setApplyTarget}
                      onOpenAssistants={() => { setAskOpen(false); setSection("assistants"); }}
                      onOpenModelsAdmin={openModelsAdmin}
                      onCreateDrawer={() => setShowCreateCollab(true)}
                      onOpenDrawer={(id) => { setAskOpen(false); setSelectedDrawerId(id); setWorkbenchTab("drawer"); }}
                      context={null}
                      onClearContext={() => undefined}
                      onCollapse={() => setAskOpen(false)}
                      title="问助手"
                      collapseLabel="收起问助手"
                    />
                  }
                  right={
                    <DrawerOverview drawers={accessibleDrawers} discoverable={discoverableDrawers} updates={notifSummary.items} quota={quota}
                      onOpen={(id) => { setSelectedDrawerId(id); setWorkbenchTab("drawer"); }}
                      onApply={setApplyTarget} onSearch={openSearch} onAsk={() => setAskOpen(true)}
                      onApprovals={() => setSection("approvals")} onUpdate={(item) => void handleOpenNotificationItem(item)} />
                  }
                />
              )}
              <Pane active={workbenchTab === "search"} mounted={alive("workbench:search")}>
                <SearchPanel token={token} focusNonce={searchFocusNonce} accessibleDrawers={accessibleDrawers} onOpenDrawer={(id) => { setSelectedDrawerId(id); setWorkbenchTab("drawer"); setSection("workbench"); }} />
              </Pane>
              <Pane active={workbenchTab === "drawer"} mounted={alive("workbench:drawer")}>
                {activeDrawer ? (
                  <DrawerWorkspace
                    key={`${activeDrawer.id}:${wikiJumpTarget?.drawerId === activeDrawer.id ? wikiJumpTarget.nonce : 0}:${documentJumpCount}`}
                    token={token} currentUser={user} drawer={activeDrawer} allAccessibleDrawers={accessibleDrawers} users={users} departments={departments} groups={groups} eventTick={eventTick}
                    initialTab={wikiJumpTarget?.drawerId === activeDrawer.id ? "wiki" : "files"} initialWikiPageId={wikiJumpTarget?.drawerId === activeDrawer.id ? wikiJumpTarget.pageId : null}
                    initialAssetId={assetJumpTarget?.drawerId === activeDrawer.id ? assetJumpTarget.assetId : null} onAssetJumpHandled={() => setAssetJumpTarget(null)}
                    onJumpToWiki={(drawerId, pageId) => { setWikiJumpTarget({ drawerId, pageId, nonce: Date.now() }); setSelectedDrawerId(drawerId); setWorkbenchTab("drawer"); setSection("workbench"); }}
                    onRefreshAll={() => refreshAll()}
                  />
                ) : (
                  <div className="ui-card space-y-3 p-8 text-center text-sm text-slate-500">
                    <p>暂无可访问的抽屉。你可以直接申请加入下方抽屉，或新建自己的协同抽屉。</p>
                    <div className="flex flex-wrap justify-center gap-2">
                      {discoverableDrawers.slice(0, 4).map((d) => <Button key={d.id} size="sm" variant="primary-soft" onClick={() => setApplyTarget(d)}>申请加入「{d.name}」</Button>)}
                      <Button size="sm" variant="outline" onClick={() => setShowCreateCollab(true)}>新建协同抽屉</Button>
                      <Button size="sm" variant="outline" onClick={() => setWorkbenchTab("overview")}>查看抽屉总览</Button>
                    </div>
                  </div>
                )}
              </Pane>
            </div>
          </Pane>
          <Pane active={section === "biz"} mounted={activeBizModule !== null}>
            {activeBizModule ? (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-slate-200/80 bg-white/90 px-4 py-2.5">
                  <div className="flex min-w-0 items-center gap-2">
                    <Building2 className="h-4 w-4 shrink-0 text-blue-600" />
                    <h2 className="truncate text-sm font-semibold text-slate-900">{activeBizModule.name}</h2>
                    <span className="rounded-md bg-slate-100 px-1.5 py-0.5 text-[11px] font-medium text-slate-500">v{activeBizModule.version}</span>
                  </div>
                  <div className="flex items-center gap-2">
                    <Button size="sm" variant="outline" onClick={() => setBizReloadNonce((n) => n + 1)}><RefreshCw className="h-3.5 w-3.5" />刷新</Button>
                    {activeBizEmbedUrl && (
                      <a href={activeBizModule.web_entry_url} target="_blank" rel="noreferrer" className="inline-flex h-8 items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 text-xs font-medium text-slate-600 transition-colors hover:bg-slate-50 hover:text-slate-900">
                        <ExternalLink className="h-3.5 w-3.5" />新窗口打开
                      </a>
                    )}
                  </div>
                </div>
                {activeBizEmbedUrl ? (
                  <iframe key={`${activeBizModule.id}:${bizReloadNonce}`} title={activeBizModule.name} src={activeBizEmbedUrl} className="h-[calc(100vh-128px)] min-h-[560px] w-full rounded-2xl border border-slate-200 bg-white" />
                ) : <div className="ui-card p-6 text-sm text-slate-600">该业务模块的前端入口地址无效，请检查服务注册配置。</div>}
              </div>
            ) : <div className="ui-card p-6 text-sm text-slate-600">当前企业暂未开通该业务模块，或你没有访问权限。</div>}
          </Pane>
          <Pane active={section === "collab"} mounted={alive("collab")}>
            <CollabSpaceHub
              token={token}
              currentUserId={user.id}
              drawer={activeCollabDrawer}
              tab={collabTab}
              onTabChange={setCollabTab}
              onOpenFiles={(id) => { setSelectedDrawerId(id); setWorkbenchTab("drawer"); setSection("workbench"); }}
              onCreateCollab={() => setShowCreateCollab(true)}
            />
          </Pane>
          <Pane active={section === "chat"} mounted={alive("chat")}>
            <ChatPanel token={token} accessibleDrawers={accessibleDrawers} discoverableDrawers={discoverableDrawers} onApplyDrawer={setApplyTarget} onOpenAssistants={() => setSection("assistants")} onOpenModelsAdmin={openModelsAdmin} onCreateDrawer={() => setShowCreateCollab(true)} />
          </Pane>
          <Pane active={section === "ideas"} mounted={alive("ideas")}>
            <IdeasPanel token={token} currentUserName={user.display_name} accessibleDrawers={accessibleDrawers} discoverableDrawers={discoverableDrawers} eventTick={eventTick}
              onOpenDrawer={(id) => { setSelectedDrawerId(id); setWorkbenchTab("drawer"); setSection("workbench"); }} onApplyDrawer={setApplyTarget}
              onOpenAssistants={() => setSection("assistants")} onOpenModelsAdmin={openModelsAdmin} onCreateDrawer={() => setShowCreateCollab(true)} />
          </Pane>
          <Pane active={section === "feed"} mounted={alive("feed")}>
            <FeedPanel token={token} currentUserName={user.display_name} accessibleDrawers={accessibleDrawers} discoverableDrawers={discoverableDrawers} notifItems={notifSummary.items} eventTick={eventTick}
              onOpenDrawer={(id) => { setSelectedDrawerId(id); setWorkbenchTab("drawer"); setSection("workbench"); }} onOpenNotificationItem={(item) => void handleOpenNotificationItem(item)}
              onApplyDrawer={setApplyTarget} onOpenAssistants={() => setSection("assistants")} onOpenModelsAdmin={openModelsAdmin} onCreateDrawer={() => setShowCreateCollab(true)} />
          </Pane>
          <Pane active={section === "approvals"} mounted={alive("approvals")}>
            <div className="space-y-4">
              <PageHeader title="待办" description="处理抽屉访问申请、内容治理审批与跨部门接力。" />
              {approvalsTab === "todo" ? (
                <ApprovalsPanel token={token} eventTick={eventTick} accessibleDrawers={accessibleDrawers} currentUser={user} onRefreshAll={() => refreshAll()} onOpenPromptsAdmin={openPromptsAdmin} onOpenAuditAdmin={openAuditAdmin} onOpenAssistants={() => setSection("assistants")} />
              ) : (
                <ApprovalsPanel mode="relay" token={token} eventTick={eventTick} accessibleDrawers={accessibleDrawers} currentUser={user} onRefreshAll={() => refreshAll()} />
              )}
            </div>
          </Pane>
          <Pane active={section === "assistants"} mounted={alive("assistants")}>
            <AgentHubPanel token={token} currentUser={user} users={users} accessibleDrawers={accessibleDrawers} discoverableDrawers={discoverableDrawers} focusTab={assistantsFocusTab}
              onApplyDrawer={setApplyTarget} onOpenChat={() => setSection("chat")}
              onConfigureGroup={(chat, mountId) => { setPendingGroupBind({ chat, mountId }); setAdminTab("channels"); setSection("admin"); }}
              onOpenModelsAdmin={openModelsAdmin} onOpenChannelsAdmin={openChannelsAdmin} onOpenDeliveryAdmin={openDeliveryAdmin}
              onOpenSettingsNotifications={() => openSettings("notifications")} onOpenMobileNav={() => setMobileL2Open(true)} />
          </Pane>
          {skillLibraryEnabled && (
            <Pane active={section === "skills"} mounted={alive("skills")}>
              <SkillLibraryPanel token={token} currentUser={user} />
            </Pane>
          )}
          <Pane active={section === "documents"} mounted={section === "documents"}>
            <LocalDocumentsPanel token={token} drawers={accessibleDrawers} selectedDrawerId={selectedDrawerId} eventTick={eventTick} onSelectDrawer={setSelectedDrawerId} onOpenGit={() => setSection("git")}
              onOpenAsset={(drawerId, assetId) => { setWikiJumpTarget(null); setAssetJumpTarget({ drawerId, assetId }); setDocumentJumpCount((value) => value + 1); setSelectedDrawerId(drawerId); setWorkbenchTab("drawer"); setSection("workbench"); }} />
          </Pane>
          <Pane active={section === "git"} mounted={alive("git")}>
            <GitSyncPanel drawers={accessibleDrawers} selectedDrawerId={selectedDrawerId} onSelectDrawer={(id) => setSelectedDrawerId(id)} onOpenAssistants={() => setSection("assistants")} />
          </Pane>
          <Pane active={section === "ecosystem"} mounted={alive("ecosystem")}>
            <EcosystemPanel capabilities={systemCaps} onOpenAssistants={() => setSection("assistants")} />
          </Pane>
        </div>
      </main>
      <nav className="ui-mobile-nav" aria-label="移动端主导航">
        {([
          { key: "home", label: "首页", icon: House, active: section === "workbench" && workbenchTab !== "search", onClick: () => { setSection("workbench"); setWorkbenchTab("overview"); setMobileL2Open(false); } },
          { key: "chat", label: "对话", icon: MessageSquare, active: section === "chat", onClick: () => goPrimary("chat") },
          { key: "assistants", label: "助手", icon: AiMark, active: isAssistantsGroup, onClick: () => goPrimary("assistants") },
          { key: "feed", label: "动态", icon: Activity, active: section === "feed", onClick: () => goPrimary("feed") },
          { key: "me", label: "我的", icon: UserRound, active: settingsOpen, onClick: () => openSettings("account") },
        ] as const).map((item) => (
          <button key={item.key} type="button" onClick={item.onClick} aria-label={item.label} title={item.label} aria-current={item.active ? "page" : undefined} className="ui-mobile-tab">
            <item.icon className="h-[18px] w-[18px]" strokeWidth={1.75} aria-hidden="true" />
          </button>
        ))}
      </nav>
      {settingsOpen && (
        <SettingsModal token={token} user={user} roleLabelText={roleLabel(user.global_role)} quota={quota} initialSection={settingsSection}
          sseStatusText={statusShort} sseConnected={sseStatus === "connected"} refreshing={refreshing} onRefresh={() => void refreshAll()}
          onLogout={() => { setSettingsOpen(false); handleLogout(); }} onClose={() => setSettingsOpen(false)} />
      )}
      {showCreateCollab && (
        <Modal label="从个人主空间划拨配额创建协同抽屉" className="max-w-lg rounded-2xl bg-white p-6" onClose={() => { if (!creatingCollab) setShowCreateCollab(false); }}>
          <form onSubmit={handleCreateCollab} className="space-y-4">
            <div className="flex items-center justify-between"><h3 className="text-lg font-bold text-slate-900">从个人主空间划拨配额创建协同抽屉</h3><CloseButton onClick={() => setShowCreateCollab(false)} disabled={creatingCollab} /></div>
            <Input value={collabName} onChange={(e) => setCollabName(e.target.value)} placeholder="协同抽屉名称（如：华东项目 3 人组）" disabled={creatingCollab} autoFocus required />
            <Input value={collabDesc} onChange={(e) => setCollabDesc(e.target.value)} placeholder="用途说明" disabled={creatingCollab} />
            <div className="grid grid-cols-2 gap-3">
              <Field label="划拨配额 (MB，1024 = 1GB)"><Input type="number" min={10} value={carveMb} onChange={(e) => setCarveMb(e.target.value)} disabled={creatingCollab} required /></Field>
              <Picker<string> label="初始成员权限" value={inviteeRole} onChange={setInviteeRole} disabled={creatingCollab} options={[["editor", "协作者 (可读可传)"], ["viewer_download", "只读可下载"], ["viewer_preview", "仅在线预览 (禁下载)"]] as const} />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <Picker label="外部可见性" value={collabVisibility} onChange={setCollabVisibility} disabled={creatingCollab} options={[["hidden", "隐藏（仅成员可见）"], ["discoverable", "可发现（允许他人申请）"]] as const} />
              <Picker label="加入策略" value={collabJoinPolicy} onChange={setCollabJoinPolicy} disabled={creatingCollab} options={[["invite_only", "仅受邀加入"], ["approval_required", "需我或 AI 审批加入"]] as const} />
            </div>
            <div><span className="ui-label">邀请协同成员（可随时增删/踢除）</span><UserCheckList users={users} selfId={user.id} selected={selectedInvitees} onChange={setSelectedInvitees} /></div>
            <Button type="submit" size="lg" loading={creatingCollab} className="w-full font-semibold">{creatingCollab ? "正在划拨并创建…" : "确认划拨并创建"}</Button>
          </form>
        </Modal>
      )}
      {applyTarget && (
        <Modal label={`申请访问 ${applyTarget.name}`} className="max-w-md rounded-2xl bg-white p-6" onClose={() => { if (!applying) setApplyTarget(null); }}>
          <form onSubmit={handleApplySubmit} className="space-y-4">
            <div className="flex items-center justify-between"><h3 className="font-bold text-slate-900">申请访问【{applyTarget.name}】</h3><CloseButton onClick={() => setApplyTarget(null)} disabled={applying} /></div>
            <Select value={applyRole} onChange={(e) => setApplyRole(e.target.value)} disabled={applying}>
              <option value="viewer_preview">申请：仅在线预览</option><option value="viewer_download">申请：只读可下载</option><option value="editor">申请：协作者（可上传）</option>
            </Select>
            <Textarea value={applyReason} onChange={(e) => setApplyReason(e.target.value)} rows={3} disabled={applying} required placeholder="请填写申请理由（将会推送给管理员或抽屉主的 AI Agent 审批）" />
            <Button type="submit" size="lg" loading={applying} className="w-full font-semibold">{applying ? "提交中…" : "提交访问申请"}</Button>
          </form>
        </Modal>
      )}
      {showCreatePublic && user.global_role === "super_admin" && (
        <Modal label="新建公司 / 部门项目大抽屉" className="max-h-[90vh] max-w-2xl overflow-auto rounded-2xl bg-white p-6" onClose={() => { if (!creatingPublic) setShowCreatePublic(false); }}>
          <form onSubmit={handleCreatePublicDrawer} className="space-y-4">
            <div className="flex items-center justify-between">
              <div><h3 className="text-lg font-bold text-slate-900">新建公司 / 部门项目大抽屉</h3><p className="text-xs text-slate-500">总监管可按项目、部门或制度体系无限创建公共抽屉，支持分级审核与指派分监管。</p></div>
              <CloseButton onClick={() => setShowCreatePublic(false)} disabled={creatingPublic} />
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Field label="项目/大抽屉名称"><Input value={pubName} onChange={(e) => setPubName(e.target.value)} placeholder="如：2026华南交付项目库 / 研发技术规范库" disabled={creatingPublic} autoFocus required /></Field>
              <Picker label="空间层级" value={pubType} onChange={setPubType} disabled={creatingPublic} options={[["company_public", "公司级公共项目大抽屉"], ["department", "部门级公共抽屉"]] as const} />
            </div>
            <Field label="用途说明"><Input value={pubDesc} onChange={(e) => setPubDesc(e.target.value)} placeholder="说明此项目库存放的资料范围与协同规则" disabled={creatingPublic} /></Field>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <Picker label="可见与准入方式" value={pubAccessPreset} onChange={setPubAccessPreset} disabled={creatingPublic} options={[["open", "全员免申请直看"], ["approval", "全员可发现 · 需审批进入"], ["invite", "隐藏 · 仅指定人员进入"]] as const} />
              <Picker label="监管审批层级" value={pubGovMode} onChange={setPubGovMode} disabled={creatingPublic} options={[["two_tier", "二级监管（分监管初审→超管终审）"], ["single_tier", "单级监管（抽屉主/监管一步批）"], ["none", "无额外监管"]] as const} />
              <Picker label="内容发布策略" value={pubPublishPolicy} onChange={setPubPublishPolicy} disabled={creatingPublic} options={[["pre_audit", "先审后发（入库需审核）"], ["post_audit", "先发后审（默认发布）"], ["auto_publish", "自动直接发布"]] as const} />
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Picker label="AI 数据隐私开关" value={pubAiPrivacy} onChange={setPubAiPrivacy} disabled={creatingPublic} options={[["cloud_allowed", "允许已配置模型分析识图"], ["local_only", "仅允许标记为内网合规的模型"], ["disabled", "禁用外部 AI（仅关键词检索）"]] as const} />
              <Field label="附加初始子分类（逗号分隔）"><Input value={pubCollectionsText} onChange={(e) => setPubCollectionsText(e.target.value)} placeholder="如：项目方案, 合同报价" disabled={creatingPublic} /></Field>
            </div>
            <label className="flex cursor-pointer items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-700">
              <input type="checkbox" checked={pubAutoWiki} onChange={(e) => setPubAutoWiki(e.target.checked)} />
              上传时自动增量编译 LLM Wiki（默认关闭以节省 Token，可随时切换）
            </label>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div><span className="ui-label">指派分监管（可审核成员加入与投稿）</span><UserCheckList users={users} selfId={user.id} selected={pubSubAdmins} onChange={setPubSubAdmins} tone="indigo" /></div>
              <div>
                <div className="flex items-center justify-between">
                  <span className="ui-label">初始授权成员</span>
                  <select value={pubMemberRole} onChange={(e) => setPubMemberRole(e.target.value)} className="rounded border border-slate-200 px-1.5 py-0.5 text-[11px]">
                    <option value="editor">协作者</option><option value="viewer_download">可读可下</option><option value="viewer_preview">仅在线预览</option>
                  </select>
                </div>
                <UserCheckList users={users} selfId={user.id} selected={pubMembers} onChange={setPubMembers} />
              </div>
            </div>
            <Button type="submit" size="lg" loading={creatingPublic} className="w-full font-semibold">{creatingPublic ? "创建项目库中…" : "确认创建公司/部门项目大抽屉"}</Button>
          </form>
        </Modal>
      )}
    </WorkspaceShell>
  );
}
