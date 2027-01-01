"use client";
import "@xyflow/react/dist/style.css";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  Background, BackgroundVariant, BaseEdge, ConnectionLineType, Handle, MarkerType, MiniMap, Position,
  ReactFlow, getSmoothStepPath, useNodesState,
  type Connection, type Edge, type EdgeProps, type Node as FlowNode, type NodeProps, type ReactFlowInstance,
} from "@xyflow/react";
import {
  ArrowDown, ArrowRight, Calendar, Check, CheckCircle2, Circle, CircleAlert, CircleDot, CircleHelp,
  Clock, Eye, Flag, Fullscreen, GitBranch, ListFilter, LockOpen, Map as MapIcon, Minus, Move, Plus,
  Search, SearchX, Trash2, UserRound, Workflow, Wrench, X,
} from "lucide-react";
import { AiMark, Button, Spinner, cn, useToast } from "@/components/ui";
import type { CollabTask, CollabUserOption, TaskEdge, TaskStatus } from "@/lib/collab-tasks-api";
import {
  TASK_NODE_HEIGHT, TASK_NODE_WIDTH, TASK_STATUS_ORDER, checkDependency, executorKindLabel, filterGraphTaskIds,
  formatAssigneeNames, formatDateTime, formatMonthDay, layoutTaskGraph, mergeNodePositions,
  taskAssigneeIds, taskPriorityLabel, taskStatusLabel, traceDependencyChain,
  type GraphStatusFilter, type NodePositionMap,
} from "./collabTasksLogic";

type GraphDirection = "LR" | "TB";
type ChainRole = "none" | "focused" | "upstream" | "downstream" | "dimmed";
type TaskNodeData = {
  task: CollabTask; assigneeName: string; hasAssignee: boolean; unlocked: boolean;
  chainRole: ChainRole; direction: GraphDirection; canEdit: boolean;
};
type DependencyEdgeData = { tone: "default" | "unlocked" | "upstream" | "downstream" | "dimmed"; emphasized: boolean; muted: boolean; };
type TaskFlowNode = FlowNode<TaskNodeData, "task">;
type TaskFlowEdge = Edge<DependencyEdgeData, "dependency">;

const STATUS_ICONS: Record<TaskStatus, typeof Circle> = {
  todo: Circle, in_progress: CircleDot, waiting_approval: Clock, done: CheckCircle2, blocked: CircleAlert,
};
const SMART_FIT_MIN_ZOOM = 0.48;
const SMART_FIT_READABLE_ZOOM = 0.78;
const SMART_FIT_MOBILE_ZOOM = 0.88;
const NARROW_VIEWPORT_PX = 640;

function dueTone(task: CollabTask): "overdue" | "today" | null {
  if (!task.due_at || task.status === "done") return null;
  const due = new Date(task.due_at);
  if (Number.isNaN(due.getTime())) return null;
  const now = new Date();
  const startToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const startDue = new Date(due.getFullYear(), due.getMonth(), due.getDate()).getTime();
  return startDue < startToday ? "overdue" : startDue === startToday ? "today" : null;
}

const initialOf = (name: string) => (!name.trim() || name.trim() === "未指派" ? "?" : name.trim().slice(0, 1).toUpperCase());
const motionMs = (duration: number) =>
  typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : duration;

/** 从真实数据库任务字段读取已保存的节点坐标（跨设备持久化）。 */
function positionsFromTasks(tasks: CollabTask[]): NodePositionMap {
  const map: NodePositionMap = {};
  for (const t of tasks) {
    if (typeof t.canvas_x === "number" && Number.isFinite(t.canvas_x) && typeof t.canvas_y === "number" && Number.isFinite(t.canvas_y)) {
      map[t.id] = { x: t.canvas_x, y: t.canvas_y };
    }
  }
  return map;
}

function TaskDependencyEdge({ id, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, markerEnd, data, selected }: EdgeProps<TaskFlowEdge>) {
  const [edgePath] = getSmoothStepPath({ sourceX, sourceY, sourcePosition, targetX, targetY, targetPosition, borderRadius: 16, offset: 22 });
  const tone = data?.tone ?? "default";
  return (
    <BaseEdge
      id={id} path={edgePath} markerEnd={markerEnd} interactionWidth={24}
      className={cn("collab-wire", `collab-wire-${tone}`, (data?.emphasized || selected) && "collab-wire-emphasized", data?.muted && "collab-wire-muted", selected && "collab-wire-selected")}
    />
  );
}

