export interface QuotaSummary {
  pool_id: string; pool_type: string; quota_limit_bytes: number; allocated_to_children_bytes: number; used_bytes: number; available_bytes: number;
}
export interface User {
  id: string; username: string; email: string; display_name: string; department_id: string | null;
  global_role: "super_admin" | "tenant_admin" | "sub_admin" | "auditor" | "employee"; status: string;
  created_at: string; master_quota: QuotaSummary | null; permissions?: string[];
}
export interface RbacConfig {
  catalog: PermissionMeta[]; roles: Record<string, string[]>; groups: Record<string, string[]>; non_delegatable_keys: string[];
}
export interface Department { id: string; name: string; parent_id: string | null; sort_order: number; }
export interface UserGroup { id: string; name: string; description: string; member_user_ids: string[]; }
export interface Drawer {
  id: string; name: string; description: string; drawer_type: "personal" | "collab" | "department" | "company_public";
  owner_user_id: string; owner_name: string; visibility_mode: "hidden" | "discoverable" | "org_open";
  join_policy: "private" | "invite_only" | "approval_required" | "auto_join";
  governance_mode: "none" | "single_tier" | "two_tier"; publish_policy: "auto_publish" | "post_audit" | "pre_audit";
  ai_privacy_mode: "cloud_allowed" | "local_only" | "disabled"; auto_compile_wiki: boolean; review_prompt?: string;
  status: string; acl_version: number; effective_role: string | null; capabilities: string[]; quota: QuotaSummary; created_at: string;
  forked_from_drawer_id?: string | null;
}
export interface DrawerForkOut {
  drawer: Drawer;
  forked_from_drawer_id: string;
  copied_collections: number;
  copied_assets: number;
  copied_wikis: number;
  used_bytes: number;
}
export interface ExternalEventSubscriptionItem {
  id: string;
  service_id: string;
  name: string;
  delivery_mode: "webhook" | "sse";
  webhook_url: string | null;
  event_types: string[];
  drawer_id: string | null;
  is_enabled: boolean;
  has_signing_secret: boolean;
  signing_secret?: string;
  created_at: string | null;
  updated_at: string | null;
}
export interface ExternalEventDeliveryItem {
  id: string;
  subscription_id: string;
  event_id: string;
  event_type: string;
  drawer_id: string | null;
  status: string;
  http_status: number | null;
  attempt_count: number;
  max_attempts: number;
  last_error: string;
  next_retry_at: string | null;
  delivered_at: string | null;
  created_at: string | null;
  payload: Record<string, unknown>;
}
export interface UserOffboardPayload {
  reason: string;
  collab_action: "transfer" | "dissolve";
  collab_target_user_id?: string | null;
  personal_action: "archive" | "transfer";
  personal_target_user_id?: string | null;
  remove_from_department?: boolean;
}
export interface UserOffboardResult {
  user_id: string;
  username: string;
  status: string;
  reason: string;
  revoked_tokens: number;
  revoked_grants: number;
  disabled_mounts: number;
  removed_groups: number;
  collab_drawers_handled: Array<{ drawer_id: string; action: string; to_user_id?: string; reclaimed_bytes?: number }>;
  personal_drawer_action: string;
  handed_over_assets: number;
}
export interface HarnessRegistrationItem {
  id: string;
  name: string;
  harness_type: "platform" | "local_private" | "hermes" | "byo";
  endpoint_url: string;
  is_local_private: boolean;
  max_privacy_mode: "cloud_allowed" | "local_only";
  status: "active" | "disabled";
  last_seen_at: string | null;
  created_at: string | null;
  updated_at: string | null;
  harness_key?: string;
}
export interface DrawerUpdate {
  name?: string; description?: string; visibility_mode?: Drawer["visibility_mode"]; join_policy?: Drawer["join_policy"];
  governance_mode?: Drawer["governance_mode"]; publish_policy?: Drawer["publish_policy"];
  ai_privacy_mode?: Drawer["ai_privacy_mode"]; auto_compile_wiki?: boolean; review_prompt?: string; resize_quota_mb?: number;
}
export interface DrawerGrant {
  id: string; subject_type: "user" | "department" | "group"; subject_id: string; subject_label: string; role: string;
  atomic_overrides: Record<string, boolean>; expires_at: string | null; created_at: string;
}
export interface CollectionGrant {
  id: string; subject_type: DrawerGrant["subject_type"]; subject_id: string; effect: "allow" | "deny";
  role: string | null; atomic_overrides: Record<string, boolean>; expires_at: string | null;
}
export interface Collection {
  id: string; drawer_id: string; parent_id: string | null; name: string;
  collection_kind: "general" | "gallery" | "customer" | "worklog"; custom_schema_json: Record<string, unknown>; sort_order: number; has_access: boolean;
}
export interface Asset {
  id: string; drawer_id: string; collection_id: string | null; origin_id: string; parent_asset_id: string | null;
  derivation_type: string; title: string; mime_type: string; current_version_num: number; size_bytes: number; tags_json: string[];
  extracted_metadata_json?: { vision_description?: string; ocr_text?: string; dimensions?: string; image_format?: string; vision_compression?: { compressed: boolean; original_bytes: number; vision_bytes: number; original_dimensions: string | null; vision_dimensions: string | null; vision_mime: string; }; classification?: { mode: string; collection_id: string | null; collection_name: string | null; reason: string }; inherited_ai_cache?: boolean; text_summary?: string; review?: { status: string; prev_status?: string; decider_name?: string; note?: string; skipped_stage1?: boolean; decided_at?: string; }; };
  related_wiki_refs?: Array<{ wiki_page_id: string; title: string; slug: string; drawer_id: string; drawer_name: string; is_same_drawer: boolean; }>;
  publish_status: string; has_thumbnail: boolean; can_download: boolean; created_by: string; creator_name: string;
  created_at: string; updated_at: string; preview_url?: string | null; thumbnail_url?: string | null; download_url?: string | null;
}
export interface PromoteCheckResult {
  status: "clear" | "identical_exists" | "origin_upgradeable" | "title_conflict"; same_content: boolean;
  existing_asset_id: string | null; existing_title: string | null; existing_collection_id: string | null;
  existing_collection_name: string | null; existing_version_num: number | null;
}
export interface LineageInfo {
  asset_id: string; can_rollback: boolean; origin_id: string; origin_filename: string;
  origin_uploader_id: string | null; origin_uploader_name: string; origin_drawer_id: string | null;
  origin_drawer_name: string; origin_channel: string; origin_sha256: string; origin_created_at: string;
  ancestry_chain: Array<{ asset_id: string; title: string; drawer_id: string; drawer_name: string; derivation_type: string; version_num: number; actor_name: string; created_at: string; }>;
  versions: Array<{ id: string; version_num: number; blob_sha256: string; size_bytes: number; editor_user_id: string; editor_name: string; via_agent_id: string | null; commit_message: string; diff_summary: string; diff_patch: string; created_at: string; }>;
  downstream_nodes?: Array<{ asset_id: string; title: string; drawer_id: string; drawer_name: string; derivation_type: string; version_num: number; publish_status: string | null; actor_name: string; created_at: string | null; can_view: boolean; }>;
  relays?: AssetRelayInfo[];
}
export interface AccessRequest {
  id: string; drawer_id: string; drawer_name: string; applicant_user_id: string; applicant_name: string;
  requested_role: string; requested_expires_days: number | null; reason: string; status: string; decision_note: string;
  decided_via_agent_id: string | null; created_at: string; decided_at: string | null;
}
export interface AgentScope { scope_key: string; label: string; risk: "low" | "medium" | "high" | "critical"; default_enabled: boolean; }
export interface AgentTokenInfo {
  id: string; name: string; agent_type: string; token_kind: "user_agent" | "mount_runtime"; is_active: boolean; last_used_at: string | null; expires_at: string | null; created_at: string;
  grants: Array<{ scope_key: string; is_enabled: boolean; constraint_json: Record<string, unknown>; require_passphrase: boolean; confirmed_in_web_at: string; }>;
}
export interface AiModelProvider {
  id: string; provider_key: string; display_name: string; base_url: string; api_key_masked: string;
  api_protocol: string; model_id: string; model_name: string; capability_slot: "text_llm" | "vision_vlm" | "embedding" | "rerank";
  supports_vision: boolean; is_local_private: boolean; is_default: boolean; last_test_status: string;
  last_test_message: string; last_tested_at: string | null; raw_config_json: Record<string, unknown>;
}
export interface AuditEntry {
  id: string; occurred_at: string; actor_user_id: string | null; actor_name: string; auth_mode: string;
  agent_token_id: string | null; delegation_grant_id: string | null; action: string; target_type: string;
  target_id: string | null; drawer_id: string | null; origin_id: string | null; result: string;
  detail_json: Record<string, unknown>; ip_address: string;
}
export interface WikiPageSummary {
  id: string; drawer_id: string; collection_id: string | null; collection_name?: string | null; slug: string;
  title: string; page_type: string; locked_by_human: boolean; pending_candidates: number; excerpt: string; updated_at: string;
}
export interface WikiPageDetail {
  id: string; drawer_id: string; collection_id: string | null; slug: string; title: string; page_type: string;
  content_md: string; locked_by_human: boolean; can_edit: boolean; can_review: boolean; can_rollback: boolean;
  current_revision_id: string | null; updated_at: string;
  citations: Array<{ id: string; asset_id: string; asset_title: string; origin_id: string; origin_uploader_name: string; excerpt: string; }>;
  backlinks?: Array<{ id: string; slug: string; title: string; updated_at: string }>;
  revisions: Array<{ id: string; revision_num: number; is_ai_generated: boolean; status: string; change_summary: string; diff_patch: string; content_md: string; created_at: string; }>;
}
export interface SearchHit {
  hit_type: "wiki_page" | "chunk" | "asset" | "asset_share"; score: number; drawer_id: string; drawer_name: string;
  collection_id: string | null; wiki_page_id: string | null; asset_id: string | null; origin_id: string | null;
  origin_uploader_name?: string; title: string; excerpt: string; can_download: boolean; has_thumbnail: boolean;
  preview_url?: string | null; thumbnail_url?: string | null; download_url?: string | null;
}
export interface PromptTemplateItem {
  key: string; title: string; where_used: string; description: string; supports_drawer_override: boolean;
  default_text: string; custom_text: string; effective_text: string; source: "tenant" | "default";
}
export interface PendingGovernanceData {
  pending_assets: Array<{ id: string; drawer_id: string; drawer_name: string; governance_mode: string; title: string; publish_status: string; creator_name: string; can_skip_stage1?: boolean; ai_summary?: string; review_assessment?: ReviewAssessment | null; created_at: string; }>;
  pending_wiki_revisions: Array<{ revision_id: string; wiki_page_id: string; drawer_id: string; drawer_name: string; page_title: string; revision_num: number; change_summary: string; diff_patch: string; created_at: string; }>;
}
export interface GovernanceHistoryItem {
  id: string; occurred_at: string; actor_name: string; auth_mode: string; auth_mode_label: string; target_type: string;
  target_id: string | null; target_title: string; drawer_name: string; status: string; status_label: string; skipped_stage1: boolean; note: string;
}
export interface NotificationEndpoint {
  id: string; channel_type: "webhook" | "feishu_bot" | "email"; target_config_json: Record<string, unknown>; is_enabled: boolean;
}
export interface EventDeliveryItem {
  id: string; event_id: string; event_type: string; channel: string; delivery_status: string; payload_json: Record<string, unknown>; created_at: string;
}
export interface NotificationInboxItem {
  id: string; event_id: string; event_type: string; is_read: boolean; created_at: string;
  payload_json: { event_id?: string; event_type?: string; summary?: string; urgency?: string; drawer_id?: string | null; context?: Record<string, unknown>; occurred_at?: string; };
}
export interface NotificationSummary { unread_count: number; pending_approvals_count: number; items: NotificationInboxItem[]; }
export interface NotificationSubscriptionItem {
  id: string; drawer_id: string | null; drawer_name?: string | null; collection_id?: string | null;
  keywords_json: string[]; urgency_threshold: string; channels_json: string[]; digest_cron: string | null; is_enabled: boolean;
}
export interface NotificationSubscriptionCreate {
  drawer_id?: string | null; collection_id?: string | null; keywords_json?: string[];
  urgency_threshold?: "normal" | "high" | "critical"; channels_json?: Array<"sse" | "webhook" | "feishu_bot" | "email">; digest_cron?: string | null;
}
export interface QuietHoursConfig { enabled: boolean; start: string; end: string; }
export interface NotificationPreferences {
  receive_normal_events: boolean; forward_to_agent: boolean; forward_to_feishu_dm: boolean;
  muted_drawer_ids_json: string[]; throttle_window_minutes: number; quiet_hours_json: QuietHoursConfig | null; feishu_dm_paired?: boolean;
}
export type ChannelPlatform = "feishu_group" | "wecom_group" | "feishu_dm" | "weixin_dm" | "email";
export type RuntimeType = "hermes" | "muse" | "custom" | "self_runtime";
export type MountScope = "org_group" | "user_personal_hosted" | "user_personal_byo";
export type StewardScope =
  | "assistant:memory"
  | "assistant:skills"
  | "assistant:schedule"
  | "kb:search"
  | "file:read"
  | "file:upload_personal"
  | "file:submit_public"
  | "access:request_join"
  | "access:approve_owned"
  | "governance:approve_access"
  | "governance:approve_content";
