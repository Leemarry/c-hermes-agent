import type {
  AgentPersona, AgentPersonaCreate, AgentPersonaStatus, AgentPersonaUpdate, AgentScope, AgentTokenInfo,
  ChannelBinding, ChannelBindingWrite, ChannelPlatform, Drawer, FeishuChat, MountScope, QuietHoursConfig,
  RuntimeType, StewardExport, StewardMount, StewardMountWrite, StewardScope,
} from "@/lib/types";
export type CenterTab = "roles_mounts" | "bindings" | "runtime";
export const CENTER_TABS: CenterTab[] = ["roles_mounts", "bindings"];
export type RolePreset = "default" | "pm" | "developer" | "designer" | "analyst" | "research" | "custom";
export type StewardRuntime = RuntimeType;
export type OverflowPolicy = "coalesce_digest" | "drop_silent" | "allow_all";
export const STEWARD_SCOPES: StewardScope[] = [
  "kb:search", "file:read", "file:upload_personal", "file:submit_public",
  "access:request_join", "access:approve_owned", "governance:approve_access", "governance:approve_content",
];
export const STEWARD_SCOPE_LABELS: Record<StewardScope, string> = {
  "assistant:schedule": "管理会话提醒", "assistant:memory": "读写私人记忆", "assistant:skills": "管理个人技能",
  "kb:search": "检索知识库", "file:read": "读取文件与 Wiki", "file:upload_personal": "上传至个人/协同空间",
  "file:submit_public": "向公共空间投递", "access:request_join": "申请加入可发现空间", "access:approve_owned": "代批我名下空间申请",
  "governance:approve_access": "代批公共空间访问申请", "governance:approve_content": "代批公共内容入库",
};
export const ROLE_PRESET_OPTIONS: Array<{ value: RolePreset; label: string }> = [
  { value: "default", label: "默认助手" }, { value: "pm", label: "产品经理" }, { value: "developer", label: "程序员" },
  { value: "designer", label: "设计师" }, { value: "analyst", label: "行业分析师" }, { value: "research", label: "投研助理" },
  { value: "custom", label: "自定义角色" },
];
export const RUNTIME_OPTIONS: Array<{ value: StewardRuntime; label: string }> = [
  { value: "hermes", label: "Hermes Agent" }, { value: "muse", label: "外部 Agent" },
  { value: "custom", label: "其他自定义管家" }, { value: "self_runtime", label: "公司内置助手" },
];
export const MOUNT_SCOPE_LABELS: Record<MountScope, string> = { org_group: "组织群挂载", user_personal_hosted: "个人托管", user_personal_byo: "个人自备" };
export const PLATFORM_LABELS: Record<ChannelPlatform, string> = { feishu_group: "飞书群", wecom_group: "企业微信群", feishu_dm: "飞书私聊", weixin_dm: "微信私聊", email: "企业邮箱" };
export const GROUP_PLATFORMS: ChannelPlatform[] = ["feishu_group", "wecom_group"];
export const GROUP_PLATFORM_OPTIONS: Array<{ value: ChannelPlatform; label: string }> = [{ value: "feishu_group", label: "飞书群" }, { value: "wecom_group", label: "企业微信群" }];
export const DRAWER_TYPE_LABELS: Record<Drawer["drawer_type"], string> = { personal: "个人私有", collab: "协同空间", department: "部门公共", company_public: "公司公共" };
export const DEFAULT_MAX_AGENT_HOPS = 2;
export const THROTTLE_WINDOW_OPTIONS = [0, 5, 15, 30, 60] as const;
export const OVERFLOW_POLICY_OPTIONS: Array<{ value: OverflowPolicy; label: string }> = [
  { value: "coalesce_digest", label: "合并成 1 条摘要" }, { value: "drop_silent", label: "静默丢弃" }, { value: "allow_all", label: "全部直发" },
];
export const EXPORT_TOKEN_ENV_HINT = "请在你控制的安全环境中按配置包说明完成助手连接。此页面不会保存或展示密钥原文。";
export const EXPORTABLE_RUNTIMES: Array<StewardExport["runtime_type"]> = ["hermes", "muse"];
export interface StewardData {
  personas: AgentPersona[]; tokens: AgentTokenInfo[]; scopes: AgentScope[]; mounts: StewardMount[];
  bindings: ChannelBinding[]; allBindings: ChannelBinding[]; drawers: Drawer[];
}
export interface StewardApi {
  listDrawers(token: string): Promise<{ accessible: Drawer[]; discoverable: Drawer[] }>;
  listAgentTokens(token: string): Promise<AgentTokenInfo[]>; listAgentScopes(token: string): Promise<{ scopes: AgentScope[] }>;
  listAgentPersonas(token: string): Promise<AgentPersona[]>;
  createAgentPersona(token: string, body: AgentPersonaCreate): Promise<AgentPersona>;
  updateAgentPersona(token: string, id: string, body: AgentPersonaUpdate): Promise<AgentPersona>;
  deleteAgentPersona(token: string, id: string): Promise<void>; listStewardMounts(token: string): Promise<StewardMount[]>;
  createStewardMount(token: string, body: StewardMountWrite): Promise<StewardMount>;
  updateStewardMount(token: string, id: string, body: StewardMountWrite): Promise<StewardMount>;
  disableStewardMount(token: string, id: string): Promise<void>; exportStewardMount(token: string, id: string): Promise<StewardExport>;
  listChannelBindings(token: string): Promise<ChannelBinding[]>;
  createChannelBinding(token: string, body: ChannelBindingWrite): Promise<ChannelBinding>;
  updateChannelBinding(token: string, id: string, body: ChannelBindingWrite): Promise<ChannelBinding>;
  disableChannelBinding(token: string, id: string): Promise<void>;
}
export interface PersonaDraft { name: string; role_preset: RolePreset; system_prompt: string; }
export interface MountDraft {
  name: string; mount_scope: MountScope; runtime_type: StewardRuntime; persona_id: string; service_agent_token_id: string;
  allowed_scopes_json: StewardScope[]; allowed_extension_slots_json: string[]; status: "active" | "disabled";
}
export interface BindingDraft {
  platform: ChannelPlatform; external_chat_id: string; display_name: string; bound_drawer_ids_json: string[];
  owner_mode: "external_steward" | "self_runtime"; primary_broadcaster_mount_id: string | null; responder_mount_ids_json: string[];
  max_agent_hops: number; realtime_broadcast_enabled: boolean; allow_ingest_files: boolean; allow_proactive_broadcast: boolean;
  throttle_window_minutes: number; overflow_policy: OverflowPolicy; quiet_hours_json: QuietHoursConfig | null; urgent_bypass: boolean; enabled: boolean;
}
export interface LoadOutcome { ok: boolean; forbidden: boolean; error: string | null; data: StewardData; }
export interface MutationOutcome { ok: boolean; error: string | null; forbidden: boolean; data?: StewardData; }
export interface ExportPackageResult { filename: string; jsonText: string; fileNames: string[]; envHint: string; }
export interface ExportSummary { filename: string; fileNames: string[]; envHint: string; }
export interface MountValidationContext { editingId?: string | null; bindings?: ChannelBinding[]; personas?: AgentPersona[]; tokens?: AgentTokenInfo[]; }
export interface BindingValidationContext { drawers?: Drawer[]; mounts?: StewardMount[]; }
const FORBIDDEN_RE = /(^|\D)(401|403)(\D|$)|forbidden|无权访问|权限不足|仅.{0,8}(总监管|管理员)|需要.{0,8}(总监管|管理员)|登录令牌|登录状态|未提供登录凭证|安全红线|账号不存在或已停用/i;
const HHMM_RE = /^([01]\d|2[0-3]):[0-5]\d$/;
const fail = (error: string, forbidden = false): MutationOutcome => ({ ok: false, error, forbidden });
const hasDup = (items: string[]) => new Set(items).size !== items.length;
const errMsg = (err: unknown, fallback: string) => (err as Error)?.message || fallback;
export const emptyStewardData = (): StewardData => ({ personas: [], tokens: [], scopes: [], mounts: [], bindings: [], allBindings: [], drawers: [] });
export const createDefaultPersonaDraft = (): PersonaDraft => ({ name: "", role_preset: "default", system_prompt: "" });
export const createDefaultMountDraft = (): MountDraft => ({
  name: "", mount_scope: "org_group", runtime_type: "hermes", persona_id: "", service_agent_token_id: "",
  allowed_scopes_json: [], allowed_extension_slots_json: [], status: "disabled",
});
export const createDefaultBindingDraft = (): BindingDraft => ({
  platform: "feishu_group", external_chat_id: "", display_name: "", bound_drawer_ids_json: [], owner_mode: "external_steward",
  primary_broadcaster_mount_id: null, responder_mount_ids_json: [], max_agent_hops: DEFAULT_MAX_AGENT_HOPS,
  realtime_broadcast_enabled: false, allow_ingest_files: false, allow_proactive_broadcast: false,
  throttle_window_minutes: 30, overflow_policy: "coalesce_digest", quiet_hours_json: null, urgent_bypass: true, enabled: false,
});
export const draftFromPersona = (p: AgentPersona): PersonaDraft => ({ name: p.name, role_preset: p.role_preset, system_prompt: p.system_prompt });
export const draftFromMount = (m: StewardMount): MountDraft => ({
  name: m.name, mount_scope: m.mount_scope, runtime_type: m.runtime_type, persona_id: m.persona_id,
  service_agent_token_id: m.service_agent_token_id, allowed_scopes_json: [...m.allowed_scopes_json],
  allowed_extension_slots_json: [...m.allowed_extension_slots_json], status: m.status,
});
export const draftFromBinding = (b: ChannelBinding): BindingDraft => ({
  platform: b.platform, external_chat_id: b.external_chat_id, display_name: b.display_name,
  bound_drawer_ids_json: [...b.bound_drawer_ids_json], owner_mode: b.owner_mode,
  primary_broadcaster_mount_id: b.primary_broadcaster_mount_id ?? null, responder_mount_ids_json: [...b.responder_mount_ids_json],
  max_agent_hops: b.max_agent_hops, realtime_broadcast_enabled: b.realtime_broadcast_enabled,
  allow_ingest_files: b.allow_ingest_files, allow_proactive_broadcast: b.allow_proactive_broadcast ?? false,
  throttle_window_minutes: b.throttle_window_minutes ?? 30, overflow_policy: b.overflow_policy ?? "coalesce_digest",
  quiet_hours_json: b.quiet_hours_json ? { ...b.quiet_hours_json } : null, urgent_bypass: b.urgent_bypass ?? true, enabled: b.enabled,
});
export function feishuBindingEditor(chat: FeishuChat, mountId: string, bindings: ChannelBinding[]) {
  const existing = bindings.find((b) => b.platform === "feishu_group" && b.external_chat_id === chat.chat_id);
  if (existing) return { editingId: existing.id, draft: draftFromBinding(existing) };
  return { editingId: null, draft: { ...createDefaultBindingDraft(), external_chat_id: chat.chat_id, display_name: chat.name.slice(0, 120), responder_mount_ids_json: [mountId] } };
}
export const toggleId = (ids: string[], id: string): string[] => (ids.includes(id) ? ids.filter((item) => item !== id) : [...ids, id]);
export function parseSlotList(text: string): string[] {
  const seen = new Set<string>(), out: string[] = [];
  for (const part of text.split(/[,，、\n]+/)) {
    const item = part.trim();
    if (item && !seen.has(item)) { seen.add(item); out.push(item); }
  }
  return out;
}
export const selectOrgPersonas = (personas: AgentPersona[]) => personas.filter((p) => p.owner_scope === "org_shared");
export const isPersonaDisabled = (p: Pick<AgentPersona, "status"> | { status?: string }) => p.status === "disabled";
export const personaStatusLabel = (status: string | undefined) => (status === "disabled" ? "已停用" : "启用中");
export const nextPersonaStatus = (p: Pick<AgentPersona, "status"> | { status?: string }): AgentPersonaStatus => (p.status === "disabled" ? "active" : "disabled");
export const selectActiveOrgPersonas = (personas: AgentPersona[]) => selectOrgPersonas(personas).filter((p) => !isPersonaDisabled(p));
export function mountPersonaWarning(personas: AgentPersona[], personaId: string): "unknown" | "disabled" | null {
  const persona = personas.find((item) => item.id === personaId);
  return !persona ? "unknown" : isPersonaDisabled(persona) ? "disabled" : null;
}
export const selectUsableTokens = (tokens: AgentTokenInfo[], now = Date.now()) =>
  tokens.filter((t) => {
    if (t.token_kind !== "mount_runtime") return false;
    if (!t.is_active) return false;
    if (!t.expires_at) return true;
    const expiry = new Date(t.expires_at).getTime();
    return Number.isNaN(expiry) || expiry > now;
  });
