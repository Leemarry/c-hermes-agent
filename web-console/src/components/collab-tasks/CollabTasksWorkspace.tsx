"use client";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, ArrowLeft, CheckCircle2, ListTodo, MessageSquare, Plus, RefreshCw, Target } from "lucide-react";
import { Badge, Button, EmptyState, MenuSelect, PageHeader, Skeleton, Tabs, btnClass, useToast } from "@/components/ui";
import { api as kernelApi } from "@/lib/api";
import {
  createCollabTasksApi,
  getCollabMockUsers,
  isCollabMockEnabled,
  type CollabGoal,
  type CollabTask,
  type CollabUserOption,
  type GoalCreatePayload,
  type GoalGraph,
  type PlanChangeProposal,
  type ProposalDecisionAction,
  type TaskCreatePayload,
  type TaskStatus,
} from "@/lib/collab-tasks-api";
import { KanbanView } from "./KanbanView";
import { PlanChangeProposalCard } from "./PlanChangeProposalCard";
import { CreateGoalModal, CreateTaskModal } from "./TaskCreateModals";
import { TaskDetailModal } from "./TaskDetailModal";
import { TaskGraphView } from "./TaskGraphView";
import { TaskListView } from "./TaskListView";
import { applyServerTaskUpdates, computeUnlockedTaskIds, goalStatusLabel, planTaskMove, type CollabTaskView } from "./collabTasksLogic";

const VIEW_ITEMS: ReadonlyArray<{ key: CollabTaskView; label: string }> = [
  { key: "kanban", label: "看板" },
  { key: "graph", label: "连线图" },
  { key: "list", label: "列表" },
];

/**
 * 协作空间任务工作区（路由 /spaces/[drawerId]/tasks）：
 * 同一份 graph 状态喂给看板 / 连线图 / 列表三视图；待确认的 AI 计划变更以对比确认卡置顶展示。
 */
