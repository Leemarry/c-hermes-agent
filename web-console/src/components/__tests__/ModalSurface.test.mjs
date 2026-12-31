import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const srcRoot = path.resolve(__dirname, "../../..");
const cssPath = path.join(srcRoot, "src", "app", "globals.css");
const css = fs.readFileSync(cssPath, "utf8");

test("弹层表面：ui-modal-panel 自带不透明底色，未传 bg-white 的弹层不再透明穿帮", () => {
  const rules = [...css.matchAll(/\.ui-modal-panel\s*\{([^}]*)\}/g)].map((m) => m[1]);
  assert.ok(rules.length > 0, "缺少 .ui-modal-panel 样式");
  const hasSolidSurface = rules.some((body) =>
    /background(?:-color)?:\s*(#fff(?:fff)?\b|white\b|rgba\(\s*255,\s*255,\s*255,\s*(?:1|0?\.9\d?)\s*\))/i.test(body),
  );
  assert.ok(hasSolidSurface, ".ui-modal-panel 必须自带不透明底色，否则没有调用方传 bg-white 的弹层会透明");
});

test("弹层宽度与内边距：所有 <Modal> 都有最大宽度，修复过的贴边弹层都带内边距与滚动限高", () => {
  const files = [];
  const walk = (dir) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        if (entry.name !== "__tests__") walk(full);
      } else if (entry.name.endsWith(".tsx")) {
        files.push(full);
      }
    }
  };
  walk(path.join(srcRoot, "src"));

  const offenders = [];
  for (const file of files) {
    const text = fs.readFileSync(file, "utf8");
    for (const match of text.matchAll(/<Modal\b/g)) {
      const start = match.index;
      let depth = 0;
      let end = start;
      let quote = null;
      while (end < text.length) {
        const ch = text[end];
        if (quote) {
          if (ch === "\\") {
            end += 2;
            continue;
          }
          if (ch === quote) quote = null;
        } else if (ch === '"' || ch === "'" || ch === "`") {
          quote = ch;
        } else if (ch === "{") {
          depth += 1;
        } else if (ch === "}") {
          depth -= 1;
        } else if (ch === ">" && depth === 0) {
          break;
        }
        end += 1;
      }
      const tag = text.slice(start, end + 1);
      const cls = tag.match(/className=(?:"([^"]*)"|\{`([^`]*)`\}|\{([A-Z_]+)\})/);
      const raw = cls ? cls[1] || cls[2] || cls[3] || "" : "";
      const line = text.slice(0, start).split("\n").length;
      if (!/max-w-/.test(raw) && raw !== "MODAL_CLS") {
        offenders.push(`${path.relative(srcRoot, file)}:${line} className=${JSON.stringify(raw)}`);
      }
    }
  }
  assert.deepEqual(offenders, [], `以下弹层缺少最大宽度约束:\n${offenders.join("\n")}`);

  const padded = [
    ["src/components/InsightRulesPanel.tsx", /label="新建洞察规则"[\s\S]{0,120}className="max-h-\[90vh\] max-w-2xl overflow-y-auto p-5"/],
    ["src/components/SkillLibraryPanel.tsx", /label="蒸馏为岗位模板"[\s\S]{0,120}className="max-h-\[90vh\] max-w-3xl overflow-y-auto p-5"/],
    ["src/components/SkillLibraryPanel.tsx", /label="克隆岗位助手"[\s\S]{0,120}className="max-h-\[90vh\] max-w-lg overflow-y-auto p-5"/],
    ["src/components/AgentHubPanel.tsx", /label="确认删除助手"[\s\S]{0,60}className="max-w-md"/],
  ];
  for (const [rel, pattern] of padded) {
    const source = fs.readFileSync(path.join(srcRoot, rel), "utf8");
    assert.match(source, pattern, `${rel} 的弹层内边距/宽度基线被改掉`);
  }
});