export const isBindableDrawer = (drawer: Drawer, currentUserId: string) =>
  drawer.drawer_type === "collab" ? drawer.owner_user_id === currentUserId : drawer.drawer_type === "company_public" || drawer.drawer_type === "department";
// Only drawers present in `accessible` can be bound; `discoverable` is never bindable.
export const selectBindableDrawers = (res: { accessible: Drawer[]; discoverable: Drawer[] }, currentUserId: string) =>
  res.accessible.filter((d) => isBindableDrawer(d, currentUserId));
export const selectOrgMounts = (mounts: StewardMount[]) => mounts.filter((m) => m.mount_scope === "org_group");
export const selectGroupBindings = (bindings: ChannelBinding[]) => bindings.filter((b) => GROUP_PLATFORMS.includes(b.platform));
export const errorStatus = (err: unknown): number | undefined => {
  const status = (err as { status?: unknown } | null)?.status;
  return typeof status === "number" ? status : undefined;
};
export const isForbiddenError = (message: string, status?: number) => status === 401 || status === 403 || FORBIDDEN_RE.test(message || "");
export const isAuthFailure = (err: unknown) => isForbiddenError((err as Error | null)?.message || "", errorStatus(err));
export async function loadStewardData(apiClient: StewardApi, token: string, currentUserId: string): Promise<LoadOutcome> {
  try {
    const optionalOrgData = <T,>(promise: Promise<T[]>): Promise<T[]> =>
      promise.catch((err: unknown) => {
        if (errorStatus(err) === 403 || String((err as Error)?.message || "").includes("403")) return [];
        throw err;
      });
    const [drawerResponse, tokens, scopeResponse, personas, mounts, bindings] = await Promise.all([
      apiClient.listDrawers(token), apiClient.listAgentTokens(token), apiClient.listAgentScopes(token),
      optionalOrgData(apiClient.listAgentPersonas(token)), optionalOrgData(apiClient.listStewardMounts(token)), apiClient.listChannelBindings(token),
    ]);
    return {
      ok: true, forbidden: false, error: null,
      data: {
        personas: selectOrgPersonas(personas), tokens: selectUsableTokens(tokens), scopes: scopeResponse.scopes,
        mounts: selectOrgMounts(mounts), bindings: selectGroupBindings(bindings),
        allBindings: Array.isArray(bindings) ? bindings.slice() : [], drawers: selectBindableDrawers(drawerResponse, currentUserId),
      },
    };
  } catch (err) {
    return { ok: false, forbidden: isAuthFailure(err), error: errMsg(err, "加载管家挂载与通道中心失败"), data: emptyStewardData() };
  }
}
export function validatePersonaDraft(draft: PersonaDraft): string | null {
  const name = draft.name.trim();
  if (!name) return "请填写组织角色名称";
  if (name.length > 120) return "角色名称不能超过 120 个字符";
  return ROLE_PRESET_OPTIONS.some((o) => o.value === draft.role_preset) ? null : "请选择有效的角色预设";
}
export function buildPersonaCreate(draft: PersonaDraft): AgentPersonaCreate {
  const body: AgentPersonaCreate = { name: draft.name.trim(), owner_scope: "org_shared", role_preset: draft.role_preset };
  const prompt = draft.system_prompt.trim();
  if (prompt) body.system_prompt = prompt;
  return body;
}
export const buildPersonaUpdate = (draft: PersonaDraft, persona: AgentPersona, statusOverride?: AgentPersonaStatus): AgentPersonaUpdate => ({
  name: draft.name.trim(), avatar: persona.avatar ?? "", role_preset: draft.role_preset, system_prompt: draft.system_prompt.trim(),
  bound_skill_ids_json: [...(persona.bound_skill_ids_json ?? [])], preferred_model_id: persona.preferred_model_id ?? null,
  default_drawer_ids_json: [...(persona.default_drawer_ids_json ?? [])],
  allowed_extension_slots_json: [...(persona.allowed_extension_slots_json ?? [])],
  status: statusOverride ?? (isPersonaDisabled(persona) ? "disabled" : "active"),
});
export function mountTokenOptions(tokens: AgentTokenInfo[], mounts: StewardMount[], editingId: string | null) {
  const reserved = new Map(mounts.map((m) => [m.service_agent_token_id, m.id]));
  return tokens.filter((t) => (editingId ? reserved.get(t.id) === editingId : !reserved.has(t.id)));
}
export const matchesOwner = (mode: BindingDraft["owner_mode"], runtime: StewardRuntime) => (mode === "self_runtime") === (runtime === "self_runtime");
export function validateMountDraft(draft: MountDraft, context: MountValidationContext = {}): string | null {
  const name = draft.name.trim();
  if (!name) return "请填写管家挂载名称";
  if (name.length > 120) return "挂载名称不能超过 120 个字符";
  if (draft.mount_scope !== "org_group") return "目前仅支持组织群挂载";
  if (!draft.persona_id) return "请选择绑定的组织角色";
  if (context.personas) {
    const selected = context.personas.find((p) => p.id === draft.persona_id && p.owner_scope === "org_shared");
    if (!selected) return "只能绑定本页列出的组织共享角色";
    if (isPersonaDisabled(selected)) return "角色已停用，禁止绑定或启用挂载";
  }
  if (!draft.service_agent_token_id) return "请选择本人专用 Agent Token";
  if (context.tokens && !context.tokens.some((t) => t.id === draft.service_agent_token_id)) return "请选择有效且未过期的本人专用 Agent Token";
  const id = context.editingId;
  if (id && context.bindings?.some((b) => (b.primary_broadcaster_mount_id === id || b.responder_mount_ids_json.includes(id)) && !matchesOwner(b.owner_mode, draft.runtime_type))) {
    return "运行时与现有群绑定的归属模式不一致，请先调整绑定";
  }
  if (hasDup(draft.allowed_scopes_json)) return "授权范围不允许重复项";
  if (draft.allowed_scopes_json.some((scope) => !STEWARD_SCOPES.includes(scope))) return "包含未知的授权范围";
  if (hasDup(draft.allowed_extension_slots_json)) return "扩展槽位不允许重复项";
  if (draft.allowed_extension_slots_json.some((slot) => !slot.trim() || slot.length > 120)) return "扩展槽位名称须为 1–120 个字符";
  return draft.status === "active" || draft.status === "disabled" ? null : "挂载状态无效";
}
export const buildMountWrite = (draft: MountDraft): StewardMountWrite => ({
  name: draft.name.trim(), mount_scope: draft.mount_scope, runtime_type: draft.runtime_type, persona_id: draft.persona_id,
  service_agent_token_id: draft.service_agent_token_id, allowed_scopes_json: [...draft.allowed_scopes_json],
  allowed_extension_slots_json: [...draft.allowed_extension_slots_json], status: draft.status === "active" ? "active" : "disabled",
});
export function validateQuietHours(quiet: QuietHoursConfig | null): string | null {
  if (!quiet || !quiet.enabled) return null;
  const start = (quiet.start || "").trim(), end = (quiet.end || "").trim();
  return !HHMM_RE.test(start) || !HHMM_RE.test(end) || start === end ? "静音时段起止时间须为不同的 HH:MM 格式，例如 22:00 至 08:00" : null;
}
export function validateBindingDraft(draft: BindingDraft, context: BindingValidationContext = {}): string | null {
  if (!GROUP_PLATFORMS.includes(draft.platform)) return "Phase 1 仅支持飞书群或企业微信群绑定";
  const displayName = draft.display_name.trim(), chatId = draft.external_chat_id.trim();
  if (!displayName) return "请填写群名称";
  if (displayName.length > 120) return "群名称不能超过 120 个字符";
  if (!chatId) return "请填写群外部 ID";
  if (chatId.length > 255) return "群外部 ID 不能超过 255 个字符";
  if (/\s/.test(chatId)) return "群外部 ID 不能包含空白字符";
  const drawerIds = draft.bound_drawer_ids_json;
  if (hasDup(drawerIds)) return "空间白名单不允许重复项";
  if (context.drawers) {
    const allowedIds = new Set(context.drawers.map((d) => d.id));
    if (drawerIds.some((id) => !allowedIds.has(id))) return "白名单包含不可绑定的空间（个人、仅可发现或无权授权的协同空间不可绑定）";
  }
  const hops = Number(draft.max_agent_hops), minutes = Number(draft.throttle_window_minutes);
  if (!Number.isInteger(hops) || hops < 1 || hops > 8) return "接力上限 max_agent_hops 须为 1–8 的整数";
  if (!Number.isInteger(minutes) || minutes < 0 || minutes > 1440) return "合并窗口须为 0–1440 的整数分钟";
  if (!OVERFLOW_POLICY_OPTIONS.some((o) => o.value === draft.overflow_policy)) return "请选择有效的超出处理策略";
  const quietError = validateQuietHours(draft.quiet_hours_json);
  if (quietError) return quietError;
  const primary = draft.primary_broadcaster_mount_id || null;
  if (draft.realtime_broadcast_enabled && !primary) return "开启实时播报须指定唯一主播报者";
  if (context.mounts) {
    const orgMountIds = new Set(context.mounts.filter((m) => m.mount_scope === "org_group").map((m) => m.id));
    const responders = draft.responder_mount_ids_json;
    if (primary && !orgMountIds.has(primary)) return "主播报者必须是已登记的组织群挂载";
    if (hasDup(responders)) return "响应角色不允许重复项";
    if (responders.some((id) => !orgMountIds.has(id))) return "响应角色必须是已登记的组织群挂载";
    if (context.mounts.some((m) => (m.id === primary || responders.includes(m.id)) && !matchesOwner(draft.owner_mode, m.runtime_type))) {
      return "主播报者和响应角色的运行时须与群归属模式一致";
    }
  }
  if (draft.enabled && drawerIds.length === 0) return "启用通道须至少选择一个空间白名单";
  if (draft.enabled && !primary && draft.responder_mount_ids_json.length === 0) return "启用通道须指定唯一主播报者或至少一个响应角色";
  return null;
}
export function buildBindingWrite(draft: BindingDraft): ChannelBindingWrite {
  const quiet = draft.quiet_hours_json;
  return {
    platform: draft.platform, external_chat_id: draft.external_chat_id.trim(), external_identity_link_id: null,
    display_name: draft.display_name.trim(), bound_drawer_ids_json: [...draft.bound_drawer_ids_json], owner_mode: draft.owner_mode,
    primary_broadcaster_mount_id: draft.primary_broadcaster_mount_id || null, responder_mount_ids_json: [...draft.responder_mount_ids_json],
    max_agent_hops: Number(draft.max_agent_hops), realtime_broadcast_enabled: draft.realtime_broadcast_enabled,
    allow_ingest_files: draft.allow_ingest_files, allow_proactive_broadcast: Boolean(draft.allow_proactive_broadcast),
    throttle_window_minutes: Number(draft.throttle_window_minutes), overflow_policy: draft.overflow_policy,
    quiet_hours_json: quiet?.enabled ? { enabled: true, start: quiet.start.trim(), end: quiet.end.trim() } : null,
    urgent_bypass: Boolean(draft.urgent_bypass), enabled: draft.enabled,
  };
}
async function mutateAndReload(
  apiClient: StewardApi, token: string, currentUserId: string, fallback: string,
  action: () => Promise<unknown>, validationError?: string | null,
): Promise<MutationOutcome> {
  if (validationError) return fail(validationError);
  try { await action(); } catch (err) { return fail(errMsg(err, fallback), isAuthFailure(err)); }
  const load = await loadStewardData(apiClient, token, currentUserId);
  return load.ok ? { ok: true, error: null, forbidden: false, data: load.data } : fail(load.error || fallback, load.forbidden);
}
export const createPersonaAndReload = (apiClient: StewardApi, token: string, draft: PersonaDraft, currentUserId: string) =>
  savePersonaAndReload(apiClient, token, draft, null, currentUserId);
