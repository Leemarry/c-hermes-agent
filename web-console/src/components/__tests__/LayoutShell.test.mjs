import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const srcRoot = path.resolve(__dirname, "../..");
const consoleRoot = path.resolve(srcRoot, "..");
const sourceOf = (...parts) => fs.readFileSync(path.join(srcRoot, ...parts), "utf8");

const require = createRequire(import.meta.url);
const ts = require("typescript");
const Module = require("node:module");
const originalResolve = Module._resolveFilename;
Module._resolveFilename = function resolve(request, parent, isMain, options) {
  const mapped = request.startsWith("@/") ? path.join(srcRoot, request.slice(2)) : request;
  return originalResolve.call(this, mapped, parent, isMain, options);
};
function compileTs(module, filename) {
  const source = fs.readFileSync(filename, "utf8");
  const output = ts.transpileModule(source, {
    fileName: filename,
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, esModuleInterop: true },
  }).outputText;
  module._compile(output, filename);
}
require.extensions[".ts"] = compileTs;

test("Phase 0：页面级与根级错误边界存在，根级带 html/body 且不依赖服务端 hook", () => {
  const errorPage = sourceOf("app", "error.tsx");
  const globalError = sourceOf("app", "global-error.tsx");
  assert.match(errorPage, /"use client"/);
  assert.match(errorPage, /export default function Error\(/);
  assert.match(errorPage, /reset/);
  assert.match(errorPage, /重新加载/);
  assert.match(globalError, /"use client"/);
  assert.match(globalError, /<html lang="zh-CN">/);
  assert.match(globalError, /<body/);
  assert.match(globalError, /export default function GlobalError\(/);
  assert.doesNotMatch(errorPage + globalError, /useRouter|next\/navigation/);
});

test("Phase 0：构建产物单份 router 校验脚本与 npm 脚本已就位", () => {
  const script = fs.readFileSync(path.join(consoleRoot, "scripts", "verify-build-single-router.mjs"), "utf8");
  const pkg = JSON.parse(fs.readFileSync(path.join(consoleRoot, "package.json"), "utf8"));
  assert.equal(pkg.scripts["verify:build"], "node scripts/verify-build-single-router.mjs");
  assert.match(script, /AppRouterContext/);
  assert.match(script, /createEmptyCacheNode/);
  assert.match(script, /expected: 1/);
  assert.match(script, /process\.exit\(1\)/);
});

test("分屏偏好：localStorage 只在 useEffect 挂载后读取，无 SSR 首帧 window 直读；二级导航无常驻折叠柄", () => {
  const split = sourceOf("components", "shell", "SplitWorkspaceShell.tsx");
  assert.match(split, /useEffect\(\(\) => \{[\s\S]*?window\.localStorage\.getItem\(SPLIT_STATE_KEY\)/);
  assert.doesNotMatch(split, /useState\([^)]*window\.localStorage/);
  assert.doesNotMatch(split, /PanelLeftOpen|PanelLeftClose/);
  const page = sourceOf("app", "page.tsx");
  assert.doesNotMatch(page, /dh_l2_collapsed|l2Collapsed|toggleL2/);
  assert.doesNotMatch(page, /旁聊/);
  const secondary = sourceOf("components", "shell", "SecondaryNav.tsx");
  assert.doesNotMatch(secondary, /PanelLeftOpen|PanelLeftClose|onToggle/);
  const rail = sourceOf("components", "shell", "IconRail.tsx");
  assert.match(rail, /const \[mounted, setMounted\] = useState\(false\);/);
  assert.match(rail, /createPortal/);
  assert.doesNotMatch(rail, /window\.localStorage/);
});

test("一级 Rail：移除灵感与动态、默认直达对话并显示两字中文标签", () => {
  const page = sourceOf("app", "page.tsx");
  assert.match(page, /useState<NavSection>\("chat"\)/, "登录后默认应落到对话页");
  assert.doesNotMatch(page, /IdeasPanel|FeedPanel|dh_local_posts|key: "ideas"|key: "feed"/);
  for (const obsolete of [
    "IdeasPanel.tsx",
    "FeedPanel.tsx",
    "WorkspaceFeedCard.tsx",
    "WorkspacePublishBox.tsx",
    "workspaceFeed.ts",
    "useWorkspaceFeedExtras.ts",
  ]) {
    assert.equal(fs.existsSync(path.join(srcRoot, "components", "shell", obsolete)), false, `${obsolete} 应已彻底删除`);
  }
  const rail = sourceOf("components", "shell", "IconRail.tsx");
  assert.match(rail, /shortLabel\?: string/);
  assert.match(rail, /lg:w-\[72px\]/);
  assert.match(rail, /onBrandClick\?: \(\) => void/, "顶部应使用圆角方形品牌按钮而非圆形头像");
  assert.match(rail, /app-rail-bottom[\s\S]*?app-rail-avatar/, "用户头像应位于侧边栏底部");
  const approvals = sourceOf("components", "ApprovalsAndAuditPanel.tsx");
  assert.match(approvals, /\{mode === "relay" && \(\s*<>\s*<Section icon=\{Send\} title=\{`跨部门接力收件箱/, "跨部门接力仅应在接力页签渲染，避免在待办审批重复显示");
  for (const shortLabel of ['shortLabel: "对话"', 'shortLabel: "协作"', 'shortLabel: "搜索"', 'shortLabel: "文件"', 'shortLabel: "待办"', 'shortLabel: "助手"']) {
    assert.ok(page.includes(shortLabel), `page.tsx 缺少主导航两字标签：${shortLabel}`);
  }
  assert.match(page, /\{ key: "me", label: "我的", icon: UserRound/);
  assert.doesNotMatch(page, /\{ key: "me", label: "我的", icon: Settings/);
  for (const label of ["新建项目", "建项目库", "系统文件", "待办审批", "跨部门接力", "可申请加入的空间"]) {
    assert.ok(page.includes(label), `page.tsx 缺少核心入口文案：${label}`);
  }
  const adminShell = sourceOf("components", "shell", "AdminShell.tsx");
  assert.ok(adminShell.includes("返回工作台"));
  assert.match(page, /bizModules\s*\.filter\(\(mod\) => mod\.web_entry_url\)/);
  assert.match(page, /onToggleInbox=\{openInbox\}/);
  assert.match(page, /<SecondaryNav/);
  assert.match(page, /<IconRail/);
  assert.match(page, /<WorkspaceShell/);
  assert.match(page, /<AdminShell/);
  assert.match(page, /groups=\{adminTabGroups\}/);
  assert.match(adminShell, /groups\.map\(\(group\) => \(/);
});

test("双排联动：SplitWorkspaceShell 与 SplitChatPane 保持嵌入式问答契约", () => {
  const shell = sourceOf("components", "shell", "SplitWorkspaceShell.tsx");
  assert.match(shell, /ui-split-pane/);
  assert.match(shell, /w-\[clamp\(380px,38%,460px\)\]/);
  assert.match(shell, /createPortal/);
  assert.match(shell, /ui-sheet-up fixed inset-0 z-40 flex flex-col bg-white/);
  assert.match(shell, /\(max-width: 1279\.98px\)/);
  assert.match(shell, /role="dialog"/);
  assert.match(shell, /dialogLabel = "引用对话"/);
  assert.match(shell, /aria-label=\{dialogLabel\}/);
  const pane = sourceOf("components", "shell", "SplitChatPane.tsx");
  assert.match(pane, /<ChatPanel/);
  assert.match(pane, /variant="embedded"/);
  assert.doesNotMatch(pane, /Muse/);
  assert.match(pane, /在线/);
  const chat = sourceOf("components", "ChatPanel.tsx");
  assert.doesNotMatch(chat, /旁聊/);
  assert.match(chat, /const contextSessionTitle = context \? `关于「\$\{context\.title\}」`\.slice\(0, 48\) : null;/);
  assert.match(chat, /session\.title === contextSessionTitle/);
  assert.doesNotMatch(chat, /群聊|附件|指令库|助手档案/);
});

test("Phase 3/4：移除静态右侧详情面板，设置弹窗保持最小可用", () => {
  assert.equal(fs.existsSync(path.join(srcRoot, "components", "shell", "RightDetailDrawer.tsx")), false);
  const page = sourceOf("app", "page.tsx");
  assert.doesNotMatch(page, /RightDetailDrawer|打开助手详情面板|AI 助手详情/);

  const settings = sourceOf("components", "shell", "SettingsModal.tsx");
  assert.match(settings, /label="设置" className="max-w-4xl overflow-hidden p-0"/);
  assert.match(settings, /key: "account", label: "账号"/);
  assert.match(settings, /key: "notifications", label: "通知"/);
  assert.match(settings, /key: "appearance", label: "外观"/);
  assert.match(settings, /<NotificationPreferencesCard token=\{token\} \/>/);
  assert.match(settings, /当前仅开放浅色/);
  assert.match(settings, /退出 \/ 切换账号/);
  assert.match(page, /\{settingsOpen && \(\s*<SettingsModal/);
  assert.match(page, /label: "设置", icon: Settings/);
  // 通知只保留「设置 → 通知」一个入口，不再挂旧通知偏好弹窗
  assert.doesNotMatch(page, /NotificationPrefsModal|prefsModalOpen/);
  assert.match(page, /openSettings\("notifications"\)/);
});


test("会话管理：重命名 / 归档 / 删除内联操作与共享 SessionItem", () => {
  const chat = sourceOf("components", "ChatPanel.tsx");
  assert.match(chat, /SessionItem/);
  assert.match(chat, /api\.updateChatSession\(token, sessionId, payload\)/);
  assert.match(chat, /archived: true/);
  assert.match(chat, /archived: false/);
  assert.match(chat, /handleDeleteSession/);
  const ui = sourceOf("components", "ui.tsx");
  assert.match(ui, /export function SessionItem/);
  assert.match(ui, /aria-label="重命名会话"/);
  assert.match(ui, /export function InfoTip/);
});

test("对话吐字：逐帧平滑显示与停止生成按钮", () => {
  const chat = sourceOf("components", "ChatPanel.tsx");
  assert.match(chat, /requestAnimationFrame\(tick\)/);
  assert.match(chat, /ui-typing-caret/);
  assert.match(chat, /aria-label="停止生成"/);
  assert.match(chat, /cancelAnimationFrame/);
});

test("设计系统与品牌词门禁：Token/动效预设存在，源码与设计文档无品牌对标词", () => {
  const css = sourceOf("app", "globals.css");
  for (const token of ["--dur-press", "--dur-quick", "--dur-enter", "--dur-panel", "--dur-exit", "--ease-out", "--ease-in-out", "--ease-spring", "ui-enter-scale", "ui-sheet-in", "ui-split-pane", "ui-typing-caret"]) {
    assert.ok(css.includes(token), `globals.css 缺少 ${token}`);
  }
  const doc = fs.readFileSync(path.join(consoleRoot, "src", "app", "globals.css"), "utf8");
  assert.doesNotMatch(doc, /muse|apple|苹果/i);
  const page = sourceOf("app", "page.tsx");
  assert.match(page, /ui-mobile-nav/);
  assert.match(maintenance(), /manifest/);
});

function maintenance() {
  return fs.readFileSync(path.join(srcRoot, "app", "layout.tsx"), "utf8");
}
