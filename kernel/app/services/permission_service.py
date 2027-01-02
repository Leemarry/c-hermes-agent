import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from fastapi import HTTPException, status
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.auth_modes import AuthMode
from app.core.tenant import get_current_tenant_id
from app.models.asset import AssetNode, AssetShare
from app.models.drawer import CollectionGrant, Drawer, DrawerGrant
from app.models.org import AuditPenetrationTicket, SubAdminScope, User, UserGroupMember
from app.models.wiki_and_ai import AgentDelegationGrant, AgentToken
from app.services.audit_service import record_audit

ALL_CAPABILITIES = (
    'view_meta',
    'preview',
    'download',
    'upload',
    'edit_own',
    'edit_any',
    'manage_collection',
    'invite_member',
    'kick_member',
    'approve_access',
    'manage_quota',
)
ROLE_RANK: dict[str, int] = {
    'viewer_preview': 1,
    'viewer_download': 2,
    'editor': 3,
    'maintainer': 4,
    'owner': 5,
}
ROLE_CAPABILITIES: dict[str, set[str]] = {
    'viewer_preview': {'view_meta', 'preview'},
    'viewer_download': {'view_meta', 'preview', 'download'},
    'editor': {'view_meta', 'preview', 'download', 'upload', 'edit_own', 'manage_collection'},
    'maintainer': {
        'view_meta',
        'preview',
        'download',
        'upload',
        'edit_own',
        'edit_any',
        'manage_collection',
        'invite_member',
        'kick_member',
        'approve_access',
    },
    'owner': set(ALL_CAPABILITIES),
}
AGENT_CAPABILITY_SCOPES = [
    {
        'scope_key': 'harness:run',
        'label': '执行单次只读知识任务',
        'risk': 'medium',
        'default_enabled': False,
    },
    {
        'scope_key': 'assistant:memory',
        'label': '在本人私聊中读写助手记忆',
        'risk': 'medium',
        'default_enabled': False,
    },
    {
        'scope_key': 'assistant:skills',
        'label': '在本人私聊中查看和管理助手技能',
        'risk': 'high',
        'default_enabled': False,
    },
    {
        'scope_key': 'collab:read',
        'label': '读取协作空间目标、任务图与站内轻群聊记录',
        'risk': 'low',
        'default_enabled': False,
    },
    {
        'scope_key': 'collab:propose',
        'label': '起草协作空间计划变更提案并在轻群聊回传卡片',
        'risk': 'medium',
        'default_enabled': False,
    },
    {
        'scope_key': 'collab:write',
        'label': '直接创建、编辑或推进协作空间目标与任务',
        'risk': 'high',
        'default_enabled': False,
    },
    {
        'scope_key': 'collab:task:read',
        'label': '读取我负责及待我确认的协作任务详情与验收标准',
        'risk': 'low',
        'default_enabled': False,
    },
    {
        'scope_key': 'collab:task:deliver',
        'label': '代我提交协作任务成品交付物并汇报任务进度',
        'risk': 'medium',
        'default_enabled': False,
    },
    {
        'scope_key': 'mcp:external:call',
        'label': '调用已登记并获准的外部 MCP 工具',
        'risk': 'high',
        'default_enabled': False,
    },
    {
        'scope_key': 'kb:search',
        'label': '检索我有权限的知识库与文件目录',
        'risk': 'low',
        'default_enabled': False,
    },
    {
        'scope_key': 'file:read',
        'label': '读取文件摘要、Wiki 页与血缘溯源',
        'risk': 'low',
        'default_enabled': False,
    },
    {
        'scope_key': 'file:download_url',
        'label': '获取原文件下载链接或导出内容',
        'risk': 'medium',
        'default_enabled': False,
    },
    {
        'scope_key': 'file:share',
        'label': '创建或撤回单文件点对点分享',
        'risk': 'high',
        'default_enabled': False,
    },
    {
        'scope_key': 'file:upload_personal',
        'label': '上传文件至个人/协同抽屉并管理分类',
        'risk': 'medium',
        'default_enabled': False,
    },
    {
        'scope_key': 'file:submit_public',
        'label': '向公司公共大抽屉投递或推送新版文件',
        'risk': 'medium',
        'default_enabled': False,
    },
    {
        'scope_key': 'access:request_join',
        'label': '代表本人申请加入可发现抽屉',
        'risk': 'medium',
        'default_enabled': False,
    },
    {
        'scope_key': 'drawer:create_collab',
        'label': '从个人配额划拨空间并创建协同抽屉',
        'risk': 'high',
        'default_enabled': False,
    },
    {
        'scope_key': 'access:approve_owned',
        'label': '代我审批他人加入我名下抽屉（如1G协同空间）的申请',
        'risk': 'high',
        'default_enabled': False,
    },
    {
        'scope_key': 'member:manage_owned',
        'label': '代我邀请成员或踢除我名下协同抽屉成员',
        'risk': 'high',
        'default_enabled': False,
    },
    {
        'scope_key': 'governance:approve_access',
        'label': '[监管专属] 代我审批公共大抽屉的访问申请',
        'risk': 'high',
        'default_enabled': False,
    },
    {
        'scope_key': 'governance:approve_content',
        'label': '[监管专属] 代我审批公共大抽屉的入库投稿',
        'risk': 'high',
        'default_enabled': False,
    },
    {
        'scope_key': 'file:delete',
        'label': '[极高危] 软删除文件或解散协同抽屉',
        'risk': 'critical',
        'default_enabled': False,
    },
    {
        'scope_key': 'assistant:schedule',
        'label': '创建、查看或删除助手定时任务',
        'risk': 'medium',
        'default_enabled': False,
    },
]


