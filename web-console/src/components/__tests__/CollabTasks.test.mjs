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
const srcRoot = path.join(consoleRoot, "src");
const collabDir = path.join(srcRoot, "components", "collab-tasks");

const {
  createCollabTasksApi,
  isCollabMockEnabled,
  resetCollabMockStore,
  getCollabMockUsers,
} = require(path.join(srcRoot, "lib", "collab-tasks-api.ts"));
const logic = require(path.join(collabDir, "collabTasksLogic.ts"));

const { createElement } = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const { PlanChangeProposalCard } = require(path.join(collabDir, "PlanChangeProposalCard.tsx"));
const { KanbanView } = require(path.join(collabDir, "KanbanView.tsx"));
const { TaskListView } = require(path.join(collabDir, "TaskListView.tsx"));
const { TaskDetailModal } = require(path.join(collabDir, "TaskDetailModal.tsx"));

const read = (...parts) => fs.readFileSync(path.join(...parts), "utf8");

async function freshClient() {
  resetCollabMockStore();
  return createCollabTasksApi({ token: null, drawerId: "drawer_demo", mock: true });
}

function makeTask(id, overrides = {}) {
  const now = Date.parse("2027-01-01T00:00:00Z");
  return {
    id,
    tenant_id: "t",
    drawer_id: "d",
    goal_id: "g",
    title: `任务 ${id}`,
    description: "",
    assignee_user_id: null,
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
}

function makeEdge(id, from, to) {
  return { id, tenant_id: "t", drawer_id: "d", goal_id: "g", from_task_id: from, to_task_id: to };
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
  assert.match(route, /mock=\{mockValue === "1"\}/);
  assert.match(route, /await params/);

  const files = fs.readdirSync(collabDir).filter((name) => /\.(tsx?|css)$/.test(name));
  assert.ok(files.length >= 8, "collab-tasks 目录应包含逻辑、Mock、样式与三视图组件");
  for (const name of files) {
    const source = read(collabDir, name);
    assert.doesNotMatch(source, /dangerouslySetInnerHTML/, `${name} 不得使用 dangerouslySetInnerHTML`);
    if (name.endsWith(".tsx")) {
      assert.doesNotMatch(source, /<select[\s>]/, `${name} 不得裸写原生 select（统一用 MenuSelect）`);
      assert.doesNotMatch(source, /!important/, `${name} 不得用 !important 补丁`);
      // 设计系统 v4：Lucide 图标统一 strokeWidth=1.75；不得裸写黑白透明度底色，统一走 --fill-subtle 等 token
      for (const match of source.matchAll(/strokeWidth=\{([0-9.]+)\}/g)) {
        assert.equal(Number(match[1]), 1.75, `${name} 图标 strokeWidth 必须为 1.75`);
      }
      assert.doesNotMatch(source, /bg-(black|white)\/\[/, `${name} 不得裸写 bg-black/white 透明度底色`);
      // 设计系统 v4：字号阶梯最低 11px；Lucide 图标尺寸只用 14/16/18/20/24
      assert.doesNotMatch(source, /text-\[10px\]/, `${name} 不得用 10px 字号`);
      assert.doesNotMatch(source, /\bh-3 w-3\b/, `${name} 图标尺寸不得用 12px`);
    }
    if (name.endsWith(".css")) {
      assert.doesNotMatch(source, /#[0-9a-fA-F]{3,8}\b/, `${name} 不得裸写 hex，必须用设计系统 token`);
    }
    // 不得引入任何第三方竞品品牌词
    assert.doesNotMatch(source, /(trello|jira|asana|\bnotion\b|\bmiro\b|clickup|monday\.com|basecamp|airtable|wrike|smartsheet)/i, `${name} 出现竞品品牌词`);
  }
});

test("技术选型：连线图用 @xyflow/react + @dagrejs/dagre；数据层严格对齐契约路径与字段", () => {
  const graphView = read(collabDir, "TaskGraphView.tsx");
  assert.match(graphView, /from "@xyflow\/react"/);
  assert.match(graphView, /MarkerType\.ArrowClosed/);
  assert.match(graphView, /onlyRenderVisibleElements/);
  assert.match(graphView, /nodesDraggable=\{false\}/);
  assert.match(graphView, /elementsSelectable=\{false\}/);
  assert.match(graphView, /nodesFocusable=\{false\}/);
  assert.match(graphView, /layoutTaskGraph/);
  assert.match(graphView, /traceDependencyChain/);
  assert.match(graphView, /FlowingTaskEdge/);
  assert.match(graphView, /MiniMap/);
  assert.match(graphView, /onNodeClick=/);
  assert.match(graphView, /Controls/);
  assert.match(graphView, /Background/);
  // v13 的 fitView padding 数字按 px 解析：必须是正像素值或带单位字符串，禁止写成 0.18 这类小数比例
  const fitPadding = graphView.match(/fitViewOptions=\{\{\s*padding:\s*([^,}]+)/);
  assert.ok(fitPadding, "连线图必须配置 fitViewOptions.padding");
  assert.match(fitPadding[1].trim(), /^([1-9]\d*|"\d+%")$/, "fitView padding 必须是正像素数或百分比字符串");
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
  ]) {
    assert.ok(api.includes(fragment), `数据层缺少契约片段：${fragment}`);
  }
  // 经核对 Lane A kernel 实际注册路径为 /proposals（不带尾斜杠）；客户端不得再拼尾斜杠以免直连后端吃 307
  assert.ok(!api.includes('"/proposals/"') && !api.includes("`/proposals/`"), "客户端不得使用 /proposals/ 尾斜杠");
  // 冻结 JSON Schema 的 TaskChange 顶层 additionalProperties=false：不得自造顶层 edge_id 字段
  assert.doesNotMatch(api, /^\s*edge_id\?: string;\s*$/m, "TaskChange 顶层不得定义 edge_id");
  assert.equal(isCollabMockEnabled("?mock=1"), true);
  assert.equal(isCollabMockEnabled("?drawer=1&mock=1&x=2"), true);
  assert.equal(isCollabMockEnabled("?mock=0"), false);
  assert.equal(isCollabMockEnabled(""), false);
});

test("光影画布依赖链追踪：点击中间节点准确高亮全部上游与下游节点和边", () => {
  const edges = [
    makeEdge("e1", "a", "b"),
    makeEdge("e2", "b", "c"),
    makeEdge("e3", "c", "d"),
    makeEdge("e4", "x", "y"),
  ];
  const chain = logic.traceDependencyChain("c", edges);
  assert.equal(chain.focusedId, "c");
  assert.deepEqual([...chain.upstreamNodeIds].sort(), ["a", "b"]);
  assert.deepEqual([...chain.downstreamNodeIds].sort(), ["d"]);
  assert.deepEqual([...chain.upstreamEdgeIds].sort(), ["e1", "e2"]);
  assert.deepEqual([...chain.downstreamEdgeIds].sort(), ["e3"]);
});

test("友好错误：后端 uuid_parsing（如误访问 /spaces/demo/tasks）转成中文指引", async () => {
  const apiClient = createCollabTasksApi({
    token: "tok",
    drawerId: "demo",
    mock: false,
    fetchImpl: async () => ({
      ok: false,
      status: 422,
      json: async () => ({
        detail: [{ type: "uuid_parsing", loc: ["path", "drawer_id"], msg: "Input should be a valid UUID" }],
      }),
    }),
  });
  await assert.rejects(() => apiClient.listGoals(), /无效的协作空间 ID.*mock=1/);
});

/* ---------- 2. Mock 数据层契约 ---------- */

test("数据层契约：graph 返回 goal/tasks/edges/proposals_pending，字段名与枚举全按 01-contracts-spec", async () => {
  const client = await freshClient();
  const goals = await client.listGoals();
  assert.equal(goals.length, 1);
  assert.equal(goals[0].id, "goal_launch");
  assert.equal(goals[0].status, "active");
  assert.ok("owner_user_id" in goals[0] && "origin_id" in goals[0]);

  const graph = await client.getGraph("goal_launch");
  assert.deepEqual(Object.keys(graph).sort(), ["edges", "goal", "proposals_pending", "tasks"]);
  assert.equal(graph.tasks.length, 8);
  assert.equal(graph.edges.length, 11);
  assert.equal(graph.proposals_pending.length, 2);
  const task = graph.tasks.find((item) => item.id === "t6");
  assert.equal(task.status, "todo");
  assert.equal(task.source_kind, "ai_breakdown");
  assert.ok("kanban_order" in task && "version" in task && "assignee_user_id" in task);
  const pending = graph.proposals_pending.find((item) => item.id === "prop_plan_1");
  assert.equal(pending.status, "pending");
  assert.equal(graph.proposals_pending[0].id, "prop_plan_1", "待确认提案按 created_at 倒序（与后端一致，未过期优先展示）");
  assert.ok(Array.isArray(pending.changes_json));
  assert.ok(pending.changes_json.some((change) => change.op === "update_task" && change.before && change.after));
  // 契约冻结的 PlanChangeItem 顶层只允许 op / task_id / before / after（additionalProperties=false）
  for (const change of pending.changes_json) {
    for (const key of Object.keys(change)) {
      assert.ok(["op", "task_id", "before", "after"].includes(key), `changes_json 条目出现契约外字段 ${key}`);
    }
  }
  assert.deepEqual(logic.computeUnlockedTaskIds(graph.tasks, graph.edges), ["t6"]);

  await assert.rejects(() => client.getGraph("missing_goal"), (err) => err.status === 404);
});

test("乐观锁与状态流转：expected_version 过期返回 409，成功更新后 version 递增", async () => {
  const client = await freshClient();
  await assert.rejects(
    () => client.updateTask("t6", { status: "in_progress", kanban_order: 0, expected_version: 99 }),
    (err) => err.status === 409,
  );
  const updated = await client.updateTask("t6", { status: "in_progress", kanban_order: 0, expected_version: 1 });
  assert.equal(updated.status, "in_progress");
  assert.equal(updated.version, 2);
  const graph = await client.getGraph("goal_launch");
  assert.equal(graph.tasks.find((item) => item.id === "t6").status, "in_progress");
  assert.equal(graph.tasks.find((item) => item.id === "t6").version, 2);
  // 旧版本号再次提交必须被拒绝
  await assert.rejects(
    () => client.updateTask("t6", { status: "done", expected_version: 1 }),
    (err) => err.status === 409,
  );
});

test("依赖成环拒绝：A→B→A 与自依赖被 409/422 拦截，正常新增与删除依赖生效", async () => {
  const client = await freshClient();
  // t8 已是 t1 的末端下游：再加 t8 → t1 会成环
  await assert.rejects(() => client.addEdge("goal_launch", { from_task_id: "t8", to_task_id: "t1" }), (err) => err.status === 409);
  await assert.rejects(() => client.addEdge("goal_launch", { from_task_id: "t7", to_task_id: "t7" }), (err) => err.status === 422);
  await assert.rejects(() => client.addEdge("goal_launch", { from_task_id: "t1", to_task_id: "t4" }), (err) => err.status === 409);

  const edge = await client.addEdge("goal_launch", { from_task_id: "t6", to_task_id: "t7" });
  assert.ok(edge.id && edge.from_task_id === "t6" && edge.to_task_id === "t7");
  let graph = await client.getGraph("goal_launch");
  assert.equal(graph.edges.length, 12);
  await client.deleteEdge(edge.id);
  graph = await client.getGraph("goal_launch");
  assert.equal(graph.edges.length, 11);
  await assert.rejects(() => client.deleteEdge("missing"), (err) => err.status === 404);
});

test("提案过期作废：now() > expires_at 时 409、置为 expired、原计划纹丝不动", async () => {
  const client = await freshClient();
  const before = await client.getGraph("goal_launch");
  await assert.rejects(
    () => client.decideProposal("prop_plan_expired", { action: "approve" }),
    (err) => err.status === 409 && /已作废/.test(err.message),
  );
  const proposals = await client.listProposals();
  assert.equal(proposals.find((item) => item.id === "prop_plan_expired").status, "expired");
  const after = await client.getGraph("goal_launch");
  assert.deepEqual(after.tasks, before.tasks, "过期提案不得改动任务");
  assert.equal(after.proposals_pending.some((item) => item.id === "prop_plan_expired"), false);
  // 再次确认已作废提案仍被 409 拦截
  await assert.rejects(() => client.decideProposal("prop_plan_expired", { action: "reject" }), (err) => err.status === 409);
});

test("任务完成自动解锁：置为 done 时 blocked 下游转 todo 并递增 version，todo 不变，waiting_approval 不动", async () => {
  const client = await freshClient();
  const before = await client.getGraph("goal_launch");
  assert.equal(before.tasks.find((task) => task.id === "t5").status, "blocked");
  const t4 = before.tasks.find((task) => task.id === "t4");
  assert.equal(t4.status, "in_progress");

  await client.updateTask("t4", { status: "done", expected_version: t4.version });
  const after = await client.getGraph("goal_launch");
  const t5 = after.tasks.find((task) => task.id === "t5");
  assert.equal(t5.status, "todo", "全部前置完成后 blocked 下游应自动转 todo");
  assert.equal(t5.version, 2, "blocked → todo 状态变更必须递增 version，避免下游拿着旧版本号吃 409");
  assert.equal(after.tasks.find((task) => task.id === "t6").status, "todo");
  assert.equal(after.tasks.find((task) => task.id === "t6").version, 1, "本就是 todo 的任务不重复升版");
  assert.equal(after.tasks.find((task) => task.id === "t7").status, "waiting_approval");
  assert.ok(logic.computeUnlockedTaskIds(after.tasks, after.edges).includes("t5"));
});

test("Mock 提案落盘事务性：中途失败整体回滚；remove_edge 按契约 before.edge_id 生效", async () => {
  const client = await freshClient();
  const before = await client.getGraph("goal_launch");
  const expiresAt = new Date(Date.now() + 60_000).toISOString();
  const broken = await client.createProposal({
    goal_id: "goal_launch",
    idempotency_key: "bad_tx",
    summary: "先新增再改不存在的任务",
    changes_json: [
      { op: "create_task", task_id: "temp_bad", after: { title: "临时任务", status: "todo" } },
      { op: "update_task", task_id: "missing_task", after: { title: "不会成功" } },
    ],
    expires_at: expiresAt,
  });
  await assert.rejects(() => client.decideProposal(broken.id, { action: "approve" }), (err) => err.status === 409);
  const afterBroken = await client.getGraph("goal_launch");
  assert.equal(afterBroken.tasks.length, before.tasks.length, "失败必须回滚已创建的任务");
  assert.equal(afterBroken.edges.length, before.edges.length);
  assert.equal(afterBroken.proposals_pending.find((item) => item.id === broken.id).status, "pending", "失败后提案保持 pending 供重试");

  // remove_edge：不传顶层 edge_id（契约禁止），边 ID 放 before.edge_id
  const removal = await client.createProposal({
    goal_id: "goal_launch",
    idempotency_key: "remove_e1",
    summary: "移除依赖 e1",
    changes_json: [{ op: "remove_edge", before: { edge_id: "e1" } }],
    expires_at: expiresAt,
  });
  await client.decideProposal(removal.id, { action: "approve" });
  const afterRemove = await client.getGraph("goal_launch");
  assert.equal(afterRemove.edges.length, before.edges.length - 1);
  assert.equal(afterRemove.edges.some((edge) => edge.id === "e1"), false);
});

test("同意提案：单次决定内应用 update_task / create_task / add_edge，并记录决策人", async () => {
  const client = await freshClient();
  const decided = await client.decideProposal("prop_plan_1", { action: "approve" });
  assert.equal(decided.status, "approved");
  assert.ok(decided.decided_by_user_id && decided.decided_at);

  const graph = await client.getGraph("goal_launch");
  const t7 = graph.tasks.find((item) => item.id === "t7");
  assert.equal(t7.title, "验收演练与回滚演练");
  assert.equal(t7.assignee_user_id, "u_wang");
  assert.equal(t7.version, 2);
  const created = graph.tasks.find((item) => item.id === "t9");
  assert.ok(created, "同意后应落盘新任务 t9");
  assert.equal(created.title, "上线前数据备份演练");
  assert.equal(created.assignee_user_id, "u_chen");
  assert.equal(created.source_kind, "ai_breakdown");
  assert.equal(created.kanban_order, 2, "新任务追加到待办列末尾，不能与已有任务序号撞车");
  assert.ok(graph.edges.some((edge) => edge.from_task_id === "t4" && edge.to_task_id === "t9"), "同意后应落盘新依赖 t4→t9");
  assert.equal(graph.proposals_pending.some((item) => item.id === "prop_plan_1"), false);
});

test("我来说怎么改 / 拒绝：意见必填，状态分别落为 counter_proposed / rejected；创建提案幂等", async () => {
  const client = await freshClient();
  await assert.rejects(
    () => client.decideProposal("prop_plan_1", { action: "counter_propose", counter_note: "   " }),
    (err) => err.status === 422,
  );
  const countered = await client.decideProposal("prop_plan_1", { action: "counter_propose", counter_note: "把验收拆成两步，截止顺延到周五" });
  assert.equal(countered.status, "counter_proposed");
  assert.equal(countered.counter_note, "把验收拆成两步，截止顺延到周五");
  await assert.rejects(
    () => client.decideProposal("prop_plan_1", { action: "approve" }),
    (err) => err.status === 409,
  );

  const payload = {
    goal_id: "goal_launch",
    idempotency_key: "idem_key_1",
    summary: "补充一条复盘任务",
    changes_json: [{ op: "create_task", after: { title: "整理改进项清单", status: "todo", priority: "medium" } }],
    expires_at: new Date(Date.now() + 10 * 60 * 1000).toISOString(),
  };
  const first = await client.createProposal(payload);
  const second = await client.createProposal(payload);
  assert.equal(first.id, second.id, "idempotency_key 重复应幂等返回同一提案");
  const another = await client.createProposal({ ...payload, idempotency_key: "idem_key_2" });
  assert.equal(another.status, "pending");
  // 已处理过的提案不能再次改判
  await assert.rejects(() => client.decideProposal("prop_plan_1", { action: "reject" }), (err) => err.status === 409);
  const rejected = await client.decideProposal(another.id, { action: "reject" });
  assert.equal(rejected.status, "rejected");
});

test("新建目标 / 新建任务：进入当前目标并返回完整字段", async () => {
  const client = await freshClient();
  const goal = await client.createGoal({ title: "年度资料归档", description: "把散落文档收拢", status: "active" });
  assert.equal(goal.title, "年度资料归档");
  assert.equal(goal.drawer_id, "drawer_demo");
  const task = await client.createTask("goal_launch", { title: "补充回滚脚本", status: "todo", priority: "high", assignee_user_id: "u_wang" });
  assert.equal(task.goal_id, "goal_launch");
  assert.equal(task.source_kind, "manual");
  assert.equal(task.kanban_order, 2, "追加到待办列末尾");
  assert.equal(task.version, 1);
  await assert.rejects(() => client.createTask("goal_launch", { title: "   " }), (err) => err.status === 422);
  await assert.rejects(() => client.createGoal({ title: "" }), (err) => err.status === 422);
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
  assert.ok(logic.TASK_NODE_HEIGHT >= 92, "任务节点高度至少 92px");
  assert.equal(lr.nodes[0].height, logic.TASK_NODE_HEIGHT);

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
  assert.ok(multiLr.width < 980, "单链 3 层 + 4 节点宽度不应因隐形根虚增一整列");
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
  const client = await freshClient();
  const graph = await client.getGraph("goal_launch");
  const users = getCollabMockUsers();
  const taskById = new Map(graph.tasks.map((task) => [task.id, task]));
  const proposal = graph.proposals_pending.find((item) => item.id === "prop_plan_1");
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
  const edgeById = new Map(graph.edges.map((edge) => [edge.id, edge]));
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

/* ---------- 4. SSR 渲染验收 ---------- */

test("确认卡（有效）：展示改前 → 改后差异、倒计时、两个按钮；到期后整卡灰化且提示已作废原计划不变", async () => {
  const client = await freshClient();
  const graph = await client.getGraph("goal_launch");
  const users = getCollabMockUsers();
  const active = graph.proposals_pending.find((item) => item.id === "prop_plan_1");
  const expired = graph.proposals_pending.find((item) => item.id === "prop_plan_expired");

  const activeHtml = renderToStaticMarkup(
    createElement(PlanChangeProposalCard, {
      proposal: active,
      tasks: graph.tasks,
      users,
      edges: graph.edges,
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
      tasks: graph.tasks,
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
      tasks: graph.tasks,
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

test("看板视图：五列齐全、计数正确、已解锁任务高亮并带“已解锁”标签、卡片含状态流转与上下移控件", async () => {
  const client = await freshClient();
  const graph = await client.getGraph("goal_launch");
  const users = getCollabMockUsers();
  const unlocked = logic.computeUnlockedTaskIds(graph.tasks, graph.edges);
  const html = renderToStaticMarkup(
    createElement(KanbanView, {
      tasks: graph.tasks,
      users,
      unlockedIds: unlocked,
      movingTaskId: null,
      onMove: () => {},
      onOpenTask: () => {},
      now: Date.parse(graph.tasks.find((task) => task.id === "t5").due_at) - 1000,
    }),
  );
  for (const label of ["待办", "进行中", "待审批", "已完成", "受阻"]) {
    assert.match(html, new RegExp(`aria-label="${label}列"`), `缺少 ${label} 列`);
  }
  assert.equal((html.match(/data-task-id=/g) || []).length, graph.tasks.length);
  assert.match(html, /data-task-id="t6"[\s\S]*?已解锁/);
  assert.match(html, /<article[^>]*data-task-id="t6"[^>]*class="[^"]*border-\[var\(--brand\)\]/);
  assert.doesNotMatch(html, /<article[^>]*data-task-id="t4"[^>]*class="[^"]*border-\[var\(--brand\)\]/);
  assert.match(html, /aria-label="调整「首批三类核心文档入库」的状态"/);
  assert.match(html, /aria-label="上移「首批三类核心文档入库」"/);
  assert.match(html, /aria-label="下移「首批三类核心文档入库」"/);
  assert.match(html, />林晓</);
  assert.match(html, /AI 拆解/);
  assert.doesNotMatch(html, /<select(?![^>]*class="sr-only")/, "可见原生 select 不允许裸露");
  // 原生拖拽：卡片可拖起，列可接收落点；保留下拉与上下移作为键盘/触屏备选
  assert.equal((html.match(/<article[^>]*draggable="true"/g) || []).length, graph.tasks.length);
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
      tasks: graph.tasks,
      users,
      unlockedIds: unlocked,
      movingTaskId: "t4",
      onMove: () => {},
      onOpenTask: () => {},
      now: Date.parse(graph.tasks.find((task) => task.id === "t5").due_at) - 1000,
    }),
  );
  assert.equal((busyHtml.match(/<article[^>]*draggable="true"/g) || []).length, 0, "落盘期间所有卡片都应禁止拖起");
  assert.match(busyHtml, /<article[^>]*data-task-id="t4"[^>]*opacity-70/);
  assert.doesNotMatch(busyHtml, /<article[^>]*data-task-id="t6"[^>]*opacity-70/);
});

test("稳定性门禁：切换目标竞态保护、完成自动重拉、边数变化重拟合、可继续添加目标、错误可重试", () => {
  const workspaceSource = read(collabDir, "CollabTasksWorkspace.tsx");
  assert.match(workspaceSource, /goalIdRef\.current !== movingGoalId/);
  assert.match(workspaceSource, /goalIdRef\.current !== decideGoalId/);
  assert.match(workspaceSource, /to_status === "done"\)\) await refreshGraph\(\)/);
  assert.match(workspaceSource, /\$\{graph\.goal\.id\}:\$\{tasks\.length\}:\$\{edges\.length\}/);
  assert.match(workspaceSource, /添加目标/);
  assert.match(workspaceSource, /graphError \? \(/);
  assert.match(workspaceSource, /edges=\{edges\}/);
  assert.doesNotMatch(workspaceSource, /暂时没有读到任务数据/);
});

test("列表视图：筛选胶囊齐全、表格按负责人/截止/状态/优先级展示、已解锁与逾期有标记", async () => {
  const client = await freshClient();
  const graph = await client.getGraph("goal_launch");
  const users = getCollabMockUsers();
  const unlocked = logic.computeUnlockedTaskIds(graph.tasks, graph.edges);
  const now = Date.parse(graph.tasks.find((task) => task.id === "t4").due_at) + 1000;
  const html = renderToStaticMarkup(
    createElement(TaskListView, {
      tasks: graph.tasks,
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
  assert.equal((html.match(/data-task-id=/g) || []).length, graph.tasks.length);
  assert.match(html, /首批三类核心文档入库[\s\S]*?已解锁/);
  assert.match(html, /上线复盘报告/);
  assert.match(html, />王可</);
  assert.match(html, />未指派</);
  assert.match(html, /已逾期/);
  assert.match(html, /AI 拆解/);
});

test("任务详情弹窗：列出说明、负责人、截止时间与前后置任务", async () => {
  const client = await freshClient();
  const graph = await client.getGraph("goal_launch");
  const users = getCollabMockUsers();
  const task = graph.tasks.find((item) => item.id === "t7");
  const html = renderToStaticMarkup(
    createElement(TaskDetailModal, {
      task,
      tasks: graph.tasks,
      edges: graph.edges,
      users,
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
});
