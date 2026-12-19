import type {
  AgentPersona,
  AgentPersonaCreate,
  AgentPersonaStatus,
  AgentPersonaUpdate,
  AgentScope,
  AgentTokenInfo,
  ChannelBinding,
  ChannelBindingWrite,
  ChannelPlatform,
  Drawer,
  FeishuChat,
  MountScope,
  QuietHoursConfig,
  RuntimeType,
  StewardExport,
  StewardMount,
  StewardMountWrite,
  StewardScope,
} from "@/lib/types";

export type CenterTab = "roles_mounts" | "bindings" | "runtime";
export const CENTER_TABS: CenterTab[] = ["roles_mounts", "bindings", "runtime"];
export type RolePreset = "default" | "pm" | "developer" | "designer" | "analyst" | "research" | "custom";
export type StewardRuntime = RuntimeType;

export const STEWARD_SCOPES: StewardScope[] = [
  "kb:search",
  "file:read",
  "file:upload_personal",
  "file:submit_public",
  "access:approve_owned",
  "governance:approve_access",
  "governance:approve_content",
];

export const STEWARD_SCOPE_LABELS: Record<StewardScope, string> = {
  "kb:search": "检索知识库",
  "file:read": "读取文件与 Wiki",
  "file:upload_personal": "上传至个人/协同抽屉",
  "file:submit_public": "向公共抽屉投递",
  "access:approve_owned": "代批我名下抽屉申请",
  "governance:approve_access": "代批公共抽屉访问申请",
  "governance:approve_content": "代批公共内容入库",
};

export const ROLE_PRESET_OPTIONS: Array<{ value: RolePreset; label: string }> = [
  { value: "default", label: "默认助手" },
  { value: "pm", label: "产品经理" },
  { value: "developer", label: "程序员" },
  { value: "designer", label: "设计师" },
  { value: "analyst", label: "行业分析师" },
  { value: "research", label: "投研助理" },
  { value: "custom", label: "自定义角色" },
];

export const RUNTIME_OPTIONS: Array<{ value: StewardRuntime; label: string }> = [
  { value: "hermes", label: "Hermes Agent" },
  { value: "muse", label: "Muse Agent" },
  { value: "custom", label: "其他自定义管家" },
  { value: "self_runtime", label: "公司内置助手" },
];

export const MOUNT_SCOPE_LABELS: Record<MountScope, string> = {
  org_group: "组织群挂载",
  user_personal_hosted: "个人托管",
  user_personal_byo: "个人自备",
};

export const PLATFORM_LABELS: Record<ChannelPlatform, string> = {
  feishu_group: "飞书群",
  wecom_group: "企业微信群",
  feishu_dm: "飞书私聊",
  weixin_dm: "微信私聊",
  email: "企业邮箱",
};

export const GROUP_PLATFORMS: ChannelPlatform[] = ["feishu_group", "wecom_group"];
export const GROUP_PLATFORM_OPTIONS: Array<{ value: ChannelPlatform; label: string }> = [
  { value: "feishu_group", label: "飞书群" },
  { value: "wecom_group", label: "企业微信群" },
];

export const DRAWER_TYPE_LABELS: Record<Drawer["drawer_type"], string> = {
  personal: "个人私有",
  collab: "协同抽屉",
  department: "部门公共",
  company_public: "公司公共",
};

export const DEFAULT_MAX_AGENT_HOPS = 2;
export type OverflowPolicy = "coalesce_digest" | "drop_silent" | "allow_all";
export const THROTTLE_WINDOW_OPTIONS = [0, 5, 15, 30, 60] as const;
export const OVERFLOW_POLICY_OPTIONS: Array<{ value: OverflowPolicy; label: string }> = [
  { value: "coalesce_digest", label: "合并成 1 条摘要" },
  { value: "drop_silent", label: "静默丢弃" },
  { value: "allow_all", label: "全部直发" },
];
export const DRAWER_AGENT_TOKEN_ENV = "DRAWER_AGENT_TOKEN";
export const EXPORT_TOKEN_ENV_HINT =
  "请在外部管家运行环境中设置环境变量 DRAWER_AGENT_TOKEN（值为该挂载的专用 Agent Token）；本页面不会保存或展示原始 Token。";
export const EXPORTABLE_RUNTIMES: Array<StewardExport["runtime_type"]> = ["hermes", "muse"];

