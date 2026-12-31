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
const { LocalDocumentsPanel, loadPublishedDocuments } = require("../FigmaCenters.tsx");
const render = (drawers, selectedDrawerId = null) => renderToStaticMarkup(createElement(LocalDocumentsPanel, {
  token: "fixture-credential",
  drawers,
  selectedDrawerId,
  eventTick: 0,
  onSelectDrawer() {},
  onOpenGit() {},
  onOpenAsset() {},
}));

test("文档面板在没有抽屉或等待列表时不渲染文件表格及数量", () => {
  const empty = render([]);
  assert.match(empty, /当前没有可访问的抽屉/);
  assert.match(empty, /aria-label="搜索文档"[^>]*disabled/);
  const loading = render([{ id: "a", name: "知识库 A" }, { id: "b", name: "知识库 B" }], "b");
  assert.match(loading, /<option value="b" selected="">知识库 B<\/option>/);
  assert.match(loading, /正在读取已发布文档/);
  for (const html of [empty, loading]) {
    assert.doesNotMatch(html, /<table|个文件|fixture-credential/);
    assert.doesNotMatch(html, /尚未开放|在线办公规划/);
  }
  assert.match(empty, /文件柜/);
});

test("文档请求只读取当前抽屉的已发布文件，过滤响应中待审和跨抽屉的记录", async (t) => {
  const allowed = { id: "allowed", drawer_id: "a", publish_status: "published", can_download: false };
  const requests = [];
  t.mock.method(globalThis, "fetch", async (url, init) => {
    requests.push([new URL(url, "http://localhost"), init.headers.get("Authorization")]);
    return Response.json([
      allowed,
      { ...allowed, id: "pending", publish_status: "pending_stage1" },
      { ...allowed, id: "draft", publish_status: "draft" },
      { ...allowed, id: "other", drawer_id: "b" },
    ]);
  });
  for (const credential of ["old-session", "rotated-session"]) {
    assert.deepEqual(await loadPublishedDocuments(credential, "a", "项目报告"), [allowed]);
  }
  assert.deepEqual(requests.map(([url, credential]) => [url.pathname, [...url.searchParams], credential]), [
    ["/api/v1/drawers/a/assets", [["q", "项目报告"], ["scope", "published"]], "Bearer old-session"],
    ["/api/v1/drawers/a/assets", [["q", "项目报告"], ["scope", "published"]], "Bearer rotated-session"],
  ]);
});

test("抽屉权限被撤回时文档请求失败，且不会回退到更宽的读取范围", async (t) => {
  const response = t.mock.method(globalThis, "fetch", async () => Response.json({ detail: "权限已撤回" }, { status: 403 }));
  await assert.rejects(loadPublishedDocuments("fixture-credential", "a", ""), { status: 403 });
  assert.equal(response.mock.callCount(), 1);
});
