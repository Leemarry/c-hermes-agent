import type {
  AccessRequest, AgentHubAssignment, AgentHubAssignmentWrite, AgentHubItem, AgentHubModelUpdate,
  AgentHubWizardRequest, AgentPersona, AgentPersonaCreate, AgentPersonaUpdate, AgentScope, AgentTokenInfo,
  AiModelProvider, Asset, AssetRelayInfo, AuditEntry, BizModulesAdminResponse, ChannelBinding,
  ChannelBindingWrite, ChannelDeliveryLog, ChannelRuntimeStatus, ChatAssistant, ChatMessage, ChatSession, RecentChatSession,
  Collection, CollectionGrant, DelegatablePermission, DeliveryQuery, Department, DistillPreviewResult,
  Drawer, DrawerGrant, DrawerUpdate, EventDeliveryItem, ExternalIdentityLink, FeishuCommand,
  FeatureCatalogResponse, FeishuResult, GovernanceHistoryItem, InsightRule, InsightRun,
  InsightRunList, LineageInfo, ModelPreset, NotificationEndpoint, NotificationPreferences,
  NotificationSubscriptionCreate, NotificationSubscriptionItem, NotificationSummary, PendingGovernanceData,
  PermissionRequestItem, PlatformLimitsResponse, PromoteCheckResult, PromptTemplateItem, RbacConfig, SearchHit, SkillCloneResult,
  SkillPackage, StewardExport, StewardMount, StewardMountWrite, SystemCapabilities, User, UserGroup,
  UserModelProfile, UserModelProfileTest, UserModelProfileWrite, WikiPageDetail, WikiPageSummary,
  WorkstationData, WorkstationSkill,
} from "./types";
import { openSseStream } from "./sse";
const API_BASE = "/api/v1";
const TOKEN_STORAGE_KEY = "dh_jwt";
/** Single owner of browser token persistence; UI code must use these helpers instead of touching localStorage. */
export function getStoredToken(): string | null {
  try { return window.localStorage.getItem(TOKEN_STORAGE_KEY); } catch { return null; }
}
export function setStoredToken(token: string): void {
  try { window.localStorage.setItem(TOKEN_STORAGE_KEY, token); } catch { /* storage blocked */ }
}
export function clearStoredToken(): void {
  try { window.localStorage.removeItem(TOKEN_STORAGE_KEY); } catch { /* storage blocked */ }
}
export function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const i = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
  return `${(bytes / 1024 ** i).toFixed(i === 0 ? 0 : 2)} ${units[i]}`;
}
export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) { super(message); this.name = "ApiError"; this.status = status; }
}
async function req<T>(path: string, token: string | null, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers || {});
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  let resp: Response;
  try { resp = await fetch(`${API_BASE}${path}`, { ...init, headers }); } catch { throw new ApiError(0, "无法连接服务，请检查网络后重试"); }
  if (!resp.ok) {
    let msg = `请求失败 (${resp.status})`;
    try {
      const err = await resp.json();
      if (err?.detail) msg = typeof err.detail === "string" ? err.detail : JSON.stringify(err.detail);
    } catch { /* non-json error body */ }
    throw new ApiError(resp.status, msg);
  }
  return (resp.status === 204 ? undefined : await resp.json()) as T;
}
const get = <T,>(t: string | null, path: string) => req<T>(path, t);
const send = <T,>(method: string, t: string | null, path: string, body?: unknown) =>
  req<T>(path, t, { method, body: body === undefined ? undefined : body instanceof FormData ? body : JSON.stringify(body) });
