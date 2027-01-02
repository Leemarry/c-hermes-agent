import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const srcRoot = path.resolve(__dirname, "../..");
const repoRoot = path.resolve(srcRoot, "..", "..");
const sourceOf = (...parts) => fs.readFileSync(path.join(srcRoot, ...parts), "utf8");

test("全局非敏感参数配置与后台页面可实时调整，零密钥硬编码", () => {
  const defaultsPath = path.join(repoRoot, "config", "platform-defaults.json");
  assert.equal(fs.existsSync(defaultsPath), true, "缺少统一非敏感配置文件 config/platform-defaults.json");
  const rawDefaults = fs.readFileSync(defaultsPath, "utf8");
  assert.doesNotMatch(rawDefaults, /Admin@123456|dev-change-me|minioadmin123|sk-[a-zA-Z0-9]{10,}/);
  const parsed = JSON.parse(rawDefaults);
  for (const key of [
    "max_assistants_per_user",
    "assistant_workspace_quota_mb",
    "max_upload_file_mb",
    "max_runtime_artifact_mb",
    "min_personal_carve_mb",
    "collab_project_limit_mb",
  ]) {
    assert.ok(parsed.limits[key], `config/platform-defaults.json 缺少配置项 ${key}`);
  }

  const card = sourceOf("components", "PlatformLimitsCard.tsx");
  assert.match(card, /api\.getPlatformLimits/);
  assert.match(card, /api\.updatePlatformLimits/);
  assert.match(card, /全局系统参数与限额/);

  const resources = sourceOf("components", "AdminResources.tsx");
  assert.match(resources, /PlatformLimitsCard/);

  const page = sourceOf("app", "page.tsx");
  assert.match(page, /systemCaps\?\.limits\?\.min_personal_carve_mb/);
});

test("全站功能快速检索台账挂载到管理后台总览，且废旧 SearchPanel 已彻底删除", () => {
  const catalogPath = path.join(repoRoot, "config", "feature-catalog.json");
  assert.equal(fs.existsSync(catalogPath), true, "缺少全站功能总台账 config/feature-catalog.json");
  const catalog = JSON.parse(fs.readFileSync(catalogPath, "utf8"));
  assert.ok(Array.isArray(catalog.features) && catalog.features.length >= 20);

  const card = sourceOf("components", "FeatureCatalogCard.tsx");
  assert.match(card, /api\.searchFeatureCatalog/);
  assert.match(card, /全站功能快速检索/);

  const overview = sourceOf("components", "AdminOverview.tsx");
  assert.match(overview, /FeatureCatalogCard/);

  assert.equal(fs.existsSync(path.join(srcRoot, "components", "SearchPanel.tsx")), false, "废弃 SearchPanel.tsx 应已彻底删除");
  const spaceChat = sourceOf("components", "space-chat", "SpaceChatWorkspace.tsx");
  assert.match(spaceChat, /UnifiedComposer/, "UnifiedComposer 应已在 SpaceChatWorkspace 中挂载启用");
});
