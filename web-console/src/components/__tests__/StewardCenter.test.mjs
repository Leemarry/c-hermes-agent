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

// Load the app's TypeScript/TSX modules directly with the repo's own `typescript`
// dependency, so this test needs no extra framework or devDependencies.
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
test("选飞书群只预填草稿，已有绑定保留原权限", () => {
  const chat = { chat_id: "oc_group", name: "产品讨论" };
  const fresh = logic.feishuBindingEditor(chat, "m-1", []);
  assert.deepEqual(fresh, { editingId: null, draft: {
    ...logic.createDefaultBindingDraft(), external_chat_id: chat.chat_id,
    display_name: chat.name, responder_mount_ids_json: ["m-1"],
  } });
  const existing = { ...fresh.draft, id: "b-1", enabled: true, bound_drawer_ids_json: ["d"] };
  const editor = logic.feishuBindingEditor(chat, "m-2", [existing]);
  assert.equal(editor.editingId, existing.id);
  assert.deepEqual(editor.draft, logic.draftFromBinding(existing));
});
const {
  StewardStatusNotice,
  StewardTabs,
  StewardCenterView,
  BindingMatrix,
} = require("../StewardCenterView.tsx");
const { BindingEditorModal } = require("../StewardEditors.tsx");

function render(Component, props) {
  return renderToStaticMarkup(React.createElement(Component, props));
}

const baseDrawer = {
  id: "d-public",
  name: "公司制度库",
  description: "",
  drawer_type: "company_public",
  owner_user_id: "u-owner",
  owner_name: "Owner",
  visibility_mode: "org_open",
  join_policy: "auto_join",
  governance_mode: "none",
  publish_policy: "auto_publish",
  ai_privacy_mode: "cloud_allowed",
  auto_compile_wiki: false,
  status: "active",
  acl_version: 1,
  effective_role: "owner",
  capabilities: [],
  quota: { pool_id: "q", pool_type: "company", quota_limit_bytes: 1, allocated_to_children_bytes: 0, used_bytes: 0, available_bytes: 1 },
  created_at: "2026-12-01T00:00:00Z",
};
const drawer = (overrides = {}) => ({ ...baseDrawer, ...overrides });

const persona = (overrides = {}) => ({
  id: "p-pm",
  name: "产品经理",
  owner_scope: "org_shared",
  owner_user_id: null,
  avatar: "",
  role_preset: "pm",
  system_prompt: "负责需求拆解",
  bound_skill_ids_json: [],
  preferred_model_id: null,
  default_drawer_ids_json: [],
  allowed_extension_slots_json: [],
  ...overrides,
});

const token = (overrides = {}) => ({
  id: "t-hermes",
  name: "群管家专用 Token",
  agent_type: "hermes",
  token_kind: "mount_runtime",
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
  last_heartbeat_at: "2026-12-18T01:30:00Z",
  ...overrides,
});

const binding = (overrides = {}) => ({
  id: "b-1",
  platform: "feishu_group",
  external_chat_id: "oc_demo",
  external_identity_link_id: null,
  display_name: "核心客户群",
  bound_drawer_ids_json: ["d-public"],
  owner_mode: "external_steward",
  primary_broadcaster_mount_id: "m-1",
  responder_mount_ids_json: ["m-1", "m-2"],
  max_agent_hops: 2,
  realtime_broadcast_enabled: false,
  allow_ingest_files: false,
  allow_proactive_broadcast: false,
  throttle_window_minutes: 30,
  overflow_policy: "coalesce_digest",
  quiet_hours_json: null,
  urgent_bypass: true,
  enabled: true,
  ...overrides,
});

const scopeCatalog = [
  { scope_key: "kb:search", label: "检索我有权限的知识库与文件目录", risk: "low", default_enabled: false },
  { scope_key: "file:read", label: "读取文件摘要、Wiki 页与血缘溯源", risk: "low", default_enabled: false },
];