export interface StewardData {
  personas: AgentPersona[];
  tokens: AgentTokenInfo[];
  scopes: AgentScope[];
  mounts: StewardMount[];
  bindings: ChannelBinding[];
  allBindings: ChannelBinding[];
  drawers: Drawer[];
}

export interface StewardApi {
  listDrawers(token: string): Promise<{ accessible: Drawer[]; discoverable: Drawer[] }>;
  listAgentTokens(token: string): Promise<AgentTokenInfo[]>;
  listAgentScopes(token: string): Promise<{ scopes: AgentScope[] }>;
  listAgentPersonas(token: string): Promise<AgentPersona[]>;
  createAgentPersona(token: string, body: AgentPersonaCreate): Promise<AgentPersona>;
  updateAgentPersona(token: string, id: string, body: AgentPersonaUpdate): Promise<AgentPersona>;
  deleteAgentPersona(token: string, id: string): Promise<void>;
  listStewardMounts(token: string): Promise<StewardMount[]>;
  createStewardMount(token: string, body: StewardMountWrite): Promise<StewardMount>;
  updateStewardMount(token: string, id: string, body: StewardMountWrite): Promise<StewardMount>;
  disableStewardMount(token: string, id: string): Promise<void>;
  exportStewardMount(token: string, id: string): Promise<StewardExport>;
  listChannelBindings(token: string): Promise<ChannelBinding[]>;
  createChannelBinding(token: string, body: ChannelBindingWrite): Promise<ChannelBinding>;
  updateChannelBinding(token: string, id: string, body: ChannelBindingWrite): Promise<ChannelBinding>;
  disableChannelBinding(token: string, id: string): Promise<void>;
}

export interface PersonaDraft {
  name: string;
  role_preset: RolePreset;
  system_prompt: string;
}

export interface MountDraft {
  name: string;
  mount_scope: MountScope;
  runtime_type: StewardRuntime;
  persona_id: string;
  service_agent_token_id: string;
  allowed_scopes_json: StewardScope[];
  allowed_extension_slots_json: string[];
  status: "active" | "disabled";
}

export interface BindingDraft {
  platform: ChannelPlatform;
  external_chat_id: string;
  display_name: string;
  bound_drawer_ids_json: string[];
  owner_mode: "external_steward" | "self_runtime";
  primary_broadcaster_mount_id: string | null;
  responder_mount_ids_json: string[];
  max_agent_hops: number;
  realtime_broadcast_enabled: boolean;
  cron_digest_expr: string | null;
  allow_ingest_files: boolean;
  allow_proactive_broadcast: boolean;
  throttle_window_minutes: number;
  overflow_policy: OverflowPolicy;
  quiet_hours_json: QuietHoursConfig | null;
  urgent_bypass: boolean;
  enabled: boolean;
}

export interface LoadOutcome {
  ok: boolean;
  forbidden: boolean;
  error: string | null;
  data: StewardData;
}

export interface MutationOutcome {
  ok: boolean;
  error: string | null;
  forbidden: boolean;
  data?: StewardData;
}

export interface ExportPackageResult {
  filename: string;
  jsonText: string;
  fileNames: string[];
  envHint: string;
}

export interface ExportSummary {
  filename: string;
  fileNames: string[];
  envHint: string;
}

export function emptyStewardData(): StewardData {
  return { personas: [], tokens: [], scopes: [], mounts: [], bindings: [], allBindings: [], drawers: [] };
}

export function createDefaultPersonaDraft(): PersonaDraft {
  return { name: "", role_preset: "default", system_prompt: "" };
}

export function createDefaultMountDraft(): MountDraft {
  return {
    name: "",
    mount_scope: "org_group",
    runtime_type: "hermes",
    persona_id: "",
    service_agent_token_id: "",
    allowed_scopes_json: [],
    allowed_extension_slots_json: [],
    status: "disabled",
  };
}

export function createDefaultBindingDraft(): BindingDraft {
  return {
    platform: "feishu_group",
    external_chat_id: "",
    display_name: "",
    bound_drawer_ids_json: [],
    owner_mode: "external_steward",
    primary_broadcaster_mount_id: null,
    responder_mount_ids_json: [],
    max_agent_hops: DEFAULT_MAX_AGENT_HOPS,
    realtime_broadcast_enabled: false,
    cron_digest_expr: null,
    allow_ingest_files: false,
    allow_proactive_broadcast: false,
    throttle_window_minutes: 30,
    overflow_policy: "coalesce_digest",
    quiet_hours_json: null,
    urgent_bypass: true,
    enabled: false,
  };
}

