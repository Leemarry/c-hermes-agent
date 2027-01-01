/**
 * 结构化聊天输入（@ 提及 / 斜杠命令）纯逻辑、SSR 与静态契约测试。
 * 运行：在 web-console/ 下执行 node --test src/components/__tests__/StructuredComposer.test.mjs
 */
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
const consoleRoot = path.resolve(__dirname, "..", "..", "..");
const srcRoot = path.join(consoleRoot, "src");

const originalResolve = Module._resolveFilename;
Module._resolveFilename = function resolve(request, parent, isMain, options) {
  const mapped = request.startsWith("@/") ? path.join(srcRoot, request.slice(2)) : request;
  return originalResolve.call(this, mapped, parent, isMain, options);
};
function compileTs(module, filename) {
  const source = fs.readFileSync(filename, "utf8");
  const output = ts.transpileModule(source, {
    fileName: filename,
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2020,
      jsx: ts.JsxEmit.ReactJSX,
      esModuleInterop: true,
    },
  }).outputText;
  module._compile(output, filename);
}
require.extensions[".ts"] = compileTs;
require.extensions[".tsx"] = compileTs;

const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const logic = require("../composer/structuredComposerLogic.ts");
const composerLogic = require("../composer/composerLogic.ts");
const chatLogic = require("../space-chat/spaceChatLogic.ts");
const { StructuredComposerInput } = require("../composer/StructuredComposerInput.tsx");

function read(rel) {
  return fs.readFileSync(path.join(consoleRoot, rel), "utf8");
}

test("触发识别：@ 与 / 只在开头或空白后触发，不在邮箱 / URL / 连续触发符里误触发", () => {
  assert.deepEqual(logic.findTriggerBeforeCaret("@"), { trigger: "@", query: "", start: 0, end: 1 });
  assert.deepEqual(logic.findTriggerBeforeCaret("你好 @李"), { trigger: "@", query: "李", start: 3, end: 5 });
  assert.deepEqual(logic.findTriggerBeforeCaret("你好\n/"), { trigger: "/", query: "", start: 3, end: 4 });
  assert.deepEqual(logic.findTriggerBeforeCaret("你好 /拆"), { trigger: "/", query: "拆", start: 3, end: 5 });
  assert.equal(logic.findTriggerBeforeCaret("你好 @李 "), null, "空白已结束查询");
  assert.equal(logic.findTriggerBeforeCaret("abc@"), null, "紧贴文字后的 @ 不触发");
  assert.equal(logic.findTriggerBeforeCaret("mail a@b"), null, "邮箱不触发");
  assert.equal(logic.findTriggerBeforeCaret("http://x"), null, "URL 斜杠不触发");
  assert.equal(logic.findTriggerBeforeCaret("你好 @@助"), null, "连续触发符不触发");
  assert.equal(logic.findTriggerBeforeCaret("你好 @" + "a".repeat(41)), null, "超长查询不触发");
  assert.equal(logic.findTriggerBeforeCaret(""), null);
});

test("候选过滤：按触发符隔离、助手优先、前缀命中优先、描述 / 关键词可搜", () => {
  const assistant = logic.assistantCandidate();
  const member = {
    id: "u-2",
    trigger: "@",
    kind: "member",
    label: "李工",
    description: "空间成员",
    keywords: ["u-2", "成员"],
  };
  const file = {
    id: "asset-1",
    trigger: "@",
    kind: "file",
    label: "十店春季促销方案.md",
    description: "引用空间文件",
  };
  const skill = {
    id: "s-weekly",
    trigger: "/",
    kind: "skill",
    label: "周报生成",
    description: "汇总周报",
    invokesAssistant: true,
  };
  const candidates = [member, file, ...logic.DEFAULT_SLASH_COMMANDS, skill, assistant];

  assert.deepEqual(
    logic.filterCandidates(candidates, "@", "").map((item) => item.kind),
    ["assistant", "member", "file"],
    "空查询按助手 → 成员 → 文件排序，且不混入斜杠命令",
  );
  assert.deepEqual(
    logic.filterCandidates(candidates, "@", "李").map((item) => item.id),
    ["u-2"],
  );
  assert.deepEqual(
    logic.filterCandidates(candidates, "@", "促销").map((item) => item.id),
    ["asset-1"],
    "文件标题包含查询可命中",
  );
  assert.ok(
    logic.filterCandidates(candidates, "/", "").every((item) => item.trigger === "/"),
    "斜杠菜单不混入 @ 候选",
  );
  const weekly = logic.filterCandidates(candidates, "/", "周报");
  assert.equal(weekly[0].id, "s-weekly", "标签前缀命中优先于关键词命中");
  assert.ok(weekly.some((item) => item.id === "progress-report"), "命令关键词 周报 也能命中进度汇报");
  assert.equal(logic.filterCandidates(candidates, "@", "不存在", 9).length, 0);
  assert.equal(logic.filterCandidates(candidates, "@", "", 2).length, 2, "limit 生效");
  assert.equal(logic.kindLabel("assistant"), "助手");
  assert.equal(logic.kindLabel("command"), "命令");
  assert.equal(logic.kindLabel("skill"), "技能");
});

