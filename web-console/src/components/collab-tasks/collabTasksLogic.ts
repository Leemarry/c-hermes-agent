/**
 * 协作任务三视图的纯逻辑：分列排序、看板移动计划（乐观更新 + 回滚快照）、
 * 上游完成后的解锁判定、依赖成环预检、dagre 自动分层布局、列表筛选与提案差异描述。
 * 本文件不依赖 React / DOM，便于单测直接验证。
 */
import dagre from "@dagrejs/dagre";
import type {
  AcceptanceCriterion,
  CollabTask,
  CollabUserOption,
  GoalStatus,
  GoalType,
  PlanChangeProposal,
  ProposalOp,
  ProposalStatus,
  TaskChange,
  TaskEdge,
  TaskExecutorKind,
  TaskOutputFormat,
  TaskPriority,
  TaskStatus,
} from "../../lib/collab-tasks-api";

export type CollabTaskView = "kanban" | "graph" | "list" | "team";
export type QuickTaskFilter = "all" | "mine" | "awaiting_review" | "due_soon";

export const EXECUTOR_KIND_LABELS: Record<TaskExecutorKind, string> = {
  cloud_ai: "AI 来做（云电脑）",
  ai_assist: "AI 先打底，我来收尾",
  human: "我来做",
};

export const EXECUTOR_KIND_SHORT: Record<TaskExecutorKind, string> = {
  cloud_ai: "AI 来做",
  ai_assist: "AI 打底",
  human: "人工",
};

export const OUTPUT_FORMAT_LABELS: Record<TaskOutputFormat, string> = {
  html: "交互网页 HTML",
  docx: "Word 文档 (.docx)",
  xlsx: "Excel 表格 (.xlsx)",
  pdf: "PDF 文档 (.pdf)",
  pptx: "PPT 演示稿 (.pptx)",
  xmind: "XMind 思维导图 (.xmind)",
  md: "Markdown 文档",
  txt: "纯文本 TXT",
  svg: "矢量简图 SVG",
  png: "轻量图片 PNG",
};

export const executorKindLabel = (kind?: string | null, short = false): string => {
  const map = short ? EXECUTOR_KIND_SHORT : EXECUTOR_KIND_LABELS;
  return kind && map[kind as TaskExecutorKind] ? map[kind as TaskExecutorKind] : map.human;
};

export const outputFormatLabel = (fmt?: string | null): string =>
  fmt && OUTPUT_FORMAT_LABELS[fmt as TaskOutputFormat]
    ? OUTPUT_FORMAT_LABELS[fmt as TaskOutputFormat]
    : OUTPUT_FORMAT_LABELS.html;

export function isTaskDueSoon(task: CollabTask, now: number, windowHours = 24): boolean {
  if (!task.due_at || task.status === "done") return false;
  const due = Date.parse(task.due_at);
  return Number.isFinite(due) && due >= now && due <= now + windowHours * 3600 * 1000;
}

export function filterTasksByQuickScope(
  tasks: CollabTask[],
  scope: QuickTaskFilter,
  currentUserId: string | null,
  now: number,
): CollabTask[] {
  if (scope === "all") return tasks;
  if (scope === "mine") {
    if (!currentUserId) return tasks;
    return tasks.filter((t) => taskAssigneeIds(t).includes(currentUserId));
  }
  if (scope === "awaiting_review") {
    return tasks.filter((t) => t.status === "waiting_approval");
  }
  return tasks.filter((t) => isTaskOverdue(t, now) || isTaskDueSoon(t, now, 24));
}

export const GOAL_TYPE_LABELS: Record<GoalType, string> = {
  completion: "完成型",
  milestone: "里程碑",
  ongoing: "持续推进",
};

export const goalTypeLabel = (type?: string | null): string =>
  type && GOAL_TYPE_LABELS[type as GoalType] ? GOAL_TYPE_LABELS[type as GoalType] : GOAL_TYPE_LABELS.completion;

export function acceptanceProgress(criteria?: ReadonlyArray<AcceptanceCriterion> | null): { done: number; total: number; pct: number } {
  const list = Array.isArray(criteria) ? criteria : [];
  const total = list.length;
  const done = list.filter((item) => Boolean(item?.done)).length;
  return { done, total, pct: total > 0 ? Math.round((done / total) * 100) : 0 };
}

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

/* ---------- 多负责人展示 ---------- */

/**
 * 任务的完整负责人列表：优先读多负责人字段 assignee_user_ids，旧数据只有 assignee_user_id 时退回单人；
 * 首位负责人始终排最前（与 Kernel 的兼容字段 assignee_user_id 保持一致）。
 */