export function draftFromPersona(persona: AgentPersona): PersonaDraft {
  return {
    name: persona.name,
    role_preset: persona.role_preset,
    system_prompt: persona.system_prompt,
  };
}

export function draftFromMount(mount: StewardMount): MountDraft {
  return {
    name: mount.name,
    mount_scope: mount.mount_scope,
    runtime_type: mount.runtime_type,
    persona_id: mount.persona_id,
    service_agent_token_id: mount.service_agent_token_id,
    allowed_scopes_json: [...mount.allowed_scopes_json],
    allowed_extension_slots_json: [...mount.allowed_extension_slots_json],
    status: mount.status,
  };
}

export function feishuBindingEditor(chat: FeishuChat, mountId: string, bindings: ChannelBinding[]) {
  const existing = bindings.find(b => b.platform === "feishu_group" && b.external_chat_id === chat.chat_id);
  if (existing) return { editingId: existing.id, draft: draftFromBinding(existing) };
  return {
    editingId: null,
    draft: {
      ...createDefaultBindingDraft(),
      external_chat_id: chat.chat_id,
      display_name: chat.name.slice(0, 120),
      responder_mount_ids_json: [mountId],
    },
  };
}

export function draftFromBinding(binding: ChannelBinding): BindingDraft {
  return {
    platform: binding.platform,
    external_chat_id: binding.external_chat_id,
    display_name: binding.display_name,
    bound_drawer_ids_json: [...binding.bound_drawer_ids_json],
    owner_mode: binding.owner_mode,
    primary_broadcaster_mount_id: binding.primary_broadcaster_mount_id ?? null,
    responder_mount_ids_json: [...binding.responder_mount_ids_json],
    max_agent_hops: binding.max_agent_hops,
    realtime_broadcast_enabled: binding.realtime_broadcast_enabled,
    cron_digest_expr: binding.cron_digest_expr ?? null,
    allow_ingest_files: binding.allow_ingest_files,
    allow_proactive_broadcast: binding.allow_proactive_broadcast ?? false,
    throttle_window_minutes: binding.throttle_window_minutes ?? 30,
    overflow_policy: binding.overflow_policy ?? "coalesce_digest",
    quiet_hours_json: binding.quiet_hours_json ? { ...binding.quiet_hours_json } : null,
    urgent_bypass: binding.urgent_bypass ?? true,
    enabled: binding.enabled,
  };
}

export function toggleId(ids: string[], id: string): string[] {
  return ids.includes(id) ? ids.filter((item) => item !== id) : [...ids, id];
}

export function parseSlotList(text: string): string[] {
  const seen = new Set<string>();
  const result: string[] = [];
  for (const part of text.split(/[,，、\n]+/)) {
    const item = part.trim();
    if (item && !seen.has(item)) {
      seen.add(item);
      result.push(item);
    }
  }
  return result;
}

export function selectOrgPersonas(personas: AgentPersona[]): AgentPersona[] {
  return personas.filter((persona) => persona.owner_scope === "org_shared");
}

export function isPersonaDisabled(persona: Pick<AgentPersona, "status"> | { status?: string }): boolean {
  return persona.status === "disabled";
}

export function personaStatusLabel(status: string | undefined): string {
  return status === "disabled" ? "已停用" : "启用中";
}

export function nextPersonaStatus(persona: Pick<AgentPersona, "status"> | { status?: string }): AgentPersonaStatus {
  return persona.status === "disabled" ? "active" : "disabled";
}

export function selectActiveOrgPersonas(personas: AgentPersona[]): AgentPersona[] {
  return selectOrgPersonas(personas).filter((persona) => !isPersonaDisabled(persona));
}

export function mountPersonaWarning(
  personas: AgentPersona[],
  personaId: string
): "unknown" | "disabled" | null {
  const persona = personas.find((item) => item.id === personaId);
  if (!persona) return "unknown";
  if (isPersonaDisabled(persona)) return "disabled";
  return null;
}

export function selectUsableTokens(tokens: AgentTokenInfo[], now = Date.now()): AgentTokenInfo[] {
  return tokens.filter((token) => {
    if (!token.is_active) return false;
    if (!token.expires_at) return true;
    const expiry = new Date(token.expires_at).getTime();
    return Number.isNaN(expiry) || expiry > now;
  });
}

