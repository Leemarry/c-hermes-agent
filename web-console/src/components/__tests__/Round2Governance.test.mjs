import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SRC_ROOT = path.resolve(__dirname, "../..");

function readSrc(rel) {
  return fs.readFileSync(path.join(SRC_ROOT, rel), "utf8");
}

test("W11-1 DrawerWorkspace exposes Space Fork button, modal and lineage badge", () => {
  const src = readSrc("components/DrawerWorkspace.tsx");
  assert.match(src, /派生空间 \(Fork\)/);
  assert.match(src, /api\.forkDrawer/);
  assert.match(src, /drawer\.forked_from_drawer_id/);
  assert.match(src, /origin_id/);
  assert.doesNotMatch(src, /dangerouslySetInnerHTML/);
});

test("W11-3 & W11-4 TenantOrgPanel exposes offboarding handover, dept transfer and group CRUD", () => {
  const src = readSrc("components/TenantOrgPanel.tsx");
  assert.match(src, /离职交接/);
  assert.match(src, /api\.offboardUser/);
  assert.match(src, /api\.updateUserDepartment/);
  assert.match(src, /api\.createGroup/);
  assert.match(src, /api\.updateGroupMembers/);
  assert.match(src, /api\.deleteGroup/);
  assert.doesNotMatch(src, /dangerouslySetInnerHTML/);
});

test("W11-2 AdminBizModulesPanel exposes External Event Subscriptions Webhook/SSE UI without vertical words", () => {
  const src = readSrc("components/AdminBizModulesPanel.tsx");
  assert.match(src, /外部事件订阅/);
  assert.match(src, /api\.createExternalEventSubscription/);
  assert.match(src, /api\.listExternalEventDeliveries/);
  assert.match(src, /api\.testExternalEventSubscription/);
  assert.match(src, /X-DrawerHub-Signature/);
  assert.doesNotMatch(src, /dangerouslySetInnerHTML/);
  for (const banned of ["按摩", "技师", "门店", "餐饮", "巡店", "报修工单"]) {
    assert.ok(!src.includes(banned), `Banned vertical term leaked: ${banned}`);
  }
});

test("W12-2 AdminBizModulesPanel exposes Harness Registry (local_private / Hermes / BYO) UI and API", () => {
  const src = readSrc("components/AdminBizModulesPanel.tsx");
  const apiSrc = readSrc("lib/api.ts");
  assert.match(src, /Harness 节点与生态接入/);
  assert.match(src, /X-Harness-Key/);
  assert.match(src, /api\.createHarnessRegistration/);
  assert.match(src, /api\.updateHarnessRegistration/);
  assert.match(src, /api\.deleteHarnessRegistration/);
  assert.match(apiSrc, /\/harness-registry/);
});

test("Multi-goal switcher bar and clear goal completion checklist in CollabTasksWorkspace & GoalOverviewCard", () => {
  const wsSrc = readSrc("components/collab-tasks/CollabTasksWorkspace.tsx");
  const cardSrc = readSrc("components/collab-tasks/GoalOverviewCard.tsx");
  assert.match(wsSrc, /aria-label="空间协作目标列表"/);
  assert.match(wsSrc, /\+ 新目标/);
  assert.match(wsSrc, /全选结项项并标记已完成/);
  assert.match(cardSrc, /目标结项清单/);
  assert.doesNotMatch(wsSrc, /dangerouslySetInnerHTML/);
  assert.doesNotMatch(cardSrc, /dangerouslySetInnerHTML/);
});
