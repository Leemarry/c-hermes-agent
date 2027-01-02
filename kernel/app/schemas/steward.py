"""Phase 1 wire contracts. Persist UUID arrays with model_dump(mode="json")."""

import re
from datetime import datetime
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit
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

Platform = Literal['feishu_group', 'wecom_group', 'feishu_dm', 'weixin_dm', 'email', 'web_dm', 'collab_task']
GROUP_PLATFORMS = ('feishu_group', 'wecom_group')
VIRTUAL_PLATFORMS = ('web_dm', 'collab_task')
RuntimeType = Literal['hermes', 'muse', 'custom', 'self_runtime']
MountScope = Literal['org_group', 'user_personal_hosted', 'user_personal_byo']
EntryMode = Literal['dm', 'group']
BASE_STEWARD_SCOPES: tuple[str, ...] = (
    'kb:search',
    'file:read',
    'file:upload_personal',
    'file:submit_public',
    'access:request_join',
    'access:approve_owned',
    'governance:approve_access',
    'governance:approve_content',
    'assistant:schedule',
    'assistant:memory',
    'assistant:skills',
)
BASE_STEWARD_TOOLS: tuple[str, ...] = (
    'drawer_list_accessible',
    'kb_federated_search',
    'list_catalog',
    'search_hybrid',
    'search_exact',
    'get_asset_outline',
    'read_asset_slice',
    'wiki_read_and_cite',
    'file_upload_text_or_base64',
    'access_request_decide',
    'governance_decide_content',
    'drawer_recent_digest',
    'pending_approvals_list',
    'asset_move',
    'doc_read',
    'doc_write_version',
    'schedule_create',
    'schedule_list',
    'schedule_delete',
)


def get_steward_scope_keys() -> set[str]:
    from app.biz_registry.loader import all_biz_delegation_scope_keys

    return set(BASE_STEWARD_SCOPES) | all_biz_delegation_scope_keys()


def get_steward_tool_names() -> set[str]:
    from app.biz_registry.loader import all_biz_mcp_tool_names

    return set(BASE_STEWARD_TOOLS) | all_biz_mcp_tool_names()


def _validate_steward_scope(value: str) -> str:
    if value not in get_steward_scope_keys():
        raise ValueError(f'未知助手委托权限: {value}')
    return value


def _validate_steward_tool(value: str) -> str:
    if value not in get_steward_tool_names():
        raise ValueError(f'未知助手工具: {value}')
    return value


