"""White-box assistant workstation aggregation (identity, skills, schedules, private memories, duty logs)."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_web_session
from app.core.redaction import redact_text
from app.db.session import get_db
from app.models.audit import AuditLog
from app.models.drawer import Drawer
from app.models.enterprise import InsightRule, InsightRun, SkillPackage
from app.models.org import User
from app.models.steward import AgentAssignment, AgentChannelAccount, AgentPersona, ChannelBinding, StewardMount
from app.services.admin_rbac_service import resolve_user_permissions
from app.services.audit_service import record_audit
from app.services.digest_service import cron_due
from app.services.insight_service import DEFAULT_DAILY_RULE_RUNS, shanghai_day_start_utc
from app.services.permission_service import AuthPrincipal, resolve_drawer_access
from app.services.steward_runtime_service import RuntimeModelUnavailable, resolve_runtime_model

router = APIRouter(prefix='/agents-hub', tags=['Agent Workstation'])

BUILTIN_SKILLS = {
    'kb.search': '知识库检索', 'wiki.cite': 'Wiki 引用与溯源', 'file.read': '文件解读',
    'file.upload': '资料上传整理', 'approval.assist': '审批草稿辅助', 'data.analyze': '数据分析',
    'research.synthesis': '行业研究整理', 'code.review': '代码评审', 'design.review': '设计评审',
    'kb.vision': '图片与 OCR 识读',
}
ACTION_LABELS = {
    'kb.search': '检索知识库', 'mcp.kb_search': '检索知识库', 'mcp.download_link': '获取文件下载链接',
    'mcp.file_upload': '上传文件资料', 'mcp.access_request': '提交加入申请', 'mcp.audit_summary': '查看审计动态',
    'steward.runtime_ask': '发起对话', 'steward.runtime_chat': '发起对话', 'web_chat.turn': '发起对话',
    'steward.restricted_route': '拦截越权请求', 'steward.assignment_check': '拦截越权请求',
    'auth.permission_denied': '拦截越权请求', 'agent_hub.feishu_pair_confirm': '绑定飞书通道',
    'insight.run_now': '触发洞察巡检', 'insight.local_rule_alerted': '触发洞察巡检',
    'insight.finding_alerted': '触发洞察巡检', 'workstation.memory_add': '记住一条记忆',
    'workstation.memory_forget': '忘记一条记忆', 'workstation.skills_updated': '调整技能栏',
    'skill.package_clone': '从技能库克隆助手', 'agent_hub.agent_delete': '删除助手',
    'agent_hub.wizard_create': '创建助手', 'agent_hub.model_update': '调整模型设置',
    'relay.sent': '发起跨部门接力', 'relay.adopted': '采纳跨部门接力', 'relay.feedback': '提交接力修改意见',
    'relay.forwarded': '转发跨部门接力', 'relay.retracted': '撤回跨部门接力',
}
FORBIDDEN_DETAIL_KEYS = ('token', 'secret', 'password', 'api_key', 'apikey', 'key')
SAFE_DETAIL_KEYS = ('mode', 'model_label', 'status', 'citations_count', 'decision', 'filename', 'missing_permission', 'reason', 'short_code', 'agent_type')


class SkillsUpdate(BaseModel):
    skill_ids: list[str] | None = None
    bound_skill_ids_json: list[str] | None = None


class MemoryCreate(BaseModel):
    text: str = Field(..., min_length=1, max_length=1000)
    source: str = 'user'


def _mask_app_id(raw: str | None) -> str | None:
    text = str(raw or '').strip()
    if not text:
        return None
    return '***' + (text[-4:] if len(text) >= 4 else text)


def _safe_detail(detail: Any) -> dict[str, Any]:
    if not isinstance(detail, dict):
        return {}
    safe: dict[str, Any] = {}
    for key in SAFE_DETAIL_KEYS:
        if key in detail:
            value = detail[key]
            if isinstance(value, (int, float, bool)) or value is None:
                safe[key] = value
            else:
                safe[key] = redact_text(str(value))[:160]
    return safe


def _result_level(result: str | None) -> str:
    text = str(result or '')
    return 'denied' if text.startswith('denied') or text in ('failed', 'error') else 'success'


def _next_cron_run(cron_expr: str | None, now: datetime) -> datetime | None:
    if not cron_expr:
        return None
    cursor = now.astimezone(timezone.utc).replace(second=0, microsecond=0)
    for _ in range(0, 8 * 24 * 60):
        if cron_due(cron_expr, cursor):
            return cursor if cursor > now else cursor + timedelta(minutes=1)
        cursor += timedelta(minutes=1)
    return None


async def _load_mount(db: AsyncSession, user: User, mount_id: uuid.UUID) -> tuple[StewardMount, AgentPersona | None, bool]:
    mount = await db.scalar(select(StewardMount).where(
        StewardMount.tenant_id == user.tenant_id,
        StewardMount.id == mount_id,
        StewardMount.deleted_at.is_(None),
    ))
    if mount is None:
        raise HTTPException(status_code=404, detail='助手不存在')
    is_owner = mount.owner_user_id == user.id
    assigned = await db.scalar(select(AgentAssignment.id).where(
        AgentAssignment.tenant_id == user.tenant_id, AgentAssignment.mount_id == mount.id, AgentAssignment.user_id == user.id,
    )) is not None
    perms = await resolve_user_permissions(db, user)
    can_audit = user.global_role in ('super_admin', 'auditor') or 'admin.audit.view' in perms
    if not (is_owner or assigned or can_audit):
        raise HTTPException(status_code=403, detail='无权查看该助手工位')
    persona = await db.scalar(select(AgentPersona).where(
        AgentPersona.tenant_id == user.tenant_id, AgentPersona.id == mount.persona_id,
    ))
    return mount, persona, is_owner


async def _build_identity(db: AsyncSession, user: User, mount: StewardMount, persona: AgentPersona | None) -> dict[str, Any]:
    account = await db.scalar(select(AgentChannelAccount).where(
        AgentChannelAccount.tenant_id == user.tenant_id, AgentChannelAccount.mount_id == mount.id,
        AgentChannelAccount.platform == 'feishu',
    ))
    feishu_status = {
        'status': account.status if account is not None else 'unconfigured',
        'app_id_masked': _mask_app_id(account.external_app_id) if account is not None else None,
        'last_heartbeat_at': account.last_heartbeat_at if account is not None else None,
    }
    model_label = '未配置可用模型'
    model_source = 'none'
    try:
        model = await resolve_runtime_model(db, mount)
        model_label = model.display_name or model.model_id
        model_source = model.source
    except RuntimeModelUnavailable:
        pass
    authorized: list[dict[str, Any]] = []
    for raw in (persona.default_drawer_ids_json if persona is not None else []) or []:
        try:
            did = uuid.UUID(str(raw))
        except (TypeError, ValueError):
            continue
        drawer = await db.scalar(select(Drawer).where(
            Drawer.tenant_id == user.tenant_id, Drawer.id == did, Drawer.status == 'active',
        ))
        if drawer is None:
            continue
        acc = await resolve_drawer_access(db, user, drawer)
        if acc.allows('view_meta'):
            authorized.append({
                'id': str(drawer.id), 'name': drawer.name, 'drawer_type': drawer.drawer_type,
                'role': acc.effective_role,
            })
    isolation_level = 'shared_hub' if mount.mount_scope == 'user_personal_hosted' else 'logical_mount_dir'
    return {
        'mount_id': str(mount.id),
        'name': mount.name,
        'mount_scope': mount.mount_scope,
        'runtime_type': mount.runtime_type,
        'status': mount.status,
        'last_heartbeat_at': mount.last_heartbeat_at,
        'feishu_status': feishu_status,
        'role_preset': persona.role_preset if persona is not None else 'default',
        'avatar': persona.avatar if persona is not None else '',
        'role_md_summary': (persona.system_prompt or '')[:400] if persona is not None else '',
        'model_label': model_label,
        'model_source': model_source,
        'isolation_level': isolation_level,
        'authorized_drawers': authorized,
        'harness_adapter': {
            'version': 'v1',
            'runtime_type': mount.runtime_type,
            'adapter_status': 'external_harness_pending' if mount.runtime_type in ('hermes', 'muse') else 'hub_native',
        },
    }


async def _build_skills(db: AsyncSession, persona: AgentPersona | None, mount_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    ids = [str(x).strip() for x in ((persona.bound_skill_ids_json if persona is not None else []) or []) if str(x).strip()]
    cloned_titles: dict[str, str] = {}
    if mount_id is not None and persona is not None:
        audit = await db.scalar(select(AuditLog).where(
            AuditLog.tenant_id == persona.tenant_id,
            AuditLog.action == 'skill.package_clone',
            AuditLog.target_type == 'steward_mount',
            AuditLog.target_id == mount_id,
        ).order_by(AuditLog.occurred_at.desc()).limit(1))
        pkg_id = (audit.detail_json or {}).get('package_id') if audit is not None and isinstance(audit.detail_json, dict) else None
        if pkg_id:
            try:
                pkg = await db.scalar(select(SkillPackage).where(
                    SkillPackage.tenant_id == persona.tenant_id, SkillPackage.id == uuid.UUID(str(pkg_id)),
                ))
            except (TypeError, ValueError):
                pkg = None
            if pkg is not None:
                for item in pkg.skills_json or []:
                    if isinstance(item, dict) and item.get('id'):
                        cloned_titles[str(item['id'])] = str(item.get('title') or item['id'])
    result: list[dict[str, Any]] = []
    for sid in ids:
        if sid in cloned_titles:
            title, source = cloned_titles[sid], 'cloned'
        elif sid in BUILTIN_SKILLS:
            title, source = BUILTIN_SKILLS[sid], 'builtin'
        else:
            title, source = sid, 'custom'
        result.append({
            'id': sid, 'title': title, 'source': source,
            'adapter_status': 'external_harness_pending',
        })
    return result


async def _build_schedules(db: AsyncSession, user: User, mount: StewardMount, *, is_owner: bool) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    day_start = shanghai_day_start_utc(now)
    owner_id = mount.owner_user_id or user.id
    rules = (await db.execute(select(InsightRule).where(
        InsightRule.tenant_id == user.tenant_id,
        InsightRule.mount_id == mount.id,
        InsightRule.owner_user_id == owner_id,
    ).order_by(InsightRule.created_at.desc()).limit(50))).scalars().all()
    items: list[dict[str, Any]] = []
    for rule in rules:
        today_runs = int(await db.scalar(select(func.count(InsightRun.id)).where(
            InsightRun.tenant_id == user.tenant_id, InsightRun.rule_id == rule.id, InsightRun.created_at >= day_start,
        )) or 0)
        item: dict[str, Any] = {
            'id': str(rule.id), 'name': rule.name, 'trigger_type': rule.trigger_type,
            'cron_expr': rule.cron_expr, 'is_enabled': rule.is_enabled,
            'last_run_at': rule.last_run_at, 'last_finding_at': rule.last_finding_at,
            'last_run_status': rule.last_run_status, 'last_finding_summary': '',
            'today_runs': today_runs, 'today_cap': max(1, rule.daily_max_runs or DEFAULT_DAILY_RULE_RUNS),
            'next_run_estimate': _next_cron_run(rule.cron_expr, now) if rule.trigger_type == 'cron' else None,
            'severity_threshold': rule.severity_threshold,
        }
        if is_owner:
            last_run = await db.scalar(select(InsightRun).where(
                InsightRun.tenant_id == user.tenant_id, InsightRun.rule_id == rule.id,
            ).order_by(InsightRun.created_at.desc()).limit(1))
            item['last_finding_summary'] = (last_run.finding_summary if last_run is not None else '')[:200]
            item['prompt_instruction'] = rule.prompt_instruction
            item['drawer_ids_json'] = [str(x) for x in (rule.drawer_ids_json or [])]
        items.append(item)
    bindings = (await db.execute(select(ChannelBinding).where(
        ChannelBinding.tenant_id == user.tenant_id,
        or_(ChannelBinding.primary_broadcaster_mount_id == mount.id,
            ChannelBinding.responder_mount_ids_json.contains([str(mount.id)])),
    ).order_by(ChannelBinding.id).limit(50))).scalars().all()
    cron_digests = [
        {
            'id': str(b.id), 'platform': b.platform, 'display_name': b.display_name,
            'enabled': b.enabled, 'cron_digest_expr': b.cron_digest_expr,
            'next_run_estimate': _next_cron_run(b.cron_digest_expr, now),
        }
        for b in bindings
        if b.cron_digest_expr
    ]
    return {'rules': items, 'channel_cron_digests': cron_digests}


async def _build_memories(mount: StewardMount, *, is_owner: bool) -> dict[str, Any]:
    if not is_owner:
        return {
            'restricted': True, 'items': [],
            'external_memory_status': 'not_connected',
            'note': '记忆本仅助手主人本人可见',
        }
    items: list[dict[str, Any]] = []
    for raw in mount.workstation_notes_json or []:
        if not isinstance(raw, dict):
            continue
        items.append({
            'id': str(raw.get('id') or ''),
            'text': str(raw.get('text') or '')[:1000],
            'source': raw.get('source') if raw.get('source') in ('user', 'assistant') else 'user',
            'created_at': raw.get('created_at') or '',
        })
    return {
        'restricted': False,
        'items': items,
        'external_memory_status': 'not_connected',
        'note': '尚未接入外部 Hermes 的 USER.md / MEMORY.md，待 P1 适配器穿透',
    }


async def _build_duty_logs(
    db: AsyncSession,
    user: User,
    mount: StewardMount,
    persona: AgentPersona | None,
    *,
    is_owner: bool,
) -> dict[str, Any]:
    rows = (await db.execute(select(AuditLog).where(
        AuditLog.tenant_id == user.tenant_id,
        or_(
            AuditLog.agent_token_id == mount.service_agent_token_id,
            and_(AuditLog.target_type == 'steward_mount', AuditLog.target_id == mount.id),
        ),
    ).order_by(AuditLog.occurred_at.desc()).limit(50))).scalars().all()
    drawer_cache: dict[uuid.UUID, tuple[str | None, str | None]] = {}
    logs: list[dict[str, Any]] = []
    for row in rows:
        action = str(row.action or '')
        label = ACTION_LABELS.get(action)
        if label is None:
            if action.startswith('insight.'):
                label = '触发洞察巡检'
            elif action.startswith('relay.'):
                label = '跨部门接力操作'
            elif action.startswith('skill.'):
                label = '技能库操作'
            else:
                label = '助手操作'
        drawer_id = None
        drawer_name = None
        if row.drawer_id is not None:
            if row.drawer_id not in drawer_cache:
                drawer = await db.scalar(select(Drawer).where(Drawer.tenant_id == user.tenant_id, Drawer.id == row.drawer_id))
                if drawer is not None:
                    acc = await resolve_drawer_access(db, user, drawer)
                    drawer_cache[row.drawer_id] = (drawer.name, 'view') if acc.allows('view_meta') else (None, None)
                else:
                    drawer_cache[row.drawer_id] = (None, None)
            visible_name, _ = drawer_cache[row.drawer_id]
            if visible_name is not None:
                drawer_id = str(row.drawer_id)
                drawer_name = visible_name
        safe_action = 'assistant.activity' if any(bad in action.lower() for bad in FORBIDDEN_DETAIL_KEYS) else action
        safe_result = str(row.result or '')
        if any(bad in safe_result.lower() for bad in ('token', 'secret', 'password', 'api_key')):
            safe_result = 'denied'
        safe_auth = 'assistant_delegate' if row.auth_mode == 'agent_token' else ('web' if row.auth_mode == 'web_session' else 'system')
        logs.append({
            'id': str(row.id),
            'action': safe_action,
            'action_label': label,
            'result': safe_result,
            'result_level': _result_level(safe_result),
            'occurred_at': row.occurred_at,
            'auth_mode': safe_auth,
            'drawer_id': drawer_id,
            'drawer_name': drawer_name,
            'detail': _safe_detail(row.detail_json) if is_owner else {},
        })
    now = datetime.now(timezone.utc)
    day_start = shanghai_day_start_utc(now)
    today_runs = int(await db.scalar(select(func.count(InsightRun.id)).where(
        InsightRun.tenant_id == user.tenant_id, InsightRun.mount_id == mount.id, InsightRun.created_at >= day_start,
    )) or 0)
    today_usage = int(await db.scalar(select(func.coalesce(func.sum(InsightRun.estimated_tokens), 0)).where(
        InsightRun.tenant_id == user.tenant_id, InsightRun.mount_id == mount.id, InsightRun.created_at >= day_start,
    )) or 0)
    return {
        'logs': logs,
        'today_insight_runs': today_runs,
        'today_estimated_usage': today_usage,
    }


@router.get('/{mount_id}/workstation')
async def get_workstation(
    mount_id: uuid.UUID,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    user = principal.user
    mount, persona, is_owner = await _load_mount(db, user, mount_id)
    identity = await _build_identity(db, user, mount, persona)
    skills = await _build_skills(db, persona, mount.id) if persona is not None else []
    schedules = await _build_schedules(db, user, mount, is_owner=is_owner)
    memories = await _build_memories(mount, is_owner=is_owner)
    duty_logs = await _build_duty_logs(db, user, mount, persona, is_owner=is_owner)
    return {
        'mount_id': str(mount.id),
        'is_owner': is_owner,
        'identity': identity,
        'skills': skills,
        'schedules': schedules,
        'memories': memories,
        'duty_logs': duty_logs,
    }


@router.put('/{mount_id}/workstation/skills')
async def update_workstation_skills(
    mount_id: uuid.UUID,
    body: SkillsUpdate,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    user = principal.user
    mount, persona, is_owner = await _load_mount(db, user, mount_id)
    if not is_owner:
        raise HTTPException(status_code=403, detail='仅助手主人可调整技能栏')
    if persona is None:
        raise HTTPException(status_code=404, detail='助手人设不存在')
    raw = body.skill_ids if body.skill_ids is not None else body.bound_skill_ids_json
    if raw is None:
        raise HTTPException(status_code=400, detail='请提供 skill_ids')
    cleaned: list[str] = []
    for item in raw:
        sid = str(item or '').strip()[:120]
        if sid and sid not in cleaned:
            cleaned.append(sid)
        if len(cleaned) >= 30:
            break
    persona.bound_skill_ids_json = list(cleaned)
    await record_audit(db, action='workstation.skills_updated', target_type='steward_mount', tenant_id=user.tenant_id,
                       actor_user_id=user.id, target_id=mount.id, detail_json={'skill_ids': cleaned})
    await db.commit()
    return {'skills': await _build_skills(db, persona, mount.id)}


@router.post('/{mount_id}/workstation/memories', status_code=status.HTTP_201_CREATED)
async def add_workstation_memory(
    mount_id: uuid.UUID,
    body: MemoryCreate,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    user = principal.user
    mount, _, is_owner = await _load_mount(db, user, mount_id)
    if not is_owner:
        raise HTTPException(status_code=403, detail='记忆本仅助手主人本人可见和编辑')
    text = (body.text or '').strip()
    if not text:
        raise HTTPException(status_code=400, detail='记忆内容不能为空')
    notes = [dict(x) for x in (mount.workstation_notes_json or []) if isinstance(x, dict)]
    if len(notes) >= 200:
        raise HTTPException(status_code=400, detail='记忆本最多保存 200 条，请先忘记旧记忆')
    source = body.source if body.source in ('user', 'assistant') else 'user'
    note = {'id': uuid.uuid4().hex[:12], 'text': text[:1000], 'source': source, 'created_at': datetime.now(timezone.utc).isoformat()}
    notes.append(note)
    mount.workstation_notes_json = notes
    await record_audit(db, action='workstation.memory_add', target_type='steward_mount', tenant_id=user.tenant_id,
                       actor_user_id=user.id, target_id=mount.id, detail_json={'note_id': note['id'], 'source': source})
    await db.commit()
    return {'note': note, 'item': note, 'items': notes, 'external_memory_status': 'not_connected'}


@router.delete('/{mount_id}/workstation/memories/{note_id}')
async def forget_workstation_memory(
    mount_id: uuid.UUID,
    note_id: str,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    user = principal.user
    mount, _, is_owner = await _load_mount(db, user, mount_id)
    if not is_owner:
        raise HTTPException(status_code=403, detail='记忆本仅助手主人本人可见和编辑')
    notes = [dict(x) for x in (mount.workstation_notes_json or []) if isinstance(x, dict)]
    remaining = [n for n in notes if str(n.get('id') or '') != note_id]
    if len(remaining) == len(notes):
        raise HTTPException(status_code=404, detail='记忆条目不存在')
    mount.workstation_notes_json = remaining
    await record_audit(db, action='workstation.memory_forget', target_type='steward_mount', tenant_id=user.tenant_id,
                       actor_user_id=user.id, target_id=mount.id, detail_json={'note_id': note_id, 'forgotten': 1})
    await db.commit()
    return {'deleted': True, 'forgotten': True, 'note_id': note_id, 'items': remaining}
