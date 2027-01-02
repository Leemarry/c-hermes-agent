"""Skill library distillation, sensitive-data scanning and zero-inheritance cloning."""
from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enterprise import InsightRule, SkillPackage
from app.models.org import User
from app.models.steward import AgentChannelAccount, AgentPersona, StewardMount
from app.services.digest_service import validate_cron

CATEGORIES = ('legal', 'sales', 'rd', 'design', 'ops', 'general')
ROLE_PRESETS = ('default', 'pm', 'developer', 'designer', 'analyst', 'research', 'custom')
PATROL_SEVERITIES = ('info', 'warning', 'high')
MODEL_SLOTS = ('text_llm', 'vision_vlm', 'embedding')

PHONE_RE = re.compile(r'(?<!\d)1[3-9]\d{9}(?!\d)')
EMAIL_RE = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
SECRET_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    ('url_with_creds', re.compile(r'https?://[^:/\s]+:[^@/\s]+@[^\s]+'), '[带凭证链接已脱敏]'),
    ('url_with_creds', re.compile(r'://[^:/\s]+:[^@/\s]+@'), '://[已脱敏凭证]@'),
    ('secret_key', re.compile(r'sk-[A-Za-z0-9_-]{16,}'), '[密钥已脱敏]'),
    ('secret_key', re.compile(r'AKIA[0-9A-Z]{16}'), '[密钥已脱敏]'),
    ('secret_key', re.compile(r'Bearer\s+[A-Za-z0-9._-]{16,}'), '[Token已脱敏]'),
    ('secret_key', re.compile(r'ghp_[A-Za-z0-9]{20,}'), '[密钥已脱敏]'),
    ('secret_key', re.compile(r'-----BEGIN\s+[A-Z ]*PRIVATE KEY-----'), '[私钥已脱敏]'),
    ('env_leak', re.compile(r'(?i)\b(?:[A-Z0-9_]*(?:API_KEY|SECRET_KEY|ACCESS_KEY|PRIVATE_KEY|DB_PASSWORD|PASSWORD|DATABASE_URL|AUTH_TOKEN))\s*=\s*[^\s#\'"]{4,}'), '[环境变量密钥已脱敏]'),
    ('env_leak', re.compile(r'(?i)(?:cat|source|load|read|open|include|printenv|dump)\s+[^\n]*\.env(?:\.[a-z0-9_-]+)?\b|\b\.env(?:\.local|\.prod|\.production)\b'), '[.env文件引用已脱敏]'),
    ('token', re.compile(r'cli_[a-f0-9]{12,}'), '[Token已脱敏]'),
]
INTERNAL_IP_RE = re.compile(r'(?<![\d.])(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})(?![\d.])')
BLOCKING_TYPES = frozenset({'secret_key', 'token', 'url_with_creds', 'env_leak'})

def _safe_int(raw: Any, default: int, minimum: int = 0) -> int:
    try:
        value = int(raw) if raw is not None and not isinstance(raw, bool) else default
    except (TypeError, ValueError):
        value = default
    return max(minimum, value)


def _mask_excerpt(kind: str, value: str) -> str:
    raw = value.strip()
    if kind == 'phone' and len(raw) >= 7:
        return f'{raw[:3]}****{raw[-4:]}'
    if kind == 'email' and '@' in raw:
        local, domain = raw.split('@', 1)
        return f'{local[:2]}***@{domain}'
    if len(raw) <= 8:
        return raw[:2] + '***'
    return raw[:4] + '***' + raw[-2:]


def _line_of(text: str, start: int) -> int:
    return text.count('\n', 0, start) + 1


