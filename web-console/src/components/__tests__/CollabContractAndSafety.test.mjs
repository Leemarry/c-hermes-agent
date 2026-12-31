import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const consoleRoot = path.resolve(__dirname, "..", "..", "..");
const srcRoot = path.join(consoleRoot, "src");

// 只扫描 Lane C / Lane D 新增的协作任务三视图、确认卡、站内轻群聊、进度卡、统一输入框与 API 层
const LANE_C_DIRS = ["components/collab-tasks"];
const LANE_D_DIRS = ["components/space-chat", "components/run-progress", "components/composer"];
const LANE_LIB_FILES = ["lib/collab-tasks-api.ts", "lib/space-chat-api.ts"];
const LANE_C_APP_DIRS = ["app/spaces"];

function walk(dir, out = []) {
  let entries;
  try {
    entries = fs.readdirSync(dir, { withFileTypes: true });
  } catch {
    return out;
  }
  for (const entry of entries) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === "__tests__" || entry.name === "node_modules") continue;
      walk(full, out);
    } else if (/\.(ts|tsx|js|jsx|mjs)$/.test(entry.name)) {
      out.push(full);
    }
  }
  return out;
}

function collectFiles() {
  const files = [];
  for (const rel of [...LANE_C_DIRS, ...LANE_D_DIRS, ...LANE_C_APP_DIRS]) walk(path.join(srcRoot, rel), files);
  for (const rel of LANE_LIB_FILES) {
    const full = path.join(srcRoot, rel);
    if (fs.existsSync(full)) files.push(full);
  }
  return [...new Set(files)];
}

// 去掉 // 与 /* */ 注释（保留字符串与 JSX 文本），避免“注释里写着禁止 dangerouslySetInnerHTML”被误判
function stripComments(source) {
  let out = "";
  let i = 0;
  let quote = null;
  let templateDepth = 0;
  while (i < source.length) {
    const ch = source[i];
    const next = source[i + 1];
    if (quote) {
      out += ch;
      if (ch === "\\") {
        out += source[i + 1] ?? "";
        i += 2;
        continue;
      }
      if (quote === "`" && ch === "$" && next === "{") templateDepth++;
      if (quote === "`" && ch === "}" && templateDepth > 0) templateDepth--;
      else if (ch === quote && (quote !== "`" || templateDepth === 0)) quote = null;
      i++;
      continue;
    }
    if (ch === '"' || ch === "'" || ch === "`") {
      quote = ch;
      out += ch;
      i++;
      continue;
    }
    if (ch === "/" && next === "/") {
      while (i < source.length && source[i] !== "\n") i++;
      continue;
    }
    if (ch === "/" && next === "*") {
      i += 2;
      while (i < source.length && !(source[i] === "*" && source[i + 1] === "/")) i++;
      i += 2;
      continue;
    }
    out += ch;
    i++;
  }
  return out;
}

const files = collectFiles();
const relOf = (file) => path.relative(srcRoot, file).replaceAll("\\", "/");
const loaded = files.map((file) => {
  const raw = fs.readFileSync(file, "utf8");
  return { file, rel: relOf(file), raw, clean: stripComments(raw) };
});
const joined = loaded.map((f) => f.clean).join("\n");
const joinedRaw = loaded.map((f) => f.raw).join("\n");

