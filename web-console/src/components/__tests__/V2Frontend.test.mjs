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
const frontendRoot = path.resolve(__dirname, "../../..");
const srcRoot = path.join(frontendRoot, "src");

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
const logic = require("../agentHubLogic.ts");
const apiModule = require("../../lib/api.ts");
const { canMoveAsset } = require("../drawerMoveLogic.ts");
const uiModule = require("../ui.tsx");
const { AgentHubPanel } = require("../AgentHubPanel.tsx");
const { AgentWizardModal } = require("../AgentWizardModal.tsx");
const { AgentFeishuModal } = require("../AgentFeishuModal.tsx");
const { ChatPanel } = require("../ChatPanel.tsx");

function render(Component, props) {
  return renderToStaticMarkup(React.createElement(Component, props));
}

const sourceOf = (...parts) => fs.readFileSync(path.join(srcRoot, ...parts), "utf8");

const currentUser = {
  id: "u-1",
  username: "alice",
  display_name: "Alice",
  global_role: "employee",
  status: "active",
};

const drawerFixture = {
  id: "d-1",
  name: "公司制度库",
  drawer_type: "company_public",
  owner_user_id: "u-admin",
  effective_role: "viewer_download",
};

const agentFixture = (overrides = {}) => ({
  id: "a-1",
  mount_id: "m-1",
  name: "测试助手",
  mount_scope: "user_personal_hosted",
  runtime_type: "self_runtime",
  status: "active",
  owner_user_id: "u-1",
  persona_id: "p-1",
  persona: { id: "p-1", name: "测试助手", role_preset: "pm", system_prompt: "", avatar: "" },
  skills: [],
  service_agent_token_id: "t-1",
  agent_token_id: "t-1",
  model_provider_id: null,
  model_override_json: {},
  has_api_key: false,
  api_key_masked: null,
  model: {
    provider_id: null,
    provider_key: null,
    display_name: null,
    base_url: null,
    api_protocol: "openai_chat",
    model_id: "deepseek-chat",
    model_name: "DeepSeek",
    capability_slot: "text_llm",
    supports_vision: false,
    is_local_private: false,
    is_default: true,
    source: "tenant_default",
    parameters: {},
    has_api_key: false,
    api_key_masked: null,
    model_override_json: {},
  },
  model_id: "deepseek-chat",
  base_url: null,
  api_protocol: "openai_chat",
  entry_modes_json: ["dm", "group"],
  available_entry_modes: ["dm", "group"],
  allowed_scopes_json: [],
  allowed_extension_slots_json: [],
  last_heartbeat_at: null,
  channels: [],
  channel_accounts: [],
  channel_status: {},
  assignments: [],
  delegation_grants: [],
  ...overrides,
});

test("跨空间移动权限：仅能移动有编辑权的非待审文件", () => {
  const ownAsset = { created_by: "u-1", publish_status: "published" };
  const anotherAsset = { created_by: "u-2", publish_status: "published" };
  const pendingAsset = { created_by: "u-1", publish_status: "pending_stage1" };

  assert.equal(canMoveAsset(ownAsset, { capabilities: ["edit_own"] }, "u-1"), true);
  assert.equal(canMoveAsset(anotherAsset, { capabilities: ["edit_own"] }, "u-1"), false);
  assert.equal(canMoveAsset(anotherAsset, { capabilities: ["edit_any"] }, "u-1"), true);
  assert.equal(canMoveAsset(pendingAsset, { capabilities: ["edit_any"] }, "u-1"), false);
  assert.equal(canMoveAsset(ownAsset, { capabilities: ["view_meta"] }, "u-1"), false);
});

