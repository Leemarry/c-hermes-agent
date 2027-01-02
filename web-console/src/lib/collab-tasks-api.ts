/**
 * 协作目标 / 任务依赖图 / 计划变更提案 的数据层（对齐 contracts/collab-contracts-spec.md 第 1、2 节）。
 * 所有接口前缀：/api/v1/drawers/{drawer_id}/collab；全部走真实 Kernel 接口，不再提供离线 Mock 开关。
 */
import { ApiError } from "./api";

const API_BASE = "/api/v1";
const enc = encodeURIComponent;

/* ---------- 枚举（与契约完全一致） ---------- */
export type GoalStatus = "draft" | "active" | "completed" | "archived";
export type GoalType = "completion" | "milestone" | "ongoing";
export type TaskStatus = "todo" | "in_progress" | "waiting_approval" | "done" | "blocked";
export type TaskPriority = "low" | "medium" | "high" | "urgent";
export type TaskSourceKind = "manual" | "ai_breakdown";
export type TaskExecutorKind = "cloud_ai" | "ai_assist" | "human";
export type TaskOutputFormat = "txt" | "md" | "html" | "svg" | "png" | "docx" | "xlsx" | "pdf" | "xmind" | "pptx";
export type TaskReviewAction = "approve" | "reject";
export type FlowTemplateOrigin = "builtin" | "saved" | "manual";
export type ProposalStatus = "pending" | "approved" | "counter_proposed" | "rejected" | "expired";
export type ProposalOp = "create_task" | "update_task" | "delete_task" | "add_edge" | "remove_edge";
export type ProposalDecisionAction = "approve" | "counter_propose" | "reject";

export interface AcceptanceCriterion {
  id: string;
  text: string;
  done: boolean;
}

/* ---------- 核心模型 ---------- */
export interface CollabGoal {
  id: string;
  tenant_id: string;
  drawer_id: string;
  title: string;
  description: string;
  goal_type?: GoalType;
  acceptance_criteria?: AcceptanceCriterion[];
  auto_relay_enabled?: boolean;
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
  /** 首位负责人（兼容旧字段；等于 assignee_user_ids 的第一位，没有负责人时为 null）。 */
  assignee_user_id: string | null;
  /** 全部负责人（按指派顺序；旧数据可能缺省，展示与编辑统一走 taskAssigneeIds 兜底）。 */
  assignee_user_ids?: string[];
  status: TaskStatus;
  priority: TaskPriority;
  due_at: string | null;
  kanban_order: number;
  step_code?: string | null;
  skill_package_id?: string | null;
  skill_name?: string | null;
  executor_kind?: TaskExecutorKind;
  output_format?: TaskOutputFormat;
  deliverable_note?: string;
  deliverable_asset_id?: string | null;
  deliverable_asset_title?: string | null;
  deliverable_link?: string | null;
  review_note?: string;
  execution_run_id?: string | null;
  progress_note?: string;
  canvas_x?: number | null;
  canvas_y?: number | null;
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
  goal_type?: GoalType;
  acceptance_criteria?: AcceptanceCriterion[];
  auto_relay_enabled?: boolean;
  owner_user_id?: string;
  due_at?: string | null;
  status?: GoalStatus;
  origin_id?: string | null;
}

export interface GoalUpdatePayload {
  title?: string;
  description?: string;
  goal_type?: GoalType;
  acceptance_criteria?: AcceptanceCriterion[];
  auto_relay_enabled?: boolean;
  owner_user_id?: string;
  due_at?: string | null;
  status?: GoalStatus;
}

export interface TaskCreatePayload {
  title: string;
  description?: string;
  /** 兼容字段：首位负责人；新代码请传 assignee_user_ids。 */
  assignee_user_id?: string | null;
  /** 多负责人（按顺序，首位同步为 assignee_user_id；最多 20 人，由 Kernel 校验）。 */
  assignee_user_ids?: string[];
  status?: TaskStatus;
  priority?: TaskPriority;
  due_at?: string | null;
  kanban_order?: number;
  step_code?: string | null;
  skill_package_id?: string | null;
  executor_kind?: TaskExecutorKind;
  output_format?: TaskOutputFormat;
  source_kind?: TaskSourceKind;
  origin_id?: string | null;
  parent_asset_id?: string | null;
}

export interface TaskUpdatePayload {
  title?: string;
  description?: string;
  /** 兼容字段：单个负责人；新代码请传 assignee_user_ids（空数组表示清空负责人）。 */
  assignee_user_id?: string | null;
  assignee_user_ids?: string[];
  status?: TaskStatus;
  priority?: TaskPriority;
  due_at?: string | null;
  kanban_order?: number;
  step_code?: string | null;
  skill_package_id?: string | null;
  executor_kind?: TaskExecutorKind;
  output_format?: TaskOutputFormat;
  deliverable_note?: string;
  deliverable_asset_id?: string | null;
  deliverable_link?: string | null;
  execution_run_id?: string | null;
  progress_note?: string;
  canvas_x?: number | null;
  canvas_y?: number | null;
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
  department_id?: string | null;
}

