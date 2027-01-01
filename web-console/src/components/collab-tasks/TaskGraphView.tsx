"use client";
import React, { useCallback, useMemo, useState } from "react";
import {
  Background,
  BackgroundVariant,
  BaseEdge,
  Controls,
  Handle,
  MarkerType,
  MiniMap,
  Position,
  ReactFlow,
  getBezierPath,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import "./collab-tasks.css";
import { Calendar, Eye, LockOpen, X } from "lucide-react";
import { Button, cn } from "@/components/ui";
import type { CollabTask, CollabUserOption, TaskEdge } from "@/lib/collab-tasks-api";
import {
  TASK_NODE_HEIGHT,
  TASK_NODE_WIDTH,
  layoutTaskGraph,
  taskPriorityLabel,
  taskStatusDotClass,
  taskStatusLabel,
  traceDependencyChain,
} from "./collabTasksLogic";

type ChainRole = "none" | "focused" | "upstream" | "downstream" | "dimmed";

type TaskNodeData = {
  task: CollabTask;
  assigneeName: string;
  unlocked: boolean;
  chainRole: ChainRole;
};

type TaskFlowNode = Node<TaskNodeData, "task">;

type FlowingEdgeData = {
  tone: "default" | "unlocked" | "upstream" | "downstream" | "dimmed";
  activeFlow: boolean;
};

type TaskFlowEdge = Edge<FlowingEdgeData, "flowing">;

function shortDueDate(dueAt: string | null): string | null {
  if (!dueAt) return null;
  const date = new Date(dueAt);
  if (Number.isNaN(date.getTime())) return null;
  return `${date.getMonth() + 1}月${date.getDate()}日`;
}

function initialOf(name: string): string {
  const trimmed = name.trim();
  if (!trimmed || trimmed === "未指派") return "?";
  return trimmed.slice(0, 1).toUpperCase();
}

function FlowingTaskEdge({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  markerEnd,
  data,
}: EdgeProps<TaskFlowEdge>) {
  const [edgePath] = getBezierPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
    curvature: 0.34,
  });
  const tone = data?.tone ?? "default";
  const active = Boolean(data?.activeFlow);

  const trackColor =
    tone === "dimmed"
      ? "color-mix(in srgb, var(--ink-quaternary) 42%, transparent)"
      : tone === "upstream"
        ? "color-mix(in srgb, var(--success) 75%, var(--brand) 25%)"
        : tone === "unlocked" || tone === "downstream"
          ? "var(--brand)"
          : "color-mix(in srgb, var(--brand) 26%, var(--ink-quaternary))";

  const streamColor =
    tone === "upstream"
      ? "color-mix(in srgb, var(--success) 38%, white)"
      : tone === "unlocked" || tone === "downstream"
        ? "color-mix(in srgb, var(--brand) 36%, white)"
        : "color-mix(in srgb, var(--brand) 58%, white)";

  const auraColor =
    tone === "upstream"
      ? "var(--success)"
      : "var(--brand)";

  return (
    <g className="collab-wire-hit">
      {/* 柔和光晕底层（仅激活/已解锁链路显示，营造AI工作流光影感） */}
      {active && (
        <path
          d={edgePath}
          className="collab-wire-aura"
          stroke={auraColor}
          strokeWidth={tone === "dimmed" ? 0 : 7}
          strokeOpacity={0.22}
        />
      )}
      <BaseEdge
        id={id}
        path={edgePath}
        markerEnd={markerEnd}
        className="collab-wire-track"
        style={{
          stroke: trackColor,
          strokeWidth: active ? 2.4 : tone === "dimmed" ? 1.1 : 1.55,
          opacity: tone === "dimmed" ? 0.35 : 1,
        }}
      />
      {/* 沿上游 → 下游匀速流淌的光斑流光 */}
      <path
        d={edgePath}
        className={cn(
          "collab-wire-stream",
          active && "collab-wire-stream-bright",
          tone === "dimmed" && "collab-wire-stream-dim",
        )}
        stroke={streamColor}
        strokeWidth={active ? 2.6 : 1.7}
      />
    </g>
  );
}

