import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const consoleRoot = path.resolve(__dirname, "..", "..", "..");
const srcRoot = path.join(consoleRoot, "src");

const BANNED_EN_RE = /\b(massage|massage_store|therapist|restaurant)\b/i;
const BANNED_ZH_WORDS = ["按摩", "技师", "门店", "餐饮", "巡店", "报修工单"];
const STATIC_BIZ_IMPORT_RE = /(?:from\s+["'](?:@biz\/|\.\.\/.*biz\/)|import\(\s*["'](?:@biz\/|\.\.\/.*biz\/))/;

function walkSourceFiles(dir) {
  const out = [];
  let entries;
  try {
    entries = fs.readdirSync(dir, { withFileTypes: true });
  } catch (err) {
    if (err && (err.code === "EPERM" || err.code === "EACCES")) return out;
    throw err;
  }
  for (const entry of entries) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === "__tests__" || entry.name === "node_modules") continue;
      out.push(...walkSourceFiles(full));
    } else if (/\.(ts|tsx|js|jsx|mjs)$/.test(entry.name)) {
      out.push(full);
    }
  }
  return out;
}

test("R1: web-console never imports business service code or @biz alias", () => {
  const violations = [];
  for (const file of walkSourceFiles(srcRoot)) {
    const rel = path.relative(srcRoot, file);
    const text = fs.readFileSync(file, "utf8");
    if (STATIC_BIZ_IMPORT_RE.test(text)) violations.push(rel);
  }
  assert.deepEqual(violations, [], `Unexpected hardcoded biz import(s): ${violations.join(", ")}`);
  const tsconfig = fs.readFileSync(path.join(consoleRoot, "tsconfig.json"), "utf8");
  assert.ok(!tsconfig.includes("@biz/"), "tsconfig must not keep @biz alias");
  const pkg = JSON.parse(fs.readFileSync(path.join(consoleRoot, "package.json"), "utf8"));
  assert.ok(!pkg.scripts["sync:biz"] && !pkg.scripts.predev && !pkg.scripts.prebuild);
});

test("R2: web-console src contains zero vertical business vocabulary", () => {
  const violations = [];
  for (const file of walkSourceFiles(srcRoot)) {
    const rel = path.relative(srcRoot, file);
    const text = fs.readFileSync(file, "utf8");
    const enMatch = text.match(BANNED_EN_RE);
    if (enMatch) violations.push(`${rel}: ${enMatch[0]}`);
    for (const word of BANNED_ZH_WORDS) {
      if (text.includes(word)) violations.push(`${rel}: ${word}`);
    }
  }
  assert.deepEqual(violations, [], `Business words leaked into web-console: ${violations.join(", ")}`);
});

test("R3: business menu is a thin navigation to registry web_entry_url (no in-console business pages)", () => {
  const page = fs.readFileSync(path.join(srcRoot, "app", "page.tsx"), "utf8");
  assert.match(page, /mod\.web_entry_url/);
  assert.ok(!page.includes("href={`/biz/"), "old in-console business route should be gone");
  const shellPage = path.join(srcRoot, "app", "biz", "[module]", "[page]", "page.tsx");
  const shellClient = path.join(srcRoot, "app", "biz", "[module]", "[page]", "BizModuleHostClient.tsx");
  assert.ok(!fs.existsSync(shellPage), "business host page should be removed");
  assert.ok(!fs.existsSync(shellClient), "business host client should be removed");
  assert.ok(!fs.existsSync(path.join(consoleRoot, "scripts", "sync-biz-registry.mjs")));
  const agentsConsole = fs.readFileSync(path.join(srcRoot, "components", "AgentsConsole.tsx"), "utf8");
  assert.match(agentsConsole, /!s\.scope_key\.startsWith\("biz:"\)/);
});
