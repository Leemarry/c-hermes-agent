/**
 * AI 执行进度状态机（纯函数，不依赖 React / DOM）。
 * 消费 01-contracts-spec.md 第 4.2 节 SSE 事件信封，输出：运行状态、分步状态、
 * 执行过程日志、delivery_check 交付自检项、报告引用，以及横向时间瀑布条布局。
 */

export const EVIDENCE_TIERS = ["verified", "derived", "inferred", "unknown"] as const;
export type EvidenceTier = (typeof EVIDENCE_TIERS)[number];

export const RUN_EVENT_TYPES = [
  "run_started",
  "step_started",
  "step_completed",
  "tool_call",
  "awaiting_approval",
  "delivery_check",
  "queue_updated",
  "report_ready",
  "run_finished",
  "run_failed",
] as const;
export type RunEventType = (typeof RUN_EVENT_TYPES)[number];

export type RunStatus = "idle" | "running" | "waiting" | "done" | "failed";
export type StepStatus = "running" | "done" | "waiting" | "failed";

export interface EvidenceTierMeta {
  id: EvidenceTier;
  label: string;
  hint: string;
}

const TIER_META: Record<EvidenceTier, EvidenceTierMeta> = {
  verified: { id: "verified", label: "原文", hint: "原文 / 工具直读证据" },
  derived: { id: "derived", label: "推导", hint: "确定性计算推导" },
  inferred: { id: "inferred", label: "推断", hint: "合理推断" },
  unknown: { id: "unknown", label: "未知", hint: "未查到 / 缺证据" },
};

export function isEvidenceTier(value: unknown): value is EvidenceTier {
  return typeof value === "string" && (EVIDENCE_TIERS as readonly string[]).includes(value);
}
export function evidenceTierMeta(tier: string | null | undefined): EvidenceTierMeta {
  return isEvidenceTier(tier) ? TIER_META[tier] : TIER_META.unknown;
}
export function evidenceTierLabel(tier: string | null | undefined): string {
  return evidenceTierMeta(tier).label;
}
export function isRunEventType(value: unknown): value is RunEventType {
  return typeof value === "string" && (RUN_EVENT_TYPES as readonly string[]).includes(value);
}

/** 01-contracts-spec.md §4.2 SSE 事件信封（payload 为自由对象，按事件类型取字段）。 */
export interface RunEvent {
  event_id: string;
  run_id: string;
  thread_id: string;
  seq: number;
  type: RunEventType;
  ts: string;
  step_id?: string | null;
  step_label?: string | null;
  duration_ms?: number | null;
  status?: string | null;
  evidence_tier?: string | null;
  payload?: Record<string, unknown> | null;
}

export interface RunStep {
  stepId: string;
  label: string;
  status: StepStatus;
  startedAtMs: number | null;
  endedAtMs: number | null;
  durationMs: number | null;
  evidenceTier: EvidenceTier | null;
  toolCount: number;
}

export interface RunLogEntry {
  id: string;
  kind: "tool_call" | "awaiting_approval" | "delivery_check" | "report_ready" | "run_failed";
  tsMs: number;
  stepId: string | null;
  stepLabel: string | null;
  title: string;
  detail: string;
  evidenceTier: EvidenceTier | null;
  status: string | null;
}

export interface DeliveryCheckItem {
  id: string;
  label: string;
  passed: boolean | null;
  detail: string;
  evidenceTier: EvidenceTier | null;
}

export interface RunReportRef {
  assetId: string | null;
  title: string;
  runId: string;
}

export interface RunToolItem {
  name: string;
  label: string;
  risk: string;
  allowed: boolean;
  reason?: string;
}

export interface RunToolsReadyState {
  toolCount: number;
  tools: RunToolItem[];
  privacyMode: string;
  permissionTier: string;
}

export interface RunUsageState {
  tokensIn: number;
  tokensOut: number;
  totalTokens: number;
  costCents: number | null;
}

export interface RunActionGateState {
  gateId: string;
  actionType: string;
  title: string;
  summary: string;
  targetLabel: string;
  riskLevel: string;
  expiresAt: string | null;
  status: string;
  executed?: boolean;
}