function TaskNode({ data }: NodeProps<TaskFlowNode>) {
  const { task, assigneeName, unlocked, chainRole } = data;
  const due = shortDueDate(task.due_at);
  const unassigned = !task.assignee_user_id;

  return (
    <div
      className={cn(
        "collab-task-node",
        unlocked && chainRole === "none" && "collab-task-node-unlocked",
        chainRole === "focused" && "collab-task-node-focused",
        chainRole === "upstream" && "collab-task-node-upstream",
        chainRole === "downstream" && "collab-task-node-downstream",
        chainRole === "dimmed" && "collab-task-node-dimmed",
      )}
      data-status={task.status}
      style={{ width: TASK_NODE_WIDTH, height: TASK_NODE_HEIGHT }}
    >
      <Handle type="target" position={Position.Left} className="collab-task-handle" />
      <div className="flex items-center justify-between gap-2">
        <span className="flex items-center gap-1.5 truncate text-[11px] font-semibold leading-4 text-[var(--ink-secondary)]">
          <span
            className={cn(
              "h-2 w-2 shrink-0 rounded-full",
              taskStatusDotClass(task.status),
              task.status === "in_progress" && "collab-status-dot-pulse",
            )}
            aria-hidden="true"
          />
          {taskStatusLabel(task.status)}
        </span>
        {unlocked ? (
          <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-[var(--brand-soft)] px-2 py-0.5 text-[11px] font-semibold leading-4 text-[var(--brand)]">
            <LockOpen className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
            已解锁
          </span>
        ) : task.priority === "urgent" || task.priority === "high" ? (
          <span
            className={cn(
              "shrink-0 rounded-full px-1.5 py-0.5 text-[11px] font-semibold leading-4",
              task.priority === "urgent"
                ? "bg-[color-mix(in_srgb,var(--danger)_10%,transparent)] text-[var(--danger)]"
                : "bg-[color-mix(in_srgb,var(--warning)_12%,transparent)] text-[var(--warning)]",
            )}
          >
            {taskPriorityLabel(task.priority)}
          </span>
        ) : null}
      </div>

      <p className="line-clamp-2 text-[13px] font-semibold leading-[19px] tracking-[-0.01em] text-[var(--ink-primary)]">
        {task.title}
      </p>

      <div className="flex items-center justify-between gap-2 pt-0.5">
        <span className="flex min-w-0 items-center gap-1.5">
          <span
            className={cn(
              "inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold",
              unassigned
                ? "bg-[var(--fill-subtle)] text-[var(--ink-tertiary)]"
                : "bg-[var(--brand-soft)] text-[var(--brand)]",
            )}
            aria-hidden="true"
          >
            {initialOf(assigneeName)}
          </span>
          <span className={cn("truncate text-[11px] leading-4", unassigned ? "text-[var(--ink-tertiary)]" : "text-[var(--ink-secondary)]")}>
            {assigneeName}
          </span>
        </span>
        {due && (
          <span className="inline-flex shrink-0 items-center gap-1 text-[11px] tabular-nums leading-4 text-[var(--ink-tertiary)]">
            <Calendar className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
            {due}
          </span>
        )}
      </div>
      <Handle type="source" position={Position.Right} className="collab-task-handle" />
    </div>
  );
}

const NODE_TYPES = { task: TaskNode };
const EDGE_TYPES = { flowing: FlowingTaskEdge };

function miniMapNodeColor(node: Node): string {
  const status = (node.data as TaskNodeData | undefined)?.task?.status;
  if (status === "done") return "var(--success)";
  if (status === "in_progress") return "var(--brand)";
  if (status === "waiting_approval") return "var(--warning)";
  if (status === "blocked") return "var(--danger)";
  return "var(--ink-quaternary)";
}