export function CollabTasksWorkspace({
  drawerId,
  mock: mockProp = false,
  embedded = false,
  tokenProp = null,
  drawerName,
  onOpenChat,
}: {
  drawerId: string;
  mock?: boolean;
  embedded?: boolean;
  tokenProp?: string | null;
  drawerName?: string;
  onOpenChat?: () => void;
}) {
  const toast = useToast();
  const [ready, setReady] = useState(Boolean(mockProp || (embedded && tokenProp)));
  const [token, setToken] = useState<string | null>(tokenProp);
  const [mockMode, setMockMode] = useState(mockProp);

  useEffect(() => {
    if (tokenProp) {
      setToken(tokenProp);
      if (!mockProp) setMockMode(isCollabMockEnabled());
      setReady(true);
      return;
    }
    let saved: string | null = null;
    try {
      saved = window.localStorage.getItem("dh_jwt");
    } catch {
      /* storage blocked */
    }
    setToken(saved);
    if (!mockProp) setMockMode(isCollabMockEnabled());
    setReady(true);
  }, [mockProp, tokenProp]);

  const client = useMemo(
    () => createCollabTasksApi({ token, drawerId, mock: mockMode || undefined }),
    [token, drawerId, mockMode],
  );

  const [goals, setGoals] = useState<CollabGoal[]>([]);
  const [goalId, setGoalId] = useState("");
  const [graph, setGraph] = useState<GoalGraph | null>(null);
  const [users, setUsers] = useState<CollabUserOption[]>([]);
  const [loadingGoals, setLoadingGoals] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [graphError, setGraphError] = useState<string | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);
  const [view, setView] = useState<CollabTaskView>("kanban");
  const [detailTaskId, setDetailTaskId] = useState<string | null>(null);
  const [modal, setModal] = useState<"none" | "goal" | "task">("none");
  const [movingTaskId, setMovingTaskId] = useState<string | null>(null);
  // 本次会话已反馈/已拒绝的提案：pending 列表刷新后会把它们过滤掉，这里保留只读回执卡，避免提交后卡片无声消失
  const [proposalFeedback, setProposalFeedback] = useState<
    Array<{ proposal: PlanChangeProposal; action: ProposalDecisionAction; note?: string }>
  >([]);
  const goalIdRef = useRef(goalId);
  goalIdRef.current = goalId;
  const graphRef = useRef(graph);
  graphRef.current = graph;

  // 1) 加载目标列表与可选的成员姓名映射
  useEffect(() => {
    if (!ready) return;
    if (!mockMode && !token) {
      setLoadingGoals(false);
      return;
    }
    let cancelled = false;
    setLoadingGoals(true);
    setLoadError(null);
    void (async () => {
      try {
        const list = await client.listGoals();
        if (cancelled) return;
        setGoals(list);
        setGoalId((prev) => (list.some((goal) => goal.id === prev) ? prev : list[0]?.id ?? ""));
        if (mockMode) {
          setUsers(getCollabMockUsers());
        } else if (token) {
          try {
            const roster = await kernelApi.listUsers(token);
            if (!cancelled) setUsers(roster.map((user) => ({ id: user.id, display_name: user.display_name, username: user.username })));
          } catch {
            /* 成员姓名映射拿不到时退回“已指派成员 / 未指派”展示，不影响任务主流程 */
          }
        }
      } catch (err) {
        if (!cancelled) setLoadError((err as Error).message || "加载协作目标失败");
      } finally {
        if (!cancelled) setLoadingGoals(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [ready, mockMode, token, client, reloadNonce]);

  // 2) 按当前目标加载 graph（三视图共用的唯一数据源）
  useEffect(() => {
    if (!ready) return;
    if (!goalId) {
      setGraph(null);
      setGraphError(null);
      return;
    }
    if (!mockMode && !token) return;
    let cancelled = false;
    setGraphError(null);
    client
      .getGraph(goalId)
      .then((data) => {
        if (!cancelled) setGraph(data);
      })
      .catch((err) => {
        if (cancelled) return;
        setGraph(null);
        setGraphError((err as Error).message || "加载任务失败");
      });
    return () => {
      cancelled = true;
    };
  }, [ready, goalId, mockMode, token, client]);

  const refreshGraph = useCallback(async () => {
    if (!goalId) return;
    const targetGoalId = goalId;
    try {
      const data = await client.getGraph(targetGoalId);
      if (goalIdRef.current !== targetGoalId) return;
      setGraph(data);
      setGraphError(null);
    } catch (err) {
      if (goalIdRef.current !== targetGoalId) return;
      const message = (err as Error).message || "刷新任务失败";
      if (!graphRef.current) setGraphError(message);
      toast.error(message);
    }
  }, [client, goalId, toast]);

  // AI 重新拆解后若又发出了同 id 的新提案，就以新提案为准，撤掉本地回执卡
  useEffect(() => {
    if (!graph) return;
    const pendingIds = new Set(graph.proposals_pending.map((item) => item.id));
    setProposalFeedback((prev) =>
      prev.some((item) => pendingIds.has(item.proposal.id)) ? prev.filter((item) => !pendingIds.has(item.proposal.id)) : prev,
    );
  }, [graph]);

  // 看板状态流转 / 排序：先乐观更新本地 graph，再按 expected_version 逐个落盘；失败整体回滚到快照
  const handleMoveTask = useCallback(
    async (taskId: string, toStatus: TaskStatus, toIndex?: number) => {
      if (!graph || movingTaskId) return;
      const movingGoalId = goalId;
      const snapshot = graph;
      const plan = planTaskMove(graph.tasks, taskId, toStatus, toIndex);
      if (plan.changes.length === 0) return;
      setGraph({ ...graph, tasks: plan.tasks });
      setMovingTaskId(taskId);
      try {
        const updates: CollabTask[] = [];
        for (const change of plan.changes) {
          const original = snapshot.tasks.find((task) => task.id === change.task_id);
          if (!original) continue;
          const updated = await client.updateTask(change.task_id, {
            status: change.to_status,
            kanban_order: change.to_order,
            expected_version: original.version,
          });
          if (goalIdRef.current !== movingGoalId) return;
          updates.push(updated);
        }
        setGraph((prev) => (prev ? { ...prev, tasks: applyServerTaskUpdates(prev.tasks, updates) } : prev));
        // 上游置为 done 时后端会在同一事务自动把 blocked 下游转 todo 并递增 version；落盘后重拉一次避免本地版本过旧
        if (plan.changes.some((change) => change.to_status === "done")) await refreshGraph();
      } catch (err) {
        if (goalIdRef.current === movingGoalId) {
          setGraph(snapshot);
          toast.error((err as Error).message || "任务更新失败，已恢复原状态");
          // 自检返工：批次里前几条可能已落盘、后面一条才冲突失败；确认冲突后以服务端为准重拉一次，避免本地快照与服务端分叉
          if ((err as { status?: number }).status === 409) void refreshGraph();
        }
      } finally {
        setMovingTaskId(null);
      }
    },
    [client, goalId, graph, movingTaskId, refreshGraph, toast],
  );

  const handleDecide = useCallback(
    async (proposalId: string, action: ProposalDecisionAction, counterNote?: string) => {
      const decideGoalId = goalId;
      const target = graph?.proposals_pending.find((item) => item.id === proposalId);
      try {
        await client.decideProposal(proposalId, { action, counter_note: counterNote });
        if (goalIdRef.current !== decideGoalId) return;
        // 先本地移除已决定的提案：即使随后的刷新失败，卡片也不会停留在可重复点击的待确认态
        setGraph((prev) =>
          prev ? { ...prev, proposals_pending: prev.proposals_pending.filter((item) => item.id !== proposalId) } : prev,
        );
        toast.success(
          action === "approve" ? "已同意，计划已按提案更新" : action === "counter_propose" ? "已提交修改意见，等待 AI 重新拆解" : "已拒绝，原计划不变",
        );
        if (action === "approve") {
          setProposalFeedback((prev) => prev.filter((item) => item.proposal.id !== proposalId));
        } else if (target) {
          const settled: PlanChangeProposal = {
            ...target,
            status: action === "counter_propose" ? "counter_proposed" : "rejected",
            counter_note: counterNote ?? "",
          };
          setProposalFeedback((prev) => [...prev.filter((item) => item.proposal.id !== proposalId), { proposal: settled, action, note: counterNote }]);
        }
        await refreshGraph();
      } catch (err) {
        if (goalIdRef.current !== decideGoalId) return;
        toast.error((err as Error).message || "确认失败，请稍后重试");
        await refreshGraph();
      }
    },
    [client, goalId, graph, refreshGraph, toast],
  );

  const handleCreateGoal = useCallback(
    async (payload: GoalCreatePayload): Promise<boolean> => {
      try {
        const created = await client.createGoal(payload);
        setGoals((prev) => [created, ...prev]);
        setProposalFeedback([]);
        setGraphError(null);
        setGraph(null);
        setGoalId(created.id);
        toast.success(`已创建目标「${created.title}」`);
        return true;
      } catch (err) {
        toast.error((err as Error).message || "创建目标失败");
        return false;
      }
    },
    [client, toast],
  );

  const handleCreateTask = useCallback(
    async (payload: TaskCreatePayload): Promise<boolean> => {
      if (!goalId) return false;
      try {
        await client.createTask(goalId, payload);
        toast.success("任务已创建");
        await refreshGraph();
        return true;
      } catch (err) {
        toast.error((err as Error).message || "创建任务失败");
        return false;
      }
    },
    [client, goalId, refreshGraph, toast],
  );

  const goal = graph?.goal ?? goals.find((item) => item.id === goalId) ?? null;
  const tasks = graph?.tasks ?? [];
  const edges = graph?.edges ?? [];
  const proposals = graph?.proposals_pending ?? [];
  const unlockedIds = useMemo(() => computeUnlockedTaskIds(tasks, edges), [tasks, edges]);
  const detailTask = detailTaskId ? tasks.find((task) => task.id === detailTaskId) ?? null : null;
  const goalOptions = useMemo(
    () => goals.map((item) => ({ value: item.id, label: item.title, hint: goalStatusLabel(item.status) })),
    [goals],
  );
  const needsLogin = ready && !mockMode && !token;
  const showSkeleton = !ready || (loadingGoals && goals.length === 0);

  const allTasksDone = Boolean(goal && goal.status === "active" && tasks.length > 0 && tasks.every((task) => task.status === "done"));

  const handleCompleteGoal = useCallback(async () => {
    if (!goal) return;
    try {
      const updated = await client.updateGoal(goal.id, { status: "completed" });
      setGoals((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
      setGraph((prev) => (prev && prev.goal.id === updated.id ? { ...prev, goal: updated } : prev));
      toast.success("目标已标记为已完成");
    } catch (err) {
      toast.error((err as Error).message || "更新目标状态失败");
    }
  }, [goal, client, toast]);

  const innerContent = (
    <div className="space-y-4">
        {showSkeleton ? (
          <div className="space-y-4" aria-busy="true" aria-label="正在加载协作任务">
            <Skeleton className="h-6 w-48" />
            <Skeleton className="h-4 w-72" />
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 lg:grid-cols-5">
              {[0, 1, 2, 3, 4].map((key) => (
                <Skeleton key={key} className="h-64 rounded-[18px]" />
              ))}
            </div>
          </div>
        ) : needsLogin ? (
          <div className="ui-card mx-auto mt-16 max-w-md space-y-4 p-6 text-center">
            <ListTodo className="mx-auto h-6 w-6 text-[var(--ink-quaternary)]" strokeWidth={1.75} aria-hidden="true" />
            <p className="text-sm text-[var(--ink-primary)]">请先登录工作台，再进入这个协作空间的任务页。</p>
            <a href="/" className={btnClass("primary", "sm")}>
              返回工作台登录
            </a>
          </div>
        ) : (
          <>
            {!embedded && (
              <PageHeader
                icon={ListTodo}
                title={drawerName ? `${drawerName} · 协作任务` : "协作任务"}
                description="用看板、光影流光连线图和列表推进目标；AI 想改计划会先弹出改前与改后对比，等你确认。"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <a href="/" className="ui-pill h-9 text-xs" aria-label="返回工作台">
                    <ArrowLeft className="h-4 w-4 opacity-60" strokeWidth={1.75} aria-hidden="true" />
                    工作台
                  </a>
                  {onOpenChat ? (
                    <button type="button" onClick={onOpenChat} className="ui-pill h-9 text-xs" aria-label="打开协作空间轻群聊">
                      <MessageSquare className="h-4 w-4 opacity-60" strokeWidth={1.75} aria-hidden="true" />
                      轻群聊
                    </button>
                  ) : (
                    <a
                      href={`/spaces/${encodeURIComponent(drawerId)}/chat`}
                      className="ui-pill h-9 text-xs"
                      aria-label="打开协作空间轻群聊"
                    >
                      <MessageSquare className="h-4 w-4 opacity-60" strokeWidth={1.75} aria-hidden="true" />
                      轻群聊
                    </a>
                  )}
                  {mockMode && <Badge tone="gray">演示数据</Badge>}
                  <button
                    type="button"
                    className="ui-pill h-9 w-9 justify-center px-0"
                    aria-label="刷新任务"
                    title="刷新"
                    onClick={() => {
                      setDetailTaskId(null);
                      setProposalFeedback([]);
                      if (goalId) {
                        if (!graphRef.current) setGraphError(null);
                        void refreshGraph();
                      } else {
                        setReloadNonce((value) => value + 1);
                      }
                    }}
                  >
                    <RefreshCw className="h-4 w-4 opacity-70" strokeWidth={1.75} aria-hidden="true" />
                  </button>
                  {goal && graph && tasks.length > 0 && (
                    <Button variant="primary" size="sm" icon={<Plus className="h-4 w-4" strokeWidth={1.75} />} onClick={() => setModal("task")}>
                      新建任务
                    </Button>
                  )}
                </div>
              </PageHeader>
            )}

            {loadError && goals.length === 0 ? (
              <div className="ui-card flex flex-wrap items-center justify-between gap-3 p-5 text-sm text-[var(--ink-secondary)]">
                <span className="inline-flex items-center gap-2">
                  <AlertCircle className="h-4 w-4 shrink-0 text-[var(--danger)]" strokeWidth={1.75} aria-hidden="true" />
                  {loadError}
                </span>
                <div className="flex flex-wrap items-center gap-2">
                  {!embedded && loadError.includes("无效的协作空间 ID") && (
                    <a href="/spaces/demo/tasks?mock=1" className={btnClass("primary", "sm")}>
                      查看演示数据
                    </a>
                  )}
                  <Button variant="outline" size="sm" onClick={() => setReloadNonce((value) => value + 1)}>
                    重试
                  </Button>
                </div>
              </div>
            ) : goals.length === 0 ? (
              <EmptyState icon={Target} className="ui-card py-14">
                <span className="text-sm font-medium text-[var(--ink-primary)]">还没有协作目标</span>
                <span className="text-xs">先立一个目标，再把任务拆开、连上依赖，让团队和 AI 一起推进。</span>
                <Button variant="primary" size="sm" icon={<Plus className="h-4 w-4" strokeWidth={1.75} />} onClick={() => setModal("goal")}>
                  新建目标
                </Button>
              </EmptyState>
            ) : (
              <>
                <div className="flex min-w-0 flex-wrap items-center gap-2">
                  <MenuSelect
                    label="切换协作目标"
                    icon={Target}
                    value={goalId}
                    onChange={(value) => {
                      setDetailTaskId(null);
                      setProposalFeedback([]);
                      setGraphError(null);
                      setGraph(null);
                      setGoalId(value);
                    }}
                    options={goalOptions}
                    className="h-9 max-w-full"
                    menuWidth={320}
                  />
                  {goal && (
                    <Badge tone={goal.status === "completed" ? "green" : goal.status === "archived" ? "gray" : "blue"}>
                      {goalStatusLabel(goal.status)}
                    </Badge>
                  )}
                  {goal?.description && <span className="min-w-0 truncate text-xs text-[var(--ink-secondary)]">{goal.description}</span>}
                  <div className="ml-auto flex flex-wrap items-center gap-2">
                    {embedded && mockMode && <Badge tone="gray">演示数据</Badge>}
                    {embedded && (
                      <button
                        type="button"
                        className="ui-pill h-8 w-8 justify-center px-0"
                        aria-label="刷新任务"
                        title="刷新"
                        onClick={() => {
                          setDetailTaskId(null);
                          setProposalFeedback([]);
                          if (goalId) {
                            if (!graphRef.current) setGraphError(null);
                            void refreshGraph();
                          } else {
                            setReloadNonce((value) => value + 1);
                          }
                        }}
                      >
                        <RefreshCw className="h-4 w-4 opacity-70" strokeWidth={1.75} aria-hidden="true" />
                      </button>
                    )}
                    <Button
                      variant="ghost"
                      size="xs"
                      icon={<Plus className="h-3.5 w-3.5" strokeWidth={1.75} />}
                      onClick={() => setModal("goal")}
                    >
                      添加目标
                    </Button>
                    {embedded && goal && graph && tasks.length > 0 && (
                      <Button variant="primary" size="sm" icon={<Plus className="h-4 w-4" strokeWidth={1.75} />} onClick={() => setModal("task")}>
                        新建任务
                      </Button>
                    )}
                  </div>
                </div>

                {allTasksDone && (
                  <div className="ui-card flex flex-wrap items-center justify-between gap-3 border-[color-mix(in_srgb,var(--success)_35%,var(--line))] bg-[color-mix(in_srgb,var(--success)_6%,var(--surface))] px-4 py-3 text-xs">
                    <span className="inline-flex items-center gap-2 font-medium text-[var(--ink-primary)]">
                      <CheckCircle2 className="h-4 w-4 shrink-0 text-[var(--success)]" strokeWidth={1.75} aria-hidden="true" />
                      本目标下的 {tasks.length} 条任务已全部完成，可以收尾了。
                    </span>
                    <Button variant="primary" size="xs" onClick={() => void handleCompleteGoal()}>
                      将目标标为已完成
                    </Button>
                  </div>
                )}

                {proposals.length > 0 && (
                  <section aria-label="待确认的计划变更" className="space-y-2.5">
                    <h3 className="flex items-center gap-2 text-[13px] font-semibold text-[var(--ink-primary)]">
                      待确认的计划变更
                      <span className="ui-chip">{proposals.length}</span>
                    </h3>
                    <div className="grid grid-cols-1 items-start gap-3 xl:grid-cols-2">
                      {proposals.map((proposal) => (
                        <PlanChangeProposalCard
                          key={proposal.id}
                          proposal={proposal}
                          tasks={tasks}
                          users={users}
                          edges={edges}
                          onDecide={handleDecide}
                        />
                      ))}
                    </div>
                  </section>
                )}

                {proposalFeedback.length > 0 && (
                  <div className="grid grid-cols-1 items-start gap-3 xl:grid-cols-2" data-testid="proposal-feedback-list" aria-live="polite">
                    {proposalFeedback.map((item) => (
                      <PlanChangeProposalCard
                        key={item.proposal.id}
                        proposal={item.proposal}
                        tasks={tasks}
                        users={users}
                        edges={edges}
                        onDecide={handleDecide}
                        decision={{ action: item.action, note: item.note }}
                      />
                    ))}
                  </div>
                )}

                <div className="space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <Tabs<CollabTaskView> label="任务视图" value={view} onChange={setView} items={VIEW_ITEMS} />
                    {graph && (
                      <span className="text-xs tabular-nums text-[var(--ink-secondary)]">
                        {tasks.length} 个任务 · {edges.length} 条依赖 · {proposals.length} 条待确认变更
                      </span>
                    )}
                  </div>

                  {!graph ? (
                    graphError ? (
                      <div className="ui-card flex flex-wrap items-center justify-between gap-3 p-5 text-sm text-[var(--ink-secondary)]">
                        <span className="inline-flex items-center gap-2">
                          <AlertCircle className="h-4 w-4 shrink-0 text-[var(--danger)]" strokeWidth={1.75} aria-hidden="true" />
                          {graphError}
                        </span>
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => {
                            setGraphError(null);
                            if (goalId) void refreshGraph();
                            else setReloadNonce((value) => value + 1);
                          }}
                        >
                          重试
                        </Button>
                      </div>
                    ) : (
                      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 lg:grid-cols-5" aria-busy="true" aria-label="正在加载任务列表">
                        {[0, 1, 2, 3, 4].map((key) => (
                          <Skeleton key={key} className="h-56 rounded-[18px]" />
                        ))}
                      </div>
                    )
                  ) : tasks.length === 0 ? (
                    <EmptyState icon={ListTodo} className="ui-card py-14">
                      <span className="text-sm font-medium text-[var(--ink-primary)]">这个目标下还没有任务</span>
                      <span className="text-xs">先建第一个任务，再去连线图里补上下游依赖，AI 也可以帮你拆解。</span>
                      <Button variant="primary" size="sm" icon={<Plus className="h-4 w-4" strokeWidth={1.75} />} onClick={() => setModal("task")}>
                        新建任务
                      </Button>
                    </EmptyState>
                  ) : view === "kanban" ? (
                    <KanbanView
                      tasks={tasks}
                      users={users}
                      unlockedIds={unlockedIds}
                      movingTaskId={movingTaskId}
                      onMove={(taskId, toStatus, toIndex) => void handleMoveTask(taskId, toStatus, toIndex)}
                      onOpenTask={setDetailTaskId}
                    />
                  ) : view === "graph" ? (
                    <TaskGraphView
                      key={`${graph.goal.id}:${tasks.length}:${edges.length}`}
                      tasks={tasks}
                      edges={edges}
                      users={users}
                      unlockedIds={unlockedIds}
                      onSelectTask={setDetailTaskId}
                    />
                  ) : (
                    <TaskListView tasks={tasks} users={users} unlockedIds={unlockedIds} onOpenTask={setDetailTaskId} />
                  )}
                </div>
              </>
            )}

            {detailTask && (
              <TaskDetailModal
                task={detailTask}
                tasks={tasks}
                edges={edges}
                users={users}
                unlocked={unlockedIds.includes(detailTask.id)}
                onClose={() => setDetailTaskId(null)}
              />
            )}
            {modal === "goal" && <CreateGoalModal onClose={() => setModal("none")} onCreate={handleCreateGoal} />}
            {modal === "task" && goal && <CreateTaskModal users={users} onClose={() => setModal("none")} onCreate={handleCreateTask} />}
          </>
        )}
    </div>
  );

  if (embedded) return innerContent;

  return (
    <main className="min-h-screen bg-[var(--bg-canvas)]">
      <div className="mx-auto w-full max-w-[1440px] px-4 py-5 lg:px-8 lg:py-6">{innerContent}</div>
    </main>
  );
}