def scan_sensitive_text(text: str, extra_keywords: list[str] | None = None) -> list[dict[str, Any]]:
    """Scan text and return masked findings with 1-based line numbers."""
    if not isinstance(text, str) or not text:
        return []
    findings: list[dict[str, Any]] = []
    seen: set[tuple[str, int, int]] = set()

    def add(kind: str, match: re.Match[str]) -> None:
        key = (kind, match.start(), match.end())
        if key in seen:
            return
        seen.add(key)
        findings.append({'type': kind, 'excerpt': _mask_excerpt(kind, match.group(0)), 'line': _line_of(text, match.start())})

    for kind, pattern, _ in SECRET_PATTERNS:
        for m in pattern.finditer(text):
            add(kind, m)
    for m in PHONE_RE.finditer(text):
        add('phone', m)
    for m in EMAIL_RE.finditer(text):
        add('email', m)
    for m in INTERNAL_IP_RE.finditer(text):
        add('internal_ip', m)
    for keyword in extra_keywords or []:
        word = str(keyword or '').strip()
        if not word:
            continue
        for m in re.finditer(re.escape(word), text, flags=re.IGNORECASE):
            add('sensitive_keyword', m)
    findings.sort(key=lambda f: (f['line'], f['type']))
    return findings


def has_blocking_secret(findings: list[dict[str, Any]]) -> bool:
    return any(str(item.get('type')) in BLOCKING_TYPES for item in findings or [])


def redact_sensitive_text(text: str, extra_keywords: list[str] | None = None) -> str:
    """Replace phones/emails/secrets/url creds/internal IPs/custom keywords with placeholders."""
    if not isinstance(text, str) or not text:
        return text or ''
    result = text
    for _, pattern, replacement in SECRET_PATTERNS:
        result = pattern.sub(replacement, result)
    result = PHONE_RE.sub('[手机号已脱敏]', result)
    result = EMAIL_RE.sub('[邮箱已脱敏]', result)
    result = INTERNAL_IP_RE.sub('[内网IP已脱敏]', result)
    for keyword in extra_keywords or []:
        word = str(keyword or '').strip()
        if word:
            result = re.sub(re.escape(word), '[敏感词已脱敏]', result, flags=re.IGNORECASE)
    return result


def iter_package_texts(payload: dict[str, Any]) -> list[str]:
    texts: list[str] = [str(payload.get('role_md_template') or '')]
    for item in payload.get('skills_json') or []:
        if isinstance(item, dict):
            texts.extend([str(item.get('title') or ''), str(item.get('content_md') or '')])
    for prompt in payload.get('quick_prompts_json') or []:
        texts.append(str(prompt or ''))
    for tpl in payload.get('patrol_templates_json') or []:
        if isinstance(tpl, dict):
            texts.extend([str(tpl.get('name') or ''), str(tpl.get('prompt_instruction') or ''), ' '.join(str(k) for k in (tpl.get('keywords_json') or []))])
    return texts


def scan_package_payload(payload: dict[str, Any], extra_keywords: list[str] | None = None) -> list[dict[str, Any]]:
    combined = '\n'.join(iter_package_texts(payload))
    return scan_sensitive_text(combined, extra_keywords)


def redact_package_payload(payload: dict[str, Any], extra_keywords: list[str] | None = None) -> dict[str, Any]:
    def clean(value: Any) -> Any:
        if isinstance(value, str):
            return redact_sensitive_text(value, extra_keywords)
        if isinstance(value, list):
            return [clean(v) for v in value]
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items()}
        return value
    return clean(payload)


async def get_tenant_extra_keywords(db: AsyncSession, tenant_id: uuid.UUID) -> list[str]:
    from app.models.tenant import Tenant
    tenant = await db.scalar(select(Tenant).where(Tenant.id == tenant_id))
    settings = tenant.settings_json if tenant is not None and isinstance(tenant.settings_json, dict) else {}
    raw = settings.get('skill_sensitive_keywords')
    return [str(x).strip() for x in raw if str(x).strip()] if isinstance(raw, list) else []


def build_distilled_skill_item(skill_id: str, skill_content_map: dict[str, str] | None = None) -> dict[str, str]:
    """Use real SKILL.md body when available; never copy persona system_prompt as fake skill content."""
    sid = str(skill_id or '').strip()[:120]
    body = str((skill_content_map or {}).get(sid) or '').strip()
    if not body:
        body = f'# {sid}\n\n> 该技能的真实 SKILL.md 正文尚未从 Hermes 实例同步，请在提交前补充或同步真实技能文件。'
    return {'id': sid, 'title': sid[:200], 'content_md': body[:20000]}


