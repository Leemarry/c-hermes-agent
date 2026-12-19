"use client";
import React, { useEffect, useState } from "react";
import { BookOpen, Check, ClipboardList, FileCheck, Forward, History, Inbox, Library, RefreshCw, Send, ShieldCheck, SlidersHorizontal, Sparkles } from "lucide-react";
import { Badge, Button, Card, EmptyState, Input, Select, Skeleton, Tabs, useBusy, useToast } from "@/components/ui";
import { can } from "@/components/rbacLogic";
import { api } from "@/lib/api";
import { accessRoleLabel, governanceModeLabel, statusLabel } from "@/lib/displayLabels";
import type { AccessRequest, AssetRelayInfo, AuditEntry, Department, Drawer, GovernanceHistoryItem, PendingGovernanceData, SkillPackage, User } from "@/lib/types";

interface ApprovalsProps { token: string; eventTick?: number; accessibleDrawers?: Drawer[]; currentUser?: User; users?: User[]; onRefreshAll: () => Promise<void>; }
interface OrgAuditProps { token: string; currentUser?: User; users?: User[]; departments?: Department[]; onRefreshAll?: () => Promise<void>; }
type ApprovalView = "pending" | "history";

const STATUS_TONE: Record<string, string> = {
  pending: "amber", pending_stage1: "amber", pending_stage2: "orange", approved: "green",
  published: "green", committed: "green", rejected: "red", retracted: "gray", success: "green", denied: "red",
};
const StatusBadge = ({ status }: { status: string }) => (
  <Badge tone={STATUS_TONE[status] || "gray"}>{statusLabel(status)}</Badge>
);
const AUTH_MODE_LABEL: Record<string, string> = { web_session: "Web 本人", agent_token: "AI 代理", system_worker: "后台任务", signed_link: "短时链接" };
const DIFF_CLS = "m2 max-h-32 oa rd s9 p-2 t1 ce3";

