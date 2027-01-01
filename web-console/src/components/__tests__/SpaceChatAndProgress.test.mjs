/**
 * Lane D 组件与契约测试：站内轻群聊、AI 执行进度卡（瀑布流 + 四分级证据 + 交付自检）、
 * HTML 报告受限 iframe 沙箱预览卡、Web 版统一超级输入框、space-chat-api 客户端与静态边界扫描。
 * 运行：在 web-console/ 下执行 node --test src/components/__tests__/SpaceChatAndProgress.test.mjs
 */
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const ts = require("typescript");
const Module = require("node:module");

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const consoleRoot = path.resolve(__dirname, "..", "..", "..");
const srcRoot = path.join(consoleRoot, "src");

const originalResolve = Module._resolveFilename;
Module._resolveFilename = function resolve(request, parent, isMain, options) {
  const mapped = request.startsWith("@/") ? path.join(srcRoot, request.slice(2)) : request;
  return originalResolve.call(this, mapped, parent, isMain, options);
};
function compileTs(module, filename) {
  const source = fs.readFileSync(filename, "utf8");
  const output = ts.transpileModule(source, {
    fileName: filename,
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2020,
      jsx: ts.JsxEmit.ReactJSX,
      esModuleInterop: true,
    },
  }).outputText;
  module._compile(output, filename);
}
require.extensions[".ts"] = compileTs;
require.extensions[".tsx"] = compileTs;

const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

const progressLogic = require("../run-progress/runProgressLogic.ts");
const { EvidenceTag } = require("../run-progress/EvidenceTag.tsx");
const { RunProgressCard } = require("../run-progress/RunProgressCard.tsx");
const { ReportPreviewCard, REPORT_IFRAME_SANDBOX } = require("../run-progress/ReportPreviewCard.tsx");
const chatLogic = require("../space-chat/spaceChatLogic.ts");
const { SpaceChatPanel } = require("../space-chat/SpaceChatPanel.tsx");
const { ProposalRefCard } = require("../space-chat/ProposalRefCard.tsx");
const composerLogic = require("../composer/composerLogic.ts");
const { UnifiedComposer } = require("../composer/UnifiedComposer.tsx");

function render(Component, props) {
  return renderToStaticMarkup(React.createElement(Component, props));
}
function tagFor(html, ariaLabel) {
  const escaped = ariaLabel.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = new RegExp(`<button[^>]*aria-label="${escaped}"[^>]*>`).exec(html);
  return match ? match[0] : "";
}
/** 只看真正的 disabled 属性，避免误伤 Tailwind 的 disabled:* 类名。 */
function hasDisabledAttr(tag) {
  return /\sdisabled=""/.test(tag);
}
function buttonHtmlByText(html, text) {
  const matches = [...html.matchAll(/<button\b[^>]*>(?:(?!<\/button>)[\s\S])*?<\/button>/g)];
  const found = matches.find((match) => match[0].includes(text));
  return found ? found[0] : "";
}

/* ------------------------------------------------------------------------- *
 * 1. 进度状态机 runProgressLogic
 * ------------------------------------------------------------------------- */

const T0 = Date.parse("2027-01-01T01:00:00.000Z");
const iso = (offsetMs) => new Date(T0 + offsetMs).toISOString();

function makeEvent(seq, type, offsetMs, extra = {}) {
  return {
    event_id: `evt_${String(seq).padStart(2, "0")}`,
    run_id: "run_01abc",
    thread_id: "drawer:d1:goal:g1:room:r1",
    seq,
    type,
    ts: iso(offsetMs),
    step_id: null,
    step_label: null,
    duration_ms: null,
    status: null,
    evidence_tier: null,
    payload: {},
    ...extra,
  };
}

function sampleEvents() {
  return [
    makeEvent(1, "run_started", 0, { status: "running" }),
    makeEvent(2, "step_started", 0, { step_id: "step_breakdown", step_label: "拆解任务依赖", status: "running" }),
    makeEvent(3, "tool_call", 120, {
      step_id: "step_breakdown",
      step_label: "拆解任务依赖",
      payload: { tool_name: "kernel.list_tasks", summary: "读取目标下 4 个任务与 2 条依赖", evidence_tier: "verified" },
    }),
    makeEvent(4, "step_completed", 840, { step_id: "step_breakdown", step_label: "拆解任务依赖", duration_ms: 840, status: "done", evidence_tier: "verified" }),
    makeEvent(5, "step_started", 900, { step_id: "step_draft_proposal", step_label: "起草计划变更提案", status: "running" }),
    makeEvent(6, "step_completed", 2500, { step_id: "step_draft_proposal", step_label: "起草计划变更提案", duration_ms: 1600, status: "done", evidence_tier: "inferred" }),
    makeEvent(7, "awaiting_approval", 2600, {
      step_id: "step_await_approval",
      step_label: "等待确认计划变更",
      status: "waiting",
      payload: { proposal_id: "prop_1", summary: "把「验收」拆成两步并指派给李工" },
    }),
    makeEvent(8, "delivery_check", 2700, {
      status: "done",
      evidence_tier: "derived",
      payload: {
        checks: [
          { id: "c1", label: "任务数一致", passed: true, evidence_tier: "verified" },
          { id: "c2", label: "负责人均已指派", passed: false, evidence_tier: "unknown", detail: "验收步骤暂无负责人" },
        ],
      },
    }),
    makeEvent(9, "queue_updated", 2750, { payload: { queued_count: 2 } }),
    makeEvent(10, "report_ready", 2800, { status: "done", payload: { report_asset_id: "asset_report_1", title: "协作空间周报" } }),
    makeEvent(11, "run_finished", 2900, { status: "done" }),
  ];
}

test("进度状态机：10 种契约事件类型 + 四分级标签 + 规整", () => {
  assert.deepEqual([...progressLogic.RUN_EVENT_TYPES], [
    "run_started", "step_started", "step_completed", "tool_call", "awaiting_approval",
    "delivery_check", "queue_updated", "report_ready", "run_finished", "run_failed",
  ]);
  assert.deepEqual([...progressLogic.EVIDENCE_TIERS], ["verified", "derived", "inferred", "unknown"]);
  assert.equal(progressLogic.evidenceTierLabel("verified"), "原文");
  assert.equal(progressLogic.evidenceTierLabel("derived"), "推导");
  assert.equal(progressLogic.evidenceTierLabel("inferred"), "推断");
  assert.equal(progressLogic.evidenceTierLabel("unknown"), "未知");
  assert.equal(progressLogic.evidenceTierLabel("bogus"), "未知");
  assert.equal(progressLogic.evidenceTierMeta("derived").hint, "确定性计算推导");

  const normalized = progressLogic.normalizeRunEvent({ type: "run_started", run_id: "r1", seq: 3 });
  assert.equal(normalized.event_id, "r1:3:run_started");
  assert.equal(normalized.type, "run_started");
  assert.equal(progressLogic.normalizeRunEvent({ type: "unknown_kind", run_id: "r1" }), null);
  assert.equal(progressLogic.normalizeRunEvent(null), null);
  assert.equal(progressLogic.normalizeRunEvent("oops"), null);
});

test("进度状态机：归约到等待确认 / 完成，日志与交付自检齐全", () => {
  const events = sampleEvents();
  const waiting = progressLogic.reduceRunEvents(events.slice(0, 7));
  assert.equal(waiting.runId, "run_01abc");
  assert.equal(waiting.threadId, "drawer:d1:goal:g1:room:r1");
  assert.equal(waiting.status, "waiting");
  assert.deepEqual(waiting.steps.map((step) => [step.stepId, step.status, step.durationMs]), [
    ["step_breakdown", "done", 840],
    ["step_draft_proposal", "done", 1600],
    ["step_await_approval", "waiting", null],
  ]);
  assert.deepEqual(waiting.pendingApproval, { proposalId: "prop_1", summary: "把「验收」拆成两步并指派给李工" });
  assert.equal(waiting.lastSeq, 7);
  assert.equal(waiting.steps[0].toolCount, 1);
  assert.equal(waiting.steps[0].evidenceTier, "verified");
  assert.equal(waiting.logs.length, 2);
  assert.equal(waiting.logs[0].kind, "tool_call");
  assert.equal(waiting.logs[0].title, "kernel.list_tasks");
  assert.equal(waiting.logs[0].detail, "读取目标下 4 个任务与 2 条依赖");
  assert.equal(waiting.logs[0].evidenceTier, "verified");
  assert.equal(waiting.logs[1].kind, "awaiting_approval");

  const done = progressLogic.reduceRunEvents(events);
  assert.equal(done.status, "done");
  assert.equal(done.pendingApproval, null);
  assert.deepEqual(done.steps.map((step) => [step.stepId, step.status, step.durationMs]), [
    ["step_breakdown", "done", 840],
    ["step_draft_proposal", "done", 1600],
    ["step_await_approval", "done", 300],
  ]);
  assert.equal(done.deliveryChecks.length, 2);
  assert.deepEqual(done.deliveryChecks.map((c) => [c.label, c.passed, c.evidenceTier, c.detail]), [
    ["任务数一致", true, "verified", ""],
    ["负责人均已指派", false, "unknown", "验收步骤暂无负责人"],
  ]);
  assert.equal(done.queuedCount, 2);
  assert.deepEqual(done.report, { assetId: "asset_report_1", title: "协作空间周报", runId: "run_01abc" });
  assert.deepEqual(done.logs.map((log) => log.kind), ["tool_call", "awaiting_approval", "delivery_check", "report_ready"]);
  const summary = progressLogic.summarizeRun(done);
  assert.deepEqual(summary, { total: 3, done: 3, failed: 0, running: 0, waiting: 0, progressPct: 100 });
  assert.deepEqual(progressLogic.runStatusMeta("done").label, "已完成");
  assert.equal(progressLogic.runStatusMeta("waiting").label, "等待确认");
  assert.equal(progressLogic.stepStatusLabel("waiting"), "等待中");
});

test("进度状态机：重复 event_id / 回退 seq 幂等忽略（断线重放）", () => {
  const events = sampleEvents();
  const done = progressLogic.reduceRunEvents(events);
  assert.equal(progressLogic.applyRunEvent(done, events[0]), done, "同 event_id 必须原样返回");
  const replayWithNewId = { ...events[3], event_id: "evt_replay", seq: 4 };
  assert.equal(progressLogic.applyRunEvent(done, replayWithNewId), done, "seq ≤ lastSeq 必须幂等忽略");
  const next = progressLogic.applyRunEvent(done, makeEvent(12, "step_started", 3000, { step_id: "step_followup", step_label: "追问澄清" }));
  assert.equal(next.lastSeq, 12);
  assert.equal(next.steps.length, 4);
  assert.equal(next.status, "done", "已结束的运行不被迟到事件拉回执行中");
  assert.equal(next.pendingApproval, null);
});

test("进度状态机：step_started 收口等待步骤；审批恢复继续执行", () => {
  const events = sampleEvents().slice(0, 7);
  const resumed = progressLogic.reduceRunEvents([
    ...events,
    makeEvent(12, "step_started", 4000, { step_id: "step_apply", step_label: "回写任务图", status: "running" }),
  ]);
  assert.equal(resumed.status, "running");
  assert.equal(resumed.pendingApproval, null);
  const waitingStep = resumed.steps.find((step) => step.stepId === "step_await_approval");
  assert.equal(waitingStep.status, "done");
  assert.equal(waitingStep.durationMs, 1400);
});

test("进度状态机：run_failed 收敛步骤、记录错误并写日志", () => {
  const events = [
    ...sampleEvents().slice(0, 5),
    makeEvent(6, "run_failed", 1800, { step_id: "step_draft_proposal", status: "failed", payload: { error: "模型调用超时（30s）" } }),
  ];
  const failed = progressLogic.reduceRunEvents(events);
  assert.equal(failed.status, "failed");
  assert.equal(failed.errorMessage, "模型调用超时（30s）");
  assert.deepEqual(failed.steps.map((step) => step.status), ["done", "failed"]);
  assert.equal(failed.steps[1].endedAtMs, T0 + 1800);
  assert.equal(failed.steps[1].durationMs, 900);
  assert.equal(failed.logs[failed.logs.length - 1].kind, "run_failed");
  assert.equal(progressLogic.runStatusMeta("failed").label, "执行失败");
});

test("进度状态机：delivery_check 兼容单对象与 items，status 词映射", () => {
  const single = progressLogic.parseDeliveryChecks({ label: "权限已复核", status: "passed", evidence_tier: "verified" });
  assert.deepEqual(single, [{ id: "check-1", label: "权限已复核", passed: true, detail: "", evidenceTier: "verified" }]);
  const items = progressLogic.parseDeliveryChecks({ items: [{ name: "报告已回存", ok: false }] });
  assert.deepEqual(items, [{ id: "check-1", label: "报告已回存", passed: false, detail: "", evidenceTier: null }]);
  assert.deepEqual(progressLogic.parseDeliveryChecks({}), []);
});