export const savePersonaAndReload = (apiClient: StewardApi, token: string, draft: PersonaDraft, editingPersona: AgentPersona | null, currentUserId: string) =>
  mutateAndReload(apiClient, token, currentUserId, editingPersona ? "保存组织角色失败" : "登记组织角色失败",
    () => (editingPersona ? apiClient.updateAgentPersona(token, editingPersona.id, buildPersonaUpdate(draft, editingPersona)) : apiClient.createAgentPersona(token, buildPersonaCreate(draft))),
    validatePersonaDraft(draft));
export const togglePersonaAndReload = (apiClient: StewardApi, token: string, persona: AgentPersona, currentUserId: string) =>
  mutateAndReload(apiClient, token, currentUserId, "切换组织角色状态失败", () => apiClient.updateAgentPersona(token, persona.id, buildPersonaUpdate(draftFromPersona(persona), persona, nextPersonaStatus(persona))));
export const deletePersonaAndReload = (apiClient: StewardApi, token: string, personaId: string, currentUserId: string) =>
  mutateAndReload(apiClient, token, currentUserId, "删除组织角色失败", () => apiClient.deleteAgentPersona(token, personaId));
export const saveMountAndReload = (apiClient: StewardApi, token: string, draft: MountDraft, editingId: string | null, currentUserId: string, context: MountValidationContext = {}) =>
  mutateAndReload(apiClient, token, currentUserId, "保存管家挂载失败",
    () => (editingId ? apiClient.updateStewardMount(token, editingId, buildMountWrite(draft)) : apiClient.createStewardMount(token, buildMountWrite(draft))),
    validateMountDraft(draft, context));
