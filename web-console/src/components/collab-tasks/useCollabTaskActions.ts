"use client";
import { useCallback, type Dispatch, type MutableRefObject, type SetStateAction } from "react";
import {
  cancelHarnessRun,
  decideProposalAndResume,
  startHarnessRun,
} from "@/lib/space-chat-api";
import {
  createCollabTasksApi,
  type CollabFlowTemplate,
  type CollabGoal,
  type CollabTask,
  type FlowTemplateApplyPayload,
  GoalCreatePayload,
  GoalGraph,
  GoalStatus,
  GoalUpdatePayload,
  PlanChangeProposal,
  ProposalDecisionAction,
  TaskDeliverableSubmitPayload,
  TaskOutputFormat,
  TaskReviewAction,
  TaskStatus,
  TaskUpdatePayload,
} from "@/lib/collab-tasks-api";
import { applyServerTaskUpdates, planTaskMove } from "./collabTasksLogic";

export type ProposalFeedbackItem = {
  proposal: PlanChangeProposal;
  action: ProposalDecisionAction;
  note?: string;
};

interface UseCollabTaskActionsArgs {
  client: ReturnType<typeof createCollabTasksApi>;
  token: string | null;
  drawerId: string;
  goalId: string;
  goal: CollabGoal | null;
  graph: GoalGraph | null;
  goalLocked: boolean;
  effectiveCanEdit: boolean;
  movingTaskId: string | null;
  batchBusy: boolean;
  goalIdRef: MutableRefObject<string>;
  graphRef: MutableRefObject<GoalGraph | null>;
  mutationSeqRef: MutableRefObject<number>;
  lastRunSigRef: MutableRefObject<string>;
  setGoals: Dispatch<SetStateAction<CollabGoal[]>>;
  setGoalId: Dispatch<SetStateAction<string>>;
  setGraph: Dispatch<SetStateAction<GoalGraph | null>>;
  setGraphError: Dispatch<SetStateAction<string | null>>;
  setTemplates: Dispatch<SetStateAction<CollabFlowTemplate[]>>;
  setMovingTaskId: Dispatch<SetStateAction<string | null>>;
  setDetailTaskId: Dispatch<SetStateAction<string | null>>;
  setActiveRunId: Dispatch<SetStateAction<string | null>>;
  setBatchBusy: Dispatch<SetStateAction<boolean>>;
  setTeamRefreshNonce: Dispatch<SetStateAction<number>>;
  setProposalFeedback: Dispatch<SetStateAction<ProposalFeedbackItem[]>>;
  refreshGraph: () => Promise<void>;
  toast: {
    success: (msg: string) => void;
    error: (msg: string) => void;
    info: (msg: string) => void;
  };
}