function TaskNode({ data, dragging }: NodeProps<TaskFlowNode>) {
  const { task, assigneeName, hasAssignee, unlocked, chainRole, direction, canEdit } = data;
  const due = formatMonthDay(task.due_at), dueLabel = formatDateTime(task.due_at), dueState = dueTone(task);
  const StatusIcon = STATUS_ICONS[task.status] ?? Circle;
  const targetPosition = direction === "LR" ? Position.Left : Position.Top;
  const sourcePosition = direction === "LR" ? Position.Right : Position.Bottom;
  return (
    <div
      className={cn("collab-task-node", chainRole !== "none" && `collab-task-node-${chainRole}`, dragging && "collab-task-node-dragging")}
      data-status={task.status} style={{ width: TASK_NODE_WIDTH, height: TASK_NODE_HEIGHT }}
    >
      {canEdit && <Handle type="target" position={targetPosition} id="target" className="collab-task-handle" aria-label="依赖终点连接点" title="把依赖线拖到这里" />}
      <div className="collab-node-head">
        <span className="collab-node-status" data-status={task.status}>
          <StatusIcon className="collab-node-status-icon" strokeWidth={1.75} aria-hidden="true" />
          <span>{taskStatusLabel(task.status)}</span>
        </span>
        <span className="collab-node-marks">
          {task.executor_kind && task.executor_kind !== "human" && (
            <span className="inline-flex items-center gap-0.5 text-[11px] font-medium text-[var(--brand)]" title={executorKindLabel(task.executor_kind)}>
              <AiMark className="h-3.5 w-3.5" />
            </span>
          )}
          {task.step_code && <span className="collab-node-step-code tabular-nums">{task.step_code}</span>}
          {unlocked && <span className="collab-node-unlocked" title="上游已完成，已解锁"><LockOpen className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" /><span className="sr-only">已解锁</span></span>}
          {task.priority !== "low" && (
            <span className={cn("collab-node-priority", task.priority === "high" && "collab-node-priority-high", task.priority === "urgent" && "collab-node-priority-urgent")} title={`优先级：${taskPriorityLabel(task.priority)}`}>
              <Flag className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
              <span className="sr-only">优先级：{taskPriorityLabel(task.priority)}</span>
            </span>
          )}
        </span>
      </div>
      <p className="collab-node-title" title={task.title}>{task.title}</p>
      <div className="collab-node-foot">
        <span className="collab-node-assignee">
          <span className={cn("collab-node-avatar", !hasAssignee && "collab-node-avatar-empty")} aria-hidden="true">
            {!hasAssignee ? <UserRound className="h-3.5 w-3.5" strokeWidth={1.75} /> : initialOf(assigneeName)}
          </span>
          <span className={cn("collab-node-assignee-name", !hasAssignee && "is-empty")}>{assigneeName}</span>
          {task.skill_name && (
            <span className="collab-node-skill" title={`挂载技能：${task.skill_name}`}>
              <Wrench className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
            </span>
          )}
        </span>
        {due && (
          <span className={cn("collab-node-due", dueState === "overdue" && "collab-node-due-overdue", dueState === "today" && "collab-node-due-today")} title={dueLabel ? `截止 ${dueLabel}` : undefined}>
            <Calendar className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />{due}
          </span>
        )}
      </div>
      {canEdit && <Handle type="source" position={sourcePosition} id="source" className="collab-task-handle" aria-label="依赖起点连接点" title="从这里拖出依赖线" />}
    </div>
  );
}

const NODE_TYPES = { task: TaskNode };
const EDGE_TYPES = { dependency: TaskDependencyEdge };

function miniMapNodeColor(node: FlowNode): string {
  const status = (node.data as TaskNodeData | undefined)?.task?.status;
  return status === "done" ? "var(--success)" : status === "in_progress" ? "var(--brand)" : status === "waiting_approval" ? "var(--warning)" : status === "blocked" ? "var(--danger)" : "var(--ink-quaternary)";
}

function StatusFilterMenu({ value, total, counts, onChange }: { value: GraphStatusFilter; total: number; counts: Record<TaskStatus, number>; onChange: (next: GraphStatusFilter) => void }) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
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
  const toggle = () => {
    if (!open && btnRef.current) {
      const r = btnRef.current.getBoundingClientRect();
      const width = Math.min(196, window.innerWidth - 16);
      const estH = (TASK_STATUS_ORDER.length + 1) * 36 + 16;
      setPos({ left: Math.max(8, Math.min(window.innerWidth - width - 8, r.right - width)), top: window.innerHeight - r.bottom < estH + 12 ? Math.max(8, r.top - estH - 6) : r.bottom + 6 });
    }
    setOpen((p) => !p);
  };
  const options = [{ value: "all" as GraphStatusFilter, label: "全部状态", count: total }, ...TASK_STATUS_ORDER.map((s) => ({ value: s as GraphStatusFilter, label: taskStatusLabel(s), count: counts[s] ?? 0 }))];
  return (
    <>
      <button ref={btnRef} type="button" className={cn("collab-tool-icon collab-filter-trigger", value !== "all" && "is-active")} aria-label="按状态筛选" aria-haspopup="listbox" aria-expanded={open} title="按状态筛选" onClick={toggle}>
        <ListFilter className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
        {value !== "all" && <span className="collab-filter-active-dot" aria-hidden="true" />}
      </button>
      {mounted && open && pos && createPortal(
        <div ref={popRef} role="listbox" aria-label="按状态筛选" className="ui-menu collab-filter-menu ui-enter-scale fixed z-[70]" style={{ left: pos.left, top: pos.top, width: 196 }}>
          {options.map((opt) => {
            const active = opt.value === value;
            const Icon = opt.value === "all" ? null : STATUS_ICONS[opt.value as TaskStatus];
            return (
              <button key={opt.value} type="button" role="option" aria-selected={active} className={cn("ui-menu-item collab-filter-item", active && "is-active")} onClick={() => { onChange(opt.value); setOpen(false); }}>
                {Icon ? <Icon className="collab-filter-option-icon" data-status={opt.value} strokeWidth={1.75} aria-hidden="true" /> : <ListFilter className="collab-filter-option-icon collab-filter-all-icon" strokeWidth={1.75} aria-hidden="true" />}
                <span className="min-w-0 flex-1 truncate text-left">{opt.label}</span>
                <span className="collab-filter-count tabular-nums">{opt.count}</span>
                {active && <Check className="h-3.5 w-3.5 shrink-0 text-[var(--brand)]" strokeWidth={1.75} aria-hidden="true" />}
              </button>
            );
          })}
        </div>, document.body,
      )}
    </>
  );
}

