/**
 * 协作目标 / 任务依赖图 / 计划变更提案 的数据层（对齐 docs/development/17-collab-tasks-execution/01-contracts-spec.md 第 1、2 节）。
 * 所有接口前缀：/api/v1/drawers/{drawer_id}/collab。
 * 离线验收：在地址后加 ?mock=1，或在控制台执行 localStorage.setItem("dh_collab_mock", "1")，
 * 或构建时设置 NEXT_PUBLIC_COLLAB_TASKS_MOCK=1，即可切换到内存 Mock 数据。
 */
import { ApiError } from "./api";
import { getCollabMockClient, resetCollabMockStore, getCollabMockUsers } from "../components/collab-tasks/collabTasksMock";

const API_BASE = "/api/v1";
const enc = encodeURIComponent;

/* ---------- 枚举（与契约完全一致） ---------- */
export type GoalStatus = "draft" | "active" | "completed" | "archived";
export type TaskStatus = "todo" | "in_progress" | "waiting_approval" | "done" | "blocked";
export type TaskPriority = "low" | "medium" | "high" | "urgent";
export type TaskSourceKind = "manual" | "ai_breakdown";
export type ProposalStatus = "pending" | "approved" | "counter_proposed" | "rejected" | "expired";
export type ProposalOp = "create_task" | "update_task" | "delete_task" | "add_edge" | "remove_edge";
export type ProposalDecisionAction = "approve" | "counter_propose" | "reject";