export interface RunProgressState {
  runId: string;
  threadId: string;
  status: RunStatus;
  attemptNumber: number;
  hostingTier: string;
  startedAtMs: number | null;
  endedAtMs: number | null;
  lastEventTsMs: number | null;
  lastSeq: number;
  seenEventIds: Record<string, true>;
  steps: RunStep[];
  logs: RunLogEntry[];
  deliveryChecks: DeliveryCheckItem[];
  pendingApproval: { proposalId: string | null; summary: string } | null;
  pendingActionGate: RunActionGateState | null;
  toolsReady: RunToolsReadyState | null;
  usage: RunUsageState | null;
  steeringCount: number;
  report: RunReportRef | null;
  queuedCount: number | null;
  errorMessage: string | null;
}

export function emptyRunProgress(runId = "", threadId = ""): RunProgressState {
  return {
    runId,
    threadId,
    status: "idle",
    attemptNumber: 1,
    hostingTier: "cloud_confirm",
    startedAtMs: null,
    endedAtMs: null,
    lastEventTsMs: null,
    lastSeq: 0,
    seenEventIds: {},
    steps: [],
    logs: [],
    deliveryChecks: [],
    pendingApproval: null,
    pendingActionGate: null,
    toolsReady: null,
    usage: null,
    steeringCount: 0,
    report: null,
    queuedCount: null,
    errorMessage: null,
  };
}

function parseUsagePayload(raw: unknown): RunUsageState | null {
  const obj = asRecord(raw);
  const tokensIn = asNumber(obj.tokens_in);
  const tokensOut = asNumber(obj.tokens_out);
  const total = asNumber(obj.total_tokens);
  if (tokensIn === null && tokensOut === null && total === null) return null;
  const tin = Math.max(0, Math.round(tokensIn ?? 0));
  const tout = Math.max(0, Math.round(tokensOut ?? 0));
  const cost = asNumber(obj.cost_cents);
  return {
    tokensIn: tin,
    tokensOut: tout,
    totalTokens: Math.max(0, Math.round(total ?? tin + tout)),
    costCents: cost !== null ? cost : null,
  };
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}
function asString(value: unknown): string {
  return typeof value === "string" ? value : "";
}
function asNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}
function parseTsMs(ts: unknown): number | null {
  if (typeof ts !== "string" || !ts) return null;
  const ms = Date.parse(ts);
  return Number.isFinite(ms) ? ms : null;
}
function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.max(0, Math.min(1, value));
}
function excerpt(text: string, max = 160): string {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length > max ? `${flat.slice(0, max)}…` : flat;
}

/** 校验并规整一条原始 SSE JSON；非契约事件（未知类型 / 缺 type）返回 null。 */
export function normalizeRunEvent(raw: unknown): RunEvent | null {
  const obj = asRecord(raw);
  if (!isRunEventType(obj.type)) return null;
  const seq = asNumber(obj.seq) ?? 0;
  const runId = asString(obj.run_id);
  const eventId = asString(obj.event_id) || `${runId || "run"}:${seq}:${obj.type}`;
  return {
    event_id: eventId,
    run_id: runId,
    thread_id: asString(obj.thread_id),
    seq,
    type: obj.type,
    ts: asString(obj.ts),
    step_id: asString(obj.step_id) || null,
    step_label: asString(obj.step_label) || null,
    duration_ms: asNumber(obj.duration_ms),
    status: asString(obj.status) || null,
    evidence_tier: asString(obj.evidence_tier) || null,
    payload: asRecord(obj.payload),
  };
}

function checkPassed(raw: Record<string, unknown>): boolean | null {
  if (typeof raw.passed === "boolean") return raw.passed;
  if (typeof raw.ok === "boolean") return raw.ok;
  const status = asString(raw.status).toLowerCase();
  if (["passed", "pass", "ok", "done", "success", "completed"].includes(status)) return true;
  if (["failed", "fail", "error", "blocked"].includes(status)) return false;
  return null;
}

