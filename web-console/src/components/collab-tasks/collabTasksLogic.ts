/**
 * 协作任务三视图的纯逻辑：分列排序、看板移动计划（乐观更新 + 回滚快照）、
 * 上游完成后的解锁判定、依赖成环预检、dagre 自动分层布局、列表筛选与提案差异描述。
 * 本文件不依赖 React / DOM，便于单测直接验证。
 */
import dagre from "@dagrejs/dagre";
import type {
  CollabTask,
  CollabUserOption,
  GoalStatus,
  PlanChangeProposal,
  ProposalOp,
  ProposalStatus,
  TaskChange,
  TaskEdge,
  TaskPriority,
  TaskStatus,
} from "../../lib/collab-tasks-api";

export type CollabTaskView = "kanban" | "graph" | "list";

export const TASK_STATUS_ORDER: readonly TaskStatus[] = ["todo", "in_progress", "waiting_approval", "done", "blocked"];

export const TASK_STATUS_LABELS: Record<TaskStatus, string> = {
  todo: "待办",
  in_progress: "进行中",
  waiting_approval: "待审批",
  done: "已完成",
  blocked: "受阻",
};

export const TASK_PRIORITY_LABELS: Record<TaskPriority, string> = {
  low: "低",
  medium: "中",
  high: "高",
  urgent: "紧急",
};

export const GOAL_STATUS_LABELS: Record<GoalStatus, string> = {
  draft: "草稿",
  active: "进行中",
  completed: "已完成",
  archived: "已归档",
};

export const PROPOSAL_STATUS_LABELS: Record<ProposalStatus, string> = {
  pending: "待确认",
  approved: "已同意",
  counter_proposed: "已提交修改意见",
  rejected: "已拒绝",
  expired: "已作废",
};

export const PROPOSAL_OP_LABELS: Record<ProposalOp, string> = {
  create_task: "新增任务",
  update_task: "调整任务",
  delete_task: "删除任务",
  add_edge: "新增依赖",
  remove_edge: "移除依赖",
};

const lookup = (map: Record<string, string>, key: string, fallback = key) => map[key] ?? fallback;

export const taskStatusLabel = (status: string): string => lookup(TASK_STATUS_LABELS, status);
export const taskPriorityLabel = (priority: string): string => lookup(TASK_PRIORITY_LABELS, priority);
export const goalStatusLabel = (status: string): string => lookup(GOAL_STATUS_LABELS, status);
export const proposalStatusLabel = (status: string): string => lookup(PROPOSAL_STATUS_LABELS, status);

/* 语义色只用于状态：已完成绿 / 待审批琥珀 / 受阻红 / 进行中品牌蓝 / 待办中性灰。 */
const TASK_STATUS_BADGE_TONE: Record<TaskStatus, string> = {
  todo: "gray",
  in_progress: "blue",
  waiting_approval: "amber",
  done: "green",
  blocked: "red",
};

const TASK_PRIORITY_BADGE_TONE: Record<TaskPriority, string> = {
  low: "gray",
  medium: "gray",
  high: "amber",
  urgent: "red",
};

const TASK_STATUS_DOT_CLASS: Record<TaskStatus, string> = {
  todo: "bg-[var(--ink-quaternary)]",
  in_progress: "bg-[var(--brand)]",
  waiting_approval: "bg-[var(--warning)]",
  done: "bg-[var(--success)]",
  blocked: "bg-[var(--danger)]",
};

export const taskStatusBadgeTone = (status: string): string => lookup(TASK_STATUS_BADGE_TONE, status, "gray");
export const taskPriorityBadgeTone = (priority: string): string => lookup(TASK_PRIORITY_BADGE_TONE, priority, "gray");
export const taskStatusDotClass = (status: string): string => lookup(TASK_STATUS_DOT_CLASS, status, TASK_STATUS_DOT_CLASS.todo);

/* ---------- 排序与分组 ---------- */