function CanvasHelp({ canEdit }: { canEdit: boolean }) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => { if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("pointerdown", onDown); document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("pointerdown", onDown); document.removeEventListener("keydown", onKey); };
  }, [open]);
  return (
    <div className="collab-help" ref={rootRef}>
      <button type="button" className="collab-dock-btn" aria-label="画布操作说明" title="操作说明" aria-expanded={open} onClick={() => setOpen((p) => !p)}>
        <CircleHelp className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
      </button>
      {open && (
        <div className="collab-help-pop" role="dialog" aria-label="画布操作说明">
          <p className="collab-help-title">画布操作</p>
          <ul className="collab-help-list">
            <li><Move strokeWidth={1.75} aria-hidden="true" /><span>拖动卡片调整位置，已自动保存到云端</span></li>
            {canEdit ? (
              <>
                <li><GitBranch strokeWidth={1.75} aria-hidden="true" /><span>悬停卡片，从边缘圆点拖到另一张卡片建立依赖</span></li>
                <li><Trash2 strokeWidth={1.75} aria-hidden="true" /><span>点击连线选中，按 Delete 或点垃圾桶移除依赖</span></li>
              </>
            ) : <li><Eye strokeWidth={1.75} aria-hidden="true" /><span>当前为只读权限，可以查看但不能改依赖</span></li>}
            <li><Search strokeWidth={1.75} aria-hidden="true" /><span>搜索任务后按回车定位；左下角可缩放与适应画布</span></li>
          </ul>
        </div>
      )}
    </div>
  );
}

