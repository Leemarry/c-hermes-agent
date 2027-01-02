"""Company skill library: distill, review, browse, clone with zero inheritance."""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import require_permission, require_web_session
from app.core.security import encrypt_secret, generate_agent_token
from app.db.session import get_db
from app.models.enterprise import InsightRule, SkillPackage
from app.models.org import User
from app.models.steward import AgentAssignment, AgentChannelAccount, AgentPersona, StewardMount
from app.models.tenant import Tenant
from app.models.wiki_and_ai import AgentToken, AiModelProvider
from app.services.admin_rbac_service import resolve_user_permissions
from app.services.audit_service import record_audit
from app.services.digest_service import validate_cron
from app.services.event_service import publish_event
from app.services.permission_service import AuthPrincipal
from app.services.skill_library_service import ROLE_PRESETS, build_distill_preview, get_mount_for_distill, get_tenant_extra_keywords, has_blocking_secret, redact_package_payload, sanitize_package_payload, scan_package_payload, serialize_package
from app.services.steward_service import check_mount_quota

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
    engineering_spec: dict | None = None
    confirm_redacted: bool = False
    submit_for_review: bool = False


class ReviewRequest(BaseModel):
    decision: str
    note: str = Field(default='', max_length=1000)


class CloneRequest(BaseModel):
    assistant_name: str = Field(..., min_length=1, max_length=120)
    preferred_model_id: uuid.UUID | None = None


class WorkshopScaffoldRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    sop_text: str = Field(..., min_length=1, max_length=20000)
    category: str = 'general'
    required_scopes: list[str] = Field(default_factory=lambda: ['kb:search'], max_length=16)
    positive_cases: list[str] = Field(default_factory=list, max_length=10)
    negative_cases: list[str] = Field(default_factory=list, max_length=10)


class WorkshopPreflightRequest(BaseModel):
    slug: str = Field(default='draft-skill', min_length=1, max_length=120)
    version_num: int = Field(default=1, ge=1, le=999)
    entrypoint_md: str = Field(default='', max_length=12000)
    role_md_template: str = Field(default='', max_length=20000)
    skills_json: list[dict] = Field(default_factory=list)
    required_scopes: list[str] = Field(default_factory=list, max_length=20)
    evals: dict = Field(default_factory=dict)


class SkillTrialRequest(BaseModel):
    test_queries: list[str] = Field(default_factory=list, max_length=10)


class NewVersionRequest(BaseModel):
    summary: str | None = Field(default=None, max_length=400)
    role_md_template: str | None = Field(default=None, max_length=20000)
    skills_json: list[dict] | None = None
    engineering_spec: dict | None = None
    confirm_redacted: bool = False
    submit_for_review: bool = False


async def _can_review(db: AsyncSession, principal: AuthPrincipal) -> bool:
    return 'skill.library.review' in set(await resolve_user_permissions(db, principal.user))