async def build_distill_preview(db: AsyncSession, *, mount: StewardMount, persona: AgentPersona | None, extra_keywords: list[str] | None = None, skill_content_map: dict[str, str] | None = None) -> dict[str, Any]:
    accounts = (await db.execute(select(AgentChannelAccount).where(AgentChannelAccount.tenant_id == mount.tenant_id, AgentChannelAccount.mount_id == mount.id))).scalars().all()
    patrol_rows = (await db.execute(select(InsightRule).where(InsightRule.tenant_id == mount.tenant_id, InsightRule.mount_id == mount.id, InsightRule.owner_user_id == mount.owner_user_id).order_by(InsightRule.created_at))).scalars().all() if mount.owner_user_id else []
    stripped_fields: list[str] = []
    if persona is not None and (persona.default_drawer_ids_json or []):
        stripped_fields.append('default_drawer_ids_json')
    if mount.model_override_json:
        stripped_fields.append('model_override_json')
    stripped_fields.append('service_agent_token_id')
    stripped_fields.append('agent_tokens')
    if accounts:
        stripped_fields.append('feishu_credentials')
    stripped_fields.append('workstation_memories')
    persona_name = persona.name if persona is not None else mount.name
    skill_ids = [str(x).strip() for x in ((persona.bound_skill_ids_json if persona is not None else []) or []) if str(x).strip()]
    skill_items = [build_distilled_skill_item(sid, skill_content_map) for sid in skill_ids]
    patrol_templates = [{'name': r.name, 'trigger_type': r.trigger_type, 'event_types_json': list(r.event_types_json or []), 'cron_expr': r.cron_expr, 'keywords_json': list(r.keywords_json or []), 'prompt_instruction': r.prompt_instruction, 'severity_threshold': r.severity_threshold, 'skip_if_empty': r.skip_if_empty, 'cooldown_minutes': r.cooldown_minutes, 'daily_max_runs': r.daily_max_runs} for r in patrol_rows[:10]]
    draft = {
        'name': persona_name[:120],
        'category': 'general',
        'summary': f'来自助手「{mount.name}」的脱敏岗位模板'[:400],
        'role_preset': (persona.role_preset if persona is not None and persona.role_preset in ROLE_PRESETS else 'default'),
        'role_md_template': (persona.system_prompt if persona is not None else '') or '',
        'skills_json': skill_items,
        'quick_prompts_json': [],
        'patrol_templates_json': patrol_templates,
        'recommended_model_slot': 'text_llm',
        'tags_json': [],
    }
    findings = scan_package_payload(draft, extra_keywords)
    return {
        'draft': draft,
        'stripped_fields': stripped_fields,
        'findings': findings,
        'has_blocking_secret': has_blocking_secret(findings),
        'source_mount_id': str(mount.id),
    }