def get_agent_capability_scopes(tenant=None) -> list[dict]:
    from app.biz_registry.loader import all_biz_delegation_scopes

    return [dict(item) for item in AGENT_CAPABILITY_SCOPES] + all_biz_delegation_scopes(
        tenant=tenant
    )


@dataclass
class MountContext:
    """Mount persona and assignment already validated while resolving the principal."""

    mount: Any
    persona: Any
    assignment_id: uuid.UUID


@dataclass
class AuthPrincipal:
    user: User
    auth_mode: str = AuthMode.WEB_SESSION.value
    agent_token: AgentToken | None = None
    ip_address: str = ''
    mount_id: uuid.UUID | None = None
    tool_drawer_ids: set[uuid.UUID] | None = None
    tenant_id: uuid.UUID | None = None
    mount_context: MountContext | None = None
    triggered_by_user_id: uuid.UUID | None = None

    def __post_init__(self) -> None:
        if self.tenant_id is None:
            self.tenant_id = getattr(self.user, 'tenant_id', None) or get_current_tenant_id()

    def require_approval_stage(self, drawer: Drawer, current: str, first: str, second: str) -> None:
        if self.mount_id is None:
            return
        expected = first
        if drawer.governance_mode == 'two_tier':
            expected = {'sub_admin': first, 'super_admin': second}.get(self.user.global_role)
        if current != expected:
            raise HTTPException(403, '挂载无权处理当前审批阶段')


@dataclass
class ResolvedCapabilities:
    has_access: bool = False
    effective_role: str | None = None
    capabilities: set[str] = field(default_factory=set)
    via_audit_ticket: bool = False

    def allows(self, capability: str) -> bool:
        return self.has_access and capability in self.capabilities


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _apply_overrides(caps: set[str], overrides: dict | None) -> set[str]:
    if not overrides:
        return caps
    updated = set(caps)
    for cap, enabled in overrides.items():
        if cap in ALL_CAPABILITIES:
            if enabled is True:
                updated.add(cap)
            elif enabled is False:
                updated.discard(cap)
    return updated


async def get_user_subject_pairs(db: AsyncSession, user: User) -> list[tuple[str, uuid.UUID]]:
    pairs: list[tuple[str, uuid.UUID]] = [('user', user.id)]
    if user.department_id:
        pairs.append(('department', user.department_id))
    group_rows = await db.execute(
        select(UserGroupMember.group_id).where(
            UserGroupMember.tenant_id == user.tenant_id, UserGroupMember.user_id == user.id
        )
    )
    for group_id in group_rows.scalars().all():
        pairs.append(('group', group_id))
    return pairs


def _subject_filter(model_cls, pairs: list[tuple[str, uuid.UUID]]):
    return or_(
        *(and_(model_cls.subject_type == st, model_cls.subject_id == sid) for st, sid in pairs)
    )


