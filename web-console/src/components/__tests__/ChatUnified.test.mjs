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
const { ChatPanel } = require("../ChatPanel.tsx");

const sourceOf = (...parts) => fs.readFileSync(path.join(srcRoot, ...parts), "utf8");
const render = (Component, props) => renderToStaticMarkup(React.createElement(Component, props));

const drawerFixture = {
  id: "d-1",
  name: "公司制度库",
  drawer_type: "company_public",
  owner_user_id: "u-admin",
  effective_role: "viewer_download",
};

test("统一对话：默认快问助手、助手切换与全部有权限文件柜入口", () => {
  const chatSource = sourceOf("components", "ChatPanel.tsx");
  assert.match(chatSource, /api\.listChatAssistants\(token\)/);
  assert.match(chatSource, /aria-label="选择对话助手"/);
  assert.match(chatSource, /选择对话助手/);
  assert.match(chatSource, /内置 · 只读/);
  assert.match(chatSource, /全部有权限的文件柜/);
  assert.match(chatSource, /allAccessible: true/);
  assert.match(chatSource, /mountId: assistant\.mount_id/);
  assert.match(chatSource, /moduleAgentId: assistant\.module_agent_id/);
  assert.match(chatSource, /const ALL_SCOPE = "__all__"/);
  assert.match(chatSource, /selectedScopeId === ALL_SCOPE/);
  assert.match(chatSource, /STATUS_HINTS/);
  assert.match(chatSource, /visibleSessions = sessions\.filter\(\(session\) => matchesAssistant\(session\) && !session\.archived_at\)/);
  assert.match(chatSource, /由 \$\{selectedAssistant\.model_label\} 驱动/);

  const html = render(ChatPanel, {
    token: "tk",
    accessibleDrawers: [drawerFixture, { ...drawerFixture, id: "d-2", name: "研发资料库" }],
    loading: false,
  });
  assert.match(html, /选择对话助手/);
  assert.match(html, /快问/);
  assert.match(html, /全部文件/);
  assert.match(html, /新对话/);
  assert.match(html, /未配置默认模型/);
  assert.match(html, /公司制度库/);
  assert.match(html, /研发资料库/);
  assert.match(html, /你想从知识库了解什么/);
});

test("统一对话：原地模型弹窗只调用模型接口，不整页跳转", () => {
  const chatSource = sourceOf("components", "ChatPanel.tsx");
  assert.match(chatSource, /aria-label="调整当前助手模型"/);
  assert.match(chatSource, /selectedAssistant\.manageable/);
  assert.match(chatSource, /<ChatAssistantModelModal/);

  const modalSource = sourceOf("components", "ChatAssistantModelModal.tsx");
  assert.match(modalSource, /\.listModelProviders\(token\)/);
  assert.match(modalSource, /\.listAgentHub\(token\)/);
  assert.match(modalSource, /\.testAgentHubModel\(token, mountId, built\.payload\)/);
  assert.match(modalSource, /\.updateAgentHubModel\(token, mountId, built\.payload\)/);
  assert.match(modalSource, /\.setDefaultModel\(token, defaultProviderId\)/);
  assert.match(modalSource, /\.testSavedModel\(token, defaultProviderId\)/);
  assert.match(modalSource, /测试连通性/);
  assert.match(modalSource, /保存并生效/);
  assert.match(modalSource, /<Modal /);
  assert.doesNotMatch(modalSource, /window\.location|router\.push|location\.href/);
  assert.doesNotMatch(chatSource, /window\.location|router\.push|location\.href/);
});

test("统一对话：ChatPanel 只发对话与助手列表请求，不直接发写权限或改模型请求", () => {
  const chatSource = sourceOf("components", "ChatPanel.tsx");
  const methods = Array.from(
    new Set((chatSource.match(/api\s*\.\s*\w+/g) || []).map((match) => match.replace(/\s+/g, ""))),
  ).sort();
  assert.deepEqual(methods, [
    "api.autoNameChatSession",
    "api.compactChatSession",
    "api.createChatSession",
    "api.deleteChatSession",
    "api.listChatAssistants",
    "api.listChatMessages",
    "api.listChatSessions",
    "api.sendChatMessage",
    "api.updateChatSession",
  ]);
  assert.doesNotMatch(chatSource, /updateAgentHubModel|addAgentAssignment|deleteAgentHub|uploadAsset/);
});

test("统一对话：切换单空间范围时严格隔离多空间会话，绝不沿用旧全部文件会话", () => {
  const chatSource = sourceOf("components", "ChatPanel.tsx");
  assert.match(chatSource, /const matchesScope = useCallback/);
  assert.match(chatSource, /ids\.length === 1 && ids\[0\] === scopeId/);
  assert.match(chatSource, /matchesScope\(currentSession, scopeId\)/);
  assert.match(chatSource, /const renderAnswerContent = /);
  assert.match(chatSource, /来源 \$\{num\}：\$\{ref\.title\}/);
  assert.match(chatSource, /aria-label="上下文占用"/);
  assert.match(chatSource, /\/compact/);
  assert.match(chatSource, /api\.compactChatSession/);
  assert.doesNotMatch(chatSource, /dangerouslySetInnerHTML/);
});