export type AgentPersonaStatus = "active" | "disabled";
export interface AgentPersonaCreate {
  name: string; owner_scope: "org_shared" | "user_personal"; owner_user_id?: string | null; avatar?: string;
  role_preset?: "default" | "pm" | "developer" | "designer" | "analyst" | "research" | "custom"; system_prompt?: string;
  bound_skill_ids_json?: string[]; preferred_model_id?: string | null; default_drawer_ids_json?: string[]; allowed_extension_slots_json?: string[];
}
export interface AgentPersonaUpdate {
  name: string; avatar?: string; role_preset?: AgentPersonaCreate["role_preset"]; system_prompt?: string;
  bound_skill_ids_json?: string[]; preferred_model_id?: string | null; default_drawer_ids_json?: string[];
  allowed_extension_slots_json?: string[]; status: AgentPersonaStatus;
}
export interface AgentPersona extends Required<AgentPersonaCreate> { id: string; status: AgentPersonaStatus; }
export interface StewardMountWrite {
  name: string; mount_scope: MountScope; runtime_type: RuntimeType; persona_id: string; service_agent_token_id: string;
  allowed_scopes_json?: StewardScope[]; allowed_extension_slots_json?: string[]; status?: "active" | "disabled";
}
export interface StewardMount extends Required<StewardMountWrite> { id: string; last_heartbeat_at: string | null; }
export interface ChannelBindingWrite {
  platform: ChannelPlatform; external_chat_id: string; external_identity_link_id?: string | null; display_name: string;
  bound_drawer_ids_json?: string[]; owner_mode?: "external_steward" | "self_runtime";
  primary_broadcaster_mount_id?: string | null; responder_mount_ids_json?: string[]; max_agent_hops?: number;
  realtime_broadcast_enabled?: boolean; allow_ingest_files?: boolean; allow_proactive_broadcast?: boolean;
  throttle_window_minutes?: number; overflow_policy?: "coalesce_digest" | "drop_silent" | "allow_all";
  quiet_hours_json?: QuietHoursConfig | null; urgent_bypass?: boolean; enabled?: boolean;
}
export interface ChannelBinding extends Required<ChannelBindingWrite> { id: string; }
export interface ExternalIdentityLink {
  user_id: string; platform: ChannelPlatform; external_user_id: string; id: string; verified_at: string | null;
}
export interface StewardExport { mount_id: string; runtime_type: "hermes" | "muse"; files: Record<string, string>; }
export type FeishuCommand =
  | { action: "status" | "scan" | "chats" | "unlink" }
  | { action: "poll" | "cancel" | "confirm"; session_id: string }
  | { action: "verify"; app_id: string; app_secret: string };
