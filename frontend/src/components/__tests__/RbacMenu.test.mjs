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
  assert.deepEqual(keys, ["tenant_org", "prompts", "channels", "audit"]);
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

test("super_admin 恒有全部权限且旧前端无 permissions 字段时安全降级", () => {
  const superAdmin = { global_role: "super_admin" };
  assert.deepEqual(logic.visibleAdminTabs(superAdmin).map((t) => t.key), ["tenant_org", "prompts", "models", "channels", "audit"]);
  assert.equal(logic.can(superAdmin, "admin.rbac.manage"), true);
  const legacy = { global_role: "employee" };
  assert.equal(logic.canViewAdminPanel(legacy), false);
  assert.equal(logic.can(legacy, "admin.models.manage"), false);
});

test("前端页面已拆分提示词模板独立标签并挂载 RBAC 配置卡片", () => {
  const page = sourceOf("app", "page.tsx");
  assert.match(page, /PromptTemplatesCard/);
  assert.match(page, /提示词模板/);
  assert.match(page, /RbacPermissionsCard/);
  assert.match(page, /admin\.rbac\.manage/);
  const models = sourceOf("components", "ModelsAdminPanel.tsx");
  assert.doesNotMatch(models, /<PromptTemplatesCard/);
});
