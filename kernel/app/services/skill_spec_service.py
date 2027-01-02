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
_SECTION_RE = re.compile(
    r'^\s*(?:#{1,4}\s*|[-*]\s*)?(?:\*\*)?(用于|仅当|不要用于)(?:\*\*)?\s*[：:]?(.*)$'
)
_TOKEN_SPLIT_RE = re.compile(r'[\s,，、；;。！？!?/()（）\[\]【】"\'：:·|]+')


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
) -> dict[str, Any]:
    """Build deterministic SHA-256 manifest and validate all 4 skill engineering criteria."""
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
        sid = str(item.get('skill_id') or f'skill-{idx + 1}').strip() or f'skill-{idx + 1}'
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
        'evals': {
            'positive_cases': list((evals or {}).get('positive_cases') or []),
            'negative_cases': list((evals or {}).get('negative_cases') or []),
        },
        'eval_report': eval_report,
    }