async def _has_active_audit_ticket(
    db: AsyncSession, super_admin_id: uuid.UUID, drawer: Drawer, tenant_id: uuid.UUID | None = None
) -> bool:
    now = _now()
    tenant_filter = tenant_id or drawer.tenant_id
    stmt = select(AuditPenetrationTicket.id).where(
        AuditPenetrationTicket.tenant_id == tenant_filter,
        AuditPenetrationTicket.requested_by_user_id == super_admin_id,
        AuditPenetrationTicket.status == 'active',
        AuditPenetrationTicket.expires_at > now,
        or_(
            AuditPenetrationTicket.target_drawer_id == drawer.id,
            AuditPenetrationTicket.target_user_id == drawer.owner_user_id,
        ),
    )
    return await db.scalar(stmt.limit(1)) is not None


async def _is_sub_admin_for_drawer(
    db: AsyncSession, user_id: uuid.UUID, drawer_id: uuid.UUID, tenant_id: uuid.UUID | None = None
) -> bool:
    stmt = select(SubAdminScope.id).where(
        SubAdminScope.tenant_id == (tenant_id or get_current_tenant_id()),
        SubAdminScope.user_id == user_id,
        SubAdminScope.scope_type == 'drawer',
        SubAdminScope.target_id == drawer_id,
    )
    return (await db.execute(stmt)).scalar_one_or_none() is not None


async def resolve_drawer_access(
    db: AsyncSession, user: User, drawer: Drawer
) -> ResolvedCapabilities:
    """Resolve effective capabilities for a user on a Drawer (multi-subject + privacy lock)."""
    if drawer.status != 'active':
        return ResolvedCapabilities(has_access=False)
    if drawer.tenant_id != user.tenant_id:
        return ResolvedCapabilities(has_access=False)
    tenant_id = user.tenant_id
    if drawer.owner_user_id == user.id:
        return ResolvedCapabilities(
            has_access=True, effective_role='owner', capabilities=set(ALL_CAPABILITIES)
        )
    if drawer.drawer_type in ('company_public', 'department'):
        if user.global_role == 'super_admin':
            return ResolvedCapabilities(
                has_access=True, effective_role='owner', capabilities=set(ALL_CAPABILITIES)
            )
        if user.global_role == 'sub_admin' and await _is_sub_admin_for_drawer(
            db, user.id, drawer.id, tenant_id
        ):
            return ResolvedCapabilities(
                has_access=True,
                effective_role='maintainer',
                capabilities=set(ROLE_CAPABILITIES['maintainer']),
            )
    pairs = await get_user_subject_pairs(db, user)
    now = _now()
    grants = (
        (
            await db.execute(
                select(DrawerGrant).where(
                    DrawerGrant.tenant_id == tenant_id,
                    DrawerGrant.drawer_id == drawer.id,
                    _subject_filter(DrawerGrant, pairs),
                    or_(DrawerGrant.expires_at.is_(None), DrawerGrant.expires_at > now),
                )
            )
        )
        .scalars()
        .all()
    )
    best_role: str | None = None
    merged_caps: set[str] = set()
    if (
        drawer.drawer_type != 'personal'
        and drawer.visibility_mode == 'org_open'
        and drawer.join_policy == 'auto_join'
    ):
        best_role = 'viewer_download'
        merged_caps |= ROLE_CAPABILITIES['viewer_download']
    for grant in grants:
        if best_role is None or ROLE_RANK.get(grant.role, 0) > ROLE_RANK.get(best_role, 0):
            best_role = grant.role
        base = ROLE_CAPABILITIES.get(grant.role, set())
        merged_caps |= _apply_overrides(base, grant.atomic_overrides_json)
    if merged_caps:
        return ResolvedCapabilities(
            has_access=True, effective_role=best_role, capabilities=merged_caps
        )
    if user.global_role == 'super_admin' and drawer.drawer_type in ('personal', 'collab'):
        if await _has_active_audit_ticket(db, user.id, drawer, tenant_id):
            return ResolvedCapabilities(
                has_access=True,
                effective_role='viewer_download',
                capabilities=set(ROLE_CAPABILITIES['viewer_download']),
                via_audit_ticket=True,
            )
    return ResolvedCapabilities(has_access=False)