export function isBindableDrawer(drawer: Drawer, currentUserId: string): boolean {
  if (drawer.drawer_type === "personal") return false;
  if (drawer.drawer_type === "collab") return drawer.owner_user_id === currentUserId;
  return drawer.drawer_type === "company_public" || drawer.drawer_type === "department";
}

export function selectBindableDrawers(
  drawerResponse: { accessible: Drawer[]; discoverable: Drawer[] },
  currentUserId: string
): Drawer[] {
  // Only drawers present in `accessible` can be bound; `discoverable` is never bindable.
  return drawerResponse.accessible.filter((drawer) => isBindableDrawer(drawer, currentUserId));
}

export function selectOrgMounts(mounts: StewardMount[]): StewardMount[] {
  return mounts.filter((mount) => mount.mount_scope === "org_group");
}

export function selectGroupBindings(bindings: ChannelBinding[]): ChannelBinding[] {
  return bindings.filter((binding) => GROUP_PLATFORMS.includes(binding.platform));
}

const FORBIDDEN_RE = /(^|\D)(401|403)(\D|$)|forbidden|无权访问|权限不足|仅.{0,8}(总监管|管理员)|需要.{0,8}(总监管|管理员)|登录令牌|登录状态|未提供登录凭证|安全红线|账号不存在或已停用/i;

export function errorStatus(err: unknown): number | undefined {
  const status = (err as { status?: unknown } | null)?.status;
  return typeof status === "number" ? status : undefined;
}

export function isForbiddenError(message: string, status?: number): boolean {
  if (status === 401 || status === 403) return true;
  return FORBIDDEN_RE.test(message || "");
}

export function isAuthFailure(err: unknown): boolean {
  const message = (err as Error | null)?.message || "";
  return isForbiddenError(message, errorStatus(err));
}

export async function loadStewardData(
  apiClient: StewardApi,
  token: string,
  currentUserId: string
): Promise<LoadOutcome> {
  try {
    const optionalOrgData = <T,>(promise: Promise<T[]>): Promise<T[]> =>
      promise.catch((err: unknown) => {
        const status = (err as { status?: number })?.status;
        const message = String((err as Error)?.message || "");
        if (status === 403 || message.includes("403")) return [];
        throw err;
      });
    const [drawerResponse, tokens, scopeResponse, personas, mounts, bindings] = await Promise.all([
      apiClient.listDrawers(token),
      apiClient.listAgentTokens(token),
      apiClient.listAgentScopes(token),
      optionalOrgData(apiClient.listAgentPersonas(token)),
      optionalOrgData(apiClient.listStewardMounts(token)),
      apiClient.listChannelBindings(token),
    ]);
    return {
      ok: true,
      forbidden: false,
      error: null,
      data: {
        personas: selectOrgPersonas(personas),
        tokens: selectUsableTokens(tokens),
        scopes: scopeResponse.scopes,
        mounts: selectOrgMounts(mounts),
        bindings: selectGroupBindings(bindings),
        allBindings: Array.isArray(bindings) ? bindings.slice() : [],
        drawers: selectBindableDrawers(drawerResponse, currentUserId),
      },
    };
  } catch (err) {
    const message = (err as Error)?.message || "加载管家挂载与通道中心失败";
    return {
      ok: false,
      forbidden: isAuthFailure(err),
      error: message,
      data: emptyStewardData(),
    };
  }
}

export function validatePersonaDraft(draft: PersonaDraft): string | null {
  const name = draft.name.trim();
  if (!name) return "请填写组织角色名称";
  if (name.length > 120) return "角色名称不能超过 120 个字符";
  if (!ROLE_PRESET_OPTIONS.some((option) => option.value === draft.role_preset)) return "请选择有效的角色预设";
  return null;
}

export function buildPersonaCreate(draft: PersonaDraft): AgentPersonaCreate {
  const body: AgentPersonaCreate = {
    name: draft.name.trim(),
    owner_scope: "org_shared",
    role_preset: draft.role_preset,
  };
  const prompt = draft.system_prompt.trim();
  if (prompt) body.system_prompt = prompt;
  return body;
}