/** 解析 delivery_check 事件里的检查项：支持 payload.checks / payload.items 列表或单个检查对象。 */
export function parseDeliveryChecks(payload: Record<string, unknown>): DeliveryCheckItem[] {
  const list = Array.isArray(payload.checks) ? payload.checks : Array.isArray(payload.items) ? payload.items : null;
  const rows: unknown[] = list ?? (payload.label || payload.name || payload.title ? [payload] : []);
  return rows.map((raw, index) => {
    const row = asRecord(raw);
    const tierRaw = asString(row.evidence_tier) || asString(row.evidenceTier);
    return {
      id: asString(row.id) || asString(row.key) || `check-${index + 1}`,
      label: asString(row.label) || asString(row.name) || asString(row.title) || `检查项 ${index + 1}`,
      passed: checkPassed(row),
      detail: asString(row.detail) || asString(row.note) || asString(row.message),
      evidenceTier: isEvidenceTier(tierRaw) ? tierRaw : null,
    };
  });
}

function patchStep(steps: RunStep[], stepId: string, label: string, mutate: (step: RunStep) => RunStep): RunStep[] {
  const index = steps.findIndex((step) => step.stepId === stepId);
  if (index === -1) {
    return [...steps, mutate({ stepId, label: label || stepId, status: "running", startedAtMs: null, endedAtMs: null, durationMs: null, evidenceTier: null, toolCount: 0 })];
  }
  const next = steps.slice();
  next[index] = mutate({ ...steps[index] });
  return next;
}

/**
 * 状态归约：纯函数，重复 event_id 或 seq 回退（SSE 断线重放）的事件会被幂等忽略。
 */
