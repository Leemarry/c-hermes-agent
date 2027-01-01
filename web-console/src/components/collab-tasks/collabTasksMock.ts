/**
 * 协作任务三视图的离线 Mock 数据（纯内存，仅用于 ?mock=1 演示与单测）。
 * 行为对齐 01-contracts-spec.md：乐观锁版本冲突 409、环路拒绝、提案过期作废并 409、同意后按 changes_json 落盘。
 * 注意：本文件只被 web-console 前端与组件测试引用，不连接任何后端或数据库。
 */
import { ApiError } from "../../lib/api";
import type {
  CollabGoal,
  CollabTask,
  CollabTasksClient,
  CollabUserOption,
  GoalCreatePayload,
  GoalGraph,
  GoalUpdatePayload,
  PlanChangeProposal,
  ProposalCreatePayload,
  ProposalDecisionPayload,
  TaskChange,
  TaskCreatePayload,
  TaskEdge,
  TaskPriority,
  TaskStatus,
  TaskUpdatePayload,
} from "../../lib/collab-tasks-api";
import { wouldCreateCycle } from "./collabTasksLogic";

const TENANT = "tenant_demo";
const DRAWER = "drawer_demo";
const OWNER = "u_lin";
const AGENT_TOKEN = "agt_planner_demo";

const TASK_STATUSES: TaskStatus[] = ["todo", "in_progress", "waiting_approval", "done", "blocked"];
const TASK_PRIORITIES: TaskPriority[] = ["low", "medium", "high", "urgent"];

const MOCK_USERS: CollabUserOption[] = [
  { id: "u_lin", display_name: "林晓", username: "linxiao" },
  { id: "u_chen", display_name: "陈默", username: "chenmo" },
  { id: "u_zhao", display_name: "赵宁", username: "zhaoning" },
  { id: "u_wang", display_name: "王可", username: "wangke" },
];

export function getCollabMockUsers(): CollabUserOption[] {
  return MOCK_USERS.map((user) => ({ ...user }));
}

interface MockState {
  goals: CollabGoal[];
  tasks: CollabTask[];
  edges: TaskEdge[];
  proposals: PlanChangeProposal[];
  seq: number;
}

/** 对齐 Lane A 自动解锁规则：任务置为 done 后，全部前置均为 done 的 blocked 下游转 todo（version +1），todo 保持不变。 */
function unlockDownstream(current: MockState, completed: CollabTask, nowIso: () => string): void {
  if (completed.status !== "done") return;
  const outgoing = current.edges.filter((edge) => edge.goal_id === completed.goal_id && edge.from_task_id === completed.id);
  const seen = new Set<string>();
  for (const edge of outgoing) {
    const targetId = edge.to_task_id;
    if (seen.has(targetId)) continue;
    seen.add(targetId);
    const target = current.tasks.find((task) => task.id === targetId && task.goal_id === completed.goal_id);
    if (!target || (target.status !== "blocked" && target.status !== "todo")) continue;
    const incoming = current.edges.filter((item) => item.goal_id === completed.goal_id && item.to_task_id === targetId);
    if (incoming.length === 0) continue;
    const allDone = incoming.every((item) => current.tasks.find((task) => task.id === item.from_task_id)?.status === "done");
    if (!allDone) continue;
    if (target.status === "blocked") {
      target.status = "todo";
      target.version += 1;
      target.updated_at = nowIso();
    }
  }
}

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

function isTaskStatus(value: unknown): value is TaskStatus {
  return typeof value === "string" && (TASK_STATUSES as string[]).includes(value);
}

function isTaskPriority(value: unknown): value is TaskPriority {
  return typeof value === "string" && (TASK_PRIORITIES as string[]).includes(value);
}