export interface CollabToolItem {
  name: string;
  label: string;
  risk: "read" | "write" | "high_risk";
  allowed: boolean;
  reason?: string;
}

export interface CollabToolsResponse {
  drawer_id: string;
  privacy_mode: string;
  capabilities: string[];
  tool_count: number;
  tools: CollabToolItem[];
}

export interface TeamProgressTask {
  id: string;
  goal_id: string;
  goal_title: string;
  step_code?: string | null;
  title: string;
  status: TaskStatus;
  priority: TaskPriority;
  due_at: string | null;
  overdue: boolean;
  skill_package_id?: string | null;
  skill_name?: string | null;
  executor_kind?: TaskExecutorKind;
  output_format?: TaskOutputFormat;
  execution_run_id?: string | null;
  deliverable_asset_id?: string | null;
  progress_note?: string;
  blocked_by_titles: string[];
}

export interface TaskDeliverableSubmitPayload {
  deliverable_note?: string;
  deliverable_asset_id?: string | null;
  deliverable_link?: string | null;
  keep_status?: boolean;
}

export interface TaskReviewPayload {
  action: TaskReviewAction;
  note?: string;
}

export interface TaskReviewResponse {
  task: CollabTask;
  unblocked_task_ids: string[];
  auto_triggered_run_ids: string[];
}

export interface TaskAiRunPayload {
  prompt?: string;
  output_format?: TaskOutputFormat;
}

export interface TaskAiRunResponse {
  task: CollabTask;
  run_id: string;
  status: string;
}

export interface GoalBatchRunResponse {
  goal_id: string;
  started: Array<{ task_id: string; title: string; run_id: string; status: string }>;
  skipped: Array<{ task_id: string; title: string; reason: string }>;
}

export interface FlowTemplateStep {
  step_code?: string | null;
  title: string;
  description?: string;
  executor_kind?: TaskExecutorKind;
  output_format?: TaskOutputFormat;
  depends_on_steps?: string[];
}

export interface CollabFlowTemplate {
  id: string;
  tenant_id: string;
  drawer_id: string;
  name: string;
  note: string;
  deliverable_shape: string;
  task_steps: FlowTemplateStep[];
  kickoff_prompt: string;
  acceptance_checklist: string[];
  origin: FlowTemplateOrigin;
  usage_count: number;
  created_by_user_id: string;
  created_at: string;
  updated_at: string;
}

export interface FlowTemplateCreatePayload {
  name: string;
  note?: string;
  deliverable_shape?: string;
  task_steps?: FlowTemplateStep[];
  kickoff_prompt?: string;
  acceptance_checklist?: string[];
  source_goal_id?: string;
}

export interface FlowTemplateApplyPayload {
  title?: string;
  description?: string;
  auto_relay_enabled?: boolean;
  acceptance_checklist?: string[];
  task_steps?: FlowTemplateStep[];
}

export interface TeamProgressMember {
  user_id: string;
  username: string;
  display_name: string;
  department_id?: string | null;
  counts: Record<string, number>;
  overdue_count: number;
  tasks: TeamProgressTask[];
}

export interface TeamProgressResponse {
  drawer_id: string;
  drawer_name: string;
  members: TeamProgressMember[];
  unassigned_tasks: TeamProgressTask[];
  total_tasks: number;
  done_tasks: number;
}

/* ---------- 客户端接口 ---------- */
export interface CollabTasksClient {
  listMembers(): Promise<CollabUserOption[]>;
  listTools(): Promise<CollabToolsResponse>;
  getTeamProgress(): Promise<TeamProgressResponse>;
  listGoals(): Promise<CollabGoal[]>;
  createGoal(payload: GoalCreatePayload): Promise<CollabGoal>;
  updateGoal(goalId: string, payload: GoalUpdatePayload): Promise<CollabGoal>;
  getGraph(goalId: string): Promise<GoalGraph>;
  createTask(goalId: string, payload: TaskCreatePayload): Promise<CollabTask>;
  updateTask(taskId: string, payload: TaskUpdatePayload): Promise<CollabTask>;
  deleteTask(taskId: string): Promise<void>;
  addEdge(goalId: string, payload: EdgeCreatePayload): Promise<TaskEdge>;
  deleteEdge(edgeId: string): Promise<void>;
  submitTaskDeliverable(taskId: string, payload: TaskDeliverableSubmitPayload): Promise<CollabTask>;
  reviewTask(taskId: string, payload: TaskReviewPayload): Promise<TaskReviewResponse>;
  triggerTaskAiRun(taskId: string, payload?: TaskAiRunPayload): Promise<TaskAiRunResponse>;
  triggerGoalBatchAiRun(goalId: string): Promise<GoalBatchRunResponse>;
  listTemplates(): Promise<CollabFlowTemplate[]>;
  createTemplate(payload: FlowTemplateCreatePayload): Promise<CollabFlowTemplate>;
  updateTemplate(templateId: string, payload: Partial<FlowTemplateCreatePayload>): Promise<CollabFlowTemplate>;
  deleteTemplate(templateId: string): Promise<void>;
  applyTemplate(templateId: string, payload?: FlowTemplateApplyPayload): Promise<GoalGraph>;
  listProposals(): Promise<PlanChangeProposal[]>;
  createProposal(payload: ProposalCreatePayload): Promise<PlanChangeProposal>;
  decideProposal(proposalId: string, payload: ProposalDecisionPayload): Promise<PlanChangeProposal>;
}

