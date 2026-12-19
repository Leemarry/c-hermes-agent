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
const logic = require("../notificationCenterLogic.ts");
const { NotificationPreferencesPanel } = require("../NotificationPreferencesCard.tsx");
const apiModule = require("../../lib/api.ts");

function render(Component, props) {
  return renderToStaticMarkup(React.createElement(Component, props));
}

const drawerFixture = (overrides = {}) => ({
  id: "d-personal",
  name: "张三的个人抽屉",
  drawer_type: "personal",
  ...overrides,
});

const subscriptionFixture = (overrides = {}) => ({
  id: "sub-1",
  drawer_id: "d-personal",
  drawer_name: "张三的个人抽屉",
  collection_id: null,
  keywords_json: ["合同", "报价"],
  urgency_threshold: "normal",
  channels_json: ["sse"],
  digest_cron: "0 9 * * 1-5",
  is_enabled: true,
  ...overrides,
});

const endpointFixture = (overrides = {}) => ({
  id: "ep-1",
  channel_type: "webhook",
  target_config_json: { url: "https://hooks.example.com/secret-path?token=abc123" },
  is_enabled: true,
  ...overrides,
});

test("Cron 校验、关键字规范化与订阅草稿校验/请求体构造", () => {
  for (const expr of ["0 9 * * 1-5", "*/15 8-18 * * *", "0 9 1,15 * *", "30 8 * * 0", "0 9 * * 7", "5,35 9-17/2 1-10 * *"]) {
    assert.equal(logic.isValidCronExpression(expr), true, expr);
  }
  for (const expr of ["", "* * * *", "* * * * * *", "60 9 * * *", "0 24 * * *", "0 9 0 * *", "0 9 * 13 *", "0 9 * * 8", "*/0 * * * *", "0 9 L * *", "a b c d e", "0 9 * * 1,"]) {
    assert.equal(logic.isValidCronExpression(expr), false, expr);
  }

  assert.deepEqual(logic.normalizeKeywords(" 合同 ，合同, 报价、\n 制度 ; , "), ["合同", "报价", "制度"]);
  assert.deepEqual(logic.splitKeywords("a，b,c"), ["a", "b", "c"]);
  assert.deepEqual(logic.normalizeKeywords(["", " x ", "x", "y"]), ["x", "y"]);
  assert.equal(logic.validateKeywords(""), null);
  assert.equal(logic.validateKeywords(["x".repeat(65)]), "单个订阅关键字不能超过 64 个字符");
  assert.equal(logic.validateKeywords(Array.from({ length: 21 }, (_, i) => `k${i}`)), "订阅关键字最多 20 个");
  assert.equal(logic.validateKeywords(Array.from({ length: 21 }, () => "same")), null);

  const draft = logic.createDefaultSubscriptionDraft();
  assert.deepEqual(draft, { drawerId: "", keywordsText: "", digestCron: "" });
  assert.equal(logic.validateSubscriptionDraft(draft).ok, true);
  assert.deepEqual(logic.buildSubscriptionPayload(draft), {
    drawer_id: null,
    keywords_json: [],
    urgency_threshold: "normal",
    channels_json: ["sse"],
    digest_cron: null,
  });

  const filled = { drawerId: "d-personal", keywordsText: " 合同, 报价, 合同 ", digestCron: " 0 9 * * 1-5 " };
  assert.equal(logic.validateSubscriptionDraft(filled).ok, true);
  assert.deepEqual(logic.buildSubscriptionPayload(filled), {
    drawer_id: "d-personal",
    keywords_json: ["合同", "报价"],
    urgency_threshold: "normal",
    channels_json: ["sse"],
    digest_cron: "0 9 * * 1-5",
  });

  const badCron = logic.validateSubscriptionDraft({ ...draft, digestCron: "99 9 * * *" });
  assert.equal(badCron.ok, false);
  assert.match(badCron.error, /五段格式/);
  const badKeywords = logic.validateSubscriptionDraft({ ...draft, keywordsText: "x".repeat(65) });
  assert.equal(badKeywords.ok, false);
  assert.match(badKeywords.error, /64/);
});

