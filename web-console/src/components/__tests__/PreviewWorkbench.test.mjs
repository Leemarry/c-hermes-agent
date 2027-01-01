import assert from "node:assert/strict";
import fs from "node:fs";
import Module from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import ts from "typescript";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const consoleRoot = path.resolve(__dirname, "..", "..", "..");
const srcRoot = path.join(consoleRoot, "src");
const require = Module.createRequire(import.meta.url);

// 与现有前端测试同一套即时 TS/TSX 编译挂钩（无额外依赖）
const origResolve = Module._resolveFilename;
Module._resolveFilename = function resolveHook(request, parent, isMain, options) {
  if (request.startsWith("@/")) {
    const mapped = path.join(srcRoot, request.slice(2));
    for (const candidate of [mapped, `${mapped}.ts`, `${mapped}.tsx`, path.join(mapped, "index.ts"), path.join(mapped, "index.tsx")]) {
      if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) return candidate;
    }
  }
  if (request.startsWith(".") && parent?.filename) {
    const base = path.resolve(path.dirname(parent.filename), request);
    for (const candidate of [`${base}.ts`, `${base}.tsx`, path.join(base, "index.ts"), path.join(base, "index.tsx")]) {
      if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) return candidate;
    }
  }
  return origResolve.call(this, request, parent, isMain, options);
};
for (const ext of [".ts", ".tsx"]) {
  require.extensions[ext] = (mod, filename) => {
    const code = fs.readFileSync(filename, "utf8");
    const out = ts.transpileModule(code, {
      fileName: filename,
      compilerOptions: {
        module: ts.ModuleKind.CommonJS,
        target: ts.ScriptTarget.ES2020,
        jsx: ts.JsxEmit.ReactJSX,
        esModuleInterop: true,
        strict: false,
      },
    });
    mod._compile(out.outputText, filename);
  };
}

const logic = require("../preview/previewLogic.ts");
const { SafeMarkdown } = require("../preview/SafeMarkdown.tsx");
const { PreviewWorkbench } = require("../preview/PreviewWorkbench.tsx");
const render = (Comp, props) => renderToStaticMarkup(React.createElement(Comp, props));

test("previewLogic：按 MIME 与扩展名识别 7 类文件", () => {
  assert.equal(logic.detectPreviewKind("协作报告.html", ""), "html");
  assert.equal(logic.detectPreviewKind("doc", "text/html; charset=utf-8"), "html");
  assert.equal(logic.detectPreviewKind("README.md", ""), "markdown");
  assert.equal(logic.detectPreviewKind("notes", "text/markdown"), "markdown");
  assert.equal(logic.detectPreviewKind("日志.txt", ""), "text");
  assert.equal(logic.detectPreviewKind("data.json", ""), "text");
  assert.equal(logic.detectPreviewKind("demo.mp4", ""), "video");
  assert.equal(logic.detectPreviewKind("clip", "video/webm"), "video");
  assert.equal(logic.detectPreviewKind("cover.png", ""), "image");
  assert.equal(logic.detectPreviewKind("vector.svg", "image/svg+xml"), "image");
  assert.equal(logic.detectPreviewKind("plan.pdf", ""), "pdf");
  assert.equal(logic.detectPreviewKind("archive.zip", "application/zip"), "binary");
});

