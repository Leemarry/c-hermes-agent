"""Single-source Skill Engineering 4-Piece validator & SHA-256 manifest core.

Stateless pure stdlib module shared by Kernel and Harness so entrypoint parsing,
routing evals, least-privilege scope checks, secret scanning, and manifest hashing
never drift between layers.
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

SECRET_LEAK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ('secret_key', re.compile(r'sk-[A-Za-z0-9_-]{16,}')),
    ('secret_key', re.compile(r'AKIA[0-9A-Z]{16}')),
    ('secret_key', re.compile(r'ghp_[A-Za-z0-9]{20,}')),
    ('secret_key', re.compile(r'Bearer\s+[A-Za-z0-9._-]{16,}')),
    ('secret_key', re.compile(r'-----BEGIN\s+[A-Z ]*PRIVATE KEY-----')),
    ('url_with_creds', re.compile(r'https?://[^:/\s]+:[^@/\s]+@[^\s]+')),
    (
        'env_leak',
        re.compile(
            r'(?i)\b(?:[A-Z0-9_]*(?:API_KEY|SECRET_KEY|ACCESS_KEY|PRIVATE_KEY|DB_PASSWORD|PASSWORD|DATABASE_URL|AUTH_TOKEN))\s*=\s*[^\s#\'"]{4,}'
        ),
    ),
    (
        'env_leak',
        re.compile(
            r'(?i)(?:cat|source|load|read|open|include|printenv|dump)\s+[^\n]*\.env(?:\.[a-z0-9_-]+)?\b|\b\.env(?:\.local|\.prod|\.production)\b'
        ),
    ),
    ('token', re.compile(r'cli_[a-f0-9]{12,}')),
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def scan_skill_secrets(text: str) -> list[dict[str, Any]]:
    """Scan skill text for secret keys, credentialed URLs, private keys, or .env leaks."""
    findings: list[dict[str, Any]] = []
    if not text:
        return findings
    seen: set[tuple[str, int, int]] = set()
    for kind, pat in SECRET_LEAK_PATTERNS:
        for m in pat.finditer(text):
            key = (kind, m.start(), m.end())
            if key in seen:
                continue
            seen.add(key)
            line = text.count('\n', 0, m.start()) + 1
            raw = m.group(0).strip()
            masked = (raw[:4] + '***' + raw[-2:]) if len(raw) > 8 else (raw[:2] + '***')
            findings.append({'type': kind, 'line': line, 'excerpt': masked})
    findings.sort(key=lambda item: (item['line'], item['type']))
    return findings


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


def extract_phrases(clauses: list[str]) -> list[str]:
    phrases: list[str] = []
    for clause in clauses:
        for part in _TOKEN_SPLIT_RE.split(clause):
            tok = part.strip().lower()
            if len(tok) >= 2 and tok not in phrases:
                phrases.append(tok)
    return phrases


def evaluate_skill_routing_evals(
    sections: dict[str, list[str]], evals: dict[str, Any] | None
) -> dict[str, Any]:
    """Deterministically verify positive cases trigger and negative cases are rejected."""
    raw = evals if isinstance(evals, dict) else {}
    pos_cases = [str(c).strip() for c in (raw.get('positive_cases') or []) if str(c).strip()]
    neg_cases = [str(c).strip() for c in (raw.get('negative_cases') or []) if str(c).strip()]
    pos_phrases = extract_phrases(sections.get('use_for', []) + sections.get('only_when', []))
    neg_phrases = extract_phrases(sections.get('do_not_use_for', []))

    failures: list[dict[str, str]] = []
    pos_passed = 0
    for q in pos_cases:
        ql = q.lower()
        matched_pos = any(p in ql for p in pos_phrases)
        blocked_neg = any(p in ql for p in neg_phrases)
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
        ql = q.lower()
        matched_pos = any(p in ql for p in pos_phrases)
        blocked_neg = any(p in ql for p in neg_phrases)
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


def build_skill_manifest(
    *,
    slug: str,
    version_num: int,
    entrypoint_md: str,
    evals: dict[str, Any] | None,
    extra_files: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Compute canonical SHA-256 manifest for ENTRYPOINT.md, evals.json, and extra files."""
    files: list[dict[str, Any]] = []
    entry_bytes = (entrypoint_md or '').encode('utf-8')
    files.append({'path': 'ENTRYPOINT.md', 'sha256': sha256_bytes(entry_bytes), 'bytes': len(entry_bytes)})
    evals_canonical = json.dumps(
        {
            'positive_cases': [str(x).strip() for x in ((evals or {}).get('positive_cases') or []) if str(x).strip()],
            'negative_cases': [str(x).strip() for x in ((evals or {}).get('negative_cases') or []) if str(x).strip()],
        },
        ensure_ascii=False,
        sort_keys=True,
    ).encode('utf-8')
    files.append({'path': 'evals.json', 'sha256': sha256_bytes(evals_canonical), 'bytes': len(evals_canonical)})
    for rel_path, content in sorted((extra_files or {}).items()):
        body = (content or '').encode('utf-8')
        files.append({'path': rel_path, 'sha256': sha256_bytes(body), 'bytes': len(body)})
    files.sort(key=lambda item: item['path'])
    bundle_digest = sha256_bytes(
        json.dumps(
            {'slug': slug, 'version_num': int(version_num), 'files': files},
            ensure_ascii=False,
            sort_keys=True,
        ).encode('utf-8')
    )
    return {
        'schema_version': '1.0',
        'slug': slug,
        'version_num': int(version_num),
        'files': files,
        'bundle_sha256': bundle_digest,
    }