export function useCollabTaskActions({
  client,
  token,
  drawerId,
  goalId,
  goal,
  graph,
  goalLocked,
  effectiveCanEdit,
  movingTaskId,
  batchBusy,
  goalIdRef,
  graphRef,
  mutationSeqRef,
  lastRunSigRef,
  setGoals,
  setGoalId,
  setGraph,
  setGraphError,
  setTemplates,
  setMovingTaskId,
  setDetailTaskId,
  setActiveRunId,
  setBatchBusy,
  setTeamRefreshNonce,
  setProposalFeedback,
  refreshGraph,
  toast,
}: UseCollabTaskActionsArgs) {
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
  }, [client, goalId, goalIdRef, goalLocked, graph, movingTaskId, mutationSeqRef, refreshGraph, setGraph, setMovingTaskId, toast]);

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
  }, [client, goalId, goalIdRef, goalLocked, graphRef, mutationSeqRef, refreshGraph, toast]);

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
  }, [client, goalId, goalIdRef, goalLocked, mutationSeqRef, refreshGraph, setDetailTaskId, toast]);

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
  }, [client, drawerId, goalId, goalIdRef, goalLocked, graph, lastRunSigRef, mutationSeqRef, refreshGraph, setActiveRunId, setGraph, setProposalFeedback, token, toast]);

  const handleStartBreakdown = useCallback(async (instruction: string): Promise<boolean> => {
    if (!token) { toast.error("请先登录工作台，再使用 AI 拆解"); return false; }
    if (!goalId) { toast.error("请先选择或创建一个协作目标"); return false; }
    if (goalLocked || !effectiveCanEdit) { toast.error("目标已归档或无编辑权限，不能让 AI 拆解"); return false; }
    const prompt = instruction.trim() || "请把目标拆解为可执行任务并给出依赖";
    try {
      const run = await startHarnessRun(token, { drawer_id: drawerId, goal_id: goalId, room_id: null, prompt });
      lastRunSigRef.current = ""; setActiveRunId(run.id); toast.info("AI 拆解已开始，执行进度显示在任务页顶部"); return true;
    } catch (err) { toast.error((err as Error).message || "启动 AI 拆解失败"); return false; }
  }, [drawerId, effectiveCanEdit, goalId, goalLocked, lastRunSigRef, setActiveRunId, toast, token]);

  const handleCreateGoal = useCallback(async (payload: GoalCreatePayload): Promise<boolean> => {
    try {
      const created = await client.createGoal(payload);
      setGoals((p) => [created, ...p]); setProposalFeedback([]); setGraphError(null); setGraph(null);
      setActiveRunId(null); lastRunSigRef.current = ""; setGoalId(created.id);
      toast.success(`已创建目标「${created.title}」`); return true;
    } catch (err) { toast.error((err as Error).message || "创建目标失败"); return false; }
  }, [client, lastRunSigRef, setActiveRunId, setGoalId, setGoals, setGraph, setGraphError, setProposalFeedback, toast]);

  const handlePersistPosition = useCallback(async (taskId: string, x: number, y: number) => {
    if (goalLocked || !effectiveCanEdit) return;
    try {
      mutationSeqRef.current += 1;
      const updated = await client.updateTask(taskId, { canvas_x: x, canvas_y: y });
      setGraph((p) => (p ? { ...p, tasks: applyServerTaskUpdates(p.tasks, [updated]) } : p));
    } catch { /* 位置落盘失败静默忽略，刷新回退云端坐标 */ }
  }, [client, effectiveCanEdit, goalLocked, mutationSeqRef, setGraph]);

  const handleResetPositions = useCallback(async () => {
    if (goalLocked || !effectiveCanEdit || !graphRef.current) return;
    const placed = graphRef.current.tasks.filter((t) => t.canvas_x != null || t.canvas_y != null);
    if (placed.length === 0) return;
    try {
      mutationSeqRef.current += 1;
      const updates = await Promise.all(placed.map((t) => client.updateTask(t.id, { canvas_x: null, canvas_y: null })));
      setGraph((p) => (p ? { ...p, tasks: applyServerTaskUpdates(p.tasks, updates) } : p));
    } catch { toast.error("重置云端位置失败，请稍后重试"); }
  }, [client, effectiveCanEdit, goalLocked, graphRef, mutationSeqRef, setGraph, toast]);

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
  }, [client, goalId, goalIdRef, goalLocked, mutationSeqRef, refreshGraph, setGraph, toast]);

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
  }, [client, goalId, goalIdRef, goalLocked, mutationSeqRef, refreshGraph, setGraph, toast]);

  const applyGoalPatch = useCallback(async (payload: GoalUpdatePayload, successMsg: string, failMsg: string): Promise<boolean> => {
    if (!goal) return false;
    try {
      const updated = await client.updateGoal(goal.id, payload);
      setGoals((p) => p.map((it) => (it.id === updated.id ? updated : it)));
      setGraph((p) => (p && p.goal.id === updated.id ? { ...p, goal: updated } : p));
      toast.success(successMsg); return true;
    } catch (err) { toast.error((err as Error).message || failMsg); return false; }
  }, [client, goal, setGoals, setGraph, toast]);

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
  }, [client, effectiveCanEdit, goalLocked, lastRunSigRef, refreshGraph, setActiveRunId, setTeamRefreshNonce, toast]);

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
  }, [token, refreshGraph, setTeamRefreshNonce, toast]);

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
  }, [batchBusy, client, effectiveCanEdit, goal, goalLocked, lastRunSigRef, refreshGraph, setActiveRunId, setBatchBusy, setTeamRefreshNonce, toast]);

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
  }, [client, effectiveCanEdit, goalLocked, refreshGraph, setTeamRefreshNonce, toast]);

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
  }, [client, effectiveCanEdit, goalLocked, lastRunSigRef, refreshGraph, setActiveRunId, setTeamRefreshNonce, toast]);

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
  }, [client, lastRunSigRef, setActiveRunId, setGoalId, setGoals, setGraph, setGraphError, setProposalFeedback, setTemplates, toast]);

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
  }, [client, goal, setTemplates, toast]);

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
  }, [client, setTemplates, toast]);

  const handleGoalStatus = useCallback(async (next: GoalStatus) => {
    if (!goal) return;
    try {
      const updated = await client.updateGoal(goal.id, { status: next });
      setGoals((p) => p.map((it) => (it.id === updated.id ? updated : it)));
      setGraph((p) => (p && p.goal.id === updated.id ? { ...p, goal: updated } : p));
      toast.success(next === "archived" ? "目标已归档，现在是只读状态" : next === "active" ? "目标已恢复，可以继续编辑" : "目标状态已更新");
    } catch (err) { toast.error((err as Error).message || "更新目标状态失败"); }
  }, [client, goal, setGoals, setGraph, toast]);

  return {
    handleMoveTask,
    handleUpdateTask,
    handleDeleteTask,
    handleDecide,
    handleStartBreakdown,
    handleCreateGoal,
    handlePersistPosition,
    handleResetPositions,
    handleAddEdge,
    handleDeleteEdge,
    applyGoalPatch,
    handleToggleCriterion,
    handleToggleAutoRelay,
    handleTriggerTaskAiRun,
    handleCancelTaskRun,
    handleBatchRunReady,
    handleSubmitDeliverable,
    handleReviewTask,
    handleApplyTemplate,
    handleSaveAsTemplate,
    handleDeleteTemplate,
    handleGoalStatus,
  };
}
