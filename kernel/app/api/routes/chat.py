"""Unified Web chat: built-in quick-ask (mount_id=None), mounted assistants and biz chat agents."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import require_web_session
from app.biz_registry.loader import all_biz_chat_agents, is_module_enabled_for_tenant
from app.core.auth_modes import AuthMode
from app.core.redaction import redact_text
from app.db.session import get_db
from app.models.drawer import Drawer
from app.models.steward import AgentAssignment, AgentPersona, StewardMount, WebChatMessage, WebChatSession
from app.models.tenant import Tenant
from app.models.wiki_and_ai import AgentToken, AiModelProvider
from app.services.admin_rbac_service import resolve_user_permissions
from app.services.ask_ai_service import (
    AUTO_COMPACT_RATIO,
    AUTO_COMPACT_UNCOMPACTED_MSGS,
    RECENT_HISTORY_MAX_TURNS,
    answer_once,
    compact_session_context,
    compute_context_usage,
    load_uncompacted_visible_messages,
    run_ask_turn,
    serialize_session_context_usage,
    visible_history,
)
from app.services.audit_service import record_audit
from app.services.chat_title_service import PLACEHOLDER_TITLES, fallback_session_title, generate_session_title
from app.services.permission_service import AuthPrincipal
from app.services.search_service import compute_user_acl_filters

router = APIRouter(prefix='/chat', tags=['Web Chat'])
BUILTIN_ASSISTANT_ID, BUILTIN_ASSISTANT_NAME = 'builtin', '快问'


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


class ChatCompactRequest(BaseModel):
    focus: str = Field(default='', max_length=300)


class ChatArtifactSaveRequest(BaseModel):
    drawer_id: uuid.UUID
    filename: str = Field(..., min_length=1, max_length=180)
    content: str = Field(..., min_length=1, max_length=2_000_000)
    mime_type: str = Field(default='text/markdown', max_length=120)
    collection_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None
    message_id: uuid.UUID | None = None


def _stored_drawer_ids(session: WebChatSession) -> list[str]:
    if not isinstance(session.drawer_ids_json, list):
        return []
    try:
        return list(dict.fromkeys(str(uuid.UUID(str(v))) for v in session.drawer_ids_json))
    except (TypeError, ValueError):
        return []


def _serialize_session(row: WebChatSession, assistant: dict | None = None, *, context_usage: dict | None = None) -> dict:
    data = {
        'id': str(row.id),
        'drawer_ids': _stored_drawer_ids(row),
        'title': row.title,
        'mount_id': str(row.mount_id) if row.mount_id else None,
        'module_agent_id': row.module_agent_id,
        'archived_at': row.archived_at,
        'created_at': row.created_at,
        'updated_at': row.updated_at,
        'context_usage': context_usage if context_usage is not None else serialize_session_context_usage(row),
    }
    if assistant is not None:
        data['assistant'] = assistant
    return data


def _fallback_assistant(session: WebChatSession) -> dict:
    if session.mount_id is not None:
        return {'kind': 'mount', 'name': '我的助手'}
    if session.module_agent_id:
        return {'kind': 'biz', 'name': '业务 Agent'}
    return {'kind': 'builtin', 'name': BUILTIN_ASSISTANT_NAME}


async def _assistant_meta_map(db: AsyncSession, tenant_id: uuid.UUID, sessions: list[WebChatSession]) -> dict[uuid.UUID, dict]:
    """为每个会话解析所属助手标签：快问 / 我的助手（挂载名）/ 业务 Agent（业务名）。"""
    mount_ids = {s.mount_id for s in sessions if s.mount_id is not None}
    mount_names: dict = {}
    if mount_ids:
        rows = (await db.execute(select(StewardMount.id, StewardMount.name).where(StewardMount.tenant_id == tenant_id, StewardMount.id.in_(mount_ids)))).all()
        mount_names = {mid: name for mid, name in rows}
    biz_names = {f'{mod.id}:{spec.id}': spec.name for mod, spec in all_biz_chat_agents()}
    out: dict[uuid.UUID, dict] = {}
    for session in sessions:
        if session.mount_id is not None:
            out[session.id] = {'kind': 'mount', 'name': mount_names.get(session.mount_id) or '我的助手'}
        elif session.module_agent_id:
            out[session.id] = {'kind': 'biz', 'name': biz_names.get(session.module_agent_id) or '业务 Agent'}
        else:
            out[session.id] = {'kind': 'builtin', 'name': BUILTIN_ASSISTANT_NAME}
    return out


def _snippet_around(text: str, keyword: str, width: int = 80) -> str:
    clean = ' '.join((text or '').split())
    if not clean:
        return ''
    idx = clean.casefold().find(keyword.casefold())
    if idx < 0:
        return clean[:width]
    start = max(0, idx - 24)
    end = min(len(clean), start + width)
    return ('…' if start > 0 else '') + clean[start:end] + ('…' if end < len(clean) else '')


async def _default_text_provider(db: AsyncSession, tenant_id: uuid.UUID) -> AiModelProvider | None:
    return await db.scalar(select(AiModelProvider).where(AiModelProvider.tenant_id == tenant_id, AiModelProvider.capability_slot == 'text_llm').order_by(AiModelProvider.is_default.desc(), AiModelProvider.updated_at.desc(), AiModelProvider.id).limit(1))


def _mount_model_summary(mount: StewardMount, provider: AiModelProvider | None, default_provider: AiModelProvider | None) -> tuple[str | None, str]:
    override = mount.model_override_json if isinstance(mount.model_override_json, dict) else {}
    if mount.model_provider_id is not None and provider is not None:
        return str(override.get('model_name') or provider.display_name or provider.model_id), 'mount_provider'
    if any(override.get(k) for k in ('base_url', 'model_id', 'api_protocol', 'api_key_encrypted', 'model_name')):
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


def _has_personal_drawer(acl: dict) -> bool:
    return any(item.drawer.drawer_type == 'personal' for item in acl.values())


@router.get('/assistants')
async def list_chat_assistants(principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    tenant = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id))
    if tenant is None or tenant.status != 'active':
        raise HTTPException(status_code=403, detail='租户已停用或不存在')
    is_super = principal.user.global_role == 'super_admin'
    permissions = set(await resolve_user_permissions(db, principal.user))
    default_provider = await _default_text_provider(db, principal.tenant_id)
    default_label = (default_provider.display_name or default_provider.model_id) if default_provider else None
    default_source = 'tenant_default' if default_provider else 'none'
    assistants: list[dict] = [{'id': BUILTIN_ASSISTANT_ID, 'kind': 'builtin', 'name': BUILTIN_ASSISTANT_NAME, 'description': '内置默认助手：只读查询有权限的资料，零记忆、不借用个人密钥', 'mount_id': None, 'module_agent_id': None, 'model_label': default_label, 'model_source': default_source, 'manageable': is_super}]
    assignment_roles = {row.mount_id: row.role for row in await db.execute(select(AgentAssignment.mount_id, AgentAssignment.role).where(AgentAssignment.tenant_id == principal.tenant_id, AgentAssignment.user_id == principal.user.id))}
    owner_or_assigned = or_(StewardMount.owner_user_id == principal.user.id, StewardMount.id.in_(list(assignment_roles))) if assignment_roles else (StewardMount.owner_user_id == principal.user.id)
    mount_rows = (await db.execute(select(StewardMount, AgentPersona).join(AgentPersona, AgentPersona.id == StewardMount.persona_id).where(StewardMount.tenant_id == principal.tenant_id, StewardMount.deleted_at.is_(None), StewardMount.status == 'active', AgentPersona.tenant_id == principal.tenant_id, AgentPersona.deleted_at.is_(None), AgentPersona.status == 'active', owner_or_assigned).order_by(StewardMount.name, StewardMount.id))).all()
    provider_ids = {m.model_provider_id for m, _ in mount_rows if m.model_provider_id is not None}
    providers = {r.id: r for r in (await db.execute(select(AiModelProvider).where(AiModelProvider.tenant_id == principal.tenant_id, AiModelProvider.id.in_(provider_ids)))).scalars().all()} if provider_ids else {}
    for mount, persona in mount_rows:
        if not _persona_matches_mount(mount, persona, principal.user.id):
            continue
        label, source = _mount_model_summary(mount, providers.get(mount.model_provider_id), default_provider)
        assistants.append({'id': f'mount:{mount.id}', 'kind': 'mount', 'name': mount.name, 'description': redact_text((persona.system_prompt or '').strip())[:80] or '挂载助手 · 只读查询已授权知识库', 'mount_id': str(mount.id), 'module_agent_id': None, 'mount_scope': mount.mount_scope, 'runtime_type': mount.runtime_type, 'model_label': label, 'model_source': source, 'manageable': is_super or mount.owner_user_id == principal.user.id or assignment_roles.get(mount.id) in ('owner', 'admin')})
    for mod, spec in all_biz_chat_agents():
        if is_module_enabled_for_tenant(tenant, mod.id) and (is_super or spec.required_permission in permissions):
            assistants.append({'id': f'biz:{mod.id}:{spec.id}', 'kind': 'biz', 'name': spec.name, 'description': spec.description, 'mount_id': None, 'module_agent_id': f'{mod.id}:{spec.id}', 'module_id': mod.id, 'model_label': default_label, 'model_source': default_source, 'manageable': False})
    return {'assistants': assistants}


async def _load_chat_mount(db: AsyncSession, principal: AuthPrincipal, mount_id: uuid.UUID) -> tuple[StewardMount, AgentPersona]:
    mount = await db.scalar(select(StewardMount).where(StewardMount.id == mount_id, StewardMount.tenant_id == principal.tenant_id, StewardMount.deleted_at.is_(None)).execution_options(populate_existing=True))
    if mount is None:
        raise HTTPException(status_code=404, detail='助手不存在')
    if mount.status != 'active':
        raise HTTPException(status_code=403, detail='助手已停用，无法在对话中使用')
    if mount.owner_user_id != principal.user.id and await db.scalar(select(AgentAssignment.id).where(AgentAssignment.tenant_id == principal.tenant_id, AgentAssignment.mount_id == mount.id, AgentAssignment.user_id == principal.user.id)) is None:
        raise HTTPException(status_code=403, detail='该助手未分配给当前用户')
    persona = await db.scalar(select(AgentPersona).where(AgentPersona.tenant_id == principal.tenant_id, AgentPersona.id == mount.persona_id, AgentPersona.deleted_at.is_(None)).execution_options(populate_existing=True))
    if persona is None or persona.status != 'active':
        raise HTTPException(status_code=403, detail='助手角色已停用')
    if not _persona_matches_mount(mount, persona, principal.user.id):
        raise HTTPException(status_code=403, detail='助手与角色归属不匹配')
    return mount, persona


def _ensure_mount_read_scope(mount: StewardMount) -> None:
    if 'file:read' not in (mount.allowed_scopes_json if isinstance(mount.allowed_scopes_json, list) else []):
        raise HTTPException(status_code=403, detail='该助手未开放知识库只读权限（file:read）')


async def _require_biz_agent(db: AsyncSession, principal: AuthPrincipal, module_agent_id: str):
    found = next(((m, s) for m, s in all_biz_chat_agents() if f'{m.id}:{s.id}' == module_agent_id), None)
    if found is None:
        raise HTTPException(status_code=404, detail='业务 Agent 不存在')
    mod, spec = found
    tenant = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id))
    if not is_module_enabled_for_tenant(tenant, mod.id):
        raise HTTPException(status_code=404, detail='业务模块未开通')
    if principal.user.global_role != 'super_admin' and spec.required_permission not in set(await resolve_user_permissions(db, principal.user)):
        raise HTTPException(status_code=403, detail='缺少该业务 Agent 所需权限')
    return mod, spec


async def _resolve_all_accessible_drawers(db: AsyncSession, principal: AuthPrincipal, *, exclude_personal: bool = False) -> list[str]:
    acl = await compute_user_acl_filters(db, principal.user)
    if not acl:
        return []
    stmt = select(Drawer.id).where(Drawer.tenant_id == principal.tenant_id, Drawer.status == 'active', Drawer.id.in_(list(acl))).order_by(Drawer.created_at.asc(), Drawer.id.asc()).limit(20)
    if exclude_personal:
        stmt = stmt.where(Drawer.drawer_type != 'personal')
    return [str(v) for v in (await db.execute(stmt)).scalars().all()]


@router.get('/sessions')
async def list_chat_sessions(drawer_id: uuid.UUID | None = Query(default=None), include_archived: bool = Query(default=False), principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    stmt = select(WebChatSession).where(WebChatSession.tenant_id == principal.tenant_id, WebChatSession.user_id == principal.user.id)
    if not include_archived:
        stmt = stmt.where(WebChatSession.archived_at.is_(None))
    if drawer_id is not None:
        stmt = stmt.where(
            WebChatSession.drawer_ids_json.contains([str(drawer_id)]),
            func.jsonb_array_length(WebChatSession.drawer_ids_json) == 1,
        )
    rows = (await db.execute(stmt.order_by(WebChatSession.updated_at.desc()).limit(60))).scalars().all()
    meta = await _assistant_meta_map(db, principal.tenant_id, list(rows))
    return [_serialize_session(r, meta.get(r.id)) for r in rows]


@router.get('/sessions/recent')
async def list_recent_chat_sessions(limit: int = Query(default=10, ge=1, le=20), principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    """聊天记录悬浮面板的「最近聊天」记忆：按最近使用倒序返回，附最后一条当前可见消息摘要与所属助手标签。"""
    sessions = (await db.execute(
        select(WebChatSession).where(
            WebChatSession.tenant_id == principal.tenant_id,
            WebChatSession.user_id == principal.user.id,
            WebChatSession.archived_at.is_(None),
        ).order_by(WebChatSession.updated_at.desc()).limit(limit)
    )).scalars().all()
    meta = await _assistant_meta_map(db, principal.tenant_id, list(sessions))
    recent = []
    for session in sessions:
        rows = (await db.execute(
            select(WebChatMessage).where(
                WebChatMessage.tenant_id == principal.tenant_id,
                WebChatMessage.session_id == session.id,
            ).order_by(WebChatMessage.created_at.desc()).limit(6)
        )).scalars().all()
        visible = await visible_history(db, principal.user, _stored_drawer_ids(session), list(rows))
        preview = next((" ".join((m.content or "").split())[:80] for m in visible if (m.content or "").strip()), "")
        if not preview:
            continue
        item = _serialize_session(session, meta.get(session.id))
        item["preview"] = preview
        recent.append(item)
    return recent


@router.get('/sessions/search')
async def search_chat_sessions(q: str = Query(default='', max_length=80), limit: int = Query(default=10, ge=1, le=20), principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    """按标题或当前可见消息内容搜索本人会话（跨快问 / 我的助手 / 业务 Agent），隐私空间内容先经 visible_history 过滤。"""
    keyword = q.strip()
    if not keyword:
        return []
    sessions = (await db.execute(
        select(WebChatSession).where(
            WebChatSession.tenant_id == principal.tenant_id,
            WebChatSession.user_id == principal.user.id,
            WebChatSession.archived_at.is_(None),
        ).order_by(WebChatSession.updated_at.desc()).limit(60)
    )).scalars().all()
    meta = await _assistant_meta_map(db, principal.tenant_id, list(sessions))
    needle = keyword.casefold()
    results = []
    for session in sessions:
        title_hit = needle in (session.title or '').casefold()
        rows = (await db.execute(
            select(WebChatMessage).where(
                WebChatMessage.tenant_id == principal.tenant_id,
                WebChatMessage.session_id == session.id,
            ).order_by(WebChatMessage.created_at.desc()).limit(200)
        )).scalars().all()
        visible = await visible_history(db, principal.user, _stored_drawer_ids(session), list(rows))
        matched = next((m for m in visible if needle in (m.content or '').casefold()), None)
        if not title_hit and matched is None:
            continue
        preview = _snippet_around(matched.content if matched is not None else next((m.content for m in visible if (m.content or '').strip()), ""), keyword)
        item = _serialize_session(session, meta.get(session.id))
        item['preview'] = preview
        results.append(item)
        if len(results) >= limit:
            break
    return results


@router.post('/sessions', status_code=status.HTTP_201_CREATED)
async def create_chat_session(body: ChatSessionCreate, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    if body.mount_id is not None and body.module_agent_id:
        raise HTTPException(status_code=422, detail='不能同时选择挂载助手与业务 Agent')
    mount = (await _load_chat_mount(db, principal, body.mount_id))[0] if body.mount_id is not None else None
    if body.module_agent_id:
        await _require_biz_agent(db, principal, body.module_agent_id)
    is_org_shared = mount is not None and mount.mount_scope == 'org_group'
    if body.all_accessible:
        drawer_ids = await _resolve_all_accessible_drawers(db, principal, exclude_personal=is_org_shared)
        if not drawer_ids:
            raise HTTPException(status_code=403, detail='当前没有可访问的知识范围')
    else:
        if not body.drawer_ids:
            raise HTTPException(status_code=422, detail='请至少选择一个知识库范围')
        drawer_ids = list(dict.fromkeys(str(v) for v in body.drawer_ids))
        acl = await compute_user_acl_filters(db, principal.user, allowed_drawer_ids={uuid.UUID(v) for v in drawer_ids})
        if len(acl) != len(drawer_ids):
            raise HTTPException(status_code=403, detail='所选知识范围已不可访问')
        if is_org_shared and _has_personal_drawer(acl):
            raise HTTPException(status_code=403, detail='隐私红线：公司共享助手不可绑定个人私有文件柜')
    session = WebChatSession(tenant_id=principal.tenant_id, user_id=principal.user.id, drawer_ids_json=drawer_ids, mount_id=body.mount_id, module_agent_id=body.module_agent_id, title=(body.title.strip() or '新问题')[:160])
    db.add(session)
    await db.commit()
    await db.refresh(session)
    meta = await _assistant_meta_map(db, principal.tenant_id, [session])
    return _serialize_session(session, meta.get(session.id))


async def _get_session(db: AsyncSession, principal: AuthPrincipal, session_id: uuid.UUID) -> WebChatSession:
    session = await db.scalar(select(WebChatSession).where(WebChatSession.id == session_id, WebChatSession.tenant_id == principal.tenant_id, WebChatSession.user_id == principal.user.id))
    if session is None:
        raise HTTPException(status_code=404, detail='对话不存在')
    return session


@router.get('/sessions/{session_id}/messages')
async def list_chat_messages(session_id: uuid.UUID, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    session = await _get_session(db, principal, session_id)
    rows = (await db.execute(select(WebChatMessage).where(WebChatMessage.tenant_id == principal.tenant_id, WebChatMessage.session_id == session.id).order_by(WebChatMessage.created_at.asc()).limit(200))).scalars().all()
    rows = await visible_history(db, principal.user, _stored_drawer_ids(session), rows)
    return [{'id': str(m.id), 'role': m.role, 'content': m.content, 'citations': m.citations_json or [], 'tool_calls': m.tool_calls_json or [], 'status': m.status, 'model_label': m.model_label, 'created_at': m.created_at} for m in rows]


async def _record_mount_denied(db: AsyncSession, *, tenant_id: uuid.UUID, actor_user_id: uuid.UUID, ip_address: str, session_id: uuid.UUID, mount_id: uuid.UUID | None, reason: str) -> None:
    await record_audit(db, action='web_chat.turn', target_type='web_chat_session', tenant_id=tenant_id, actor_user_id=actor_user_id, auth_mode=AuthMode.WEB_SESSION.value, target_id=session_id, result='denied_scope', detail_json={'reason': reason, 'mount_id': str(mount_id) if mount_id else None}, ip_address=ip_address)
    await db.commit()


@router.post('/sessions/{session_id}/messages')
async def send_chat_message(session_id: uuid.UUID, body: ChatMessageCreate, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    session = await _get_session(db, principal, session_id)
    prompt_text = body.content.strip()
    if not prompt_text:
        raise HTTPException(status_code=422, detail='消息内容不能为空')
    drawer_ids = _stored_drawer_ids(session)
    actor_user_id, tenant_id, ip_address, session_pk, session_mount_id = principal.user.id, principal.tenant_id, principal.ip_address, session.id, session.mount_id
    mount = persona = acl = biz_mod_spec = None
    if session_mount_id is not None:
        try:
            mount, persona = await _load_chat_mount(db, principal, session_mount_id)
            _ensure_mount_read_scope(mount)
            requested = {uuid.UUID(v) for v in drawer_ids}
            acl = await compute_user_acl_filters(db, principal.user, allowed_drawer_ids=requested) if requested else {}
            if len(acl) != len(requested):
                raise HTTPException(status_code=403, detail='所选知识范围已不可访问')
            if mount.mount_scope == 'org_group' and _has_personal_drawer(acl):
                raise HTTPException(status_code=403, detail='隐私红线：公司共享助手不可访问个人私有文件柜')
        except HTTPException as exc:
            await db.rollback()
            await _record_mount_denied(db, tenant_id=tenant_id, actor_user_id=actor_user_id, ip_address=ip_address, session_id=session_pk, mount_id=session_mount_id, reason=str(exc.detail))
            raise
    elif session.module_agent_id:
        biz_mod_spec = await _require_biz_agent(db, principal, session.module_agent_id)
    user_msg = WebChatMessage(tenant_id=principal.tenant_id, session_id=session.id, role='user', content=prompt_text)
    db.add(user_msg)
    if session.title in PLACEHOLDER_TITLES:
        session.title = fallback_session_title(prompt_text)
    session.archived_at, session.updated_at = None, datetime.now(timezone.utc)
    await db.flush()

    # Load ACL-verified uncompacted prior messages; auto-compact long sessions before calling the model.
    safe_prior_rows, acl_intact = await load_uncompacted_visible_messages(
        db, user=principal.user, session=session, drawer_ids=drawer_ids, exclude_message_id=user_msg.id
    )
    active_summary = (session.context_summary or '').strip() if acl_intact else ''
    prior_dicts = [{'role': m.role, 'content': m.content} for m in safe_prior_rows]
    pre_usage = compute_context_usage(
        context_summary=active_summary,
        recent_messages=prior_dicts + [{'role': 'user', 'content': prompt_text}],
        compacted_turns=session.compacted_turns_count,
    )
    auto_compacted = False
    if len(safe_prior_rows) >= AUTO_COMPACT_UNCOMPACTED_MSGS or pre_usage['ratio'] >= AUTO_COMPACT_RATIO:
        compact_res = await compact_session_context(
            db,
            user=principal.user,
            session=session,
            drawer_ids=drawer_ids,
            mount=mount,
            force=False,
            exclude_message_id=user_msg.id,
        )
        if compact_res['compacted']:
            auto_compacted = True
            safe_prior_rows, acl_intact = await load_uncompacted_visible_messages(
                db, user=principal.user, session=session, drawer_ids=drawer_ids, exclude_message_id=user_msg.id
            )
            active_summary = (session.context_summary or '').strip() if acl_intact else ''
            prior_dicts = [{'role': m.role, 'content': m.content} for m in safe_prior_rows]

    window_history = prior_dicts[-(RECENT_HISTORY_MAX_TURNS * 2):]
    detail: dict = {'drawer_ids': drawer_ids, 'history_messages': len(window_history), 'auto_compacted': auto_compacted}
    if session.mount_id is not None:
        assert mount is not None and persona is not None
        hermes_turn = None
        if mount.mount_scope != 'org_group':
            try:
                from app.schemas.steward import StewardResolveContextIn
                from app.services.assistant_jobs import _stage_runtime_artifacts, plugin_features, run_plugin

                feats = await plugin_features({'steward_resolve_context', 'kb_federated_search'})
                if feats.get('memory_write') or feats.get('skill_install'):
                    tok_row = await db.scalar(
                        select(AgentToken).where(
                            AgentToken.tenant_id == principal.tenant_id,
                            AgentToken.id == mount.service_agent_token_id,
                            AgentToken.is_active.is_(True),
                        )
                    )
                    if tok_row is not None:
                        web_ctx = StewardResolveContextIn(
                            platform='web_dm',
                            external_chat_id=f'web:{session.id}',
                            sender_external_id=str(principal.user.id),
                            target_mount_id=mount.id,
                        )
                        prompt_payload = (
                            f'【会话压缩状态】\n{active_summary}\n\n【当前消息】\n{prompt_text}'
                            if active_summary
                            else prompt_text
                        )
                        res = await run_plugin(
                            tenant_id=principal.tenant_id,
                            context=web_ctx,
                            token_hash=tok_row.token_hash,
                            prompt=prompt_payload[:3800],
                            key=f'web-dm:{session.id}:{user_msg.id}',
                            reminder=False,
                        )
                        staged = await _stage_runtime_artifacts(
                            principal.tenant_id,
                            principal.user.id,
                            mount.id,
                            tok_row.token_hash,
                            res.get('artifacts') or [],
                        )
                        content_out = res['content']
                        if staged:
                            links = '\n'.join(f"- [{m['title']}]({m['signed_path']})" for m in staged)
                            content_out = f'{content_out}\n\n**工作区产物**\n{links}'
                        hermes_turn = {
                            'content': content_out,
                            'citations': [],
                            'tool_calls': [{'tool': 'hermes.web_dm', 'artifacts': len(staged)}],
                            'status': 'ok',
                            'model_label': 'Hermes 云端工作区',
                        }
            except Exception:
                hermes_turn = None
        if hermes_turn is not None:
            turn = hermes_turn
            detail['execution_engine'] = 'hermes'
        else:
            turn = await answer_once(
                db,
                user=principal.user,
                acl=acl or {},
                prompt=prompt_text,
                mount=mount,
                system_prompt=(persona.system_prompt or '').strip() or None,
                history_messages=window_history,
                context_summary=active_summary,
            )
            detail['execution_engine'] = 'fast_lane_fallback'
        detail['mount_id'] = str(mount.id)
    elif biz_mod_spec is not None:
        mod, spec = biz_mod_spec
        biz_prompt = spec.description
        if spec.prompt_path is not None:
            try:
                biz_prompt = spec.prompt_path.read_text(encoding='utf-8')[:2000]
            except OSError:
                biz_prompt = spec.description
        turn = await run_ask_turn(
            db,
            user=principal.user,
            drawer_ids=drawer_ids,
            prompt=prompt_text,
            system_prompt=biz_prompt,
            history_messages=window_history,
            context_summary=active_summary,
        )
        detail.update(module_agent_id=session.module_agent_id, biz_module_id=mod.id)
    else:
        turn = await run_ask_turn(
            db,
            user=principal.user,
            drawer_ids=drawer_ids,
            prompt=prompt_text,
            history_messages=window_history,
            context_summary=active_summary,
        )
    detail.update(model_label=turn['model_label'], status=turn['status'], citations_count=len(turn['citations']))
    audit_entry = await record_audit(db, action='web_chat.turn', target_type='web_chat_session', tenant_id=principal.tenant_id, actor_user_id=principal.user.id, auth_mode=AuthMode.WEB_SESSION.value, target_id=session.id, result='denied_scope' if turn['status'] == 'denied_consent' else 'success', detail_json=detail, ip_address=principal.ip_address)
    assistant_msg = WebChatMessage(tenant_id=principal.tenant_id, session_id=session.id, role='assistant', content=turn['content'], citations_json=turn['citations'], tool_calls_json=turn['tool_calls'], status=turn['status'], model_label=turn['model_label'], audit_log_id=audit_entry.id)
    db.add(assistant_msg)
    post_usage = compute_context_usage(
        context_summary=active_summary,
        recent_messages=prior_dicts + [{'role': 'user', 'content': prompt_text}, {'role': 'assistant', 'content': turn['content']}],
        compacted_turns=session.compacted_turns_count,
    )
    session.context_tokens_estimate = post_usage['used_tokens']
    await db.commit()
    return {
        'session_title': session.title,
        'user_message': {'id': str(user_msg.id), 'role': 'user', 'content': user_msg.content, 'citations': [], 'tool_calls': [], 'created_at': user_msg.created_at},
        'assistant_message': {'id': str(assistant_msg.id), 'role': 'assistant', 'content': assistant_msg.content, 'citations': assistant_msg.citations_json, 'tool_calls': assistant_msg.tool_calls_json, 'status': assistant_msg.status, 'model_label': assistant_msg.model_label, 'created_at': assistant_msg.created_at},
        'model_label': turn['model_label'],
        'status': turn['status'],
        'context_usage': post_usage,
        'auto_compacted': auto_compacted,
    }


@router.post('/sessions/{session_id}/compact')
async def compact_chat_session(
    session_id: uuid.UUID,
    body: ChatCompactRequest = ChatCompactRequest(),
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    """Manually compact older ACL-verified turns of a chat session (triggered by /compact or ring gauge)."""
    session = await _get_session(db, principal, session_id)
    drawer_ids = _stored_drawer_ids(session)
    mount = None
    if session.mount_id is not None:
        mount, _ = await _load_chat_mount(db, principal, session.mount_id)
    result = await compact_session_context(
        db,
        user=principal.user,
        session=session,
        drawer_ids=drawer_ids,
        mount=mount,
        focus=body.focus,
        force=True,
    )
    await record_audit(
        db,
        action='web_chat.compact',
        target_type='web_chat_session',
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        auth_mode=AuthMode.WEB_SESSION.value,
        target_id=session.id,
        detail_json={
            'compacted': result['compacted'],
            'compacted_messages': result['compacted_messages'],
            'used_tokens': result['context_usage']['used_tokens'],
            'percent': result['context_usage']['percent'],
        },
        ip_address=principal.ip_address,
    )
    await db.commit()
    await db.refresh(session)
    meta = await _assistant_meta_map(db, principal.tenant_id, [session])
    return {
        **result,
        'session': _serialize_session(session, meta.get(session.id), context_usage=result['context_usage']),
    }


@router.post('/sessions/{session_id}/auto-title')
async def auto_title_chat_session(session_id: uuid.UUID, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    """首轮问答后自动命名：基于第一条用户提问让默认模型起简短标题；用户手动改名过则原样返回。"""
    session = await _get_session(db, principal, session_id)
    first_user = await db.scalar(
        select(WebChatMessage).where(
            WebChatMessage.tenant_id == principal.tenant_id,
            WebChatMessage.session_id == session.id,
            WebChatMessage.role == 'user',
        ).order_by(WebChatMessage.created_at.asc()).limit(1)
    )
    if first_user is None:
        return {'id': str(session.id), 'title': session.title, 'generated': False}
    fallback = fallback_session_title(first_user.content)
    if session.title not in PLACEHOLDER_TITLES and session.title != fallback:
        return {'id': str(session.id), 'title': session.title, 'generated': False}
    title = await generate_session_title(db, user=principal.user, session=session, prompt=first_user.content)
    changed = bool(title and title != session.title)
    current_title = title or session.title
    if changed:
        # 自动命名不改 updated_at，避免把老会话顶到「最近聊天」最前面
        await db.execute(
            update(WebChatSession).where(WebChatSession.id == session.id)
            .values(title=current_title, updated_at=WebChatSession.updated_at)
        )
        await db.commit()
    return {'id': str(session.id), 'title': current_title, 'generated': changed}


@router.patch('/sessions/{session_id}')
async def update_chat_session(session_id: uuid.UUID, body: ChatSessionUpdate, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    session = await _get_session(db, principal, session_id)
    if body.title is not None:
        if not (next_title := body.title.strip()):
            raise HTTPException(status_code=422, detail='会话名称不能为空')
        session.title = next_title[:160]
    if body.archived is not None:
        session.archived_at = datetime.now(timezone.utc) if body.archived else None
    session.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(session)
    meta = await _assistant_meta_map(db, principal.tenant_id, [session])
    return _serialize_session(session, meta.get(session.id))


@router.delete('/sessions/{session_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_chat_session(session_id: uuid.UUID, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    session = await db.scalar(select(WebChatSession).where(WebChatSession.id == session_id, WebChatSession.tenant_id == principal.tenant_id, WebChatSession.user_id == principal.user.id))
    if session is not None:
        await db.delete(session)
        await db.commit()


@router.post('/artifacts/save-to-drawer', status_code=status.HTTP_201_CREATED)
async def save_chat_artifact_to_drawer(
    body: ChatArtifactSaveRequest,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    """Persist an AI chat deliverable into a user-chosen personal or collab drawer with full lineage."""
    import mimetypes
    import re as _re

    from app.models.asset import AssetNode, AssetVersion, Collection, OriginRecord
    from app.services.permission_service import resolve_collection_access, resolve_drawer_access
    from app.services.pipeline_service import process_asset_ingest
    from app.services.quota_service import consume_quota
    from app.services.storage_service import store_asset_blob

    drawer = await db.scalar(
        select(Drawer).where(
            Drawer.tenant_id == principal.tenant_id,
            Drawer.id == body.drawer_id,
            Drawer.status == 'active',
        )
    )
    if drawer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='目标空间不存在')
    access = await resolve_drawer_access(db, principal.user, drawer)
    if body.collection_id is not None:
        col = await db.scalar(
            select(Collection).where(
                Collection.tenant_id == principal.tenant_id,
                Collection.id == body.collection_id,
                Collection.drawer_id == drawer.id,
            )
        )
        if col is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='目标子分类不存在')
        col_acc = await resolve_collection_access(db, principal.user, drawer, body.collection_id)
        if not col_acc.allows('upload'):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='您没有向该子分类保存文件的权限')
    elif not access.allows('upload'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='您没有向该空间保存文件的权限')

    safe_name = _re.sub(r'[\\/:*?"<>|\r\n]+', '_', body.filename.strip()).strip(' .')
    if not safe_name:
        safe_name = '对话产物.md'
    ext = safe_name.rsplit('.', 1)[-1].lower() if '.' in safe_name else ''
    if ext not in ('md', 'txt', 'html', 'svg', 'json', 'csv'):
        safe_name = f'{safe_name}.md'
        ext = 'md'
    content_text = body.content
    if ext == 'svg':
        content_text = _re.sub(r'<script\b[^>]*>.*?</script>', '', content_text, flags=_re.I | _re.S)
        content_text = _re.sub(r'\son[a-z]+\s*=\s*("[^"]*"|\'[^\']*\'|[^\s>]+)', '', content_text, flags=_re.I)
    raw_bytes = content_text.encode('utf-8')
    mime_type = (body.mime_type or '').strip() or mimetypes.guess_type(safe_name)[0] or 'text/markdown'

    await consume_quota(db, quota_pool_id=drawer.quota_pool_id, size_bytes=len(raw_bytes))
    sha256, object_key, _thumb_key = await store_asset_blob(raw_bytes, mime_type)
    origin = OriginRecord(
        tenant_id=principal.tenant_id,
        origin_uploader_id=principal.user.id,
        origin_drawer_id=drawer.id,
        origin_filename=safe_name,
        origin_sha256=sha256,
        origin_channel='web_chat',
        origin_agent_id=None,
    )
    db.add(origin)
    await db.flush()
    pub_status = 'pending_stage1' if drawer.publish_policy == 'pre_audit' else 'published'
    meta_json = {
        'source': 'web_chat_artifact',
        **({'chat_session_id': str(body.session_id)} if body.session_id else {}),
        **({'chat_message_id': str(body.message_id)} if body.message_id else {}),
    }
    node = AssetNode(
        tenant_id=principal.tenant_id,
        drawer_id=drawer.id,
        collection_id=body.collection_id,
        origin_id=origin.id,
        parent_asset_id=None,
        derivation_type='original',
        title=safe_name,
        mime_type=mime_type,
        current_version_num=1,
        tags_json=['对话产物'],
        extracted_metadata_json=meta_json,
        publish_status=pub_status,
        created_by=principal.user.id,
    )
    db.add(node)
    await db.flush()
    ver = AssetVersion(
        tenant_id=principal.tenant_id,
        asset_id=node.id,
        version_num=1,
        blob_sha256=sha256,
        minio_object_key=object_key,
        size_bytes=len(raw_bytes),
        editor_user_id=principal.user.id,
        commit_message='从对话工作台保存产物',
        diff_summary='初始版本',
    )
    db.add(ver)
    await db.flush()
    node.current_version_id = ver.id
    try:
        await process_asset_ingest(db, drawer=drawer, node=node, version=ver, raw_bytes=raw_bytes)
    except Exception:
        pass
    await record_audit(
        db,
        action='chat.artifact_save',
        target_type='asset',
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        target_id=node.id,
        drawer_id=drawer.id,
        origin_id=origin.id,
        detail_json={'filename': safe_name, 'size_bytes': len(raw_bytes), 'publish_status': pub_status},
        ip_address=principal.ip_address,
    )
    await db.commit()
    return {
        'asset_id': str(node.id),
        'origin_id': str(origin.id),
        'drawer_id': str(drawer.id),
        'drawer_name': drawer.name,
        'title': node.title,
        'size_bytes': len(raw_bytes),
        'publish_status': pub_status,
    }
