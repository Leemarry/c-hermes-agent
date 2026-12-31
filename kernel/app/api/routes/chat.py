"""Unified Web chat: built-in quick-ask (mount_id=None), mounted assistants and biz chat agents."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_web_session
from app.biz_registry.loader import all_biz_chat_agents, is_module_enabled_for_tenant
from app.core.redaction import redact_text
from app.db.session import get_db
from app.models.drawer import Drawer
from app.models.steward import (
    AgentAssignment,
    AgentPersona,
    StewardMount,
    WebChatMessage,
    WebChatSession,
)
from app.models.tenant import Tenant
from app.models.wiki_and_ai import AgentDelegationGrant, AgentToken, AiModelProvider
from app.services.admin_rbac_service import resolve_user_permissions
from app.services.ask_ai_service import answer_once, run_ask_turn, visible_history
from app.services.audit_service import record_audit
from app.services.permission_service import AuthPrincipal, delegation_drawers
from app.services.search_service import compute_user_acl_filters

router = APIRouter(prefix='/chat', tags=['Web Chat'])

BUILTIN_ASSISTANT_ID = 'builtin'
BUILTIN_ASSISTANT_NAME = '快问'


class ChatSessionCreate(BaseModel):
    drawer_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    all_accessible: bool = False
    mount_id: uuid.UUID | None = None
    module_agent_id: str | None = Field(default=None, max_length=128)
    title: str = Field(default='新问题', max_length=160)


class ChatMessageCreate(BaseModel):
    content: str = Field(..., min_length=1, max_length=4000)


class ChatSessionUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    archived: bool | None = None


def _stored_drawer_ids(session: WebChatSession) -> list[str]:
    raw = session.drawer_ids_json
    if not isinstance(raw, list):
        return []
    try:
        return list(dict.fromkeys(str(uuid.UUID(str(value))) for value in raw))
    except (TypeError, ValueError):
        return []


def _serialize_session(row: WebChatSession) -> dict:
    return {
        'id': str(row.id),
        'drawer_ids': _stored_drawer_ids(row),
        'title': row.title,
        'mount_id': str(row.mount_id) if row.mount_id else None,
        'module_agent_id': row.module_agent_id,
        'archived_at': row.archived_at,
        'created_at': row.created_at,
        'updated_at': row.updated_at,
    }


async def _default_text_provider(db: AsyncSession, tenant_id: uuid.UUID) -> AiModelProvider | None:
    return await db.scalar(
        select(AiModelProvider)
        .where(AiModelProvider.tenant_id == tenant_id, AiModelProvider.capability_slot == 'text_llm')
        .order_by(AiModelProvider.is_default.desc(), AiModelProvider.updated_at.desc(), AiModelProvider.id)
        .limit(1)
    )


def _mount_model_summary(mount: StewardMount, provider: AiModelProvider | None, default_provider: AiModelProvider | None) -> tuple[str | None, str]:
    override = mount.model_override_json if isinstance(mount.model_override_json, dict) else {}
    effective = provider if mount.model_provider_id is not None and provider is not None else None
    override_has_model = any(override.get(k) for k in ('base_url', 'model_id', 'api_protocol', 'api_key_encrypted', 'model_name'))
    if effective is not None:
        return str(override.get('model_name') or effective.display_name or effective.model_id), 'mount_provider'
    if override_has_model:
        prof = str(override.get('profile_name') or '').strip()
        mid = str(override.get('model_name') or override.get('model_id') or '自定义模型')
        return (f'{prof} · {mid}' if prof else mid), 'mount_override'
    if default_provider is not None:
        return str(default_provider.display_name or default_provider.model_id), 'tenant_default'
    return None, 'none'


def _persona_matches_mount(mount: StewardMount, persona: AgentPersona, user_id: uuid.UUID) -> bool:
    if mount.mount_scope == 'org_group':
        return persona.owner_scope == 'org_shared' and persona.owner_user_id is None
    return persona.owner_scope == 'user_personal' and persona.owner_user_id == user_id


@router.get('/assistants')
async def list_chat_assistants(
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    tenant = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id))
    if tenant is None or tenant.status != 'active':
        raise HTTPException(status_code=403, detail='租户已停用或不存在')
    is_super = principal.user.global_role == 'super_admin'
    permissions = set(await resolve_user_permissions(db, principal.user))
    default_provider = await _default_text_provider(db, principal.tenant_id)
    default_label = (default_provider.display_name or default_provider.model_id) if default_provider else None
    assistants: list[dict] = [{
        'id': BUILTIN_ASSISTANT_ID,
        'kind': 'builtin',
        'name': BUILTIN_ASSISTANT_NAME,
        'description': '内置默认助手：只读查询有权限的资料，零记忆、不借用个人密钥',
        'mount_id': None,
        'module_agent_id': None,
        'model_label': default_label,
        'model_source': 'tenant_default' if default_provider else 'none',
        'manageable': is_super,
    }]

    assigned_rows = await db.execute(
        select(AgentAssignment.mount_id, AgentAssignment.role).where(
            AgentAssignment.tenant_id == principal.tenant_id,
            AgentAssignment.user_id == principal.user.id,
        )
    )
    assignment_roles = {row.mount_id: row.role for row in assigned_rows}
    owner_or_assigned = StewardMount.owner_user_id == principal.user.id
    if assignment_roles:
        owner_or_assigned = or_(owner_or_assigned, StewardMount.id.in_(list(assignment_roles)))
    mount_rows = (await db.execute(
        select(StewardMount, AgentPersona)
        .join(AgentPersona, AgentPersona.id == StewardMount.persona_id)
        .where(
            StewardMount.tenant_id == principal.tenant_id,
            StewardMount.deleted_at.is_(None),
            StewardMount.status == 'active',
            AgentPersona.tenant_id == principal.tenant_id,
            AgentPersona.deleted_at.is_(None),
            AgentPersona.status == 'active',
            owner_or_assigned,
        )
        .order_by(StewardMount.name, StewardMount.id)
    )).all()
    provider_ids = {m.model_provider_id for m, _ in mount_rows if m.model_provider_id is not None}
    providers = (
        {
            row.id: row
            for row in (await db.execute(
                select(AiModelProvider).where(AiModelProvider.tenant_id == principal.tenant_id, AiModelProvider.id.in_(provider_ids))
            )).scalars().all()
        }
        if provider_ids else {}
    )
    for mount, persona in mount_rows:
        if not _persona_matches_mount(mount, persona, principal.user.id):
            continue
        label, source = _mount_model_summary(mount, providers.get(mount.model_provider_id), default_provider)
        manageable = is_super or mount.owner_user_id == principal.user.id or assignment_roles.get(mount.id) in ('owner', 'admin')
        prompt_excerpt = redact_text((persona.system_prompt or '').strip())[:80]
        assistants.append({
            'id': f'mount:{mount.id}',
            'kind': 'mount',
            'name': mount.name,
            'description': prompt_excerpt or '挂载助手 · 只读查询已授权知识库',
            'mount_id': str(mount.id),
            'module_agent_id': None,
            'mount_scope': mount.mount_scope,
            'runtime_type': mount.runtime_type,
            'model_label': label,
            'model_source': source,
            'manageable': manageable,
        })

    for mod, spec in all_biz_chat_agents():
        if not is_module_enabled_for_tenant(tenant, mod.id):
            continue
        if not is_super and spec.required_permission not in permissions:
            continue
        assistants.append({
            'id': f'biz:{mod.id}:{spec.id}',
            'kind': 'biz',
            'name': spec.name,
            'description': spec.description,
            'mount_id': None,
            'module_agent_id': f'{mod.id}:{spec.id}',
            'module_id': mod.id,
            'model_label': default_label,
            'model_source': 'tenant_default' if default_provider else 'none',
            'manageable': False,
        })
    return {'assistants': assistants}


async def _load_chat_mount(db: AsyncSession, principal: AuthPrincipal, mount_id: uuid.UUID) -> tuple[StewardMount, AgentPersona]:
    mount = await db.scalar(
        select(StewardMount)
        .where(StewardMount.id == mount_id, StewardMount.tenant_id == principal.tenant_id, StewardMount.deleted_at.is_(None))
        .execution_options(populate_existing=True)
    )
    if mount is None:
        raise HTTPException(status_code=404, detail='助手不存在')
    if mount.status != 'active':
        raise HTTPException(status_code=403, detail='助手已停用，无法在对话中使用')
    assignment_id = await db.scalar(
        select(AgentAssignment.id).where(
            AgentAssignment.tenant_id == principal.tenant_id,
            AgentAssignment.mount_id == mount.id,
            AgentAssignment.user_id == principal.user.id,
        )
    )
    if mount.owner_user_id != principal.user.id and assignment_id is None:
        raise HTTPException(status_code=403, detail='该助手未分配给当前用户')
    persona = await db.scalar(
        select(AgentPersona)
        .where(AgentPersona.tenant_id == principal.tenant_id, AgentPersona.id == mount.persona_id, AgentPersona.deleted_at.is_(None))
        .execution_options(populate_existing=True)
    )
    if persona is None or persona.status != 'active':
        raise HTTPException(status_code=403, detail='助手角色已停用')
    if not _persona_matches_mount(mount, persona, principal.user.id):
        raise HTTPException(status_code=403, detail='助手与角色归属不匹配')
    return mount, persona


async def _require_mount_read_grant(db: AsyncSession, principal: AuthPrincipal, mount: StewardMount) -> tuple[AgentToken, AgentDelegationGrant]:
    now = datetime.now(timezone.utc)
    allowed_scopes = mount.allowed_scopes_json if isinstance(mount.allowed_scopes_json, list) else []
    if 'file:read' not in allowed_scopes:
        raise HTTPException(status_code=403, detail='该助手未开放知识库只读权限（file:read）')
    token_stmt = select(AgentToken).where(
        AgentToken.id == mount.service_agent_token_id,
        AgentToken.tenant_id == principal.tenant_id,
        AgentToken.is_active.is_(True),
        or_(AgentToken.expires_at.is_(None), AgentToken.expires_at > now),
    )
    if mount.mount_scope != 'org_group':
        token_stmt = token_stmt.where(AgentToken.user_id == principal.user.id)
    token = await db.scalar(token_stmt.execution_options(populate_existing=True))
    if token is None:
        raise HTTPException(status_code=403, detail='助手凭证已吊销或不属于当前用户')
    grant = await db.scalar(
        select(AgentDelegationGrant)
        .where(
            AgentDelegationGrant.tenant_id == principal.tenant_id,
            AgentDelegationGrant.agent_token_id == token.id,
            AgentDelegationGrant.user_id == token.user_id,
            AgentDelegationGrant.scope_key == 'file:read',
            AgentDelegationGrant.is_enabled.is_(True),
            AgentDelegationGrant.confirmed_in_web_at <= now,
            AgentDelegationGrant.revoked_at.is_(None),
            AgentDelegationGrant.require_passphrase.is_(False),
        )
        .execution_options(populate_existing=True)
    )
    if grant is None:
        raise HTTPException(status_code=403, detail='缺少 Web 端确认的知识库读取授权（file:read），请先在【AI 授权台】勾选并确认')
    return token, grant


async def _require_biz_agent(db: AsyncSession, principal: AuthPrincipal, module_agent_id: str):
    found = next(((m, s) for m, s in all_biz_chat_agents() if f'{m.id}:{s.id}' == module_agent_id), None)
    if found is None:
        raise HTTPException(status_code=404, detail='业务 Agent 不存在')
    mod, spec = found
    tenant = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id))
    if not is_module_enabled_for_tenant(tenant, mod.id):
        raise HTTPException(status_code=404, detail='业务模块未开通')
    if principal.user.global_role != 'super_admin':
        if spec.required_permission not in set(await resolve_user_permissions(db, principal.user)):
            raise HTTPException(status_code=403, detail='缺少该业务 Agent 所需权限')
    return mod, spec


async def _resolve_all_accessible_drawers(db: AsyncSession, principal: AuthPrincipal, *, exclude_personal: bool = False) -> list[str]:
    acl = await compute_user_acl_filters(db, principal.user)
    if not acl:
        return []
    stmt = (
        select(Drawer.id)
        .where(Drawer.tenant_id == principal.tenant_id, Drawer.status == 'active', Drawer.id.in_(list(acl)))
        .order_by(Drawer.created_at.asc(), Drawer.id.asc())
        .limit(20)
    )
    if exclude_personal:
        stmt = stmt.where(Drawer.drawer_type != 'personal')
    return [str(value) for value in (await db.execute(stmt)).scalars().all()]


@router.get('/sessions')
async def list_chat_sessions(
    drawer_id: uuid.UUID | None = Query(default=None),
    include_archived: bool = Query(default=False),
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(WebChatSession).where(
        WebChatSession.tenant_id == principal.tenant_id,
        WebChatSession.user_id == principal.user.id,
    )
    if not include_archived:
        stmt = stmt.where(WebChatSession.archived_at.is_(None))
    if drawer_id is not None:
        stmt = stmt.where(WebChatSession.drawer_ids_json.contains([str(drawer_id)]))
    rows = (await db.execute(stmt.order_by(WebChatSession.updated_at.desc()).limit(60))).scalars().all()
    return [_serialize_session(row) for row in rows]


@router.post('/sessions', status_code=status.HTTP_201_CREATED)
async def create_chat_session(
    body: ChatSessionCreate,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    if body.mount_id is not None and body.module_agent_id:
        raise HTTPException(status_code=422, detail='不能同时选择挂载助手与业务 Agent')
    mount = (await _load_chat_mount(db, principal, body.mount_id))[0] if body.mount_id is not None else None
    if body.module_agent_id:
        await _require_biz_agent(db, principal, body.module_agent_id)
    is_org_shared_mount = mount is not None and mount.mount_scope == 'org_group'

    if body.all_accessible:
        drawer_ids = await _resolve_all_accessible_drawers(db, principal, exclude_personal=is_org_shared_mount)
        if not drawer_ids:
            raise HTTPException(status_code=403, detail='当前没有可访问的知识范围')
    else:
        if not body.drawer_ids:
            raise HTTPException(status_code=422, detail='请至少选择一个知识库范围')
        drawer_ids = list(dict.fromkeys(str(value) for value in body.drawer_ids))
        acl = await compute_user_acl_filters(
            db, principal.user, allowed_drawer_ids={uuid.UUID(value) for value in drawer_ids},
        )
        if len(acl) != len(drawer_ids):
            raise HTTPException(status_code=403, detail='所选知识范围已不可访问')
        if is_org_shared_mount and any(item.drawer.drawer_type == 'personal' for item in acl.values()):
            raise HTTPException(status_code=403, detail='隐私红线：公司共享助手不可绑定个人私有文件柜')

    session = WebChatSession(
        tenant_id=principal.tenant_id,
        user_id=principal.user.id,
        drawer_ids_json=drawer_ids,
        mount_id=body.mount_id,
        module_agent_id=body.module_agent_id,
        title=(body.title.strip() or '新问题')[:160],
    )
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return _serialize_session(session)


async def _get_session(db: AsyncSession, principal: AuthPrincipal, session_id: uuid.UUID) -> WebChatSession:
    session = await db.scalar(
        select(WebChatSession).where(
            WebChatSession.id == session_id,
            WebChatSession.tenant_id == principal.tenant_id,
            WebChatSession.user_id == principal.user.id,
        )
    )
    if session is None:
        raise HTTPException(status_code=404, detail='对话不存在')
    return session


@router.get('/sessions/{session_id}/messages')
async def list_chat_messages(
    session_id: uuid.UUID,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    session = await _get_session(db, principal, session_id)
    rows = (
        await db.execute(
            select(WebChatMessage)
            .where(WebChatMessage.tenant_id == principal.tenant_id, WebChatMessage.session_id == session.id)
            .order_by(WebChatMessage.created_at.asc())
            .limit(200)
        )
    ).scalars().all()
    rows = await visible_history(db, principal.user, _stored_drawer_ids(session), rows)
    return [
        {
            'id': str(m.id),
            'role': m.role,
            'content': m.content,
            'citations': m.citations_json or [],
            'tool_calls': m.tool_calls_json or [],
            'status': m.status,
            'model_label': m.model_label,
            'created_at': m.created_at,
        }
        for m in rows
    ]


async def _record_mount_denied(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    ip_address: str,
    session_id: uuid.UUID,
    mount_id: uuid.UUID | None,
    reason: str,
    token_id: uuid.UUID | None = None,
    grant_id: uuid.UUID | None = None,
) -> None:
    await record_audit(
        db,
        action='web_chat.turn',
        target_type='web_chat_session',
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        auth_mode='web_session',
        agent_token_id=token_id,
        delegation_grant_id=grant_id,
        target_id=session_id,
        result='denied_delegation',
        detail_json={'reason': reason, 'mount_id': str(mount_id) if mount_id else None},
        ip_address=ip_address,
    )
    await db.commit()


@router.post('/sessions/{session_id}/messages')
async def send_chat_message(
    session_id: uuid.UUID,
    body: ChatMessageCreate,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    session = await _get_session(db, principal, session_id)
    prompt_text = body.content.strip()
    if not prompt_text:
        raise HTTPException(status_code=422, detail='消息内容不能为空')

    drawer_ids = _stored_drawer_ids(session)
    actor_user_id = principal.user.id
    tenant_id = principal.tenant_id
    ip_address = principal.ip_address
    session_pk = session.id
    session_mount_id = session.mount_id
    mount: StewardMount | None = None
    persona: AgentPersona | None = None
    grant: AgentDelegationGrant | None = None
    token: AgentToken | None = None
    acl: dict | None = None
    biz_mod_spec = None

    if session_mount_id is not None:
        try:
            mount, persona = await _load_chat_mount(db, principal, session_mount_id)
            token, grant = await _require_mount_read_grant(db, principal, mount)
            allowed = delegation_drawers(grant)
            requested = {uuid.UUID(value) for value in drawer_ids}
            if allowed is not None and (not requested or not requested.issubset(allowed)):
                raise HTTPException(status_code=403, detail='Web 授权限定的知识库范围不包含当前对话范围')
            acl = await compute_user_acl_filters(db, principal.user, allowed_drawer_ids=requested) if requested else {}
            if len(acl) != len(requested):
                raise HTTPException(status_code=403, detail='所选知识范围已不可访问')
            if mount.mount_scope == 'org_group' and any(item.drawer.drawer_type == 'personal' for item in acl.values()):
                raise HTTPException(status_code=403, detail='隐私红线：公司共享助手不可访问个人私有文件柜')
        except HTTPException as exc:
            token_id = token.id if token is not None else (mount.service_agent_token_id if mount is not None else None)
            grant_id = grant.id if grant is not None else None
            await db.rollback()
            await _record_mount_denied(
                db, tenant_id=tenant_id, actor_user_id=actor_user_id, ip_address=ip_address,
                session_id=session_pk, mount_id=session_mount_id, reason=str(exc.detail),
                token_id=token_id, grant_id=grant_id,
            )
            raise
    elif session.module_agent_id:
        biz_mod_spec = await _require_biz_agent(db, principal, session.module_agent_id)

    user_msg = WebChatMessage(
        tenant_id=principal.tenant_id, session_id=session.id, role='user', content=prompt_text,
    )
    db.add(user_msg)
    if session.title in ('新问题', '新对话'):
        session.title = prompt_text[:28]
    session.archived_at = None
    session.updated_at = datetime.now(timezone.utc)
    await db.flush()

    detail: dict = {'drawer_ids': drawer_ids}
    if session.mount_id is not None:
        assert mount is not None and persona is not None and grant is not None and token is not None
        turn = await answer_once(
            db, user=principal.user, acl=acl or {}, prompt=prompt_text,
            mount=mount, grant=grant, system_prompt=(persona.system_prompt or '').strip() or None,
        )
        detail['mount_id'] = str(mount.id)
    elif biz_mod_spec is not None:
        mod, spec = biz_mod_spec
        biz_prompt = spec.description
        if spec.prompt_path is not None:
            try:
                biz_prompt = spec.prompt_path.read_text(encoding='utf-8')[:2000]
            except OSError:
                biz_prompt = spec.description
        turn = await run_ask_turn(db, user=principal.user, drawer_ids=drawer_ids, prompt=prompt_text, system_prompt=biz_prompt)
        detail.update(module_agent_id=session.module_agent_id, biz_module_id=mod.id)
    else:
        turn = await run_ask_turn(db, user=principal.user, drawer_ids=drawer_ids, prompt=prompt_text)

    detail.update(model_label=turn['model_label'], status=turn['status'], citations_count=len(turn['citations']))
    audit_entry = await record_audit(
        db,
        action='web_chat.turn',
        target_type='web_chat_session',
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        auth_mode='web_session',
        agent_token_id=token.id if token is not None else None,
        delegation_grant_id=grant.id if grant is not None else None,
        target_id=session.id,
        result='denied_scope' if turn['status'] == 'denied_consent' else 'success',
        detail_json=detail,
        ip_address=principal.ip_address,
    )
    assistant_msg = WebChatMessage(
        tenant_id=principal.tenant_id,
        session_id=session.id,
        role='assistant',
        content=turn['content'],
        citations_json=turn['citations'],
        tool_calls_json=turn['tool_calls'],
        status=turn['status'],
        model_label=turn['model_label'],
        audit_log_id=audit_entry.id,
    )
    db.add(assistant_msg)
    await db.commit()
    return {
        'session_title': session.title,
        'user_message': {
            'id': str(user_msg.id), 'role': 'user', 'content': user_msg.content,
            'citations': [], 'tool_calls': [], 'created_at': user_msg.created_at,
        },
        'assistant_message': {
            'id': str(assistant_msg.id), 'role': 'assistant', 'content': assistant_msg.content,
            'citations': assistant_msg.citations_json, 'tool_calls': assistant_msg.tool_calls_json,
            'status': assistant_msg.status, 'model_label': assistant_msg.model_label,
            'created_at': assistant_msg.created_at,
        },
        'model_label': turn['model_label'],
        'status': turn['status'],
    }


@router.patch('/sessions/{session_id}')
async def update_chat_session(
    session_id: uuid.UUID,
    body: ChatSessionUpdate,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    session = await _get_session(db, principal, session_id)
    if body.title is not None:
        next_title = body.title.strip()
        if not next_title:
            raise HTTPException(status_code=422, detail='会话名称不能为空')
        session.title = next_title[:160]
    if body.archived is not None:
        session.archived_at = datetime.now(timezone.utc) if body.archived else None
    session.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(session)
    return _serialize_session(session)


@router.delete('/sessions/{session_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_chat_session(
    session_id: uuid.UUID,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    session = await db.scalar(
        select(WebChatSession).where(
            WebChatSession.id == session_id,
            WebChatSession.tenant_id == principal.tenant_id,
            WebChatSession.user_id == principal.user.id,
        )
    )
    if session is not None:
        await db.delete(session)
        await db.commit()