/** 任务依赖画布：拖拽坐标持久化到后端数据库（canvas_x/canvas_y），自动排版清空后端坐标。 */
export function TaskGraphView({
  goalId, tasks, edges, users, unlockedIds, canEdit = true,
  onSelectTask, onAddEdge, onDeleteEdge, onPersistPosition, onResetPositions,
}: {
  goalId: string; tasks: CollabTask[]; edges: TaskEdge[]; users: CollabUserOption[]; unlockedIds: string[]; canEdit?: boolean;
  onSelectTask: (taskId: string) => void;
  onAddEdge?: (fromTaskId: string, toTaskId: string) => Promise<boolean>;
  onDeleteEdge?: (edgeId: string) => Promise<boolean>;
  onPersistPosition?: (taskId: string, x: number, y: number) => Promise<void> | void;
  onResetPositions?: () => Promise<void> | void;
}) {
  const toast = useToast();
  const flowRef = useRef<ReactFlowInstance<TaskFlowNode, TaskFlowEdge> | null>(null);
  const stageRef = useRef<HTMLDivElement | null>(null);
  const placedNodesRef = useRef<Array<{ id: string; x: number; y: number; width: number; height: number }>>([]);
  const initialDirectionRef = useRef<GraphDirection | null>(null);
  if (initialDirectionRef.current === null) initialDirectionRef.current = typeof window !== "undefined" && window.innerWidth < NARROW_VIEWPORT_PX ? "TB" : "LR";
  const directionRef = useRef<GraphDirection>(initialDirectionRef.current);
  const connectingRef = useRef(false);
  const draggingRef = useRef(false);
  const pendingNodeSyncRef = useRef(false);
  const initialFitDoneRef = useRef(false);

  const [direction, setDirection] = useState<GraphDirection>(initialDirectionRef.current);
  const [positions, setPositions] = useState<NodePositionMap>(() => positionsFromTasks(tasks));
  const [focusedTaskId, setFocusedTaskId] = useState<string | null>(null);
  const [selectedEdgeId, setSelectedEdgeId] = useState<string | null>(null);
  const [confirmDeleteEdgeId, setConfirmDeleteEdgeId] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<GraphStatusFilter>("all");
  const [pendingConnect, setPendingConnect] = useState(false);
  const [deletingEdge, setDeletingEdge] = useState(false);
  const [zoomPercent, setZoomPercent] = useState(100);
  const [fitNonce, setFitNonce] = useState(0);
  const [showMiniMap, setShowMiniMap] = useState(true);

  const unlocked = useMemo(() => new Set(unlockedIds), [unlockedIds]);
  const taskById = useMemo(() => new Map(tasks.map((t) => [t.id, t])), [tasks]);
  const userById = useMemo(() => new Map(users.map((u) => [u.id, u])), [users]);
  const layout = useMemo(() => layoutTaskGraph(tasks, edges, direction), [tasks, edges, direction]);
  const placedNodes = useMemo(() => mergeNodePositions(layout.nodes, positions), [layout.nodes, positions]);
  placedNodesRef.current = placedNodes;
  directionRef.current = direction;

  useEffect(() => {
    if (draggingRef.current) return;
    setPositions(positionsFromTasks(tasks));
  }, [goalId, tasks]);

  const statusCounts = useMemo(() => {
    const counts: Record<TaskStatus, number> = { todo: 0, in_progress: 0, waiting_approval: 0, done: 0, blocked: 0 };
    for (const t of tasks) counts[t.status] = (counts[t.status] ?? 0) + 1;
    return counts;
  }, [tasks]);

  const chain = useMemo(() => (focusedTaskId && taskById.has(focusedTaskId) ? traceDependencyChain(focusedTaskId, edges) : null), [focusedTaskId, edges, taskById]);
  const filterActive = query.trim().length > 0 || statusFilter !== "all";
  const matchIds = useMemo(() => filterGraphTaskIds(tasks, query, statusFilter), [tasks, query, statusFilter]);
  const previousFilterKeyRef = useRef("0:");

  const derivedNodes = useMemo<TaskFlowNode[]>(() => placedNodes.flatMap((item) => {
    const task = taskById.get(item.id);
    if (!task) return [];
    const chainRole: ChainRole = !chain ? "none" : item.id === chain.focusedId ? "focused" : chain.upstreamNodeIds.has(item.id) ? "upstream" : chain.downstreamNodeIds.has(item.id) ? "downstream" : "dimmed";
    const ids = taskAssigneeIds(task);
    return [{
      id: item.id, type: "task" as const, position: { x: item.x, y: item.y }, draggable: true, selectable: true,
      hidden: filterActive && !matchIds.has(item.id),
      data: { task, assigneeName: formatAssigneeNames(ids, userById, 1), hasAssignee: ids.length > 0, unlocked: unlocked.has(item.id), chainRole, direction, canEdit },
    }];
  }), [placedNodes, taskById, userById, unlocked, chain, direction, canEdit, filterActive, matchIds]);

  const [nodes, setNodes, onNodesChange] = useNodesState<TaskFlowNode>(derivedNodes);
  useEffect(() => {
    if (draggingRef.current) { pendingNodeSyncRef.current = true; return; }
    pendingNodeSyncRef.current = false; setNodes(derivedNodes);
  }, [derivedNodes, setNodes]);
  useEffect(() => { setFocusedTaskId(null); setSelectedEdgeId(null); setConfirmDeleteEdgeId(null); setQuery(""); setStatusFilter("all"); }, [goalId]);

  const smartFit = useCallback((duration: number) => {
    const instance = flowRef.current, stage = stageRef.current, cur = placedNodesRef.current;
    if (!instance || !stage || cur.length === 0) return;
    const rect = stage.getBoundingClientRect();
    if (rect.width < 40 || rect.height < 40) return;
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const n of cur) { minX = Math.min(minX, n.x); minY = Math.min(minY, n.y); maxX = Math.max(maxX, n.x + n.width); maxY = Math.max(maxY, n.y + n.height); }
    const gw = Math.max(1, maxX - minX), gh = Math.max(1, maxY - minY);
    const padding = { top: 32, right: 40, bottom: 64, left: 40 };
    const availWidth = Math.max(80, rect.width - padding.left - padding.right), availHeight = Math.max(80, rect.height - padding.top - padding.bottom);
    if (Math.min(availWidth / gw, availHeight / gh, 1.05) >= SMART_FIT_MIN_ZOOM) { void instance.fitView({ padding, maxZoom: 1.05, duration }); return; }
    const zoom = directionRef.current === "TB" && typeof window !== "undefined" && window.innerWidth < NARROW_VIEWPORT_PX ? SMART_FIT_MOBILE_ZOOM : SMART_FIT_READABLE_ZOOM;
    const scaledWidth = gw * zoom, scaledHeight = gh * zoom;
    let x: number; let y: number;
    if (directionRef.current === "LR") {
      x = padding.left - minX * zoom;
      y = scaledHeight <= availHeight ? padding.top + (availHeight - scaledHeight) / 2 - minY * zoom : padding.top - minY * zoom;
    } else {
      x = scaledWidth <= availWidth ? padding.left + (availWidth - scaledWidth) / 2 - minX * zoom : padding.left - minX * zoom;
      y = padding.top - minY * zoom;
    }
    void instance.setViewport({ x, y, zoom }, { duration });
  }, []);

  useEffect(() => {
    const key = filterActive ? `1:${Array.from(matchIds).sort().join(",")}` : "0:";
    if (key === previousFilterKeyRef.current) return;
    previousFilterKeyRef.current = key;
    if (!filterActive || matchIds.size === tasks.length) { const t = window.setTimeout(() => smartFit(motionMs(220)), 80); return () => window.clearTimeout(t); }
    if (matchIds.size === 0) return;
    const t = window.setTimeout(() => void flowRef.current?.fitView({ nodes: Array.from(matchIds).map((id) => ({ id })), padding: { top: 72, right: 64, bottom: 108, left: 64 }, maxZoom: 1.05, duration: motionMs(220) }), 160);
    return () => window.clearTimeout(t);
  }, [filterActive, matchIds, smartFit, tasks.length]);

  useEffect(() => { if (fitNonce === 0) return; const t = window.setTimeout(() => smartFit(motionMs(220)), 70); return () => window.clearTimeout(t); }, [fitNonce, smartFit]);
  const handleInit = useCallback((inst: ReactFlowInstance<TaskFlowNode, TaskFlowEdge>) => {
    flowRef.current = inst;
    if (!initialFitDoneRef.current) { initialFitDoneRef.current = true; window.requestAnimationFrame(() => smartFit(0)); }
  }, [smartFit]);

  const previousGraphSizeRef = useRef({ tasks: tasks.length, edges: edges.length });
  useEffect(() => {
    const p = previousGraphSizeRef.current; previousGraphSizeRef.current = { tasks: tasks.length, edges: edges.length };
    if (p.tasks !== tasks.length || p.edges !== edges.length) setFitNonce((value) => value + 1);
  }, [tasks.length, edges.length]);
  useEffect(() => { if (selectedEdgeId && !edges.some((e) => e.id === selectedEdgeId)) { setSelectedEdgeId(null); setConfirmDeleteEdgeId(null); } }, [edges, selectedEdgeId]);
  useEffect(() => { if (focusedTaskId && !taskById.has(focusedTaskId)) setFocusedTaskId(null); }, [focusedTaskId, taskById]);
  useEffect(() => {
    if (!filterActive) return;
    if (focusedTaskId && !matchIds.has(focusedTaskId)) setFocusedTaskId(null);
    if (selectedEdgeId) {
      const e = edges.find((it) => it.id === selectedEdgeId);
      if (!e || !matchIds.has(e.from_task_id) || !matchIds.has(e.to_task_id)) { setSelectedEdgeId(null); setConfirmDeleteEdgeId(null); }
    }
  }, [filterActive, matchIds, focusedTaskId, selectedEdgeId, edges]);

  const flowEdges = useMemo<TaskFlowEdge[]>(() => edges.flatMap((edge) => {
    const from = taskById.get(edge.from_task_id), to = taskById.get(edge.to_task_id);
    if (!from || !to || from.id === to.id) return [];
    const isUnlocked = from.status === "done" && unlocked.has(to.id);
    let tone: DependencyEdgeData["tone"] = isUnlocked ? "unlocked" : "default";
    let emphasized = isUnlocked;
    if (chain) {
      if (chain.upstreamEdgeIds.has(edge.id)) { tone = "upstream"; emphasized = true; }
      else if (chain.downstreamEdgeIds.has(edge.id)) { tone = "downstream"; emphasized = true; }
      else { tone = "dimmed"; emphasized = false; }
    }
    const selected = edge.id === selectedEdgeId;
    if (selected) emphasized = true;
    const color = selected ? "var(--brand)" : tone === "dimmed" ? "var(--ink-quaternary)" : tone === "upstream" ? "var(--success)" : emphasized ? "var(--brand)" : "var(--ink-tertiary)";
    return [{
      id: edge.id, source: edge.from_task_id, target: edge.to_task_id, type: "dependency" as const,
      data: { tone, emphasized, muted: Boolean(selectedEdgeId) && !selected }, selected,
      hidden: filterActive && (!matchIds.has(edge.from_task_id) || !matchIds.has(edge.to_task_id)),
      interactionWidth: 24, markerEnd: { type: MarkerType.ArrowClosed, width: 14, height: 14, color }, ariaLabel: `依赖：${from.title} 到 ${to.title}`,
    }];
  }), [edges, taskById, unlocked, chain, selectedEdgeId, filterActive, matchIds]);

  const selectedEdge = selectedEdgeId ? edges.find((e) => e.id === selectedEdgeId) ?? null : null;
  const selectedEdgeFrom = selectedEdge ? taskById.get(selectedEdge.from_task_id) ?? null : null;
  const selectedEdgeTo = selectedEdge ? taskById.get(selectedEdge.to_task_id) ?? null : null;
  const focusedTask = focusedTaskId ? taskById.get(focusedTaskId) ?? null : null;
  const FocusedStatusIcon = focusedTask ? STATUS_ICONS[focusedTask.status] ?? Circle : Circle;

  const handleDirectionChange = useCallback((next: GraphDirection) => {
    if (next === direction) return;
    setDirection(next); setSelectedEdgeId(null); setConfirmDeleteEdgeId(null); setFocusedTaskId(null); setFitNonce((v) => v + 1);
  }, [direction]);

  const handleAutoLayout = useCallback(() => {
    setPositions({}); setConfirmDeleteEdgeId(null); setFitNonce((v) => v + 1);
    if (canEdit && onResetPositions) void onResetPositions();
  }, [canEdit, onResetPositions]);

  const handleNodeDragStart = useCallback(() => { draggingRef.current = true; }, []);
  const handleNodeDragStop = useCallback((_: MouseEvent | TouchEvent, node: TaskFlowNode) => {
    draggingRef.current = false;
    const x = Math.round(node.position.x * 100) / 100, y = Math.round(node.position.y * 100) / 100;
    setPositions((prev) => ({ ...prev, [node.id]: { x, y } }));
    if (canEdit && onPersistPosition) void onPersistPosition(node.id, x, y);
  }, [canEdit, onPersistPosition]);

  const handleEdgeClick = useCallback((_: React.MouseEvent, e: Edge) => { setSelectedEdgeId(e.id); setConfirmDeleteEdgeId(null); setFocusedTaskId(null); }, []);
  const handleConnect = useCallback(async (conn: Connection) => {
    if (!conn.source || !conn.target) return;
    if (!canEdit) { toast.error("当前空间只有查看权限，不能修改任务依赖"); return; }
    if (connectingRef.current) return;
    const check = checkDependency(edges, conn.source, conn.target);
    if (!check.ok) { toast.error(check.message ?? "无法建立这条依赖"); return; }
    if (!onAddEdge) return;
    connectingRef.current = true; setPendingConnect(true);
    try { if (await onAddEdge(conn.source, conn.target)) { setFocusedTaskId(null); setSelectedEdgeId(null); } }
    finally { connectingRef.current = false; setPendingConnect(false); }
  }, [canEdit, edges, onAddEdge, toast]);

  const handleConfirmDelete = useCallback(async () => {
    if (!selectedEdgeId || !onDeleteEdge || deletingEdge) return;
    setDeletingEdge(true);
    try { if (await onDeleteEdge(selectedEdgeId)) { setSelectedEdgeId(null); setConfirmDeleteEdgeId(null); setFocusedTaskId(null); } }
    finally { setDeletingEdge(false); }
  }, [selectedEdgeId, onDeleteEdge, deletingEdge]);

  const clearFilters = useCallback(() => { setQuery(""); setStatusFilter("all"); }, []);
  const handleSearchEnter = useCallback(() => {
    const first = tasks.find((t) => matchIds.has(t.id));
    if (!first) return;
    setFocusedTaskId(first.id);
    window.requestAnimationFrame(() => void flowRef.current?.fitView({ nodes: [{ id: first.id }], padding: 96, maxZoom: 1.2, duration: motionMs(240) }));
  }, [matchIds, tasks]);

  useEffect(() => {
    if (!selectedEdgeId && !focusedTaskId) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") { if (confirmDeleteEdgeId) setConfirmDeleteEdgeId(null); else if (selectedEdgeId) setSelectedEdgeId(null); else setFocusedTaskId(null); return; }
      if (!selectedEdgeId || !canEdit || (e.key !== "Delete" && e.key !== "Backspace")) return;
      if ((e.target as HTMLElement | null)?.closest("input, textarea, select, [contenteditable='true'], [role='dialog']")) return;
      e.preventDefault(); setConfirmDeleteEdgeId(selectedEdgeId);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [selectedEdgeId, confirmDeleteEdgeId, focusedTaskId, canEdit]);

  const zoomBy = useCallback((f: "in" | "out") => { void (f === "in" ? flowRef.current?.zoomIn({ duration: motionMs(180) }) : flowRef.current?.zoomOut({ duration: motionMs(180) })); }, []);
  const handleFitAll = useCallback(() => void flowRef.current?.fitView({ padding: { top: 32, right: 40, bottom: 64, left: 40 }, maxZoom: 1.05, duration: motionMs(220) }), []);
  const handleMove = useCallback((_: unknown, vp: { zoom: number }) => { const n = Math.round(vp.zoom * 100); setZoomPercent((p) => (p === n ? p : n)); }, []);

  return (
    <div className="collab-flow w-full" data-testid="task-graph" role="region" aria-label="任务依赖连线图">
      <div className="collab-canvas-toolbar" role="toolbar" aria-label="画布工具">
        <div className="collab-toolbar-cluster">
          <div className="collab-segmented" role="group" aria-label="布局方向">
            <button type="button" className={cn("collab-tool-icon", direction === "LR" && "collab-tool-icon-active")} aria-pressed={direction === "LR"} aria-label="横向从左到右布局" title="横向布局（从左到右）" onClick={() => handleDirectionChange("LR")}>
              <ArrowRight className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
            </button>
            <button type="button" className={cn("collab-tool-icon", direction === "TB" && "collab-tool-icon-active")} aria-pressed={direction === "TB"} aria-label="纵向从上到下布局" title="纵向布局（从上到下）" onClick={() => handleDirectionChange("TB")}>
              <ArrowDown className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
            </button>
          </div>
          <span className="collab-toolbar-divider" aria-hidden="true" />
          <button type="button" className="collab-tool-icon" aria-label="自动排版" title="自动排版（清除手动位置）" onClick={handleAutoLayout}>
            <Workflow className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
          </button>
        </div>
        <span className="collab-toolbar-spacer" aria-hidden="true" />
        <label className="collab-canvas-search">
          <Search className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
          <input value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); handleSearchEnter(); } if (e.key === "Escape") setQuery(""); }} placeholder="搜索任务" aria-label="搜索任务" title="输入关键词筛选，按回车定位到第一个匹配任务" />
          {query && <button type="button" className="collab-search-clear" aria-label="清空搜索" title="清空搜索" onClick={() => setQuery("")}><X className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" /></button>}
        </label>
        <StatusFilterMenu value={statusFilter} total={tasks.length} counts={statusCounts} onChange={setStatusFilter} />
        {filterActive && (
          <button type="button" className="collab-filter-summary tabular-nums" role="status" aria-label="清空搜索与状态筛选" title="点击清空筛选" onClick={clearFilters}>
            {matchIds.size === 0 ? "无匹配" : `匹配 ${matchIds.size}/${tasks.length}`}<X className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
          </button>
        )}
        {pendingConnect && <span className="collab-toolbar-status" role="status"><Spinner className="h-3.5 w-3.5" />保存中…</span>}
      </div>

      <div className="collab-flow-stage" ref={stageRef}>
        <ReactFlow<TaskFlowNode, TaskFlowEdge>
          nodes={nodes} edges={flowEdges} nodeTypes={NODE_TYPES} edgeTypes={EDGE_TYPES}
          onInit={handleInit} onNodesChange={onNodesChange}
          onNodeClick={(_, n) => { setSelectedEdgeId(null); setConfirmDeleteEdgeId(null); setFocusedTaskId(n.id); }}
          onNodeDoubleClick={(_, n) => onSelectTask(n.id)}
          onNodeDragStart={handleNodeDragStart}
          onNodeDragStop={handleNodeDragStop}
          onEdgeClick={handleEdgeClick}
          onPaneClick={() => { setFocusedTaskId(null); setSelectedEdgeId(null); setConfirmDeleteEdgeId(null); }}
          onConnect={(c) => void handleConnect(c)} onMove={handleMove}
          fitViewOptions={{ padding: { top: 32, right: 40, bottom: 64, left: 40 }, maxZoom: 1.05 }}
          minZoom={0.15} maxZoom={1.75} nodesDraggable={true} nodesConnectable={canEdit} nodesFocusable={true}
          elementsSelectable={true} deleteKeyCode={null} zoomOnDoubleClick={false} onlyRenderVisibleElements
          proOptions={{ hideAttribution: true }} connectionLineType={ConnectionLineType.SmoothStep}
          connectionLineStyle={{ stroke: "var(--brand)", strokeWidth: 1.75 }}
        >
          <Background variant={BackgroundVariant.Dots} gap={20} size={1.15} color="var(--xy-background-pattern-color)" />
          {showMiniMap && <MiniMap pannable zoomable nodeColor={miniMapNodeColor} nodeBorderRadius={2} nodeStrokeWidth={0} bgColor="var(--surface)" maskColor="color-mix(in srgb, var(--ink-primary) 5%, transparent)" className="collab-minimap" style={{ width: 132, height: 86 }} />}
        </ReactFlow>

        {pendingConnect && <div className="collab-canvas-saving" role="status"><Spinner className="h-3.5 w-3.5" />正在保存依赖…</div>}

        <div className="collab-canvas-dock" role="toolbar" aria-label="视图控制">
          <button type="button" className="collab-dock-btn" aria-label="缩小画布" title="缩小" onClick={() => zoomBy("out")}><Minus className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" /></button>
          <button type="button" className="collab-dock-zoom tabular-nums" aria-label="重置缩放为 100%" title="点击重置为 100%" onClick={() => { if (zoomPercent !== 100) void flowRef.current?.zoomTo(1, { duration: motionMs(180) }); }}>{zoomPercent}%</button>
          <button type="button" className="collab-dock-btn" aria-label="放大画布" title="放大" onClick={() => zoomBy("in")}><Plus className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" /></button>
          <span className="collab-dock-divider" aria-hidden="true" />
          <button type="button" className="collab-dock-btn" aria-label="适应画布" title="适应画布（查看全图）" onClick={handleFitAll}><Fullscreen className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" /></button>
          <button type="button" className="collab-dock-btn collab-dock-map-btn" aria-label="显示或隐藏缩略图" aria-pressed={showMiniMap} title={showMiniMap ? "隐藏缩略图" : "显示缩略图"} onClick={() => setShowMiniMap((p) => !p)}><MapIcon className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" /></button>
          <CanvasHelp canEdit={canEdit} />
        </div>

        <div className="collab-canvas-hud-wrap">
          {selectedEdge && selectedEdgeFrom && selectedEdgeTo ? (
            <div className="collab-canvas-hud collab-hud-edge" role="status" aria-live="polite">
              {confirmDeleteEdgeId === selectedEdge.id ? (
                <>
                  <CircleAlert className="h-4 w-4 shrink-0 text-[var(--danger)]" strokeWidth={1.75} aria-hidden="true" />
                  <span className="collab-hud-text">删除这条依赖？</span>
                  <Button size="xs" variant="danger" loading={deletingEdge} onClick={() => void handleConfirmDelete()}>删除</Button>
                  <Button size="xs" variant="ghost" disabled={deletingEdge} onClick={() => setConfirmDeleteEdgeId(null)}>取消</Button>
                </>
              ) : (
                <>
                  <span className="collab-hud-kicker"><GitBranch className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />依赖</span>
                  <span className="collab-hud-title">{selectedEdgeFrom.title}</span>
                  <ArrowRight className="h-3.5 w-3.5 shrink-0 text-[var(--ink-tertiary)]" strokeWidth={1.75} aria-hidden="true" />
                  <span className="collab-hud-title">{selectedEdgeTo.title}</span>
                  {canEdit ? <button type="button" className="collab-hud-icon-btn collab-hud-danger" aria-label="删除依赖" title="删除依赖（Delete / Backspace）" onClick={() => setConfirmDeleteEdgeId(selectedEdge.id)}><Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" /></button> : <span className="collab-hud-text">只读</span>}
                  <button type="button" onClick={() => { setSelectedEdgeId(null); setConfirmDeleteEdgeId(null); }} aria-label="取消选中连线" title="取消选中" className="collab-hud-close"><X className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" /></button>
                </>
              )}
            </div>
          ) : focusedTask && chain ? (
            <div className="collab-canvas-hud" role="status" aria-live="polite">
              <span className="collab-node-status" data-status={focusedTask.status}>
                <FocusedStatusIcon className="collab-node-status-icon" strokeWidth={1.75} aria-hidden="true" />
                <span className="collab-hud-status-label">{taskStatusLabel(focusedTask.status)}</span>
              </span>
              <span className="collab-hud-title">{focusedTask.title}</span>
              <span className="collab-hud-sep" aria-hidden="true" />
              <span className="collab-hud-meta">上游 {chain.upstreamNodeIds.size} · 下游 {chain.downstreamNodeIds.size}</span>
              <Button size="xs" variant="primary" icon={<Eye className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />} onClick={() => onSelectTask(focusedTask.id)}>查看详情</Button>
              <button type="button" onClick={() => setFocusedTaskId(null)} aria-label="清除高亮" title="清除高亮" className="collab-hud-close"><X className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" /></button>
            </div>
          ) : null}
        </div>

        {filterActive && matchIds.size === 0 && (
          <div className="collab-canvas-empty" role="status">
            <SearchX className="collab-canvas-empty-icon" strokeWidth={1.75} aria-hidden="true" />
            <p className="collab-canvas-empty-title">没有匹配的任务</p>
            <p className="collab-canvas-empty-desc">换个关键词，或清空筛选查看全部 {tasks.length} 个任务</p>
            <Button size="xs" variant="outline" onClick={clearFilters}>清空筛选</Button>
          </div>
        )}
      </div>
    </div>
  );
}