StewardScope = Annotated[str, AfterValidator(_validate_steward_scope)]
StewardMode = Literal['group_mode', 'dm_mode', 'personal_hosted_mode']
AgentPersonaStatus = Literal['active', 'disabled']
StewardTool = Annotated[str, AfterValidator(_validate_steward_tool)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ExternalId = Annotated[str, StringConstraints(min_length=1, max_length=255, pattern='^\\S+$')]


def _unique(values: list) -> list:
    if len(values) != len(set(values)):
        raise ValueError('列表不允许重复项')
    return values


Ids = Annotated[list[UUID], AfterValidator(_unique)]
Names = Annotated[list[Name], AfterValidator(_unique)]
EntryModes = Annotated[list[EntryMode], AfterValidator(_unique)]


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid', from_attributes=True)


class _PersonaContent(Contract):
    name: Name
    avatar: str = Field(default='', max_length=512)
    role_preset: Literal[
        'default', 'pm', 'developer', 'designer', 'analyst', 'research', 'custom'
    ] = 'default'
    system_prompt: str = ''
    bound_skill_ids_json: Names = Field(default_factory=list)
    preferred_model_id: UUID | None = None
    default_drawer_ids_json: Ids = Field(default_factory=list)
    allowed_extension_slots_json: Names = Field(default_factory=list)


class AgentPersonaCreate(_PersonaContent):
    owner_scope: Literal['org_shared', 'user_personal']
    owner_user_id: UUID | None = None

    @model_validator(mode='after')
    def check_owner(self) -> Self:
        if (self.owner_scope == 'user_personal') != (self.owner_user_id is not None):
            raise ValueError('仅个人角色必须指定属主')
        return self


class AgentPersonaUpdate(_PersonaContent):
    status: AgentPersonaStatus


class PersonalPersonaCreate(_PersonaContent):
    pass


class PersonalPersonaUpdate(AgentPersonaUpdate):
    pass


class AgentPersonaOut(AgentPersonaCreate):
    id: UUID
    status: AgentPersonaStatus = 'active'


class StewardMountWrite(Contract):
    name: Name
    mount_scope: MountScope
    runtime_type: RuntimeType
    persona_id: UUID
    service_agent_token_id: UUID
    model_provider_id: UUID | None = None
    model_override_json: dict = Field(default_factory=dict)
    entry_modes_json: EntryModes = Field(default_factory=lambda: ['dm', 'group'])
    allowed_scopes_json: Annotated[list[StewardScope], AfterValidator(_unique)] = Field(
        default_factory=list
    )
    allowed_extension_slots_json: Names = Field(default_factory=list)
    status: Literal['active', 'disabled'] = 'disabled'

    @model_validator(mode='after')
    def check_runtime(self) -> Self:
        if self.mount_scope != 'org_group' and (self.mount_scope == 'user_personal_hosted') != (
            self.runtime_type == 'self_runtime'
        ):
            raise ValueError('个人托管与自备运行时不匹配')
        return self


class StewardMountOut(StewardMountWrite):
    id: UUID
    owner_user_id: UUID | None = None
    last_heartbeat_at: datetime | None
    has_api_key: bool = False
    api_key_masked: str | None = None

    @field_validator('model_override_json', mode='before')
    @classmethod
    def _sanitize_model_override(cls, value):
        if not isinstance(value, dict):
            return {}
        cleaned: dict = {}
        encrypted = value.get('api_key_encrypted') or ''
        if value.get('api_key'):
            encrypted = str(value['api_key'])
        for key, item in value.items():
            lowered = str(key).lower()
            if lowered in {'api_key', 'api_key_encrypted'}:
                continue
            if any(
                (
                    part in lowered
                    for part in ('secret', 'password', 'credential', 'token', 'private_key')
                )
            ):
                continue
            cleaned[key] = item
        cleaned['has_api_key'] = bool(encrypted) or bool(value.get('has_api_key'))
        if encrypted:
            try:
                cleaned['api_key_masked'] = mask_secret(decrypt_secret(str(encrypted)))
            except Exception:
                cleaned['api_key_masked'] = '****'
        elif value.get('api_key_masked'):
            cleaned['api_key_masked'] = str(value['api_key_masked'])
        return cleaned

    @model_validator(mode='after')
    def _sync_key_meta(self) -> Self:
        override = self.model_override_json or {}
        if override.get('has_api_key') is True:
            self.has_api_key = True
        if override.get('api_key_masked'):
            self.api_key_masked = str(override['api_key_masked'])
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
    owner_mode: Literal['external_steward', 'self_runtime'] = 'external_steward'
    primary_broadcaster_mount_id: UUID | None = None
    responder_mount_ids_json: Ids = Field(default_factory=list)
    max_agent_hops: int = Field(default=2, strict=True, ge=1, le=8)
    realtime_broadcast_enabled: bool = Field(default=False, strict=True)
    allow_ingest_files: bool = Field(default=False, strict=True)
    allow_proactive_broadcast: bool = Field(default=False, strict=True)
    throttle_window_minutes: int = Field(default=30, strict=True, ge=0, le=1440)
    overflow_policy: Literal['coalesce_digest', 'drop_silent', 'allow_all'] = 'coalesce_digest'
    quiet_hours_json: dict | None = None
    urgent_bypass: bool = Field(default=True, strict=True)
    enabled: bool = Field(default=False, strict=True)

    @model_validator(mode='after')
    def check_channel(self) -> Self:
        if (
            self.platform not in VIRTUAL_PLATFORMS
            and (self.platform in GROUP_PLATFORMS) != (self.external_identity_link_id is None)
        ):
            raise ValueError('只有私聊或邮箱须绑定外部身份')
        if self.realtime_broadcast_enabled and (not self.primary_broadcaster_mount_id):
            raise ValueError('播报须指定唯一主播报挂载')
        if self.enabled and (
            not self.bound_drawer_ids_json
            or not (self.primary_broadcaster_mount_id or self.responder_mount_ids_json)
        ):
            raise ValueError('启用通道须指定抽屉和挂载')
        if self.quiet_hours_json is not None:
            import re

            qh = self.quiet_hours_json
            if not isinstance(qh, dict):
                raise ValueError('静音时段格式不合法')
            if qh.get('enabled'):
                hhmm = re.compile(r'^([01]\d|2[0-3]):([0-5]\d)$')
                start, end = str(qh.get('start') or ''), str(qh.get('end') or '')
                if not hhmm.match(start) or not hhmm.match(end) or start == end:
                    raise ValueError('静音时段起止时间须为不同的 HH:MM 格式')
        return self


class ChannelBindingOut(ChannelBindingWrite):
    id: UUID


class StewardExport(Contract):
    mount_id: UUID
    runtime_type: Literal['hermes', 'muse']
    files: dict[str, str] = Field(min_length=1)


class FeishuCommand(Contract):
    action: Literal['status', 'scan', 'poll', 'verify', 'confirm', 'cancel', 'chats', 'unlink']
    session_id: UUID | None = None
    app_id: str | None = Field(default=None, pattern='^cli_[A-Za-z0-9_-]{1,96}$')
    app_secret: SecretStr | None = Field(default=None, min_length=1, max_length=256)

    @model_validator(mode='after')
    def check_command(self) -> Self:
        required = {'action'}
        if self.action == 'verify':
            required.update({'app_id', 'app_secret'})
        if self.action in ('poll', 'confirm', 'cancel'):
            required.add('session_id')
        if self.model_fields_set != required or any((not getattr(self, k) for k in required)):
            raise ValueError('invalid command')
        return self


class FeishuChat(BaseModel):
    chat_id: str = Field(pattern='^oc_[A-Za-z0-9_-]{1,200}$')
    name: str = Field(max_length=255)


class FeishuResult(BaseModel):
    state: Literal['idle', 'waiting', 'ready', 'linked']
    session_id: UUID | None = None
    qr_png: str | None = Field(default=None, max_length=100000, pattern='^[a-zA-Z0-9+/]+=*$')
    expires_in: int | None = None
    interval: int | None = None
    bot_name: str | None = Field(default=None, max_length=255)
    app_id: str | None = Field(default=None, pattern='^cli_[A-Za-z0-9_-]{1,96}$')
    online: bool = False
    chats: list[FeishuChat] = Field(default_factory=list)


class WeixinResult(BaseModel):
    state: Literal['idle', 'waiting', 'ready', 'linked']
    session_id: UUID | None = None
    qr_png: str | None = Field(default=None, max_length=100000, pattern='^[a-zA-Z0-9+/]+=*$')
    expires_in: int | None = None
    interval: int | None = None
    bot_name: str | None = Field(default=None, max_length=255)
    app_id: str | None = Field(default=None, max_length=160)
    online: bool = False
    external_user_id: str | None = Field(default=None, max_length=255)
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
    schedule_enabled: bool


class RuntimeContextOut(StewardContextOut):
    runtime: RuntimePolicy


class DrawerRecentDigestIn(Contract):
    drawer_id: UUID | None = None
    since_hours: int = Field(default=24, ge=1, le=720, strict=True)
    include_diff: bool = Field(default=False, strict=True)


class DigestItem(Contract):
    drawer_id: UUID
    kind: Literal['asset_created', 'asset_version', 'wiki_revision']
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
    kind: Literal['access', 'content', 'wiki']
    target_id: UUID
    title: str
    status: Literal[
        'pending', 'stage1_approved', 'pending_stage1', 'pending_stage2', 'candidate_pending'
    ]
    created_at: datetime


class PendingApprovalsOut(Contract):
    items: list[PendingApproval]


MAX_RUNTIME_BODY_BYTES = 4000000
MAX_RUNTIME_MESSAGES = 96
MAX_RUNTIME_TOOLS = 64
MAX_RUNTIME_TEXT_CHARS = 120000
MAX_RUNTIME_TOOL_ARGUMENT_CHARS = 120000
MAX_RUNTIME_IMAGE_URL_CHARS = 2000000
MAX_RUNTIME_TOTAL_CHARS = 3000000
MAX_RUNTIME_CONTENT_PARTS = 16


class RuntimeImageUrl(Contract):
    url: str = Field(min_length=1, max_length=MAX_RUNTIME_IMAGE_URL_CHARS)
    detail: Literal['auto', 'low', 'high'] | None = None

    @field_validator('url')
    @classmethod
    def _check_url(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError('图片地址不合法')
        if text[:5].lower() == 'data:':
            header, sep, payload = text.partition(',')
            lowered = header.lower()
            if not sep or not lowered.startswith('data:image/') or ';base64' not in lowered:
                raise ValueError('图片地址不合法')
            mime = lowered[5:].split(';', 1)[0]
            if mime not in {'image/png', 'image/jpeg', 'image/jpg', 'image/webp', 'image/gif'}:
                raise ValueError('图片地址不合法')
            compact = ''.join(payload.split())
            if (
                not compact
                or len(compact) % 4 == 1
                or (not re.fullmatch('[A-Za-z0-9+/]+={0,2}', compact))
            ):
                raise ValueError('图片地址不合法')
            return text
        parts = urlsplit(text)
        if (
            parts.scheme != 'https'
            or not parts.hostname
            or parts.username is not None
            or (parts.password is not None)
            or parts.query
            or parts.fragment
        ):
            raise ValueError('图片地址不合法')
        return text


class RuntimeTextPart(Contract):
    type: Literal['text']
    text: str = Field(max_length=MAX_RUNTIME_TEXT_CHARS)


class RuntimeImagePart(Contract):
    type: Literal['image_url']
    image_url: RuntimeImageUrl

    @field_validator('image_url', mode='before')
    @classmethod
    def _wrap_url(cls, value):
        if isinstance(value, str):
            return {'url': value}
        return value


RuntimeContentPart = Annotated[RuntimeTextPart | RuntimeImagePart, Field(discriminator='type')]


class RuntimeFunctionCall(Contract):
    name: str = Field(min_length=1, max_length=96, pattern='^[A-Za-z0-9_.-]+$')
    arguments: str = Field(default='{}', max_length=MAX_RUNTIME_TOOL_ARGUMENT_CHARS)


class RuntimeToolCall(Contract):
    id: str = Field(min_length=1, max_length=128)
    type: Literal['function']
    function: RuntimeFunctionCall


class RuntimeMessage(Contract):
    role: Literal['system', 'user', 'assistant', 'tool']
    content: str | list[RuntimeContentPart] | None = None
    tool_calls: list[RuntimeToolCall] | None = Field(default=None, max_length=MAX_RUNTIME_TOOLS)
    tool_call_id: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator('content')
    @classmethod
    def _check_content(cls, value):
        if isinstance(value, str):
            if len(value) > MAX_RUNTIME_TEXT_CHARS:
                raise ValueError('消息内容过长')
        elif isinstance(value, list):
            if not value or len(value) > MAX_RUNTIME_CONTENT_PARTS:
                raise ValueError('消息内容不合法')
        return value

    @model_validator(mode='after')
    def _check_role(self) -> Self:
        if self.role in ('system', 'user', 'assistant', 'tool'):
            if self.tool_calls is not None and len(self.tool_calls) == 0:
                raise ValueError('工具调用列表不能为空')
        if self.role == 'system':
            if not isinstance(self.content, str) or self.tool_calls or self.tool_call_id:
                raise ValueError('system 消息格式不合法')
        elif self.role == 'user':
            if self.content is None or self.tool_calls or self.tool_call_id:
                raise ValueError('user 消息格式不合法')
        elif self.role == 'assistant':
            if self.tool_call_id or (
                self.content is not None and (not isinstance(self.content, str))
            ):
                raise ValueError('assistant 消息格式不合法')
            if self.content is None and (not self.tool_calls):
                raise ValueError('assistant 消息缺少内容或工具调用')
        elif not isinstance(self.content, str) or not self.tool_call_id or self.tool_calls:
            raise ValueError('tool 消息格式不合法')
        return self


class RuntimeToolFunction(Contract):
    name: str = Field(min_length=1, max_length=96, pattern='^[A-Za-z0-9_.-]+$')
    description: str | None = Field(default=None, max_length=16384)
    parameters: dict | None = None
    strict: bool | None = None


class RuntimeTool(Contract):
    type: Literal['function']
    function: RuntimeToolFunction


class RuntimeChatRequest(Contract):
    context: StewardResolveContextIn
    messages: list[RuntimeMessage] = Field(min_length=1, max_length=MAX_RUNTIME_MESSAGES)
    tools: list[RuntimeTool] | None = Field(default=None, max_length=MAX_RUNTIME_TOOLS)


class RuntimeAssistantMessage(Contract):
    role: Literal['assistant'] = 'assistant'
    content: str = ''
    tool_calls: list[RuntimeToolCall] | None = None


class RuntimeAssistantChoice(Contract):
    message: RuntimeAssistantMessage


class RuntimeChatResponse(Contract):
    choices: list[RuntimeAssistantChoice]