export function buildPersonaUpdate(
  draft: PersonaDraft,
  persona: AgentPersona,
  statusOverride?: AgentPersonaStatus
): AgentPersonaUpdate {
  return {
    name: draft.name.trim(),
    avatar: persona.avatar ?? "",
    role_preset: draft.role_preset,
    system_prompt: draft.system_prompt.trim(),
    bound_skill_ids_json: [...(persona.bound_skill_ids_json ?? [])],
    preferred_model_id: persona.preferred_model_id ?? null,
    default_drawer_ids_json: [...(persona.default_drawer_ids_json ?? [])],
    allowed_extension_slots_json: [...(persona.allowed_extension_slots_json ?? [])],
    status: statusOverride ?? (isPersonaDisabled(persona) ? "disabled" : "active"),
  };
}

export function mountTokenOptions(tokens: AgentTokenInfo[], mounts: StewardMount[], editingId: string | null) {
  const reserved = new Map(mounts.map((m) => [m.service_agent_token_id, m.id]));
  return tokens.filter((t) => editingId ? reserved.get(t.id) === editingId : !reserved.has(t.id));
}

export function matchesOwner(mode: BindingDraft["owner_mode"], runtime: StewardRuntime) {
  return (mode === "self_runtime") === (runtime === "self_runtime");
}

export interface MountValidationContext {
  editingId?: string | null;
  bindings?: ChannelBinding[];
  personas?: AgentPersona[];
  tokens?: AgentTokenInfo[];
}

export function validateMountDraft(draft: MountDraft, context: MountValidationContext = {}): string | null {
  const name = draft.name.trim();
  if (!name) return "请填写管家挂载名称";
  if (name.length > 120) return "挂载名称不能超过 120 个字符";
  if (draft.mount_scope !== "org_group") return "Phase 1 仅支持 org_group 组织群挂载";
  if (!draft.persona_id) return "请选择绑定的组织角色";
  if (context.personas) {
    const selected = context.personas.find(
      (p) => p.id === draft.persona_id && p.owner_scope === "org_shared"
    );
    if (!selected) return "只能绑定本页列出的组织共享角色";
    if (isPersonaDisabled(selected)) return "角色已停用，禁止绑定或启用挂载";
  }
  if (!draft.service_agent_token_id) return "请选择本人专用 Agent Token";
  if (
    context.tokens &&
    !context.tokens.some((t) => t.id === draft.service_agent_token_id)
  ) {
    return "请选择有效且未过期的本人专用 Agent Token";
  }
  const id = context.editingId;
  if (id && context.bindings?.some((b) =>
    (b.primary_broadcaster_mount_id === id || b.responder_mount_ids_json.includes(id)) &&
    !matchesOwner(b.owner_mode, draft.runtime_type)
  )) return "运行时与现有群绑定的归属模式不一致，请先调整绑定";
  if (new Set(draft.allowed_scopes_json).size !== draft.allowed_scopes_json.length) return "授权范围不允许重复项";
  if (draft.allowed_scopes_json.some((scope) => !STEWARD_SCOPES.includes(scope))) return "包含未知的授权范围";
  if (new Set(draft.allowed_extension_slots_json).size !== draft.allowed_extension_slots_json.length) {
    return "扩展槽位不允许重复项";
  }
  if (draft.allowed_extension_slots_json.some((slot) => !slot.trim() || slot.length > 120)) {
    return "扩展槽位名称须为 1–120 个字符";
  }
  if (draft.status !== "active" && draft.status !== "disabled") return "挂载状态无效";
  return null;
}

export function buildMountWrite(draft: MountDraft): StewardMountWrite {
  return {
    name: draft.name.trim(),
    mount_scope: draft.mount_scope,
    runtime_type: draft.runtime_type,
    persona_id: draft.persona_id,
    service_agent_token_id: draft.service_agent_token_id,
    allowed_scopes_json: [...draft.allowed_scopes_json],
    allowed_extension_slots_json: [...draft.allowed_extension_slots_json],
    status: draft.status === "active" ? "active" : "disabled",
  };
}

export interface BindingValidationContext {
  drawers?: Drawer[];
  mounts?: StewardMount[];
}

const HHMM_RE = /^([01]\d|2[0-3]):[0-5]\d$/;

export function validateQuietHours(quiet: QuietHoursConfig | null): string | null {
  if (!quiet || !quiet.enabled) return null;
  const start = (quiet.start || "").trim();
  const end = (quiet.end || "").trim();
  if (!HHMM_RE.test(start) || !HHMM_RE.test(end) || start === end) {
    return "静音时段起止时间须为不同的 HH:MM 格式，例如 22:00 至 08:00";
  }
  return null;
}