test("进度状态机：多次 delivery_check 逐项累积合并；失败后迟到的 run_finished 不改写结果", () => {
  const events = [
    makeEvent(1, "run_started", 0, { status: "running" }),
    makeEvent(2, "delivery_check", 100, { evidence_tier: "derived", payload: { label: "任务数一致", passed: true, evidence_tier: "verified" } }),
    makeEvent(3, "delivery_check", 200, { evidence_tier: "derived", payload: { label: "负责人均已指派", passed: false, evidence_tier: "unknown" } }),
    // 同名检查项重报（更新结果）覆盖旧值而不是新增一条
    makeEvent(4, "delivery_check", 300, { payload: { label: "负责人均已指派", passed: true, evidence_tier: "verified" } }),
  ];
  const state = progressLogic.reduceRunEvents(events);
  assert.deepEqual(state.deliveryChecks.map((c) => [c.label, c.passed, c.evidenceTier]), [
    ["任务数一致", true, "verified"],
    ["负责人均已指派", true, "verified"],
  ]);

  const failed = progressLogic.reduceRunEvents([
    makeEvent(1, "run_started", 0, { status: "running" }),
    makeEvent(2, "step_started", 0, { step_id: "s1", step_label: "起草", status: "running" }),
    makeEvent(3, "run_failed", 500, { status: "failed", payload: { error: "超时" } }),
    makeEvent(4, "run_finished", 900, { status: "done" }),
  ]);
  assert.equal(failed.status, "failed", "失败是终态");
  assert.equal(failed.errorMessage, "超时");
  assert.equal(failed.steps[0].status, "failed");
});

test("进度状态机：等待确认的 step_completed 不写死耗时（瀑布条实时拉长，恢复后收口）；无 step_id 的工具调用也计入当前步骤", () => {
  const t0 = Date.parse("2027-01-01T01:00:00Z");
  const waiting = progressLogic.reduceRunEvents([
    makeEvent(1, "run_started", 0, { status: "running" }),
    makeEvent(2, "step_started", 0, { step_id: "s1", step_label: "起草方案", status: "running" }),
    makeEvent(3, "step_completed", 0, { step_id: "s1", step_label: "起草方案", status: "waiting" }),
  ]);
  assert.equal(waiting.status, "waiting");
  assert.equal(waiting.steps[0].status, "waiting");
  assert.equal(waiting.steps[0].durationMs, null, "等待耗时不能写死为 0 或断点差");
  assert.equal(waiting.steps[0].endedAtMs, null);
  const liveLayout = progressLogic.buildWaterfall(waiting.steps, { runStartedAtMs: t0, nowMs: t0 + 5000 });
  assert.equal(liveLayout.bars[0].durationMs, 5000, "等待中条宽随当前时间实时拉长");
  assert.equal(liveLayout.bars[0].running, false, "等待不是运行中");
  assert.equal(liveLayout.slowestStepId, null, "等待中不参与最慢评比");

  const resumed = progressLogic.reduceRunEvents([
    makeEvent(1, "run_started", 0, { status: "running" }),
    makeEvent(2, "step_started", 3480, { step_id: "s1", step_label: "起草方案", status: "running" }),
    makeEvent(3, "step_completed", 3480, { step_id: "s1", step_label: "起草方案", status: "waiting" }),
    makeEvent(4, "tool_call", 3600, { payload: { tool_name: "kernel.list_tasks", summary: "读取任务" } }),
    makeEvent(5, "step_started", 8000, { step_id: "s2", step_label: "应用变更", status: "running" }),
  ]);
  const s1 = resumed.steps.find((step) => step.stepId === "s1");
  assert.equal(s1.status, "done");
  assert.equal(s1.durationMs, 4520, "恢复执行时按真实起止时间收口，包含等待时长");
  assert.equal(s1.toolCount, 1, "tool_call 没带 step_id 时也计入当前运行的步骤");
});

test("瀑布流：多步同刻瞬时完成（总时长 0）每行条宽记满格，不出现 0 宽不可见", () => {
  const layout = progressLogic.buildWaterfall(
    [
      { stepId: "a", label: "第一步", status: "done", startedAtMs: 100, endedAtMs: 100, durationMs: 0, evidenceTier: null, toolCount: 0 },
      { stepId: "b", label: "第二步", status: "done", startedAtMs: 100, endedAtMs: 100, durationMs: 0, evidenceTier: null, toolCount: 0 },
    ],
    { nowMs: 100 },
  );
  assert.equal(layout.totalMs, 0);
  assert.deepEqual(layout.bars.map((bar) => bar.widthRatio), [1, 1]);
  assert.deepEqual(layout.ticks, [{ ratio: 0, label: "0ms" }]);
});

test("进度状态机：断线重连 Last-Event-ID 只沿用同一 run 的 lastSeq（换 run 从 0 开始）", () => {
  assert.equal(progressLogic.resumeLastSeqForRun({ runId: "run_a", lastSeq: 7 }, "run_b"), 0, "换 run 不能带旧 run 的 seq");
  assert.equal(progressLogic.resumeLastSeqForRun({ runId: "run_a", lastSeq: 7 }, "run_a"), 7);
  assert.equal(progressLogic.resumeLastSeqForRun(progressLogic.emptyRunProgress(""), "run_a"), 0);
});

test("耗时格式 / 短 id", () => {
  assert.equal(progressLogic.formatDuration(0), "0ms");
  assert.equal(progressLogic.formatDuration(840), "840ms");
  assert.equal(progressLogic.formatDuration(1200), "1.2s");
  assert.equal(progressLogic.formatDuration(65000), "1分5秒");
  assert.equal(progressLogic.formatDuration(120000), "2分");
  assert.equal(progressLogic.formatDuration(null), "—");
  assert.equal(progressLogic.formatDuration(-5), "—");
  assert.equal(progressLogic.shortId("run_01abc"), "run_01abc");
  assert.equal(progressLogic.shortId("run_0123456789abcdef"), "run_012345…");
  assert.equal(progressLogic.shortId(""), "");
});

test("瀑布流：按起始偏移与 duration_ms 对齐，最慢步骤高亮，进行中不参与最慢", () => {
  const steps = [
    { stepId: "a", label: "拆解任务依赖", status: "done", startedAtMs: 0, endedAtMs: 840, durationMs: 840, evidenceTier: "verified", toolCount: 1 },
    { stepId: "b", label: "起草计划变更提案", status: "done", startedAtMs: 900, endedAtMs: 2500, durationMs: 1600, evidenceTier: "inferred", toolCount: 0 },
    { stepId: "c", label: "自检与产出", status: "running", startedAtMs: 2500, endedAtMs: null, durationMs: null, evidenceTier: null, toolCount: 0 },
  ];
  const layout = progressLogic.buildWaterfall(steps, { runStartedAtMs: 0, nowMs: 3500 });
  assert.equal(layout.totalMs, 3500);
  assert.equal(layout.slowestStepId, "b");
  const barA = layout.bars.find((bar) => bar.stepId === "a");
  const barB = layout.bars.find((bar) => bar.stepId === "b");
  const barC = layout.bars.find((bar) => bar.stepId === "c");
  assert.equal(barA.offsetMs, 0);
  assert.equal(barA.offsetRatio, 0);
  assert.ok(Math.abs(barA.widthRatio - 840 / 3500) < 1e-9);
  assert.equal(barA.slowest, false);
  assert.equal(barA.running, false);
  assert.equal(barB.offsetMs, 900);
  assert.ok(Math.abs(barB.offsetRatio - 900 / 3500) < 1e-9);
  assert.ok(Math.abs(barB.widthRatio - 1600 / 3500) < 1e-9);
  assert.equal(barB.slowest, true);
  assert.equal(barC.durationMs, 1000);
  assert.equal(barC.running, true);
  assert.equal(barC.slowest, false);
  assert.deepEqual(layout.ticks.map((tick) => tick.ratio), [0, 0.25, 0.5, 0.75, 1]);
  assert.equal(layout.ticks[0].label, "0ms");
  assert.equal(layout.ticks[4].label, "3.5s");
});

test("瀑布流：等待中的步骤以 nowMs 为临时结束、不参与最慢；单步瞬时完成不出现 NaN", () => {
  const waiting = progressLogic.buildWaterfall(
    [{ stepId: "w", label: "等待确认计划变更", status: "waiting", startedAtMs: 1000, endedAtMs: null, durationMs: null, evidenceTier: null, toolCount: 0 }],
    { nowMs: 4000 },
  );
  assert.equal(waiting.totalMs, 3000);
  assert.equal(waiting.bars[0].running, false);
  assert.equal(waiting.bars[0].durationMs, 3000);
  assert.ok(Math.abs(waiting.bars[0].widthRatio - 1) < 1e-9);
  assert.equal(waiting.slowestStepId, null);
  assert.equal(waiting.bars[0].slowest, false);

  const instant = progressLogic.buildWaterfall(
    [{ stepId: "x", label: "瞬时完成", status: "done", startedAtMs: 500, endedAtMs: 500, durationMs: 0, evidenceTier: null, toolCount: 0 }],
    { nowMs: 500 },
  );
  assert.equal(instant.totalMs, 0);
  assert.equal(instant.bars[0].widthRatio, 1);
  assert.ok(Number.isFinite(instant.bars[0].offsetRatio));
  assert.deepEqual(instant.ticks, [{ ratio: 0, label: "0ms" }]);
  assert.equal(instant.slowestStepId, null);

  const empty = progressLogic.buildWaterfall([], { nowMs: 100 });
  assert.deepEqual(empty.bars, []);
  assert.equal(empty.totalMs, 0);
});

/* ------------------------------------------------------------------------- *
 * 2. SSR：证据标签 / 进度卡 / 瀑布条
 * ------------------------------------------------------------------------- */

test("SSR EvidenceTag：四分级文字常显 + data-evidence-tier", () => {
  for (const [tier, label] of [["verified", "原文"], ["derived", "推导"], ["inferred", "推断"], ["unknown", "未知"], ["weird", "未知"]]) {
    const html = render(EvidenceTag, { tier });
    assert.ok(html.includes(`data-evidence-tier="${tier === "weird" ? "unknown" : tier}"`), `tier=${tier}`);
    assert.ok(html.includes(`>${label}<`) || html.includes(`\n      ${label}`) || html.includes(label), `label=${label}`);
  }
  const withHint = render(EvidenceTag, { tier: "inferred", showHint: true });
  assert.ok(withHint.includes("合理推断"));
});

test("SSR RunProgressCard：等待确认态（托管标识 / 瀑布条 / 最慢徽标 / 等待提示 / 折叠日志）", () => {
  const events = sampleEvents().slice(0, 7);
  const html = render(RunProgressCard, { events, nowMs: T0 + 3000 });
  assert.ok(html.includes("data-run-status=\"waiting\""));
  assert.ok(html.includes("AI 执行进度"));
  assert.ok(html.includes("等待确认"));
  assert.ok(html.includes("托管 · 云电脑"), "必须有托管标识与云电脑字样");
  assert.ok(html.includes("由 云电脑 执行"));
  assert.ok(html.includes("编号 run_01abc"));
  assert.ok(html.includes("拆解任务依赖"));
  assert.ok(html.includes("起草计划变更提案"));
  assert.ok(html.includes("等待确认计划变更"));
  assert.ok(html.includes("已完成"), "已完成 x/y 步");
  assert.ok(html.includes("2/3"));
  assert.ok(html.includes("等待 1 步"));
  assert.ok(html.includes("累计耗时"));
  assert.ok(html.includes("3.0s"));
  // 瀑布条：aria-label 含耗时与偏移；最慢步骤为起草提案（1600ms）
  assert.ok(html.includes("拆解任务依赖：耗时 840ms，从 0ms 开始"));
  assert.ok(html.includes("起草计划变更提案：耗时 1.6s，从 900ms 开始，最慢步骤"));
  assert.ok(html.includes(">最慢<"));
  assert.ok(html.includes("data-step-bar=\"step_breakdown\""));
  assert.ok(html.includes("执行耗时瀑布条"));
  // 等待确认提示
  assert.ok(html.includes("等待你确认：把「验收」拆成两步并指派给李工"));
  assert.ok(html.includes("请在聊天里的提案确认卡上选择「同意」或「我说怎么改」"));
  // 折叠日志默认收起：有 <details> 无 open；日志计数 2 条
  assert.match(html, /<details[^>]*>/);
  assert.ok(!/<details[^>]*\sopen/.test(html), "默认必须是折叠的 <details>");
  assert.ok(html.includes("执行过程日志（2）"));
  assert.ok(html.includes("kernel.list_tasks"));
  assert.ok(html.includes("+120ms"));
  assert.ok(!html.includes("报告已生成"));
});