export function applyRunEvent(state: RunProgressState, event: RunEvent): RunProgressState {
  const eventId = event.event_id || `${event.run_id || "run"}:${event.seq}:${event.type}`;
  if (state.seenEventIds[eventId]) return state;
  const seq = Number.isFinite(event.seq) ? event.seq : 0;
  if (seq > 0 && seq <= state.lastSeq) return state;
  const tsMs = parseTsMs(event.ts) ?? state.lastEventTsMs ?? 0;
  const payload = asRecord(event.payload);
  const tier = isEvidenceTier(event.evidence_tier) ? event.evidence_tier : null;
  const base: RunProgressState = {
    ...state,
    runId: event.run_id || state.runId,
    threadId: event.thread_id || state.threadId,
    lastSeq: Math.max(state.lastSeq, seq),
    lastEventTsMs: tsMs,
    seenEventIds: { ...state.seenEventIds, [eventId]: true },
  };
  const addLog = (entry: RunLogEntry): RunLogEntry[] => [...base.logs, entry];

  switch (event.type) {
    case "run_started": {
      const attempt = asNumber(payload.attempt_number);
      const hosting = asString(payload.hosting_tier);
      return {
        ...base,
        status: "running",
        startedAtMs: state.startedAtMs ?? tsMs,
        attemptNumber: attempt && attempt >= 1 ? Math.round(attempt) : state.attemptNumber,
        hostingTier: hosting || state.hostingTier,
      };
    }
    case "step_started": {
      const stepId = event.step_id || `step_${seq || base.steps.length + 1}`;
      // 审批恢复后继续执行：把上一轮处于「等待中」的步骤收口为已完成，避免瀑布条永久停留在等待态。
      const settled = base.steps.map((step) =>
        step.status === "waiting" && step.stepId !== stepId
          ? { ...step, status: "done" as StepStatus, endedAtMs: tsMs, durationMs: step.durationMs ?? (step.startedAtMs !== null ? Math.max(0, tsMs - step.startedAtMs) : null) }
          : step,
      );
      const steps = patchStep(settled, stepId, event.step_label || "", (step) => ({
        ...step,
        label: event.step_label || step.label,
        status: "running",
        startedAtMs: step.startedAtMs ?? tsMs,
        endedAtMs: null,
      }));
      return { ...base, status: base.status === "done" || base.status === "failed" ? base.status : "running", steps, pendingApproval: null };
    }
    case "step_completed": {
      const stepId = event.step_id || `step_${seq || base.steps.length + 1}`;
      const failed = event.status === "failed";
      const waiting = event.status === "waiting";
      const explicitDuration = event.duration_ms !== null && event.duration_ms !== undefined && event.duration_ms >= 0 ? event.duration_ms : null;
      let durationMs: number | null = explicitDuration;
      const steps = patchStep(base.steps, stepId, event.step_label || "", (step) => {
        const startedAtMs = step.startedAtMs ?? (durationMs !== null ? Math.max(0, tsMs - durationMs) : tsMs);
        if (waiting) {
          // 等待确认不在这里写死耗时：瀑布条以当前时间实时拉长，等恢复执行（step_started）再收口。
          return {
            ...step,
            label: event.step_label || step.label,
            status: "waiting",
            startedAtMs,
            endedAtMs: null,
            durationMs,
            evidenceTier: tier ?? step.evidenceTier,
          };
        }
        if (durationMs === null) durationMs = Math.max(0, tsMs - startedAtMs);
        return {
          ...step,
          label: event.step_label || step.label,
          status: failed ? "failed" : "done",
          startedAtMs,
          endedAtMs: tsMs,
          durationMs,
          evidenceTier: tier ?? step.evidenceTier,
        };
      });
      const nextUsage = parseUsagePayload(payload.usage) ?? base.usage;
      return { ...base, steps, status: waiting ? "waiting" : base.status, usage: nextUsage };
    }
    case "tool_call": {
      const stepId = event.step_id || null;
      const step = stepId ? base.steps.find((item) => item.stepId === stepId) : [...base.steps].reverse().find((item) => item.status === "running") || base.steps[base.steps.length - 1];
      const kind = asString(payload.kind);
      let nextToolsReady = base.toolsReady;
      let nextActionGate = base.pendingActionGate;
      if (kind === "tools_ready") {
        const rawTools = Array.isArray(payload.tools) ? payload.tools : [];
        const tools: RunToolItem[] = rawTools.map((raw) => {
          const item = asRecord(raw);
          return {
            name: asString(item.name),
            label: asString(item.label) || asString(item.name),
            risk: asString(item.risk) || "read",
            allowed: item.allowed !== false,
            reason: asString(item.reason) || undefined,
          };
        }).filter((item) => Boolean(item.name));
        nextToolsReady = {
          toolCount: Math.max(0, Math.round(asNumber(payload.tool_count) ?? tools.length)),
          tools,
          privacyMode: asString(payload.privacy_mode) || "unknown",
          permissionTier: asString(payload.permission_tier) || "ask_before_write",
        };
      } else if (kind === "action_gate_resolved" && base.pendingActionGate) {
        const act = asString(payload.action);
        nextActionGate = {
          ...base.pendingActionGate,
          status: act === "approve" ? "approved" : "rejected",
          executed: Boolean(payload.executed),
        };
      }
      const toolName = asString(payload.tool_name) || asString(payload.name) || asString(payload.tool) || "工具调用";
      const rawDetail = asString(payload.summary) || asString(payload.detail) || asString(payload.message) || (payload.args !== undefined ? JSON.stringify(payload.args) : "");
      const detail = excerpt(rawDetail);
      const log: RunLogEntry = {
        id: eventId,
        kind: "tool_call",
        tsMs,
        stepId: step?.stepId ?? stepId,
        stepLabel: step?.label ?? event.step_label ?? null,
        title: toolName,
        detail,
        evidenceTier: tier ?? (isEvidenceTier(payload.evidence_tier) ? payload.evidence_tier : null),
        status: event.status ?? null,
      };
      const steps = step ? patchStep(base.steps, step.stepId, step.label, (item) => ({ ...item, toolCount: item.toolCount + 1 })) : base.steps;
      return { ...base, steps, logs: addLog(log), toolsReady: nextToolsReady, pendingActionGate: nextActionGate };
    }
    case "awaiting_approval": {
      const summary = asString(payload.summary) || event.step_label || "计划变更待确认";
      const gateKind = asString(payload.gate_kind);
      const isActionGate = gateKind === "external_action" && Boolean(asString(payload.gate_id));
      const proposalId = asString(payload.proposal_id) || asString(payload.proposalId) || null;
      const stepId = event.step_id || (isActionGate ? "step_await_action_gate" : "step_awaiting_approval");
      const steps = patchStep(base.steps, stepId, event.step_label || "等待确认", (step) => ({
        ...step,
        label: event.step_label || step.label || "等待确认",
        status: "waiting",
        startedAtMs: step.startedAtMs ?? tsMs,
      }));
      const nextUsage = parseUsagePayload(payload.usage) ?? base.usage;
      const nextActionGate: RunActionGateState | null = isActionGate
        ? {
            gateId: asString(payload.gate_id),
            actionType: asString(payload.action_type) || "space_chat_broadcast",
            title: asString(payload.title) || "高危外部动作确认",
            summary,
            targetLabel: asString(payload.target_label) || "当前协作空间",
            riskLevel: asString(payload.risk_level) || "high",
            expiresAt: asString(payload.expires_at) || null,
            status: "pending",
          }
        : base.pendingActionGate;
      return {
        ...base,
        status: "waiting",
        steps,
        usage: nextUsage,
        pendingApproval: isActionGate ? null : { proposalId, summary },
        pendingActionGate: nextActionGate,
        logs: addLog({ id: eventId, kind: "awaiting_approval", tsMs, stepId, stepLabel: event.step_label || "等待确认", title: isActionGate ? "等待高危动作确认" : "等待确认", detail: excerpt(summary), evidenceTier: tier, status: "waiting" }),
      };
    }
    case "delivery_check": {
      const checks = parseDeliveryChecks(payload);
      // 兼容两种发法：一个事件带 checks[] 全量列表，或每个检查项发一条单对象事件 —— 逐项合并而不是整体覆盖。
      const keyOf = (item: DeliveryCheckItem) => (/^check-\d+$/.test(item.id) ? `label:${item.label}` : `id:${item.id}`);
      const merged = base.deliveryChecks.slice();
      for (const check of checks) {
        const index = merged.findIndex((item) => keyOf(item) === keyOf(check));
        if (index >= 0) merged[index] = check;
        else merged.push(check);
      }
      const passed = merged.filter((item) => item.passed === true).length;
      const failed = merged.filter((item) => item.passed === false).length;
      return {
        ...base,
        deliveryChecks: checks.length > 0 ? merged : base.deliveryChecks,
        logs: addLog({
          id: eventId,
          kind: "delivery_check",
          tsMs,
          stepId: event.step_id ?? null,
          stepLabel: event.step_label ?? "交付自检",
          title: "交付自检",
          detail: checks.length > 0 ? `${passed} 项通过 · ${failed} 项未通过 · 共 ${merged.length} 项` : excerpt(asString(payload.summary) || "交付自检已完成"),
          evidenceTier: tier,
          status: event.status ?? null,
        }),
      };
    }
    case "queue_updated": {
      const count = asNumber(payload.queued_count) ?? asNumber(payload.count) ?? asNumber(payload.queued);
      const steered = asString(payload.action) === "steering_injected" ? Math.max(1, Math.round(asNumber(payload.count) ?? 1)) : 0;
      return { ...base, queuedCount: count ?? base.queuedCount, steeringCount: base.steeringCount + steered };
    }
    case "report_ready": {
      const assetId = asString(payload.report_asset_id) || asString(payload.asset_id) || null;
      const title = asString(payload.title) || "单页 HTML 报告";
      return {
        ...base,
        report: { assetId, title, runId: base.runId },
        logs: addLog({ id: eventId, kind: "report_ready", tsMs, stepId: event.step_id ?? null, stepLabel: event.step_label ?? null, title: "报告已生成", detail: title, evidenceTier: tier, status: event.status ?? null }),
      };
    }
    case "run_finished": {
      const steps = base.steps.map((step) =>
        step.status === "running" || step.status === "waiting"
          ? { ...step, status: "done" as StepStatus, endedAtMs: step.endedAtMs ?? tsMs, durationMs: step.durationMs ?? (step.startedAtMs !== null ? Math.max(0, tsMs - step.startedAtMs) : null) }
          : step,
      );
      const nextUsage = parseUsagePayload(payload.usage) ?? base.usage;
      // 失败是终态：迟到的 run_finished 不能把「执行失败」洗成「已完成」。
      if (base.status === "failed") return { ...base, steps, usage: nextUsage };
      return { ...base, status: "done", endedAtMs: tsMs, pendingApproval: null, steps, usage: nextUsage };
    }
    case "run_failed": {
      const message = asString(payload.error) || asString(payload.message) || event.step_label || "执行失败";
      const steps = base.steps.map((step) =>
        step.status === "running" || step.status === "waiting"
          ? { ...step, status: "failed" as StepStatus, endedAtMs: step.endedAtMs ?? tsMs, durationMs: step.durationMs ?? (step.startedAtMs !== null ? Math.max(0, tsMs - step.startedAtMs) : null) }
          : step,
      );
      const nextUsage = parseUsagePayload(payload.usage) ?? base.usage;
      return {
        ...base,
        status: "failed",
        endedAtMs: tsMs,
        pendingApproval: null,
        steps,
        usage: nextUsage,
        errorMessage: excerpt(message, 240),
        logs: addLog({ id: eventId, kind: "run_failed", tsMs, stepId: event.step_id ?? null, stepLabel: event.step_label ?? null, title: "执行失败", detail: excerpt(message, 240), evidenceTier: tier, status: "failed" }),
      };
    }
    default:
      return base;
  }
}

