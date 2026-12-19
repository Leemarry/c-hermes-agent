"""Company skill library: distill, review, browse, clone with zero inheritance."""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_permission, require_web_session
from app.core.security import encrypt_secret, generate_agent_token
from app.db.session import get_db
from app.models.enterprise import InsightRule, SkillPackage
from app.models.org import User
from app.models.steward import AgentAssignment, AgentChannelAccount, AgentPersona, StewardMount
from app.models.tenant import Tenant
from app.models.wiki_and_ai import AgentToken, AiModelProvider
from app.services.audit_service import record_audit
from app.services.event_service import publish_event
from app.services.permission_service import AuthPrincipal
from app.services.admin_rbac_service import resolve_user_permissions
from app.services.skill_library_service import (
    CATEGORIES, ROLE_PRESETS, build_distill_preview, get_mount_for_distill,
    get_tenant_extra_keywords, has_blocking_secret, redact_package_payload,
    sanitize_package_payload, scan_package_payload, serialize_package,
)
from app.services.digest_service import validate_cron

router = APIRouter(prefix='/skill-library', tags=['Skill Library'])


class DistillPreviewRequest(BaseModel):
    mount_id: uuid.UUID
    redact: bool = False


class PackageWrite(BaseModel):
    package_id: uuid.UUID | None = None
    slug: str | None = Field(default=None, max_length=120)
    name: str = Field(..., min_length=1, max_length=120)
    category: str = 'general'
    summary: str = Field(default='', max_length=400)
    source_mount_id: uuid.UUID | None = None
    role_preset: str = 'default'
    role_md_template: str = Field(default='', max_length=20000)
    skills_json: list[dict] = Field(default_factory=list)
    quick_prompts_json: list[str] = Field(default_factory=list, max_length=10)
    patrol_templates_json: list[dict] = Field(default_factory=list)
    recommended_model_slot: str = 'text_llm'
    tags_json: list[str] = Field(default_factory=list)
    confirm_redacted: bool = False
    submit_for_review: bool = False


class ReviewRequest(BaseModel):
    decision: str
    note: str = Field(default='', max_length=1000)


class CloneRequest(BaseModel):
    assistant_name: str = Field(..., min_length=1, max_length=120)
    preferred_model_id: uuid.UUID | None = None


async def _can_review(db: AsyncSession, principal: AuthPrincipal) -> bool:
    return 'skill.library.review' in set(await resolve_user_permissions(db, principal.user))