test("结构化值组装：正文可读、提及与命令分开、重复 Token 去重、是否唤起 AI 只看结构化数据", () => {
  const assistant = logic.assistantCandidate();
  const member = { id: "u-2", trigger: "@", kind: "member", label: "李工" };
  const progress = logic.slashCommandCandidate("progress-report");
  assert.ok(progress);

  const withAssistant = logic.buildComposerValue([
    { type: "text", text: "请 " },
    { type: "token", token: assistant },
    { type: "text", text: " 汇总" },
  ]);
  assert.equal(withAssistant.text, "请 @助手 汇总");
  assert.equal(withAssistant.assistantMentioned, true);
  assert.equal(withAssistant.invokesAssistant, true);
  assert.deepEqual(withAssistant.mentions, [
    { id: "assistant", kind: "assistant", label: "助手", trigger: "@" },
  ]);
  assert.deepEqual(withAssistant.commands, []);

  const memberOnly = logic.buildComposerValue([
    { type: "text", text: "请 " },
    { type: "token", token: member },
    { type: "text", text: " 看一下" },
  ]);
  assert.equal(memberOnly.text, "请 @李工 看一下");
  assert.equal(memberOnly.assistantMentioned, false);
  assert.equal(memberOnly.invokesAssistant, false, "只提及成员不唤起 AI");
  assert.equal(memberOnly.mentions.length, 1);

  const slash = logic.buildComposerValue([
    { type: "token", token: progress },
    { type: "text", text: " 十店春季促销" },
  ]);
  assert.equal(slash.text, "/进度汇报 十店春季促销");
  assert.equal(slash.assistantMentioned, false);
  assert.equal(slash.commands.length, 1);
  assert.equal(slash.invokesAssistant, true, "默认斜杠命令唤起 AI");

  const nonAiSlash = logic.buildComposerValue([
    { type: "token", token: { id: "memo", kind: "command", label: "备忘", trigger: "/", invokesAssistant: false } },
  ]);
  assert.equal(nonAiSlash.invokesAssistant, false);

  const duplicate = logic.buildComposerValue([
    { type: "token", token: assistant },
    { type: "text", text: " " },
    { type: "token", token: assistant },
  ]);
  assert.equal(duplicate.mentions.length, 1, "同一助手 Token 不重复记入结构化 mentions");
  assert.equal(duplicate.text, "@助手 @助手");

  const plain = logic.valueFromPlainText("@助手 手打文字");
  assert.equal(plain.assistantMentioned, false);
  assert.equal(plain.invokesAssistant, false);
  assert.equal(plain.mentions.length, 0);
  assert.equal(logic.EMPTY_COMPOSER_VALUE.text, "");
});

test("默认斜杠命令：都有真实指令，ID 稳定可被 Harness prompt 读取", () => {
  assert.ok(logic.DEFAULT_SLASH_COMMANDS.length >= 3);
  const seen = new Set();
  for (const command of logic.DEFAULT_SLASH_COMMANDS) {
    assert.equal(command.trigger, "/");
    assert.equal(command.kind, "command");
    assert.ok(command.id && !seen.has(command.id), "命令 ID 唯一");
    seen.add(command.id);
    assert.ok(command.label && command.description);
    assert.ok(command.instruction && command.instruction.length > 12, "每个命令必须有可发送给 Harness 的真实指令");
    assert.equal(command.invokesAssistant, true);
    assert.equal(logic.slashCommandCandidate(command.id)?.id, command.id);
  }
  assert.equal(logic.slashCommandCandidate("no-such-command"), null);
});