export function reduceRunEvents(events: readonly (RunEvent | null | undefined)[], runId = "", threadId = ""): RunProgressState {
  return events.reduce<RunProgressState>((state, event) => (event ? applyRunEvent(state, event) : state), emptyRunProgress(runId, threadId));
}

/** 断线重连的 Last-Event-ID：只沿用同一个 run 已收到的最大 seq，换 run 必须从 0 开始，不能带旧 run 的 seq。 */
export function resumeLastSeqForRun(state: { runId: string; lastSeq: number }, runId: string): number {
  return state.runId === runId ? state.lastSeq : 0;
}

/* 状态文案 ------------------------------------------------------------------ */

const RUN_STATUS_META: Record<RunStatus, { label: string; tone: "gray" | "blue" | "amber" | "green" | "red" }> = {
  idle: { label: "待开始", tone: "gray" },
  running: { label: "执行中", tone: "blue" },
  waiting: { label: "等待确认", tone: "amber" },
  done: { label: "已完成", tone: "green" },
  failed: { label: "执行失败", tone: "red" },
};
export function runStatusMeta(status: RunStatus | string): { label: string; tone: "gray" | "blue" | "amber" | "green" | "red" } {
  return RUN_STATUS_META[status as RunStatus] ?? RUN_STATUS_META.idle;
}
export function stepStatusLabel(status: StepStatus | string): string {
  if (status === "done") return "已完成";
  if (status === "running") return "进行中";
  if (status === "waiting") return "等待中";
  if (status === "failed") return "失败";
  return "待开始";
}