// 英文品牌词必须整词匹配且保持大小写（避免误伤 React Flow 的 minZoom、CSS 的 linear-gradient）
const COMPETITOR_RE = /(钉钉|企业微信|飞书|微信|语雀|石墨文档|Teambition|Worktile|\bSlack\b|\bNotion\b|\bTrello\b|\bAsana\b|\bJira\b|\bLinear\b|\bMiro\b|\bFigma\b|\bDiscord\b|\bClickUp\b|\bMicrosoft Teams\b|\bZoom\b)/;
const ANIMAL_EMOJI_RE = /[🐶🐱🐼🦊🐰🐻🐨🐯🦁🐮🐷🐸🐵🦄🐧🐦]/u;
const CDN_RE = /(cdn\.jsdelivr|cdnjs\.cloudflare|unpkg\.com|jsdelivr\.net|esm\.sh|skypack\.dev|fonts\.googleapis\.com|<script[^>]+src\s*=\s*["'`]https?:\/\/)/i;

function findLines(clean, regex) {
  const hits = [];
  clean.split(/\r?\n/).forEach((line, idx) => {
    if (regex.test(line)) hits.push(`${idx + 1}: ${line.trim().slice(0, 140)}`);
    regex.lastIndex = 0;
  });
  return hits;
}

test("前端泳道产物落盘检查（Lane C 任务三视图/确认卡 + Lane D 轻群聊/进度卡/输入框）", () => {
  const hasLaneC = loaded.some((f) => f.rel.startsWith("components/collab-tasks/") || f.rel === "lib/collab-tasks-api.ts" || f.rel.startsWith("app/spaces/"));
  const hasLaneD = loaded.some((f) => /components\/(space-chat|run-progress|composer)\//.test(f.rel) || f.rel === "lib/space-chat-api.ts");
  const problems = [];
  if (!hasLaneC) problems.push("未找到 Lane C 产物（components/collab-tasks/、lib/collab-tasks-api.ts 或 app/spaces/ 路由）");
  if (!hasLaneD) problems.push("未找到 Lane D 产物（components/space-chat/、run-progress/、composer/ 或 lib/space-chat-api.ts）");
  assert.deepEqual(problems, [], problems.join("\n"));
});

test("安全红线：新增前端代码禁止 dangerouslySetInnerHTML / innerHTML / eval / document.write", () => {
  const violations = [];
  for (const f of loaded) {
    for (const [name, re] of [
      ["dangerouslySetInnerHTML", /dangerouslySetInnerHTML/],
      ["innerHTML 赋值", /\.innerHTML\s*=/],
      ["eval()", /\beval\s*\(/],
      ["new Function", /\bnew\s+Function\s*\(/],
      ["document.write", /document\.write\s*\(/],
    ]) {
      const hits = findLines(f.clean, re);
      for (const hit of hits) violations.push(`${f.rel}:${hit} [${name}]`);
    }
  }
  assert.deepEqual(violations, [], `禁止直接注入 HTML 或执行动态脚本：\n${violations.join("\n")}`);
});

test("HTML 报告预览必须使用受限 iframe sandbox + srcDoc，禁止 allow-scripts 与 allow-same-origin 同时放开", () => {
  const iframeFiles = loaded.filter((f) => /<iframe\b|srcDoc/.test(f.clean));
  assert.ok(iframeFiles.length > 0, "未找到单页 HTML 报告的 iframe sandbox 预览实现（srcDoc + sandbox）");
  const problems = [];
  for (const f of iframeFiles) {
    const iframes = f.clean.match(/<iframe\b[\s\S]*?>/g) ?? [];
    if (iframes.length === 0) {
      problems.push(`${f.rel}: 出现了 srcDoc 但没有 <iframe> 标签`);
      continue;
    }
    for (const tag of iframes) {
      if (!/\bsandbox\s*=/.test(tag)) problems.push(`${f.rel}: iframe 缺少 sandbox 属性 => ${tag.slice(0, 160)}`);
      if (!/\bsrcDoc\s*=/.test(tag)) problems.push(`${f.rel}: iframe 未使用 srcDoc 注入报告 HTML => ${tag.slice(0, 160)}`);
      const constMap = new Map();
      for (const m of f.clean.matchAll(/(?:const|let)\s+([A-Za-z_$][\w$]*)\s*(?::\s*[^=]+)?=\s*["'`]([^"'`]*)["'`]/g)) constMap.set(m[1], m[2]);
      const sandboxMatch = tag.match(/sandbox\s*=\s*(?:"([^"]*)"|'([^']*)'|\{\s*["'`]([^"'`]*)["'`]\s*\}|\{\s*([A-Za-z_$][\w$]*)\s*\})/);
      let sandboxValue = null;
      if (sandboxMatch) {
        sandboxValue = sandboxMatch[1] ?? sandboxMatch[2] ?? sandboxMatch[3] ?? constMap.get(sandboxMatch[4]) ?? null;
      }
      if (sandboxValue === null) {
        problems.push(`${f.rel}: iframe sandbox 属性为空或无法解析为字面量/常量 => ${tag.slice(0, 160)}`);
        continue;
      }
      const tokens = sandboxValue.split(/\s+/).filter(Boolean);
      if (tokens.includes("allow-scripts") && tokens.includes("allow-same-origin")) {
        problems.push(`${f.rel}: sandbox 同时开放 allow-scripts 与 allow-same-origin（可逃逸沙箱执行宿主同源脚本）`);
      }
      if (tokens.includes("allow-same-origin") && !tokens.includes("allow-downloads")) {
        problems.push(`${f.rel}: sandbox 使用了 allow-same-origin 但不符合受限同源无脚本约定 => ${tag.slice(0, 160)}`);
      }
      if (!tokens.includes("allow-downloads") && (tokens.includes("allow-scripts") || tokens.includes("allow-same-origin"))) {
        problems.push(`${f.rel}: 报告预览 sandbox 未收敛为 allow-downloads（或受限同源无脚本） => ${tag.slice(0, 160)}`);
      }
      if (tokens.length === 0) problems.push(`${f.rel}: iframe sandbox 属性为空或无法解析 => ${tag.slice(0, 160)}`);
    }
  }
  const reportFile = loaded.find((f) => /report/i.test(f.rel) && /<iframe\b/.test(f.clean));
  assert.ok(reportFile, "未找到报告预览卡文件（文件名含 report 且含 iframe sandbox 预览）");
  assert.deepEqual(problems, [], problems.join("\n"));
});

test("禁止外网 CDN 脚本 / 外部资源依赖（自包含可离线预览）", () => {
  const violations = [];
  for (const f of loaded) {
    for (const hit of findLines(f.clean, CDN_RE)) violations.push(`${f.rel}:${hit}`);
  }
  assert.deepEqual(violations, [], `出现外网 CDN/外部脚本：\n${violations.join("\n")}`);
});

test("禁止第三方竞品品牌词、卡通动物图标（设计系统 v4 红线）", () => {
  const problems = [];
  for (const f of loaded) {
    const brand = f.clean.match(COMPETITOR_RE);
    if (brand) problems.push(`${f.rel}: 出现第三方竞品/平台品牌词 ${brand[0]}`);
    const animal = f.clean.match(ANIMAL_EMOJI_RE);
    if (animal) problems.push(`${f.rel}: 出现卡通动物图标 ${animal[0]}`);
  }
  assert.deepEqual(problems, [], problems.join("\n"));
});

test("契约枚举与状态：任务三视图 / 确认卡 / 进度卡 / 待发送队列全部对齐 01-contracts-spec.md", () => {
  const missing = [];
  const need = (label, tokens) => {
    for (const token of tokens) {
      if (!joined.includes(token)) missing.push(`${label}: 缺少 ${token}`);
    }
  };
  need("任务状态", ["todo", "in_progress", "waiting_approval", "done", "blocked"]);
  need("任务优先级", ["low", "medium", "high", "urgent"]);
  need("任务来源", ["manual", "ai_breakdown"]);
  need("提案状态", ["pending", "approved", "counter_proposed", "rejected", "expired"]);
  need("提案变更操作", ["create_task", "update_task", "delete_task", "add_edge", "remove_edge"]);
  need("SSE 事件类型", [
    "run_started", "step_started", "step_completed", "tool_call", "awaiting_approval",
    "delivery_check", "queue_updated", "report_ready", "run_finished", "run_failed",
  ]);
  need("SSE 步骤状态", ["running", "waiting", "failed"]);
  need("四分级证据标签", ["verified", "derived", "inferred", "unknown", "原文", "推导", "推断", "未知"]);
  need("SSE 信封字段", ["event_id", "run_id", "thread_id", "seq", "step_id", "step_label", "duration_ms", "evidence_tier"]);
  need("run_inbox 状态与操作", ["queued", "promoted", "cancelled", "consumed", "promote", "追加到本次", "撤回"]);
  // 前端常把路径拆成“前缀常量/函数 + 相对段”拼接，以下两种写法任一成立即视为已对接
  const hasCollabPrefix = /\/collab["'`]/.test(joined);
  const hasRelativeGoals = /["'`]\/goals["'`]/.test(joined);
  const hasChatMessages = /\/chat["'`]/.test(joined) && /\/messages/.test(joined);
  const hasHarnessRuns = /\/api\/harness["'`]/.test(joined) && /\/runs\//.test(joined);
  need("契约 API 路径", [
    ...(hasCollabPrefix && hasRelativeGoals ? [] : ["/collab/goals"]),
    "/graph", "/tasks", "/edges", "/proposals", "/decide",
    ...(hasChatMessages ? [] : ["/chat/messages"]),
    ...(hasHarnessRuns ? [] : ["/api/harness/runs"]),
    "/inbox", "/resume",
  ]);
  need("契约字段", ["expected_version", "kanban_order", "assignee_user_id", "mentions_assistant"]);
  need("确认卡文案与过期作废语义", ["同意", "我说怎么改", "已作废", "原计划不变", "before", "after"]);
  need("三视图入口", ["看板", "列表"]);
  assert.deepEqual(missing, [], `前端契约消费缺失（共 ${missing.length} 项）：\n${missing.join("\n")}`);
});

test("站内轻群聊严守 6 项边界：不得出现朋友圈/音视频通话/表情商店/独立好友关系链", () => {
  const violations = [];
  const forbidden = [
    [/朋友圈|动态流|moments/i, "朋友圈/动态"], [/音视频通话|视频通话|语音通话|voice_call|video_call/i, "音视频通话"],
    [/表情商店|表情包商店|sticker/i, "表情商店"], [/好友申请|加好友|friend_request|friends_list/i, "独立好友关系链"],
  ];
  for (const f of loaded) {
    if (!/space-chat|chat/i.test(f.rel)) continue;
    for (const [re, label] of forbidden) {
      const hits = findLines(f.clean, re);
      for (const hit of hits) violations.push(`${f.rel}:${hit} [${label}]`);
    }
  }
  assert.deepEqual(violations, [], `站内轻群聊越界：\n${violations.join("\n")}`);
});

test("协作任务依赖图使用 MIT 许可库 @xyflow/react + @dagrejs/dagre（package.json 已声明）", () => {
  const pkg = JSON.parse(fs.readFileSync(path.join(consoleRoot, "package.json"), "utf8"));
  const deps = { ...(pkg.dependencies ?? {}), ...(pkg.devDependencies ?? {}) };
  const problems = [];
  if (!deps["@xyflow/react"]) problems.push("package.json 缺少 @xyflow/react（任务连线图）");
  if (!deps["@dagrejs/dagre"]) problems.push("package.json 缺少 @dagrejs/dagre（DAG 自动分层排版）");
  assert.deepEqual(problems, [], problems.join("\n"));
});

test("现有前端边界测试 BizBoundary.test.mjs 只加强不削弱", () => {
  const boundary = fs.readFileSync(path.join(__dirname, "BizBoundary.test.mjs"), "utf8");
  for (const token of [
    "R1: web-console never imports business service code or @biz alias",
    "R2: web-console src contains zero vertical business vocabulary",
    "R3: business menu is a thin navigation to registry web_entry_url (no in-console business pages)",
    "massage_store", "therapist", "restaurant", "按摩", "技师", "门店", "餐饮", "巡店", "报修工单",
  ]) {
    assert.ok(boundary.includes(token), `BizBoundary.test.mjs 丢失边界检查项: ${token}`);
  }
});

test("新增前端代码不得直接出现 LangGraph / kernel 数据库字样（图编排只在 harness/）", () => {
  const violations = [];
  for (const f of loaded) {
    if (/langgraph|psycopg/i.test(f.clean)) violations.push(`${f.rel}: 出现 langgraph/psycopg 字样`);
  }
  assert.deepEqual(violations, [], violations.join("\n"));
});

// 防止误删上方的 loaded 扫描集合（若将来目录改名，此断言提醒同步本测试扫描范围）
test("扫描范围不为空（至少加载了新增协作/群聊前端文件）", () => {
  assert.ok(loaded.length > 0, "未加载到任何新增前端文件");
  assert.ok(joinedRaw.length > 200, "新增前端源码总长度异常偏小");
});
