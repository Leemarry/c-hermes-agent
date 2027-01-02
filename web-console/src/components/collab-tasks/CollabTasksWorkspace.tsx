"use client";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  AlertCircle, Archive, ArrowLeft, BookmarkPlus, CheckCircle2, Clock, FileStack, ListTodo, MessageSquare,
  MoreHorizontal, Pencil, Plus, RefreshCw, RotateCcw, Sparkles, Target,
} from "lucide-react";
import { AiMark, Badge, Button, CloseButton, EmptyState, InfoTip, MenuSelect, Modal, Skeleton, Tabs, btnClass, cn, useToast } from "@/components/ui";
import "./collab-tasks.css";
import { PreviewWorkbench } from "@/components/preview/PreviewWorkbench";
import {
  closePreviewTab, detectPreviewKind, isTextPreviewKind,
  openPreviewTab, updatePreviewTab, type PreviewTab,
} from "@/components/preview/previewLogic";
import { RunProgressCard } from "@/components/run-progress/RunProgressCard";
import { useRunEventStream } from "@/components/run-progress/useRunEventStream";
import { api as kernelApi, getStoredToken } from "@/lib/api";
import type { User } from "@/lib/types";
import { assetContentPath, cancelHarnessRun, decideProposalAndResume, listHarnessRuns, resumeActionGate, startHarnessRun, type HarnessRunSummary } from "@/lib/space-chat-api";
import {
  createCollabTasksApi, type CollabFlowTemplate, type CollabGoal, type CollabTask, type CollabUserOption,
  type FlowTemplateApplyPayload, type GoalCreatePayload, type GoalGraph, type GoalStatus, type GoalUpdatePayload,
  type PlanChangeProposal, type ProposalDecisionAction, type TaskCreatePayload,
  type TaskDeliverableSubmitPayload, type TaskOutputFormat, type TaskReviewAction,
  type TaskStatus, type TaskUpdatePayload,
} from "@/lib/collab-tasks-api";
import { AiBreakdownModal } from "./AiBreakdownModal";
import { FlowTemplateEmptyCards, ManageTemplatesModal, SaveAsTemplateModal } from "./FlowTemplatePanel";
import { GoalOverviewCard } from "./GoalOverviewCard";
import { KanbanView } from "./KanbanView";
import { PlanChangeProposalCard } from "./PlanChangeProposalCard";
import { CreateGoalModal, CreateTaskModal, EditGoalModal, type SkillOption } from "./TaskCreateModals";
import { TaskDetailModal } from "./TaskDetailModal";
import { TaskGraphView } from "./TaskGraphView";
import { TaskListView } from "./TaskListView";
import { TeamProgressView } from "./TeamProgressView";
import { applyServerTaskUpdates, computeUnlockedTaskIds, filterTasksByQuickScope, goalStatusLabel, planTaskMove, type CollabTaskView, type QuickTaskFilter } from "./collabTasksLogic";

const VIEW_ITEMS: ReadonlyArray<{ key: CollabTaskView; label: string }> = [
  { key: "kanban", label: "看板" }, { key: "graph", label: "连线图" }, { key: "list", label: "列表" }, { key: "team", label: "团队进度" },
];
const QUICK_FILTER_ITEMS: ReadonlyArray<{ key: QuickTaskFilter; label: string }> = [
  { key: "all", label: "全部" },
  { key: "mine", label: "我负责的" },
  { key: "awaiting_review", label: "等我确认" },
  { key: "due_soon", label: "快到期与逾期" },
];
type WorkspaceModal = "none" | "goal" | "task" | "editGoal" | "archive" | "breakdown" | "saveTemplate" | "manageTemplates";
type HeaderMenuAction = { key: string; label: string; icon: React.ReactNode; onSelect: () => void; className?: string };

function HeaderMoreMenu({ actions, label = "更多操作" }: { actions: HeaderMenuAction[]; label?: string }) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ right: number; top: number } | null>(null);
  const [mounted, setMounted] = useState(false);
  const btnRef = useRef<HTMLButtonElement | null>(null);
  const popRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => setMounted(true), []);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => { const t = e.target as Node | null; if (t && !btnRef.current?.contains(t) && !popRef.current?.contains(t)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("pointerdown", onDown); document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("pointerdown", onDown); document.removeEventListener("keydown", onKey); };
  }, [open]);
  if (actions.length === 0) return null;
  const toggle = () => {
    if (!open && btnRef.current) {
      const r = btnRef.current.getBoundingClientRect();
      setPos({ right: Math.max(8, window.innerWidth - r.right), top: r.bottom + 6 });
    }
    setOpen((p) => !p);
  };
  return (
    <>
      <button ref={btnRef} type="button" className="ui-icon-btn h-9 w-9" aria-label={label} title={label} aria-haspopup="menu" aria-expanded={open} onClick={toggle}>
        <MoreHorizontal className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
      </button>
      {mounted && open && pos && createPortal(
        <div ref={popRef} role="menu" aria-label={label} className="ui-menu collab-menu-pop fixed z-[70] w-[190px]" style={{ right: pos.right, top: pos.top }}>
          {actions.map((a) => (
            <button key={a.key} type="button" role="menuitem" className={cn("ui-menu-item collab-menu-item", a.className)} onClick={() => { setOpen(false); a.onSelect(); }}>
              <span className="collab-menu-item-icon" aria-hidden="true">{a.icon}</span>{a.label}
            </button>
          ))}
        </div>, document.body,
      )}
    </>
  );
}