/**
 * 无限画布光影流动连线图：
 * - @xyflow/react + @dagrejs/dagre 自动分层排版，滚轮缩放 / 拖拽漫游；
 * - 每条依赖线带平滑光斑流光（上游 → 下游），已解锁与选中链路高亮为品牌蓝拖尾；
 * - 单击节点或连线自动点亮完整上下游依赖链，双击节点（或点顶部浮层按钮）打开任务详情。
 */
export function TaskGraphView({
  tasks,
  edges,
  users,
  unlockedIds,
  onSelectTask,
}: {
  tasks: CollabTask[];
  edges: TaskEdge[];
  users: CollabUserOption[];
  unlockedIds: string[];
  onSelectTask: (taskId: string) => void;
}) {
  const [focusedTaskId, setFocusedTaskId] = useState<string | null>(null);
  const unlocked = useMemo(() => new Set(unlockedIds), [unlockedIds]);
  const taskById = useMemo(() => new Map(tasks.map((task) => [task.id, task])), [tasks]);
  const userById = useMemo(() => new Map(users.map((user) => [user.id, user])), [users]);
  const layout = useMemo(() => layoutTaskGraph(tasks, edges), [tasks, edges]);

  const chain = useMemo(
    () => (focusedTaskId && taskById.has(focusedTaskId) ? traceDependencyChain(focusedTaskId, edges) : null),
    [focusedTaskId, edges, taskById],
  );

  const nodes = useMemo<TaskFlowNode[]>(
    () =>
      layout.nodes.flatMap((item) => {
        const task = taskById.get(item.id);
        if (!task) return [];
        let chainRole: ChainRole = "none";
        if (chain) {
          if (item.id === chain.focusedId) chainRole = "focused";
          else if (chain.upstreamNodeIds.has(item.id)) chainRole = "upstream";
          else if (chain.downstreamNodeIds.has(item.id)) chainRole = "downstream";
          else chainRole = "dimmed";
        }
        return [
          {
            id: item.id,
            type: "task" as const,
            position: { x: item.x, y: item.y },
            draggable: false,
            data: {
              task,
              assigneeName: task.assignee_user_id ? userById.get(task.assignee_user_id)?.display_name ?? "已指派成员" : "未指派",
              unlocked: unlocked.has(item.id),
              chainRole,
            },
          },
        ];
      }),
    [layout, taskById, userById, unlocked, chain],
  );

  const flowEdges = useMemo<TaskFlowEdge[]>(
    () =>
      edges.flatMap((edge) => {
        const from = taskById.get(edge.from_task_id);
        const to = taskById.get(edge.to_task_id);
        if (!from || !to || from.id === to.id) return [];
        const isUnlocked = from.status === "done" && unlocked.has(to.id);
        let tone: FlowingEdgeData["tone"] = isUnlocked ? "unlocked" : "default";
        let activeFlow = isUnlocked;
        if (chain) {
          if (chain.upstreamEdgeIds.has(edge.id)) {
            tone = "upstream";
            activeFlow = true;
          } else if (chain.downstreamEdgeIds.has(edge.id)) {
            tone = "downstream";
            activeFlow = true;
          } else {
            tone = "dimmed";
            activeFlow = false;
          }
        }
        const markerColor =
          tone === "dimmed"
            ? "var(--ink-quaternary)"
            : tone === "upstream"
              ? "var(--success)"
              : activeFlow
                ? "var(--brand)"
                : "var(--ink-tertiary)";
        return [
          {
            id: edge.id,
            source: edge.from_task_id,
            target: edge.to_task_id,
            type: "flowing" as const,
            data: { tone, activeFlow },
            markerEnd: {
              type: MarkerType.ArrowClosed,
              width: 15,
              height: 15,
              color: markerColor,
            },
          },
        ];
      }),
    [edges, taskById, unlocked, chain],
  );

  const handleNodeClick = useCallback(
    (_: React.MouseEvent, node: Node) => {
      if (focusedTaskId === node.id) {
        onSelectTask(node.id);
        return;
      }
      setFocusedTaskId(node.id);
    },
    [focusedTaskId, onSelectTask],
  );

  const focusedTask = focusedTaskId ? taskById.get(focusedTaskId) ?? null : null;

  return (
    <div
      className="collab-flow h-[600px] w-full overflow-hidden rounded-[20px] border border-[var(--line-soft)] max-lg:h-[480px]"
      data-testid="task-graph"
      role="region"
      aria-label="任务依赖连线图"
    >
      {/* 顶部浮层：未选中时展示极简图例；选中节点时高亮整条上下游依赖链并给出详情入口 */}
      <div className="pointer-events-none absolute left-3 right-3 top-3 z-10 flex flex-wrap items-center justify-between gap-2">
        {focusedTask && chain ? (
          <div className="collab-canvas-hud pointer-events-auto flex max-w-full flex-wrap items-center gap-2 rounded-full px-3.5 py-1.5 text-xs">
            <span className="max-w-[200px] truncate font-semibold text-[var(--ink-primary)]">{focusedTask.title}</span>
            <span className="text-[var(--ink-tertiary)]">·</span>
            <span className="text-[var(--ink-secondary)]">
              上游 {chain.upstreamNodeIds.size} · 下游 {chain.downstreamNodeIds.size}
            </span>
            <Button
              size="xs"
              variant="primary"
              icon={<Eye className="h-3.5 w-3.5" strokeWidth={1.75} />}
              onClick={() => onSelectTask(focusedTask.id)}
            >
              查看详情
            </Button>
            <button
              type="button"
              onClick={() => setFocusedTaskId(null)}
              aria-label="清除高亮"
              title="清除高亮"
              className="ui-press inline-flex h-6 w-6 items-center justify-center rounded-full text-[var(--ink-tertiary)] hover:bg-[var(--fill-hover)] hover:text-[var(--ink-primary)]"
            >
              <X className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
            </button>
          </div>
        ) : (
          <div className="collab-canvas-hud flex flex-wrap items-center gap-3 rounded-full px-3.5 py-1.5 text-[11px] text-[var(--ink-secondary)]">
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full bg-[var(--brand)]" aria-hidden="true" />
              已解锁流光
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full bg-[var(--success)]" aria-hidden="true" />
              已完成 / 上游源
            </span>
            <span className="hidden text-[var(--ink-tertiary)] sm:inline">点选卡片高亮依赖链 · 再点查看详情 · 滚轮缩放拖拽漫游</span>
          </div>
        )}
      </div>

      <ReactFlow
        nodes={nodes}
        edges={flowEdges}
        nodeTypes={NODE_TYPES}
        edgeTypes={EDGE_TYPES}
        fitView
        // @xyflow/react v13 的 fitView padding 数值单位是 px（v11 的小数比例写法会变成 0px）
        fitViewOptions={{ padding: 28, maxZoom: 1.1 }}
        // minZoom 需足够小：窄屏 fitView 整张 5 层宽图时约需 0.2
        minZoom={0.15}
        maxZoom={1.75}
        nodesDraggable={false}
        nodesConnectable={false}
        nodesFocusable={false}
        elementsSelectable={false}
        onlyRenderVisibleElements
        onNodeClick={handleNodeClick}
        onNodeDoubleClick={(_, node) => onSelectTask(node.id)}
        onEdgeClick={(_, edge) => setFocusedTaskId(edge.target)}
        onPaneClick={() => setFocusedTaskId(null)}
      >
        <Background variant={BackgroundVariant.Dots} gap={22} size={1.25} color="var(--xy-background-pattern-color)" />
        <Controls showInteractive={false} />
        <MiniMap pannable zoomable nodeColor={miniMapNodeColor} className="hidden sm:block" />
      </ReactFlow>
    </div>
  );
}