async def resolve_collection_access(
    db: AsyncSession, user: User, drawer: Drawer, collection_id: uuid.UUID | None
) -> ResolvedCapabilities:
    """Apply Collection-level Allow / Deny overrides on top of Drawer access."""
    base = await resolve_drawer_access(db, user, drawer)
    if collection_id is None or drawer.tenant_id != user.tenant_id:
        return base
    if drawer.owner_user_id == user.id:
        return base
    pairs = await get_user_subject_pairs(db, user)
    now = _now()
    c_grants = (
        (
            await db.execute(
                select(CollectionGrant).where(
                    CollectionGrant.tenant_id == user.tenant_id,
                    CollectionGrant.collection_id == collection_id,
                    _subject_filter(CollectionGrant, pairs),
                    or_(CollectionGrant.expires_at.is_(None), CollectionGrant.expires_at > now),
                )
            )
        )
        .scalars()
        .all()
    )
    if not c_grants:
        return base
    if any((g.effect == 'deny' for g in c_grants)):
        return ResolvedCapabilities(has_access=False)
    caps = set(base.capabilities)
    best_role = base.effective_role
    for g in c_grants:
        if g.effect == 'allow':
            role_name = g.role or 'viewer_download'
            if best_role is None or ROLE_RANK.get(role_name, 0) > ROLE_RANK.get(best_role, 0):
                best_role = role_name
            caps |= _apply_overrides(
                ROLE_CAPABILITIES.get(role_name, set()), g.atomic_overrides_json
            )
    return ResolvedCapabilities(has_access=bool(caps), effective_role=best_role, capabilities=caps)


async def resolve_asset_access(
    db: AsyncSession, user: User, drawer: Drawer, asset: AssetNode
) -> ResolvedCapabilities:
    """Resolve access to a specific asset, including single-file point-to-point AssetShare."""
    if asset.tenant_id != user.tenant_id or drawer.tenant_id != user.tenant_id:
        return ResolvedCapabilities(has_access=False)
    if asset.is_deleted:
        return ResolvedCapabilities(has_access=False)
    col_access = await resolve_collection_access(db, user, drawer, asset.collection_id)
    if col_access.has_access:
        if (
            asset.publish_status != 'published'
            and asset.created_by != user.id
            and (not col_access.allows('approve_access'))
        ):
            return ResolvedCapabilities(has_access=False)
        return col_access
    if asset.is_deleted:
        return ResolvedCapabilities(has_access=False)
    now = _now()
    shares = (
        (
            await db.execute(
                select(AssetShare).where(
                    AssetShare.tenant_id == user.tenant_id,
                    AssetShare.asset_id == asset.id,
                    AssetShare.target_user_id == user.id,
                    or_(AssetShare.expires_at.is_(None), AssetShare.expires_at > now),
                )
            )
        )
        .scalars()
        .all()
    )
    if shares and asset.publish_status == 'published':
        caps = {'view_meta', 'preview'}
        if any(sh.allow_download for sh in shares):
            caps.add('download')
        return ResolvedCapabilities(
            has_access=True,
            effective_role='viewer_download' if 'download' in caps else 'viewer_preview',
            capabilities=caps,
        )
    return ResolvedCapabilities(has_access=False)


def delegation_drawers(grant: AgentDelegationGrant | None) -> set[uuid.UUID] | None:
    """None means no extra restriction. Empty or malformed allowlists never grant access."""
    if grant is None:
        return None
    constraints = grant.constraint_json
    if not isinstance(constraints, dict) or set(constraints) - {'drawer_ids', 'max_carve_bytes'}:
        return set()
    if 'drawer_ids' not in constraints:
        return None
    ids = constraints['drawer_ids']
    if not isinstance(ids, list) or not all((isinstance(d, str) for d in ids)):
        return set()
    try:
        return {uuid.UUID(d) for d in ids}
    except ValueError:
        return set()


