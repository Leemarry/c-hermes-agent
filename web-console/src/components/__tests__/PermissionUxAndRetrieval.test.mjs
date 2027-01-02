import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const ts = require("typescript");
const Module = require("node:module");

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, "../../..");
const srcRoot = path.join(frontendRoot, "src");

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

const logic = require("../agentHubLogic.ts");
const sourceOf = (...parts) => fs.readFileSync(path.join(srcRoot, ...parts), "utf8");

test("M3 权限精简：AI 助手三大块预设映射、已微调识别与红线禁下放锁", () => {
  assert.deepEqual(
    logic.DELEGATION_PRESET_CARDS.map((p) => [p.id, p.title]),
    [
      ["readonly", "只读顾问"],
      ["collab", "日常协作"],
      ["manager", "管理助理"],
    ],
  );

  const allIds = logic.SCENARIO_CARDS.map((c) => c.id);
  const ro = logic.applyDelegationPreset("readonly", allIds);
  assert.deepEqual(ro, ["lookup", "knowledge", "memory"]);
  assert.deepEqual(logic.detectDelegationPreset(ro, allIds), { presetId: "readonly", isCustomized: false });

  const col = logic.applyDelegationPreset("collab", allIds);
  assert.deepEqual(col, ["lookup", "knowledge", "memory", "edit", "schedule", "skills"]);
  assert.deepEqual(logic.detectDelegationPreset(col, allIds), { presetId: "collab", isCustomized: false });

  const mgr = logic.applyDelegationPreset("manager", allIds);
  assert.equal(mgr.length, 10);
  assert.deepEqual(logic.detectDelegationPreset(mgr, allIds), { presetId: "manager", isCustomized: false });

  // Custom subset triggers 已微调
  const custom = ["lookup", "knowledge", "edit"];
  assert.deepEqual(logic.detectDelegationPreset(custom, allIds), { presetId: "collab", isCustomized: true });

  // Redline NON_DELEGATABLE_KEYS never appear in any preset
  const allPresetScopes = logic.scenarioScopes(mgr);
  assert.ok(!allPresetScopes.includes("admin.models.manage"));
  assert.ok(!allPresetScopes.includes("admin.rbac.manage"));
});

test("M3 权限精简：空间成员授权与助手授权第一屏三大块 + 折叠高级微调", () => {
  const drawerSrc = sourceOf("components", "DrawerWorkspace.tsx");
  assert.match(drawerSrc, /SPACE_ROLE_PRESETS/);
  assert.match(drawerSrc, /空间成员权限三大块/);
  assert.match(drawerSrc, /高级微调/);
  assert.match(drawerSrc, /已微调/);
  assert.match(drawerSrc, /viewer_preview/);
  assert.match(drawerSrc, /collection_scoped/);

  const hubSrc = sourceOf("components", "AgentHubPanel.tsx");
  assert.match(hubSrc, /DELEGATION_PRESET_CARDS/);
  assert.match(hubSrc, /AI 助手授权三大块/);
  assert.match(hubSrc, /高级微调/);
  assert.match(hubSrc, /已微调/);
  assert.match(hubSrc, /确认授权并生效/);
});

test("M2 模型管理台：新增语义精排 (rerank) 用途且严守 UI v4 无禁用词", () => {
  const modelsSrc = sourceOf("components", "ModelsAdminPanel.tsx");
  assert.match(modelsSrc, /rerank:\s*"语义精排"/);
  assert.doesNotMatch(modelsSrc, /能力槽位|sk-xxx|deepseek-chat/);
  // Whitepaper 09 §9.6: no brand-comparison wording
  for (const file of [
    ["components", "DrawerWorkspace.tsx"],
    ["components", "AgentHubPanel.tsx"],
    ["components", "ModelsAdminPanel.tsx"],
  ]) {
    assert.doesNotMatch(sourceOf(...file), /对标\s*Apple|像苹果一样|仿\s*MUSE/i);
  }
});
