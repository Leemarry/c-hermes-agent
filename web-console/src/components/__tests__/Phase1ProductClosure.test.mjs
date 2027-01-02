import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const srcRoot = path.resolve(__dirname, "../..");
const sourceOf = (...parts) => fs.readFileSync(path.join(srcRoot, ...parts), "utf8");

test("Phase 1 P1-1：登录页重定调、仅记住用户名不存密码、默认直达对话、起步卡与保存到…", () => {
  const page = sourceOf("app", "page.tsx");
  assert.match(page, /企业知识与 AI 协作工作台/);
  assert.match(page, /dh_remembered_username/);
  assert.match(page, /记住账号（仅保存用户名，不存密码）/);
  assert.match(page, /useState<NavSection>\("chat"\)/);
  assert.match(page, /api\.ensureDefaultAssistant\(t\)/);

  const chat = sourceOf("components", "ChatPanel.tsx");
  for (const card of ["问公司知识库", "丢份材料出报告", "发起协作项目", "保存到…", "SaveChatArtifactModal"]) {
    assert.ok(chat.includes(card), `ChatPanel 缺少 Phase 1 P1-1 元素：${card}`);
  }
  const saveModal = sourceOf("components", "chat", "SaveChatArtifactModal.tsx");
  assert.match(saveModal, /api\.saveChatArtifactToDrawer/);
  assert.match(saveModal, /我的个人盘/);
  assert.match(saveModal, /协作项目/);
});

test("Phase 1 P1-2/P1-3：彻底清理灵感动态、0预占建项目弹窗、跨部门补拉、项目文件去重与管理2开关", () => {
  const page = sourceOf("app", "page.tsx");
  assert.doesNotMatch(page, /IdeasPanel|FeedPanel|dh_local_posts|key: "ideas"|key: "feed"/);
  assert.match(page, /quota_source: collabQuotaSource/);
  assert.match(page, /initial_group_ids: selectedInviteGroups/);
  assert.match(page, /建项目占 0 字节/);

  const hub = sourceOf("components", "collab-tasks", "CollabSpaceHub.tsx");
  assert.doesNotMatch(hub, /DrawerWorkspace/);
  assert.match(hub, /去云盘打开完整目录/);

  const ws = sourceOf("components", "collab-tasks", "CollabTasksWorkspace.tsx");
  assert.match(ws, /ensureAssigneesInDrawer/);
  assert.match(ws, /upsertDrawerGrant/);

  const adminStorage = sourceOf("components", "AdminResources.tsx");
  assert.match(adminStorage, /api\.getCollabProjectPolicy/);
  assert.match(adminStorage, /api\.updateCollabProjectPolicy/);
  assert.match(adminStorage, /开关 1 · 单项目空间上限/);
  assert.match(adminStorage, /开关 2 · 谁可新建协作项目/);

  const agentHub = sourceOf("components", "AgentHubPanel.tsx");
  assert.match(agentHub, /api\.setDefaultCollabAssistant/);
  assert.match(agentHub, /默认项目执行助手/);
});

test("Phase 1 P1-4：待办中心 4 组聚合（派给我的 / AI 已起草·等我确认 / 等我审批 / 已完成）", () => {
  const approvals = sourceOf("components", "ApprovalsAndAuditPanel.tsx");
  assert.match(approvals, /api\.getMyCollabTodos\(token\)/);
  for (const group of ["派给我的", "AI 已起草·等我确认", "等我审批", "已完成", "去查看并确认"]) {
    assert.ok(approvals.includes(group), `ApprovalsAndAuditPanel 缺少待办四组元素：${group}`);
  }
});
