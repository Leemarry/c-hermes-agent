export interface QuotaSummary { pool_id: string; pool_type: string; quota_limit_bytes: number; allocated_to_children_bytes: number; used_bytes: number; available_bytes: number }
export interface User { id: string; username: string; email: string; display_name: string; department_id: string | null; global_role: "super_admin" | "sub_admin" | "auditor" | "employee"; status: string; created_at: string; master_quota: QuotaSummary | null }
export interface Department { id: string; name: string; parent_id: string | null; sort_order: number }
export interface UserGroup { id: string; name: string; description: string; member_user_ids: string[] }
export interface Drawer {
id: string; name: string; description: string; drawer_type: "personal" | "collab" | "department" | "company_public"; owner_user_id: string; owner_name: string;
visibility_mode: "hidden" | "discoverable" | "org_open"; join_policy: "private" | "invite_only" | "approval_required" | "auto_join";
governance_mode: "none" | "single_tier" | "two_tier"; publish_policy: "auto_publish" | "post_audit" | "pre_audit";
ai_privacy_mode: "cloud_allowed" | "local_only" | "disabled"; auto_compile_wiki: boolean; status: string; acl_version: number;
effective_role: string | null; capabilities: string[]; quota: QuotaSummary; created_at: string;
}
export interface DrawerGrant { id: string; subject_type: "user" | "department" | "group"; subject_id: string; subject_label: string; role: string; atomic_overrides: Record<string, boolean>; expires_at: string | null; created_at: string }
export interface Collection { id: string; drawer_id: string; parent_id: string | null; name: string; collection_kind: "general" | "gallery" | "customer" | "worklog"; custom_schema_json: Record<string, unknown>; sort_order: number; has_access: boolean }
export interface Asset {
id: string; drawer_id: string; collection_id: string | null; origin_id: string; parent_asset_id: string | null; derivation_type: string; title: string; mime_type: string;
current_version_num: number; size_bytes: number; tags_json: string[];
extracted_metadata_json?: {
vision_description?: string; ocr_text?: string; dimensions?: string; image_format?: string;
vision_compression?: { compressed: boolean; original_bytes: number; vision_bytes: number; original_dimensions: string | null; vision_dimensions: string | null; vision_mime: string };
classification?: { mode: string; collection_id: string | null; collection_name: string | null; reason: string };
inherited_ai_cache?: boolean;
};
related_wiki_refs?: Array<{ wiki_page_id: string; title: string; slug: string; drawer_id: string; drawer_name: string; is_same_drawer: boolean }>;
publish_status: string; has_thumbnail: boolean; can_download: boolean; created_by: string; creator_name: string; created_at: string; updated_at: string;
}
export interface PromoteCheckResult {
  status: "clear" | "identical_exists" | "origin_upgradeable" | "title_conflict";
  same_content: boolean;
  existing_asset_id: string | null;
  existing_title: string | null;
  existing_collection_id: string | null;
  existing_collection_name: string | null;
  existing_version_num: number | null;
}
export interface LineageInfo {
origin_id: string; origin_filename: string; origin_uploader_id: string; origin_uploader_name: string; origin_drawer_id: string; origin_drawer_name: string;
origin_channel: string; origin_sha256: string; origin_created_at: string;
ancestry_chain: Array<{ asset_id: string; title: string; drawer_id: string; drawer_name: string; derivation_type: string; version_num: number; actor_name: string; created_at: string }>;
versions: Array<{ id: string; version_num: number; blob_sha256: string; size_bytes: number; editor_user_id: string; editor_name: string; via_agent_id: string | null; commit_message: string; diff_summary: string; diff_patch: string; created_at: string }>;
}
export interface AccessRequest {
id: string; drawer_id: string; drawer_name: string; applicant_user_id: string; applicant_name: string; requested_role: string;
requested_expires_days: number | null; reason: string; status: string; decision_note: string; decided_via_agent_id: string | null; created_at: string; decided_at: string | null;
}
export interface AgentScope { scope_key: string; label: string; risk: "low" | "medium" | "high" | "critical"; default_enabled: boolean }
export interface AgentTokenInfo {
id: string; name: string; agent_type: string; is_active: boolean; last_used_at: string | null; expires_at: string | null; created_at: string;
grants: Array<{ scope_key: string; is_enabled: boolean; constraint_json: Record<string, unknown>; require_passphrase: boolean; confirmed_in_web_at: string }>;
}
export interface AiModelProvider {
id: string; provider_key: string; display_name: string; base_url: string; api_key_masked: string; api_protocol: string; model_id: string; model_name: string;
capability_slot: "text_llm" | "vision_vlm" | "embedding"; supports_vision: boolean; is_local_private: boolean; is_default: boolean;
last_test_status: string; last_test_message: string; last_tested_at: string | null; raw_config_json: Record<string, unknown>;
}
export interface AuditEntry {
id: string; occurred_at: string; actor_user_id: string | null; actor_name: string; auth_mode: string; agent_token_id: string | null; delegation_grant_id: string | null;
action: string; target_type: string; target_id: string | null; drawer_id: string | null; origin_id: string | null; result: string; detail_json: Record<string, unknown>; ip_address: string;
}
export interface WikiPageSummary {
id: string; drawer_id: string; collection_id: string | null; collection_name?: string | null; slug: string; title: string; page_type: string;
locked_by_human: boolean; pending_candidates: number; excerpt: string; updated_at: string;
}
export interface WikiPageDetail {
id: string; drawer_id: string; collection_id: string | null; slug: string; title: string; page_type: string; content_md: string;
locked_by_human: boolean; can_edit: boolean; updated_at: string;
citations: Array<{ id: string; asset_id: string; asset_title: string; origin_id: string; origin_uploader_name: string; excerpt: string }>;
revisions: Array<{ id: string; revision_num: number; is_ai_generated: boolean; status: string; change_summary: string; diff_patch: string; content_md: string; created_at: string }>;
}
export interface SearchHit {
hit_type: "wiki_page" | "chunk" | "asset" | "asset_share"; score: number; drawer_id: string; drawer_name: string; collection_id: string | null;
wiki_page_id: string | null; asset_id: string | null; origin_id: string | null; origin_uploader_name?: string; title: string; excerpt: string; can_download: boolean; has_thumbnail: boolean;
}
export interface PendingGovernanceData {
pending_assets: Array<{ id: string; drawer_id: string; drawer_name: string; governance_mode: string; title: string; publish_status: string; creator_name: string; created_at: string }>;
pending_wiki_revisions: Array<{ revision_id: string; wiki_page_id: string; drawer_id: string; drawer_name: string; page_title: string; revision_num: number; change_summary: string; diff_patch: string; created_at: string }>;
}
export interface NotificationEndpoint { id: string; channel_type: "webhook" | "feishu_bot" | "email"; target_config_json: Record<string, unknown>; is_enabled: boolean }
export interface EventDeliveryItem { id: string; event_id: string; event_type: string; channel: string; delivery_status: string; payload_json: Record<string, unknown>; created_at: string }
export interface NotificationInboxItem {
id: string; event_id: string; event_type: string; is_read: boolean; created_at: string;
payload_json: { event_id?: string; event_type?: string; summary?: string; urgency?: string; drawer_id?: string | null; context?: Record<string, unknown>; occurred_at?: string };
}
export interface NotificationSummary { unread_count: number; pending_approvals_count: number; items: NotificationInboxItem[] }
export interface NotificationSubscriptionItem { id: string; drawer_id: string | null; keywords_json: string[]; urgency_threshold: string; channels_json: string[]; digest_cron: string | null; is_enabled: boolean }