export function taskAssigneeIds(task: Pick<CollabTask, "assignee_user_id" | "assignee_user_ids"> | null | undefined): string[] {
  if (!task) return [];
  const raw = Array.isArray(task.assignee_user_ids) ? task.assignee_user_ids : [];
  const seen = new Set<string>();
  const ordered: string[] = [];
  const push = (id: string | null | undefined) => {
    if (typeof id !== "string" || !id.trim() || seen.has(id)) return;
    seen.add(id);
    ordered.push(id);
  };
  push(task.assignee_user_id);
  for (const id of raw) push(id);
  return ordered;
}

/** 把负责人 UUID 列表拼成可读姓名；超过 maxNames 位时显示「等 N 人」；空列表显示「未指派」。 */
export function formatAssigneeNames(
  ids: ReadonlyArray<string>,
  userById: ReadonlyMap<string, CollabUserOption>,
  maxNames = 2,
): string {
  if (ids.length === 0) return "未指派";
  const names = ids.map((id) => userById.get(id)?.display_name ?? `成员 ${id.slice(0, 8)}`);
  const limit = Math.max(1, maxNames);
  if (names.length <= limit) return names.join("、");
  return `${names.slice(0, limit).join("、")} 等${ids.length}人`;
}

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

export interface DependencyCheck {
  ok: boolean;
  reason?: "self" | "duplicate" | "cycle";
  message?: string;
}

/** 画布拖线建依赖前的前端预检：自环 / 重复 / 成环给出中文原因，最终仍以后端校验为准。 */
export function checkDependency(edges: TaskEdge[], fromTaskId: string, toTaskId: string): DependencyCheck {
  if (fromTaskId === toTaskId) {
    return { ok: false, reason: "self", message: "不能把任务连到自己" };
  }
  if (edges.some((edge) => edge.from_task_id === fromTaskId && edge.to_task_id === toTaskId)) {
    return { ok: false, reason: "duplicate", message: "这两个任务之间已经有依赖了" };
  }
  if (wouldCreateCycle(edges, fromTaskId, toTaskId)) {
    return { ok: false, reason: "cycle", message: "这条依赖会形成环路，已拦截" };
  }
  return { ok: true };
}

/* ---------- Dagre 自动分层布局 ---------- */

export const TASK_NODE_WIDTH = 280;
/** 节点固定高度：状态/优先级行 + 两行标题 + 头像/日期底栏，留足舒展的呼吸空间。 */
export const TASK_NODE_HEIGHT = 124;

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

/* ---------- 画布节点坐标记忆 ---------- */

export interface NodePosition {
  x: number;
  y: number;
}

export type NodePositionMap = Record<string, NodePosition>;

/** 清洗 localStorage 里读出的节点坐标：只接受有限数值，丢弃非法条目。 */
export function sanitizeNodePositions(value: unknown): NodePositionMap {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  const result: NodePositionMap = {};
  for (const [id, position] of Object.entries(value as Record<string, unknown>)) {
    if (!id || !position || typeof position !== "object" || Array.isArray(position)) continue;
    const x = (position as { x?: unknown }).x;
    const y = (position as { y?: unknown }).y;
    if (typeof x !== "number" || typeof y !== "number" || !Number.isFinite(x) || !Number.isFinite(y)) continue;
    result[id] = { x: Math.round(x * 100) / 100, y: Math.round(y * 100) / 100 };
  }
  return result;
}

/** 把手动拖拽过的坐标合入自动布局结果：只覆盖已知节点，其余节点继续用 dagre 结果。 */
export function mergeNodePositions(
  nodes: TaskGraphNodeLayout[],
  saved: NodePositionMap | null | undefined,
): TaskGraphNodeLayout[] {
  if (!saved) return nodes;
  return nodes.map((node) => {
    const position = saved[node.id];
    return position ? { ...node, x: position.x, y: position.y } : node;
  });
}

/* ---------- 画布搜索与状态筛选 ---------- */

export type GraphStatusFilter = "all" | TaskStatus;

/** 返回同时满足状态筛选与关键词（标题 / 说明）的任务 id 集合；空查询 + all 返回全部任务。 */
export function filterGraphTaskIds(tasks: CollabTask[], query: string, status: GraphStatusFilter): Set<string> {
  const needle = query.trim().toLowerCase();
  return new Set(
    tasks
      .filter((task) => status === "all" || task.status === status)
      .filter((task) => !needle || `${task.title} ${task.description}`.toLowerCase().includes(needle))
      .map((task) => task.id),
  );
}