export function validateBindingDraft(draft: BindingDraft, context: BindingValidationContext = {}): string | null {
  if (!GROUP_PLATFORMS.includes(draft.platform)) return "Phase 1 仅支持飞书群或企业微信群绑定";
  const displayName = draft.display_name.trim();
  if (!displayName) return "请填写群名称";
  if (displayName.length > 120) return "群名称不能超过 120 个字符";
  const chatId = draft.external_chat_id.trim();
  if (!chatId) return "请填写群外部 ID";
  if (chatId.length > 255) return "群外部 ID 不能超过 255 个字符";
  if (/\s/.test(chatId)) return "群外部 ID 不能包含空白字符";
  const drawerIds = draft.bound_drawer_ids_json;
  if (new Set(drawerIds).size !== drawerIds.length) return "抽屉白名单不允许重复项";
  if (context.drawers) {
    const allowedIds = new Set(context.drawers.map((drawer) => drawer.id));
    if (drawerIds.some((id) => !allowedIds.has(id))) {
      return "白名单包含不可绑定的抽屉（个人、仅可发现或无权授权的协同抽屉不可绑定）";
    }
  }
  const hops = Number(draft.max_agent_hops);
  if (!Number.isInteger(hops) || hops < 1 || hops > 8) return "接力上限 max_agent_hops 须为 1–8 的整数";
  const minutes = Number(draft.throttle_window_minutes);
  if (!Number.isInteger(minutes) || minutes < 0 || minutes > 1440) {
    return "合并窗口须为 0–1440 的整数分钟";
  }
  if (!OVERFLOW_POLICY_OPTIONS.some((option) => option.value === draft.overflow_policy)) {
    return "请选择有效的超出处理策略";
  }
  const quietError = validateQuietHours(draft.quiet_hours_json);
  if (quietError) return quietError;
  const primary = draft.primary_broadcaster_mount_id || null;
  const cronExpr = draft.cron_digest_expr?.trim() || null;
  if (cronExpr && cronExpr.length > 120) return "定时简报表达式不能超过 120 个字符";
  if ((draft.realtime_broadcast_enabled || cronExpr) && !primary) {
    return "开启实时播报或定时简报须指定唯一主播报者";
  }
  if (context.mounts) {
    const orgMountIds = new Set(context.mounts.filter((m) => m.mount_scope === "org_group").map((m) => m.id));
    if (primary && !orgMountIds.has(primary)) return "主播报者必须是已登记的 org_group 管家挂载";
    const responders = draft.responder_mount_ids_json;
    if (new Set(responders).size !== responders.length) return "响应角色不允许重复项";
    if (responders.some((id) => !orgMountIds.has(id))) return "响应角色必须是已登记的 org_group 管家挂载";
    if (context.mounts.some((m) => (m.id === primary || responders.includes(m.id)) &&
      !matchesOwner(draft.owner_mode, m.runtime_type))) return "主播报者和响应角色的运行时须与群归属模式一致";
  }
  if (draft.enabled && drawerIds.length === 0) return "启用通道须至少选择一个抽屉白名单";
  if (draft.enabled && !primary && draft.responder_mount_ids_json.length === 0) {
    return "启用通道须指定唯一主播报者或至少一个响应角色";
  }
  return null;
}

export function buildBindingWrite(draft: BindingDraft): ChannelBindingWrite {
  const cronExpr = draft.cron_digest_expr?.trim() || null;
  const quiet = draft.quiet_hours_json;
  return {
    platform: draft.platform,
    external_chat_id: draft.external_chat_id.trim(),
    external_identity_link_id: null,
    display_name: draft.display_name.trim(),
    bound_drawer_ids_json: [...draft.bound_drawer_ids_json],
    owner_mode: draft.owner_mode,
    primary_broadcaster_mount_id: draft.primary_broadcaster_mount_id || null,
    responder_mount_ids_json: [...draft.responder_mount_ids_json],
    max_agent_hops: Number(draft.max_agent_hops),
    realtime_broadcast_enabled: draft.realtime_broadcast_enabled,
    cron_digest_expr: cronExpr,
    allow_ingest_files: draft.allow_ingest_files,
    allow_proactive_broadcast: Boolean(draft.allow_proactive_broadcast),
    throttle_window_minutes: Number(draft.throttle_window_minutes),
    overflow_policy: draft.overflow_policy,
    quiet_hours_json: quiet && quiet.enabled
      ? { enabled: true, start: quiet.start.trim(), end: quiet.end.trim() }
      : null,
    urgent_bypass: Boolean(draft.urgent_bypass),
    enabled: draft.enabled,
  };
}