export interface FeishuChat { chat_id: string; name: string; }
export interface FeishuResult {
  state: "idle" | "waiting" | "ready" | "linked"; session_id: string | null; qr_png: string | null;
  expires_in: number | null; interval: number | null; bot_name: string | null; app_id: string | null; online: boolean; chats: FeishuChat[];
}
export type ChannelDeliveryKind = "broadcast" | "cron" | "interaction" | "ingest";
export type ChannelDeliveryStatus = "claimed" | "sent" | "failed" | "skipped";
export interface DeliveryQuery { status: ChannelDeliveryStatus | ""; fromDate: string; toDate: string; }
export interface ChannelDeliveryLog {
  id: string; binding_id: string; mount_id: string; platform: ChannelPlatform; external_chat_id: string;
  kind: ChannelDeliveryKind; event_id: string | null; dedupe_key: string; status: ChannelDeliveryStatus;
  summary: string; error: string | null; created_at: string; delivered_at: string | null;
}
export interface ChannelRuntimeStatus { enabled: boolean; platforms: ChannelPlatform[]; active_bindings: number; }
export interface BizModuleAdminItem {
  id: string; name: string; version: string; api_base_url: string; web_entry_url: string;
  source: "db" | "disk" | "db+disk" | "test"; menu_count: number; permission_count: number; enabled: boolean;
}
export interface BizModulesAdminResponse { tenant_id: string; tenant_name: string; enabled_biz?: string[]; services: BizModuleAdminItem[]; }
export interface PlatformLimitItem {
  key: string; label: string; category: string; unit: string;
  value: number; default: number; min: number; max: number;
  tenant_configurable: boolean; source: "tenant" | "default"; description: string;
}
export interface PlatformLimitsResponse {
  items: PlatformLimitItem[];
  limits: Record<string, number>;
}
export interface FeatureCatalogItem {
  id: string; category: string; name: string; summary: string; layer: string;
  ui_entry: string; status: string; keywords: string[]; related_limits: string[];
  backend_routes: string[]; test_locks: string[];
}
export interface FeatureCatalogResponse {
  schema_version: number; total: number; matched: number; categories: string[];
  items: FeatureCatalogItem[];
}
export interface SystemCapabilities {
  assistant_features?: Record<string, boolean>; biz_modules?: BizModuleCap[];
  feishu_bot_qr_enabled: boolean; channel_runtime_enabled: boolean; has_default_text_model: boolean;
  has_default_vision_model: boolean; has_default_embedding_model: boolean; demo_accounts_enabled: boolean; tenant_name: string;
  limits?: Record<string, number>;
}
export interface ModelPreset { id: string; name: string; base_url: string; api_protocol: "openai_chat" | "openai_responses"; model_id: string; }
export type AgentRolePreset = "default" | "pm" | "developer" | "designer" | "analyst" | "research" | "custom";
export type AgentHubAssignmentRole = "member" | "owner" | "admin";
export interface AgentHubAssignment {
  id: string; mount_id: string; user_id: string; role: AgentHubAssignmentRole; assigned_by: string; created_at: string;
}
export interface AgentHubDelegationGrant {
  id: string; scope_key: string; constraint_json: Record<string, unknown>; require_passphrase: boolean;
  is_enabled: boolean; confirmed_in_web_at: string;
}
export interface AgentHubItem {
  id: string; mount_id: string; name: string; mount_scope: MountScope; runtime_type: RuntimeType; status: string;
  is_default_collab?: boolean;
  owner_user_id: string | null; persona_id: string; persona: AgentPersona | null; skills: string[];
  service_agent_token_id: string; agent_token_id: string; runtime_token_ready?: boolean;
  model_provider_id: string | null; model_override_json: Record<string, unknown>; has_api_key: boolean;
  api_key_masked: string | null; model: AgentHubModelSummary; model_id: string | null; base_url: string | null;
  api_protocol: string | null; entry_modes_json: Array<"dm" | "group">; available_entry_modes: Array<"dm" | "group">;
  allowed_scopes_json: StewardScope[]; allowed_extension_slots_json: string[]; last_heartbeat_at: string | null;
  channels: AgentHubChannel[]; channel_accounts: AgentHubChannel[]; channel_status: Record<string, string>;
  assignments: AgentHubAssignment[]; delegation_grants: AgentHubDelegationGrant[];
}
export interface UserModelProfile {
  id: string; name: string; base_url: string; model_id: string; api_protocol: "openai_chat" | "openai_responses";
  temperature?: number | null; max_tokens?: number | null; has_api_key: boolean; api_key_masked?: string | null; created_at: string; updated_at: string;
}
export interface UserModelProfileWrite {
  name: string; base_url: string; model_id: string; api_protocol: "openai_chat" | "openai_responses"; api_key?: string;
  clear_api_key?: boolean; temperature?: number | null; max_tokens?: number | null;
}
export interface UserModelProfileTest {
  profile_id?: string | null; base_url?: string; model_id?: string; api_protocol?: "openai_chat" | "openai_responses"; api_key?: string;
}
export interface AgentHubWizardRequest {
  name: string; mount_scope?: MountScope; runtime_type?: RuntimeType; persona_id?: string; persona_name?: string;
  avatar?: string; role_preset?: AgentRolePreset; system_prompt?: string; bound_skill_ids_json?: string[];
  preferred_model_id?: string | null; default_drawer_ids_json?: string[]; allowed_extension_slots_json?: string[];
  model_provider_id?: string | null; personal_model_id?: string | null; model_override_json?: Record<string, unknown>;
  entry_modes_json?: Array<"dm" | "group">; allowed_scopes_json?: StewardScope[];
  delegation_grants?: AgentHubWizardGrant[]; confirmed_in_web?: boolean; token_name?: string;
  token_agent_type?: "hermes" | "muse" | "custom"; token_expires_days?: number; status?: "active" | "disabled";
}
export interface AgentHubModelUpdate {
  model_provider_id?: string | null; personal_model_id?: string | null; model_override_json?: Record<string, unknown>;
  model_id?: string; base_url?: string; api_protocol?: "openai_chat" | "openai_responses"; api_key?: string;
  clear_api_key?: boolean; temperature?: number; max_tokens?: number; top_p?: number;
}
export interface AgentHubAssignmentWrite { user_id: string; role?: AgentHubAssignmentRole; }
export interface ChatCitation {
  title: string; drawer_id: string; drawer_name: string; hit_type: string; asset_id: string | null; wiki_page_id: string | null; excerpt: string;
}
export interface ChatAssistant {
  id: string; kind: "builtin" | "mount" | "biz"; name: string; description: string; mount_id: string | null;
  module_agent_id: string | null; module_id?: string | null; model_label: string | null; model_source: string;
  manageable: boolean; mount_scope?: string; runtime_type?: string;
}
export interface ChatAssistantTag {
  kind: "builtin" | "mount" | "biz";
  name: string;
}
export interface ChatContextUsage {
  used_tokens: number;
  max_tokens: number;
  ratio: number;
  percent: number;
  compacted_turns: number;
  uncompacted_messages?: number;
  has_summary?: boolean;
}
export interface ChatSession {
  id: string; drawer_ids: string[]; title: string; mount_id: string | null; module_agent_id: string | null;
  archived_at?: string | null; created_at: string; updated_at: string; assistant?: ChatAssistantTag;
  context_usage?: ChatContextUsage;
}
export interface RecentChatSession extends ChatSession {
  /** 最近一条当前可见消息的摘要（聊天记录悬浮面板展示用）。 */
  preview: string;
}
export interface ChatMessage {
  id: string; role: "user" | "assistant" | "system"; content: string; citations: ChatCitation[];
  tool_calls: Array<Record<string, unknown>>; status?: string | null; model_label?: string | null; created_at: string;
}
export interface SkillPackage {
  id: string; slug: string; name: string; category: string; summary: string; source_mount_id: string | null;
  author_user_id: string; author_name: string; role_preset: string; role_md_template: string;
  skills_json: SkillPackageSkill[]; quick_prompts_json: string[]; patrol_templates_json: SkillPatrolTemplate[];
  recommended_model_slot: string; redaction_report_json: Record<string, unknown>; engineering_spec_json?: Record<string, unknown>; status: SkillPackageStatus;
  reviewer_user_id: string | null; review_note: string; version_num: number; clone_count: number; tags_json: string[];
  created_at: string; updated_at: string; published_at: string | null;
}
export interface SkillFinding { type: string; excerpt: string; line: number; }
export interface DistillDraft {
  name: string; category: string; summary: string; role_preset: string; role_md_template: string;
  skills_json: SkillPackageSkill[]; quick_prompts_json: string[]; patrol_templates_json: SkillPatrolTemplate[];
  recommended_model_slot: string; tags_json: string[];
}
export interface DistillPreviewResult {
  draft: DistillDraft; stripped_fields: string[]; findings: SkillFinding[]; has_blocking_secret: boolean; source_mount_id: string;
}
export interface SkillCloneResult {
  mount_id: string; package_id: string; assistant_name: string; clone_count: number; draft_rule_ids: string[]; next_steps: string[];
}
export interface InsightRule {
  id: string; owner_user_id: string; mount_id: string; name: string; trigger_type: InsightTriggerType;
  event_types_json: string[]; cron_expr: string | null; drawer_ids_json: string[]; keywords_json: string[];
  prompt_instruction: string; skill_id: string | null; severity_threshold: "info" | "warning" | "high";
  skip_if_empty: boolean; notify_channels_json: string[]; target_group_binding_id: string | null;
  cooldown_minutes: number; daily_max_runs: number; is_enabled: boolean; last_run_at: string | null;
  last_finding_at: string | null; last_run_status: string; today_runs: number; today_cap: number; created_at: string; updated_at: string;
}
export interface InsightRun {
  id: string; rule_id: string; mount_id: string; owner_user_id: string;
  trigger_source: "event" | "cron" | "manual_test"; asset_id: string | null; drawer_id: string | null;
  status: InsightRunStatus; severity: "none" | "info" | "warning" | "high"; finding_summary: string; estimated_tokens: number; created_at: string;
}
export interface InsightRunList { items: InsightRun[]; runs: InsightRun[]; today_used: number; today_cap: number; limit: number; }
export interface AssetRelayInfo {
  id: string; short_code: string; source_asset_id: string; source_version_num: number; origin_id: string;
  source_drawer_id: string; source_drawer_name: string; source_asset_title: string; can_view_source: boolean;
  sender_user_id: string; sender_name: string; recipient_user_id: string; recipient_name: string;
  target_drawer_id: string | null; forwarded_asset_id: string | null; relay_mode: RelayMode;
  risk_level: "low" | "medium" | "high"; recommendation_note: string; status: RelayStatus; feedback_note: string;
  share_id: string | null; created_at: string; responded_at: string | null; retracted_at: string | null;
}
export interface WorkstationSkill { id: string; title: string; source: "builtin" | "cloned" | "custom"; }
export interface WorkstationData {
  features: Record<string, boolean>; installed_skills: string[]; mount_id: string; is_owner: boolean;
  identity: { mount_id: string; name: string; mount_scope: MountScope; runtime_type: RuntimeType; status: string; last_heartbeat_at: string | null; feishu_status: { status: string; app_id_masked: string | null; last_heartbeat_at: string | null }; role_preset: AgentRolePreset; avatar: string; role_md_summary: string; model_label: string; model_source: string; isolation_level: string; authorized_drawers: Array<{ id: string; name: string; drawer_type: Drawer["drawer_type"]; role: string | null; }>; drawers_constrained?: boolean; };
  skills: WorkstationSkill[];
  schedules: { rules: WorkstationRuleItem[]; schedules: Array<{ id: string; binding_id: string | null; cron_expr: string; timezone_name: string; target_session: string | null; status: string; next_run_at: string | null; last_triggered_at: string | null; }>; };
  memories: { restricted: boolean; items: WorkstationMemory[]; external_memory_status: string; note?: string };
  duty_logs: { logs: WorkstationDutyLog[]; today_insight_runs: number; today_estimated_usage: number };
}
export interface DelegatablePermission { key: string; label: string; desc: string; }
export interface PermissionRequestItem {
  id: string; applicant_user_id: string; applicant_name: string; permission_key: string; permission_label: string;
  reason: string; status: "pending" | "approved" | "rejected"; decision_note: string; decided_by_name: string;
  created_at: string; decided_at: string | null;
}
export interface PermissionMeta { key: string; label: string; desc: string; group: string; redline_locked: boolean; super_admin_only: boolean; }
export interface ReviewAssessment {
  content_brief: string; kb_match_level: "high" | "medium" | "low" | "duplicate" | "irrelevant"; kb_match_label: string; matched_refs: string[];
  recommendation: "approve" | "review" | "reject"; recommendation_label: string; stars: number; stars_text: string; reason: string;
  criteria_source?: "drawer" | "tenant" | "default"; source?: "llm" | "rule_fallback"; assessed_version?: number; assessed_at?: string;
}
export interface BizModuleCap { id: string; name: string; version: string; menu: BizMenuItemCap[]; api_base_url?: string; web_entry_url?: string; }
export interface AgentHubModelSummary {
  provider_id: string | null; provider_key: string | null; display_name: string | null; personal_model_id?: string | null;
  personal_model_name?: string | null; base_url: string | null; api_protocol: string | null; model_id: string | null; model_name: string | null;
  capability_slot: string | null; supports_vision: boolean | null; is_local_private: boolean | null; is_default: boolean | null;
  source: AgentHubModelSource; parameters: { temperature?: number; max_tokens?: number; top_p?: number; [key: string]: unknown; }; has_api_key: boolean;
  api_key_masked: string | null; model_override_json: Record<string, unknown>;
}
export interface AgentHubChannel {
  id: string; mount_id: string; platform: string; account_label: string; status: AgentHubChannelStatus; external_app_id: string | null;
  has_credentials: boolean; last_heartbeat_at: string | null; last_error: string | null; created_at: string; updated_at: string;
}
export type AgentHubChannelStatus = "unconfigured" | "pending" | "connected" | "error";
export type AgentHubModelSource = "mount_provider" | "mount_override" | "tenant_default" | "none";
export interface AgentHubWizardGrant {
  scope_key: string; constraint_json?: Record<string, unknown>; require_passphrase?: boolean; drawer_ids?: string[];
}
export type SkillPackageStatus = "draft" | "pending_review" | "published" | "rejected" | "archived";
export interface SkillPackageSkill { id: string; title: string; content_md: string; }
export interface SkillPatrolTemplate {
  name: string; trigger_type: "event" | "cron"; event_types_json?: string[]; cron_expr?: string | null; keywords_json?: string[];
  prompt_instruction?: string; severity_threshold?: string; skip_if_empty?: boolean; cooldown_minutes?: number; daily_max_runs?: number;
}
export type InsightTriggerType = "event" | "cron";
export type InsightRunStatus = "silent" | "alerted" | "budget_capped" | "acl_denied" | "skipped_privacy" | "error";
export type RelayStatus = "sent" | "adopted" | "changes_requested" | "forwarded" | "retracted";
export type RelayMode = "temp_share" | "public_promote" | "dept_handoff";
export interface WorkstationRuleItem {
  id: string; name: string; trigger_type: InsightTriggerType; cron_expr: string | null; is_enabled: boolean; last_run_at: string | null;
  last_finding_at: string | null; last_run_status: string; last_finding_summary: string; today_runs: number; today_cap: number;
  next_run_estimate: string | null; severity_threshold: string; prompt_instruction?: string; drawer_ids_json?: string[];
}
export interface WorkstationMemory { id: string; text: string; target: "user" | "memory"; }
export interface WorkstationDutyLog {
  id: string; action: string; action_label: string; result: string; result_level: "success" | "denied"; occurred_at: string; auth_mode: string;
  drawer_id: string | null; drawer_name: string | null; detail: Record<string, unknown>;
}
export interface BizMenuItemCap { key: string; label: string; icon: string; permission: string; }
export interface CollabTodoTaskItem {
  id: string; drawer_id: string; drawer_name: string; goal_id: string; goal_title: string; title: string;
  step_code?: string | null; status: string; priority: string; executor_kind: string; output_format: string;
  due_at?: string | null; is_overdue: boolean; deliverable_note: string; deliverable_asset_id?: string | null;
  progress_note: string; updated_at: string; kind?: string;
}
export interface CollabTodoApprovalItem {
  kind: "plan_proposal" | "action_gate"; id: string; drawer_id: string; drawer_name: string;
  goal_id: string; goal_title: string; title: string; changes_count?: number; expires_at?: string;
  gate_id?: string; created_at: string;
}
export interface CollabMyTodosResponse {
  assigned_to_me: CollabTodoTaskItem[];
  ai_drafts_waiting_me: CollabTodoTaskItem[];
  pending_collab_approvals: CollabTodoApprovalItem[];
  completed_recent: CollabTodoTaskItem[];
  counts: {
    assigned_to_me: number;
    ai_drafts_waiting_me: number;
    pending_collab_approvals: number;
    completed_recent: number;
    total_actionable: number;
  };
}
export interface CollabProjectQuotaRow {
  drawer_id: string; name: string; owner_user_id: string; owner_name: string;
  pool_type: string; used_bytes: number; quota_limit_bytes: number; available_bytes: number;
}
export interface CollabProjectPolicy {
  default_limit_mb: number;
  revoked_user_ids: string[];
  revoked_group_ids: string[];
  org_public_quota: {
    pool_id: string; pool_type: string; quota_limit_bytes: number;
    allocated_to_children_bytes: number; used_bytes: number; available_bytes: number;
  };
  projects: CollabProjectQuotaRow[];
}
export interface SaveChatArtifactResult {
  asset_id: string; origin_id: string; drawer_id: string; drawer_name: string;
  title: string; size_bytes: number; publish_status: string;
}
export interface SkillWorkshopPreflight {
  valid: boolean;
  errors: string[];
  entrypoint_lines: number;
  required_scopes: string[];
  has_blocking_secret: boolean;
  manifest: { schema_version: string; slug: string; version_num: number; bundle_sha256: string; files: Array<{ path: string; sha256: string; bytes: number }> };
  eval_report: { passed: number; total: number; positive_passed: number; positive_total: number; negative_passed: number; negative_total: number; all_passed: boolean };
}
export interface SkillWorkshopScaffoldResult {
  draft: {
    name: string; category: string; summary: string; role_preset: string; role_md_template: string;
    skills_json: SkillPackageSkill[]; quick_prompts_json: string[]; tags_json: string[];
    engineering_spec: { entrypoint_md: string; required_scopes: string[]; evals: { positive_cases: string[]; negative_cases: string[] } };
  };
  preflight: SkillWorkshopPreflight;
}
export interface SkillTrialResult {
  package_id: string; name: string; status: string; version_num: number; scope: string;
  spec_valid: boolean; bundle_sha256: string;
  results: Array<{ query: string; triggered: boolean; reason: string }>;
}
export interface ExternalMcpToolSummary {
  name: string; description: string; server_id?: string; server_name?: string; required_scope?: string;
}
export interface ExternalMcpServerItem {
  id: string; owner_scope: "org_shared" | "user_personal"; owner_user_id: string | null;
  name: string; endpoint_url: string; transport: "streamable_http" | "sse";
  auth_type: "none" | "bearer" | "api_key_header"; auth_header_name: string;
  has_credential: boolean; credential_masked: string | null;
  required_scope: string; allowed_tool_names: string[];
  discovered_tools: ExternalMcpToolSummary[];
  last_probe_status: "untested" | "ok" | "error"; last_probe_error: string; last_probed_at: string | null;
  is_enabled: boolean; created_at: string; updated_at: string;
}
export interface UnifiedSearchFileHit {
  kind: "asset" | "wiki"; id: string; drawer_id: string; drawer_name: string; title: string; snippet: string;
}
export interface UnifiedSearchCollabHit {
  kind: "project" | "goal" | "task"; id: string; drawer_id: string; drawer_name: string; goal_id?: string | null; task_id?: string | null; title: string; snippet: string; status?: string;
}
export interface UnifiedSearchChatHit {
  session_id: string; title: string; assistant_name: string; snippet: string; updated_at: string | null;
}
export interface UnifiedSearchTodoHit {
  kind: "task_assigned" | "ai_draft_waiting" | "plan_proposal"; id: string; drawer_id: string; drawer_name: string; goal_id?: string | null; title: string; status: string; due_at?: string | null;
}
export interface UnifiedSearchMemberHit {
  user_id: string; username: string; display_name: string; department_name?: string | null; global_role: string; contact_masked: boolean;
}
export interface UnifiedSearchResponse {
  query: string;
  total: number;
  groups: {
    files: UnifiedSearchFileHit[];
    collab: UnifiedSearchCollabHit[];
    chats: UnifiedSearchChatHit[];
    todos: UnifiedSearchTodoHit[];
    members: UnifiedSearchMemberHit[];
  };
  counts: { files: number; collab: number; chats: number; todos: number; members: number };
}
export interface DesktopWorkerDevicePolicy {
  workspace_mode: "single_dir_whitelist";
  require_confirm_write: boolean;
  require_confirm_exec: boolean;
  allowed_command_prefixes: string[];
}
export interface DesktopWorkerDeviceItem {
  id: string;
  user_id: string;
  device_name: string;
  device_fingerprint: string;
  platform: "windows" | "macos" | "linux";
  app_version: string;
  allowed_root_label: string;
  policy: DesktopWorkerDevicePolicy;
  status: "active" | "revoked";
  last_seen_at: string | null;
  revoked_at: string | null;
  created_at: string | null;
}