test("出站消息与 Harness prompt：手打 @助手 不触发 AI，结构化 Token / 命令才触发", () => {
  const plain = chatLogic.buildOutgoingMessage({ text: "@助手 手打文字" });
  assert.equal(plain.msg_type, "text");
  assert.equal(plain.mentions_assistant, false);

  const command = chatLogic.buildOutgoingMessage({
    text: "@助手 帮我拆解目标",
    mentionsAssistant: true,
    structured: {
      mentions: [{ id: "assistant", kind: "assistant", label: "助手", trigger: "@" }],
      commands: [],
      assistantMentioned: true,
      invokesAssistant: true,
    },
  });
  assert.equal(command.msg_type, "ai_command");
  assert.equal(command.mentions_assistant, true);
  assert.deepEqual(command.payload_json.mentions, [
    { id: "assistant", kind: "assistant", label: "助手", trigger: "@" },
  ]);
  assert.equal(command.payload_json.mentions_assistant, true);

  const slash = chatLogic.buildOutgoingMessage({
    text: "/拆解目标 十店春季促销",
    structured: {
      mentions: [],
      commands: [{ id: "breakdown", kind: "command", label: "拆解目标", trigger: "/" }],
      assistantMentioned: false,
      invokesAssistant: true,
    },
  });
  assert.equal(slash.msg_type, "ai_command");
  assert.equal(slash.mentions_assistant, false);
  assert.deepEqual(slash.payload_json.commands, [
    { id: "breakdown", kind: "command", label: "拆解目标", trigger: "/", invokes_assistant: true },
  ]);

  const memberOnly = chatLogic.buildOutgoingMessage({
    text: "@李工 请看",
    structured: {
      mentions: [{ id: "u-2", kind: "member", label: "李工", trigger: "@" }],
      commands: [],
      assistantMentioned: false,
      invokesAssistant: false,
    },
  });
  assert.equal(memberOnly.msg_type, "text");
  assert.equal(memberOnly.mentions_assistant, false);
  assert.equal(memberOnly.payload_json.mentions.length, 1);

  const rawPrompt = chatLogic.buildHarnessPrompt("  帮我想想下一步  ", {});
  assert.equal(rawPrompt, "帮我想想下一步");
  const slashPrompt = chatLogic.buildHarnessPrompt("/拆解目标 十店春季促销", slash.payload_json);
  const expectedInstruction = logic.slashCommandCandidate("breakdown").instruction;
  assert.ok(slashPrompt.startsWith(expectedInstruction));
  assert.ok(slashPrompt.includes("用户消息：/拆解目标 十店春季促销"));
  assert.equal(
    chatLogic.buildHarnessPrompt("原文", { commands: [{ id: "unknown-id" }] }),
    "原文",
    "未知命令不得伪造指令",
  );

  // 历史后端会把 ai_command 的 payload.mentions_assistant 补成 true；斜杠命令不能因此显示成 @助手。
  assert.equal(
    chatLogic.isAssistantMention({
      id: "m-slash",
      sender_type: "user",
      content_text: "/拆解目标",
      msg_type: "ai_command",
      mentions_assistant: true,
      payload_json: {
        mentions_assistant: true,
        commands: [{ id: "breakdown", kind: "command", label: "拆解目标", trigger: "/", invokes_assistant: true }],
      },
    }),
    false,
    "只有结构化斜杠命令时不应显示 @助手 标记",
  );
  assert.equal(
    chatLogic.isAssistantMention({
      id: "m-assistant",
      sender_type: "user",
      content_text: "@助手 拆一下",
      msg_type: "ai_command",
      mentions_assistant: true,
      payload_json: {
        mentions_assistant: true,
        mentions: [{ id: "assistant", kind: "assistant", label: "助手", trigger: "@" }],
      },
    }),
    true,
  );
  assert.equal(
    chatLogic.isAssistantMention({
      id: "m-member-only",
      sender_type: "user",
      content_text: "@李工 看一下",
      msg_type: "text",
      mentions_assistant: false,
      payload_json: { mentions: [{ id: "u-2", kind: "member", label: "李工", trigger: "@" }] },
    }),
    false,
  );
  assert.equal(
    chatLogic.isAssistantMention({
      id: "m-legacy",
      sender_type: "user",
      content_text: "@助手 旧消息",
      msg_type: "ai_command",
      mentions_assistant: true,
      payload_json: { mentions_assistant: true },
    }),
    true,
    "没有结构化数据的旧消息仍兼容 mentions_assistant",
  );
});