export function ApprovalsPanel({ token, eventTick = 0, accessibleDrawers = [], currentUser, onRefreshAll }: ApprovalsProps) {
  const toast = useToast();
  const { busy, run } = useBusy("审批操作失败");
  const [view, setView] = useState<ApprovalView>("pending");
  const [requests, setRequests] = useState<AccessRequest[]>([]);
  const [govData, setGovData] = useState<PendingGovernanceData>({ pending_assets: [], pending_wiki_revisions: [] });
  const [history, setHistory] = useState<GovernanceHistoryItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [promptOpen, setPromptOpen] = useState(false);
  const configurableDrawers = accessibleDrawers.filter(
    (d) => d.drawer_type !== "personal" && (d.capabilities.includes("approve_access") || d.capabilities.includes("manage_quota")),
  );
  const [promptDrawerId, setPromptDrawerId] = useState("");
  const [promptDraft, setPromptDraft] = useState("");
  const [pendingSkills, setPendingSkills] = useState<SkillPackage[]>([]);
  const [relayInbox, setRelayInbox] = useState<AssetRelayInfo[]>([]);
  const [relaySent, setRelaySent] = useState<AssetRelayInfo[]>([]);
  const [relayBusy, setRelayBusy] = useState<string | null>(null);
  const [relayNote, setRelayNote] = useState<Record<string, string>>({});
  const [relayTarget, setRelayTarget] = useState<Record<string, string>>({});
  const [relayLoading, setRelayLoading] = useState(false);
  const canReviewSkill = currentUser ? can(currentUser, "skill.library.review") : false;
  const forwardDrawers = accessibleDrawers.filter((d) => d.capabilities.includes("upload"));
  const RELAY_STATUS: Record<string, { label: string; tone: string }> = {
    sent: { label: "待处理", tone: "amber" }, adopted: { label: "已采纳", tone: "green" }, changes_requested: { label: "已提修改意见", tone: "orange" },
    forwarded: { label: "已转发", tone: "blue" }, retracted: { label: "已撤回", tone: "gray" },
  };
  const activePromptDrawer = configurableDrawers.find((d) => d.id === promptDrawerId) || configurableDrawers[0] || null;
  useEffect(() => {
    if (activePromptDrawer) {
      if (promptDrawerId !== activePromptDrawer.id) setPromptDrawerId(activePromptDrawer.id);
      setPromptDraft(activePromptDrawer.review_prompt || "");
    }
  }, [activePromptDrawer?.id, activePromptDrawer?.review_prompt]);
  const saveReviewPrompt = (text: string) => {
    if (!activePromptDrawer) return;
    return run(`prompt-${activePromptDrawer.id}`, async () => {
      await api.updateDrawer(token, activePromptDrawer.id, { review_prompt: text.trim() });
      setPromptDraft(text.trim());
      toast.success(text.trim() ? "已保存该抽屉的 AI 审阅提示词" : "已恢复默认审阅规则");
      await onRefreshAll();
    });
  };

  const load = async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const [reqs, gov] = await Promise.all([api.listPendingRequests(token), api.listPendingGovernance(token)]);
      setRequests(reqs);
      setGovData(gov);
    } catch (err) { toast.error((err as Error).message || "加载待审批事项失败"); } finally { setLoading(false); }
    void loadExtras();
  };

  const loadExtras = async () => {
    setRelayLoading(true);
    try {
      const [inboxRes, sentRes, skillRes] = await Promise.all([
        api.listRelayInbox(token).catch(() => [] as AssetRelayInfo[]),
        api.listRelaySent(token).catch(() => [] as AssetRelayInfo[]),
        canReviewSkill ? api.listSkillPackages(token, { status: "pending_review" }).catch(() => [] as SkillPackage[]) : Promise.resolve([] as SkillPackage[]),
      ]);
      setRelayInbox(Array.isArray(inboxRes) ? inboxRes : []);
      setRelaySent(Array.isArray(sentRes) ? sentRes : []);
      setPendingSkills(Array.isArray(skillRes) ? skillRes : []);
    } finally { setRelayLoading(false); }
  };

  const reviewSkill = (pkg: SkillPackage, decision: "approve" | "reject" | "archive") =>
    run(`skill-${pkg.id}-${decision}`, async () => {
      await api.reviewSkillPackage(token, pkg.id, decision, decision === "approve" ? "Web 审核通过并上架" : decision === "reject" ? "Web 审核驳回" : "Web 下架");
      toast.success(decision === "approve" ? `已通过并上架《${pkg.name}》` : decision === "reject" ? `已驳回《${pkg.name}》` : `已下架《${pkg.name}》`);
      await load(true);
    });

  const relayAction = (relay: AssetRelayInfo, kind: "adopt" | "feedback" | "forward" | "retract") => {
    if (relayBusy) return;
    const key = `${relay.id}-${kind}`;
    const note = (relayNote[relay.id] || "").trim();
    const target = relayTarget[relay.id] || "";
    if (kind === "feedback" && !note) { toast.error("请填写修改意见后再提交"); return; }
    if (kind === "forward" && !target) { toast.error("请先选择转发到哪个本部门/个人抽屉"); return; }
    setRelayBusy(key);
    void (async () => {
      try {
        if (kind === "adopt") await api.adoptRelay(token, relay.id, note);
        else if (kind === "feedback") await api.feedbackRelay(token, relay.id, note);
        else if (kind === "forward") await api.forwardRelay(token, relay.id, target);
        else await api.retractRelay(token, relay.id);
        toast.success(kind === "adopt" ? "已采纳该接力文件" : kind === "feedback" ? "已向发送人反馈修改意见" : kind === "forward" ? "已转发到目标抽屉并保留最源头血缘" : "已撤回接力，限时分享立即失效");
        setRelayNote((prev) => ({ ...prev, [relay.id]: "" }));
        await loadExtras();
        await onRefreshAll();
      } catch (err) { toast.error((err as Error).message || "接力操作失败"); }
      finally { setRelayBusy(null); }
    })();
  };

  const loadHistory = async () => {
    setHistoryLoading(true);
    try { setHistory(await api.listGovernanceHistory(token, 80)); }
    catch (err) { toast.error((err as Error).message || "加载已处理记录失败"); }
    finally { setHistoryLoading(false); }
  };

  useEffect(() => { void load(); }, []);
  useEffect(() => {
    if (eventTick > 0) {
      void load(true);
      if (view === "history") void loadHistory();
    }
  }, [eventTick]);
  useEffect(() => { if (view === "history") void loadHistory(); }, [view]);

  const decideAccess = (req: AccessRequest, decision: "approve" | "reject") =>
    run(`access-${req.id}-${decision}`, async () => {
      const res = await api.decideAccessRequest(token, req.id, { decision, note: decision === "approve" ? "Web 审批通过" : "Web 审批驳回" });
      toast.success(`访问申请单已处理：${statusLabel(res.status)}`);
      await load(true);
      await onRefreshAll();
    });
  const decideAsset = (assetId: string, decision: "approve" | "reject", label?: string) =>
    run(`asset-${assetId}-${decision}`, async () => {
      await api.decideGovernanceAsset(token, assetId, decision, decision === "approve" ? (label || "Web 审批通过") : "Web 审批驳回");
      toast.success(decision === "approve" ? "已批准发布该内容" : "已驳回该投稿内容");
      await load(true);
      if (view === "history") await loadHistory();
      await onRefreshAll();
    });
  const decideWiki = (revId: string, decision: "approve" | "reject") =>
    run(`wiki-${revId}-${decision}`, async () => {
      await api.decideWikiCandidate(token, revId, decision, `Web Wiki 审核：${decision}`);
      toast.success(decision === "approve" ? "已合入该 Wiki 候选修订" : "已驳回该 Wiki 候选修订");
      await load(true);
      if (view === "history") await loadHistory();
      await onRefreshAll();
    });

  const governanceTotal = govData.pending_assets.length + govData.pending_wiki_revisions.length;
  const activeRelays = relayInbox.filter((r) => r.status === "sent" || r.status === "changes_requested").length;
  const pendingTotal = requests.length + governanceTotal + pendingSkills.length + activeRelays;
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
      <div className="f fw ic jb g3">
        <Tabs<ApprovalView>
          label="审批视图"
          value={view}
          onChange={setView}
          items={[
            { key: "pending", label: `待处理审批 (${pendingTotal})` },
            { key: "history", label: "已处理记录" },
          ]}
        />
        {view === "history" && (
          <Button variant="outline" size="sm" loading={historyLoading} onClick={() => void loadHistory()}>刷新记录</Button>
        )}
      </div>

      {view === "pending" ? (
        <>
          <Card className="p-6">
            <h2 className="f ic g2 text-lg f7 c9">
              <ClipboardList className="h-5 w-5 cb" /> 抽屉访问申请审批 ({requests.length})
            </h2>
            <p className="m1 tx c5">若您已在【我的助手】确认开放审批权限给自己的助手，也可直接在飞书私聊回复数字 `1` 通过、`2` 驳回、`3` 看详情与缩略图、`4` 看全文摘要。</p>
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
            <div className="f fw ic jb g2">
              <h3 className="f ic g2 text-base f7 c9">
                <FileCheck className="h-5 w-5 ci6" /> 公共大抽屉入库与 Wiki 候选审核 ({governanceTotal})
              </h3>
              {configurableDrawers.length > 0 && (
                <Button variant="outline" size="xs" icon={<SlidersHorizontal className="h3 w3" />} onClick={() => setPromptOpen((v) => !v)}>
                  {promptOpen ? "收起审阅提示词" : "配置 AI 审阅提示词"}
                </Button>
              )}
            </div>
            {promptOpen && activePromptDrawer && (
              <div className="m3 r2 b b2 bg-slate-50/70 p-3 v2">
                <div className="f fw ic jb g2">
                  <span className="tx f6 c9">动态审阅标准（代码只约束星级、匹配度与格式，判断标准由你写）</span>
                  <select
                    aria-label="选择配置审阅提示词的抽屉"
                    className="r2 b b2 bg-white px-2 py-1 tx c8"
                    value={activePromptDrawer.id}
                    onChange={(e) => {
                      const nextId = e.target.value;
                      setPromptDrawerId(nextId);
                      setPromptDraft(configurableDrawers.find((d) => d.id === nextId)?.review_prompt || "");
                    }}
                  >
                    {configurableDrawers.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                  </select>
                </div>
                <textarea
                  className="wf r2 b b2 bg-white p-2 tx c8"
                  rows={3}
                  maxLength={1200}
                  value={promptDraft}
                  onChange={(e) => setPromptDraft(e.target.value)}
                  placeholder="留空则继承「管理后台 → 模型池 → AI 提示词模板中心」中的全局模板；仅当本抽屉有特殊标准时才填写。"
                />
                <div className="f fw ic jb g2">
                  <span className="t1 c5">{activePromptDrawer.review_prompt ? "当前：本抽屉自定义规则" : "当前：继承全局模板 / 默认规则"} · 飞书点「AI 要点」会立即按新规则重评</span>
                  <div className="f g2">
                    <Button variant="outline" size="xs" disabled={busy === `prompt-${activePromptDrawer.id}` || !activePromptDrawer.review_prompt} onClick={() => void saveReviewPrompt("")}>恢复默认</Button>
                    <Button variant="primary" size="xs" loading={busy === `prompt-${activePromptDrawer.id}`} onClick={() => void saveReviewPrompt(promptDraft)}>保存提示词</Button>
                  </div>
                </div>
              </div>
            )}
            <div className="m4 v3">
              {loading ? (
                <div className="space-y-2"><Skeleton className="h-16 wf r2" /><Skeleton className="h-16 wf r2" /></div>
              ) : governanceTotal === 0 ? (
                <EmptyState icon={Inbox}>暂无待监管审核的文件投稿或 Wiki 候选改写</EmptyState>
              ) : (
                <>
                  {govData.pending_assets.map((a) => {
                    const ra = a.review_assessment;
                    const starTone = !ra ? "gray" : ra.stars >= 4 ? "green" : ra.stars <= 2 ? "red" : "amber";
                    return (
                    <div key={a.id} className="f fw ic jb g3 r2 b b2 p-3 tm tc hb3">
                      <div className="min-w-0 flex-1">
                        <div className="f fw ic g2">
                          <span className="f6 c9">《{a.title}》</span>
                          <StatusBadge status={a.publish_status} />
                          <Badge tone="gray">{a.drawer_name}</Badge>
                          {ra && <Badge tone={starTone}>{ra.stars_text} {ra.recommendation_label}</Badge>}
                          {ra?.kb_match_label && <Badge tone="blue">匹配：{ra.kb_match_label}</Badge>}
                          <span className="t1 f0 c4">#{a.id.slice(0, 6)}</span>
                        </div>
                        <p className="m1 tx c5">投稿人：{a.creator_name} · 抽屉策略：{governanceModeLabel(a.governance_mode)}</p>
                        {ra ? (
                          <div className="m1 v1 t1 c6">
                            {ra.content_brief && <p>内容：{ra.content_brief}</p>}
                            <p>理由：{ra.reason}{ra.matched_refs?.length ? `（参考现有库：${ra.matched_refs.join("、")}）` : ""} · <span className="c4">{ra.criteria_source === "drawer" ? "本抽屉自定义规则" : ra.criteria_source === "tenant" ? "全局自定义模板" : "系统默认规则"}</span></p>
                          </div>
                        ) : (
                          a.ai_summary && <p className="m1 tr t1 c6">内容摘要：{a.ai_summary}</p>
                        )}
                      </div>
                      {pair(
                        `asset-${a.id}`,
                        (d) => void decideAsset(a.id, d, a.can_skip_stage1 ? "总监管跳过初审直接终审发布" : "Web 审批通过"),
                        [a.can_skip_stage1 ? "直接终审发布" : (a.publish_status === "pending_stage1" && a.governance_mode === "two_tier" ? "初审通过" : "批准发布"), "驳回"],
                      )}
                    </div>
                    );
                  })}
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

          {canReviewSkill && (
            <Card className="p-6">
              <div className="f fw ic jb g2">
                <div>
                  <h3 className="f ic g2 text-base f7 c9"><Library className="h-5 w-5 text-purple-600" /> 技能库待审核投稿 ({pendingSkills.length})</h3>
                  <p className="m1 tx c5">审核通过后全员可在「技能与模板库」一键克隆；来源助手密钥已阻断剥离，克隆从零继承权限与凭证。</p>
                </div>
                <Button variant="outline" size="xs" icon={<RefreshCw className="h-3 w-3" />} loading={relayLoading} onClick={() => void loadExtras()}>刷新</Button>
              </div>
              <div className="m3 space-y-2">
                {pendingSkills.length === 0 ? <EmptyState icon={Library}><p className="text-xs text-slate-500">暂无待审核技能包</p></EmptyState> : pendingSkills.map((pkg) => (
                  <div key={pkg.id} className="rounded-xl border border-slate-200 p-3">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="text-sm font-semibold text-slate-900">{pkg.name}</span>
                          <Badge tone="purple">{pkg.category}</Badge>
                          <Badge tone="gray">v{pkg.version_num}</Badge>
                          <span className="text-[11px] text-slate-400">作者：{pkg.author_name || pkg.author_user_id.slice(0, 8)}</span>
                        </div>
                        <p className="mt-1 text-xs text-slate-600">{pkg.summary || "（无摘要）"}</p>
                        <p className="mt-1 text-[11px] text-slate-500">
                          技能 {pkg.skills_json?.length || 0} 个 · 快捷语 {pkg.quick_prompts_json?.length || 0} 条 · 巡检模板 {pkg.patrol_templates_json?.length || 0} 个
                          {Array.isArray(pkg.redaction_report_json?.stripped_fields) && (pkg.redaction_report_json.stripped_fields as string[]).length > 0
                            ? ` · 已剥离：${(pkg.redaction_report_json.stripped_fields as string[]).join("、")}` : ""}
                        </p>
                      </div>
                      <div className="flex shrink-0 flex-wrap gap-1.5">
                        <Button variant="success" size="xs" icon={<Check className="h-3 w-3" />} loading={busy === `skill-${pkg.id}-approve`} onClick={() => void reviewSkill(pkg, "approve")}>通过上架</Button>
                        <Button variant="danger-outline" size="xs" loading={busy === `skill-${pkg.id}-reject`} onClick={() => void reviewSkill(pkg, "reject")}>驳回</Button>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </Card>
          )}

          <Card className="p-6">
            <div className="f fw ic jb g2">
              <div>
                <h3 className="f ic g2 text-base f7 c9"><Send className="h-5 w-5 text-blue-600" /> 跨部门接力收件箱 ({relayInbox.length})</h3>
                <p className="m1 tx c5">可在此采纳、提修改意见或转发到本部门抽屉（完整保留最源头血缘）；飞书私聊回复「采纳/意见/预览 rxxxxx」同样生效。</p>
              </div>
              <Button variant="outline" size="xs" icon={<RefreshCw className="h-3 w-3" />} loading={relayLoading} onClick={() => void loadExtras()}>刷新</Button>
            </div>
            <div className="m3 space-y-2">
              {relayInbox.length === 0 ? <EmptyState icon={Inbox}><p className="text-xs text-slate-500">暂无接力推荐</p></EmptyState> : relayInbox.map((relay) => {
                const meta = RELAY_STATUS[relay.status] || { label: relay.status, tone: "gray" };
                const actionable = relay.status === "sent" || relay.status === "changes_requested";
                return (
                  <div key={relay.id} className="rounded-xl border border-slate-200 p-3">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-slate-700">#{relay.short_code}</span>
                          <span className="text-sm font-semibold text-slate-900">{relay.source_asset_title}</span>
                          <Badge tone={meta.tone}>{meta.label}</Badge>
                          <Badge tone={relay.risk_level === "high" ? "red" : relay.risk_level === "medium" ? "amber" : "green"}>风险：{relay.risk_level}</Badge>
                        </div>
                        <p className="mt-1 text-[11px] text-slate-500">
                          {relay.sender_name} 推荐自【{relay.source_drawer_name}】v{relay.source_version_num} · 方式 {relay.relay_mode} · {new Date(relay.created_at).toLocaleString()}
                        </p>
                        {relay.recommendation_note && <p className="mt-1 rounded-lg bg-blue-50 px-2 py-1 text-xs text-blue-800">推荐语：{relay.recommendation_note}</p>}
                        {relay.feedback_note && <p className="mt-1 text-[11px] text-amber-700">我的意见：{relay.feedback_note}</p>}
                      </div>
                    </div>
                    {actionable && (
                      <div className="mt-2 space-y-2 rounded-xl border border-slate-200 bg-slate-50 p-2.5">
                        <div className="grid gap-2 sm:grid-cols-2">
                          <Input className="ui-input-sm" placeholder="可选备注 / 修改意见" value={relayNote[relay.id] || ""} onChange={(event) => setRelayNote((prev) => ({ ...prev, [relay.id]: event.target.value }))} />
                          <Select className="ui-input-sm min-w-0" value={relayTarget[relay.id] || ""} onChange={(event) => setRelayTarget((prev) => ({ ...prev, [relay.id]: event.target.value }))}>
                            <option value="">选择转发目标抽屉（本部门/个人）</option>
                            {forwardDrawers.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                          </Select>
                        </div>
                        <div className="flex flex-wrap gap-1.5">
                          <Button size="xs" icon={<Check className="h-3 w-3" />} loading={relayBusy === `${relay.id}-adopt`} onClick={() => relayAction(relay, "adopt")}>采纳</Button>
                          <Button size="xs" variant="outline" icon={<Sparkles className="h-3 w-3" />} loading={relayBusy === `${relay.id}-feedback`} onClick={() => relayAction(relay, "feedback")}>提交修改意见</Button>
                          <Button size="xs" variant="outline" icon={<Forward className="h-3 w-3" />} loading={relayBusy === `${relay.id}-forward`} onClick={() => relayAction(relay, "forward")}>转发到目标抽屉</Button>
                        </div>
                      </div>
                    )}
                    {relay.status === "forwarded" && <p className="mt-1 text-[11px] text-emerald-700">已转发到目标抽屉并保留最源头血缘与 Origin 记录。</p>}
                    {relay.status === "retracted" && <p className="mt-1 text-[11px] text-slate-500">发送人已撤回，限时分享已失效。</p>}
                  </div>
                );
              })}
            </div>
          </Card>

          <Card className="p-6">
            <div className="f fw ic jb g2">
              <h3 className="f ic g2 text-base f7 c9"><Forward className="h-5 w-5 text-indigo-600" /> 我发出的接力 ({relaySent.length})</h3>
              <Button variant="outline" size="xs" icon={<RefreshCw className="h-3 w-3" />} loading={relayLoading} onClick={() => void loadExtras()}>刷新</Button>
            </div>
            <div className="m3 space-y-2">
              {relaySent.length === 0 ? <EmptyState icon={Send}><p className="text-xs text-slate-500">还没有发出过接力推荐</p></EmptyState> : relaySent.map((relay) => {
                const meta = RELAY_STATUS[relay.status] || { label: relay.status, tone: "gray" };
                return (
                  <div key={relay.id} className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 p-3">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-slate-700">#{relay.short_code}</span>
                        <span className="truncate text-sm font-semibold text-slate-900">{relay.source_asset_title}</span>
                        <Badge tone={meta.tone}>{meta.label}</Badge>
                      </div>
                      <p className="mt-1 text-[11px] text-slate-500">发给 {relay.recipient_name} · {new Date(relay.created_at).toLocaleString()}{relay.feedback_note ? ` · 对方意见：${relay.feedback_note}` : ""}</p>
                    </div>
                    {relay.status !== "retracted" && (
                      <Button size="xs" variant="danger-outline" loading={relayBusy === `${relay.id}-retract`} onClick={() => relayAction(relay, "retract")}>撤回</Button>
                    )}
                  </div>
                );
              })}
            </div>
          </Card>
        </>
      ) : (
        <Card className="p-6">
          <h3 className="f ic g2 text-base f7 c9">
            <History className="h-5 w-5 text-emerald-600" /> 审批已处理记录 ({history.length})
          </h3>
          <p className="m1 tx c5">按时间倒序展示通过、驳回、撤回及总监管跳过初审记录；完整不可篡改账本仍保留在「管理后台 → 审计与血缘」。</p>
          <div className="mt-3 max-h-[520px] oa">
            <table className="wf tl tx">
              <thead className="border-b b2 c5">
                <tr>{["时间", "抽屉", "文件 / 修订", "结果", "处理人", "渠道", "备注"].map((h) => <th key={h} className="y2 pr-3 last:pr-0">{h}</th>)}</tr>
              </thead>
              <tbody className="dv ds1">
                {historyLoading ? (
                  [0, 1, 2, 3].map((i) => <tr key={i}><td colSpan={7} className="py-2.5"><Skeleton className="hx wf" /></td></tr>)
                ) : history.length === 0 ? (
                  <tr><td colSpan={7} className="py-8 tcc c4">暂无已处理的审批记录</td></tr>
                ) : history.map((item) => (
                  <tr key={item.id} className="tc hb7">
                    <td className="whitespace-nowrap y2 pr-3 c5">{new Date(item.occurred_at).toLocaleString()}</td>
                    <td className="y2 pr-3 c7">{item.drawer_name}</td>
                    <td className="y2 pr-3 fm c9">《{item.target_title}》{item.skipped_stage1 ? <span className="ml-1 rounded bg-indigo-50 px-1 py-0.5 t0 text-indigo-700">直接终审</span> : null}</td>
                    <td className="y2 pr-3"><StatusBadge status={item.status} /></td>
                    <td className="y2 pr-3 c8">{item.actor_name}</td>
                    <td className="y2 pr-3"><span className="rd s1 p1 y1 f0">{item.auth_mode_label}</span></td>
                    <td className="y2 t1 c5">{item.note || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </div>
  );
}

export function OrgAuditPanel({ token }: OrgAuditProps) {
  const toast = useToast();
  const [logs, setLogs] = useState<AuditEntry[]>([]);
  const [logsLoading, setLogsLoading] = useState(true);
  const loadLogs = async (silent = false) => {
    if (!silent) setLogsLoading(true);
    try { setLogs(await api.listAuditLogs(token, 100)); }
    catch (err) { toast.error((err as Error).message || "加载审计日志失败"); }
    finally { setLogsLoading(false); }
  };
  useEffect(() => { void loadLogs(); }, []);
  return (
    <div className="ui-fade-in v5">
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
