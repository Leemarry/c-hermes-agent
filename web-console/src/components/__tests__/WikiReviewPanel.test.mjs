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
const { WikiReviewPanel, wikiDiffLines } = require("../WikiReviewPanel.tsx");

const timestamp = "2026-12-01T09:00:00Z";
const revision = (id, revision_num, status, fields = {}) => ({
  id, revision_num, status, is_ai_generated: status !== "committed",
  change_summary: id, created_at: timestamp, content_md: "# 草稿", diff_patch: "", ...fields,
});

const patch = [
  "--- prev.md", "+++ curr.md", "@@ -1,2 +1,2 @@", " 前言", "-原文", "+<script>候选正文</script>",
  "@@ -40,0 +41 @@ 章节", "+++正文中的加号", "",
].join("\n");
const candidate = revision("候选备注", 4, "candidate_pending", { diff_patch: patch });
const current = revision("已合入备注", 3, "committed");
const old = revision("历史备注", 2, "committed");
const rejected = revision("驳回备注", 1, "rejected", { content_md: "驳回正文" });

const render = (overrides = {}, props = {}) => renderToStaticMarkup(createElement(WikiReviewPanel, {
  page: {
    content_md: "# 当前正文",
    current_revision_id: current.id,
    can_review: true, can_rollback: true, can_edit: true,
    revisions: [candidate, current, old, rejected],
    ...overrides,
  },
  busy: null, onDecide() {}, onRollback() {}, ...props,
}));

test("diff separates headers from text and resets line numbers for each hunk", () => {
  assert.deepEqual(wikiDiffLines(patch).map(({ kind, oldLine, newLine }) => [kind, oldLine, newLine]), [
    ["meta", null, null], ["meta", null, null], ["meta", null, null],
    ["context", 1, 1], ["removed", 2, null], ["added", null, 2],
    ["meta", null, null], ["added", null, 41],
  ]);
  assert.equal(wikiDiffLines(patch).at(-1).text, "++正文中的加号");
  assert.deepEqual(wikiDiffLines(""), []);
  assert.deepEqual(wikiDiffLines("@@ -1 +0,0 @@\n-已删除").at(-1), {
    kind: "removed", oldLine: 1, newLine: null, text: "已删除",
  });
});

test("reviewers start on the pending candidate and see escaped diff text and line jumps", () => {
  const html = render();
  assert.match(html, /当前正文 · v3/);
  assert.match(html, /修订 v4 的差异/);
  assert.match(html, /同意合入 v4/);
  assert.match(html, /驳回候选/);
  assert.match(html, /aria-label="跳到修订正文第 2 行"/);
  assert.match(html, /&lt;script&gt;候选正文&lt;\/script&gt;/);
  assert.doesNotMatch(html, /<script>候选正文/);
});

test("readers see committed entries only even if a response includes other revisions", () => {
  const html = render({ can_review: false, can_rollback: false });
  assert.match(html, /当前正文 · v3/);
  assert.match(html, /历史备注/);
  assert.doesNotMatch(html, /候选备注|候选正文|驳回备注|同意合入|驳回候选|回滚至 v/);
});

test("the current revision cannot be rolled back and edit access grants no rollback", () => {
  assert.doesNotMatch(render({ revisions: [current, old] }), /回滚至 v/);
  assert.doesNotMatch(render({ can_rollback: false, current_revision_id: null, revisions: [old] }), /回滚至 v/);
  assert.match(render({ current_revision_id: null, revisions: [old] }), /回滚至 v2/);
});

test("editing keeps the draft and suspends review actions", () => {
  const html = render({}, { editor: createElement("textarea", { defaultValue: "草稿" }) });
  assert.match(html, /编辑正文/);
  assert.match(html, /<textarea>草稿<\/textarea>/);
  assert.doesNotMatch(html, /同意合入 v4|驳回候选|跳到修订正文/);
});
