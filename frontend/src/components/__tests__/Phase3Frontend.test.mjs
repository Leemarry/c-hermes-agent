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
const logic = require("../stewardCenterLogic.ts");
const { StewardCenterView } = require("../StewardCenterView.tsx");
const { MountEditorModal } = require("../StewardEditors.tsx");
const apiModule = require("../../lib/api.ts");

function render(Component, props) {
  return renderToStaticMarkup(React.createElement(Component, props));
}

const persona = (overrides = {}) => ({
  id: "p-pm",
  name: "产品经理",
  owner_scope: "org_shared",
  owner_user_id: null,
  avatar: "pm.png",
  role_preset: "pm",
  system_prompt: "负责需求拆解",
  bound_skill_ids_json: ["skill-prd"],
  preferred_model_id: "00000000-0000-4000-8000-000000000001",
  default_drawer_ids_json: ["d-public"],
  allowed_extension_slots_json: ["deep-research"],
  status: "active",
  ...overrides,
});

const token = (overrides = {}) => ({
  id: "t-hermes",
  name: "群管家专用 Token",
  agent_type: "hermes",
  is_active: true,
  last_used_at: null,
  expires_at: null,
  created_at: "2026-12-01T00:00:00Z",
  grants: [],
  ...overrides,
});

const mount = (overrides = {}) => ({
  id: "m-1",
  name: "知识管家",
  mount_scope: "org_group",
  runtime_type: "hermes",
  persona_id: "p-pm",
  service_agent_token_id: "t-hermes",
  allowed_scopes_json: ["kb:search"],
  allowed_extension_slots_json: [],
  status: "active",
  last_heartbeat_at: null,
  ...overrides,
});

function viewProps(overrides = {}) {
  return {
    data: logic.emptyStewardData(),
    tab: "roles_mounts",
    onTabChange: () => {},
    busy: null,
    onOpenAuthorization: () => {},
    onRefresh: () => {},
    refreshing: false,
    personaDraft: logic.createDefaultPersonaDraft(),
    onPersonaDraftChange: () => {},
    onCreatePersona: (event) => event?.preventDefault?.(),
    personaEditingId: null,
    onEditPersona: () => {},
    onCancelPersonaEdit: () => {},
    onTogglePersona: () => {},
    onRequestDeletePersona: () => {},
    onOpenCreateMount: () => {},
    onOpenEditMount: () => {},
    onFeishu: () => {},
    onExportMount: () => {},
    onRequestDisableMount: () => {},
    onOpenCreateBinding: () => {},
    onOpenEditBinding: () => {},
    onRequestDisableBinding: () => {},
    lastExport: null,
    ...overrides,
  };
}

function baseApi(overrides = {}) {
  return {
    listDrawers: async () => ({ accessible: [], discoverable: [] }),
    listAgentTokens: async () => [],
    listAgentScopes: async () => ({ scopes: [] }),
    listAgentPersonas: async () => [],
    createAgentPersona: async (_token, body) => ({ id: "p-new", status: "active", ...body }),
    updateAgentPersona: async (_token, id, body) => ({ id, ...body }),
    deleteAgentPersona: async () => {},
    listStewardMounts: async () => [],
    createStewardMount: async (_token, body) => ({ id: "m-new", last_heartbeat_at: null, ...body }),
    updateStewardMount: async (_token, id, body) => ({ id, last_heartbeat_at: null, ...body }),
    disableStewardMount: async () => {},
    exportStewardMount: async (_token, id) => ({
      mount_id: id,
      runtime_type: "hermes",
      files: { "config.yaml": "token_env: DRAWER_AGENT_TOKEN" },
    }),
    listChannelBindings: async () => [],
    createChannelBinding: async (_token, body) => ({ id: "b-new", ...body }),
    updateChannelBinding: async (_token, id, body) => ({ id, ...body }),
    disableChannelBinding: async () => {},
    ...overrides,
  };
}

test("角色状态与挂载警告：启用/停用标签、活跃组织角色过滤与缺失/停用识别", () => {
  const active = persona();
  const disabled = persona({ id: "p-disabled", name: "停用角色", status: "disabled" });
  const personal = persona({ id: "p-mine", owner_scope: "user_personal", owner_user_id: "u-1", status: "disabled" });

  assert.equal(logic.isPersonaDisabled(active), false);
  assert.equal(logic.isPersonaDisabled(disabled), true);
  assert.equal(logic.personaStatusLabel("active"), "启用中");
  assert.equal(logic.personaStatusLabel("disabled"), "已停用");
  assert.equal(logic.personaStatusLabel(undefined), "启用中");
  assert.equal(logic.nextPersonaStatus(active), "disabled");
  assert.equal(logic.nextPersonaStatus(disabled), "active");

  assert.deepEqual(logic.selectActiveOrgPersonas([active, disabled, personal]).map((p) => p.id), ["p-pm"]);
  assert.equal(logic.mountPersonaWarning([active, disabled], "p-pm"), null);
  assert.equal(logic.mountPersonaWarning([active, disabled], "p-disabled"), "disabled");
  assert.equal(logic.mountPersonaWarning([active, disabled], "p-missing"), "unknown");
});

