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
const runtimeLogic = require("../channelRuntimeLogic.ts");
const identityLogic = require("../identityLinkLogic.ts");
const stewardLogicModule = require("../stewardCenterLogic.ts");
const apiModule = require("../../lib/api.ts");
const { ChannelRuntimePanel } = require("../ChannelRuntimePanel.tsx");
const { IdentityLinkPanel } = require("../IdentityLinkCard.tsx");
const { StewardCenterView } = require("../StewardCenterView.tsx");
const callbackPageModule = require("../../app/identity/feishu/callback/page.tsx");

function render(Component, props) {
  return renderToStaticMarkup(React.createElement(Component, props));
}

const bindingFixture = (overrides = {}) => ({
  id: "b-1",
  platform: "feishu_group",
  external_chat_id: "oc_group_1",
  external_identity_link_id: null,
  display_name: "产品讨论群",
  bound_drawer_ids_json: ["d-1"],
  owner_mode: "self_runtime",
  primary_broadcaster_mount_id: "m-1",
  responder_mount_ids_json: ["m-1"],
  max_agent_hops: 2,
  realtime_broadcast_enabled: true,
  allow_ingest_files: false,
  allow_proactive_broadcast: true,
  throttle_window_minutes: 30,
  overflow_policy: "coalesce_digest",
  quiet_hours_json: null,
  urgent_bypass: true,
  enabled: true,
  ...overrides,
});

const deliveryFixture = (overrides = {}) => ({
  id: "dl-1",
  binding_id: "b-1",
  mount_id: "m-1",
  platform: "feishu_group",
  external_chat_id: "oc_group_1",
  kind: "broadcast",
  event_id: "ev-1",
  dedupe_key: "ev-1:feishu_group",
  status: "sent",
  summary: "制度库新增《差旅报销规范》v2",
  error: null,
  created_at: "2026-12-18T09:00:00Z",
  delivered_at: "2026-12-18T09:00:03Z",
  ...overrides,
});

const identityLinkFixture = (overrides = {}) => ({
  id: "link-1",
  user_id: "u-1",
  platform: "feishu_dm",
  external_user_id: "ou_1234567890abcdef",
  verified_at: "2026-12-18T10:00:00Z",
  ...overrides,
});

test("投递日志逻辑：类型/状态标签、摘要截断、绑定筛选与统计", () => {
  assert.equal(runtimeLogic.deliveryKindLabel("broadcast"), "实时播报");
  assert.equal(runtimeLogic.deliveryKindLabel("cron"), "定时简报");
  assert.equal(runtimeLogic.deliveryKindLabel("interaction"), "交互回复");
  assert.equal(runtimeLogic.deliveryKindLabel("ingest"), "归档入库");
  assert.equal(runtimeLogic.deliveryKindLabel("unknown-kind"), "unknown-kind");
  assert.equal(runtimeLogic.deliveryStatusLabel("claimed"), "已认领");
  assert.equal(runtimeLogic.deliveryStatusLabel("sent"), "已送达");
  assert.equal(runtimeLogic.deliveryStatusTone("failed"), "red");
  assert.equal(runtimeLogic.deliveryStatusTone("nope"), "gray");

  assert.equal(runtimeLogic.truncateSummary("  a\n\tb   c  "), "a b c");
  assert.equal(runtimeLogic.truncateSummary(""), "");
  assert.equal(runtimeLogic.truncateSummary(null), "");
  assert.equal(runtimeLogic.truncateSummary("x".repeat(125), 120), `${"x".repeat(120)}…`);

  const logs = [
    deliveryFixture({ id: "dl-1", binding_id: "b-1", status: "sent" }),
    deliveryFixture({ id: "dl-2", binding_id: "b-2", status: "failed" }),
    deliveryFixture({ id: "dl-2b", binding_id: "b-2", status: "sent" }),
  ];
  assert.deepEqual(runtimeLogic.filterDeliveries(logs, null).map((item) => item.id), ["dl-1", "dl-2", "dl-2b"]);
  assert.deepEqual(runtimeLogic.filterDeliveries(logs, "b-2").map((item) => item.id), ["dl-2", "dl-2b"]);
  assert.equal(runtimeLogic.deliveryStatsLine(logs), "共 3 条 · 已送达 2 · 失败 1 · 已认领 0 · 已跳过 0");

  const bindings = [bindingFixture(), bindingFixture({ id: "b-2", display_name: "研发群" })];
  assert.equal(runtimeLogic.deliveryBindingName(bindings, "b-2"), "研发群");
  assert.equal(runtimeLogic.deliveryBindingName(bindings, "missing"), "未知/已移除绑定");

  assert.equal(runtimeLogic.runtimeEnabledLabel(null), "未知");
  assert.equal(runtimeLogic.runtimeEnabledTone(null), "gray");
  const disabled = { enabled: false, platforms: ["feishu_group", "email"], active_bindings: 0 };
  assert.equal(runtimeLogic.runtimeEnabledTone(disabled), "gray");
  assert.equal(runtimeLogic.runtimeEnabledLabel(disabled), "总开关已关闭（默认）");
  assert.deepEqual(runtimeLogic.runtimePlatformLabels(disabled), ["飞书群", "企业邮箱"]);
  const enabled = { enabled: true, platforms: ["weixin_dm", "wecom_group"], active_bindings: 2 };
  assert.equal(runtimeLogic.runtimeEnabledTone(enabled), "green");
  assert.equal(runtimeLogic.runtimeEnabledLabel(enabled), "总开关已开启");
  assert.deepEqual(runtimeLogic.runtimePlatformLabels(enabled), ["微信私聊", "企业微信群"]);
  assert.deepEqual(runtimeLogic.runtimePlatformLabels(null), []);

  assert.equal(runtimeLogic.formatDeliveryTime("2026-12-18T09:00:00Z"), "2026-12-18 09:00 UTC");
  assert.equal(runtimeLogic.formatDeliveryTime(null), "—");
  assert.equal(runtimeLogic.formatDeliveryTime(""), "—");
  assert.equal(runtimeLogic.formatDeliveryTime("not-a-date"), "not-a-date");
});