def sanitize_package_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Keep only whitelisted, non-secret template fields."""
    skills: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    for item in payload.get('skills_json') or []:
        if not isinstance(item, dict):
            continue
        sid = str(item.get('id') or '').strip()[:120]
        title = str(item.get('title') or sid).strip()[:200]
        content_md = str(item.get('content_md') or '')[:20000]
        if not sid or sid in seen_ids:
            continue
        seen_ids.add(sid)
        skills.append({'id': sid, 'title': title or sid, 'content_md': content_md})
    quick = []
    for prompt in payload.get('quick_prompts_json') or []:
        text = str(prompt or '').strip()[:300]
        if text and text not in quick:
            quick.append(text)
        if len(quick) >= 10:
            break
    patrols: list[dict[str, Any]] = []
    for raw in payload.get('patrol_templates_json') or []:
        if not isinstance(raw, dict):
            continue
        trigger_type = 'cron' if str(raw.get('trigger_type') or 'cron') == 'cron' else 'event'
        cron_expr = str(raw.get('cron_expr') or '').strip()[:64] or None
        if trigger_type == 'cron' and not validate_cron(cron_expr or ''):
            trigger_type, cron_expr = 'event', None
        severity = str(raw.get('severity_threshold') or 'warning')
        if severity not in PATROL_SEVERITIES:
            severity = 'warning'
        name = str(raw.get('name') or '').strip()[:120]
        if not name:
            continue
        patrols.append({
            'name': name,
            'trigger_type': trigger_type,
            'event_types_json': [str(x)[:64] for x in (raw.get('event_types_json') or ['asset.uploaded', 'asset.new_version']) if str(x).strip()][:10],
            'cron_expr': cron_expr,
            'keywords_json': [str(x).strip()[:64] for x in (raw.get('keywords_json') or []) if str(x).strip()][:20],
            'prompt_instruction': str(raw.get('prompt_instruction') or '')[:1000],
            'severity_threshold': severity,
            'skip_if_empty': bool(raw.get('skip_if_empty', True)),
            'cooldown_minutes': max(0, min(_safe_int(raw.get('cooldown_minutes', 30), 30, 0), 1440)),
            'daily_max_runs': max(1, min(_safe_int(raw.get('daily_max_runs', 20), 20, 1), 500)),
        })
    tags = []
    for tag in payload.get('tags_json') or []:
        text = str(tag or '').strip()[:40]
        if text and text not in tags:
            tags.append(text)
        if len(tags) >= 12:
            break
    role_preset = str(payload.get('role_preset') or 'default')
    if role_preset not in ROLE_PRESETS:
        role_preset = 'default'
    category = str(payload.get('category') or 'general')
    if category not in CATEGORIES:
        category = 'general'
    slot = str(payload.get('recommended_model_slot') or 'text_llm')
    if slot not in MODEL_SLOTS:
        slot = 'text_llm'
    return {
        'name': str(payload.get('name') or '').strip()[:120],
        'category': category,
        'summary': str(payload.get('summary') or '').strip()[:400],
        'role_preset': role_preset,
        'role_md_template': str(payload.get('role_md_template') or '')[:20000],
        'skills_json': skills,
        'quick_prompts_json': quick,
        'patrol_templates_json': patrols,
        'recommended_model_slot': slot,
        'tags_json': tags,
    }


async def get_mount_for_distill(db: AsyncSession, user: User, mount_id: uuid.UUID) -> StewardMount:
    from fastapi import HTTPException
    from app.models.steward import AgentAssignment
    mount = await db.scalar(select(StewardMount).where(StewardMount.tenant_id == user.tenant_id, StewardMount.id == mount_id, StewardMount.deleted_at.is_(None)))
    if mount is None:
        raise HTTPException(status_code=404, detail='来源助手不存在')
    if mount.owner_user_id == user.id or user.global_role == 'super_admin':
        return mount
    assignment = await db.scalar(select(AgentAssignment).where(AgentAssignment.tenant_id == user.tenant_id, AgentAssignment.mount_id == mount.id, AgentAssignment.user_id == user.id, AgentAssignment.role.in_(('owner', 'admin'))))
    if assignment is None:
        raise HTTPException(status_code=403, detail='无权蒸馏该助手（仅本人拥有或具有管理权限的助手可蒸馏）')
    return mount


def serialize_package(pkg: SkillPackage, *, author_name: str | None = None) -> dict[str, Any]:
    return {
        'id': str(pkg.id), 'slug': pkg.slug, 'name': pkg.name, 'category': pkg.category, 'summary': pkg.summary,
        'source_mount_id': str(pkg.source_mount_id) if pkg.source_mount_id else None,
        'author_user_id': str(pkg.author_user_id), 'author_name': author_name or '',
        'role_preset': pkg.role_preset, 'role_md_template': pkg.role_md_template,
        'skills_json': list(pkg.skills_json or []), 'quick_prompts_json': list(pkg.quick_prompts_json or []),
        'patrol_templates_json': list(pkg.patrol_templates_json or []),
        'recommended_model_slot': pkg.recommended_model_slot,
        'redaction_report_json': dict(pkg.redaction_report_json or {}),
        'engineering_spec_json': dict(getattr(pkg, 'engineering_spec_json', None) or {}),
        'status': pkg.status, 'reviewer_user_id': str(pkg.reviewer_user_id) if pkg.reviewer_user_id else None,
        'review_note': pkg.review_note, 'version_num': pkg.version_num, 'clone_count': pkg.clone_count,
        'tags_json': list(pkg.tags_json or []),
        'created_at': pkg.created_at, 'updated_at': pkg.updated_at, 'published_at': pkg.published_at,
    }