test("角色编辑全量写字段：保留隐藏字段、trim 输入并按覆盖值提交状态", () => {
  const original = persona({ owner_scope: "org_shared", owner_user_id: null });
  const draft = { name: "  产品经理 Pro  ", role_preset: "custom", system_prompt: "  新版人设  " };
  const body = logic.buildPersonaUpdate(draft, original);

  assert.deepEqual(body, {
    name: "产品经理 Pro",
    avatar: "pm.png",
    role_preset: "custom",
    system_prompt: "新版人设",
    bound_skill_ids_json: ["skill-prd"],
    preferred_model_id: "00000000-0000-4000-8000-000000000001",
    default_drawer_ids_json: ["d-public"],
    allowed_extension_slots_json: ["deep-research"],
    status: "active",
  });
  assert.equal("id" in body, false);
  assert.equal("owner_scope" in body, false);
  assert.equal("owner_user_id" in body, false);
  assert.deepEqual(Object.keys(body).sort(), [
    "allowed_extension_slots_json",
    "avatar",
    "bound_skill_ids_json",
    "default_drawer_ids_json",
    "name",
    "preferred_model_id",
    "role_preset",
    "status",
    "system_prompt",
  ]);

  assert.equal(logic.buildPersonaUpdate(draft, persona({ status: "disabled" })).status, "disabled");
  assert.equal(logic.buildPersonaUpdate(draft, persona(), "disabled").status, "disabled");
  const body2 = logic.buildPersonaUpdate({ name: "x", role_preset: "default", system_prompt: "" }, persona());
  body2.default_drawer_ids_json.push("d-new");
  assert.deepEqual(original.default_drawer_ids_json, ["d-public"]);
});

