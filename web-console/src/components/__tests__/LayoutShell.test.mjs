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

test("一级 Rail：灵感与动态用标准图标且入口全部保留", () => {
  const page = sourceOf("app", "page.tsx");
  assert.match(page, /key: "ideas",[\s\S]*?icon: Lightbulb/);
  assert.match(page, /key: "feed",[\s\S]*?icon: Activity/);
  assert.match(page, /\{ key: "ideas", label: "灵感", icon: Lightbulb \}/);
  assert.match(page, /\{ key: "feed", label: "动态", icon: Activity \}/);
  assert.match(page, /\{ key: "home", label: "首页", icon: House/);
  assert.match(page, /\{ key: "me", label: "我的", icon: UserRound/);
  assert.doesNotMatch(page, /\{ key: "me", label: "我的", icon: Settings/);
  // 旧功能入口与动作原样保留；管理后台改为独立 AdminShell
  for (const label of ["划空间建", "建项目库", "系统文件", "待办审批", "跨部门接力", "可申请加入的抽屉"]) {
    assert.ok(page.includes(label), `page.tsx 缺少旧入口文案：${label}`);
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

test("双排联动：FeedPanel / IdeasPanel 复用 SplitWorkspaceShell，左排为 AI 助手 embedded 聊天", () => {
  const shell = sourceOf("components", "shell", "SplitWorkspaceShell.tsx");
  assert.match(shell, /ui-split-pane/);
  assert.match(shell, /w-\[clamp\(380px,38%,460px\)\]/);
  assert.match(shell, /createPortal/);
  assert.match(shell, /ui-sheet-up fixed inset-0 z-40 flex flex-col bg-white/);
  assert.match(shell, /\(max-width: 1279\.98px\)/);
  assert.match(shell, /role="dialog"/);
  assert.match(shell, /dialogLabel = "引用对话"/);
  assert.match(shell, /aria-label=\{dialogLabel\}/);
  for (const rel of ["FeedPanel.tsx", "IdeasPanel.tsx"]) {
    const panel = sourceOf("components", "shell", rel);
    assert.match(panel, /<SplitWorkspaceShell/);
    assert.match(panel, /<SplitChatPane/);
    assert.match(panel, /<WorkspacePublishBox/);
    assert.match(panel, /setContext\(\{ id: entry\.id, title: entry\.title/);
    assert.match(panel, /onChat=\{startChat\}/);
    assert.match(panel, /if \(!split\) setSplit\(true\)/);
  }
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

test("点子 / 动态数据接入：现有真实数据源 + 本地草稿发布不伪造后端成功", () => {
  const extras = sourceOf("components", "shell", "useWorkspaceFeedExtras.ts");
  assert.match(extras, /api\.listInsightRuns\(token, \{ limit: 12 \}\)/);
  assert.match(extras, /api\.listGovernanceHistory\(token, 16\)/);
  const publish = sourceOf("components", "shell", "WorkspacePublishBox.tsx");
  assert.match(publish, /createLocalPost\(/);
  assert.match(publish, /本地草稿/);
  assert.match(publish, /localStorage/);
  const page = sourceOf("app", "page.tsx");
  assert.match(page, /<Pane active=\{section === "ideas"\} mounted=\{alive\("ideas"\)\}>/);
  assert.match(page, /<Pane active=\{section === "feed"\} mounted=\{alive\("feed"\)\}>/);
  assert.match(page, /notifItems=\{notifSummary\.items\}/);
});

test("workspaceFeed 纯逻辑：通知 / 洞察 / Wiki 候选 / 本地草稿归类排序", () => {
  const feed = require("../shell/workspaceFeed.ts");
  const drawerNames = feed.drawerNameMap([{ id: "d1", name: "公司公共库" }]);
  const notifications = feed.notificationToEntries(
    [
      {
        id: "n1",
        event_id: "e1",
        event_type: "drawer.file_published",
        is_read: false,
        created_at: "2026-12-31T10:00:00Z",
        payload_json: { summary: "新文件已发布", drawer_id: "d1", urgency: "high" },
      },
      {
        id: "n2",
        event_id: "e2",
        event_type: "access.request_created",
        is_read: true,
        created_at: "2026-12-31T09:00:00Z",
        payload_json: { drawer_id: "unknown" },
      },
    ],
    drawerNames,
  );
  assert.equal(notifications[0].sourceLabel, "抽屉更新流");
  assert.equal(notifications[0].drawerName, "公司公共库");
  assert.equal(notifications[0].severity, "high");
  assert.equal(notifications[1].drawerName, null);
  assert.notEqual(notifications[1].sourceLabel, "抽屉更新流");

  const insights = feed.insightToEntries([
    { id: "r1", finding_summary: "合同金额与附件不一致", status: "alerted", severity: "high", created_at: "2026-12-31T11:00:00Z", drawer_id: "d1" },
    { id: "r2", finding_summary: "", status: "silent", severity: "none", created_at: "2026-12-31T08:00:00Z", drawer_id: null },
    { id: "r3", finding_summary: "模型超时", status: "error", severity: "info", created_at: "2026-12-31T07:00:00Z", drawer_id: null },
  ]);
  assert.equal(insights.length, 1);
  assert.equal(insights[0].id, "insight:r1");
  assert.match(insights[0].title, /高优先级/);

  const governance = [
    { id: "g1", occurred_at: "2026-12-31T12:00:00Z", actor_name: "总监管", target_type: "wiki_revision", target_title: "报销制度", drawer_name: "制度库", status_label: "已通过", note: "" },
    { id: "g2", occurred_at: "2026-12-31T11:30:00Z", actor_name: "总监管", target_type: "asset", target_title: "报价单", drawer_name: "项目库", status_label: "已通过", note: "" },
  ];
  const allGov = feed.governanceToEntries(governance);
  assert.equal(allGov.length, 2);
  const wikiOnly = feed.governanceToEntries(governance, { wikiOnly: true });
  assert.equal(wikiOnly.length, 1);
  assert.equal(wikiOnly[0].sourceLabel, "Wiki 候选");

  const posts = [
    { id: "p1", scope: "idea", title: "做知识订阅", body: "每周推送", author: "张三", createdAt: "2026-12-31T13:00:00Z" },
    { id: "p2", scope: "feed", title: "发布动态", body: "进展同步", author: "李四", createdAt: "2026-12-31T14:00:00Z" },
  ];
  assert.equal(feed.localPostsToEntries(posts, "idea").length, 1);
  assert.match(feed.localPostsToEntries(posts, "idea")[0].sourceLabel, /本地草稿 · 发布接口待接入/);

  const sorted = feed.sortFeedEntries([
    ...notifications,
    ...insights,
    ...wikiOnly,
    ...feed.localPostsToEntries(posts, "idea"),
  ]);
  assert.equal(sorted[0].id, "draft:p1");
  assert.equal(sorted[sorted.length - 1].id, "notification:n2");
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
