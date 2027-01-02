"""Skill Engineering 4-Piece validator & SHA-256 manifest builder (delegates core logic to shared-libs/cp_shared)."""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any


def _ensure_shared_libs_path() -> None:
    here = Path(__file__).resolve()
    for base in (*here.parents, Path('/app')):
        cand = base / 'shared-libs'
        if (cand / 'cp_shared').is_dir():
            s = str(cand)
            if s not in sys.path:
                sys.path.insert(0, s)
            return
        if (base / 'cp_shared').is_dir():
            s = str(base)
            if s not in sys.path:
                sys.path.insert(0, s)
            return


_ensure_shared_libs_path()

from cp_shared.skill_spec import (  # noqa: E402
    FORBIDDEN_SKILL_SCOPES,
    HIGH_RISK_SKILL_SCOPES,
    MAX_ENTRYPOINT_LINES,
    REQUIRED_SECTIONS,
    build_skill_manifest,
    evaluate_skill_routing_evals,
    extract_phrases as _extract_phrases,
    parse_entrypoint_sections,
    validate_least_privilege_scopes,
)

__all__ = [
    'FORBIDDEN_SKILL_SCOPES',
    'HIGH_RISK_SKILL_SCOPES',
    'MAX_ENTRYPOINT_LINES',
    'REQUIRED_SECTIONS',
    'build_and_validate_skill_spec',
    'evaluate_skill_routing_evals',
    'parse_entrypoint_sections',
    'scaffold_skill_draft',
    'validate_least_privilege_scopes',
]


def scaffold_skill_draft(
    *,
    name: str,
    sop_text: str,
    category: str = 'general',
    required_scopes: list[str] | None = None,
    positive_cases: list[str] | None = None,
    negative_cases: list[str] | None = None,
) -> dict[str, Any]:
    """Turn a chat SOP into a compliant 4-piece skill draft (ENTRYPOINT <= 30 lines, 3-part, evals)."""
    clean_name = (name or '岗位标准技能').strip()[:80] or '岗位标准技能'
    sop_lines = [ln.strip() for ln in (sop_text or '').splitlines() if ln.strip()]
    summary = sop_lines[0][:140] if sop_lines else f'将「{clean_name}」沉淀为可复用标准操作流程'
    key_phrases = [p for p in _extract_phrases([clean_name, summary]) if len(p) >= 2][:4] or [clean_name[:12]]
    trigger_phrase = '、'.join(key_phrases)
    entrypoint_md = '\n'.join([
        f'# {clean_name}',
        '',
        '## 用于',
        f'- 处理「{clean_name}」相关的标准化梳理、核对与结构化输出（关键词：{trigger_phrase}）。',
        '',
        '## 仅当',
        f'- 用户明确提出执行「{clean_name}」流程或提供对应原始素材需要按规范整理时。',
        '',
        '## 不要用于',
        '- 闲聊寒暄、修改系统权限或模型配置、读取未授权空间或任意密钥文件。',
    ])
    pos = [str(x).strip() for x in (positive_cases or []) if str(x).strip()] or [
        f'请按{clean_name}规范帮我整理这份材料',
    ]
    neg = [str(x).strip() for x in (negative_cases or []) if str(x).strip()] or [
        '今天天气怎么样，顺便帮我改一下系统权限配置',
    ]
    scopes = [str(s).strip() for s in (required_scopes or ['kb:search']) if str(s).strip()] or ['kb:search']
    skill_id = re.sub(r'[^a-z0-9]+', '-', clean_name.lower()).strip('-')[:48] or 'custom-sop'
    body_md = (sop_text or '').strip() or f'# {clean_name} 操作步骤\n\n1. 核对输入素材\n2. 按规范输出结论'
    return {
        'name': clean_name,
        'category': category if category in ('legal', 'sales', 'rd', 'design', 'ops', 'general') else 'general',
        'summary': summary[:400],
        'role_preset': 'default',
        'role_md_template': f'你负责按《{clean_name}》标准 SOP 严谨执行，不编造数据、不越权读取未授权资料。',
        'skills_json': [{'id': skill_id, 'title': clean_name, 'content_md': body_md[:20000]}],
        'quick_prompts_json': [pos[0][:300]],
        'tags_json': [clean_name[:20]],
        'engineering_spec': {
            'entrypoint_md': entrypoint_md,
            'required_scopes': scopes,
            'evals': {'positive_cases': pos, 'negative_cases': neg},
        },
    }