test("投递日志加载：成功、403 无权限与普通失败", async () => {
  const calls = [];
  const apiClient = {
    getChannelRuntimeStatus: async (...args) => {
      calls.push(["status", ...args]);
      return { enabled: false, platforms: ["feishu_group"], active_bindings: 0 };
    },
    listChannelDeliveries: async (...args) => {
      calls.push(["deliveries", ...args]);
      return [deliveryFixture()];
    },
  };
  const outcome = await runtimeLogic.loadChannelRuntimeData(apiClient, "tk");
  assert.equal(outcome.ok, true);
  assert.equal(outcome.forbidden, false);
  assert.equal(outcome.data.status.enabled, false);
  assert.equal(outcome.data.deliveries.length, 1);
  assert.deepEqual(calls[0], ["status", "tk"]);
  assert.deepEqual(calls[1], ["deliveries", "tk", null, 100, {}]);

  const forbiddenOutcome = await runtimeLogic.loadChannelRuntimeData(
    {
      getChannelRuntimeStatus: async () => {
        throw new Error("请求失败 (403)");
      },
      listChannelDeliveries: async () => [deliveryFixture()],
    },
    "tk"
  );
  assert.equal(forbiddenOutcome.ok, false);
  assert.equal(forbiddenOutcome.forbidden, true);
  assert.deepEqual(forbiddenOutcome.data, runtimeLogic.emptyRuntimeData());

  const failedOutcome = await runtimeLogic.loadChannelRuntimeData(
    {
      getChannelRuntimeStatus: async () => ({ enabled: false, platforms: [], active_bindings: 0 }),
      listChannelDeliveries: async () => {
        throw new Error("请求失败 (500)");
      },
    },
    "tk"
  );
  assert.equal(failedOutcome.ok, false);
  assert.equal(failedOutcome.forbidden, false);
  assert.match(failedOutcome.error, /500/);

  const filteredCalls = [];
  const filteredOutcome = await runtimeLogic.loadChannelRuntimeData(
    {
      getChannelRuntimeStatus: async () => ({ enabled: true, platforms: ["feishu_group"], active_bindings: 1 }),
      listChannelDeliveries: async (...args) => {
        filteredCalls.push(args);
        return [deliveryFixture({ binding_id: "b-2" })];
      },
    },
    "tk",
    "b-2",
    { status: "sent", fromDate: "2026-12-18", toDate: "2026-12-18" }
  );
  assert.equal(filteredOutcome.ok, true);
  assert.deepEqual(filteredCalls, [["tk", "b-2", 100, { status: "sent", fromDate: "2026-12-18", toDate: "2026-12-18" }]]);
  assert.equal(filteredOutcome.data.deliveries[0].binding_id, "b-2");

  const statusDenied = await runtimeLogic.loadChannelRuntimeData(
    {
      getChannelRuntimeStatus: async () => {
        throw Object.assign(new Error("访问被拒绝"), { status: 403 });
      },
      listChannelDeliveries: async () => [],
    },
    "tk"
  );
  assert.equal(statusDenied.ok, false);
  assert.equal(statusDenied.forbidden, true);
  assert.match(statusDenied.error, /访问被拒绝/);
});