export const disableMountAndReload = (apiClient: StewardApi, token: string, mountId: string, currentUserId: string) =>
  mutateAndReload(apiClient, token, currentUserId, "停用管家挂载失败", () => apiClient.disableStewardMount(token, mountId));
export const saveBindingAndReload = (apiClient: StewardApi, token: string, draft: BindingDraft, editingId: string | null, currentUserId: string, context: BindingValidationContext = {}) =>
  mutateAndReload(apiClient, token, currentUserId, "保存群绑定失败",
    () => (editingId ? apiClient.updateChannelBinding(token, editingId, buildBindingWrite(draft)) : apiClient.createChannelBinding(token, buildBindingWrite(draft))),
    validateBindingDraft(draft, context));
export const disableBindingAndReload = (apiClient: StewardApi, token: string, bindingId: string, currentUserId: string) =>
  mutateAndReload(apiClient, token, currentUserId, "停用群绑定失败", () => apiClient.disableChannelBinding(token, bindingId));
export const isExportableRuntime = (runtime: RuntimeType): runtime is StewardExport["runtime_type"] => runtime === "hermes" || runtime === "muse";
export const stewardExportFilename = (mount: Pick<StewardMount, "name" | "runtime_type">) =>
  `${mount.name.trim().replace(/[^\w\u4e00-\u9fa5-]+/g, "-").replace(/-+/g, "-").replace(/^-|-$/g, "") || "steward"}-${mount.runtime_type}-config.json`;