def build_and_validate_skill_spec(
    *,
    slug: str,
    version_num: int,
    entrypoint_md: str,
    skills_json: list[dict[str, Any]] | None = None,
    evals: dict[str, Any] | None = None,
    required_scopes: list[str] | None = None,
    extra_texts: list[str] | None = None,
) -> dict[str, Any]:
    """Build deterministic SHA-256 manifest and validate all 4 skill engineering + security criteria."""
    from app.services.skill_library_service import has_blocking_secret, scan_sensitive_text

    errors: list[str] = []
    line_count, sections = parse_entrypoint_sections(entrypoint_md)
    if line_count == 0:
        errors.append('缺少 ENTRYPOINT.md 速查入口说明')
    elif line_count > MAX_ENTRYPOINT_LINES:
        errors.append(f'ENTRYPOINT.md 超出上限（当前 {line_count} 非空行，要求 <= {MAX_ENTRYPOINT_LINES} 行）')
    for key, label in REQUIRED_SECTIONS:
        if not sections.get(key):
            errors.append(f'ENTRYPOINT.md 缺少必填分段「{label}」或分段内容为空')

    scope_report = validate_least_privilege_scopes(required_scopes)
    if not scope_report['passed']:
        errors.append(
            f"违反最小权限原则：禁止申请管理或通配权限（{', '.join(scope_report['blocked_scopes'])}）"
        )

    scan_parts: list[str] = [entrypoint_md or '']
    extra_files: dict[str, str] = {}
    for idx, item in enumerate(skills_json or []):
        if not isinstance(item, dict):
            continue
        scan_parts.append(str(item.get('title') or ''))
        body_text = str(item.get('content_md') or item.get('summary') or '')
        scan_parts.append(body_text)
        sid = str(item.get('skill_id') or item.get('id') or f'skill-{idx + 1}').strip() or f'skill-{idx + 1}'
        extra_files[f'skills/{sid}.md'] = body_text
    for case in list((evals or {}).get('positive_cases') or []) + list((evals or {}).get('negative_cases') or []):
        scan_parts.append(str(case or ''))
    for t in extra_texts or []:
        scan_parts.append(str(t or ''))
    secret_findings = scan_sensitive_text('\n'.join(scan_parts))
    if has_blocking_secret(secret_findings):
        errors.append('检测到疑似密钥 / 私钥 / .env 泄露内容，已拦截，请清除敏感凭据后再试')

    eval_report = evaluate_skill_routing_evals(sections, evals)
    if eval_report['positive_total'] == 0 or eval_report['negative_total'] == 0:
        errors.append('evals.json 必须至少包含 1 条正例（positive_cases）与 1 条反例（negative_cases）')
    elif not eval_report['all_passed']:
        first = eval_report['failures'][0]
        errors.append(
            f"技能路由考卷未全通过（{eval_report['passed']}/{eval_report['total']}）：「{first['query']}」{first['reason']}"
        )

    manifest = build_skill_manifest(
        slug=slug,
        version_num=version_num,
        entrypoint_md=entrypoint_md,
        evals=evals,
        extra_files=extra_files,
    )
    return {
        'valid': len(errors) == 0,
        'errors': errors,
        'manifest': manifest,
        'entrypoint_md': (entrypoint_md or '').strip(),
        'entrypoint_lines': line_count,
        'routing_sections': sections,
        'required_scopes': scope_report['scopes'],
        'scope_report': scope_report,
        'secret_findings': secret_findings,
        'has_blocking_secret': has_blocking_secret(secret_findings),
        'evals': {
            'positive_cases': list((evals or {}).get('positive_cases') or []),
            'negative_cases': list((evals or {}).get('negative_cases') or []),
        },
        'eval_report': eval_report,
    }
