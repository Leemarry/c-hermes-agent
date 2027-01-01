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
const srcRoot = path.resolve(__dirname, "../../..");
const labelsPath = path.join(srcRoot, "src", "lib", "displayLabels.ts");
const labelsSource = fs.readFileSync(labelsPath, "utf8");
const labelsModule = new Module(labelsPath);
labelsModule._compile(
  ts.transpileModule(labelsSource, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  }).outputText,
  labelsPath
);
const labels = labelsModule.exports;

test("展示文案映射：角色、权限、状态与事件类型均转为中文并保留未知值兜底", () => {
  assert.equal(labels.roleLabel("super_admin"), "总监管");
  assert.equal(labels.roleLabel("sub_admin"), "分监管");
  assert.equal(labels.roleLabel("auditor"), "审计员");
  assert.equal(labels.roleLabel("employee"), "员工");
  assert.equal(labels.roleLabel("unknown_role"), "unknown_role");

  assert.equal(labels.accessRoleLabel("editor"), "协作者（可上传）");
  assert.equal(labels.accessRoleLabel("viewer_download"), "只读可下载");
  assert.equal(labels.accessRoleLabel("viewer_preview"), "仅在线预览");
  assert.equal(labels.accessRoleLabel("custom"), "custom");

  assert.equal(labels.governanceModeLabel("two_tier"), "二级监管（分监管初审→总监管终审）");
  assert.equal(labels.governanceModeLabel("none"), "无额外监管");

  assert.equal(labels.statusLabel("approved"), "已通过");
  assert.equal(labels.statusLabel("rejected"), "已驳回");
  assert.equal(labels.statusLabel("mystery"), "mystery");

  assert.equal(labels.eventTypeLabel("access.request_created"), "新的访问申请");
  assert.equal(labels.eventTypeLabel("drawer.member_revoked"), "空间成员已移除");
  assert.equal(labels.eventTypeLabel("unknown.event"), "新动态");
});

test("登录与导航体验：生产包不含演示凭证、切换账号清空表单、角色徽标中文化", () => {
  const page = fs.readFileSync(path.join(srcRoot, "src", "app", "page.tsx"), "utf8");
  const dockerfile = fs.readFileSync(path.join(srcRoot, "Dockerfile"), "utf8");
  assert.doesNotMatch(page, /DEMO_ACCOUNTS|SHOW_DEMO_ACCOUNTS|Admin@123456|SubAdmin@123|User@123456/);
  assert.doesNotMatch(dockerfile, /NEXT_PUBLIC_SHOW_DEMO_ACCOUNTS/);
  assert.match(dockerfile, /COPY --from=builder \/workspace\/web-console\/public \.\/public/);
  assert.match(page, /const \[username, setUsername\] = useState\(""\);/);
  assert.doesNotMatch(page, /placeholder="admin \/ subadmin \/ zhangsan"/);
  assert.match(page, /const handleLogout = \(\) => \{[\s\S]*setUsername\(""\);[\s\S]*setPassword\(""\);[\s\S]*setShowPassword\(false\);/);
  assert.match(page, /id="login-username"[\s\S]*?autoFocus\s+required/);
  assert.match(page, /roleLabel\(user\.global_role\)/);
  assert.match(page, /eventTypeLabel\(item\.event_type\)/);
});

test("审批与组织体验：新建员工不预填弱默认密码、审批枚举文案中文化", () => {
  const panel = fs.readFileSync(
    path.join(srcRoot, "src", "components", "ApprovalsAndAuditPanel.tsx"),
    "utf8"
  );
  const org = fs.readFileSync(
    path.join(srcRoot, "src", "components", "TenantOrgPanel.tsx"),
    "utf8"
  );
  assert.doesNotMatch(panel + org, /Pass@123456/);
  assert.match(org, /const \[password, setPassword\] = useState\(""\);/);
  assert.match(org, /autoComplete=\{type === "password" \? "new-password" : undefined\}/);
  assert.match(org, /minLength=\{type === "password" \? 6 : undefined\}/);
  assert.match(panel, /statusLabel\(res\.status\)/);
  assert.match(panel, /accessRoleLabel\(r\.requested_role\)/);
  assert.match(panel, /governanceModeLabel\(a\.governance_mode\)/);
  assert.match(org, /roleLabel\(u\.global_role\)|roleLabel\(item\.global_role\)/);
});