async def _author_names(db: AsyncSession, tenant_id: uuid.UUID, user_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    return dict((await db.execute(select(User.id, User.display_name).where(User.tenant_id == tenant_id, User.id.in_(list(user_ids))))).all()) if user_ids else {}


async def _audit_pkg(db: AsyncSession, principal: AuthPrincipal, action: str, target_type: str, target_id: uuid.UUID, detail: dict, *, agent_token_id: uuid.UUID | None = None) -> None:
    await record_audit(db, action=action, target_type=target_type, tenant_id=principal.tenant_id, actor_user_id=principal.user.id, agent_token_id=agent_token_id, target_id=target_id, detail_json=detail, ip_address=principal.ip_address)


async def _ensure_unique_slug(db: AsyncSession, tenant_id: uuid.UUID, raw: str | None, name: str, exclude_id: uuid.UUID | None = None) -> str:
    base = re.sub(r'[^a-z0-9]+', '-', (raw or name).strip().lower()).strip('-')[:90]
    base = base if len(base) >= 2 else f'pkg-{uuid.uuid4().hex[:8]}'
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
    has_acc = bool((await db.execute(select(AgentChannelAccount.id).where(AgentChannelAccount.tenant_id == mount.tenant_id, AgentChannelAccount.mount_id == mount.id))).scalars().all())
    return [*(['default_drawer_ids_json'] if persona and persona.default_drawer_ids_json else []), *(['model_override_json'] if mount.model_override_json else []), 'service_agent_token_id', 'agent_tokens', *(['feishu_credentials'] if has_acc else []), 'workstation_memories']


@router.post('/workshop/scaffold')
async def workshop_scaffold(
    body: WorkshopScaffoldRequest,
    principal: AuthPrincipal = Depends(require_permission('skill.library.submit')),
    _: AuthPrincipal = Depends(require_web_session),
):
    from app.services.skill_spec_service import build_and_validate_skill_spec, scaffold_skill_draft

    draft = scaffold_skill_draft(
        name=body.name,
        sop_text=body.sop_text,
        category=body.category,
        required_scopes=body.required_scopes,
        positive_cases=body.positive_cases,
        negative_cases=body.negative_cases,
    )
    es = draft['engineering_spec']
    preflight = build_and_validate_skill_spec(
        slug=re.sub(r'[^a-z0-9]+', '-', body.name.lower()).strip('-')[:60] or 'draft-skill',
        version_num=1,
        entrypoint_md=es['entrypoint_md'],
        skills_json=draft['skills_json'],
        evals=es['evals'],
        required_scopes=es['required_scopes'],
        extra_texts=[draft['role_md_template']],
    )
    return {'draft': draft, 'preflight': preflight}


@router.post('/workshop/preflight')
async def workshop_preflight(
    body: WorkshopPreflightRequest,
    principal: AuthPrincipal = Depends(require_permission('skill.library.submit')),
    _: AuthPrincipal = Depends(require_web_session),
):
    from app.services.skill_spec_service import build_and_validate_skill_spec

    return build_and_validate_skill_spec(
        slug=body.slug,
        version_num=body.version_num,
        entrypoint_md=body.entrypoint_md,
        skills_json=body.skills_json,
        evals=body.evals,
        required_scopes=body.required_scopes,
        extra_texts=[body.role_md_template],
    )


@router.post('/distill-preview')
async def distill_preview(body: DistillPreviewRequest, principal: AuthPrincipal = Depends(require_permission('skill.library.submit')), _: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    mount = await get_mount_for_distill(db, principal.user, body.mount_id)
    persona = await db.scalar(select(AgentPersona).where(AgentPersona.tenant_id == principal.tenant_id, AgentPersona.id == mount.persona_id, AgentPersona.deleted_at.is_(None)))
    keywords = await get_tenant_extra_keywords(db, principal.tenant_id)
    preview = await build_distill_preview(db, mount=mount, persona=persona, extra_keywords=keywords)
    if body.redact:
        draft = redact_package_payload(preview['draft'], keywords)
        findings = scan_package_payload(draft, keywords)
        preview.update(draft=draft, findings=findings, has_blocking_secret=has_blocking_secret(findings))
    return preview


@router.post('/packages', status_code=status.HTTP_201_CREATED)
async def create_or_submit_package(body: PackageWrite, principal: AuthPrincipal = Depends(require_permission('skill.library.submit')), _: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    raw = body.model_dump(exclude={'package_id', 'slug', 'engineering_spec', 'confirm_redacted', 'submit_for_review'})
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
    if body.source_mount_id is not None:
        mount = await get_mount_for_distill(db, principal.user, body.source_mount_id)
        persona = await db.scalar(select(AgentPersona).where(AgentPersona.tenant_id == principal.tenant_id, AgentPersona.id == mount.persona_id, AgentPersona.deleted_at.is_(None)))
        stripped_fields, source_mount_id = await _stripped_fields_for_mount(db, mount, persona), mount.id
    else:
        stripped_fields = ['default_drawer_ids_json', 'model_override_json', 'service_agent_token_id', 'agent_tokens', 'feishu_credentials']
        source_mount_id = existing_pkg.source_mount_id if existing_pkg is not None else None
    keywords = await get_tenant_extra_keywords(db, principal.tenant_id)
    findings = scan_package_payload(cleaned, keywords)
    if body.submit_for_review:
        if has_blocking_secret(findings):
            raise HTTPException(status_code=400, detail='检测到疑似密钥 / Token / 带密码链接，禁止提交审核，请先清除或点击「自动替换脱敏占位符」')
        if not body.confirm_redacted:
            raise HTTPException(status_code=400, detail='请先确认已核对脱敏扫描结果（confirm_redacted=true）后再提交审核')
    report, target_status = {'stripped_fields': stripped_fields, 'findings': findings, 'confirmed_by_author': bool(body.confirm_redacted)}, ('pending_review' if body.submit_for_review else 'draft')
    resolved_slug = existing_pkg.slug if existing_pkg is not None else await _ensure_unique_slug(db, principal.tenant_id, body.slug, cleaned['name'])
    spec_json: dict = dict(existing_pkg.engineering_spec_json or {}) if existing_pkg is not None else {}
    if body.engineering_spec is not None:
        from app.services.skill_spec_service import build_and_validate_skill_spec

        next_ver = (existing_pkg.version_num if existing_pkg is not None else 1)
        spec_result = build_and_validate_skill_spec(
            slug=resolved_slug,
            version_num=next_ver,
            entrypoint_md=str(body.engineering_spec.get('entrypoint_md') or ''),
            skills_json=cleaned.get('skills_json'),
            evals=body.engineering_spec.get('evals') if isinstance(body.engineering_spec.get('evals'), dict) else None,
            required_scopes=list(body.engineering_spec.get('required_scopes') or []) if isinstance(body.engineering_spec.get('required_scopes'), list) else None,
            extra_texts=[cleaned.get('role_md_template') or ''],
        )
        if body.submit_for_review and not spec_result['valid']:
            raise HTTPException(
                status_code=400,
                detail='技能工程化四件套校验未通过：' + '；'.join(spec_result['errors']),
            )
        prev_history = list((spec_json or {}).get('version_history') or [])
        spec_json = {**spec_result, 'version_history': prev_history}
    if existing_pkg is not None:
        pkg = existing_pkg
        for k, v in cleaned.items():
            setattr(pkg, k, v)
        pkg.source_mount_id, pkg.redaction_report_json, pkg.engineering_spec_json, pkg.status = source_mount_id, report, spec_json, target_status
        if target_status == 'pending_review':
            pkg.review_note = ''
    else:
        pkg = SkillPackage(tenant_id=principal.tenant_id, slug=resolved_slug, author_user_id=principal.user.id, source_mount_id=source_mount_id, **cleaned, redaction_report_json=report, engineering_spec_json=spec_json, status=target_status)
        db.add(pkg)
    await db.flush()
    await _audit_pkg(db, principal, 'skill.package_create', 'skill_package', pkg.id, {'name': pkg.name, 'status': pkg.status, 'updated': existing_pkg is not None, 'slug': pkg.slug})
    if body.submit_for_review:
        await _audit_pkg(db, principal, 'skill.package_submit', 'skill_package', pkg.id, {'name': pkg.name, 'findings_count': len(findings), 'stripped_fields': stripped_fields})
    await db.commit()
    return serialize_package(pkg, author_name=principal.user.display_name)


@router.get('/packages')
async def list_packages(status_filter: str | None = Query(default='published', alias='status'), mine: bool = Query(default=False), category: str | None = Query(default=None), q: str | None = Query(default=None), principal: AuthPrincipal = Depends(require_permission('skill.library.submit')), db: AsyncSession = Depends(get_db)):
    reviewer, eff_status = await _can_review(db, principal), status_filter or 'published'
    stmt = select(SkillPackage).where(SkillPackage.tenant_id == principal.tenant_id)
    if mine:
        stmt = stmt.where(SkillPackage.author_user_id == principal.user.id)
        if eff_status != 'all':
            stmt = stmt.where(SkillPackage.status == eff_status)
    elif eff_status == 'all':
        if not reviewer:
            raise HTTPException(status_code=403, detail='仅技能库审核员可查看全部状态投稿')
    else:
        if eff_status != 'published' and not reviewer:
            raise HTTPException(status_code=403, detail='仅技能库审核员可查看待审或非公开投稿')
        stmt = stmt.where(SkillPackage.status == eff_status)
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
    if pkg.status != 'published' and pkg.author_user_id != principal.user.id and not await _can_review(db, principal):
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
    if body.decision in ('approve', 'reject'):
        if pkg.status != 'pending_review':
            raise HTTPException(status_code=409, detail=f'仅待审核（pending_review）状态可审批；当前状态：{pkg.status}')
        if body.decision == 'approve':
            spec_now = dict(pkg.engineering_spec_json or {})
            if spec_now:
                if not spec_now.get('valid'):
                    raise HTTPException(status_code=400, detail='该技能包未通过静态安全与工程化体检，禁止上架')
                manifest = spec_now.get('manifest') if isinstance(spec_now.get('manifest'), dict) else {}
                locked_sha = str(manifest.get('bundle_sha256') or '')
                history = list(spec_now.get('version_history') or [])
                history.append({
                    'version_num': int(pkg.version_num),
                    'bundle_sha256': locked_sha,
                    'published_at': datetime.now(timezone.utc).isoformat(),
                    'reviewer_user_id': str(principal.user.id),
                })
                spec_now['locked_sha256'] = locked_sha
                spec_now['version_history'] = history[-20:]
                pkg.engineering_spec_json = spec_now
            pkg.published_at = datetime.now(timezone.utc)
        pkg.status = 'published' if body.decision == 'approve' else 'rejected'
        audit_action = 'skill.package_review'
    else:
        if pkg.status == 'archived':
            raise HTTPException(status_code=409, detail='技能包已归档')
        pkg.status, audit_action = 'archived', 'skill.package_archive'
    pkg.reviewer_user_id, pkg.review_note = principal.user.id, body.note
    await db.flush()
    await _audit_pkg(db, principal, audit_action, 'skill_package', pkg.id, {'decision': body.decision, 'status': pkg.status, 'note': body.note})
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
    await check_mount_quota(db, principal)
    if body.preferred_model_id is not None:
        provider_id = await db.scalar(select(AiModelProvider.id).where(AiModelProvider.tenant_id == principal.tenant_id, AiModelProvider.id == body.preferred_model_id))
        if provider_id is None:
            raise HTTPException(status_code=404, detail='模型配置不存在')
    else:
        provider_id = await db.scalar(select(AiModelProvider.id).where(AiModelProvider.tenant_id == principal.tenant_id, AiModelProvider.capability_slot == pkg.recommended_model_slot).order_by(AiModelProvider.is_default.desc(), AiModelProvider.updated_at.desc()).limit(1))
    name = body.assistant_name.strip()
    skill_ids = [str(i.get('id')) for i in (pkg.skills_json if isinstance(pkg.skills_json, list) else []) if isinstance(i, dict) and str(i.get('id') or '').strip()][:20]
    persona = AgentPersona(tenant_id=principal.tenant_id, owner_scope='user_personal', owner_user_id=principal.user.id, name=name, avatar='', role_preset=pkg.role_preset if pkg.role_preset in ROLE_PRESETS else 'default', system_prompt=(pkg.role_md_template or '')[:20000], bound_skill_ids_json=skill_ids, preferred_model_id=provider_id, default_drawer_ids_json=[], allowed_extension_slots_json=[], status='active')
    db.add(persona)
    await db.flush()
    raw_token, token_hash = generate_agent_token()
    token = AgentToken(tenant_id=principal.tenant_id, user_id=principal.user.id, name=f'{name} 专用令牌'[:120], agent_type='custom', token_kind='mount_runtime', token_hash=token_hash, token_secret_encrypted=encrypt_secret(raw_token), is_active=True, expires_at=None)
    db.add(token)
    await db.flush()
    mount = StewardMount(tenant_id=principal.tenant_id, name=name, mount_scope='user_personal_hosted', runtime_type='self_runtime', persona_id=persona.id, service_agent_token_id=token.id, owner_user_id=principal.user.id, model_provider_id=provider_id, model_override_json={}, entry_modes_json=['dm', 'group'], allowed_scopes_json=[], allowed_extension_slots_json=[], status='active')
    db.add(mount)
    await db.flush()
    db.add(AgentAssignment(tenant_id=principal.tenant_id, mount_id=mount.id, user_id=principal.user.id, role='owner', assigned_by=principal.user.id))
    created_rule_ids: list[str] = []
    for tpl in (pkg.patrol_templates_json if isinstance(pkg.patrol_templates_json, list) else [])[:10]:
        if not isinstance(tpl, dict):
            continue
        ttype = 'cron' if str(tpl.get('trigger_type') or 'cron') == 'cron' else 'event'
        cron_expr = str(tpl.get('cron_expr') or '').strip()[:64] or None
        if ttype == 'cron' and not validate_cron(cron_expr or ''):
            ttype, cron_expr = 'event', None
        sev = str(tpl.get('severity_threshold') or 'warning')
        rule = InsightRule(tenant_id=principal.tenant_id, owner_user_id=principal.user.id, mount_id=mount.id, name=str(tpl.get('name') or f'{pkg.name} 巡检草稿')[:120], trigger_type=ttype, event_types_json=[str(x)[:64] for x in (tpl.get('event_types_json') or ['asset.uploaded', 'asset.new_version']) if str(x).strip()][:10], cron_expr=cron_expr, drawer_ids_json=[], keywords_json=[str(x).strip()[:64] for x in (tpl.get('keywords_json') or []) if str(x).strip()][:20], prompt_instruction=str(tpl.get('prompt_instruction') or '')[:1000], skill_id=None, severity_threshold=sev if sev in ('info', 'warning', 'high') else 'warning', skip_if_empty=bool(tpl.get('skip_if_empty', True)), notify_channels_json=['in_app'], target_group_binding_id=None, cooldown_minutes=30, daily_max_runs=20, is_enabled=False, last_run_status='never')
        db.add(rule)
        await db.flush()
        created_rule_ids.append(str(rule.id))
    pkg.clone_count = int(pkg.clone_count or 0) + 1
    await db.flush()
    await _audit_pkg(db, principal, 'skill.package_clone', 'steward_mount', mount.id, {'package_id': str(pkg.id), 'clone_count': pkg.clone_count, 'zero_inheritance': True, 'default_drawer_ids': [], 'delegation_grants': 0, 'draft_rule_ids': created_rule_ids}, agent_token_id=token.id)
    await db.commit()
    return {'mount_id': str(mount.id), 'package_id': str(pkg.id), 'assistant_name': mount.name, 'clone_count': pkg.clone_count, 'draft_rule_ids': created_rule_ids, 'next_steps': [{'key': 'drawers', 'label': '去选授权抽屉'}, {'key': 'feishu', 'label': '去绑飞书'}, {'key': 'insights', 'label': '去开启巡检'}]}


@router.post('/packages/{package_id}/trial')
async def trial_own_package(
    package_id: uuid.UUID,
    body: SkillTrialRequest,
    principal: AuthPrincipal = Depends(require_permission('skill.library.submit')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    """Author-only personal local trial of a draft/rejected/pending skill package before company publish."""
    from app.services.skill_spec_service import evaluate_skill_routing_evals, parse_entrypoint_sections

    pkg = await db.scalar(
        select(SkillPackage).where(SkillPackage.tenant_id == principal.tenant_id, SkillPackage.id == package_id)
    )
    if pkg is None:
        raise HTTPException(status_code=404, detail='技能包不存在')
    if pkg.author_user_id != principal.user.id and pkg.status != 'published':
        raise HTTPException(status_code=403, detail='未上架的个人草稿仅作者本人可试跑')

    spec = dict(pkg.engineering_spec_json or {})
    entrypoint_md = str(spec.get('entrypoint_md') or '')
    _, sections = parse_entrypoint_sections(entrypoint_md)
    queries = [q.strip() for q in body.test_queries if q and q.strip()]
    if not queries:
        evals = spec.get('evals') if isinstance(spec.get('evals'), dict) else {}
        queries = [str(x).strip() for x in (evals.get('positive_cases') or []) if str(x).strip()][:3]
    results = []
    for q in queries:
        ev = evaluate_skill_routing_evals(sections, {'positive_cases': [q], 'negative_cases': []})
        results.append({
            'query': q,
            'triggered': ev['positive_passed'] == 1,
            'reason': '命中「用于/仅当」且未触发「不要用于」' if ev['positive_passed'] == 1 else (ev['failures'][0]['reason'] if ev['failures'] else '未命中触发词'),
        })
    await _audit_pkg(
        db, principal, 'skill.package_trial', 'skill_package', pkg.id,
        {'status': pkg.status, 'version_num': pkg.version_num, 'queries_tested': len(results)},
    )
    await db.commit()
    return {
        'package_id': str(pkg.id),
        'name': pkg.name,
        'status': pkg.status,
        'version_num': pkg.version_num,
        'scope': 'personal_trial_only',
        'spec_valid': bool(spec.get('valid')) if spec else True,
        'bundle_sha256': str((spec.get('manifest') or {}).get('bundle_sha256') or ''),
        'results': results,
    }


@router.post('/packages/{package_id}/new-version')
async def bump_package_version(
    package_id: uuid.UUID,
    body: NewVersionRequest,
    principal: AuthPrincipal = Depends(require_permission('skill.library.submit')),
    _: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    """Create next version draft/PR on an existing author-owned package, preserving SHA-256 history."""
    from app.services.skill_spec_service import build_and_validate_skill_spec

    pkg = await db.scalar(
        select(SkillPackage).where(
            SkillPackage.tenant_id == principal.tenant_id,
            SkillPackage.id == package_id,
            SkillPackage.author_user_id == principal.user.id,
        ).with_for_update()
    )
    if pkg is None:
        raise HTTPException(status_code=404, detail='技能包不存在或无权发布新版本')
    if pkg.status not in ('published', 'rejected'):
        raise HTTPException(status_code=409, detail='仅已上架或已驳回的技能包可发起新版本迭代')

    prev_spec = dict(pkg.engineering_spec_json or {})
    history = list(prev_spec.get('version_history') or [])
    prev_sha = str((prev_spec.get('manifest') or {}).get('bundle_sha256') or '')
    if prev_sha and not any(int(h.get('version_num') or 0) == int(pkg.version_num) for h in history):
        history.append({
            'version_num': int(pkg.version_num),
            'bundle_sha256': prev_sha,
            'archived_at': datetime.now(timezone.utc).isoformat(),
        })

    next_ver = int(pkg.version_num or 1) + 1
    if body.summary is not None:
        pkg.summary = body.summary.strip()[:400]
    if body.role_md_template is not None:
        pkg.role_md_template = body.role_md_template[:20000]
    if body.skills_json is not None:
        cleaned_partial = sanitize_package_payload({'name': pkg.name, 'skills_json': body.skills_json})
        pkg.skills_json = cleaned_partial['skills_json']

    keywords = await get_tenant_extra_keywords(db, principal.tenant_id)
    findings = scan_package_payload(
        {'role_md_template': pkg.role_md_template, 'skills_json': pkg.skills_json, 'quick_prompts_json': pkg.quick_prompts_json, 'patrol_templates_json': pkg.patrol_templates_json},
        keywords,
    )
    if body.submit_for_review:
        if has_blocking_secret(findings):
            raise HTTPException(status_code=400, detail='检测到疑似密钥 / .env 泄露，禁止提交新版本审核')
        if not body.confirm_redacted:
            raise HTTPException(status_code=400, detail='请先确认已核对脱敏结果（confirm_redacted=true）')

    spec_in = body.engineering_spec if isinstance(body.engineering_spec, dict) else prev_spec
    if spec_in and spec_in.get('entrypoint_md'):
        spec_result = build_and_validate_skill_spec(
            slug=pkg.slug,
            version_num=next_ver,
            entrypoint_md=str(spec_in.get('entrypoint_md') or ''),
            skills_json=list(pkg.skills_json or []),
            evals=spec_in.get('evals') if isinstance(spec_in.get('evals'), dict) else None,
            required_scopes=list(spec_in.get('required_scopes') or []) if isinstance(spec_in.get('required_scopes'), list) else None,
            extra_texts=[pkg.role_md_template or ''],
        )
        if body.submit_for_review and not spec_result['valid']:
            raise HTTPException(status_code=400, detail='新版本体检未通过：' + '；'.join(spec_result['errors']))
        pkg.engineering_spec_json = {**spec_result, 'version_history': history[-20:]}
    else:
        prev_spec['version_history'] = history[-20:]
        pkg.engineering_spec_json = prev_spec

    pkg.version_num = next_ver
    pkg.status = 'pending_review' if body.submit_for_review else 'draft'
    pkg.review_note = ''
    await db.flush()
    await _audit_pkg(
        db, principal, 'skill.package_new_version', 'skill_package', pkg.id,
        {'version_num': next_ver, 'status': pkg.status},
    )
    await db.commit()
    return serialize_package(pkg, author_name=principal.user.display_name)


@router.delete('/packages/{package_id}')
async def delete_or_archive_package(package_id: uuid.UUID, principal: AuthPrincipal = Depends(require_permission('skill.library.submit')), _: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    pkg = await db.scalar(select(SkillPackage).where(SkillPackage.tenant_id == principal.tenant_id, SkillPackage.id == package_id).with_for_update())
    if pkg is None:
        raise HTTPException(status_code=404, detail='技能包不存在')
    if pkg.author_user_id == principal.user.id and pkg.status in ('draft', 'rejected'):
        await db.delete(pkg)
        await _audit_pkg(db, principal, 'skill.package_archive', 'skill_package', package_id, {'hard_deleted': True, 'previous_status': 'draft_or_rejected'})
        await db.commit()
        return {'status': 'deleted'}
    if await _can_review(db, principal):
        if pkg.status == 'archived':
            return {'status': 'archived'}
        pkg.status, pkg.reviewer_user_id = 'archived', principal.user.id
        await _audit_pkg(db, principal, 'skill.package_archive', 'skill_package', package_id, {'hard_deleted': False, 'status': 'archived'})
        await db.commit()
        return {'status': 'archived'}
    raise HTTPException(status_code=403, detail='仅作者可删除草稿/驳回投稿，或由审核员归档')
