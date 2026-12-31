import assert from "node:assert/strict";
import fs from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";

const require = createRequire(import.meta.url);
const ts = require("typescript");
const Module = require("node:module");
const { fileURLToPath } = require("node:url");
const resolve = Module._resolveFilename;
Module._resolveFilename = function (request, ...args) {
  return resolve.call(this, request.startsWith("@/") ? fileURLToPath(new URL(`../../${request.slice(2)}`, import.meta.url)) : request, ...args);
};
require.extensions[".ts"] = require.extensions[".tsx"] = (module, filename) => {
  module._compile(ts.transpileModule(fs.readFileSync(filename, "utf8"), {
    fileName: filename,
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
  }).outputText, filename);
};

const { createElement } = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const { CollectionPermissions } = require("../CollectionPermissions.tsx");
const { api, ApiError } = require("../../lib/api.ts");

const render = (collections, selectedCollectionId) => renderToStaticMarkup(createElement(CollectionPermissions, {
  token: "test-session",
  collections,
  selectedCollectionId,
  currentUser: { id: "actor" },
  ownerId: "owner",
  users: [],
  departments: [],
  groups: [],
  capabilities: [],
  revision: 1,
}));

test("classification rules show only accessible collections and fall back to the first available collection", () => {
  const html = render([
    { id: "hidden", name: "无权子分类", has_access: false },
    { id: "first", name: "公开设计", has_access: true },
    { id: "second", name: "发布指南", has_access: true },
  ], "hidden");
  assert.doesNotMatch(html, /无权子分类/);
  assert.match(html, /<option value="first" selected="">公开设计/);
  assert.match(html, /<option value="second">发布指南/);
  assert.match(html, /正在读取分类规则/);
});

test("classification rules omit the editor when no collection is accessible", () => {
  const html = render([{ id: "hidden", name: "保密归档", has_access: false }], "hidden");
  assert.match(html, /当前没有可管理的子分类/);
  assert.doesNotMatch(html, /保密归档|<select|正在读取分类规则/);
});

test("classification grant API sends authenticated requests and surfaces a live denial", async (t) => {
  const base = "/api/v1/drawers/collections/collection-id/grants";
  const payload = { subject_type: "user", subject_id: "employee", effect: "allow", role: "editor", atomic_overrides: { download: false }, expires_days: null };
  const rule = { ...payload, id: "rule-id", expires_at: null };
  const calls = [];
  t.mock.method(globalThis, "fetch", async (path, request) => {
    calls.push([path, request.method ?? "GET", request.headers.get("Authorization"), request.body && JSON.parse(request.body)]);
    if (calls.length === 1) return Response.json([rule]);
    if (calls.length === 2) return Response.json(rule, { status: 201 });
    if (calls.length === 3) return new Response(null, { status: 204 });
    return Response.json({ detail: "无权配置子分类覆盖权限" }, { status: 403 });
  });
  assert.deepEqual(await api.listCollectionGrants("test-session", "collection-id"), [rule]);
  assert.deepEqual(await api.saveCollectionGrant("test-session", "collection-id", payload), rule);
  assert.equal(await api.revokeCollectionGrant("test-session", "collection-id", "rule-id"), undefined);
  await assert.rejects(api.saveCollectionGrant("test-session", "collection-id", payload),
    (error) => error instanceof ApiError && error.status === 403 && error.message === "无权配置子分类覆盖权限");
  assert.deepEqual(calls, [
    [base, "GET", "Bearer test-session", undefined],
    [base, "POST", "Bearer test-session", payload],
    [`${base}/rule-id`, "DELETE", "Bearer test-session", undefined],
    [base, "POST", "Bearer test-session", payload],
  ]);
});
