"""Phase 1 wire contracts. Persist UUID arrays with model_dump(mode="json")."""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.core.security import decrypt_secret, mask_secret

Platform = Literal["feishu_group", "wecom_group", "feishu_dm", "weixin_dm", "email"]
GROUP_PLATFORMS = ("feishu_group", "wecom_group")
RuntimeType = Literal["hermes", "muse", "custom", "self_runtime"]
MountScope = Literal["org_group", "user_personal_hosted", "user_personal_byo"]
EntryMode = Literal["dm", "group"]
StewardScope = Literal[
    "kb:search",
    "file:read",
    "file:upload_personal",
    "file:submit_public",
    "access:approve_owned",
    "governance:approve_access",
    "governance:approve_content",
]
StewardMode = Literal["group_mode", "dm_mode", "personal_hosted_mode"]
AgentPersonaStatus = Literal["active", "disabled"]
StewardTool = Literal[
    "drawer_list_accessible",
    "kb_federated_search",
    "wiki_read_and_cite",
    "file_upload_text_or_base64",
    "access_request_decide",
    "governance_decide_content",
    "drawer_recent_digest",
    "pending_approvals_list",
]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ExternalId = Annotated[str, StringConstraints(min_length=1, max_length=255, pattern=r"^\S+$")]


def _unique(values: list) -> list:
    if len(values) != len(set(values)):
        raise ValueError("列表不允许重复项")
    return values


