"""White-box assistant workstation aggregation (identity, skills, schedules, private memories, duty logs)."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import require_web_session
from app.api.routes.mcp import MCP_TOOLS
from app.core.redaction import redact_text
from app.db.session import get_db
from app.models.audit import AuditLog
from app.models.drawer import Drawer
from app.models.enterprise import InsightRule, InsightRun, SkillPackage
from app.models.org import User
from app.models.steward import AgentAssignment, AgentChannelAccount, AgentPersona, AssistantSchedule, StewardMount
from app.models.wiki_and_ai import AgentDelegationGrant
from app.services.admin_rbac_service import resolve_user_permissions
from app.services.channel_schedule_bridge import plugin_features, plugin_workspace
from app.services.audit_service import record_audit
from app.services.digest_service import cron_due
from app.services.insight_service import DEFAULT_DAILY_RULE_RUNS, shanghai_day_start_utc
from app.services.permission_service import AuthPrincipal, resolve_drawer_access
from app.services.model_gateway_service import RuntimeModelUnavailable, resolve_runtime_model

router = APIRouter(prefix='/agents-hub', tags=['Agent Workstation'])
BUILTIN_SKILLS = {'kb.search': '知识库检索', 'wiki.cite': 'Wiki 引用与溯源', 'file.read': '文件解读', 'file.upload': '资料上传整理', 'approval.assist': '审批草稿辅助', 'data.analyze': '数据分析', 'research.synthesis': '行业研究整理', 'code.review': '代码评审', 'design.review': '设计评审', 'kb.vision': '图片与 OCR 识读'}
ACTION_LABELS = {'kb.search': '检索知识库', 'mcp.kb_search': '检索知识库', 'mcp.download_link': '获取文件下载链接', 'mcp.file_upload': '上传文件资料', 'mcp.access_request': '提交加入申请', 'mcp.audit_summary': '查看审计动态', 'steward.runtime_ask': '发起对话', 'steward.runtime_chat': '发起对话', 'web_chat.turn': '发起对话', 'steward.restricted_route': '拦截越权请求', 'steward.assignment_check': '拦截越权请求', 'auth.permission_denied': '拦截越权请求', 'agent_hub.feishu_pair_confirm': '绑定飞书通道', 'insight.run_now': '触发洞察巡检', 'insight.local_rule_alerted': '触发洞察巡检', 'insight.finding_alerted': '触发洞察巡检', 'workstation.memory_add': '记住一条记忆', 'workstation.memory_forget': '忘记一条记忆', 'workstation.skills_updated': '调整技能栏', 'skill.package_clone': '从技能库克隆助手', 'agent_hub.agent_delete': '删除助手', 'agent_hub.wizard_create': '创建助手', 'agent_hub.model_update': '调整模型设置', 'agent_hub.personal_model_create': '新建个人自定义模型', 'agent_hub.personal_model_update': '更新个人自定义模型', 'agent_hub.personal_model_delete': '删除个人自定义模型', 'relay.sent': '发起跨部门接力', 'relay.adopted': '采纳跨部门接力', 'relay.feedback': '提交接力修改意见', 'relay.forwarded': '转发跨部门接力', 'relay.retracted': '撤回跨部门接力'}
FORBIDDEN_DETAIL_KEYS = ('token', 'secret', 'password', 'api_key', 'apikey', 'key')
SAFE_DETAIL_KEYS = ('mode', 'model_label', 'status', 'citations_count', 'decision', 'filename', 'missing_permission', 'reason', 'short_code', 'agent_type')


class SkillsUpdate(BaseModel):
    skill_ids: list[str] | None = None
    bound_skill_ids_json: list[str] | None = None


class MemoryCreate(BaseModel):
    text: str = Field(..., min_length=1, max_length=1000)


class WorkspaceAction(BaseModel):
    action: Literal['list', 'uninstall']
    value: str = Field(default='', max_length=1000)


def _mask_app_id(raw: str | None) -> str | None:
    text = str(raw or '').strip()
    return '***' + (text[-4:] if len(text) >= 4 else text) if text else None


def _parse_uuid_set(raw_items: Any) -> set[uuid.UUID]:
    ids: set[uuid.UUID] = set()
    for raw in raw_items or []:
        try:
            ids.add(uuid.UUID(str(raw)))
        except (TypeError, ValueError):
            continue
    return ids


def _safe_detail(detail: Any) -> dict[str, Any]:
    if not isinstance(detail, dict):
        return {}
    return {k: (v if isinstance(v, (int, float, bool)) or v is None else redact_text(str(v))[:160]) for k in SAFE_DETAIL_KEYS if k in detail for v in (detail[k],)}


def _next_cron_run(cron_expr: str | None, now: datetime) -> datetime | None:
    if not cron_expr:
        return None
    cursor = now.astimezone(timezone.utc).replace(second=0, microsecond=0)
    for _ in range(8 * 24 * 60):
        if cron_due(cron_expr, cursor):
            return cursor if cursor > now else cursor + timedelta(minutes=1)
        cursor += timedelta(minutes=1)
    return None


async def _load_mount(db: AsyncSession, user: User, mount_id: uuid.UUID) -> tuple[StewardMount, AgentPersona | None, bool]:
    mount = await db.scalar(select(StewardMount).where(StewardMount.tenant_id == user.tenant_id, StewardMount.id == mount_id, StewardMount.deleted_at.is_(None)))
    if mount is None:
        raise HTTPException(status_code=404, detail='助手不存在')
    is_owner = mount.owner_user_id == user.id
    assigned = await db.scalar(select(AgentAssignment.id).where(AgentAssignment.tenant_id == user.tenant_id, AgentAssignment.mount_id == mount.id, AgentAssignment.user_id == user.id)) is not None
    can_audit = user.global_role in ('super_admin', 'auditor') or 'admin.audit.view' in await resolve_user_permissions(db, user)
    if not (is_owner or assigned or can_audit):
        raise HTTPException(status_code=403, detail='无权查看该助手工位')
    persona = await db.scalar(select(AgentPersona).where(AgentPersona.tenant_id == user.tenant_id, AgentPersona.id == mount.persona_id))
    return mount, persona, is_owner


async def _resolve_mount_authorized_drawers(db: AsyncSession, user: User, mount: StewardMount, persona: AgentPersona | None) -> tuple[list[dict[str, Any]], bool]:
    """Return drawers authorized by live Web-confirmed grants, intersected with viewer ACL."""
    grants = (await db.scalars(select(AgentDelegationGrant).where(AgentDelegationGrant.tenant_id == user.tenant_id, AgentDelegationGrant.agent_token_id == mount.service_agent_token_id, AgentDelegationGrant.scope_key.in_(('file:read', 'kb:search')), AgentDelegationGrant.is_enabled.is_(True), AgentDelegationGrant.revoked_at.is_(None), AgentDelegationGrant.confirmed_in_web_at.is_not(None)))).all()
    if not grants:
        return [], True
    constrained, allowed_ids = False, set()
    for g in grants:
        raw_ids = (g.constraint_json or {}).get('drawer_ids') if isinstance(g.constraint_json, dict) else None
        if isinstance(raw_ids, list):
            constrained = True
            allowed_ids |= _parse_uuid_set(raw_ids)
    if not constrained:
        fallback_ids = _parse_uuid_set(persona.default_drawer_ids_json if persona else [])
        if fallback_ids:
            constrained, allowed_ids = True, fallback_ids
    if constrained and not allowed_ids:
        return [], True
    stmt = select(Drawer).where(Drawer.tenant_id == user.tenant_id, Drawer.status == 'active')
    if constrained:
        stmt = stmt.where(Drawer.id.in_(allowed_ids))
    authorized = [{'id': str(d.id), 'name': d.name, 'drawer_type': d.drawer_type, 'role': acc.effective_role} for d in (await db.scalars(stmt.order_by(Drawer.created_at))).all() if (acc := await resolve_drawer_access(db, user, d)).allows('view_meta')]
    return authorized, constrained


async def _build_identity(db: AsyncSession, user: User, mount: StewardMount, persona: AgentPersona | None) -> dict[str, Any]:
    account = await db.scalar(select(AgentChannelAccount).where(AgentChannelAccount.tenant_id == user.tenant_id, AgentChannelAccount.mount_id == mount.id, AgentChannelAccount.platform == 'feishu'))
    model_label, model_source = '未配置可用模型', 'none'
    try:
        model = await resolve_runtime_model(db, mount)
        override = mount.model_override_json if isinstance(mount.model_override_json, dict) else {}
        prof = str(override.get('profile_name') or '').strip() if model.source == 'mount_override' else ''
        model_label = (f'{prof} · {model.model_id}' if prof else model.model_id) if model.source == 'mount_override' else (model.display_name or model.model_id)
        model_source = model.source
    except RuntimeModelUnavailable:
        pass
    authorized, drawers_constrained = await _resolve_mount_authorized_drawers(db, user, mount, persona)
    return {
        'mount_id': str(mount.id), 'name': mount.name, 'mount_scope': mount.mount_scope, 'runtime_type': mount.runtime_type,
        'status': mount.status, 'last_heartbeat_at': mount.last_heartbeat_at,
        'feishu_status': {'status': account.status if account else 'unconfigured', 'app_id_masked': _mask_app_id(account.external_app_id) if account else None, 'last_heartbeat_at': account.last_heartbeat_at if account else None},
        'role_preset': persona.role_preset if persona else 'default', 'avatar': persona.avatar if persona else '',
        'role_md_summary': (persona.system_prompt or '')[:400] if persona else '', 'model_label': model_label,
        'model_source': model_source, 'isolation_level': 'per_assistant', 'authorized_drawers': authorized,
        'drawers_constrained': drawers_constrained,
    }


async def _build_skills(db: AsyncSession, persona: AgentPersona | None, mount_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    ids = [str(x).strip() for x in ((persona.bound_skill_ids_json if persona else []) or []) if str(x).strip()]
    cloned_titles: dict[str, str] = {}
    if mount_id is not None and persona is not None:
        audit = await db.scalar(select(AuditLog).where(AuditLog.tenant_id == persona.tenant_id, AuditLog.action == 'skill.package_clone', AuditLog.target_type == 'steward_mount', AuditLog.target_id == mount_id).order_by(AuditLog.occurred_at.desc()).limit(1))
        pkg_id = (audit.detail_json or {}).get('package_id') if audit is not None and isinstance(audit.detail_json, dict) else None
        if pkg_id:
            try:
                pkg = await db.scalar(select(SkillPackage).where(SkillPackage.tenant_id == persona.tenant_id, SkillPackage.id == uuid.UUID(str(pkg_id))))
            except (TypeError, ValueError):
                pkg = None
            if pkg is not None:
                cloned_titles = {str(i['id']): str(i.get('title') or i['id']) for i in (pkg.skills_json or []) if isinstance(i, dict) and i.get('id')}
    return [{'id': s, 'title': cloned_titles[s], 'source': 'cloned'} if s in cloned_titles else ({'id': s, 'title': BUILTIN_SKILLS[s], 'source': 'builtin'} if s in BUILTIN_SKILLS else {'id': s, 'title': s, 'source': 'custom'}) for s in ids]


async def _build_schedules(db: AsyncSession, user: User, mount: StewardMount, *, is_owner: bool) -> dict[str, Any]:
    now, day_start = datetime.now(timezone.utc), shanghai_day_start_utc(datetime.now(timezone.utc))
    rules = (await db.execute(select(InsightRule).where(InsightRule.tenant_id == user.tenant_id, InsightRule.mount_id == mount.id, InsightRule.owner_user_id == (mount.owner_user_id or user.id)).order_by(InsightRule.created_at.desc()).limit(50))).scalars().all()
    items: list[dict[str, Any]] = []
    for r in rules:
        today_runs = int(await db.scalar(select(func.count(InsightRun.id)).where(InsightRun.tenant_id == user.tenant_id, InsightRun.rule_id == r.id, InsightRun.created_at >= day_start)) or 0)
        item: dict[str, Any] = {'id': str(r.id), 'name': r.name, 'trigger_type': r.trigger_type, 'cron_expr': r.cron_expr, 'is_enabled': r.is_enabled, 'last_run_at': r.last_run_at, 'last_finding_at': r.last_finding_at, 'last_run_status': r.last_run_status, 'last_finding_summary': '', 'today_runs': today_runs, 'today_cap': max(1, r.daily_max_runs or DEFAULT_DAILY_RULE_RUNS), 'next_run_estimate': _next_cron_run(r.cron_expr, now) if r.trigger_type == 'cron' else None, 'severity_threshold': r.severity_threshold}
        if is_owner:
            last_run = await db.scalar(select(InsightRun).where(InsightRun.tenant_id == user.tenant_id, InsightRun.rule_id == r.id).order_by(InsightRun.created_at.desc()).limit(1))
            item.update(last_finding_summary=(last_run.finding_summary if last_run else '')[:200], prompt_instruction=r.prompt_instruction, drawer_ids_json=[str(x) for x in (r.drawer_ids_json or [])])
        items.append(item)
    schedules = (await db.execute(select(AssistantSchedule).where(AssistantSchedule.tenant_id == user.tenant_id, AssistantSchedule.assistant_id == mount.id, AssistantSchedule.created_by == user.id, AssistantSchedule.status != 'deleted').order_by(AssistantSchedule.created_at.desc()).limit(50))).scalars().all()
    return {'rules': items, 'schedules': [{'id': str(s.id), 'binding_id': str(s.binding_id) if s.binding_id else None, 'cron_expr': s.cron_expr, 'timezone_name': s.timezone_name, 'target_session': s.target_session, 'status': s.status, 'next_run_at': s.next_run_at, 'last_triggered_at': s.last_triggered_at} for s in schedules]}


async def _build_duty_logs(db: AsyncSession, user: User, mount: StewardMount, persona: AgentPersona | None, *, is_owner: bool) -> dict[str, Any]:
    rows = (await db.execute(select(AuditLog).where(AuditLog.tenant_id == user.tenant_id, or_(AuditLog.agent_token_id == mount.service_agent_token_id, and_(AuditLog.target_type == 'steward_mount', AuditLog.target_id == mount.id))).order_by(AuditLog.occurred_at.desc()).limit(50))).scalars().all()
    drawer_cache: dict[uuid.UUID, str | None] = {}
    logs: list[dict[str, Any]] = []
    for row in rows:
        action = str(row.action or '')
        label = ACTION_LABELS.get(action) or ('触发洞察巡检' if action.startswith('insight.') else ('跨部门接力操作' if action.startswith('relay.') else ('技能库操作' if action.startswith('skill.') else '助手操作')))
        drawer_id = drawer_name = None
        if row.drawer_id is not None:
            if row.drawer_id not in drawer_cache:
                d = await db.scalar(select(Drawer).where(Drawer.tenant_id == user.tenant_id, Drawer.id == row.drawer_id))
                drawer_cache[row.drawer_id] = d.name if d is not None and (await resolve_drawer_access(db, user, d)).allows('view_meta') else None
            if drawer_cache[row.drawer_id] is not None:
                drawer_id, drawer_name = str(row.drawer_id), drawer_cache[row.drawer_id]
        safe_action = 'assistant.activity' if any(b in action.lower() for b in FORBIDDEN_DETAIL_KEYS) else action
        safe_result = 'denied' if any(b in str(row.result or '').lower() for b in ('token', 'secret', 'password', 'api_key')) else str(row.result or '')
        logs.append({'id': str(row.id), 'action': safe_action, 'action_label': label, 'result': safe_result, 'result_level': 'denied' if safe_result.startswith('denied') or safe_result in ('failed', 'error') else 'success', 'occurred_at': row.occurred_at, 'auth_mode': 'assistant_delegate' if row.auth_mode == 'agent_token' else ('web' if row.auth_mode == 'web_session' else 'system'), 'drawer_id': drawer_id, 'drawer_name': drawer_name, 'detail': _safe_detail(row.detail_json) if is_owner else {}})
    day_start = shanghai_day_start_utc(datetime.now(timezone.utc))
    today_runs = int(await db.scalar(select(func.count(InsightRun.id)).where(InsightRun.tenant_id == user.tenant_id, InsightRun.mount_id == mount.id, InsightRun.created_at >= day_start)) or 0)
    today_usage = int(await db.scalar(select(func.coalesce(func.sum(InsightRun.estimated_tokens), 0)).where(InsightRun.tenant_id == user.tenant_id, InsightRun.mount_id == mount.id, InsightRun.created_at >= day_start)) or 0)
    return {'logs': logs, 'today_insight_runs': today_runs, 'today_estimated_usage': today_usage}


@router.get('/{mount_id}/workstation')
async def get_workstation(mount_id: uuid.UUID, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    user = principal.user
    mount, persona, is_owner = await _load_mount(db, user, mount_id)
    features = await plugin_features({item['name'] for item in MCP_TOOLS}) if is_owner else {}
    state = await plugin_workspace(mount, 'list', '') if (features.get('memory_write') or features.get('skill_install')) else {'memory': [], 'skills': []}
    return {
        'mount_id': str(mount.id), 'is_owner': is_owner, 'features': features, 'installed_skills': state['skills'],
        'identity': await _build_identity(db, user, mount, persona),
        'skills': await _build_skills(db, persona, mount.id) if persona is not None else [],
        'schedules': await _build_schedules(db, user, mount, is_owner=is_owner),
        'memories': {'restricted': not is_owner, 'items': state['memory'], 'external_memory_status': 'connected' if features.get('memory_write') else 'not_connected'},
        'duty_logs': await _build_duty_logs(db, user, mount, persona, is_owner=is_owner),
    }


@router.put('/{mount_id}/workstation/skills')
async def update_workstation_skills(mount_id: uuid.UUID, body: SkillsUpdate, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    user = principal.user
    mount, persona, is_owner = await _load_mount(db, user, mount_id)
    if not is_owner:
        raise HTTPException(status_code=403, detail='仅助手主人可调整技能栏')
    if persona is None:
        raise HTTPException(status_code=404, detail='助手人设不存在')
    raw = body.skill_ids if body.skill_ids is not None else body.bound_skill_ids_json
    if raw is None:
        raise HTTPException(status_code=400, detail='请提供 skill_ids')
    cleaned = list(dict.fromkeys(str(i or '').strip()[:120] for i in raw if str(i or '').strip()))[:30]
    persona.bound_skill_ids_json = cleaned
    await record_audit(db, action='workstation.skills_updated', target_type='steward_mount', tenant_id=user.tenant_id, actor_user_id=user.id, target_id=mount.id, detail_json={'skill_ids': cleaned})
    await db.commit()
    return {'skills': await _build_skills(db, persona, mount.id)}


@router.post('/{mount_id}/workstation/memories', status_code=status.HTTP_201_CREATED)
async def add_workstation_memory(mount_id: uuid.UUID, body: MemoryCreate, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    user = principal.user
    mount, _, is_owner = await _load_mount(db, user, mount_id)
    if not is_owner:
        raise HTTPException(status_code=403, detail='记忆本仅助手主人本人可见和编辑')
    if not (text := (body.text or '').strip()):
        raise HTTPException(status_code=400, detail='记忆内容不能为空')
    state = await plugin_workspace(mount, 'add', text)
    await record_audit(db, action='workstation.memory_add', target_type='steward_mount', actor_user_id=user.id, target_id=mount.id)
    await db.commit()
    return {'note': state['memory'][-1], 'items': state['memory']}


@router.delete('/{mount_id}/workstation/memories/{note_id}')
async def forget_workstation_memory(mount_id: uuid.UUID, note_id: str, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    user = principal.user
    mount, _, is_owner = await _load_mount(db, user, mount_id)
    if not is_owner:
        raise HTTPException(status_code=403, detail='记忆本仅助手主人本人可见和编辑')
    remaining = (await plugin_workspace(mount, 'forget', note_id))['memory']
    await record_audit(db, action='workstation.memory_forget', target_type='steward_mount', tenant_id=user.tenant_id, actor_user_id=user.id, target_id=mount.id, detail_json={'note_id': note_id, 'forgotten': 1})
    await db.commit()
    return {'deleted': True, 'forgotten': True, 'note_id': note_id, 'items': remaining}


@router.post('/{mount_id}/workstation/hermes')
async def edit_private_state(mount_id: uuid.UUID, body: WorkspaceAction, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    mount, _, owner = await _load_mount(db, principal.user, mount_id)
    if not owner:
        raise HTTPException(403, '只有助手主人可管理私有记忆与技能')
    if body.action != 'list' and not body.value.strip():
        raise HTTPException(422, '缺少操作内容')
    result = await plugin_workspace(mount, body.action, body.value)
    await record_audit(db, action='workstation.hermes_' + body.action, target_type='steward_mount', actor_user_id=principal.user.id, target_id=mount.id)
    await db.commit()
    return result


@router.delete('/{mount_id}/workstation/schedules/{schedule_id}')
async def delete_schedule(mount_id: uuid.UUID, schedule_id: uuid.UUID, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    await _load_mount(db, principal.user, mount_id)
    row = await db.scalar(select(AssistantSchedule).where(AssistantSchedule.tenant_id == principal.tenant_id, AssistantSchedule.id == schedule_id, AssistantSchedule.assistant_id == mount_id, AssistantSchedule.created_by == principal.user.id, AssistantSchedule.status != 'deleted').with_for_update())
    if not row:
        raise HTTPException(404, '未找到提醒')
    row.status = 'deleted'
    await record_audit(db, action='workstation.schedule_deleted', target_type='assistant_schedule', actor_user_id=principal.user.id, target_id=schedule_id)
    await db.commit()
    return {'deleted': True}