export function sortByKanbanOrder(tasks: CollabTask[]): CollabTask[] {
  return [...tasks].sort(
    (a, b) => a.kanban_order - b.kanban_order || a.created_at.localeCompare(b.created_at) || a.id.localeCompare(b.id),
  );
}

export function groupTasksByStatus(tasks: CollabTask[]): Record<TaskStatus, CollabTask[]> {
  const groups: Record<TaskStatus, CollabTask[]> = { todo: [], in_progress: [], waiting_approval: [], done: [], blocked: [] };
  for (const task of sortByKanbanOrder(tasks)) {
    const bucket = groups[task.status];
    if (bucket) bucket.push(task);
    else groups.todo.push(task);
  }
  return groups;
}

/* ---------- 看板移动：乐观更新计划 ---------- */

export interface TaskMoveChange {
  task_id: string;
  from_status: TaskStatus;
  from_order: number;
  to_status: TaskStatus;
  to_order: number;
}

export interface TaskMovePlan {
  tasks: CollabTask[];
  changes: TaskMoveChange[];
}

/**
 * 计算把任务移动到目标列（可选插入下标）后的新任务数组与需要 PATCH 的变更。
 * 纯函数：不修改入参；失败时调用方直接把旧任务数组快照放回即可完整回滚。
 */
export function planTaskMove(tasks: CollabTask[], taskId: string, toStatus: TaskStatus, toIndex?: number): TaskMovePlan {
  const moving = tasks.find((task) => task.id === taskId);
  if (!moving) return { tasks, changes: [] };
  const columns = groupTasksByStatus(tasks);
  const fromStatus = moving.status;
  const sourceList = columns[fromStatus].filter((task) => task.id !== taskId);
  const targetBase = fromStatus === toStatus ? sourceList : columns[toStatus].filter((task) => task.id !== taskId);
  const insertAt = toIndex === undefined ? targetBase.length : Math.max(0, Math.min(targetBase.length, toIndex));
  const targetList = [...targetBase.slice(0, insertAt), { ...moving, status: toStatus }, ...targetBase.slice(insertAt)];
  const nextColumns: Record<TaskStatus, CollabTask[]> = {
    ...columns,
    [fromStatus]: fromStatus === toStatus ? targetList : sourceList,
    [toStatus]: targetList,
  };
  const originalById = new Map(tasks.map((task) => [task.id, task]));
  const changes: TaskMoveChange[] = [];
  const nextTasks: CollabTask[] = [];
  for (const status of TASK_STATUS_ORDER) {
    nextColumns[status].forEach((task, index) => {
      const original = originalById.get(task.id);
      if (!original) return;
      const nextStatus: TaskStatus = task.id === taskId ? toStatus : original.status;
      if (original.status !== nextStatus || original.kanban_order !== index) {
        changes.push({
          task_id: original.id,
          from_status: original.status,
          from_order: original.kanban_order,
          to_status: nextStatus,
          to_order: index,
        });
        nextTasks.push({ ...original, status: nextStatus, kanban_order: index });
      } else {
        nextTasks.push(original);
      }
    });
  }
  return { tasks: nextTasks, changes };
}

/** 看板拖拽落点：给定目标列去掉被拖卡片后的卡片纵向矩形，返回应插入的下标（越过卡片中线才算排在它后面）。 */
export function computeKanbanDropIndex(rects: ReadonlyArray<{ top: number; height: number }>, clientY: number): number {
  for (let index = 0; index < rects.length; index += 1) {
    const rect = rects[index];
    if (clientY < rect.top + rect.height / 2) return index;
  }
  return rects.length;
}

/** 把服务端返回的最新任务版本合并回本地列表（以服务端 version 为准）。 */
export function applyServerTaskUpdates(tasks: CollabTask[], updates: CollabTask[]): CollabTask[] {
  if (updates.length === 0) return tasks;
  const byId = new Map(updates.map((task) => [task.id, task]));
  return tasks.map((task) => byId.get(task.id) ?? task);
}