test("角色 CRUD 逻辑：编辑/启停/删除调用与重载、失败不污染草稿且识别 403", async () => {
  const calls = [];
  const state = {
    personas: [persona()],
  };
  const api = baseApi({
    listAgentPersonas: async () => {
      calls.push(["listAgentPersonas"]);
      return state.personas;
    },
    createAgentPersona: async (_token, body) => {
      calls.push(["createAgentPersona", body]);
      const created = { id: "p-new", status: "active", ...body };
      state.personas = [...state.personas, created];
      return created;
    },
    updateAgentPersona: async (_token, id, body) => {
      calls.push(["updateAgentPersona", id, body]);
      state.personas = state.personas.map((item) =>
        item.id === id ? { ...item, ...body } : item
      );
      return { ...persona({ id }), ...body };
    },
    deleteAgentPersona: async (_token, id) => {
      calls.push(["deleteAgentPersona", id]);
      state.personas = state.personas.filter((item) => item.id !== id);
    },
  });

  calls.length = 0;
  const created = await logic.savePersonaAndReload(
    api,
    "tk",
    { name: " 数据分析 ", role_preset: "analyst", system_prompt: " 看数 " },
    null,
    "u-admin"
  );
  assert.equal(created.ok, true);
  assert.deepEqual(calls[0], [
    "createAgentPersona",
    { name: "数据分析", owner_scope: "org_shared", role_preset: "analyst", system_prompt: "看数" },
  ]);
  assert.ok(calls.some((entry) => entry[0] === "listAgentPersonas"));

  calls.length = 0;
  const editDraft = { name: " 产品经理改 ", role_preset: "custom", system_prompt: " 新 Prompt " };
  const updated = await logic.savePersonaAndReload(api, "tk", editDraft, persona(), "u-admin");
  assert.equal(updated.ok, true);
  const updateCall = calls.find((entry) => entry[0] === "updateAgentPersona");
  assert.equal(updateCall[1], "p-pm");
  assert.equal(updateCall[2].name, "产品经理改");
  assert.equal(updateCall[2].system_prompt, "新 Prompt");
  assert.equal(updateCall[2].role_preset, "custom");
  assert.equal(updateCall[2].status, "active");
  assert.deepEqual(updateCall[2].bound_skill_ids_json, ["skill-prd"]);
  assert.equal("id" in updateCall[2], false);
  assert.equal("owner_scope" in updateCall[2], false);
  assert.ok(calls.some((entry) => entry[0] === "listAgentPersonas"));

  calls.length = 0;
  const toggled = await logic.togglePersonaAndReload(api, "tk", persona(), "u-admin");
  assert.equal(toggled.ok, true);
  const toggleCall = calls.find((entry) => entry[0] === "updateAgentPersona");
  assert.equal(toggleCall[1], "p-pm");
  assert.equal(toggleCall[2].status, "disabled");
  assert.equal(toggleCall[2].name, "产品经理");
  assert.deepEqual(toggleCall[2].default_drawer_ids_json, ["d-public"]);
  assert.equal(toggled.data.personas[0].status, "disabled");
  assert.ok(calls.some((entry) => entry[0] === "listAgentPersonas"));

  calls.length = 0;
  const reEnabled = await logic.togglePersonaAndReload(
    api,
    "tk",
    persona({ status: "disabled" }),
    "u-admin"
  );
  assert.equal(reEnabled.ok, true);
  assert.equal(calls.find((entry) => entry[0] === "updateAgentPersona")[2].status, "active");

  calls.length = 0;
  const deleted = await logic.deletePersonaAndReload(api, "tk", "p-pm", "u-admin");
  assert.equal(deleted.ok, true);
  assert.deepEqual(calls[0], ["deleteAgentPersona", "p-pm"]);
  assert.ok(calls.some((entry) => entry[0] === "listAgentPersonas"));
  assert.deepEqual(deleted.data.personas.map((item) => item.id), ["p-new"]);

  calls.length = 0;
  const invalid = await logic.savePersonaAndReload(
    api,
    "tk",
    { name: "   ", role_preset: "pm", system_prompt: "" },
    persona(),
    "u-admin"
  );
  assert.equal(invalid.ok, false);
  assert.match(invalid.error, /角色名称/);
  assert.equal(calls.length, 0);

  const forbiddenApi = baseApi({
    updateAgentPersona: async () => {
      throw new Error("请求失败 (403)");
    },
  });
  const forbidden = await logic.togglePersonaAndReload(forbiddenApi, "tk", persona(), "u-admin");
  assert.equal(forbidden.ok, false);
  assert.equal(forbidden.forbidden, true);
  assert.match(forbidden.error, /403/);
});

test("挂载校验：上下文内拦截停用或非组织角色，只允许启用中的组织共享角色", () => {
  const active = persona();
  const disabled = persona({ id: "p-disabled", status: "disabled" });
  const personal = persona({ id: "p-personal", owner_scope: "user_personal", owner_user_id: "u-1" });
  const baseDraft = {
    ...logic.createDefaultMountDraft(),
    name: "新群管家",
    persona_id: "p-pm",
    service_agent_token_id: "t-hermes",
  };

  assert.equal(
    logic.validateMountDraft(baseDraft, { personas: [active, disabled], tokens: [token()] }),
    null
  );
  assert.match(
    logic.validateMountDraft({ ...baseDraft, persona_id: "p-disabled" }, { personas: [active, disabled] }),
    /角色已停用/
  );
  assert.match(
    logic.validateMountDraft({ ...baseDraft, persona_id: "p-personal" }, { personas: [active, disabled, personal] }),
    /组织共享角色/
  );
  assert.match(
    logic.validateMountDraft({ ...baseDraft, persona_id: "p-missing" }, { personas: [active, disabled] }),
    /组织共享角色/
  );

  const html = render(MountEditorModal, {
    editingId: null,
    draft: { ...baseDraft, persona_id: "p-disabled" },
    personas: [active, disabled],
    tokens: [token()],
    scopes: [],
    busy: false,
    onChange: () => {},
    onSubmit: () => {},
    onClose: () => {},
  });
  assert.match(html, /已停用，不可绑定/);
  assert.match(html, /disabled=""/);
  assert.match(html, /当前绑定角色已停用，挂载将 Fail-Closed 且无法保存/);
  assert.match(html, /role="alert"/);
});

