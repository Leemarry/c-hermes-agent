"use client";
import React, { useMemo } from "react";
import {
  Background,
  BackgroundVariant,
  Controls,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import "./collab-tasks.css";
import { LockOpen } from "lucide-react";
import { cn } from "@/components/ui";
import type { CollabTask, CollabUserOption, TaskEdge } from "@/lib/collab-tasks-api";
import {
  TASK_NODE_HEIGHT,
  TASK_NODE_WIDTH,
  layoutTaskGraph,
  taskPriorityLabel,
  taskStatusDotClass,
  taskStatusLabel,
} from "./collabTasksLogic";

type TaskNodeData = {
  task: CollabTask;
  assigneeName: string;
  unlocked: boolean;
};

type TaskFlowNode = Node<TaskNodeData, "task">;

function TaskNode({ data }: NodeProps<TaskFlowNode>) {
  const { task, assigneeName, unlocked } = data;
  return (
    <div
      className={cn(
        "collab-task-node",
        unlocked && "collab-task-node-unlocked",
        task.status === "done" && "collab-task-node-done",
      )}
      style={{ width: TASK_NODE_WIDTH, height: TASK_NODE_HEIGHT }}
    >
      <Handle type="target" position={Position.Left} className="collab-task-handle" />
      <div className="flex items-center justify-between gap-2">
        <span className="flex items-center gap-1.5 truncate text-[11px] font-semibold leading-4 text-[var(--ink-tertiary)]">
          <span className={cn("h-1.5 w-1.5 shrink-0 rounded-full", taskStatusDotClass(task.status))} aria-hidden="true" />
          {taskStatusLabel(task.status)}
        </span>
        {unlocked ? (
          <span className="inline-flex shrink-0 items-center gap-1 text-[11px] font-semibold leading-4 text-[var(--brand)]">
            <LockOpen className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
            已解锁
          </span>
        ) : task.priority === "urgent" || task.priority === "high" ? (
          <span className="shrink-0 text-[11px] font-semibold leading-4 text-[var(--ink-secondary)]">{taskPriorityLabel(task.priority)}优先</span>
        ) : null}
      </div>
      <p className="mt-1 line-clamp-2 text-[13px] font-medium leading-[18px] text-[var(--ink-primary)]">{task.title}</p>
      <div className="mt-1 truncate text-[11px] leading-4 text-[var(--ink-secondary)]">{assigneeName}</div>
      <Handle type="source" position={Position.Right} className="collab-task-handle" />
    </div>
  );
}

const NODE_TYPES = { task: TaskNode };

/**
 * 任务连线图视图：@xyflow/react 负责画布交互（缩放 / 平移 / 点选），@dagrejs/dagre 负责自动分层排版。
 * 箭头方向即先后依赖（from → to）；上游全部完成的下游任务会高亮为“已解锁”，对应连线也用品牌蓝强调。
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
  const unlocked = useMemo(() => new Set(unlockedIds), [unlockedIds]);
  const taskById = useMemo(() => new Map(tasks.map((task) => [task.id, task])), [tasks]);
  const userById = useMemo(() => new Map(users.map((user) => [user.id, user])), [users]);
  const layout = useMemo(() => layoutTaskGraph(tasks, edges), [tasks, edges]);

  const nodes = useMemo<TaskFlowNode[]>(
    () =>
      layout.nodes.flatMap((item) => {
        const task = taskById.get(item.id);
        if (!task) return [];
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
            },
          },
        ];
      }),
    [layout, taskById, userById, unlocked],
  );

  const flowEdges = useMemo<Edge[]>(
    () =>
      edges.flatMap((edge) => {
        const from = taskById.get(edge.from_task_id);
        const to = taskById.get(edge.to_task_id);
        if (!from || !to || from.id === to.id) return [];
        const highlight = from.status === "done" && unlocked.has(to.id);
        return [
          {
            id: edge.id,
            source: edge.from_task_id,
            target: edge.to_task_id,
            type: "smoothstep",
            markerEnd: {
              type: MarkerType.ArrowClosed,
              width: 16,
              height: 16,
              color: highlight ? "var(--brand)" : "var(--ink-tertiary)",
            },
            style: {
              stroke: highlight ? "var(--brand)" : "var(--ink-quaternary)",
              strokeWidth: highlight ? 1.75 : 1.25,
            },
          },
        ];
      }),
    [edges, taskById, unlocked],
  );

  return (
    <div
      className="collab-flow h-[560px] w-full overflow-hidden rounded-[18px] border border-[var(--line-soft)] bg-[var(--surface)] max-lg:h-[480px]"
      data-testid="task-graph"
      role="region"
      aria-label="任务依赖连线图"
    >
      <ReactFlow
        nodes={nodes}
        edges={flowEdges}
        nodeTypes={NODE_TYPES}
        fitView
        // 自检返工：@xyflow/react v13 的 fitView padding 数值单位是 px（v11 的小数比例写法会变成 0px，节点贴着画布边缘被裁切）
        fitViewOptions={{ padding: 28, maxZoom: 1.15 }}
        // minZoom 需足够小：窄屏（约 358px 内宽）fitView 整张 5 层宽图时约需 0.2，0.35 会把左右节点裁出画布
        minZoom={0.15}
        maxZoom={1.75}
        nodesDraggable={false}
        nodesConnectable={false}
        nodesFocusable={false}
        elementsSelectable={false}
        onlyRenderVisibleElements
        onNodeClick={(_, node) => onSelectTask(node.id)}
      >
        <Background variant={BackgroundVariant.Dots} gap={20} size={1} color="var(--line)" />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}
