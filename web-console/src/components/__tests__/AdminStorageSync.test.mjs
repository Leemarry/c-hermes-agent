import assert from "node:assert/strict";
import fs from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const ts = require("typescript");
const Module = require("node:module");
const resolve = Module._resolveFilename;
Module._resolveFilename = function (request, ...args) {
  const mapped = request.startsWith("@/") ? fileURLToPath(new URL(`../../${request.slice(2)}`, import.meta.url)) : request;
  return resolve.call(this, mapped, ...args);
};
require.extensions[".ts"] = require.extensions[".tsx"] = (module, filename) => {
  module._compile(ts.transpileModule(fs.readFileSync(filename, "utf8"), {
    fileName: filename,
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
  }).outputText, filename);
};

const { createElement } = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const { AdminStorage } = require("../AdminResources.tsx");
const { GitSyncPanel } = require("../FigmaCenters.tsx");
const { api } = require("../../lib/api.ts");

const quota = (poolId, limit, used, allocated = 0) => ({
  pool_id: poolId,
  pool_type: "collab_sub",
  quota_limit_bytes: limit,
  allocated_to_children_bytes: allocated,
  used_bytes: used,
  available_bytes: Math.max(0, limit - used - allocated),
});
const drawer = (id, overrides = {}) => ({
  id,
  name: `抽屉 ${id}`,
  description: "",
  drawer_type: "collab",
  owner_user_id: "u1",
  owner_name: "A",
  visibility_mode: "hidden",
  join_policy: "invite_only",
  governance_mode: "none",
  publish_policy: "pre_audit",
  ai_privacy_mode: "cloud_allowed",
  auto_compile_wiki: false,
  status: "active",
  acl_version: 1,
  effective_role: "owner",
  capabilities: ["manage_quota"],
  quota: quota(`q-${id}`, 1024 * 1024 * 1024, 256 * 1024 * 1024),
  created_at: "2026-01-01T00:00:00Z",
  ...overrides,
});

test("storage admin shows true master and accessible drawer quotas, with resize only for manageable collaboration pools", () => {
  const owned = drawer("owned");
  const readOnly = drawer("readonly", { owner_user_id: "u2", capabilities: ["preview"] });
  const html = renderToStaticMarkup(createElement(AdminStorage, {
    token: "web-token",
    user: { id: "u1", master_quota: quota("master", 10 * 1024 ** 3, 2 * 1024 ** 3, 1024 ** 3) },
    drawers: [owned, readOnly],
    onRefresh: async () => {},
    onOpenGit() {},
    onOpenAssistants() {},
  }));

  assert.match(html, /个人空间配额/);
  assert.match(html, /10\.00 GB/);
  assert.match(html, /可访问抽屉配额/);
  assert.match(html, /抽屉 owned/);
  assert.match(html, /抽屉 readonly/);
  assert.match(html, /抽屉 owned协同池上限（MB）/);
  assert.doesNotMatch(html, /抽屉 readonly协同池上限（MB）/);
});

test("Git page shows selected drawer policy and quota while stating that local CLI state is not live", () => {
  const selected = drawer("pre-audit");
  const html = renderToStaticMarkup(createElement(GitSyncPanel, {
    drawers: [selected],
    selectedDrawerId: selected.id,
    onSelectDrawer() {},
    onOpenAssistants() {},
  }));

  assert.match(html, /抽屉容量/);
  assert.match(html, /复制同步配置/);
  assert.match(html, /<details><summary[^>]*>高级选项/);
  assert.match(html, /提交预审 · submissions\/my-device/);
  assert.match(html, /本机 Git CLI 显示/);
  assert.match(html, /命令生成不代表本机已连接/);
  assert.match(html, /--branch submissions\/my-device/);
});

test("drawer resize API uses the authenticated PATCH contract and preserves the target id", async (t) => {
  let observed;
  t.mock.method(globalThis, "fetch", async (url, init) => {
    observed = { url, init };
    return Response.json({ id: "drawer/1" });
  });

  await api.updateDrawer("web-token", "drawer/1", { resize_quota_mb: 2048 });
  assert.equal(observed.url, "/api/v1/drawers/drawer%2F1");
  assert.equal(observed.init.method, "PATCH");
  assert.equal(observed.init.headers.get("Authorization"), "Bearer web-token");
  assert.equal(observed.init.headers.get("Content-Type"), "application/json");
  assert.deepEqual(JSON.parse(observed.init.body), { resize_quota_mb: 2048 });
});