export const serializeStewardExport = (pkg: StewardExport) => JSON.stringify(pkg, null, 2);
export async function exportMountPackage(apiClient: StewardApi, token: string, mount: Pick<StewardMount, "id" | "name" | "runtime_type">): Promise<ExportPackageResult> {
  if (!isExportableRuntime(mount.runtime_type)) throw new Error("仅外部 Agent 管家支持导出配置包");
  const pkg = await apiClient.exportStewardMount(token, mount.id);
  return { filename: stewardExportFilename(mount), jsonText: serializeStewardExport(pkg), fileNames: Object.keys(pkg.files), envHint: EXPORT_TOKEN_ENV_HINT };
}
export function triggerBrowserDownload(filename: string, content: string): void {
  if (typeof document === "undefined" || typeof document.createElement !== "function") return;
  const hasCreate = typeof URL !== "undefined" && typeof URL.createObjectURL === "function";
  const url = hasCreate ? URL.createObjectURL(new Blob([content], { type: "application/json;charset=utf-8" })) : null;
  const anchor = document.createElement("a");
  anchor.download = filename;
  anchor.href = url ?? `data:application/json;charset=utf-8,${encodeURIComponent(content)}`;
  anchor.style.display = "none";
  document.body?.appendChild?.(anchor);
  anchor.click();
  anchor.remove();
  if (url && hasCreate) URL.revokeObjectURL(url);
}
export function nextTabForKey(current: CenterTab, key: string): CenterTab | null {
  const index = CENTER_TABS.indexOf(current);
  if (key === "ArrowRight" || key === "ArrowDown") return CENTER_TABS[(index + 1) % CENTER_TABS.length];
  if (key === "ArrowLeft" || key === "ArrowUp") return CENTER_TABS[(index - 1 + CENTER_TABS.length) % CENTER_TABS.length];
  return key === "Home" ? CENTER_TABS[0] : key === "End" ? CENTER_TABS[CENTER_TABS.length - 1] : null;
}
export function handleTabKeyDown(event: { key: string; preventDefault: () => void }, current: CenterTab, onChange: (tab: CenterTab) => void): CenterTab | null {
  const next = nextTabForKey(current, event.key);
  if (!next) return null;
  event.preventDefault();
  onChange(next);
  return next;
}
export const rolePresetLabel = (value: string) => ROLE_PRESET_OPTIONS.find((o) => o.value === value)?.label || value;
export const runtimeLabel = (value: string) => RUNTIME_OPTIONS.find((o) => o.value === value)?.label || "其他助手";
export const mountScopeLabel = (value: MountScope) => MOUNT_SCOPE_LABELS[value] || value;
export const platformLabel = (value: ChannelPlatform) => PLATFORM_LABELS[value] || value;
export const drawerTypeLabel = (value: Drawer["drawer_type"]) => DRAWER_TYPE_LABELS[value] || value;
export const scopeLabel = (scopes: AgentScope[], key: StewardScope) => scopes.find((s) => s.scope_key === key)?.label || STEWARD_SCOPE_LABELS[key] || key;
export const personaName = (personas: AgentPersona[], id: string) => personas.find((p) => p.id === id)?.name || "未知角色";
export const tokenName = (tokens: AgentTokenInfo[], id: string) => tokens.find((t) => t.id === id)?.name || "Token 不可用（已停用或过期）";
export const mountDisplayName = (mounts: StewardMount[], id: string | null) => (!id ? "未设置" : mounts.find((m) => m.id === id)?.name || "未知挂载");
export const responderNames = (mounts: StewardMount[], ids: string[]) => (!ids.length ? "未配置" : ids.map((id) => mountDisplayName(mounts, id)).join("、"));
export function formatHeartbeat(value: string | null): string {
  if (!value) return "从未心跳";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}
