import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

import { acceptanceProgress, goalTypeLabel } from "../collab-tasks/collabTasksLogic.ts";
import { getRuntimeEnvs, nextQueueMode, setQueuedItemMode } from "../composer/composerLogic.ts";
import { applyRunEvent, emptyRunProgress } from "../run-progress/runProgressLogic.ts";

const ROOT = path.resolve(import.meta.dirname, "..");

test("goal type labels and acceptance progress calculation", () => {
  assert.equal(goalTypeLabel("completion"), "完成型");
  assert.equal(goalTypeLabel("milestone"), "里程碑");
  assert.equal(goalTypeLabel("ongoing"), "持续推进");
  assert.deepEqual(
    acceptanceProgress([
      { id: "1", text: "a", done: true },
      { id: "2", text: "b", done: false },
    ]),
    { done: 1, total: 2, pct: 50 },
  );
});

test("composer runtime envs gate local PC cleanly and toggle queue/steer mode", () => {
  const webEnvs = getRuntimeEnvs(false);
  assert.equal(webEnvs.find((e) => e.id === "local").available, false);
  const desktopEnvs = getRuntimeEnvs(true);
  assert.equal(desktopEnvs.find((e) => e.id === "local").available, true);

  assert.equal(nextQueueMode("queue"), "steer");
  assert.equal(nextQueueMode("steer"), "queue");
  const updated = setQueuedItemMode([{ id: "i1", content: "hi", status: "queued", mode: "queue" }], "i1", "steer");
  assert.equal(updated[0].mode, "steer");
});

test("run progress reducer tracks attempt, hosting tier, tools_ready, usage, steering and action gate", () => {
  let state = emptyRunProgress("run_1", "thread_1");
  state = applyRunEvent(state, {
    event_id: "e1", run_id: "run_1", thread_id: "thread_1", seq: 1, type: "run_started",
    ts: "2027-01-01T10:00:00Z", payload: { attempt_number: 3, hosting_tier: "cloud_auto" },
  });
  state = applyRunEvent(state, {
    event_id: "e2", run_id: "run_1", thread_id: "thread_1", seq: 2, type: "tool_call",
    ts: "2027-01-01T10:00:01Z", payload: { kind: "tools_ready", tool_count: 5, tools: [{ name: "collab.search", label: "资料检索", risk: "read", allowed: true }] },
  });
  state = applyRunEvent(state, {
    event_id: "e3", run_id: "run_1", thread_id: "thread_1", seq: 3, type: "queue_updated",
    ts: "2027-01-01T10:00:02Z", payload: { action: "steering_injected", count: 2 },
  });
  state = applyRunEvent(state, {
    event_id: "e4", run_id: "run_1", thread_id: "thread_1", seq: 4, type: "awaiting_approval",
    ts: "2027-01-01T10:00:03Z",
    payload: { gate_kind: "external_action", gate_id: "gate_1", title: "群内公告", summary: "发布公告", target_label: "研发空间" },
  });
  state = applyRunEvent(state, {
    event_id: "e5", run_id: "run_1", thread_id: "thread_1", seq: 5, type: "tool_call",
    ts: "2027-01-01T10:00:04Z", payload: { kind: "action_gate_resolved", gate_id: "gate_1", action: "approve", executed: true },
  });
  state = applyRunEvent(state, {
    event_id: "e6", run_id: "run_1", thread_id: "thread_1", seq: 6, type: "run_finished",
    ts: "2027-01-01T10:00:05Z", payload: { usage: { tokens_in: 120, tokens_out: 80, total_tokens: 200, cost_cents: null } },
  });

  assert.equal(state.attemptNumber, 3);
  assert.equal(state.hostingTier, "cloud_auto");
  assert.equal(state.toolsReady.toolCount, 5);
  assert.equal(state.steeringCount, 2);
  assert.equal(state.pendingActionGate.status, "approved");
  assert.equal(state.pendingActionGate.executed, true);
  assert.equal(state.usage.totalTokens, 200);
});

test("new UI components obey UI v4 brand neutrality and safety rules", () => {
  const files = [
    "collab-tasks/GoalOverviewCard.tsx",
    "collab-tasks/TeamProgressView.tsx",
    "run-progress/ActionGateCard.tsx",
    "composer/FloatingVoiceCapsule.tsx",
    "composer/ScreenshotCropModal.tsx",
  ];
  for (const rel of files) {
    const src = fs.readFileSync(path.join(ROOT, rel), "utf8");
    assert.ok(!/carrygo|kango|凯瑞狗/i.test(src), `${rel} contains banned brand word`);
    assert.ok(!/dangerouslySetInnerHTML/.test(src), `${rel} must not use dangerouslySetInnerHTML`);
  }
});
