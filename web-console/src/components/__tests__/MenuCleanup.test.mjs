import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const srcRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const sourceOf = (...parts) => fs.readFileSync(path.join(srcRoot, ...parts), "utf8");

test("W5 侧栏 4 组与后台 4 组、业务模块动态入口", () => {
  const page = sourceOf("app", "page.tsx");
  const nav = page.slice(page.indexOf("const navGroups:"), page.indexOf("const adminTabs ="));
  const groups = ["日常办公", "AI 助手", "业务模块", "系统管理"];
  assert.deepEqual(groups.map((label) => nav.indexOf(`label: "${label}"`)).every((index) => index >= 0), true);
  assert.deepEqual(
    groups.map((label) => nav.indexOf(`label: "${label}"`)),
    [...groups.map((label) => nav.indexOf(`label: "${label}"`))].sort((a, b) => a - b),
  );
  for (const label of ["首页", "对话", "待办", "我的助手", "管理后台"]) {
    assert.ok(nav.includes(`label: "${label}"`), `missing nav item ${label}`);
  }
  assert.ok(!nav.includes('label: "文件柜"'), "duplicate 文件柜 menu should be removed");
  assert.match(page, /const bizModules = systemCaps\?\.biz_modules \?\? \[\];/);
  assert.match(page, /buildBizEmbedUrl\(activeBizModule\.web_entry_url/);
  assert.match(page, /href=\{activeBizOpenUrl \?\? activeBizModule\.web_entry_url\}/);
  assert.match(page, /visibleAdminTabGroups\(user\)/);
  assert.doesNotMatch(page, /section === "relay"|label: "分享与跨部门接力"/);
});

test("W5 清理占位盒、只读误导文案、英文角色枚举与非审批人飞书提示", () => {
  const figma = sourceOf("components", "FigmaCenters.tsx");
  assert.doesNotMatch(figma, /尚未开放|在线办公规划|在线 Word|在线 Excel|绘图白板|AI 绘图/);
  const workspace = sourceOf("components", "DrawerWorkspace.tsx");
  assert.doesNotMatch(workspace, /当前为只读权限，无法上传/);
  assert.match(workspace, /当前分类暂无文件（你当前只有查看权限）/);
  assert.doesNotMatch(workspace, /ROLE_LABELS\[g\.role\] \|\| g\.role/);
  assert.match(workspace, /collection_scoped: "仅限授权目录"/);
  const collectionPerms = sourceOf("components", "CollectionPermissions.tsx");
  assert.doesNotMatch(collectionPerms, /viewer_download: "可读可下载"/);
  assert.match(collectionPerms, /viewer_download: "只读可下载"/);
  assert.doesNotMatch(collectionPerms, /roles\[role as keyof typeof roles\] \?\? role/);
  const approvals = sourceOf("components", "ApprovalsAndAuditPanel.tsx");
  assert.match(approvals, /const hasOtherApplicants = requests\.some\(\(r\) => r\.applicant_user_id !== currentUser\?\.id\);/);
  assert.match(approvals, /\{showFeishuApprovalTip && \(/);
});

test("功能整理：底座与业务权限分组呈现、跨页精准落点、定时预设与日志口径区分", () => {
  const rbac = sourceOf("components", "RbacPermissionsCard.tsx");
  assert.match(rbac, /已启用业务模块/);
  assert.match(rbac, /通用能力/);
  assert.doesNotMatch(rbac, /全部 10 项权限/);

  const consoleSrc = sourceOf("components", "AgentsConsole.tsx");
  assert.match(consoleSrc, /id="web-delegation-matrix"/);
  assert.match(consoleSrc, /scopeGroupMeta/);
  assert.match(consoleSrc, /仅记录通过连接密钥代你发起的调用/);

  const notif = sourceOf("components", "NotificationPreferencesCard.tsx");
  assert.match(notif, /DIGEST_PRESETS/);
  assert.match(notif, /aria-label="常用定时频率"/);

  const page = sourceOf("app", "page.tsx");
  assert.match(page, /setAssistantsFocusTab\(\{ tab: "overview"/);
  assert.match(page, /setGrantsFocusNonce/);

  const ws = sourceOf("components", "AgentWorkstationPanel.tsx");
  assert.match(ws, /网页本人操作/);
  assert.match(ws, /AI 代理执行/);
});