test("端点摘要、订阅展示与投递状态中文化且绝不回显密钥", () => {
  assert.equal(logic.endpointChannelLabel("webhook"), "自定义 Webhook");
  assert.equal(logic.endpointChannelLabel("feishu_bot"), "飞书机器人");
  assert.equal(logic.endpointChannelLabel("email"), "企业邮箱");
  assert.equal(logic.maskEndpointUrl("https://hooks.example.com/secret-path?token=abc123"), "https://hooks.example.com/***");
  assert.equal(logic.maskEndpointUrl("not-a-url"), "***");
  assert.equal(logic.maskEndpointUrl(""), "***");

  const webhookSummary = logic.endpointSummary({
    ...endpointFixture(),
    target_config_json: {
      url: "https://hooks.example.com/secret-path?token=abc123",
      secret: "topsecret",
      password: "pw-value",
      custom_token: "tok-value",
    },
  });
  assert.match(webhookSummary, /自定义 Webhook/);
  assert.match(webhookSummary, /https:\/\/hooks\.example\.com\/\*\*\*/);
  for (const secret of ["secret-path", "abc123", "topsecret", "pw-value", "tok-value"]) {
    assert.equal(webhookSummary.includes(secret), false, secret);
  }

  const feishuSummary = logic.endpointSummary({
    id: "ep-2",
    channel_type: "feishu_bot",
    target_config_json: { webhook_url: "https://open.feishu.cn/open-apis/bot/v2/hook/hidden-token" },
    is_enabled: true,
  });
  assert.match(feishuSummary, /飞书机器人/);
  assert.equal(feishuSummary.includes("hidden-token"), false);
  assert.equal(feishuSummary.includes("open-apis"), false);

  const emailSummary = logic.endpointSummary({
    id: "ep-3",
    channel_type: "email",
    target_config_json: { smtp_host: "smtp.company.local", smtp_port: 587, to_email: "zhangsan@company.local", password: "mail-secret" },
    is_enabled: true,
  });
  assert.match(emailSummary, /企业邮箱/);
  assert.match(emailSummary, /smtp\.company\.local:587/);
  assert.match(emailSummary, /z\*\*\*@company\.local/);
  assert.equal(emailSummary.includes("zhangsan@"), false);
  assert.equal(emailSummary.includes("mail-secret"), false);
  assert.equal(logic.endpointSummary({ id: "ep-4", channel_type: "unknown", target_config_json: {}, is_enabled: true }), "unknown");

  assert.equal(logic.deliveryStatusLabel("pending"), "待发送");
  assert.equal(logic.deliveryStatusLabel("queued"), "排队中");
  assert.equal(logic.deliveryStatusLabel("delivered"), "已送达");
  assert.equal(logic.deliveryStatusLabel("failed"), "发送失败");
  assert.equal(logic.deliveryStatusLabel("skipped"), "已跳过");
  assert.equal(logic.deliveryStatusLabel("mystery"), "mystery");
  assert.equal(logic.deliveryStatusTone("delivered"), "green");
  assert.equal(logic.deliveryStatusTone("failed"), "red");
  assert.equal(logic.deliveryStatusTone("queued"), "blue");
  assert.equal(logic.deliveryStatusTone("pending"), "amber");
  assert.equal(logic.deliveryStatusTone("mystery"), "gray");

  assert.equal(logic.notificationChannelLabel("sse"), "站内 SSE");
  assert.equal(logic.notificationChannelLabel("feishu_bot"), "飞书机器人");
  assert.equal(logic.subscriptionScopeLabel(subscriptionFixture()), "张三的个人抽屉");
  assert.equal(logic.subscriptionScopeLabel(subscriptionFixture({ drawer_name: null, drawer_id: "abcdef1234567890" })), "抽屉 abcdef12…");
  assert.equal(logic.subscriptionScopeLabel(subscriptionFixture({ drawer_name: null, drawer_id: null })), "全部我有权访问的抽屉");
  assert.equal(logic.subscriptionKeywordsLabel([]), "不限关键字");
  assert.equal(logic.subscriptionKeywordsLabel(["合同", "报价"]), "合同、报价");
  assert.equal(logic.subscriptionChannelsLabel(["sse", "email"]), "站内 SSE、邮箱");
  assert.equal(logic.subscriptionCronLabel(null), "未设置定时（仅手动/实时）");
  assert.equal(logic.subscriptionCronLabel("0 9 * * 1-5"), "定时 0 9 * * 1-5（上海时间）");
});

