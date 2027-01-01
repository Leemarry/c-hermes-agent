import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const srcRoot = path.resolve(__dirname, "../..");
const sourceOf = (...parts) => fs.readFileSync(path.join(srcRoot, ...parts), "utf8");

test("技能库与蒸馏克隆面板：权限门禁、密钥剥离提示、阻断红灯与零继承说明", () => {
  const src = sourceOf("components", "SkillLibraryPanel.tsx");
  assert.match(src, /can\(currentUser, "skill\.library\.review"\)/);
  assert.match(src, /can\(currentUser, "skill\.library\.submit"\)/);
  assert.match(src, /api\.listSkillPackages/);
  assert.match(src, /api\.distillPreview/);
  assert.match(src, /api\.saveSkillPackage/);
  assert.match(src, /api\.reviewSkillPackage/);
  assert.match(src, /api\.cloneSkillPackage/);
  assert.match(src, /api\.deleteSkillPackage/);
  assert.match(src, /stripped_fields/);
  assert.match(src, /has_blocking_secret/);
  assert.match(src, /confirmRedacted/);
  assert.match(src, /从零|零继承|不继承/);
  assert.match(src, /一键替换为脱敏占位符/);
});

test("洞察规则面板：4 步向导、每日预算条、立即试跑与个人抽屉禁群播", () => {
  const src = sourceOf("components", "InsightRulesPanel.tsx");
  for (const apiCall of ["listInsightRules", "createInsightRule", "toggleInsightRule", "runInsightRuleNow", "listInsightRuns", "deleteInsightRule"]) {
    assert.match(src, new RegExp(`api\\.${apiCall}`), `missing api.${apiCall}`);
  }
  assert.match(src, /今日已自动运行 \{todayUsed\} \/ \{todayCap\} 次/);
  assert.match(src, /什么时候触发/);
  assert.match(src, /盯着哪个抽屉/);
  assert.match(src, /让助手查什么/);
  assert.match(src, /有异常怎么通知我/);
  assert.match(src, /个人私有抽屉严禁绑定任何飞书群/);
  assert.match(src, /立即试跑/);
  assert.match(src, /运行记录/);
});

test("白盒助手工位：三标签、记忆本受限态与禁止密钥回显字段", () => {
  const src = sourceOf("components", "AgentWorkstationPanel.tsx");
  for (const label of ["记忆本", "日程与巡检", "值班日志"]) {
    assert.ok(src.includes(label), `missing workstation tab ${label}`);
  }
  for (const hidden of ['{ key: "identity"', '{ key: "skills"']) {
    assert.ok(!src.includes(hidden), `workstation should not expose tab ${hidden}`);
  }
  assert.match(src, /api\.getWorkstation/);
  assert.match(src, /api\.updateWorkstationSkills/);
  assert.match(src, /api\.addWorkstationMemory/);
  assert.match(src, /api\.forgetWorkstationMemory/);
  assert.match(src, /memories\.restricted/);
  assert.match(src, /记忆本仅助手主人本人可见/);
  assert.match(src, /InsightRulesPanel/);
  assert.match(src, /today_estimated_usage/);
  assert.doesNotMatch(src, /today_estimated_tokens/);
  assert.match(src, /runtimeLabel\(identity\.runtime_type/);
  assert.match(src, /mountScopeLabel\(identity\.mount_scope/);
  assert.match(src, /rolePresetLabel\(identity\.role_preset/);
  assert.match(src, /drawerTypeLabel\(drawer\.drawer_type/);
  assert.match(src, /accessRoleLabel\(drawer\.role\)/);
  assert.match(src, /Object\.values\(data\.features\)\.some\(Boolean\)/);
});

test("助手 Hub 收敛为三标签与弹窗式外部工具/更多设置，工位保留", () => {
  const hub = sourceOf("components", "AgentHubPanel.tsx");
  for (const label of ["模型与通道", "它能做什么", "记忆与自动化", "连接外部工具", "更多设置"]) assert.ok(hub.includes(label), `AgentHub missing ${label}`);
  assert.doesNotMatch(hub, /<SkillLibraryPanel|NotificationPrefsModal|mode="notify"/);
  assert.match(hub, /<AgentWorkstationPanel/);
  assert.match(hub, /label="连接外部工具"/);
  assert.match(hub, /label="更多设置"/);

  const approvals = sourceOf("components", "ApprovalsAndAuditPanel.tsx");
  for (const call of ["listSkillPackages", "reviewSkillPackage", "listRelayInbox", "listRelaySent", "adoptRelay", "feedbackRelay", "forwardRelay", "retractRelay"]) {
    assert.match(approvals, new RegExp(`api\\.${call}`), `Approvals missing api.${call}`);
  }
  assert.ok(approvals.includes("技能库待审核投稿"));
  assert.ok(approvals.includes("跨部门接力收件箱"));
  assert.ok(approvals.includes("我发出的接力"));
  assert.match(approvals, /can\(currentUser, "skill\.library\.review"\)/);
  assert.match(approvals, /mode\?: "all" \| "relay"/);
  assert.match(approvals, /mode === "all" && \(/);
});

test("抽屉工作台集成接力推荐弹窗与向下流转血缘，API 契约路径一致", () => {
  const drawer = sourceOf("components", "DrawerWorkspace.tsx");
  assert.ok(drawer.includes("接力推荐"));
  assert.match(drawer, /api\.createRelay/);
  assert.match(drawer, /confirm_risk: relayRiskConfirm/);
  assert.match(drawer, /downstream_nodes/);
  assert.match(drawer, /lineageData\.relays/);
  assert.ok(drawer.includes("高风险提醒"));

  const api = sourceOf("lib", "api.ts");
  assert.match(api, /\/insights\/rules/);
  assert.match(api, /\/relays\/\$\{enc\(id\)\}\/forward/);
  assert.match(api, /\/skill-library\/distill-preview/);
  assert.match(api, /\/agents-hub\/\$\{enc\(mountId\)\}\/workstation\/memories/);
  assert.match(api, /revokeAssetShare/);
});