test("previewLogic：链接安全过滤与多标签增删切换", () => {
  assert.equal(logic.safePreviewHref("javascript:alert(1)"), null);
  assert.equal(logic.safePreviewHref("DATA:text/html,<script>alert(1)</script>"), null);
  assert.equal(logic.safePreviewHref("//evil.example/a"), null);
  assert.equal(logic.safePreviewHref("#section-1"), "#section-1");
  assert.equal(logic.safePreviewHref("/spaces/1/tasks"), "/spaces/1/tasks");
  assert.equal(logic.safePreviewHref("mailto:team@example.com"), "mailto:team@example.com");

  let tabs = logic.openPreviewTab([], { id: "a", title: "A.md", kind: "markdown", sourceType: "asset", content: "# A" });
  tabs = logic.openPreviewTab(tabs, { id: "b", title: "B.html", kind: "html", sourceType: "report", content: "<h1>B</h1>" });
  tabs = logic.openPreviewTab(tabs, { id: "a", title: "A-更新.md", kind: "markdown", sourceType: "asset", content: "# A2" });
  assert.equal(tabs.length, 2, "同 id 重复打开应更新而非堆叠重复标签");
  assert.equal(tabs[0].title, "A-更新.md");

  const c1 = logic.closePreviewTab(tabs, "b", "b");
  assert.equal(c1.tabs.length, 1);
  assert.equal(c1.activeId, "a", "关闭当前标签应回退到相邻标签");

  const c2 = logic.closePreviewTab(c1.tabs, c1.activeId, "a");
  assert.deepEqual(c2.tabs, []);
  assert.equal(c2.activeId, null);

  assert.equal(logic.formatPreviewText('{"a":1}', "cfg.json", "application/json"), '{\n  "a": 1\n}');
});

test("SafeMarkdown：渲染标题/代码/表格/列表/链接，并把原始 HTML 与危险链接转义", () => {
  const md = [
    "# 一级标题",
    "",
    "含 **加粗**、`行内代码`、[安全](#ok)、[危险](javascript:alert(1)) 与 <script>alert(9)</script>",
    "",
    "| 列A | 列B |",
    "| --- | --- |",
    "| 1 | 2 |",
    "",
    "- 项一",
    "- 项二",
    "",
    "```ts",
    "const x = 1;",
    "```",
  ].join("\n");
  const html = render(SafeMarkdown, { content: md });
  assert.ok(html.includes("<h1"));
  assert.ok(html.includes("一级标题"));
  assert.ok(/<strong[^>]*>加粗<\/strong>/.test(html));
  assert.ok(html.includes("<code"));
  assert.ok(html.includes('href="#ok"'));
  assert.ok(!html.includes("javascript:"), "危险协议不得渲染为 href");
  assert.ok(!html.includes("<script"), "原始 script 标签不得进入 DOM");
  assert.ok(html.includes("&lt;script&gt;alert(9)&lt;/script&gt;"));
  assert.ok(html.includes("<table"));
  assert.ok(html.includes("<ul"));
  assert.ok(html.includes("const x = 1;"));
});

test("SSR PreviewWorkbench：多标签栏 + HTML 受限沙箱 + MD/TXT/MP4/IMG/PDF/Binary 渲染", () => {
  const noop = () => {};
  const tabs = [
    {
      id: "report:1",
      title: "执行报告.html",
      kind: "html",
      sourceType: "report",
      assetId: "1",
      content: "<html><body><script>alert(1)</script><h1>报告</h1></body></html>",
      evidenceSummary: { verified: 3, inferred: 1 },
    },
    {
      id: "asset:2",
      title: "方案.md",
      kind: "markdown",
      sourceType: "asset",
      assetId: "2",
      content: "# 方案标题",
    },
    {
      id: "asset:3",
      title: "样片.mp4",
      kind: "video",
      sourceType: "asset",
      assetId: "3",
      blobUrl: "blob:local-video",
    },
    {
      id: "asset:4",
      title: "截图.png",
      kind: "image",
      sourceType: "asset",
      assetId: "4",
      blobUrl: "blob:local-img",
    },
    {
      id: "asset:5",
      title: "归档.zip",
      kind: "binary",
      sourceType: "asset",
      assetId: "5",
    },
  ];

  const htmlView = render(PreviewWorkbench, {
    tabs,
    activeTabId: "report:1",
    onSelectTab: noop,
    onCloseTab: noop,
    onClosePane: noop,
    onSaveReport: noop,
  });
  assert.ok(htmlView.includes('role="tablist"'));
  assert.ok(htmlView.includes("执行报告.html"));
  assert.ok(htmlView.includes("方案.md"));
  assert.ok(htmlView.includes("样片.mp4"));
  assert.ok(htmlView.includes('sandbox="allow-downloads"'));
  assert.ok(!/allow-scripts|allow-same-origin|allow-top-navigation|allow-forms|allow-popups/.test(htmlView));
  assert.ok(htmlView.includes('referrerPolicy="no-referrer"'));
  assert.ok(!htmlView.includes("<script"));
  assert.ok(htmlView.includes("原始文本"));
  assert.ok(htmlView.includes("回存空间"));
  assert.ok(htmlView.includes("证据分级"));

  const mdView = render(PreviewWorkbench, { tabs, activeTabId: "asset:2", onSelectTab: noop, onCloseTab: noop, onClosePane: noop });
  assert.ok(mdView.includes("方案标题"));
  assert.ok(mdView.includes("原始文本"));

  const videoView = render(PreviewWorkbench, { tabs, activeTabId: "asset:3", onSelectTab: noop, onCloseTab: noop, onClosePane: noop });
  assert.ok(videoView.includes("<video"));
  assert.ok(videoView.includes("controls"));
  assert.ok(videoView.includes("blob:local-video"));

  const imgView = render(PreviewWorkbench, { tabs, activeTabId: "asset:4", onSelectTab: noop, onCloseTab: noop, onClosePane: noop });
  assert.ok(imgView.includes("<img"));
  assert.ok(imgView.includes("适应窗口") || imgView.includes("原始大小"));

  const binView = render(PreviewWorkbench, { tabs, activeTabId: "asset:5", onSelectTab: noop, onCloseTab: noop, onClosePane: noop });
  assert.ok(binView.includes("暂不支持浏览器内嵌渲染"));
  assert.ok(binView.includes("下载文件"));
});

