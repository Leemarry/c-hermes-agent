import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const ts = require("typescript");
const Module = require("node:module");
const resolve = Module._resolveFilename;
Module._resolveFilename = function (request, ...args) {
  return resolve.call(
    this,
    request.startsWith("@/") ? fileURLToPath(new URL(`../../${request.slice(2)}`, import.meta.url)) : request,
    ...args,
  );
};
require.extensions[".ts"] = require.extensions[".tsx"] = (module, filename) => {
  module._compile(
    ts.transpileModule(fs.readFileSync(filename, "utf8"), {
      fileName: filename,
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true },
    }).outputText,
    filename,
  );
};

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const consoleRoot = path.resolve(__dirname, "..", "..", "..");
const repoRoot = path.resolve(consoleRoot, "..");
const srcRoot = path.join(consoleRoot, "src");
const collabDir = path.join(srcRoot, "components", "collab-tasks");

const { createCollabTasksApi, normalizeAssigneeIds } = require(path.join(srcRoot, "lib", "collab-tasks-api.ts"));
const logic = require(path.join(collabDir, "collabTasksLogic.ts"));

const { createElement } = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const { PlanChangeProposalCard } = require(path.join(collabDir, "PlanChangeProposalCard.tsx"));
const { KanbanView } = require(path.join(collabDir, "KanbanView.tsx"));
const { TaskListView } = require(path.join(collabDir, "TaskListView.tsx"));
const { TaskDetailModal } = require(path.join(collabDir, "TaskDetailModal.tsx"));
const { AssigneePicker } = require(path.join(collabDir, "AssigneePicker.tsx"));
const { AiBreakdownModal } = require(path.join(collabDir, "AiBreakdownModal.tsx"));
const { EditGoalModal } = require(path.join(collabDir, "TaskCreateModals.tsx"));

const read = (...parts) => fs.readFileSync(path.join(...parts), "utf8");

/* ---------- 静态夹具（仅测试用；生产代码已无任何 Mock / 演示数据开关） ---------- */

const TEST_USERS = [
  { id: "u_lin", display_name: "林晓", username: "linxiao" },
  { id: "u_chen", display_name: "陈默", username: "chenmo" },
  { id: "u_zhao", display_name: "赵宁", username: "zhaoning" },
  { id: "u_wang", display_name: "王可", username: "wangke" },
];

function buildGraphFixture() {
  const now = Date.now();
  const at = (offsetMs) => new Date(now + offsetMs).toISOString();
  const hour = 60 * 60 * 1000;
  const day = 24 * hour;
  const tenant = "tenant_demo";
  const drawer = "drawer_demo";
  const owner = "u_lin";
  const goal = {
    id: "goal_launch",
    tenant_id: tenant,
    drawer_id: drawer,
    title: "企业知识库 2.0 上线准备",
    description: "从冻结需求到上线复盘的跨部门协作目标。",
    owner_user_id: owner,
    due_at: at(5 * day),
    status: "active",
    origin_id: null,
    created_at: at(-6 * day),
    updated_at: at(-2 * hour),
  };
  const mk = (id, title, input) => {
    const assignees = input.assignees ?? (input.assignee ? [input.assignee] : []);
    return {
      id,
      tenant_id: tenant,
      drawer_id: drawer,
      goal_id: goal.id,
      title,
      description: input.description ?? "",
      assignee_user_id: assignees[0] ?? null,
      assignee_user_ids: assignees,
      status: input.status,
      priority: input.priority,
      due_at: input.dueOffset === null ? null : at(input.dueOffset),
      kanban_order: input.order,
      source_kind: input.source ?? "ai_breakdown",
      origin_id: null,
      parent_asset_id: null,
      version: 1,
      created_by_user_id: owner,
      created_by_agent_token_id: input.source === "manual" ? null : "agt_planner_demo",
      created_at: at(-5 * day),
      updated_at: at(-3 * hour),
    };
  };
  const tasks = [
    mk("t1", "冻结需求范围与验收标准", { status: "done", assignee: "u_lin", priority: "high", order: 0, dueOffset: -2 * day, description: "确认一期范围、验收口径与明确不做的边界。" }),
    mk("t2", "梳理历史资料与目录结构", { status: "done", assignee: "u_chen", priority: "medium", order: 0, dueOffset: -1 * day, description: "盘点旧版目录与重复文件，给出版本清理建议。" }),
    mk("t3", "拆分任务依赖并排期", { status: "done", assignee: "u_lin", priority: "high", order: 1, dueOffset: -1 * day, description: "把目标拆成有先后顺序的任务并标明负责人。" }),
    mk("t4", "完成权限矩阵与安全评审", { status: "in_progress", assignees: ["u_zhao", "u_chen"], priority: "urgent", order: 0, dueOffset: 1 * day, description: "核对每个空间的访问角色，确认隐私模式出口闸门方案。" }),
    mk("t5", "迁移旧版文档并校验版本血缘", { status: "blocked", assignee: "u_chen", priority: "medium", order: 0, dueOffset: 2 * day, description: "等权限矩阵确认后开始迁移，保留来源血缘与历史版本。" }),
    mk("t6", "首批三类核心文档入库", { status: "todo", assignee: "u_wang", priority: "high", order: 0, dueOffset: 1 * day, description: "制度、产品手册与交付模板三类文档优先入库。" }),
    mk("t7", "验收演练", { status: "waiting_approval", assignee: "u_zhao", priority: "high", order: 0, dueOffset: 3 * day, description: "按验收清单逐项演练并记录问题。" }),
    mk("t8", "上线复盘报告", { status: "todo", assignee: null, priority: "medium", order: 1, dueOffset: 6 * day, source: "manual", description: "汇总上线数据、问题清单与后续改进项。" }),
  ];
  const edge = (id, from, to) => ({ id, tenant_id: tenant, drawer_id: drawer, goal_id: goal.id, from_task_id: from, to_task_id: to });
  const edges = [
    edge("e1", "t1", "t3"),
    edge("e2", "t1", "t4"),
    edge("e3", "t3", "t4"),
    edge("e4", "t2", "t6"),
    edge("e5", "t3", "t6"),
    edge("e6", "t2", "t5"),
    edge("e7", "t4", "t5"),
    edge("e8", "t4", "t7"),
    edge("e9", "t5", "t8"),
    edge("e10", "t6", "t8"),
    edge("e11", "t7", "t8"),
  ];
  const proposals = [
    {
      id: "prop_plan_1",
      tenant_id: tenant,
      drawer_id: drawer,
      goal_id: goal.id,
      run_id: "run_demo_01",
      idempotency_key: "demo:prop_plan_1",
      summary: "根据安全评审进展，建议把验收演练升级为验收与回滚演练，顺延截止时间并改由王可负责，同时新增上线前数据备份演练。",
      changes_json: [
        {
          op: "update_task",
          task_id: "t7",
          before: { title: "验收演练", status: "waiting_approval", priority: "high", assignee_user_id: "u_zhao", due_at: at(3 * day), description: "按验收清单逐项演练并记录问题。" },
          after: { title: "验收演练与回滚演练", status: "waiting_approval", priority: "high", assignee_user_id: "u_wang", due_at: at(5 * day), description: "按验收清单逐项演练，增加一次完整回滚并记录耗时。" },
        },
        {
          op: "create_task",
          task_id: "t9",
          after: { title: "上线前数据备份演练", status: "todo", priority: "high", assignee_user_id: "u_chen", due_at: at(2 * day), description: "在预发环境完成一次备份与恢复验证。" },
        },
        {
          op: "add_edge",
          after: { from_task_id: "t4", to_task_id: "t9", from_title: "完成权限矩阵与安全评审", to_title: "上线前数据备份演练" },
        },
      ],
      status: "pending",
      expires_at: at(12 * 60 * 1000),
      counter_note: "",
      created_by_user_id: owner,
      created_by_agent_token_id: "agt_planner_demo",
      delegation_grant_id: "grant_demo_01",
      decided_by_user_id: null,
      decided_at: null,
      created_at: at(-60 * 1000),
    },
    {
      id: "prop_plan_expired",
      tenant_id: tenant,
      drawer_id: drawer,
      goal_id: goal.id,
      run_id: "run_demo_00",
      idempotency_key: "demo:prop_plan_expired",
      summary: "把「梳理历史资料与目录结构」的负责人调整为赵宁，并补充截止时间记录。",
      changes_json: [
        {
          op: "update_task",
          task_id: "t2",
          before: { title: "梳理历史资料与目录结构", status: "done", priority: "medium", assignee_user_id: "u_chen", due_at: at(-1 * day) },
          after: { title: "梳理历史资料与目录结构", status: "done", priority: "medium", assignee_user_id: "u_zhao", due_at: at(-12 * hour) },
        },
      ],
      status: "pending",
      expires_at: at(-5 * 60 * 1000),
      counter_note: "",
      created_by_user_id: owner,
      created_by_agent_token_id: "agt_planner_demo",
      delegation_grant_id: "grant_demo_00",
      decided_by_user_id: null,
      decided_at: null,
      created_at: at(-20 * 60 * 1000),
    },
  ];
  return { goal, tasks, edges, proposals, users: TEST_USERS.map((user) => ({ ...user })) };
}

function makeTask(id, overrides = {}) {
  const now = Date.parse("2027-01-01T00:00:00Z");
  const task = {
    id,
    tenant_id: "t",
    drawer_id: "d",
    goal_id: "g",
    title: `任务 ${id}`,
    description: "",
    assignee_user_id: null,
    assignee_user_ids: [],
    status: "todo",
    priority: "medium",
    due_at: null,
    kanban_order: 0,
    source_kind: "manual",
    origin_id: null,
    parent_asset_id: null,
    version: 1,
    created_by_user_id: "u1",
    created_by_agent_token_id: null,
    created_at: new Date(now).toISOString(),
    updated_at: new Date(now).toISOString(),
    ...overrides,
  };
  if (overrides.assignee_user_id !== undefined && !Object.prototype.hasOwnProperty.call(overrides, "assignee_user_ids")) {
    task.assignee_user_ids = overrides.assignee_user_id ? [overrides.assignee_user_id] : [];
  }
  return task;
}

function makeEdge(id, from, to) {
  return { id, tenant_id: "t", drawer_id: "d", goal_id: "g", from_task_id: from, to_task_id: to };
}

/* ---------- HTTP 夹具（fetch stub，不走真实网络） ---------- */

function makeFetchStub(responder) {
  const calls = [];
  const fetchImpl = async (url, init = {}) => {
    const headers = init.headers instanceof Headers ? init.headers : new Headers(init.headers || {});
    const rawBody = typeof init.body === "string" ? init.body : undefined;
    const call = {
      url: String(url),
      method: (init.method || "GET").toUpperCase(),
      authorization: headers.get("Authorization"),
      contentType: headers.get("Content-Type"),
      rawBody,
      body: rawBody ? JSON.parse(rawBody) : undefined,
    };
    calls.push(call);
    return responder(call);
  };
  return { calls, fetchImpl };
}

function jsonResponse(status, payload) {
  const ok = status >= 200 && status < 300;
  return {
    ok,
    status,
    json: async () => payload,
    text: async () => (payload === undefined || status === 204 ? "" : JSON.stringify(payload)),
  };
}

/* ---------- 1. 依赖许可与目录门禁 ---------- */

