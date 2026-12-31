/**
 * 校验 Next.js「App Router 实际加载的客户端 chunk」里 App Router 运行时只被打包 1 份。
 *
 * 背景：远端曾出现 next 被重复打包（两份 LayoutRouterContext / AppRouter，45 对模块），
 * 浏览器加载后抛 `invariant expected layout router to be mounted`。
 * 注意：.next/static/chunks 下还有 Pages Router 的 main-*.js（pages/_app、pages/_error 用），
 * 它不会被 App 路由页面加载，因此本脚本只扫描 build-manifest 的 rootMainFiles 与
 * app-build-manifest 中 App 路由页面实际引用的 chunk，再统计模块导出定义出现次数。
 *
 * 用法：在 web-console/ 下执行 `npm run build` 后运行 `npm run verify:build`。
 */
import fs from "node:fs";
import path from "node:path";
import process from "node:process";

const TOKENS = [
  { label: "AppRouterContext 导出", re: /(?<![A-Za-z0-9_])AppRouterContext\s*:\s*function\s*\(/g, expected: 1 },
  { label: "LayoutRouterContext 导出", re: /(?<![A-Za-z0-9_])LayoutRouterContext\s*:\s*function\s*\(/g, expected: 1 },
  { label: "createEmptyCacheNode 导出", re: /(?<![A-Za-z0-9_])createEmptyCacheNode\s*:\s*function\s*\(/g, expected: 1 },
];

const nextRoot = path.resolve(process.cwd(), ".next");
const buildManifestPath = path.join(nextRoot, "build-manifest.json");
const appBuildManifestPath = path.join(nextRoot, "app-build-manifest.json");

for (const file of [buildManifestPath, appBuildManifestPath]) {
  if (!fs.existsSync(file)) {
    console.error(`未找到构建清单：${file}（请先执行 npm run build）`);
    process.exit(1);
  }
}

const buildManifest = JSON.parse(fs.readFileSync(buildManifestPath, "utf8"));
const appBuildManifest = JSON.parse(fs.readFileSync(appBuildManifestPath, "utf8"));

const referenced = new Set();
for (const chunk of buildManifest.rootMainFiles || []) referenced.add(chunk);
for (const chunks of Object.values(appBuildManifest.pages || {})) {
  for (const chunk of chunks || []) referenced.add(chunk);
}

const files = [];
for (const rel of referenced) {
  if (!/\.js$/.test(rel)) continue;
  const full = path.join(nextRoot, rel);
  if (!fs.existsSync(full)) {
    console.error(`清单引用的 chunk 不存在：${rel}`);
    process.exit(1);
  }
  files.push(full);
}
if (files.length === 0) {
  console.error("App 路由清单未引用任何 JS chunk");
  process.exit(1);
}

let failed = false;
for (const token of TOKENS) {
  const hits = [];
  for (const file of files) {
    const source = fs.readFileSync(file, "utf8");
    const count = (source.match(token.re) || []).length;
    if (count > 0) hits.push({ file: path.relative(process.cwd(), file), count });
  }
  const total = hits.reduce((sum, hit) => sum + hit.count, 0);
  const detail = hits.map((hit) => `${hit.file}×${hit.count}`).join(", ") || "无";
  if (total !== token.expected) {
    failed = true;
    console.error(`[FAIL] ${token.label}：期望 ${token.expected} 份，实际 ${total} 份（${detail}）`);
  } else {
    console.log(`[OK] ${token.label}：${total} 份（${detail}）`);
  }
}

if (failed) {
  console.error("App Router 运行时在 App 路由加载的 chunk 中出现重复打包，请清理 node_modules / .next 后重新构建。");
  process.exit(1);
}
console.log(`校验通过：App 路由加载的 ${files.length} 个客户端 chunk 中，App Router 运行时各仅 1 份。`);