/* ---------- 解锁与环路 ---------- */

/** 上游全部完成、且自身仍处于待办 / 受阻的任务即“已解锁”，供 DAG 与三视图高亮。 */
export function computeUnlockedTaskIds(tasks: CollabTask[], edges: TaskEdge[]): string[] {
  const taskById = new Map(tasks.map((task) => [task.id, task]));
  const upstream = new Map<string, string[]>();
  for (const edge of edges) {
    if (edge.from_task_id === edge.to_task_id) continue;
    if (!taskById.has(edge.from_task_id) || !taskById.has(edge.to_task_id)) continue;
    const list = upstream.get(edge.to_task_id) ?? [];
    list.push(edge.from_task_id);
    upstream.set(edge.to_task_id, list);
  }
  const unlocked: string[] = [];
  for (const task of tasks) {
    if (task.status !== "todo" && task.status !== "blocked") continue;
    const parents = upstream.get(task.id);
    if (!parents || parents.length === 0) continue;
    if (parents.every((id) => taskById.get(id)?.status === "done")) unlocked.push(task.id);
  }
  return unlocked;
}

/** 预检：新增 from → to 依赖后是否成环（等价于从 to 出发能否到达 from）。 */
export function wouldCreateCycle(edges: TaskEdge[], fromTaskId: string, toTaskId: string): boolean {
  if (fromTaskId === toTaskId) return true;
  const adjacency = new Map<string, string[]>();
  for (const edge of edges) {
    const list = adjacency.get(edge.from_task_id) ?? [];
    list.push(edge.to_task_id);
    adjacency.set(edge.from_task_id, list);
  }
  const stack = [toTaskId];
  const seen = new Set<string>();
  while (stack.length > 0) {
    const current = stack.pop() as string;
    if (current === fromTaskId) return true;
    if (seen.has(current)) continue;
    seen.add(current);
    for (const next of adjacency.get(current) ?? []) stack.push(next);
  }
  return false;
}

/* ---------- Dagre 自动分层布局 ---------- */

export const TASK_NODE_WIDTH = 256;
/** 节点固定高度：顶部色条 + 状态/徽章行 + 两行标题 + 头像/日期底栏，留足呼吸感防止裁切。 */
export const TASK_NODE_HEIGHT = 114;

export interface DependencyChain {
  focusedId: string;
  upstreamNodeIds: Set<string>;
  downstreamNodeIds: Set<string>;
  upstreamEdgeIds: Set<string>;
  downstreamEdgeIds: Set<string>;
}

/** 双向 BFS 追踪选中节点的全部上游来源与下游影响路径，供无限画布高亮流光。 */
export function traceDependencyChain(focusedId: string, edges: TaskEdge[]): DependencyChain {
  const upstreamNodeIds = new Set<string>();
  const downstreamNodeIds = new Set<string>();
  const upstreamEdgeIds = new Set<string>();
  const downstreamEdgeIds = new Set<string>();
  const incoming = new Map<string, TaskEdge[]>();
  const outgoing = new Map<string, TaskEdge[]>();
  for (const edge of edges) {
    if (edge.from_task_id === edge.to_task_id) continue;
    const inList = incoming.get(edge.to_task_id) ?? [];
    inList.push(edge);
    incoming.set(edge.to_task_id, inList);
    const outList = outgoing.get(edge.from_task_id) ?? [];
    outList.push(edge);
    outgoing.set(edge.from_task_id, outList);
  }
  const upQueue = [focusedId];
  while (upQueue.length > 0) {
    const current = upQueue.shift() as string;
    for (const edge of incoming.get(current) ?? []) {
      upstreamEdgeIds.add(edge.id);
      if (!upstreamNodeIds.has(edge.from_task_id) && edge.from_task_id !== focusedId) {
        upstreamNodeIds.add(edge.from_task_id);
        upQueue.push(edge.from_task_id);
      }
    }
  }
  const downQueue = [focusedId];
  while (downQueue.length > 0) {
    const current = downQueue.shift() as string;
    for (const edge of outgoing.get(current) ?? []) {
      downstreamEdgeIds.add(edge.id);
      if (!downstreamNodeIds.has(edge.to_task_id) && edge.to_task_id !== focusedId) {
        downstreamNodeIds.add(edge.to_task_id);
        downQueue.push(edge.to_task_id);
      }
    }
  }
  return { focusedId, upstreamNodeIds, downstreamNodeIds, upstreamEdgeIds, downstreamEdgeIds };
}

