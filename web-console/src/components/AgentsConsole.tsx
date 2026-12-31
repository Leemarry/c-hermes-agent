"use client";
import React, { useEffect, useRef, useState } from "react";
import { AlertTriangle, Bell, Bot, Check, Copy, KeyRound, Plug, Send, ShieldAlert, Trash2 } from "lucide-react";
import {
  Badge,
  Button,
  Card,
  Input,
  Modal,
  Select,
  Skeleton,
  cn,
  copyToClipboard,
  useBusy,
  useToast,
} from "@/components/ui";
import { api } from "@/lib/api";
import type { AgentScope, AgentTokenInfo, Drawer, AuditEntry, EventDeliveryItem, NotificationEndpoint } from "@/lib/types";
import { IdentityLinkCard } from "@/components/IdentityLinkCard";
import { NotificationPreferencesCard } from "@/components/NotificationPreferencesCard";
import { deliveryStatusLabel, deliveryStatusTone, endpointSummary } from "@/components/notificationCenterLogic";
import { confirmedGrants, drawerLimits, scopeAvailable, type DrawerLimits } from "./grantLogic";
interface Props {
  token: string;
  mode?: "all" | "scopes_only" | "tokens" | "notify";
  lockedTokenId?: string | null;
  lockedTokenLabel?: string;
  focusMatrixNonce?: number;
  onGrantsSaved?: () => void;
}
const RISK_LABEL: Record<string, string> = { low: "低风险", medium: "中风险", high: "高风险", critical: "极高危" };
const RISK_TONE: Record<string, string> = { low: "green", medium: "blue", high: "amber", critical: "red" };
const AGENT_TYPE_LABEL: Record<string, string> = { hermes: "Hermes Agent", muse: "Muse", custom: "自定义 Agent" };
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
const EP_INPUT = "wf ui-input-sm";
export function AgentsConsole({ token, mode = "all", lockedTokenId = null, lockedTokenLabel, focusMatrixNonce = 0, onGrantsSaved }: Props) {
  const toast = useToast();
  const { busy, run: runBusy } = useBusy();
  const matrixCardRef = useRef<HTMLDivElement | null>(null);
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
  const copiedTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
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
  const generation = useRef(0);
  const loadAll = async (preferId?: string | null) => {
    const request = ++generation.current;
    const needTokens = mode !== "notify";
    const needMatrix = mode === "all" || mode === "scopes_only";
    const needActivity = mode === "all";
    const needNotify = mode === "all" || mode === "notify";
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
    setDrawers(folders.accessible);
    setLoadError(null);
    if (needMatrix) setScopes(sc.scopes.filter(s => scopeAvailable(s.scope_key, caps?.assistant_features)));
    if (needTokens) setTokens(tks);
    if (needActivity) setActivity(act);
    if (needNotify) {
      setEndpoints(eps);
      setDeliveries(dels);
    }
    if (!needTokens) return;
    const wantId = lockedTokenId || (preferId !== undefined ? preferId : selectedTokenId);
    const target = lockedTokenId
      ? tks.find((t) => t.id === lockedTokenId)
      : (wantId ? tks.find((t) => t.id === wantId) : undefined) || tks.find((t) => t.is_active) || tks[0];
    if (target) selectToken(target);
    else {
      setSelectedTokenId(null);
      setDraftScopes({});
    }
  };
  useEffect(() => {
    let cancelled = false;
    (async () => {
      setLoading(true);
      try {
        await loadAll(lockedTokenId || undefined);
      } catch (err) {
        if (!cancelled) {
          const msg = (err as Error).message || "加载 AI 授权台失败";
          setLoadError(msg);
          toast.error(msg);
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
      generation.current++;
      if (copiedTimerRef.current) clearTimeout(copiedTimerRef.current);
    };
  }, [lockedTokenId, mode, token]);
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
      toast.success(`已生成凭证【${res.name}】，请在下方勾选并确认开放给 AI 的权限`);
      await loadAll(res.id);
    });
  };
  const handleSaveDelegation = () => {
    if (!selectedTokenId) return;
    void runBusy("delegate", async () => {
      const current = tokens.find(t => t.id === selectedTokenId);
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
    const cfg =
      epType === "feishu_bot"
        ? { webhook_url: epUrl }
        : epType === "webhook"
          ? { url: epUrl, secret: epSecret }
          : { smtp_host: epSmtpHost, smtp_port: 587, to_email: epToEmail, use_tls: true };
    void runBusy("endpoint", async () => {
      await api.createNotificationEndpoint(token, epType, cfg);
      setEpUrl("");
      setEpSecret("");
      setEpToEmail("");
      toast.success("主动通知通道已绑定成功");
      await loadAll(selectedTokenId);
    });
  };
  const handleDeleteEndpoint = (epId: string) =>
    runBusy(`del-ep-${epId}`, async () => {
      await api.deleteNotificationEndpoint(token, epId);
      toast.success("已删除该通知通道");
      await loadAll(selectedTokenId);
    });
  const handleRunDigest = () =>
    runBusy("digest", async () => {
      const res = await api.runDigest(token);
      toast.success(`已触发主动简报推送：${res.summary.slice(0, 110)}`);
      await loadAll(selectedTokenId);
    });
  const apiHost = typeof window !== "undefined" ? window.location.origin : "";
  const mcpSnippet = JSON.stringify(
    {
      mcpServers: {
        "company-drawer-hub": {
          transport: "streamable-http",
          url: `${apiHost}/api/v1/mcp`,
          headers: { Authorization: `Bearer ${mintedToken || "<你的_dh_ag_token>"}` },
        },
      },
    },
    null,
    2,
  );
  const endpointBusy = busy === "endpoint";
  useEffect(() => {
    if (focusMatrixNonce > 0) {
      matrixCardRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }, [focusMatrixNonce]);
  const showHeader = mode === "all";
  const showTokens = mode === "all" || mode === "tokens";
  const showMatrix = mode === "all" || mode === "scopes_only";
  const showNotify = mode === "all" || mode === "notify";
  const showMcpCard = mode === "all";
  const normalizedQuery = scopeQuery.trim().toLowerCase();
  const filteredScopes = normalizedQuery
    ? scopes.filter((s) => s.label.toLowerCase().includes(normalizedQuery) || s.scope_key.toLowerCase().includes(normalizedQuery))
    : scopes;
  const scopeGroups: Array<{ key: string; title: string; isBiz: boolean; items: AgentScope[] }> = [];
  for (const s of filteredScopes) {
    const meta = scopeGroupMeta(s.scope_key);
    let bucket = scopeGroups.find((item) => item.key === meta.key);
    if (!bucket) {
      bucket = { ...meta, items: [] };
      scopeGroups.push(bucket);
    }
    bucket.items.push(s);
  }
  const visibleActivity = activity.filter((item) =>
    activityFilter === "all" ? true : activityFilter === "success" ? item.result === "success" : item.result !== "success",
  );
  return (
    <div className="ui-fade-in v5">
      {showHeader && (
        <Card className="p-5">
          <div className="f fw is jb gap-4">
            <div>
              <h2 className="f ic g2 text-lg f7 c9">
                <Bot className="h-5 w-5 cb" /> AI Agent 开放连接与 Web 显式授权台
              </h2>
              <p className="m1 tm c6">
                这里管理<strong>你本人签发给外部或托管 AI 助手的代操作授权</strong>（不会修改企业角色菜单或他人权限）。新凭证默认处于
                <span className="f6 text-red-600"> 默认全部关闭</span>
                状态；仅当你在此页面手动勾选并点击确认后，对应凭证才可代你查资料、建协同空间或审批；随时取消勾选保存或吊销凭证即可立刻撤回。
              </p>
            </div>
            <Button
              variant="primary"
              size="md"
              loading={busy === "digest"}
              icon={<Send className="h3 w3" />}
              onClick={() => void handleRunDigest()}
            >
              {busy === "digest" ? "正在推送…" : "触发 24h 主动简报推送"}
            </Button>
          </div>
        </Card>
      )}
      {showTokens && mintedToken && (
        <div className="ui-slide-up r3 b border-amber-300 ba50 p-4 tm">
          <div className="f7 text-amber-900">请立即复制保存您的独立 Agent Token（仅展示一次）：</div>
          <div className="m2 f ic g2">
            <code className="f1 break-all rd b border-amber-200 bw p3 y2 f0 tx c9">{mintedToken}</code>
            <Button
              variant="outline"
              className="border-amber-300 bg-amber-600 cw hover:border-amber-400 hover:bg-amber-700"
              icon={copied === "token" ? <Check className="h3 w3" /> : <Copy className="h3 w3" />}
              onClick={() => void handleCopy("token", mintedToken)}
            >
              {copied === "token" ? "已复制" : "复制"}
            </Button>
          </div>
        </div>
      )}
      {showNotify && <IdentityLinkCard token={token} />}
      {showNotify && <NotificationPreferencesCard token={token} />}
      <div className={cn("gd gc gap-5", mode === "all" ? "lg:grid-cols-3" : showTokens ? "lg:grid-cols-2" : "")}>
        {showTokens && (
          <div className={cn(mode === "tokens" ? "gd gc gap-5 lg:col-span-2 lg:grid-cols-2" : "space-y-4")}>
            <Card className="p-4">
              <form onSubmit={handleMint} className="space-y-3">
                <h3 className="f ic g5 f6 c9">
                  <KeyRound className="hx wx cb" /> 签发外部独立 Token
                </h3>
                <p className="tx c5">用于员工自己的 Hermes / Muse，或从模板复制出来的独立助手，避免共用同一把密钥。</p>
                <Input
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  disabled={busy === "mint"}
                  placeholder="例如：张三的项目经理助手"
                />
                <Select
                  value={newType}
                  onChange={(e) => setNewType(e.target.value as typeof newType)}
                  disabled={busy === "mint"}
                >
                  <option value="hermes">Hermes Agent</option>
                  <option value="muse">Muse Agent</option>
                  <option value="custom">其他兼容 MCP / REST Agent</option>
                </Select>
                <Button type="submit" variant="dark" size="md" className="w-full" loading={busy === "mint"}>
                  {busy === "mint" ? "生成中…" : "生成独立 Token"}
                </Button>
              </form>
            </Card>
            <Card className="p-4">
              <h3 className="f6 c9">已签发的 Agent 凭证</h3>
              <div className="mt-3 v2">
                {loading ? (
                  <div className="space-y-2">
                    <Skeleton className="h-16 wf r2" />
                    <Skeleton className="h-16 wf r2" />
                  </div>
                ) : tokens.length === 0 ? (
                  <p className="y2 tx c4">尚未创建任何 Agent Token</p>
                ) : (
                  tokens.map((t) => {
                    const active = selectedTokenId === t.id;
                    return (
                      <div
                        key={t.id}
                        role="button"
                        tabIndex={0}
                        aria-pressed={active}
                        onClick={() => selectToken(t)}
                        onKeyDown={(e) => {
                          if (e.target !== e.currentTarget) return;
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            selectToken(t);
                          }
                        }}
                        className={cn("cp r2 b p-3 ta d1", active ? "border-blue-500 bg-blue-50/60 ss" : "b2 hb3 hb0")}
                      >
                        <div className="f ic jb g2">
                          <span className="tr tm fm c9">{t.name}</span>
                          {t.is_active ? (
                            <button
                              type="button"
                              title="吊销 Token"
                              aria-label={`吊销凭证 ${t.name}`}
                              onClick={(e) => {
                                e.stopPropagation();
                                setConfirmRevoke(t);
                              }}
                              className="ui-press r1 p-1 c4 tc hover:bg-red-50 hover:text-red-600"
                            >
                              <Trash2 className="hx wx" />
                            </button>
                          ) : (
                            <span className="s0 rf s1 p1 y1 t1 c4">已吊销</span>
                          )}
                        </div>
                        <div className="m1 tx c5">
                          类型：{AGENT_TYPE_LABEL[t.agent_type] || t.agent_type} · 最近调用：
                          {formatLastUsed(t.last_used_at)} · 已开放 {t.grants.filter((g) => g.is_enabled).length} 项能力
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            </Card>
            {showMcpCard && (
              <Card className="v2 p-4">
                <div className="f ic jb">
                  <h3 className="f ic g5 tm f6 c9">
                    <Plug className="hx wx ci6" /> MCP Server 一键接入配置
                  </h3>
                  <Button
                    variant="ghost"
                    size="xs"
                    className="cb hbb hover:text-blue-700"
                    icon={copied === "json" ? <Check className="h3 w3" /> : <Copy className="h3 w3" />}
                    onClick={() => void handleCopy("json", mcpSnippet)}
                  >
                    {copied === "json" ? "已复制" : "复制 JSON"}
                  </Button>
                </div>
                <pre className="oa r2 bg-slate-950 p-3 t1 ce3">{mcpSnippet}</pre>
                <p className="t1 c5">
                  SSE 实时订阅端点：<code>{apiHost}/api/v1/events/stream</code>（配套技能文档见仓库{" "}
                  <code>agent-kit/SKILL.md</code> 与 <code>sse_bridge.py</code>）
                </p>
              </Card>
            )}
          </div>
        )}
        {(showMatrix || showNotify) && (
          <div className={cn("v5", mode === "all" ? "lg:col-span-2" : "")}>
            {showMatrix && (
              <div ref={matrixCardRef} id="web-delegation-matrix">
              <Card
                className={cn(mode === "scopes_only" ? "border-slate-200/70 bg-slate-50/40 p-4 shadow-none" : "p-5")}
              >
                <div className="f fw ic jb g2 border-b b1 pb-3">
                  <div>
                    <h3 className="f7 c9">
                      {lockedTokenLabel
                        ? `【${lockedTokenLabel}】全部细粒度权限（同一把凭证）`
                        : "Web 权限确认矩阵（必须手动勾选开放）"}
                    </h3>
                    <p className="tx c5">
                      主体：当前选中凭证（个人级委托）· 与「我的助手」白话卡片控制同一份权限；通用底座能力与业务模块权限已分开呈现，未勾选的一律关闭。
                    </p>
                  </div>
                  <Button
                    variant="primary"
                    size="md"
                    loading={busy === "delegate"}
                    disabled={loading || !!loadError || !selectedTokenId}
                    onClick={() => void handleSaveDelegation()}
                  >
                    我已确认并开放所选权限
                  </Button>
                </div>
                {!loading && !loadError && selectedTokenId && (
                  <div className="mt-3">
                    <Input
                      aria-label="筛选委托权限"
                      className="ui-input-sm"
                      value={scopeQuery}
                      onChange={(e) => setScopeQuery(e.target.value)}
                      placeholder="按关键词筛选权限（如：搜索、上传、审批、业务…）"
                    />
                  </div>
                )}
                {loading ? (
                  <div className="m4 v2">
                    {[0, 1, 2, 3].map((i) => (
                      <Skeleton key={i} className="h-14 wf r3" />
                    ))}
                  </div>
                ) : loadError ? (
                  <div className="py-8 tcc tm text-red-600">{loadError}</div>
                ) : !selectedTokenId ? (
                  <div className="py-8 tcc tm c4">
                    {lockedTokenId
                      ? `当前账号无权直接管理【${lockedTokenLabel || "当前助手"}】的细粒度凭证，请由该助手拥有者在 Web 页面操作。`
                      : "请先在左侧新建或选择一个 Agent Token"}
                  </div>
                ) : scopeGroups.length === 0 ? (
                  <div className="py-6 tcc tx c4">没有匹配的权限项</div>
                ) : (
                  <div className="m4 space-y-4">
                    {scopeGroups.map((group) => (
                      <div key={group.key} className="space-y-2">
                        <div className="flex items-center gap-2">
                          <span className="text-[11px] font-semibold text-slate-600">{group.title}</span>
                          <Badge tone={group.isBiz ? "indigo" : "gray"}>{group.isBiz ? "业务模块" : "通用底座"}</Badge>
                        </div>
                        <div className="v2">
                          {group.items.map((s) => {
                            const checked = Boolean(draftScopes[s.scope_key]);
                            const ids = limits[s.scope_key];
                            const updateIds = (value?: string[]) => setLimits(prev => ({ ...prev, [s.scope_key]: value }));
                            return (
                              <div
                                key={s.scope_key}
                                className={cn(
                                  "f is jb g3 r3 b p-3 ta d1",
                                  checked ? "border-blue-300 bg-blue-50/50 ring-1 ring-blue-200/70" : "b2 hb3 hb0",
                                )}
                              >
                                <div className="f is g3">
                                  <input
                                    type="checkbox"
                                    id={"scope-" + s.scope_key}
                                    checked={checked}
                                    onChange={(e) => setDraftScopes({ ...draftScopes, [s.scope_key]: e.target.checked })}
                                    className="m1 hx wx tt active:scale-90"
                                  />
                                  <div>
                                    <div className="f fw ic g2">
                                      <label className="tm fm c9 cp" htmlFor={"scope-" + s.scope_key}>{s.label}</label>
                                      <span className="text-[10px] font-mono text-slate-400">{s.scope_key}</span>
                                    </div>
                                    {checked && s.scope_key !== "drawer:create_collab" && !s.scope_key.startsWith("assistant:") && !s.scope_key.startsWith("biz:") && (
                                      <div className="m2 v2 tx c6">
                                        <Select aria-label={s.label + "的抽屉范围"} value={ids ? "limited" : "all"}
                                          onChange={e => updateIds(e.target.value === "all" ? undefined : [])}>
                                          <option value="all">全部可访问抽屉</option>
                                          <option value="limited">仅勾选的抽屉</option>
                                        </Select>
                                        {ids && <div className="f fw g3">
                                          {[...drawers, ...ids.filter(id => !drawers.some(d => d.id === id))
                                            .map(id => ({ id, name: "暂不可访问 · " + id.slice(0, 8) }))].map(d =>
                                            <label key={d.id} className="f ic g1 cp">
                                              <input type="checkbox" checked={ids.includes(d.id)} onChange={e =>
                                                updateIds(e.target.checked ? [...ids, d.id] : ids.filter(id => id !== d.id))} />
                                              {d.name}
                                            </label>)}
                                        </div>}
                                      </div>
                                    )}
                                    {s.scope_key === "drawer:create_collab" && checked && (
                                      <div className="ui-fade-in m2 f ic g2 tx c6">
                                        <span>单次划拨配额上限（MiB）</span>
                                        <Input
                                          type="number"
                                          aria-label="单次划拨上限（MiB）" step="any"
                                          value={maxCarveMb}
                                          onChange={(e) => setMaxCarveMb(e.target.value)}
                                          className="ui-input-sm w-24"
                                        />
                                      </div>
                                    )}
                                  </div>
                                </div>
                                <Badge tone={RISK_TONE[s.risk] || "blue"} className="s0 t1">
                                  {RISK_LABEL[s.risk] || s.risk}
                                </Badge>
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
                <div className="f fw ic jb gap-3">
                  <h3 className="f ic g5 f7 c9">
                    <Bell className="hx wx cb" /> 个人主动推送通道（Agent 回调 / 飞书机器人 / 邮箱）
                  </h3>
                  {mode === "notify" && (
                    <Button
                      variant="primary"
                      size="sm"
                      loading={busy === "digest"}
                      icon={<Send className="h3 w3" />}
                      onClick={() => void handleRunDigest()}
                    >
                      {busy === "digest" ? "正在推送…" : "触发 24h 主动简报推送"}
                    </Button>
                  )}
                </div>
                <form onSubmit={handleAddEndpoint} className="gd gc g2 sm:grid-cols-4">
                  <Select
                    value={epType}
                    onChange={(e) => setEpType(e.target.value as typeof epType)}
                    disabled={endpointBusy}
                    className={EP_INPUT}
                  >
                    <option value="feishu_bot">飞书机器人 Webhook</option>
                    <option value="webhook">自定义 Agent Webhook</option>
                    <option value="email">企业邮箱 SMTP</option>
                  </Select>
                  {epType === "email" ? (
                    <>
                      <Input
                        value={epSmtpHost}
                        onChange={(e) => setEpSmtpHost(e.target.value)}
                        disabled={endpointBusy}
                        placeholder="SMTP 主机 (如 smtp.qq.com)"
                        className={EP_INPUT}
                        required
                      />
                      <Input
                        value={epToEmail}
                        onChange={(e) => setEpToEmail(e.target.value)}
                        disabled={endpointBusy}
                        placeholder="接收邮箱"
                        className={EP_INPUT}
                        required
                      />
                    </>
                  ) : (
                    <>
                      <Input
                        value={epUrl}
                        onChange={(e) => setEpUrl(e.target.value)}
                        disabled={endpointBusy}
                        placeholder="输入 HTTPS Webhook URL（公网地址）"
                        className={cn(EP_INPUT, "sm:col-span-2")}
                        required
                      />
                      {epType === "webhook" && (
                        <Input
                          value={epSecret}
                          onChange={(e) => setEpSecret(e.target.value)}
                          disabled={endpointBusy}
                          placeholder="可选 HMAC 密钥"
                          className={EP_INPUT}
                        />
                      )}
                    </>
                  )}
                  <Button type="submit" variant="dark" loading={endpointBusy}>
                    绑定通道
                  </Button>
                </form>
                {endpoints.length > 0 && (
                  <div className="ui-fade-in space-y-1.5 tx">
                    {endpoints.map((ep) => (
                      <div key={ep.id} className="f ic jb g2 r2 s50 p3 y2 tc hover:bg-slate-100/70">
                        <span className="min-w-0 tr">{endpointSummary(ep)}</span>
                        <Button
                          variant="ghost"
                          size="xs"
                          className="s0 text-red-500 hover:bg-red-50 hover:text-red-700"
                          loading={busy === `del-ep-${ep.id}`}
                          onClick={() => void handleDeleteEndpoint(ep.id)}
                        >
                          删除
                        </Button>
                      </div>
                    ))}
                  </div>
                )}
                <div className="border-t b1 pt-3">
                  <div className="tx f6 c7">最近主动事件触达日志 ({deliveries.length})</div>
                  <div className="m2 max-h-40 dv ds1 oa tx">
                    {loading ? (
                      <div className="v2 y2">
                        <Skeleton className="hx w-3/4" />
                        <Skeleton className="hx w-2/3" />
                      </div>
                    ) : deliveries.length === 0 ? (
                      <p className="y3 c4">暂无事件触达记录</p>
                    ) : (
                      deliveries.slice(0, 15).map((d) => (
                        <div key={d.id} className="f ic jb g2 pv">
                          <div className="min-w-0 tr pr-2">
                            <span className="rd s1 p1 y1 f0 t1">{d.channel}</span>
                            <span className="ml-2 fm c8">{String(d.payload_json?.summary || d.event_type)}</span>
                          </div>
                          <Badge tone={deliveryStatusTone(d.delivery_status)} className="s0 t1">
                            {deliveryStatusLabel(d.delivery_status)}
                          </Badge>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              </Card>
            )}
            {showNotify && (
              <Card className="p-5">
                <div className="f fw ic jb g2">
                  <div>
                    <h4 className="f ic g5 tm f6 c9">
                      <ShieldAlert className="hx wx ca6" /> 我的 AI Agent 代操作与拦截记录（仅代理凭证视角）
                    </h4>
                    <p className="mt-1 text-[11px] text-slate-500">
                      仅记录通过 Agent Token 代你发起的调用与被拦截动作（不含你在网页手动操作；全量本人+代理记录请看「审计与血缘」，单助手配置变动请看「我的助手 → 白盒工位」）。
                    </p>
                  </div>
                  <div className="flex items-center gap-1">
                    {(
                      [
                        ["all", "全部"],
                        ["success", "成功"],
                        ["denied", "已拦截/失败"],
                      ] as const
                    ).map(([k, label]) => (
                      <button
                        key={k}
                        type="button"
                        onClick={() => setActivityFilter(k)}
                        className={cn(
                          "rounded-md border px-2 py-0.5 text-[11px] font-medium",
                          activityFilter === k ? "border-blue-400 bg-blue-50 text-blue-700" : "border-slate-200 bg-white text-slate-600",
                        )}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="m2 max-h-48 dv ds1 oa tx">
                  {loading ? (
                    <div className="v2 y2">
                      <Skeleton className="hx w-3/4" />
                      <Skeleton className="hx w-1/2" />
                    </div>
                  ) : visibleActivity.length === 0 ? (
                    <p className="py-4 c4">
                      {activity.length === 0
                        ? "暂无外部或代理 AI 的代操作记录（仅在 AI 持 Token 代你执行或被拦截时产生记录）。"
                        : "当前筛选条件下暂无记录。"}
                    </p>
                  ) : (
                    visibleActivity.map((item) => (
                      <div key={item.id} className="f ic jb g2 y2">
                        <div className="f min-w-0 ic g2">
                          {item.result !== "success" && <AlertTriangle className="h3 w3 s0 text-red-500" />}
                          <span className="tr f0 fm c8">{item.action}</span>
                          <span className="s0 c5">({item.auth_mode})</span>
                        </div>
                        <div className="f s0 ic g2">
                          <Badge tone={item.result === "success" ? "green" : "red"} className="text-[11px]">
                            {item.result}
                          </Badge>
                          <span className="text-slate-400">{new Date(item.occurred_at).toLocaleString()}</span>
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
        <Modal
          label="确认吊销 Agent 凭证"
          className="max-w-sm r4 bw p-6"
          onClose={() => {
            if (busy !== `revoke-${confirmRevoke.id}`) setConfirmRevoke(null);
          }}
        >
          <div className="f is g3">
            <div className="f h-10 w-10 s0 ic jc rf br50 text-red-600">
              <Trash2 className="h-5 w-5" />
            </div>
            <div>
              <h4 className="f7 c9">吊销【{confirmRevoke.name}】？</h4>
              <p className="m1 tx lr c5">
                吊销后该 AI Agent 将立刻无法访问任何公司资料与代办操作，且该 Token
                不可恢复，需要重新生成并重新勾选授权。
              </p>
            </div>
          </div>
          <div className="mt-5 f justify-end g2">
            <Button
              variant="outline"
              disabled={busy === `revoke-${confirmRevoke.id}`}
              onClick={() => setConfirmRevoke(null)}
            >
              取消
            </Button>
            <Button
              variant="danger"
              loading={busy === `revoke-${confirmRevoke.id}`}
              onClick={() => void handleRevokeConfirm()}
            >
              确认吊销
            </Button>
          </div>
        </Modal>
      )}
    </div>
  );
}