export interface CollabTasksClientOptions {
  token: string | null;
  drawerId: string;
  fetchImpl?: typeof fetch;
  baseUrl?: string;
}

const MAX_TASK_ASSIGNEES = 20;

/** 提交前把负责人列表去重、去空并限制在 Kernel 允许的上限内（保持顺序，首位即主负责人）。 */
export function normalizeAssigneeIds(ids: ReadonlyArray<string | null | undefined> | null | undefined): string[] {
  if (!Array.isArray(ids)) return [];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const raw of ids) {
    if (typeof raw !== "string") continue;
    const id = raw.trim();
    if (!id || seen.has(id)) continue;
    seen.add(id);
    out.push(id);
    if (out.length >= MAX_TASK_ASSIGNEES) break;
  }
  return out;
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
          ? "无效的协作空间 ID：请从工作台左侧「协作办公」进入对应协作空间。"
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
  const text = await resp.text();
  if (!text.trim()) return undefined as T;
  return JSON.parse(text) as T;
}

function withNormalizedAssignees<T extends { assignee_user_ids?: string[]; assignee_user_id?: string | null }>(payload: T): T {
  if (!payload || payload.assignee_user_ids === undefined) return payload;
  const ids = normalizeAssigneeIds(payload.assignee_user_ids);
  // 首位负责人同步回兼容字段，避免调用方传了 assignee_user_ids 却残留旧 assignee_user_id 造成歧义。
  return { ...payload, assignee_user_ids: ids, assignee_user_id: ids[0] ?? null };
}

export function createCollabTasksApi(options: CollabTasksClientOptions): CollabTasksClient {
  const base = `${options.baseUrl ?? API_BASE}/drawers/${enc(options.drawerId)}/collab`;
  const request = <T>(method: string, path: string, body?: unknown): Promise<T> =>
    httpRequest<T>(options.fetchImpl ?? fetch, options.token, `${base}${path}`, method, body);

  return {
    listMembers: () => request<CollabUserOption[]>("GET", "/members"),
    listTools: () => request<CollabToolsResponse>("GET", "/tools"),
    getTeamProgress: () => request<TeamProgressResponse>("GET", "/team-progress"),
    listGoals: () => request<CollabGoal[]>("GET", "/goals"),
    createGoal: (payload) => request<CollabGoal>("POST", "/goals", payload),
    updateGoal: (goalId, payload) => request<CollabGoal>("PATCH", `/goals/${enc(goalId)}`, payload),
    getGraph: (goalId) => request<GoalGraph>("GET", `/goals/${enc(goalId)}/graph`),
    createTask: (goalId, payload) => request<CollabTask>("POST", `/goals/${enc(goalId)}/tasks`, withNormalizedAssignees(payload)),
    updateTask: (taskId, payload) => request<CollabTask>("PATCH", `/tasks/${enc(taskId)}`, withNormalizedAssignees(payload)),
    deleteTask: (taskId) => request<void>("DELETE", `/tasks/${enc(taskId)}`),
    addEdge: (goalId, payload) => request<TaskEdge>("POST", `/goals/${enc(goalId)}/edges`, payload),
    deleteEdge: (edgeId) => request<void>("DELETE", `/edges/${enc(edgeId)}`),
    submitTaskDeliverable: (taskId, payload) =>
      request<CollabTask>("POST", `/tasks/${enc(taskId)}/submit-deliverable`, payload),
    reviewTask: (taskId, payload) =>
      request<TaskReviewResponse>("POST", `/tasks/${enc(taskId)}/review`, payload),
    triggerTaskAiRun: (taskId, payload = {}) =>
      request<TaskAiRunResponse>("POST", `/tasks/${enc(taskId)}/ai-run`, payload),
    triggerGoalBatchAiRun: (goalId) =>
      request<GoalBatchRunResponse>("POST", `/goals/${enc(goalId)}/ai-run-ready`),
    listTemplates: () => request<CollabFlowTemplate[]>("GET", "/templates"),
    createTemplate: (payload) => request<CollabFlowTemplate>("POST", "/templates", payload),
    updateTemplate: (templateId, payload) =>
      request<CollabFlowTemplate>("PATCH", `/templates/${enc(templateId)}`, payload),
    deleteTemplate: (templateId) => request<void>("DELETE", `/templates/${enc(templateId)}`),
    applyTemplate: (templateId, payload = {}) =>
      request<GoalGraph>("POST", `/templates/${enc(templateId)}/apply`, payload),
    listProposals: () => request<PlanChangeProposal[]>("GET", "/proposals"),
    createProposal: (payload) => request<PlanChangeProposal>("POST", "/proposals", payload),
    decideProposal: (proposalId, payload) =>
      request<PlanChangeProposal>("POST", `/proposals/${enc(proposalId)}/decide`, payload),
  };
}