test("通知偏好加载与新建/删除：成功、403 无权限与校验短路", async () => {
  const calls = [];
  const apiClient = {
    listSubscriptions: async (...args) => {
      calls.push(["subs", ...args]);
      return [subscriptionFixture()];
    },
    listDrawers: async (...args) => {
      calls.push(["drawers", ...args]);
      return { accessible: [drawerFixture()] };
    },
    createSubscription: async (...args) => {
      calls.push(["create", ...args]);
      return { id: "sub-new" };
    },
    deleteSubscription: async (...args) => {
      calls.push(["delete", ...args]);
    },
  };

  const loaded = await logic.loadNotificationPreferences(apiClient, "tk");
  assert.equal(loaded.ok, true);
  assert.equal(loaded.forbidden, false);
  assert.equal(loaded.subscriptions.length, 1);
  assert.equal(loaded.drawers.length, 1);
  assert.deepEqual(calls[0], ["subs", "tk"]);
  assert.deepEqual(calls[1], ["drawers", "tk"]);

  const created = await logic.createNotificationSubscription(apiClient, "tk", {
    drawerId: "d-personal",
    keywordsText: "合同, 报价",
    digestCron: "0 9 * * 1-5",
  });
  assert.equal(created.ok, true);
  assert.equal(calls[2][0], "create");
  assert.deepEqual(calls[2][2], {
    drawer_id: "d-personal",
    keywords_json: ["合同", "报价"],
    urgency_threshold: "normal",
    channels_json: ["sse"],
    digest_cron: "0 9 * * 1-5",
  });

  const callCountBeforeInvalid = calls.length;
  const invalid = await logic.createNotificationSubscription(apiClient, "tk", {
    drawerId: "",
    keywordsText: "",
    digestCron: "bad cron",
  });
  assert.equal(invalid.ok, false);
  assert.match(invalid.error, /五段格式/);
  assert.equal(calls.length, callCountBeforeInvalid);

  const removed = await logic.removeNotificationSubscription(apiClient, "tk", "sub-1");
  assert.equal(removed.ok, true);
  assert.deepEqual(calls[calls.length - 1], ["delete", "tk", "sub-1"]);

  const forbiddenLoad = await logic.loadNotificationPreferences(
    {
      listSubscriptions: async () => {
        throw Object.assign(new Error("安全红线：仅允许本人在 Web 页面操作"), { status: 403 });
      },
      listDrawers: async () => ({ accessible: [] }),
      createSubscription: async () => ({ id: "x" }),
      deleteSubscription: async () => {},
    },
    "tk"
  );
  assert.equal(forbiddenLoad.ok, false);
  assert.equal(forbiddenLoad.forbidden, true);
  assert.deepEqual(forbiddenLoad.subscriptions, []);
  assert.deepEqual(forbiddenLoad.drawers, []);

  const failedCreate = await logic.createNotificationSubscription(
    {
      ...apiClient,
      createSubscription: async () => {
        throw Object.assign(new Error("请求失败 (400)"), { status: 400 });
      },
    },
    "tk",
    logic.createDefaultSubscriptionDraft()
  );
  assert.equal(failedCreate.ok, false);
  assert.equal(failedCreate.forbidden, false);
  assert.equal(failedCreate.error, "请求失败 (400)");

  const forbiddenDelete = await logic.removeNotificationSubscription(
    {
      ...apiClient,
      deleteSubscription: async () => {
        throw Object.assign(new Error("需要登录"), { status: 401 });
      },
    },
    "tk",
    "sub-1"
  );
  assert.equal(forbiddenDelete.ok, false);
  assert.equal(forbiddenDelete.forbidden, true);
});