Ids = Annotated[list[UUID], AfterValidator(_unique)]
Names = Annotated[list[Name], AfterValidator(_unique)]
EntryModes = Annotated[list[EntryMode], AfterValidator(_unique)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class _PersonaContent(Contract):
    name: Name
    avatar: str = Field(default="", max_length=512)
    role_preset: Literal[
        "default", "pm", "developer", "designer", "analyst", "research", "custom"
    ] = "default"
    system_prompt: str = ""
    bound_skill_ids_json: Names = Field(default_factory=list)
    preferred_model_id: UUID | None = None
    default_drawer_ids_json: Ids = Field(default_factory=list)
    allowed_extension_slots_json: Names = Field(default_factory=list)


class AgentPersonaCreate(_PersonaContent):
    owner_scope: Literal["org_shared", "user_personal"]
    owner_user_id: UUID | None = None

    @model_validator(mode="after")
    def check_owner(self) -> Self:
        if (self.owner_scope == "user_personal") != (self.owner_user_id is not None):
            raise ValueError("仅个人角色必须指定属主")
        return self


class AgentPersonaUpdate(_PersonaContent):
    status: AgentPersonaStatus


class PersonalPersonaCreate(_PersonaContent):
    pass


class PersonalPersonaUpdate(AgentPersonaUpdate):
    pass


class AgentPersonaOut(AgentPersonaCreate):
    id: UUID
    status: AgentPersonaStatus = "active"


class StewardMountWrite(Contract):
    name: Name
    mount_scope: MountScope
    runtime_type: RuntimeType
    persona_id: UUID
    service_agent_token_id: UUID
    model_provider_id: UUID | None = None
    model_override_json: dict = Field(default_factory=dict)
    entry_modes_json: EntryModes = Field(default_factory=lambda: ["dm", "group"])
    allowed_scopes_json: Annotated[list[StewardScope], AfterValidator(_unique)] = Field(
        default_factory=list
    )
    allowed_extension_slots_json: Names = Field(default_factory=list)
    status: Literal["active", "disabled"] = "disabled"

    @model_validator(mode="after")
    def check_runtime(self) -> Self:
        if self.mount_scope != "org_group" and (
            (self.mount_scope == "user_personal_hosted") != (self.runtime_type == "self_runtime")
        ):
            raise ValueError("个人托管与自备运行时不匹配")
        return self


class StewardMountOut(StewardMountWrite):
    id: UUID
    owner_user_id: UUID | None = None
    last_heartbeat_at: datetime | None
    has_api_key: bool = False
    api_key_masked: str | None = None

    @field_validator("model_override_json", mode="before")
    @classmethod
    def _sanitize_model_override(cls, value):
        if not isinstance(value, dict):
            return {}
        cleaned: dict = {}
        encrypted = value.get("api_key_encrypted") or ""
        if value.get("api_key"):
            encrypted = str(value["api_key"])
        for key, item in value.items():
            lowered = str(key).lower()
            if lowered in {"api_key", "api_key_encrypted"}:
                continue
            if any(part in lowered for part in ("secret", "password", "credential", "token", "private_key")):
                continue
            cleaned[key] = item
        cleaned["has_api_key"] = bool(encrypted) or bool(value.get("has_api_key"))
        if encrypted:
            try:
                cleaned["api_key_masked"] = mask_secret(decrypt_secret(str(encrypted)))
            except Exception:
                cleaned["api_key_masked"] = "****"
        elif value.get("api_key_masked"):
            cleaned["api_key_masked"] = str(value["api_key_masked"])
        return cleaned

    @model_validator(mode="after")
    def _sync_key_meta(self) -> Self:
        override = self.model_override_json or {}
        if override.get("has_api_key") is True:
            self.has_api_key = True
        if override.get("api_key_masked"):
            self.api_key_masked = str(override["api_key_masked"])
        return self


class ExternalIdentityLinkCreate(Contract):
    user_id: UUID
    platform: Platform
    external_user_id: ExternalId


class ExternalIdentityLinkOut(ExternalIdentityLinkCreate):
    id: UUID
    verified_at: datetime | None


class ChannelBindingWrite(Contract):
    platform: Platform
    external_chat_id: ExternalId
    external_identity_link_id: UUID | None = None
    display_name: Name
    bound_drawer_ids_json: Ids = Field(default_factory=list)
    owner_mode: Literal["external_steward", "self_runtime"] = "external_steward"
    primary_broadcaster_mount_id: UUID | None = None
    responder_mount_ids_json: Ids = Field(default_factory=list)
    max_agent_hops: int = Field(default=2, strict=True, ge=1, le=8)
    realtime_broadcast_enabled: bool = Field(default=False, strict=True)
    cron_digest_expr: Name | None = None
    allow_ingest_files: bool = Field(default=False, strict=True)
    enabled: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def check_channel(self) -> Self:
        if (self.platform in GROUP_PLATFORMS) != (self.external_identity_link_id is None):
            raise ValueError("只有私聊或邮箱须绑定外部身份")
        if (
            self.realtime_broadcast_enabled or self.cron_digest_expr
        ) and not self.primary_broadcaster_mount_id:
            raise ValueError("播报须指定唯一主播报挂载")
        if self.enabled and (
            not self.bound_drawer_ids_json
            or not (self.primary_broadcaster_mount_id or self.responder_mount_ids_json)
        ):
            raise ValueError("启用通道须指定抽屉和挂载")
        return self


class ChannelBindingOut(ChannelBindingWrite):
    id: UUID


class StewardExport(Contract):
    mount_id: UUID
    runtime_type: Literal["hermes", "muse"]
    files: dict[str, str] = Field(min_length=1)


class FeishuCommand(Contract):
    action: Literal["status", "scan", "poll", "verify", "confirm", "cancel", "chats", "unlink"]
    session_id: UUID | None = None
    app_id: str | None = Field(default=None, pattern=r"^cli_[A-Za-z0-9_-]{1,96}$")
    app_secret: SecretStr | None = Field(default=None, min_length=1, max_length=256)

    @model_validator(mode="after")
    def check_command(self) -> Self:
        required = {"action"}
        if self.action == "verify":
            required.update({"app_id", "app_secret"})
        if self.action in ("poll", "confirm", "cancel"):
            required.add("session_id")
        if self.model_fields_set != required or any(not getattr(self, k) for k in required):
            raise ValueError("invalid command")
        return self


class FeishuChat(BaseModel):
    chat_id: str = Field(pattern=r"^oc_[A-Za-z0-9_-]{1,200}$")
    name: str = Field(max_length=255)


class FeishuResult(BaseModel):
    state: Literal["idle", "waiting", "ready", "linked"]
    session_id: UUID | None = None
    qr_png: str | None = Field(default=None, max_length=100000, pattern=r"^[a-zA-Z0-9+/]+=*$")
    expires_in: int | None = None
    interval: int | None = None
    bot_name: str | None = Field(default=None, max_length=255)
    app_id: str | None = Field(default=None, pattern=r"^cli_[A-Za-z0-9_-]{1,96}$")
    online: bool = False
    chats: list[FeishuChat] = Field(default_factory=list)


class StewardResolveContextIn(Contract):
    platform: Platform
    external_chat_id: ExternalId
    sender_external_id: ExternalId
    target_mount_id: UUID


class StewardContextOut(Contract):
    mode: StewardMode
    drawer_ids: Ids
    allowed_tools: list[StewardTool]
    tool_drawer_ids: dict[StewardTool, Ids]
    allowed_extension_slots: Names


class RuntimePolicy(Contract):
    binding_id: UUID
    max_agent_hops: int
    realtime_broadcast_enabled: bool
    cron_digest_expr: str | None


class RuntimeContextOut(StewardContextOut):
    runtime: RuntimePolicy


class DrawerRecentDigestIn(Contract):
    drawer_id: UUID | None = None
    since_hours: int = Field(default=24, ge=1, le=720, strict=True)
    include_diff: bool = Field(default=False, strict=True)


class DigestItem(Contract):
    drawer_id: UUID
    kind: Literal["asset_created", "asset_version", "wiki_revision"]
    target_id: UUID
    title: str
    version: int
    occurred_at: datetime
    diff_summary: str | None = None
    vision_summary: str | None = None
    ocr_summary: str | None = None
    web_url: str


class DrawerRecentDigestOut(Contract):
    items: list[DigestItem]


class PendingApprovalsIn(Contract):
    drawer_id: UUID | None = None


class PendingApproval(Contract):
    drawer_id: UUID
    kind: Literal["access", "content", "wiki"]
    target_id: UUID
    title: str
    status: Literal[
        "pending", "stage1_approved", "pending_stage1", "pending_stage2", "candidate_pending"
    ]
    created_at: datetime


class PendingApprovalsOut(Contract):
    items: list[PendingApproval]