test("静态安全边界：preview 目录无 dangerouslySetInnerHTML / 外链 / !important / 竞品词", () => {
  const previewDir = path.join(srcRoot, "components", "preview");
  const files = fs.readdirSync(previewDir).filter((f) => /\.(ts|tsx)$/.test(f));
  assert.deepEqual(files.sort(), ["PreviewWorkbench.tsx", "SafeMarkdown.tsx", "previewLogic.ts"]);
  const brandRe = /feishu|飞书|lark|wechat|微信|weixin|钉钉|dingtalk|slack|notion|jira|trello|asana|discord|telegram|whatsapp|zoom|腾讯会议|企业微信|microsoft/i;
  for (const name of files) {
    const raw = fs.readFileSync(path.join(previewDir, name), "utf8");
    const src = raw.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");
    assert.ok(!/dangerouslySetInnerHTML|\.innerHTML\s*=|<script/i.test(src), `${name} 不得注入脚本/HTML`);
    assert.ok(!/https?:\/\//i.test(src), `${name} 不得包含硬编码外链`);
    assert.ok(!/!important/.test(src), `${name} 不得使用 !important`);
    assert.ok(!brandRe.test(src), `${name} 不得包含竞品品牌词`);
  }
});

test("协作增强：detectRunMode 区分进度汇报只读分支，@文件 mention 自动生成 asset_ref", () => {
  const logic = require("../space-chat/spaceChatLogic.ts");
  assert.equal(logic.detectRunMode({ commands: [{ id: "progress-report", kind: "command" }] }), "progress_report");
  assert.equal(logic.detectRunMode({ commands: [{ id: "breakdown", kind: "command" }] }), "breakdown");
  assert.equal(logic.detectRunMode({}), "breakdown");
  const fileOnly = logic.buildOutgoingMessage({
    text: "看一下 @方案.md",
    structured: { mentions: [{ id: "asset-1", kind: "file", label: "方案.md", trigger: "@" }] },
  });
  assert.equal(fileOnly.msg_type, "asset_ref");
  assert.equal(fileOnly.payload_json.asset_id, "asset-1");
  assert.equal(fileOnly.payload_json.asset_title, "方案.md");
  const fileWithAi = logic.buildOutgoingMessage({
    text: "@助手 分析 @方案.md",
    structured: {
      assistantMentioned: true,
      invokesAssistant: true,
      mentions: [
        { id: "assistant", kind: "assistant", label: "助手", trigger: "@" },
        { id: "asset-2", kind: "file", label: "方案.md", trigger: "@" },
      ],
    },
  });
  assert.equal(fileWithAi.msg_type, "ai_command");
  assert.equal(fileWithAi.payload_json.asset_id, "asset-2");
});
