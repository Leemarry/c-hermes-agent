import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "../../..");
const read = (rel) => fs.readFileSync(path.join(root, rel), "utf8");

test("资产预览/下载只使用短时签名地址，不再拼接长期 JWT 查询串", () => {
  const apiTs = read("src/lib/api.ts");
  const workspace = read("src/components/DrawerWorkspace.tsx");
  const search = read("src/components/UnifiedSearchModal.tsx");
  assert.match(apiTs, /assetPreviewUrl/);
  assert.match(apiTs, /assetDownloadUrl/);
  assert.doesNotMatch(apiTs, /assetContentUrl\s*:/);
  assert.doesNotMatch(workspace, /assetContentUrl/);
  assert.doesNotMatch(search, /assetContentUrl/);
  assert.doesNotMatch(workspace, /assetThumbUrl\(token/);
});

test("非主人视角的洞察规则面板为只读，隐藏新建/试跑/删除入口", () => {
  const panel = read("src/components/InsightRulesPanel.tsx");
  const workstation = read("src/components/AgentWorkstationPanel.tsx");
  assert.match(panel, /readOnly\?: boolean/);
  assert.match(panel, /\{readOnly && \(\s*<div[^>]*>\s*当前为只读视角/);
  assert.match(panel, /\{!readOnly && \(\s*<Button[\s\S]*?variant="outline"/);
  assert.match(panel, /\{!readOnly && \(\s*<Button[\s\S]*?variant="ghost"/);
  assert.ok(panel.includes("立即试跑"));
  assert.match(workstation, /<InsightRulesPanel[\s\S]*?readOnly=\{!data\.is_owner\}/);
});

test("Wiki 详情展示反向链接并可跳转，后端批量返回 backlinks", () => {
  const workspace = read("src/components/DrawerWorkspace.tsx");
  const wikiRoute = read("../kernel/app/api/routes/wiki.py");
  assert.match(workspace, /wikiDetail\.backlinks/);
  assert.match(workspace, /引用本页的知识页/);
  assert.match(wikiRoute, /backlinks = \[/);
  assert.match(wikiRoute, /collection_acl_clause\(WikiPage, acl\)/);
});

test("技能工位不混用 Hermes 安装名称与助手技能 ID", () => {
  const workstation = read("src/components/AgentWorkstationPanel.tsx");
  const route = read("../kernel/app/api/routes/workstation.py");
  assert.match(workstation, /助手已连接/);
  assert.doesNotMatch(workstation, /installed_skills\.includes\(skill\.id\)/);
  assert.doesNotMatch(workstation, /已安装到此助手|已加入技能栏/);
  assert.doesNotMatch(workstation, /待 P1 适配器接入|Harness 适配器待接/);
  assert.doesNotMatch(route, /external_harness_pending/);
});

test("窄屏自适应：侧边栏在 <1024px 折叠为横向顶栏并强制收起空间树", () => {
  const page = read("src/app/page.tsx");
  const css = read("src/app/globals.css");
  assert.match(page, /matchMedia\("\(min-width: 1024px\)"\)/);
  assert.match(page, /app-sidebar/);
  assert.match(read("src/components/shell/AdminShell.tsx"), /admin-menu-group/);
  assert.match(page, /app-sidebar-drawers/);
  assert.doesNotMatch(read("src/components/shell/IconRail.tsx"), /app-nav-label/);
  assert.match(read("src/components/shell/IconRail.tsx"), /app-rail-tip/);
  assert.match(read("src/components/shell/IconRail.tsx"), /app-sidebar/);
  assert.match(page, /openL2IfNarrow/);
  assert.match(page, /mobileOpen=\{mobileL2Open\}/);
  assert.match(css, /@media \(max-width: 1023\.98px\)/);
  assert.match(css, /\.app-sidebar-nav-group\s*\{\s*display:\s*contents/);
  assert.match(css, /\.app-sidebar\s*\{[^}]*flex-direction:\s*row/);
});

test("旧登录 token 失效按“登录已失效”清 token，不再误报账号不存在", () => {
  const page = read("src/app/page.tsx");
  assert.match(page, /const AUTH_FAILURE_RE = \/[^/]*账号不存在[^/]*已停用[^/]*\//);
  assert.match(page, /errStatus === 401 \|\| AUTH_FAILURE_RE\.test\(msg\)/);
  assert.match(page, /clearStoredToken\(\)/);
  assert.match(page, /toast\.error\("登录已失效，请重新登录"\)/);
  assert.match(page, /setBootError\(null\)/);
});

test("prefers-reduced-motion 下页签主区不再卡在 fade-in 起始 opacity:0", () => {
  const css = read("src/app/globals.css");
  assert.match(css, /@media \(prefers-reduced-motion: reduce\)[\s\S]*?\.ui-pane\.ui-pane-active\s*\{\s*animation:\s*none !important;\s*opacity:\s*1 !important;/);
});