function errorText(err: unknown, fallback: string): string {
  return (err as Error)?.message || fallback;
}

function mutationFromLoad(load: LoadOutcome): MutationOutcome {
  if (load.ok) return { ok: true, error: null, forbidden: false, data: load.data };
  return { ok: false, error: load.error, forbidden: load.forbidden };
}

export async function createPersonaAndReload(
  apiClient: StewardApi,
  token: string,
  draft: PersonaDraft,
  currentUserId: string
): Promise<MutationOutcome> {
  return savePersonaAndReload(apiClient, token, draft, null, currentUserId);
}

export async function savePersonaAndReload(
  apiClient: StewardApi,
  token: string,
  draft: PersonaDraft,
  editingPersona: AgentPersona | null,
  currentUserId: string
): Promise<MutationOutcome> {
  const validationError = validatePersonaDraft(draft);
  if (validationError) return { ok: false, error: validationError, forbidden: false };
  try {
    if (editingPersona) {
      await apiClient.updateAgentPersona(
        token,
        editingPersona.id,
        buildPersonaUpdate(draft, editingPersona)
      );
    } else {
      await apiClient.createAgentPersona(token, buildPersonaCreate(draft));
    }
  } catch (err) {
    const message = errorText(err, editingPersona ? "保存组织角色失败" : "登记组织角色失败");
    return { ok: false, error: message, forbidden: isAuthFailure(err) };
  }
  return mutationFromLoad(await loadStewardData(apiClient, token, currentUserId));
}

export async function togglePersonaAndReload(
  apiClient: StewardApi,
  token: string,
  persona: AgentPersona,
  currentUserId: string
): Promise<MutationOutcome> {
  const draft = draftFromPersona(persona);
  const body = buildPersonaUpdate(draft, persona, nextPersonaStatus(persona));
  try {
    await apiClient.updateAgentPersona(token, persona.id, body);
  } catch (err) {
    const message = errorText(err, "切换组织角色状态失败");
    return { ok: false, error: message, forbidden: isAuthFailure(err) };
  }
  return mutationFromLoad(await loadStewardData(apiClient, token, currentUserId));
}

export async function deletePersonaAndReload(
  apiClient: StewardApi,
  token: string,
  personaId: string,
  currentUserId: string
): Promise<MutationOutcome> {
  try {
    await apiClient.deleteAgentPersona(token, personaId);
  } catch (err) {
    const message = errorText(err, "删除组织角色失败");
    return { ok: false, error: message, forbidden: isAuthFailure(err) };
  }
  return mutationFromLoad(await loadStewardData(apiClient, token, currentUserId));
}

export async function saveMountAndReload(
  apiClient: StewardApi,
  token: string,
  draft: MountDraft,
  editingId: string | null,
  currentUserId: string,
  context: MountValidationContext = {}
): Promise<MutationOutcome> {
  const validationError = validateMountDraft(draft, context);
  if (validationError) return { ok: false, error: validationError, forbidden: false };
  const body = buildMountWrite(draft);
  try {
    if (editingId) await apiClient.updateStewardMount(token, editingId, body);
    else await apiClient.createStewardMount(token, body);
  } catch (err) {
    const message = errorText(err, "保存管家挂载失败");
    return { ok: false, error: message, forbidden: isAuthFailure(err) };
  }
  return mutationFromLoad(await loadStewardData(apiClient, token, currentUserId));
}

export async function disableMountAndReload(
  apiClient: StewardApi,
  token: string,
  mountId: string,
  currentUserId: string
): Promise<MutationOutcome> {
  try {
    await apiClient.disableStewardMount(token, mountId);
  } catch (err) {
    const message = errorText(err, "停用管家挂载失败");
    return { ok: false, error: message, forbidden: isAuthFailure(err) };
  }
  return mutationFromLoad(await loadStewardData(apiClient, token, currentUserId));
}