export interface RunSummary {
  total: number;
  done: number;
  failed: number;
  running: number;
  waiting: number;
  progressPct: number;
}
export function summarizeRun(state: RunProgressState): RunSummary {
  const done = state.steps.filter((step) => step.status === "done").length;
  const failed = state.steps.filter((step) => step.status === "failed").length;
  const running = state.steps.filter((step) => step.status === "running").length;
  const waiting = state.steps.filter((step) => step.status === "waiting").length;
  const total = state.steps.length;
  const progressPct = total > 0 ? Math.round(((done + failed) / total) * 100) : state.status === "done" ? 100 : 0;
  return { total, done, failed, running, waiting, progressPct };
}

/* 瀑布流布局 ---------------------------------------------------------------- */

export interface WaterfallBar {
  stepId: string;
  label: string;
  status: StepStatus;
  offsetMs: number;
  durationMs: number;
  offsetRatio: number;
  widthRatio: number;
  running: boolean;
  slowest: boolean;
  evidenceTier: EvidenceTier | null;
  toolCount: number;
}

export interface WaterfallLayout {
  bars: WaterfallBar[];
  runStartedAtMs: number | null;
  totalMs: number;
  slowestStepId: string | null;
  ticks: Array<{ ratio: number; label: string }>;
}

/** 耗时格式：840ms / 1.2s / 1分5秒；非法值返回 —。 */
export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms) || ms < 0) return "—";
  if (ms < 1000) return `${Math.round(ms)}ms`;
  if (ms < 60000) return `${(ms / 1000).toFixed(1)}s`;
  const totalSec = Math.round(ms / 1000);
  const minutes = Math.floor(totalSec / 60);
  const seconds = totalSec % 60;
  return seconds === 0 ? `${minutes}分` : `${minutes}分${seconds}秒`;
}

