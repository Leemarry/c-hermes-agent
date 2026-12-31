import type {
  AgentHubDelegationGrant,
  AgentHubItem,
  AgentHubModelUpdate,
  AgentHubWizardRequest,
  AgentRolePreset,
  StewardScope,
  SystemCapabilities,
} from "@/lib/types";
export const ROLE_PRESET_CARDS: Array<{
  id: AgentRolePreset;
  label: string;
  defaultName: string;
  avatar: string;
  description: string;
  defaultPrompt: string;
  defaultSkills: string[];
}> = [
  {
    id: "default",
    label: "默认助手",
    defaultName: "我的助手",
    avatar: "default",
    description: "通用企业知识助手，适合日常查资料、读文档与协同办公。",
    defaultPrompt: "你是我的企业知识助手，请基于我有权限的抽屉和知识库回答问题，并给出可追溯的引用来源。",
    defaultSkills: ["kb.search", "wiki.cite"],
  },
  {
    id: "pm",
    label: "产品经理",
    defaultName: "产品经理助手",
    avatar: "pm",
    description: "需求分析、竞品研究、PRD 撰写与项目推进。",
    defaultPrompt:
      "你是一名资深产品经理，擅长需求分析、竞品研究、PRD 撰写与项目推进。回答时优先引用企业知识库中的资料。",
    defaultSkills: ["kb.search", "wiki.cite", "file.read", "approval.assist"],
  },
  {
    id: "developer",
    label: "程序员",
    defaultName: "程序员助手",
    avatar: "developer",
    description: "代码阅读、方案设计、缺陷排查与技术文档整理。",
    defaultPrompt: "你是一名严谨的软件工程师，擅长代码阅读、方案设计、缺陷排查与技术文档整理，并标注引用来源。",
    defaultSkills: ["kb.search", "file.read", "wiki.cite", "file.upload"],
  },
  {
    id: "designer",
    label: "设计师",
    defaultName: "设计师助手",
    avatar: "designer",
    description: "视觉评审、交互梳理与设计规范检查。",
    defaultPrompt: "你是一名注重体验与规范的设计师，擅长视觉评审、交互梳理与设计系统一致性检查。",
    defaultSkills: ["kb.search", "file.read", "kb.vision", "design.review"],
  },
  {
    id: "analyst",
    label: "行业分析师",
    defaultName: "行业分析师助手",
    avatar: "analyst",
    description: "资料检索、数据对比、趋势判断与研究报告。",
    defaultPrompt: "你是一名行业分析师，擅长资料检索、数据对比、趋势判断与结构化研究报告。",
    defaultSkills: ["kb.search", "file.read", "data.analyze", "research.synthesis"],
  },
  {
    id: "research",
    label: "投研助理",
    defaultName: "投研助理",
    avatar: "research",
    description: "公司研究、财务要点提取、风险提示与投研纪要。",
    defaultPrompt: "你是一名投研助理，擅长公司研究、财务要点提取、风险提示与投研纪要整理。",
    defaultSkills: ["kb.search", "file.read", "data.analyze", "wiki.cite"],
  },
  { id: "custom", label: "自定义", defaultName: "", avatar: "custom", description: "从空白开始，自己填写名称、人设提示词与技能。", defaultPrompt: "", defaultSkills: [], },
];
export const SKILL_OPTIONS: Array<{ id: string; label: string; description: string }> = [
  { id: "kb.search", label: "知识库检索", description: "在企业知识库与 Wiki 中检索资料" },
  { id: "wiki.cite", label: "Wiki 引用与溯源", description: "引用知识页并展示来源" },
  { id: "file.read", label: "文件解读", description: "读取文件摘要、正文与图片 OCR" },
  { id: "file.upload", label: "资料上传整理", description: "整理并上传资料到已有权限的抽屉" },
  { id: "approval.assist", label: "审批草稿辅助", description: "整理审批要点与建议，不自动执行" },
  { id: "data.analyze", label: "数据分析", description: "对比表格与结构化数据" },
  { id: "research.synthesis", label: "行业研究整理", description: "汇总行业资料与调研纪要" },
  { id: "code.review", label: "代码评审", description: "阅读代码、检查实现风险" },
  { id: "design.review", label: "设计评审", description: "检查视觉与交互一致性" },
  { id: "kb.vision", label: "图片与 OCR 识读", description: "理解图库画面与图片文字" },
];
export const SCENARIO_CARDS: Array<{
  id: "lookup" | "knowledge" | "request" | "collab" | "approve" | "schedule" | "memory" | "skills" | "edit" | "submit";
  feature?: string;
  title: string;
  description: string;
  scopes: string[];
  hint: string;
}> = [
  { id: "lookup", title: "查资料", description: "帮我在我有权限的抽屉里找文件、读摘要和查看最源头来源。", scopes: ["file:read"], hint: "对应 file:read", },
  { id: "knowledge", title: "读知识库", description: "帮我在企业 LLM Wiki 与知识库里检索并引用答案。", scopes: ["kb:search"], hint: "对应 kb:search", },
  { id: "request", title: "申请加入抽屉", description: "允许它代表你向指定的可发现抽屉提交加入申请。", scopes: ["access:request_join"], hint: "独立申请授权", },
  { id: "collab", title: "建协同空间", description: "允许它从我的个人配额里划出空间，创建小范围协同抽屉。", scopes: ["drawer:create_collab"], hint: "对应 drawer:create_collab", },
  {
    id: "approve",
    title: "代审批",
    description: "允许它代我处理加入申请、内容审核与 Wiki 候选修订。",
    scopes: ["access:approve_owned", "governance:approve_access", "governance:approve_content"],
    hint: "对应 access / governance 审批权限",
  },
  { id: "schedule", title: "定时提醒", description: "在当前飞书会话创建、查看和取消提醒。", hint: "按会话隔离", scopes: ["assistant:schedule"], feature: "feishu_schedule" },
  { id: "memory", title: "私人记忆", description: "让助手在私聊中记住、更新或忘记偏好。", hint: "仅限本人", scopes: ["assistant:memory"], feature: "memory_write" },
  { id: "skills", title: "管理技能", description: "在本人私聊中安装、修改和删除助手技能。", hint: "仅限本人", scopes: ["assistant:skills"], feature: "skill_install" },
  { id: "edit", title: "编辑个人及协同文件", description: "上传文件、写入新版本和移动文件。编辑还需勾选查资料。", hint: "保留历史版本", scopes: ["file:upload_personal"], feature: "document_write_version" },
  { id: "submit", title: "投递公共文件", description: "向公共文件夹提交文件或新版本，按文件夹规则审批。", hint: "遵循审批设置", scopes: ["file:submit_public"], feature: "document_write_version" },
];
const STEWARD_SCOPE_SET = new Set([
  "assistant:schedule", "assistant:memory", "assistant:skills",
  "kb:search",
  "file:read",
  "file:upload_personal",
  "file:submit_public",
  "access:request_join",
  "access:approve_owned",
  "governance:approve_access",
  "governance:approve_content",
]);
export const WIZARD_PROGRESS_STEPS = ["选择角色并命名", "模型、抽屉与授权", "创建结果"];
export const CHANNEL_STATUS_LABEL: Record<string, string> = { unconfigured: "未接入", pending: "配置中", connected: "已接入", error: "异常", };
export const CHANNEL_STATUS_TONE: Record<string, string> = { unconfigured: "gray", pending: "amber", connected: "green", error: "red", };
export const MODEL_SOURCE_LABEL: Record<string, string> = { mount_provider: "独立模型池", mount_override: "独立自定义 Key", tenant_default: "继承租户默认", none: "尚未配置", };
export function isAdminRole(role: string | null | undefined): boolean {
  return role === "super_admin" || role === "tenant_admin";
}
export function rolePreset(id: AgentRolePreset | string) {
  return ROLE_PRESET_CARDS.find((card) => card.id === id) || ROLE_PRESET_CARDS[0];
}
export function applyRolePreset(id: AgentRolePreset) {
  const card = rolePreset(id);
  return { role_preset: id, name: card.defaultName, avatar: card.avatar, system_prompt: card.defaultPrompt, bound_skill_ids_json: [...card.defaultSkills], };
}
export function scenarioScopes(selectedIds: string[]): string[] {
  const wanted = new Set(selectedIds);
  const scopes: string[] = [];
  for (const card of SCENARIO_CARDS) {
    if (!wanted.has(card.id)) continue;
    for (const scope of card.scopes) {
      if (!scopes.includes(scope)) scopes.push(scope);
    }
  }
  return scopes;
}
export function allScenarioScopeKeys(): string[] {
  return scenarioScopes(SCENARIO_CARDS.map((card) => card.id));
}
export function enabledGrantScopes(grants: AgentHubDelegationGrant[] | null | undefined): Set<string> {
  return new Set( (grants || []).filter((grant) => grant.is_enabled && grant.confirmed_in_web_at).map((grant) => grant.scope_key), );
}
export function scenarioEnabled(cardId: string, grants: AgentHubDelegationGrant[] | null | undefined): boolean {
  const card = SCENARIO_CARDS.find((item) => item.id === cardId);
  if (!card) return false;
  const enabled = enabledGrantScopes(grants);
  return card.scopes.every((scope) => enabled.has(scope));
}
export function scenarioPartial(cardId: string, grants: AgentHubDelegationGrant[] | null | undefined): boolean {
  const card = SCENARIO_CARDS.find((item) => item.id === cardId);
  if (!card) return false;
  const enabled = enabledGrantScopes(grants);
  const count = card.scopes.filter((scope) => enabled.has(scope)).length;
  return count > 0 && count < card.scopes.length;
}
export interface ScenarioGrantUpdate {
  scope_key: string; is_enabled: boolean; constraint_json: Record<string, unknown>; require_passphrase: boolean;
}
export interface ScenarioGrantBuildOptions {
  selected: string[]; drawerIds?: string[] | null; maxCarveBytes?: number | null; existingGrants?: AgentHubDelegationGrant[];
  changedScenarios?: string[]; drawerScopeKeys?: string[]; carveChanged?: boolean;
}
export function selectedScenariosFromGrants(grants: AgentHubDelegationGrant[] | null | undefined): string[] {
  return SCENARIO_CARDS.filter((card) => scenarioEnabled(card.id, grants)).map((card) => card.id);
}
export function drawerIdsFromGrants(grants: AgentHubDelegationGrant[] | null | undefined): string[] {
  const ids: string[] = [];
  for (const grant of grants || []) {
    if (!grant.is_enabled || grant.scope_key === "drawer:create_collab") continue;
    const raw = grant.constraint_json?.drawer_ids;
    if (!Array.isArray(raw)) continue;
    for (const item of raw) {
      if (typeof item === "string" && item && !ids.includes(item)) ids.push(item);
    }
  }
  return ids;
}
function stableSerialize(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(stableSerialize).join(",")}]`;
  if (value && typeof value === "object") {
    const record = value as Record<string, unknown>;
    return `{${Object.keys(record) .sort()
      .map((key) => `${JSON.stringify(key)}:${stableSerialize(record[key])}`)
      .join(",")}}`;
  }
  return JSON.stringify(value) ?? "undefined";
}
export function buildScenarioGrants(options: ScenarioGrantBuildOptions): ScenarioGrantUpdate[] {
  const existing = new Map((options.existingGrants || []).map((grant) => [grant.scope_key, grant]));
  const selected = new Set(options.selected || []);
  const changedScenarios = new Set(options.changedScenarios || []);
  const cleanDrawers = Array.isArray(options.drawerIds) ? Array.from(new Set(options.drawerIds.filter(Boolean))) : null;
  const explicitDrawerScopes = Array.isArray(options.drawerScopeKeys) ? new Set(options.drawerScopeKeys) : null;
  const desiredEnabled = new Map<string, boolean>();
  for (const card of SCENARIO_CARDS) {
    const existingRows = card.scopes .map((scope) => existing.get(scope)) .filter((grant): grant is AgentHubDelegationGrant => Boolean(grant));
    const enabledExisting = existingRows.filter((grant) => grant.is_enabled).length;
    const cardSelected = selected.has(card.id);
    let mode: "preserve" | "all_on" | "all_off";
    if (changedScenarios.has(card.id)) {
      mode = cardSelected ? "all_on" : "all_off";
    } else if (existingRows.length === 0) {
      mode = cardSelected ? "all_on" : "all_off";
    } else if (enabledExisting === 0) {
      mode = cardSelected ? "all_on" : "preserve";
    } else if (enabledExisting < card.scopes.length) {
      mode = "preserve";
    } else {
      mode = cardSelected ? "preserve" : "all_off";
    }
    for (const scope of card.scopes) {
      const previous = existing.get(scope);
      desiredEnabled.set( scope, mode === "all_on" ? true : mode === "all_off" ? false : (previous?.is_enabled ?? false), );
    }
  }
  return allScenarioScopeKeys().map((scopeKey) => {
    const previous = existing.get(scopeKey);
    const constraint: Record<string, unknown> = { ...(previous?.constraint_json || {}) };
    const nowEnabled = desiredEnabled.get(scopeKey) ?? false;
    const wasEnabled = previous?.is_enabled ?? false;
    if (cleanDrawers !== null && scopeKey !== "drawer:create_collab") {
      const shouldUpdateDrawers = explicitDrawerScopes ? explicitDrawerScopes.has(scopeKey) : nowEnabled && !previous;
      if (shouldUpdateDrawers) {
        if (cleanDrawers.length > 0) constraint.drawer_ids = [...cleanDrawers];
        else delete constraint.drawer_ids;
      }
    }
    if (scopeKey === "drawer:create_collab") {
      const newlyEnabled = nowEnabled && (!previous || !wasEnabled);
      if (options.carveChanged === true || newlyEnabled) {
        if (
          typeof options.maxCarveBytes === "number" &&
          Number.isFinite(options.maxCarveBytes) &&
          options.maxCarveBytes > 0
        ) {
          constraint.max_carve_bytes = Math.floor(options.maxCarveBytes);
        } else if (options.maxCarveBytes === null) {
          delete constraint.max_carve_bytes;
        }
      }
    }
    return { scope_key: scopeKey, is_enabled: nowEnabled, constraint_json: constraint, require_passphrase: previous?.require_passphrase ?? false, };
  });
}
export function buildScenarioGrantUpdates(options: ScenarioGrantBuildOptions): ScenarioGrantUpdate[] {
  const existing = new Map((options.existingGrants || []).map((grant) => [grant.scope_key, grant]));
  return buildScenarioGrants(options).filter((grant) => {
    const previous = existing.get(grant.scope_key);
    if (!previous) return grant.is_enabled;
    return (
      previous.is_enabled !== grant.is_enabled ||
      (previous.require_passphrase ?? false) !== grant.require_passphrase ||
      stableSerialize(previous.constraint_json || {}) !== stableSerialize(grant.constraint_json)
    );
  });
}
export function isStewardScope(scope: string): scope is StewardScope {
  return STEWARD_SCOPE_SET.has(scope);
}
export interface WizardDraft {
  name: string; role_preset: AgentRolePreset; avatar: string; system_prompt: string; bound_skill_ids_json: string[]; default_drawer_ids_json: string[];
  use_custom_model?: boolean; model_provider_id?: string | null; personal_model_id?: string | null; custom_base_url?: string; custom_model_id?: string;
  custom_api_protocol?: "openai_chat" | "openai_responses"; custom_api_key?: string; custom_temperature?: string; custom_max_tokens?: string;
  scenario_ids: string[]; drawer_ids?: string[] | null; max_carve_gb?: string; confirmed_in_web: boolean;
}
export interface WizardBuildResult { ok: boolean; error: string | null; payload: AgentHubWizardRequest | null; }
function parseOptionalTemperature(raw: string | undefined): { ok: boolean; value?: number } {
  if (raw === undefined || raw.trim() === "") return { ok: true };
  const value = Number(raw);
  if (!Number.isFinite(value) || value < 0 || value > 2) return { ok: false };
  return { ok: true, value };
}
function parseOptionalMaxTokens(raw: string | undefined): { ok: boolean; value?: number } {
  if (raw === undefined || raw.trim() === "") return { ok: true };
  const value = Number(raw);
  if (!Number.isFinite(value) || !Number.isInteger(value) || value < 1 || value > 200000) {
    return { ok: false };
  }
  return { ok: true, value };
}
function isHttpUrl(value: string): boolean {
  try {
    const parsed = new URL(value.trim());
    return parsed.protocol === "https:" || parsed.protocol === "http:";
  } catch {
    return false;
  }
}
function isApiProtocol(value: string | undefined): value is "openai_chat" | "openai_responses" {
  return value === "openai_chat" || value === "openai_responses";
}
export function buildWizardRequest(draft: WizardDraft): WizardBuildResult {
  const name = draft.name.trim();
  if (!name) {
    return { ok: false, error: "请填写助手名称", payload: null };
  }
  const validScenarios = new Set(SCENARIO_CARDS.map((card) => card.id));
  const invalidScenario = draft.scenario_ids.find( (id) => !validScenarios.has(id as (typeof SCENARIO_CARDS)[number]["id"]), );
  if (invalidScenario) {
    return { ok: false, error: "存在未知的授权场景", payload: null };
  }
  const scopes = scenarioScopes(draft.scenario_ids);
  if (scopes.length > 0 && !draft.confirmed_in_web) {
    return { ok: false, error: "必须在 Web 页面显式确认授权", payload: null };
  }
  let maxCarveBytes: number | null = null;
  if (scopes.includes("drawer:create_collab")) {
    const raw = draft.max_carve_gb === undefined || draft.max_carve_gb.trim() === "" ? "1" : draft.max_carve_gb.trim();
    const value = Number(raw);
    if (!Number.isFinite(value) || value <= 0) {
      return { ok: false, error: "划拨额度必须是大于 0 的数字", payload: null };
    }
    maxCarveBytes = Math.round(value * 1024 * 1024 * 1024);
  }
  const drawerIds = Array.from(new Set((draft.drawer_ids || []).filter(Boolean)));
  const delegationGrants = scopes.map((scopeKey) => {
    const constraint: Record<string, unknown> = {};
    if (drawerIds.length > 0 && scopeKey !== "drawer:create_collab") {
      constraint.drawer_ids = drawerIds;
    }
    if (scopeKey === "drawer:create_collab" && maxCarveBytes !== null) {
      constraint.max_carve_bytes = maxCarveBytes;
    }
    return { scope_key: scopeKey, constraint_json: constraint, require_passphrase: false, };
  });
  const payload: AgentHubWizardRequest = {
    name,
    mount_scope: "user_personal_hosted",
    runtime_type: "self_runtime",
    persona_name: name,
    avatar: draft.avatar || "",
    role_preset: draft.role_preset,
    system_prompt: draft.system_prompt || "",
    bound_skill_ids_json: Array.from(new Set(draft.bound_skill_ids_json.filter(Boolean))),
    default_drawer_ids_json: drawerIds,
    allowed_scopes_json: scopes.filter(isStewardScope),
    delegation_grants: delegationGrants,
    confirmed_in_web: delegationGrants.length > 0 ? true : false,
    entry_modes_json: ["dm", "group"],
    status: "active",
  };
  if (draft.use_custom_model) {
    const baseUrl = (draft.custom_base_url || "").trim();
    const modelId = (draft.custom_model_id || "").trim();
    if (!isHttpUrl(baseUrl)) {
      return { ok: false, error: "请填写合法的模型接口地址（http/https）", payload: null };
    }
    if (!modelId) {
      return { ok: false, error: "请填写模型名称", payload: null };
    }
    const apiProtocol = draft.custom_api_protocol || "openai_chat";
    if (!isApiProtocol(apiProtocol)) {
      return { ok: false, error: "请选择模型接口协议", payload: null };
    }
    const temperature = parseOptionalTemperature(draft.custom_temperature);
    if (!temperature.ok) {
      return { ok: false, error: "temperature 需在 0–2 之间", payload: null };
    }
    const maxTokens = parseOptionalMaxTokens(draft.custom_max_tokens);
    if (!maxTokens.ok) {
      return { ok: false, error: "max_tokens 需为 1–200000 的整数", payload: null };
    }
    const override: Record<string, unknown> = { base_url: baseUrl, model_id: modelId, api_protocol: apiProtocol, };
    if (temperature.value !== undefined) override.temperature = temperature.value;
    if (maxTokens.value !== undefined) override.max_tokens = maxTokens.value;
    const apiKey = (draft.custom_api_key || "").trim();
    if (apiKey && !apiKey.includes("****")) override.api_key = apiKey;
    payload.model_provider_id = null;
    payload.model_override_json = override;
  } else if (draft.personal_model_id) {
    payload.model_provider_id = null;
    payload.personal_model_id = draft.personal_model_id;
  } else if (draft.model_provider_id && draft.model_provider_id.startsWith("my:")) {
    payload.model_provider_id = null;
    payload.personal_model_id = draft.model_provider_id.slice(3);
  } else if (draft.model_provider_id) {
    payload.model_provider_id = draft.model_provider_id;
  } else {
    payload.model_provider_id = null;
  }
  return { ok: true, error: null, payload };
}
export interface ModelFormState {
  mode: "pool" | "custom"; provider_id: string; base_url: string; model_id: string; api_protocol: "openai_chat" | "openai_responses"; api_key: string;
  clear_api_key: boolean; temperature: string; max_tokens: string;
}
export function modelFormFromAgent(agent: AgentHubItem | null | undefined): ModelFormState {
  const model = agent?.model;
  const params = model?.parameters || {};
  const protocol = model?.api_protocol === "openai_responses" ? "openai_responses" : "openai_chat";
  const personalId = typeof model?.personal_model_id === "string" ? model.personal_model_id : "";
  return {
    mode: model?.source === "mount_override" && !personalId ? "custom" : "pool",
    provider_id: personalId ? `my:${personalId}` : agent?.model_provider_id || "",
    base_url: model?.base_url || "",
    model_id: model?.model_id || "",
    api_protocol: protocol,
    api_key: "",
    clear_api_key: false,
    temperature: params.temperature === undefined || params.temperature === null ? "" : String(params.temperature),
    max_tokens: params.max_tokens === undefined || params.max_tokens === null ? "" : String(params.max_tokens),
  };
}
export interface ModelUpdateResult { ok: boolean; error: string | null; payload: AgentHubModelUpdate | null; }
export function buildAgentModelUpdate(form: ModelFormState): ModelUpdateResult {
  if (form.mode === "pool") {
    const trimmed = form.provider_id.trim();
    if (trimmed.startsWith("my:")) {
      return { ok: true, error: null, payload: { model_provider_id: null, personal_model_id: trimmed.slice(3), }, };
    }
    return { ok: true, error: null, payload: { model_provider_id: trimmed || null, model_override_json: {}, clear_api_key: true, }, };
  }
  const baseUrl = form.base_url.trim();
  const modelId = form.model_id.trim();
  if (!isHttpUrl(baseUrl)) {
    return { ok: false, error: "请填写合法的模型接口地址（http/https）", payload: null };
  }
  if (!modelId) {
    return { ok: false, error: "请填写模型名称", payload: null };
  }
  if (!isApiProtocol(form.api_protocol)) {
    return { ok: false, error: "请选择模型接口协议", payload: null };
  }
  const temperature = parseOptionalTemperature(form.temperature);
  if (!temperature.ok) {
    return { ok: false, error: "temperature 需在 0–2 之间", payload: null };
  }
  const maxTokens = parseOptionalMaxTokens(form.max_tokens);
  if (!maxTokens.ok) {
    return { ok: false, error: "max_tokens 需为 1–200000 的整数", payload: null };
  }
  const rawKey = form.api_key.trim();
  const apiKey = rawKey && !rawKey.includes("****") ? rawKey : "";
  if (form.clear_api_key && apiKey) {
    return { ok: false, error: "不可同时清空与填写新的私有 Key", payload: null };
  }
  const override: Record<string, unknown> = { base_url: baseUrl, model_id: modelId, api_protocol: form.api_protocol, };
  if (temperature.value !== undefined) override.temperature = temperature.value;
  if (maxTokens.value !== undefined) override.max_tokens = maxTokens.value;
  const payload: AgentHubModelUpdate = { model_provider_id: null, model_override_json: override, };
  if (apiKey) payload.api_key = apiKey;
  if (form.clear_api_key) payload.clear_api_key = true;
  return { ok: true, error: null, payload };
}
export interface ChannelOption {
  platform: "feishu" | "wecom" | "weixin" | "email" | "qq" | "dingtalk" | "yuanbao"; label: string;
  state: "available" | "pending_admin" | "coming_soon"; statusText: string;
}
export function channelOptions(capabilities: SystemCapabilities | null | undefined): ChannelOption[] {
  const feishuAvailable = capabilities?.feishu_bot_qr_enabled === true;
  return [
    { platform: "feishu", label: "飞书机器人", state: feishuAvailable ? "available" : "pending_admin", statusText: feishuAvailable ? "可用" : "待管理员开通", },
    { platform: "wecom", label: "企微", state: "pending_admin", statusText: "待管理员开通" },
    { platform: "weixin", label: "个人微信", state: "pending_admin", statusText: "待管理员开通" },
    { platform: "email", label: "邮箱", state: "pending_admin", statusText: "待管理员开通" },
    { platform: "qq", label: "QQ", state: "coming_soon", statusText: "敬请期待" },
    { platform: "dingtalk", label: "钉钉", state: "coming_soon", statusText: "敬请期待" },
    { platform: "yuanbao", label: "元宝", state: "coming_soon", statusText: "敬请期待" },
  ];
}
export function findFeishuChannel(agent: AgentHubItem | null | undefined) {
  if (!agent) return null;
  const list = [...(agent.channels || []), ...(agent.channel_accounts || [])];
  return (
    list.find((channel) => channel.platform === "feishu") ||
    list.find((channel) => channel.platform === "feishu_group" || channel.platform === "feishu_bot") ||
    null
  );
}
export function findWeixinChannel(agent: AgentHubItem | null | undefined) {
  if (!agent) return null;
  const list = [...(agent.channels || []), ...(agent.channel_accounts || [])];
  return (
    list.find((channel) => channel.platform === "weixin") ||
    list.find((channel) => channel.platform === "wechat" || channel.platform === "weixin_dm") ||
    null
  );
}
export function channelStatusSummary(status: string): { label: string; tone: string } {
  return { label: CHANNEL_STATUS_LABEL[status] || status, tone: CHANNEL_STATUS_TONE[status] || "gray" };
}
export function feishuChannelDisplay(
  agent: AgentHubItem | null | undefined,
  capabilities: SystemCapabilities | null | undefined,
): { label: string; tone: string; available: boolean; status: string; detail: string } {
  if (!capabilities?.feishu_bot_qr_enabled) {
    return { label: "待管理员开通", tone: "gray", available: false, status: "unconfigured", detail: "" };
  }
  const channel = findFeishuChannel(agent);
  const status = channel?.status || "unconfigured";
  return {
    label: CHANNEL_STATUS_LABEL[status] || status,
    tone: CHANNEL_STATUS_TONE[status] || "gray",
    available: true,
    status,
    detail: channel?.account_label || channel?.external_app_id || "",
  };
}
export function weixinChannelDisplay(
  agent: AgentHubItem | null | undefined,
  capabilities: SystemCapabilities | null | undefined,
): { label: string; tone: string; available: boolean; status: string; detail: string } {
  if (!capabilities?.feishu_bot_qr_enabled) {
    return { label: "待管理员开通", tone: "gray", available: false, status: "unconfigured", detail: "" };
  }
  const channel = findWeixinChannel(agent);
  const status = channel?.status || "unconfigured";
  return {
    label: CHANNEL_STATUS_LABEL[status] || status,
    tone: CHANNEL_STATUS_TONE[status] || "gray",
    available: true,
    status,
    detail: channel?.account_label || channel?.external_app_id || "",
  };
}
export function modelSourceLabel(source: string | null | undefined): string {
  return MODEL_SOURCE_LABEL[source || ""] || "尚未配置";
}
export function activeModelDisplay(
  model: AgentHubItem["model"] | null | undefined,
): { name: string; active: boolean; statusLabel: string } {
  if (!model || model.source === "none" || !model.model_id) {
    return { name: "尚未配置模型", active: false, statusLabel: "未应用" };
  }
  if (model.source === "mount_override") {
    const label = model.personal_model_name ? `${model.personal_model_name} · ${model.model_id}` : model.model_id;
    return { name: label, active: true, statusLabel: "当前助手应用中" };
  }
  return { name: model.display_name || model.model_name || model.model_id, active: true, statusLabel: "当前助手应用中", };
}
export function isModelFormDirty(form: ModelFormState, agent: AgentHubItem | null | undefined): boolean {
  if (!agent) return false;
  const saved = modelFormFromAgent(agent);
  if (form.mode !== saved.mode) return true;
  if (form.mode === "pool") return form.provider_id !== saved.provider_id;
  return (
    form.base_url.trim() !== saved.base_url.trim() ||
    form.model_id.trim() !== saved.model_id.trim() ||
    form.api_protocol !== saved.api_protocol ||
    form.temperature.trim() !== saved.temperature.trim() ||
    form.max_tokens.trim() !== saved.max_tokens.trim() ||
    Boolean(form.api_key.trim()) ||
    form.clear_api_key
  );
}
export function buildMcpSnippet(apiHost: string, rawTokenPlaceholder = "<你的_dh_ag_token>"): string {
  const origin = apiHost.replace(/\/+$/, "");
  return JSON.stringify(
    {
      mcpServers: {
        "company-drawer-hub": {
          transport: "streamable-http",
          url: `${origin}/api/v1/mcp`,
          headers: { Authorization: `Bearer ${rawTokenPlaceholder}` },
        },
      },
    },
    null,
    2,
  );
}
export function canManageDelegation(
  agent: AgentHubItem | null | undefined,
  currentUserId: string,
  role: string,
): boolean {
  if (!agent) return false;
  if (isAdminRole(role)) return true;
  if (agent.owner_user_id === currentUserId) return true;
  return (agent.assignments || []).some(
    (assignment) =>
      assignment.user_id === currentUserId && (assignment.role === "owner" || assignment.role === "admin"),
  );
}
