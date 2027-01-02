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
_SECTION_RE = re.compile(
    r'^\s*(?:#{1,4}\s*|[-*]\s*)?(?:\*\*)?(用于|仅当|不要用于)(?:\*\*)?\s*[：:]?(.*)$'
)
_TOKEN_SPLIT_RE = re.compile(r'[\s,，、；;。！？!?/()（）\[\]【】"\'：:·|]+')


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