export function shortId(id: string | null | undefined, length = 10): string {
  if (!id) return "";
  return id.length <= length ? id : `${id.slice(0, length)}…`;
}

/**
 * 把步骤按起始偏移与 duration_ms 对齐到同一条横向时间轴：
 * - offsetRatio = (startedAt - runStart) / totalMs；widthRatio = duration / totalMs；
 * - 进行中 / 等待中的步骤以 nowMs 作为临时结束时间（不参与「最慢」评比）；
 * - totalMs ≤ 0 时（单步瞬时完成）宽比记 1、否则记 0，保证不出现 NaN。
 */
export function buildWaterfall(
  steps: readonly RunStep[],
  options: { runStartedAtMs?: number | null; nowMs?: number | null } = {},
): WaterfallLayout {
  const placed = steps.filter((step) => step.startedAtMs !== null);
  if (placed.length === 0) return { bars: [], runStartedAtMs: options.runStartedAtMs ?? null, totalMs: 0, slowestStepId: null, ticks: [] };
  const runStartedAtMs = options.runStartedAtMs ?? Math.min(...placed.map((step) => step.startedAtMs as number));
  const nowMs = options.nowMs ?? null;
  interface Measured { step: RunStep; start: number; end: number; duration: number; live: boolean; }
  const measured: Measured[] = placed.map((step) => {
    const start = Math.max(step.startedAtMs as number, runStartedAtMs);
    const live = step.endedAtMs === null && step.durationMs === null;
    const rawEnd = step.endedAtMs !== null ? step.endedAtMs : step.durationMs !== null ? start + step.durationMs : Math.max(nowMs ?? start, start);
    const end = Math.max(rawEnd, start);
    const duration = step.durationMs !== null && step.durationMs !== undefined ? Math.max(0, step.durationMs) : Math.max(0, end - start);
    return { step, start, end, duration, live };
  });
  const maxEnd = Math.max(...measured.map((item) => item.end));
  const totalMs = Math.max(0, maxEnd - runStartedAtMs);
  // 总时长为 0（单步或多步同刻瞬时完成）时每行条宽记满格，避免出现 0 宽不可见。
  const instantAll = totalMs <= 0;
  const ratioOf = (value: number) => (totalMs > 0 ? clamp01(value / totalMs) : 0);

  let slowestStepId: string | null = null;
  let slowestMs = -1;
  for (const item of measured) {
    if (item.live) continue;
    if (item.step.durationMs === null && item.step.endedAtMs === null) continue;
    if (item.duration > slowestMs) {
      slowestMs = item.duration;
      slowestStepId = item.step.stepId;
    }
  }
  if (slowestMs <= 0) slowestStepId = null;

  const bars: WaterfallBar[] = measured.map((item) => ({
    stepId: item.step.stepId,
    label: item.step.label || item.step.stepId,
    status: item.step.status,
    offsetMs: Math.max(0, item.start - runStartedAtMs),
    durationMs: item.duration,
    offsetRatio: ratioOf(Math.max(0, item.start - runStartedAtMs)),
    widthRatio: instantAll ? 1 : ratioOf(item.duration),
    running: item.step.status === "running" && item.live,
    slowest: item.step.stepId === slowestStepId,
    evidenceTier: item.step.evidenceTier,
    toolCount: item.step.toolCount,
  }));

  const tickRatios = [0, 0.25, 0.5, 0.75, 1];
  const ticks = totalMs > 0 ? tickRatios.map((ratio) => ({ ratio, label: formatDuration(totalMs * ratio) })) : [{ ratio: 0, label: "0ms" }];
  return { bars, runStartedAtMs, totalMs, slowestStepId, ticks };
}