test("UnifiedComposer 发送负载：只有存在结构化 Token 时才附 mentions / commands，旧负载形状不变", () => {
  const plain = composerLogic.buildComposerSendPayload({ text: "你好", spaceId: "d1", skillIds: ["s1"], modelId: "m1" });
  assert.deepEqual(plain, {
    content_text: "你好",
    space_id: "d1",
    runtime_env: "cloud",
    permission_tier: "ask_before_write",
    skill_ids: ["s1"],
    model_id: "m1",
  });
  const structured = composerLogic.buildComposerSendPayload({
    text: "@助手 跑一下",
    spaceId: "d1",
    modelId: "m1",
    structured: logic.buildComposerValue([
      { type: "token", token: logic.assistantCandidate() },
      { type: "text", text: " 跑一下" },
    ]),
  });
  assert.equal(structured.mentions_assistant, true);
  assert.equal(structured.invokes_assistant, true);
  assert.deepEqual(structured.mentions, [
    { id: "assistant", kind: "assistant", label: "助手", trigger: "@" },
  ]);
});

test("SSR StructuredComposerInput：可访问文本框、占位、快捷键提示，无 textarea / 脚本", () => {
  const html = renderToStaticMarkup(
    React.createElement(StructuredComposerInput, {
      candidates: [logic.assistantCandidate(), ...logic.DEFAULT_SLASH_COMMANDS],
      ariaLabel: "输入群聊消息",
      placeholder: "发消息，输入 @ 提及",
      className: "flex-1",
    }),
  );
  assert.ok(html.includes('role="textbox"'));
  assert.ok(html.includes('aria-label="输入群聊消息"'));
  assert.ok(html.includes('aria-multiline="true"'));
  assert.match(html, /contenteditable="true"/i);
  assert.ok(html.includes('aria-haspopup="listbox"'));
  assert.ok(html.includes("发消息，输入 @ 提及"));
  assert.ok(html.includes("输入 @ 提及助手、成员或文件"));
  assert.ok(!html.includes("<textarea"));
  assert.ok(!html.includes("<script"));
  assert.ok(!html.includes("dangerouslySetInnerHTML"));
});

test("静态契约：聊天空输入框与统一输入框都接入结构化输入，workspace 不再用正文正则判断 AI", () => {
  const panel = read("src/components/space-chat/SpaceChatPanel.tsx");
  assert.ok(panel.includes("<StructuredComposerInput"));
  assert.ok(panel.includes("insertCandidate(SPACE_CHAT_ASSISTANT_CANDIDATE)"));
  assert.ok(!panel.includes("insertAssistantMention("), "快捷 @助手 不再拼纯文本");
  assert.ok(panel.includes('ariaLabel="输入群聊消息"'));

  const unified = read("src/components/composer/UnifiedComposer.tsx");
  assert.ok(unified.includes("<StructuredComposerInput"));
  assert.ok(!unified.includes("<textarea"));
  assert.ok(unified.includes('ariaLabel="输入消息"'));

  const workspace = read("src/components/space-chat/SpaceChatWorkspace.tsx");
  assert.ok(!/@助手\|@AI/i.test(workspace), "workspace 不得再用正文正则猜 @助手");
  assert.ok(workspace.includes('body.msg_type === "ai_command"'));
  assert.ok(workspace.includes("buildHarnessPrompt(body.content_text, body.payload_json)"));

  const logicSource = read("src/components/space-chat/spaceChatLogic.ts");
  assert.ok(!logicSource.includes("const mention = detectMentionsAssistant(text)"));
  assert.ok(logicSource.includes("input.mentionsAssistant"));
  assert.ok(logicSource.includes("input.structured?.assistantMentioned"));
  assert.ok(!/isAssistantMention[\s\S]{0,260}detectMentionsAssistant/.test(logicSource));

  for (const rel of [
    "src/components/composer/StructuredComposerInput.tsx",
    "src/components/composer/structuredComposerLogic.ts",
  ]) {
    const source = read(rel);
    assert.ok(!/dangerouslySetInnerHTML|\.innerHTML\s*=/.test(source), `${rel} 不得写 innerHTML`);
    assert.ok(!/<script/i.test(source), `${rel} 不得内联脚本`);
    assert.ok(!/\b(indigo|purple|violet)-/.test(source), `${rel} 不得使用禁止色系`);
    assert.ok(!/feishu|飞书|lark|wechat|微信|slack|notion|jira/i.test(source), `${rel} 不得出现第三方品牌词`);
  }
});