/** 协作空间任务工作区：看板 / 连线图 / 列表共用 graph 状态，成员严格按空间 ACL 拉取，画布拖拽坐标落库。 */
export function CollabTasksWorkspace({
  drawerId, embedded = false, tokenProp = null, drawerName, onOpenChat, canEdit, active = true, allCompanyUsers = [],
}: {
  drawerId: string; embedded?: boolean; tokenProp?: string | null; drawerName?: string;
  onOpenChat?: () => void; canEdit?: boolean; active?: boolean; allCompanyUsers?: User[];
}) {
  const toast = useToast();
  const [ready, setReady] = useState(Boolean(embedded && tokenProp));
  const [token, setToken] = useState<string | null>(tokenProp);
  const [capabilityCanEdit, setCapabilityCanEdit] = useState<boolean | null>(null);

  useEffect(() => {
    if (tokenProp) { setToken(tokenProp); setReady(true); return; }
    const saved = getStoredToken();
    setToken(saved); setReady(true);
  }, [tokenProp]);

  const client = useMemo(() => createCollabTasksApi({ token, drawerId }), [token, drawerId]);
  const [goals, setGoals] = useState<CollabGoal[]>([]);
  const [goalStatusFilter, setGoalStatusFilter] = useState<"active" | "completed" | "all">("active");
  const [goalId, setGoalId] = useState("");
  const [previewTabs, setPreviewTabs] = useState<PreviewTab[]>([]);
  const [activePreviewId, setActivePreviewId] = useState<string | null>(null);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [previewMaximized, setPreviewMaximized] = useState(false);
  const blobUrlsRef = useRef<Record<string, string>>({});

  const revokePreviewBlob = useCallback((tabId: string) => {
    const existing = blobUrlsRef.current[tabId];
    if (existing) { URL.revokeObjectURL(existing); delete blobUrlsRef.current[tabId]; }
  }, []);
  const clearAllPreviewBlobs = useCallback(() => {
    for (const url of Object.values(blobUrlsRef.current)) URL.revokeObjectURL(url);
    blobUrlsRef.current = {};
  }, []);
  useEffect(() => () => clearAllPreviewBlobs(), [clearAllPreviewBlobs]);
  useEffect(() => {
    clearAllPreviewBlobs();
    setPreviewTabs([]); setActivePreviewId(null); setPreviewOpen(false); setPreviewMaximized(false);
  }, [drawerId, clearAllPreviewBlobs]);
  const [graph, setGraph] = useState<GoalGraph | null>(null);
  const [users, setUsers] = useState<CollabUserOption[]>([]);
  const [skills, setSkills] = useState<SkillOption[]>([]);
  const [templates, setTemplates] = useState<CollabFlowTemplate[]>([]);
  const [currentUserId, setCurrentUserId] = useState<string | null>(null);
  const [quickFilter, setQuickFilter] = useState<QuickTaskFilter>("all");
  const [drawerRuns, setDrawerRuns] = useState<HarnessRunSummary[]>([]);
  const [batchBusy, setBatchBusy] = useState(false);
  const [actionGateBusy, setActionGateBusy] = useState(false);
  const [teamRefreshNonce, setTeamRefreshNonce] = useState(0);
  const [loadingGoals, setLoadingGoals] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [graphError, setGraphError] = useState<string | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  const [view, setView] = useState<CollabTaskView>("kanban");
  const [detailTaskId, setDetailTaskId] = useState<string | null>(null);
  const [modal, setModal] = useState<WorkspaceModal>("none");
  const [movingTaskId, setMovingTaskId] = useState<string | null>(null);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const lastRunSigRef = useRef("");
  const [proposalFeedback, setProposalFeedback] = useState<Array<{ proposal: PlanChangeProposal; action: ProposalDecisionAction; note?: string }>>([]);
  const goalIdRef = useRef(goalId); goalIdRef.current = goalId;
  const graphRef = useRef(graph); graphRef.current = graph;
  const mutationSeqRef = useRef(0);

  useEffect(() => {
    if (!token || !ready) return;
    let cancelled = false;
    void kernelApi.me(token).then((u) => {
      if (!cancelled && u?.id) setCurrentUserId(String(u.id));
    }).catch(() => {});
    return () => { cancelled = true; };
  }, [token, ready]);

  useEffect(() => {
    if (canEdit !== undefined || !ready) return;
    if (!token) { setCapabilityCanEdit(null); return; }
    let cancelled = false;
    void kernelApi.listDrawers(token).then((res) => {
      if (cancelled) return;
      const m = [...res.accessible, ...res.discoverable].find((it) => it.id === drawerId);
      setCapabilityCanEdit(m ? m.capabilities.includes("edit_own") : null);
    }).catch(() => { if (!cancelled) setCapabilityCanEdit(null); });
    return () => { cancelled = true; };
  }, [canEdit, ready, token, drawerId]);

  useEffect(() => {
    if (!ready) return;
    if (!token) { setLoadingGoals(false); return; }
    let cancelled = false;
    setLoadingGoals(true); setLoadError(null);
    void (async () => {
      try {
        const list = await client.listGoals();
        if (cancelled) return;
        setGoals(list);
        setGoalId((prev) => (list.some((g) => g.id === prev) ? prev : list[0]?.id ?? ""));
        try {
          const tplRows = await client.listTemplates();
          if (!cancelled) setTemplates(tplRows);
        } catch { /* 模板读取失败不阻断协作主流程 */ }
        try {
          const roster = await client.listMembers();
          if (!cancelled) setUsers(roster.map((u) => ({ id: u.id, display_name: u.display_name, username: u.username })));
        } catch { /* 成员映射不可用时不回退租户全员列表 */ }
        try {
          const resp = await fetch("/api/v1/skill-library/packages?status=published", { headers: { Authorization: `Bearer ${token}` } });
          if (resp.ok) {
            const rows = (await resp.json()) as Array<{ id?: string; name?: string; summary?: string }>;
            if (!cancelled && Array.isArray(rows)) {
              setSkills(rows.filter((r) => r.id && r.name).map((r) => ({ id: String(r.id), name: String(r.name), hint: r.summary || undefined })));
            }
          }
        } catch { /* 无技能库权限时仍可正常使用协作任务 */ }
      } catch (err) {
        if (!cancelled) setLoadError((err as Error).message || "加载协作目标失败");
      } finally { if (!cancelled) setLoadingGoals(false); }
    })();
    return () => { cancelled = true; };
  }, [ready, token, client, reloadNonce]);

  useEffect(() => {
    if (!ready) return;
    if (!goalId) { setGraph(null); setGraphError(null); return; }
    if (!token) return;
    let cancelled = false; setGraphError(null);
    client.getGraph(goalId).then((d) => { if (!cancelled) setGraph(d); }).catch((err) => {
      if (!cancelled) { setGraph(null); setGraphError((err as Error).message || "加载任务失败"); }
    });
    return () => { cancelled = true; };
  }, [ready, goalId, token, client]);

  useEffect(() => {
    if (!active || !ready || !token || !goalId) return;
    let cancelled = false;
    const silentRefresh = async () => {
      if (typeof document !== "undefined" && document.visibilityState !== "visible") return;
      if (modal !== "none") return;
      const seq = mutationSeqRef.current;
      try {
        const [data, runs] = await Promise.all([
          client.getGraph(goalId),
          listHarnessRuns(token, drawerId, { goalId, limit: 30 }).catch(() => [] as HarnessRunSummary[]),
        ]);
        if (cancelled || goalIdRef.current !== goalId || mutationSeqRef.current !== seq) return;
        setGraph(data); setGraphError(null); setDrawerRuns(runs);
      } catch { /* 静默轮询失败不打断编辑 */ }
    };
    void silentRefresh();
    const timer = window.setInterval(() => {
      void silentRefresh();
    }, 5000);
    const onVisible = () => { if (document.visibilityState === "visible") void silentRefresh(); };
    document.addEventListener("visibilitychange", onVisible);
    return () => { cancelled = true; window.clearInterval(timer); document.removeEventListener("visibilitychange", onVisible); };
  }, [active, ready, token, goalId, drawerId, client, modal]);

  const refreshGraph = useCallback(async () => {
    if (!goalId) return;
    const target = goalId;
    try {
      const data = await client.getGraph(target);
      if (goalIdRef.current !== target) return;
      setGraph(data); setGraphError(null);
    } catch (err) {
      if (goalIdRef.current !== target) return;
      const msg = (err as Error).message || "刷新任务失败";
      if (!graphRef.current) setGraphError(msg);
      toast.error(msg);
    }
  }, [client, goalId, toast]);

  const stream = useRunEventStream({ runId: activeRunId, token: token ?? undefined, enabled: Boolean(activeRunId && token) });
  useEffect(() => {
    if (!activeRunId || !token) return;
    if (stream.state.runId !== activeRunId) return;
    const status = stream.state.status;
    if (status === "idle") return;
    const sig = `${stream.state.runId}:${status}:${stream.state.pendingApproval?.proposalId ?? ""}`;
    if (sig === lastRunSigRef.current) return;
    lastRunSigRef.current = sig;
    if (status === "waiting") { toast.info("AI 已给出计划变更提案，请在待确认卡片里查看并确认"); void refreshGraph(); }
    else if (status === "done") { toast.success("AI 协作运行已完成，任务图已同步"); void refreshGraph(); }
    else if (status === "failed") { toast.error(`AI 协作运行失败：${stream.state.errorMessage || "请稍后重试"}`); void refreshGraph(); }
  }, [activeRunId, token, stream.state.runId, stream.state.status, stream.state.pendingApproval, stream.state.errorMessage, refreshGraph, toast]);

  useEffect(() => {
    if (!graph) return;
    const ids = new Set(graph.proposals_pending.map((p) => p.id));
    setProposalFeedback((prev) => (prev.some((it) => ids.has(it.proposal.id)) ? prev.filter((it) => !ids.has(it.proposal.id)) : prev));
  }, [graph]);

  const goal = graph?.goal ?? goals.find((it) => it.id === goalId) ?? null;
  const tasks = graph?.tasks ?? [], edges = graph?.edges ?? [], proposals = graph?.proposals_pending ?? [];
  const filteredTasks = useMemo(
    () => filterTasksByQuickScope(tasks, quickFilter, currentUserId, Date.now()),
    [tasks, quickFilter, currentUserId],
  );
  const runByTaskId = useMemo(() => {
    const map = new Map<string, HarnessRunSummary>();
    for (const run of drawerRuns) {
      if (run.task_id && !map.has(run.task_id)) map.set(run.task_id, run);
    }
    return map;
  }, [drawerRuns]);
  const readyAiCount = useMemo(() => {
    const taskById = new Map(tasks.map((t) => [t.id, t]));
    const upByTask = new Map<string, string[]>();
    for (const e of edges) {
      const list = upByTask.get(e.to_task_id) ?? [];
      list.push(e.from_task_id);
      upByTask.set(e.to_task_id, list);
    }
    return tasks.filter((t) => {
      if (t.executor_kind !== "cloud_ai" || t.status !== "todo") return false;
      const parents = upByTask.get(t.id) ?? [];
      return parents.every((pid) => taskById.get(pid)?.status === "done");
    }).length;
  }, [tasks, edges]);
  const unlockedIds = useMemo(() => computeUnlockedTaskIds(tasks, edges), [tasks, edges]);
  const goalLocked = goal?.status === "archived";
  const hasEditCapability = canEdit ?? capabilityCanEdit ?? true;
  const effectiveCanEdit = hasEditCapability && !goalLocked;
  const detailTask = detailTaskId ? tasks.find((t) => t.id === detailTaskId) ?? null : null;

  const handleMoveTask = useCallback(async (taskId: string, toStatus: TaskStatus, toIndex?: number) => {
    if (!graph || movingTaskId) return;
    if (goalLocked) { toast.error("目标已归档，恢复后才能调整任务状态"); return; }
    const movingGoalId = goalId, snapshot = graph;
    const plan = planTaskMove(graph.tasks, taskId, toStatus, toIndex);
    if (plan.changes.length === 0) return;
    mutationSeqRef.current += 1; setGraph({ ...graph, tasks: plan.tasks }); setMovingTaskId(taskId);
    try {
      const updates: CollabTask[] = [];
      for (const ch of plan.changes) {
        const orig = snapshot.tasks.find((t) => t.id === ch.task_id);
        if (!orig) continue;
        const updated = await client.updateTask(ch.task_id, { status: ch.to_status, kanban_order: ch.to_order, expected_version: orig.version });
        if (goalIdRef.current !== movingGoalId) return;
        updates.push(updated);
      }
      setGraph((prev) => (prev ? { ...prev, tasks: applyServerTaskUpdates(prev.tasks, updates) } : prev));
      if (plan.changes.some((ch) => ch.to_status === "done")) await refreshGraph();
    } catch (err) {
      if (goalIdRef.current === movingGoalId) {
        setGraph(snapshot); toast.error((err as Error).message || "任务更新失败，已恢复原状态");
        if ((err as { status?: number }).status === 409) void refreshGraph();
      }
    } finally { setMovingTaskId(null); }
  }, [client, goalId, goalLocked, graph, movingTaskId, refreshGraph, toast]);

  const handleUpdateTask = useCallback(async (taskId: string, payload: TaskUpdatePayload): Promise<boolean> => {
    if (goalLocked) { toast.error("目标已归档，恢复后才能编辑任务"); return false; }
    const target = goalId;
    const current = graphRef.current?.tasks.find((t) => t.id === taskId);
    if (!current) { toast.error("任务已不存在，请刷新后重试"); void refreshGraph(); return false; }
    try {
      mutationSeqRef.current += 1;
      await client.updateTask(taskId, { ...payload, expected_version: current.version });
      if (goalIdRef.current !== target) return true;
      toast.success("任务已更新"); await refreshGraph(); return true;
    } catch (err) {
      if (goalIdRef.current !== target) return false;
      const status = (err as { status?: number }).status;
      toast.error((err as Error).message || "任务更新失败");
      if (status === 409 || status === 404) void refreshGraph();
      return false;
    }
  }, [client, goalId, goalLocked, refreshGraph, toast]);

  const handleDeleteTask = useCallback(async (taskId: string): Promise<boolean> => {
    if (goalLocked) { toast.error("目标已归档，恢复后才能删除任务"); return false; }
    const target = goalId;
    try {
      mutationSeqRef.current += 1; await client.deleteTask(taskId);
      if (goalIdRef.current !== target) return true;
      setDetailTaskId((p) => (p === taskId ? null : p)); toast.success("任务已删除"); await refreshGraph(); return true;
    } catch (err) {
      if (goalIdRef.current !== target) return false;
      toast.error((err as Error).message || "删除任务失败");
      if ((err as { status?: number }).status === 404) { setDetailTaskId(null); void refreshGraph(); }
      return false;
    }
  }, [client, goalId, goalLocked, refreshGraph, toast]);

  const handleDecide = useCallback(async (proposalId: string, action: ProposalDecisionAction, counterNote?: string) => {
    if (goalLocked) { toast.error("目标已归档，恢复后才能处理提案"); return; }
    const decideGoalId = goalId; mutationSeqRef.current += 1;
    const target = graph?.proposals_pending.find((p) => p.id === proposalId);
    try {
      let resumeError: string | null = null;
      if (token && target?.run_id) {
        resumeError = (await decideProposalAndResume(token, drawerId, proposalId, action, { counterNote, runId: target.run_id })).resumeError;
      } else { await client.decideProposal(proposalId, { action, counter_note: counterNote }); }
      if (goalIdRef.current !== decideGoalId) return;
      setGraph((p) => (p ? { ...p, proposals_pending: p.proposals_pending.filter((it) => it.id !== proposalId) } : p));
      toast.success(action === "approve" ? "已同意，计划已按提案更新" : action === "counter_propose" ? "已提交修改意见，等待 AI 重新拆解" : "已拒绝，原计划不变");
      if (resumeError) toast.error(`计划已确认，但通知 AI 继续执行失败：${resumeError}`);
      if (target?.run_id && token) { lastRunSigRef.current = `waiting:${proposalId}`; setActiveRunId(target.run_id); }
      if (action === "approve") setProposalFeedback((p) => p.filter((it) => it.proposal.id !== proposalId));
      else if (target) {
        const settled: PlanChangeProposal = { ...target, status: action === "counter_propose" ? "counter_proposed" : "rejected", counter_note: counterNote ?? "" };
        setProposalFeedback((p) => [...p.filter((it) => it.proposal.id !== proposalId), { proposal: settled, action, note: counterNote }]);
      }
      await refreshGraph();
    } catch (err) {
      if (goalIdRef.current !== decideGoalId) return;
      toast.error((err as Error).message || "确认失败，请稍后重试"); await refreshGraph();
    }
  }, [client, drawerId, goalId, goalLocked, graph, refreshGraph, token, toast]);

  const handleStartBreakdown = useCallback(async (instruction: string): Promise<boolean> => {
    if (!token) { toast.error("请先登录工作台，再使用 AI 拆解"); return false; }
    if (!goalId) { toast.error("请先选择或创建一个协作目标"); return false; }
    if (goalLocked || !effectiveCanEdit) { toast.error("目标已归档或无编辑权限，不能让 AI 拆解"); return false; }
    const prompt = instruction.trim() || "请把目标拆解为可执行任务并给出依赖";
    try {
      const run = await startHarnessRun(token, { drawer_id: drawerId, goal_id: goalId, room_id: null, prompt });
      lastRunSigRef.current = ""; setActiveRunId(run.id); toast.info("AI 拆解已开始，执行进度显示在任务页顶部"); return true;
    } catch (err) { toast.error((err as Error).message || "启动 AI 拆解失败"); return false; }
  }, [drawerId, effectiveCanEdit, goalId, goalLocked, toast, token]);

  const handleCreateGoal = useCallback(async (payload: GoalCreatePayload): Promise<boolean> => {
    try {
      const created = await client.createGoal(payload);
      setGoals((p) => [created, ...p]); setProposalFeedback([]); setGraphError(null); setGraph(null);
      setActiveRunId(null); lastRunSigRef.current = ""; setGoalId(created.id);
      toast.success(`已创建目标「${created.title}」`); return true;
    } catch (err) { toast.error((err as Error).message || "创建目标失败"); return false; }
  }, [client, toast]);

  const memberIdSet = useMemo(() => new Set(users.map((u) => u.id)), [users]);
  const pickableUsers = useMemo(() => {
    if (!allCompanyUsers.length) return users;
    const seen = new Set(users.map((u) => u.id));
    const extras: CollabUserOption[] = allCompanyUsers
      .filter((u) => u.status === "active" && !seen.has(u.id))
      .map((u) => ({ id: u.id, username: u.username, display_name: u.display_name, role: "editor" }));
    return [...users, ...extras];
  }, [allCompanyUsers, users]);
  const nonMemberIds = useMemo(
    () => new Set(pickableUsers.filter((u) => !memberIdSet.has(u.id)).map((u) => u.id)),
    [pickableUsers, memberIdSet],
  );
  const ensureAssigneesInDrawer = useCallback(async (ids?: string[] | null) => {
    if (!token || !ids?.length) return;
    const toAdd = ids.filter((id) => nonMemberIds.has(id));
    if (!toAdd.length) return;
    for (const uid of toAdd) {
      await kernelApi.upsertDrawerGrant(token, drawerId, { subject_type: "user", subject_id: uid, role: "editor" });
    }
    const nextMembers = await client.listMembers().catch(() => null);
    if (nextMembers) setUsers(nextMembers);
    toast.info(`已顺带拉入 ${toAdd.length} 位跨部门同事进入本项目`);
  }, [client, drawerId, nonMemberIds, toast, token]);

  const handleCreateTask = useCallback(async (payload: TaskCreatePayload): Promise<boolean> => {
    if (!goalId) return false;
    try {
      await ensureAssigneesInDrawer(payload.assignee_user_ids);
      await client.createTask(goalId, payload);
      toast.success("任务已创建");
      await refreshGraph();
      return true;
    } catch (err) { toast.error((err as Error).message || "创建任务失败"); return false; }
  }, [client, ensureAssigneesInDrawer, goalId, refreshGraph, toast]);

  const handlePersistPosition = useCallback(async (taskId: string, x: number, y: number) => {
    if (goalLocked || !effectiveCanEdit) return;
    try {
      mutationSeqRef.current += 1;
      const updated = await client.updateTask(taskId, { canvas_x: x, canvas_y: y });
      setGraph((p) => (p ? { ...p, tasks: applyServerTaskUpdates(p.tasks, [updated]) } : p));
    } catch { /* 位置落盘失败静默忽略，刷新回退云端坐标 */ }
  }, [client, effectiveCanEdit, goalLocked]);

  const handleResetPositions = useCallback(async () => {
    if (goalLocked || !effectiveCanEdit || !graphRef.current) return;
    const placed = graphRef.current.tasks.filter((t) => t.canvas_x != null || t.canvas_y != null);
    if (placed.length === 0) return;
    try {
      mutationSeqRef.current += 1;
      const updates = await Promise.all(placed.map((t) => client.updateTask(t.id, { canvas_x: null, canvas_y: null })));
      setGraph((p) => (p ? { ...p, tasks: applyServerTaskUpdates(p.tasks, updates) } : p));
    } catch { toast.error("重置云端位置失败，请稍后重试"); }
  }, [client, effectiveCanEdit, goalLocked, toast]);

  const handleAddEdge = useCallback(async (fromTaskId: string, toTaskId: string): Promise<boolean> => {
    if (!goalId) return false;
    if (goalLocked) { toast.error("目标已归档，恢复后才能调整任务依赖"); return false; }
    const targetGoalId = goalId;
    try {
      mutationSeqRef.current += 1;
      const created = await client.addEdge(targetGoalId, { from_task_id: fromTaskId, to_task_id: toTaskId });
      if (goalIdRef.current !== targetGoalId) return true;
      setGraph((p) => (p && p.goal.id === targetGoalId && !p.edges.some((e) => e.id === created.id) ? { ...p, edges: [...p.edges, created] } : p));
      toast.success("已建立任务依赖"); await refreshGraph(); return true;
    } catch (err) {
      if (goalIdRef.current !== targetGoalId) return false;
      toast.error((err as Error).message || "建立依赖失败");
      if ([404, 409].includes((err as { status?: number }).status ?? 0)) void refreshGraph();
      return false;
    }
  }, [client, goalId, goalLocked, refreshGraph, toast]);

  const handleDeleteEdge = useCallback(async (edgeId: string): Promise<boolean> => {
    if (!goalId) return false;
    if (goalLocked) { toast.error("目标已归档，恢复后才能调整任务依赖"); return false; }
    const target = goalId;
    try {
      mutationSeqRef.current += 1; await client.deleteEdge(edgeId);
      if (goalIdRef.current !== target) return true;
      setGraph((p) => (p && p.goal.id === target ? { ...p, edges: p.edges.filter((e) => e.id !== edgeId) } : p));
      toast.success("已删除任务依赖"); await refreshGraph(); return true;
    } catch (err) {
      if (goalIdRef.current !== target) return false;
      toast.error((err as Error).message || "删除依赖失败");
      if ((err as { status?: number }).status === 404) void refreshGraph();
      return false;
    }
  }, [client, goalId, goalLocked, refreshGraph, toast]);

  const applyGoalPatch = useCallback(async (payload: GoalUpdatePayload, successMsg: string, failMsg: string): Promise<boolean> => {
    if (!goal) return false;
    try {
      const updated = await client.updateGoal(goal.id, payload);
      setGoals((p) => p.map((it) => (it.id === updated.id ? updated : it)));
      setGraph((p) => (p && p.goal.id === updated.id ? { ...p, goal: updated } : p));
      toast.success(successMsg); return true;
    } catch (err) { toast.error((err as Error).message || failMsg); return false; }
  }, [client, goal, toast]);

  const handleDismissRun = useCallback(() => { setActiveRunId(null); lastRunSigRef.current = ""; }, []);
  const handleActionGateDecide = useCallback(async (gateId: string, action: "approve" | "reject") => {
    if (!token || !activeRunId || actionGateBusy) return;
    setActionGateBusy(true);
    try {
      await resumeActionGate(token, activeRunId, { gate_id: gateId, action });
      toast.success(action === "approve" ? "已同意执行高危外部动作" : "已拒绝，未执行外部动作");
      setTeamRefreshNonce((v) => v + 1);
    } finally {
      setActionGateBusy(false);
    }
  }, [token, activeRunId, actionGateBusy, toast]);

  const handleToggleCriterion = useCallback(async (criterionId: string, done: boolean) => {
    if (!goal || goalLocked || !effectiveCanEdit) return;
    const current = Array.isArray(goal.acceptance_criteria) ? goal.acceptance_criteria : [];
    const next = current.map((item) => (item.id === criterionId ? { ...item, done } : item));
    await applyGoalPatch({ acceptance_criteria: next }, done ? "验收标准已达成" : "已取消达成标记", "更新验收标准失败");
  }, [goal, goalLocked, effectiveCanEdit, applyGoalPatch]);

  const handleToggleAutoRelay = useCallback(async (enabled: boolean) => {
    if (!goal || goalLocked || !effectiveCanEdit) return;
    await applyGoalPatch(
      { auto_relay_enabled: enabled },
      enabled ? "已开启自动接力：上游通过后将自动唤醒下游 AI 任务" : "已关闭自动接力",
      "更新自动接力设置失败",
    );
  }, [goal, goalLocked, effectiveCanEdit, applyGoalPatch]);

  const handleTriggerTaskAiRun = useCallback(async (taskId: string, outputFormat?: TaskOutputFormat): Promise<boolean> => {
    if (goalLocked || !effectiveCanEdit) { toast.error("目标已归档或无编辑权限"); return false; }
    try {
      const res = await client.triggerTaskAiRun(taskId, outputFormat ? { output_format: outputFormat } : {});
      if (res.run_id) { lastRunSigRef.current = ""; setActiveRunId(res.run_id); }
      toast.success(res.status === "queued" ? "AI 任务已加入并发队列" : "AI 已开始执行该任务");
      await refreshGraph();
      setTeamRefreshNonce((v) => v + 1);
      return true;
    } catch (err) {
      toast.error((err as Error).message || "启动 AI 任务失败");
      return false;
    }
  }, [client, effectiveCanEdit, goalLocked, refreshGraph, toast]);

  const handleCancelTaskRun = useCallback(async (runId: string): Promise<boolean> => {
    if (!token) return false;
    try {
      await cancelHarnessRun(token, runId);
      toast.info("已停止该任务执行");
      await refreshGraph();
      setTeamRefreshNonce((v) => v + 1);
      return true;
    } catch (err) {
      toast.error((err as Error).message || "停止运行失败");
      return false;
    }
  }, [token, refreshGraph, toast]);

  const handleBatchRunReady = useCallback(async () => {
    if (!goal || goalLocked || !effectiveCanEdit || batchBusy) return;
    setBatchBusy(true);
    try {
      const res = await client.triggerGoalBatchAiRun(goal.id);
      if (res.started.length > 0) {
        lastRunSigRef.current = "";
        setActiveRunId(res.started[0].run_id);
        toast.success(`已批量启动 ${res.started.length} 条 AI 任务${res.skipped.length ? `（跳过 ${res.skipped.length} 条）` : ""}`);
      } else {
        toast.info("当前没有可立即启动的就绪 AI 任务");
      }
      await refreshGraph();
      setTeamRefreshNonce((v) => v + 1);
    } catch (err) {
      toast.error((err as Error).message || "批量启动失败");
    } finally {
      setBatchBusy(false);
    }
  }, [batchBusy, client, effectiveCanEdit, goal, goalLocked, refreshGraph, toast]);

  const handleSubmitDeliverable = useCallback(async (taskId: string, payload: TaskDeliverableSubmitPayload): Promise<boolean> => {
    if (goalLocked || !effectiveCanEdit) return false;
    try {
      await client.submitTaskDeliverable(taskId, payload);
      toast.success("交付物已提交，任务进入待确认");
      await refreshGraph();
      setTeamRefreshNonce((v) => v + 1);
      return true;
    } catch (err) {
      toast.error((err as Error).message || "提交交付物失败");
      return false;
    }
  }, [client, effectiveCanEdit, goalLocked, refreshGraph, toast]);

  const handleReviewTask = useCallback(async (taskId: string, action: TaskReviewAction, note?: string): Promise<boolean> => {
    if (goalLocked || !effectiveCanEdit) return false;
    try {
      const res = await client.reviewTask(taskId, { action, note });
      if (action === "approve") {
        const relayNote = res.auto_triggered_run_ids.length > 0
          ? `，已自动唤醒 ${res.auto_triggered_run_ids.length} 条下游 AI 任务`
          : res.unblocked_task_ids.length > 0
            ? `，已解锁 ${res.unblocked_task_ids.length} 条下游任务`
            : "";
        toast.success(`验收通过${relayNote}`);
        if (res.auto_triggered_run_ids[0]) {
          lastRunSigRef.current = "";
          setActiveRunId(res.auto_triggered_run_ids[0]);
        }
      } else {
        toast.info("已打回修改，意见已记录");
      }
      await refreshGraph();
      setTeamRefreshNonce((v) => v + 1);
      return true;
    } catch (err) {
      toast.error((err as Error).message || "验收操作失败");
      return false;
    }
  }, [client, effectiveCanEdit, goalLocked, refreshGraph, toast]);

  const handleApplyTemplate = useCallback(async (templateId: string, payload: FlowTemplateApplyPayload): Promise<boolean> => {
    try {
      const createdGraph = await client.applyTemplate(templateId, payload);
      setGoals((p) => [createdGraph.goal, ...p]);
      setGraph(createdGraph);
      setGoalId(createdGraph.goal.id);
      setProposalFeedback([]);
      setGraphError(null);
      setActiveRunId(null);
      lastRunSigRef.current = "";
      void client.listTemplates().then(setTemplates).catch(() => {});
      toast.success(`已按模板创建目标「${createdGraph.goal.title}」（含 ${createdGraph.tasks.length} 条任务）`);
      return true;
    } catch (err) {
      toast.error((err as Error).message || "套用模板失败");
      return false;
    }
  }, [client, toast]);

  const handleSaveAsTemplate = useCallback(async (name: string, note: string): Promise<boolean> => {
    if (!goal) return false;
    try {
      const created = await client.createTemplate({ name, note, source_goal_id: goal.id });
      setTemplates((p) => [created, ...p]);
      toast.success(`已存为模板「${created.name}」`);
      return true;
    } catch (err) {
      toast.error((err as Error).message || "保存模板失败");
      return false;
    }
  }, [client, goal, toast]);

  const handleDeleteTemplate = useCallback(async (templateId: string): Promise<boolean> => {
    try {
      await client.deleteTemplate(templateId);
      setTemplates((p) => p.filter((t) => t.id !== templateId));
      toast.success("模板已删除");
      return true;
    } catch (err) {
      toast.error((err as Error).message || "删除模板失败");
      return false;
    }
  }, [client, toast]);

  const loadDeliverableTabContent = useCallback(async (tabId: string, assetId: string, fallbackTitle?: string | null) => {
    if (!token) {
      setPreviewTabs((p) => updatePreviewTab(p, tabId, { loading: false, error: "尚未登录，无法加载成品预览。" }));
      return;
    }
    setPreviewTabs((p) => updatePreviewTab(p, tabId, { loading: true, error: null }));
    try {
      const resp = await fetch(assetContentPath(assetId), {
        method: "GET",
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
      });
      if (!resp.ok) {
        let detail = `加载失败 (${resp.status})`;
        try {
          const body = (await resp.json()) as { detail?: unknown };
          if (body?.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
        } catch { /* ignore */ }
        throw new Error(detail);
      }
      const mimeType = resp.headers.get("Content-Type") || "";
      const disp = resp.headers.get("Content-Disposition") || "";
      const utf8Match = /filename\*=UTF-8''([^;]+)/i.exec(disp);
      const plainMatch = /filename="?([^";]+)"?/i.exec(disp);
      let headerTitle = "";
      try { headerTitle = utf8Match ? decodeURIComponent(utf8Match[1]) : (plainMatch?.[1] || ""); } catch { headerTitle = plainMatch?.[1] || ""; }
      const resolvedTitle = headerTitle.trim() || fallbackTitle || "成品预览";
      const kind = detectPreviewKind(resolvedTitle, mimeType);
      let visualQa: PreviewTab["visualQa"] = null;
      try {
        const metaResp = await fetch(`/api/v1/assets/${encodeURIComponent(assetId)}`, {
          method: "GET",
          headers: { Authorization: `Bearer ${token}` },
          cache: "no-store",
        });
        if (metaResp.ok) {
          const meta = (await metaResp.json()) as { tags_json?: string[] };
          const tags = Array.isArray(meta?.tags_json) ? meta.tags_json : [];
          if (tags.includes("visual-qa:pass")) {
            visualQa = { passed: true, summary: "交付物已通过排版与几何视觉自检" };
          } else if (tags.includes("visual-qa:warn")) {
            visualQa = { passed: false, summary: "视觉自检提示存在潜在排版拥挤，建议下载后复核" };
          }
        }
      } catch { /* 元数据不可用时不阻塞正文预览 */ }
      revokePreviewBlob(tabId);
      if (isTextPreviewKind(kind)) {
        const text = await resp.text();
        setPreviewTabs((p) => updatePreviewTab(p, tabId, { title: resolvedTitle, kind, mimeType, content: text, blobUrl: null, visualQa, loading: false, error: null }));
      } else {
        const url = URL.createObjectURL(await resp.blob());
        blobUrlsRef.current[tabId] = url;
        setPreviewTabs((p) => updatePreviewTab(p, tabId, { title: resolvedTitle, kind, mimeType, content: null, blobUrl: url, visualQa, loading: false, error: null }));
      }
    } catch (err) {
      setPreviewTabs((p) => updatePreviewTab(p, tabId, { loading: false, error: (err as Error)?.message || "成品加载失败，请稍后重试。" }));
    }
  }, [token, revokePreviewBlob]);

  const handlePreviewDeliverable = useCallback((assetId: string, title?: string | null) => {
    const tabId = `deliverable:${assetId}`;
    const label = title?.trim() || "空间成品文件";
    setDetailTaskId(null);
    setPreviewTabs((p) => openPreviewTab(p, {
      id: tabId,
      title: label,
      kind: detectPreviewKind(label),
      sourceType: "asset",
      assetId,
      loading: true,
      error: null,
    }));
    setActivePreviewId(tabId);
    setPreviewOpen(true);
    void loadDeliverableTabContent(tabId, assetId, label);
  }, [loadDeliverableTabContent]);

  const handleClosePreviewTab = useCallback((tabId: string) => {
    revokePreviewBlob(tabId);
    setPreviewTabs((prev) => {
      const result = closePreviewTab(prev, activePreviewId, tabId);
      setActivePreviewId(result.activeId);
      if (result.tabs.length === 0) { setPreviewOpen(false); setPreviewMaximized(false); }
      return result.tabs;
    });
  }, [activePreviewId, revokePreviewBlob]);

  const handleRetryPreviewTab = useCallback((tab: PreviewTab) => {
    if (!tab.assetId) return;
    void loadDeliverableTabContent(tab.id, tab.assetId, tab.title);
  }, [loadDeliverableTabContent]);

  const handleGoalStatus = useCallback(async (next: GoalStatus) => {
    if (!goal) return;
    try {
      const updated = await client.updateGoal(goal.id, { status: next });
      setGoals((p) => p.map((it) => (it.id === updated.id ? updated : it)));
      setGraph((p) => (p && p.goal.id === updated.id ? { ...p, goal: updated } : p));
      toast.success(next === "archived" ? "目标已归档，现在是只读状态" : next === "active" ? "目标已恢复，可以继续编辑" : "目标状态已更新");
    } catch (err) { toast.error((err as Error).message || "更新目标状态失败"); }
  }, [client, goal, toast]);

  const openRefresh = async () => {
    if (refreshing) return;
    setRefreshing(true); setDetailTaskId(null); setProposalFeedback([]);
    try { if (goalId) { if (!graphRef.current) setGraphError(null); await refreshGraph(); } else setReloadNonce((v) => v + 1); }
    finally { setRefreshing(false); }
  };

  const goalOptions = useMemo(() => goals.map((it) => ({ value: it.id, label: it.title, hint: goalStatusLabel(it.status) })), [goals]);
  const activeGoalsCount = useMemo(() => goals.filter((g) => g.status === "active").length, [goals]);
  const doneGoalsCount = useMemo(() => goals.filter((g) => g.status === "completed" || g.status === "archived").length, [goals]);
  const filteredBarGoals = useMemo(() => {
    if (goalStatusFilter === "all") return goals;
    if (goalStatusFilter === "active") {
      const act = goals.filter((g) => g.status === "active");
      return act.length > 0 ? act : goals;
    }
    return goals.filter((g) => g.status === "completed" || g.status === "archived");
  }, [goals, goalStatusFilter]);
  const selectGoalById = useCallback((v: string) => {
    if (v === goalId) return;
    setDetailTaskId(null); setProposalFeedback([]); setGraphError(null); setGraph(null); setActiveRunId(null); lastRunSigRef.current = ""; setGoalId(v);
  }, [goalId]);
  const showSkeleton = !ready || (loadingGoals && goals.length === 0);
  const allTasksDone = Boolean(goal && goal.status === "active" && tasks.length > 0 && tasks.every((t) => t.status === "done"));
  const uncheckedCriteriaCount = useMemo(
    () => (Array.isArray(goal?.acceptance_criteria) ? goal.acceptance_criteria.filter((c) => !c.done).length : 0),
    [goal?.acceptance_criteria],
  );
  const handleCompleteGoalWithAllCriteria = useCallback(async () => {
    if (!goal) return;
    const nextCriteria = Array.isArray(goal.acceptance_criteria)
      ? goal.acceptance_criteria.map((c) => ({ ...c, done: true }))
      : [];
    await applyGoalPatch({ status: "completed", acceptance_criteria: nextCriteria }, "已勾选全部结项项并将目标标记为已完成", "更新目标状态失败");
  }, [applyGoalPatch, goal]);

  const goalContext = goals.length > 0 ? (
    <div className="collab-goal-context">
      <MenuSelect
        label="切换协作目标" icon={Target} value={goalId} options={goalOptions} className="collab-goal-switch h-8 max-w-full" menuWidth={320}
        onChange={(v) => { setDetailTaskId(null); setProposalFeedback([]); setGraphError(null); setGraph(null); setActiveRunId(null); lastRunSigRef.current = ""; setGoalId(v); }}
      />
      {goal && <Badge tone={goal.status === "completed" ? "green" : goal.status === "archived" ? "gray" : "blue"}>{goalStatusLabel(goal.status)}</Badge>}
      {goal?.description && <InfoTip label="目标说明"><span className="block max-w-[280px] whitespace-pre-wrap break-words text-xs leading-5">{goal.description}</span></InfoTip>}
      {goal && graph && !effectiveCanEdit && <span className="ui-chip shrink-0">只读</span>}
    </div>
  ) : null;

  const goalMenuActions: HeaderMenuAction[] = [];
  if (!embedded) goalMenuActions.push({ key: "chat", label: "轻群聊", icon: <MessageSquare className="h-4 w-4" strokeWidth={1.75} />, className: "sm:hidden", onSelect: onOpenChat ?? (() => { window.location.href = `/spaces/${encodeURIComponent(drawerId)}/chat`; }) });
  goalMenuActions.push({ key: "refresh", label: "刷新任务", icon: <RefreshCw className="h-4 w-4" strokeWidth={1.75} />, className: "sm:hidden", onSelect: () => void openRefresh() });
  if (goal && graph && hasEditCapability) {
    if (!goalLocked && effectiveCanEdit) goalMenuActions.push({ key: "edit-goal", label: "编辑目标", icon: <Pencil className="h-4 w-4" strokeWidth={1.75} />, onSelect: () => setModal("editGoal") });
    goalMenuActions.push(goalLocked
      ? { key: "restore-goal", label: "恢复目标", icon: <RotateCcw className="h-4 w-4" strokeWidth={1.75} />, onSelect: () => void handleGoalStatus("active") }
      : { key: "archive-goal", label: "归档目标", icon: <Archive className="h-4 w-4" strokeWidth={1.75} />, onSelect: () => setModal("archive") });
  }
  if (hasEditCapability) {
    goalMenuActions.push({ key: "add-goal", label: "添加目标", icon: <Plus className="h-4 w-4" strokeWidth={1.75} />, onSelect: () => setModal("goal") });
    if (goal && graph) {
      goalMenuActions.push({ key: "save-template", label: "存为模板", icon: <BookmarkPlus className="h-4 w-4" strokeWidth={1.75} />, onSelect: () => setModal("saveTemplate") });
    }
    goalMenuActions.push({ key: "manage-templates", label: "流程模板管理", icon: <FileStack className="h-4 w-4" strokeWidth={1.75} />, onSelect: () => setModal("manageTemplates") });
  }

  const aiBreakdownButton = goal && graph && effectiveCanEdit ? (
    <button type="button" className="collab-ai-btn h-9" aria-label="AI 拆解" title="让 AI 拆解这个目标" onClick={() => setModal("breakdown")}>
      <AiMark className="h-4 w-4" /><span className="hidden sm:inline">AI 拆解</span>
    </button>
  ) : null;
  const createTaskButton = goal && graph && tasks.length > 0 && effectiveCanEdit ? (
    <Button variant="primary" size="sm" icon={<Plus className="h-4 w-4" strokeWidth={1.75} />} onClick={() => setModal("task")}>新建任务</Button>
  ) : null;

  const innerContent = (
    <div className={embedded ? "collab-tasks-embedded" : "collab-tasks-page"}>
      {showSkeleton ? (
        <div className="space-y-4" aria-busy="true" aria-label="正在加载协作任务">
          <Skeleton className="h-6 w-48" /><Skeleton className="h-4 w-72" />
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 lg:grid-cols-5">{[0, 1, 2, 3, 4].map((k) => <Skeleton key={k} className="h-64 rounded-[18px]" />)}</div>
        </div>
      ) : !token ? (
        <div className="ui-card mx-auto mt-16 max-w-md space-y-4 p-6 text-center">
          <ListTodo className="mx-auto h-6 w-6 text-[var(--ink-quaternary)]" strokeWidth={1.75} aria-hidden="true" />
          <p className="text-sm text-[var(--ink-primary)]">请先登录工作台，再进入这个协作空间的任务页。</p>
          <a href="/" className={btnClass("primary", "sm")}>返回工作台登录</a>
        </div>
      ) : (
        <>
          {!embedded && (
            <header className="collab-headrow">
              <div className="collab-headrow-title">
                <a href="/" className="ui-icon-btn h-9 w-9 shrink-0" aria-label="返回工作台" title="返回工作台"><ArrowLeft className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" /></a>
                <h1 className="collab-page-title">协作任务</h1>
                {drawerName && <span className="collab-page-drawer" title={drawerName}>{drawerName}</span>}
              </div>
              <div className="collab-headrow-context">{goalContext}</div>
              <div className="collab-headrow-actions">
                {onOpenChat
                  ? <button type="button" onClick={onOpenChat} className="ui-icon-btn hidden h-9 w-9 sm:inline-flex" aria-label="打开协作空间轻群聊" title="轻群聊"><MessageSquare className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" /></button>
                  : <a href={`/spaces/${encodeURIComponent(drawerId)}/chat`} className="ui-icon-btn hidden h-9 w-9 sm:inline-flex" aria-label="打开协作空间轻群聊" title="轻群聊"><MessageSquare className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" /></a>}
                <button type="button" className="ui-icon-btn collab-refresh-btn h-9 w-9" aria-label="刷新任务" title="刷新任务" disabled={refreshing} onClick={() => void openRefresh()}>
                  <RefreshCw className={cn("h-4 w-4", refreshing && "collab-spin")} strokeWidth={1.75} aria-hidden="true" />
                </button>
                <HeaderMoreMenu actions={goalMenuActions} />{aiBreakdownButton}{createTaskButton}
              </div>
            </header>
          )}
          {loadError && goals.length === 0 ? (
            <div className="ui-card flex flex-wrap items-center justify-between gap-3 p-5 text-sm text-[var(--ink-secondary)]">
              <span className="inline-flex items-center gap-2"><AlertCircle className="h-4 w-4 shrink-0 text-[var(--danger)]" strokeWidth={1.75} aria-hidden="true" />{loadError}</span>
              <Button variant="outline" size="sm" onClick={() => setReloadNonce((v) => v + 1)}>重试</Button>
            </div>
          ) : goals.length === 0 ? (
            <EmptyState icon={Target} className="ui-card py-14">
              <span className="text-sm font-medium text-[var(--ink-primary)]">还没有协作目标</span>
              <span className="text-xs">{hasEditCapability ? "先立一个目标，再把任务拆开、连上依赖，让团队和 AI 一起推进。" : "当前账号只有查看权限，空间内有编辑权限的成员创建目标后会显示在这里。"}</span>
              {hasEditCapability && <Button variant="primary" size="sm" icon={<Plus className="h-4 w-4" strokeWidth={1.75} />} onClick={() => setModal("goal")}>新建目标</Button>}
              <FlowTemplateEmptyCards templates={templates} canEdit={hasEditCapability} onApply={handleApplyTemplate} />
            </EmptyState>
          ) : (
            <>
              {embedded && (
                <div className="collab-contextbar">
                  {goalContext}
                  <div className="collab-contextbar-actions">
                    <button type="button" className="ui-icon-btn collab-refresh-btn h-8 w-8" aria-label="刷新任务" title="刷新任务" disabled={refreshing} onClick={() => void openRefresh()}>
                      <RefreshCw className={cn("h-4 w-4", refreshing && "collab-spin")} strokeWidth={1.75} aria-hidden="true" />
                    </button>
                    <HeaderMoreMenu actions={goalMenuActions} />{aiBreakdownButton}{createTaskButton}
                  </div>
                </div>
              )}
              <nav aria-label="空间协作目标列表" className="ui-card flex flex-wrap items-center justify-between gap-2 px-3 py-2">
                <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
                  <div className="inline-flex items-center rounded-full border border-[var(--line)] bg-[var(--fill-subtle)] p-0.5 text-[11px]">
                    {([
                      ["active", `进行中 ${activeGoalsCount}`],
                      ["completed", `已收尾 ${doneGoalsCount}`],
                      ["all", `全部 ${goals.length}`],
                    ] as const).map(([key, label]) => (
                      <button
                        key={key}
                        type="button"
                        onClick={() => setGoalStatusFilter(key)}
                        className={cn(
                          "rounded-full px-2 py-0.5 font-medium transition-colors",
                          goalStatusFilter === key ? "bg-[var(--surface)] text-[var(--ink-primary)] shadow-sm" : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]",
                        )}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                  <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                    {filteredBarGoals.map((g) => {
                      const activeItem = g.id === goalId;
                      return (
                        <button
                          key={g.id}
                          type="button"
                          aria-current={activeItem ? "true" : undefined}
                          onClick={() => selectGoalById(g.id)}
                          className={cn(
                            "ui-press inline-flex max-w-[220px] items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors",
                            activeItem
                              ? "border-[var(--brand)] bg-[var(--brand)]/10 text-[var(--brand)]"
                              : "border-[var(--line)] bg-[var(--surface)] text-[var(--ink-secondary)] hover:bg-[var(--fill-subtle)] hover:text-[var(--ink-primary)]",
                          )}
                        >
                          <span className={cn("h-1.5 w-1.5 shrink-0 rounded-full", g.status === "completed" ? "bg-[var(--success)]" : g.status === "archived" ? "bg-[var(--ink-quaternary)]" : "bg-[var(--brand)]")} aria-hidden="true" />
                          <span className="truncate">{g.title}</span>
                        </button>
                      );
                    })}
                    {filteredBarGoals.length === 0 && <span className="px-1 text-xs text-[var(--ink-tertiary)]">该分类下暂无目标</span>}
                  </div>
                </div>
                {hasEditCapability && (
                  <Button variant="outline" size="xs" icon={<Plus className="h-3.5 w-3.5" strokeWidth={1.75} />} onClick={() => setModal("goal")}>+ 新目标</Button>
                )}
              </nav>
              {goalLocked && (
                <div role="status" className="ui-card flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-xs text-[var(--ink-secondary)]">
                  <span className="inline-flex items-center gap-2"><Archive className="h-4 w-4 shrink-0 text-[var(--ink-tertiary)]" strokeWidth={1.75} aria-hidden="true" />{hasEditCapability ? "目标已归档，任务和提案都是只读状态；恢复后才能新建、编辑、删除或处理提案。" : "目标已归档，任务和提案均为只读状态。"}</span>
                  {hasEditCapability && <Button variant="outline" size="xs" onClick={() => void handleGoalStatus("active")}>恢复目标</Button>}
                </div>
              )}
              {activeRunId && (
                <div className="space-y-2" data-testid="ai-run-progress">
                  {stream.error && <p role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--line)] bg-[var(--surface)] px-3 py-2 text-xs text-[var(--danger)]"><span>{stream.error}</span><button type="button" className="underline" onClick={stream.reconnect}>重连</button></p>}
                  <RunProgressCard state={stream.state} title="AI 拆解进度" compact onDismiss={handleDismissRun} actionGateBusy={actionGateBusy} onActionGateDecide={handleActionGateDecide} />
                </div>
              )}
              {goal && (
                <GoalOverviewCard
                  goal={goal}
                  taskTotal={tasks.length}
                  taskDone={tasks.filter((t) => t.status === "done").length}
                  readyAiCount={readyAiCount}
                  batchBusy={batchBusy}
                  canEdit={effectiveCanEdit}
                  onToggleCriterion={handleToggleCriterion}
                  onToggleAutoRelay={handleToggleAutoRelay}
                  onBatchRunReady={handleBatchRunReady}
                />
              )}
              {allTasksDone && hasEditCapability && (
                <div className="ui-card flex flex-wrap items-center justify-between gap-3 border-[color-mix(in_srgb,var(--success)_35%,var(--line))] bg-[color-mix(in_srgb,var(--success)_6%,var(--surface))] px-4 py-3 text-xs">
                  <span className="inline-flex items-center gap-2 font-medium text-[var(--ink-primary)]">
                    <CheckCircle2 className="h-4 w-4 shrink-0 text-[var(--success)]" strokeWidth={1.75} aria-hidden="true" />
                    本目标下的 {tasks.length} 条任务已全部完成{uncheckedCriteriaCount > 0 ? `，还有 ${uncheckedCriteriaCount} 项结项清单待确认` : "，可以收尾了"}。
                  </span>
                  <div className="flex flex-wrap items-center gap-2">
                    {uncheckedCriteriaCount > 0 && (
                      <Button variant="primary" size="xs" onClick={() => void handleCompleteGoalWithAllCriteria()}>全选结项项并标记已完成</Button>
                    )}
                    <Button variant={uncheckedCriteriaCount > 0 ? "outline" : "primary"} size="xs" onClick={() => void applyGoalPatch({ status: "completed" }, "目标已标记为已完成", "更新目标状态失败")}>
                      {uncheckedCriteriaCount > 0 ? "直接标记已完成" : "将目标标为已完成"}
                    </Button>
                  </div>
                </div>
              )}
              {proposals.length > 0 && (
                <section aria-label="待确认的计划变更" className="space-y-2.5">
                  <h3 className="flex items-center gap-2 text-[13px] font-semibold text-[var(--ink-primary)]">待确认的计划变更<span className="ui-chip">{proposals.length}</span></h3>
                  <div className="grid grid-cols-1 items-start gap-3 xl:grid-cols-2">
                    {proposals.map((p) => (
                      <PlanChangeProposalCard key={p.id} proposal={p} tasks={tasks} users={users} edges={edges} onDecide={handleDecide} readOnly={!effectiveCanEdit} readOnlyText={goalLocked ? undefined : "当前账号没有该协作空间的编辑权限，只能查看这条提案。"} />
                    ))}
                  </div>
                </section>
              )}
              {proposalFeedback.length > 0 && (
                <div className="grid grid-cols-1 items-start gap-3 xl:grid-cols-2" data-testid="proposal-feedback-list" aria-live="polite">
                  {proposalFeedback.map((it) => (
                    <PlanChangeProposalCard key={it.proposal.id} proposal={it.proposal} tasks={tasks} users={users} edges={edges} onDecide={handleDecide} decision={{ action: it.action, note: it.note }} readOnly={!effectiveCanEdit} readOnlyText={goalLocked ? undefined : "当前账号没有该协作空间的编辑权限，只能查看这条提案。"} />
                  ))}
                </div>
              )}
              <div className="space-y-3">
                <div className="collab-viewbar">
                  <Tabs<CollabTaskView> label="任务视图" value={view} onChange={setView} items={VIEW_ITEMS} />
                  {view !== "team" && (
                    <div className="flex flex-wrap items-center gap-1" role="group" aria-label="快捷筛选" data-testid="quick-task-filters">
                      {QUICK_FILTER_ITEMS.map((item) => (
                        <button
                          key={item.key}
                          type="button"
                          aria-pressed={quickFilter === item.key}
                          onClick={() => setQuickFilter(item.key)}
                          className={cn(
                            "ui-press rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors",
                            quickFilter === item.key
                              ? "border-[var(--brand)] bg-[var(--brand)] text-white"
                              : "border-[var(--line-soft)] bg-[var(--surface)] text-[var(--ink-secondary)] hover:bg-[var(--fill-subtle)]",
                          )}
                        >
                          {item.label}
                        </button>
                      ))}
                    </div>
                  )}
                  <div className="collab-viewbar-meta">
                    {proposals.length > 0 && (
                      <span className="collab-pending-chip"><Clock className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />{proposals.length} 条待确认</span>
                    )}
                    {graph && <span className="collab-graph-stats tabular-nums">{tasks.length} 个任务<span className="collab-meta-dot" aria-hidden="true" />{edges.length} 条依赖</span>}
                  </div>
                </div>
                {view === "team" && token ? (
                  <TeamProgressView
                    drawerId={drawerId}
                    token={token}
                    client={client}
                    onOpenTask={setDetailTaskId}
                    refreshNonce={teamRefreshNonce}
                  />
                ) : !graph ? (
                  graphError ? (
                    <div className="ui-card flex flex-wrap items-center justify-between gap-3 p-5 text-sm text-[var(--ink-secondary)]">
                      <span className="inline-flex items-center gap-2"><AlertCircle className="h-4 w-4 shrink-0 text-[var(--danger)]" strokeWidth={1.75} aria-hidden="true" />{graphError}</span>
                      <Button variant="outline" size="sm" onClick={() => { setGraphError(null); if (goalId) void refreshGraph(); else setReloadNonce((v) => v + 1); }}>重试</Button>
                    </div>
                  ) : (
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 lg:grid-cols-5" aria-busy="true" aria-label="正在加载任务列表">
                      {[0, 1, 2, 3, 4].map((k) => <Skeleton key={k} className="h-56 rounded-[18px]" />)}
                    </div>
                  )
                ) : tasks.length === 0 ? (
                  <EmptyState icon={ListTodo} className="ui-card py-14">
                    <span className="text-sm font-medium text-[var(--ink-primary)]">这个目标下还没有任务</span>
                    <span className="text-xs">先建第一个任务，再去连线图里补上下游依赖，AI 也可以帮你拆解。</span>
                    {effectiveCanEdit && (
                      <div className="flex flex-wrap items-center justify-center gap-2">
                        <Button variant="primary" size="sm" icon={<Plus className="h-4 w-4" strokeWidth={1.75} />} onClick={() => setModal("task")}>新建任务</Button>
                        <Button variant="outline" size="sm" icon={<Sparkles className="h-4 w-4" strokeWidth={1.75} />} onClick={() => setModal("breakdown")}>让 AI 拆解</Button>
                      </div>
                    )}
                  </EmptyState>
                ) : view === "kanban" ? (
                  <KanbanView tasks={filteredTasks} users={users} unlockedIds={unlockedIds} movingTaskId={movingTaskId} readOnly={!effectiveCanEdit} onMove={(id, st, idx) => void handleMoveTask(id, st, idx)} onOpenTask={setDetailTaskId} />
                ) : view === "graph" ? (
                  <TaskGraphView key={graph.goal.id} goalId={graph.goal.id} tasks={filteredTasks} edges={edges} users={users} unlockedIds={unlockedIds} canEdit={effectiveCanEdit} onSelectTask={setDetailTaskId} onAddEdge={handleAddEdge} onDeleteEdge={handleDeleteEdge} onPersistPosition={handlePersistPosition} onResetPositions={handleResetPositions} />
                ) : (
                  <TaskListView tasks={filteredTasks} users={users} unlockedIds={unlockedIds} onOpenTask={setDetailTaskId} />
                )}
              </div>
            </>
          )}
          {detailTask && (
            <TaskDetailModal
              key={detailTask.id}
              task={detailTask}
              tasks={tasks}
              edges={edges}
              users={users}
              skills={skills}
              unlocked={unlockedIds.includes(detailTask.id)}
              canEdit={effectiveCanEdit}
              activeRun={runByTaskId.get(detailTask.id) ?? null}
              onClose={() => setDetailTaskId(null)}
              onUpdate={handleUpdateTask}
              onDelete={handleDeleteTask}
              onAddEdge={handleAddEdge}
              onDeleteEdge={handleDeleteEdge}
              onTriggerAiRun={handleTriggerTaskAiRun}
              onCancelAiRun={handleCancelTaskRun}
              onSubmitDeliverable={handleSubmitDeliverable}
              onReviewTask={handleReviewTask}
              onPreviewDeliverable={handlePreviewDeliverable}
            />
          )}
          {modal === "goal" && hasEditCapability && <CreateGoalModal onClose={() => setModal("none")} onCreate={handleCreateGoal} />}
          {modal === "task" && goal && effectiveCanEdit && <CreateTaskModal users={pickableUsers} nonMemberIds={nonMemberIds} skills={skills} onClose={() => setModal("none")} onCreate={handleCreateTask} />}
          {modal === "editGoal" && goal && effectiveCanEdit && <EditGoalModal key={goal.id} goal={goal} users={users} onClose={() => setModal("none")} onSave={(p) => applyGoalPatch(p, "目标已更新", "更新目标失败")} />}
          {modal === "breakdown" && goal && effectiveCanEdit && <AiBreakdownModal goalTitle={goal.title} onClose={() => setModal("none")} onStart={handleStartBreakdown} />}
          {modal === "saveTemplate" && goal && hasEditCapability && (
            <SaveAsTemplateModal goalTitle={goal.title} templateCount={templates.length} onClose={() => setModal("none")} onSave={handleSaveAsTemplate} />
          )}
          {modal === "manageTemplates" && hasEditCapability && (
            <ManageTemplatesModal templates={templates} canEdit={hasEditCapability} onClose={() => setModal("none")} onApply={handleApplyTemplate} onDelete={handleDeleteTemplate} />
          )}
          {modal === "archive" && goal && hasEditCapability && (
            <Modal label="确认归档目标" className="max-w-md p-5" onClose={() => setModal("none")}>
              <div className="flex items-center justify-between gap-3">
                <h3 className="text-base font-semibold text-[var(--ink-primary)]">归档目标「{goal.title}」？</h3>
                <CloseButton onClick={() => setModal("none")} />
              </div>
              <p className="mt-2 text-[13px] leading-6 text-[var(--ink-secondary)]">归档后目标和任务会变成只读：不能再新建、编辑、删除任务，也不能处理提案或让 AI 拆解；随时可以恢复。</p>
              <div className="mt-4 flex items-center justify-end gap-2">
                <Button variant="ghost" size="sm" onClick={() => setModal("none")}>取消</Button>
                <Button variant="danger" size="sm" onClick={() => { setModal("none"); void handleGoalStatus("archived"); }}>确认归档</Button>
              </div>
            </Modal>
          )}
        </>
      )}
    </div>
  );

  const wrappedContent = previewOpen && previewTabs.length > 0 ? (
    <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(380px,46%)]">
      <div className="min-w-0">{innerContent}</div>
      <div className={cn("min-w-0", embedded ? "lg:h-[760px]" : "lg:sticky lg:top-4 lg:h-[calc(100vh-5rem)]")}>
        <PreviewWorkbench
          tabs={previewTabs}
          activeTabId={activePreviewId}
          maximized={previewMaximized}
          onSelectTab={setActivePreviewId}
          onCloseTab={handleClosePreviewTab}
          onClosePane={() => { setPreviewOpen(false); setPreviewMaximized(false); }}
          onToggleMaximize={() => setPreviewMaximized((v) => !v)}
          onRetryTab={handleRetryPreviewTab}
        />
      </div>
    </div>
  ) : innerContent;

  if (embedded) return wrappedContent;
  return <main className="min-h-screen bg-[var(--bg-canvas)]"><div className="mx-auto w-full max-w-[1920px] px-4 py-4 lg:px-6 lg:py-5">{wrappedContent}</div></main>;
}