export interface TaskGraphNodeLayout {
  id: string;
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface TaskGraphLayout {
  nodes: TaskGraphNodeLayout[];
  edgeIds: string[];
  width: number;
  height: number;
}

const GRAPH_NODE_SEP = 34;
const GRAPH_RANK_SEP = 84;
const GRAPH_MARGIN = 16;
const SYNTHETIC_ROOT_ID = "__graph_root__";

export function layoutTaskGraph(tasks: CollabTask[], edges: TaskEdge[], direction: "LR" | "TB" = "LR"): TaskGraphLayout {
  if (tasks.length === 0) return { nodes: [], edgeIds: [], width: 0, height: 0 };
  const graph = new dagre.graphlib.Graph();
  graph.setGraph({
    rankdir: direction,
    nodesep: GRAPH_NODE_SEP,
    ranksep: GRAPH_RANK_SEP,
    marginx: GRAPH_MARGIN,
    marginy: GRAPH_MARGIN,
  });
  graph.setDefaultEdgeLabel(() => ({}));
  const taskIds = new Set(tasks.map((task) => task.id));
  for (const task of tasks) graph.setNode(task.id, { width: TASK_NODE_WIDTH, height: TASK_NODE_HEIGHT });
  const seen = new Set<string>();
  const edgeIds: string[] = [];
  const hasIncoming = new Set<string>();
  for (const edge of edges) {
    if (edge.from_task_id === edge.to_task_id) continue;
    if (!taskIds.has(edge.from_task_id) || !taskIds.has(edge.to_task_id)) continue;
    const key = `${edge.from_task_id}->${edge.to_task_id}`;
    if (seen.has(key)) continue;
    seen.add(key);
    edgeIds.push(edge.id);
    graph.setEdge(edge.from_task_id, edge.to_task_id);
    hasIncoming.add(edge.to_task_id);
  }
  // dagre 默认按总边长最小化，会把无前置的根任务排到中间列（看起来像依赖了同列任务）。
  // 挂一个隐形根节点把全部无前置任务拉齐到最左/最上列，布局后移除隐形节点并等量回收它占的 1px 宽 + ranksep。
  const roots = tasks.filter((task) => !hasIncoming.has(task.id));
  if (roots.length > 0) {
    graph.setNode(SYNTHETIC_ROOT_ID, { width: 1, height: 1 });
    for (const root of roots) graph.setEdge(SYNTHETIC_ROOT_ID, root.id, { weight: 1000, minlen: 1 });
  }
  dagre.layout(graph);
  const offset = roots.length > 0 ? GRAPH_RANK_SEP + 1 : 0;
  const offsetX = direction === "LR" ? offset : 0;
  const offsetY = direction === "TB" ? offset : 0;
  const nodes = tasks.map((task) => {
    const point = graph.node(task.id) as { x?: number; y?: number } | undefined;
    return {
      id: task.id,
      x: Math.round(((point?.x ?? TASK_NODE_WIDTH / 2 + GRAPH_MARGIN) - TASK_NODE_WIDTH / 2 - offsetX) * 100) / 100,
      y: Math.round(((point?.y ?? TASK_NODE_HEIGHT / 2 + GRAPH_MARGIN) - TASK_NODE_HEIGHT / 2 - offsetY) * 100) / 100,
      width: TASK_NODE_WIDTH,
      height: TASK_NODE_HEIGHT,
    };
  });
  const label = graph.graph() as { width?: number; height?: number } | undefined;
  return {
    nodes,
    edgeIds,
    width: Math.max(0, Math.ceil((label?.width ?? 0) - offsetX)),
    height: Math.max(0, Math.ceil((label?.height ?? 0) - offsetY)),
  };
}

/* ---------- 列表筛选与排序 ---------- */

export type DueFilter = "all" | "overdue" | "next7" | "unscheduled";

export interface TaskListFilters {
  assignee: string;
  status: string;
  due: DueFilter;
}

export const DEFAULT_TASK_FILTERS: TaskListFilters = { assignee: "all", status: "all", due: "all" };

const DAY_MS = 24 * 60 * 60 * 1000;

export function isTaskOverdue(task: CollabTask, now: number): boolean {
  if (!task.due_at || task.status === "done") return false;
  const due = Date.parse(task.due_at);
  return Number.isFinite(due) && due < now;
}

export function filterTasks(tasks: CollabTask[], filters: TaskListFilters, now: number): CollabTask[] {
  return tasks.filter((task) => {
    if (filters.assignee === "unassigned") {
      if (task.assignee_user_id !== null) return false;
    } else if (filters.assignee !== "all" && task.assignee_user_id !== filters.assignee) {
      return false;
    }
    if (filters.status !== "all" && task.status !== filters.status) return false;
    if (filters.due !== "all") {
      if (filters.due === "unscheduled") {
        if (task.due_at) return false;
      } else {
        if (!task.due_at) return false;
        const due = Date.parse(task.due_at);
        if (!Number.isFinite(due)) return false;
        if (filters.due === "overdue" && !(task.status !== "done" && due < now)) return false;
        if (filters.due === "next7" && !(due >= now && due <= now + 7 * DAY_MS)) return false;
      }
    }
    return true;
  });
}

export function sortTasksForList(tasks: CollabTask[]): CollabTask[] {
  return [...tasks].sort((a, b) => {
    const aDue = a.due_at ? Date.parse(a.due_at) : Number.POSITIVE_INFINITY;
    const bDue = b.due_at ? Date.parse(b.due_at) : Number.POSITIVE_INFINITY;
    if (aDue !== bDue) return aDue - bDue;
    return a.kanban_order - b.kanban_order || a.id.localeCompare(b.id);
  });
}

export function isFilterActive(filters: TaskListFilters): boolean {
  return filters.assignee !== "all" || filters.status !== "all" || filters.due !== "all";
}

/* ---------- 日期与倒计时 ---------- */

const pad2 = (value: number) => String(value).padStart(2, "0");

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "未设置";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "未设置";
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} ${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
}

