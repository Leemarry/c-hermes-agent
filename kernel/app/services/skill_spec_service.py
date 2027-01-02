"""Skill Engineering 4-Piece validator & SHA-256 manifest builder (Doc 32 P1-5).

Enforces:
1. Deterministic SHA-256 file manifest (`manifest`)
2. Concise `ENTRYPOINT.md` (<= 30 non-empty lines)
3. Mandatory 3-part routing contract (`用于` / `仅当` / `不要用于`)
4. Deterministic offline routing evals (`evals`: positive_cases & negative_cases)
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

MAX_ENTRYPOINT_LINES = 30
REQUIRED_SECTIONS: tuple[tuple[str, str], ...] = (
    ('use_for', '用于'),
    ('only_when', '仅当'),
    ('do_not_use_for', '不要用于'),
)
FORBIDDEN_SKILL_SCOPES = frozenset({'admin.models.manage', 'admin.rbac.manage', '*', 'all', 'superuser'})
HIGH_RISK_SKILL_SCOPES = frozenset({
    'collab:write',
    'governance:approve_content',
    'member:manage_owned',
    'mcp:external:call',
    'file:delete',
})
_SECTION_RE = re.compile(
    r'^\s*(?:#{1,4}\s*|[-*]\s*)?(?:\*\*)?(用于|仅当|不要用于)(?:\*\*)?\s*[：:]?(.*)$'
)
_TOKEN_SPLIT_RE = re.compile(r'[\s,，、；;。！？!?/()（）\[\]【】"\'：:·|]+')


def validate_least_privilege_scopes(required_scopes: list[str] | None) -> dict[str, Any]:
    """Check requested skill scopes against non-delegatable / wildcard and high-risk lists."""
    clean = list(dict.fromkeys(str(s).strip() for s in (required_scopes or []) if str(s).strip()))
    blocked = [s for s in clean if s in FORBIDDEN_SKILL_SCOPES or s.startswith('admin.')]
    warnings = [s for s in clean if s in HIGH_RISK_SKILL_SCOPES]
    return {
        'scopes': clean,
        'blocked_scopes': blocked,
        'high_risk_warnings': warnings,
        'passed': len(blocked) == 0,
    }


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
    summary = (sop_lines[0][:140] if sop_lines else f'将「{clean_name}」沉淀为可复用标准操作流程')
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


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_entrypoint_sections(entrypoint_md: str) -> tuple[int, dict[str, list[str]]]:
    """Return (non_empty_line_count, {section_key: [clauses...]}) from ENTRYPOINT.md."""
    non_empty = [line.strip() for line in (entrypoint_md or '').splitlines() if line.strip()]
    label_to_key = {label: key for key, label in REQUIRED_SECTIONS}
    sections: dict[str, list[str]] = {key: [] for key, _ in REQUIRED_SECTIONS}
    current: str | None = None
    for line in non_empty:
        m = _SECTION_RE.match(line)
        if m:
            current = label_to_key[m.group(1)]
            rest = m.group(2).strip().lstrip('-*•· ').strip()
            if rest:
                sections[current].append(rest)
            continue
        if current is not None:
            cleaned = line.lstrip('-*•·0123456789. ').strip()
            if cleaned:
                sections[current].append(cleaned)
    return len(non_empty), sections


def _extract_phrases(clauses: list[str]) -> list[str]:
    phrases: list[str] = []
    for clause in clauses:
        for part in _TOKEN_SPLIT_RE.split(clause):
            tok = part.strip().lower()
            if len(tok) >= 2 and tok not in phrases:
                phrases.append(tok)
    return phrases


def _query_matches_phrases(query: str, phrases: list[str]) -> bool:
    q = (query or '').strip().lower()
    if not q or not phrases:
        return False
    return any(p in q for p in phrases)


def evaluate_skill_routing_evals(
    sections: dict[str, list[str]], evals: dict[str, Any] | None
) -> dict[str, Any]:
    """Deterministically check whether positive cases trigger and negative cases are rejected."""
    raw = evals if isinstance(evals, dict) else {}
    pos_cases = [str(c).strip() for c in (raw.get('positive_cases') or []) if str(c).strip()]
    neg_cases = [str(c).strip() for c in (raw.get('negative_cases') or []) if str(c).strip()]
    pos_phrases = _extract_phrases(sections.get('use_for', []) + sections.get('only_when', []))
    neg_phrases = _extract_phrases(sections.get('do_not_use_for', []))

    failures: list[dict[str, str]] = []
    pos_passed = 0
    for q in pos_cases:
        matched_pos = _query_matches_phrases(q, pos_phrases)
        blocked_neg = _query_matches_phrases(q, neg_phrases)
        if matched_pos and not blocked_neg:
            pos_passed += 1
        else:
            failures.append(
                {
                    'kind': 'positive',
                    'query': q,
                    'reason': '命中了「不要用于」禁触词' if blocked_neg else '未命中「用于/仅当」触发词',
                }
            )
    neg_passed = 0
    for q in neg_cases:
        matched_pos = _query_matches_phrases(q, pos_phrases)
        blocked_neg = _query_matches_phrases(q, neg_phrases)
        if (not matched_pos) or blocked_neg:
            neg_passed += 1
        else:
            failures.append(
                {
                    'kind': 'negative',
                    'query': q,
                    'reason': '反例错误触发了技能且未被「不要用于」拦截',
                }
            )
    total = len(pos_cases) + len(neg_cases)
    return {
        'passed': pos_passed + neg_passed,
        'total': total,
        'positive_passed': pos_passed,
        'positive_total': len(pos_cases),
        'negative_passed': neg_passed,
        'negative_total': len(neg_cases),
        'all_passed': total > 0 and len(failures) == 0,
        'failures': failures,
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
        errors.append(
            f'ENTRYPOINT.md 超出上限（当前 {line_count} 非空行，要求 <= {MAX_ENTRYPOINT_LINES} 行）'
        )
    for key, label in REQUIRED_SECTIONS:
        if not sections.get(key):
            errors.append(f'ENTRYPOINT.md 缺少必填分段「{label}」或分段内容为空')

    scope_report = validate_least_privilege_scopes(required_scopes)
    if not scope_report['passed']:
        errors.append(
            f"违反最小权限原则：禁止申请管理或通配权限（{', '.join(scope_report['blocked_scopes'])}）"
        )

    scan_parts: list[str] = [entrypoint_md or '']
    for item in skills_json or []:
        if isinstance(item, dict):
            scan_parts.append(str(item.get('title') or ''))
            scan_parts.append(str(item.get('content_md') or item.get('summary') or ''))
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

    files: list[dict[str, Any]] = []
    entry_bytes = (entrypoint_md or '').encode('utf-8')
    files.append(
        {'path': 'ENTRYPOINT.md', 'sha256': _sha256_bytes(entry_bytes), 'bytes': len(entry_bytes)}
    )
    evals_canonical = json.dumps(
        {
            'positive_cases': list((evals or {}).get('positive_cases') or []),
            'negative_cases': list((evals or {}).get('negative_cases') or []),
        },
        ensure_ascii=False,
        sort_keys=True,
    ).encode('utf-8')
    files.append(
        {'path': 'evals.json', 'sha256': _sha256_bytes(evals_canonical), 'bytes': len(evals_canonical)}
    )
    for idx, item in enumerate(skills_json or []):
        if not isinstance(item, dict):
            continue
        sid = str(item.get('skill_id') or item.get('id') or f'skill-{idx + 1}').strip() or f'skill-{idx + 1}'
        body = str(item.get('content_md') or item.get('summary') or '').encode('utf-8')
        files.append(
            {'path': f'skills/{sid}.md', 'sha256': _sha256_bytes(body), 'bytes': len(body)}
        )
    files.sort(key=lambda f: f['path'])
    bundle_digest = _sha256_bytes(
        json.dumps(
            {'slug': slug, 'version_num': int(version_num), 'files': files},
            ensure_ascii=False,
            sort_keys=True,
        ).encode('utf-8')
    )
    manifest = {
        'schema_version': '1.0',
        'slug': slug,
        'version_num': int(version_num),
        'files': files,
        'bundle_sha256': bundle_digest,
    }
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
