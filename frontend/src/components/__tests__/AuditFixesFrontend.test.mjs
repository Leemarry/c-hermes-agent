import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

const root = path.resolve(import.meta.dirname, "../../..");
const read = (rel) => fs.readFileSync(path.join(root, rel), "utf8");

test("资产预览/下载只使用短时签名地址，不再拼接长期 JWT 查询串", () => {
  const apiTs = read("src/lib/api.ts");
  const workspace = read("src/components/DrawerWorkspace.tsx");
  const search = read("src/components/SearchPanel.tsx");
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
  assert.match(panel, /\{readOnly && <div[^>]*>当前为只读视角/);
  assert.ok(panel.includes('{!readOnly && <Button size="xs" variant="outline"'));
  assert.ok(panel.includes('{!readOnly && <Button size="xs" variant="ghost"'));
  assert.ok(panel.includes("立即试跑"));
  assert.match(workstation, /<InsightRulesPanel[^>]*readOnly=\{!data\.is_owner\}/);
});

test("Wiki 详情展示反向链接并可跳转，后端批量返回 backlinks", () => {
  const workspace = read("src/components/DrawerWorkspace.tsx");
  const wikiRoute = read("../backend/app/api/routes/wiki.py");
  assert.match(workspace, /wikiDetail\.backlinks/);
  assert.match(workspace, /反向链接（引用了本页的其他知识页）/);
  assert.match(wikiRoute, /backlinks = \[/);
  assert.match(wikiRoute, /collection_acl_clause\(WikiPage, acl\)/);
});

test("窄屏自适应：侧边栏在 <1024px 折叠为横向顶栏并强制收起抽屉树", () => {
  const page = read("src/app/page.tsx");
  const css = read("src/app/globals.css");
  assert.match(page, /matchMedia\("\(max-width: 1023px\)"\)/);
  assert.match(page, /app-sidebar/);
  assert.match(page, /app-nav-label/);
  assert.match(page, /aria-label="切换抽屉"/);
  assert.match(css, /@media \(max-width: 1023px\)/);
  assert.match(css, /\.app-sidebar\s*\{[^}]*flex-direction:\s*row/);
});
