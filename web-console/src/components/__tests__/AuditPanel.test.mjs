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
  return resolve.call(this, request.startsWith("@/") ? fileURLToPath(new URL("../../" + request.slice(2), import.meta.url)) : request, ...args);
};
require.extensions[".ts"] = require.extensions[".tsx"] = (module, filename) => {
  module._compile(ts.transpileModule(fs.readFileSync(filename, "utf8"), {
    fileName: filename,
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
  }).outputText, filename);
};

const { createElement } = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const { AuditLogTable, OrgAuditPanel } = require("../ApprovalsAndAuditPanel.tsx");
const { auditCsv, auditSource } = require("../auditLogic.ts");
const { api } = require("../../lib/api.ts");

const agentRow = {
  id: "audit-001",
  occurred_at: "2026-12-20T12:00:00Z",
  actor_name: "林晓",
  actor_user_id: "employee-001",
  auth_mode: "agent_mcp",
  agent_token_id: "credential-001",
  delegation_grant_id: "grant-001",
  action: "asset.move",
  target_type: "asset",
  target_id: "asset-001",
  drawer_id: "drawer-001",
  origin_id: "origin-001",
  result: "denied_delegation",
  detail_json: { link: "https://files.invalid/report?sig=[REDACTED]" },
  ip_address: "192.0.2.1",
};

test("classifies Web, Agent and automated audit sources using recorded metadata", () => {
  assert.equal(auditSource(agentRow), "agent");
  assert.equal(auditSource({ ...agentRow, auth_mode: "agent_api", agent_token_id: null }), "agent");
  assert.equal(auditSource({ ...agentRow, auth_mode: "web_session", agent_token_id: null }), "web");
  assert.equal(auditSource({ ...agentRow, auth_mode: "system_worker", agent_token_id: null }), "other");
  assert.equal(auditSource({ ...agentRow, auth_mode: "signed_link", agent_token_id: null }), "other");
});

test("exports quoted UTF-8 CSV with restricted fields and escapes spreadsheet formula prefixes", () => {
  const csv = auditCsv([
    { ...agentRow, actor_name: '林晓,"附件"\n第二行' },
    { ...agentRow, actor_name: "  =1+1" },
    { ...agentRow, actor_name: "\t姓名" },
    { ...agentRow, actor_name: "＠单元格" },
  ]);
  assert.match(csv, /^\uFEFF"时间","操作人","员工 ID"/);
  assert.match(csv, /"林晓,""附件""\n第二行","employee-001"/);
  assert.match(csv, /"'  =1\+1"/);
  assert.match(csv, /"'\t姓名"/);
  assert.match(csv, /"'＠单元格"/u);
  assert.match(csv, /"credential-001","grant-001","asset.move"/);
  assert.match(csv, /sig=\[REDACTED\]/);
  assert.doesNotMatch(csv, /192\.0\.2\.1/);
  assert.ok(csv.endsWith("\r\n"));
});

test("renders double-signature IDs and clickable origin with a redacted details disclosure", () => {
  const html = renderToStaticMarkup(createElement(AuditLogTable, { rows: [agentRow], onOrigin() {} }));
  assert.match(html, /林晓/);
  assert.match(html, /员工 ID employee-001/);
  assert.match(html, /Agent 凭证 ID credential-001/);
  assert.match(html, /授权 ID grant-001/);
  assert.match(html, /AI 代操作 · MCP/);
  assert.match(html, /<button[^>]*title="origin-001"[^>]*>源头 origin-001<\/button>/);
  assert.match(html, /超出委托授权/);
  assert.match(html, /查看脱敏详情/);
  assert.match(html, /sig=\[REDACTED\]/);
  assert.doesNotMatch(html, /192\.0\.2\.1/);
});

test("disables export until the scoped log result has loaded", () => {
  const html = renderToStaticMarkup(createElement(OrgAuditPanel, { token: "web-session" }));
  assert.match(html, /双署名安全审计与血缘/);
  assert.match(html, /<button[^>]*disabled=""[^>]*>导出审计 CSV<\/button>/);
  assert.match(html, /aria-busy="true" aria-label="正在加载审计记录"/);
  assert.match(html, /最近 500 条授权结果/);
});

test("encodes audit filters as query values and keeps the session in the Authorization header", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async () => new Response("[]"));
  await api.listAuditLogs("test-session", {
    origin_id: "origin-001",
    drawer_id: "",
    action: "资产&drawer_id=other",
  });
  const [path, options] = fetch.mock.calls[0].arguments;
  const { pathname, searchParams } = new URL(path, "https://ui.invalid");
  assert.equal(pathname, "/api/v1/audit/logs");
  assert.equal(searchParams.get("origin_id"), "origin-001");
  assert.equal(searchParams.get("action"), "资产&drawer_id=other");
  assert.equal(searchParams.has("drawer_id"), false);
  assert.equal(searchParams.get("limit"), "500");
  assert.equal(options.headers.get("Authorization"), "Bearer test-session");
});
