"use client";
import React, { useEffect, useState } from "react";
import { BookOpen, Check, CheckCircle2, ClipboardList, Clock, ExternalLink, FileCheck, Forward, History, Inbox, Library, RefreshCw, Send, ShieldCheck, SlidersHorizontal, Sparkles } from "lucide-react";
import { Badge, Button, Card, EmptyState, Field, InfoTip, Input, Select, Skeleton, Tabs, Textarea, cn, useBusy, useToast, type IconType } from "@/components/ui";
import { auditCsv, auditSource, type AuditSource } from "@/components/auditLogic";
import { PermissionRequestModal } from "@/components/AgentHubModals";
import { can } from "@/components/rbacLogic";
import { api } from "@/lib/api";
import { accessRoleLabel, governanceModeLabel, statusLabel } from "@/lib/displayLabels";
import type {
  AccessRequest, AssetRelayInfo, AuditEntry, CollabMyTodosResponse, Department, Drawer, GovernanceHistoryItem,
  PendingGovernanceData, PermissionRequestItem, SkillPackage, User,
} from "@/lib/types";
interface ApprovalsProps {
  token: string; mode?: "all" | "relay"; eventTick?: number; accessibleDrawers?: Drawer[];
  currentUser?: User; users?: User[]; onRefreshAll: () => Promise<void>;
  onOpenPromptsAdmin?: () => void; onOpenAuditAdmin?: () => void; onOpenAssistants?: () => void;
  onOpenCollabDrawer?: (drawerId: string, tab?: "tasks" | "chat" | "files") => void;
}
interface OrgAuditProps { token: string; currentUser?: User; users?: User[]; departments?: Department[]; onRefreshAll?: () => Promise<void>; }
type ApprovalView = "assigned" | "ai_drafts" | "pending" | "history";
const STATUS_TONE: Record<string, string> = {
  pending: "amber", pending_stage1: "amber", pending_stage2: "orange", approved: "green", published: "green",
  committed: "green", rejected: "red", retracted: "gray", success: "green", denied: "red",
};
const StatusBadge = ({ status }: { status: string }) => <Badge tone={STATUS_TONE[status] || "gray"}>{statusLabel(status)}</Badge>;
const AUTH_MODE_LABEL: Record<string, string> = { web_session: "Web 本人", agent_api: "AI 代操作 · API", agent_mcp: "AI 代操作 · MCP", system_worker: "后台任务", signed_link: "短时链接" };
const AUDIT_DENIED_LABEL: Record<string, string> = { denied_rbac: "角色权限不足", denied_permission: "功能权限不足", denied_delegation: "超出委托授权", denied_assignment: "助手分配失效" };
const RELAY_STATUS: Record<string, { label: string; tone: string }> = {
  sent: { label: "待处理", tone: "amber" }, adopted: { label: "已采纳", tone: "green" },
  changes_requested: { label: "已提修改意见", tone: "orange" }, forwarded: { label: "已转发", tone: "blue" }, retracted: { label: "已撤回", tone: "gray" },
};
const CRITERIA_LABEL: Record<string, string> = { drawer: "本空间自定义规则", tenant: "全局自定义模板", default: "系统默认规则" };
const HISTORY_COLS = ["时间", "空间", "文件 / 修订", "结果", "处理人", "渠道", "备注"];
const AUDIT_COLS = ["时间", "操作人 / 双署名", "动作", "目标 / 源头", "结果 / 委托授权"];
const UUID_PATTERN = "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}";
const EMPTY_AUDIT_FILTERS = { drawer_id: "", origin_id: "", action: "", source: "" as AuditSource };
const CHECK_ICON = <Check className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />;
const REFRESH_ICON = <RefreshCw className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />;
const SM_ICON = "h-3.5 w-3.5";
const relayBadge = (status: string) => RELAY_STATUS[status] || { label: status, tone: "gray" };
function Section({ icon: Icon, title, desc, action, children }: {
  icon: IconType; title: React.ReactNode; desc?: React.ReactNode; action?: React.ReactNode; children: React.ReactNode;
}) {
  return (
    <section className="px-4 py-5 sm:px-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 items-start gap-3">
          <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[#f3f4f5] text-[#111112]"><Icon className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" /></span>
          <div className="flex min-w-0 items-center gap-1.5"><h3 className="ui-title whitespace-nowrap">{title}</h3>{desc && <InfoTip label={String(desc)}>{desc}</InfoTip>}</div>
        </div>
        {action && <div className="flex shrink-0 flex-wrap items-center gap-2">{action}</div>}
      </div>
      <div className="mt-3">{children}</div>
    </section>
  );
}
const Row = ({ children, stack = false }: { children: React.ReactNode; stack?: boolean }) => (
  <div className={cn("ui-row -mx-2 flex flex-wrap gap-3 px-2 py-3", stack ? "flex-col" : "items-center justify-between")}>{children}</div>
);
const TitleLine = ({ children }: { children: React.ReactNode }) => <div className="flex flex-wrap items-center gap-2 text-sm font-semibold text-[#111112]">{children}</div>;
const Meta = ({ children }: { children: React.ReactNode }) => <p className="mt-1 break-words text-xs leading-5 text-[#666668]">{children}</p>;
const SubText = ({ children }: { children: React.ReactNode }) => <span className="text-[11px] font-normal text-[#8e8e93]">{children}</span>;
const Empty = ({ icon, children }: { icon: IconType; children: React.ReactNode }) => <EmptyState icon={icon} className="py-8 text-[13px]">{children}</EmptyState>;
const LoadingRows = ({ count = 2, h = "h-14" }: { count?: number; h?: string }) => (
  <div className="space-y-2">{Array.from({ length: count }, (_, i) => <Skeleton key={i} className={`w-full rounded-xl ${h}`} />)}</div>
);
const Chip = ({ children }: { children: React.ReactNode }) => <span className="rounded-md bg-[#f3f4f5] px-1.5 py-0.5 font-mono text-[11px] font-semibold text-[#3a3a3c]">{children}</span>;
export function ApprovalsPanel({
  token, mode = "all", eventTick = 0, accessibleDrawers = [], currentUser, onRefreshAll, onOpenPromptsAdmin, onOpenAuditAdmin, onOpenAssistants, onOpenCollabDrawer,
}: ApprovalsProps) {
  const toast = useToast(), { busy, run } = useBusy("审批操作失败");
  const [view, setView] = useState<ApprovalView>("assigned");
  const [collabTodos, setCollabTodos] = useState<CollabMyTodosResponse>({
    assigned_to_me: [], ai_drafts_waiting_me: [], pending_collab_approvals: [], completed_recent: [],
    counts: { assigned_to_me: 0, ai_drafts_waiting_me: 0, pending_collab_approvals: 0, completed_recent: 0, total_actionable: 0 },
  });
  const [requests, setRequests] = useState<AccessRequest[]>([]), [permRequests, setPermRequests] = useState<PermissionRequestItem[]>([]);
  const [permReqOpen, setPermReqOpen] = useState(false);
  const [govData, setGovData] = useState<PendingGovernanceData>({ pending_assets: [], pending_wiki_revisions: [] });
  const [history, setHistory] = useState<GovernanceHistoryItem[]>([]);
  const [loading, setLoading] = useState(true), [historyLoading, setHistoryLoading] = useState(false);
  const [promptOpen, setPromptOpen] = useState(false), [promptDrawerId, setPromptDrawerId] = useState(""), [promptDraft, setPromptDraft] = useState("");
  const [pendingSkills, setPendingSkills] = useState<SkillPackage[]>([]);
  const [relayInbox, setRelayInbox] = useState<AssetRelayInfo[]>([]), [relaySent, setRelaySent] = useState<AssetRelayInfo[]>([]);
  const [relayBusy, setRelayBusy] = useState<string | null>(null), [relayLoading, setRelayLoading] = useState(false);
  const [relayNote, setRelayNote] = useState<Record<string, string>>({}), [relayTarget, setRelayTarget] = useState<Record<string, string>>({});
  const canManageRbac = currentUser ? currentUser.global_role === "super_admin" || can(currentUser, "admin.rbac.manage") : false;
  const canReviewSkill = currentUser ? can(currentUser, "skill.library.review") : false;
  const configurableDrawers = accessibleDrawers.filter((d) => d.drawer_type !== "personal" && (d.capabilities.includes("approve_access") || d.capabilities.includes("manage_quota")));
  const forwardDrawers = accessibleDrawers.filter((d) => d.capabilities.includes("upload"));
  const activePromptDrawer = configurableDrawers.find((d) => d.id === promptDrawerId) || configurableDrawers[0] || null;
  useEffect(() => {
    if (!activePromptDrawer) return;
    if (promptDrawerId !== activePromptDrawer.id) setPromptDrawerId(activePromptDrawer.id);
    setPromptDraft(activePromptDrawer.review_prompt || "");
  }, [activePromptDrawer?.id, activePromptDrawer?.review_prompt]);
  const saveReviewPrompt = (text: string) => activePromptDrawer && run(`prompt-${activePromptDrawer.id}`, async () => {
    await api.updateDrawer(token, activePromptDrawer.id, { review_prompt: text.trim() });
    setPromptDraft(text.trim()); toast.success(text.trim() ? "已保存该空间的 AI 审阅提示词" : "已恢复默认审阅规则"); await onRefreshAll();
  });
  const loadExtras = async () => {
    setRelayLoading(true);
    try {
      const [inboxRes, sentRes, skillRes] = await Promise.all([
        mode === "relay" ? api.listRelayInbox(token).catch(() => [] as AssetRelayInfo[]) : Promise.resolve([] as AssetRelayInfo[]),
        mode === "relay" ? api.listRelaySent(token).catch(() => [] as AssetRelayInfo[]) : Promise.resolve([] as AssetRelayInfo[]),
        mode === "all" && canReviewSkill ? api.listSkillPackages(token, { status: "pending_review" }).catch(() => [] as SkillPackage[]) : Promise.resolve([] as SkillPackage[]),
      ]);
      setRelayInbox(Array.isArray(inboxRes) ? inboxRes : []); setRelaySent(Array.isArray(sentRes) ? sentRes : []); setPendingSkills(Array.isArray(skillRes) ? skillRes : []);
    } finally { setRelayLoading(false); }
  };
  const load = async (silent = false) => {
    if (mode !== "all") { setLoading(false); void loadExtras(); return; }
    if (!silent) setLoading(true);
    try {
      const [reqs, gov, preqs, myTodos] = await Promise.all([
        api.listPendingRequests(token),
        api.listPendingGovernance(token),
        api.listPermissionRequests(token).catch(() => [] as PermissionRequestItem[]),
        api.getMyCollabTodos(token).catch(() => null),
      ]);
      setRequests(reqs); setGovData(gov); setPermRequests(preqs);
      if (myTodos) setCollabTodos(myTodos);
    } catch (err) { toast.error((err as Error).message || "加载待审批事项失败"); } finally { setLoading(false); }
    void loadExtras();
  };
  const reviewSkill = (pkg: SkillPackage, decision: "approve" | "reject" | "archive") => run(`skill-${pkg.id}-${decision}`, async () => {
    await api.reviewSkillPackage(token, pkg.id, decision, { approve: "Web 审核通过并上架", reject: "Web 审核驳回", archive: "Web 下架" }[decision]);
    toast.success(`${{ approve: "已通过并上架", reject: "已驳回", archive: "已下架" }[decision]}《${pkg.name}》`); await load(true);
  });
  const relayAction = (relay: AssetRelayInfo, kind: "adopt" | "feedback" | "forward" | "retract") => {
    if (relayBusy) return;
    const note = (relayNote[relay.id] || "").trim(), target = relayTarget[relay.id] || "";
    if (kind === "feedback" && !note) return void toast.error("请填写修改意见后再提交");
    if (kind === "forward" && !target) return void toast.error("请先选择转发到哪个本部门/个人空间");
    setRelayBusy(`${relay.id}-${kind}`);
    void (async () => {
      try {
        await ({ adopt: () => api.adoptRelay(token, relay.id, note), feedback: () => api.feedbackRelay(token, relay.id, note), forward: () => api.forwardRelay(token, relay.id, target), retract: () => api.retractRelay(token, relay.id) })[kind]();
        toast.success({ adopt: "已采纳该接力文件", feedback: "已向发送人反馈修改意见", forward: "已转发到目标空间并保留最源头血缘", retract: "已撤回接力，限时分享立即失效" }[kind]);
        setRelayNote((prev) => ({ ...prev, [relay.id]: "" })); await loadExtras(); await onRefreshAll();
      } catch (err) { toast.error((err as Error).message || "接力操作失败"); } finally { setRelayBusy(null); }
    })();
  };
  const loadHistory = async () => {
    setHistoryLoading(true);
    try { setHistory(await api.listGovernanceHistory(token, 80)); } catch (err) { toast.error((err as Error).message || "加载已处理记录失败"); } finally { setHistoryLoading(false); }
  };
  useEffect(() => { void load(); }, [mode]);
  useEffect(() => { if (eventTick > 0) { void load(true); if (view === "history") void loadHistory(); } }, [eventTick]);
  useEffect(() => { if (view === "history") void loadHistory(); }, [view]);
  const decideAccess = (req: AccessRequest, decision: "approve" | "reject") => run(`access-${req.id}-${decision}`, async () => {
    const res = await api.decideAccessRequest(token, req.id, { decision, note: decision === "approve" ? "Web 审批通过" : "Web 审批驳回" });
    toast.success(`访问申请单已处理：${statusLabel(res.status)}`); await load(true); await onRefreshAll();
  });
  const decideAsset = (assetId: string, decision: "approve" | "reject", label?: string) => run(`asset-${assetId}-${decision}`, async () => {
    await api.decideGovernanceAsset(token, assetId, decision, decision === "approve" ? label || "Web 审批通过" : "Web 审批驳回");
    toast.success(decision === "approve" ? "已批准发布该内容" : "已驳回该投稿内容"); await load(true); if (view === "history") await loadHistory(); await onRefreshAll();
  });
  const decideWiki = (revId: string, decision: "approve" | "reject") => run(`wiki-${revId}-${decision}`, async () => {
    await api.decideWikiCandidate(token, revId, decision, `Web Wiki 审核：${decision}`);
    toast.success(decision === "approve" ? "已合入该 Wiki 候选修订" : "已驳回该 Wiki 候选修订"); await load(true); if (view === "history") await loadHistory(); await onRefreshAll();
  });
  const governanceTotal = govData.pending_assets.length + govData.pending_wiki_revisions.length;
  const pendingTotal = requests.length + governanceTotal + pendingSkills.length + collabTodos.pending_collab_approvals.length;
  const isGlobalApprover = currentUser?.global_role === "super_admin" || currentUser?.global_role === "sub_admin";
  const hasOtherApplicants = requests.some((r) => r.applicant_user_id !== currentUser?.id);
  const showFeishuApprovalTip = Boolean(currentUser && (isGlobalApprover || hasOtherApplicants));
  const pendingPermCount = permRequests.filter((r) => r.status === "pending").length;
  const refreshBtn = <Button variant="outline" size="xs" icon={REFRESH_ICON} loading={relayLoading} onClick={() => void loadExtras()}>刷新</Button>;
  const pair = (keyPrefix: string, onDecide: (d: "approve" | "reject") => void, labels: [string, string], icon?: React.ReactNode, size: "xs" | "sm" = "sm") => (
    <div className="flex shrink-0 flex-wrap items-center gap-2">
      <Button variant="success" size={size} icon={icon} loading={busy === `${keyPrefix}-approve`} disabled={busy === `${keyPrefix}-reject`} onClick={() => onDecide("approve")}>{labels[0]}</Button>
      <Button variant="danger-outline" size={size} loading={busy === `${keyPrefix}-reject`} disabled={busy === `${keyPrefix}-approve`} onClick={() => onDecide("reject")}>{labels[1]}</Button>
    </div>
  );
  return (
    <div className="ui-fade-in space-y-3">
      {mode === "all" && (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <Tabs<ApprovalView>
            label="待办四组视图"
            value={view}
            onChange={setView}
            items={[
              { key: "assigned", label: `派给我的 (${collabTodos.assigned_to_me.length})` },
              { key: "ai_drafts", label: `AI 已起草·等我确认 (${collabTodos.ai_drafts_waiting_me.length})` },
              { key: "pending", label: `等我审批 (${pendingTotal})` },
              { key: "history", label: `已完成 (${collabTodos.completed_recent.length + history.length})` },
            ]}
          />
          <Button variant="outline" size="sm" loading={loading || historyLoading} onClick={() => { void load(); if (view === "history") void loadHistory(); }}>刷新待办</Button>
        </div>
      )}
      {mode === "all" && view === "assigned" ? (
        <Card className="overflow-hidden">
          <Section icon={Clock} title={`派给我的任务 (${collabTodos.assigned_to_me.length})`} desc="实时按 SQL 权限聚合所有协作项目中指派给你且待推进的任务，逾期项优先排前。">
            {loading ? <LoadingRows /> : collabTodos.assigned_to_me.length === 0 ? <Empty icon={CheckCircle2}>当前没有派给你的待办任务</Empty> : collabTodos.assigned_to_me.map((item) => (
              <Row key={item.id}>
                <div className="min-w-0 flex-1">
                  <TitleLine>
                    {item.step_code && <Chip>{item.step_code}</Chip>}
                    <span className="truncate">{item.title}</span>
                    <Badge tone="blue">{item.drawer_name}</Badge>
                    {item.is_overdue && <Badge tone="red">已逾期</Badge>}
                    <StatusBadge status={item.status} />
                  </TitleLine>
                  <Meta>目标：{item.goal_title || "协作目标"}{item.due_at ? ` · 截止 ${new Date(item.due_at).toLocaleString()}` : ""}{item.progress_note ? ` · 最新进展：${item.progress_note}` : ""}</Meta>
                </div>
                {onOpenCollabDrawer && (
                  <Button size="sm" variant="primary-soft" icon={<ExternalLink className="h-3.5 w-3.5" />} onClick={() => onOpenCollabDrawer(item.drawer_id, "tasks")}>
                    去处理
                  </Button>
                )}
              </Row>
            ))}
          </Section>
        </Card>
      ) : mode === "all" && view === "ai_drafts" ? (
        <Card className="overflow-hidden">
          <Section icon={Sparkles} title={`AI 已起草 · 等我确认 (${collabTodos.ai_drafts_waiting_me.length})`} desc="AI 只能提交草稿，必须由真人看过点头才算验收通过（严禁 AI 自审）。">
            {loading ? <LoadingRows /> : collabTodos.ai_drafts_waiting_me.length === 0 ? <Empty icon={Inbox}>暂无等待你确认的 AI 草稿</Empty> : collabTodos.ai_drafts_waiting_me.map((item) => (
              <Row key={item.id}>
                <div className="min-w-0 flex-1">
                  <TitleLine>
                    {item.step_code && <Chip>{item.step_code}</Chip>}
                    <span className="truncate">{item.title}</span>
                    <Badge tone="blue">{item.drawer_name}</Badge>
                    <Badge tone="amber">待真人确认</Badge>
                  </TitleLine>
                  <Meta>目标：{item.goal_title || "协作目标"}{item.deliverable_note ? ` · 交付说明：${item.deliverable_note.slice(0, 140)}` : ""}</Meta>
                </div>
                {onOpenCollabDrawer && (
                  <Button size="sm" variant="primary" icon={<Check className="h-3.5 w-3.5" />} onClick={() => onOpenCollabDrawer(item.drawer_id, "tasks")}>
                    去查看并确认
                  </Button>
                )}
              </Row>
            ))}
          </Section>
        </Card>
      ) : (view === "pending" || mode === "relay") ? (
        <Card className="divide-y divide-black/[0.05] overflow-hidden">
          {mode === "all" && (
            <>
              <Section icon={Sparkles} title={`协作计划变更与高危动作待确认 (${collabTodos.pending_collab_approvals.length})`} desc="集中汇总所有协作空间里待确认的计划变更 Diff 提案与高危外部动作门闸。">
                {loading ? <LoadingRows /> : collabTodos.pending_collab_approvals.length === 0 ? <Empty icon={Inbox}>暂无待审批的协作计划变更或高危动作</Empty> : collabTodos.pending_collab_approvals.map((item) => (
                  <Row key={`${item.kind}-${item.id}`}>
                    <div className="min-w-0 flex-1">
                      <TitleLine>
                        <Badge tone={item.kind === "action_gate" ? "red" : "amber"}>{item.kind === "action_gate" ? "高危动作" : "计划变更 Diff"}</Badge>
                        <span className="truncate">{item.title}</span>
                        <Badge tone="blue">{item.drawer_name}</Badge>
                      </TitleLine>
                      <Meta>
                        {item.goal_title ? `目标：${item.goal_title} · ` : ""}
                        {item.changes_count ? `涉及 ${item.changes_count} 项任务变更 · ` : ""}
                        发起于 {new Date(item.created_at).toLocaleString()}
                      </Meta>
                    </div>
                    {onOpenCollabDrawer && (
                      <Button size="sm" variant="primary-soft" icon={<ExternalLink className="h-3.5 w-3.5" />} onClick={() => onOpenCollabDrawer(item.drawer_id, item.kind === "action_gate" ? "chat" : "tasks")}>
                        去审批
                      </Button>
                    )}
                  </Row>
                ))}
              </Section>
              <Section icon={ClipboardList} title={`空间访问申请审批 (${requests.length})`}>
                {showFeishuApprovalTip && (
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-2xl bg-[#fafafa] px-3.5 py-2.5">
                    <span className="flex items-center gap-1.5 text-xs text-[#666668]"><InfoTip label="若您已在【我的助手】确认开放审批权限给自己的助手，也可直接在飞书私聊回复数字 1 通过、2 驳回、3 看详情与缩略图、4 看全文摘要。">飞书私聊可审批</InfoTip><span>飞书私聊可审批</span></span>
                    {onOpenAssistants && <Button variant="outline" size="xs" onClick={onOpenAssistants}>去我的助手确认权限</Button>}
                  </div>
                )}
                {loading ? <LoadingRows /> : requests.length === 0 ? <Empty icon={Inbox}>暂无待审批访问申请</Empty> : requests.map((r) => (
                  <Row key={r.id}>
                    <div className="min-w-0 flex-1">
                      <TitleLine><span>{r.applicant_name}</span><span className="text-xs font-normal text-[#666668]">申请访问</span><Badge tone="blue">{r.drawer_name}</Badge><StatusBadge status={r.status} /></TitleLine>
                      <Meta>期望权限：{accessRoleLabel(r.requested_role)} {r.requested_expires_days ? `(${r.requested_expires_days}天)` : "(长期)"} · 理由：{r.reason || "无"}</Meta>
                    </div>
                    {pair(`access-${r.id}`, (d) => void decideAccess(r, d), ["通过", "驳回"], CHECK_ICON)}
                  </Row>
                ))}
              </Section>
              <Section icon={ShieldCheck} title={`功能权限申请 (${pendingPermCount} 待处理)`}
                desc={canManageRbac ? "审批员工发起的管理/功能权限申请，通过后自动生效并写入审计日志。" : "查看你发起的功能权限申请进度。"}
                action={<Button variant="outline" size="xs" onClick={() => setPermReqOpen(true)}>+ 申请功能权限</Button>}>
                {permRequests.length === 0 ? <p className="py-3 text-xs text-[#666668]">暂无功能权限申请记录</p> : permRequests.map((pr) => (
                  <Row key={pr.id}>
                    <div className="min-w-0 flex-1">
                      <TitleLine><span>{pr.applicant_name || "员工"}</span><span className="text-xs font-normal text-[#666668]">申请</span><Badge tone="blue">{pr.permission_label}</Badge><StatusBadge status={pr.status} /></TitleLine>
                      <Meta>理由：{pr.reason || "无"}{pr.decided_by_name ? ` · 处理人：${pr.decided_by_name}` : ""}</Meta>
                    </div>
                    {canManageRbac && pr.status === "pending" && pr.applicant_user_id !== currentUser?.id && pair(`perm-${pr.id}`, (decision) => void run(`perm-${pr.id}`, async () => {
                      await api.decidePermissionRequest(token, pr.id, decision); toast.success(decision === "approve" ? "已通过并自动生效" : "已驳回申请"); await load(true);
                    }), ["通过", "驳回"], CHECK_ICON)}
                  </Row>
                ))}
              </Section>
              <Section icon={FileCheck} title={`公共空间入库与 Wiki 候选审核 (${governanceTotal})`}
                action={configurableDrawers.length > 0 && <Button variant="outline" size="xs" icon={<SlidersHorizontal className={SM_ICON} strokeWidth={1.75} aria-hidden="true" />} onClick={() => setPromptOpen((v) => !v)}>{promptOpen ? "收起审阅提示词" : "配置 AI 审阅提示词"}</Button>}>
                {promptOpen && activePromptDrawer && (
                  <div className="mb-3 space-y-2.5 rounded-2xl bg-[#fafafa] p-3.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="flex items-center gap-1.5 text-xs font-semibold text-[#111112]">动态审阅标准<InfoTip label="代码只约束星级、匹配度与格式，判断标准由你写。">代码约束格式，你写标准</InfoTip></span>
                      <Select aria-label="选择配置审阅提示词的空间" className="ui-input-sm w-auto" value={activePromptDrawer.id} onChange={(e) => { setPromptDrawerId(e.target.value); setPromptDraft(configurableDrawers.find((d) => d.id === e.target.value)?.review_prompt || ""); }}>
                        {configurableDrawers.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                      </Select>
                    </div>
                    <Textarea className="ui-input-sm" rows={3} maxLength={1200} value={promptDraft} onChange={(e) => setPromptDraft(e.target.value)} placeholder="留空则继承「管理后台 → 审批与提示词」中的全局模板；仅当本空间有特殊标准时才填写。" />
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="flex items-center gap-1.5 text-[11px] leading-5 text-[#666668]"><span>{activePromptDrawer.review_prompt ? "本空间自定义规则" : "继承全局模板"}</span><InfoTip label="飞书点「AI 要点」会立即按新规则重评。">改后即时生效</InfoTip></span>
                      <div className="flex flex-wrap gap-2">
                        {onOpenPromptsAdmin && <Button variant="outline" size="xs" onClick={onOpenPromptsAdmin}>前往全局提示词</Button>}
                        <Button variant="outline" size="xs" disabled={busy === `prompt-${activePromptDrawer.id}` || !activePromptDrawer.review_prompt} onClick={() => void saveReviewPrompt("")}>恢复默认</Button>
                        <Button variant="primary" size="xs" loading={busy === `prompt-${activePromptDrawer.id}`} onClick={() => void saveReviewPrompt(promptDraft)}>保存提示词</Button>
                      </div>
                    </div>
                  </div>
                )}
                {loading ? <LoadingRows h="h-16" /> : governanceTotal === 0 ? <Empty icon={Inbox}>暂无待监管审核的文件投稿或 Wiki 候选改写</Empty> : (
                  <>
                    {govData.pending_assets.map((a) => {
                      const ra = a.review_assessment;
                      const starTone = !ra ? "gray" : ra.stars >= 4 ? "green" : ra.stars <= 2 ? "red" : "amber";
                      const approveLabel = a.can_skip_stage1 ? "直接终审发布" : a.publish_status === "pending_stage1" && a.governance_mode === "two_tier" ? "初审通过" : "批准发布";
                      return (
                        <Row key={a.id}>
                          <div className="min-w-0 flex-1">
                            <TitleLine>
                              <span>《{a.title}》</span><StatusBadge status={a.publish_status} /><Badge tone="gray">{a.drawer_name}</Badge>
                              {ra && <Badge tone={starTone}>{ra.stars_text} {ra.recommendation_label}</Badge>}
                              {ra?.kb_match_label && <Badge tone="blue">匹配：{ra.kb_match_label}</Badge>}<SubText>#{a.id.slice(0, 6)}</SubText>
                            </TitleLine>
                            <Meta>投稿人：{a.creator_name} · 空间策略：{governanceModeLabel(a.governance_mode)}</Meta>
                            {ra ? (
                              <div className="mt-1 space-y-0.5 text-xs leading-5 text-[#666668]">
                                {ra.content_brief && <p>内容：{ra.content_brief}</p>}
                                <p>理由：{ra.reason}{ra.matched_refs?.length ? `（参考现有库：${ra.matched_refs.join("、")}）` : ""} · <span className="text-[#8e8e93]">{CRITERIA_LABEL[ra.criteria_source || "default"] || "系统默认规则"}</span></p>
                              </div>
                            ) : (a.ai_summary && <Meta>内容摘要：{a.ai_summary}</Meta>)}
                          </div>
                          {pair(`asset-${a.id}`, (d) => void decideAsset(a.id, d, a.can_skip_stage1 ? "总监管跳过初审直接终审发布" : "Web 审批通过"), [approveLabel, "驳回"])}
                        </Row>
                      );
                    })}
                    {govData.pending_wiki_revisions.map((w) => (
                      <Row key={w.revision_id} stack>
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <TitleLine><BookOpen className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} aria-hidden="true" /><span>Wiki 候选修订：{w.page_title} (v{w.revision_num})</span><Badge tone="gray">{w.drawer_name}</Badge></TitleLine>
                          {pair(`wiki-${w.revision_id}`, (d) => void decideWiki(w.revision_id, d), ["合入主干", "驳回"], undefined, "xs")}
                        </div>
                        <p className="text-xs leading-5 text-[#666668]">{w.change_summary}</p>
                        {w.diff_patch && <pre className="max-h-32 overflow-auto whitespace-pre-wrap break-all rounded-xl bg-[#fafafa] p-2.5 text-[11px] leading-5 text-[#3a3a3c]">{w.diff_patch}</pre>}
                      </Row>
                    ))}
                  </>
                )}
              </Section>
              {canReviewSkill && (
                <Section icon={Library} title={`技能库待审核投稿 (${pendingSkills.length})`} desc="审核通过后全员可在「技能与模板库」一键克隆；来源助手密钥已阻断剥离，克隆从零继承权限与密钥。" action={refreshBtn}>
                  {pendingSkills.length === 0 ? <Empty icon={Library}>暂无待审核技能包</Empty> : pendingSkills.map((pkg) => {
                    const stripped = Array.isArray(pkg.redaction_report_json?.stripped_fields) ? (pkg.redaction_report_json.stripped_fields as string[]) : [];
                    return (
                      <Row key={pkg.id}>
                        <div className="min-w-0 flex-1">
                          <TitleLine><span>{pkg.name}</span><Badge tone="purple">{pkg.category}</Badge><Badge tone="gray">v{pkg.version_num}</Badge><SubText>作者：{pkg.author_name || pkg.author_user_id.slice(0, 8)}</SubText></TitleLine>
                          <Meta>{pkg.summary || "（无摘要）"}</Meta>
                          <p className="mt-1 text-[11px] leading-5 text-[#666668]">技能 {pkg.skills_json?.length || 0} 个 · 快捷语 {pkg.quick_prompts_json?.length || 0} 条 · 巡检模板 {pkg.patrol_templates_json?.length || 0} 个{stripped.length > 0 ? ` · 已剥离：${stripped.join("、")}` : ""}</p>
                        </div>
                        {pair(`skill-${pkg.id}`, (d) => void reviewSkill(pkg, d), ["通过上架", "驳回"], CHECK_ICON, "xs")}
                      </Row>
                    );
                  })}
                </Section>
              )}
            </>
          )}
          {mode === "relay" && (
            <>
              <Section icon={Send} title={`跨部门接力收件箱 (${relayInbox.length})`} desc="可在此采纳、提修改意见或转发到本部门空间（完整保留最源头血缘）；飞书私聊回复「采纳/意见/预览 rxxxxx」同样生效。" action={refreshBtn}>
                {relayInbox.length === 0 ? <Empty icon={Inbox}>暂无接力推荐</Empty> : relayInbox.map((relay) => {
                  const meta = relayBadge(relay.status), actionable = relay.status === "sent" || relay.status === "changes_requested";
                  return (
                    <Row key={relay.id} stack>
                      <div>
                        <TitleLine><Chip>#{relay.short_code}</Chip><span>{relay.source_asset_title}</span><Badge tone={meta.tone}>{meta.label}</Badge><Badge tone={relay.risk_level === "high" ? "red" : relay.risk_level === "medium" ? "amber" : "green"}>风险：{relay.risk_level}</Badge></TitleLine>
                        <Meta>{relay.sender_name} 推荐自【{relay.source_drawer_name}】v{relay.source_version_num} · 方式 {relay.relay_mode} · {new Date(relay.created_at).toLocaleString()}</Meta>
                        {relay.recommendation_note && <p className="mt-1.5 rounded-xl bg-[#0071e3]/[0.06] px-3 py-1.5 text-xs leading-5 text-[#005bb9]">推荐语：{relay.recommendation_note}</p>}
                        {relay.feedback_note && <p className="mt-1 text-[11px] leading-5 text-amber-700">我的意见：{relay.feedback_note}</p>}
                      </div>
                      {actionable && (
                        <div className="space-y-2">
                          <div className="grid gap-2 sm:grid-cols-2">
                            <Input className="ui-input-sm" placeholder="可选备注 / 修改意见" value={relayNote[relay.id] || ""} onChange={(e) => setRelayNote((prev) => ({ ...prev, [relay.id]: e.target.value }))} />
                            <Select className="ui-input-sm min-w-0" value={relayTarget[relay.id] || ""} onChange={(e) => setRelayTarget((prev) => ({ ...prev, [relay.id]: e.target.value }))}>
                              <option value="">选择转发目标空间（本部门/个人）</option>
                              {forwardDrawers.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                            </Select>
                          </div>
                          <div className="flex flex-wrap gap-2">
                            <Button size="xs" icon={CHECK_ICON} loading={relayBusy === `${relay.id}-adopt`} onClick={() => relayAction(relay, "adopt")}>采纳</Button>
                            <Button size="xs" variant="outline" icon={<Sparkles className={SM_ICON} strokeWidth={1.75} aria-hidden="true" />} loading={relayBusy === `${relay.id}-feedback`} onClick={() => relayAction(relay, "feedback")}>提交修改意见</Button>
                            <Button size="xs" variant="outline" icon={<Forward className={SM_ICON} strokeWidth={1.75} aria-hidden="true" />} loading={relayBusy === `${relay.id}-forward`} onClick={() => relayAction(relay, "forward")}>转发到目标空间</Button>
                          </div>
                        </div>
                      )}
                      {relay.status === "forwarded" && <p className="text-[11px] leading-5 text-emerald-700">已转发，保留 Origin 血缘。</p>}
                      {relay.status === "retracted" && <p className="text-[11px] leading-5 text-[#666668]">已撤回，分享失效。</p>}
                    </Row>
                  );
                })}
              </Section>
              <Section icon={Forward} title={`我发出的接力 (${relaySent.length})`} action={refreshBtn}>
                {relaySent.length === 0 ? <Empty icon={Send}>还没有发出过接力推荐</Empty> : relaySent.map((relay) => {
                  const meta = relayBadge(relay.status);
                  return (
                    <Row key={relay.id}>
                      <div className="min-w-0 flex-1">
                        <TitleLine><Chip>#{relay.short_code}</Chip><span className="truncate">{relay.source_asset_title}</span><Badge tone={meta.tone}>{meta.label}</Badge></TitleLine>
                        <Meta>发给 {relay.recipient_name} · {new Date(relay.created_at).toLocaleString()}{relay.feedback_note ? ` · 对方意见：${relay.feedback_note}` : ""}</Meta>
                      </div>
                      {relay.status !== "retracted" && <Button size="xs" variant="danger-outline" loading={relayBusy === `${relay.id}-retract`} onClick={() => relayAction(relay, "retract")}>撤回</Button>}
                    </Row>
                  );
                })}
              </Section>
            </>
          )}
        </Card>
      ) : mode === "all" ? (
        <Card className="divide-y divide-black/[0.05] overflow-hidden">
          {collabTodos.completed_recent.length > 0 && (
            <Section icon={CheckCircle2} title={`近期已完成协作任务 (${collabTodos.completed_recent.length})`}>
              {collabTodos.completed_recent.map((item) => (
                <Row key={item.id}>
                  <div className="min-w-0 flex-1">
                    <TitleLine>
                      {item.step_code && <Chip>{item.step_code}</Chip>}
                      <span className="truncate">{item.title}</span>
                      <Badge tone="green">已完成</Badge>
                      <Badge tone="gray">{item.drawer_name}</Badge>
                    </TitleLine>
                    <Meta>目标：{item.goal_title || "协作目标"} · 更新于 {new Date(item.updated_at).toLocaleString()}</Meta>
                  </div>
                  {onOpenCollabDrawer && (
                    <Button size="xs" variant="outline" onClick={() => onOpenCollabDrawer(item.drawer_id, "tasks")}>查看</Button>
                  )}
                </Row>
              ))}
            </Section>
          )}
          <Section icon={History} title={`审批已处理记录 (${history.length})`} desc="按时间倒序展示通过、驳回、撤回及总监管跳过初审记录；完整记录仍保留在「管理后台 → 审计与血缘」。"
            action={onOpenAuditAdmin && <Button variant="outline" size="xs" onClick={onOpenAuditAdmin}>前往审计与血缘</Button>}>
            <div className="max-h-[520px] overflow-auto">
              <table className="ui-table min-w-[720px] text-xs">
                <thead className="sticky top-0 bg-white"><tr>{HISTORY_COLS.map((h) => <th key={h}>{h}</th>)}</tr></thead>
                <tbody>
                  {historyLoading ? [0, 1, 2, 3].map((i) => <tr key={i}><td colSpan={7} className="py-2.5"><Skeleton className="h-4 w-full" /></td></tr>)
                    : history.length === 0 ? <tr><td colSpan={7} className="py-8 text-center text-[#8e8e93]">暂无已处理的审批记录</td></tr>
                    : history.map((item) => (
                      <tr key={item.id}>
                        <td className="whitespace-nowrap text-[#666668]">{new Date(item.occurred_at).toLocaleString()}</td>
                        <td className="text-[#3a3a3c]">{item.drawer_name}</td>
                        <td className="font-medium text-[#111112]">《{item.target_title}》{item.skipped_stage1 && <span className="ml-1 rounded-md bg-[#0071e3]/10 px-1.5 py-0.5 text-[11px] text-[#0062c4]">直接终审</span>}</td>
                        <td><StatusBadge status={item.status} /></td>
                        <td className="text-[#3a3a3c]">{item.actor_name}</td>
                        <td><span className="rounded-full bg-[#f3f4f5] px-2 py-0.5 text-[11px] text-[#666668]">{item.auth_mode_label}</span></td>
                        <td className="text-[11px] text-[#666668]">{item.note || "—"}</td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          </Section>
        </Card>
      ) : null}
      {permReqOpen && <PermissionRequestModal token={token} onClose={() => setPermReqOpen(false)} onSubmitted={() => void load(true)} />}
    </div>
  );
}
export function AuditLogTable({ rows, onOrigin }: { rows: AuditEntry[]; onOrigin: (id: string) => void }) {
  return (
    <div className="max-h-[calc(100dvh-420px)] min-h-[260px] overflow-auto rounded-xl border border-black/[0.06]" tabIndex={0} role="region" aria-label="审计记录">
      <table className="ui-table min-w-[720px] text-xs">
        <thead className="sticky top-0 bg-white"><tr>{AUDIT_COLS.map((label) => <th scope="col" key={label}>{label}</th>)}</tr></thead>
        <tbody>
          {rows.map((row) => {
            const agent = auditSource(row) === "agent", originId = row.origin_id, denied = row.result.startsWith("denied");
            const actorLabel = row.actor_user_id ? row.actor_name || "未知员工" : "系统";
            return (
              <tr key={row.id} className="align-top">
                <td className="whitespace-nowrap text-[#666668]"><time dateTime={row.occurred_at}>{new Date(row.occurred_at).toLocaleString()}</time></td>
                <td className="max-w-[190px]">
                  <p className="truncate whitespace-nowrap font-semibold text-[#111112]" title={actorLabel}>{actorLabel}</p>
                  {row.actor_user_id && <p className="mt-0.5 max-w-[180px] truncate whitespace-nowrap text-[11px] text-[#666668]" title={`员工 ID ${row.actor_user_id}`}>员工 ID {row.actor_user_id}</p>}
                  <p className="mt-0.5 whitespace-nowrap text-[11px] text-[#666668]">{AUTH_MODE_LABEL[row.auth_mode] ?? row.auth_mode}</p>
                  {agent && <p className="mt-0.5 max-w-[180px] truncate whitespace-nowrap text-[11px] text-[#666668]" title={`Agent 凭证 ID ${row.agent_token_id ?? "未记录"}`}>Agent 凭证 ID {row.agent_token_id ?? "未记录"}</p>}
                </td>
                <td className="break-all font-mono text-[#111112]">{row.action}</td>
                <td className="max-w-[300px]">
                  <p className="truncate whitespace-nowrap text-[#111112]" title={`${row.target_type}${row.target_id ? ` · ${row.target_id}` : ""}`}>{row.target_type}{row.target_id && ` · ${row.target_id}`}</p>
                  {originId && <button type="button" title={originId} onClick={() => onOrigin(originId)} className="mt-1 block max-w-[280px] truncate whitespace-nowrap text-left text-[#0071e3] underline-offset-2 hover:underline focus-visible:outline-2">源头 {originId}</button>}
                  {!!Object.keys(row.detail_json).length && (
                    <details className="mt-1"><summary className="cursor-pointer whitespace-nowrap text-[#666668]">查看脱敏详情</summary><pre className="mt-1 max-h-40 overflow-auto whitespace-pre-wrap break-all rounded-lg bg-[#fafafa] p-2">{JSON.stringify(row.detail_json, null, 2)}</pre></details>
                  )}
                </td>
                <td className="max-w-[180px]">
                  {denied ? <Badge tone="red">{AUDIT_DENIED_LABEL[row.result] ?? "已拦截"}</Badge> : <StatusBadge status={row.result} />}
                  {(agent || row.delegation_grant_id) && <p className="mt-1 max-w-[170px] truncate whitespace-nowrap text-[11px] text-[#666668]" title={`授权 ID ${row.delegation_grant_id ?? "未记录"}`}>授权 ID {row.delegation_grant_id ?? "未记录"}</p>}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
export function OrgAuditPanel({ token }: OrgAuditProps) {
  const [draft, setDraft] = useState(EMPTY_AUDIT_FILTERS), [query, setQuery] = useState(EMPTY_AUDIT_FILTERS);
  const [result, setResult] = useState<{ token: string; query: typeof EMPTY_AUDIT_FILTERS; logs: AuditEntry[]; failed: boolean }>();
  useEffect(() => {
    const { source: _, ...filters } = query;
    let current = true;
    api.listAuditLogs(token, filters).then(
      (logs) => { if (current) setResult({ token, query, logs, failed: false }); },
      () => { if (current) setResult({ token, query, logs: [], failed: true }); },
    );
    return () => { current = false; };
  }, [token, query]);
  const active = result?.token === token && result.query === query ? result : undefined;
  const rows = (active?.logs ?? []).filter((row) => !query.source || auditSource(row) === query.source);
  const apply = (f: typeof EMPTY_AUDIT_FILTERS) => setQuery({ ...f, drawer_id: f.drawer_id.trim(), origin_id: f.origin_id.trim(), action: f.action.trim() });
  const exportCsv = () => {
    const url = URL.createObjectURL(new Blob([auditCsv(rows)], { type: "text/csv;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url; link.download = `drawer-audit-${new Date().toISOString().slice(0, 10)}.csv`;
    document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  return (
    <div className="ui-fade-in space-y-3">
      <Card className="p-5 sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex min-w-0 items-center gap-3">
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[#f3f4f5] text-[#111112]"><ShieldCheck className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" /></span>
            <div className="flex items-center gap-1.5">
              <h3 className="ui-title whitespace-nowrap">双署名安全审计与血缘</h3>
              <InfoTip label="操作记录只增不删。AI 代操作同时记录责任人、凭证 ID 和委托授权。仅查询最近 500 条授权结果；来源筛选和 CSV 导出使用本次查询结果。记录与 CSV 自动隐藏已识别的凭证和签名，导出文件仍含审计信息，请妥善保管。">操作记录只增不删。AI 代操作同时记录责任人、凭证 ID 和委托授权。仅查询最近 500 条授权结果；来源筛选和 CSV 导出使用本次查询结果。记录与 CSV 自动隐藏已识别的凭证和签名，导出文件仍含审计信息，请妥善保管。</InfoTip>
            </div>
          </div>
          <Button variant="outline" disabled={!rows.length} onClick={exportCsv}>导出审计 CSV</Button>
        </div>
        <form className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4" aria-label="筛选审计记录" onSubmit={(e) => { e.preventDefault(); apply(draft); }}>
          <Field label="来源">
            <Select value={draft.source} onChange={(e) => setDraft({ ...draft, source: e.target.value as AuditSource })}>
              <option value="">全部来源</option><option value="web">Web 本人</option><option value="agent">AI 代操作</option><option value="other">后台及短时链接</option>
            </Select>
          </Field>
          <Field label="动作"><Input value={draft.action} placeholder="如 asset.move" maxLength={100} onChange={(e) => setDraft({ ...draft, action: e.target.value })} /></Field>
          <Field label="空间 ID"><Input value={draft.drawer_id} pattern={UUID_PATTERN} title="请输入完整的空间 UUID" placeholder="输入完整 UUID" onChange={(e) => setDraft({ ...draft, drawer_id: e.target.value.trim() })} /></Field>
          <Field label="源头 ID"><Input value={draft.origin_id} pattern={UUID_PATTERN} title="请输入完整的源头 UUID" placeholder="输入完整 UUID" onChange={(e) => setDraft({ ...draft, origin_id: e.target.value.trim() })} /></Field>
          <div className="flex flex-wrap gap-2 sm:col-span-2 xl:col-span-4">
            <Button type="submit">应用筛选</Button>
            <Button variant="outline" onClick={() => { setDraft(EMPTY_AUDIT_FILTERS); apply(EMPTY_AUDIT_FILTERS); }}>清除筛选</Button>
            <Button variant="outline" disabled={!active} onClick={() => apply(query)}>刷新日志</Button>
          </div>
        </form>
        {active && !active.failed && <p className="mt-3 text-xs text-[#666668]" role="status">已显示 {rows.length} 条</p>}
        <div className="mt-3">
          {!active ? <div aria-busy="true" aria-label="正在加载审计记录" className="space-y-2">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-8 w-full" />)}</div>
            : active.failed ? <p role="alert" className="rounded-xl bg-red-50 px-3.5 py-2.5 text-xs text-red-700">无法加载审计日志，请刷新重试。</p>
            : rows.length === 0 ? <EmptyState icon={ShieldCheck} className="py-8 text-[13px]">暂无符合条件的审计日志</EmptyState>
            : <AuditLogTable rows={rows} onOrigin={(origin_id) => { const f = { ...query, origin_id }; setDraft(f); apply(f); }} />}
        </div>
      </Card>
    </div>
  );
}
