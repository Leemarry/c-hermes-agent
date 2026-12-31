"use client";
import React, { useEffect, useRef, useState } from "react";
import { AlertTriangle, Bell, Check, Copy, KeyRound, Plug, Send, ShieldAlert, Trash2 } from "lucide-react";
import { AiMark, Badge, Button, Card, Input, Modal, Select, Skeleton, cn, copyToClipboard, useBusy, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import type { AgentScope, AgentTokenInfo, Drawer, AuditEntry, EventDeliveryItem, NotificationEndpoint } from "@/lib/types";
import { IdentityLinkCard } from "@/components/IdentityLinkCard";
import { NotificationPreferencesCard } from "@/components/NotificationPreferencesCard";
import { deliveryStatusLabel, deliveryStatusTone, endpointSummary } from "@/components/notificationCenterLogic";
import { confirmedGrants, drawerLimits, scopeAvailable, type DrawerLimits } from "./grantLogic";
interface Props {
  token: string; mode?: "all" | "scopes_only" | "tokens" | "notify"; lockedTokenId?: string | null; lockedTokenLabel?: string;
  focusMatrixNonce?: number; onGrantsSaved?: () => void;
}
const RISK_LABEL: Record<string, string> = { low: "低风险", medium: "中风险", high: "高风险", critical: "极高危" };
const RISK_TONE: Record<string, string> = { low: "green", medium: "blue", high: "amber", critical: "red" };
const AGENT_TYPE_LABEL: Record<string, string> = { hermes: "Hermes Agent", muse: "外部 Agent", custom: "自定义 Agent" };
const ACTIVITY_FILTERS = [["all", "全部"], ["success", "成功"], ["denied", "已拦截/失败"]] as const;
function scopeGroupMeta(scopeKey: string): { key: string; title: string; isBiz: boolean } {
  if (scopeKey.startsWith("biz:")) {
    const modId = scopeKey.split(":")[1] || "biz";
    return { key: `biz:${modId}`, title: `已启用业务模块 · ${modId}（仅本企业已开通生效）`, isBiz: true };
  }
  if (scopeKey.startsWith("governance:")) return { key: "governance", title: "底座通用 · 监管与审批", isBiz: false };
  if (scopeKey.startsWith("drawer:") || scopeKey.startsWith("access:") || scopeKey.startsWith("member:"))
    return { key: "collab", title: "底座通用 · 抽屉与协同空间", isBiz: false };
  if (scopeKey.startsWith("assistant:")) return { key: "assistant", title: "底座通用 · 助手自身能力", isBiz: false };
  return { key: "knowledge", title: "底座通用 · 知识检索与文件", isBiz: false };
}
function formatLastUsed(value: string | null): string {
  if (!value) return "从未调用";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", { hour12: false });
}
export function AgentsConsole({ token, mode = "all", lockedTokenId = null, lockedTokenLabel, focusMatrixNonce = 0, onGrantsSaved }: Props) {
  const toast = useToast();
  const { busy, run: runBusy } = useBusy();
  const matrixCardRef = useRef<HTMLDivElement | null>(null);
  const generation = useRef(0);
  const copiedTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [scopeQuery, setScopeQuery] = useState("");
  const [activityFilter, setActivityFilter] = useState<"all" | "success" | "denied">("all");
  const [scopes, setScopes] = useState<AgentScope[]>([]);
  const [tokens, setTokens] = useState<AgentTokenInfo[]>([]);
  const [activity, setActivity] = useState<AuditEntry[]>([]);
  const [endpoints, setEndpoints] = useState<NotificationEndpoint[]>([]);
  const [deliveries, setDeliveries] = useState<EventDeliveryItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [newName, setNewName] = useState("我的个人 AI 助手");
  const [newType, setNewType] = useState<"hermes" | "muse" | "custom">("hermes");
  const [mintedToken, setMintedToken] = useState<string | null>(null);
  const [selectedTokenId, setSelectedTokenId] = useState<string | null>(null);
  const [draftScopes, setDraftScopes] = useState<Record<string, boolean>>({});
  const [drawers, setDrawers] = useState<Drawer[]>([]);
  const [limits, setLimits] = useState<DrawerLimits>({});
  const [maxCarveMb, setMaxCarveMb] = useState("1024");
  const [copied, setCopied] = useState<"token" | "json" | null>(null);
  const [confirmRevoke, setConfirmRevoke] = useState<AgentTokenInfo | null>(null);
  const [epType, setEpType] = useState<"feishu_bot" | "webhook" | "email">("feishu_bot");
  const [epUrl, setEpUrl] = useState("");
  const [epSecret, setEpSecret] = useState("");
  const [epSmtpHost, setEpSmtpHost] = useState("");
  const [epToEmail, setEpToEmail] = useState("");
  const selectToken = (tok: AgentTokenInfo) => {
    setSelectedTokenId(tok.id);
    setDraftScopes(Object.fromEntries(tok.grants.map((g) => [g.scope_key, g.is_enabled])));
    setLimits(drawerLimits(tok.grants));
    const maxBytes = tok.grants.find((g) => g.scope_key === "drawer:create_collab")?.constraint_json?.max_carve_bytes;
    setMaxCarveMb(typeof maxBytes === "number" ? String(maxBytes / 1048576) : "1024");
  };
  const loadAll = async (preferId?: string | null) => {
    const request = ++generation.current;
    const needTokens = mode !== "notify", needMatrix = mode === "all" || mode === "scopes_only";
    const needActivity = mode === "all", needNotify = mode === "all" || mode === "notify";
    const [sc, tks, act, eps, dels, folders, caps] = await Promise.all([
      needMatrix ? api.listAgentScopes(token) : Promise.resolve({ scopes: [] }),
      needTokens ? api.listAgentTokens(token) : Promise.resolve([]),
      needActivity ? api.listAgentActivity(token) : Promise.resolve([]),
      needNotify ? api.listNotificationEndpoints(token) : Promise.resolve([]),
      needNotify ? api.listDeliveries(token) : Promise.resolve([]),
      needMatrix ? api.listDrawers(token) : Promise.resolve({ accessible: [] }),
      needMatrix ? api.systemCapabilities(token) : null,
    ]);
    if (request !== generation.current) return;
    setDrawers(folders.accessible); setLoadError(null);
    if (needMatrix) setScopes(sc.scopes.filter((s) => scopeAvailable(s.scope_key, caps?.assistant_features)));
    if (needTokens) setTokens(tks);
    if (needActivity) setActivity(act); if (needNotify) { setEndpoints(eps); setDeliveries(dels); }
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
      catch (err) { if (!cancelled) { const msg = (err as Error).message || "加载 AI 授权台失败"; setLoadError(msg); toast.error(msg); } }
      finally { if (!cancelled) setLoading(false); }
    })();
    return () => { cancelled = true; generation.current++; if (copiedTimerRef.current) clearTimeout(copiedTimerRef.current); };
  }, [lockedTokenId, mode, token]);
  useEffect(() => { if (focusMatrixNonce > 0) matrixCardRef.current?.scrollIntoView({ behavior: "smooth", block: "start" }); }, [focusMatrixNonce]);
  const handleCopy = async (kind: "token" | "json", text: string) => {
    if (!(await copyToClipboard(text))) return toast.error("复制失败，请手动选中文本复制");
    setCopied(kind);
    if (copiedTimerRef.current) clearTimeout(copiedTimerRef.current);
    copiedTimerRef.current = setTimeout(() => setCopied(null), 1800);
  };
  const handleMint = (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim()) return toast.info("请先填写 Agent 凭证名称");
    void runBusy("mint", async () => {
      const res = await api.createAgentToken(token, newName.trim(), newType);
      setMintedToken(res.raw_token);
      toast.success(`已生成凭证【${res.name}】，请在下方勾选并确认开放给 AI 的权限`); await loadAll(res.id);
    });
  };
  const handleSaveDelegation = () => {
    if (!selectedTokenId) return;
    void runBusy("delegate", async () => {
      const current = tokens.find((t) => t.id === selectedTokenId);
      if (!current?.is_active || (lockedTokenId && selectedTokenId !== lockedTokenId)) return;
      const grants = confirmedGrants(scopes, current.grants, draftScopes, limits, maxCarveMb);
      await api.updateTokenDelegations(token, selectedTokenId, grants);
      toast.success("Web 授权配置已确认生效！您的 AI Agent 现已在勾选范围内获准代为执行与审批");
      await loadAll(selectedTokenId);
      onGrantsSaved?.();
    });
  };
  const handleRevokeConfirm = () => {
    if (!confirmRevoke) return;
    const target = confirmRevoke;
    void runBusy(`revoke-${target.id}`, async () => {
      await api.revokeAgentToken(token, target.id);
      setConfirmRevoke(null);
      toast.success(`已吊销凭证【${target.name}】，该 Agent 将立即无法访问任何资料`);
      await loadAll(null);
    });
  };
  const handleAddEndpoint = (e: React.FormEvent) => {
    e.preventDefault();
    const cfg = epType === "feishu_bot" ? { webhook_url: epUrl }
      : epType === "webhook" ? { url: epUrl, secret: epSecret }
        : { smtp_host: epSmtpHost, smtp_port: 587, to_email: epToEmail, use_tls: true };
    void runBusy("endpoint", async () => {
      await api.createNotificationEndpoint(token, epType, cfg);
      setEpUrl(""); setEpSecret(""); setEpToEmail("");
      toast.success("主动通知通道已绑定成功");
      await loadAll(selectedTokenId);
    });
  };
  const handleDeleteEndpoint = (epId: string) =>
    runBusy(`del-ep-${epId}`, async () => {
      await api.deleteNotificationEndpoint(token, epId);
      toast.success("已删除该通知通道"); await loadAll(selectedTokenId);
    });
  const handleRunDigest = () =>
    runBusy("digest", async () => {
      const res = await api.runDigest(token);
      toast.success(`已触发主动简报推送：${res.summary.slice(0, 110)}`); await loadAll(selectedTokenId);
    });
  const apiHost = typeof window !== "undefined" ? window.location.origin : "";
  const mcpSnippet = JSON.stringify({
    mcpServers: { "company-drawer-hub": { transport: "streamable-http", url: `${apiHost}/api/v1/mcp`, headers: { Authorization: `Bearer ${mintedToken || "<你的_dh_ag_token>"}` } } },
  }, null, 2);
  const endpointBusy = busy === "endpoint";
  const showHeader = mode === "all", showTokens = mode === "all" || mode === "tokens", showMcpCard = showHeader;
  const showMatrix = mode === "all" || mode === "scopes_only", showNotify = mode === "all" || mode === "notify";
  const normalizedQuery = scopeQuery.trim().toLowerCase();
  const filteredScopes = normalizedQuery ? scopes.filter((s) => s.label.toLowerCase().includes(normalizedQuery) || s.scope_key.toLowerCase().includes(normalizedQuery)) : scopes;
  const scopeGroups: Array<{ key: string; title: string; isBiz: boolean; items: AgentScope[] }> = [];
  for (const s of filteredScopes) {
    const meta = scopeGroupMeta(s.scope_key);
    let bucket = scopeGroups.find((item) => item.key === meta.key);
    if (!bucket) { bucket = { ...meta, items: [] }; scopeGroups.push(bucket); }
    bucket.items.push(s);
  }
  const visibleActivity = activity.filter((item) => (activityFilter === "all" ? true : activityFilter === "success" ? item.result === "success" : item.result !== "success"));
  return (
    <div className="ui-fade-in space-y-5">
      {showHeader && (
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <h2 className="ui-title flex items-center gap-2"><AiMark className="h-4 w-4 text-[#0071e3]" /> AI Agent 开放连接与 Web 显式授权台</h2>
            <p className="ui-subtitle mt-1.5 max-w-3xl text-xs">这里管理<strong>你本人签发给外部或托管 AI 助手的代操作授权</strong>（不会修改企业角色菜单或他人权限）。新凭证默认处于<span className="font-semibold text-red-600"> 默认全部关闭</span>状态；仅当你在此页面手动勾选并点击确认后，对应凭证才可代你查资料、建协同空间或审批；随时取消勾选保存或吊销凭证即可立刻撤回。</p>
          </div>
          <Button variant="primary" size="md" loading={busy === "digest"} icon={<Send className="h-4 w-4" strokeWidth={1.75} />} onClick={() => void handleRunDigest()}>{busy === "digest" ? "正在推送…" : "触发 24h 主动简报推送"}</Button>
        </div>
      )}
      {showTokens && mintedToken && (
        <div className="ui-slide-up rounded-2xl border border-amber-300 bg-amber-50 p-4 text-sm">
          <div className="font-semibold text-amber-900">请立即复制保存您的独立 Agent Token（仅展示一次）：</div>
          <div className="mt-2 flex items-center gap-2">
            <code className="flex-1 break-all rounded-lg border border-amber-200 bg-white px-3 py-2 font-mono text-xs text-[#111112]">{mintedToken}</code>
            <Button variant="outline" className="border-amber-300 bg-amber-600 text-white hover:border-amber-400 hover:bg-amber-700" icon={copied === "token" ? <Check className="h-3.5 w-3.5" strokeWidth={1.75} /> : <Copy className="h-3.5 w-3.5" strokeWidth={1.75} />} onClick={() => void handleCopy("token", mintedToken)}>{copied === "token" ? "已复制" : "复制"}</Button>
          </div>
        </div>
      )}
      {showNotify && <IdentityLinkCard token={token} />}
      {showNotify && <NotificationPreferencesCard token={token} />}
      <div className={cn("grid grid-cols-1 gap-5", mode === "all" ? "lg:grid-cols-3" : showTokens ? "lg:grid-cols-2" : "")}>
        {showTokens && (
          <div className={cn(mode === "tokens" ? "grid grid-cols-1 gap-5 lg:col-span-2 lg:grid-cols-2" : "space-y-4")}>
            <Card className="p-4">
              <form onSubmit={handleMint} className="space-y-3">
                <h3 className="flex items-center gap-1.5 text-[15px] font-semibold text-[#111112]"><KeyRound className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} /> 签发外部独立 Token</h3>
                <p className="text-xs text-[#666668]">用于员工自己的外部 Agent，或从模板复制出来的独立助手，避免共用同一把密钥。</p>
                <Input value={newName} onChange={(e) => setNewName(e.target.value)} disabled={busy === "mint"} placeholder="例如：张三的项目经理助手" />
                <Select value={newType} onChange={(e) => setNewType(e.target.value as typeof newType)} disabled={busy === "mint"}>
                  <option value="hermes">Hermes Agent</option><option value="muse">外部 Agent</option><option value="custom">其他兼容 MCP / REST Agent</option>
                </Select>
                <Button type="submit" variant="dark" size="md" className="w-full" loading={busy === "mint"}>{busy === "mint" ? "生成中…" : "生成独立 Token"}</Button>
              </form>
            </Card>
            <Card className="p-4">
              <h3 className="text-[15px] font-semibold text-[#111112]">已签发的 Agent 凭证</h3>
              <div className="mt-2 divide-y divide-black/[0.05]">
                {loading ? (
                  <div className="space-y-2 py-2"><Skeleton className="h-16 w-full rounded-xl" /><Skeleton className="h-16 w-full rounded-xl" /></div>
                ) : tokens.length === 0 ? (
                  <p className="py-4 text-center text-xs text-[#8e8e93]">尚未创建任何 Agent Token</p>
                ) : (
                  tokens.map((t) => {
                    const active = selectedTokenId === t.id;
                    return (
                      <div key={t.id} role="button" tabIndex={0} aria-pressed={active} onClick={() => selectToken(t)}
                        onKeyDown={(e) => { if (e.target !== e.currentTarget) return; if (e.key === "Enter" || e.key === " ") { e.preventDefault(); selectToken(t); } }}
                        className={cn("ui-row cursor-pointer px-3 py-2.5 transition", active && "bg-[#0071e3]/[0.06]")}>
                        <div className="flex items-center justify-between gap-2">
                          <span className="truncate text-sm font-medium text-[#111112]">{t.name}</span>
                          {t.is_active ? (
                            <button type="button" title="吊销 Token" aria-label={`吊销凭证 ${t.name}`} onClick={(e) => { e.stopPropagation(); setConfirmRevoke(t); }}
                              className="ui-press rounded-md p-1 text-[#8e8e93] transition hover:bg-red-50 hover:text-red-600"><Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} /></button>
                          ) : <span className="ui-chip">已吊销</span>}
                        </div>
                        <div className="mt-1 text-[11px] text-[#8e8e93]">类型：{AGENT_TYPE_LABEL[t.agent_type] || t.agent_type} · 最近调用：{formatLastUsed(t.last_used_at)} · 已开放 {t.grants.filter((g) => g.is_enabled).length} 项能力</div>
                      </div>
                    );
                  })
                )}
              </div>
            </Card>
            {showMcpCard && (
              <Card className="space-y-2 p-4">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="flex items-center gap-1.5 text-sm font-semibold text-[#111112]"><Plug className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} /> MCP Server 一键接入配置</h3>
                  <Button variant="ghost" size="xs" icon={copied === "json" ? <Check className="h-3.5 w-3.5" strokeWidth={1.75} /> : <Copy className="h-3.5 w-3.5" strokeWidth={1.75} />} onClick={() => void handleCopy("json", mcpSnippet)}>{copied === "json" ? "已复制" : "复制 JSON"}</Button>
                </div>
                <pre className="overflow-auto rounded-xl bg-slate-950 p-3 text-[11px] leading-relaxed text-slate-300">{mcpSnippet}</pre>
                <p className="text-[11px] text-[#8e8e93]">SSE 实时订阅端点：<code>{apiHost}/api/v1/events/stream</code>（配套技能文档见仓库 <code>agent-kit/SKILL.md</code> 与 <code>sse_bridge.py</code>）</p>
              </Card>
            )}
          </div>
        )}
        {(showMatrix || showNotify) && (
          <div className={cn("space-y-5", mode === "all" ? "lg:col-span-2" : "")}>
            {showMatrix && (
              <div ref={matrixCardRef} id="web-delegation-matrix">
                <Card className={cn(mode === "scopes_only" ? "border-black/[0.06] bg-black/[0.02] p-4" : "p-5")}>
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-black/[0.06] pb-3">
                    <div>
                      <h3 className="text-[15px] font-semibold text-[#111112]">{lockedTokenLabel ? `【${lockedTokenLabel}】全部细粒度权限（同一把凭证）` : "Web 权限确认矩阵（必须手动勾选开放）"}</h3>
                      <p className="mt-1 text-xs text-[#8e8e93]">主体：当前选中凭证（个人级委托）· 与「我的助手」白话卡片控制同一份权限；通用底座能力与业务模块权限已分开呈现，未勾选的一律关闭。</p>
                    </div>
                    <Button variant="primary" size="md" loading={busy === "delegate"} disabled={loading || !!loadError || !selectedTokenId} onClick={() => void handleSaveDelegation()}>我已确认并开放所选权限</Button>
                  </div>
                  {!loading && !loadError && selectedTokenId && (
                    <Input aria-label="筛选委托权限" className="ui-input-sm mt-3" value={scopeQuery} onChange={(e) => setScopeQuery(e.target.value)} placeholder="按关键词筛选权限（如：搜索、上传、审批、业务…）" />
                  )}
                  {loading ? (
                    <div className="mt-4 space-y-2">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-14 w-full rounded-xl" />)}</div>
                  ) : loadError ? (
                    <div className="py-8 text-center text-sm text-red-600">{loadError}</div>
                  ) : !selectedTokenId ? (
                    <div className="py-8 text-center text-sm text-[#8e8e93]">{lockedTokenId ? `当前账号无权直接管理【${lockedTokenLabel || "当前助手"}】的细粒度凭证，请由该助手拥有者在 Web 页面操作。` : "请先在左侧新建或选择一个 Agent Token"}</div>
                  ) : scopeGroups.length === 0 ? (
                    <div className="py-6 text-center text-xs text-[#8e8e93]">没有匹配的权限项</div>
                  ) : (
                    <div className="mt-4 space-y-4">
                      {scopeGroups.map((group) => (
                        <div key={group.key} className="space-y-1">
                          <div className="flex items-center gap-2"><span className="ui-group-label">{group.title}</span><Badge tone={group.isBiz ? "indigo" : "gray"}>{group.isBiz ? "业务模块" : "通用底座"}</Badge></div>
                          <div className="divide-y divide-black/[0.04]">
                            {group.items.map((s) => {
                              const checked = Boolean(draftScopes[s.scope_key]);
                              const ids = limits[s.scope_key];
                              const updateIds = (value?: string[]) => setLimits((prev) => ({ ...prev, [s.scope_key]: value }));
                              return (
                                <div key={s.scope_key} className={cn("ui-row flex items-start justify-between gap-3 px-3 py-2.5 transition", checked && "bg-[#0071e3]/[0.05]")}>
                                  <div className="flex min-w-0 items-start gap-3">
                                    <input type="checkbox" id={"scope-" + s.scope_key} checked={checked} onChange={(e) => setDraftScopes({ ...draftScopes, [s.scope_key]: e.target.checked })} className="mt-1 h-4 w-4 shrink-0 accent-[#0071e3]" />
                                    <div className="min-w-0">
                                      <div className="flex flex-wrap items-center gap-2">
                                        <label className="cursor-pointer text-sm font-medium text-[#111112]" htmlFor={"scope-" + s.scope_key}>{s.label}</label>
                                        <span className="font-mono text-[11px] text-[#8e8e93]">{s.scope_key}</span>
                                      </div>
                                      {checked && s.scope_key !== "drawer:create_collab" && !s.scope_key.startsWith("assistant:") && !s.scope_key.startsWith("biz:") && (
                                        <div className="mt-2 space-y-2 text-xs text-[#666668]">
                                          <Select aria-label={s.label + "的抽屉范围"} className="ui-input-sm max-w-xs" value={ids ? "limited" : "all"} onChange={(e) => updateIds(e.target.value === "all" ? undefined : [])}>
                                            <option value="all">全部可访问抽屉</option><option value="limited">仅勾选的抽屉</option>
                                          </Select>
                                          {ids && (
                                            <div className="flex flex-wrap gap-3">
                                              {[...drawers, ...ids.filter((id) => !drawers.some((d) => d.id === id)).map((id) => ({ id, name: "暂不可访问 · " + id.slice(0, 8) }))].map((d) => (
                                                <label key={d.id} className="flex cursor-pointer items-center gap-1">
                                                  <input type="checkbox" checked={ids.includes(d.id)} onChange={(e) => updateIds(e.target.checked ? [...ids, d.id] : ids.filter((id) => id !== d.id))} />
                                                  {d.name}
                                                </label>
                                              ))}
                                            </div>
                                          )}
                                        </div>
                                      )}
                                      {s.scope_key === "drawer:create_collab" && checked && (
                                        <div className="ui-fade-in mt-2 flex items-center gap-2 text-xs text-[#666668]">
                                          <span>单次划拨配额上限（MiB）</span>
                                          <Input type="number" aria-label="单次划拨上限（MiB）" step="any" value={maxCarveMb} onChange={(e) => setMaxCarveMb(e.target.value)} className="ui-input-sm w-24" />
                                        </div>
                                      )}
                                    </div>
                                  </div>
                                  <Badge tone={RISK_TONE[s.risk] || "blue"} className="shrink-0">{RISK_LABEL[s.risk] || s.risk}</Badge>
                                </div>
                              );
                            })}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </Card>
              </div>
            )}
            {showNotify && (
              <Card className="space-y-4 p-5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <h3 className="flex items-center gap-1.5 text-[15px] font-semibold text-[#111112]"><Bell className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} /> 个人主动推送通道（Agent 回调 / 飞书机器人 / 邮箱）</h3>
                  {mode === "notify" && (
                    <Button variant="primary" size="sm" loading={busy === "digest"} icon={<Send className="h-3.5 w-3.5" strokeWidth={1.75} />} onClick={() => void handleRunDigest()}>{busy === "digest" ? "正在推送…" : "触发 24h 主动简报推送"}</Button>
                  )}
                </div>
                <form onSubmit={handleAddEndpoint} className="grid grid-cols-1 gap-2 sm:grid-cols-4">
                  <Select value={epType} onChange={(e) => setEpType(e.target.value as typeof epType)} disabled={endpointBusy} className="ui-input-sm">
                    <option value="feishu_bot">飞书机器人 Webhook</option><option value="webhook">自定义 Agent Webhook</option><option value="email">企业邮箱 SMTP</option>
                  </Select>
                  {epType === "email" ? (<>
                    <Input value={epSmtpHost} onChange={(e) => setEpSmtpHost(e.target.value)} disabled={endpointBusy} placeholder="SMTP 主机 (如 smtp.qq.com)" className="ui-input-sm" required />
                    <Input value={epToEmail} onChange={(e) => setEpToEmail(e.target.value)} disabled={endpointBusy} placeholder="接收邮箱" className="ui-input-sm" required />
                  </>) : (<>
                    <Input value={epUrl} onChange={(e) => setEpUrl(e.target.value)} disabled={endpointBusy} placeholder="输入 HTTPS Webhook URL（公网地址）" className="ui-input-sm sm:col-span-2" required />
                    {epType === "webhook" && <Input value={epSecret} onChange={(e) => setEpSecret(e.target.value)} disabled={endpointBusy} placeholder="可选 HMAC 密钥" className="ui-input-sm" />}
                  </>)}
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
                  <div className="text-xs font-semibold text-[#666668]">最近主动事件触达日志 ({deliveries.length})</div>
                  <div className="mt-2 max-h-40 divide-y divide-black/[0.04] overflow-auto text-xs">
                    {loading ? (
                      <div className="space-y-2 py-2"><Skeleton className="h-4 w-3/4" /><Skeleton className="h-4 w-2/3" /></div>
                    ) : deliveries.length === 0 ? (
                      <p className="py-3 text-[#8e8e93]">暂无事件触达记录</p>
                    ) : (
                      deliveries.slice(0, 15).map((d) => (
                        <div key={d.id} className="flex items-center justify-between gap-2 py-1.5">
                          <div className="min-w-0 truncate pr-2"><span className="rounded-md bg-black/[0.05] px-1.5 py-0.5 font-mono text-[11px]">{d.channel}</span><span className="ml-2 font-medium text-[#333336]">{String(d.payload_json?.summary || d.event_type)}</span></div>
                          <Badge tone={deliveryStatusTone(d.delivery_status)} className="shrink-0 text-[11px]">{deliveryStatusLabel(d.delivery_status)}</Badge>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              </Card>
            )}
            {showNotify && (
              <Card className="p-5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h4 className="flex items-center gap-1.5 text-sm font-semibold text-[#111112]"><ShieldAlert className="h-4 w-4 text-amber-600" strokeWidth={1.75} /> 我的 AI Agent 代操作与拦截记录（仅代理凭证视角）</h4>
                    <p className="mt-1 text-xs text-[#8e8e93]">仅记录通过 Agent Token 代你发起的调用与被拦截动作（不含你在网页手动操作；全量本人+代理记录请看「审计与血缘」，单助手配置变动请看「我的助手 → 白盒工位」）。</p>
                  </div>
                  <div className="flex items-center gap-1">
                    {ACTIVITY_FILTERS.map(([k, label]) => (
                      <button key={k} type="button" onClick={() => setActivityFilter(k)} className={cn("ui-chip ui-press border transition", activityFilter === k ? "border-[#0071e3]/30 bg-[#0071e3]/10 text-[#0062c4]" : "border-transparent hover:bg-black/[0.06]")}>{label}</button>
                    ))}
                  </div>
                </div>
                <div className="mt-3 max-h-48 divide-y divide-black/[0.04] overflow-auto text-xs">
                  {loading ? (
                    <div className="space-y-2 py-2"><Skeleton className="h-4 w-3/4" /><Skeleton className="h-4 w-1/2" /></div>
                  ) : visibleActivity.length === 0 ? (
                    <p className="py-4 text-[#8e8e93]">{activity.length === 0 ? "暂无外部或代理 AI 的代操作记录（仅在 AI 持 Token 代你执行或被拦截时产生记录）。" : "当前筛选条件下暂无记录。"}</p>
                  ) : (
                    visibleActivity.map((item) => (
                      <div key={item.id} className="flex items-center justify-between gap-2 py-2">
                        <div className="flex min-w-0 items-center gap-2">
                          {item.result !== "success" && <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-red-500" strokeWidth={1.75} />}
                          <span className="truncate font-mono text-[11px] font-medium text-[#333336]">{item.action}</span>
                          <span className="shrink-0 text-[11px] text-[#8e8e93]">({item.auth_mode})</span>
                        </div>
                        <div className="flex shrink-0 items-center gap-2">
                          <Badge tone={item.result === "success" ? "green" : "red"} className="text-[11px]">{item.result}</Badge>
                          <span className="text-[11px] text-[#8e8e93]">{new Date(item.occurred_at).toLocaleString()}</span>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </Card>
            )}
          </div>
        )}
      </div>
      {confirmRevoke && (
        <Modal label="确认吊销 Agent 凭证" className="max-h-[90vh] max-w-sm overflow-y-auto p-6" onClose={() => { if (busy !== `revoke-${confirmRevoke.id}`) setConfirmRevoke(null); }}>
          <div className="flex items-start gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-red-50 text-red-600"><Trash2 className="h-4 w-4" strokeWidth={1.75} /></div>
            <div>
              <h4 className="text-base font-semibold text-[#111112]">吊销【{confirmRevoke.name}】？</h4>
              <p className="mt-1 text-xs leading-relaxed text-[#666668]">吊销后该 AI Agent 将立刻无法访问任何公司资料与代办操作，且该 Token 不可恢复，需要重新生成并重新勾选授权。</p>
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