test("通知偏好组件渲染：空态、列表、错误、加载、无权限与回调", () => {
  let changed = null;
  let submitted = 0;
  let refreshed = 0;
  let deleted = null;
  const props = {
    subscriptions: [],
    drawers: [drawerFixture()],
    loading: false,
    error: null,
    busy: null,
    forbidden: false,
    draft: logic.createDefaultSubscriptionDraft(),
    onDraftChange: (next) => {
      changed = next;
    },
    onSubmit: () => {
      submitted += 1;
    },
    onRefresh: () => {
      refreshed += 1;
    },
    onDelete: (id) => {
      deleted = id;
    },
  };

  const emptyHtml = render(NotificationPreferencesPanel, props);
  assert.match(emptyHtml, /我的通知订阅与定时简报/);
  assert.match(emptyHtml, /全部我有权访问的抽屉/);
  assert.match(emptyHtml, /张三的个人抽屉/);
  assert.match(emptyHtml, /尚未配置个人通知订阅/);
  assert.match(emptyHtml, /Cron 为五段格式/);

  const listHtml = render(NotificationPreferencesPanel, {
    ...props,
    subscriptions: [subscriptionFixture(), subscriptionFixture({ id: "sub-2", drawer_id: null, drawer_name: null, digest_cron: null, keywords_json: [], channels_json: ["sse", "webhook"] })],
    draft: { drawerId: "d-personal", keywordsText: "合同, 报价", digestCron: "0 9 * * 1-5" },
  });
  assert.match(listHtml, /张三的个人抽屉/);
  assert.match(listHtml, /合同、报价/);
  assert.match(listHtml, /定时 0 9 \* \* 1-5（上海时间）/);
  assert.match(listHtml, /全部我有权访问的抽屉/);
  assert.match(listHtml, /不限关键字/);
  assert.match(listHtml, /站内 SSE、Webhook/);
  assert.match(listHtml, /未设置定时（仅手动\/实时）/);
  assert.doesNotMatch(listHtml, /尚未配置个人通知订阅/);

  const errorHtml = render(NotificationPreferencesPanel, { ...props, error: "请求失败 (500)" });
  assert.match(errorHtml, /role="alert"/);
  assert.match(errorHtml, /请求失败 \(500\)/);
  assert.match(errorHtml, /重试/);
  assert.doesNotMatch(errorHtml, /尚未配置个人通知订阅/);

  const loadingHtml = render(NotificationPreferencesPanel, { ...props, loading: true });
  assert.match(loadingHtml, /ui-skeleton/);
  assert.doesNotMatch(loadingHtml, /尚未配置个人通知订阅/);

  const forbiddenHtml = render(NotificationPreferencesPanel, {
    ...props,
    error: "安全红线：仅允许本人在 Web 页面操作",
    forbidden: true,
  });
  assert.match(forbiddenHtml, /权限不足/);
  assert.match(forbiddenHtml, /AI Agent 凭证无权管理/);
  assert.match(forbiddenHtml, /disabled=""[^>]*title="当前登录会话无权管理通知订阅/);
  assert.doesNotMatch(forbiddenHtml, /尚未配置个人通知订阅/);

  const cardSource = fs.readFileSync(path.join(srcRoot, "components", "NotificationPreferencesCard.tsx"), "utf8");
  assert.match(cardSource, /loadNotificationPreferences\(api, token\)/);
  assert.match(cardSource, /createNotificationSubscription\(api, token, draft\)/);
  assert.match(cardSource, /removeNotificationSubscription\(api, token, id\)/);
  assert.match(cardSource, /forward_to_feishu_dm/);
  assert.match(cardSource, /forward_to_agent/);
  assert.match(cardSource, /muted_drawer_ids_json/);
  assert.match(cardSource, /保存偏好/);
  assert.match(cardSource, /6 位配对码认领私聊/);
  assert.match(cardSource, /if \(outcome\.ok\)[\s\S]*setDraft\(createDefaultSubscriptionDraft\(\)\)/);
  assert.match(cardSource, /if \(outcome\.forbidden\) setForbidden\(true\)/);
  assert.match(cardSource, /setError\(outcome\.error\)/);
});

test("个人接收与转推偏好：默认值、校验、保存载荷与未配对提示", async () => {
  const defaults = logic.createDefaultNotificationPreferences();
  assert.equal(defaults.receive_normal_events, true);
  assert.equal(defaults.forward_to_agent, false);
  assert.equal(defaults.forward_to_feishu_dm, false);
  assert.deepEqual(defaults.muted_drawer_ids_json, []);
  assert.equal(defaults.throttle_window_minutes, 15);
  assert.equal(defaults.quiet_hours_json, null);
  assert.equal(logic.validateNotificationPreferences(defaults), null);
  assert.match(
    logic.validateNotificationPreferences({ ...defaults, throttle_window_minutes: 1441 }),
    /0–1440/
  );
  assert.match(
    logic.validateNotificationPreferences({
      ...defaults,
      quiet_hours_json: { enabled: true, start: "22:00", end: "22:00" },
    }),
    /静音时段/
  );

  const payload = logic.buildNotificationPreferencesPayload({
    ...defaults,
    receive_normal_events: true,
    forward_to_agent: true,
    forward_to_feishu_dm: true,
    muted_drawer_ids_json: ["d-1", "d-1", "d-2"],
    throttle_window_minutes: 30,
    quiet_hours_json: { enabled: true, start: "22:00", end: "08:00" },
    feishu_dm_paired: true,
  });
  assert.equal("feishu_dm_paired" in payload, false);
  assert.deepEqual(payload.muted_drawer_ids_json, ["d-1", "d-2"]);
  assert.deepEqual(payload.quiet_hours_json, { enabled: true, start: "22:00", end: "08:00" });

  const calls = [];
  const saved = await logic.saveNotificationPreferences(
    {
      updateNotificationPreferences: async (...args) => {
        calls.push(args);
        return payload;
      },
    },
    "tk",
    { ...defaults, forward_to_agent: true, forward_to_feishu_dm: true }
  );
  assert.equal(saved.ok, true);
  assert.equal(calls[0][0], "tk");
  assert.equal("feishu_dm_paired" in calls[0][1], false);
  assert.equal(calls[0][1].forward_to_feishu_dm, true);

  const forbidden = await logic.saveNotificationPreferences(
    {
      updateNotificationPreferences: async () => {
        throw Object.assign(new Error("安全红线：仅允许本人在 Web 页面操作"), { status: 403 });
      },
    },
    "tk",
    defaults
  );
  assert.equal(forbidden.ok, false);
  assert.equal(forbidden.forbidden, true);

  const prefHtml = render(NotificationPreferencesPanel, {
    subscriptions: [],
    drawers: [drawerFixture()],
    loading: false,
    error: null,
    busy: null,
    forbidden: false,
    draft: logic.createDefaultSubscriptionDraft(),
    onDraftChange: () => {},
    onSubmit: () => {},
    onRefresh: () => {},
    onDelete: () => {},
    preferences: { ...defaults, feishu_dm_paired: false },
    onPreferencesChange: () => {},
    onSavePreferences: () => {},
  });
  assert.match(prefHtml, /个人定时简报仅发给我自己，不进群/);
  assert.match(prefHtml, /接收与转推偏好/);
  assert.match(prefHtml, /允许接收普通变更提醒/);
  assert.match(prefHtml, /允许转推给我的外部助手（SSE）/);
  assert.match(prefHtml, /允许主动推送到我已配对的飞书私聊/);
  assert.match(prefHtml, /6 位配对码认领私聊/);
  assert.match(prefHtml, /保存偏好/);
});

test("AgentsConsole 接线与通知 API 契约：脱敏摘要、中文状态、路径与请求体", async () => {
  const agentsSource = fs.readFileSync(path.join(srcRoot, "components", "AgentsConsole.tsx"), "utf8");
  assert.match(agentsSource, /NotificationPreferencesCard/);
  assert.match(agentsSource, /<NotificationPreferencesCard token=\{token\} \/>/);
  assert.match(agentsSource, /endpointSummary\(ep\)/);
  assert.doesNotMatch(agentsSource, /JSON\.stringify\(ep\.target_config_json\)/);
  assert.match(agentsSource, /deliveryStatusLabel\(d\.delivery_status\)/);
  assert.match(agentsSource, /deliveryStatusTone\(d\.delivery_status\)/);

  const originalFetch = globalThis.fetch;
  const requests = [];
  globalThis.fetch = async (url, init = {}) => {
    requests.push({ url, init });
    if (init.method === "DELETE") {
      return { ok: true, status: 204, json: async () => undefined };
    }
    if (!init.method || init.method === "GET") {
      return { ok: true, status: 200, json: async () => [subscriptionFixture()] };
    }
    return { ok: true, status: 201, json: async () => ({ id: "sub-new" }) };
  };
  try {
    const payload = logic.buildSubscriptionPayload({
      drawerId: "d-personal",
      keywordsText: "合同, 报价",
      digestCron: "0 9 * * 1-5",
    });
    const created = await apiModule.api.createSubscription("tk", payload);
    assert.deepEqual(created, { id: "sub-new" });
    assert.equal(requests[0].url, "/api/v1/notifications/subscriptions");
    assert.equal(requests[0].init.method, "POST");
    assert.equal(requests[0].init.headers.get("Authorization"), "Bearer tk");
    assert.equal(requests[0].init.headers.get("Content-Type"), "application/json");
    assert.deepEqual(JSON.parse(requests[0].init.body), {
      drawer_id: "d-personal",
      keywords_json: ["合同", "报价"],
      urgency_threshold: "normal",
      channels_json: ["sse"],
      digest_cron: "0 9 * * 1-5",
    });

    const listed = await apiModule.api.listSubscriptions("tk");
    assert.equal(listed.length, 1);
    assert.equal(requests[1].url, "/api/v1/notifications/subscriptions");
    assert.equal(requests[1].init.method, undefined);

    const deleted = await apiModule.api.deleteSubscription("tk", "sub-1");
    assert.equal(deleted, undefined);
    assert.equal(requests[2].url, "/api/v1/notifications/subscriptions/sub-1");
    assert.equal(requests[2].init.method, "DELETE");
    assert.equal(requests[2].init.headers.get("Authorization"), "Bearer tk");
    assert.equal(requests[2].init.body, undefined);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("SSE 实时流仅使用 Authorization 头部，支持分块解析且不回显查询参数凭证", async () => {
  const sse = require("../../lib/sse.ts");

  const parse = sse.createSseParser();
  assert.deepEqual(
    parse('event: connected\ndata: {"ok":true}\n\n: keepalive\n\nevent: drawer_event\r\ndata: line1\r\ndata: line2\r\n\r\n'),
    [
      { event: "connected", data: '{"ok":true}' },
      { event: "drawer_event", data: "line1\nline2" },
    ]
  );
  const partial = sse.createSseParser();
  assert.deepEqual(partial('event: connected\ndata: {"ok":'), []);
  assert.deepEqual(partial("true}\n\n"), [{ event: "connected", data: '{"ok":true}' }]);

  const calls = [];
  const encoder = new TextEncoder();
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url, init = {}) => {
    calls.push({ url, init });
    let sent = false;
    return {
      ok: true,
      status: 200,
      body: {
        getReader: () => ({
          read: async () => {
            if (sent) return { done: true, value: undefined };
            sent = true;
            return {
              done: false,
              value: encoder.encode('event: connected\ndata: {}\n\nevent: drawer_event\ndata: {"event_type":"wiki.updated"}\n\n'),
            };
          },
          releaseLock: () => {},
        }),
      },
    };
  };
  try {
    const events = [];
    await apiModule.api.streamEvents("jwt-secret-token", new AbortController().signal, (eventName, data) => {
      events.push([eventName, data]);
    });
    assert.equal(calls.length, 1);
    assert.equal(calls[0].url, "/api/v1/events/stream");
    assert.equal(calls[0].url.includes("token="), false);
    assert.equal(calls[0].init.method, "GET");
    assert.equal(calls[0].init.cache, "no-store");
    assert.equal(new Headers(calls[0].init.headers).get("Authorization"), "Bearer jwt-secret-token");
    assert.equal(new Headers(calls[0].init.headers).get("Accept"), "text/event-stream");
    assert.deepEqual(events, [
      ["connected", "{}"],
      ["drawer_event", '{"event_type":"wiki.updated"}'],
    ]);

    globalThis.fetch = async () => ({
      ok: false,
      status: 401,
      json: async () => ({ detail: "SSE 仅支持通过 Authorization: Bearer 请求头认证" }),
    });
    await assert.rejects(
      apiModule.api.streamEvents("jwt-secret-token", new AbortController().signal, () => {}),
      (err) => err.status === 401 && /Authorization/.test(err.message)
    );
  } finally {
    globalThis.fetch = originalFetch;
  }

  const apiSource = fs.readFileSync(path.join(srcRoot, "lib", "api.ts"), "utf8");
  const pageSource = fs.readFileSync(path.join(srcRoot, "app", "page.tsx"), "utf8");
  const sseSource = fs.readFileSync(path.join(srcRoot, "lib", "sse.ts"), "utf8");
  assert.doesNotMatch(apiSource, /events\/stream\?token/);
  assert.match(apiSource, /streamEvents/);
  assert.doesNotMatch(pageSource, /new EventSource/);
  assert.doesNotMatch(pageSource, /eventStreamUrl/);
  assert.match(pageSource, /api\.streamEvents\(token/);
  assert.doesNotMatch(sseSource, /[?&]token=/);
});