def confirmed_grants(principal: AuthPrincipal):
    if not principal.agent_token:
        raise HTTPException(403, '需要员工 Agent Token')
    if (
        principal.agent_token.tenant_id != principal.tenant_id
        or principal.user.tenant_id != principal.tenant_id
        or principal.agent_token.user_id != principal.user.id
    ):
        raise HTTPException(403, 'Agent Token 与当前租户或员工不匹配')
    return (
        select(AgentDelegationGrant)
        .join(AgentToken, AgentToken.id == AgentDelegationGrant.agent_token_id)
        .execution_options(populate_existing=True)
        .where(
            AgentToken.tenant_id == principal.tenant_id,
            AgentToken.user_id == principal.user.id,
            AgentToken.is_active.is_(True),
            or_(AgentToken.expires_at.is_(None), AgentToken.expires_at > _now()),
            AgentDelegationGrant.tenant_id == principal.tenant_id,
            AgentDelegationGrant.agent_token_id == principal.agent_token.id,
            AgentDelegationGrant.user_id == principal.user.id,
            AgentDelegationGrant.is_enabled.is_(True),
            AgentDelegationGrant.confirmed_in_web_at <= _now(),
            AgentDelegationGrant.revoked_at.is_(None),
            AgentDelegationGrant.require_passphrase.is_(False),
        )
    )


async def require_agent_delegation(
    db: AsyncSession,
    principal: AuthPrincipal,
    *,
    scope_key: str,
    action: str,
    target_type: str,
    drawer_id: uuid.UUID | None = None,
    target_id: uuid.UUID | None = None,
    carve_bytes: int | None = None,
) -> AgentDelegationGrant | None:
    """Enforce Web-confirmed AI Delegation Scope whenever request originates from an Agent Token."""
    if principal.auth_mode == AuthMode.WEB_SESSION.value and principal.agent_token is None:
        return None
    grant = (
        await db.execute(
            confirmed_grants(principal).where(AgentDelegationGrant.scope_key == scope_key)
        )
    ).scalar_one_or_none()
    if grant is None:
        await record_audit(
            db,
            action=action,
            target_type=target_type,
            actor_user_id=principal.user.id,
            auth_mode=principal.auth_mode,
            agent_token_id=principal.agent_token.id,
            target_id=target_id,
            drawer_id=drawer_id,
            result='denied_delegation',
            detail_json={'missing_scope': scope_key},
            ip_address=principal.ip_address,
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f'AI 授权未开放：请在 Web 端【AI 授权台】勾选并确认开放权限 `{scope_key}` 后再执行此操作。',
        )
    allowed_drawers = delegation_drawers(grant)
    if allowed_drawers is not None and (
        not allowed_drawers
        or (drawer_id is not None and drawer_id not in allowed_drawers)
        or (
            drawer_id is None
            and action not in {'drawer.list', 'kb.search', 'mcp.kb_search', 'events.stream'}
        )
    ):
        await record_audit(
            db,
            action=action,
            target_type=target_type,
            actor_user_id=principal.user.id,
            auth_mode=principal.auth_mode,
            agent_token_id=principal.agent_token.id,
            delegation_grant_id=grant.id,
            target_id=target_id,
            drawer_id=drawer_id,
            result='denied_delegation',
            detail_json={'reason': 'drawer_not_in_allowlist', 'scope': scope_key},
            ip_address=principal.ip_address,
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='AI 授权限定了抽屉白名单，目标抽屉不在您的 Web 授权范围内。',
        )
    max_carve = grant.constraint_json.get('max_carve_bytes')
    if (
        max_carve is not None
        and carve_bytes is not None
        and (type(max_carve) is not int or carve_bytes > max_carve)
    ):
        await record_audit(
            db,
            action=action,
            target_type=target_type,
            actor_user_id=principal.user.id,
            auth_mode=principal.auth_mode,
            agent_token_id=principal.agent_token.id,
            delegation_grant_id=grant.id,
            target_id=target_id,
            drawer_id=drawer_id,
            result='denied_delegation',
            detail_json={
                'reason': 'max_carve_bytes_exceeded',
                'scope': scope_key,
                'max_carve_bytes': max_carve,
                'requested_carve_bytes': carve_bytes,
            },
            ip_address=principal.ip_address,
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f'超出 Web 授权单次划拨上限（上限 {max_carve} 字节，请求 {carve_bytes} 字节）。',
        )
    return grant
