"""Insight & patrol rules API: CRUD, manual test run and white-box run history."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_web_session
from app.core.tenant import tenant_scope
from app.db.session import get_db
from app.models.asset import AssetNode
from app.models.drawer import Drawer
from app.models.enterprise import InsightRule, InsightRun
from app.models.org import User
from app.models.steward import AgentPersona, ChannelBinding, StewardMount
from app.models.tenant import Tenant
from app.services.admin_rbac_service import resolve_user_permissions
from app.services.audit_service import record_audit
from app.services.digest_service import validate_cron
from app.services.insight_service import (
    DEFAULT_DAILY_RULE_RUNS, DEFAULT_TENANT_DAILY_CAP, SEVERITIES, TRIGGER_TYPES,
    evaluate_rule, serialize_rule, serialize_run, shanghai_day_start_utc,
)
from app.services.permission_service import AuthPrincipal, resolve_drawer_access

router = APIRouter(prefix='/insights', tags=['Insights'])
ALLOWED_EVENT_TYPES = ('asset.uploaded', 'asset.new_version', 'drawer.file_published', 'alert.conflict_detected')
ALLOWED_CHANNELS = ('in_app', 'feishu_dm')


class RuleWrite(BaseModel):
    mount_id: uuid.UUID | None = None
    name: str | None = Field(default=None, max_length=120)
    trigger_type: str | None = None
    event_types_json: list[str] | None = None
    cron_expr: str | None = Field(default=None, max_length=64)
    drawer_ids_json: list[str] | None = None
    keywords_json: list[str] | None = None
    prompt_instruction: str | None = Field(default=None, max_length=1000)
    skill_id: str | None = Field(default=None, max_length=120)
    severity_threshold: str | None = None
    skip_if_empty: bool | None = None
    notify_channels_json: list[str] | None = None
    target_group_binding_id: uuid.UUID | None = None
    cooldown_minutes: int | None = Field(default=None, ge=0, le=1440)
    daily_max_runs: int | None = Field(default=None, ge=1, le=500)
    is_enabled: bool | None = None


class RunNowRequest(BaseModel):
    asset_id: uuid.UUID | None = None


def _parse_uuid_list(values: list[str] | None) -> list[uuid.UUID]:
    result: list[uuid.UUID] = []
    for raw in values or []:
        try:
            uid = uuid.UUID(str(raw))
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail='抽屉或规则 ID 格式不合法') from None
        if uid not in result:
            result.append(uid)
    return result


def _clean_keywords(values: list[str] | None) -> list[str]:
    cleaned: list[str] = []
    for raw in values or []:
        word = str(raw or '').strip()[:40]
        if word and word not in cleaned:
            cleaned.append(word)
        if len(cleaned) >= 20:
            break
    return cleaned


async def _tenant_daily_cap(db: AsyncSession, tenant_id: uuid.UUID) -> int:
    tenant = await db.scalar(select(Tenant).where(Tenant.id == tenant_id))
    settings = tenant.settings_json if tenant is not None and isinstance(tenant.settings_json, dict) else {}
    try:
        return max(1, int(settings.get('daily_insight_cap', DEFAULT_TENANT_DAILY_CAP)))
    except (TypeError, ValueError):
        return DEFAULT_TENANT_DAILY_CAP


async def _validate_rule_config(
    db: AsyncSession,
    user: User,
    *,
    trigger_type: str,
    cron_expr: str | None,
    drawer_ids: list[uuid.UUID],
    group_binding_id: uuid.UUID | None,
    is_enabled: bool,
    mount: StewardMount,
    skill_id: str | None,
) -> None:
    if trigger_type not in TRIGGER_TYPES:
        raise HTTPException(status_code=400, detail='触发类型仅支持即时洞察(event)或定时巡检(cron)')
    if trigger_type == 'cron':
        if not cron_expr or not validate_cron(cron_expr):
            raise HTTPException(status_code=400, detail='Cron 表达式不合法（需标准五段式，如 0 9 * * *）')
    if is_enabled and not drawer_ids:
        raise HTTPException(status_code=400, detail='启用规则前必须至少绑定一个有权限访问的抽屉')
    drawers: list[Drawer] = []
    if drawer_ids:
        rows = (await db.execute(select(Drawer).where(
            Drawer.tenant_id == user.tenant_id, Drawer.id.in_(drawer_ids), Drawer.status == 'active',
        ))).scalars().all()
        by_id = {d.id: d for d in rows}
        for did in drawer_ids:
            drawer = by_id.get(did)
            if drawer is None:
                raise HTTPException(status_code=403, detail='包含不存在或无权访问的抽屉')
            access = await resolve_drawer_access(db, user, drawer)
            if not (access.allows('view_meta') or access.allows('preview')):
                raise HTTPException(status_code=403, detail=f'无权监控抽屉「{drawer.name}」')
            drawers.append(drawer)
    if group_binding_id is not None:
        if not drawers:
            raise HTTPException(status_code=400, detail='绑定群播报前请先选择监控抽屉')
        if any(d.drawer_type == 'personal' for d in drawers):
            raise HTTPException(status_code=400, detail='个人私有抽屉严禁绑定或播报到任何飞书群')
        binding = await db.scalar(select(ChannelBinding).where(
            ChannelBinding.tenant_id == user.tenant_id, ChannelBinding.id == group_binding_id,
            ChannelBinding.enabled.is_(True), ChannelBinding.allow_proactive_broadcast.is_(True),
        ))
        if binding is None:
            raise HTTPException(status_code=400, detail='目标群绑定不存在、未启用或未允许主动播报')
        bound_ids = {str(x) for x in (binding.bound_drawer_ids_json or [])}
        if any(str(d.id) not in bound_ids for d in drawers):
            raise HTTPException(status_code=400, detail='目标群未授权播报所选抽屉，请先在通道绑定中勾选白名单')
    if skill_id:
        persona = await db.scalar(select(AgentPersona).where(
            AgentPersona.tenant_id == user.tenant_id, AgentPersona.id == mount.persona_id,
        ))
        bound = {str(x) for x in ((persona.bound_skill_ids_json if persona is not None else []) or [])}
        if skill_id not in bound:
            raise HTTPException(status_code=400, detail='引用的技能 ID 未绑定到该助手')


async def _load_owned_rule(db: AsyncSession, user: User, rule_id: uuid.UUID) -> InsightRule:
    rule = await db.scalar(select(InsightRule).where(
        InsightRule.tenant_id == user.tenant_id, InsightRule.id == rule_id,
    ))
    if rule is None:
        raise HTTPException(status_code=404, detail='洞察规则不存在')
    if rule.owner_user_id != user.id:
        raise HTTPException(status_code=403, detail='仅规则主人可操作该洞察规则')
    return rule


async def _today_count_for_rule(db: AsyncSession, rule: InsightRule, now: datetime) -> int:
    day_start = shanghai_day_start_utc(now)
    return int(await db.scalar(select(func.count(InsightRun.id)).where(
        InsightRun.tenant_id == rule.tenant_id, InsightRun.rule_id == rule.id, InsightRun.created_at >= day_start,
    )) or 0)


@router.get('/rules')
async def list_rules(
    mount_id: uuid.UUID | None = None,
    scope: str | None = None,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    user = principal.user
    now = datetime.now(timezone.utc)
    day_start = shanghai_day_start_utc(now)
    if scope == 'tenant':
        perms = await resolve_user_permissions(db, user)
        if user.global_role not in ('super_admin', 'auditor') and 'admin.audit.view' not in perms:
            raise HTTPException(status_code=403, detail='仅总监管或审计员可查看租户洞察元数据汇总')
        rows = (await db.execute(select(InsightRule).where(
            InsightRule.tenant_id == user.tenant_id,
        ).order_by(InsightRule.created_at.desc()).limit(500))).scalars().all()
        counts = dict((await db.execute(select(InsightRun.rule_id, func.count(InsightRun.id)).where(
            InsightRun.tenant_id == user.tenant_id, InsightRun.created_at >= day_start,
        ).group_by(InsightRun.rule_id))).all())
        return [
            {
                'id': str(r.id), 'mount_id': str(r.mount_id), 'trigger_type': r.trigger_type,
                'is_enabled': r.is_enabled, 'severity_threshold': r.severity_threshold,
                'last_run_at': r.last_run_at, 'last_finding_at': r.last_finding_at,
                'last_run_status': r.last_run_status, 'today_runs': int(counts.get(r.id, 0)),
                'created_at': r.created_at,
            }
            for r in rows
        ]
    stmt = select(InsightRule).where(InsightRule.tenant_id == user.tenant_id, InsightRule.owner_user_id == user.id)
    if mount_id is not None:
        stmt = stmt.where(InsightRule.mount_id == mount_id)
    rows = (await db.execute(stmt.order_by(InsightRule.created_at.desc()).limit(200))).scalars().all()
    rule_ids = [r.id for r in rows]
    counts: dict[uuid.UUID, int] = {}
    if rule_ids:
        counts = dict((await db.execute(select(InsightRun.rule_id, func.count(InsightRun.id)).where(
            InsightRun.tenant_id == user.tenant_id, InsightRun.rule_id.in_(rule_ids), InsightRun.created_at >= day_start,
        ).group_by(InsightRun.rule_id))).all())
    return [serialize_rule(r, today_runs=int(counts.get(r.id, 0)), today_cap=max(1, r.daily_max_runs or DEFAULT_DAILY_RULE_RUNS)) for r in rows]


@router.post('/rules', status_code=status.HTTP_201_CREATED)
async def create_rule(
    body: RuleWrite,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    user = principal.user
    if body.mount_id is None:
        raise HTTPException(status_code=400, detail='必须指定负责核查的助手')
    if not (body.name or '').strip():
        raise HTTPException(status_code=400, detail='规则名称不能为空')
    mount = await db.scalar(select(StewardMount).where(
        StewardMount.tenant_id == user.tenant_id, StewardMount.id == body.mount_id, StewardMount.deleted_at.is_(None),
    ))
    if mount is None:
        raise HTTPException(status_code=404, detail='负责核查的助手不存在')
    if mount.owner_user_id != user.id:
        raise HTTPException(status_code=403, detail='只能为自己拥有的助手创建洞察规则')
    trigger_type = body.trigger_type or 'event'
    drawer_ids = _parse_uuid_list(body.drawer_ids_json)
    is_enabled = bool(body.is_enabled)
    severity = body.severity_threshold if body.severity_threshold in SEVERITIES else 'warning'
    if body.severity_threshold is not None and body.severity_threshold not in SEVERITIES:
        raise HTTPException(status_code=400, detail='提醒阈值仅支持 info/warning/high')
    cron_expr = (body.cron_expr or '').strip() or None if trigger_type == 'cron' else None
    event_types = [x for x in (body.event_types_json or []) if x in ALLOWED_EVENT_TYPES]
    if trigger_type == 'event' and not event_types:
        event_types = ['asset.uploaded', 'asset.new_version', 'drawer.file_published']
    channels = [x for x in (body.notify_channels_json or ['in_app']) if x in ALLOWED_CHANNELS] or ['in_app']
    await _validate_rule_config(
        db, user, trigger_type=trigger_type, cron_expr=cron_expr, drawer_ids=drawer_ids,
        group_binding_id=body.target_group_binding_id, is_enabled=is_enabled, mount=mount,
        skill_id=(body.skill_id or '').strip() or None,
    )
    rule = InsightRule(
        tenant_id=user.tenant_id,
        owner_user_id=user.id,
        mount_id=mount.id,
        name=body.name.strip()[:120],
        trigger_type=trigger_type,
        event_types_json=event_types if trigger_type == 'event' else [],
        cron_expr=cron_expr,
        drawer_ids_json=[str(x) for x in drawer_ids],
        keywords_json=_clean_keywords(body.keywords_json),
        prompt_instruction=(body.prompt_instruction or '').strip()[:1000],
        skill_id=(body.skill_id or '').strip()[:120] or None,
        severity_threshold=severity,
        skip_if_empty=True if body.skip_if_empty is None else bool(body.skip_if_empty),
        notify_channels_json=channels,
        target_group_binding_id=body.target_group_binding_id,
        cooldown_minutes=30 if body.cooldown_minutes is None else int(body.cooldown_minutes),
        daily_max_runs=DEFAULT_DAILY_RULE_RUNS if body.daily_max_runs is None else int(body.daily_max_runs),
        is_enabled=is_enabled,
    )
    db.add(rule)
    await db.flush()
    await record_audit(db, action='insight.rule_create', target_type='insight_rule', tenant_id=user.tenant_id,
                       actor_user_id=user.id, target_id=rule.id,
                       detail_json={'mount_id': str(mount.id), 'trigger_type': trigger_type, 'is_enabled': is_enabled})
    await db.commit()
    await db.refresh(rule)
    return serialize_rule(rule)


@router.put('/rules/{rule_id}')
async def update_rule(
    rule_id: uuid.UUID,
    body: RuleWrite,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    user = principal.user
    rule = await _load_owned_rule(db, user, rule_id)
    mount = await db.scalar(select(StewardMount).where(
        StewardMount.tenant_id == user.tenant_id, StewardMount.id == rule.mount_id, StewardMount.deleted_at.is_(None),
    ))
    if mount is None:
        raise HTTPException(status_code=404, detail='负责核查的助手不存在')
    fields = body.model_fields_set
    trigger_type = body.trigger_type if 'trigger_type' in fields and body.trigger_type else rule.trigger_type
    if trigger_type not in TRIGGER_TYPES:
        raise HTTPException(status_code=400, detail='触发类型仅支持即时洞察(event)或定时巡检(cron)')
    cron_expr = rule.cron_expr
    if trigger_type == 'cron':
        if 'cron_expr' in fields:
            cron_expr = (body.cron_expr or '').strip() or None
    else:
        cron_expr = None
    drawer_ids = _parse_uuid_list(body.drawer_ids_json) if 'drawer_ids_json' in fields else [uuid.UUID(str(x)) for x in (rule.drawer_ids_json or [])]
    group_binding = body.target_group_binding_id if 'target_group_binding_id' in fields else rule.target_group_binding_id
    is_enabled = bool(body.is_enabled) if 'is_enabled' in fields else bool(rule.is_enabled)
    skill_id = (body.skill_id if 'skill_id' in fields else rule.skill_id) or None
    await _validate_rule_config(
        db, user, trigger_type=trigger_type, cron_expr=cron_expr, drawer_ids=drawer_ids,
        group_binding_id=group_binding, is_enabled=is_enabled, mount=mount, skill_id=skill_id,
    )
    old_enabled = rule.is_enabled
    if 'name' in fields and body.name is not None:
        if not body.name.strip():
            raise HTTPException(status_code=400, detail='规则名称不能为空')
        rule.name = body.name.strip()[:120]
    rule.trigger_type = trigger_type
    rule.cron_expr = cron_expr
    rule.drawer_ids_json = [str(x) for x in drawer_ids]
    if trigger_type == 'event':
        chosen = [x for x in (body.event_types_json if 'event_types_json' in fields and body.event_types_json is not None else rule.event_types_json or []) if x in ALLOWED_EVENT_TYPES]
        rule.event_types_json = chosen or ['asset.uploaded', 'asset.new_version', 'drawer.file_published']
    else:
        rule.event_types_json = []
    if 'keywords_json' in fields and body.keywords_json is not None:
        rule.keywords_json = _clean_keywords(body.keywords_json)
    if 'prompt_instruction' in fields and body.prompt_instruction is not None:
        rule.prompt_instruction = body.prompt_instruction.strip()[:1000]
    if 'skill_id' in fields:
        rule.skill_id = (body.skill_id or '').strip()[:120] or None
    if 'severity_threshold' in fields and body.severity_threshold is not None:
        if body.severity_threshold not in SEVERITIES:
            raise HTTPException(status_code=400, detail='提醒阈值仅支持 info/warning/high')
        rule.severity_threshold = body.severity_threshold
    if 'skip_if_empty' in fields and body.skip_if_empty is not None:
        rule.skip_if_empty = bool(body.skip_if_empty)
    if 'notify_channels_json' in fields and body.notify_channels_json is not None:
        channels = [x for x in body.notify_channels_json if x in ALLOWED_CHANNELS]
        rule.notify_channels_json = channels or ['in_app']
    if 'target_group_binding_id' in fields:
        rule.target_group_binding_id = group_binding
    if 'cooldown_minutes' in fields and body.cooldown_minutes is not None:
        rule.cooldown_minutes = int(body.cooldown_minutes)
    if 'daily_max_runs' in fields and body.daily_max_runs is not None:
        rule.daily_max_runs = int(body.daily_max_runs)
    rule.is_enabled = is_enabled
    await record_audit(db, action='insight.rule_update', target_type='insight_rule', tenant_id=user.tenant_id,
                       actor_user_id=user.id, target_id=rule.id,
                       detail_json={'enabled_changed': old_enabled != rule.is_enabled, 'is_enabled': rule.is_enabled})
    await db.commit()
    await db.refresh(rule)
    return serialize_rule(rule, today_runs=await _today_count_for_rule(db, rule, datetime.now(timezone.utc)),
                          today_cap=max(1, rule.daily_max_runs or DEFAULT_DAILY_RULE_RUNS))


@router.post('/rules/{rule_id}/toggle')
async def toggle_rule(
    rule_id: uuid.UUID,
    body: RuleWrite | None = None,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    user = principal.user
    rule = await _load_owned_rule(db, user, rule_id)
    target = (not rule.is_enabled) if body is None or body.is_enabled is None else bool(body.is_enabled)
    if target:
        drawer_ids = []
        for raw in rule.drawer_ids_json or []:
            try:
                drawer_ids.append(uuid.UUID(str(raw)))
            except (TypeError, ValueError):
                continue
        mount = await db.scalar(select(StewardMount).where(StewardMount.tenant_id == user.tenant_id, StewardMount.id == rule.mount_id, StewardMount.deleted_at.is_(None)))
        if mount is None:
            raise HTTPException(status_code=404, detail='负责核查的助手不存在')
        await _validate_rule_config(
            db, user, trigger_type=rule.trigger_type, cron_expr=rule.cron_expr, drawer_ids=drawer_ids,
            group_binding_id=rule.target_group_binding_id, is_enabled=True, mount=mount, skill_id=rule.skill_id,
        )
    rule.is_enabled = target
    await record_audit(db, action='insight.rule_toggle', target_type='insight_rule', tenant_id=user.tenant_id,
                       actor_user_id=user.id, target_id=rule.id, detail_json={'is_enabled': target})
    await db.commit()
    await db.refresh(rule)
    return serialize_rule(rule, today_runs=await _today_count_for_rule(db, rule, datetime.now(timezone.utc)),
                          today_cap=max(1, rule.daily_max_runs or DEFAULT_DAILY_RULE_RUNS))


@router.delete('/rules/{rule_id}')
async def delete_rule(
    rule_id: uuid.UUID,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    user = principal.user
    rule = await _load_owned_rule(db, user, rule_id)
    await record_audit(db, action='insight.rule_delete', target_type='insight_rule', tenant_id=user.tenant_id,
                       actor_user_id=user.id, target_id=rule.id, detail_json={'mount_id': str(rule.mount_id)})
    await db.execute(delete(InsightRule).where(InsightRule.tenant_id == user.tenant_id, InsightRule.id == rule.id))
    await db.commit()
    return {'deleted': True, 'rule_id': str(rule_id)}


@router.post('/rules/{rule_id}/run-now')
async def run_rule_now(
    rule_id: uuid.UUID,
    body: RunNowRequest | None = None,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    user = principal.user
    rule = await _load_owned_rule(db, user, rule_id)
    now = datetime.now(timezone.utc)
    asset_id = body.asset_id if body is not None else None
    drawer_hint: uuid.UUID | None = None
    drawer_ids: list[uuid.UUID] = []
    for raw in rule.drawer_ids_json or []:
        try:
            drawer_ids.append(uuid.UUID(str(raw)))
        except (TypeError, ValueError):
            continue
    if asset_id is None and drawer_ids:
        asset = await db.scalar(select(AssetNode).where(
            AssetNode.tenant_id == user.tenant_id,
            AssetNode.drawer_id.in_(drawer_ids),
            AssetNode.is_deleted.is_(False),
        ).order_by(AssetNode.updated_at.desc()).limit(1))
        if asset is not None:
            asset_id = asset.id
        else:
            drawer_hint = drawer_ids[0]
    with tenant_scope(user.tenant_id):
        run = await evaluate_rule(
            db, rule, trigger_source='manual_test', asset_id=asset_id, drawer_id=drawer_hint, now=now,
        )
    await db.commit()
    await db.refresh(run)
    return serialize_run(run)


@router.get('/runs')
async def list_runs(
    rule_id: uuid.UUID | None = None,
    mount_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    user = principal.user
    stmt = select(InsightRun).where(InsightRun.tenant_id == user.tenant_id, InsightRun.owner_user_id == user.id)
    if rule_id is not None:
        stmt = stmt.where(InsightRun.rule_id == rule_id)
    if mount_id is not None:
        stmt = stmt.where(InsightRun.mount_id == mount_id)
    rows = (await db.execute(stmt.order_by(InsightRun.created_at.desc()).limit(min(100, limit)))).scalars().all()
    now = datetime.now(timezone.utc)
    day_start = shanghai_day_start_utc(now)
    today_used = int(await db.scalar(select(func.count(InsightRun.id)).where(
        InsightRun.tenant_id == user.tenant_id, InsightRun.owner_user_id == user.id, InsightRun.created_at >= day_start,
    )) or 0)
    items = [serialize_run(r) for r in rows]
    return {
        'items': items,
        'runs': items,
        'today_used': today_used,
        'today_cap': await _tenant_daily_cap(db, user.tenant_id),
        'limit': limit,
    }
