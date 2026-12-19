"""Stateless, per-call channel authorization for mounted Agent Tokens."""

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.tenant import get_current_tenant_id
from app.models import (
    AgentAssignment,
    AgentDelegationGrant,
    AgentPersona,
    AgentToken,
    AssetNode,
    ChannelBinding,
    Drawer,
    DrawerGrant,
    ExternalIdentityLink,
    StewardMount,
    User,
    WikiPage,
)
from app.schemas.steward import (
    GROUP_PLATFORMS,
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
    "drawer_list_accessible": ("kb:search",),
    "kb_federated_search": ("kb:search",),
    "wiki_read_and_cite": ("file:read",),
    "drawer_recent_digest": ("file:read",),
    "pending_approvals_list": (
        "access:approve_owned", "governance:approve_access", "governance:approve_content",
    ),
    "file_upload_text_or_base64": ("file:upload_personal", "file:submit_public"),
    "access_request_decide": ("access:approve_owned", "governance:approve_access"),
    "governance_decide_content": ("governance:approve_content",),
}


def denied() -> HTTPException:
    return HTTPException(403, "挂载、通道身份或 Web 授权不允许本次操作")


@dataclass
class StewardAccess:
    user: User
    binding: ChannelBindingOut
    context: StewardContextOut
    scopes: dict[str, set[UUID]]
    grant_ids: dict[str, UUID]

    def drawer_ids_for(self, scope: str) -> set[UUID]:
        return set(self.scopes.get(scope, ()))

    async def collection_filter(self, db: AsyncSession, model, scope: str):
        acl = await compute_user_acl_filters(
            db, self.user, allowed_drawer_ids=self.drawer_ids_for(scope)
        )
        clause = collection_acl_clause(model, acl)
        if scope == "file:read":
            if model is AssetNode:
                clause &= AssetNode.is_deleted.is_(False) & (
                    AssetNode.publish_status == "published"
                )
            elif model is WikiPage:
                clause &= (WikiPage.content_md != "") & WikiPage.page_type.notin_(("index", "log"))
        return clause

    def grants_for(self, tool: str, drawer_id: UUID | None = None) -> list[UUID]:
        return [
            self.grant_ids[key]
            for key in TOOL_SCOPES.get(tool, self.scopes)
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
    if (binding.owner_mode == "self_runtime") != (mount.runtime_type == "self_runtime"):
        raise denied()
    entry_modes = mount.entry_modes_json
    if not isinstance(entry_modes, list) or any(mode not in ("dm", "group") for mode in entry_modes):
        raise denied()
    is_group = binding.platform in GROUP_PLATFORMS
    if ("group" if is_group else "dm") not in entry_modes:
        raise denied()
    mount_owner = getattr(mount, "owner_user_id", None)
    if mount_owner is not None and mount_owner != user.id:
        raise denied()
    if is_group:
        if mount.mount_scope == "org_group":
            valid_identity = persona.owner_scope == "org_shared" and persona.owner_user_id is None
        else:
            valid_identity = (
                persona.owner_scope == "user_personal" and persona.owner_user_id == user.id
            )
        if not valid_identity:
            raise denied()
        return "group_mode"
    if mount.mount_scope != "org_group" and (
        persona.owner_scope != "user_personal" or persona.owner_user_id != user.id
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
    return "personal_hosted_mode" if mount.mount_scope == "user_personal_hosted" else "dm_mode"


async def resolve_steward_context(
    db: AsyncSession,
    principal: AuthPrincipal,
    request: StewardResolveContextIn,
    *,
    broadcast: bool = False,
) -> StewardAccess:
    if (
        principal.auth_mode not in ("agent_api", "agent_mcp")
        or not principal.agent_token
        or principal.mount_id != request.target_mount_id
    ):
        raise denied()
    now = datetime.now(timezone.utc)
    tenant_id = principal.tenant_id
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
                StewardMount.status == "active",
                AgentPersona.status == "active",
                AgentPersona.deleted_at.is_(None),
                AgentToken.id == principal.agent_token.id,
                AgentToken.is_active.is_(True),
                or_(AgentToken.expires_at.is_(None), AgentToken.expires_at > now),
                User.id == principal.user.id,
                User.status == "active",
            )
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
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
    if row is None or channel is None:
        raise denied()
    try:
        mount = StewardMountOut.model_validate(row[0])
        persona = AgentPersonaOut.model_validate(row[1])
        binding = ChannelBindingOut.model_validate(channel)
    except ValidationError as exc:
        raise denied() from exc
    user = row[2]
    primary = binding.primary_broadcaster_mount_id == mount.id
    responder = mount.id in binding.responder_mount_ids_json
    if broadcast:
        if not primary or not binding.realtime_broadcast_enabled:
            raise denied()
    elif not responder and not (
        primary and (
            binding.realtime_broadcast_enabled or binding.cron_digest_expr
            or (binding.owner_mode == "self_runtime" and not binding.responder_mount_ids_json)
        )
    ):
        raise denied()
    mode = await _resolve_mode(db, user, binding, mount, persona, request.sender_external_id)
    group = mode == "group_mode"
    candidates = set(binding.bound_drawer_ids_json)
    if persona.default_drawer_ids_json:
        candidates.intersection_update(persona.default_drawer_ids_json)
    grants = await db.scalars(
        confirmed_grants(principal)
        .where(
            # The service token cannot add a scope beyond the Web and mount allowlists.
            AgentDelegationGrant.scope_key.in_(mount.allowed_scopes_json)
        )
        .execution_options(populate_existing=True)
    )
    limits = {}
    grant_ids = {}
    for grant in grants:
        ids = delegation_drawers(grant)
        limits[grant.scope_key] = candidates if ids is None else ids & candidates
        grant_ids[grant.scope_key] = grant.id

    allowed = set().union(*limits.values())
    stmt = select(Drawer).where(
        Drawer.tenant_id == tenant_id,
        Drawer.id.in_(allowed),
        Drawer.status == "active",
        Drawer.ai_privacy_mode != "disabled",
    )
    public_types = ("company_public", "department")
    if group:
        stmt = stmt.where(Drawer.drawer_type.in_((*public_types, "collab")))
    else:
        stmt = stmt.where(
            or_(
                Drawer.drawer_type.in_((*public_types, "collab")),
                (Drawer.drawer_type == "personal") & (Drawer.owner_user_id == user.id),
            )
        )
    scopes: dict[str, set[UUID]] = {}
    for drawer in await db.scalars(stmt):
        acc = await resolve_drawer_access(db, user, drawer)
        if not acc.has_access or acc.via_audit_ticket:
            continue
        public = drawer.drawer_type in public_types
        if group and not public and drawer.owner_user_id != user.id:
            # An org-open default is not explicit permission to share a collaborative drawer.
            explicit = await db.scalar(
                select(DrawerGrant.id).where(
                    DrawerGrant.tenant_id == tenant_id,
                    DrawerGrant.drawer_id == drawer.id,
                    DrawerGrant.subject_type == "user",
                    DrawerGrant.subject_id == user.id,
                    or_(DrawerGrant.expires_at.is_(None), DrawerGrant.expires_at > now),
                )
            )
            if not explicit:
                continue
        keys = set()
        if acc.allows("view_meta") and acc.allows("preview"):
            keys.update(("kb:search", "file:read"))
        if binding.allow_ingest_files and acc.allows("upload"):
            keys.add("file:submit_public" if public else "file:upload_personal")
        if not group and acc.allows("approve_access"):
            if public and user.global_role in ("super_admin", "sub_admin"):
                keys.update(("governance:approve_access", "governance:approve_content"))
            elif drawer.drawer_type == "collab":
                keys.add("access:approve_owned")
        for key in sorted(keys):
            if drawer.id in limits.get(key, ()):
                scopes.setdefault(key, set()).add(drawer.id)
    tool_ids = {}
    for tool, keys in TOOL_SCOPES.items():
        if not responder and tool != "drawer_recent_digest":
            continue
        ids = set().union(*(scopes.get(k, set()) for k in keys))
        if ids:
            tool_ids[tool] = sorted(ids)
    if (broadcast and not scopes.get("file:read")) or (not broadcast and not tool_ids):
        raise denied()
    context = StewardContextOut(
        mode=mode,
        drawer_ids=sorted(set().union(*tool_ids.values())),
        allowed_tools=list(tool_ids),
        tool_drawer_ids=tool_ids,
        allowed_extension_slots=[],
    )
    if binding.owner_mode == "self_runtime" and get_settings().enable_channel_runtime:
        context = RuntimeContextOut(
            **context.model_dump(),
            runtime=RuntimePolicy(
                binding_id=binding.id,
                max_agent_hops=binding.max_agent_hops,
                realtime_broadcast_enabled=primary and binding.realtime_broadcast_enabled,
                cron_digest_expr=binding.cron_digest_expr if primary else None,
            ),
        )
    return StewardAccess(user, binding, context, scopes, grant_ids)


async def touch_mount(db: AsyncSession, mount_id: UUID) -> None:
    await db.execute(
        update(StewardMount)
        .where(
            StewardMount.id == mount_id,
            StewardMount.tenant_id == get_current_tenant_id(),
            StewardMount.status == "active",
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
        kind = payload.get("event_type")
        if kind not in ("drawer.file_published", "asset.updated", "asset.promoted", "wiki.updated"):
            return None
        drawer_id = UUID(payload["drawer_id"])
        if drawer_id not in access.drawer_ids_for("file:read"):
            return None
        wiki = kind == "wiki.updated"
        model = WikiPage if wiki else AssetNode
        target = UUID(payload["context"]["wiki_page_id" if wiki else "asset_id"])
        stmt = select(model.id).where(
            model.id == target,
            model.drawer_id == drawer_id,
            await access.collection_filter(db, model, "file:read"),
        )
        if not await db.scalar(stmt):
            return None
        signal = {"event_type": kind, "event_id": payload["event_id"], "drawer_id": str(drawer_id)}
    await touch_mount(db, context.target_mount_id)
    await record_audit(
        db,
        action="steward.subscribe" if signal is None else "steward.event",
        target_type="steward_mount",
        target_id=principal.mount_id,
        drawer_id=drawer_id,
        actor_user_id=principal.user.id,
        agent_token_id=principal.agent_token.id,
        auth_mode=principal.auth_mode,
        delegation_grant_id=access.grant_ids["file:read"],
        ip_address=principal.ip_address,
        detail_json={"binding_id": str(access.binding.id)},
    )
    return signal