test("owner mode checks primary, responders and runtime edits", () => {
  const mounts = [mount(), mount({id: "m-2", runtime_type: "self_runtime"})];
  const draft = logic.draftFromBinding(binding());
  assert.match(logic.validateBindingDraft(draft, {mounts}), /归属/);
  draft.owner_mode = "self_runtime";
  draft.responder_mount_ids_json = ["m-2"];
  assert.match(logic.validateBindingDraft(draft, {mounts}), /归属/);
  draft.primary_broadcaster_mount_id = "m-2";
  assert.equal(logic.validateBindingDraft(draft, {mounts}), null);
  assert.match(logic.validateMountDraft(logic.draftFromMount(mounts[1]), {
    editingId: "m-2", bindings: [binding()]
  }), /归属/);
});

test("disabled mounts still reserve their token, editing retains only the original", () => {
  const tokens = [token(), token({id:"spare"})];
  const mounts = [mount({status:"disabled"})];
  assert.deepEqual(logic.mountTokenOptions(tokens, mounts, null), [tokens[1]]);
  assert.deepEqual(logic.mountTokenOptions(tokens, mounts, "m-1"), [tokens[0]]);
});

test("digest links require an accessible drawer and one unique target", () => {
  const {parseDrawerLink} = require("../drawerLink.ts");
  const drawers = [drawer()];
  const link = "?drawer_id=d-public&";
  assert.deepEqual(parseDrawerLink(link + "asset_id=a", drawers), {drawerId:"d-public",assetId:"a",pageId:null});
  for (const tab of ["", "tab=wiki&"]) {
    assert.deepEqual(parseDrawerLink(link + tab + "wiki_page_id=p", drawers), {drawerId:"d-public",assetId:null,pageId:"p"});
  }
  for (const query of ["asset_id=a&wiki_page_id=p", "asset_id=a&asset_id=b", "drawer_id=b&asset_id=a", "asset_id="]) {
    assert.equal(parseDrawerLink(link + query, drawers), null);
  }
  assert.equal(parseDrawerLink(link + "asset_id=a", []), null);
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
    onOpenCreateMount: () => {},
    onOpenEditMount: () => {},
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
    createAgentPersona: async (_token, body) => ({ id: "p-new", ...body }),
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

test("空列表：默认安全值与空态展示", async () => {
  const mountDraft = logic.createDefaultMountDraft();
  assert.equal(mountDraft.status, "disabled");
  assert.deepEqual(mountDraft.allowed_scopes_json, []);
  assert.deepEqual(mountDraft.allowed_extension_slots_json, []);
  assert.equal(mountDraft.mount_scope, "org_group");

  const bindingDraft = logic.createDefaultBindingDraft();
  assert.equal(bindingDraft.enabled, false);
  assert.equal(bindingDraft.allow_ingest_files, false);
  assert.equal(bindingDraft.realtime_broadcast_enabled, false);
  assert.equal(bindingDraft.allow_proactive_broadcast, false);
  assert.equal(bindingDraft.throttle_window_minutes, 30);
  assert.equal(bindingDraft.overflow_policy, "coalesce_digest");
  assert.equal(bindingDraft.quiet_hours_json, null);
  assert.equal(bindingDraft.urgent_bypass, true);
  assert.equal(bindingDraft.primary_broadcaster_mount_id, null);
  assert.deepEqual(bindingDraft.responder_mount_ids_json, []);
  assert.deepEqual(bindingDraft.bound_drawer_ids_json, []);
  assert.equal(bindingDraft.max_agent_hops, 2);

  const loaded = await logic.loadStewardData(baseApi(), "tk", "u-admin");
  assert.equal(loaded.ok, true);
  assert.deepEqual(loaded.data, logic.emptyStewardData());

  const rolesHtml = render(StewardCenterView, viewProps({ tab: "roles_mounts" }));
  assert.match(rolesHtml, /暂无组织角色/);
  assert.match(rolesHtml, /还没有添加助手/);
  assert.doesNotMatch(rolesHtml, /DRAWER_AGENT_TOKEN|Agent Token|runtime_type|扩展能力槽位/);
  const bindingsHtml = render(StewardCenterView, viewProps({ tab: "bindings" }));
  assert.match(bindingsHtml, /暂无群绑定/);
});

test("加载失败：错误识别与重试提示", async () => {
  const rejectAll = async () => {
    throw new Error("请求失败 (500)");
  };
  const api = baseApi({
    listDrawers: rejectAll,
    listAgentTokens: rejectAll,
    listAgentScopes: rejectAll,
    listAgentPersonas: rejectAll,
    listStewardMounts: rejectAll,
    listChannelBindings: rejectAll,
  });
  const outcome = await logic.loadStewardData(api, "tk", "u-admin");
  assert.equal(outcome.ok, false);
  assert.equal(outcome.forbidden, false);
  assert.match(outcome.error, /500/);
  assert.deepEqual(outcome.data, logic.emptyStewardData());

  const html = render(StewardStatusNotice, { kind: "error", message: "请求失败 (500)", onRetry: () => {} });
  assert.match(html, /加载管家挂载与通道中心失败/);
  assert.match(html, /请求失败 \(500\)/);
  assert.match(html, /重试/);
});

test("无权访问：403 拦截、只展示可绑定资源与过滤边界", async () => {
  const reject403 = async () => {
    throw new Error("请求失败 (403)");
  };
  const forbidden = await logic.loadStewardData(
    baseApi({ listStewardMounts: reject403, listChannelBindings: reject403 }),
    "tk",
    "u-admin"
  );
  assert.equal(forbidden.ok, false);
  assert.equal(forbidden.forbidden, true);
  assert.equal(logic.isForbiddenError("仅总监管可管理组织角色"), true);
  assert.equal(logic.isForbiddenError("网络异常"), false);

  const forbiddenHtml = render(StewardStatusNotice, { kind: "forbidden", message: "请求失败 (403)" });
  assert.match(forbiddenHtml, /无权访问/);
  assert.doesNotMatch(forbiddenHtml, /<form/);

  const accessible = [
    drawer({ id: "d-personal", drawer_type: "personal", owner_user_id: "u-admin", effective_role: "owner" }),
    drawer({ id: "d-public" }),
    drawer({ id: "d-dept", drawer_type: "department" }),
    drawer({ id: "d-collab-own", drawer_type: "collab", owner_user_id: "u-admin", effective_role: "owner" }),
    drawer({ id: "d-collab-other", drawer_type: "collab", owner_user_id: "u-other", effective_role: "viewer_download" }),
  ];
  const discoverable = [drawer({ id: "d-discoverable", drawer_type: "company_public" })];
  const bindable = logic.selectBindableDrawers({ accessible, discoverable }, "u-admin");
  assert.deepEqual(
    bindable.map((item) => item.id),
    ["d-public", "d-dept", "d-collab-own"]
  );

  assert.deepEqual(
    logic.selectOrgPersonas([persona(), persona({ id: "p-personal", owner_scope: "user_personal", owner_user_id: "u-1" })]).map((p) => p.id),
    ["p-pm"]
  );
  assert.deepEqual(
    logic
      .selectUsableTokens(
        [
          token(),
          token({ id: "t-user-agent", token_kind: "user_agent" }),
          token({ id: "t-inactive", is_active: false }),
          token({ id: "t-expired", expires_at: "2020-01-01T00:00:00Z" }),
        ],
        Date.parse("2026-12-18T00:00:00Z")
      )
      .map((t) => t.id),
    ["t-hermes"]
  );
  assert.deepEqual(
    logic
      .selectOrgMounts([mount(), mount({ id: "m-hosted", mount_scope: "user_personal_hosted", runtime_type: "self_runtime" })])
      .map((m) => m.id),
    ["m-1"]
  );
  assert.deepEqual(
    logic.selectGroupBindings([binding(), binding({ id: "b-dm", platform: "feishu_dm" })]).map((b) => b.id),
    ["b-1"]
  );
});

test("白名单选择与写契约：只提交完整 Write 字段且不混入只读字段", () => {
  assert.deepEqual(logic.toggleId([], "d-public"), ["d-public"]);
  assert.deepEqual(logic.toggleId(["d-public", "d-dept"], "d-public"), ["d-dept"]);

  const draft = logic.createDefaultBindingDraft();
  draft.display_name = "研发项目群";
  draft.external_chat_id = "oc_dev";
  draft.bound_drawer_ids_json = logic.toggleId(draft.bound_drawer_ids_json, "d-public");
  draft.bound_drawer_ids_json = logic.toggleId(draft.bound_drawer_ids_json, "d-collab-own");

  const allowedDrawers = [
    drawer({ id: "d-public" }),
    drawer({ id: "d-collab-own", drawer_type: "collab", owner_user_id: "u-admin", effective_role: "owner" }),
  ];
  assert.equal(logic.validateBindingDraft(draft, { drawers: allowedDrawers }), null);

  const badDraft = { ...draft, bound_drawer_ids_json: ["d-personal"] };
  assert.match(logic.validateBindingDraft(badDraft, { drawers: allowedDrawers }), /不可绑定/);

  const write = logic.buildBindingWrite(draft);
  assert.deepEqual(write.bound_drawer_ids_json, ["d-public", "d-collab-own"]);
  assert.equal(write.external_identity_link_id, null);
  assert.equal("id" in write, false);
  assert.deepEqual(Object.keys(write).sort(), [
    "allow_ingest_files",
    "allow_proactive_broadcast",
    "bound_drawer_ids_json",
    "display_name",
    "enabled",
    "external_chat_id",
    "external_identity_link_id",
    "max_agent_hops",
    "overflow_policy",
    "owner_mode",
    "platform",
    "primary_broadcaster_mount_id",
    "quiet_hours_json",
    "realtime_broadcast_enabled",
    "responder_mount_ids_json",
    "throttle_window_minutes",
    "urgent_bypass",
  ]);

  const mountWrite = logic.buildMountWrite(logic.createDefaultMountDraft());
  assert.deepEqual(Object.keys(mountWrite).sort(), [
    "allowed_extension_slots_json",
    "allowed_scopes_json",
    "mount_scope",
    "name",
    "persona_id",
    "runtime_type",
    "service_agent_token_id",
    "status",
  ]);
  assert.equal("id" in mountWrite, false);
  assert.equal("last_heartbeat_at" in mountWrite, false);

  const html = render(BindingEditorModal, {
    editingId: null,
    draft: { ...logic.createDefaultBindingDraft(), display_name: "研发项目群", bound_drawer_ids_json: ["d-public"] },
    drawers: allowedDrawers,
    mounts: [mount()],
    busy: false,
    onChange: () => {},
    onSubmit: () => {},
    onClose: () => {},
  });
  assert.match(html, /公司制度库/);
  assert.match(html, /checked=""/);
  assert.match(html, /允许 AI 在本群主动播报/);
  assert.match(html, /合并成 1 条摘要/);
  assert.doesNotMatch(html, /旧版兼容设置/);
  assert.doesNotMatch(html, /开启实时变更播报/);
  assert.doesNotMatch(html, /个人私有空间/);
});

test("群播报节流与静音时段：范围校验、HH:MM 校验与写契约输出", () => {
  const draft = logic.createDefaultBindingDraft();
  draft.display_name = "节流测试群";
  draft.external_chat_id = "oc_throttle";
  draft.bound_drawer_ids_json = ["d-public"];

  assert.equal(draft.allow_proactive_broadcast, false);
  assert.equal(logic.buildBindingWrite(draft).allow_proactive_broadcast, false);
  for (const bad of [-1, 1441, 1.5, Number.NaN]) {
    assert.match(
      logic.validateBindingDraft({ ...draft, throttle_window_minutes: bad }),
      /0–1440/
    );
  }

  draft.allow_proactive_broadcast = true;
  draft.throttle_window_minutes = 60;
  draft.overflow_policy = "drop_silent";
  draft.quiet_hours_json = { enabled: true, start: "22:00", end: "08:00" };
  draft.urgent_bypass = false;
  assert.equal(logic.validateBindingDraft(draft), null);
  const write = logic.buildBindingWrite(draft);
  assert.equal(write.allow_proactive_broadcast, true);
  assert.equal(write.throttle_window_minutes, 60);
  assert.equal(write.overflow_policy, "drop_silent");
  assert.deepEqual(write.quiet_hours_json, { enabled: true, start: "22:00", end: "08:00" });
  assert.equal(write.urgent_bypass, false);

  assert.match(
    logic.validateBindingDraft({
      ...draft,
      quiet_hours_json: { enabled: true, start: "22:00", end: "22:00" },
    }),
    /静音时段/
  );
  assert.match(
    logic.validateBindingDraft({
      ...draft,
      quiet_hours_json: { enabled: true, start: "25:00", end: "08:00" },
    }),
    /静音时段/
  );

  const disabledQuiet = { ...draft, quiet_hours_json: { enabled: false, start: "bad", end: "bad" } };
  assert.equal(logic.validateBindingDraft(disabledQuiet), null);
  assert.equal(logic.buildBindingWrite(disabledQuiet).quiet_hours_json, null);
});

test("多角色单主播：唯一主播报者单选、响应角色多选、接力上限校验", () => {
  const mounts = [mount({ id: "m-1", name: "产品经理" }), mount({ id: "m-2", name: "程序员" }), mount({ id: "m-3", name: "设计师" })];
  const draft = logic.createDefaultBindingDraft();
  draft.display_name = "多角色项目群";
  draft.external_chat_id = "oc_multi";
  draft.bound_drawer_ids_json = ["d-public"];
  draft.primary_broadcaster_mount_id = "m-1";
  draft.responder_mount_ids_json = ["m-1", "m-2", "m-3"];
  draft.enabled = true;
  draft.realtime_broadcast_enabled = true;

  assert.equal(logic.validateBindingDraft(draft, { drawers: [drawer({ id: "d-public" })], mounts }), null);
  const write = logic.buildBindingWrite(draft);
  assert.equal(write.primary_broadcaster_mount_id, "m-1");
  assert.deepEqual(write.responder_mount_ids_json, ["m-1", "m-2", "m-3"]);
  assert.equal(typeof write.primary_broadcaster_mount_id, "string");

  const swapped = { ...draft, primary_broadcaster_mount_id: "m-2" };
  assert.equal(logic.buildBindingWrite(swapped).primary_broadcaster_mount_id, "m-2");

  assert.match(
    logic.validateBindingDraft({ ...draft, primary_broadcaster_mount_id: null }, { mounts }),
    /唯一主播报者/
  );
  assert.match(logic.validateBindingDraft({ ...draft, max_agent_hops: 9 }, { mounts }), /1–8/);
  assert.match(logic.validateBindingDraft({ ...draft, max_agent_hops: 1.5 }, { mounts }), /1–8/);
  assert.match(
    logic.validateBindingDraft({ ...draft, responder_mount_ids_json: ["m-1", "m-1"] }, { mounts }),
    /不允许重复/
  );

  const matrixHtml = render(BindingMatrix, {
    bindings: [binding({ primary_broadcaster_mount_id: "m-1", responder_mount_ids_json: ["m-1", "m-2", "m-3"] })],
    drawers: [drawer({ id: "d-public" })],
    mounts,
  });
  assert.match(matrixHtml, /唯一主播报者/);
  assert.match(matrixHtml, /产品经理/);
  assert.match(matrixHtml, /程序员/);
  assert.match(matrixHtml, /设计师/);
  assert.match(matrixHtml, /已绑定/);
});

test("保存与停用刷新：create/update/delete 后重新加载，失败不写脏输入", async () => {
  const calls = [];
  const state = {
    personas: [persona()],
    mounts: [mount()],
    bindings: [binding()],
  };
  const api = baseApi({
    listAgentPersonas: async () => {
      calls.push(["listAgentPersonas"]);
      return state.personas;
    },
    createAgentPersona: async (_token, body) => {
      calls.push(["createAgentPersona", body]);
      const created = { id: "p-new", ...logic.createDefaultPersonaDraft(), ...body };
      state.personas = [...state.personas, created];
      return created;
    },
    listStewardMounts: async () => {
      calls.push(["listStewardMounts"]);
      return state.mounts;
    },
    createStewardMount: async (_token, body) => {
      calls.push(["createStewardMount", body]);
      return { id: "m-new", last_heartbeat_at: null, ...body };
    },
    updateStewardMount: async (_token, id, body) => {
      calls.push(["updateStewardMount", id, body]);
      return { id, last_heartbeat_at: null, ...body };
    },
    disableStewardMount: async (_token, id) => {
      calls.push(["disableStewardMount", id]);
      state.mounts = state.mounts.map((item) => (item.id === id ? { ...item, status: "disabled" } : item));
    },
    listChannelBindings: async () => {
      calls.push(["listChannelBindings"]);
      return state.bindings;
    },
    updateChannelBinding: async (_token, id, body) => {
      calls.push(["updateChannelBinding", id, body]);
      return { id, ...body };
    },
    disableChannelBinding: async (_token, id) => {
      calls.push(["disableChannelBinding", id]);
      state.bindings = state.bindings.map((item) => (item.id === id ? { ...item, enabled: false } : item));
    },
  });

  const personaDraft = { name: "产品经理", role_preset: "pm", system_prompt: "" };
  const createdPersona = await logic.createPersonaAndReload(api, "tk", personaDraft, "u-admin");
  assert.equal(createdPersona.ok, true);
  assert.deepEqual(calls[0], [
    "createAgentPersona",
    { name: "产品经理", owner_scope: "org_shared", role_preset: "pm" },
  ]);
  assert.ok(calls.some((entry) => entry[0] === "listAgentPersonas"));

  calls.length = 0;
  const mountDraftForForm = { ...logic.createDefaultMountDraft(), name: "新群管家", persona_id: "p-pm", service_agent_token_id: "t-hermes" };
  const createMount = await logic.saveMountAndReload(api, "tk", mountDraftForForm, null, "u-admin", {
    personas: [persona()],
    tokens: [token()],
  });
  assert.equal(createMount.ok, true);
  const createMountCall = calls.find((entry) => entry[0] === "createStewardMount");
  assert.ok(createMountCall);
  assert.equal("id" in createMountCall[1], false);
  assert.equal("last_heartbeat_at" in createMountCall[1], false);
  assert.equal(createMountCall[1].status, "disabled");
  assert.deepEqual(createMountCall[1].allowed_scopes_json, []);
  assert.ok(calls.some((entry) => entry[0] === "listStewardMounts"));

  calls.length = 0;
  const editDraft = { ...logic.draftFromMount(mount()), name: "知识管家（改）" };
  const updated = await logic.saveMountAndReload(api, "tk", editDraft, "m-1", "u-admin", {
    personas: [persona()],
    tokens: [token()],
    editingId: "m-1",
  });
  assert.equal(updated.ok, true);
  const updateCall = calls.find((entry) => entry[0] === "updateStewardMount");
  assert.equal(updateCall[1], "m-1");
  assert.equal("id" in updateCall[2], false);
  assert.equal(updateCall[2].service_agent_token_id, "t-hermes");
  assert.equal(updateCall[2].name, "知识管家（改）");

  calls.length = 0;
  const disabledMount = await logic.disableMountAndReload(api, "tk", "m-1", "u-admin");
  assert.equal(disabledMount.ok, true);
  assert.equal(calls[0][0], "disableStewardMount");
  assert.ok(calls.some((entry) => entry[0] === "listStewardMounts"));
  assert.equal(disabledMount.data.mounts.find((item) => item.id === "m-1").status, "disabled");

  calls.length = 0;
  const bindDraft = logic.draftFromBinding(binding());
  bindDraft.primary_broadcaster_mount_id = "m-1";
  bindDraft.responder_mount_ids_json = ["m-1", "m-2"];
  bindDraft.bound_drawer_ids_json = ["d-public"];
  const savedBinding = await logic.saveBindingAndReload(api, "tk", bindDraft, "b-1", "u-admin", {
    drawers: [drawer()],
    mounts: [mount({ id: "m-1" }), mount({ id: "m-2", name: "程序员" })],
  });
  assert.equal(savedBinding.ok, true);
  const bindingCall = calls.find((entry) => entry[0] === "updateChannelBinding");
  assert.equal(bindingCall[1], "b-1");
  assert.equal("id" in bindingCall[2], false);
  assert.equal(bindingCall[2].primary_broadcaster_mount_id, "m-1");
  assert.deepEqual(bindingCall[2].responder_mount_ids_json, ["m-1", "m-2"]);
  assert.ok(calls.some((entry) => entry[0] === "listChannelBindings"));

  calls.length = 0;
  const disabledBinding = await logic.disableBindingAndReload(api, "tk", "b-1", "u-admin");
  assert.equal(disabledBinding.ok, true);
  assert.equal(calls[0][0], "disableChannelBinding");
  assert.ok(calls.some((entry) => entry[0] === "listChannelBindings"));

  // Failure keeps the caller's draft untouched so the form can retain user input.
  const failingApi = baseApi({
    createStewardMount: async () => {
      throw new Error("网络异常");
    },
  });
  const retainedDraft = { ...mountDraftForForm, allowed_scopes_json: ["kb:search"] };
  const snapshot = JSON.parse(JSON.stringify(retainedDraft));
  const failed = await logic.saveMountAndReload(failingApi, "tk", retainedDraft, null, "u-admin", {
    personas: [persona()],
    tokens: [token()],
  });
  assert.equal(failed.ok, false);
  assert.match(failed.error, /网络异常/);
  assert.deepEqual(retainedDraft, snapshot);
});

test("导出配置包：下载数据、环境变量提示与运行时限制", async () => {
  const sample = {
    mount_id: "00000000-0000-4000-8000-000000000001",
    runtime_type: "hermes",
    files: { "config.yaml": "token_env: DRAWER_AGENT_TOKEN" },
  };
  const api = baseApi({ exportStewardMount: async () => sample });
  const exported = await logic.exportMountPackage(api, "tk", {
    id: "00000000-0000-4000-8000-000000000001",
    name: "核心客户群管家",
    runtime_type: "hermes",
  });
  assert.equal(exported.filename, "核心客户群管家-hermes-config.json");
  assert.deepEqual(JSON.parse(exported.jsonText), sample);
  assert.deepEqual(exported.fileNames, ["config.yaml"]);
  assert.match(exported.envHint, /安全环境/);
  assert.doesNotMatch(exported.envHint, /DRAWER_AGENT_TOKEN|Agent Token/);
  assert.equal("token" in exported, false);

  await assert.rejects(
    () => logic.exportMountPackage(api, "tk", { id: "m-custom", name: "自定义管家", runtime_type: "custom" }),
    /仅外部 Agent/
  );
  assert.equal(logic.isExportableRuntime("muse"), true);
  assert.equal(logic.isExportableRuntime("custom"), false);
  assert.equal(logic.isExportableRuntime("self_runtime"), false);

  const data = {
    ...logic.emptyStewardData(),
    personas: [persona()],
    tokens: [token()],
    scopes: scopeCatalog,
    drawers: [],
    mounts: [mount({ id: "m-custom", name: "自定义管家", runtime_type: "custom", last_heartbeat_at: null })],
  };
  const html = render(StewardCenterView, viewProps({ data, tab: "roles_mounts" }));
  assert.match(html, /导出配置包/);
  assert.match(html, /仅外部 Agent/);
  assert.doesNotMatch(html, /DRAWER_AGENT_TOKEN|Agent Token|runtime_type/);
  assert.match(html, /从未心跳/);
});

test("键盘操作：Tab 标签支持方向键/Home/End 并正确维护焦点与 aria 状态", () => {
  assert.equal(logic.nextTabForKey("roles_mounts", "ArrowRight"), "bindings");
  assert.equal(logic.nextTabForKey("bindings", "ArrowRight"), "roles_mounts");
  assert.equal(logic.nextTabForKey("roles_mounts", "ArrowLeft"), "bindings");
  assert.equal(logic.nextTabForKey("bindings", "ArrowLeft"), "roles_mounts");
  assert.equal(logic.nextTabForKey("bindings", "Home"), "roles_mounts");
  assert.equal(logic.nextTabForKey("roles_mounts", "End"), "bindings");
  assert.equal(logic.nextTabForKey("roles_mounts", "Tab"), null);

  let changedTo = null;
  const event = {
    key: "ArrowRight",
    prevented: false,
    preventDefault() {
      this.prevented = true;
    },
  };
  const handled = logic.handleTabKeyDown(event, "roles_mounts", (next) => {
    changedTo = next;
  });
  assert.equal(handled, "bindings");
  assert.equal(changedTo, "bindings");
  assert.equal(event.prevented, true);

  const ignoredEvent = { key: "Tab", prevented: false, preventDefault() { this.prevented = true; } };
  assert.equal(logic.handleTabKeyDown(ignoredEvent, "roles_mounts", () => {}), null);
  assert.equal(ignoredEvent.prevented, false);

  const tabsHtml = render(StewardTabs, { tab: "roles_mounts", onTabChange: () => {} });
  assert.match(tabsHtml, /role="tablist"/);
  assert.match(tabsHtml, /role="tab"/);
  assert.match(tabsHtml, /aria-selected="true"/);
  assert.match(tabsHtml, /tabindex="0"/);
  assert.match(tabsHtml, /tabindex="-1"/);
  assert.match(tabsHtml, /群 ↔ 空间白名单矩阵/);
  assert.doesNotMatch(tabsHtml, /运行与投递日志/);

  const pageSource = fs.readFileSync(path.join(srcRoot, "app", "page.tsx"), "utf8");
  const viewSource = fs.readFileSync(path.join(srcRoot, "components", "StewardCenterView.tsx"), "utf8");
  assert.match(pageSource, /StewardCenter/);
  assert.match(viewSource, /管家挂载与通道中心/);
  assert.match(pageSource, /user\.global_role === "super_admin"[\s\S]*StewardCenter/);
});

test("飞书草稿隔离：同外部 ID 的企微群不命中，仅预填本次所选挂载", () => {
  const wecom = binding({
    id: "b-wecom",
    platform: "wecom_group",
    external_chat_id: "oc_shared",
    display_name: "企微同名群",
    bound_drawer_ids_json: ["d-wecom"],
    primary_broadcaster_mount_id: "m-wecom",
    responder_mount_ids_json: ["m-wecom"],
  });
  const editor = logic.feishuBindingEditor({ chat_id: "oc_shared", name: "飞书产品群" }, "m-selected", [wecom]);
  assert.equal(editor.editingId, null);
  assert.deepEqual(editor.draft, {
    platform: "feishu_group",
    external_chat_id: "oc_shared",
    display_name: "飞书产品群",
    bound_drawer_ids_json: [],
    owner_mode: "external_steward",
    primary_broadcaster_mount_id: null,
    responder_mount_ids_json: ["m-selected"],
    max_agent_hops: 2,
    realtime_broadcast_enabled: false,
    allow_ingest_files: false,
    allow_proactive_broadcast: false,
    throttle_window_minutes: 30,
    overflow_policy: "coalesce_digest",
    quiet_hours_json: null,
    urgent_bypass: true,
    enabled: false,
  });
  assert.equal(editor.draft.enabled, false);
  assert.deepEqual(editor.draft.bound_drawer_ids_json, []);
  assert.equal(editor.draft.primary_broadcaster_mount_id, null);
  assert.deepEqual(editor.draft.responder_mount_ids_json, ["m-selected"]);
});

test("飞书草稿隔离：编辑已有飞书群时追加数组不修改原绑定", () => {
  const original = binding();
  const editor = logic.feishuBindingEditor(
    { chat_id: original.external_chat_id, name: original.display_name },
    "m-extra",
    [original]
  );
  assert.equal(editor.editingId, "b-1");
  editor.draft.bound_drawer_ids_json.push("d-extra");
  editor.draft.responder_mount_ids_json.push("m-extra");
  assert.deepEqual(editor.draft.bound_drawer_ids_json, ["d-public", "d-extra"]);
  assert.deepEqual(editor.draft.responder_mount_ids_json, ["m-1", "m-2", "m-extra"]);
  assert.deepEqual(original.bound_drawer_ids_json, ["d-public"]);
  assert.deepEqual(original.responder_mount_ids_json, ["m-1", "m-2"]);
});