const GRAPH_NODE_SEP = 36;
const GRAPH_RANK_SEP = 96;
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
    const assigneeIds = taskAssigneeIds(task);
    if (filters.assignee === "unassigned") {
      if (assigneeIds.length > 0) return false;
    } else if (filters.assignee !== "all" && !assigneeIds.includes(filters.assignee)) {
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

/** 把 ISO 时间转成 <input type="datetime-local"> 需要的本地时间字符串（YYYY-MM-DDTHH:mm）；空值返回 ""。 */
export function toDateTimeLocalValue(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}T${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
}

/** 把 datetime-local 表单值转成 ISO 字符串；空值或非法值返回 null（Kernel 侧 None 表示不设置截止时间）。 */
export function fromDateTimeLocalValue(value: string): string | null {
  const trimmed = value.trim();
  if (!trimmed) return null;
  const date = new Date(trimmed);
  return Number.isNaN(date.getTime()) ? null : date.toISOString();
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

const CHANGE_FIELD_ORDER = [
  "title",
  "description",
  "status",
  "priority",
  "assignee_user_id",
  "assignee_user_ids",
  "due_at",
  "kanban_order",
] as const;

const CHANGE_FIELD_LABELS: Record<string, string> = {
  title: "标题",
  description: "说明",
  status: "状态",
  priority: "优先级",
  assignee_user_id: "负责人",
  assignee_user_ids: "负责人",
  due_at: "截止时间",
  kanban_order: "排序",
};

function isUnsetValue(value: unknown): boolean {
  return value === null || value === undefined || value === "" || (Array.isArray(value) && value.length === 0);
}

function formatFieldValue(key: string, value: unknown, users: CollabUserOption[]): string {
  if (isUnsetValue(value)) {
    return key === "assignee_user_id" || key === "assignee_user_ids" ? "未指派" : "未设置";
  }
  if (key === "status") return taskStatusLabel(String(value));
  if (key === "priority") return taskPriorityLabel(String(value));
  if (key === "assignee_user_id") {
    const user = users.find((item) => item.id === value);
    return user ? user.display_name : `成员 ${String(value).slice(0, 8)}`;
  }
  if (key === "assignee_user_ids") {
    if (!Array.isArray(value)) return formatFieldValue("assignee_user_id", value, users);
    const names = value.filter((item): item is string => typeof item === "string").map((id) => {
      const user = users.find((item) => item.id === id);
      return user ? user.display_name : `成员 ${id.slice(0, 8)}`;
    });
    return names.length > 0 ? names.join("、") : "未指派";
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

function comparableValue(key: string, value: unknown): unknown {
  if (key !== "assignee_user_ids" || !Array.isArray(value)) return value;
  return JSON.stringify(value);
}

function rawTaskField(task: CollabTask | undefined, key: string): unknown {
  if (!task) return undefined;
  if (key === "assignee_user_ids") return taskAssigneeIds(task);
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
    // 同一条变更里同时带旧字段 assignee_user_id 与新字段 assignee_user_ids 时只展示多负责人行，避免重复「负责人」。
    const hasMultiAssignee = source.assignee_user_ids !== undefined;
    const rows: ProposalDiffRow[] = CHANGE_FIELD_ORDER.filter((field) => field !== "title" && field !== "kanban_order")
      .filter((field) => !(field === "assignee_user_id" && hasMultiAssignee))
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
  const multiAssigneeInChange = Boolean(
    (before && Object.prototype.hasOwnProperty.call(before, "assignee_user_ids")) ||
      (after && Object.prototype.hasOwnProperty.call(after, "assignee_user_ids")),
  );
  for (const field of CHANGE_FIELD_ORDER) {
    if (field === "assignee_user_id" && multiAssigneeInChange) continue;
    if (field === "assignee_user_ids" && !multiAssigneeInChange) continue;
    const beforeHas = Boolean(before && Object.prototype.hasOwnProperty.call(before, field));
    const afterHas = Boolean(after && Object.prototype.hasOwnProperty.call(after, field));
    if (!beforeHas && !afterHas) continue;
    const rawBefore = beforeHas ? before?.[field] : rawTaskField(task, field);
    const rawAfter = afterHas ? after?.[field] : rawBefore;
    // 先按原始值判断是否真的变了：避免两个不同长说明因截断成同一串而被当成“没变化”吞掉
    if (comparableValue(field, rawBefore) === comparableValue(field, rawAfter)) continue;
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
