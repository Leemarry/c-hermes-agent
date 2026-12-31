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
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, esModuleInterop: true },
  }).outputText;
  module._compile(output, filename);
}
require.extensions[".ts"] = compileTs;

const logic = require("../rbacLogic.ts");
const sourceOf = (...parts) => fs.readFileSync(path.join(srcRoot, ...parts), "utf8");

test("auditor 能看到管理后台与审计与血缘，但看不到提示词/模型/组织", () => {
  const auditor = { global_role: "auditor", permissions: ["admin.panel.view", "admin.audit.view"] };
  assert.equal(logic.canViewAdminPanel(auditor), true);
  assert.deepEqual(logic.visibleAdminTabs(auditor).map((t) => t.key), ["audit"]);
  assert.equal(logic.resolveAdminTab(auditor, "tenant_org"), "audit");
  assert.equal(logic.can(auditor, "admin.prompts.manage"), false);
  assert.equal(logic.can(auditor, "admin.models.manage"), false);
});

test("tenant_admin 看得到提示词模板但看不到模型池，也看不到 RBAC 配置权限", () => {
  const tenantAdmin = { global_role: "tenant_admin", permissions: ["admin.panel.view", "admin.org.manage", "admin.prompts.manage", "admin.channels.manage", "admin.audit.view"] };
  const keys = logic.visibleAdminTabs(tenantAdmin).map((t) => t.key);
  assert.deepEqual(keys, ["channels", "delivery", "tenant_org", "prompts", "audit"]);
  assert.equal(keys.includes("models"), false);
  assert.equal(keys.includes("prompts"), true);
  assert.equal(logic.can(tenantAdmin, "admin.rbac.manage"), false);
});

test("sub_admin 仅在被勾选 admin.prompts.manage 后才看到提示词模板", () => {
  const plain = { global_role: "sub_admin", permissions: ["admin.panel.view", "skill.library.submit", "skill.library.review"] };
  assert.deepEqual(logic.visibleAdminTabs(plain).map((t) => t.key), []);
  const granted = { ...plain, permissions: [...plain.permissions, "admin.prompts.manage"] };
  assert.deepEqual(logic.visibleAdminTabs(granted).map((t) => t.key), ["prompts"]);
  assert.equal(logic.resolveAdminTab(granted, "tenant_org"), "prompts");
  assert.equal(logic.can(granted, "admin.models.manage"), false);
});

test("super_admin 拥有全部十二项后台标签，不再包含三端架构与商业规划", () => {
  const superAdmin = { global_role: "super_admin" };
  const tabs = logic.visibleAdminTabs(superAdmin);
  assert.deepEqual(tabs.map((t) => t.key), [
    "overview", "models", "channels", "delivery", "grants", "storage", "insights",
    "tenant_org", "rbac", "biz_modules", "prompts", "audit",
  ]);
  assert.equal(tabs.some((tab) => tab.key === "architecture" || tab.key === "business"), false);
  const overviewAuditor = { global_role: "auditor", permissions: ["admin.panel.view", "admin.audit.view"] };
  assert.equal(logic.visibleAdminTabs(overviewAuditor).some((t) => t.key === "overview"), false);
  assert.equal(logic.can(superAdmin, "admin.rbac.manage"), true);
  const employee = { global_role: "employee" };
  assert.equal(logic.canViewAdminPanel(employee), false);
  assert.equal(logic.can(employee, "admin.models.manage"), false);
});

test("撤回后台入口后不得复用已选中的菜单", () => {
  const revoked = { global_role: "sub_admin", permissions: ["admin.models.manage", "admin.channels.manage", "admin.rbac.manage"] };
  assert.deepEqual(logic.visibleAdminTabs(revoked), []);
  assert.equal(logic.resolveAdminTab(revoked, "models"), null);
});

test("投递与通道共用管理权限，角色配置可单独授权，撤权重新选中可见菜单", () => {
  const roleManager = { global_role: "sub_admin", permissions: ["admin.panel.view", "admin.rbac.manage"] };
  const channelManager = { ...roleManager, permissions: [...roleManager.permissions, "admin.channels.manage"] };
  assert.deepEqual(logic.visibleAdminTabs(channelManager).map(t => t.key), ["channels", "delivery", "rbac"]);
  assert.equal(logic.resolveAdminTab(channelManager, "delivery"), "delivery");
  assert.deepEqual(logic.visibleAdminTabs(roleManager).map(t => t.key), ["rbac"]);
  assert.equal(logic.resolveAdminTab(roleManager, "delivery"), "rbac");
  assert.equal(logic.resolveAdminTab({ global_role: "sub_admin", permissions: ["admin.panel.view"] }, "rbac"), null);
});

test("未授权的企业管理权限不会展示对应菜单", () => {
  const user = { global_role: "auditor", permissions: ["admin.panel.view", "admin.audit.view"] };
  assert.equal(logic.resolveAdminTab(user, "audit"), "audit");
  assert.equal(logic.resolveAdminTab(user, "grants"), "audit");
  assert.equal(logic.can(user, "admin.models.manage"), false);
  assert.equal(logic.can(user, "admin.channels.manage"), false);
  assert.equal(logic.can(user, "admin.rbac.manage"), false);
  const delegated = { global_role: "tenant_admin", permissions: [...logic.ALL_PERMISSION_KEYS] };
  assert.deepEqual(logic.visibleAdminTabs(delegated).map(t => t.key),
    ["models", "channels", "delivery", "tenant_org", "rbac", "prompts", "audit"]);
});

test("前端页面已拆分提示词模板独立标签并挂载 RBAC 配置卡片", () => {
  const page = sourceOf("app", "page.tsx");
  assert.match(page, /PromptTemplatesCard/);
  assert.match(sourceOf("components", "rbacLogic.ts"), /审批与提示词/);
  assert.match(page, /RbacPermissionsCard/);
  assert.match(page, /admin\.rbac\.manage/);
  const models = sourceOf("components", "ModelsAdminPanel.tsx");
  assert.doesNotMatch(models, /<PromptTemplatesCard/);
});

test("后台标签按总览/组织与权限/AI 与连接/数据与合规 4 组划分且未授权分组自动隐藏", () => {
  const superAdmin = { global_role: "super_admin" };
  assert.deepEqual(
    logic.visibleAdminTabGroups(superAdmin).map((g) => g.label),
    ["总览", "组织与权限", "AI 与连接", "数据与合规"],
  );
  assert.deepEqual(logic.ADMIN_TAB_GROUPS.map((g) => g.label), ["总览", "组织与权限", "AI 与连接", "数据与合规"]);
  const auditor = { global_role: "auditor", permissions: ["admin.panel.view", "admin.audit.view"] };
  assert.deepEqual(logic.visibleAdminTabGroups(auditor).map((g) => [g.label, g.items.map((i) => i.key)]), [["数据与合规", ["audit"]]]);
});
test("洞察页只有拥有通道管理权限时才请求群绑定并展示群播报配置", () => {
  const page = sourceOf("app", "page.tsx");
  const panel = sourceOf("components", "InsightRulesPanel.tsx");
  assert.match(page, /canManageGroupBroadcast=\{can\("admin\.channels\.manage"\)\}/);
  assert.match(panel, /if \(canManageGroupBroadcast\)\s*\{\s*api\s*\.listChannelBindings\(token\)/);
  assert.match(panel, /canManageGroupBroadcast && !personalSelected && groupCandidates\.length > 0/);
});