test("联调契约：api 包装路径/方法/查询参数与后端路由一致，并保留 HTTP 状态码", async () => {
  const { ApiError, api } = apiModule;
  const originalFetch = globalThis.fetch;
  const calls = [];
  const okJson = (payload) => ({
    ok: true,
    status: 200,
    json: async () => payload,
  });
  try {
    let nextResponse = okJson({ enabled: false, platforms: [], active_bindings: 0 });
    globalThis.fetch = async (url, init = {}) => {
      calls.push({ url: String(url), method: init.method || "GET", headers: init.headers, body: init.body });
      return nextResponse;
    };

    nextResponse = okJson({ enabled: true, platforms: ["feishu_group"], active_bindings: 2 });
    const status = await api.getChannelRuntimeStatus("tk");
    assert.equal(status.active_bindings, 2);
    assert.equal(calls[0].url, "/api/v1/stewards/channel-runtime");
    assert.equal(calls[0].method, "GET");
    assert.equal(calls[0].headers.get("Authorization"), "Bearer tk");

    nextResponse = okJson([deliveryFixture()]);
    await api.listChannelDeliveries("tk", null, 100);
    assert.equal(calls[1].url, "/api/v1/stewards/deliveries?limit=100");
    await api.listChannelDeliveries("tk", "b-2", 50, { status: "failed", fromDate: "2026-12-17", toDate: "2026-12-18" });
    assert.equal(calls[2].url, "/api/v1/stewards/deliveries?binding_id=b-2&limit=50&status=failed&from_date=2026-12-17&to_date=2026-12-18");
    await api.listChannelDeliveries("tk");
    assert.equal(calls[3].url, "/api/v1/stewards/deliveries?limit=50");

    nextResponse = okJson([identityLinkFixture()]);
    await api.listMyIdentityLinks("tk");
    assert.equal(calls[4].url, "/api/v1/stewards/identity/links/me");
    assert.equal(calls[4].method, "GET");

    nextResponse = okJson({
      authorize_url: "https://accounts.feishu.cn/open-apis/authen/v1/authorize?state=x",
      expires_at: "2026-12-18T10:10:00Z",
    });
    await api.startFeishuIdentityLink("tk");
    assert.equal(calls[5].url, "/api/v1/stewards/identity/feishu/oauth/start");
    assert.equal(calls[5].method, "POST");

    nextResponse = okJson(identityLinkFixture());
    await api.completeFeishuIdentityLink("tk", { code: "c-1", state: "s-1" });
    assert.equal(calls[6].url, "/api/v1/stewards/identity/feishu/oauth/complete");
    assert.equal(calls[6].method, "POST");
    assert.equal(calls[6].headers.get("Content-Type"), "application/json");
    assert.deepEqual(JSON.parse(calls[6].body), { code: "c-1", state: "s-1" });

    nextResponse = { ok: true, status: 204, json: async () => null };
    const removed = await api.unlinkIdentityLink("tk", "link/1");
    assert.equal(removed, undefined);
    assert.equal(calls[7].url, "/api/v1/stewards/identity/links/link%2F1");
    assert.equal(calls[7].method, "DELETE");

    nextResponse = {
      ok: false,
      status: 403,
      json: async () => ({
        detail: "安全红线：AI 授权开关与系统密钥配置仅允许本人在 Web 页面手动确认操作。",
      }),
    };
    let caught;
    try {
      await api.getChannelRuntimeStatus("tk");
    } catch (err) {
      caught = err;
    }
    assert.ok(caught instanceof ApiError);
    assert.equal(caught.status, 403);
    assert.equal(caught.name, "ApiError");
    assert.match(caught.message, /安全红线/);
    assert.equal(stewardLogicModule.errorStatus(caught), 403);
    assert.equal(stewardLogicModule.isAuthFailure(caught), true);
    const deniedLinks = await identityLogic.loadIdentityLinks(
      {
        listMyIdentityLinks: async () => {
          throw caught;
        },
      },
      "tk"
    );
    assert.equal(deniedLinks.forbidden, true);

    nextResponse = {
      ok: false,
      status: 401,
      json: async () => ({ detail: "登录令牌无效或已过期" }),
    };
    let caught401;
    try {
      await api.listMyIdentityLinks("tk");
    } catch (err) {
      caught401 = err;
    }
    assert.equal(caught401.status, 401);
    const completed401 = await identityLogic.completeFeishuCallback(
      {
        completeFeishuIdentityLink: async () => {
          throw caught401;
        },
      },
      "tk",
      `?code=c&state=${"s".repeat(32)}`
    );
    assert.equal(completed401.ok, false);
    assert.equal(completed401.unauthenticated, true);
    assert.equal(completed401.forbidden, true);
    assert.equal(completed401.error, "登录令牌无效或已过期");

    nextResponse = {
      ok: false,
      status: 500,
      json: async () => {
        throw new Error("non-json");
      },
    };
    let caught500;
    try {
      await api.getChannelRuntimeStatus("tk");
    } catch (err) {
      caught500 = err;
    }
    assert.equal(caught500.status, 500);
    assert.equal(caught500.message, "请求失败 (500)");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("运行与投递日志面板：关闭态、筛选、错误脱敏转义与空状态", () => {
  const bindings = [bindingFixture(), bindingFixture({ id: "b-2", display_name: "研发群" })];
  const mounts = [{ id: "m-1", name: "制度库主播报挂载" }];
  const baseProps = {
    status: { enabled: false, platforms: ["feishu_group", "email"], active_bindings: 0 },
    deliveries: [
      deliveryFixture({
        id: "dl-1",
        summary: "制度库新增《差旅报销规范》v2",
        error: null,
        status: "sent",
      }),
      deliveryFixture({
        id: "dl-2",
        binding_id: "b-2",
        kind: "interaction",
        status: "failed",
        summary: `<img src=x onerror="alert(1)"> 恶意摘要`,
        error: "发送失败：连接超时",
        delivered_at: null,
      }),
    ],
    bindings,
    mounts,
    filterBindingId: null,
    query: { status: "", fromDate: "", toDate: "" },
    loading: false,
    error: null,
    forbidden: false,
    onFilterChange: () => {},
    onQueryChange: () => {},
    onRefresh: () => {},
    onOpenBinding: () => {},
  };

  const html = render(ChannelRuntimePanel, baseProps);
  assert.match(html, /ENABLE_CHANNEL_RUNTIME/);
  assert.match(html, /总开关已关闭（默认）/);
  assert.match(html, /支持的平台/);
  assert.doesNotMatch(html, /已接入通道平台|在线|重推|去授权/);
  assert.match(html, /0 个已启用绑定/);
  assert.equal(html.match(/<th scope="col"/g).length, 6);
  assert.match(html, /事件类型/);
  assert.match(html, /摘要 \/ 原因/);
  assert.match(html, /最近 100 条/);
  assert.doesNotMatch(html, /清除筛选条件/);
  assert.match(html, /飞书群/);
  assert.match(html, /企业邮箱/);
  assert.match(html, /通道运行与投递日志/);
  assert.match(html, /按投递状态筛选/);
  assert.match(html, /投递 UTC 开始日期/);
  assert.match(html, /投递 UTC 结束日期/);
  assert.match(html, /操作/);
  assert.match(html, /详情/);
  assert.match(html, /查看绑定/);
  assert.match(html, /产品讨论群/);
  assert.match(html, /研发群/);
  assert.match(html, /实时播报/);
  assert.match(html, /交互回复/);
  assert.match(html, /已送达/);
  assert.match(html, /失败/);
  assert.match(html, /制度库主播报挂载/);
  assert.match(html, /发送失败：连接超时/);
  assert.match(html, /共 2 条 · 已送达 1 · 失败 1 · 已认领 0 · 已跳过 0/);
  assert.doesNotMatch(html, /<img src=x/);
  assert.match(html, /&lt;img src=x onerror=&quot;alert\(1\)&quot;&gt;/);

  const filteredHtml = render(ChannelRuntimePanel, { ...baseProps, filterBindingId: "b-2" });
  assert.match(filteredHtml, /研发群/);
  assert.doesNotMatch(filteredHtml, /制度库新增《差旅报销规范》v2/);
  assert.match(filteredHtml, /恶意摘要/);
  assert.match(filteredHtml, /共 1 条 · 已送达 0 · 失败 1/);
  assert.match(filteredHtml, /清除筛选条件/);

  const authorized = render(ChannelRuntimePanel, {
    ...baseProps,
    onOpenAuthorization: () => {},
    query: { status: "failed", fromDate: "2026-12-17", toDate: "2026-12-18" },
    deliveries: [deliveryFixture({ status: "failed", binding_id: "deleted" })],
  });
  assert.match(authorized, /去授权/);
  assert.match(authorized, /未知\/已移除绑定/);
  assert.match(authorized, /max="2026-12-18"/);
  assert.match(authorized, /min="2026-12-17"/);
  assert.doesNotMatch(authorized, /查看绑定|重推|送达于/);

  const emptyHtml = render(ChannelRuntimePanel, { ...baseProps, deliveries: [] });
  assert.match(emptyHtml, /暂无通道投递记录/);

  const errorHtml = render(ChannelRuntimePanel, {
    ...baseProps,
    deliveries: [],
    error: "请求失败 (403)",
    forbidden: true,
  });
  assert.match(errorHtml, /role="alert"/);
  assert.match(errorHtml, /请求失败 \(403\)/);
  assert.match(errorHtml, /具备通道管理权限/);
  assert.doesNotMatch(errorHtml, /暂无通道投递记录/);

  const enabledHtml = render(ChannelRuntimePanel, {
    ...baseProps,
    status: { enabled: true, platforms: ["weixin_dm"], active_bindings: 3 },
    deliveries: [],
  });
  assert.match(enabledHtml, /总开关已开启/);
  assert.match(enabledHtml, /微信私聊/);
  assert.match(enabledHtml, /3/);

  const filteredEmptyHtml = render(ChannelRuntimePanel, {
    ...baseProps,
    deliveries: [],
    filterBindingId: "b-2",
  });
  assert.match(filteredEmptyHtml, /当前筛选条件下暂无投递记录/);
  assert.match(filteredEmptyHtml, /清除筛选条件/);
  assert.doesNotMatch(filteredEmptyHtml, /暂无通道投递记录（总开关关闭/);

  const missingFilterHtml = render(ChannelRuntimePanel, {
    ...baseProps,
    deliveries: [],
    filterBindingId: "b-missing",
  });
  assert.match(missingFilterHtml, /未知\/已移除绑定/);
  assert.match(missingFilterHtml, /value="b-missing"/);

  const loadingHtml = render(ChannelRuntimePanel, {
    ...baseProps,
    status: null,
    deliveries: [],
    loading: true,
  });
  assert.match(loadingHtml, /aria-busy="true"/);
  assert.match(loadingHtml, /ui-skeleton/);
  assert.doesNotMatch(loadingHtml, /暂无通道投递记录/);

  const statusErrorHtml = render(ChannelRuntimePanel, {
    ...baseProps,
    status: null,
    deliveries: [],
    error: "请求失败 (502)",
  });
  assert.match(statusErrorHtml, /运行状态暂不可用/);
  assert.match(statusErrorHtml, /role="alert"/);
  assert.match(statusErrorHtml, /请求失败 \(502\)/);
  assert.doesNotMatch(statusErrorHtml, /暂无通道投递记录/);
});

test("StewardCenterView：runtime 分区渲染运行面板插槽", () => {
  const stewardLogic = require("../stewardCenterLogic.ts");
  const props = {
    data: stewardLogic.emptyStewardData(),
    tab: "runtime",
    onTabChange: () => {},
    busy: null,
    onRefresh: () => {},
    personaDraft: stewardLogic.createDefaultPersonaDraft(),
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
    lastExport: null,
    runtimePanel: React.createElement("p", null, "运行面板插槽内容"),
  };
  const viewHtml = render(StewardCenterView, props);
  assert.match(viewHtml, /id="steward-panel-runtime"/);
  assert.match(viewHtml, /aria-labelledby="steward-tab-runtime"/);
  assert.match(viewHtml, /role="tab"/);
  assert.match(viewHtml, /运行面板插槽内容/);
  assert.doesNotMatch(viewHtml, /id="steward-tab-runtime"/);

  const standalone = render(StewardCenterView, { ...props, runtimeOnly: true });
  assert.match(standalone, /运行面板插槽内容/);
  assert.doesNotMatch(standalone, /管家挂载与通道中心|role="tab|steward-tab-runtime/);

  const centerSource = fs.readFileSync(path.join(srcRoot, "components", "StewardCenter.tsx"), "utf8");
  assert.match(centerSource, /loadChannelRuntimeData\(api, token, bindingId, filters\)/);
  assert.match(centerSource, /loadRuntime\(deliveryFilter\)/);
  assert.match(centerSource, /handleDeliveryFilterChange/);
  assert.match(centerSource, /onFilterChange=\{handleDeliveryFilterChange\}/);
  assert.match(centerSource, /runtimeRequestRef/);
  assert.match(centerSource, /runtimeOnly=\{initialTab === "runtime"\}/);
});

test("身份绑定逻辑：外部 ID 脱敏、回调参数校验与授权地址域名白名单", () => {
  assert.equal(identityLogic.maskExternalId("ou_123"), "ou_123");
  assert.equal(identityLogic.maskExternalId("  "), "");
  assert.equal(identityLogic.maskExternalId("ou_1234567890abcdef"), "ou_123…cdef");
  assert.equal(identityLogic.formatVerifiedAt(null), "未验证（不可用于私聊鉴权）");
  assert.match(identityLogic.formatVerifiedAt("2026-12-18T10:00:00Z"), /^已验证 · \d{4}-\d{2}-\d{2} \d{2}:\d{2}$/);
  assert.equal(identityLogic.identityPlatformLabel("feishu_dm"), "飞书私聊");
  assert.equal(identityLogic.FEISHU_CALLBACK_PATH, "/identity/feishu/callback");

  const validState = "s".repeat(32);
  assert.deepEqual(identityLogic.parseCallbackParams(`?code=code-1&state=${validState}`), {
    ok: true,
    code: "code-1",
    state: validState,
  });
  assert.equal(identityLogic.parseCallbackParams(`code=code-1&state=${validState}`).ok, true);
  assert.equal(identityLogic.parseCallbackParams("?state=" + validState).ok, false);
  assert.equal(identityLogic.parseCallbackParams("?code=code-1").ok, false);
  assert.equal(identityLogic.parseCallbackParams("?code=code-1&code=code-2&state=" + validState).ok, false);
  assert.equal(identityLogic.parseCallbackParams(`?code=${"c".repeat(513)}&state=${validState}`).ok, false);
  assert.equal(identityLogic.parseCallbackParams("?code=code-1&state=short").ok, false);
  assert.match(
    identityLogic.parseCallbackParams("?error=access_denied").error,
    /取消或失败/
  );

  assert.equal(
    identityLogic.isFeishuAuthorizeUrl("https://accounts.feishu.cn/open-apis/authen/v1/authorize?client_id=x"),
    true
  );
  assert.equal(identityLogic.isFeishuAuthorizeUrl("https://open.feishu.cn/open-apis/authen/v1/authorize"), true);
  assert.equal(identityLogic.isFeishuAuthorizeUrl("http://accounts.feishu.cn/open-apis/authen/v1/authorize"), false);
  assert.equal(identityLogic.isFeishuAuthorizeUrl("https://evil.example.com/open-apis/authen/v1/authorize"), false);
  assert.equal(identityLogic.isFeishuAuthorizeUrl("https://accounts.feishu.cn.evil.com/authorize"), false);
  assert.equal(identityLogic.isFeishuAuthorizeUrl("not a url"), false);

  const verified = identityLinkFixture();
  const unverified = identityLinkFixture({ id: "link-2", verified_at: null });
  const weixin = identityLinkFixture({ id: "link-3", platform: "weixin_dm" });
  assert.equal(identityLogic.connectedFeishuLink([unverified, weixin, verified])?.id, "link-1");
  assert.equal(identityLogic.connectedFeishuLink([unverified, weixin]), null);
});

test("身份绑定流程：加载、发起连接、回调完成、解除与失败分支", async () => {
  const makeApi = (overrides = {}) => {
    const calls = [];
    const apiClient = {
      listMyIdentityLinks: async (...args) => {
        calls.push(["list", ...args]);
        return [identityLinkFixture()];
      },
      startFeishuIdentityLink: async (...args) => {
        calls.push(["start", ...args]);
        return {
          authorize_url: "https://accounts.feishu.cn/open-apis/authen/v1/authorize?client_id=cli_x&state=abc",
          expires_at: "2026-12-18T10:10:00Z",
        };
      },
      completeFeishuIdentityLink: async (...args) => {
        calls.push(["complete", ...args]);
        return identityLinkFixture();
      },
      unlinkIdentityLink: async (...args) => {
        calls.push(["unlink", ...args]);
        return undefined;
      },
      ...overrides,
    };
    return { apiClient, calls };
  };

  const okApi = makeApi();
  const loaded = await identityLogic.loadIdentityLinks(okApi.apiClient, "tk");
  assert.equal(loaded.ok, true);
  assert.equal(loaded.links.length, 1);
  const forbidden = await identityLogic.loadIdentityLinks(
    makeApi({
      listMyIdentityLinks: async () => {
        throw new Error("请求失败 (403)");
      },
    }).apiClient,
    "tk"
  );
  assert.equal(forbidden.ok, false);
  assert.equal(forbidden.forbidden, true);
  assert.deepEqual(forbidden.links, []);

  const started = await identityLogic.startFeishuConnect(okApi.apiClient, "tk");
  assert.equal(started.ok, true);
  assert.match(started.authorizeUrl, /^https:\/\/accounts\.feishu\.cn\//);
  assert.equal(started.expiresAt, "2026-12-18T10:10:00Z");

  const untrusted = await identityLogic.startFeishuConnect(
    makeApi({
      startFeishuIdentityLink: async () => ({
        authorize_url: "https://evil.example.com/authorize",
        expires_at: "2026-12-18T10:10:00Z",
      }),
    }).apiClient,
    "tk"
  );
  assert.equal(untrusted.ok, false);
  assert.equal(untrusted.authorizeUrl, null);
  assert.match(untrusted.error, /受信任域名/);

  const startFailed = await identityLogic.startFeishuConnect(
    makeApi({
      startFeishuIdentityLink: async () => {
        throw new Error("飞书 OAuth 未配置");
      },
    }).apiClient,
    "tk"
  );
  assert.equal(startFailed.ok, false);
  assert.equal(startFailed.error, "飞书 OAuth 未配置");

  const noTokenApi = makeApi();
  const unauth = await identityLogic.completeFeishuCallback(noTokenApi.apiClient, "", "?code=c&state=" + "s".repeat(32));
  assert.equal(unauth.ok, false);
  assert.equal(unauth.unauthenticated, true);
  assert.equal(noTokenApi.calls.length, 0);

  const badParamsApi = makeApi();
  const badParams = await identityLogic.completeFeishuCallback(badParamsApi.apiClient, "tk", "?code=c");
  assert.equal(badParams.ok, false);
  assert.equal(badParams.unauthenticated, false);
  assert.equal(badParamsApi.calls.length, 0);

  const completeApi = makeApi();
  const completed = await identityLogic.completeFeishuCallback(
    completeApi.apiClient,
    "tk",
    "?code=one-time-code&state=" + "s".repeat(32)
  );
  assert.equal(completed.ok, true);
  assert.equal(completed.link.id, "link-1");
  assert.deepEqual(completeApi.calls[0], [
    "complete",
    "tk",
    { code: "one-time-code", state: "s".repeat(32) },
  ]);

  const conflict = await identityLogic.completeFeishuCallback(
    makeApi({
      completeFeishuIdentityLink: async () => {
        throw new Error("该飞书身份已绑定其他员工");
      },
    }).apiClient,
    "tk",
    "?code=c&state=" + "s".repeat(32)
  );
  assert.equal(conflict.ok, false);
  assert.equal(conflict.unauthenticated, false);
  assert.match(conflict.error, /已绑定其他员工/);

  const expired = await identityLogic.completeFeishuCallback(
    makeApi({
      completeFeishuIdentityLink: async () => {
        throw new Error("请求失败 (403)");
      },
    }).apiClient,
    "tk",
    "?code=c&state=" + "s".repeat(32)
  );
  assert.equal(expired.ok, false);
  assert.equal(expired.unauthenticated, true);

  const unlinkApi = makeApi();
  const unlinked = await identityLogic.unlinkIdentity(unlinkApi.apiClient, "tk", "link-1");
  assert.equal(unlinked.ok, true);
  assert.equal(unlinked.forbidden, false);
  assert.deepEqual(unlinkApi.calls[0], ["unlink", "tk", "link-1"]);
  const unlinkFailed = await identityLogic.unlinkIdentity(
    makeApi({
      unlinkIdentityLink: async () => {
        throw new Error("请求失败 (404)");
      },
    }).apiClient,
    "tk",
    "missing"
  );
  assert.equal(unlinkFailed.ok, false);
  assert.match(unlinkFailed.error, /404/);

  const unlinkForbidden = await identityLogic.unlinkIdentity(
    makeApi({
      unlinkIdentityLink: async () => {
        throw Object.assign(new Error("访问被拒绝"), { status: 403 });
      },
    }).apiClient,
    "tk",
    "link-1"
  );
  assert.equal(unlinkForbidden.ok, false);
  assert.equal(unlinkForbidden.forbidden, true);

  const statusForbidden = await identityLogic.loadIdentityLinks(
    makeApi({
      listMyIdentityLinks: async () => {
        throw Object.assign(new Error("访问被拒绝"), { status: 401 });
      },
    }).apiClient,
    "tk"
  );
  assert.equal(statusForbidden.ok, false);
  assert.equal(statusForbidden.forbidden, true);
  assert.deepEqual(statusForbidden.links, []);

  const startForbidden = await identityLogic.startFeishuConnect(
    makeApi({
      startFeishuIdentityLink: async () => {
        throw Object.assign(new Error("安全红线：仅允许本人在 Web 页面手动确认操作"), {
          status: 403,
        });
      },
    }).apiClient,
    "tk"
  );
  assert.equal(startForbidden.ok, false);
  assert.equal(startForbidden.forbidden, true);
  assert.equal(startForbidden.authorizeUrl, null);

  const expired401 = await identityLogic.completeFeishuCallback(
    makeApi({
      completeFeishuIdentityLink: async () => {
        throw Object.assign(new Error("登录令牌无效或已过期"), { status: 401 });
      },
    }).apiClient,
    "tk",
    "?code=c&state=" + "s".repeat(32)
  );
  assert.equal(expired401.ok, false);
  assert.equal(expired401.unauthenticated, true);
  assert.equal(expired401.error, "登录令牌无效或已过期");
});

test("身份绑定卡片与回调页：脱敏展示、未登录/错误态与源码红线", () => {
  const panelProps = {
    oauthEnabled: true,
    links: [],
    loading: false,
    error: null,
    busy: null,
    onStart: () => {},
    onRefresh: () => {},
    onRequestUnlink: () => {},
  };
  const emptyHtml = render(IdentityLinkPanel, panelProps);
  assert.match(emptyHtml, /我的通道身份绑定/);
  assert.match(emptyHtml, /一键连接我的飞书/);
  assert.match(emptyHtml, /尚未绑定任何外部身份/);
  assert.match(emptyHtml, /\/identity\/feishu\/callback/);

  const linksHtml = render(IdentityLinkPanel, {
    ...panelProps,
    links: [
      identityLinkFixture(),
      identityLinkFixture({ id: "link-2", external_user_id: "ou_999999999999999999", verified_at: null }),
    ],
  });
  assert.match(linksHtml, /飞书私聊/);
  assert.match(linksHtml, /ou_123…cdef/);
  assert.match(linksHtml, /ou_999…9999/);
  assert.doesNotMatch(linksHtml, /ou_1234567890abcdef/);
  assert.match(linksHtml, /已验证/);
  assert.match(linksHtml, /未验证（不可用于私聊鉴权）/);
  assert.match(linksHtml, /解除绑定/);

  const errorHtml = render(IdentityLinkPanel, { ...panelProps, error: "请求失败 (403)" });
  assert.match(errorHtml, /role="alert"/);
  assert.match(errorHtml, /请求失败 \(403\)/);
  assert.doesNotMatch(errorHtml, /尚未绑定任何外部身份/);

  const loadingPanelHtml = render(IdentityLinkPanel, { ...panelProps, loading: true });
  assert.match(loadingPanelHtml, /ui-skeleton/);
  assert.doesNotMatch(loadingPanelHtml, /尚未绑定任何外部身份/);

  const forbiddenHtml = render(IdentityLinkPanel, {
    ...panelProps,
    error: "安全红线：AI 授权开关与系统密钥配置仅允许本人在 Web 页面手动确认操作。",
    forbidden: true,
  });
  assert.match(forbiddenHtml, /权限不足/);
  assert.match(forbiddenHtml, /AI Agent 凭证无权修改/);
  assert.match(forbiddenHtml, /disabled=""[^>]*title="当前登录会话无权管理身份绑定/);
  assert.doesNotMatch(forbiddenHtml, /尚未绑定任何外部身份/);

  const callbackHtml = render(callbackPageModule.default, {});
  assert.match(callbackHtml, /正在校验飞书授权并绑定身份/);
  assert.match(callbackHtml, /不会展示或保存授权码/);

  const callbackSource = fs.readFileSync(
    path.join(srcRoot, "app", "identity", "feishu", "callback", "page.tsx"),
    "utf8"
  );
  assert.match(callbackSource, /dh_jwt/);
  assert.match(callbackSource, /completeFeishuCallback\(api, token, search\)/);
  assert.equal((callbackSource.match(/completeFeishuCallback\(api, token, search\)/g) || []).length, 1);
  assert.match(callbackSource, /outcomeRef\.current/);
  assert.match(callbackSource, /searchRef\.current/);
  assert.match(callbackSource, /history\.replaceState/);
  assert.match(callbackSource, /返回工作台/);
  assert.doesNotMatch(callbackSource, /localStorage\.setItem/);
  assert.doesNotMatch(callbackSource, /console\.log/);

  const cardSource = fs.readFileSync(path.join(srcRoot, "components", "IdentityLinkCard.tsx"), "utf8");
  assert.match(cardSource, /forbidden=\{forbidden\}/);
  assert.match(cardSource, /if \(outcome\.forbidden\) setLinks\(\[\]\)/);

  const agentsSource = fs.readFileSync(path.join(srcRoot, "components", "AgentsConsole.tsx"), "utf8");
  assert.match(agentsSource, /IdentityLinkCard/);
  assert.match(agentsSource, /<IdentityLinkCard token=\{token\} \/>/);
});

test("未开通飞书私聊时保留解绑和刷新，隐藏授权入口与技术提示", async () => {
  const offline = render(IdentityLinkPanel, {
    links: [identityLinkFixture()], loading: false, error: null, busy: null, oauthEnabled: false,
  });
  assert.match(offline, /未配 OAuth/);
  assert.match(offline, /解除绑定/);
  assert.match(offline, /刷新/);
  assert.doesNotMatch(offline, /一键连接我的飞书|回调地址|role="alert"/);
  const result = await identityLogic.startFeishuConnect({
    async startFeishuIdentityLink() { throw new apiModule.ApiError(503, "unavailable"); }
  }, "test");
  assert.equal(result.unavailable, true);
  assert.equal(result.error, null);
  assert.equal(result.authorizeUrl, null);
});

test("能力与预设通过同源接口读取，凭据只在请求头", async () => {
  const previous = globalThis.fetch;
  const paths = [];
  try {
    globalThis.fetch = async (path, init) => {
      paths.push(path);
      assert.equal(init.headers.get("Authorization"), "Bearer test");
      return Response.json(paths.length === 1 ? { feishu_oauth_enabled: false } : []);
    };
    assert.equal((await apiModule.api.systemCapabilities("test")).feishu_oauth_enabled, false);
    assert.deepEqual(await apiModule.api.modelPresets("test"), []);
    assert.deepEqual(paths, ["/api/v1/system/capabilities", "/api/v1/admin/models/presets"]);
  } finally {
    globalThis.fetch = previous;
  }
});

test("模型预设按用途填表，自定义不带占位地址，私有合规须管理员确认", () => {
  const { presetFields } = require("../modelPresetLogic.ts");
  const preset = { id: "deepseek", name: "测试服务", model_id: "chat", api_protocol: "openai_chat", base_url: "https://example.invalid/v1" };
  const text = presetFields(preset);
  assert.equal(text.slot, "text_llm");
  assert.equal(text.supportsVision, false);
  assert.equal(text.modelId, "chat");
  assert.equal(text.baseUrl, preset.base_url);
  const vision = presetFields({ ...preset, id: "qwen_vl" });
  assert.equal(vision.slot, "vision_vlm");
  assert.equal(vision.supportsVision, true);
  const custom = presetFields({ ...preset, id: "custom_openai" });
  assert.equal(custom.baseUrl, "");
  assert.equal(custom.modelId, "");
  for (const f of [text, vision, custom, presetFields({ ...preset, id: "ollama" })]) {
    assert.equal(f.apiKey, "");
    assert.equal(f.isLocalPrivate, false);
  }
});

test("模型配置先选服务，再填密钥，隐藏高级字段", () => {
  const { ModelsAdminPanel } = require("../ModelsAdminPanel.tsx");
  const { ToastProvider } = require("../ui.tsx");
  const html = render(ToastProvider, { children: React.createElement(ModelsAdminPanel, {token: "fixture"}) });
  assert.match(html, /选择模型服务/);
  assert.match(html, /<details[^>]*><summary[^>]*>高级设置/);
  assert.doesNotMatch(html, /能力槽位|sk-xxx|deepseek-chat/);
});

test("服务标识和后端保持一致，防止误覆盖同名模型", () => {
  const { providerKey } = require("../modelPresetLogic.ts");
  assert.equal(providerKey("  team chat  "), "custom_team_chat");
  assert.equal(providerKey("custom_team_chat"), "custom_team_chat");
});

test("首次配置默认收起高级字段，接口地址直接可见且预设暂不可用时仍可手填", () => {
  const { ModelsAdminPanel } = require("../ModelsAdminPanel.tsx");
  const { ToastProvider } = require("../ui.tsx");
  const html = render(ToastProvider, { children: React.createElement(ModelsAdminPanel, {token: "fixture"}) });
  assert.doesNotMatch(html, /<details[^>]* open/);
  assert.match(html, /option value="custom_openai"/);
  assert.match(html, /测试连通并设为默认/);
  assert.ok(html.indexOf("接口地址 Base URL") > -1 && html.indexOf("接口地址 Base URL") < html.indexOf("<details"),
    "接口地址 Base URL 必须直接展示在主表单中，不得藏在折叠的高级设置里");
  const src = fs.readFileSync(path.join(srcRoot, "components", "ModelsAdminPanel.tsx"), "utf8");
  assert.match(src, /const resolvedProvider = provider\.trim\(\) \|\| modelId\.trim\(\);/);
  assert.match(src, /const incomplete = inputMode === "form" && \(!baseUrl\.trim\(\) \|\| !modelId\.trim\(\)\);/);
});