test("依赖许可：仅新增 @xyflow/react 与 @dagrejs/dagre（均为 MIT），无 AGPL/EPL 传递依赖", () => {
  const pkg = JSON.parse(read(consoleRoot, "package.json"));
  for (const name of ["@xyflow/react", "@dagrejs/dagre"]) {
    assert.ok(pkg.dependencies[name], `package.json 缺少 ${name}`);
    const dep = JSON.parse(read(consoleRoot, "node_modules", name, "package.json"));
    assert.equal(dep.license, "MIT", `${name} 许可必须是 MIT`);
  }
  for (const transitive of ["@xyflow/system", "classcat", "zustand", "@dagrejs/graphlib"]) {
    const dep = JSON.parse(read(consoleRoot, "node_modules", transitive, "package.json"));
    assert.equal(dep.license, "MIT", `${transitive} 许可必须是 MIT`);
  }
  const lock = read(consoleRoot, "package-lock.json");
  assert.doesNotMatch(lock, /"(AGPL|GPL|LGPL|EPL|SSPL)[^"]*"\s*:/, "lockfile 不应引入 AGPL/EPL 组件");
});

test("目录边界：任务页支持独立深链，主工作台仅通过 CollabSpaceHub 轻量嵌入；组件只用 ui.tsx 封装，无危险 HTML 注入", () => {
  const page = read(srcRoot, "app", "page.tsx");
  assert.match(page, /CollabSpaceHub/, "src/app/page.tsx 应通过 CollabSpaceHub 内嵌协作办公");
  assert.doesNotMatch(page, /TaskGraphView|KanbanView|TaskListView|CollabTasksWorkspace/, "src/app/page.tsx 不得直接堆砌任务视图实现");

  const route = read(srcRoot, "app", "spaces", "[drawerId]", "tasks", "page.tsx");
  assert.match(route, /CollabTasksWorkspace/);
  assert.match(route, /await params/);
  assert.doesNotMatch(route, /mock/i, "任务页路由不得再接受 ?mock=1 演示数据开关");

  const files = fs.readdirSync(collabDir).filter((name) => /\.(tsx?|css)$/.test(name));
  assert.ok(files.length >= 9, "collab-tasks 目录应包含逻辑、样式、三视图、详情弹窗与 AI 拆解等组件");
  assert.equal(fs.existsSync(path.join(collabDir, "collabTasksMock.ts")), false, "collabTasksMock.ts 必须已删除");
  for (const name of files) {
    const source = read(collabDir, name);
    assert.doesNotMatch(source, /dangerouslySetInnerHTML/, `${name} 不得使用 dangerouslySetInnerHTML`);
    assert.doesNotMatch(source, /collabTasksMock|mock=1|dh_collab_mock|NEXT_PUBLIC_COLLAB_TASKS_MOCK/, `${name} 不得残留演示数据 / Mock 开关`);
    if (name.endsWith(".tsx")) {
      assert.doesNotMatch(source, /<select[\s>]/, `${name} 不得裸写原生 select（统一用 MenuSelect）`);
      assert.doesNotMatch(source, /!important/, `${name} 不得用 !important 补丁`);
    }
    // 设计系统 v4：Lucide 图标统一 strokeWidth=1.75；不得裸写黑白透明度底色，统一走 --fill-subtle 等 token
    for (const match of source.matchAll(/strokeWidth=\{([0-9.]+)\}/g)) {
      assert.equal(Number(match[1]), 1.75, `${name} 图标 strokeWidth 必须为 1.75`);
    }
    assert.doesNotMatch(source, /bg-(black|white)\/\[/, `${name} 不得裸写 bg-black/white 透明度底色`);
    // 设计系统 v4：字号阶梯最低 11px；Lucide 图标尺寸只用 14/16/18/20/24
    assert.doesNotMatch(source, /text-\[10px\]/, `${name} 不得用 10px 字号`);
    assert.doesNotMatch(source, /\bh-3 w-3\b/, `${name} 图标尺寸不得用 12px`);
    if (name.endsWith(".css")) {
      assert.doesNotMatch(source, /#[0-9a-fA-F]{3,8}\b/, `${name} 不得裸写 hex，必须用设计系统 token`);
    }
    // 不得引入任何第三方竞品品牌词
    assert.doesNotMatch(source, /(trello|jira|asana|\bnotion\b|\bmiro\b|clickup|monday\.com|basecamp|airtable|wrike|smartsheet)/i, `${name} 出现竞品品牌词`);
  }
  const apiSource = read(srcRoot, "lib", "collab-tasks-api.ts");
  assert.doesNotMatch(apiSource, /collabTasksMock|isCollabMockEnabled|getCollabMock|resetCollabMock|mock=1|dh_collab_mock|NEXT_PUBLIC_COLLAB_TASKS_MOCK/, "数据层不得残留 Mock 分支");
  const chatWorkspace = read(srcRoot, "components", "space-chat", "SpaceChatWorkspace.tsx");
  assert.doesNotMatch(chatWorkspace, /mock:\s*false/, "轻群聊工作区不得再向协作任务数据层传 mock 开关");
});

test("技术选型：连线图用 @xyflow/react + @dagrejs/dagre；数据层严格对齐契约路径与字段", () => {
  const graphView = read(collabDir, "TaskGraphView.tsx");
  assert.match(graphView, /from "@xyflow\/react"/);
  assert.match(graphView, /MarkerType\.ArrowClosed/);
  assert.match(graphView, /onlyRenderVisibleElements/);
  // 生产可交互画布：可拖动节点、可选中、可从连接点建依赖、可选中删边，权限由 canEdit 控制
  assert.match(graphView, /nodesDraggable=\{true\}/);
  assert.match(graphView, /elementsSelectable=\{true\}/);
  assert.match(graphView, /nodesFocusable=\{true\}/);
  assert.match(graphView, /nodesConnectable=\{canEdit\}/);
  assert.match(graphView, /onConnect=\{/);
  assert.match(graphView, /onNodeDragStop=\{handleNodeDragStop\}/);
  assert.match(graphView, /onEdgeClick=\{handleEdgeClick\}/);
  assert.match(graphView, /deleteKeyCode=\{null\}/);
  assert.match(graphView, /layoutTaskGraph/);
  assert.match(graphView, /traceDependencyChain/);
  assert.match(graphView, /TaskDependencyEdge/);
  assert.match(graphView, /getSmoothStepPath/);
  assert.match(graphView, /checkDependency/);
  assert.match(graphView, /collab-canvas-toolbar/);
  assert.match(graphView, /onAddEdge/);
  assert.match(graphView, /onDeleteEdge/);
  assert.match(graphView, /MiniMap/);
  assert.match(graphView, /onNodeClick=/);
  assert.match(graphView, /Background/);
  assert.doesNotMatch(graphView, /nodesDraggable=\{false\}/, "画布不得再是只读 nodesDraggable=false");
  assert.doesNotMatch(graphView, /elementsSelectable=\{false\}/, "画布不得再禁用选中");
  // v13 的 fitView padding 数字按 px 解析：必须是正像素值、百分比字符串或四向正像素对象，禁止写成 0.18 这类小数比例
  const fitPadding = graphView.match(/fitViewOptions=\{\{\s*padding:\s*(\{[^}]*\}|\d+(?:\.\d+)?|"[^"]+")/);
  assert.ok(fitPadding, "连线图必须配置 fitViewOptions.padding");
  const paddingExpr = fitPadding[1].trim();
  if (paddingExpr.startsWith("{")) {
    for (const side of ["top", "right", "bottom", "left"]) {
      const sideMatch = paddingExpr.match(new RegExp(`${side}:\\s*([^,}]+)`));
      assert.ok(sideMatch, `fitView padding 对象缺少 ${side}`);
      assert.match(sideMatch[1].trim(), /^[1-9]\d*$/, `fitView padding.${side} 必须是正像素整数`);
    }
  } else {
    assert.match(paddingExpr, /^([1-9]\d*|"\d+%")$/, "fitView padding 必须是正像素数或百分比字符串");
  }
  // 窄屏 fitView 整张宽图需要把最小缩放放得足够低，否则最左/最右节点会被裁出画布
  const minZoomMatch = graphView.match(/minZoom=\{([\d.]+)\}/);
  assert.ok(minZoomMatch, "连线图必须显式设置 minZoom");
  assert.ok(Number(minZoomMatch[1]) <= 0.2, `minZoom 过大（${minZoomMatch[1]}），窄屏 fitView 会裁切节点`);

  const logicSource = read(collabDir, "collabTasksLogic.ts");
  assert.match(logicSource, /from "@dagrejs\/dagre"/);
  assert.match(logicSource, /dagre\.layout\(graph\)/);

  const api = read(srcRoot, "lib", "collab-tasks-api.ts");
  for (const fragment of [
    "/drawers/${enc(options.drawerId)}/collab",
    '"/goals"',
    "`/goals/${enc(goalId)}/graph`",
    "`/goals/${enc(goalId)}/tasks`",
    "`/tasks/${enc(taskId)}`",
    "`/goals/${enc(goalId)}/edges`",
    "`/edges/${enc(edgeId)}`",
    '"/proposals"',
    "`/proposals/${enc(proposalId)}/decide`",
    "expected_version",
    "counter_note",
    "idempotency_key",
    "assignee_user_ids",
  ]) {
    assert.ok(api.includes(fragment), `数据层缺少契约片段：${fragment}`);
  }
  // 经核对 Lane A kernel 实际注册路径为 /proposals（不带尾斜杠）；客户端不得再拼尾斜杠以免直连后端吃 307
  assert.ok(!api.includes('"/proposals/"') && !api.includes("`/proposals/`"), "客户端不得使用 /proposals/ 尾斜杠");
  // 冻结 JSON Schema 的 TaskChange 顶层 additionalProperties=false：不得自造顶层 edge_id 字段
  assert.doesNotMatch(api, /^\s*edge_id\?: string;\s*$/m, "TaskChange 顶层不得定义 edge_id");
  assert.equal(typeof normalizeAssigneeIds, "function");
});

test("友好错误：后端 uuid_parsing（如误访问 /spaces/demo/tasks）转成中文指引", async () => {
  const apiClient = createCollabTasksApi({
    token: "tok",
    drawerId: "demo",
    fetchImpl: async () => ({
      ok: false,
      status: 422,
      json: async () => ({
        detail: [{ type: "uuid_parsing", loc: ["path", "drawer_id"], msg: "Input should be a valid UUID" }],
      }),
    }),
  });
  await assert.rejects(() => apiClient.listGoals(), /无效的协作空间 ID.*协作办公/);
});

/* ---------- 2. 真 HTTP 数据层契约（fetch stub） ---------- */

test("数据层走真 HTTP：全部 12 个方法的路径 / 方法 / Authorization / JSON 体 / 204 空响应都对齐契约", async () => {
  const { calls, fetchImpl } = makeFetchStub((call) => {
    if (call.method === "DELETE") return jsonResponse(204, undefined);
    return jsonResponse(200, { ok: true });
  });
  const client = createCollabTasksApi({ token: "tok_123", drawerId: "drawer-1", fetchImpl });
  await client.listGoals();
  await client.createGoal({ title: "上线" });
  await client.updateGoal("g1", { title: "新标题", status: "archived" });
  await client.getGraph("g1");
  await client.createTask("g1", { title: "T1", assignee_user_ids: ["u1"] });
  await client.updateTask("t1", { status: "done", expected_version: 3 });
  assert.equal(await client.deleteTask("t1"), undefined);
  await client.addEdge("g1", { from_task_id: "t1", to_task_id: "t2" });
  assert.equal(await client.deleteEdge("e1"), undefined);
  await client.listProposals();
  await client.createProposal({ goal_id: "g1", idempotency_key: "k1", summary: "s", changes_json: [], expires_at: "2027-01-01T00:00:00Z" });
  await client.decideProposal("p1", { action: "counter_propose", counter_note: "拆两步" });

  assert.equal(calls.length, 12, "12 个客户端方法各发一次真实请求");
  for (const call of calls) {
    assert.ok(call.url.startsWith("/api/v1/drawers/drawer-1/collab"), `请求前缀不对：${call.url}`);
    assert.equal(call.authorization, "Bearer tok_123", "每个请求都必须带登录凭证");
  }
  assert.deepEqual(
    calls.map((call) => [call.method, call.url.replace("/api/v1/drawers/drawer-1/collab", "")]),
    [
      ["GET", "/goals"],
      ["POST", "/goals"],
      ["PATCH", "/goals/g1"],
      ["GET", "/goals/g1/graph"],
      ["POST", "/goals/g1/tasks"],
      ["PATCH", "/tasks/t1"],
      ["DELETE", "/tasks/t1"],
      ["POST", "/goals/g1/edges"],
      ["DELETE", "/edges/e1"],
      ["GET", "/proposals"],
      ["POST", "/proposals"],
      ["POST", "/proposals/p1/decide"],
    ],
  );
  for (const call of calls.filter((item) => item.body !== undefined)) {
    assert.equal(call.contentType, "application/json", `${call.method} ${call.url} 必须声明 JSON 请求体`);
  }
  assert.deepEqual(calls[2].body, { title: "新标题", status: "archived" });
  assert.deepEqual(calls[4].body, { title: "T1", assignee_user_ids: ["u1"], assignee_user_id: "u1" });
  assert.deepEqual(calls[5].body, { status: "done", expected_version: 3 });
  assert.deepEqual(calls[7].body, { from_task_id: "t1", to_task_id: "t2" });
  assert.equal(calls[10].body.idempotency_key, "k1");
  assert.deepEqual(calls[11].body, { action: "counter_propose", counter_note: "拆两步" });
});

test("多负责人规范化：去重保序、首位同步到兼容字段、空数组清空、上限 20 人；旧字段调用原样透传", async () => {
  assert.deepEqual(normalizeAssigneeIds(["u2", "u1", "u2", "", " u3 ", null, undefined]), ["u2", "u1", "u3"]);
  const many = Array.from({ length: 25 }, (_, index) => `u${index}`);
  assert.equal(normalizeAssigneeIds(many).length, 20, "超过 20 人截断到 Kernel 上限");
  assert.deepEqual(normalizeAssigneeIds(null), []);
  assert.deepEqual(normalizeAssigneeIds([]), []);

  const { calls, fetchImpl } = makeFetchStub(() => jsonResponse(200, { id: "t1" }));
  const client = createCollabTasksApi({ token: "tok", drawerId: "drawer-1", fetchImpl });
  await client.createTask("g1", { title: "T1", assignee_user_ids: ["u2", "u2", "u1"] });
  await client.updateTask("t1", { assignee_user_ids: [] });
  await client.updateTask("t1", { assignee_user_id: "u9" });
  await client.updateTask("t1", { title: "只改标题" });

  assert.deepEqual(calls[0].body, { title: "T1", assignee_user_ids: ["u2", "u1"], assignee_user_id: "u2" });
  assert.deepEqual(calls[1].body, { assignee_user_ids: [], assignee_user_id: null }, "空数组表示清空全部负责人");
  assert.deepEqual(calls[2].body, { assignee_user_id: "u9" }, "旧单负责人字段不被改写");
  assert.deepEqual(calls[3].body, { title: "只改标题" }, "没传负责人字段时不得注入 assignee_user_ids");
});

test("数据层契约：graph 返回 goal/tasks/edges/proposals_pending，任务带多负责人字段且 Schema 已声明", async () => {
  const fx = buildGraphFixture();
  const { fetchImpl } = makeFetchStub((call) =>
    jsonResponse(200, call.url.endsWith("/graph") ? { goal: fx.goal, tasks: fx.tasks, edges: fx.edges, proposals_pending: fx.proposals } : fx.goal),
  );
  const client = createCollabTasksApi({ token: "tok", drawerId: "drawer_demo", fetchImpl });
  const graph = await client.getGraph("goal_launch");
  assert.deepEqual(Object.keys(graph).sort(), ["edges", "goal", "proposals_pending", "tasks"]);
  assert.equal(graph.tasks.length, 8);
  assert.equal(graph.edges.length, 11);
  assert.equal(graph.proposals_pending.length, 2);
  assert.equal(graph.proposals_pending[0].id, "prop_plan_1", "待确认提案按 created_at 倒序（与后端一致）");
  const task = graph.tasks.find((item) => item.id === "t4");
  assert.equal(task.assignee_user_id, "u_zhao", "首位负责人保留在兼容字段");
  assert.deepEqual(task.assignee_user_ids, ["u_zhao", "u_chen"], "多负责人列表完整返回");
  const pending = graph.proposals_pending.find((item) => item.id === "prop_plan_1");
  assert.equal(pending.status, "pending");
  assert.ok(Array.isArray(pending.changes_json));
  assert.ok(pending.changes_json.some((change) => change.op === "update_task" && change.before && change.after));
  // 契约冻结的 PlanChangeItem 顶层只允许 op / task_id / before / after（additionalProperties=false）
  for (const change of pending.changes_json) {
    for (const key of Object.keys(change)) {
      assert.ok(["op", "task_id", "before", "after"].includes(key), `changes_json 条目出现契约外字段 ${key}`);
    }
  }
  assert.deepEqual(logic.computeUnlockedTaskIds(graph.tasks, graph.edges), ["t6"]);

  const schema = JSON.parse(read(repoRoot, "contracts", "collab-goal-task.schema.json"));
  const props = schema?.$defs?.CollabTask?.properties ?? schema?.properties ?? {};
  const taskProps = props.tasks?.items?.properties ?? props;
  assert.ok(taskProps.assignee_user_ids, "contracts Schema 的 CollabTask 必须声明 assignee_user_ids");
  assert.equal(taskProps.assignee_user_ids.maxItems, 20);
});

test("错误处理：409/422 detail 原样透传、非 JSON 错误给出状态码、网络失败给出中文提示、200 空响应体不误报", async () => {
  const conflict = createCollabTasksApi({
    token: "tok",
    drawerId: "drawer-1",
    fetchImpl: async () => jsonResponse(409, { detail: "任务版本冲突（期望版本 1，当前版本 2），请刷新后重试。" }),
  });
  await assert.rejects(
    () => conflict.updateTask("t1", { status: "done", expected_version: 1 }),
    (err) => err.status === 409 && /任务版本冲突/.test(err.message),
  );

  const archived = createCollabTasksApi({
    token: "tok",
    drawerId: "drawer-1",
    fetchImpl: async () => jsonResponse(409, { detail: "目标已归档，恢复后才能修改任务" }),
  });
  await assert.rejects(() => archived.deleteTask("t1"), (err) => err.status === 409 && /目标已归档/.test(err.message));

  const htmlError = createCollabTasksApi({
    token: "tok",
    drawerId: "drawer-1",
    fetchImpl: async () => ({ ok: false, status: 502, json: async () => { throw new Error("not json"); }, text: async () => "<html>bad gateway</html>" }),
  });
  await assert.rejects(() => htmlError.listGoals(), (err) => err.status === 502 && /请求失败 \(502\)/.test(err.message));

  const offline = createCollabTasksApi({
    token: "tok",
    drawerId: "drawer-1",
    fetchImpl: async () => { throw new TypeError("fetch failed"); },
  });
  await assert.rejects(() => offline.listGoals(), (err) => err.status === 0 && /无法连接服务/.test(err.message));

  const emptyOk = createCollabTasksApi({
    token: "tok",
    drawerId: "drawer-1",
    fetchImpl: async () => ({ ok: true, status: 200, json: async () => { throw new Error("empty"); }, text: async () => "" }),
  });
  assert.equal(await emptyOk.deleteEdge("e1"), undefined, "200 空响应体按无返回处理，不误报解析失败");
});

/* ---------- 3. 纯逻辑：看板移动、回滚、解锁、布局、筛选、倒计时、差异 ---------- */

test("看板移动计划：跨列追加只改被移动任务；列内排序重排该列；入参不被修改可原样回滚", () => {
  const tasks = [
    makeTask("a", { status: "todo", kanban_order: 0 }),
    makeTask("b", { status: "todo", kanban_order: 1 }),
    makeTask("c", { status: "done", kanban_order: 0 }),
  ];
  const snapshot = JSON.stringify(tasks);

  const cross = logic.planTaskMove(tasks, "a", "done");
  // 跨列追加：被移动的任务落到目标列末尾，同时原列剩余任务重新编号（否则服务端序号会出现空洞）
  assert.deepEqual(cross.changes, [
    { task_id: "b", from_status: "todo", from_order: 1, to_status: "todo", to_order: 0 },
    { task_id: "a", from_status: "todo", from_order: 0, to_status: "done", to_order: 1 },
  ]);
  assert.equal(cross.tasks.find((task) => task.id === "a").status, "done");
  assert.equal(cross.tasks.find((task) => task.id === "a").kanban_order, 1);
  assert.equal(cross.tasks.find((task) => task.id === "b").kanban_order, 0, "原列剩余任务重新编号");
  assert.equal(JSON.stringify(tasks), snapshot, "planTaskMove 必须是纯函数，旧数组可当回滚快照");

  const reorder = logic.planTaskMove(tasks, "b", "todo", 0);
  const orderInTodo = reorder.tasks.filter((task) => task.status === "todo").sort((x, y) => x.kanban_order - y.kanban_order).map((task) => task.id);
  assert.deepEqual(orderInTodo, ["b", "a"]);
  assert.deepEqual(
    reorder.changes.map((change) => [change.task_id, change.to_order]).sort(),
    [["a", 1], ["b", 0]],
  );
  // 入参不被修改，失败时快照可直接放回
  assert.equal(JSON.stringify(tasks), snapshot);

  const noop = logic.planTaskMove(tasks, "a", "todo", 0);
  assert.deepEqual(noop.changes, []);

  const updated = logic.applyServerTaskUpdates(tasks, [{ ...tasks[0], version: 3, status: "done", kanban_order: 1 }]);
  assert.equal(updated.find((task) => task.id === "a").version, 3);
  assert.equal(updated.find((task) => task.id === "c").version, 1);
});

test("看板拖拽落点：按目标列卡片中线判定插入下标，空列落到 0，越过全部卡片落到末尾", () => {
  const rects = [
    { top: 100, height: 100 },
    { top: 210, height: 100 },
  ];
  assert.equal(logic.computeKanbanDropIndex(rects, 90), 0, "在第一张上半区 → 插到最前");
  assert.equal(logic.computeKanbanDropIndex(rects, 149), 0);
  assert.equal(logic.computeKanbanDropIndex(rects, 150), 1, "正好压在中线 → 排到第一张后面");
  assert.equal(logic.computeKanbanDropIndex(rects, 259), 1);
  assert.equal(logic.computeKanbanDropIndex(rects, 260), 2);
  assert.equal(logic.computeKanbanDropIndex(rects, 999), 2, "拖到列底部空白 → 追加到末尾");
  assert.equal(logic.computeKanbanDropIndex([], 123), 0, "空列 → 下标 0");
});

test("解锁判定：仅当全部上游 done 且自身为 todo / blocked 时标记已解锁，未知端点被忽略", () => {
  const tasks = [
    makeTask("a", { status: "done" }),
    makeTask("b", { status: "blocked" }),
    makeTask("c", { status: "todo" }),
    makeTask("d", { status: "todo" }),
    makeTask("e", { status: "done" }),
    makeTask("f", { status: "waiting_approval" }),
    makeTask("g", { status: "todo" }),
  ];
  const edges = [
    makeEdge("e1", "a", "b"),
    makeEdge("e2", "a", "c"),
    makeEdge("e3", "d", "c"),
    makeEdge("e4", "a", "e"),
    makeEdge("e5", "a", "f"),
    makeEdge("e6", "a", "b"), // 重复边不重复计
    makeEdge("e7", "ghost", "g"), // 未知上游忽略
  ];
  assert.deepEqual(logic.computeUnlockedTaskIds(tasks, edges), ["b"]);
});

test("环路预检：从 to 能到达 from 即成环；自依赖直接拒绝", () => {
  const edges = [makeEdge("e1", "a", "b"), makeEdge("e2", "b", "c")];
  assert.equal(logic.wouldCreateCycle(edges, "c", "a"), true);
  assert.equal(logic.wouldCreateCycle(edges, "b", "a"), true);
  assert.equal(logic.wouldCreateCycle(edges, "a", "a"), true);
  assert.equal(logic.wouldCreateCycle(edges, "a", "c"), false);
  assert.equal(logic.wouldCreateCycle(edges, "c", "d"), false);
});

test("dagre 自动分层：LR 方向下游在右、TB 方向下游在下；未知边与重复边被忽略", () => {
  const tasks = [makeTask("a"), makeTask("b"), makeTask("c")];
  const edges = [makeEdge("e1", "a", "b"), makeEdge("e2", "b", "c"), makeEdge("e3", "a", "b"), makeEdge("e4", "a", "ghost")];
  const lr = logic.layoutTaskGraph(tasks, edges);
  assert.equal(lr.nodes.length, 3);
  const pos = Object.fromEntries(lr.nodes.map((node) => [node.id, node]));
  assert.ok(pos.b.x > pos.a.x, "LR 下游节点应在右侧");
  assert.ok(pos.c.x > pos.b.x);
  assert.deepEqual(lr.edgeIds, ["e1", "e2"]);
  assert.ok(lr.width > 0 && lr.height > 0);
  // 节点高度必须装得下两行标题 + 状态行 + 负责人行（否则文字会溢出固定高度的节点卡片）
  assert.equal(logic.TASK_NODE_WIDTH, 280, "节点宽度按确认稿统一为 280px");
  assert.equal(logic.TASK_NODE_HEIGHT, 124, "节点高度按确认稿统一为 124px");
  assert.ok(lr.nodes[0].width === logic.TASK_NODE_WIDTH && lr.nodes[0].height === logic.TASK_NODE_HEIGHT);

  const tb = logic.layoutTaskGraph(tasks, edges, "TB");
  const tbPos = Object.fromEntries(tb.nodes.map((node) => [node.id, node]));
  assert.ok(tbPos.b.y > tbPos.a.y, "TB 下游节点应在下方");

  // 多个无前置任务（根）必须对齐在同一最左列；dagre 默认按总边长最小化会把根漂到中间列
  const multi = [makeTask("r1"), makeTask("r2"), makeTask("m"), makeTask("leaf")];
  const multiEdges = [makeEdge("e1", "r1", "m"), makeEdge("e2", "m", "leaf")];
  const multiLr = logic.layoutTaskGraph(multi, multiEdges);
  assert.equal(multiLr.nodes.length, 4, "隐形根节点不得出现在布局结果里");
  assert.deepEqual(multiLr.edgeIds, ["e1", "e2"]);
  const multiPos = Object.fromEntries(multiLr.nodes.map((node) => [node.id, node]));
  assert.equal(multiPos.r1.x, multiPos.r2.x, "两个根任务必须在同一最左列");
  assert.equal(multiPos.r1.y === multiPos.r2.y, false, "根任务同列不得重叠");
  assert.ok(multiPos.r1.x < multiPos.m.x && multiPos.m.x < multiPos.leaf.x);
  assert.equal(Math.min(...multiLr.nodes.map((node) => node.x)), 16, "最左节点仍贴齐 16px 画布边距，隐形根占位已回收");
  assert.ok(multiLr.width >= Math.max(...multiLr.nodes.map((node) => node.x + node.width)) + 16);
  assert.ok(multiLr.width < 1100, "3 层链 + 4 节点宽度应为 3×280 + 2×96 + 32 = 1064，不得因隐形根虚增一整列");
});

test("列表筛选与排序：负责人 / 状态 / 截止日期三类条件可叠加，逾期仅针对未完成任务", () => {
  const now = Date.parse("2027-01-01T00:00:00Z");
  const day = 86400000;
  const tasks = [
    makeTask("overdue", { assignee_user_id: "u1", status: "in_progress", due_at: new Date(now - day).toISOString() }),
    makeTask("overdue_done", { assignee_user_id: "u1", status: "done", due_at: new Date(now - day).toISOString() }),
    makeTask("soon", { assignee_user_id: "u2", status: "todo", due_at: new Date(now + 2 * day).toISOString() }),
    makeTask("far", { assignee_user_id: null, status: "todo", due_at: new Date(now + 10 * day).toISOString() }),
    makeTask("none", { assignee_user_id: null, status: "blocked", due_at: null }),
  ];
  const ids = (filters) => logic.filterTasks(tasks, { ...logic.DEFAULT_TASK_FILTERS, ...filters }, now).map((task) => task.id);

  assert.deepEqual(ids({ assignee: "unassigned" }).sort(), ["far", "none"]);
  assert.deepEqual(ids({ assignee: "u1" }), ["overdue", "overdue_done"]);
  assert.deepEqual(ids({ status: "done" }), ["overdue_done"]);
  assert.deepEqual(ids({ due: "overdue" }), ["overdue"]);
  assert.deepEqual(ids({ due: "next7" }), ["soon"]);
  assert.deepEqual(ids({ due: "unscheduled" }), ["none"]);
  assert.deepEqual(ids({ assignee: "u2", due: "next7", status: "todo" }), ["soon"]);
  assert.deepEqual(ids({ assignee: "u2", status: "done" }), []);
  assert.equal(logic.isFilterActive({ ...logic.DEFAULT_TASK_FILTERS, due: "next7" }), true);
  assert.equal(logic.isFilterActive(logic.DEFAULT_TASK_FILTERS), false);

  // 按截止时间升序，无截止时间排最后；截止时间相同的按列内排序与 id 稳定兜底
  assert.deepEqual(logic.sortTasksForList(tasks).map((task) => task.id), ["overdue", "overdue_done", "soon", "far", "none"]);
  assert.equal(logic.isTaskOverdue(tasks[0], now), true);
  assert.equal(logic.isTaskOverdue(tasks[1], now), false);
  assert.equal(logic.formatDateTime("2027-01-02T03:04:00"), "2027-01-02 03:04");
  assert.equal(logic.formatDateTime(null), "未设置");
});

test("多负责人展示与筛选：taskAssigneeIds 首位优先并兼容旧单人字段，formatAssigneeNames 超长截断，筛选命中任一负责人即匹配", () => {
  const users = TEST_USERS;
  const userById = new Map(users.map((user) => [user.id, user]));
  // 新数据：多负责人
  assert.deepEqual(logic.taskAssigneeIds({ assignee_user_id: "u_zhao", assignee_user_ids: ["u_zhao", "u_chen"] }), ["u_zhao", "u_chen"]);
  // 兼容：只有旧字段 assignee_user_id
  assert.deepEqual(logic.taskAssigneeIds({ assignee_user_id: "u_wang", assignee_user_ids: undefined }), ["u_wang"]);
  // assignee_user_ids 缺失首位时把兼容字段补到最前并去重
  assert.deepEqual(logic.taskAssigneeIds({ assignee_user_id: "u_wang", assignee_user_ids: ["u_chen", "u_wang", "u_chen"] }), ["u_wang", "u_chen"]);
  assert.deepEqual(logic.taskAssigneeIds({ assignee_user_id: null, assignee_user_ids: [] }), []);

  assert.equal(logic.formatAssigneeNames([], userById), "未指派");
  assert.equal(logic.formatAssigneeNames(["u_wang"], userById), "王可");
  assert.equal(logic.formatAssigneeNames(["u_zhao", "u_chen"], userById), "赵宁、陈默");
  assert.equal(logic.formatAssigneeNames(["u_zhao", "u_chen", "u_wang"], userById), "赵宁、陈默 等3人");
  assert.equal(logic.formatAssigneeNames(["u_zhao", "u_chen", "u_wang"], userById, 1), "赵宁 等3人");
  assert.equal(logic.formatAssigneeNames(["ghost_id_123456"], userById), "成员 ghost_id");

  const now = Date.parse("2027-01-01T00:00:00Z");
  const tasks = [
    makeTask("shared", { assignee_user_ids: ["u_zhao", "u_chen"] }),
    makeTask("legacy", { assignee_user_id: "u_wang", assignee_user_ids: undefined }),
    makeTask("empty", { assignee_user_ids: [] }),
  ];
  const byAssignee = (assignee) => logic.filterTasks(tasks, { ...logic.DEFAULT_TASK_FILTERS, assignee }, now).map((task) => task.id);
  assert.deepEqual(byAssignee("u_zhao"), ["shared"], "首位负责人可筛到");
  assert.deepEqual(byAssignee("u_chen"), ["shared"], "非首位负责人也能筛到");
  assert.deepEqual(byAssignee("u_wang"), ["legacy"], "旧单人字段仍可筛到");
  assert.deepEqual(byAssignee("unassigned"), ["empty"]);
  assert.deepEqual(byAssignee("all"), ["shared", "legacy", "empty"]);
});

test("日期输入转换：toDateTimeLocalValue 与 fromDateTimeLocalValue 往返一致，空值与非法值安全兜底", () => {
  assert.equal(logic.toDateTimeLocalValue(null), "");
  assert.equal(logic.toDateTimeLocalValue("not-a-date"), "");
  assert.equal(logic.fromDateTimeLocalValue(""), null);
  assert.equal(logic.fromDateTimeLocalValue("   "), null);
  assert.equal(logic.fromDateTimeLocalValue("not-a-date"), null);
  const iso = new Date("2027-03-05T09:07:00").toISOString();
  assert.equal(logic.toDateTimeLocalValue(iso), "2027-03-05T09:07");
  assert.equal(logic.fromDateTimeLocalValue("2027-03-05T09:07"), iso);
});

test("提案倒计时与过期判定：mm:ss / 小时 / 天三档，到期即锁定", () => {
  const base = Date.parse("2027-01-01T00:00:00Z");
  const at = (offset) => new Date(base + offset).toISOString();
  assert.equal(logic.proposalCountdown(at(65_000), base).label, "01:05");
  assert.equal(logic.proposalCountdown(at(65_000), base).expired, false);
  assert.equal(logic.proposalCountdown(at(3_600_000 + 120_000), base).label, "1 小时 2 分");
  assert.equal(logic.proposalCountdown(at(2 * 86_400_000 + 3 * 3_600_000), base).label, "2 天 3 小时");
  assert.equal(logic.proposalCountdown(at(-1), base).label, "已到期");
  assert.equal(logic.proposalCountdown(at(0), base).expired, true);

  const makeProposal = (status, expiresAt) => ({ status, expires_at: expiresAt, changes_json: [] });
  assert.equal(logic.isProposalExpired(makeProposal("pending", at(1000)), base), false);
  assert.equal(logic.isProposalExpired(makeProposal("pending", at(0)), base), true);
  assert.equal(logic.isProposalExpired(makeProposal("pending", at(-1000)), base), true);
  assert.equal(logic.isProposalExpired(makeProposal("expired", at(60_000)), base), true);
  assert.equal(logic.isProposalExpired(makeProposal("approved", at(-60_000)), base), false, "已同意的提案不再按过期展示");
});

test("计划变更差异描述：update / create / delete / add_edge / remove_edge 五类 op 都有 before → after 语义", async () => {
  const fx = buildGraphFixture();
  const users = fx.users;
  const taskById = new Map(fx.tasks.map((task) => [task.id, task]));
  const proposal = fx.proposals.find((item) => item.id === "prop_plan_1");
  const views = proposal.changes_json.map((change, index) => logic.describeProposalChange(change, index, taskById, users));

  const update = views[0];
  assert.equal(update.opLabel, "调整任务");
  assert.equal(update.title, "验收演练与回滚演练");
  const rowOf = (view, label) => view.rows.find((row) => row.label === label);
  assert.deepEqual(rowOf(update, "标题"), { label: "标题", before: "验收演练", after: "验收演练与回滚演练" });
  assert.deepEqual(rowOf(update, "负责人"), { label: "负责人", before: "赵宁", after: "王可" });
  assert.ok(rowOf(update, "截止时间") && rowOf(update, "截止时间").before !== rowOf(update, "截止时间").after);
  assert.ok(rowOf(update, "说明"));
  assert.equal(rowOf(update, "状态"), undefined, "未变化的字段不应出现在差异里");

  const create = views[1];
  assert.equal(create.opLabel, "新增任务");
  assert.equal(create.title, "上线前数据备份演练");
  assert.deepEqual(rowOf(create, "状态"), { label: "状态", before: "—", after: "待办" });
  assert.deepEqual(rowOf(create, "负责人"), { label: "负责人", before: "—", after: "陈默" });

  const addEdge = views[2];
  assert.equal(addEdge.opLabel, "新增依赖");
  assert.equal(addEdge.title, "完成权限矩阵与安全评审 → 上线前数据备份演练");
  assert.deepEqual(addEdge.rows[0], { label: "依赖", before: "无", after: "完成权限矩阵与安全评审 → 上线前数据备份演练" });

  // 两个长说明前 48 字相同、末尾不同：截断后不能当成“没变化”被吞掉，必须回退为完整文本展示
  const prefix = "同一段很长的说明文字用来说明背景与验收口径，".repeat(3);
  const longView = logic.describeProposalChange(
    { op: "update_task", task_id: "t7", before: { description: `${prefix}旧结尾` }, after: { description: `${prefix}新结尾` } },
    7,
    taskById,
    users,
  );
  const longRow = rowOf(longView, "说明");
  assert.ok(longRow, "长说明的差异行必须保留");
  assert.ok(longRow.before.endsWith("旧结尾") && longRow.after.endsWith("新结尾"));

  const deleteView = logic.describeProposalChange(
    { op: "delete_task", task_id: "t8", before: { title: "上线复盘报告", status: "todo" } },
    0,
    taskById,
    users,
  );
  assert.equal(deleteView.opLabel, "删除任务");
  assert.equal(deleteView.title, "上线复盘报告");
  assert.equal(deleteView.rows[0].after, "删除任务，关联依赖一并解除");

  const removeView = logic.describeProposalChange(
    { op: "remove_edge", before: { edge_id: "e1", from_task_id: "t1", to_task_id: "t3" } },
    0,
    taskById,
    users,
  );
  assert.equal(removeView.opLabel, "移除依赖");
  assert.equal(removeView.title, "冻结需求范围与验收标准 → 拆分任务依赖并排期");
  assert.deepEqual(removeView.rows[0], {
    label: "依赖",
    before: "冻结需求范围与验收标准 → 拆分任务依赖并排期",
    after: "解除",
  });

  // 后端真实提案可能只给 before.edge_id（无 from/to、更无 title），靠当前 graph 边反查两端任务标题
  const edgeById = new Map(fx.edges.map((edge) => [edge.id, edge]));
  const removeByEdgeId = logic.describeProposalChange(
    { op: "remove_edge", before: { edge_id: "e1" } },
    0,
    taskById,
    users,
    { edgeById },
  );
  assert.equal(removeByEdgeId.title, "冻结需求范围与验收标准 → 拆分任务依赖并排期");

  // add_edge 指向同一提案中新建任务的临时 id（没有 from_title / to_title）时，从临时标题映射里补全
  const tempEdge = logic.describeProposalChange(
    { op: "add_edge", after: { from_task_id: "t4", to_task_id: "temp_new" } },
    0,
    taskById,
    users,
    { tempTitles: new Map([["temp_new", "上线前数据备份演练"]]) },
  );
  assert.equal(tempEdge.title, "完成权限矩阵与安全评审 → 上线前数据备份演练");

  // 只给未登记的 edge_id：必须给出可读兜底，不能渲染成空箭头
  const unresolved = logic.describeProposalChange({ op: "remove_edge", before: { edge_id: "edge_abcdef1234567890" } }, 0, taskById, users);
  assert.match(unresolved.title, /^依赖边 edge_abc/);
});

test("计划变更差异描述（多负责人）：assignee_user_ids 前后多人姓名对比；同时带旧字段时不重复出「负责人」行", () => {
  const fx = buildGraphFixture();
  const taskById = new Map(fx.tasks.map((task) => [task.id, task]));
  const users = fx.users;

  const multi = logic.describeProposalChange(
    { op: "update_task", task_id: "t7", before: { assignee_user_ids: ["u_zhao"] }, after: { assignee_user_ids: ["u_wang", "u_chen"] } },
    0,
    taskById,
    users,
  );
  const ownerRows = multi.rows.filter((row) => row.label === "负责人");
  assert.equal(ownerRows.length, 1);
  assert.deepEqual(ownerRows[0], { label: "负责人", before: "赵宁", after: "王可、陈默" });

  // before 缺省时用当前任务（t4 多负责人）补齐
  const fromTask = logic.describeProposalChange(
    { op: "update_task", task_id: "t4", after: { assignee_user_ids: ["u_wang"] } },
    0,
    taskById,
    users,
  );
  assert.deepEqual(fromTask.rows.find((row) => row.label === "负责人"), { label: "负责人", before: "赵宁、陈默", after: "王可" });

  // 清空全部负责人
  const cleared = logic.describeProposalChange(
    { op: "update_task", task_id: "t7", after: { assignee_user_ids: [] } },
    0,
    taskById,
    users,
  );
  assert.deepEqual(cleared.rows.find((row) => row.label === "负责人"), { label: "负责人", before: "赵宁", after: "未指派" });

  // 同一条变更同时带旧 assignee_user_id 与 assignee_user_ids：只展示多负责人那一行
  const both = logic.describeProposalChange(
    {
      op: "update_task",
      task_id: "t7",
      before: { assignee_user_id: "u_zhao", assignee_user_ids: ["u_zhao"] },
      after: { assignee_user_id: "u_wang", assignee_user_ids: ["u_wang", "u_chen"] },
    },
    0,
    taskById,
    users,
  );
  assert.equal(both.rows.filter((row) => row.label === "负责人").length, 1);
  assert.deepEqual(both.rows.find((row) => row.label === "负责人"), { label: "负责人", before: "赵宁", after: "王可、陈默" });

  // create_task 带 assignee_user_ids 时展示多负责人
  const created = logic.describeProposalChange(
    { op: "create_task", after: { title: "新任务", assignee_user_ids: ["u_lin", "u_wang"] } },
    0,
    taskById,
    users,
  );
  assert.deepEqual(created.rows.find((row) => row.label === "负责人"), { label: "负责人", before: "—", after: "林晓、王可" });

  // 负责人顺序变化也要体现（同两人调换顺序）
  const reordered = logic.describeProposalChange(
    { op: "update_task", task_id: "t4", before: { assignee_user_ids: ["u_zhao", "u_chen"] }, after: { assignee_user_ids: ["u_chen", "u_zhao"] } },
    0,
    taskById,
    users,
  );
  assert.deepEqual(reordered.rows.find((row) => row.label === "负责人"), { label: "负责人", before: "赵宁、陈默", after: "陈默、赵宁" });
});

/* ---------- 4. SSR 渲染验收 ---------- */

test("确认卡（有效）：展示改前 → 改后差异、倒计时、两个按钮；到期后整卡灰化且提示已作废原计划不变", () => {
  const fx = buildGraphFixture();
  const users = fx.users;
  const active = fx.proposals.find((item) => item.id === "prop_plan_1");
  const expired = fx.proposals.find((item) => item.id === "prop_plan_expired");

  const activeHtml = renderToStaticMarkup(
    createElement(PlanChangeProposalCard, {
      proposal: active,
      tasks: fx.tasks,
      users,
      edges: fx.edges,
      onDecide: async () => {},
      fixedNow: Date.parse(active.expires_at) - 65_000,
    }),
  );
  assert.match(activeHtml, /AI 计划变更提案/);
  assert.match(activeHtml, /剩余 01:05/);
  assert.match(activeHtml, /data-expired="false"/);
  assert.match(activeHtml, /调整任务/);
  assert.match(activeHtml, /验收演练与回滚演练/);
  assert.match(activeHtml, />赵宁</);
  assert.match(activeHtml, />王可</);
  assert.match(activeHtml, /上线前数据备份演练/);
  assert.match(activeHtml, /新增依赖/);
  assert.match(activeHtml, /我说怎么改/);
  assert.match(activeHtml, />同意<\/button>/);
  assert.doesNotMatch(activeHtml, /已作废，原计划不变/);

  const expiredHtml = renderToStaticMarkup(
    createElement(PlanChangeProposalCard, {
      proposal: expired,
      tasks: fx.tasks,
      users,
      onDecide: async () => {},
      fixedNow: Date.parse(expired.expires_at) + 1000,
    }),
  );
  assert.match(expiredHtml, /data-expired="true"/);
  assert.match(expiredHtml, /已作废，原计划不变/);
  assert.match(expiredHtml, /opacity-60/);
  assert.doesNotMatch(expiredHtml, /我说怎么改/, "到期后不得再出现可点的修改按钮");
  assert.doesNotMatch(expiredHtml, /同意<\/button>/, "到期后不得再出现可点的同意按钮");
  assert.doesNotMatch(expiredHtml, /剩余/);

  // 本次会话已反馈的回执卡：保留差异与修改意见，不再有倒计时与按钮，不显示为“已作废”
  const decidedHtml = renderToStaticMarkup(
    createElement(PlanChangeProposalCard, {
      proposal: { ...active, status: "counter_proposed", counter_note: "把验收拆成两步，截止顺延到周五" },
      tasks: fx.tasks,
      users,
      onDecide: async () => {},
      fixedNow: Date.parse(active.expires_at) - 65_000,
      decision: { action: "counter_propose", note: "把验收拆成两步，截止顺延到周五" },
    }),
  );
  assert.match(decidedHtml, /aria-label="计划变更处理回执"/);
  assert.match(decidedHtml, /data-decision="counter_propose"/);
  assert.match(decidedHtml, /aria-label="计划变更处理回执"[\s\S]*?已反馈/);
  assert.match(decidedHtml, /已提交修改意见，等待 AI 重新拆解。/);
  assert.match(decidedHtml, /我的修改意见：把验收拆成两步，截止顺延到周五/);
  assert.match(decidedHtml, /调整任务/, "回执卡仍保留改前/改后差异供对照");
  assert.doesNotMatch(decidedHtml, /我说怎么改/);
  assert.doesNotMatch(decidedHtml, />同意<\/button>/);
  assert.doesNotMatch(decidedHtml, /剩余/);
  assert.doesNotMatch(decidedHtml, /已作废/);
  const workspaceSource = read(collabDir, "CollabTasksWorkspace.tsx");
  assert.match(workspaceSource, /data-testid="proposal-feedback-list"/);
  assert.match(workspaceSource, /setProposalFeedback/);
});

test("确认卡（目标已归档）：整卡灰化锁定、提示恢复后才能处理，不出现同意 / 我说怎么改按钮", () => {
  const fx = buildGraphFixture();
  const active = fx.proposals.find((item) => item.id === "prop_plan_1");
  const html = renderToStaticMarkup(
    createElement(PlanChangeProposalCard, {
      proposal: active,
      tasks: fx.tasks,
      users: fx.users,
      edges: fx.edges,
      onDecide: async () => {},
      fixedNow: Date.parse(active.expires_at) - 65_000,
      readOnly: true,
    }),
  );
  assert.match(html, /aria-label="计划变更确认卡"/);
  assert.match(html, /opacity-60/);
  assert.match(html, /目标已归档，恢复后才能处理这条提案。/);
  assert.doesNotMatch(html, /我说怎么改/);
  assert.doesNotMatch(html, />同意<\/button>/);
  assert.doesNotMatch(html, /剩余/);
});

test("看板视图：五列齐全、计数正确、已解锁任务高亮并带“已解锁”标签、卡片含状态流转与上下移控件、多负责人与只读态正确", () => {
  const fx = buildGraphFixture();
  const users = fx.users;
  const unlocked = logic.computeUnlockedTaskIds(fx.tasks, fx.edges);
  const html = renderToStaticMarkup(
    createElement(KanbanView, {
      tasks: fx.tasks,
      users,
      unlockedIds: unlocked,
      movingTaskId: null,
      onMove: () => {},
      onOpenTask: () => {},
      now: Date.parse(fx.tasks.find((task) => task.id === "t5").due_at) - 1000,
    }),
  );
  for (const label of ["待办", "进行中", "待审批", "已完成", "受阻"]) {
    assert.match(html, new RegExp(`aria-label="${label}列"`), `缺少 ${label} 列`);
  }
  assert.equal((html.match(/data-task-id=/g) || []).length, fx.tasks.length);
  assert.match(html, /data-task-id="t6"[\s\S]*?已解锁/);
  assert.match(html, /<article[^>]*data-task-id="t6"[^>]*class="[^"]*border-\[var\(--brand\)\]/);
  assert.doesNotMatch(html, /<article[^>]*data-task-id="t4"[^>]*class="[^"]*border-\[var\(--brand\)\]/);
  assert.match(html, /aria-label="调整「首批三类核心文档入库」的状态"/);
  assert.match(html, /aria-label="上移「首批三类核心文档入库」"/);
  assert.match(html, /aria-label="下移「首批三类核心文档入库」"/);
  assert.match(html, />林晓</);
  assert.match(html, />赵宁、陈默</, "多负责人任务在卡片上展示全部姓名");
  assert.match(html, />未指派</);
  assert.match(html, /AI 拆解/);
  assert.doesNotMatch(html, /<select(?![^>]*class="sr-only")/, "可见原生 select 不允许裸露");
  // 原生拖拽：卡片可拖起，列可接收落点；保留下拉与上下移作为键盘/触屏备选
  assert.equal((html.match(/<article[^>]*draggable="true"/g) || []).length, fx.tasks.length);
  assert.match(html, /<article[^>]*data-task-id="t4"[^>]*draggable="true"/);
  const kanbanSource = read(collabDir, "KanbanView.tsx");
  assert.match(kanbanSource, /onDragStart/);
  assert.match(kanbanSource, /onDragEnd/);
  assert.match(kanbanSource, /onDragOver/);
  assert.match(kanbanSource, /onDragLeave/);
  assert.match(kanbanSource, /onDrop/);
  assert.match(kanbanSource, /computeKanbanDropIndex/);

  // 任一任务落盘期间整板锁定拖拽（避免并发操作被外层守卫悄悄吞掉），只有被移动卡片半透明
  const busyHtml = renderToStaticMarkup(
    createElement(KanbanView, {
      tasks: fx.tasks,
      users,
      unlockedIds: unlocked,
      movingTaskId: "t4",
      onMove: () => {},
      onOpenTask: () => {},
      now: Date.parse(fx.tasks.find((task) => task.id === "t5").due_at) - 1000,
    }),
  );
  assert.equal((busyHtml.match(/<article[^>]*draggable="true"/g) || []).length, 0, "落盘期间所有卡片都应禁止拖起");
  assert.match(busyHtml, /<article[^>]*data-task-id="t4"[^>]*opacity-70/);
  assert.doesNotMatch(busyHtml, /<article[^>]*data-task-id="t6"[^>]*opacity-70/);

  // 只读（目标归档 / 无编辑权限）：整板不可拖拽改状态
  const readonlyHtml = renderToStaticMarkup(
    createElement(KanbanView, {
      tasks: fx.tasks,
      users,
      unlockedIds: unlocked,
      movingTaskId: null,
      readOnly: true,
      onMove: () => {},
      onOpenTask: () => {},
      now: Date.parse(fx.tasks.find((task) => task.id === "t5").due_at) - 1000,
    }),
  );
  assert.equal((readonlyHtml.match(/<article[^>]*draggable="true"/g) || []).length, 0, "只读时所有卡片都不可拖起");
});

const readWorkspaceBundle = () =>
  [
    read(collabDir, "CollabTasksWorkspace.tsx"),
    read(collabDir, "useCollabTaskActions.ts"),
    read(collabDir, "CollabWorkspaceModals.tsx"),
    read(collabDir, "CollabHeaderMenu.tsx"),
  ].join("\n");

test("稳定性门禁：切换目标竞态保护、完成自动重拉、边数变化重拟合、可继续添加目标、错误可重试、无演示数据残留", () => {
  const workspaceSource = readWorkspaceBundle();
  assert.match(workspaceSource, /goalIdRef\.current !== movingGoalId/);
  assert.match(workspaceSource, /goalIdRef\.current !== decideGoalId/);
  assert.match(workspaceSource, /to_status === "done"\)\) await refreshGraph\(\)/);
  // 连线图画布常驻挂载（只按目标 key 换），任务数 / 边数变化由画布内部触发重新适应画布
  assert.match(workspaceSource, /key=\{graph\.goal\.id\}/);
  const graphView = read(collabDir, "TaskGraphView.tsx");
  assert.match(graphView, /previousGraphSizeRef/);
  assert.match(graphView, /setFitNonce\(\(value\) => value \+ 1\)/);
  assert.match(workspaceSource, /添加目标/);
  assert.match(workspaceSource, /graphError \? \(/);
  assert.match(workspaceSource, /edges=\{edges\}/);
  assert.doesNotMatch(workspaceSource, /暂时没有读到任务数据/);
  assert.doesNotMatch(workspaceSource, /mockMode|mockProp|演示数据|mock=1|getCollabMockUsers/, "任务工作区不得再有任何演示数据 / Mock 分支");
});

test("列表视图：筛选胶囊齐全、表格按负责人/截止/状态/优先级展示、已解锁与逾期有标记、多负责人全名展示", () => {
  const fx = buildGraphFixture();
  const users = fx.users;
  const unlocked = logic.computeUnlockedTaskIds(fx.tasks, fx.edges);
  const now = Date.parse(fx.tasks.find((task) => task.id === "t4").due_at) + 1000;
  const html = renderToStaticMarkup(
    createElement(TaskListView, {
      tasks: fx.tasks,
      users,
      unlockedIds: unlocked,
      onOpenTask: () => {},
      now,
    }),
  );
  assert.match(html, /按负责人筛选/);
  assert.match(html, /按截止日期筛选/);
  assert.match(html, /按状态筛选/);
  assert.match(html, /全部负责人/);
  assert.match(html, /7 天内到期/);
  assert.match(html, /未设置截止/);
  assert.match(html, /共 8 项/);
  for (const heading of ["任务", "负责人", "截止时间", "状态", "优先级"]) {
    assert.match(html, new RegExp(`<th>${heading}</th>`));
  }
  assert.equal((html.match(/data-task-id=/g) || []).length, fx.tasks.length);
  assert.match(html, /首批三类核心文档入库[\s\S]*?已解锁/);
  assert.match(html, /上线复盘报告/);
  assert.match(html, />王可</);
  assert.match(html, />赵宁、陈默</, "多负责人任务在列表里展示全部（最多 3 个）姓名");
  assert.match(html, />未指派</);
  assert.match(html, /已逾期/);
  assert.match(html, /AI 拆解/);
});

test("任务详情弹窗（只读）：列出说明、负责人、截止时间与前后置任务", () => {
  const fx = buildGraphFixture();
  const task = fx.tasks.find((item) => item.id === "t7");
  const html = renderToStaticMarkup(
    createElement(TaskDetailModal, {
      task,
      tasks: fx.tasks,
      edges: fx.edges,
      users: fx.users,
      unlocked: false,
      onClose: () => {},
    }),
  );
  assert.match(html, /aria-label="任务详情"/);
  assert.match(html, /验收演练/);
  assert.match(html, /按验收清单逐项演练并记录问题。/);
  assert.match(html, /负责人/);
  assert.match(html, /赵宁/);
  assert.match(html, /前置任务/);
  assert.match(html, /完成权限矩阵与安全评审/);
  assert.match(html, /后续任务/);
  assert.match(html, /上线复盘报告/);
  assert.match(html, /AI 拆解/);
  assert.doesNotMatch(html, />编辑<\/button>/, "无编辑权限时不出现编辑按钮");
  assert.doesNotMatch(html, />删除<\/button>/, "无编辑权限时不出现删除按钮");
  assert.doesNotMatch(html, /添加前置任务/, "无编辑权限时不出现添加依赖入口");
  assert.doesNotMatch(html, /移除前置任务/);

  // 多负责人详情：展示全部负责人姓名
  const multiTask = fx.tasks.find((item) => item.id === "t4");
  const multiHtml = renderToStaticMarkup(
    createElement(TaskDetailModal, {
      task: multiTask,
      tasks: fx.tasks,
      edges: fx.edges,
      users: fx.users,
      unlocked: false,
      canEdit: true,
      onClose: () => {},
      onUpdate: async () => true,
      onDelete: async () => true,
      onAddEdge: async () => true,
      onDeleteEdge: async () => true,
    }),
  );
  assert.match(multiHtml, /赵宁、陈默/);
  assert.match(multiHtml, />编辑<\/button>/);
  assert.match(multiHtml, />删除<\/button>/);
  assert.match(multiHtml, /移除前置任务「冻结需求范围与验收标准」/, "可编辑时每条前置依赖有移除入口");
  assert.match(multiHtml, /移除后续任务「迁移旧版文档并校验版本血缘」/, "可编辑时每条后续依赖有移除入口");
  assert.match(multiHtml, /添加前置任务…/);
  assert.match(multiHtml, /添加后续任务…/);
  // 成环候选不得成为可添加依赖：t4 的下游 t5 不能再反指 t4（弹窗候选列表按 checkDependency 预检过滤）
  const t4Downstream = fx.edges.filter((edge) => edge.from_task_id === "t4").map((edge) => edge.to_task_id);
  assert.ok(t4Downstream.includes("t5"));
  assert.equal(logic.checkDependency(fx.edges, "t5", "t4").ok, false, "把下游 t5 加为 t4 的前置任务会形成环路，必须被预检拦下");
});

test("任务详情弹窗（真 CRUD 源码门禁）：编辑带 expected_version、删除二次确认、依赖增删都调真实客户端方法", () => {
  const modalSource = read(collabDir, "TaskDetailModal.tsx");
  assert.match(modalSource, /onUpdate\(task\.id, payload\)/);
  assert.match(modalSource, /payload\.assignee_user_ids = editAssigneeIds/);
  assert.match(modalSource, /payload\.status = status/);
  assert.match(modalSource, /payload\.priority = priority/);
  assert.match(modalSource, /payload\.due_at = fromDateTimeLocalValue\(dueValue\)/);
  assert.match(modalSource, /aria-label="确认删除任务"/);
  assert.match(modalSource, /确认删除/);
  assert.match(modalSource, /onDelete\(task\.id\)/);
  assert.match(modalSource, /addRelation\(value, task\.id\)/);
  assert.match(modalSource, /addRelation\(task\.id, value\)/);
  assert.match(modalSource, /removeRelation\(edge\.id\)/);
  assert.match(modalSource, /onAddEdge\(fromTaskId, toTaskId\)/);
  assert.match(modalSource, /onDeleteEdge\(edgeId\)/);
  assert.match(modalSource, /AssigneePicker/);
  assert.match(modalSource, /checkDependency\(edges/);

  const workspaceSource = readWorkspaceBundle();
  assert.match(workspaceSource, /client\.updateTask\(taskId, \{ \.\.\.payload, expected_version: current\.version \}\)/, "编辑必须带 expected_version 乐观锁");
  assert.match(workspaceSource, /toast\.success\("任务已更新"\)/);
  assert.match(workspaceSource, /status === 409 \|\| status === 404\) void refreshGraph\(\)/, "版本冲突 / 任务不存在时如实提示并重拉最新数据");
  assert.match(workspaceSource, /client\.deleteTask\(taskId\)/);
  assert.match(workspaceSource, /toast\.success\("任务已删除"\)/);
  assert.match(workspaceSource, /onUpdate=\{handleUpdateTask\}/);
  assert.match(workspaceSource, /onDelete=\{handleDeleteTask\}/);
  assert.match(workspaceSource, /key=\{detailTask\.id\}/, "切换任务时重置详情弹窗本地编辑态");
});

test("多负责人选择器：胶囊可点选、aria-pressed 表达选中、支持多选与上限提示", () => {
  const html = renderToStaticMarkup(
    createElement(AssigneePicker, {
      users: TEST_USERS,
      value: ["u_wang", "u_chen"],
      onChange: () => {},
    }),
  );
  assert.match(html, /role="group"/);
  assert.match(html, /aria-label="负责人（可多选）"/);
  assert.match(html, /已选 2 人/);
  assert.match(html, /aria-pressed="true"[^>]*aria-label="取消负责人：王可"/);
  assert.match(html, /aria-pressed="true"[^>]*aria-label="取消负责人：陈默"/);
  assert.match(html, /aria-pressed="false"[^>]*aria-label="指派负责人：林晓"/);
  assert.match(html, /aria-pressed="false"[^>]*aria-label="指派负责人：赵宁"/);

  const emptyHtml = renderToStaticMarkup(
    createElement(AssigneePicker, {
      users: [],
      value: [],
      onChange: () => {},
    }),
  );
  assert.match(emptyHtml, /未指派/);
  assert.match(emptyHtml, /暂无成员可选/);

  const createSource = read(collabDir, "TaskCreateModals.tsx");
  assert.match(createSource, /<AssigneePicker users=\{users\} value=\{assigneeIds\} onChange=\{setAssigneeIds\}/);
  assert.match(createSource, /assignee_user_ids: assigneeIds/);
});

test("AI 拆解入口：任务页可直接触发 Harness 运行并订阅真实进度，失败如实报错", () => {
  const workspaceSource = readWorkspaceBundle();
  assert.match(workspaceSource, /import \{[^}]*decideProposalAndResume[^}]*startHarnessRun[^}]*\} from "@\/lib\/space-chat-api"/);
  assert.match(workspaceSource, /startHarnessRun\(token, \{ drawer_id: drawerId, goal_id: goalId, room_id: null, prompt \}\)/);
  assert.match(workspaceSource, /useRunEventStream\(\{/);
  assert.match(workspaceSource, /<RunProgressCard state=\{stream\.state\} title="AI 拆解进度"[^>]*\/>/);
  assert.match(workspaceSource, /toast\.error\(\(err as Error\)\.message \|\| "启动 AI 拆解失败"\)/);
  assert.match(workspaceSource, /AI 拆解已开始，执行进度显示在任务页顶部/);
  assert.match(workspaceSource, /AI 已给出计划变更提案，请在待确认卡片里查看并确认/);
  assert.match(workspaceSource, /AI 协作运行失败：/);
  assert.match(workspaceSource, /setModal\("breakdown"\)/);
  assert.match(workspaceSource, /<AiBreakdownModal goalTitle=\{goal\.title\}/);
  assert.match(workspaceSource, /让 AI 拆解/);
  assert.match(workspaceSource, /data-testid="ai-run-progress"/);
  // 决定提案后跟随该 run 继续订阅（counter_propose 二轮重拆与新一轮 awaiting_approval 都能看到）
  assert.match(workspaceSource, /setActiveRunId\(target\.run_id\)/);
  assert.match(workspaceSource, /lastRunSigRef\.current = `waiting:\$\{proposalId\}`/);

  const modalHtml = renderToStaticMarkup(
    createElement(AiBreakdownModal, {
      goalTitle: "企业知识库 2.0 上线准备",
      onClose: () => {},
      onStart: async () => true,
    }),
  );
  assert.match(modalHtml, /aria-label="AI 拆解任务"/);
  assert.match(modalHtml, /让 AI 拆解任务/);
  assert.match(modalHtml, /目标「企业知识库 2.0 上线准备」/);
  assert.match(modalHtml, /补充要求（可选）/);
  assert.match(modalHtml, />开始拆解<\/button>/);
});

test("目标编辑与归档：编辑弹窗字段齐全、归档后只读且可恢复、提交调真实 PATCH /goals/{id}", () => {
  const fx = buildGraphFixture();
  const editHtml = renderToStaticMarkup(
    createElement(EditGoalModal, {
      goal: fx.goal,
      users: fx.users,
      onClose: () => {},
      onSave: async () => true,
    }),
  );
  assert.match(editHtml, /aria-label="编辑协作目标"/);
  assert.match(editHtml, /目标负责人/);
  assert.match(editHtml, /林晓/);
  assert.match(editHtml, />保存修改<\/button>/);
  assert.match(editHtml, /type="datetime-local"/);

  const workspaceSource = readWorkspaceBundle();
  assert.match(workspaceSource, /<EditGoalModal key=\{goal\.id\} goal=\{goal\} users=\{users\}/);
  assert.match(workspaceSource, /client\.updateGoal\(goal\.id, payload\)/);
  assert.match(workspaceSource, /client\.updateGoal\(goal\.id, \{ status: next \}\)/);
  assert.match(workspaceSource, /归档目标/);
  assert.match(workspaceSource, /恢复目标/);
  assert.match(workspaceSource, /确认归档目标/);
  assert.match(workspaceSource, /目标已归档，任务和提案都是只读状态/);
  assert.match(workspaceSource, /const goalLocked = goal\?\.status === "archived"/);
  assert.match(workspaceSource, /const hasEditCapability = canEdit \?\? capabilityCanEdit \?\? true;/);
  assert.match(workspaceSource, /const effectiveCanEdit = hasEditCapability && !goalLocked;/);
  assert.match(workspaceSource, /readOnly=\{!effectiveCanEdit\}/);
  assert.match(workspaceSource, /readOnlyText=\{goalLocked \? undefined :/);
  assert.match(workspaceSource, /目标已归档，恢复后才能调整任务状态/);
  assert.match(workspaceSource, /目标已归档，恢复后才能编辑任务/);
  assert.match(workspaceSource, /目标已归档，恢复后才能删除任务/);
  assert.match(workspaceSource, /目标已归档，恢复后才能处理提案/);
  assert.match(workspaceSource, /目标已归档，恢复后才能调整任务依赖/);

  const modalsSource = read(collabDir, "TaskCreateModals.tsx");
  assert.match(modalsSource, /payload\.owner_user_id = owner/);
  assert.match(modalsSource, /payload\.due_at = fromDateTimeLocalValue\(dueValue\)/);
});

test("只读成员能力守卫：无 edit_own 能力时不展示任何会 403 的写入口，提案卡也只读", () => {
  const workspaceSource = readWorkspaceBundle();
  // 目标级写入口（编辑 / 归档 / 恢复 / 添加目标 / 完成目标 / 新建目标）都以 hasEditCapability 守卫：
  // 页头「更多」菜单里的目标操作与空态 / 弹窗共用同一套能力判定。
  assert.match(workspaceSource, /const hasEditCapability = canEdit \?\? capabilityCanEdit \?\? true;/);
  assert.match(workspaceSource, /const effectiveCanEdit = hasEditCapability && !goalLocked;/);
  assert.match(workspaceSource, /if \(goal && graph && hasEditCapability\) \{/);
  assert.match(workspaceSource, /if \(hasEditCapability\) \{\s*goalMenuActions\.push\(\{\s*key: "add-goal"/);
  // 目标级按钮 / 弹窗条件：只用 effectiveCanEdit（= 有编辑权且未归档）或 hasEditCapability 守卫
  assert.match(workspaceSource, /const aiBreakdownButton = goal && graph && effectiveCanEdit \?/);
  assert.match(workspaceSource, /const createTaskButton = goal && graph && tasks\.length > 0 && effectiveCanEdit \?/);
  assert.match(workspaceSource, /\{allTasksDone && hasEditCapability && \(/);
  assert.match(workspaceSource, /\{modal === "goal" && hasEditCapability &&/);
  assert.match(workspaceSource, /\{modal === "task" && goal && effectiveCanEdit &&/);
  assert.match(workspaceSource, /\{modal === "editGoal" && goal && effectiveCanEdit &&/);
  assert.match(workspaceSource, /\{modal === "breakdown" && goal && effectiveCanEdit &&/);
  assert.match(workspaceSource, /\{modal === "archive" && goal && hasEditCapability &&/);
  // 提案卡：查看者只读 + 专属只读文案（说明没有编辑权限，而不是说目标已归档）
  assert.match(workspaceSource, /readOnly=\{!effectiveCanEdit\}/);
  assert.match(workspaceSource, /当前账号没有该协作空间的编辑权限，只能查看这条提案。/);
  // 归档横幅：无编辑权时只说明只读，不出现恢复按钮
  assert.match(workspaceSource, /目标已归档，任务和提案均为只读状态。/);
  const cardSource = read(collabDir, "PlanChangeProposalCard.tsx");
  assert.match(cardSource, /readOnlyText \|\| "目标已归档，恢复后才能处理这条提案。"/);
});

test("运行进度不误报：切换 runId 时清空旧状态，工作区只认当前 run 的事件状态", () => {
  const hookSource = read(srcRoot, "components", "run-progress", "useRunEventStream.ts");
  assert.match(hookSource, /setState\(\(prev\) => \(prev\.runId !== runId \? emptyRunProgress\(runId\) : prev\)\)/);
  const workspaceSource = read(collabDir, "CollabTasksWorkspace.tsx");
  assert.match(workspaceSource, /if \(stream\.state\.runId !== activeRunId\) return;/);
  assert.match(workspaceSource, /const sig = `\$\{stream\.state\.runId\}:\$\{status\}:/);
});

test("画布建依赖预检：自环 / 重复 / 成环给出中文原因，合法依赖放行", () => {
  const edges = [makeEdge("e1", "a", "b"), makeEdge("e2", "b", "c")];

  const self = logic.checkDependency(edges, "a", "a");
  assert.equal(self.ok, false);
  assert.equal(self.reason, "self");
  assert.match(self.message, /自己/);

  const duplicate = logic.checkDependency(edges, "a", "b");
  assert.equal(duplicate.ok, false);
  assert.equal(duplicate.reason, "duplicate");
  assert.match(duplicate.message, /已经有依赖/);

  const cycle = logic.checkDependency(edges, "c", "a");
  assert.equal(cycle.ok, false);
  assert.equal(cycle.reason, "cycle");
  assert.match(cycle.message, /环路/);

  assert.equal(logic.checkDependency(edges, "a", "c").ok, true, "跨层直连不形成环，应放行");
  assert.equal(logic.checkDependency(edges, "x", "y").ok, true, "无关任务之间新增依赖应放行");
});

test("画布坐标记忆：清洗非法坐标、只覆盖已保存节点、其余沿用自动布局", () => {
  assert.deepEqual(logic.sanitizeNodePositions(null), {});
  assert.deepEqual(logic.sanitizeNodePositions([1, 2]), {});
  assert.deepEqual(
    logic.sanitizeNodePositions({
      a: { x: 10.123, y: 20.456 },
      bad: { x: "10", y: 3 },
      nan: { x: Number.NaN, y: 1 },
      nope: 5,
    }),
    { a: { x: 10.12, y: 20.46 } },
    "只保留有限数值坐标并保留两位小数",
  );

  const layout = logic.layoutTaskGraph([makeTask("a"), makeTask("b")], [makeEdge("e1", "a", "b")]);
  const moved = logic.mergeNodePositions(layout.nodes, { a: { x: 400, y: 300 }, ghost: { x: 1, y: 2 } });
  assert.equal(moved.length, layout.nodes.length, "未知节点 id 不得混入布局结果");
  const movedA = moved.find((node) => node.id === "a");
  const movedB = moved.find((node) => node.id === "b");
  const originB = layout.nodes.find((node) => node.id === "b");
  assert.deepEqual({ x: movedA.x, y: movedA.y }, { x: 400, y: 300 }, "已拖动节点沿用本地坐标");
  assert.equal(movedB.x, originB.x, "未拖动节点保持 dagre 自动布局");
  assert.equal(movedB.y, originB.y);
  assert.equal(logic.mergeNodePositions(layout.nodes, null), layout.nodes, "没有本地坐标时原样返回自动布局");
});

test("画布搜索与状态筛选：关键词匹配标题/说明，叠加状态筛选，空条件返回全部", () => {
  const tasks = [
    makeTask("a", { title: "品牌视觉升级", description: "重做官网首屏", status: "in_progress" }),
    makeTask("b", { title: "线索看板", description: "官网表单接入", status: "todo" }),
    makeTask("c", { title: "合同模板", description: "法务审核", status: "done" }),
  ];

  assert.deepEqual([...logic.filterGraphTaskIds(tasks, "", "all")].sort(), ["a", "b", "c"]);
  assert.deepEqual([...logic.filterGraphTaskIds(tasks, " 官网 ", "all")].sort(), ["a", "b"]);
  assert.deepEqual([...logic.filterGraphTaskIds(tasks, "官网", "todo")], ["b"]);
  assert.deepEqual([...logic.filterGraphTaskIds(tasks, "", "done")], ["c"]);
  assert.equal(logic.filterGraphTaskIds(tasks, "不存在的词", "all").size, 0);
});

test("画布真接后端接口：工作区调 addEdge / deleteEdge 并回传 canEdit，空间壳透传编辑权能", () => {
  const workspaceSource = readWorkspaceBundle();
  assert.match(
    workspaceSource,
    /client\.addEdge\(targetGoalId, \{ from_task_id: fromTaskId, to_task_id: toTaskId \}\)/,
    "拖线建依赖必须调用真实 POST /goals/{id}/edges 客户端方法",
  );
  assert.match(workspaceSource, /client\.deleteEdge\(edgeId\)/, "删边必须调用真实 DELETE /edges/{id} 客户端方法");
  assert.match(workspaceSource, /toast\.success\("已建立任务依赖"\)/);
  assert.match(workspaceSource, /toast\.success\("已删除任务依赖"\)/);
  assert.match(workspaceSource, /await refreshGraph\(\)/, "成功落盘后必须重新拉取 graph 与后端对齐");
  assert.match(workspaceSource, /onAddEdge=\{handleAddEdge\}/);
  assert.match(workspaceSource, /onDeleteEdge=\{handleDeleteEdge\}/);
  assert.match(workspaceSource, /canEdit=\{effectiveCanEdit\}/);
  assert.match(workspaceSource, /capabilities\.includes\("edit_own"\)/);
  assert.match(workspaceSource, /listDrawers\(token\)/, "独立路由需从空间列表解析实时编辑能力");

  const hubSource = read(collabDir, "CollabSpaceHub.tsx");
  assert.match(hubSource, /canEdit=\{drawer\.capabilities\.includes\("edit_own"\)\}/, "空间壳需把当前账号编辑能力透传给任务工作区");
});

test("任务页确认提案会恢复 Harness 运行，并在页签激活/轮询时自动刷新待确认提案", () => {
  const workspaceSource = readWorkspaceBundle();
  assert.match(workspaceSource, /decideProposalAndResume\(token, drawerId, proposalId, action/);
  assert.match(workspaceSource, /runId: target\.run_id/);
  assert.match(workspaceSource, /通知 AI 继续执行失败/);
  assert.match(workspaceSource, /active\?: boolean/);
  assert.match(workspaceSource, /window\.setInterval\(\(\) => \{\s*void silentRefresh\(\);\s*\}, 5000\)/);
  assert.match(workspaceSource, /mutationSeqRef\.current !== seq/);
  assert.match(workspaceSource, /visibilitychange/);
  const hubSource = read(collabDir, "CollabSpaceHub.tsx");
  assert.match(hubSource, /active=\{tab === "tasks"\}/, "空间壳需把任务页当前是否可见透传给工作区");
});

/* ---------- 5. 第二轮产品化画布与工作台壳层 ---------- */

test("画布第二轮产品化：状态语义图标、图标工具栏、视图坞、筛选自动适配与可读缩放回退", () => {
  const source = read(collabDir, "TaskGraphView.tsx");
  for (const token of [
    "const STATUS_ICONS",
    "CircleDot",
    "CheckCircle2",
    "CircleAlert",
    "LockOpen",
    "Flag",
    "Calendar",
    "SMART_FIT_MIN_ZOOM = 0.48",
    "SMART_FIT_READABLE_ZOOM = 0.78",
    "SMART_FIT_MOBILE_ZOOM = 0.88",
    "initialDirectionRef",
    'window.innerWidth < NARROW_VIEWPORT_PX ? "TB" : "LR"',
    "previousFilterKeyRef",
    'filterActive ? `1:${Array.from(matchIds).sort().join(",")}` : "0:"',
    "void flowRef.current?.fitView({",
    "nodes: Array.from(matchIds).map((id) => ({ id }))",
    "draggingRef",
    "pendingNodeSyncRef",
    "handleNodeDragStart",
    "onNodeDoubleClick",
    "zoomPercent",
    "proOptions={{ hideAttribution: true }}",
    "showMiniMap",
    "StatusFilterMenu",
    "statusCounts",
    "collab-filter-menu",
    'aria-label="按状态筛选"',
    "CanvasHelp",
    "collab-help-pop",
    "SearchX",
    "没有匹配的任务",
    "清空筛选",
    "保存中…",
    'aria-label="删除依赖"',
    "Backspace",
  ]) {
    assert.ok(source.includes(token), `TaskGraphView 缺少第二轮能力：${token}`);
  }
  assert.match(
    source,
    /if \(directionRef\.current === "LR"\) \{\s*x = padding\.left - minX \* zoom;\s*y = scaledHeight <= availHeight \? padding\.top \+ \(availHeight - scaledHeight\) \/ 2 - minY \* zoom : padding\.top - minY \* zoom;\s*\} else \{/,
    "LR 可读回退只按是否够高居中，不得再用高度夹逼把缩放越缩越小",
  );
  assert.doesNotMatch(source, /collab-canvas-hint/, "旧常驻画布操作提示已移除，画布上不再常驻说明噪音");
  assert.doesNotMatch(source, /0 条待确认变更/);
});

test("工作台壳层第二轮：极简单行页头、内嵌目标条、条件待确认 chip、空间头与纯图标入口", () => {
  const workspaceSource = read(collabDir, "CollabTasksWorkspace.tsx");
  for (const token of [
    'className="collab-headrow"',
    'className="collab-headrow-context"',
    "collab-goal-switch",
    'label="目标说明"',
    "HeaderMoreMenu",
    'label = "更多操作"',
    "collab-contextbar",
    "collab-viewbar",
    "collab-pending-chip",
    "collab-graph-stats",
    "collab-ai-btn",
    "<AiMark",
    "const [refreshing, setRefreshing] = useState(false)",
    "if (refreshing) return;",
    "{tasks.length} 个任务",
    "{edges.length} 条依赖",
  ]) {
    assert.ok(workspaceSource.includes(token), `CollabTasksWorkspace 缺少第二轮壳层：${token}`);
  }
  assert.doesNotMatch(workspaceSource, /PageHeader/, "独立任务页页头已改为自绘极简单行头，不再使用重型 PageHeader");
  assert.match(
    workspaceSource,
    /\{proposals\.length > 0 && \(\s*<span className="collab-pending-chip">/,
    "待确认 chip 只在真的有待确认提案时渲染",
  );
  assert.doesNotMatch(workspaceSource, /0 条待确认变更/);

  const hubSource = read(collabDir, "CollabSpaceHub.tsx");
  for (const token of ["collab-hub-bar", "collab-hub-tabs", "项目文件", "ProjectFilesPane", "去云盘打开完整目录", "embedded"]) {
    assert.ok(hubSource.includes(token), `CollabSpaceHub 缺少新版细页头/项目文件区：${token}`);
  }
  assert.doesNotMatch(hubSource, /collab-hub-head|onOpenFiles|DrawerWorkspace/, "旧的大标题条、跳页入口与重复嵌入 DrawerWorkspace 已移除");
  assert.match(hubSource, /type CollabHubTab = "tasks" \| "chat" \| "files"/, "协作办公页签应为 协作任务 / 轻群聊 / 项目文件 三个原地视图");
  const mainPageSource = read(srcRoot, "app", "page.tsx");
  assert.doesNotMatch(mainPageSource, /当前空间视图/, "左栏不再重复一套空间视图菜单");
  const shellSource = read(collabDir, "SpaceStandaloneShell.tsx");
  for (const token of ["collab-hub-bar", "collab-hub-tabs", "返回工作台"]) {
    assert.ok(shellSource.includes(token), `独立深链页薄壳缺少统一页头：${token}`);
  }
  for (const routePath of [["app", "spaces", "[drawerId]", "tasks", "page.tsx"], ["app", "spaces", "[drawerId]", "chat", "page.tsx"]]) {
    const routeSource = read(srcRoot, ...routePath);
    assert.match(routeSource, /SpaceStandaloneShell/, "独立深链页必须套统一薄壳");
    assert.match(routeSource, /embedded/, "独立深链页工作区应以嵌入态渲染，不再重复大标题头");
  }
});

test("第二轮样式门禁：视图坞、筛选菜单、帮助气泡、14px 连接点、内嵌平板高度与响应式降级", () => {
  const css = read(collabDir, "collab-tasks.css");
  for (const token of [
    ".collab-canvas-dock",
    ".collab-dock-btn",
    ".collab-dock-zoom",
    ".collab-filter-menu",
    ".collab-filter-summary",
    ".collab-help-pop",
    ".collab-canvas-saving",
    ".collab-canvas-empty",
    ".collab-canvas-hud",
    ".collab-minimap",
    ".collab-node-unlocked",
  ]) {
    assert.ok(css.includes(token), `collab-tasks.css 缺少第二轮样式：${token}`);
  }
  assert.match(css, /\.collab-task-handle \{[\s\S]*?width: 14px;[\s\S]*?height: 14px;/, "连接点尺寸须为 14px 便于抓取");
  assert.match(
    css,
    /@media \(max-width: 899px\) \{[\s\S]*?\.collab-headrow \{[\s\S]*?"title actions"[\s\S]*?"context context"/,
    "899px 以下页头切两行，避免目标上下文被挤到孤立换行",
  );
  assert.match(
    css,
    /@media \(min-width: 768px\) and \(max-width: 1023px\) \{\s*\.collab-tasks-embedded \.collab-flow \{\s*height: clamp\(420px, calc\(100dvh - 342px\), 760px\);/,
    "内嵌平板画布高度须扣掉壳层与底部移动导航",
  );
  assert.match(
    css,
    /@media \(max-width: 1023px\) \{[\s\S]*?\.collab-help-pop \{\s*left: -156px;/,
    "窄屏帮助气泡左移量须收窄，避免出界",
  );
  assert.match(css, /@media \(prefers-reduced-motion: reduce\)/);
  assert.doesNotMatch(css, /backdrop-filter/, "不得用毛玻璃");
  assert.doesNotMatch(css, /\.collab-node-unlocked \{[^}]*var\(--brand-soft\)/, "已解锁角标改为低饱和绿色轻底，不再用蓝色块抢戏");
});
