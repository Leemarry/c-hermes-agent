import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import Module from "node:module";
import { fileURLToPath } from "node:url";
import ts from "typescript";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, "../../..");
const srcRoot = path.join(frontendRoot, "src");
const require = Module.createRequire(import.meta.url);

const origResolve = Module._resolveFilename;
Module._resolveFilename = function resolve(request, parent, isMain, options) {
  if (request.startsWith("@/")) {
    const mapped = path.join(srcRoot, request.slice(2));
    for (const cand of [mapped, `${mapped}.ts`, `${mapped}.tsx`, path.join(mapped, "index.ts"), path.join(mapped, "index.tsx")]) {
      if (fs.existsSync(cand) && fs.statSync(cand).isFile()) return cand;
    }
  }
  return origResolve.call(this, request, parent, isMain, options);
};
for (const ext of [".ts", ".tsx"]) {
  require.extensions[ext] = (mod, filename) => {
    const source = fs.readFileSync(filename, "utf8");
    const out = ts.transpileModule(source, {
      fileName: filename,
      compilerOptions: {
        module: ts.ModuleKind.CommonJS,
        target: ts.ScriptTarget.ES2020,
        jsx: ts.JsxEmit.ReactJSX,
        esModuleInterop: true,
      },
    }).outputText;
    mod._compile(out, filename);
  };
}

const sourceOf = (...parts) => fs.readFileSync(path.join(srcRoot, ...parts), "utf8");
const { OUTPUT_FORMAT_LABELS, outputFormatLabel } = require("../collab-tasks/collabTasksLogic.ts");
const { officeDeliverableLabel } = require("../preview/previewLogic.ts");
const { PreviewWorkbench } = require("../preview/PreviewWorkbench.tsx");
const { UnifiedSearchModal } = require("../UnifiedSearchModal.tsx");

test("P2-1：多形态可编辑成品枚举与 PreviewWorkbench 视觉自检徽章/办公下载卡", () => {
  for (const fmt of ["docx", "xlsx", "pdf", "pptx", "xmind"]) {
    assert.ok(OUTPUT_FORMAT_LABELS[fmt], `缺少格式标签 ${fmt}`);
    assert.ok(outputFormatLabel(fmt).includes(fmt));
  }
  const createSrc = sourceOf("components", "collab-tasks", "TaskCreateModals.tsx");
  const detailSrc = sourceOf("components", "collab-tasks", "TaskDetailModal.tsx");
  for (const fmt of ["docx", "xlsx", "pdf", "pptx", "xmind"]) {
    assert.match(createSrc, new RegExp(`"${fmt}"`));
    assert.match(detailSrc, new RegExp(`"${fmt}"`));
  }
  assert.equal(officeDeliverableLabel("方案.docx", ""), "可编辑 Word 文档 (.docx)");
  assert.equal(officeDeliverableLabel("预算.xlsx", ""), "可编辑 Excel 表格 (.xlsx)");
  assert.equal(officeDeliverableLabel("汇报.pptx", ""), "可编辑 PPT 演示稿 (.pptx)");
  assert.equal(officeDeliverableLabel("脑图.xmind", ""), "可编辑 XMind 思维导图 (.xmind)");

  const html = renderToStaticMarkup(React.createElement(PreviewWorkbench, {
    tabs: [{
      id: "office:1",
      title: "季度汇报.pptx",
      kind: "binary",
      sourceType: "asset",
      assetId: "a1",
      originId: "orig-12345678",
      visualQa: { passed: true, attempts: 2, auto_repaired: true, summary: "已自动修复" },
    }],
    activeTabId: "office:1",
    onSelectTab: () => {},
    onCloseTab: () => {},
    onClosePane: () => {},
  }));
  assert.match(html, /可编辑 PPT 演示稿/);
  assert.match(html, /视觉自检已自动修复通过/);
  assert.match(html, /下载文件/);

  const saveSrc = sourceOf("components", "chat", "SaveChatArtifactModal.tsx");
  for (const fmt of ["docx", "xlsx", "pdf", "pptx", "xmind"]) {
    assert.match(saveSrc, new RegExp(`value: "${fmt}"`));
  }
});

test("P2-2：会话内自建技能工坊 + 技能库个人试跑与发新版", () => {
  const workshopSrc = sourceOf("components", "chat", "ChatSkillWorkshopModal.tsx");
  assert.match(workshopSrc, /api\.scaffoldSkillWorkshop/);
  assert.match(workshopSrc, /api\.preflightSkillWorkshop/);
  assert.match(workshopSrc, /api\.trialSkillPackage/);
  assert.match(workshopSrc, /提交公司 PR 审核/);
  assert.match(workshopSrc, /保存个人草稿并试跑/);
  assert.match(workshopSrc, /用于 \/ 仅当 \/ 不要用于/);

  const chatSrc = sourceOf("components", "ChatPanel.tsx");
  assert.match(chatSrc, /打包为技能/);
  assert.match(chatSrc, /<ChatSkillWorkshopModal/);

  const libSrc = sourceOf("components", "SkillLibraryPanel.tsx");
  assert.match(libSrc, /自建技能/);
  assert.match(libSrc, /个人试跑/);
  assert.match(libSrc, /发新版/);
  assert.match(libSrc, /api\.trialSkillPackage/);
  assert.match(libSrc, /api\.newSkillPackageVersion/);
});

test("P2-3：外部 MCP 安全治理面板与 SSRF / 委托裁剪接入生态与助手页", () => {
  const mcpSrc = sourceOf("components", "ExternalMcpPanel.tsx");
  assert.match(mcpSrc, /api\.listExternalMcpServers/);
  assert.match(mcpSrc, /api\.createExternalMcpServer/);
  assert.match(mcpSrc, /api\.probeExternalMcpServer/);
  assert.match(mcpSrc, /api\.listAuthorizedExternalMcpTools/);
  assert.match(mcpSrc, /非模型管理员禁填内网\/本机地址/);
  assert.match(mcpSrc, /修改地址会清空旧密钥/);

  const ecoSrc = sourceOf("components", "FigmaCenters.tsx");
  assert.match(ecoSrc, /<ExternalMcpPanel/);
  const hubSrc = sourceOf("components", "AgentHubPanel.tsx");
  assert.match(hubSrc, /<ExternalMcpPanel/);
});

test("P2-4：全站统一搜索弹窗（Ctrl+K / 左栏搜索）支持 5 类结果与一键直达", () => {
  const html = renderToStaticMarkup(React.createElement(UnifiedSearchModal, {
    token: "tk",
    open: true,
    onClose: () => {},
    onJumpFile: () => {},
    onJumpCollab: () => {},
    onJumpChat: () => {},
    onJumpTodo: () => {},
    onOpenChatHistory: () => {},
  }));
  assert.match(html, /aria-label="全站统一搜索"/);
  for (const label of ["全部", "文件", "协作", "对话", "待办", "成员"]) {
    assert.ok(html.includes(label), `缺少分类标签 ${label}`);
  }
  assert.match(html, /权限与隐私实时过滤/);

  const pageSrc = sourceOf("app", "page.tsx");
  assert.match(pageSrc, /<UnifiedSearchModal/);
  assert.match(pageSrc, /setUnifiedSearchOpen\(true\)/);
  assert.match(pageSrc, /onJumpFile=/);
  assert.match(pageSrc, /onJumpCollab=/);
  assert.match(pageSrc, /onJumpChat=/);
  assert.match(pageSrc, /onJumpTodo=/);
});