const post = <T,>(t: string | null, path: string, body?: unknown) => send<T>("POST", t, path, body);
const put = <T,>(t: string | null, path: string, body?: unknown) => send<T>("PUT", t, path, body);
const patch = <T,>(t: string | null, path: string, body?: unknown) => send<T>("PATCH", t, path, body);
const del = <T,>(t: string | null, path: string) => send<T>("DELETE", t, path);
const enc = encodeURIComponent;
function qs(params: Record<string, string | boolean | undefined>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== "" && v !== false) sp.set(k, String(v));
  const s = sp.toString();
  return s ? `?${s}` : "";
}
export interface IngestResult {
  status: string; chunks_created: number; collection_id: string | null; collection_name: string | null;
  classification_mode?: string; auto_created_collection?: boolean; tags?: string[]; wiki_compiled?: boolean; wiki_page_id: string | null;
}
export const api = {
  systemCapabilities: (t: string) => get<SystemCapabilities>(t, "/system/capabilities"),
  getPlatformLimits: (t: string) => get<PlatformLimitsResponse>(t, "/system/platform-limits"),
  updatePlatformLimits: (t: string, updates: Record<string, number | null>) =>
    put<PlatformLimitsResponse>(t, "/system/platform-limits", { updates }),
  searchFeatureCatalog: (t: string, q?: string, category?: string) => {
    const p = new URLSearchParams();
    if (q) p.set("q", q);
    if (category) p.set("category", category);
    const qs = p.toString();
    return get<FeatureCatalogResponse>(t, `/system/feature-catalog${qs ? `?${qs}` : ""}`);
  },
  listAdminBizModules: (t: string) => get<BizModulesAdminResponse>(t, "/biz-registry/admin/services"),
  updateAdminBizModules: (t: string, enabledBiz: string[]) => put<BizModulesAdminResponse>(t, "/biz-registry/admin/enabled", { enabled_biz: enabledBiz }),
  listExternalEventSubscriptions: (t: string) => get<{ subscriptions: import("./types").ExternalEventSubscriptionItem[] }>(t, "/biz-registry/event-subscriptions"),
  createExternalEventSubscription: (t: string, payload: Record<string, unknown>) => post<import("./types").ExternalEventSubscriptionItem>(t, "/biz-registry/event-subscriptions", payload),
  updateExternalEventSubscription: (t: string, subId: string, payload: Record<string, unknown>) => patch<import("./types").ExternalEventSubscriptionItem>(t, `/biz-registry/event-subscriptions/${enc(subId)}`, payload),
  deleteExternalEventSubscription: (t: string, subId: string) => del<void>(t, `/biz-registry/event-subscriptions/${enc(subId)}`),
  listExternalEventDeliveries: (t: string, subId: string, limit = 30) => get<{ deliveries: import("./types").ExternalEventDeliveryItem[] }>(t, `/biz-registry/event-subscriptions/${enc(subId)}/deliveries?limit=${limit}`),
  testExternalEventSubscription: (t: string, subId: string) => post<import("./types").ExternalEventDeliveryItem>(t, `/biz-registry/event-subscriptions/${enc(subId)}/test`),
  listHarnessRegistrations: (t: string) => get<{ registrations: import("./types").HarnessRegistrationItem[] }>(t, "/harness-registry"),
  createHarnessRegistration: (t: string, payload: Record<string, unknown>) => post<import("./types").HarnessRegistrationItem>(t, "/harness-registry", payload),
  updateHarnessRegistration: (t: string, regId: string, payload: Record<string, unknown>) => patch<import("./types").HarnessRegistrationItem>(t, `/harness-registry/${enc(regId)}`, payload),
  deleteHarnessRegistration: (t: string, regId: string) => del<void>(t, `/harness-registry/${enc(regId)}`),
  systemOverview: (t: string) => get<{ configured_models: number; enabled_hermes: number; sent_24h: number; failed_24h: number }>(t, "/system/overview"),
  modelPresets: (t: string) => get<ModelPreset[]>(t, "/admin/models/presets"),
  login: (username: string, password: string) => post<{ access_token: string; user: User }>(null, "/auth/login", { username, password }),
  me: (t: string) => get<User>(t, "/auth/me"),
  listDepartments: (t: string) => get<Department[]>(t, "/org/departments"),
  listUsers: (t: string) => get<User[]>(t, "/org/users"),
  createUser: (t: string, payload: Record<string, unknown>) => post<User>(t, "/org/users", payload),
  offboardUser: (t: string, userId: string, payload: import("./types").UserOffboardPayload) => post<import("./types").UserOffboardResult>(t, `/org/users/${enc(userId)}/offboard`, payload),
  updateUserDepartment: (t: string, userId: string, departmentId: string | null) => patch<User>(t, `/org/users/${enc(userId)}/department`, { department_id: departmentId }),
  getRbacConfig: (t: string) => get<RbacConfig>(t, "/org/rbac"),
  updateRoleRbac: (t: string, roleName: string, permissions: string[]) => put<RbacConfig>(t, `/org/rbac/roles/${enc(roleName)}`, { permissions }),
  updateGroupRbac: (t: string, groupId: string, permissions: string[]) => put<RbacConfig>(t, `/org/rbac/groups/${enc(groupId)}`, { permissions }),
  listDelegatablePermissions: (t: string) => get<DelegatablePermission[]>(t, "/org/rbac/delegatable"),
  listPermissionRequests: (t: string) => get<PermissionRequestItem[]>(t, "/org/rbac/requests"),
  createPermissionRequest: (t: string, permission_key: string, reason: string) => post<PermissionRequestItem>(t, "/org/rbac/requests", { permission_key, reason }),
  decidePermissionRequest: (t: string, requestId: string, decision: "approve" | "reject", note = "") => post<PermissionRequestItem>(t, `/org/rbac/requests/${enc(requestId)}/decide`, { decision, note }),
  createGroup: (t: string, payload: { name: string; description?: string; member_user_ids?: string[] }) => post<UserGroup>(t, "/org/groups", payload),
  updateGroupMembers: (t: string, groupId: string, memberUserIds: string[]) => put<UserGroup>(t, `/org/groups/${enc(groupId)}/members`, { member_user_ids: memberUserIds }),
  deleteGroup: (t: string, groupId: string) => del<void>(t, `/org/groups/${enc(groupId)}`),
  listGroups: (t: string) => get<UserGroup[]>(t, "/org/groups"),
  listDrawers: (t: string) => get<{ accessible: Drawer[]; discoverable: Drawer[] }>(t, "/drawers"),
  createDrawer: (t: string, payload: Record<string, unknown>) => post<Drawer>(t, "/drawers", payload),
  forkDrawer: (t: string, drawerId: string, payload: { name: string; description?: string; carve_quota_mb?: number; ai_privacy_mode?: Drawer["ai_privacy_mode"]; include_assets?: boolean; include_wiki?: boolean }) =>
    post<import("./types").DrawerForkOut>(t, `/drawers/${enc(drawerId)}/fork`, payload),
  updateDrawer: (t: string, id: string, payload: DrawerUpdate) => patch<Drawer>(t, `/drawers/${enc(id)}`, payload),
  dissolveDrawer: (t: string, id: string) => del<{ status: string; reclaimed_bytes: number }>(t, `/drawers/${id}`),
  listDrawerGrants: (t: string, drawerId: string) => get<DrawerGrant[]>(t, `/drawers/${drawerId}/grants`),
  upsertDrawerGrant: (t: string, drawerId: string, payload: Record<string, unknown>) => post<DrawerGrant>(t, `/drawers/${drawerId}/grants`, payload),
  kickMember: (t: string, drawerId: string, grantId: string) => del<void>(t, `/drawers/${drawerId}/grants/${grantId}`),
  listCollectionGrants: (t: string, collectionId: string) => get<CollectionGrant[]>(t, `/drawers/collections/${collectionId}/grants`),
  saveCollectionGrant: (t: string, collectionId: string, payload: Omit<CollectionGrant, "id" | "expires_at"> & { expires_days: number | null }) => post<CollectionGrant>(t, `/drawers/collections/${collectionId}/grants`, payload),
  revokeCollectionGrant: (t: string, collectionId: string, grantId: string) => del<void>(t, `/drawers/collections/${collectionId}/grants/${grantId}`),
  listCollections: (t: string, drawerId: string) => get<Collection[]>(t, `/drawers/${drawerId}/collections`),
  createCollection: (t: string, drawerId: string, payload: Record<string, unknown>) => post<Collection>(t, `/drawers/${drawerId}/collections`, payload),
  requestDrawerAccess: (t: string, drawerId: string, payload: Record<string, unknown>) => post<AccessRequest>(t, `/drawers/${drawerId}/access-requests`, payload),
  listPendingRequests: (t: string) => get<AccessRequest[]>(t, "/drawers/access-requests/pending"),
  decideAccessRequest: (t: string, requestId: string, payload: Record<string, unknown>) => post<AccessRequest>(t, `/drawers/access-requests/${requestId}/decide`, payload),
  listAssets: (t: string, drawerId: string, collectionId?: string | null, q?: string, scope: "published" | "submissions" | "all" = "published") =>
    get<Asset[]>(t, `/drawers/${drawerId}/assets${qs({ collection_id: collectionId || undefined, q, scope })}`),
  deleteAsset: (t: string, assetId: string) => del<{ status: string; asset_id: string; released_bytes: number }>(t, `/assets/${assetId}`),
  uploadAsset: (t: string, drawerId: string, file: File, collectionId?: string | null, commitMessage?: string, notifyMode?: "silent" | "members" | "groups" | "members_and_groups") => {
    const form = new FormData();
    form.append("file", file);
    if (collectionId) form.append("collection_id", collectionId);
    if (commitMessage) form.append("commit_message", commitMessage);
    if (notifyMode) form.append("notify_mode", notifyMode);
    return post<Asset>(t, `/drawers/${drawerId}/assets`, form);
  },
  uploadAssetVersion: (t: string, assetId: string, file: File, commitMessage: string) => {
    const form = new FormData();
    form.append("file", file);
    form.append("commit_message", commitMessage);
    return post<Asset>(t, `/assets/${assetId}/versions`, form);
  },
  triggerIngest: (t: string, assetId: string, compileWiki?: boolean) => post<IngestResult>(t, `/assets/${assetId}/ingest${compileWiki === undefined ? "" : `?compile_wiki=${compileWiki}`}`),
  updateAsset: (t: string, assetId: string, payload: { collection_id?: string | null; tags_json?: string[]; title?: string }) => patch<Asset>(t, `/assets/${assetId}`, payload),
  moveAsset: (t: string, assetId: string, payload: { expected_source_drawer_id: string; target_drawer_id: string; target_collection_id: string | null }) => post<Asset>(t, `/assets/${enc(assetId)}/move`, payload),
  compileDrawerWiki: (t: string, drawerId: string, forceAll = false) =>
    post<{ status: string; compiled_count: number; skipped_count: number; pages_touched: Array<{ id: string; title: string }> }>(t, `/drawers/${drawerId}/wiki/compile?force_all=${forceAll}`),
  checkPromoteConflict: (t: string, assetId: string, targetDrawerId: string) => get<PromoteCheckResult>(t, `/assets/${assetId}/promote-check?target_drawer_id=${enc(targetDrawerId)}`),
  promoteAsset: (t: string, assetId: string, payload: Record<string, unknown>) => post<Asset>(t, `/assets/${assetId}/promote`, payload),
  rollbackAssetVersion: (t: string, assetId: string, version: number) => post<Asset>(t, `/assets/${assetId}/versions/${version}/rollback`),
  traceLineage: (t: string, assetId: string) => get<LineageInfo>(t, `/assets/${assetId}/lineage`),
  assetPreviewUrl: (asset: { preview_url?: string | null }) => asset.preview_url || "",
  assetThumbUrl: (asset: { thumbnail_url?: string | null }) => asset.thumbnail_url || "",
  assetDownloadUrl: (asset: { download_url?: string | null }) => asset.download_url || "",
  downloadAsset: async (t: string, assetId: string, title: string) => {
    const resp = await fetch(`${API_BASE}/assets/${enc(assetId)}/content?download=true`, { headers: { Authorization: `Bearer ${t}` } });
    if (!resp.ok) throw new ApiError(resp.status, `下载失败 (${resp.status})`);
    const url = URL.createObjectURL(await resp.blob());
    const a = document.createElement("a");
    a.href = url; a.download = title || "download";
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
  },
  listDrawerWiki: (t: string, drawerId: string) => get<WikiPageSummary[]>(t, `/drawers/${drawerId}/wiki`),
  getWikiPage: (t: string, pageId: string) => get<WikiPageDetail>(t, `/wiki/pages/${pageId}`),
  editWikiPage: (t: string, pageId: string, payload: { content_md: string; locked_by_human?: boolean; change_summary?: string }) => put<unknown>(t, `/wiki/pages/${pageId}`, payload),
  rollbackWikiPage: (t: string, pageId: string, revisionId: string) => post<unknown>(t, `/wiki/pages/${pageId}/rollback`, { revision_id: revisionId }),
  federatedSearch: (t: string, query: string, drawerId?: string | null) => post<{ query: string; expanded_terms: string[]; total: number; hits: SearchHit[] }>(t, "/search", { query, drawer_id: drawerId || null, limit: 30 }),
  listPendingGovernance: (t: string) => get<PendingGovernanceData>(t, "/governance/pending"),
  listGovernanceHistory: (t: string, limit = 60) => get<GovernanceHistoryItem[]>(t, `/governance/history${qs({ limit: String(limit) })}`),
  decideGovernanceAsset: (t: string, assetId: string, decision: string, note = "") => post<unknown>(t, `/governance/assets/${assetId}/decide`, { decision, note }),
  decideWikiCandidate: (t: string, revisionId: string, decision: string, note = "") => post<unknown>(t, `/governance/wiki-revisions/${revisionId}/decide`, { decision, note }),
  listNotificationEndpoints: (t: string) => get<NotificationEndpoint[]>(t, "/notifications/endpoints"),
  createNotificationEndpoint: (t: string, channelType: string, targetConfig: Record<string, unknown>) => post<unknown>(t, "/notifications/endpoints", { channel_type: channelType, target_config_json: targetConfig }),
  deleteNotificationEndpoint: (t: string, id: string) => del<void>(t, `/notifications/endpoints/${id}`),
  listDeliveries: (t: string) => get<EventDeliveryItem[]>(t, "/notifications/deliveries"),
  getNotificationSummary: (t: string, limit = 30) => get<NotificationSummary>(t, `/notifications/summary?limit=${limit}`),
  markNotificationsRead: (t: string, payload: { event_ids?: string[]; mark_all?: boolean }) => post<{ updated: number }>(t, "/notifications/read", payload),
  listSubscriptions: (t: string) => get<NotificationSubscriptionItem[]>(t, "/notifications/subscriptions"),
  createSubscription: (t: string, payload: NotificationSubscriptionCreate) => post<{ id: string }>(t, "/notifications/subscriptions", payload),
  deleteSubscription: (t: string, id: string) => del<void>(t, `/notifications/subscriptions/${id}`),
  getNotificationPreferences: (t: string) => get<NotificationPreferences>(t, "/notifications/preferences"),
  updateNotificationPreferences: (t: string, payload: Omit<NotificationPreferences, "feishu_dm_paired">) => put<NotificationPreferences>(t, "/notifications/preferences", payload),
  streamEvents: (t: string, signal: AbortSignal, onEvent: (eventName: string, data: string) => void) =>
    openSseStream(`${API_BASE}/events/stream`, { headers: { Authorization: `Bearer ${t}`, Accept: "text/event-stream" }, signal, onEvent: ({ event, data }) => onEvent(event, data) }),
  runDigest: (t: string) => post<{ event_id: string; summary: string }>(t, "/notifications/digest/run"),
  listAgentScopes: (t: string) => get<{ scopes: AgentScope[] }>(t, "/agents/scopes"),
  listAgentHub: (t: string) => get<AgentHubItem[]>(t, "/agents/hub"),
  listMyModels: (t: string) => get<UserModelProfile[]>(t, "/agents/hub/my-models"),
  createMyModel: (t: string, body: UserModelProfileWrite) => post<UserModelProfile>(t, "/agents/hub/my-models", body),
  updateMyModel: (t: string, id: string, body: UserModelProfileWrite) => put<UserModelProfile>(t, `/agents/hub/my-models/${enc(id)}`, body),
  deleteMyModel: (t: string, id: string) => del<void>(t, `/agents/hub/my-models/${enc(id)}`),
  testMyModel: (t: string, body: UserModelProfileTest) => post<{ status: string; message: string }>(t, "/agents/hub/my-models/test", body),
  createAgentWizard: (t: string, body: AgentHubWizardRequest) => post<AgentHubItem>(t, "/agents/hub/wizard", body),
  updateAgentHubModel: (t: string, mountId: string, body: AgentHubModelUpdate) => put<AgentHubItem>(t, `/agents/hub/${enc(mountId)}/model`, body),
  testAgentHubModel: (t: string, mountId: string, body: AgentHubModelUpdate) => post<{ status: string; message: string }>(t, `/agents/hub/${enc(mountId)}/model/test`, body),
  addAgentAssignment: (t: string, mountId: string, body: AgentHubAssignmentWrite) => post<AgentHubAssignment>(t, `/agents/hub/${enc(mountId)}/assignments`, body),
  deleteAgentHub: (t: string, mountId: string) => del<void>(t, `/agents/hub/${enc(mountId)}`),
  removeAgentAssignment: (t: string, mountId: string, userId: string) => del<void>(t, `/agents/hub/${enc(mountId)}/assignments/${enc(userId)}`),
  bindAgentChannel: (t: string, mountId: string, platform: string, body: FeishuCommand) => post<FeishuResult>(t, `/agents/hub/${enc(mountId)}/channels/${enc(platform)}/bind`, body),
  listAgentTokens: (t: string) => get<AgentTokenInfo[]>(t, "/agents/tokens"),
  createAgentToken: (t: string, name: string, agentType: string, tokenKind: "user_agent" | "mount_runtime" = "user_agent") => post<{ id: string; name: string; agent_type: string; token_kind: "user_agent" | "mount_runtime"; raw_token: string }>(t, "/agents/tokens", { name, agent_type: agentType, token_kind: tokenKind }),
  updateTokenDelegations: (t: string, tokenId: string, grants: Array<Record<string, unknown>>) => put<unknown>(t, `/agents/tokens/${tokenId}/delegations`, { confirmed_in_web: true, grants }),
  revokeAgentToken: (t: string, tokenId: string) => del<void>(t, `/agents/tokens/${tokenId}`),
  listAgentActivity: (t: string) => get<AuditEntry[]>(t, "/agents/activity"),
  listAgentPersonas: (t: string) => get<AgentPersona[]>(t, "/stewards/personas"),
  createAgentPersona: (t: string, body: AgentPersonaCreate) => post<AgentPersona>(t, "/stewards/personas", body),
  updateAgentPersona: (t: string, id: string, body: AgentPersonaUpdate) => put<AgentPersona>(t, `/stewards/personas/${enc(id)}`, body),
  deleteAgentPersona: (t: string, id: string) => del<void>(t, `/stewards/personas/${enc(id)}`),
  listStewardMounts: (t: string) => get<StewardMount[]>(t, "/stewards/mounts"),
  manageFeishu: (t: string, id: string, body: FeishuCommand) => post<FeishuResult>(t, `/stewards/mounts/${enc(id)}/feishu`, body),
  createFeishuPairCode: (t: string, id: string) => post<{ code: string; command: string; expires_in: number }>(t, `/agents/hub/${enc(id)}/feishu/pair-code`),
  createStewardMount: (t: string, body: StewardMountWrite) => post<StewardMount>(t, "/stewards/mounts", body),
  updateStewardMount: (t: string, id: string, body: StewardMountWrite) => put<StewardMount>(t, `/stewards/mounts/${enc(id)}`, body),
  disableStewardMount: (t: string, id: string) => del<void>(t, `/stewards/mounts/${enc(id)}`),
  exportStewardMount: (t: string, id: string) => post<StewardExport>(t, `/stewards/mounts/${enc(id)}/export`),
  listChannelBindings: (t: string) => get<ChannelBinding[]>(t, "/stewards/bindings"),
  createChannelBinding: (t: string, body: ChannelBindingWrite) => post<ChannelBinding>(t, "/stewards/bindings", body),
  updateChannelBinding: (t: string, id: string, body: ChannelBindingWrite) => put<ChannelBinding>(t, `/stewards/bindings/${enc(id)}`, body),
  disableChannelBinding: (t: string, id: string) => del<void>(t, `/stewards/bindings/${enc(id)}`),
  listChannelDeliveries: (t: string, bindingId?: string | null, limit = 50, filters?: Partial<DeliveryQuery>) =>
    get<ChannelDeliveryLog[]>(t, `/stewards/deliveries${qs({ binding_id: bindingId || undefined, limit: String(limit), status: filters?.status || undefined, from_date: filters?.fromDate || undefined, to_date: filters?.toDate || undefined })}`),
  retryChannelDelivery: (t: string, id: string) => post<ChannelDeliveryLog>(t, `/stewards/deliveries/${enc(id)}/retry`, { confirm: true }),
  getChannelRuntimeStatus: (t: string) => get<ChannelRuntimeStatus>(t, "/stewards/channel-runtime"),
  listMyIdentityLinks: (t: string) => get<ExternalIdentityLink[]>(t, "/stewards/identity/links/me"),
  unlinkIdentityLink: (t: string, id: string) => del<void>(t, `/stewards/identity/links/${enc(id)}`),
  listModelProviders: (t: string) => get<AiModelProvider[]>(t, "/admin/models"),
  listPromptTemplates: (t: string) => get<PromptTemplateItem[]>(t, "/admin/models/prompts"),
  savePromptTemplate: (t: string, key: string, text: string) => put<PromptTemplateItem>(t, `/admin/models/prompts/${enc(key)}`, { text }),
  testInlineModel: (t: string, payload: Record<string, unknown>) => post<{ status: string; message: string }>(t, "/admin/models/test-connection", payload),
  saveModelProvider: (t: string, payload: Record<string, unknown>) => post<AiModelProvider>(t, "/admin/models", payload),
  importModelJson: (t: string, payload: Record<string, unknown>) => post<AiModelProvider>(t, "/admin/models/import-json", payload),
  testSavedModel: (t: string, id: string) => post<AiModelProvider>(t, `/admin/models/${id}/test`),
  setDefaultModel: (t: string, id: string) => post<AiModelProvider>(t, `/admin/models/${id}/set-default`),
  listAuditLogs: (t: string, filters: { drawer_id?: string; origin_id?: string; action?: string } = {}, limit = 500) => get<AuditEntry[]>(t, `/audit/logs${qs({ ...filters, limit: String(limit) })}`),
  listChatAssistants: (t: string) => get<{ assistants: ChatAssistant[] }>(t, "/chat/assistants"),
  listChatSessions: (t: string, drawerId?: string, includeArchived = false) => get<ChatSession[]>(t, `/chat/sessions${qs({ drawer_id: drawerId, include_archived: includeArchived ? "true" : undefined })}`),
  listRecentChatSessions: (t: string, limit = 10) => get<RecentChatSession[]>(t, `/chat/sessions/recent${qs({ limit: String(limit) })}`),
  searchChatSessions: (t: string, q: string, limit = 10) => get<RecentChatSession[]>(t, `/chat/sessions/search${qs({ q, limit: String(limit) })}`),
  createChatSession: (t: string, drawerIds: string[], title?: string, options: { allAccessible?: boolean; mountId?: string | null; moduleAgentId?: string | null } = {}) =>
    post<ChatSession>(t, "/chat/sessions", { drawer_ids: drawerIds, title: title || "新问题", all_accessible: options.allAccessible ?? false, mount_id: options.mountId ?? null, module_agent_id: options.moduleAgentId ?? null }),
  listChatMessages: (t: string, sessionId: string) => get<ChatMessage[]>(t, `/chat/sessions/${enc(sessionId)}/messages`),
  sendChatMessage: (t: string, sessionId: string, content: string) =>
    post<{ session_title: string; user_message: ChatMessage; assistant_message: ChatMessage; model_label: string; status: string; context_usage?: import("./types").ChatContextUsage; auto_compacted?: boolean }>(t, `/chat/sessions/${enc(sessionId)}/messages`, { content }),
  compactChatSession: (t: string, sessionId: string, focus = "") =>
    post<{ compacted: boolean; compacted_messages: number; summary_preview: string; context_usage: import("./types").ChatContextUsage; session: ChatSession }>(t, `/chat/sessions/${enc(sessionId)}/compact`, { focus }),
  autoNameChatSession: (t: string, sessionId: string) =>
    post<{ id: string; title: string; generated: boolean }>(t, `/chat/sessions/${enc(sessionId)}/auto-title`),
  updateChatSession: (t: string, sessionId: string, payload: { title?: string; archived?: boolean }) => patch<ChatSession>(t, `/chat/sessions/${enc(sessionId)}`, payload),
  deleteChatSession: (t: string, sessionId: string) => del<void>(t, `/chat/sessions/${enc(sessionId)}`),
  listSkillPackages: (t: string, params: { status?: string; mine?: boolean; category?: string; q?: string } = {}) =>
    get<SkillPackage[]>(t, `/skill-library/packages${qs({ status: params.status, mine: params.mine, category: params.category, q: params.q })}`),
  getSkillPackage: (t: string, id: string) => get<SkillPackage>(t, `/skill-library/packages/${enc(id)}`),
  distillPreview: (t: string, mountId: string, redact = false) => post<DistillPreviewResult>(t, "/skill-library/distill-preview", { mount_id: mountId, redact }),
  saveSkillPackage: (t: string, payload: Record<string, unknown>) => post<SkillPackage>(t, "/skill-library/packages", payload),
  scaffoldSkillWorkshop: (t: string, payload: { name: string; sop_text: string; category?: string; required_scopes?: string[]; positive_cases?: string[]; negative_cases?: string[] }) =>
    post<import("./types").SkillWorkshopScaffoldResult>(t, "/skill-library/workshop/scaffold", payload),
  preflightSkillWorkshop: (t: string, payload: Record<string, unknown>) =>
    post<import("./types").SkillWorkshopPreflight>(t, "/skill-library/workshop/preflight", payload),
  trialSkillPackage: (t: string, id: string, testQueries: string[] = []) =>
    post<import("./types").SkillTrialResult>(t, `/skill-library/packages/${enc(id)}/trial`, { test_queries: testQueries }),
  newSkillPackageVersion: (t: string, id: string, payload: Record<string, unknown>) =>
    post<SkillPackage>(t, `/skill-library/packages/${enc(id)}/new-version`, payload),
  reviewSkillPackage: (t: string, id: string, decision: "approve" | "reject" | "archive", note = "") => post<SkillPackage>(t, `/skill-library/packages/${enc(id)}/review`, { decision, note }),
  cloneSkillPackage: (t: string, id: string, assistantName: string, preferredModelId?: string | null) =>
    post<SkillCloneResult>(t, `/skill-library/packages/${enc(id)}/clone`, { assistant_name: assistantName, preferred_model_id: preferredModelId || null }),
  deleteSkillPackage: (t: string, id: string) => del<{ deleted?: boolean; archived?: boolean }>(t, `/skill-library/packages/${enc(id)}`),
  listInsightRules: (t: string, mountId?: string | null) => get<InsightRule[]>(t, `/insights/rules${qs({ mount_id: mountId || undefined })}`),
  createInsightRule: (t: string, payload: Record<string, unknown>) => post<InsightRule>(t, "/insights/rules", payload),
  updateInsightRule: (t: string, id: string, payload: Record<string, unknown>) => put<InsightRule>(t, `/insights/rules/${enc(id)}`, payload),
  toggleInsightRule: (t: string, id: string, isEnabled: boolean) => post<InsightRule>(t, `/insights/rules/${enc(id)}/toggle`, { is_enabled: isEnabled }),
  deleteInsightRule: (t: string, id: string) => del<{ deleted: boolean }>(t, `/insights/rules/${enc(id)}`),
  runInsightRuleNow: (t: string, id: string, assetId?: string | null) => post<InsightRun>(t, `/insights/rules/${enc(id)}/run-now`, assetId ? { asset_id: assetId } : {}),
  listInsightRuns: (t: string, params: { rule_id?: string; mount_id?: string; limit?: number } = {}) =>
    get<InsightRunList>(t, `/insights/runs${qs({ rule_id: params.rule_id, mount_id: params.mount_id, limit: params.limit ? String(params.limit) : undefined })}`),
  createRelay: (t: string, payload: { asset_id: string; recipient_user_ids: string[]; relay_mode: string; recommendation_note?: string; expires_days?: number; confirm_risk?: boolean }) =>
    post<{ items: AssetRelayInfo[]; relays: AssetRelayInfo[]; count: number }>(t, "/relays", payload),
  listRelayInbox: (t: string) => get<AssetRelayInfo[]>(t, "/relays/inbox"),
  listRelaySent: (t: string) => get<AssetRelayInfo[]>(t, "/relays/sent"),
  adoptRelay: (t: string, id: string, note = "") => post<AssetRelayInfo>(t, `/relays/${enc(id)}/adopt`, { note }),
  feedbackRelay: (t: string, id: string, note: string) => post<AssetRelayInfo>(t, `/relays/${enc(id)}/feedback`, { note }),
  forwardRelay: (t: string, id: string, targetDrawerId: string, targetCollectionId?: string | null) =>
    post<{ relay: AssetRelayInfo; asset_id: string; forwarded_asset_id: string }>(t, `/relays/${enc(id)}/forward`, { target_drawer_id: targetDrawerId, target_collection_id: targetCollectionId || null }),
  retractRelay: (t: string, id: string) => post<AssetRelayInfo>(t, `/relays/${enc(id)}/retract`, {}),
  revokeAssetShare: (t: string, assetId: string, shareId: string) => del<{ status: string; share_id: string }>(t, `/assets/${enc(assetId)}/shares/${enc(shareId)}`),
  getWorkstation: (t: string, mountId: string) => get<WorkstationData>(t, `/agents-hub/${enc(mountId)}/workstation`),
  updateWorkstationSkills: (t: string, mountId: string, skillIds: string[]) => put<{ skills: WorkstationSkill[] }>(t, `/agents-hub/${enc(mountId)}/workstation/skills`, { skill_ids: skillIds }),
  deleteAssistantSchedule: (t: string, mountId: string, id: string) => del<{ deleted: boolean }>(t, `/agents-hub/${enc(mountId)}/workstation/schedules/${enc(id)}`),
  uninstallSkill: (t: string, mountId: string, value: string) => post<{ skills: string[] }>(t, `/agents-hub/${enc(mountId)}/workstation/hermes`, { action: "uninstall", value }),
  addWorkstationMemory: (t: string, mountId: string, text: string) => post<{ note: unknown; items: unknown[] }>(t, `/agents-hub/${enc(mountId)}/workstation/memories`, { text }),
  forgetWorkstationMemory: (t: string, mountId: string, noteId: string) => del<{ deleted: boolean; note_id: string; items: unknown[] }>(t, `/agents-hub/${enc(mountId)}/workstation/memories/${enc(noteId)}`),
  ensureDefaultAssistant: (t: string) => post<{ created: boolean; mount: AgentHubItem }>(t, "/agents/hub/ensure-default", {}),
  setDefaultCollabAssistant: (t: string, mountId: string) => post<AgentHubItem>(t, `/agents/hub/${enc(mountId)}/set-default-collab`, {}),
  saveChatArtifactToDrawer: (
    t: string,
    payload: { drawer_id: string; filename: string; content: string; mime_type?: string; collection_id?: string | null; session_id?: string | null; message_id?: string | null },
  ) => post<import("./types").SaveChatArtifactResult>(t, "/chat/artifacts/save-to-drawer", payload),
  getMyCollabTodos: (t: string) => get<import("./types").CollabMyTodosResponse>(t, "/collab/my-todos"),
  getCollabProjectPolicy: (t: string) => get<import("./types").CollabProjectPolicy>(t, "/org/storage/collab-policy"),
  updateCollabProjectPolicy: (
    t: string,
    payload: { default_limit_mb?: number; revoked_user_ids?: string[]; revoked_group_ids?: string[] },
  ) => put<import("./types").CollabProjectPolicy>(t, "/org/storage/collab-policy", payload),
  listExternalMcpServers: (t: string) => get<import("./types").ExternalMcpServerItem[]>(t, "/external-mcp/servers"),
  createExternalMcpServer: (t: string, payload: Record<string, unknown>) =>
    post<import("./types").ExternalMcpServerItem>(t, "/external-mcp/servers", payload),
  updateExternalMcpServer: (t: string, id: string, payload: Record<string, unknown>) =>
    patch<import("./types").ExternalMcpServerItem>(t, `/external-mcp/servers/${enc(id)}`, payload),
  deleteExternalMcpServer: (t: string, id: string) => del<{ status: string }>(t, `/external-mcp/servers/${enc(id)}`),
  probeExternalMcpServer: (t: string, id: string) =>
    post<{ server: import("./types").ExternalMcpServerItem; ok: boolean; tool_count: number; error?: string }>(t, `/external-mcp/servers/${enc(id)}/probe`, {}),
  listAuthorizedExternalMcpTools: (t: string, params: { mount_id?: string; drawer_id?: string } = {}) =>
    get<{ tools: import("./types").ExternalMcpToolSummary[]; pruned_count: number; privacy_blocked: boolean }>(t, `/external-mcp/authorized-tools${qs(params)}`),
  unifiedSearch: (t: string, q: string, params: { types?: string; limit_per_group?: number } = {}) =>
    get<import("./types").UnifiedSearchResponse>(t, `/search/unified${qs({ q, types: params.types, limit_per_group: params.limit_per_group ? String(params.limit_per_group) : undefined })}`),
  listDesktopDevices: (t: string) =>
    get<{ devices: import("./types").DesktopWorkerDeviceItem[] }>(t, "/desktop-bridge/devices"),
  pairDesktopDevice: (
    t: string,
    payload: {
      device_name: string;
      platform: "windows" | "macos" | "linux";
      allowed_root_label?: string;
      workspace_mode?: "single_dir_whitelist";
      require_confirm_write?: boolean;
      require_confirm_exec?: boolean;
    },
  ) => post<{ device: import("./types").DesktopWorkerDeviceItem; device_token: string; token_notice: string }>(t, "/desktop-bridge/devices/pair", payload),
  revokeDesktopDevice: (t: string, deviceId: string) =>
    post<{ device: import("./types").DesktopWorkerDeviceItem }>(t, `/desktop-bridge/devices/${enc(deviceId)}/revoke`, {}),
};