function buildInitialState(): MockState {
  const now = Date.now();
  const at = (offsetMs: number) => new Date(now + offsetMs).toISOString();
  const hour = 60 * 60 * 1000;
  const day = 24 * hour;

  const goal: CollabGoal = {
    id: "goal_launch",
    tenant_id: TENANT,
    drawer_id: DRAWER,
    title: "企业知识库 2.0 上线准备",
    description: "从冻结需求到上线复盘的跨部门协作目标。",
    owner_user_id: OWNER,
    due_at: at(5 * day),
    status: "active",
    origin_id: null,
    created_at: at(-6 * day),
    updated_at: at(-2 * hour),
  };

  const makeTask = (
    id: string,
    title: string,
    input: {
      status: TaskStatus;
      assignee: string | null;
      priority: TaskPriority;
      order: number;
      dueOffset: number | null;
      description?: string;
      source?: "manual" | "ai_breakdown";
    },
  ): CollabTask => ({
    id,
    tenant_id: TENANT,
    drawer_id: DRAWER,
    goal_id: goal.id,
    title,
    description: input.description ?? "",
    assignee_user_id: input.assignee,
    status: input.status,
    priority: input.priority,
    due_at: input.dueOffset === null ? null : at(input.dueOffset),
    kanban_order: input.order,
    source_kind: input.source ?? "ai_breakdown",
    origin_id: null,
    parent_asset_id: null,
    version: 1,
    created_by_user_id: OWNER,
    created_by_agent_token_id: input.source === "manual" ? null : AGENT_TOKEN,
    created_at: at(-5 * day),
    updated_at: at(-3 * hour),
  });

  const tasks: CollabTask[] = [
    makeTask("t1", "冻结需求范围与验收标准", { status: "done", assignee: "u_lin", priority: "high", order: 0, dueOffset: -2 * day, description: "确认一期范围、验收口径与明确不做的边界。" }),
    makeTask("t2", "梳理历史资料与目录结构", { status: "done", assignee: "u_chen", priority: "medium", order: 0, dueOffset: -1 * day, description: "盘点旧版目录与重复文件，给出版本清理建议。" }),
    makeTask("t3", "拆分任务依赖并排期", { status: "done", assignee: "u_lin", priority: "high", order: 1, dueOffset: -1 * day, description: "把目标拆成有先后顺序的任务并标明负责人。" }),
    makeTask("t4", "完成权限矩阵与安全评审", { status: "in_progress", assignee: "u_zhao", priority: "urgent", order: 0, dueOffset: 1 * day, description: "核对每个空间的访问角色，确认隐私模式出口闸门方案。" }),
    makeTask("t5", "迁移旧版文档并校验版本血缘", { status: "blocked", assignee: "u_chen", priority: "medium", order: 0, dueOffset: 2 * day, description: "等权限矩阵确认后开始迁移，保留来源血缘与历史版本。" }),
    makeTask("t6", "首批三类核心文档入库", { status: "todo", assignee: "u_wang", priority: "high", order: 0, dueOffset: 1 * day, description: "制度、产品手册与交付模板三类文档优先入库。" }),
    makeTask("t7", "验收演练", { status: "waiting_approval", assignee: "u_zhao", priority: "high", order: 0, dueOffset: 3 * day, description: "按验收清单逐项演练并记录问题。" }),
    makeTask("t8", "上线复盘报告", { status: "todo", assignee: null, priority: "medium", order: 1, dueOffset: 6 * day, source: "manual", description: "汇总上线数据、问题清单与后续改进项。" }),
  ];

  const edge = (id: string, from: string, to: string): TaskEdge => ({
    id,
    tenant_id: TENANT,
    drawer_id: DRAWER,
    goal_id: goal.id,
    from_task_id: from,
    to_task_id: to,
  });

  const edges: TaskEdge[] = [
    edge("e1", "t1", "t3"),
    edge("e2", "t1", "t4"),
    edge("e3", "t3", "t4"),
    edge("e4", "t2", "t6"),
    edge("e5", "t3", "t6"),
    edge("e6", "t2", "t5"),
    edge("e7", "t4", "t5"),
    edge("e8", "t4", "t7"),
    edge("e9", "t5", "t8"),
    edge("e10", "t6", "t8"),
    edge("e11", "t7", "t8"),
  ];

  const proposals: PlanChangeProposal[] = [
    {
      id: "prop_plan_1",
      tenant_id: TENANT,
      drawer_id: DRAWER,
      goal_id: goal.id,
      run_id: "run_demo_01",
      idempotency_key: "demo:prop_plan_1",
      summary: "根据安全评审进展，建议把验收演练升级为验收与回滚演练，顺延截止时间并改由王可负责，同时新增上线前数据备份演练。",
      changes_json: [
        {
          op: "update_task",
          task_id: "t7",
          before: { title: "验收演练", status: "waiting_approval", priority: "high", assignee_user_id: "u_zhao", due_at: at(3 * day), description: "按验收清单逐项演练并记录问题。" },
          after: { title: "验收演练与回滚演练", status: "waiting_approval", priority: "high", assignee_user_id: "u_wang", due_at: at(5 * day), description: "按验收清单逐项演练，增加一次完整回滚并记录耗时。" },
        },
        {
          op: "create_task",
          task_id: "t9",
          after: { title: "上线前数据备份演练", status: "todo", priority: "high", assignee_user_id: "u_chen", due_at: at(2 * day), description: "在预发环境完成一次备份与恢复验证。" },
        },
        {
          op: "add_edge",
          after: { from_task_id: "t4", to_task_id: "t9", from_title: "完成权限矩阵与安全评审", to_title: "上线前数据备份演练" },
        },
      ] as TaskChange[],
      status: "pending",
      expires_at: at(12 * 60 * 1000),
      counter_note: "",
      created_by_user_id: OWNER,
      created_by_agent_token_id: AGENT_TOKEN,
      delegation_grant_id: "grant_demo_01",
      decided_by_user_id: null,
      decided_at: null,
      created_at: at(-60 * 1000),
    },
    {
      id: "prop_plan_expired",
      tenant_id: TENANT,
      drawer_id: DRAWER,
      goal_id: goal.id,
      run_id: "run_demo_00",
      idempotency_key: "demo:prop_plan_expired",
      summary: "把「梳理历史资料与目录结构」的负责人调整为赵宁，并补充截止时间记录。",
      changes_json: [
        {
          op: "update_task",
          task_id: "t2",
          before: { title: "梳理历史资料与目录结构", status: "done", priority: "medium", assignee_user_id: "u_chen", due_at: at(-1 * day) },
          after: { title: "梳理历史资料与目录结构", status: "done", priority: "medium", assignee_user_id: "u_zhao", due_at: at(-12 * hour) },
        },
      ] as TaskChange[],
      status: "pending",
      expires_at: at(-5 * 60 * 1000),
      counter_note: "",
      created_by_user_id: OWNER,
      created_by_agent_token_id: AGENT_TOKEN,
      delegation_grant_id: "grant_demo_00",
      decided_by_user_id: null,
      decided_at: null,
      created_at: at(-20 * 60 * 1000),
    },
  ];

  return { goals: [goal], tasks, edges, proposals, seq: 100 };
}