test("SSR RunProgressCard：完成态（交付自检 / 四分级证据 / 报告入口 / 展开日志）", () => {
  const html = render(RunProgressCard, {
    events: sampleEvents(),
    nowMs: T0 + 5000,
    defaultLogsOpen: true,
    onOpenReport: () => {},
  });
  assert.ok(html.includes("data-run-status=\"done\""));
  assert.ok(html.includes("已完成"));
  assert.ok(html.includes("3/3"));
  assert.ok(html.includes("交付自检"));
  assert.ok(html.includes("通过 1/2"));
  assert.ok(html.includes("任务数一致"));
  assert.ok(html.includes("负责人均已指派"));
  assert.ok(html.includes("验收步骤暂无负责人"));
  assert.ok(html.includes("data-evidence-tier=\"verified\""));
  assert.ok(html.includes("data-evidence-tier=\"derived\""));
  assert.ok(html.includes("data-evidence-tier=\"inferred\""));
  assert.ok(html.includes("data-evidence-tier=\"unknown\""));
  for (const label of ["原文", "推导", "推断", "未知"]) assert.ok(html.includes(label), `缺少证据标签 ${label}`);
  assert.ok(html.includes("报告已生成：协作空间周报"));
  assert.ok(html.includes("查看报告"));
  assert.match(html, /<details[^>]*\sopen=""/, "defaultLogsOpen 时 details 带 open");
  assert.ok(html.includes("执行过程日志（4）"));
  assert.ok(html.includes("等待确认"));
  assert.ok(html.includes("待发送 2 条"));
});

test("SSR RunProgressCard：失败态显示错误条与失败步骤", () => {
  const events = [
    ...sampleEvents().slice(0, 5),
    makeEvent(6, "run_failed", 1800, { step_id: "step_draft_proposal", step_label: "起草计划变更提案", status: "failed", payload: { error: "模型调用超时（30s）" } }),
  ];
  const html = render(RunProgressCard, { events, nowMs: T0 + 2000 });
  assert.ok(html.includes("data-run-status=\"failed\""));
  assert.ok(html.includes("执行失败"));
  assert.ok(html.includes("role=\"alert\""));
  assert.ok(html.includes("执行失败：模型调用超时（30s）"));
  assert.ok(html.includes("失败 1 步"));
  assert.ok(html.includes("尚无工具调用或等待确认记录") === false);
});

test("SSR RunProgressCard：compact 折叠模式默认收成 1 行摘要条，不渲染巨型瀑布条与最慢标签", () => {
  const events = [
    ...sampleEvents(),
    makeEvent(6, "run_completed", 3200, { step_id: "step_draft_proposal", step_label: "起草计划变更提案", status: "done" }),
  ];
  const html = render(RunProgressCard, { events, nowMs: T0 + 3500, compact: true });
  assert.ok(html.includes('data-compact="true"'));
  assert.ok(html.includes('aria-expanded="false"'));
  assert.ok(html.includes("AI 已完成"));
  assert.ok(html.includes("步骤"));
  assert.ok(!html.includes(">最慢<"), "compact 折叠模式默认不应渲染最慢瀑布徽标");
});

/* ------------------------------------------------------------------------- *
 * 3. SSR：单页 HTML 报告预览卡（受限沙箱）
 * ------------------------------------------------------------------------- */

const DANGEROUS_REPORT_HTML =
  "<!doctype html><html><body><script>alert('xss')</script><img src=x onerror=alert(2)><h1>周报正文</h1></body></html>";

