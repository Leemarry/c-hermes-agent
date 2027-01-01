import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  executorKindLabel,
  filterTasksByQuickScope,
  isTaskDueSoon,
  outputFormatLabel,
} from "../collab-tasks/collabTasksLogic.ts";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const WEB_SRC = path.resolve(__dirname, "..", "..");

function makeTask(overrides = {}) {
  return {
    id: "t1",
    tenant_id: "tn",
    drawer_id: "dr",
    goal_id: "g1",
    title: "示例任务",
    description: "",
    assignee_user_id: null,
    assignee_user_ids: [],
    status: "todo",
    priority: "medium",
    due_at: null,
    kanban_order: 0,
    source_kind: "manual",
    executor_kind: "human",
    output_format: "html",
    origin_id: null,
    parent_asset_id: null,
    version: 1,
    created_by_user_id: "u1",
    created_by_agent_token_id: null,
    created_at: "2027-01-01T00:00:00Z",
    updated_at: "2027-01-01T00:00:00Z",
    ...overrides,
  };
}

test("W1 executor kind and output format labels are brand-neutral Chinese", () => {
  assert.equal(executorKindLabel("cloud_ai"), "AI 来做（云电脑）");
  assert.equal(executorKindLabel("ai_assist", true), "AI 打底");
  assert.equal(executorKindLabel("human"), "我来做");
  assert.equal(outputFormatLabel("txt"), "纯文本 TXT");
  assert.equal(outputFormatLabel("svg"), "矢量简图 SVG");
});

test("W4 quick scope filter separates mine, awaiting_review, and due_soon/overdue", () => {
  const now = Date.parse("2027-01-01T12:00:00Z");
  const tasks = [
    makeTask({ id: "a", assignee_user_id: "u1", assignee_user_ids: ["u1"], status: "todo", due_at: "2027-01-01T18:00:00Z" }),
    makeTask({ id: "b", assignee_user_id: "u2", assignee_user_ids: ["u2"], status: "waiting_approval", due_at: "2027-01-10T00:00:00Z" }),
    makeTask({ id: "c", assignee_user_id: "u2", assignee_user_ids: ["u2"], status: "in_progress", due_at: "2026-12-31T00:00:00Z" }),
    makeTask({ id: "d", assignee_user_id: "u1", assignee_user_ids: ["u1"], status: "done", due_at: "2026-12-30T00:00:00Z" }),
  ];
  assert.equal(isTaskDueSoon(tasks[0], now, 24), true);
  assert.equal(isTaskDueSoon(tasks[3], now, 24), false);
  assert.deepEqual(filterTasksByQuickScope(tasks, "mine", "u1", now).map((t) => t.id), ["a", "d"]);
  assert.deepEqual(filterTasksByQuickScope(tasks, "awaiting_review", "u1", now).map((t) => t.id), ["b"]);
  assert.deepEqual(filterTasksByQuickScope(tasks, "due_soon", "u1", now).map((t) => t.id), ["a", "c"]);
});

test("W1 and W7 UI components satisfy UI v4 safety and workflow visibility rules", () => {
  const files = [
    "components/collab-tasks/TaskDetailModal.tsx",
    "components/collab-tasks/GoalOverviewCard.tsx",
    "components/collab-tasks/FlowTemplatePanel.tsx",
    "components/collab-tasks/CollabTasksWorkspace.tsx",
  ];
  for (const rel of files) {
    const src = fs.readFileSync(path.join(WEB_SRC, rel), "utf8");
    assert.ok(!/carrygo|kango|凯瑞狗/i.test(src), `${rel} contains banned brand word`);
    assert.ok(!/dangerouslySetInnerHTML/.test(src), `${rel} must not use dangerouslySetInnerHTML`);
    assert.ok(!/text-\[10px\]/.test(src), `${rel} must not use text-[10px]`);
    assert.ok(!/\bh-3 w-3\b/.test(src), `${rel} must not use h-3 w-3`);
    assert.ok(!/<select\b/.test(src), `${rel} must use MenuSelect instead of native <select>`);
  }
  const detailSrc = fs.readFileSync(path.join(WEB_SRC, "components/collab-tasks/TaskDetailModal.tsx"), "utf8");
  assert.match(detailSrc, /让 AI 来做/);
  assert.match(detailSrc, /AI 先帮我准备/);
  assert.match(detailSrc, /task\.executor_kind === "cloud_ai" \|\| task\.executor_kind === "ai_assist"/);
  assert.match(detailSrc, /打回修改/);
  assert.match(detailSrc, /通过/);
  assert.doesNotMatch(detailSrc, /href=\{`\/api\/v1\/assets\/\$\{encodeURIComponent\(task\.deliverable_asset_id\)\}\/content/);
  assert.match(detailSrc, /onPreviewDeliverable/);

  const wsSrc = fs.readFileSync(path.join(WEB_SRC, "components/collab-tasks/CollabTasksWorkspace.tsx"), "utf8");
  assert.match(wsSrc, /PreviewWorkbench/);
  assert.match(wsSrc, /Authorization:\s*`Bearer \$\{token\}`/);

  const tplSrc = fs.readFileSync(path.join(WEB_SRC, "components/collab-tasks/FlowTemplatePanel.tsx"), "utf8");
  assert.match(tplSrc, /MAX_SPACE_TEMPLATES = 5/);
  assert.match(tplSrc, /套模板开工/);
  assert.match(tplSrc, /存为流程模板/);
});
