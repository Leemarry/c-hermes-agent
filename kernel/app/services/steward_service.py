"""Stateless, per-call channel authorization for mounted Agent Tokens."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import UUID
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.auth_modes import AuthMode
from app.core.config import get_settings
from app.core.tenant import get_current_tenant_id
from app.models import (
    AgentAssignment,
    AgentDelegationGrant,
    AgentPersona,
    AgentToken,
    AssetNode,
    AssistantSchedule,
    ChannelBinding,
    Drawer,
    DrawerGrant,
    ExternalIdentityLink,
    StewardMount,
    Tenant,
    User,
    WikiPage,
)
from app.schemas.steward import (
    GROUP_PLATFORMS,
    VIRTUAL_PLATFORMS,
    AgentPersonaOut,
    ChannelBindingOut,
    RuntimeContextOut,
    RuntimePolicy,
    StewardContextOut,
    StewardMountOut,
    StewardResolveContextIn,
)
from app.services.audit_service import record_audit
from app.services.permission_service import (
    AuthPrincipal,
    confirmed_grants,
    delegation_drawers,
    resolve_drawer_access,
)
from app.services.search_service import collection_acl_clause, compute_user_acl_filters

TOOL_SCOPES = {
    'drawer_list_accessible': ('kb:search',),
    'kb_federated_search': ('kb:search',),
    'list_catalog': ('kb:search',),
    'search_hybrid': ('kb:search',),
    'search_exact': ('kb:search',),
    'get_asset_outline': ('file:read',),
    'read_asset_slice': ('file:read',),
    'wiki_read_and_cite': ('file:read',),
    'drawer_recent_digest': ('file:read',),
    'pending_approvals_list': (
        'access:approve_owned',
        'governance:approve_access',
        'governance:approve_content',
    ),
    'file_upload_text_or_base64': ('file:upload_personal', 'file:submit_public'),
    'asset_move': ('file:upload_personal', 'file:submit_public'),
    'doc_read': ('file:read',),
    'doc_write_version': ('file:upload_personal', 'file:submit_public'),
    'access_request_decide': ('access:approve_owned', 'governance:approve_access'),
    'governance_decide_content': ('governance:approve_content',),
    'schedule_create': ('assistant:schedule',),
    'schedule_list': ('assistant:schedule',),
    'schedule_delete': ('assistant:schedule',),
}


def get_tool_scopes() -> dict[str, tuple[str, ...]]:
    from app.biz_registry.loader import all_biz_mcp_tools

    merged = dict(TOOL_SCOPES)
    for _, spec in all_biz_mcp_tools():
        merged[spec.name] = spec.required_scopes
    return merged


async def check_mount_quota(db: AsyncSession, principal: AuthPrincipal) -> None:
    tenant = await db.scalar(
        select(Tenant)
        .where(Tenant.id == principal.tenant_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not tenant or tenant.status != 'active':
        raise denied()
    from app.core.platform_limits import default_limit
    t_settings = tenant.settings_json if isinstance(tenant.settings_json, dict) else {}
    raw_limits = t_settings.get('limits') if isinstance(t_settings.get('limits'), dict) else {}
    if 'max_assistants_per_user' in raw_limits:
        limit = raw_limits['max_assistants_per_user']
    elif 'max_assistants_per_user' in t_settings:
        limit = t_settings['max_assistants_per_user']
    else:
        limit = default_limit('max_assistants_per_user')
    if type(limit) is not int or limit < 0:
        raise HTTPException(400, '每人助手上限配置无效')
    active = (
        select(func.count())
        .select_from(StewardMount)
        .where(StewardMount.tenant_id == tenant.id, StewardMount.deleted_at.is_(None))
    )
    if await db.scalar(active) >= tenant.max_agents:
        raise HTTPException(400, '租户 Agent 配额已满')
    owned = active.join(AgentAssignment, AgentAssignment.mount_id == StewardMount.id).where(
        AgentAssignment.tenant_id == tenant.id,
        AgentAssignment.user_id == principal.user.id,
        AgentAssignment.role == 'owner',
    )
    if await db.scalar(owned) >= limit:
        raise HTTPException(400, f'每人最多创建 {limit} 个助手')


def denied() -> HTTPException:
    return HTTPException(403, '挂载、通道身份或 Web 授权不允许本次操作')


@dataclass
class StewardAccess:
    user: User
    binding: ChannelBindingOut
    context: StewardContextOut
    scopes: dict[str, set[UUID]]
    grant_ids: dict[str, UUID]
    global_scopes: set[str] = field(default_factory=set)

    def drawer_ids_for(self, scope: str) -> set[UUID]:
        return set(self.scopes.get(scope, ()))

    async def collection_filter(self, db: AsyncSession, model, scope: str):
        acl = await compute_user_acl_filters(
            db, self.user, agent=True, allowed_drawer_ids=self.drawer_ids_for(scope)
        )
        clause = collection_acl_clause(model, acl)
        if scope == 'file:read':
            if model is AssetNode:
                clause &= AssetNode.is_deleted.is_(False) & (
                    AssetNode.publish_status == 'published'
                )
            elif model is WikiPage:
                clause &= (WikiPage.content_md != '') & WikiPage.page_type.notin_(('index', 'log'))
        return clause

    def grants_for(self, tool: str, drawer_id: UUID | None = None) -> list[UUID]:
        from app.biz_registry.loader import get_biz_mcp_tool

        tool_scopes = get_tool_scopes()
        if get_biz_mcp_tool(tool) is not None:
            return [
                self.grant_ids[key]
                for key in tool_scopes.get(tool, ())
                if key in self.global_scopes and key in self.grant_ids
            ]
        return [
            self.grant_ids[key]
            for key in tool_scopes.get(tool, self.scopes)
            if key in self.scopes and (drawer_id is None or drawer_id in self.scopes[key])
        ]


async def _resolve_mode(
    db: AsyncSession,
    user: User,
    binding: ChannelBindingOut,
    mount: StewardMountOut,
    persona: AgentPersonaOut,
    sender: str,
) -> str:
    if (binding.owner_mode == 'self_runtime') != (mount.runtime_type == 'self_runtime'):
        raise denied()
    entry_modes = mount.entry_modes_json
    if not isinstance(entry_modes, list) or any(
        (mode not in ('dm', 'group') for mode in entry_modes)
    ):
        raise denied()
    is_group = binding.platform in GROUP_PLATFORMS
    if ('group' if is_group else 'dm') not in entry_modes:
        raise denied()
    mount_owner = getattr(mount, 'owner_user_id', None)
    if mount_owner is not None and mount_owner != user.id:
        raise denied()
    if is_group:
        if mount.mount_scope == 'org_group':
            valid_identity = persona.owner_scope == 'org_shared' and persona.owner_user_id is None
        else:
            valid_identity = (
                persona.owner_scope == 'user_personal' and persona.owner_user_id == user.id
            )
        if not valid_identity:
            raise denied()
        return 'group_mode'
    if mount.mount_scope != 'org_group' and (
        persona.owner_scope != 'user_personal' or persona.owner_user_id != user.id
    ):
        raise denied()
    identity = await db.scalar(
        select(ExternalIdentityLink.id).where(
            ExternalIdentityLink.tenant_id == user.tenant_id,
            ExternalIdentityLink.id == binding.external_identity_link_id,
            ExternalIdentityLink.platform == binding.platform,
            ExternalIdentityLink.external_user_id == sender,
            ExternalIdentityLink.user_id == user.id,
            ExternalIdentityLink.verified_at <= datetime.now(timezone.utc),
        )
    )
    if not identity:
        raise denied()
    return 'personal_hosted_mode' if mount.mount_scope == 'user_personal_hosted' else 'dm_mode'


async def resolve_steward_context(
    db: AsyncSession,
    principal: AuthPrincipal,
    request: StewardResolveContextIn,
    *,
    broadcast: bool = False,
) -> StewardAccess:
    if (
        principal.auth_mode not in (AuthMode.AGENT_API.value, AuthMode.AGENT_MCP.value)
        or not principal.agent_token
        or principal.mount_id != request.target_mount_id
    ):
        raise denied()
    now = datetime.now(timezone.utc)
    tenant_id = principal.tenant_id
    preloaded = principal.mount_context
    if (
        preloaded is not None
        and preloaded.mount.id == request.target_mount_id
        and preloaded.mount.tenant_id == tenant_id
        and preloaded.mount.status == 'active'
        and preloaded.mount.deleted_at is None
        and preloaded.persona.status == 'active'
        and preloaded.persona.deleted_at is None
        and principal.agent_token.is_active is True
        and (principal.agent_token.expires_at is None or principal.agent_token.expires_at > now)
    ):
        mount_row = preloaded.mount
        persona_row = preloaded.persona
    else:
        assignment_id = await db.scalar(
            select(AgentAssignment.id).where(
                AgentAssignment.tenant_id == tenant_id,
                AgentAssignment.mount_id == request.target_mount_id,
                AgentAssignment.user_id == principal.user.id,
            )
        )
        if assignment_id is None:
            raise denied()
        row = (
            await db.execute(
                select(StewardMount, AgentPersona, User)
                .join(AgentPersona, AgentPersona.id == StewardMount.persona_id)
                .join(AgentToken, AgentToken.id == StewardMount.service_agent_token_id)
                .join(User, User.id == AgentToken.user_id)
                .where(
                    StewardMount.tenant_id == tenant_id,
                    AgentPersona.tenant_id == tenant_id,
                    AgentToken.tenant_id == tenant_id,
                    User.tenant_id == tenant_id,
                    StewardMount.id == request.target_mount_id,
                    StewardMount.status == 'active',
                    StewardMount.deleted_at.is_(None),
                    AgentPersona.status == 'active',
                    AgentPersona.deleted_at.is_(None),
                    AgentToken.id == principal.agent_token.id,
                    AgentToken.is_active.is_(True),
                    or_(AgentToken.expires_at.is_(None), AgentToken.expires_at > now),
                    User.id == principal.user.id,
                    User.status == 'active',
                )
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
        if row is None:
            raise denied()
        mount_row, persona_row = row[0], row[1]
    if request.platform in VIRTUAL_PLATFORMS:
        if broadcast:
            raise denied()
        if request.sender_external_id != str(principal.user.id):
            raise denied()
        try:
            mount = StewardMountOut.model_validate(mount_row)
            persona = AgentPersonaOut.model_validate(persona_row)
        except ValidationError as exc:
            raise denied() from exc
        user = principal.user
        if request.platform == 'web_dm':
            if (
                mount.mount_scope == 'org_group'
                or 'dm' not in mount.entry_modes_json
                or persona.owner_scope != 'user_personal'
                or persona.owner_user_id != user.id
                or (mount.owner_user_id is not None and mount.owner_user_id != user.id)
            ):
                raise denied()
            acl_map = await compute_user_acl_filters(db, user, agent=True)
            candidates = set(acl_map.keys())
            if persona.default_drawer_ids_json:
                candidates.intersection_update(persona.default_drawer_ids_json)
            if not candidates:
                raise denied()
            mode = 'personal_hosted_mode' if mount.mount_scope == 'user_personal_hosted' else 'dm_mode'
            binding = ChannelBindingOut(
                id=mount.id,
                platform='web_dm',
                external_chat_id=request.external_chat_id,
                external_identity_link_id=None,
                display_name='网页我的助手',
                bound_drawer_ids_json=sorted(candidates),
                owner_mode='self_runtime' if mount.runtime_type == 'self_runtime' else 'external_steward',
                primary_broadcaster_mount_id=mount.id,
                responder_mount_ids_json=[mount.id],
                allow_ingest_files=True,
                enabled=True,
            )
        else:
            raw_target = request.external_chat_id.removeprefix('collab:').strip()
            try:
                collab_drawer_id = UUID(raw_target)
            except ValueError as exc:
                raise denied() from exc
            collab_drawer = await db.scalar(
                select(Drawer).where(
                    Drawer.tenant_id == tenant_id,
                    Drawer.id == collab_drawer_id,
                    Drawer.drawer_type == 'collab',
                    Drawer.status == 'active',
                    Drawer.ai_privacy_mode != 'disabled',
                )
            )
            if collab_drawer is None:
                raise denied()
            acc_collab = await resolve_drawer_access(db, user, collab_drawer)
            if not acc_collab.has_access or acc_collab.via_audit_ticket or not acc_collab.allows('preview'):
                raise denied()
            candidates = {collab_drawer.id}
            mode = 'personal_hosted_mode' if mount.mount_scope == 'user_personal_hosted' else 'dm_mode'
            binding = ChannelBindingOut(
                id=mount.id,
                platform='collab_task',
                external_chat_id=request.external_chat_id,
                external_identity_link_id=None,
                display_name=f'协作任务:{collab_drawer.name[:80]}',
                bound_drawer_ids_json=[collab_drawer.id],
                owner_mode='self_runtime' if mount.runtime_type == 'self_runtime' else 'external_steward',
                primary_broadcaster_mount_id=mount.id,
                responder_mount_ids_json=[mount.id],
                allow_ingest_files=True,
                enabled=True,
            )
        primary, responder = True, True
        group = False
    else:
        channel = await db.scalar(
            select(ChannelBinding)
            .where(
                ChannelBinding.tenant_id == tenant_id,
                ChannelBinding.platform == request.platform,
                ChannelBinding.external_chat_id == request.external_chat_id,
                ChannelBinding.enabled.is_(True),
            )
            .execution_options(populate_existing=True)
        )
        if channel is None:
            raise denied()
        try:
            mount = StewardMountOut.model_validate(mount_row)
            persona = AgentPersonaOut.model_validate(persona_row)
            binding = ChannelBindingOut.model_validate(channel)
        except ValidationError as exc:
            raise denied() from exc
        user = principal.user
        primary = binding.primary_broadcaster_mount_id == mount.id
        responder = mount.id in binding.responder_mount_ids_json
        if broadcast:
            if not primary or not binding.realtime_broadcast_enabled:
                raise denied()
        elif not responder and (
            not (
                primary
                and (
                    binding.realtime_broadcast_enabled
                    or (binding.owner_mode == 'self_runtime' and (not binding.responder_mount_ids_json))
                )
            )
        ):
            raise denied()
        mode = await _resolve_mode(db, user, binding, mount, persona, request.sender_external_id)
        group = mode == 'group_mode'
        candidates = set(binding.bound_drawer_ids_json)
        if persona.default_drawer_ids_json:
            candidates.intersection_update(persona.default_drawer_ids_json)
    grants = await db.scalars(
        confirmed_grants(principal)
        .where(AgentDelegationGrant.scope_key.in_(mount.allowed_scopes_json))
        .execution_options(populate_existing=True)
    )
    limits = {}
    grant_ids = {}
    for grant in grants:
        ids = delegation_drawers(grant)
        limits[grant.scope_key] = candidates if ids is None else ids & candidates
        grant_ids[grant.scope_key] = grant.id
    if request.platform in VIRTUAL_PLATFORMS:
        # Doc 26 §C: authenticated Web / collab turns allow read scopes declared on the mount
        # without requiring redundant external delegation grants; write/extension scopes still follow grants.
        for read_scope in ('kb:search', 'file:read'):
            if read_scope in mount.allowed_scopes_json and read_scope not in limits:
                limits[read_scope] = set(candidates)
                grant_ids.setdefault(read_scope, mount.id)
        if request.platform == 'collab_task' and 'file:upload_personal' in mount.allowed_scopes_json:
            limits.setdefault('file:upload_personal', set(candidates))
            grant_ids.setdefault('file:upload_personal', mount.id)
    allowed = set().union(*limits.values())
    stmt = select(Drawer).where(
        Drawer.tenant_id == tenant_id,
        Drawer.id.in_(allowed),
        Drawer.status == 'active',
        Drawer.ai_privacy_mode != 'disabled',
    )
    public_types = ('company_public', 'department')
    if request.platform == 'collab_task':
        stmt = stmt.where(Drawer.drawer_type == 'collab')
    elif group:
        stmt = stmt.where(Drawer.drawer_type.in_((*public_types, 'collab')))
    else:
        stmt = stmt.where(
            or_(
                Drawer.drawer_type.in_((*public_types, 'collab')),
                (Drawer.drawer_type == 'personal') & (Drawer.owner_user_id == user.id),
            )
        )
    scopes: dict[str, set[UUID]] = {}
    for drawer in await db.scalars(stmt):
        acc = await resolve_drawer_access(db, user, drawer)
        if not acc.has_access or acc.via_audit_ticket:
            continue
        public = drawer.drawer_type in public_types
        if group and (not public) and (drawer.owner_user_id != user.id):
            explicit = await db.scalar(
                select(DrawerGrant.id).where(
                    DrawerGrant.tenant_id == tenant_id,
                    DrawerGrant.drawer_id == drawer.id,
                    DrawerGrant.subject_type == 'user',
                    DrawerGrant.subject_id == user.id,
                    or_(DrawerGrant.expires_at.is_(None), DrawerGrant.expires_at > now),
                )
            )
            if not explicit:
                continue
        keys = set()
        if acc.allows('view_meta') and acc.allows('preview'):
            keys.update(('kb:search', 'file:read', 'assistant:schedule'))
            if not group and responder and mount.mount_scope != 'org_group':
                keys.update(('assistant:memory', 'assistant:skills'))
        if (binding.allow_ingest_files or not group) and acc.allows('upload'):
            keys.add('file:submit_public' if public else 'file:upload_personal')
        if not group and acc.allows('approve_access'):
            if public and user.global_role in ('super_admin', 'sub_admin'):
                keys.update(('governance:approve_access', 'governance:approve_content'))
            elif drawer.drawer_type == 'collab':
                keys.add('access:approve_owned')
        for key in sorted(keys):
            if drawer.id in limits.get(key, ()):
                scopes.setdefault(key, set()).add(drawer.id)
    tool_ids = {}
    for tool, keys in TOOL_SCOPES.items():
        if not responder and tool != 'drawer_recent_digest':
            continue
        ids = set().union(*(scopes.get(k, set()) for k in keys))
        if tool in ('file_upload_text_or_base64', 'asset_move') and not binding.allow_ingest_files:
            continue
        if tool == 'doc_write_version':
            ids.intersection_update(scopes.get('file:read', set()))
        if ids:
            tool_ids[tool] = sorted(ids)
    global_scopes: set[str] = set()
    from app.biz_registry.loader import all_biz_mcp_tools, is_module_enabled_for_tenant

    biz_tools = all_biz_mcp_tools()
    if responder and biz_tools:
        from app.services.admin_rbac_service import resolve_user_permissions

        tenant = await db.scalar(select(Tenant).where(Tenant.id == tenant_id))
        user_perms = set(await resolve_user_permissions(db, user))
        for mod, spec in biz_tools:
            if group and not spec.allow_in_group:
                continue
            if not is_module_enabled_for_tenant(tenant, mod.id):
                continue
            if (
                spec.required_permission
                and user.global_role != 'super_admin'
                and spec.required_permission not in user_perms
            ):
                continue
            if all(req_scope in grant_ids for req_scope in spec.required_scopes):
                tool_ids[spec.name] = []
                global_scopes.update(spec.required_scopes)
    if broadcast and (not scopes.get('file:read')) or (not broadcast and (not tool_ids)):
        raise denied()
    context = StewardContextOut(
        mode=mode,
        drawer_ids=sorted(set().union(*tool_ids.values())),
        allowed_tools=list(tool_ids),
        tool_drawer_ids=tool_ids,
        allowed_extension_slots=[
            k for k in ('assistant:memory', 'assistant:skills') if k in scopes
        ],
    )
    if binding.owner_mode == 'self_runtime' and get_settings().enable_channel_runtime:
        schedule_enabled = bool(
            primary
            and await db.scalar(
                select(AssistantSchedule.id).where(
                    AssistantSchedule.tenant_id == tenant_id,
                    AssistantSchedule.assistant_id == mount.id,
                    AssistantSchedule.binding_id == binding.id,
                    AssistantSchedule.status == 'active',
                )
            )
        )
        context = RuntimeContextOut(
            **context.model_dump(),
            runtime=RuntimePolicy(
                binding_id=binding.id,
                max_agent_hops=binding.max_agent_hops,
                realtime_broadcast_enabled=primary and binding.realtime_broadcast_enabled,
                schedule_enabled=schedule_enabled,
            ),
        )
    return StewardAccess(user, binding, context, scopes, grant_ids, global_scopes)


async def touch_mount(db: AsyncSession, mount_id: UUID) -> None:
    await db.execute(
        update(StewardMount)
        .where(
            StewardMount.id == mount_id,
            StewardMount.tenant_id == get_current_tenant_id(),
            StewardMount.status == 'active',
        )
        .values(last_heartbeat_at=func.clock_timestamp())
    )


async def steward_event(
    db: AsyncSession,
    principal: AuthPrincipal,
    context: StewardResolveContextIn,
    payload: dict | None = None,
) -> dict | None:
    """Authorize each delivery afresh and never forward the employee's original event body."""
    access = await resolve_steward_context(db, principal, context, broadcast=True)
    drawer_id = None
    signal = None
    if payload is not None:
        kind = payload.get('event_type')
        if kind not in ('drawer.file_published', 'asset.updated', 'asset.promoted', 'wiki.updated'):
            return None
        drawer_id = UUID(payload['drawer_id'])
        if drawer_id not in access.drawer_ids_for('file:read'):
            return None
        wiki = kind == 'wiki.updated'
        model = WikiPage if wiki else AssetNode
        target = UUID(payload['context']['wiki_page_id' if wiki else 'asset_id'])
        stmt = select(model.id).where(
            model.id == target,
            model.drawer_id == drawer_id,
            await access.collection_filter(db, model, 'file:read'),
        )
        if not await db.scalar(stmt):
            return None
        signal = {'event_type': kind, 'event_id': payload['event_id'], 'drawer_id': str(drawer_id)}
    await touch_mount(db, context.target_mount_id)
    await record_audit(
        db,
        action='steward.subscribe' if signal is None else 'steward.event',
        target_type='steward_mount',
        target_id=principal.mount_id,
        drawer_id=drawer_id,
        actor_user_id=principal.user.id,
        agent_token_id=principal.agent_token.id,
        auth_mode=principal.auth_mode,
        delegation_grant_id=access.grant_ids['file:read'],
        ip_address=principal.ip_address,
        detail_json={'binding_id': str(access.binding.id)},
    )
    return signal


async def authority(db, tenant, context, *, broadcast=False):
    row = (
        await db.execute(
            select(User, AgentToken)
            .join(AgentToken, AgentToken.user_id == User.id)
            .join(StewardMount, StewardMount.service_agent_token_id == AgentToken.id)
            .where(
                StewardMount.id == context.target_mount_id,
                StewardMount.tenant_id == tenant,
                User.tenant_id == tenant,
                AgentToken.tenant_id == tenant,
            )
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    if not row:
        raise denied()
    user, token = row
    principal = AuthPrincipal(
        user=user,
        agent_token=token,
        tenant_id=tenant,
        auth_mode=AuthMode.AGENT_MCP.value,
        mount_id=context.target_mount_id,
    )
    return principal, await resolve_steward_context(db, principal, context, broadcast=broadcast)
