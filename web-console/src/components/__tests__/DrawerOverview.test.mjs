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
const { DrawerOverview } = require("../DrawerOverview.tsx");

const quota = { quota_limit_bytes: 1073741824, used_bytes: 268435456, allocated_to_children_bytes: 134217728 };
const drawer = (id, name, overrides = {}) => ({
  id,
  name,
  drawer_type: "personal",
  effective_role: "owner",
  quota,
  description: `${name}的实际简介`,
  ...overrides,
});
const update = (id, drawerId, summary, eventType = "asset.updated") => ({
  id,
  event_id: id,
  event_type: eventType,
  payload_json: { drawer_id: drawerId, summary },
  created_at: "2026-12-20T12:00:00Z",
  is_read: false,
});
const render = (overrides = {}) => renderToStaticMarkup(createElement(DrawerOverview, {
  drawers: [],
  discoverable: [],
  updates: [],
  onOpen() {},
  onApply() {},
  onSearch() {},
  ...overrides,
}));

test("drawer overview renders accessible drawer counts and actual quota, with optional actions", () => {
  const html = render({
    drawers: [
      drawer("a", "我的私有抽屉"),
      drawer("b", "协同抽屉", { drawer_type: "collab" }),
      drawer("c", "部门抽屉", { drawer_type: "department" }),
      drawer("d", "公司知识库", { drawer_type: "company_public" }),
    ],
    quota,
    onCreate() {},
    onAsk() {},
  });
  assert.match(html, /知识抽屉</);
  assert.match(html, /全部<span[^>]*>4<\/span>/);
  assert.match(html, /公共<span[^>]*>2<\/span>/);
  assert.match(html, /已用 256\.00 MB \/ 1\.00 GB/);
  assert.match(html, /已划拨 128\.00 MB/);
  assert.match(html, /width:25%/);
  assert.match(html, /新建抽屉/);
  assert.match(html, /问助手/);
  assert.doesNotMatch(html, /上传图片/);
});

test("discoverable drawers are excluded from accessible counts and show only an apply action", () => {
  const html = render({
    drawers: [drawer("a", "我的工作")],
    discoverable: [
      drawer("a", "重复的抽屉", { join_policy: "approval_required" }),
      drawer("b", "可申请研发库", { drawer_type: "department", join_policy: "approval_required", description: "不展示的研发库详情" }),
      drawer("c", "仅邀请抽屉", { drawer_type: "collab", join_policy: "invite_only" }),
    ],
  });
  assert.match(html, /aria-label="申请加入可申请研发库"/);
  assert.doesNotMatch(html, /重复的抽屉|不展示的研发库详情|仅邀请抽屉/);
  assert.match(html, /全部<span[^>]*>1<\/span>/);
});

test("recent updates hide content from revoked, merely discoverable and collection-scoped drawers", () => {
  const html = render({
    drawers: [drawer("a", "我的工作"), drawer("b", "仅分类授权", { effective_role: "collection_scoped" })],
    discoverable: [drawer("c", "可申请抽屉", { join_policy: "approval_required" })],
    updates: [
      update("1", "a", "日程文档发布"),
      update("2", "b", "不显示分类内的旧更新"),
      update("3", "c", "不显示可见但无权的旧更新"),
      update("4", "revoked", "不显示撤权抽屉旧更新"),
      update("5", null, "审核待办", "access.request_created"),
    ],
    onUpdate() {},
  });
  assert.match(html, /日程文档发布/);
  assert.match(html, /审核待办/);
  assert.match(html, /仅限授权目录/);
  assert.doesNotMatch(html, /不显示/);
});

test("empty content and capabilities stay empty", () => {
  const html = render();
  assert.match(html, /这里还没有内容/);
  assert.match(html, /暂无更新/);
  assert.match(html, /暂无新动态/);
  assert.doesNotMatch(html, /个人空间|新建抽屉|上传图片|问助手|查看待办/);
});