export function formatMonthDay(iso: string | null | undefined): string {
  if (!iso) return "未设置";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "未设置";
  return `${date.getMonth() + 1}月${date.getDate()}日`;
}

export function isProposalExpired(proposal: PlanChangeProposal, now: number): boolean {
  if (proposal.status === "expired") return true;
  if (proposal.status !== "pending") return false;
  const expiresAt = Date.parse(proposal.expires_at);
  return Number.isFinite(expiresAt) && now >= expiresAt;
}

export function proposalCountdown(expiresAt: string, now: number): { remainingMs: number; label: string; expired: boolean } {
  const target = Date.parse(expiresAt);
  const remainingMs = Number.isFinite(target) ? Math.max(0, target - now) : 0;
  if (remainingMs <= 0) return { remainingMs: 0, label: "已到期", expired: true };
  const totalSeconds = Math.ceil(remainingMs / 1000);
  const days = Math.floor(totalSeconds / 86400);
  const hours = Math.floor((totalSeconds % 86400) / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  let label: string;
  if (days > 0) label = `${days} 天 ${hours} 小时`;
  else if (hours > 0) label = `${hours} 小时 ${minutes} 分`;
  else label = `${pad2(minutes)}:${pad2(seconds)}`;
  return { remainingMs, label, expired: false };
}

/* ---------- 计划变更对比描述 ---------- */

export interface ProposalDiffRow {
  label: string;
  before: string;
  after: string;
}

export interface ProposalChangeView {
  key: string;
  op: ProposalOp;
  opLabel: string;
  title: string;
  rows: ProposalDiffRow[];
}

const CHANGE_FIELD_ORDER = ["title", "description", "status", "priority", "assignee_user_id", "due_at", "kanban_order"] as const;

const CHANGE_FIELD_LABELS: Record<string, string> = {
  title: "标题",
  description: "说明",
  status: "状态",
  priority: "优先级",
  assignee_user_id: "负责人",
  due_at: "截止时间",
  kanban_order: "排序",
};

function formatFieldValue(key: string, value: unknown, users: CollabUserOption[]): string {
  if (value === null || value === undefined || value === "") {
    return key === "assignee_user_id" ? "未指派" : "未设置";
  }
  if (key === "status") return taskStatusLabel(String(value));
  if (key === "priority") return taskPriorityLabel(String(value));
  if (key === "assignee_user_id") {
    const user = users.find((item) => item.id === value);
    return user ? user.display_name : `成员 ${String(value).slice(0, 8)}`;
  }
  if (key === "due_at") return formatDateTime(String(value));
  if (key === "description") {
    const text = String(value);
    return text.length > 48 ? `${text.slice(0, 48)}…` : text;
  }
  return String(value);
}

/** 长文本（说明）在差异行里截断展示；完整展示用于截断后看起来相同的兜底。 */
function formatFieldValueFull(key: string, value: unknown, users: CollabUserOption[]): string {
  if (key !== "description") return formatFieldValue(key, value, users);
  if (value === null || value === undefined || value === "") return "未设置";
  return String(value);
}

function rawTaskField(task: CollabTask | undefined, key: string): unknown {
  if (!task) return undefined;
  return (task as unknown as Record<string, unknown>)[key];
}

function rawStringField(source: Record<string, unknown> | null | undefined, key: string): string {
  const value = source?.[key];
  return typeof value === "string" || typeof value === "number" ? String(value) : "";
}

export interface ProposalChangeContext {
  /** 同一条提案里 create_task 的临时 id（task_id / after.temp_id / after.id）→ 新任务标题。 */
  tempTitles?: ReadonlyMap<string, string>;
  /** 当前图的依赖边，用于 remove_edge 只给 edge_id（契约允许 before/after.edge_id）时反查两端任务。 */
  edgeById?: ReadonlyMap<string, TaskEdge>;
}

function changeEdgeEndpoints(change: TaskChange, context?: ProposalChangeContext) {
  const before = change.before ?? {};
  const after = change.after ?? {};
  const edgeId = rawStringField(before, "edge_id") || rawStringField(after, "edge_id");
  let fromId = rawStringField(after, "from_task_id") || rawStringField(before, "from_task_id");
  let toId = rawStringField(after, "to_task_id") || rawStringField(before, "to_task_id");
  if ((!fromId || !toId) && edgeId) {
    const edge = context?.edgeById?.get(edgeId);
    if (edge) {
      fromId = fromId || edge.from_task_id;
      toId = toId || edge.to_task_id;
    }
  }
  const fromHint = rawStringField(after, "from_title") || rawStringField(before, "from_title");
  const toHint = rawStringField(after, "to_title") || rawStringField(before, "to_title");
  return { edgeId, fromId, toId, fromHint, toHint };
}

export function describeProposalChange(
  change: TaskChange,
  index: number,
  taskById: Map<string, CollabTask>,
  users: CollabUserOption[],
  context?: ProposalChangeContext,
): ProposalChangeView {
  const before = change.before ?? null;
  const after = change.after ?? null;
  const task = change.task_id ? taskById.get(change.task_id) : undefined;
  const tempTitle = change.task_id ? context?.tempTitles?.get(change.task_id) : undefined;
  const resolveTaskTitle = (id: string): string | undefined => taskById.get(id)?.title ?? context?.tempTitles?.get(id);
  const key = `${index}:${change.op}:${change.task_id ?? ""}`;
  const opLabel = PROPOSAL_OP_LABELS[change.op] ?? change.op;

  if (change.op === "create_task") {
    const source = after ?? {};
    const title = String(source.title ?? "新任务");
    const rows: ProposalDiffRow[] = CHANGE_FIELD_ORDER.filter((field) => field !== "title" && field !== "kanban_order")
      .filter((field) => source[field] !== undefined)
      .map((field) => ({ label: CHANGE_FIELD_LABELS[field], before: "—", after: formatFieldValue(field, source[field], users) }));
    return { key, op: change.op, opLabel, title, rows };
  }

  if (change.op === "delete_task") {
    const title = before?.title ? String(before.title) : tempTitle ?? task?.title ?? "任务";
    const statusText = task
      ? taskStatusLabel(task.status)
      : before?.status
        ? taskStatusLabel(String(before.status))
        : "未设置";
    return {
      key,
      op: change.op,
      opLabel,
      title,
      rows: [{ label: "处理", before: statusText, after: "删除任务，关联依赖一并解除" }],
    };
  }

  if (change.op === "add_edge" || change.op === "remove_edge") {
    const ends = changeEdgeEndpoints(change, context);
    const fromName = resolveTaskTitle(ends.fromId) ?? (ends.fromHint || ends.fromId);
    const toName = resolveTaskTitle(ends.toId) ?? (ends.toHint || ends.toId);
    let arrow: string;
    if (ends.fromId && ends.toId) arrow = `${fromName || ends.fromId} → ${toName || ends.toId}`;
    else if (ends.edgeId) arrow = `依赖边 ${ends.edgeId.length > 14 ? `${ends.edgeId.slice(0, 8)}…` : ends.edgeId}`;
    else arrow = "未指定依赖";
    return {
      key,
      op: change.op,
      opLabel,
      title: arrow,
      rows: [
        {
          label: "依赖",
          before: change.op === "add_edge" ? "无" : arrow,
          after: change.op === "add_edge" ? arrow : "解除",
        },
      ],
    };
  }

  // update_task：只列出真正变化的字段，before 缺省时用当前任务值补齐
  const titleSource = after?.title ?? before?.title ?? tempTitle ?? task?.title;
  const title = String(titleSource ?? "任务");
  const rows: ProposalDiffRow[] = [];
  for (const field of CHANGE_FIELD_ORDER) {
    const beforeHas = Boolean(before && Object.prototype.hasOwnProperty.call(before, field));
    const afterHas = Boolean(after && Object.prototype.hasOwnProperty.call(after, field));
    if (!beforeHas && !afterHas) continue;
    const rawBefore = beforeHas ? before?.[field] : rawTaskField(task, field);
    const rawAfter = afterHas ? after?.[field] : rawBefore;
    // 先按原始值判断是否真的变了：避免两个不同长说明因截断成同一串而被当成“没变化”吞掉
    if (rawBefore === rawAfter) continue;
    let beforeValue = formatFieldValue(field, rawBefore, users);
    let afterValue = formatFieldValue(field, rawAfter, users);
    if (beforeValue === afterValue) {
      beforeValue = formatFieldValueFull(field, rawBefore, users);
      afterValue = formatFieldValueFull(field, rawAfter, users);
    }
    if (beforeValue === afterValue) continue;
    rows.push({ label: CHANGE_FIELD_LABELS[field], before: beforeValue, after: afterValue });
  }
  return { key, op: change.op, opLabel, title, rows };
}
