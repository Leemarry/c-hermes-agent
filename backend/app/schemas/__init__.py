import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str
    password: str
    tenant_slug: str | None = Field(default=None, max_length=64)


class QuotaSummary(BaseModel):
    pool_id: uuid.UUID
    pool_type: str
    quota_limit_bytes: int
    allocated_to_children_bytes: int
    used_bytes: int
    available_bytes: int


class UserOut(BaseModel):
    id: uuid.UUID
    username: str
    email: str
    display_name: str
    department_id: uuid.UUID | None
    global_role: str
    status: str
    created_at: datetime
    master_quota: QuotaSummary | None = None


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class DepartmentCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    parent_id: uuid.UUID | None = None


class DepartmentOut(BaseModel):
    id: uuid.UUID
    name: str
    parent_id: uuid.UUID | None
    sort_order: int


class UserCreate(BaseModel):
    username: str = Field(..., min_length=2, max_length=64)
    email: str = Field(..., pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=255)
    password: str = Field(..., min_length=6, max_length=128)
    display_name: str = Field(..., min_length=1, max_length=120)
    department_id: uuid.UUID | None = None
    global_role: str = "employee"
    quota_limit_gb: float = Field(default=10.0, gt=0)


class UserGroupCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str = ""
    member_user_ids: list[uuid.UUID] = Field(default_factory=list)


class UserGroupOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    member_user_ids: list[uuid.UUID]


class PenetrationTicketCreate(BaseModel):
    target_user_id: uuid.UUID | None = None
    target_drawer_id: uuid.UUID | None = None
    ticket_type: str = "compliance_audit"  # offboarding_handover | compliance_audit
    reason: str = Field(..., min_length=4)
    valid_hours: int = Field(default=24, ge=1, le=720)


class PenetrationTicketOut(BaseModel):
    id: uuid.UUID
    target_user_id: uuid.UUID | None
    target_drawer_id: uuid.UUID | None
    ticket_type: str
    reason: str
    status: str
    expires_at: datetime
    created_at: datetime


class DrawerCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    description: str = ""
    drawer_type: str = "collab"  # collab | department | company_public
    carve_quota_mb: int = Field(default=1024, ge=10)
    visibility_mode: str = "hidden"  # hidden | discoverable | org_open
    join_policy: str = "invite_only"  # private | invite_only | approval_required | auto_join
    governance_mode: str = "none"  # none | single_tier | two_tier
    publish_policy: str = "auto_publish"  # auto_publish | post_audit | pre_audit
    ai_privacy_mode: str = "cloud_allowed"  # cloud_allowed | local_only | disabled
    auto_compile_wiki: bool = False
    sub_admin_ids: list[uuid.UUID] = Field(default_factory=list)
    initial_collections: list[str] = Field(default_factory=list)
    initial_member_ids: list[uuid.UUID] = Field(default_factory=list)
    initial_member_role: str = "editor"


class DrawerUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    visibility_mode: str | None = None
    join_policy: str | None = None
    governance_mode: str | None = None
    publish_policy: str | None = None
    ai_privacy_mode: str | None = None
    auto_compile_wiki: bool | None = None
    resize_quota_mb: int | None = Field(default=None, ge=10)


class DrawerGrantUpsert(BaseModel):
    subject_type: str = "user"  # user | department | group
    subject_id: uuid.UUID
    role: str = "viewer_download"
    atomic_overrides: dict[str, bool] = Field(default_factory=dict)
    expires_days: int | None = Field(default=None, ge=1, le=3650)


class DrawerGrantOut(BaseModel):
    id: uuid.UUID
    subject_type: str
    subject_id: uuid.UUID
    subject_label: str
    role: str
    atomic_overrides: dict[str, bool]
    expires_at: datetime | None
    created_at: datetime


class DrawerOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    drawer_type: str
    owner_user_id: uuid.UUID
    owner_name: str
    visibility_mode: str
    join_policy: str
    governance_mode: str
    publish_policy: str
    ai_privacy_mode: str
    auto_compile_wiki: bool = False
    status: str
    acl_version: int
    effective_role: str | None
    capabilities: list[str]
    quota: QuotaSummary
    created_at: datetime


class CollectionCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    parent_id: uuid.UUID | None = None
    collection_kind: str = "general"
    custom_schema_json: dict[str, Any] = Field(default_factory=dict)


class CollectionGrantUpsert(BaseModel):
    subject_type: str = "user"
    subject_id: uuid.UUID
    effect: str = "allow"  # allow | deny
    role: str | None = None
    atomic_overrides: dict[str, bool] = Field(default_factory=dict)
    expires_days: int | None = None


class CollectionOut(BaseModel):
    id: uuid.UUID
    drawer_id: uuid.UUID
    parent_id: uuid.UUID | None
    name: str
    collection_kind: str
    custom_schema_json: dict[str, Any]
    sort_order: int
    has_access: bool = True


