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

const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const { GlobalSearchModal, formatRelativeTime } = require("../GlobalSearchModal.tsx");

const sourceOf = (...parts) => fs.readFileSync(path.join(srcRoot, ...parts), "utf8");

test("全局搜索弹窗：居中浮层、默认最近聊天记忆、输入同时搜最近聊天与文件/知识页", () => {
  const modal = sourceOf("components", "GlobalSearchModal.tsx");
  assert.match(modal, /api\.listRecentChatSessions\(token, 8\)/, "默认展示最近聊天记忆");
  assert.match(modal, /api\.federatedSearch\(token, q, null\)/, "输入关键词调用全局检索");
  assert.match(modal, /最近聊天/);
  assert.match(modal, /文件与知识/);
  assert.match(modal, /aria-label="全局搜索"/);
  assert.match(modal, /max-w-\[600px\]/, "弹窗固定居中宽度");
  const html = renderToStaticMarkup(React.createElement(GlobalSearchModal, { token: "t", onClose: () => {}, onOpenSession: () => {}, onOpenDrawer: () => {} }));
  assert.match(html, /ui-backdrop fixed inset-0 z-50 flex items-center justify-center/, "弹窗必须在视口居中（items-center justify-center）");
  assert.match(html, /placeholder="搜索文件、知识页，或找最近聊过什么"/);
  assert.match(html, /最近聊天/);
  assert.match(html, /aria-label="关闭搜索"/);
});

test("全局搜索入口不跳页：搜索图标打开居中弹窗，不再切整页搜索视图", () => {
  const page = sourceOf("app", "page.tsx");
  assert.match(page, /<GlobalSearchModal/);
  assert.doesNotMatch(page, /<SearchPanel/, "整页搜索视图必须已从主工作台移除");
  assert.doesNotMatch(page, /workbenchTab === "search"|setWorkbenchTab\("search"\)/, "搜索不得再切 workbenchTab 跳页");
  assert.match(page, /setSearchOpen\(true\)/, "点搜索图标只打开弹窗");
  assert.match(page, /onOpenSession=\{\(sessionId\) => \{ setSearchOpen\(false\); setChatJumpTarget/, "点最近聊天直接切到对话并定位会话");
  assert.match(page, /openSessionTarget=\{chatJumpTarget\}/, "ChatPanel 接收会话定位目标");
});

test("会话名自动生成：前端不再截断首问当标题，首轮后请求自动命名；后端有 recent 与 auto-title 接口", () => {
  const chat = sourceOf("components", "ChatPanel.tsx");
  assert.doesNotMatch(chat, /content\.slice\(0, 28\)/, "不得再拿首条消息前 28 字当会话名");
  assert.match(chat, /contextSessionTitle \|\| "新对话"/);
  assert.match(chat, /api\.autoNameChatSession\(/);
  assert.match(chat, /openSessionTarget/);
  const api = sourceOf("lib", "api.ts");
  assert.match(api, /listRecentChatSessions/);
  assert.match(api, /\/chat\/sessions\/recent/);
  assert.match(api, /auto-title/);
});

test("formatRelativeTime：今天 / 昨天 / 当年月日 / 跨年日期", () => {
  const now = new Date(2027, 0, 1, 12, 0, 0);
  assert.equal(formatRelativeTime(new Date(2027, 0, 1, 11, 41).toISOString(), now), "今天 11:41");
  assert.equal(formatRelativeTime(new Date(2026, 11, 31, 17, 22).toISOString(), now), "昨天 17:22");
  assert.equal(formatRelativeTime(new Date(2026, 11, 20, 9, 5).toISOString(), now), "2026-12-20");
  const laterInYear = new Date(2027, 5, 15, 12, 0, 0);
  assert.equal(formatRelativeTime(new Date(2027, 5, 13, 9, 5).toISOString(), laterInYear), "06-13");
  assert.equal(formatRelativeTime(null, now), "");
});