test("HTML 报告预览卡：只用受限 iframe sandbox + srcDoc，报告脚本不进入宿主 DOM", () => {
  assert.equal(REPORT_IFRAME_SANDBOX, "allow-downloads");
  const html = render(ReportPreviewCard, {
    title: "协作空间周报",
    html: DANGEROUS_REPORT_HTML,
    assetId: "asset_report_1",
    originId: "orig_12345678",
    evidenceSummary: { verified: 2, derived: 1, inferred: 1, unknown: 0 },
    onSaveToSpace: () => {},
    onOpenAsset: () => {},
  });
  assert.ok(html.includes("<iframe"), "必须渲染 iframe");
  assert.ok(html.includes("sandbox=\"allow-downloads\""), "沙箱必须且只能是 allow-downloads");
  assert.ok(!/allow-scripts|allow-same-origin|allow-top-navigation|allow-forms|allow-popups/.test(html), "沙箱不得开放脚本/同源/弹窗");
  assert.ok(/srcDoc="/.test(html), "报告 HTML 必须通过 srcDoc 传入 iframe");
  assert.ok(html.includes("report preview") === false);
  assert.ok(html.includes("报告预览：协作空间周报"));
  assert.ok(html.includes("referrerPolicy=\"no-referrer\""), "iframe 不带来源页地址");
  assert.ok(!html.includes("<script"), "报告 HTML 必须被转义在 srcDoc 属性里，不能出现原始 <script 标签");
  assert.ok(html.includes("&lt;script&gt;"), "srcDoc 里的脚本被 HTML 转义");
  assert.ok(html.includes("单页 HTML 报告"));
  assert.ok(html.includes("来源 orig_123"));
  assert.ok(html.includes("证据分级"));
  assert.ok(html.includes("原文"));
  assert.ok(html.includes("推导"));
  assert.ok(html.includes("推断"));
  assert.ok(!html.includes("未知"), "数量为 0 的证据分级不展示");
  assert.ok(html.includes("收起预览"));
  assert.ok(html.includes("下载"));
  assert.ok(html.includes("回存空间"));
  assert.ok(html.includes("在空间中查看"));
  assert.ok(html.includes("报告在安全预览中打开：只允许下载，不执行脚本，也不会访问当前页面。"));
});

test("HTML 报告预览卡：收起态 / 未加载态 / 已回存态", () => {
  const collapsed = render(ReportPreviewCard, { title: "协作空间周报", html: DANGEROUS_REPORT_HTML, defaultOpen: false, onSaveToSpace: () => {} });
  assert.ok(!collapsed.includes("<iframe"), "收起后不渲染 iframe");
  assert.ok(collapsed.includes(">预览<") || collapsed.includes("预览"));
  assert.ok(collapsed.includes("aria-expanded=\"false\""));

  const notLoaded = render(ReportPreviewCard, { title: "协作空间周报", html: "", onLoad: () => {} });
  assert.ok(!notLoaded.includes("<iframe"));
  assert.ok(notLoaded.includes("报告正文尚未加载"));
  assert.ok(notLoaded.includes("加载预览"));
  assert.ok(notLoaded.includes("下载"));
  assert.ok(hasDisabledAttr(tagFor(notLoaded, "加载预览")) === false, "未加载时加载按钮可点");
  const downloadButton = buttonHtmlByText(notLoaded, "下载");
  assert.ok(downloadButton.length > 0, "未加载时仍有下载按钮");
  assert.ok(hasDisabledAttr(downloadButton), "报告未加载时下载按钮禁用");

  const loading = render(ReportPreviewCard, { title: "协作空间周报", html: null, loading: true });
  assert.ok(loading.includes("正在读取报告"));

  const saved = render(ReportPreviewCard, { title: "协作空间周报", html: DANGEROUS_REPORT_HTML, saved: true, onSaveToSpace: () => {} });
  assert.ok(saved.includes("已回存空间"));
  assert.ok(!saved.includes("回存空间<") || saved.includes("已回存空间"));
});

/* ------------------------------------------------------------------------- *
 * 4. 站内轻群聊纯逻辑
 * ------------------------------------------------------------------------- */

test("轻群聊逻辑：6 项边界文案 + 消息类型白名单 + 出站白名单", () => {
  assert.equal(chatLogic.SPACE_CHAT_BOUNDARIES.length, 6);
  assert.ok(chatLogic.SPACE_CHAT_BOUNDARIES.includes("绑定当前协作空间"));
  assert.ok(chatLogic.SPACE_CHAT_BOUNDARIES.includes("权限随空间实时失效"));
  assert.deepEqual([...chatLogic.CHAT_MSG_TYPES], ["text", "asset_ref", "ai_command", "proposal_card", "report_card", "system_event"]);
  assert.deepEqual([...chatLogic.OUTGOING_MSG_TYPES], ["text", "asset_ref", "ai_command"]);
  for (const type of ["text", "asset_ref", "ai_command"]) assert.equal(chatLogic.canSendMessageType(type), true);
  for (const type of ["proposal_card", "report_card", "system_event", "sticker", "", null, undefined]) {
    assert.equal(chatLogic.canSendMessageType(type), false, `禁止出站类型 ${String(type)}`);
  }
  assert.equal(chatLogic.isChatMsgType("proposal_card"), true);
  assert.equal(chatLogic.isChatMsgType("sticker"), false);
  assert.equal(chatLogic.msgTypeLabel("proposal_card"), "提案确认卡");
  assert.equal(chatLogic.msgTypeLabel("nope"), "消息");
  assert.equal(chatLogic.spaceChatEligible("collab"), true);
  for (const type of ["personal", "department", "company", "project", "", null, undefined]) {
    assert.equal(chatLogic.spaceChatEligible(type), false);
  }
});

test("轻群聊逻辑：出站消息构造（文字 / @助手 / 文件引用 / 回复 / 禁止类型）", () => {
  assert.equal(chatLogic.buildOutgoingMessage({ text: "   " }), null);
  assert.equal(chatLogic.buildOutgoingMessage({ text: "改一下计划", msgType: "proposal_card" }), null);
  assert.equal(chatLogic.buildOutgoingMessage({ text: "改一下计划", msgType: "report_card" }), null);
  assert.equal(chatLogic.buildOutgoingMessage({ text: "改一下计划", msgType: "system_event" }), null);

  // 正文手打 / 粘贴的「@助手」只是普通文字，不再触发 AI；只有结构化 @助手 Token 才进入 ai_command。
  assert.deepEqual(chatLogic.buildOutgoingMessage({ text: " 大家好 ", replyToMessageId: "m-1" }), {
    content_text: "大家好",
    msg_type: "text",
    mentions_assistant: false,
    reply_to_message_id: "m-1",
    payload_json: { mentions_assistant: false },
  });
  const plainTypedAt = chatLogic.buildOutgoingMessage({ text: "@助手 帮我把目标拆成任务" });
  assert.equal(plainTypedAt.msg_type, "text");
  assert.equal(plainTypedAt.mentions_assistant, false);
  assert.deepEqual(plainTypedAt.payload_json, { mentions_assistant: false });

  const command = chatLogic.buildOutgoingMessage({
    text: "@助手 帮我把目标拆成任务",
    mentionsAssistant: true,
    structured: {
      mentions: [{ id: "assistant", kind: "assistant", label: "助手", trigger: "@" }],
      commands: [],
      assistantMentioned: true,
      invokesAssistant: true,
    },
  });
  assert.equal(command.msg_type, "ai_command");
  assert.equal(command.mentions_assistant, true);
  assert.deepEqual(command.payload_json, {
    mentions_assistant: true,
    mentions: [{ id: "assistant", kind: "assistant", label: "助手", trigger: "@" }],
  });
  assert.equal("reply_to_message_id" in command, false);

  const memberOnly = chatLogic.buildOutgoingMessage({
    text: "@李工 请看一下这份需求",
    structured: {
      mentions: [{ id: "u-2", kind: "member", label: "李工", trigger: "@" }],
      commands: [],
      assistantMentioned: false,
      invokesAssistant: false,
    },
  });
  assert.equal(memberOnly.msg_type, "text", "只提及成员不触发 AI");
  assert.equal(memberOnly.mentions_assistant, false);
  assert.deepEqual(memberOnly.payload_json, {
    mentions_assistant: false,
    mentions: [{ id: "u-2", kind: "member", label: "李工", trigger: "@" }],
  });

  const slashOnly = chatLogic.buildOutgoingMessage({
    text: "/进度汇报 十店春季促销",
    structured: {
      mentions: [],
      commands: [{ id: "progress-report", kind: "command", label: "进度汇报", trigger: "/" }],
      assistantMentioned: false,
      invokesAssistant: true,
    },
  });
  assert.equal(slashOnly.msg_type, "ai_command", "结构化斜杠命令默认唤起 AI");
  assert.equal(slashOnly.mentions_assistant, false, "斜杠命令不冒充 @助手 提及");
  assert.deepEqual(slashOnly.payload_json, {
    mentions_assistant: false,
    commands: [{ id: "progress-report", kind: "command", label: "进度汇报", trigger: "/", invokes_assistant: true }],
  });
  const explicitSlash = chatLogic.buildOutgoingMessage({
    text: "/进度汇报",
    msgType: "ai_command",
    structured: {
      mentions: [],
      commands: [{ id: "progress-report", kind: "command", label: "进度汇报", trigger: "/" }],
      assistantMentioned: false,
      invokesAssistant: true,
    },
  });
  assert.equal(explicitSlash.mentions_assistant, false, "显式 ai_command + 结构化斜杠命令仍不冒充 @助手");
  assert.deepEqual(explicitSlash.payload_json, {
    mentions_assistant: false,
    commands: [{ id: "progress-report", kind: "command", label: "进度汇报", trigger: "/", invokes_assistant: true }],
  });

  const asset = chatLogic.buildOutgoingMessage({ asset: { id: "asset-9", title: "需求说明.md" } });
  assert.equal(asset.msg_type, "asset_ref");
  assert.equal(asset.mentions_assistant, false);
  assert.equal(asset.content_text, "引用了文件「需求说明.md」");
  assert.deepEqual(asset.payload_json, { asset_id: "asset-9", asset_title: "需求说明.md" });

  const assetWithText = chatLogic.buildOutgoingMessage({ asset: { id: "asset-9" }, text: "看这份", replyToMessageId: "m-2" });
  assert.equal(assetWithText.content_text, "看这份");
  assert.equal(assetWithText.reply_to_message_id, "m-2");
  assert.deepEqual(assetWithText.payload_json, { asset_id: "asset-9" });
  assert.equal(chatLogic.buildOutgoingMessage({ asset: { id: "a" }, msgType: "text" }), null);
  assert.equal(chatLogic.buildOutgoingMessage({ text: "x", msgType: "asset_ref" }), null);
});

test("轻群聊逻辑：@助手 识别 / 快捷插入 / 发送者名字 / 预览", () => {
  assert.equal(chatLogic.detectMentionsAssistant("@助手 拆一下"), true);
  assert.equal(chatLogic.detectMentionsAssistant("拆一下"), false);
  assert.equal(chatLogic.stripAssistantMention("@助手 拆一下"), "拆一下");
  assert.equal(chatLogic.insertAssistantMention(""), "@助手 ");
  assert.equal(chatLogic.insertAssistantMention("拆一下"), "@助手 拆一下");
  assert.equal(chatLogic.insertAssistantMention("@助手 拆一下"), "@助手 拆一下");

  const opts = { currentUserId: "u-1", displayNameById: { "u-2": "李工" } };
  assert.equal(chatLogic.chatSenderName({ sender_type: "agent" }, opts), "助手");
  assert.equal(chatLogic.chatSenderName({ sender_type: "system" }, opts), "系统");
  assert.equal(chatLogic.chatSenderName({ sender_type: "user", sender_user_id: "u-1" }, opts), "我");
  assert.equal(chatLogic.chatSenderName({ sender_type: "user", sender_user_id: "u-2" }, opts), "李工");
  assert.equal(chatLogic.chatSenderName({ sender_type: "user", sender_user_id: "u-9" }, opts), "成员");
  assert.equal(chatLogic.isOwnMessage({ sender_type: "user", sender_user_id: "u-1" }, "u-1"), true);
  assert.equal(chatLogic.isOwnMessage({ sender_type: "agent", sender_user_id: "u-1" }, "u-1"), false);

  assert.equal(chatLogic.isAssistantMention({ msg_type: "text", content_text: "@助手 你好" }), false, "正文手打 @助手 只是普通文本");
  assert.equal(chatLogic.isAssistantMention({ msg_type: "ai_command", content_text: "@助手 你好", mentions_assistant: true }), true);
  assert.equal(chatLogic.isAssistantMention({ msg_type: "ai_command", content_text: "/进度汇报" }), false, "只有结构化 mentions_assistant 才显示 @助手 标记");
  assert.equal(chatLogic.isAssistantMention({ msg_type: "text", content_text: "你好", payload_json: { mentions_assistant: true } }), true);
  assert.equal(chatLogic.isAssistantMention({ msg_type: "text", content_text: "你好", payload_json: "{\"mentions_assistant\":true}" }), true);
  assert.equal(chatLogic.isAssistantMention({ msg_type: "text", content_text: "你好", payload_json: "not-json" }), false);

  assert.equal(chatLogic.messagePreview({ msg_type: "proposal_card", content_text: "x", payload_json: { proposal_summary: "调整验收步骤" } }), "[提案确认卡] 调整验收步骤");
  assert.equal(chatLogic.messagePreview({ msg_type: "report_card", content_text: "x", payload_json: { report_title: "周报" } }), "[报告卡片] 周报");
  assert.equal(chatLogic.messagePreview({ msg_type: "asset_ref", content_text: "x", payload_json: { asset_title: "需求.md" } }), "[文件引用] 需求.md");
  assert.equal(chatLogic.messagePreview({ msg_type: "text", content_text: "a".repeat(60) }).length, 47);
  assert.deepEqual(chatLogic.normalizeSpaceChatPayload("[1,2]"), {});
  assert.deepEqual(chatLogic.normalizeSpaceChatPayload({ a: 1 }), { a: 1 });
});

test("轻群聊逻辑：合并去重 / 按天分组（今天、昨天、更早）/ 时间标签", () => {
  const msg = (id, createdAt, extra = {}) => ({ id, sender_type: "user", msg_type: "text", content_text: id, created_at: createdAt, ...extra });
  const merged = chatLogic.mergeMessages(
    [msg("m2", "2027-01-01T09:02:00"), msg("m1", "2027-01-01T09:00:00")],
    [msg("m2", "2027-01-01T09:02:00", { content_text: "覆盖版" }), msg("m3", "2026-12-31T18:00:00"), msg("m0", "2025-05-04T08:00:00")],
  );
  assert.deepEqual(merged.map((item) => item.id), ["m0", "m3", "m1", "m2"]);
  assert.equal(merged[3].content_text, "覆盖版");

  const nowMs = new Date(2027, 0, 1, 12, 0, 0).getTime();
  const groups = chatLogic.groupMessagesByDay(merged, nowMs);
  assert.deepEqual(groups.map((group) => [group.dayKey, group.label, group.messages.map((item) => item.id)]), [
    ["2025-05-04", "2025年5月4日", ["m0"]],
    ["2026-12-31", "昨天", ["m3"]],
    ["2027-01-01", "今天", ["m1", "m2"]],
  ]);
  assert.equal(chatLogic.messageTimeLabel("2027-01-01T09:02:00"), "09:02");
  assert.equal(chatLogic.messageTimeLabel("bad"), "");
  // 带 Z 的时间戳不能直接截 UTC 字符串：必须换算成本地时区显示与分组
  const zIso = "2027-01-01T23:30:00Z";
  const zDate = new Date(zIso);
  const pad = (n) => String(n).padStart(2, "0");
  assert.equal(chatLogic.messageTimeLabel(zIso), `${pad(zDate.getHours())}:${pad(zDate.getMinutes())}`);
  assert.equal(chatLogic.dayKeyOf(zIso), `${zDate.getFullYear()}-${pad(zDate.getMonth() + 1)}-${pad(zDate.getDate())}`);
  assert.equal(chatLogic.dayKeyOf("2027-01-01"), "2027-01-01");
  // 混用 Z 与本地无时区字符串时按真实时刻排序
  const mixed = chatLogic.mergeMessages([], [
    msg("z-late", "2027-01-01T10:00:00+08:00"),
    msg("local-early", "2027-01-01T09:00:00"),
  ]);
  assert.deepEqual(mixed.map((item) => item.id), ["local-early", "z-late"]);
  assert.equal(chatLogic.findReplyTarget(merged, "m1").id, "m1");
  assert.equal(chatLogic.findReplyTarget(merged, null), null);
  assert.equal(chatLogic.dayKeyOf(""), "unknown");
  assert.equal(chatLogic.dayLabel("unknown", nowMs), "更早");
});

test("轻群聊逻辑：提案倒计时与作废文案", () => {
  const now = Date.parse("2027-01-01T01:00:00.000Z");
  const at = (ms) => new Date(now + ms).toISOString();
  assert.deepEqual(chatLogic.proposalCountdown(at(750000), now), { expired: false, remainingMs: 750000, label: "还剩 12 分 30 秒" });
  assert.equal(chatLogic.proposalCountdown(at(9000000), now).label, "还剩 2 小时 30 分");
  assert.equal(chatLogic.proposalCountdown(at(45000), now).label, "还剩 45 秒");
  const expired = chatLogic.proposalCountdown(at(-1), now);
  assert.equal(expired.expired, true);
  assert.equal(expired.label, "已作废，原计划不变");
  assert.deepEqual(chatLogic.proposalCountdown(null, now), { expired: false, remainingMs: 0, label: "有效期未知" });
  assert.equal(chatLogic.proposalCountdown("garbage", now).label, "有效期未知");
  assert.equal(chatLogic.isProposalExpired(at(-1), now), true);
  assert.equal(chatLogic.isProposalExpired(at(1), now), false);
  assert.equal(chatLogic.isProposalExpired(null, now), false);
  const expiryIso = "2027-01-01T01:15:00.000Z";
  const expiryDate = new Date(expiryIso);
  const pad2 = (n) => String(n).padStart(2, "0");
  assert.equal(chatLogic.expiryClockLabel(expiryIso), `${pad2(expiryDate.getHours())}:${pad2(expiryDate.getMinutes())}`, "到期时刻按本地时区显示");
  assert.equal(chatLogic.expiryClockLabel(""), "");
});

test("轻群聊逻辑：403 / 401 / 404 / 断网权限文案（实时失效）", () => {
  const forbidden = chatLogic.accessErrorMeta(403);
  assert.equal(forbidden.kind, "forbidden");
  assert.equal(forbidden.title, "无法访问这个协作空间");
  assert.ok(forbidden.message.includes("移出"));
  assert.ok(forbidden.message.includes("实时生效"));
  // 隐私出口闸门 403 必须透出后端原因，不能误导成被移出空间
  const privacy = chatLogic.accessErrorMeta(403, "当前空间已开启「禁止 AI 读取」，请直接在工作台检索或人工查看。");
  assert.equal(privacy.kind, "forbidden");
  assert.equal(privacy.title, "当前空间限制了 AI 读取");
  assert.ok(privacy.message.includes("禁止 AI 读取"));
  assert.doesNotMatch(privacy.message, /移出/);
  const localOnly = chatLogic.accessErrorMeta(403, "当前空间隐私模式为 local_only，仅允许本地私有模型读取，当前模型不是本地私有模型。");
  assert.ok(localOnly.message.includes("local_only"));
  assert.equal(chatLogic.accessErrorMeta(403, "你已被移出该空间").title, "无法访问这个协作空间");
  assert.equal(chatLogic.accessErrorMeta(401).title, "登录已过期");
  assert.equal(chatLogic.accessErrorMeta(404).title, "协作空间不存在");
  assert.equal(chatLogic.accessErrorMeta(0).title, "无法连接服务");
  assert.equal(chatLogic.accessErrorMeta(undefined).title, "加载失败");
  assert.equal(chatLogic.statusFromError({ status: 403 }), 403);
  assert.equal(chatLogic.statusFromError(new Error("x")), null);
  assert.equal(chatLogic.statusFromError(null), null);
});

test("轻群聊逻辑：提案卡状态按 collab_proposals 真实状态覆盖 pending（刷新/轮询不倒退）", () => {
  const messages = [
    {
      id: "m1", sender_type: "agent", msg_type: "proposal_card", content_text: "待确认",
      payload_json: { proposal_id: "p1", proposal_status: "pending" },
      created_at: "2027-01-01T00:00:00Z",
    },
    {
      id: "m2", sender_type: "user", msg_type: "text", content_text: "你好",
      payload_json: {}, created_at: "2027-01-01T00:01:00Z",
    },
  ];
  const overridden = chatLogic.applyProposalStatusOverrides(messages, { p1: "approved" });
  assert.equal(overridden[0].payload_json.proposal_status, "approved");
  assert.equal(overridden[1], messages[1]);
  assert.equal(chatLogic.applyProposalStatusOverrides(messages, {}), messages);
});

/* ------------------------------------------------------------------------- *
 * 5. SSR：提案确认卡 / 站内轻群聊面板
 * ------------------------------------------------------------------------- */

const NOW = new Date(2027, 0, 1, 12, 0, 0).getTime();

test("SSR ProposalRefCard：待确认（倒计时 + 同意 / 我说怎么改）与已过期（原计划不变）", () => {
  const pending = render(ProposalRefCard, {
    proposalId: "prop_1",
    summary: "把验收拆成两步并指派给李工",
    expiresAt: new Date(NOW + 750000).toISOString(),
    status: "pending",
    changesCount: 2,
    nowMs: NOW,
    onDecide: () => {},
  });
  assert.ok(pending.includes("data-proposal-id=\"prop_1\""));
  assert.ok(pending.includes("data-proposal-status=\"pending\""));
  assert.ok(pending.includes("AI 想改计划"));
  assert.ok(pending.includes("涉及 2 项变更"));
  assert.ok(pending.includes("把验收拆成两步并指派给李工"));
  assert.ok(pending.includes("还剩 12 分 30 秒"));
  assert.ok(pending.includes("同意"));
  assert.ok(pending.includes("我说怎么改"));
  assert.ok(pending.includes("到期自动作废"));
  assert.ok(!pending.includes("查看任务图"));

  const expired = render(ProposalRefCard, {
    proposalId: "prop_2",
    summary: "调整里程碑日期",
    expiresAt: new Date(NOW - 1000).toISOString(),
    status: "pending",
    nowMs: NOW,
    onDecide: () => {},
    onOpenTaskGraph: () => {},
  });
  assert.ok(expired.includes("data-proposal-status=\"expired\""));
  assert.ok(expired.includes("已作废，原计划不变"));
  assert.ok(!expired.includes(">同意<"), "过期后不能点同意");
  assert.ok(!expired.includes("我说怎么改"));

  const approved = render(ProposalRefCard, {
    proposalId: "prop_3",
    summary: "已确认的提案",
    expiresAt: new Date(NOW + 600000).toISOString(),
    status: "approved",
    nowMs: NOW,
    onOpenTaskGraph: () => {},
  });
  assert.ok(approved.includes("已同意 · 变更已回写任务图"));
  assert.ok(approved.includes("查看任务图"));
  assert.ok(!approved.includes(">同意<"));

  const countered = render(ProposalRefCard, { proposalId: "prop_4", summary: "改法", status: "counter_proposed", nowMs: NOW });
  assert.ok(countered.includes("已提交你的改法 · 等待 AI 重新起草"));

  // 没有 onDecide 回调时只能是只读预览，不能给出点了就「假装同意」的按钮
  const readOnly = render(ProposalRefCard, { proposalId: "prop_5", summary: "只读预览的提案", expiresAt: new Date(NOW + 600000).toISOString(), status: "pending", nowMs: NOW });
  assert.ok(readOnly.includes("data-proposal-status=\"pending\""));
  assert.ok(readOnly.includes("当前入口为只读"));
  assert.ok(!readOnly.includes("<button"), "只读预览卡不应有任何可点按钮");
  assert.ok(!readOnly.includes(">同意<"));
  assert.ok(!readOnly.includes("提交改法"));
});

const chatFixtures = () => [
  { id: "m1", sender_type: "user", sender_user_id: "u-2", msg_type: "text", content_text: "大家好，目标已建好", created_at: "2027-01-01T09:00:00" },
  { id: "m2", sender_type: "user", sender_user_id: "u-1", msg_type: "ai_command", content_text: "@助手 帮我拆解目标", mentions_assistant: true, payload_json: { mentions_assistant: true }, created_at: "2027-01-01T09:01:00" },
  { id: "m3", sender_type: "agent", msg_type: "text", content_text: "已拆成 3 个任务，请确认计划。", created_at: "2027-01-01T09:02:00" },
  { id: "m4", sender_type: "system", msg_type: "system_event", content_text: "上游任务「需求评审」已完成，下游任务已解锁", created_at: "2027-01-01T09:03:00" },
  { id: "m5", sender_type: "user", sender_user_id: "u-2", msg_type: "asset_ref", content_text: "引用了文件「需求说明.md」", payload_json: { asset_id: "a-1", asset_title: "需求说明.md" }, created_at: "2027-01-01T09:04:00" },
  {
    id: "m6", sender_type: "agent", msg_type: "proposal_card", content_text: "计划变更待确认",
    payload_json: { proposal_id: "prop_1", proposal_summary: "把验收拆成两步并指派给李工", expires_at: new Date(NOW + 750000).toISOString(), proposal_status: "pending", changes_count: 2, run_id: "run_01" },
    created_at: "2027-01-01T09:05:00",
  },
  {
    id: "m7", sender_type: "agent", msg_type: "report_card", content_text: "协作空间周报",
    payload_json: { report_asset_id: "asset_report_1", report_title: "协作空间周报", origin_id: "orig_12345678", evidence_summary: { verified: 2, derived: 1 } },
    created_at: "2027-01-01T09:06:00",
  },
  { id: "m8", sender_type: "user", sender_user_id: "u-1", msg_type: "text", content_text: "收到，我来跟进", reply_to_message_id: "m1", created_at: "2027-01-01T09:07:00" },
];

test("SSR SpaceChatPanel：非协作空间拒绝进入；403 实时失效提示；空态 6 项边界 + 输入条", () => {
  const personal = render(SpaceChatPanel, { drawerId: "d-personal", drawerName: "我的空间", drawerType: "personal", initialMessages: [] });
  assert.ok(personal.includes("站内轻群聊只绑定协作空间"));
  assert.ok(!personal.includes('role="textbox"'), "非协作空间不得出现输入框");

  const forbidden = render(SpaceChatPanel, { drawerId: "d1", drawerName: "产品协作空间", initialErrorStatus: 403 });
  assert.ok(forbidden.includes("data-access-error=\"403\""));
  assert.ok(forbidden.includes("无法访问这个协作空间"));
  assert.ok(forbidden.includes("移出"));
  assert.ok(forbidden.includes("实时生效"));
  assert.ok(forbidden.includes("重新检查权限"));
  assert.ok(!forbidden.includes('role="textbox"'), "被移出后不得再显示输入框");
  assert.ok(!forbidden.includes("发送消息"));

  const empty = render(SpaceChatPanel, {
    drawerId: "d1",
    drawerName: "产品协作空间",
    drawerType: "collab",
    currentUserId: "u-1",
    initialMessages: [],
    nowMs: NOW,
    spaceAssets: [{ id: "a-1", title: "需求说明.md" }],
  });
  assert.ok(empty.includes("产品协作空间 · 群聊"));
  assert.ok(empty.includes("仅本空间成员可见"));
  assert.ok(empty.includes("权限随空间实时生效"));
  assert.ok(empty.includes("还没有消息"));
  for (const boundary of chatLogic.SPACE_CHAT_BOUNDARIES) assert.ok(empty.includes(boundary), `空态缺少边界说明：${boundary}`);
  assert.ok(empty.includes('role="textbox"'));
  assert.match(empty, /contenteditable="true"/i);
  assert.ok(empty.includes("输入群聊消息"));
  assert.ok(empty.includes("快捷 @助手"));
  assert.ok(empty.includes("引用文件"));
  assert.ok(empty.includes("发送消息"));
  assert.ok(empty.includes("role=\"log\""));
  assert.ok(!empty.includes("<script"));
});

test("SSR SpaceChatPanel：消息流（文字 / @助手 / 系统消息 / 文件引用 / 提案卡 / 报告卡 / 回复引用）", () => {
  const html = render(SpaceChatPanel, {
    drawerId: "d1",
    drawerName: "产品协作空间",
    drawerType: "collab",
    currentUserId: "u-1",
    displayNameById: { "u-2": "李工" },
    initialMessages: chatFixtures(),
    nowMs: NOW,
    spaceAssets: [{ id: "a-1", title: "需求说明.md" }],
    reportHtmlById: { asset_report_1: "<h1>周报正文</h1><script>alert(1)</script>" },
    onOpenAsset: () => {},
    onOpenReport: () => {},
    onOpenTaskGraph: () => {},
  });
  // 头部 + 按天分组
  assert.ok(html.includes("产品协作空间 · 群聊"));
  assert.ok(html.includes("今天"));
  // 发送者与气泡
  assert.ok(html.includes("李工"));
  assert.ok(html.includes("ui-bubble-user"));
  assert.ok(html.includes("ui-bubble-ai"));
  assert.ok(html.includes("已拆成 3 个任务，请确认计划。"));
  assert.ok(html.includes("@助手 帮我拆解目标"));
  assert.ok(html.includes("aria-label=\"回复 李工\""));
  assert.ok(html.includes("aria-label=\"回复 助手\""));
  // 系统消息
  assert.ok(html.includes("data-msg-type=\"system_event\""));
  assert.ok(html.includes("上游任务「需求评审」已完成，下游任务已解锁"));
  // 文件引用
  assert.ok(html.includes("data-msg-type=\"asset_ref\""));
  assert.ok(html.includes("需求说明.md"));
  assert.ok(html.includes("查看文件"));
  // 提案确认卡
  assert.ok(html.includes("data-msg-type=\"proposal_card\""));
  assert.ok(html.includes("data-proposal-id=\"prop_1\""));
  assert.ok(html.includes("data-proposal-status=\"pending\""));
  assert.ok(html.includes("AI 想改计划"));
  assert.ok(html.includes("把验收拆成两步并指派给李工"));
  assert.ok(html.includes("涉及 2 项变更"));
  assert.ok(html.includes(">同意<"));
  assert.ok(html.includes("我说怎么改"));
  assert.ok(html.includes("还剩 12 分 30 秒"));
  // 报告卡：接入 onOpenReport 后默认收起为摘要入口，点「右侧预览」在右侧多标签工作台打开（避免消息流内嵌小滚框）
  assert.ok(html.includes("data-msg-type=\"report_card\""));
  assert.ok(html.includes("协作空间周报"));
  assert.ok(html.includes("右侧预览"), "onOpenReport 回调必须把报告卡切为右侧预览入口");
  assert.ok(html.includes("回存空间"));
  assert.ok(!html.includes("<iframe"), "接入右侧预览后聊天流内默认不塞入内嵌 iframe");
  assert.ok(!html.includes("<script"), "报告脚本不得进入宿主 DOM");
  // 回复引用
  assert.ok(html.includes("回复 李工："));
  assert.ok(html.includes("收到，我来跟进"));
  // 所有消息 id 都上了屏
  for (const id of ["m1", "m2", "m3", "m4", "m5", "m6", "m7", "m8"]) assert.ok(html.includes(`data-message-id="${id}"`), `缺少消息 ${id}`);
});

test("SSR SpaceChatPanel：报告未加载时显示加载预览入口且不渲染 iframe", () => {
  const messages = chatFixtures().filter((m) => m.msg_type === "report_card");
  const html = render(SpaceChatPanel, {
    drawerId: "d1",
    drawerName: "产品协作空间",
    initialMessages: messages,
    nowMs: NOW,
  });
  assert.ok(html.includes("报告正文尚未加载"));
  assert.ok(html.includes("加载预览"));
  assert.ok(!html.includes("<iframe"));
});

test("SSR 组合：SpaceChatPanel 通过 composerSlot 嵌入 UnifiedComposer（群聊 + 统一输入框同屏）", () => {
  const html = render(SpaceChatPanel, {
    drawerId: "d1",
    drawerName: "产品协作空间",
    drawerType: "collab",
    currentUserId: "u-1",
    displayNameById: { "u-2": "李工" },
    initialMessages: chatFixtures(),
    reportHtmlById: { asset_report_1: "<h1>周报正文</h1>" },
    nowMs: NOW,
    composerSlot: React.createElement(UnifiedComposer, {
      spaces: [{ id: "d1", name: "产品协作空间" }],
      spaceId: "d1",
      skills: [{ id: "s1", name: "拆解任务" }],
      selectedSkillIds: [],
      models: [{ id: "m1", label: "默认文本模型" }],
      modelId: "m1",
      value: "",
      running: false,
      onSend: () => {},
    }),
  });
  assert.ok(html.includes("产品协作空间 · 群聊"));
  assert.ok(html.includes("aria-label=\"选择空间\""), "统一输入框已嵌入");
  assert.ok(html.includes("aria-label=\"运行环境\""));
  assert.ok(html.includes("aria-label=\"输入消息\""));
  assert.ok(!html.includes("aria-label=\"输入群聊消息\""), "composerSlot 替换掉内置轻量输入条，不出现两套输入框");
  assert.ok(html.includes("data-message-id=\"m6\""));
  assert.ok(html.includes("sandbox=\"allow-downloads\""));
});

test("SSR SpaceChatPanel：有 token 显示刷新消息按钮；有更早消息游标显示加载更早消息入口；harnessBase 透传", () => {
  const html = render(SpaceChatPanel, {
    token: "tok-chat",
    harnessBase: "https://gateway.example",
    drawerId: "d1",
    drawerName: "产品协作空间",
    initialMessages: chatFixtures(),
    initialNextCursor: "cursor-older",
    nowMs: NOW,
  });
  assert.ok(html.includes("aria-label=\"刷新消息\""));
  assert.ok(html.includes("加载更早消息"));
  const noToken = render(SpaceChatPanel, { drawerId: "d1", drawerName: "产品协作空间", initialMessages: [], nowMs: NOW });
  assert.ok(!noToken.includes("aria-label=\"刷新消息\""), "没有 token 时不显示刷新按钮");
  assert.ok(!noToken.includes("加载更早消息"));
  const panelSource = readLaneFile("src/components/space-chat/SpaceChatPanel.tsx");
  assert.ok(panelSource.includes("decideProposalAndResume(token, drawerId, proposalId, action, { counterNote: note, runId, harnessBase })"), "harnessBase 必须透传给 resume");
  assert.ok(panelSource.includes("incomingMessages"));
  assert.ok(panelSource.includes("pollIntervalMs"));
  assert.ok(panelSource.includes("loadOlderMessages"));
});

/* ------------------------------------------------------------------------- *
 * 6. 统一超级输入框纯逻辑 + SSR
 * ------------------------------------------------------------------------- */

test("输入框逻辑：运行环境 / 权限档位 / 技能多选 / 消耗文案 / 待发送队列 / 发送负载", () => {
  assert.equal(composerLogic.RUNTIME_ENVS.length, 2);
  assert.equal(composerLogic.DEFAULT_RUNTIME_ENV, "cloud");
  assert.equal(composerLogic.runtimeEnvOption().label, "云电脑");
  assert.equal(composerLogic.runtimeEnvOption().available, true);
  assert.equal(composerLogic.runtimeEnvOption("local").label, "本地电脑");
  assert.equal(composerLogic.runtimeEnvOption("local").available, false);
  assert.ok(composerLogic.runtimeEnvOption("local").hint.includes("暂未开放"));
  assert.equal(composerLogic.runtimeEnvOption("bogus").id, "cloud");

  assert.deepEqual(composerLogic.PERMISSION_TIERS.map((tier) => tier.id), ["read_only", "ask_before_write", "auto_write"]);
  assert.equal(composerLogic.DEFAULT_PERMISSION_TIER, "ask_before_write");
  assert.equal(composerLogic.permissionTierOption().label, "确认后写入");
  assert.equal(composerLogic.permissionTierOption("read_only").label, "只读");
  assert.equal(composerLogic.permissionTierOption("auto_write").label, "空间内自动执行");
  assert.ok(composerLogic.permissionTierOption("auto_write").hint.includes("高危写保护"));
  assert.equal(composerLogic.permissionTierOption("bogus").id, "ask_before_write");

  assert.deepEqual(composerLogic.toggleSkill(["a"], "b"), ["a", "b"]);
  assert.deepEqual(composerLogic.toggleSkill(["a", "b"], "a"), ["b"]);

  // 空间 / 模型列表异步到达：内部值为空或已失效时回退第一项；受控值始终优先
  assert.equal(composerLogic.resolveOptionId(undefined, "", [{ id: "d1" }, { id: "d2" }]), "d1");
  assert.equal(composerLogic.resolveOptionId(undefined, "gone", [{ id: "d1" }]), "d1");
  assert.equal(composerLogic.resolveOptionId(undefined, "d2", [{ id: "d1" }, { id: "d2" }]), "d2");
  assert.equal(composerLogic.resolveOptionId("d9", "d2", [{ id: "d1" }]), "d9");
  assert.equal(composerLogic.resolveOptionId("", "gone", [{ id: "d1" }]), "d1", "受控空串按未选定处理，与菜单展示的首项保持一致");
  assert.equal(composerLogic.resolveOptionId(undefined, "", []), "");

  assert.equal(composerLogic.totalTokens({ tokens_in: 9000, tokens_out: 3345 }), 12345);
  assert.equal(composerLogic.totalTokens(null), 0);
  assert.equal(composerLogic.formatTokens(0), "0");
  assert.equal(composerLogic.formatTokens(950), "950");
  assert.equal(composerLogic.formatTokens(4200), "4.2k");
  assert.equal(composerLogic.formatTokens(12345), "1.2万");
  assert.equal(composerLogic.formatEstimatedCost(18), "¥0.18");
  assert.equal(composerLogic.formatEstimatedCost(null), "—");
  assert.equal(composerLogic.formatConsumptionLine({ tokens_in: 9000, tokens_out: 3345, cost_cents: 18 }), "本次已用 1.2万 tokens · 约 ¥0.18");
  assert.equal(composerLogic.formatConsumptionLine({ tokens_in: 100, tokens_out: 0 }), "本次已用 100 tokens");
  assert.equal(composerLogic.formatConsumptionLine(null), "本次尚未消耗 tokens");
  assert.equal(composerLogic.formatConsumptionLine({}), "本次尚未消耗 tokens");

  const queue = [
    { id: "q1", content: "先跑一遍测试", status: "queued" },
    { id: "q2", content: "再写周报", status: "queued" },
    { id: "q3", content: "已被追加", status: "promoted" },
  ];
  assert.equal(composerLogic.DEFAULT_SEND_MODE, "queue");
  assert.deepEqual(composerLogic.visibleQueue(queue).map((item) => item.id), ["q1", "q2"]);
  assert.equal(composerLogic.nextQueuedItem(queue).id, "q1");
  assert.equal(composerLogic.queueCountLabel(2), "待发送 2 条");
  assert.equal(composerLogic.queueCountLabel(0), "");
  assert.deepEqual(composerLogic.removeQueuedItem(queue, "q1").map((item) => item.id), ["q2", "q3"]);
  const promoted = composerLogic.promoteQueuedItem(queue, "q1");
  assert.equal(promoted[0].status, "promoted");
  assert.deepEqual(composerLogic.visibleQueue(promoted).map((item) => item.id), ["q2"]);
  const local = composerLogic.makeLocalQueueItem("  补一句说明  ", 1, T0);
  assert.equal(local.content, "补一句说明");
  assert.equal(local.status, "queued");
  assert.equal(local.mode, "queue", "本地乐观队列项也带默认排队模式");
  assert.equal(local.id, `queued-${T0}-1`);
  assert.equal(local.created_at, new Date(T0).toISOString());
  assert.deepEqual(composerLogic.addQueuedItem([], local).map((item) => item.id), [local.id]);

  assert.deepEqual(
    composerLogic.buildComposerSendPayload({ text: " 你好 ", spaceId: "d1", skillIds: ["s1"], modelId: "m1" }),
    { content_text: "你好", space_id: "d1", runtime_env: "cloud", permission_tier: "ask_before_write", skill_ids: ["s1"], model_id: "m1" },
  );
  assert.deepEqual(
    composerLogic.buildComposerSendPayload({ text: "跑一下", spaceId: "d1", runtimeEnv: "cloud", permissionTier: "auto_write", skillIds: [], modelId: "m2" }),
    { content_text: "跑一下", space_id: "d1", runtime_env: "cloud", permission_tier: "auto_write", skill_ids: [], model_id: "m2" },
  );
  assert.equal(composerLogic.buildComposerSendPayload({ text: "   ", spaceId: "d1", modelId: "m1" }), null);
  assert.equal(composerLogic.buildComposerSendPayload({ text: "你好", spaceId: "  ", modelId: "m1" }), null, "未选空间不得构造发送负载");
});

test("SSR UnifiedComposer：空间 / 云电脑（本地电脑禁用）/ 权限档位 / 技能 / 模型 / 语音 / 消耗 / 待发送队列", () => {
  const baseProps = {
    spaces: [{ id: "d1", name: "产品协作空间" }, { id: "d2", name: "个人空间" }],
    spaceId: "d1",
    skills: [{ id: "s1", name: "拆解任务" }, { id: "s2", name: "写周报" }],
    selectedSkillIds: ["s1", "s2"],
    models: [{ id: "m1", label: "默认文本模型" }, { id: "m2", label: "长上下文模型" }],
    modelId: "m1",
    consumption: { tokens_in: 9000, tokens_out: 3345, cost_cents: 18 },
    queue: [
      { id: "q1", content: "运行结束后提醒我复查", status: "queued" },
      { id: "q2", content: "已经被追加的消息", status: "promoted" },
    ],
    running: true,
    speechSupported: true,
    value: "",
    onSend: () => {},
  };
  const html = render(UnifiedComposer, baseProps);
  // 顶部消耗 + 当前环境
  assert.ok(html.includes("本次已用 1.2万 tokens · 约 ¥0.18"));
  assert.ok(html.includes("aria-label=\"本次消耗\""));
  // 空间 / 模型 / 权限档位 / 运行环境（含原生 select 兜底）
  assert.ok(html.includes("aria-label=\"选择空间\""));
  assert.ok(html.includes("产品协作空间"));
  assert.ok(html.includes("个人空间"));
  assert.ok(html.includes("aria-label=\"选择模型\""));
  assert.ok(html.includes("默认文本模型"));
  assert.ok(html.includes("aria-label=\"权限档位\""));
  assert.ok(html.includes("确认后写入"));
  assert.ok(html.includes("aria-label=\"运行环境\""));
  assert.ok(html.includes("云电脑"));
  assert.match(html, /<option value="local" disabled="">\s*本地电脑\s*<\/option>/, "本地电脑必须是只读禁用说明位");
  assert.ok(html.includes("aria-label=\"运行环境说明\""));
  // 技能多选入口
  assert.ok(html.includes("aria-label=\"选择技能\""));
  assert.ok(html.includes("技能 2"));
  // 语音按钮
  const voiceTag = tagFor(html, "语音输入");
  assert.ok(voiceTag.length > 0 && !hasDisabledAttr(voiceTag), "支持语音时语音按钮可点");
  assert.ok(html.includes("aria-label=\"输入消息\""));
  // 待发送队列：只显示 queued 项，有「追加到本次」与「× 撤回」
  assert.ok(html.includes("aria-label=\"待发送队列\""));
  assert.ok(html.includes("待发送 1 条"));
  assert.ok(html.includes("运行结束后提醒我复查"));
  assert.ok(html.includes("追加到本次"));
  assert.ok(html.includes("aria-label=\"撤回待发送消息：运行结束后提醒我复查\""));
  assert.ok(!html.includes("已经被追加的消息"), "已追加（promoted）的不再出现在待发送队列");
  assert.ok(!html.includes("待发送 2 条"));
  // 运行中：发送按钮进入待发送队列
  const enqueueTag = tagFor(html, "加入待发送队列");
  assert.ok(enqueueTag.length > 0);
  assert.ok(hasDisabledAttr(enqueueTag), "空草稿时按钮禁用");
  assert.ok(!html.includes("<script"));
});

test("SSR UnifiedComposer：空闲态可发送、无消耗空文案、不支持语音时禁用、无队列不渲染队列卡", () => {
  const props = {
    spaces: [{ id: "d1", name: "产品协作空间" }],
    spaceId: "d1",
    models: [{ id: "m1", label: "默认文本模型" }],
    modelId: "m1",
    value: "帮我写周报",
    running: false,
    speechSupported: false,
    queue: [],
    onChange: () => {},
    onSend: () => {},
  };
  const html = render(UnifiedComposer, props);
  assert.ok(html.includes("本次尚未消耗 tokens"));
  assert.ok(!html.includes("aria-label=\"待发送队列\""));
  const sendTag = tagFor(html, "发送");
  assert.ok(sendTag.length > 0);
  assert.ok(!hasDisabledAttr(sendTag), "有草稿且空闲时可发送");
  const voiceTag = tagFor(html, "语音输入");
  assert.ok(hasDisabledAttr(voiceTag), "浏览器不支持语音时按钮禁用");
  // 技能列表为空 → 技能按钮禁用且显示「技能」
  assert.ok(html.includes("aria-label=\"选择技能\""));
  assert.ok(html.includes(">技能<"));

  const listening = render(UnifiedComposer, { ...props, speechSupported: true, listening: true, onToggleVoice: () => {} });
  assert.ok(listening.includes("aria-label=\"停止语音输入\""));
});

/* ------------------------------------------------------------------------- *
 * 7. 静态扫描：边界 / 安全 / 依赖白名单
 * ------------------------------------------------------------------------- */

const LANE_D_FILES = [
  "src/components/run-progress/runProgressLogic.ts",
  "src/components/run-progress/EvidenceTag.tsx",
  "src/components/run-progress/WaterfallTimeline.tsx",
  "src/components/run-progress/RunProgressCard.tsx",
  "src/components/run-progress/ReportPreviewCard.tsx",
  "src/components/run-progress/useRunEventStream.ts",
  "src/components/space-chat/spaceChatLogic.ts",
  "src/components/space-chat/ProposalRefCard.tsx",
  "src/components/space-chat/SpaceChatMessageItem.tsx",
  "src/components/space-chat/SpaceChatPanel.tsx",
  "src/components/composer/composerLogic.ts",
  "src/components/composer/UnifiedComposer.tsx",
  "src/lib/space-chat-api.ts",
];
const readLaneFile = (rel) => fs.readFileSync(path.join(consoleRoot, rel), "utf8");
function stripComments(source) {
  return source.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");
}

test("静态边界：禁 dangerouslySetInnerHTML / 内联脚本 / 外网 CDN / !important / emoji 图标", () => {
  for (const rel of LANE_D_FILES) {
    const source = readLaneFile(rel);
    assert.ok(!/dangerouslySetInnerHTML|\.innerHTML\s*=/.test(source), `${rel} 不得出现 dangerouslySetInnerHTML / innerHTML`);
    assert.ok(!/<script/i.test(source), `${rel} 不得内联 <script>`);
    assert.ok(!/https?:\/\//i.test(source), `${rel} 不得出现外链（CDN / 远程脚本）`);
    assert.ok(!/cdn\.|unpkg|jsdelivr|cdnjs|googleapis/i.test(source), `${rel} 不得引用外部 CDN`);
    assert.ok(!/!important/.test(source), `${rel} 不得使用 !important`);
    assert.ok(!/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\u{1F000}-\u{1F2FF}\u{FE0F}]/u.test(source), `${rel} 不得使用 emoji / 卡通图标`);
  }
  const reportSource = readLaneFile("src/components/run-progress/ReportPreviewCard.tsx");
  assert.ok(reportSource.includes("export const REPORT_IFRAME_SANDBOX = \"allow-downloads\""));
  assert.ok(reportSource.includes("sandbox={REPORT_IFRAME_SANDBOX}"));
  assert.ok(reportSource.includes("srcDoc={trimmed}"));
  assert.ok(!/allow-scripts|allow-same-origin|allow-top-navigation|allow-forms|allow-popups/.test(reportSource));
});

test("静态边界：设计系统 —— 无 indigo/purple/violet/渐变/毛玻璃；裸 hex 只用既有 Token 色", () => {
  const allowedHex = new Set(["#0071e3", "#0062c4", "#6e6e73", "#fafafa"]);
  for (const rel of LANE_D_FILES) {
    const source = readLaneFile(rel);
    assert.ok(!/\b(indigo|purple|violet)-/.test(source), `${rel} 不得使用 indigo/purple/violet`);
    assert.ok(!/bg-gradient|backdrop-blur|\b(from|via|to)-(white|black|transparent|[a-z]+-\d{2,3})\b/.test(source), `${rel} 不得使用渐变或毛玻璃`);
    for (const match of source.matchAll(/\[(#[0-9a-fA-F]{3,8})\]/g)) {
      assert.ok(allowedHex.has(match[1].toLowerCase()), `${rel} 出现 Token 之外的随机 hex：${match[1]}`);
    }
  }
});

test("静态边界：无第三方竞品品牌词", () => {
  const brandPattern = /feishu|飞书|lark|wechat|微信|weixin|钉钉|dingtalk|slack|notion|jira|trello|asana|discord|telegram|whatsapp|zoom|腾讯会议|企业微信|microsoft/i;
  for (const rel of LANE_D_FILES) {
    assert.ok(!brandPattern.test(readLaneFile(rel)), `${rel} 出现第三方品牌词`);
  }
  const harnessReadme = fs.readFileSync(path.join(consoleRoot, "..", "harness", "web-chat", "README.md"), "utf8");
  assert.ok(!brandPattern.test(harnessReadme), "harness/web-chat/README.md 出现第三方品牌词");
});

test("静态边界：无卡通动物 / 机器人 / 表情类图标；harness README 声明的 harnessBase 透传确有实现", () => {
  const forbiddenIcon = /^(Bot|Cat|Dog|Bird|Rabbit|Turtle|Squirrel|Fish|Bug|PawPrint|Snail|Panda|Bear|Rat|PiggyBank|Bone|Egg|Ghost|Smile|Laugh|Heart|Sparkles|PartyPopper)$/;
  for (const rel of LANE_D_FILES) {
    const source = readLaneFile(rel);
    for (const match of source.matchAll(/import\s*\{([^}]+)\}\s*from\s*"lucide-react"/g)) {
      for (const raw of match[1].split(",")) {
        const name = raw.trim().split(/\s+as\s+/)[0];
        assert.ok(!forbiddenIcon.test(name), `${rel} 使用了卡通化图标：${name}`);
      }
    }
  }
  const harnessReadme = fs.readFileSync(path.join(consoleRoot, "..", "harness", "web-chat", "README.md"), "utf8");
  assert.ok(harnessReadme.includes("harnessBase"), "README 声明 harnessBase 可注入");
  assert.ok(readLaneFile("src/components/space-chat/SpaceChatPanel.tsx").includes("harnessBase = \"\""), "SpaceChatPanel 必须真的接收 harnessBase");
  assert.ok(readLaneFile("src/components/space-chat/SpaceChatPanel.tsx").includes(", harnessBase })"), "SpaceChatPanel 必须把 harnessBase 传给 resume");
});

test("静态边界：站内轻群聊严守 6 项边界（不出现越界社交/音视频能力）", () => {
  const spaceChatDir = path.join(srcRoot, "components", "space-chat");
  const files = fs.readdirSync(spaceChatDir).filter((name) => /\.(ts|tsx)$/.test(name));
  assert.deepEqual(files.sort(), ["ProposalRefCard.tsx", "SpaceChatMessageItem.tsx", "SpaceChatPanel.tsx", "SpaceChatWorkspace.tsx", "spaceChatLogic.ts"]);
  const forbidden = /getUserMedia|RTCPeerConnection|MediaRecorder|朋友圈|表情|好友|已读|音视频|通话|sticker|emoji|moments|read_receipt/i;
  const forbiddenTag = /<(audio|video)\b/i;
  for (const name of files) {
    const code = stripComments(fs.readFileSync(path.join(spaceChatDir, name), "utf8"));
    assert.ok(!forbidden.test(code), `${name} 触碰 6 项边界外的能力`);
    assert.ok(!forbiddenTag.test(code), `${name} 不得嵌入音视频标签`);
    assert.ok(!/https?:\/\//i.test(code), `${name} 不得外链`);
  }
});

test("静态边界：组件导入只允许 react / lucide-react / @/components/ui / @/lib/* / 相对路径", () => {
  const allowed = /^(react|react-dom|lucide-react|@\/components\/ui|@\/lib\/(space-chat-api|sse)|\.{1,2}\/.+)$/;
  for (const rel of LANE_D_FILES) {
    const source = readLaneFile(rel);
    const specifiers = [...source.matchAll(/from\s+"([^"]+)"/g)].map((m) => m[1]);
    for (const spec of specifiers) {
      assert.match(spec, allowed, `${rel} 导入了白名单之外的模块：${spec}`);
    }
    assert.ok(!/require\(/.test(source), `${rel} 不得使用 require`);
  }
});

test("静态契约：space-chat-api 路径与冻结契约一致，SSE 订阅路径只有一处定义", () => {
  const apiSource = readLaneFile("src/lib/space-chat-api.ts");
  assert.ok(apiSource.includes("/chat"));
  assert.ok(apiSource.includes("/messages?"));
  assert.ok(apiSource.includes("/collab/proposals/"));
  assert.ok(apiSource.includes("/decide"));
  assert.ok(apiSource.includes("/api/harness") === false || apiSource.includes("HARNESS_PREFIX = \"/api/harness\""));
  assert.ok(apiSource.includes("/runs/"));
  assert.ok(apiSource.includes("/inbox"));
  assert.ok(apiSource.includes("/promote"));
  assert.ok(apiSource.includes("/resume"));
  assert.ok(apiSource.includes("/events"));
  assert.ok(apiSource.includes("\"queue\""));
  assert.ok(apiSource.includes("text/event-stream"));
  assert.ok(apiSource.includes("Last-Event-ID"));
  assert.ok(apiSource.includes("Authorization"));
  assert.ok(apiSource.includes("/api/v1"));
  const eventsMentions = [...apiSource.matchAll(/\/events/g)].length;
  assert.equal(eventsMentions, 2, "/events 仅出现在契约异议注释与 runEventsPath 两处");
});

/* ------------------------------------------------------------------------- *
 * 8. space-chat-api 客户端（临时编译 + fetch 桩）
 * ------------------------------------------------------------------------- */

async function loadApiClient() {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "lane-d-api-"));
  for (const name of ["sse", "space-chat-api"]) {
    const source = fs.readFileSync(path.join(srcRoot, "lib", `${name}.ts`), "utf8");
    const output = ts.transpileModule(source, {
      fileName: `${name}.ts`,
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, esModuleInterop: true },
    }).outputText;
    fs.writeFileSync(path.join(tmpDir, `${name}.js`), output);
  }
  return { client: require(path.join(tmpDir, "space-chat-api.js")), tmpDir };
}

test("API 客户端：路径构造与响应规整", async () => {
  const { client, tmpDir } = await loadApiClient();
  try {
    assert.equal(client.API_BASE, "/api/v1");
    assert.equal(client.HARNESS_PREFIX, "/api/harness");
    assert.equal(client.chatBase("d 1"), "/api/v1/drawers/d%201/chat");
    assert.equal(client.chatMessagesPath("d1"), "/api/v1/drawers/d1/chat/messages?limit=50");
    assert.equal(client.chatMessagesPath("d1", { cursor: "c 2", limit: 20 }), "/api/v1/drawers/d1/chat/messages?cursor=c+2&limit=20");
    assert.equal(client.chatSendPath("d1"), "/api/v1/drawers/d1/chat/messages");
    assert.equal(client.proposalDecidePath("d1", "p 1"), "/api/v1/drawers/d1/collab/proposals/p%201/decide");
    assert.equal(client.inboxPath("run 1"), "/api/harness/runs/run%201/inbox");
    assert.equal(client.resumePath("r1"), "/api/harness/runs/r1/resume");
    assert.equal(client.runEventsPath("r1"), "/api/harness/runs/r1/events");
    assert.equal(client.harnessUrl("/api/harness/runs/r1/inbox", "https://gateway.example/"), "https://gateway.example/api/harness/runs/r1/inbox");
    assert.equal(client.harnessUrl("/api/harness/runs/r1/inbox", ""), "/api/harness/runs/r1/inbox");
    assert.equal(client.assetContentPath("a 1"), "/api/v1/assets/a%201/content");
    assert.equal(client.drawerAssetsPath("d 1"), "/api/v1/drawers/d%201/assets");
    assert.deepEqual(client.buildInboxCreateBody("补充一句"), { content: "补充一句", mode: "queue" });

    assert.deepEqual(client.normalizeChatMessagePage({ messages: [{ id: "m1" }, { nope: 1 }], next_cursor: "c2" }), { messages: [{ id: "m1" }], next_cursor: "c2" });
    assert.deepEqual(client.normalizeChatMessagePage([{ id: "m2" }]), { messages: [{ id: "m2" }], next_cursor: null });
    assert.deepEqual(client.normalizeChatMessagePage({ items: [{ id: "m3" }], nextCursor: "c3" }), { messages: [{ id: "m3" }], next_cursor: "c3" });
    assert.deepEqual(client.normalizeChatMessagePage(null), { messages: [], next_cursor: null });
    assert.deepEqual(client.normalizeInboxItems({ items: [{ id: "i1", content: "x", status: "queued" }, {}] }).map((item) => item.id), ["i1"]);
    assert.deepEqual(client.normalizeInboxItems([{ id: "i2", content: "y", status: "queued" }]).map((item) => item.id), ["i2"]);
    assert.deepEqual(client.normalizeInboxItems({ inbox: [{ id: "i3", content: "z", status: "queued" }] }).map((item) => item.id), ["i3"]);
    assert.equal(client.isRunEventWire({ type: "run_started", run_id: "r1" }), true);
    assert.equal(client.isRunEventWire({ type: "run_started" }), false);
    assert.equal(client.isRunEventWire({ run_id: "r1" }), false);

    assert.equal(client.safeReportFileName("协作/周报:终稿"), "协作 周报 终稿.html");
    assert.equal(client.safeReportFileName("report.HTML"), "report.HTML");
    assert.equal(client.safeReportFileName("   "), "report.html");
    assert.equal(client.downloadHtmlFile("周报", "<h1>x</h1>"), false, "Node 环境无 DOM，返回 false 不抛错");
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("API 客户端：轻群聊列表 / 发送（Bearer、JSON、403 与断网错误）", async () => {
  const { client, tmpDir } = await loadApiClient();
  const originalFetch = globalThis.fetch;
  try {
    const calls = [];
    const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
    globalThis.fetch = async (url, init = {}) => {
      calls.push({ url: String(url), init });
      if (String(url).includes("/chat/messages") && init.method === "POST") {
        return json({ message: { id: "m-new", sender_type: "user", msg_type: "ai_command", content_text: "@助手 拆解", created_at: "2027-01-01T01:00:00Z" } });
      }
      if (String(url).includes("/chat/messages")) return json({ messages: [{ id: "m1" }], next_cursor: null });
      return json({});
    };

    const sent = await client.sendChatMessage("tok-1", "d1", { content_text: "@助手 拆解", msg_type: "ai_command", mentions_assistant: true });
    assert.equal(sent.id, "m-new", "必须解包 {message} 信封");
    assert.equal(calls[0].url, "/api/v1/drawers/d1/chat/messages");
    assert.equal(calls[0].init.method, "POST");
    assert.equal(new Headers(calls[0].init.headers).get("Authorization"), "Bearer tok-1");
    assert.equal(new Headers(calls[0].init.headers).get("Content-Type"), "application/json");
    assert.deepEqual(JSON.parse(calls[0].init.body), { content_text: "@助手 拆解", msg_type: "ai_command", mentions_assistant: true });

    const page = await client.listChatMessages("tok-1", "d1", { cursor: "c1", limit: 10 });
    assert.equal(calls[1].url, "/api/v1/drawers/d1/chat/messages?cursor=c1&limit=10");
    assert.equal(calls[1].init.method, "GET");
    assert.deepEqual(page.messages.map((m) => m.id), ["m1"]);

    globalThis.fetch = async () => json({ detail: "你已被移出该空间" }, 403);
    await assert.rejects(
      () => client.sendChatMessage("tok-1", "d1", { content_text: "x", msg_type: "text" }),
      (err) => {
        assert.equal(err.name, "SpaceChatApiError");
        assert.equal(err.status, 403);
        assert.equal(err.message, "你已被移出该空间");
        return true;
      },
    );

    globalThis.fetch = async () => {
      throw new TypeError("fetch failed");
    };
    await assert.rejects(
      () => client.listChatMessages("tok-1", "d1"),
      (err) => err.status === 0 && err.message.includes("无法连接服务"),
    );

    // 解包 {item} 信封 + 204
    globalThis.fetch = async (url, init = {}) => {
      if (String(url).endsWith("/promote")) return json({ item: { id: "i1", content: "x", status: "promoted" } });
      if (init.method === "POST") return json({ id: "i1", content: "x", status: "queued" });
      if (init.method === "GET") return json({ items: [{ id: "i2", content: "y", status: "queued" }] });
      return new Response(null, { status: 204 });
    };
    const queued = await client.enqueueInboxItem("tok", "run_1", "等我回来再看");
    assert.equal(queued.id, "i1");
    assert.deepEqual(client.normalizeInboxItems(await client.listInbox("tok", "run_1")).map((i) => i.id), ["i2"]);
    const promoted = await client.promoteInboxItem("tok", "run_1", "i1");
    assert.equal(promoted.status, "promoted");
    await client.cancelInboxItem("tok", "run_1", "i1");

    // 200 空响应体（DELETE 返回 200 无 body）不能当 JSON 解析失败误报
    globalThis.fetch = async () => new Response("", { status: 200 });
    await client.cancelInboxItem("tok", "run_1", "i1");
    assert.deepEqual(await client.listChatMessages("tok", "d1"), { messages: [], next_cursor: null });

    // 200 但返回 HTML 等非 JSON 内容：抛出可读错误，不能把垃圾当数据
    globalThis.fetch = async () => new Response("<html>bad gateway</html>", { status: 200 });
    await assert.rejects(
      () => client.listChatMessages("tok", "d1"),
      (err) => err.status === 200 && err.message.includes("无法解析"),
    );
  } finally {
    globalThis.fetch = originalFetch;
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("API 客户端：inbox / decide / resume 路径与请求体；resume 失败不回滚决策；409 过期抛出", async () => {
  const { client, tmpDir } = await loadApiClient();
  const originalFetch = globalThis.fetch;
  try {
    const calls = [];
    const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
    globalThis.fetch = async (url, init = {}) => {
      calls.push({ url: String(url), init });
      const u = String(url);
      if (u.endsWith("/promote")) return json({ id: "i1", content: "x", status: "promoted" });
      if (u.endsWith("/inbox") && init.method === "POST") return json({ id: "i1", content: "x", status: "queued" });
      if (u.endsWith("/inbox") && init.method === "GET") return json({ items: [] });
      if (u.includes("/decide")) return json({ status: "approved" });
      if (u.includes("/resume")) return json({ ok: true });
      return new Response(null, { status: 204 });
    };

    await client.enqueueInboxItem("tok", "run_1", "等我回来再看");
    assert.equal(calls[0].url, "/api/harness/runs/run_1/inbox");
    assert.deepEqual(JSON.parse(calls[0].init.body), { content: "等我回来再看", mode: "queue" });
    await client.promoteInboxItem("tok", "run_1", "i1");
    assert.equal(calls[1].url, "/api/harness/runs/run_1/inbox/i1/promote");
    assert.equal(calls[1].init.method, "POST");
    await client.cancelInboxItem("tok", "run_1", "i1");
    assert.equal(calls[2].url, "/api/harness/runs/run_1/inbox/i1");
    assert.equal(calls[2].init.method, "DELETE");
    assert.equal(new Headers(calls[2].init.headers).get("Authorization"), "Bearer tok");
    assert.equal(new Headers(calls[2].init.headers).get("Content-Type"), null, "无 body 不带 Content-Type");

    calls.length = 0;
    const result = await client.decideProposalAndResume("tok", "d 1", "prop_1", "counter_propose", { counterNote: "拆成两步", runId: "run 1" });
    assert.equal(result.resumed, true);
    assert.equal(result.resumeError, null);
    assert.equal(calls.length, 2);
    assert.equal(calls[0].url, "/api/v1/drawers/d%201/collab/proposals/prop_1/decide");
    assert.deepEqual(JSON.parse(calls[0].init.body), { action: "counter_propose", counter_note: "拆成两步" });
    assert.equal(calls[1].url, "/api/harness/runs/run%201/resume");
    assert.deepEqual(JSON.parse(calls[1].init.body), { proposal_id: "prop_1", action: "counter_propose", counter_note: "拆成两步" });

    // approve 不带 counter_note；无 runId 只调 decide
    calls.length = 0;
    const noRun = await client.decideProposalAndResume("tok", "d1", "prop_2", "approve", { counterNote: "忽略", runId: null });
    assert.equal(noRun.resumed, false);
    assert.equal(calls.length, 1);
    assert.deepEqual(JSON.parse(calls[0].init.body), { action: "approve" });

    // resume 失败：决策已生效，返回 resumeError 供面板提示
    globalThis.fetch = async (url, init = {}) => {
      calls.push({ url: String(url), init });
      if (String(url).includes("/resume")) return json({ detail: "harness down" }, 503);
      return json({ status: "approved" });
    };
    calls.length = 0;
    const partial = await client.decideProposalAndResume("tok", "d1", "prop_1", "approve", { runId: "run_1" });
    assert.equal(partial.resumed, false);
    assert.equal(partial.resumeError, "harness down");
    assert.equal(calls.length, 2);

    // 409 过期：有 runId 时通知 Harness 收尾（防 run 卡在 awaiting_approval），仍抛出原 409；即使 resume 失败也保留 409
    globalThis.fetch = async (url, init = {}) => {
      calls.push({ url: String(url), init });
      if (String(url).includes("/resume")) return json({ status: "accepted" }, 202);
      return json({ detail: "提案已过期" }, 409);
    };
    calls.length = 0;
    await assert.rejects(
      () => client.decideProposalAndResume("tok", "d1", "prop_1", "approve", { runId: "run_1" }),
      (err) => err.status === 409 && err.message === "提案已过期",
    );
    assert.equal(calls.length, 2, "409 且带 runId 时需通知 Harness 收尾");
    assert.equal(calls[1].url, "/api/harness/runs/run_1/resume");

    globalThis.fetch = async (url, init = {}) => {
      calls.push({ url: String(url), init });
      if (String(url).includes("/resume")) return json({ detail: "harness down" }, 503);
      return json({ detail: "提案已过期" }, 409);
    };
    calls.length = 0;
    await assert.rejects(
      () => client.decideProposalAndResume("tok", "d1", "prop_1", "approve", { runId: "run_1" }),
      (err) => err.status === 409 && err.message === "提案已过期",
    );
    assert.equal(calls.length, 2);

    calls.length = 0;
    await assert.rejects(
      () => client.decideProposalAndResume("tok", "d1", "prop_1", "approve", { runId: null }),
      (err) => err.status === 409 && err.message === "提案已过期",
    );
    assert.equal(calls.length, 1, "无 runId 时 409 只调 decide");
  } finally {
    globalThis.fetch = originalFetch;
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("API 客户端：报告读取 / 回存空间（multipart 上传，复用底座 assets 接口）", async () => {
  const { client, tmpDir } = await loadApiClient();
  const originalFetch = globalThis.fetch;
  try {
    const calls = [];
    const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
    globalThis.fetch = async (url, init = {}) => {
      calls.push({ url: String(url), init });
      if (String(url).includes("/content")) return new Response("<h1>周报</h1>", { status: 200, headers: { "content-type": "text/html" } });
      return json({ id: "asset_saved_1" });
    };

    const html = await client.fetchReportHtml("tok-r", "asset r1");
    assert.equal(html, "<h1>周报</h1>");
    assert.equal(calls[0].url, "/api/v1/assets/asset%20r1/content");
    assert.equal(new Headers(calls[0].init.headers).get("Authorization"), "Bearer tok-r");

    const saved = await client.saveReportToSpace("tok-r", "d 1", { html: "<h1>周报</h1>", title: "协作空间周报", collectionId: "col_1" });
    assert.deepEqual(saved, { asset_id: "asset_saved_1" });
    assert.equal(calls[1].url, "/api/v1/drawers/d%201/assets");
    assert.equal(calls[1].init.method, "POST");
    const form = calls[1].init.body;
    assert.ok(form instanceof FormData, "回存空间走 multipart FormData");
    const file = form.get("file");
    assert.equal(file.name, "协作空间周报.html");
    assert.equal(file.type, "text/html;charset=utf-8");
    assert.equal(await file.text(), "<h1>周报</h1>");
    assert.equal(form.get("collection_id"), "col_1");
    assert.equal(new Headers(calls[1].init.headers).get("Authorization"), "Bearer tok-r");
    assert.equal(new Headers(calls[1].init.headers).get("Content-Type"), null, "FormData 不能强设 Content-Type");

    globalThis.fetch = async () => json({ detail: "无权限" }, 403);
    await assert.rejects(() => client.fetchReportHtml("tok-r", "asset_r1"), (err) => err.status === 403 && err.message === "无权限");
  } finally {
    globalThis.fetch = originalFetch;
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("API 客户端：SSE 运行事件流（订阅路径 / Authorization / Last-Event-ID / 坏 JSON 跳过 / 接入状态机）", async () => {
  const { client, tmpDir } = await loadApiClient();
  const originalFetch = globalThis.fetch;
  try {
    const sseText = [
      `event: run_event\ndata: ${JSON.stringify({ event_id: "e1", run_id: "run_1", thread_id: "t", seq: 1, type: "run_started", ts: "2027-01-01T01:00:00Z" })}\n\n`,
      `data: ${JSON.stringify({ event_id: "e2", run_id: "run_1", thread_id: "t", seq: 2, type: "step_started", ts: "2027-01-01T01:00:00Z", step_id: "s1", step_label: "拆解任务依赖" })}\n\n`,
      "data: {not-json\n\n",
      `data: ${JSON.stringify({ hello: "world" })}\n\n`,
      "event: ping\ndata: {}\n\n",
      `data: ${JSON.stringify({ event_id: "e3", run_id: "run_1", thread_id: "t", seq: 3, type: "run_finished", ts: "2027-01-01T01:00:02Z", status: "done" })}\n\n`,
    ].join("");
    let streamCall = null;
    globalThis.fetch = async (url, init = {}) => {
      streamCall = { url: String(url), init };
      return new Response(sseText, { status: 200, headers: { "content-type": "text/event-stream" } });
    };
    const received = [];
    const malformed = [];
    const controller = new AbortController();
    await client.streamRunEvents({
      token: "tok-s",
      runId: "run 1",
      signal: controller.signal,
      lastEventId: 5,
      onEvent: (event) => received.push(event),
      onMalformed: (raw) => malformed.push(raw),
    });
    assert.equal(streamCall.url, "/api/harness/runs/run%201/events");
    assert.equal(streamCall.init.method, "GET");
    assert.equal(new Headers(streamCall.init.headers).get("Accept"), "text/event-stream");
    assert.equal(new Headers(streamCall.init.headers).get("Authorization"), "Bearer tok-s");
    assert.equal(new Headers(streamCall.init.headers).get("Last-Event-ID"), "5");
    assert.deepEqual(received.map((event) => event.type), ["run_started", "step_started", "run_finished"]);
    assert.equal(malformed.length, 2);
    assert.ok(malformed.includes("{not-json"));

    // 事件流接进度状态机：等待步骤在 run_finished 时收口为已完成
    const state = received.reduce(
      (acc, wire) => progressLogic.applyRunEvent(acc, progressLogic.normalizeRunEvent(wire)),
      progressLogic.emptyRunProgress("run_1"),
    );
    assert.equal(state.status, "done");
    assert.equal(state.steps.length, 1);
    assert.equal(state.steps[0].label, "拆解任务依赖");
    assert.equal(state.steps[0].status, "done");
    assert.equal(state.steps[0].durationMs, 2000);

    // 错误响应（如 403）抛出带 status 的错误
    globalThis.fetch = async () => new Response(JSON.stringify({ detail: "无权限订阅" }), { status: 403, headers: { "content-type": "application/json" } });
    await assert.rejects(
      () => client.streamRunEvents({ token: "tok-s", runId: "run_1", signal: new AbortController().signal, onEvent: () => {} }),
      (err) => err.status === 403 && err.message === "无权限订阅",
    );
  } finally {
    globalThis.fetch = originalFetch;
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