let activeClient: CollabTasksClient | null = null;

/** 清空内存 Mock（测试用），下次获取会重新生成演示数据。 */
export function resetCollabMockStore(): void {
  activeClient = null;
}

export function getCollabMockClient(): CollabTasksClient {
  if (!activeClient) activeClient = buildMockClient();
  return activeClient;
}

function buildMockClient(): CollabTasksClient {
  let state: MockState | null = null;
  const db = (): MockState => (state ??= buildInitialState());
  const nowIso = () => new Date().toISOString();
  const nextId = (prefix: string) => {
    const current = db();
    current.seq += 1;
    return `${prefix}_${current.seq}`;
  };
  const requireGoal = (goalId: string): CollabGoal => {
    const goal = db().goals.find((item) => item.id === goalId);
    if (!goal) throw new ApiError(404, "目标不存在或你没有访问权限");
    return goal;
  };
  const requireTask = (taskId: string): CollabTask => {
    const task = db().tasks.find((item) => item.id === taskId);
    if (!task) throw new ApiError(404, "任务不存在或已被删除");
    return task;
  };
  const nextOrderFor = (goalId: string, status: TaskStatus): number => {
    const column = db().tasks.filter((task) => task.goal_id === goalId && task.status === status);
    return column.reduce((max, task) => Math.max(max, task.kanban_order), -1) + 1;
  };

  const applyChanges = (proposal: PlanChangeProposal): void => {
    const current = db();
    const aliasMap = new Map<string, string>();
    const resolveRef = (raw: unknown): string => (typeof raw === "string" ? aliasMap.get(raw) ?? raw : "");
    const completedIds: string[] = [];
    const deletedIds = new Set<string>();
    for (const change of proposal.changes_json || []) {
      const before = change.before ?? {};
      const after = change.after ?? {};
      if (change.op === "create_task") {
        const title = typeof after.title === "string" ? after.title.trim() : "";
        if (!title) throw new ApiError(422, "新增任务缺少标题");
        const rawAlias =
          change.task_id ||
          (typeof after.temp_id === "string" ? after.temp_id : "") ||
          (typeof after.id === "string" ? after.id : "");
        const id = rawAlias && !current.tasks.some((task) => task.id === rawAlias) ? rawAlias : nextId("task");
        if (rawAlias) aliasMap.set(rawAlias, id);
        const status = isTaskStatus(after.status) ? after.status : "todo";
        current.tasks.push({
          id,
          tenant_id: proposal.tenant_id,
          drawer_id: proposal.drawer_id,
          goal_id: proposal.goal_id,
          title,
          description: String(after.description ?? ""),
          assignee_user_id: typeof after.assignee_user_id === "string" ? after.assignee_user_id : null,
          status,
          priority: isTaskPriority(after.priority) ? after.priority : "medium",
          due_at: typeof after.due_at === "string" ? after.due_at : null,
          kanban_order: typeof after.kanban_order === "number" ? after.kanban_order : nextOrderFor(proposal.goal_id, status),
          source_kind: "ai_breakdown",
          origin_id: null,
          parent_asset_id: null,
          version: 1,
          created_by_user_id: proposal.created_by_user_id,
          created_by_agent_token_id: proposal.created_by_agent_token_id,
          created_at: nowIso(),
          updated_at: nowIso(),
        });
        if (status === "done") completedIds.push(id);
      } else if (change.op === "update_task") {
        const taskId = resolveRef(change.task_id ?? after.id);
        const task = current.tasks.find((item) => item.id === taskId && item.goal_id === proposal.goal_id);
        if (!task) throw new ApiError(409, `待更新任务不存在: ${taskId || "未知"}`);
        const previousStatus = task.status;
        if (typeof after.title === "string") task.title = after.title;
        if (typeof after.description === "string") task.description = after.description;
        if (after.assignee_user_id === null || typeof after.assignee_user_id === "string") task.assignee_user_id = after.assignee_user_id;
        if (isTaskStatus(after.status)) task.status = after.status;
        if (isTaskPriority(after.priority)) task.priority = after.priority;
        if (after.due_at === null || typeof after.due_at === "string") task.due_at = after.due_at;
        if (typeof after.kanban_order === "number") task.kanban_order = after.kanban_order;
        task.version += 1;
        task.updated_at = nowIso();
        if (task.status === "done" && previousStatus !== "done") completedIds.push(task.id);
      } else if (change.op === "delete_task") {
        const taskId = resolveRef(change.task_id ?? before.id);
        const task = current.tasks.find((item) => item.id === taskId && item.goal_id === proposal.goal_id);
        if (!task) throw new ApiError(409, `待删除任务不存在: ${taskId || "未知"}`);
        deletedIds.add(task.id);
        current.tasks = current.tasks.filter((item) => item.id !== task.id);
        current.edges = current.edges.filter((edge) => edge.from_task_id !== task.id && edge.to_task_id !== task.id);
      } else if (change.op === "add_edge") {
        const from = resolveRef(after.from_task_id ?? before.from_task_id);
        const to = resolveRef(after.to_task_id ?? before.to_task_id);
        const fromTask = current.tasks.find((task) => task.id === from && task.goal_id === proposal.goal_id);
        const toTask = current.tasks.find((task) => task.id === to && task.goal_id === proposal.goal_id);
        if (!fromTask || !toTask || from === to) throw new ApiError(422, "依赖两端必须是同一目标下的任务");
        const goalEdges = current.edges.filter((edge) => edge.goal_id === proposal.goal_id);
        if (goalEdges.some((edge) => edge.from_task_id === from && edge.to_task_id === to)) {
          throw new ApiError(409, "这条依赖已经存在");
        }
        if (wouldCreateCycle(goalEdges, from, to)) throw new ApiError(409, "不能连成环：目标任务是它的上游");
        current.edges.push({
          id: nextId("edge"),
          tenant_id: proposal.tenant_id,
          drawer_id: proposal.drawer_id,
          goal_id: proposal.goal_id,
          from_task_id: from,
          to_task_id: to,
        });
      } else if (change.op === "remove_edge") {
        const edgeId =
          (typeof before.edge_id === "string" ? before.edge_id : "") || (typeof after.edge_id === "string" ? after.edge_id : "");
        const from = resolveRef(before.from_task_id ?? after.from_task_id);
        const to = resolveRef(before.to_task_id ?? after.to_task_id);
        const matched = current.edges.find((edge) =>
          edge.goal_id === proposal.goal_id &&
          (edgeId ? edge.id === edgeId : Boolean(from && to && edge.from_task_id === from && edge.to_task_id === to)),
        );
        if (!matched) throw new ApiError(409, "待移除的任务依赖边不存在");
        current.edges = current.edges.filter((edge) => edge !== matched);
      }
    }
    for (const id of completedIds) {
      if (deletedIds.has(id)) continue;
      const task = current.tasks.find((item) => item.id === id);
      if (task) unlockDownstream(current, task, nowIso);
    }
  };

  return {
    async listGoals(): Promise<CollabGoal[]> {
      return clone(db().goals);
    },

    async createGoal(payload: GoalCreatePayload): Promise<CollabGoal> {
      const title = (payload.title || "").trim();
      if (!title) throw new ApiError(422, "请填写目标名称");
      const goal: CollabGoal = {
        id: nextId("goal"),
        tenant_id: TENANT,
        drawer_id: DRAWER,
        title,
        description: payload.description ?? "",
        owner_user_id: OWNER,
        due_at: payload.due_at ?? null,
        status: payload.status ?? "active",
        origin_id: null,
        created_at: nowIso(),
        updated_at: nowIso(),
      };
      db().goals.push(goal);
      return clone(goal);
    },

    async updateGoal(goalId: string, payload: GoalUpdatePayload): Promise<CollabGoal> {
      const goal = requireGoal(goalId);
      if (payload.title !== undefined) goal.title = payload.title;
      if (payload.description !== undefined) goal.description = payload.description;
      if (payload.due_at !== undefined) goal.due_at = payload.due_at;
      if (payload.status !== undefined) goal.status = payload.status;
      goal.updated_at = nowIso();
      return clone(goal);
    },

    async getGraph(goalId: string): Promise<GoalGraph> {
      const goal = requireGoal(goalId);
      const current = db();
      return clone({
        goal,
        tasks: current.tasks.filter((task) => task.goal_id === goalId),
        edges: current.edges.filter((edge) => edge.goal_id === goalId),
        proposals_pending: current.proposals
          .filter((proposal) => proposal.goal_id === goalId && proposal.status === "pending")
          .sort((a, b) => b.created_at.localeCompare(a.created_at)),
      });
    },

    async createTask(goalId: string, payload: TaskCreatePayload): Promise<CollabTask> {
      const goal = requireGoal(goalId);
      const title = (payload.title || "").trim();
      if (!title) throw new ApiError(422, "请填写任务名称");
      const status = isTaskStatus(payload.status) ? payload.status : "todo";
      const task: CollabTask = {
        id: nextId("task"),
        tenant_id: goal.tenant_id,
        drawer_id: goal.drawer_id,
        goal_id: goal.id,
        title,
        description: payload.description ?? "",
        assignee_user_id: payload.assignee_user_id ?? null,
        status,
        priority: isTaskPriority(payload.priority) ? payload.priority : "medium",
        due_at: payload.due_at ?? null,
        kanban_order: payload.kanban_order ?? nextOrderFor(goal.id, status),
        source_kind: payload.source_kind ?? "manual",
        origin_id: null,
        parent_asset_id: null,
        version: 1,
        created_by_user_id: OWNER,
        created_by_agent_token_id: null,
        created_at: nowIso(),
        updated_at: nowIso(),
      };
      db().tasks.push(task);
      return clone(task);
    },

    async updateTask(taskId: string, payload: TaskUpdatePayload): Promise<CollabTask> {
      const task = requireTask(taskId);
      if (payload.expected_version !== undefined && payload.expected_version !== task.version) {
        throw new ApiError(409, "任务已被其他人更新，已恢复为最新内容，请重试");
      }
      const previousStatus = task.status;
      if (payload.title !== undefined) task.title = payload.title;
      if (payload.description !== undefined) task.description = payload.description;
      if (payload.assignee_user_id !== undefined) task.assignee_user_id = payload.assignee_user_id;
      if (payload.status !== undefined) task.status = payload.status;
      if (payload.priority !== undefined) task.priority = payload.priority;
      if (payload.due_at !== undefined) task.due_at = payload.due_at;
      if (payload.kanban_order !== undefined) task.kanban_order = payload.kanban_order;
      task.version += 1;
      task.updated_at = nowIso();
      if (task.status === "done" && previousStatus !== "done") unlockDownstream(db(), task, nowIso);
      return clone(task);
    },

    async deleteTask(taskId: string): Promise<void> {
      requireTask(taskId);
      const current = db();
      current.tasks = current.tasks.filter((task) => task.id !== taskId);
      current.edges = current.edges.filter((edge) => edge.from_task_id !== taskId && edge.to_task_id !== taskId);
    },

    async addEdge(goalId: string, payload: { from_task_id: string; to_task_id: string }): Promise<TaskEdge> {
      const goal = requireGoal(goalId);
      const current = db();
      const from = current.tasks.find((task) => task.id === payload.from_task_id && task.goal_id === goalId);
      const to = current.tasks.find((task) => task.id === payload.to_task_id && task.goal_id === goalId);
      if (!from || !to) throw new ApiError(422, "依赖两端必须是同一目标下的任务");
      if (from.id === to.id) throw new ApiError(422, "任务不能依赖自己");
      const existing = current.edges.filter((edge) => edge.goal_id === goalId);
      if (existing.some((edge) => edge.from_task_id === from.id && edge.to_task_id === to.id)) {
        throw new ApiError(409, "这条依赖已经存在");
      }
      if (wouldCreateCycle(existing, from.id, to.id)) {
        throw new ApiError(409, "不能连成环：目标任务是它的上游");
      }
      const edge: TaskEdge = {
        id: nextId("edge"),
        tenant_id: goal.tenant_id,
        drawer_id: goal.drawer_id,
        goal_id: goalId,
        from_task_id: from.id,
        to_task_id: to.id,
      };
      current.edges.push(edge);
      return clone(edge);
    },

    async deleteEdge(edgeId: string): Promise<void> {
      const current = db();
      const before = current.edges.length;
      current.edges = current.edges.filter((edge) => edge.id !== edgeId);
      if (current.edges.length === before) throw new ApiError(404, "依赖不存在或已被移除");
    },

    async listProposals(): Promise<PlanChangeProposal[]> {
      return clone(db().proposals);
    },

    async createProposal(payload: ProposalCreatePayload): Promise<PlanChangeProposal> {
      requireGoal(payload.goal_id);
      const key = (payload.idempotency_key || "").trim();
      const summary = (payload.summary || "").trim();
      if (!key) throw new ApiError(422, "idempotency_key 不能为空");
      if (!summary) throw new ApiError(422, "提案摘要不能为空");
      if (!payload.changes_json || payload.changes_json.length === 0) throw new ApiError(422, "提案变更列表不能为空");
      const current = db();
      const existing = current.proposals.find((proposal) => proposal.idempotency_key === key);
      if (existing) return clone(existing);
      const proposal: PlanChangeProposal = {
        id: nextId("prop"),
        tenant_id: TENANT,
        drawer_id: DRAWER,
        goal_id: payload.goal_id,
        run_id: payload.run_id ?? null,
        idempotency_key: key,
        summary,
        changes_json: clone(payload.changes_json),
        status: "pending",
        expires_at: payload.expires_at,
        counter_note: "",
        created_by_user_id: OWNER,
        created_by_agent_token_id: AGENT_TOKEN,
        delegation_grant_id: null,
        decided_by_user_id: null,
        decided_at: null,
        created_at: nowIso(),
      };
      current.proposals.push(proposal);
      return clone(proposal);
    },

    async decideProposal(proposalId: string, payload: ProposalDecisionPayload): Promise<PlanChangeProposal> {
      const proposal = db().proposals.find((item) => item.id === proposalId);
      if (!proposal) throw new ApiError(404, "提案不存在或已被撤回");
      if (proposal.status !== "pending") throw new ApiError(409, "提案已处理或已作废，不能重复确认");
      const now = Date.now();
      const expiresAt = Date.parse(proposal.expires_at);
      if (Number.isFinite(expiresAt) && now > expiresAt) {
        proposal.status = "expired";
        throw new ApiError(409, "提案已过期，已作废，原计划不变");
      }
      if (payload.action === "approve") {
        // 单次决定内按事务语义应用变更：任何一条失败都恢复任务与依赖边，提案保持 pending
        const snapshotTasks = clone(db().tasks);
        const snapshotEdges = clone(db().edges);
        try {
          applyChanges(proposal);
        } catch (err) {
          db().tasks = snapshotTasks;
          db().edges = snapshotEdges;
          throw err;
        }
        proposal.status = "approved";
      } else if (payload.action === "counter_propose") {
        const note = (payload.counter_note || "").trim();
        if (!note) throw new ApiError(422, "请填写修改意见");
        proposal.counter_note = note;
        proposal.status = "counter_proposed";
      } else if (payload.action === "reject") {
        proposal.status = "rejected";
      } else {
        throw new ApiError(422, "不支持的确认动作");
      }
      proposal.decided_by_user_id = OWNER;
      proposal.decided_at = nowIso();
      return clone(proposal);
    },
  };
}