class AccessRequestCreate(BaseModel):
    requested_role: str = "viewer_download"
    requested_expires_days: int | None = Field(default=None, ge=1, le=3650)
    reason: str = ""


class AccessRequestDecision(BaseModel):
    decision: str  # approve | reject | retract
    granted_role: str | None = None
    expires_days: int | None = Field(default=None, ge=1, le=3650)
    note: str = ""


class AccessRequestOut(BaseModel):
    id: uuid.UUID
    drawer_id: uuid.UUID
    drawer_name: str
    applicant_user_id: uuid.UUID
    applicant_name: str
    requested_role: str
    requested_expires_days: int | None
    reason: str
    status: str
    decision_note: str
    decided_via_agent_id: uuid.UUID | None
    created_at: datetime
    decided_at: datetime | None


class AssetOut(BaseModel):
    id: uuid.UUID
    drawer_id: uuid.UUID
    collection_id: uuid.UUID | None
    origin_id: uuid.UUID
    parent_asset_id: uuid.UUID | None
    derivation_type: str
    title: str
    mime_type: str
    current_version_num: int
    size_bytes: int
    tags_json: list[str]
    extracted_metadata_json: dict[str, Any] = Field(default_factory=dict)
    related_wiki_refs: list[dict[str, Any]] = Field(default_factory=list)
    publish_status: str
    has_thumbnail: bool
    can_download: bool
    created_by: uuid.UUID
    creator_name: str
    created_at: datetime
    updated_at: datetime


class AssetShareCreate(BaseModel):
    target_user_id: uuid.UUID
    allow_download: bool = False
    expires_days: int | None = Field(default=7, ge=1, le=365)


class AssetUpdateRequest(BaseModel):
    collection_id: uuid.UUID | None = None
    tags_json: list[str] | None = None
    title: str | None = None


class AssetPromoteRequest(BaseModel):
    target_drawer_id: uuid.UUID
    target_collection_id: uuid.UUID | None = None
    target_existing_asset_id: uuid.UUID | None = None
    conflict_strategy: str = "smart"  # smart | merge_version | keep_both | reclassify_if_identical
    commit_message: str = "从协同/私有抽屉投递至公共大抽屉"


class AssetVersionOut(BaseModel):
    id: uuid.UUID
    version_num: int
    blob_sha256: str
    size_bytes: int
    editor_user_id: uuid.UUID
    editor_name: str
    via_agent_id: uuid.UUID | None
    commit_message: str
    diff_summary: str
    diff_patch: str
    created_at: datetime


class LineageOut(BaseModel):
    origin_id: uuid.UUID
    origin_filename: str
    origin_uploader_id: uuid.UUID
    origin_uploader_name: str
    origin_drawer_id: uuid.UUID
    origin_drawer_name: str
    origin_channel: str
    origin_sha256: str
    origin_created_at: datetime
    ancestry_chain: list[dict[str, Any]]
    versions: list[AssetVersionOut]


class AgentTokenCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    agent_type: str = "hermes"  # hermes | muse | custom
    expires_days: int | None = Field(default=365, ge=1, le=3650)


class AgentTokenCreatedOut(BaseModel):
    id: uuid.UUID
    name: str
    agent_type: str
    raw_token: str
    created_at: datetime


class DelegationScopeUpdate(BaseModel):
    scope_key: str
    is_enabled: bool = Field(strict=True)
    constraint_json: dict[str, Any] = Field(default_factory=dict)
    require_passphrase: bool = Field(default=False, strict=True)


class DelegationUpdateBatch(BaseModel):
    confirmed_in_web: bool = Field(strict=True)
    grants: list[DelegationScopeUpdate]


class AiModelProviderUpsert(BaseModel):
    provider: str = Field(..., min_length=1, max_length=100)
    base_url: str = Field(..., min_length=4, max_length=512)
    api_key: str = ""
    api_protocol: str = "openai_chat"  # openai_chat | openai_responses
    model_id: str = Field(..., min_length=1, max_length=160)
    model_name: str = Field(..., min_length=1, max_length=160)
    capability_slot: str = "text_llm"  # text_llm | vision_vlm | embedding
    supports_vision: bool = True
    is_local_private: bool = False
    is_default: bool = False
    raw_config_json: dict[str, Any] = Field(default_factory=dict)


class AiModelProviderOut(BaseModel):
    id: uuid.UUID
    provider_key: str
    display_name: str
    base_url: str
    api_key_masked: str
    api_protocol: str
    model_id: str
    model_name: str
    capability_slot: str
    supports_vision: bool = True
    is_local_private: bool
    is_default: bool
    last_test_status: str
    last_test_message: str
    last_tested_at: datetime | None
    raw_config_json: dict[str, Any]