test("角色工坊界面：状态徽标、编辑态、启停删除入口与挂载 Fail-Closed 警告", () => {
  const active = persona();
  const disabled = persona({
    id: "p-disabled",
    name: "停用投研",
    role_preset: "research",
    system_prompt: "",
    status: "disabled",
  });
  const data = {
    ...logic.emptyStewardData(),
    personas: [active, disabled],
    tokens: [token()],
    mounts: [
      mount({ id: "m-disabled-persona", name: "停用角色挂载", persona_id: "p-disabled" }),
      mount({ id: "m-unknown-persona", name: "未知角色挂载", persona_id: "p-missing" }),
    ],
  };

  const listing = render(StewardCenterView, viewProps({ data }));
  assert.match(listing, /Agent 角色工坊 · 组织角色库/);
  assert.match(listing, /启用中/);
  assert.match(listing, /已停用/);
  assert.match(listing, /产品经理/);
  assert.match(listing, /停用投研/);
  assert.match(listing, /未填写人设 Prompt/);
  assert.match(listing, /已停用：绑定该角色的挂载已 Fail-Closed/);
  assert.match(listing, /角色已停用 · 挂载 Fail-Closed/);
  assert.match(listing, /未知角色 · 挂载 Fail-Closed/);
  assert.match(listing, /编辑/);
  assert.match(listing, /启用/);
  assert.match(listing, /删除/);
  assert.match(listing, /登记组织角色/);

  const editing = render(
    StewardCenterView,
    viewProps({
      data,
      personaEditingId: "p-disabled",
      personaDraft: logic.draftFromPersona(disabled),
    })
  );
  assert.match(editing, /编辑组织角色/);
  assert.match(editing, /正在编辑【停用投研】/);
  assert.match(editing, /PUT 全量替换会保留未在本表单展示的模型、技能与抽屉等既有字段/);
  assert.match(editing, /保存角色修改/);
  assert.match(editing, /取消编辑/);

  const viewSource = fs.readFileSync(path.join(srcRoot, "components", "StewardCenterView.tsx"), "utf8");
  assert.match(viewSource, /onEditPersona\?\.\(persona\)/);
  assert.match(viewSource, /onTogglePersona\?\.\(persona\)/);
  assert.match(viewSource, /onRequestDeletePersona\?\.\(persona\)/);
});

test("API 契约：updateAgentPersona/deleteAgentPersona 方法、编码路径与请求体", async () => {
  const originalFetch = globalThis.fetch;
  const requests = [];
  globalThis.fetch = async (url, init) => {
    requests.push({ url, init });
    if (init.method === "DELETE") {
      return { ok: true, status: 204, json: async () => undefined };
    }
    return { ok: true, status: 200, json: async () => ({ id: "p/1", status: "disabled" }) };
  };
  try {
    const body = logic.buildPersonaUpdate(
      { name: "产品经理", role_preset: "pm", system_prompt: "负责需求" },
      persona({ status: "disabled" })
    );
    const updated = await apiModule.api.updateAgentPersona("tk", "p/1", body);
    assert.deepEqual(updated, { id: "p/1", status: "disabled" });
    assert.equal(requests[0].url, "/api/v1/stewards/personas/p%2F1");
    assert.equal(requests[0].init.method, "PUT");
    assert.equal(requests[0].init.headers.get("Authorization"), "Bearer tk");
    assert.equal(requests[0].init.headers.get("Content-Type"), "application/json");
    const sent = JSON.parse(requests[0].init.body);
    assert.equal(sent.status, "disabled");
    assert.equal(sent.name, "产品经理");
    assert.equal("id" in sent, false);
    assert.equal("owner_scope" in sent, false);
    assert.equal("owner_user_id" in sent, false);

    const deleted = await apiModule.api.deleteAgentPersona("tk", "p/1");
    assert.equal(deleted, undefined);
    assert.equal(requests[1].url, "/api/v1/stewards/personas/p%2F1");
    assert.equal(requests[1].init.method, "DELETE");
    assert.equal(requests[1].init.headers.get("Authorization"), "Bearer tk");
    assert.equal(requests[1].init.body, undefined);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("StewardCenter 接线：编辑/启停/删除统一走新逻辑并通过确认弹窗软删除", () => {
  const centerSource = fs.readFileSync(path.join(srcRoot, "components", "StewardCenter.tsx"), "utf8");
  assert.match(centerSource, /savePersonaAndReload/);
  assert.match(centerSource, /togglePersonaAndReload/);
  assert.match(centerSource, /deletePersonaAndReload/);
  assert.match(centerSource, /editingPersona/);
  assert.match(centerSource, /kind: "mount" \| "binding" \| "persona"/);
  assert.match(centerSource, /删除角色【\$\{confirmDisable\.name\}】/);
  assert.match(centerSource, /personaEditingId=\{editingPersona\?\.id \?\? null\}/);
  assert.match(centerSource, /onEditPersona=\{handleEditPersona\}/);
  assert.match(centerSource, /onTogglePersona=\{handleTogglePersona\}/);
  assert.match(centerSource, /onRequestDeletePersona=\{handleRequestDeletePersona\}/);
});
