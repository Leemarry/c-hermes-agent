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
const { ChatHistoryPanel, formatRelativeTime, highlightText } = require("../chat/ChatHistoryPanel.tsx");

const sourceOf = (...parts) => fs.readFileSync(path.join(srcRoot, ...parts), "utf8");

test("聊天记录悬浮面板：贴输入框左上悬浮、默认最近 10 条、带搜索与助手 tag、不跳页", () => {
  const panel = sourceOf("components", "chat", "ChatHistoryPanel.tsx");
  assert.match(panel, /api\.listRecentChatSessions\(token, 10\)/, "默认展示最近 10 条会话记忆");
  assert.match(panel, /api\.searchChatSessions\(token, q, 10\)/, "输入关键词搜索本人会话（标题 + 可见消息）");
  assert.match(panel, /最近聊天/);
  assert.match(panel, /搜索结果/);
  assert.match(panel, /aria-label="搜索会话"/);
  assert.match(panel, /role="dialog"/);
  assert.match(panel, /absolute bottom-\[calc\(100%\+8px\)\] left-2 right-2/, "面板相对输入框上方绝对定位悬浮，不居中弹窗、不跳页");
  assert.match(panel, /function assistantBadge/, "每条会话解析所属助手");
  assert.match(panel, /builtin: "bg-\[#f1f2f4\] text-\[#515154\]"/);
  assert.match(panel, /mount: "bg-\[rgba\(0,113,227,0\.10\)\] text-\[#0062c4\]"/);
  assert.match(panel, /biz: "bg-\[rgba\(255,159,10,0\.16\)\] text-\[#8a5200\]"/);
  assert.doesNotMatch(panel, /dangerouslySetInnerHTML/);
  const html = renderToStaticMarkup(React.createElement(ChatHistoryPanel, {
    token: "t", open: true, onClose: () => {}, onSelectSession: () => {}, onNewChat: () => {},
  }));
  assert.match(html, /role="dialog"/);
  assert.match(html, /aria-label="聊天记录"/);
  assert.match(html, /placeholder="搜索会话"/);
  assert.match(html, /最近聊天/);
  assert.match(html, /新对话/);
  assert.match(html, /↑↓ 选择 · ↵ 打开/);
});

test("搜索入口不跳页：左栏搜索与 Ctrl+K 只切到对话页并打开输入框旁的聊天记录悬浮面板", () => {
  const page = sourceOf("app", "page.tsx");
  assert.doesNotMatch(page, /GlobalSearchModal/, "旧居中搜索弹窗已移除");
  assert.doesNotMatch(page, /<SearchPanel/, "整页搜索视图必须已从主工作台移除");
  assert.doesNotMatch(page, /workbenchTab === "search"|setWorkbenchTab\("search"\)/, "搜索不得再切 workbenchTab 跳页");
  assert.match(page, /const openSearch = \(\) => \{ setMobileL2Open\(false\); setSection\("chat"\); setChatHistoryRequest\(Date\.now\(\)\); \}/, "点搜索图标切到对话页并请求打开悬浮面板");
  assert.match(page, /openHistoryNonce=\{chatHistoryRequest\}/, "ChatPanel 接收打开悬浮面板的请求");
  const chat = sourceOf("components", "ChatPanel.tsx");
  assert.match(chat, /<ChatHistoryPanel/, "ChatPanel 接入贴输入框的悬浮面板");
  assert.match(chat, /openSessionById/, "点击结果按会话所属助手与范围重新打开原会话继续聊");
  assert.match(chat, /openHistoryNonce/, "聊天页处理左栏搜索/Ctrl+K 打开面板");
});

test("会话名自动生成：前端不再截断首问当标题，首轮后请求自动命名；后端有 recent/search 与 auto-title 接口", () => {
  const chat = sourceOf("components", "ChatPanel.tsx");
  assert.doesNotMatch(chat, /content\.slice\(0, 28\)/, "不得再拿首条消息前 28 字当会话名");
  assert.match(chat, /contextSessionTitle \|\| "新对话"/);
  assert.match(chat, /api\.autoNameChatSession\(/);
  const api = sourceOf("lib", "api.ts");
  assert.match(api, /listRecentChatSessions/);
  assert.match(api, /\/chat\/sessions\/recent/);
  assert.match(api, /searchChatSessions/);
  assert.match(api, /\/chat\/sessions\/search/);
  assert.match(api, /auto-title/);
  const backend = fs.readFileSync(path.resolve(frontendRoot, "..", "kernel", "app", "api", "routes", "chat.py"), "utf8");
  assert.match(backend, /@router\.get\(['"]\/sessions\/search['"]\)/, "后端提供会话搜索接口");
  assert.match(backend, /visible_history/, "会话搜索只匹配当前用户可见消息（走隐私出口过滤）");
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

test("highlightText：按关键词分段高亮，无关键词返回原文", () => {
  assert.equal(highlightText("差旅报销标准", ""), "差旅报销标准");
  const nodes = highlightText("差旅报销标准与报销流程", "报销");
  assert.ok(Array.isArray(nodes));
  const html = renderToStaticMarkup(React.createElement("span", null, nodes));
  assert.match(html, /<mark[^>]*>报销<\/mark>/);
});