/* ---------- 核心模型 ---------- */
export interface CollabGoal {
  id: string;
  tenant_id: string;
  drawer_id: string;
  title: string;
  description: string;
  owner_user_id: string;
  due_at: string | null;
  status: GoalStatus;
  origin_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface CollabTask {
  id: string;
  tenant_id: string;
  drawer_id: string;
  goal_id: string;
  title: string;
  description: string;
  assignee_user_id: string | null;
  status: TaskStatus;
  priority: TaskPriority;
  due_at: string | null;
  kanban_order: number;
  source_kind: TaskSourceKind;
  origin_id: string | null;
  parent_asset_id: string | null;
  version: number;
  created_by_user_id: string;
  created_by_agent_token_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface TaskEdge {
  id: string;
  tenant_id: string;
  drawer_id: string;
  goal_id: string;
  from_task_id: string;
  to_task_id: string;
  created_at?: string | null;
}

/**
 * 计划变更条目。冻结 JSON Schema（contracts/plan-change-proposal.schema.json）规定顶层只能是
 * { op, task_id?, before?, after? } 且 additionalProperties=false，不得添加顶层 edge_id 等额外字段。
 * 经核对 Lane A kernel（collab_service.validate_proposal_changes）：
 * - add_edge：after.from_task_id / after.to_task_id（before/after 内可选 from_title、to_title 便于展示）；
 * - remove_edge：before.edge_id / after.edge_id，或 before/after 内的 from_task_id + to_task_id。
 */
export interface TaskChange {
  op: ProposalOp;
  task_id?: string;
  before?: Record<string, unknown> | null;
  after?: Record<string, unknown> | null;
}

export interface PlanChangeProposal {
  id: string;
  tenant_id: string;
  drawer_id: string;
  goal_id: string;
  run_id: string | null;
  idempotency_key: string;
  summary: string;
  changes_json: TaskChange[];
  status: ProposalStatus;
  expires_at: string;
  counter_note: string;
  created_by_user_id: string;
  created_by_agent_token_id: string | null;
  delegation_grant_id: string | null;
  decided_by_user_id: string | null;
  decided_at: string | null;
  created_at: string;
}

export interface GoalGraph {
  goal: CollabGoal;
  tasks: CollabTask[];
  edges: TaskEdge[];
  proposals_pending: PlanChangeProposal[];
}

/* ---------- 请求体 ---------- */
export interface GoalCreatePayload {
  title: string;
  description?: string;
  owner_user_id?: string;
  due_at?: string | null;
  status?: GoalStatus;
  origin_id?: string | null;
}

export interface GoalUpdatePayload {
  title?: string;
  description?: string;
  due_at?: string | null;
  status?: GoalStatus;
}

export interface TaskCreatePayload {
  title: string;
  description?: string;
  assignee_user_id?: string | null;
  status?: TaskStatus;
  priority?: TaskPriority;
  due_at?: string | null;
  kanban_order?: number;
  source_kind?: TaskSourceKind;
  origin_id?: string | null;
  parent_asset_id?: string | null;
}

export interface TaskUpdatePayload {
  title?: string;
  description?: string;
  assignee_user_id?: string | null;
  status?: TaskStatus;
  priority?: TaskPriority;
  due_at?: string | null;
  kanban_order?: number;
  expected_version?: number;
}

export interface EdgeCreatePayload {
  from_task_id: string;
  to_task_id: string;
}

export interface ProposalCreatePayload {
  goal_id: string;
  run_id?: string | null;
  idempotency_key: string;
  summary: string;
  changes_json: TaskChange[];
  expires_at: string;
}

export interface ProposalDecisionPayload {
  action: ProposalDecisionAction;
  counter_note?: string;
}

export interface CollabUserOption {
  id: string;
  display_name: string;
  username?: string;
}

/* ---------- 客户端接口 ---------- */
export interface CollabTasksClient {
  listGoals(): Promise<CollabGoal[]>;
  createGoal(payload: GoalCreatePayload): Promise<CollabGoal>;
  updateGoal(goalId: string, payload: GoalUpdatePayload): Promise<CollabGoal>;
  getGraph(goalId: string): Promise<GoalGraph>;
  createTask(goalId: string, payload: TaskCreatePayload): Promise<CollabTask>;
  updateTask(taskId: string, payload: TaskUpdatePayload): Promise<CollabTask>;
  deleteTask(taskId: string): Promise<void>;
  addEdge(goalId: string, payload: EdgeCreatePayload): Promise<TaskEdge>;
  deleteEdge(edgeId: string): Promise<void>;
  listProposals(): Promise<PlanChangeProposal[]>;
  createProposal(payload: ProposalCreatePayload): Promise<PlanChangeProposal>;
  decideProposal(proposalId: string, payload: ProposalDecisionPayload): Promise<PlanChangeProposal>;
}

export interface CollabTasksClientOptions {
  token: string | null;
  drawerId: string;
  /** 不传时按 URL 参数 ?mock=1 / localStorage / 构建环境变量自动判断。 */
  mock?: boolean;
  fetchImpl?: typeof fetch;
  baseUrl?: string;
}

/** Mock 开关：?mock=1、localStorage.dh_collab_mock=1 或 NEXT_PUBLIC_COLLAB_TASKS_MOCK=1。 */
export function isCollabMockEnabled(search?: string): boolean {
  if (process.env.NEXT_PUBLIC_COLLAB_TASKS_MOCK === "1") return true;
  const query = search !== undefined ? search : (typeof window !== "undefined" ? window.location.search : "");
  if (/(?:^|[?&])mock=1(?:&|$)/.test(query)) return true;
  if (typeof window === "undefined") return false;
  try {
    return window.localStorage.getItem("dh_collab_mock") === "1";
  } catch {
    return false;
  }
}

async function httpRequest<T>(
  fetchImpl: typeof fetch,
  token: string | null,
  url: string,
  method: string,
  body?: unknown,
): Promise<T> {
  const headers = new Headers();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const init: RequestInit = { method, headers };
  if (body !== undefined) {
    headers.set("Content-Type", "application/json");
    init.body = JSON.stringify(body);
  }
  let resp: Response;
  try {
    resp = await fetchImpl(url, init);
  } catch {
    throw new ApiError(0, "无法连接服务，请检查网络后重试");
  }
  if (!resp.ok) {
    let msg = `请求失败 (${resp.status})`;
    try {
      const err = await resp.json();
      if (typeof err?.detail === "string") {
        msg = err.detail;
      } else if (Array.isArray(err?.detail)) {
        const badDrawer = err.detail.some(
          (item: { type?: string; loc?: unknown[] }) =>
            item?.type === "uuid_parsing" && Array.isArray(item?.loc) && item.loc.includes("drawer_id"),
        );
        msg = badDrawer
          ? "无效的协作空间 ID：请从工作台左侧「协作办公」进入，或在地址末尾加上 ?mock=1 查看演示数据。"
          : JSON.stringify(err.detail);
      } else if (err?.detail) {
        msg = JSON.stringify(err.detail);
      }
    } catch {
      /* non-json error body */
    }
    throw new ApiError(resp.status, msg);
  }
  if (resp.status === 204) return undefined as T;
  return (await resp.json()) as T;
}

export function createCollabTasksApi(options: CollabTasksClientOptions): CollabTasksClient {
  const useMock = options.mock ?? isCollabMockEnabled();
  if (useMock) return getCollabMockClient();
  const base = `${options.baseUrl ?? API_BASE}/drawers/${enc(options.drawerId)}/collab`;
  const request = <T>(method: string, path: string, body?: unknown): Promise<T> =>
    httpRequest<T>(options.fetchImpl ?? fetch, options.token, `${base}${path}`, method, body);

  return {
    listGoals: () => request<CollabGoal[]>("GET", "/goals"),
    createGoal: (payload) => request<CollabGoal>("POST", "/goals", payload),
    updateGoal: (goalId, payload) => request<CollabGoal>("PATCH", `/goals/${enc(goalId)}`, payload),
    getGraph: (goalId) => request<GoalGraph>("GET", `/goals/${enc(goalId)}/graph`),
    createTask: (goalId, payload) => request<CollabTask>("POST", `/goals/${enc(goalId)}/tasks`, payload),
    updateTask: (taskId, payload) => request<CollabTask>("PATCH", `/tasks/${enc(taskId)}`, payload),
    deleteTask: (taskId) => request<void>("DELETE", `/tasks/${enc(taskId)}`),
    addEdge: (goalId, payload) => request<TaskEdge>("POST", `/goals/${enc(goalId)}/edges`, payload),
    deleteEdge: (edgeId) => request<void>("DELETE", `/edges/${enc(edgeId)}`),
    listProposals: () => request<PlanChangeProposal[]>("GET", "/proposals"),
    createProposal: (payload) => request<PlanChangeProposal>("POST", "/proposals", payload),
    decideProposal: (proposalId, payload) =>
      request<PlanChangeProposal>("POST", `/proposals/${enc(proposalId)}/decide`, payload),
  };
}

export { resetCollabMockStore, getCollabMockUsers };
