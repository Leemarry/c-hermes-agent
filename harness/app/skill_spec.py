"""Harness-side Skill Engineering 4-Piece verifier (manifest SHA-256 + ENTRYPOINT + 3-part + evals).

Zero cross-layer imports from Kernel; mirrors the contract so Harness runtime and CI can
verify skill bundles independently before mounting or routing them.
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
FORBIDDEN_SCOPES = frozenset({'admin.models.manage', 'admin.rbac.manage', '*', 'all', 'superuser'})
HIGH_RISK_SCOPES = frozenset({'collab:write', 'governance:approve_content', 'member:manage_owned', 'mcp:external:call'})
_SECTION_RE = re.compile(
    r'^\s*(?:#{1,4}\s*|[-*]\s*)?(?:\*\*)?(用于|仅当|不要用于)(?:\*\*)?\s*[：:]?(.*)$'
)
_TOKEN_SPLIT_RE = re.compile(r'[\s,，、；;。！？!?/()（）\[\]【】"\'：:·|]+')
_SECRET_LEAK_RES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ('secret_key', re.compile(r'sk-[A-Za-z0-9_-]{16,}')),
    ('secret_key', re.compile(r'AKIA[0-9A-Z]{16}')),
    ('secret_key', re.compile(r'ghp_[A-Za-z0-9]{20,}')),
    ('secret_key', re.compile(r'Bearer\s+[A-Za-z0-9._-]{16,}')),
    ('secret_key', re.compile(r'-----BEGIN\s+[A-Z ]*PRIVATE KEY-----')),
    ('url_with_creds', re.compile(r'https?://[^:/\s]+:[^@/\s]+@[^\s]+')),
    ('env_leak', re.compile(r'(?i)\b(?:[A-Z0-9_]*(?:API_KEY|SECRET_KEY|ACCESS_KEY|PRIVATE_KEY|DB_PASSWORD|PASSWORD|DATABASE_URL|AUTH_TOKEN))\s*=\s*[^\s#\'"]{4,}')),
    ('env_leak', re.compile(r'(?i)(?:cat|source|load|read|open|include|printenv|dump)\s+[^\n]*\.env(?:\.[a-z0-9_-]+)?\b|\b\.env(?:\.local|\.prod|\.production)\b')),
)


def scan_skill_secrets(text: str) -> list[dict[str, Any]]:
    """Scan skill draft text for secret keys, credentialed URLs, private keys, or .env leaks."""
    findings: list[dict[str, Any]] = []
    if not text:
        return findings
    for kind, pat in _SECRET_LEAK_RES:
        for m in pat.finditer(text):
            line = text.count('\n', 0, m.start()) + 1
            raw = m.group(0).strip()
            masked = (raw[:4] + '***' + raw[-2:]) if len(raw) > 8 else (raw[:2] + '***')
            findings.append({'type': kind, 'line': line, 'excerpt': masked})
    return findings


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
    clean_scopes = list(dict.fromkeys(str(s).strip() for s in (required_scopes or []) if str(s).strip()))
    blocked_scopes = [s for s in clean_scopes if s in FORBIDDEN_SCOPES or s.startswith('admin.')]
    high_risk_warnings = [s for s in clean_scopes if s in HIGH_RISK_SCOPES]
    if blocked_scopes:
        errors.append(f"违反最小权限原则：禁止申请管理或通配权限（{', '.join(blocked_scopes)}）")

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
        'required_scopes': clean_scopes,
        'blocked_scopes': blocked_scopes,
        'high_risk_warnings': high_risk_warnings,
        'secret_findings': secret_findings,
        'has_blocking_secret': len(secret_findings) > 0,
    }


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_entrypoint(entrypoint_md: str) -> tuple[int, dict[str, list[str]]]:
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


def _phrases(clauses: list[str]) -> list[str]:
    out: list[str] = []
    for clause in clauses:
        for tok in _TOKEN_SPLIT_RE.split(clause):
            t = tok.strip().lower()
            if len(t) >= 2 and t not in out:
                out.append(t)
    return out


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

    pos_cases = [str(x).strip() for x in (evals or {}).get('positive_cases', []) if str(x).strip()]
    neg_cases = [str(x).strip() for x in (evals or {}).get('negative_cases', []) if str(x).strip()]
    pos_tokens = _phrases(sections['use_for'] + sections['only_when'])
    neg_tokens = _phrases(sections['do_not_use_for'])

    failures: list[dict[str, str]] = []
    pos_ok = 0
    for q in pos_cases:
        ql = q.lower()
        if any(t in ql for t in pos_tokens) and not any(t in ql for t in neg_tokens):
            pos_ok += 1
        else:
            failures.append({'kind': 'positive', 'query': q})
    neg_ok = 0
    for q in neg_cases:
        ql = q.lower()
        if (not any(t in ql for t in pos_tokens)) or any(t in ql for t in neg_tokens):
            neg_ok += 1
        else:
            failures.append({'kind': 'negative', 'query': q})
    if not pos_cases or not neg_cases:
        errors.append('evals 必须同时包含正例和反例')
    elif failures:
        errors.append(f'路由考卷未全通过：{pos_ok + neg_ok}/{len(pos_cases) + len(neg_cases)}')

    manifest_files: list[dict[str, Any]] = []
    ep_bytes = (entrypoint_md or '').encode('utf-8')
    manifest_files.append({'path': 'ENTRYPOINT.md', 'sha256': _sha256(ep_bytes), 'bytes': len(ep_bytes)})
    evals_bytes = json.dumps(
        {'positive_cases': pos_cases, 'negative_cases': neg_cases}, ensure_ascii=False, sort_keys=True
    ).encode('utf-8')
    manifest_files.append({'path': 'evals.json', 'sha256': _sha256(evals_bytes), 'bytes': len(evals_bytes)})
    for rel_path, content in sorted((files_map or {}).items()):
        b = (content or '').encode('utf-8')
        manifest_files.append({'path': rel_path, 'sha256': _sha256(b), 'bytes': len(b)})
    manifest_files.sort(key=lambda item: item['path'])
    bundle_sha = _sha256(
        json.dumps(
            {'slug': slug, 'version_num': int(version_num), 'files': manifest_files},
            ensure_ascii=False,
            sort_keys=True,
        ).encode('utf-8')
    )
    if expected_bundle_sha256 and expected_bundle_sha256 != bundle_sha:
        errors.append('manifest.json SHA-256 哈希校验不匹配，拒绝加载被篡改技能包')

    return {
        'valid': len(errors) == 0,
        'errors': errors,
        'manifest': {
            'schema_version': '1.0',
            'slug': slug,
            'version_num': int(version_num),
            'files': manifest_files,
            'bundle_sha256': bundle_sha,
        },
        'entrypoint_lines': line_count,
        'eval_report': {
            'passed': pos_ok + neg_ok,
            'total': len(pos_cases) + len(neg_cases),
            'positive_passed': pos_ok,
            'negative_passed': neg_ok,
            'failures': failures,
        },
    }
