"use client";
import React, { useEffect, useRef, useState } from "react";
import { AlertTriangle, Bell, Bot, Check, ChevronRight, Clock3, Copy, FolderOpen, KeyRound, Plug, Send, ShieldAlert, ShieldCheck, Trash2 } from "lucide-react";
import { AiMark, Badge, Button, Card, InfoTip, Input, Modal, Select, Skeleton, Switch, cn, copyToClipboard, useBusy, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import type { AgentScope, AgentTokenInfo, AuditEntry, Drawer, EventDeliveryItem, NotificationEndpoint } from "@/lib/types";
import { IdentityLinkCard } from "@/components/IdentityLinkCard";
import { NotificationPreferencesCard } from "@/components/NotificationPreferencesCard";
import { deliveryStatusLabel, deliveryStatusTone, endpointSummary } from "@/components/notificationCenterLogic";
import { confirmedGrants, drawerLimits, scopeAvailable, type DrawerLimits } from "./grantLogic";
interface Props {
  token: string; mode?: "all" | "scopes_only" | "tokens" | "notify"; lockedTokenId?: string | null; lockedTokenLabel?: string;
  focusMatrixNonce?: number; onGrantsSaved?: () => void;
  /** 管理后台模式：只展示凭证与授权矩阵，不重复个人通知/身份/活动区块，避免页面过长。 */ hidePersonal?: boolean;
}
const RISK_LABEL: Record<string, string> = { low: "低风险", medium: "中风险", high: "高风险", critical: "极高危" };
const RISK_TONE: Record<string, string> = { low: "green", medium: "blue", high: "amber", critical: "red" };
const AGENT_TYPE_LABEL: Record<string, string> = { hermes: "平台托管助手", muse: "外部助手", custom: "自定义助手" };
const CHANNEL_LABEL: Record<string, string> = { sse: "站内消息", webhook: "外部地址", email: "邮箱", feishu_bot: "飞书" };
const AUTH_MODE_LABEL: Record<string, string> = { agent_api: "助手代操作", agent_mcp: "助手代操作", agent_token: "助手代操作", web_session: "网页操作", assistant_delegate: "助手代操作" };
const ACTIVITY_FILTERS = [["all", "全部"], ["success", "成功"], ["denied", "已拦截/失败"]] as const;
const ICON_SM = { className: "h-3.5 w-3.5", strokeWidth: 1.75 } as const;
function scopeGroupMeta(scopeKey: string): { key: string; title: string; isBiz: boolean } {
  if (scopeKey.startsWith("biz:")) { const modId = scopeKey.split(":")[1] || "biz"; return { key: `biz:${modId}`, title: `业务模块 · ${modId}`, isBiz: true }; }
  if (scopeKey.startsWith("governance:")) return { key: "governance", title: "通用能力 · 监管与审批", isBiz: false };
  if (scopeKey.startsWith("drawer:") || scopeKey.startsWith("access:") || scopeKey.startsWith("member:")) return { key: "collab", title: "通用能力 · 空间与协同空间", isBiz: false };
  if (scopeKey.startsWith("assistant:")) return { key: "assistant", title: "通用能力 · 助手自身能力", isBiz: false };
  return { key: "knowledge", title: "通用能力 · 知识检索与文件", isBiz: false };
}
function formatLastUsed(value: string | null): string {
  if (!value) return "从未调用";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("zh-CN", { hour12: false });
}
export function AgentsConsole({ token, mode = "all", lockedTokenId = null, lockedTokenLabel, focusMatrixNonce = 0, onGrantsSaved, hidePersonal = false }: Props) {
  const toast = useToast(), { busy, run: runBusy } = useBusy();
  const matrixCardRef = useRef<HTMLDivElement | null>(null), generation = useRef(0), copiedTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [scopeQuery, setScopeQuery] = useState(""), [activityFilter, setActivityFilter] = useState<"all" | "success" | "denied">("all");
  const [scopes, setScopes] = useState<AgentScope[]>([]), [tokens, setTokens] = useState<AgentTokenInfo[]>([]);
  const [activity, setActivity] = useState<AuditEntry[]>([]), [endpoints, setEndpoints] = useState<NotificationEndpoint[]>([]), [deliveries, setDeliveries] = useState<EventDeliveryItem[]>([]);
  const [loading, setLoading] = useState(true), [loadError, setLoadError] = useState<string | null>(null);
  const [newName, setNewName] = useState("我的个人 AI 助手"), [newType, setNewType] = useState<"hermes" | "muse" | "custom">("hermes"), [newTokenKind, setNewTokenKind] = useState<"user_agent" | "mount_runtime">("user_agent"), [isSuperAdmin, setIsSuperAdmin] = useState(false);
  const [mintedToken, setMintedToken] = useState<string | null>(null), [selectedTokenId, setSelectedTokenId] = useState<string | null>(null);
  const [draftScopes, setDraftScopes] = useState<Record<string, boolean>>({}), [drawers, setDrawers] = useState<Drawer[]>([]);
  const [limits, setLimits] = useState<DrawerLimits>({}), [maxCarveMb, setMaxCarveMb] = useState("1024");
  const [copied, setCopied] = useState<"token" | "json" | null>(null), [confirmRevoke, setConfirmRevoke] = useState<AgentTokenInfo | null>(null);
  const [scopeDrawerEdit, setScopeDrawerEdit] = useState<AgentScope | null>(null);
  const [epType, setEpType] = useState<"feishu_bot" | "webhook" | "email">("feishu_bot");
  const [epUrl, setEpUrl] = useState(""), [epSecret, setEpSecret] = useState(""), [epSmtpHost, setEpSmtpHost] = useState(""), [epToEmail, setEpToEmail] = useState("");
  const selectToken = (tok: AgentTokenInfo) => {
    setSelectedTokenId(tok.id); setScopeDrawerEdit(null);
    setDraftScopes(Object.fromEntries(tok.grants.map((g) => [g.scope_key, g.is_enabled])));
    setLimits(drawerLimits(tok.grants));
    const maxBytes = tok.grants.find((g) => g.scope_key === "drawer:create_collab")?.constraint_json?.max_carve_bytes;
    setMaxCarveMb(typeof maxBytes === "number" ? String(maxBytes / 1048576) : "1024");
  };
  const loadAll = async (preferId?: string | null) => {
    const reqId = ++generation.current;
    const needTokens = mode !== "notify", needMatrix = mode === "all" || mode === "scopes_only";
    const needActivity = mode === "all" && !hidePersonal, needNotify = (mode === "all" || mode === "notify") && !hidePersonal;
    const [sc, tks, act, eps, dels, folders, caps, me] = await Promise.all([
      needMatrix ? api.listAgentScopes(token) : Promise.resolve({ scopes: [] }),
      needTokens ? api.listAgentTokens(token) : Promise.resolve([]),
      needActivity ? api.listAgentActivity(token) : Promise.resolve([]),
      needNotify ? api.listNotificationEndpoints(token) : Promise.resolve([]),
      needNotify ? api.listDeliveries(token) : Promise.resolve([]),
      needMatrix ? api.listDrawers(token) : Promise.resolve({ accessible: [] }),
      needMatrix ? api.systemCapabilities(token) : null,
      needTokens ? api.me(token) : Promise.resolve(null),
    ]);
    if (reqId !== generation.current) return;
    setDrawers(folders.accessible); setLoadError(null);
    if (needTokens) setIsSuperAdmin(me?.global_role === "super_admin");
    if (needMatrix) setScopes(sc.scopes.filter((s) => scopeAvailable(s.scope_key, caps?.assistant_features)));
    if (needTokens) setTokens(tks); if (needActivity) setActivity(act); if (needNotify) { setEndpoints(eps); setDeliveries(dels); }
    if (!needTokens) return;
    const wantId = lockedTokenId || (preferId !== undefined ? preferId : selectedTokenId);
    const target = lockedTokenId ? tks.find((t) => t.id === lockedTokenId) : (wantId ? tks.find((t) => t.id === wantId) : undefined) || tks.find((t) => t.is_active) || tks[0];
    if (target) selectToken(target); else { setSelectedTokenId(null); setDraftScopes({}); }
  };
  useEffect(() => {
    let cancelled = false;
    (async () => {
      setLoading(true);
      try { await loadAll(lockedTokenId || undefined); }
      catch (err) { if (!cancelled) { const msg = (err as Error).message || "加载授权信息失败"; setLoadError(msg); toast.error(msg); } }
      finally { if (!cancelled) setLoading(false); }
    })();
    return () => { cancelled = true; generation.current++; if (copiedTimerRef.current) clearTimeout(copiedTimerRef.current); };
  }, [lockedTokenId, mode, token, hidePersonal]);
  useEffect(() => { if (focusMatrixNonce > 0) matrixCardRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }); }, [focusMatrixNonce]);
  const handleCopy = async (kind: "token" | "json", text: string) => {
    if (!(await copyToClipboard(text))) return toast.error("复制失败，请手动选中文本复制");
    setCopied(kind); if (copiedTimerRef.current) clearTimeout(copiedTimerRef.current);
    copiedTimerRef.current = setTimeout(() => setCopied(null), 1800);
  };
  const handleMint = (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim()) return toast.info("请先填写连接密钥名称");
    void runBusy("mint", async () => {
      const res = await api.createAgentToken(token, newName.trim(), newType, isSuperAdmin ? newTokenKind : "user_agent");
      setMintedToken(res.raw_token);
      toast.success(`已生成连接密钥【${res.name}】，请在下方勾选并确认开放给助手的权限`); await loadAll(res.id);
    });
  };
  const handleSaveDelegation = () => selectedTokenId && void runBusy("delegate", async () => {
    const current = tokens.find((t) => t.id === selectedTokenId);
    if (!current?.is_active || (lockedTokenId && selectedTokenId !== lockedTokenId)) return;
    await api.updateTokenDelegations(token, selectedTokenId, confirmedGrants(scopes, current.grants, draftScopes, limits, maxCarveMb));
    toast.success("授权已保存并生效，你的助手现在可以在勾选范围内代你操作与审批"); await loadAll(selectedTokenId); onGrantsSaved?.();
  });
  const handleRevokeConfirm = () => {
    if (!confirmRevoke) return;
    const target = confirmRevoke;
    void runBusy(`revoke-${target.id}`, async () => {
      await api.revokeAgentToken(token, target.id); setConfirmRevoke(null);
      toast.success(`已吊销连接密钥【${target.name}】，该助手将立即无法访问任何资料`); await loadAll(null);
    });
  };
  const handleAddEndpoint = (e: React.FormEvent) => {
    e.preventDefault();
    const cfg = epType === "feishu_bot" ? { webhook_url: epUrl } : epType === "webhook" ? { url: epUrl, secret: epSecret } : { smtp_host: epSmtpHost, smtp_port: 587, to_email: epToEmail, use_tls: true };
    void runBusy("endpoint", async () => {
      await api.createNotificationEndpoint(token, epType, cfg);
      setEpUrl(""); setEpSecret(""); setEpToEmail(""); toast.success("推送通道已绑定成功"); await loadAll(selectedTokenId);
    });
  };
  const handleDeleteEndpoint = (epId: string) => runBusy(`del-ep-${epId}`, async () => { await api.deleteNotificationEndpoint(token, epId); toast.success("已删除该通知通道"); await loadAll(selectedTokenId); });
  const handleRunDigest = () => runBusy("digest", async () => { await api.runDigest(token); toast.success("今日简报已发送"); await loadAll(selectedTokenId); });
  const apiHost = typeof window !== "undefined" ? window.location.origin : "";
  const mcpSnippet = JSON.stringify({ mcpServers: { "company-drawer-hub": { transport: "streamable-http", url: `${apiHost}/api/v1/mcp`, headers: { Authorization: `Bearer ${mintedToken || "<你的_dh_ag_token>"}` } } } }, null, 2);
  const endpointBusy = busy === "endpoint", showHeader = mode === "all" && !hidePersonal, showTokens = mode === "all" || mode === "tokens";
  const showMatrix = mode === "all" || mode === "scopes_only", showNotify = (mode === "all" || mode === "notify") && !hidePersonal;
  const q = scopeQuery.trim().toLowerCase();
  const filteredScopes = q ? scopes.filter((s) => s.label.toLowerCase().includes(q) || s.scope_key.toLowerCase().includes(q)) : scopes;
  const scopeGroups: Array<{ key: string; title: string; isBiz: boolean; items: AgentScope[] }> = [];
  for (const s of filteredScopes) {
    const meta = scopeGroupMeta(s.scope_key);
    let bucket = scopeGroups.find((item) => item.key === meta.key);
    if (!bucket) { bucket = { ...meta, items: [] }; scopeGroups.push(bucket); }
    bucket.items.push(s);
  }
  const scopeColumns: typeof scopeGroups[] = [[], []], scopeColWeight = [0, 0];
  for (const g of scopeGroups) { const t = scopeColWeight[0] <= scopeColWeight[1] ? 0 : 1; scopeColumns[t].push(g); scopeColWeight[t] += g.items.length + 1; }
  const visibleActivity = activity.filter((item) => (activityFilter === "all" ? true : activityFilter === "success" ? item.result === "success" : item.result !== "success"));
  const copyBtn = (kind: "token" | "json", text: string, label: string, cls = "", variant: "outline" | "ghost" = "ghost") => (
    <Button variant={variant} size="xs" className={cls} icon={copied === kind ? <Check {...ICON_SM} /> : <Copy {...ICON_SM} />} onClick={() => void handleCopy(kind, text)}>{copied === kind ? "已复制" : label}</Button>
  );
  return (
    <div className="ui-fade-in space-y-5">
      {showHeader && (
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex min-w-0 items-center gap-1.5">
            <h2 className="ui-title flex items-center gap-2 whitespace-nowrap"><AiMark className="h-4 w-4 text-[#0071e3]" /> 外部工具接入与授权</h2>
            <InfoTip label="在这里管理你签发给外部助手的授权。新密钥默认全部关闭；只有你在本页勾选并确认后，助手才能代你查资料、建协同空间或审批；随时取消或吊销即可立即收回。">在这里管理你签发给外部助手的授权。新密钥默认全部关闭；只有你在本页勾选并确认后，助手才能代你查资料、建协同空间或审批；随时取消或吊销即可立即收回。</InfoTip>
          </div>
          <Button variant="primary" size="md" loading={busy === "digest"} icon={<Send className="h-4 w-4" strokeWidth={1.75} />} onClick={() => void handleRunDigest()}>{busy === "digest" ? "正在发送…" : "发送今日简报"}</Button>
        </div>
      )}
      {showTokens && mintedToken && (
        <div className="ui-slide-up rounded-2xl border border-amber-300 bg-amber-50 p-4 text-sm">
          <div className="font-semibold text-amber-900">请立即复制保存连接密钥（只展示这一次）：</div>
          <div className="mt-2 flex items-center gap-2">
            <code className="flex-1 break-all rounded-lg border border-amber-200 bg-white px-3 py-2 font-mono text-xs text-[#111112]">{mintedToken}</code>
            {copyBtn("token", mintedToken, "复制", "border-amber-300 bg-amber-600 text-white hover:border-amber-400 hover:bg-amber-700", "outline")}
          </div>
        </div>
      )}
      {showNotify && <IdentityLinkCard token={token} />}
      {showNotify && <NotificationPreferencesCard token={token} />}
      <div className={cn("grid grid-cols-1 gap-5", mode === "all" ? (hidePersonal ? "lg:grid-cols-4" : "lg:grid-cols-3") : showTokens ? "lg:grid-cols-2" : "")}>
        {showTokens && (
          <div className={cn(mode === "tokens" ? "grid grid-cols-1 gap-5 lg:col-span-2 lg:grid-cols-2" : "space-y-4")}>
            <Card className="p-4">
              <form onSubmit={handleMint} className="space-y-3">
                <div className="flex min-w-0 items-center gap-1.5">
                  <h3 className="flex items-center gap-1.5 whitespace-nowrap text-[15px] font-semibold text-[#111112]"><KeyRound className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} /> 创建连接密钥</h3>
                  <InfoTip label="每个外部助手单独一把密钥，不要共用。">每个外部助手单独一把密钥，不要共用。</InfoTip>
                </div>
                <Input value={newName} onChange={(e) => setNewName(e.target.value)} disabled={busy === "mint"} placeholder="例如：张三的项目经理助手" />
                <Select value={newType} onChange={(e) => setNewType(e.target.value as typeof newType)} disabled={busy === "mint"}>
                  <option value="hermes">平台托管助手</option><option value="muse">外部助手</option><option value="custom">其他兼容外部工具</option>
                </Select>
                {isSuperAdmin && (
                  <div className="space-y-1">
                    <label htmlFor="agent-token-kind" className="text-xs font-medium text-[#6e6e73]">凭证类型：普通外部 Agent / 组织群挂载专用</label>
                    <Select id="agent-token-kind" aria-label="凭证类型" value={newTokenKind} onChange={(e) => setNewTokenKind(e.target.value as typeof newTokenKind)} disabled={busy === "mint"}>
                      <option value="user_agent">普通外部 Agent（默认）</option>
                      <option value="mount_runtime">组织群挂载专用</option>
                    </Select>
                    <p className="text-[11px] text-[#8e8e93]">创建后类型不可更改；组织群挂载专用凭证只能用于已分配的群助手运行时。</p>
                  </div>
                )}
                <Button type="submit" variant="dark" size="md" className="w-full" loading={busy === "mint"}>{busy === "mint" ? "生成中…" : "生成连接密钥"}</Button>
              </form>
            </Card>
            <Card className="p-4">
              <h3 className="text-[15px] font-semibold text-[#111112]">已创建的连接密钥</h3>
              <div className="mt-2 divide-y divide-black/[0.05]">
                {loading ? <div className="space-y-2 py-2"><Skeleton className="h-16 w-full rounded-xl" /><Skeleton className="h-16 w-full rounded-xl" /></div>
                  : tokens.length === 0 ? <p className="py-4 text-center text-xs text-[#8e8e93]">还没有创建连接密钥</p>
                  : tokens.map((t) => (
                    <div key={t.id} role="button" tabIndex={0} aria-pressed={selectedTokenId === t.id} onClick={() => selectToken(t)}
                      onKeyDown={(e) => { if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); selectToken(t); } }}
                      className={cn("ui-row cursor-pointer px-3 py-2.5 transition", selectedTokenId === t.id && "bg-[#0071e3]/[0.06]")}>
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate text-sm font-medium text-[#111112]">{t.name}</span>
                        {t.is_active ? (
                          <button type="button" title="吊销密钥" aria-label={`吊销密钥 ${t.name}`} onClick={(e) => { e.stopPropagation(); setConfirmRevoke(t); }} className="ui-press rounded-md p-1 text-[#8e8e93] transition hover:bg-red-50 hover:text-red-600"><Trash2 {...ICON_SM} /></button>
                        ) : <span className="ui-chip">已吊销</span>}
                      </div>
                      <div className="mt-1 flex items-center gap-2 text-[11px] text-[#8e8e93]">
                        <span className="flex items-center gap-1 whitespace-nowrap"><Bot className="h-3 w-3" strokeWidth={1.75} />{AGENT_TYPE_LABEL[t.agent_type] || t.agent_type}</span>
                        <span className="flex items-center gap-1 whitespace-nowrap"><ShieldCheck className="h-3 w-3" strokeWidth={1.75} />{t.grants.filter((g) => g.is_enabled).length} 项</span>
                      </div>
                      <div className="mt-0.5 flex items-center gap-1 whitespace-nowrap text-[11px] text-[#8e8e93]" title={formatLastUsed(t.last_used_at)}><Clock3 className="h-3 w-3" strokeWidth={1.75} />{formatLastUsed(t.last_used_at)}</div>
                    </div>
                  ))}
              </div>
            </Card>
            {showHeader && (
              <Card className="space-y-2 p-4">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="flex items-center gap-1.5 text-sm font-semibold text-[#111112]"><Plug className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} /> 开发者接入配置（MCP）</h3>
                  {copyBtn("json", mcpSnippet, "复制 JSON")}
                </div>
                <pre className="overflow-auto rounded-xl bg-slate-950 p-3 text-[11px] leading-relaxed text-slate-300">{mcpSnippet}</pre>
                <p className="text-[11px] text-[#8e8e93]">实时消息地址（SSE）：<code>{apiHost}/api/v1/events/stream</code></p>
              </Card>
            )}
          </div>
        )}
        {(showMatrix || showNotify) && (
          <div className={cn("space-y-5", mode === "all" ? (hidePersonal ? "lg:col-span-3" : "lg:col-span-2") : "")}>
            {showMatrix && (
              <div ref={matrixCardRef} id="web-delegation-matrix">
                <Card className={cn(mode === "scopes_only" ? "border-black/[0.06] bg-black/[0.02] p-4" : "p-5")}>
                  <div className="flex items-center justify-between gap-3 border-b border-black/[0.06] pb-2.5">
                    <div className="flex min-w-0 flex-1 items-center gap-1.5">
                      <h3 className="truncate whitespace-nowrap text-[15px] font-semibold text-[#111112]">{lockedTokenLabel ? `【${lockedTokenLabel}】全部权限` : "权限确认清单"}</h3>
                      <InfoTip label="当前选中连接密钥的授权范围；未勾选的一律关闭，保存后立即生效。与「我的助手」里的开关控制同一份权限；仅展示本企业已开通的能力。">当前选中连接密钥的授权范围；未勾选的一律关闭，保存后立即生效。与「我的助手」里的开关控制同一份权限；仅展示本企业已开通的能力。</InfoTip>
                    </div>
                    <Button variant="primary" size="sm" className="shrink-0" loading={busy === "delegate"} disabled={loading || !!loadError || !selectedTokenId} onClick={() => void handleSaveDelegation()}>我已确认并开放所选权限</Button>
                  </div>
                  {!loading && !loadError && selectedTokenId && <Input aria-label="筛选委托权限" className="ui-input-sm mt-2.5" value={scopeQuery} onChange={(e) => setScopeQuery(e.target.value)} placeholder="按关键词筛选权限（如：搜索、上传、审批、业务…）" />}
                  {loading ? <div className="mt-4 space-y-2">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-14 w-full rounded-xl" />)}</div>
                    : loadError ? <div className="py-8 text-center text-sm text-red-600">{loadError}</div>
                    : !selectedTokenId ? <div className="py-8 text-center text-sm text-[#8e8e93]">{lockedTokenId ? `当前账号无权直接管理【${lockedTokenLabel || "当前助手"}】的权限，请由该助手拥有者在网页上操作。` : "请先在左侧创建或选择一个连接密钥"}</div>
                    : scopeGroups.length === 0 ? <div className="py-6 text-center text-xs text-[#8e8e93]">没有匹配的权限项</div>
                    : (
                      <div className="mt-3 grid grid-cols-1 items-start gap-x-5 gap-y-3 xl:grid-cols-2">
                        {scopeColumns.map((column, colIdx) => (
                          <div key={colIdx} className="min-w-0 space-y-3">
                            {column.map((group) => (
                              <div key={group.key} className="min-w-0 space-y-1">
                                <div className="flex items-center gap-2"><span className="ui-group-label truncate">{group.title}</span><Badge tone={group.isBiz ? "indigo" : "gray"} className="shrink-0">{group.isBiz ? "业务模块" : "通用能力"}</Badge></div>
                                <div className="divide-y divide-black/[0.04]">
                                  {group.items.map((s) => {
                                    const checked = Boolean(draftScopes[s.scope_key]), ids = limits[s.scope_key];
                                    const drawerRangeLabel = ids ? (ids.length ? `已选 ${ids.length} 个` : "未选空间") : "全部可访问";
                                    return (
                                      <div key={s.scope_key} className={cn("ui-row flex items-center justify-between gap-2 px-2.5 py-1.5 transition", checked && "bg-[#0071e3]/[0.05]")}>
                                        <div className="flex min-w-0 flex-1 items-center gap-2">
                                          <Switch checked={checked} onChange={(next) => setDraftScopes({ ...draftScopes, [s.scope_key]: next })} label={s.label} />
                                          <span className="min-w-0 truncate whitespace-nowrap text-[12.5px] font-medium text-[#111112]" title={`${s.label}（${s.scope_key}）`}>{s.label}</span>
                                        </div>
                                        <div className="flex shrink-0 items-center gap-1.5">
                                          {checked && s.scope_key !== "drawer:create_collab" && !s.scope_key.startsWith("assistant:") && !s.scope_key.startsWith("biz:") && (
                                            <button type="button" onClick={() => setScopeDrawerEdit(s)} title={`空间范围：${drawerRangeLabel}`} aria-label={`设置「${s.label}」的空间范围，当前${drawerRangeLabel}`}
                                              className="ui-press inline-flex items-center gap-0.5 rounded-md bg-[#0071e3]/[0.08] px-1.5 py-0.5 text-[11px] text-[#0062c4] transition hover:bg-[#0071e3]/15">
                                              <FolderOpen className="h-3 w-3" strokeWidth={1.75} />{ids ? `${ids.length} 个` : "全部"}<ChevronRight className="h-3 w-3" strokeWidth={1.75} />
                                            </button>
                                          )}
                                          {s.scope_key === "drawer:create_collab" && checked && (
                                            <span className="ui-fade-in flex items-center gap-1 text-[11px] text-[#666668]"><Input type="number" aria-label="单次划拨上限（MiB）" step="any" value={maxCarveMb} onChange={(e) => setMaxCarveMb(e.target.value)} className="ui-input-sm w-[64px]" /><span>MiB</span></span>
                                          )}
                                          <Badge tone={RISK_TONE[s.risk] || "blue"} className="shrink-0">{RISK_LABEL[s.risk] || s.risk}</Badge>
                                        </div>
                                      </div>
                                    );
                                  })}
                                </div>
                              </div>
                            ))}
                          </div>
                        ))}
                      </div>
                    )}
                </Card>
              </div>
            )}
            {showNotify && (
              <>
                <Card className="space-y-4 p-5">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <h3 className="flex items-center gap-1.5 whitespace-nowrap text-[15px] font-semibold text-[#111112]"><Bell className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} /> 个人主动推送通道<InfoTip label="用于接收每日简报与重要提醒：可绑定飞书机器人、自定义接收地址或邮箱。">飞书 · 外部地址 · 邮箱</InfoTip></h3>
                    {mode === "notify" && <Button variant="primary" size="sm" loading={busy === "digest"} icon={<Send {...ICON_SM} />} onClick={() => void handleRunDigest()}>{busy === "digest" ? "正在发送…" : "发送今日简报"}</Button>}
                  </div>
                  <form onSubmit={handleAddEndpoint} className="grid grid-cols-1 gap-2 sm:grid-cols-4">
                    <Select value={epType} onChange={(e) => setEpType(e.target.value as typeof epType)} disabled={endpointBusy} className="ui-input-sm">
                      <option value="feishu_bot">飞书机器人（Webhook）</option><option value="webhook">自定义接收地址（Webhook）</option><option value="email">企业邮箱（SMTP）</option>
                    </Select>
                    {epType === "email" ? (
                      <><Input value={epSmtpHost} onChange={(e) => setEpSmtpHost(e.target.value)} disabled={endpointBusy} placeholder="SMTP 主机 (如 smtp.qq.com)" className="ui-input-sm" required /><Input value={epToEmail} onChange={(e) => setEpToEmail(e.target.value)} disabled={endpointBusy} placeholder="接收邮箱" className="ui-input-sm" required /></>
                    ) : (
                      <><Input value={epUrl} onChange={(e) => setEpUrl(e.target.value)} disabled={endpointBusy} placeholder="输入 HTTPS Webhook URL（公网地址）" className="ui-input-sm sm:col-span-2" required />{epType === "webhook" && <Input value={epSecret} onChange={(e) => setEpSecret(e.target.value)} disabled={endpointBusy} placeholder="可选 HMAC 密钥" className="ui-input-sm" />}</>
                    )}
                    <Button type="submit" variant="dark" loading={endpointBusy}>绑定通道</Button>
                  </form>
                  {endpoints.length > 0 && (
                    <div className="ui-fade-in divide-y divide-black/[0.05] text-sm">
                      {endpoints.map((ep) => (
                        <div key={ep.id} className="flex items-center justify-between gap-2 rounded-lg px-1 py-2 transition-colors hover:bg-black/[0.02]">
                          <span className="min-w-0 truncate">{endpointSummary(ep)}</span>
                          <Button variant="ghost" size="xs" className="shrink-0 text-red-500 hover:bg-red-50 hover:text-red-700" loading={busy === `del-ep-${ep.id}`} onClick={() => void handleDeleteEndpoint(ep.id)}>删除</Button>
                        </div>
                      ))}
                    </div>
                  )}
                  <div className="border-t border-black/[0.05] pt-3">
                    <div className="text-xs font-semibold text-[#666668]">最近推送记录（{deliveries.length}）</div>
                    <div className="mt-2 max-h-40 divide-y divide-black/[0.04] overflow-auto text-xs">
                      {loading ? <div className="space-y-2 py-2"><Skeleton className="h-4 w-3/4" /><Skeleton className="h-4 w-2/3" /></div>
                        : deliveries.length === 0 ? <p className="py-3 text-[#8e8e93]">暂无推送记录</p>
                        : deliveries.slice(0, 15).map((d) => (
                          <div key={d.id} className="flex items-center justify-between gap-2 py-1.5">
                            <div className="min-w-0 truncate pr-2"><span className="rounded-md bg-black/[0.05] px-1.5 py-0.5 text-[11px]">{CHANNEL_LABEL[d.channel] || "站内消息"}</span><span className="ml-2 font-medium text-[#333336]">{String(d.payload_json?.summary || "新消息")}</span></div>
                            <Badge tone={deliveryStatusTone(d.delivery_status)} className="shrink-0 text-[11px]">{deliveryStatusLabel(d.delivery_status)}</Badge>
                          </div>
                        ))}
                    </div>
                  </div>
                </Card>
                <Card className="p-5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h4 className="flex items-center gap-1.5 whitespace-nowrap text-sm font-semibold text-[#111112]"><ShieldAlert className="h-4 w-4 text-amber-600" strokeWidth={1.75} /> 代操作与拦截记录<InfoTip label="仅记录通过连接密钥代你发起的调用与被拦截的动作，不含你在网页上的手动操作；完整记录在管理后台查看。">仅代理视角</InfoTip></h4>
                    <div className="flex items-center gap-1">
                      {ACTIVITY_FILTERS.map(([k, label]) => (
                        <button key={k} type="button" onClick={() => setActivityFilter(k)} className={cn("ui-chip ui-press border transition", activityFilter === k ? "border-[#0071e3]/30 bg-[#0071e3]/10 text-[#0062c4]" : "border-transparent hover:bg-black/[0.06]")}>{label}</button>
                      ))}
                    </div>
                  </div>
                  <div className="mt-3 max-h-48 divide-y divide-black/[0.04] overflow-auto text-xs">
                    {loading ? <div className="space-y-2 py-2"><Skeleton className="h-4 w-3/4" /><Skeleton className="h-4 w-1/2" /></div>
                      : visibleActivity.length === 0 ? <p className="py-4 text-[#8e8e93]">{activity.length === 0 ? "暂无代操作记录" : "当前筛选条件下暂无记录"}</p>
                      : visibleActivity.map((item) => (
                        <div key={item.id} className="flex items-center justify-between gap-2 py-2">
                          <div className="flex min-w-0 items-center gap-2">
                            {item.result !== "success" && <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-red-500" strokeWidth={1.75} />}
                            <span className="truncate text-[11px] font-medium text-[#333336]">{item.action}</span>
                            <span className="shrink-0 text-[11px] text-[#8e8e93]">（{AUTH_MODE_LABEL[item.auth_mode] || "其他操作"}）</span>
                          </div>
                          <div className="flex shrink-0 items-center gap-2">
                            <Badge tone={item.result === "success" ? "green" : "red"} className="text-[11px]">{item.result === "success" ? "成功" : "已拦截"}</Badge>
                            <span className="text-[11px] text-[#8e8e93]">{new Date(item.occurred_at).toLocaleString()}</span>
                          </div>
                        </div>
                      ))}
                  </div>
                </Card>
              </>
            )}
          </div>
        )}
      </div>
      {scopeDrawerEdit && (() => {
        const key = scopeDrawerEdit.scope_key, ids = limits[key];
        const updateIds = (value?: string[]) => setLimits((prev) => ({ ...prev, [key]: value }));
        const drawerOptions = ids ? [...drawers, ...ids.filter((id) => !drawers.some((d) => d.id === id)).map((id) => ({ id, name: `暂不可访问 · ${id.slice(0, 8)}` }))] : drawers;
        return (
          <Modal label={`设置「${scopeDrawerEdit.label}」的空间范围`} className="ui-modal-panel max-h-[88vh] max-w-[560px] overflow-y-auto p-5" onClose={() => setScopeDrawerEdit(null)}>
            <h4 className="flex items-center gap-1.5 whitespace-nowrap text-base font-semibold text-[#111112]"><span className="min-w-0 truncate">{scopeDrawerEdit.label}</span> · 可访问空间<InfoTip label="只对当前正在编辑的连接密钥生效；点下方「完成」返回清单，再点保存才会真正生效。">先完成，再保存</InfoTip></h4>
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <Select aria-label={`${scopeDrawerEdit.label}的空间范围`} className="ui-input-sm max-w-xs" value={ids ? "limited" : "all"} onChange={(e) => updateIds(e.target.value === "all" ? undefined : [])}>
                <option value="all">全部可访问空间</option><option value="limited">仅选中的空间</option>
              </Select>
              {ids && <span className="text-xs text-[#8e8e93]">已选 {ids.filter((id) => drawers.some((d) => d.id === id)).length} 个</span>}
            </div>
            {ids && (
              <div className="mt-3 grid max-h-[46vh] grid-cols-1 gap-1.5 overflow-y-auto pr-1 sm:grid-cols-2">
                {drawerOptions.map((d) => (
                  <div key={d.id} className="flex items-center justify-between gap-2 rounded-lg bg-black/[0.025] px-2.5 py-2">
                    <span className="truncate text-sm text-[#333336]">{d.name}</span>
                    <Switch size="sm" checked={ids.includes(d.id)} label={`授权访问 ${d.name}`} onChange={(next) => updateIds(next ? [...ids, d.id] : ids.filter((id) => id !== d.id))} />
                  </div>
                ))}
              </div>
            )}
            <div className="mt-4 flex justify-end"><Button variant="primary" size="sm" onClick={() => setScopeDrawerEdit(null)}>完成</Button></div>
          </Modal>
        );
      })()}
      {confirmRevoke && (
        <Modal label="确认吊销连接密钥" className="max-h-[90vh] max-w-sm overflow-y-auto p-6" onClose={() => { if (busy !== `revoke-${confirmRevoke.id}`) setConfirmRevoke(null); }}>
          <div className="flex items-start gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-red-50 text-red-600"><Trash2 className="h-4 w-4" strokeWidth={1.75} /></div>
            <div>
              <h4 className="text-base font-semibold text-[#111112]">吊销【{confirmRevoke.name}】？</h4>
              <p className="mt-1 text-xs leading-relaxed text-[#666668]">吊销后该助手将立刻无法访问任何公司资料或代办操作，且该密钥不可恢复，需要重新创建并重新勾选授权。</p>
            </div>
          </div>
          <div className="mt-5 flex justify-end gap-2">
            <Button variant="outline" disabled={busy === `revoke-${confirmRevoke.id}`} onClick={() => setConfirmRevoke(null)}>取消</Button>
            <Button variant="danger" loading={busy === `revoke-${confirmRevoke.id}`} onClick={() => void handleRevokeConfirm()}>确认吊销</Button>
          </div>
        </Modal>
      )}
    </div>
  );
}