export async function saveBindingAndReload(
  apiClient: StewardApi,
  token: string,
  draft: BindingDraft,
  editingId: string | null,
  currentUserId: string,
  context: BindingValidationContext = {}
): Promise<MutationOutcome> {
  const validationError = validateBindingDraft(draft, context);
  if (validationError) return { ok: false, error: validationError, forbidden: false };
  const body = buildBindingWrite(draft);
  try {
    if (editingId) await apiClient.updateChannelBinding(token, editingId, body);
    else await apiClient.createChannelBinding(token, body);
  } catch (err) {
    const message = errorText(err, "保存群绑定失败");
    return { ok: false, error: message, forbidden: isAuthFailure(err) };
  }
  return mutationFromLoad(await loadStewardData(apiClient, token, currentUserId));
}

export async function disableBindingAndReload(
  apiClient: StewardApi,
  token: string,
  bindingId: string,
  currentUserId: string
): Promise<MutationOutcome> {
  try {
    await apiClient.disableChannelBinding(token, bindingId);
  } catch (err) {
    const message = errorText(err, "停用群绑定失败");
    return { ok: false, error: message, forbidden: isAuthFailure(err) };
  }
  return mutationFromLoad(await loadStewardData(apiClient, token, currentUserId));
}

export function isExportableRuntime(runtime: RuntimeType): runtime is StewardExport["runtime_type"] {
  return runtime === "hermes" || runtime === "muse";
}

export function stewardExportFilename(mount: Pick<StewardMount, "name" | "runtime_type">): string {
  const base =
    mount.name
      .trim()
      .replace(/[^\w\u4e00-\u9fa5-]+/g, "-")
      .replace(/-+/g, "-")
      .replace(/^-|-$/g, "") || "steward";
  return `${base}-${mount.runtime_type}-config.json`;
}

export function serializeStewardExport(pkg: StewardExport): string {
  return JSON.stringify(pkg, null, 2);
}

export async function exportMountPackage(
  apiClient: StewardApi,
  token: string,
  mount: Pick<StewardMount, "id" | "name" | "runtime_type">
): Promise<ExportPackageResult> {
  if (!isExportableRuntime(mount.runtime_type)) {
    throw new Error("仅 Hermes / Muse 管家支持导出配置包");
  }
  const pkg = await apiClient.exportStewardMount(token, mount.id);
  return {
    filename: stewardExportFilename(mount),
    jsonText: serializeStewardExport(pkg),
    fileNames: Object.keys(pkg.files),
    envHint: EXPORT_TOKEN_ENV_HINT,
  };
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
  if (key === "Home") return CENTER_TABS[0];
  if (key === "End") return CENTER_TABS[CENTER_TABS.length - 1];
  return null;
}

export function handleTabKeyDown(
  event: { key: string; preventDefault: () => void },
  current: CenterTab,
  onChange: (tab: CenterTab) => void
): CenterTab | null {
  const next = nextTabForKey(current, event.key);
  if (!next) return null;
  event.preventDefault();
  onChange(next);
  return next;
}

export function rolePresetLabel(value: string): string {
  return ROLE_PRESET_OPTIONS.find((option) => option.value === value)?.label || value;
}

export function runtimeLabel(value: RuntimeType): string {
  return RUNTIME_OPTIONS.find((option) => option.value === value)?.label || value;
}

export function mountScopeLabel(value: MountScope): string {
  return MOUNT_SCOPE_LABELS[value] || value;
}

export function platformLabel(value: ChannelPlatform): string {
  return PLATFORM_LABELS[value] || value;
}

export function drawerTypeLabel(value: Drawer["drawer_type"]): string {
  return DRAWER_TYPE_LABELS[value] || value;
}

export function scopeLabel(scopes: AgentScope[], key: StewardScope): string {
  return scopes.find((scope) => scope.scope_key === key)?.label || STEWARD_SCOPE_LABELS[key] || key;
}

export function personaName(personas: AgentPersona[], id: string): string {
  return personas.find((persona) => persona.id === id)?.name || "未知角色";
}

export function tokenName(tokens: AgentTokenInfo[], id: string): string {
  return tokens.find((token) => token.id === id)?.name || "Token 不可用（已停用或过期）";
}

export function mountDisplayName(mounts: StewardMount[], id: string | null): string {
  if (!id) return "未设置";
  return mounts.find((mount) => mount.id === id)?.name || "未知挂载";
}

export function responderNames(mounts: StewardMount[], ids: string[]): string {
  if (!ids.length) return "未配置";
  return ids.map((id) => mountDisplayName(mounts, id)).join("、");
}

export function formatHeartbeat(value: string | null): string {
  if (!value) return "从未心跳";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (num: number) => String(num).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}