test("跨空间移动 API：使用编码后的资产路径和目标空间请求体", async () => {
  const originalFetch = globalThis.fetch;
  let request;
  try {
    globalThis.fetch = async (url, init = {}) => {
      request = { url: String(url), method: init.method, body: init.body };
      return { ok: true, status: 200, json: async () => ({ id: "a/1" }) };
    };

    await apiModule.api.moveAsset("tk", "a/1", {
      expected_source_drawer_id: "d/1",
      target_drawer_id: "d/2",
      target_collection_id: null,
    });

    assert.equal(request.url, "/api/v1/assets/a%2F1/move");
    assert.equal(request.method, "POST");
    assert.deepEqual(JSON.parse(request.body), {
      expected_source_drawer_id: "d/1",
      target_drawer_id: "d/2",
      target_collection_id: null,
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("角色预设：7 张卡片、默认值与自定义空白预设", () => {
  assert.deepEqual(
    logic.ROLE_PRESET_CARDS.map((card) => card.label),
    ["默认助手", "产品经理", "程序员", "设计师", "行业分析师", "投研助理", "自定义"]
  );
  assert.equal(logic.ROLE_PRESET_CARDS.length, 7);
  assert.deepEqual(
    logic.ROLE_PRESET_CARDS.map((card) => card.id),
    ["default", "pm", "developer", "designer", "analyst", "research", "custom"]
  );

  const pm = logic.applyRolePreset("pm");
  assert.equal(pm.role_preset, "pm");
  assert.equal(pm.name, "产品经理助手");
  assert.match(pm.system_prompt, /产品经理/);
  assert.ok(pm.bound_skill_ids_json.includes("kb.search"));
  assert.ok(pm.bound_skill_ids_json.includes("approval.assist"));

  const custom = logic.applyRolePreset("custom");
  assert.deepEqual(custom, {
    role_preset: "custom",
    name: "",
    avatar: "custom",
    system_prompt: "",
    bound_skill_ids_json: [],
  });
  assert.equal(logic.rolePreset("unknown").id, "default");
  assert.equal(logic.isAdminRole("super_admin"), true);
  assert.equal(logic.isAdminRole("tenant_admin"), true);
  assert.equal(logic.isAdminRole("employee"), false);
});

test("白话授权：场景卡映射独立操作权限，生成/合并 AgentDelegationGrant", () => {
  assert.deepEqual(
    logic.SCENARIO_CARDS.map((card) => card.title),
    ["查资料", "读知识库", "申请加入空间", "建协同空间", "代审批", "定时提醒", "私人记忆", "管理技能", "编辑个人及协同文件", "投递公共文件"]
  );
  assert.deepEqual(logic.scenarioScopes(["lookup", "knowledge"]), ["file:read", "kb:search"]);
  assert.deepEqual(logic.scenarioScopes(["request"]), ["access:request_join"]);
  assert.deepEqual(logic.scenarioScopes(["approve"]), [
    "access:approve_owned",
    "governance:approve_access",
    "governance:approve_content",
  ]);
  assert.deepEqual(logic.allScenarioScopeKeys(), [
    "file:read",
    "kb:search",
    "access:request_join",
    "drawer:create_collab",
    "access:approve_owned",
    "governance:approve_access",
    "governance:approve_content",
    "assistant:schedule", "assistant:memory", "assistant:skills", "file:upload_personal", "file:submit_public",
  ]);

  const grants = logic.buildScenarioGrants({
    selected: ["lookup", "collab"],
    drawerIds: ["d-1", "d-2", "d-1", ""],
    maxCarveBytes: 1024 ** 3,
    existingGrants: [
      {
        id: "g-1",
        scope_key: "file:read",
        constraint_json: { keep: true },
        require_passphrase: true,
        is_enabled: true,
        confirmed_in_web_at: "2026-12-19T00:00:00Z",
      },
    ],
  });
  assert.equal(grants.length, 12);
  assert.ok(grants.filter(g => g.scope_key.startsWith("assistant:")).every(g => !g.is_enabled));
  const byScope = Object.fromEntries(grants.map((grant) => [grant.scope_key, grant]));
  assert.equal(byScope["file:read"].is_enabled, true);
  assert.deepEqual(byScope["file:read"].constraint_json, { keep: true });
  assert.equal(byScope["file:read"].require_passphrase, true);
  assert.equal(byScope["kb:search"].is_enabled, false);
  assert.deepEqual(byScope["kb:search"].constraint_json, {});
  assert.equal(byScope["drawer:create_collab"].is_enabled, true);
  assert.deepEqual(byScope["drawer:create_collab"].constraint_json, { max_carve_bytes: 1024 ** 3 });
  assert.equal(byScope["access:approve_owned"].is_enabled, false);
  assert.equal(byScope["governance:approve_access"].is_enabled, false);
  assert.equal(byScope["governance:approve_content"].is_enabled, false);

  const cleared = logic.buildScenarioGrants({
    selected: ["lookup"],
    drawerIds: [],
    drawerScopeKeys: ["file:read"],
    maxCarveBytes: null,
    existingGrants: [
      {
        id: "g-2",
        scope_key: "file:read",
        constraint_json: { drawer_ids: ["old"], keep: 1 },
        require_passphrase: false,
        is_enabled: true,
        confirmed_in_web_at: "2026-12-19T00:00:00Z",
      },
      {
        id: "g-3",
        scope_key: "drawer:create_collab",
        constraint_json: { max_carve_bytes: 99 },
        require_passphrase: false,
        is_enabled: true,
        confirmed_in_web_at: "2026-12-19T00:00:00Z",
      },
    ],
  });
  const fileGrant = cleared.find((grant) => grant.scope_key === "file:read");
  assert.deepEqual(fileGrant.constraint_json, { keep: 1 });
  assert.equal(fileGrant.is_enabled, true);
  const collabGrant = cleared.find((grant) => grant.scope_key === "drawer:create_collab");
  assert.deepEqual(collabGrant.constraint_json, { max_carve_bytes: 99 });
  assert.equal(collabGrant.is_enabled, false);

  const patchBase = [
    {
      id: "g-file",
      scope_key: "file:read",
      constraint_json: { drawer_ids: ["drawer-A"], keep: 1 },
      require_passphrase: true,
      is_enabled: true,
      confirmed_in_web_at: "2026-12-19T00:00:00Z",
    },
    {
      id: "g-kb",
      scope_key: "kb:search",
      constraint_json: { drawer_ids: ["drawer-B"] },
      require_passphrase: false,
      is_enabled: true,
      confirmed_in_web_at: "2026-12-19T00:00:00Z",
    },
    {
      id: "g-own",
      scope_key: "access:approve_owned",
      constraint_json: { note: "keep" },
      require_passphrase: true,
      is_enabled: true,
      confirmed_in_web_at: "2026-12-19T00:00:00Z",
    },
    {
      id: "g-gov-access",
      scope_key: "governance:approve_access",
      constraint_json: {},
      require_passphrase: false,
      is_enabled: false,
      confirmed_in_web_at: "2026-12-19T00:00:00Z",
    },
    {
      id: "g-gov-content",
      scope_key: "governance:approve_content",
      constraint_json: {},
      require_passphrase: false,
      is_enabled: false,
      confirmed_in_web_at: "2026-12-19T00:00:00Z",
    },
  ];
  const baselineSelection = logic.selectedScenariosFromGrants(patchBase);
  assert.deepEqual(baselineSelection, ["lookup", "knowledge"]);
  const noOpUpdates = logic.buildScenarioGrantUpdates({
    selected: baselineSelection,
    drawerIds: ["drawer-A"],
    maxCarveBytes: null,
    existingGrants: patchBase,
  });
  assert.deepEqual(noOpUpdates, []);

  const partialPreserved = logic.buildScenarioGrants({
    selected: [...baselineSelection, "approve"],
    drawerIds: ["drawer-A"],
    maxCarveBytes: null,
    existingGrants: patchBase,
  });
  const preservedByScope = Object.fromEntries(partialPreserved.map((grant) => [grant.scope_key, grant]));
  assert.deepEqual(preservedByScope["file:read"].constraint_json, { drawer_ids: ["drawer-A"], keep: 1 });
  assert.deepEqual(preservedByScope["kb:search"].constraint_json, { drawer_ids: ["drawer-B"] });
  assert.equal(preservedByScope["access:approve_owned"].is_enabled, true);
  assert.equal(preservedByScope["governance:approve_access"].is_enabled, false);
  assert.equal(preservedByScope["governance:approve_content"].is_enabled, false);
  assert.deepEqual(preservedByScope["access:approve_owned"].constraint_json, { note: "keep" });
  assert.equal(preservedByScope["access:approve_owned"].require_passphrase, true);

  const partialExpanded = logic.buildScenarioGrantUpdates({
    selected: [...baselineSelection, "approve"],
    drawerIds: ["drawer-A"],
    existingGrants: patchBase,
    changedScenarios: ["approve"],
  });
  assert.deepEqual(
    partialExpanded.map((grant) => [grant.scope_key, grant.is_enabled]),
    [
      ["governance:approve_access", true],
      ["governance:approve_content", true],
    ]
  );

  const partialDisabled = logic.buildScenarioGrantUpdates({
    selected: baselineSelection,
    drawerIds: ["drawer-A"],
    existingGrants: patchBase,
    changedScenarios: ["approve"],
  });
  assert.deepEqual(
    partialDisabled.map((grant) => [grant.scope_key, grant.is_enabled]),
    [["access:approve_owned", false]]
  );

  const drawerEdit = logic.buildScenarioGrantUpdates({
    selected: baselineSelection,
    drawerIds: ["drawer-A", "drawer-C"],
    drawerScopeKeys: ["kb:search"],
    existingGrants: patchBase,
  });
  assert.deepEqual(
    drawerEdit.map((grant) => [grant.scope_key, grant.constraint_json]),
    [["kb:search", { drawer_ids: ["drawer-A", "drawer-C"] }]]
  );
  assert.deepEqual(logic.drawerIdsFromGrants(patchBase), ["drawer-A", "drawer-B"]);

  const carveBase = [
    {
      id: "g-collab",
      scope_key: "drawer:create_collab",
      constraint_json: { max_carve_bytes: 10 * 1024 ** 3, keep: "collab" },
      require_passphrase: true,
      is_enabled: true,
      confirmed_in_web_at: "2026-12-19T00:00:00Z",
    },
  ];
  assert.deepEqual(
    logic.buildScenarioGrantUpdates({
      selected: ["collab"],
      maxCarveBytes: 10 * 1024 ** 3,
      existingGrants: carveBase,
      carveChanged: false,
    }),
    []
  );
  const carveEdit = logic.buildScenarioGrantUpdates({
    selected: ["collab"],
    maxCarveBytes: 2 * 1024 ** 3,
    existingGrants: carveBase,
    carveChanged: true,
  });
  assert.deepEqual(carveEdit, [
    {
      scope_key: "drawer:create_collab",
      is_enabled: true,
      constraint_json: { max_carve_bytes: 2 * 1024 ** 3, keep: "collab" },
      require_passphrase: true,
    },
  ]);

  const enabled = logic.enabledGrantScopes([
    { scope_key: "file:read", is_enabled: true, confirmed_in_web_at: "2026-12-19T00:00:00Z" },
    { scope_key: "kb:search", is_enabled: true, confirmed_in_web_at: null },
    { scope_key: "drawer:create_collab", is_enabled: false, confirmed_in_web_at: "2026-12-19T00:00:00Z" },
  ]);
  assert.deepEqual(Array.from(enabled), ["file:read"]);
  const partialGrants = [
    { scope_key: "file:read", is_enabled: true, confirmed_in_web_at: "2026-12-19T00:00:00Z" },
    { scope_key: "access:approve_owned", is_enabled: true, confirmed_in_web_at: "2026-12-19T00:00:00Z" },
  ];
  assert.equal(logic.scenarioEnabled("lookup", partialGrants), true);
  assert.equal(logic.scenarioEnabled("approve", partialGrants), false);
  assert.equal(logic.scenarioPartial("approve", partialGrants), true);
});

test("三步向导契约：名称校验、Web 显式确认 Fail-Closed 与真实请求体", () => {
  const baseDraft = {
    name: " 我的助手 ",
    role_preset: "pm",
    avatar: "pm",
    system_prompt: "产品经理人设",
    bound_skill_ids_json: ["kb.search", "kb.search", "file.read"],
    default_drawer_ids_json: ["d-1"],
    scenario_ids: [],
    drawer_ids: ["d-1", "d-1"],
    max_carve_gb: "1",
    confirmed_in_web: false,
  };

  const noName = logic.buildWizardRequest({ ...baseDraft, name: "   " });
  assert.equal(noName.ok, false);
  assert.match(noName.error, /助手名称/);

  const gate = logic.buildWizardRequest({ ...baseDraft, scenario_ids: ["lookup"] });
  assert.equal(gate.ok, false);
  assert.equal(gate.error, "必须在 Web 页面显式确认授权");
  assert.equal(gate.payload, null);

  const invalidScenario = logic.buildWizardRequest({ ...baseDraft, scenario_ids: ["unknown"], confirmed_in_web: true });
  assert.equal(invalidScenario.ok, false);
  assert.match(invalidScenario.error, /未知/);

  const noGrants = logic.buildWizardRequest(baseDraft);
  assert.equal(noGrants.ok, true);
  assert.equal(noGrants.payload.confirmed_in_web, false);
  assert.deepEqual(noGrants.payload.delegation_grants, []);
  assert.equal(noGrants.payload.name, "我的助手");
  assert.equal(noGrants.payload.mount_scope, "user_personal_hosted");
  assert.equal(noGrants.payload.runtime_type, "self_runtime");
  assert.equal(noGrants.payload.persona_name, "我的助手");
  assert.deepEqual(noGrants.payload.bound_skill_ids_json, ["kb.search", "file.read"]);
  assert.deepEqual(noGrants.payload.default_drawer_ids_json, ["d-1"]);
  assert.equal(noGrants.payload.model_provider_id, null);
  assert.deepEqual(noGrants.payload.entry_modes_json, ["dm", "group"]);
  assert.equal(noGrants.payload.status, "active");
  assert.equal("model_override_json" in noGrants.payload, false);

  const confirmed = logic.buildWizardRequest({
    ...baseDraft,
    scenario_ids: ["lookup", "knowledge", "collab", "approve"],
    max_carve_gb: "1.5",
    confirmed_in_web: true,
  });
  assert.equal(confirmed.ok, true);
  assert.equal(confirmed.payload.confirmed_in_web, true);
  assert.deepEqual(confirmed.payload.allowed_scopes_json, [
    "file:read",
    "kb:search",
    "access:approve_owned",
    "governance:approve_access",
    "governance:approve_content",
  ]);
  assert.equal(confirmed.payload.delegation_grants.length, 6);
  const collabGrant = confirmed.payload.delegation_grants.find((grant) => grant.scope_key === "drawer:create_collab");
  assert.deepEqual(collabGrant.constraint_json, { max_carve_bytes: Math.round(1.5 * 1024 ** 3) });
  const lookupGrant = confirmed.payload.delegation_grants.find((grant) => grant.scope_key === "file:read");
  assert.deepEqual(lookupGrant.constraint_json, { drawer_ids: ["d-1"] });

  const badCarve = logic.buildWizardRequest({
    ...baseDraft,
    scenario_ids: ["collab"],
    max_carve_gb: "0",
    confirmed_in_web: true,
  });
  assert.equal(badCarve.ok, false);
  assert.match(badCarve.error, /划拨额度/);

  const pool = logic.buildWizardRequest({ ...baseDraft, model_provider_id: "provider-1" });
  assert.equal(pool.ok, true);
  assert.equal(pool.payload.model_provider_id, "provider-1");
  assert.equal("model_override_json" in pool.payload, false);

  const custom = logic.buildWizardRequest({
    ...baseDraft,
    use_custom_model: true,
    model_provider_id: "provider-1",
    custom_base_url: "https://api.example.com/v1",
    custom_model_id: "deepseek-chat",
    custom_api_protocol: "openai_responses",
    custom_api_key: "sk-private-123",
    custom_temperature: "0.7",
    custom_max_tokens: "4096",
  });
  assert.equal(custom.ok, true);
  assert.equal(custom.payload.model_provider_id, null);
  assert.deepEqual(custom.payload.model_override_json, {
    base_url: "https://api.example.com/v1",
    model_id: "deepseek-chat",
    api_protocol: "openai_responses",
    temperature: 0.7,
    max_tokens: 4096,
    api_key: "sk-private-123",
  });

  const maskedKey = logic.buildWizardRequest({
    ...baseDraft,
    use_custom_model: true,
    custom_base_url: "https://api.example.com/v1",
    custom_model_id: "deepseek-chat",
    custom_api_key: "sk-****abcd",
  });
  assert.equal(maskedKey.ok, true);
  assert.equal("api_key" in maskedKey.payload.model_override_json, false);

  assert.match(
    logic.buildWizardRequest({
      ...baseDraft,
      use_custom_model: true,
      custom_base_url: "ftp://bad",
      custom_model_id: "x",
    }).error,
    /接口地址/
  );
  assert.match(
    logic.buildWizardRequest({
      ...baseDraft,
      use_custom_model: true,
      custom_base_url: "https://api.example.com/v1",
      custom_model_id: "",
    }).error,
    /模型名称/
  );
  assert.equal(
    logic.buildWizardRequest({
      ...baseDraft,
      use_custom_model: true,
      custom_base_url: "https://api.example.com/v1",
      custom_model_id: "x",
      custom_temperature: "3",
    }).error,
    "temperature 需在 0–2 之间"
  );
  assert.match(
    logic.buildWizardRequest({
      ...baseDraft,
      use_custom_model: true,
      custom_base_url: "https://api.example.com/v1",
      custom_model_id: "x",
      custom_max_tokens: "1.5",
    }).error,
    /max_tokens/
  );
});

test("模型切换契约：租户模型池清空旧私有 Key，自定义 Key 不回显且校验冲突", () => {
  const form = logic.modelFormFromAgent(agentFixture());
  assert.equal(form.mode, "pool");
  assert.equal(form.provider_id, "");
  assert.equal(form.api_key, "");
  assert.equal(form.clear_api_key, false);

  const customAgent = agentFixture({
    model_provider_id: "p-1",
    model_override_json: { base_url: "https://api.example.com/v1", model_id: "deepseek-chat", api_protocol: "openai_chat" },
    has_api_key: true,
    api_key_masked: "sk-****1234",
    model: {
      ...agentFixture().model,
      provider_id: "p-1",
      source: "mount_override",
      base_url: "https://api.example.com/v1",
      model_id: "deepseek-chat",
      parameters: { temperature: 0.3, max_tokens: 2048 },
      has_api_key: true,
      api_key_masked: "sk-****1234",
    },
  });
  const customForm = logic.modelFormFromAgent(customAgent);
  assert.equal(customForm.mode, "custom");
  assert.equal(customForm.provider_id, "p-1");
  assert.equal(customForm.base_url, "https://api.example.com/v1");
  assert.equal(customForm.api_key, "");
  assert.equal(customForm.temperature, "0.3");
  assert.equal(customForm.max_tokens, "2048");

  const poolUpdate = logic.buildAgentModelUpdate({ ...customForm, mode: "pool", provider_id: " p-2 " });
  assert.deepEqual(poolUpdate.payload, {
    model_provider_id: "p-2",
    model_override_json: {},
    clear_api_key: true,
  });
  const inheritUpdate = logic.buildAgentModelUpdate({ ...customForm, mode: "pool", provider_id: "" });
  assert.deepEqual(inheritUpdate.payload, {
    model_provider_id: null,
    model_override_json: {},
    clear_api_key: true,
  });

  const keepKey = logic.buildAgentModelUpdate({
    ...customForm,
    api_key: "",
    clear_api_key: false,
    temperature: "0.5",
    max_tokens: "",
  });
  assert.equal(keepKey.ok, true);
  assert.deepEqual(keepKey.payload, {
    model_provider_id: null,
    model_override_json: {
      base_url: "https://api.example.com/v1",
      model_id: "deepseek-chat",
      api_protocol: "openai_chat",
      temperature: 0.5,
    },
  });
  assert.equal("api_key" in keepKey.payload, false);
  assert.equal("clear_api_key" in keepKey.payload, false);

  const newKey = logic.buildAgentModelUpdate({ ...customForm, api_key: " sk-new " });
  assert.equal(newKey.payload.api_key, "sk-new");
  assert.equal("clear_api_key" in newKey.payload, false);

  const maskedInput = logic.buildAgentModelUpdate({ ...customForm, api_key: "sk-****1234" });
  assert.equal(maskedInput.ok, true);
  assert.equal("api_key" in maskedInput.payload, false);

  const conflict = logic.buildAgentModelUpdate({ ...customForm, api_key: "sk-new", clear_api_key: true });
  assert.equal(conflict.ok, false);
  assert.match(conflict.error, /不可同时清空与填写/);

  const clearOnly = logic.buildAgentModelUpdate({ ...customForm, clear_api_key: true });
  assert.equal(clearOnly.ok, true);
  assert.equal(clearOnly.payload.clear_api_key, true);
  assert.equal("api_key" in clearOnly.payload, false);

  assert.match(logic.buildAgentModelUpdate({ ...customForm, model_id: " " }).error, /模型名称/);
  assert.match(logic.buildAgentModelUpdate({ ...customForm, base_url: "javascript:alert(1)" }).error, /接口地址/);
  assert.equal(
    logic.buildAgentModelUpdate({ ...customForm, temperature: "9" }).error,
    "temperature 需在 0–2 之间"
  );
});

test("通道灰态与模型来源、MCP 同源片段、授权管理判定", () => {
  const offline = logic.channelOptions({ feishu_bot_qr_enabled: false });
  const byPlatform = Object.fromEntries(offline.map((option) => [option.platform, option]));
  assert.equal(byPlatform.feishu.state, "pending_admin");
  assert.equal(byPlatform.feishu.statusText, "待管理员开通");
  assert.equal(byPlatform.wecom.state, "pending_admin");
  assert.equal(byPlatform.wecom.statusText, "待管理员开通");
  assert.equal(byPlatform.weixin.state, "pending_admin");
  assert.equal(byPlatform.email.state, "pending_admin");
  for (const platform of ["qq", "dingtalk", "yuanbao"]) {
    assert.equal(byPlatform[platform].state, "coming_soon");
    assert.equal(byPlatform[platform].statusText, "敬请期待");
  }
  assert.equal(logic.channelOptions(null).find((option) => option.platform === "feishu").statusText, "待管理员开通");

  const online = logic.channelOptions({ feishu_bot_qr_enabled: true });
  assert.equal(online.find((option) => option.platform === "feishu").state, "available");
  assert.equal(online.find((option) => option.platform === "weixin").state, "available");

  const unconfigured = logic.feishuChannelDisplay(agentFixture(), null);
  assert.equal(unconfigured.available, false);
  assert.equal(unconfigured.label, "待管理员开通");

  const linked = logic.feishuChannelDisplay(
    agentFixture({
      channels: [{
        id: "c-1",
        mount_id: "m-1",
        platform: "feishu",
        account_label: "产品机器人",
        status: "connected",
        external_app_id: "cli_x",
        has_credentials: true,
        last_heartbeat_at: null,
        last_error: null,
        created_at: "2026-12-19T00:00:00Z",
        updated_at: "2026-12-19T00:00:00Z",
      }],
    }),
    { feishu_bot_qr_enabled: true }
  );
  assert.equal(linked.available, true);
  assert.equal(linked.label, "已接入");
  assert.equal(linked.tone, "green");
  assert.equal(linked.detail, "产品机器人");
  assert.ok(logic.findFeishuChannel(agentFixture({
    channel_accounts: [{ platform: "feishu_bot", account_label: "备用机器人" }],
  })));

  assert.equal(logic.modelSourceLabel("tenant_default"), "沿用公司默认");
  assert.equal(logic.modelSourceLabel("mount_override"), "独立自定义 Key");
  assert.equal(logic.modelSourceLabel("unknown"), "尚未配置");

  assert.deepEqual(
    logic.activeModelDisplay({
      source: "mount_override",
      display_name: "公司默认模型",
      model_name: "deepseek-chat",
      model_id: "deepseek-v4.1-flash",
    }),
    { name: "deepseek-v4.1-flash", active: true, statusLabel: "当前助手应用中" },
  );
  assert.deepEqual(
    logic.activeModelDisplay({
      source: "mount_override",
      personal_model_id: "pm-1",
      personal_model_name: "DeepSeek 个人 Key",
      model_id: "deepseek-v4.1-flash",
    }),
    { name: "DeepSeek 个人 Key · deepseek-v4.1-flash", active: true, statusLabel: "当前助手应用中" },
  );
  assert.deepEqual(
    logic.buildAgentModelUpdate({
      mode: "pool",
      provider_id: "my:pm-1",
      base_url: "",
      model_id: "",
      api_protocol: "openai_chat",
      api_key: "",
      clear_api_key: false,
      temperature: "",
      max_tokens: "",
    }),
    { ok: true, error: null, payload: { model_provider_id: null, personal_model_id: "pm-1" } },
  );
  const wizardPersonal = logic.buildWizardRequest({
    name: "多模型新助手",
    role_preset: "default",
    avatar: "",
    system_prompt: "",
    bound_skill_ids_json: [],
    default_drawer_ids_json: [],
    use_custom_model: false,
    model_provider_id: "my:pm-2",
    scenario_ids: [],
    confirmed_in_web: false,
  });
  assert.equal(wizardPersonal.ok, true);
  assert.equal(wizardPersonal.payload.model_provider_id, null);
  assert.equal(wizardPersonal.payload.personal_model_id, "pm-2");
  assert.deepEqual(
    logic.activeModelDisplay({
      source: "mount_provider",
      display_name: "默认文本模型",
      model_name: "deepseek-chat",
      model_id: "deepseek-chat",
    }),
    { name: "默认文本模型", active: true, statusLabel: "当前助手应用中" },
  );
  assert.deepEqual(
    logic.activeModelDisplay({ source: "none", display_name: null, model_name: null, model_id: null }),
    { name: "尚未配置模型", active: false, statusLabel: "未应用" },
  );

  const customAgent = agentFixture({
    model_provider_id: null,
    model: {
      ...agentFixture().model,
      source: "mount_override",
      base_url: "https://kittyapi.xyz/v1",
      model_id: "deepseek-v4.1-flash",
      api_protocol: "openai_chat",
    },
  });
  const savedForm = logic.modelFormFromAgent(customAgent);
  assert.equal(logic.isModelFormDirty(savedForm, customAgent), false);
  assert.equal(logic.isModelFormDirty({ ...savedForm, model_id: "deepseek-chat" }, customAgent), true);
  assert.equal(logic.isModelFormDirty({ ...savedForm, api_key: "sk-new" }, customAgent), true);
  assert.equal(logic.isModelFormDirty({ ...savedForm, mode: "pool" }, customAgent), true);

  const snippet = logic.buildMcpSnippet("https://hub.example.com/");
  const parsed = JSON.parse(snippet);
  assert.equal(parsed.mcpServers["company-drawer-hub"].transport, "streamable-http");
  assert.equal(parsed.mcpServers["company-drawer-hub"].url, "https://hub.example.com/api/v1/mcp");
  assert.equal(parsed.mcpServers["company-drawer-hub"].headers.Authorization, "Bearer <你的_dh_ag_token>");
  assert.equal(snippet.includes("raw-secret"), false);

  assert.equal(logic.canManageDelegation(agentFixture(), "u-1", "employee"), true);
  assert.equal(logic.canManageDelegation(agentFixture(), "u-2", "employee"), false);
  assert.equal(logic.canManageDelegation(agentFixture(), "u-2", "super_admin"), true);
  assert.equal(logic.canManageDelegation(agentFixture(), "u-2", "tenant_admin"), true);
  assert.equal(
    logic.canManageDelegation(
      agentFixture({ assignments: [{ id: "as-1", mount_id: "m-1", user_id: "u-2", role: "admin", assigned_by: "u-1", created_at: "2026-12-19T00:00:00Z" }] }),
      "u-2",
      "employee"
    ),
    true
  );
  assert.equal(logic.canManageDelegation(null, "u-1", "employee"), false);
});

test("助手 Hub API 契约：路径、方法、编码与显式 Web 授权标记", async () => {
  const { api } = apiModule;
  const originalFetch = globalThis.fetch;
  const calls = [];
  const okJson = (payload) => ({ ok: true, status: 200, json: async () => payload });
  try {
    let nextResponse = okJson([]);
    globalThis.fetch = async (url, init = {}) => {
      calls.push({ url: String(url), method: init.method || "GET", headers: init.headers, body: init.body });
      return nextResponse;
    };

    await api.listAgentHub("tk");
    assert.equal(calls[0].url, "/api/v1/agents/hub");
    assert.equal(calls[0].method, "GET");
    assert.equal(calls[0].headers.get("Authorization"), "Bearer tk");

    const wizardBody = {
      name: "我的助手",
      role_preset: "default",
      confirmed_in_web: true,
      delegation_grants: [{ scope_key: "file:read", constraint_json: {} }],
    };
    nextResponse = okJson(agentFixture());
    await api.createAgentWizard("tk", wizardBody);
    assert.equal(calls[1].url, "/api/v1/agents/hub/wizard");
    assert.equal(calls[1].method, "POST");
    assert.equal(calls[1].headers.get("Content-Type"), "application/json");
    assert.deepEqual(JSON.parse(calls[1].body), wizardBody);

    nextResponse = okJson(agentFixture());
    await api.updateAgentHubModel("tk", "m/1", {
      model_provider_id: "p-1",
      model_override_json: {},
      clear_api_key: true,
    });
    assert.equal(calls[2].url, "/api/v1/agents/hub/m%2F1/model");
    assert.equal(calls[2].method, "PUT");
    assert.deepEqual(JSON.parse(calls[2].body), {
      model_provider_id: "p-1",
      model_override_json: {},
      clear_api_key: true,
    });

    nextResponse = okJson({ id: "as-1", mount_id: "m-1", user_id: "u-2", role: "member" });
    await api.addAgentAssignment("tk", "m/1", { user_id: "u-2", role: "member" });
    assert.equal(calls[3].url, "/api/v1/agents/hub/m%2F1/assignments");
    assert.equal(calls[3].method, "POST");
    assert.deepEqual(JSON.parse(calls[3].body), { user_id: "u-2", role: "member" });

    nextResponse = { ok: true, status: 204, json: async () => null };
    const removed = await api.removeAgentAssignment("tk", "m/1", "u/2");
    assert.equal(removed, undefined);
    assert.equal(calls[4].url, "/api/v1/agents/hub/m%2F1/assignments/u%2F2");
    assert.equal(calls[4].method, "DELETE");

    nextResponse = okJson({ state: "waiting", session_id: "s-1" });
    await api.bindAgentChannel("tk", "m/1", "feishu", { action: "scan" });
    assert.equal(calls[5].url, "/api/v1/agents/hub/m%2F1/channels/feishu/bind");
    assert.equal(calls[5].method, "POST");
    assert.deepEqual(JSON.parse(calls[5].body), { action: "scan" });

    nextResponse = okJson({ status: "ok" });
    const grants = [{ scope_key: "file:read", is_enabled: true, constraint_json: {} }];
    await api.updateTokenDelegations("tk", "t-1", grants);
    assert.equal(calls[6].url, "/api/v1/agents/tokens/t-1/delegations");
    assert.equal(calls[6].method, "PUT");
    assert.deepEqual(JSON.parse(calls[6].body), { confirmed_in_web: true, grants });

    nextResponse = okJson([{ id: "p-1", display_name: "默认模型", model_name: "deepseek", capability_slot: "text_llm" }]);
    await api.listModelProviders("tk");
    assert.equal(calls[7].url, "/api/v1/admin/models");

    nextResponse = okJson({ status: "ok", message: "连通成功 (200, 120 ms)" });
    await api.testAgentHubModel("tk", "m/1", {
      model_provider_id: null,
      model_override_json: { base_url: "https://kittyapi.xyz/v1", model_id: "deepseek-v4.1-flash", api_protocol: "openai_chat" },
    });
    assert.equal(calls[8].url, "/api/v1/agents/hub/m%2F1/model/test");
    assert.equal(calls[8].method, "POST");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("导航与后台分区源码：4 组侧栏、动态业务模块、管理员门禁与工作区权限", () => {
  const pageSource = sourceOf("app", "page.tsx");
  const navSource = pageSource.slice(pageSource.indexOf("const navGroups:"), pageSource.indexOf("const adminTabs ="));
  const navOrder = [
    "日常办公", "首页", "对话", "待办",
    "AI 助手", "我的助手", "技能与配方库", "本地同步", "生态连接",
    "业务模块", "系统管理", "管理后台",
  ];
  assert.ok(navOrder.every((label) => navSource.includes(label)), "page navigation should include the 4-group product sections");
  assert.deepEqual(
    navOrder.map((label) => navSource.indexOf(label)),
    [...navOrder].map((label) => navSource.indexOf(label)).sort((a, b) => a - b),
    "page navigation should follow the 4-group section order",
  );
  assert.doesNotMatch(navSource, /快问|分享与跨部门接力|本地文档与知识库/);
  assert.match(pageSource, /const isAdmin = canViewAdminPanel\(user\) \|\| user\.global_role === "super_admin";/);
  assert.match(pageSource, /const skillLibraryEnabled = Boolean\(systemCaps\?\.assistant_features\?\.skill_install\);/);
  assert.match(pageSource, /const bizModules = systemCaps\?\.biz_modules \?\? \[\];/);
  assert.match(pageSource, /buildBizEmbedUrl\(activeBizModule\.web_entry_url/);
  assert.match(pageSource, /href=\{activeBizOpenUrl \?\? activeBizModule\.web_entry_url\}/);
  assert.match(pageSource, /<Tabs<"todo" \| "relay">/);
  assert.match(pageSource, /<ApprovalsPanel\s+mode="relay"[\s\S]*?accessibleDrawers=\{accessibleDrawers\}/);
  for (const label of ["首页", "对话", "待办", "我的助手"]) {
    assert.match(pageSource, new RegExp(`label: "${label}"`));
  }
  assert.match(pageSource, /\{ label: "系统管理", items: \[\{ key: "admin" as NavSection, label: "管理后台", icon: Shield \}\] \}/);
  assert.match(pageSource, /const adminTabs = visibleAdminTabs\(user\);/);
  assert.match(pageSource, /const adminTabGroups = visibleAdminTabGroups\(user\);/);
  assert.match(pageSource, /\{skillLibraryEnabled && \([\s\S]*?<SkillLibraryPanel token=\{token\} currentUser=\{user\} \/>/);
  assert.match(pageSource, /<AdminShell[\s\S]*?groups=\{adminTabGroups\}/);
  assert.match(sourceOf("components", "shell", "AdminShell.tsx"), /groups\.map\(\(group\) => \(/);
  assert.doesNotMatch(pageSource, /section === "relay"|label: "分享与跨部门接力"/);
  assert.doesNotMatch(pageSource, /setWorkspaceMode|switchWorkspaceMode|workspaceMode/);
  for (const component of ["<PromptTemplatesCard", "<RbacPermissionsCard", "<TenantOrgPanel", "<ModelsAdminPanel", "<StewardCenter", "<OrgAuditPanel"]) {
    assert.ok(pageSource.includes(component), `page should mount ${component}`);
  }
  assert.match(pageSource, /function Pane\(/);
  assert.match(pageSource, /section === "admin" \? `admin:\$\{user \? resolveAdminTab\(user, adminTab\) : adminTab\}`/);
  assert.match(pageSource, /const alive = \(key: string\) =>[\s\S]*visited\.includes\(key\)/);
  assert.match(pageSource, /<Pane active=\{section === "chat"\} mounted=\{alive\("chat"\)\}>[\s\S]*?<ChatPanel/);
  assert.match(pageSource, /<Pane active=\{section === "assistants"\} mounted=\{alive\("assistants"\)\}>[\s\S]*?<AgentHubPanel/);
  assert.match(pageSource, /if \(section === "admin" && isAdmin\) \{[\s\S]*?<AdminShell/);
  assert.match(pageSource, /<TenantOrgPanel/);
  assert.match(pageSource, /<ModelsAdminPanel token=\{token\} \/>/);
  assert.match(pageSource, /<StewardCenter/);
  assert.match(pageSource, /<OrgAuditPanel/);
  assert.doesNotMatch(pageSource, /AdminBusinessBlueprint|AdminArchitecture/);
  assert.doesNotMatch(pageSource, /分享与跨部门接力/);
  const adminResources = sourceOf("components", "AdminResources.tsx");
  assert.match(adminResources, /export function AdminStorage/);
  assert.doesNotMatch(adminResources, /AdminBusinessBlueprint|AdminArchitecture|商业方案与扩展规划|三端架构|Pro 规划/);
  assert.match(pageSource, /user\.global_role === "super_admin"[\s\S]*StewardCenter/);
  assert.match(pageSource, /api\.streamEvents\(token/);
  assert.doesNotMatch(pageSource, /new EventSource|eventStreamUrl/);
});

test("快问页与新建向导：只读检索、来源跳转与真实成功门禁", () => {
  const chatSource = sourceOf("components", "ChatPanel.tsx");
  assert.deepEqual(
    Array.from(
      new Set((chatSource.match(/api\s*\.\s*\w+/g) || []).map((match) => match.replace(/\s+/g, "")))
    ).sort(),
    [
      "api.autoNameChatSession",
      "api.compactChatSession",
      "api.createChatSession",
      "api.deleteChatSession",
      "api.listChatAssistants",
      "api.listChatMessages",
      "api.listChatSessions",
      "api.sendChatMessage",
      "api.updateChatSession",
    ]
  );
  assert.doesNotMatch(chatSource, /fake|模拟回复|scrollIntoView|uploadAsset|附件|指令库|助手档案|群聊/);
  assert.match(chatSource, /只基于你有权限的文件回答/);
  assert.match(chatSource, /内置 · 只读/);
  assert.match(chatSource, /选择知识库/);
  assert.match(chatSource, /accessibleDrawers\.map/);
  assert.match(chatSource, /messageLoadVersionRef\.current/);
  assert.match(chatSource, /handleDeleteSession/);
  assert.match(chatSource, /onOpenDrawer/);
  assert.match(chatSource, /webkitSpeechRecognition/);
  assert.match(chatSource, /aria-label=\{listening \? "停止语音输入" : "开始语音输入"\}/);
  assert.match(chatSource, /focus-within:border-\[var\(--brand\)\]/);

  const emptyChatHtml = render(ChatPanel, { accessibleDrawers: [], loading: false });
  assert.match(emptyChatHtml, /还没有可用的知识范围/);

  const chatHtml = render(ChatPanel, {
    accessibleDrawers: [{ id: "drawer-1", name: "测试知识库" }],
    loading: false,
  });
  assert.match(chatHtml, /快问/);
  assert.match(chatHtml, /你想从知识库了解什么/);
  assert.match(chatHtml, /报销标准是什么/);
  assert.doesNotMatch(chatHtml, /上传文档|管理提醒|Agent 群聊|助手档案/);

  const wizardSource = sourceOf("components", "AgentWizardModal.tsx");
  assert.match(wizardSource, /你想让我成为谁？/);
  assert.match(wizardSource, /模型、/);
  assert.match(wizardSource, /创建结果/);
  assert.match(wizardSource, /我已在 Web 页面显式确认/);
  assert.match(wizardSource, /创建后连接助手/);
  assert.match(wizardSource, /buildMcpSnippet\(window\.location\.origin\)/);
  const resourcesSource = sourceOf("components", "AdminResources.tsx");
  assert.doesNotMatch(resourcesSource, /商业方案与扩展规划|云端按需运行|员工自有运行环境|收费套餐/);
  assert.match(resourcesSource, /onOpenGit/);
  assert.match(wizardSource, /令牌是占位文本/);
  assert.match(wizardSource, /配对码由服务端按需生成/);
  assert.match(wizardSource, /WIZARD_PROGRESS_STEPS/);
  assert.match(wizardSource, /const created = await api\.createAgentWizard\(token, payload\);/);
  assert.match(
    wizardSource,
    /const created = await api\.createAgentWizard\(token, payload\);[\s\S]*?setCreatedAgent\(created\);[\s\S]*?setPhase\("done"\);[\s\S]*?onCreated\(created\);/
  );
  assert.match(
    wizardSource,
    /catch \(err\) \{[\s\S]*?setSubmitError\(\(err as Error\)\.message \|\| "创建助手失败，请重试"\);[\s\S]*?setPhase\("error"\);/
  );
  assert.match(wizardSource, /已创建/);
  assert.match(wizardSource, /打开快问/);
  assert.match(wizardSource, /继续配置通道/);
  assert.match(wizardSource, /重试创建/);
  assert.match(wizardSource, /返回修改/);
  assert.match(wizardSource, /buildWizardRequest\(buildDraft\(\)\)/);
  assert.doesNotMatch(wizardSource, /setPhase\("done"\)[\s\S]{0,120}api\.createAgentWizard/);

  const wizardHtml = render(AgentWizardModal, {
    token: "tk",
    currentUser,
    accessibleDrawers: [drawerFixture],
    providers: [],
    presets: [],
    capabilities: { feishu_bot_qr_enabled: false, has_default_text_model: false },
    onClose: () => {},
    onCreated: () => {},
    onGoChat: () => {},
    onGoChannel: () => {},
  });
  assert.match(wizardHtml, /role="dialog"/);
  assert.match(wizardHtml, /新建助手/);
  assert.match(wizardHtml, /你想让我成为谁？/);
  for (const label of ["默认助手", "产品经理", "程序员", "设计师", "行业分析师", "投研助理", "自定义"]) {
    assert.match(wizardHtml, new RegExp(label));
  }
  assert.match(wizardHtml, /下一步：模型、空间与授权/);
  assert.match(wizardHtml, /助手名称/);

  assert.deepEqual(logic.WIZARD_PROGRESS_STEPS, ["选择角色并命名", "模型、空间与授权", "创建结果"]);
});

test("助手权限撤回后只显示有权分区，中文输入法组合输入不误发快问", () => {
  const workstation = sourceOf("components", "AgentWorkstationPanel.tsx");
  assert.match(workstation, /const visibleTabs = TABS\.filter/);
  assert.match(workstation, /const activeTab = visibleTabs\.some/);
  assert.match(workstation, /\{visibleTabs\.map/);
  assert.match(workstation, /\{activeTab === "schedules" && data\.features\.feishu_schedule/);
  assert.match(workstation, /\{activeTab === "memories" && data\.features\.memory_write/);
  const chat = sourceOf("components", "ChatPanel.tsx");
  assert.match(chat, /event\.key === "Enter" && !event\.shiftKey && !event\.nativeEvent\.isComposing/);
});

test("我的助手面板：源码覆盖模型切换、通道灰态、白话授权与高级区", () => {
  const panelSource = sourceOf("components", "AgentHubPanel.tsx");
  assert.match(panelSource, /打开后，它可以在你的权限范围内做这些事；关闭就禁用/);
  assert.match(panelSource, /使用公司模型池/);
  assert.match(panelSource, /独立自定义 Key/);
  assert.match(panelSource, /保存并启用/);
  assert.match(panelSource, /测试连通性/);
  assert.match(panelSource, /api\.testAgentHubModel\(token, selectedAgent\.mount_id, built\.payload\)/);
  assert.match(panelSource, /activeModelDisplay\(selectedAgent\?\.model\)/);
  assert.match(panelSource, /isModelFormDirty\(modelForm, selectedAgent\)/);
  assert.doesNotMatch(panelSource, /未绑定命名模型/);
  assert.match(panelSource, /<optgroup label="常用通道">/);
  assert.match(panelSource, /前往通道配置/);
  assert.match(panelSource, /配置邮箱通知/);
  assert.match(panelSource, /FeishuSetupModal/);
  assert.doesNotMatch(panelSource, /NotificationPrefsModal|mode="notify"|<SkillLibraryPanel/);
  assert.match(panelSource, /onOpenSettingsNotifications/);
  assert.match(panelSource, /共享给其他同事/);
  assert.doesNotMatch(panelSource, /前往模型池\s*<ArrowRight/);
  assert.match(panelSource, /连接外部工具/);
  assert.match(panelSource, /api\.updateAgentHubModel\(token, selectedAgent\.mount_id, applyPayload\)/);
  assert.match(panelSource, /api\.listMyModels\(token\)/);
  assert.match(panelSource, /api\.createMyModel\(token,/);
  assert.match(panelSource, /扫码新建/);
  assert.match(panelSource, /关联已有机器人/);
  assert.match(panelSource, /已接入群列表/);
  assert.match(panelSource, /当前绑定机器人/);
  assert.match(panelSource, /已接入通道/);
  assert.match(panelSource, /未配置飞书/);
  assert.match(panelSource, /选择通道平台/);
  assert.match(panelSource, /后续规划（敬请期待）/);
  assert.match(panelSource, /个人微信：由公司统一托管/);
  assert.match(panelSource, /把【\{selectedAgent\.name\}】接到你自己的外部 AI 工具或程序/);
  assert.match(panelSource, /role="tablist"/);
  assert.match(panelSource, /【\{selectedAgent\.name\}】可以做什么/);
  assert.doesNotMatch(panelSource, />它能做什么</);
  assert.match(panelSource, /mode="scopes_only"/);
  assert.match(panelSource, /mode="tokens"/);
  assert.match(panelSource, /mode="tokens"/);
  assert.doesNotMatch(panelSource, /mode="notify"/);
  assert.match(panelSource, /lockedTokenId=\{selectedAgent\.service_agent_token_id\}/);
  assert.match(panelSource, /api\.updateTokenDelegations\(/);
  assert.match(panelSource, /buildScenarioGrantUpdates\(/);
  assert.match(panelSource, /drawerIdsFromGrants\(grants\)/);
  assert.match(panelSource, /selectedScenariosFromGrants\(grants\)/);
  assert.match(panelSource, /changedScenarios/);
  assert.match(panelSource, /setChangedScenarios\(\[\]\)/);
  assert.match(panelSource, /只提交本次改动的授权项，未改动项保持不变/);
  assert.doesNotMatch(panelSource, /scenarioEnabled\(card\.id, grants\) \|\| scenarioPartial/);
  assert.match(panelSource, /is_enabled: grant\.is_enabled/);
  assert.match(panelSource, /require_passphrase: grant\.require_passphrase/);
  assert.match(panelSource, /service_agent_token_id/);
  assert.match(panelSource, /确认授权并生效/);
  assert.match(panelSource, /展开全部细粒度权限/);
  assert.match(panelSource, /查看原始 JSON/);
  assert.match(panelSource, /buildMcpSnippet\(origin\)/);
  assert.match(panelSource, /AgentWizardModal/);
  assert.match(panelSource, /setWizardOpen\(true\)/);
  assert.match(panelSource, /if \(onOpenChat\) onOpenChat\(\);/);
  assert.match(panelSource, /setFeishuTarget\(\{ agentId: agent\.id, mode: "scan" \}\)/);
  assert.doesNotMatch(panelSource, /下一提交接入/);
  assert.doesNotMatch(panelSource, /CHANNEL_STATUS_TONE|MODEL_SOURCE_LABEL/);

  const panelHtml = render(
    uiModule.ToastProvider,
    {
      children: React.createElement(AgentHubPanel, {
        token: "tk",
        currentUser,
        users: [],
        accessibleDrawers: [drawerFixture],
        onOpenChat: () => {},
      }),
    }
  );
  assert.match(panelHtml, /我的助手/);
  assert.match(panelHtml, /新建助手/);
  assert.match(panelHtml, /ui-skeleton/);

  const modelsAdminSource = sourceOf("components", "ModelsAdminPanel.tsx");
  assert.match(modelsAdminSource, /parseJsonPayload/);
  assert.doesNotMatch(modelsAdminSource, /inputMode === "form" &&\s*\(\s*<Button[\s\S]{0,200}连通性检测/);

  const { StewardCenterView } = require("../StewardCenterView.tsx");
  const baseStewardProps = {
    data: { personas: [], tokens: [], scopes: [], mounts: [], bindings: [], allBindings: [], drawers: [] },
    tab: "roles_mounts",
    onTabChange: () => {},
    busy: null,
    onRefresh: () => {},
    personaDraft: { name: "", role_preset: "default", system_prompt: "" },
    onPersonaDraftChange: () => {},
    onCreatePersona: () => {},
    onOpenCreateMount: () => {},
    onOpenEditMount: () => {},
    onFeishu: () => {},
    onExportMount: () => {},
    onRequestDisableMount: () => {},
    onOpenCreateBinding: () => {},
    onOpenEditBinding: () => {},
    onRequestDisableBinding: () => {},
  };
  const pendingFeishuHtml = render(StewardCenterView, { ...baseStewardProps, feishuBotQrEnabled: false });
  assert.match(pendingFeishuHtml, /飞书机器人通道待开通/);
  assert.match(pendingFeishuHtml, /飞书机器人通道尚未开通/);
  const readyFeishuHtml = render(StewardCenterView, { ...baseStewardProps, feishuBotQrEnabled: true });
  assert.match(readyFeishuHtml, /飞书机器人接入服务已就绪/);
});

test("飞书机器人弹窗：专用绑定接口、503 灰态与扫码/关联/群列表流程", () => {
  const modalSource = sourceOf("components", "AgentFeishuModal.tsx");
  assert.match(modalSource, /api\.bindAgentChannel\(token, agent\.mount_id, platform, command\)/);
  assert.doesNotMatch(modalSource, /manageFeishu/);
  assert.match(modalSource, /apiError\.status === 503/);
  assert.match(modalSource, /setUnavailable\(true\)/);
  assert.match(modalSource, /\{channelTitle\}通道待管理员开通/);
  assert.match(modalSource, /role="status"/);
  assert.match(modalSource, /扫码新建/);
  assert.match(modalSource, /关联已有机器人/);
  assert.match(modalSource, /机器人已加入的群/);
  assert.match(modalSource, /机器人已加入/);
  assert.match(modalSource, /action: "scan"/);
  assert.match(modalSource, /action: "verify"/);
  assert.match(modalSource, /action: "chats"/);
  assert.match(modalSource, /action: "unlink"/);
  assert.match(modalSource, /action: "cancel"/);
  assert.match(modalSource, /type="password"/);
  assert.doesNotMatch(modalSource, /toast\./);

  const html = render(AgentFeishuModal, {
    token: "tk",
    agent: agentFixture(),
    onClose: () => {},
  });
  assert.match(html, /飞书机器人/);
  assert.match(html, /测试助手 · 只作用于当前助手，不影响其他助手/);
  assert.match(html, /重新检查/);
});

test("授权台保留既有白名单、精确配额和二次确认，拒绝空白名单及无效额度", () => {
  const { drawerLimits, confirmedGrants } = require("../grantLogic.ts");
  const grants = [
    { scope_key: "file:read", constraint_json: { drawer_ids: ["old"] }, require_passphrase: true },
    { scope_key: "drawer:create_collab", constraint_json: { max_carve_bytes: 12345 } },
  ];
  const enabled = { "file:read": true, "drawer:create_collab": true };
  const build = (limits, quota = String(12345 / 1048576)) => confirmedGrants(grants, grants, enabled, limits, quota);
  const saved = build(drawerLimits(grants));
  assert.deepEqual(saved[0].constraint_json.drawer_ids, ["old"]);
  assert.equal(saved[0].require_passphrase, true);
  assert.equal(saved[1].constraint_json.max_carve_bytes, 12345);
  assert.throws(() => build({ "file:read": [] }));
  for (const input of ["0", "-1", "0.00000001", "1e25", ""]) assert.throws(() => build({}, input));
  assert.deepEqual(build({ "file:read": undefined })[0].constraint_json, {});
  assert.deepEqual(build({})[0].constraint_json.drawer_ids, ["old"]);
});

test("傻瓜式直达按钮与可申请空间隔离回归", () => {
  const pageSource = sourceOf("app", "page.tsx");
  assert.doesNotMatch(pageSource, /accessibleDrawers=\{\[\.\.\.accessibleDrawers,\s*\.\.\.discoverableDrawers\]\}/);
  assert.match(pageSource, /discoverableDrawers=\{discoverableDrawers\}/);
  assert.doesNotMatch(pageSource, /switchWorkspaceMode|返回企业版|个人版/);
  assert.match(pageSource, /onOpenAssistants=\{\(\) => setSection\("assistants"\)\}/);

  const wizardSource = sourceOf("components", "AgentWizardModal.tsx");
  assert.match(wizardSource, /未加入的空间（申请通过后才可授权给助手）/);
  assert.match(wizardSource, /drawerTypeLabel\(drawer\.drawer_type\)/);
  assert.match(wizardSource, /当前企业尚未配置默认文本模型/);

  const hubSource = sourceOf("components", "AgentHubPanel.tsx");
  assert.match(hubSource, /未加入的空间（申请通过后才会出现在可选列表）/);
  assert.match(hubSource, /公司模型池暂未配置默认文本模型/);

  const chatSource = sourceOf("components", "ChatPanel.tsx");
  assert.match(chatSource, /skipNextLoadSessionRef/);
  assert.match(chatSource, /去我的助手确认权限/);
  assert.match(chatSource, /申请加入「\{drawer\.name\}」/);

  const wsSource = sourceOf("components", "DrawerWorkspace.tsx");
  assert.match(wsSource, /ROLE_LABELS\[drawer\.effective_role \|\| ""\]/);
  assert.match(wsSource, /当前分类暂无文件（你当前只有查看权限）/);
  assert.doesNotMatch(wsSource, /当前为只读权限，无法上传/);

  const approvalsSource = sourceOf("components", "ApprovalsAndAuditPanel.tsx");
  assert.match(approvalsSource, /去我的助手确认权限/);

  const { drawerTypeLabel } = require("../../lib/displayLabels.ts");
  assert.equal(drawerTypeLabel("company_public"), "公司公共");
  assert.equal(drawerTypeLabel("personal"), "个人私有");

  const emptyChatHtml = render(ChatPanel, {
    token: "tk",
    accessibleDrawers: [],
    discoverableDrawers: [{ ...drawerFixture, id: "disc-1", name: "核心客户资源空间" }],
    onApplyDrawer: () => {},
    onCreateDrawer: () => {},
  });
  assert.match(emptyChatHtml, /申请加入「核心客户资源空间」/);
  assert.match(emptyChatHtml, /新建协同空间/);
});

test("模块化弹窗复用与工位空间范围回归", () => {
  const pageSource = sourceOf("app", "page.tsx");
  assert.doesNotMatch(pageSource, /NotificationPrefsModal/);
  assert.match(pageSource, /openSettings\("notifications"\)/);
  assert.match(pageSource, /PermissionRequestModal/);
  assert.match(pageSource, /向总监管申请功能权限/);
  assert.doesNotMatch(pageSource, /title="管家挂载与通道中心"/);

  const modalsSource = sourceOf("components", "AgentHubModals.tsx");
  assert.doesNotMatch(modalsSource, /export function NotificationPrefsModal/);
  assert.match(modalsSource, /export function FeishuSetupModal/);
  assert.match(modalsSource, /export function PermissionRequestModal/);
  assert.match(modalsSource, /INTERNAL_SERVICE_TOKEN=<你的32位以上随机密钥>/);
  assert.doesNotMatch(modalsSource, /HERMES_AGENT_KEY|HERMES_RUNTIME_KEY|HERMES_FEISHU_KEY/);

  const wsSource = sourceOf("components", "AgentWorkstationPanel.tsx");
  assert.match(wsSource, /drawers_constrained/);
  assert.match(wsSource, /已限定 \$\{identity\.authorized_drawers\.length\} 个/);

  const stewardSource = sourceOf("components", "StewardCenterView.tsx");
  assert.match(stewardSource, /公司共享角色模板（可选）/);
});
