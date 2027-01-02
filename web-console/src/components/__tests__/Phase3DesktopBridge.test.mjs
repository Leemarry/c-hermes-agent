import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

const ROOT = path.resolve(import.meta.dirname, "..", "..");

function readSrc(rel) {
  return fs.readFileSync(path.join(ROOT, rel), "utf8");
}

test("Phase 3: DesktopBridgePanel enforces single-dir whitelist, native confirmation redlines, and 3-step setup wizard", () => {
  const src = readSrc("components/DesktopBridgePanel.tsx");
  assert.match(src, /DESKTOP_SETUP_WIZARD_STEPS/);
  assert.match(src, /第 1 步/);
  assert.match(src, /第 2 步/);
  assert.match(src, /第 3 步/);
  assert.match(src, /单目录白名单/);
  assert.match(src, /10 层路径护栏/);
  assert.match(src, /require_confirm_write:\s*true/);
  assert.match(src, /require_confirm_exec:\s*true/);
  assert.match(src, /拒绝 \/ 允许/);
  assert.match(src, /revokeDesktopDevice/);
  assert.doesNotMatch(src, /full_disk|auto_approve/i);
});

test("Phase 3: EcosystemPanel mounts DesktopBridgePanel and uses updated shared-libs/integrations paths", () => {
  const figma = readSrc("components/FigmaCenters.tsx");
  assert.match(figma, /DesktopBridgePanel/);
  assert.match(figma, /shared-libs\/drawer-git-sync\/sync\.py/);
  assert.match(figma, /integrations\/workbuddy-connector\/workbuddy\.py/);
  assert.doesNotMatch(figma, /packages\/drawer-git-sync|plugins\/workbuddy-connector/);
});

test("Phase 2 refinement: CollabTasksWorkspace wires visualQa via X-Visual-Qa header and proxies forward x-visual-qa / x-device-token", () => {
  const ws = readSrc("components/collab-tasks/CollabTasksWorkspace.tsx");
  assert.match(ws, /X-Visual-Qa/);
  assert.match(ws, /visualQa/);

  const hub = readSrc("components/collab-tasks/CollabSpaceHub.tsx");
  assert.match(hub, /visual-qa:pass/);
  assert.match(hub, /downloadAsset/);

  const apiProxy = readSrc("app/api/v1/[...path]/route.ts");
  assert.match(apiProxy, /x-visual-qa/);

  const harnessProxy = readSrc("app/api/harness/[...path]/route.ts");
  assert.match(harnessProxy, /x-device-token/);
});