async def _author_names(db: AsyncSession, tenant_id: uuid.UUID, user_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not user_ids:
        return {}
    rows = (await db.execute(select(User.id, User.display_name).where(User.tenant_id == tenant_id, User.id.in_(list(user_ids))))).all()
    return {row[0]: row[1] for row in rows}


async def _ensure_unique_slug(db: AsyncSession, tenant_id: uuid.UUID, raw: str | None, name: str, exclude_id: uuid.UUID | None = None) -> str:
    base = re.sub(r'[^a-z0-9]+', '-', (raw or name).strip().lower()).strip('-')[:90]
    if not base or len(base) < 2:
        base = f'pkg-{uuid.uuid4().hex[:8]}'
    candidate = base
    for idx in range(1, 100):
        stmt = select(SkillPackage.id).where(SkillPackage.tenant_id == tenant_id, SkillPackage.slug == candidate)
        if exclude_id is not None:
            stmt = stmt.where(SkillPackage.id != exclude_id)
        if await db.scalar(stmt) is None:
            return candidate
        candidate = f'{base[:80]}-{idx + 1}'
    return f'{base[:75]}-{uuid.uuid4().hex[:6]}'


async def _stripped_fields_for_mount(db: AsyncSession, mount: StewardMount, persona: AgentPersona | None) -> list[str]:
    accounts = (await db.execute(select(AgentChannelAccount.id).where(AgentChannelAccount.tenant_id == mount.tenant_id, AgentChannelAccount.mount_id == mount.id))).scalars().all()
    fields: list[str] = []
    if persona is not None and persona.default_drawer_ids_json:
        fields.append('default_drawer_ids_json')
    if mount.model_override_json:
        fields.append('model_override_json')
    fields.extend(['service_agent_token_id', 'agent_tokens'])
    if accounts:
        fields.append('feishu_credentials')
    if mount.workstation_notes_json:
        fields.append('workstation_memories')
    return fields


@router.post('/distill-preview')
async def distill_preview(body: DistillPreviewRequest, principal: AuthPrincipal = Depends(require_permission('skill.library.submit')), _: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    mount = await get_mount_for_distill(db, principal.user, body.mount_id)
    persona = await db.scalar(select(AgentPersona).where(AgentPersona.tenant_id == principal.tenant_id, AgentPersona.id == mount.persona_id, AgentPersona.deleted_at.is_(None)))
    keywords = await get_tenant_extra_keywords(db, principal.tenant_id)
    preview = await build_distill_preview(db, mount=mount, persona=persona, extra_keywords=keywords)
    if body.redact:
        draft = redact_package_payload(preview['draft'], keywords)
        findings = scan_package_payload(draft, keywords)
        preview['draft'] = draft
        preview['findings'] = findings
        preview['has_blocking_secret'] = has_blocking_secret(findings)
    return preview


@router.post('/packages', status_code=status.HTTP_201_CREATED)
async def create_or_submit_package(body: PackageWrite, principal: AuthPrincipal = Depends(require_permission('skill.library.submit')), _: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    raw = body.model_dump(exclude={'package_id', 'slug', 'confirm_redacted', 'submit_for_review'})
    existing_pkg: SkillPackage | None = None
    if body.package_id is not None:
        existing_pkg = await db.scalar(select(SkillPackage).where(SkillPackage.tenant_id == principal.tenant_id, SkillPackage.id == body.package_id, SkillPackage.author_user_id == principal.user.id).with_for_update())
        if existing_pkg is None:
            raise HTTPException(status_code=404, detail='技能包不存在或无权编辑')
        if existing_pkg.status not in ('draft', 'rejected'):
            raise HTTPException(status_code=409, detail='仅草稿或已驳回的技能包可修改')
    cleaned = sanitize_package_payload(raw)
    if not cleaned['name']:
        raise HTTPException(status_code=400, detail='技能包名称不能为空')
    stripped_fields: list[str] = []
    if body.source_mount_id is not None:
        mount = await get_mount_for_distill(db, principal.user, body.source_mount_id)
        persona = await db.scalar(select(AgentPersona).where(AgentPersona.tenant_id == principal.tenant_id, AgentPersona.id == mount.persona_id, AgentPersona.deleted_at.is_(None)))
        stripped_fields = await _stripped_fields_for_mount(db, mount, persona)
        source_mount_id = mount.id
    else:
        stripped_fields = ['default_drawer_ids_json', 'model_override_json', 'service_agent_token_id', 'agent_tokens', 'feishu_credentials']
        source_mount_id = existing_pkg.source_mount_id if existing_pkg is not None else None
    keywords = await get_tenant_extra_keywords(db, principal.tenant_id)
    findings = scan_package_payload(cleaned, keywords)
    blocking = has_blocking_secret(findings)
    if body.submit_for_review:
        if blocking:
            raise HTTPException(status_code=400, detail='检测到疑似密钥 / Token / 带密码链接，禁止提交审核，请先清除或点击「自动替换脱敏占位符」')
        if not body.confirm_redacted:
            raise HTTPException(status_code=400, detail='请先确认已核对脱敏扫描结果（confirm_redacted=true）后再提交审核')
    report = {'stripped_fields': stripped_fields, 'findings': findings, 'confirmed_by_author': bool(body.confirm_redacted)}
    target_status = 'pending_review' if body.submit_for_review else 'draft'
    if existing_pkg is not None:
        pkg = existing_pkg
        slug = pkg.slug
        pkg.name = cleaned['name']; pkg.category = cleaned['category']; pkg.summary = cleaned['summary']
        pkg.source_mount_id = source_mount_id; pkg.role_preset = cleaned['role_preset']; pkg.role_md_template = cleaned['role_md_template']
        pkg.skills_json = cleaned['skills_json']; pkg.quick_prompts_json = cleaned['quick_prompts_json']; pkg.patrol_templates_json = cleaned['patrol_templates_json']
        pkg.recommended_model_slot = cleaned['recommended_model_slot']; pkg.tags_json = cleaned['tags_json']; pkg.redaction_report_json = report
        pkg.status = target_status
        if target_status == 'pending_review':
            pkg.review_note = ''
    else:
        slug = await _ensure_unique_slug(db, principal.tenant_id, body.slug, cleaned['name'])
        pkg = SkillPackage(tenant_id=principal.tenant_id, slug=slug, author_user_id=principal.user.id, source_mount_id=source_mount_id, **cleaned, redaction_report_json=report, status=target_status)
        db.add(pkg)
    await db.flush()
    await record_audit(db, action='skill.package_create', target_type='skill_package', tenant_id=principal.tenant_id, actor_user_id=principal.user.id, target_id=pkg.id, detail_json={'name': pkg.name, 'status': pkg.status, 'updated': existing_pkg is not None, 'slug': pkg.slug}, ip_address=principal.ip_address)
    if body.submit_for_review:
        await record_audit(db, action='skill.package_submit', target_type='skill_package', tenant_id=principal.tenant_id, actor_user_id=principal.user.id, target_id=pkg.id, detail_json={'name': pkg.name, 'findings_count': len(findings), 'stripped_fields': stripped_fields}, ip_address=principal.ip_address)
    await db.commit()
    return serialize_package(pkg, author_name=principal.user.display_name)


@router.get('/packages')
async def list_packages(status_filter: str | None = Query(default='published', alias='status'), mine: bool = Query(default=False), category: str | None = Query(default=None), q: str | None = Query(default=None), principal: AuthPrincipal = Depends(require_permission('skill.library.submit')), db: AsyncSession = Depends(get_db)):
    reviewer = await _can_review(db, principal)
    effective_status = status_filter or 'published'
    stmt = select(SkillPackage).where(SkillPackage.tenant_id == principal.tenant_id)
    if mine:
        stmt = stmt.where(SkillPackage.author_user_id == principal.user.id)
        if effective_status != 'all':
            stmt = stmt.where(SkillPackage.status == effective_status)
    else:
        if effective_status == 'all':
            if not reviewer:
                raise HTTPException(status_code=403, detail='仅技能库审核员可查看全部状态投稿')
        else:
            if effective_status != 'published' and not reviewer:
                raise HTTPException(status_code=403, detail='仅技能库审核员可查看待审或非公开投稿')
            stmt = stmt.where(SkillPackage.status == effective_status)
    if category:
        stmt = stmt.where(SkillPackage.category == category)
    if q:
        like = f'%{q.strip()[:100]}%'
        stmt = stmt.where(or_(SkillPackage.name.ilike(like), SkillPackage.summary.ilike(like), SkillPackage.slug.ilike(like)))
    rows = (await db.scalars(stmt.order_by(SkillPackage.published_at.desc().nullslast(), SkillPackage.updated_at.desc()).limit(200))).all()
    names = await _author_names(db, principal.tenant_id, {r.author_user_id for r in rows})
    return [serialize_package(r, author_name=names.get(r.author_user_id, '')) for r in rows]


@router.get('/packages/{package_id}')
async def get_package(package_id: uuid.UUID, principal: AuthPrincipal = Depends(require_permission('skill.library.submit')), db: AsyncSession = Depends(get_db)):
    pkg = await db.scalar(select(SkillPackage).where(SkillPackage.tenant_id == principal.tenant_id, SkillPackage.id == package_id))
    if pkg is None:
        raise HTTPException(status_code=404, detail='技能包不存在')
    if pkg.status != 'published':
        if pkg.author_user_id != principal.user.id and not await _can_review(db, principal):
            raise HTTPException(status_code=403, detail='无权查看未公开的技能包')
    names = await _author_names(db, principal.tenant_id, {pkg.author_user_id})
    return serialize_package(pkg, author_name=names.get(pkg.author_user_id, ''))


@router.post('/packages/{package_id}/review')
async def review_package(package_id: uuid.UUID, body: ReviewRequest, principal: AuthPrincipal = Depends(require_permission('skill.library.review')), _: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    if body.decision not in ('approve', 'reject', 'archive'):
        raise HTTPException(status_code=400, detail='decision 仅支持 approve / reject / archive')
    pkg = await db.scalar(select(SkillPackage).where(SkillPackage.tenant_id == principal.tenant_id, SkillPackage.id == package_id).with_for_update())
    if pkg is None:
        raise HTTPException(status_code=404, detail='技能包不存在')
    now = datetime.now(timezone.utc)
    if body.decision in ('approve', 'reject'):
        if pkg.status != 'pending_review':
            raise HTTPException(status_code=409, detail=f'仅待审核（pending_review）状态可审批；当前状态：{pkg.status}')
        if body.decision == 'approve':
            pkg.status = 'published'; pkg.published_at = now; pkg.reviewer_user_id = principal.user.id; pkg.review_note = body.note
        else:
            pkg.status = 'rejected'; pkg.reviewer_user_id = principal.user.id; pkg.review_note = body.note
        audit_action = 'skill.package_review'
    else:
        if pkg.status == 'archived':
            raise HTTPException(status_code=409, detail='技能包已归档')
        pkg.status = 'archived'; pkg.reviewer_user_id = principal.user.id; pkg.review_note = body.note
        audit_action = 'skill.package_archive'
    await db.flush()
    await record_audit(db, action=audit_action, target_type='skill_package', tenant_id=principal.tenant_id, actor_user_id=principal.user.id, target_id=pkg.id, detail_json={'decision': body.decision, 'status': pkg.status, 'note': body.note}, ip_address=principal.ip_address)
    if pkg.author_user_id != principal.user.id:
        label = {'approve': '已通过并上架', 'reject': '已驳回', 'archive': '已归档下架'}[body.decision]
        await publish_event(db, event_type='skill.package_reviewed', summary=f'技能包《{pkg.name}》{label}。' + (f'审核意见：{body.note[:120]}' if body.note else ''), recipient_user_ids=[pkg.author_user_id], context={'package_id': str(pkg.id), 'decision': body.decision}, notify_mode='members')
    await db.commit()
    names = await _author_names(db, principal.tenant_id, {pkg.author_user_id})
    return serialize_package(pkg, author_name=names.get(pkg.author_user_id, ''))


@router.post('/packages/{package_id}/clone', status_code=status.HTTP_201_CREATED)
async def clone_package(package_id: uuid.UUID, body: CloneRequest, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    tenant = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id).with_for_update())
    if tenant is None or tenant.status != 'active':
        raise HTTPException(status_code=403, detail='租户不存在或已停用')
    if principal.user.global_role != 'super_admin' and not tenant.allow_employee_create_agent:
        raise HTTPException(status_code=403, detail='当前租户未允许员工自建 Agent，无法克隆')
    pkg = await db.scalar(select(SkillPackage).where(SkillPackage.tenant_id == principal.tenant_id, SkillPackage.id == package_id).with_for_update())
    if pkg is None:
        raise HTTPException(status_code=404, detail='技能包不存在')
    if pkg.status != 'published':
        raise HTTPException(status_code=409, detail='仅已上架（published）的技能包可克隆')
    current_count = await db.scalar(select(func.count()).select_from(StewardMount).where(StewardMount.tenant_id == principal.tenant_id, StewardMount.deleted_at.is_(None))) or 0
    if current_count >= tenant.max_agents:
        raise HTTPException(status_code=400, detail='租户 Agent 配额已满，无法克隆新助手')
    selected_provider_id = None
    if body.preferred_model_id is not None:
        selected_provider_id = await db.scalar(select(AiModelProvider.id).where(AiModelProvider.tenant_id == principal.tenant_id, AiModelProvider.id == body.preferred_model_id))
        if selected_provider_id is None:
            raise HTTPException(status_code=404, detail='模型配置不存在')
    else:
        selected_provider_id = await db.scalar(select(AiModelProvider.id).where(AiModelProvider.tenant_id == principal.tenant_id, AiModelProvider.capability_slot == pkg.recommended_model_slot).order_by(AiModelProvider.is_default.desc(), AiModelProvider.updated_at.desc()).limit(1))
    skill_items = pkg.skills_json if isinstance(pkg.skills_json, list) else []
    skill_ids = [str(item.get('id')) for item in skill_items if isinstance(item, dict) and str(item.get('id') or '').strip()][:20]
    role_preset = pkg.role_preset if pkg.role_preset in ROLE_PRESETS else 'default'
    persona = AgentPersona(
        tenant_id=principal.tenant_id, owner_scope='user_personal', owner_user_id=principal.user.id,
        name=body.assistant_name.strip(), avatar='', role_preset=role_preset,
        system_prompt=(pkg.role_md_template or '')[:20000], bound_skill_ids_json=skill_ids,
        preferred_model_id=selected_provider_id, default_drawer_ids_json=[], allowed_extension_slots_json=[], status='active',
    )
    db.add(persona); await db.flush()
    raw_token, token_hash = generate_agent_token()
    token = AgentToken(tenant_id=principal.tenant_id, user_id=principal.user.id, name=f'{body.assistant_name.strip()} 专用令牌'[:120], agent_type='custom', token_hash=token_hash, token_secret_encrypted=encrypt_secret(raw_token), is_active=True, expires_at=None)
    db.add(token); await db.flush()
    mount = StewardMount(
        tenant_id=principal.tenant_id, name=body.assistant_name.strip(), mount_scope='user_personal_hosted', runtime_type='self_runtime',
        persona_id=persona.id, service_agent_token_id=token.id, owner_user_id=principal.user.id,
        model_provider_id=selected_provider_id, model_override_json={}, entry_modes_json=['dm', 'group'],
        allowed_scopes_json=[], allowed_extension_slots_json=[], status='active', workstation_notes_json=[],
    )
    db.add(mount); await db.flush()
    db.add(AgentAssignment(tenant_id=principal.tenant_id, mount_id=mount.id, user_id=principal.user.id, role='owner', assigned_by=principal.user.id))
    created_rule_ids: list[str] = []
    patrols = pkg.patrol_templates_json if isinstance(pkg.patrol_templates_json, list) else []
    for tpl in patrols[:10]:
        if not isinstance(tpl, dict):
            continue
        trigger_type = 'cron' if str(tpl.get('trigger_type') or 'cron') == 'cron' else 'event'
        cron_expr = str(tpl.get('cron_expr') or '').strip()[:64] or None
        if trigger_type == 'cron' and not validate_cron(cron_expr or ''):
            trigger_type, cron_expr = 'event', None
        severity = str(tpl.get('severity_threshold') or 'warning')
        if severity not in ('info', 'warning', 'high'):
            severity = 'warning'
        instruction = str(tpl.get('prompt_instruction') or '')[:1000]
        rule = InsightRule(
            tenant_id=principal.tenant_id, owner_user_id=principal.user.id, mount_id=mount.id,
            name=str(tpl.get('name') or f'{pkg.name} 巡检草稿')[:120], trigger_type=trigger_type,
            event_types_json=[str(x)[:64] for x in (tpl.get('event_types_json') or ['asset.uploaded', 'asset.new_version']) if str(x).strip()][:10],
            cron_expr=cron_expr, drawer_ids_json=[], keywords_json=[str(x).strip()[:64] for x in (tpl.get('keywords_json') or []) if str(x).strip()][:20],
            prompt_instruction=instruction, skill_id=None, severity_threshold=severity,
            skip_if_empty=bool(tpl.get('skip_if_empty', True)), notify_channels_json=['in_app'],
            target_group_binding_id=None, cooldown_minutes=30, daily_max_runs=20, is_enabled=False, last_run_status='never',
        )
        db.add(rule); await db.flush(); created_rule_ids.append(str(rule.id))
    pkg.clone_count = int(pkg.clone_count or 0) + 1
    await db.flush()
    await record_audit(db, action='skill.package_clone', target_type='steward_mount', tenant_id=principal.tenant_id, actor_user_id=principal.user.id, agent_token_id=token.id, target_id=mount.id, detail_json={'package_id': str(pkg.id), 'clone_count': pkg.clone_count, 'zero_inheritance': True, 'default_drawer_ids': [], 'delegation_grants': 0, 'draft_rule_ids': created_rule_ids}, ip_address=principal.ip_address)
    await db.commit()
    return {
        'mount_id': str(mount.id), 'package_id': str(pkg.id), 'assistant_name': mount.name,
        'clone_count': pkg.clone_count, 'draft_rule_ids': created_rule_ids,
        'next_steps': [{'key': 'drawers', 'label': '去选授权抽屉'}, {'key': 'feishu', 'label': '去绑飞书'}, {'key': 'insights', 'label': '去开启巡检'}],
    }


@router.delete('/packages/{package_id}')
async def delete_or_archive_package(package_id: uuid.UUID, principal: AuthPrincipal = Depends(require_permission('skill.library.submit')), _: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    pkg = await db.scalar(select(SkillPackage).where(SkillPackage.tenant_id == principal.tenant_id, SkillPackage.id == package_id).with_for_update())
    if pkg is None:
        raise HTTPException(status_code=404, detail='技能包不存在')
    reviewer = await _can_review(db, principal)
    if pkg.author_user_id == principal.user.id and pkg.status in ('draft', 'rejected'):
        await db.delete(pkg)
        await record_audit(db, action='skill.package_archive', target_type='skill_package', tenant_id=principal.tenant_id, actor_user_id=principal.user.id, target_id=package_id, detail_json={'hard_deleted': True, 'previous_status': 'draft_or_rejected'}, ip_address=principal.ip_address)
        await db.commit()
        return {'status': 'deleted'}
    if reviewer:
        if pkg.status == 'archived':
            return {'status': 'archived'}
        pkg.status = 'archived'; pkg.reviewer_user_id = principal.user.id
        await record_audit(db, action='skill.package_archive', target_type='skill_package', tenant_id=principal.tenant_id, actor_user_id=principal.user.id, target_id=package_id, detail_json={'hard_deleted': False, 'status': 'archived'}, ip_address=principal.ip_address)
        await db.commit()
        return {'status': 'archived'}
    raise HTTPException(status_code=403, detail='仅作者可删除草稿/驳回投稿，或由审核员归档')
