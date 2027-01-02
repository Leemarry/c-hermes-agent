"""Harness-side Skill Engineering 4-Piece verifier (delegates core logic to shared-libs/cp_shared).

Zero cross-layer imports from Kernel; shares stateless pure-stdlib validator with Kernel.
"""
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
    FORBIDDEN_SKILL_SCOPES as FORBIDDEN_SCOPES,
    HIGH_RISK_SKILL_SCOPES as HIGH_RISK_SCOPES,
    MAX_ENTRYPOINT_LINES,
    REQUIRED_SECTIONS,
    build_skill_manifest,
    evaluate_skill_routing_evals,
    extract_phrases as _phrases,
    parse_entrypoint_sections as parse_entrypoint,
    scan_skill_secrets,
    validate_least_privilege_scopes,
)

__all__ = [
    'FORBIDDEN_SCOPES',
    'HIGH_RISK_SCOPES',
    'MAX_ENTRYPOINT_LINES',
    'REQUIRED_SECTIONS',
    'parse_entrypoint',
    'scaffold_skill_draft',
    'scan_skill_secrets',
    'static_preflight_check',
    'verify_skill_bundle',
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
    """Generate a compliant 4-piece skill draft from conversation SOP text."""
    clean_name = (name or '自建岗位技能').strip()[:80] or '自建岗位技能'
    lines = [ln.strip() for ln in (sop_text or '').splitlines() if ln.strip()]
    summary = lines[0][:140] if lines else f'按规范执行「{clean_name}」流程'
    phrases = _phrases([clean_name, summary])[:4] or [clean_name[:12]]
    entrypoint_md = '\n'.join([
        f'# {clean_name}',
        '',
        '## 用于',
        f'- 执行「{clean_name}」标准化任务与文档梳理（关键词：{"、".join(phrases)}）。',
        '',
        '## 仅当',
        f'- 用户明确要求按「{clean_name}」规范处理材料或输出成品时。',
        '',
        '## 不要用于',
        '- 日常闲聊、更改系统权限或读取未授权空间/密钥文件。',
    ])
    pos = [str(x).strip() for x in (positive_cases or []) if str(x).strip()] or [f'请按{clean_name}规范处理这份材料']
    neg = [str(x).strip() for x in (negative_cases or []) if str(x).strip()] or ['今天天气不错，顺便帮我改系统权限']
    scopes = [str(s).strip() for s in (required_scopes or ['kb:search']) if str(s).strip()] or ['kb:search']
    slug = re.sub(r'[^a-z0-9]+', '-', clean_name.lower()).strip('-')[:48] or 'custom-skill'
    return {
        'slug': slug,
        'name': clean_name,
        'category': category,
        'summary': summary,
        'entrypoint_md': entrypoint_md,
        'required_scopes': scopes,
        'skills_json': [{'id': slug, 'title': clean_name, 'content_md': (sop_text or '').strip()[:20000]}],
        'evals': {'positive_cases': pos, 'negative_cases': neg},
    }


def verify_skill_bundle(
    *,
    slug: str,
    version_num: int,
    entrypoint_md: str,
    files_map: dict[str, str] | None = None,
    evals: dict[str, list[str]] | None = None,
    expected_bundle_sha256: str | None = None,
) -> dict[str, Any]:
    """Verify a skill bundle's integrity, concise 3-part routing spec, and eval cases."""
    errors: list[str] = []
    line_count, sections = parse_entrypoint(entrypoint_md)
    if line_count == 0:
        errors.append('缺少 ENTRYPOINT.md')
    elif line_count > MAX_ENTRYPOINT_LINES:
        errors.append(f'ENTRYPOINT.md 超出 {MAX_ENTRYPOINT_LINES} 行上限（当前 {line_count} 行）')
    for key, label in REQUIRED_SECTIONS:
        if not sections.get(key):
            errors.append(f'ENTRYPOINT.md 缺少必填分段「{label}」')

    eval_report = evaluate_skill_routing_evals(sections, evals)
    if eval_report['positive_total'] == 0 or eval_report['negative_total'] == 0:
        errors.append('evals 必须同时包含正例和反例')
    elif not eval_report['all_passed']:
        errors.append(f"路由考卷未全通过：{eval_report['passed']}/{eval_report['total']}")

    manifest = build_skill_manifest(
        slug=slug,
        version_num=version_num,
        entrypoint_md=entrypoint_md,
        evals=evals,
        extra_files=files_map,
    )
    if expected_bundle_sha256 and expected_bundle_sha256 != manifest['bundle_sha256']:
        errors.append('manifest.json SHA-256 哈希校验不匹配，拒绝加载被篡改技能包')

    return {
        'valid': len(errors) == 0,
        'errors': errors,
        'manifest': manifest,
        'entrypoint_lines': line_count,
        'eval_report': {
            'passed': eval_report['passed'],
            'total': eval_report['total'],
            'positive_passed': eval_report['positive_passed'],
            'negative_passed': eval_report['negative_passed'],
            'failures': [{'kind': f['kind'], 'query': f['query']} for f in eval_report['failures']],
        },
    }


def static_preflight_check(
    *,
    slug: str,
    version_num: int,
    entrypoint_md: str,
    files_map: dict[str, str] | None = None,
    evals: dict[str, list[str]] | None = None,
    required_scopes: list[str] | None = None,
    role_md_template: str = '',
) -> dict[str, Any]:
    """Run full Harness static preflight: 3-part, <=30 lines, evals, least-privilege scopes, and .env/secret scan."""
    res = verify_skill_bundle(
        slug=slug,
        version_num=version_num,
        entrypoint_md=entrypoint_md,
        files_map=files_map,
        evals=evals,
    )
    errors = list(res['errors'])
    scope_report = validate_least_privilege_scopes(required_scopes)
    if not scope_report['passed']:
        errors.append(
            f"违反最小权限原则：禁止申请管理或通配权限（{', '.join(scope_report['blocked_scopes'])}）"
        )

    all_text = '\n'.join([
        entrypoint_md or '',
        role_md_template or '',
        *(str(v or '') for v in (files_map or {}).values()),
        *(str(x or '') for x in ((evals or {}).get('positive_cases') or [])),
        *(str(x or '') for x in ((evals or {}).get('negative_cases') or [])),
    ])
    secret_findings = scan_skill_secrets(all_text)
    if secret_findings:
        errors.append('检测到疑似密钥 / 私钥 / .env 泄露内容，已拦截')

    return {
        **res,
        'valid': len(errors) == 0,
        'errors': errors,
        'required_scopes': scope_report['scopes'],
        'blocked_scopes': scope_report['blocked_scopes'],
        'high_risk_warnings': scope_report['high_risk_warnings'],
        'secret_findings': secret_findings,
        'has_blocking_secret': len(secret_findings) > 0,
    }
