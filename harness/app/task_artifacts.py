"""Lightweight deliverable builders for W1 task_execute runs (.txt/.md/.html/.svg/.png).

All outputs are self-contained, sanitized against XSS, and directly previewable in web-console
without external CDN dependencies or heavy image libraries.
"""
from __future__ import annotations

import html
import re
import struct
import zlib
from datetime import datetime, timezone
from typing import Any

_SAFE_FILENAME_RE = re.compile(r'[^\w\u4e00-\u9fff-]+')
_DANGEROUS_SVG_TAG_RE = re.compile(r'<\s*(script|foreignObject|iframe|object|embed)\b[^>]*>.*?<\s*/\s*\1\s*>', re.IGNORECASE | re.DOTALL)
_DANGEROUS_SVG_SELF_RE = re.compile(r'<\s*(script|foreignObject|iframe|object|embed)\b[^>]*/\s*>', re.IGNORECASE)
_SVG_EVENT_ATTR_RE = re.compile(r'\s+on[a-z]+\s*=\s*("[^"]*"|\'[^\']*\'|[^\s>]+)', re.IGNORECASE)
_SVG_JS_URI_RE = re.compile(r'(href|xlink:href)\s*=\s*("|\')\s*(javascript:|data:text/html|https?://)[^"\']*\2', re.IGNORECASE)
_DANGEROUS_HTML_TAG_RE = re.compile(r'<\s*(script|iframe|object|embed|base)\b[^>]*>.*?<\s*/\s*\1\s*>', re.IGNORECASE | re.DOTALL)
_DANGEROUS_HTML_SELF_RE = re.compile(r'<\s*(script|iframe|object|embed|base)\b[^>]*/?\s*>', re.IGNORECASE)
_META_REFRESH_RE = re.compile(r'<\s*meta\b[^>]*http-equiv\s*=\s*["\']?refresh["\']?[^>]*>', re.IGNORECASE)
_EXTERNAL_RES_TAG_RE = re.compile(r'<\s*(link|img)\b[^>]*(href|src)\s*=\s*("|\')\s*https?://[^"\']*\3[^>]*/?\s*>', re.IGNORECASE)
_HTML_JS_URI_RE = re.compile(r'(href|src|action)\s*=\s*("|\')\s*(javascript:|data:text/html)[^"\']*\2', re.IGNORECASE)
_FENCED_HTML_RE = re.compile(r'```(?:html|htm)\s*\n?(.*?)```', re.IGNORECASE | re.DOTALL)
_RAW_HTML_DOC_RE = re.compile(r'(<!doctype\s+html\b.*?</html\s*>|<html\b[^>]*>.*?</html\s*>)', re.IGNORECASE | re.DOTALL)


def _slug(title: str, fallback: str = 'task-deliverable') -> str:
    cleaned = _SAFE_FILENAME_RE.sub('-', (title or '').strip()).strip('-')
    return (cleaned[:48] or fallback)


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime('%Y%m%d-%H%M')


def sanitize_svg(raw_svg: str) -> str:
    """Strip scripts, event handlers, foreignObject, and external/javascript URIs from SVG."""
    s = _DANGEROUS_SVG_TAG_RE.sub('', raw_svg)
    s = _DANGEROUS_SVG_SELF_RE.sub('', s)
    s = _SVG_EVENT_ATTR_RE.sub('', s)
    s = _SVG_JS_URI_RE.sub('', s)
    return s.strip()


def sanitize_html_document(raw_html: str) -> str:
    """Strip active script/embed tags, inline handlers, javascript: URIs, and external CDN links."""
    s = _DANGEROUS_HTML_TAG_RE.sub('', raw_html or '')
    s = _DANGEROUS_HTML_SELF_RE.sub('', s)
    s = _META_REFRESH_RE.sub('', s)
    s = _EXTERNAL_RES_TAG_RE.sub('', s)
    s = _SVG_EVENT_ATTR_RE.sub('', s)
    s = _HTML_JS_URI_RE.sub('', s)
    return s.strip()


def _extract_embedded_html(content_text: str) -> str | None:
    """Extract and sanitize a full HTML document if the LLM already returned raw or fenced HTML."""
    raw = (content_text or '').strip()
    if not raw:
        return None
    fenced = _FENCED_HTML_RE.search(raw)
    if fenced:
        inner = fenced.group(1).strip()
        if re.search(r'<(!doctype\s+html|html|body|div|section|article|table|h1|h2)\b', inner, re.IGNORECASE):
            cleaned = sanitize_html_document(inner)
            if not re.search(r'<\s*html\b', cleaned, re.IGNORECASE):
                cleaned = (
                    '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"/>'
                    '<meta name="viewport" content="width=device-width,initial-scale=1"/></head>'
                    f'<body>{cleaned}</body></html>'
                )
            return cleaned
    doc_match = _RAW_HTML_DOC_RE.search(raw)
    if doc_match:
        return sanitize_html_document(doc_match.group(1))
    return None


def _render_inline_md(text: str) -> str:
    escaped = html.escape(text)
    escaped = re.sub(r'`([^`]+)`', r'<code>\1</code>', escaped)
    escaped = re.sub(r'\*\*([^*]+)\*\*', r'<strong>\1</strong>', escaped)
    return escaped


def _render_markdown_body(content_text: str, fallback: str) -> str:
    lines = (content_text or '').splitlines()
    out: list[str] = []
    idx = 0
    in_ul = False
    in_ol = False

    def close_lists() -> None:
        nonlocal in_ul, in_ol
        if in_ul:
            out.append('</ul>')
            in_ul = False
        if in_ol:
            out.append('</ol>')
            in_ol = False

    while idx < len(lines):
        raw = lines[idx]
        s = raw.strip()
        if not s:
            close_lists()
            idx += 1
            continue
        if s.startswith('```'):
            close_lists()
            code_lines: list[str] = []
            idx += 1
            while idx < len(lines) and not lines[idx].strip().startswith('```'):
                code_lines.append(lines[idx])
                idx += 1
            idx += 1
            out.append(f'<pre><code>{html.escape(chr(10).join(code_lines))}</code></pre>')
            continue
        # Pipe table block
        if '|' in s and idx + 1 < len(lines) and re.match(r'^\|?[\s:\-]+\|[\s:\-\|]+$', lines[idx + 1].strip()):
            close_lists()
            headers = [c.strip() for c in s.strip('|').split('|')]
            idx += 2
            body_rows: list[list[str]] = []
            while idx < len(lines) and '|' in lines[idx] and lines[idx].strip():
                body_rows.append([c.strip() for c in lines[idx].strip().strip('|').split('|')])
                idx += 1
            th_html = ''.join(f'<th>{_render_inline_md(h)}</th>' for h in headers)
            tr_html = ''.join(
                '<tr>' + ''.join(f'<td>{_render_inline_md(c)}</td>' for c in row) + '</tr>'
                for row in body_rows
            )
            out.append(f'<div class="tbl-wrap"><table><thead><tr>{th_html}</tr></thead><tbody>{tr_html}</tbody></table></div>')
            continue
        heading = re.match(r'^(#{1,4})\s+(.+)$', s)
        if heading:
            close_lists()
            lvl = min(4, max(2, len(heading.group(1)) + 1))
            out.append(f'<h{lvl}>{_render_inline_md(heading.group(2).strip())}</h{lvl}>')
            idx += 1
            continue
        if re.match(r'^[\-\*•]\s+', s):
            if in_ol:
                out.append('</ol>')
                in_ol = False
            if not in_ul:
                out.append('<ul>')
                in_ul = True
            item_txt = re.sub(r'^[\-\*•]\s+', '', s)
            out.append(f'<li>{_render_inline_md(item_txt)}</li>')
            idx += 1
            continue
        if re.match(r'^\d+[\.\)、]\s+', s):
            if in_ul:
                out.append('</ul>')
                in_ul = False
            if not in_ol:
                out.append('<ol>')
                in_ol = True
            item_txt = re.sub(r'^\d+[\.\)、]\s+', '', s)
            out.append(f'<li>{_render_inline_md(item_txt)}</li>')
            idx += 1
            continue
        if s.startswith('>'):
            close_lists()
            out.append(f'<blockquote>{_render_inline_md(s.lstrip("> ").strip())}</blockquote>')
            idx += 1
            continue
        close_lists()
        out.append(f'<p>{_render_inline_md(s)}</p>')
        idx += 1
    close_lists()
    return ''.join(out) or f'<p>{html.escape(fallback or "已完成任务交付。")}</p>'


def _extract_bullets(content_text: str, summary: str) -> list[str]:
    lines: list[str] = []
    for raw in (content_text or '').splitlines():
        item = re.sub(r'^[\s\-\*\#\d\.\)、]+', '', raw).strip()
        if item and len(item) >= 2:
            lines.append(item[:56])
        if len(lines) >= 6:
            break
    if not lines and summary:
        lines.append(summary.strip()[:56])
    return lines or ['已完成任务内容生成，详见任务交付说明。']


def _render_vector_svg(*, task_title: str, goal_title: str, summary: str, content_text: str) -> str:
    bullets = _extract_bullets(content_text, summary)
    rows: list[str] = []
    y = 148
    for idx, line in enumerate(bullets, start=1):
        safe = html.escape(line)
        rows.append(
            f'<rect x="44" y="{y - 26}" width="712" height="44" rx="10" fill="#F8FAFC" stroke="#E2E8F0"/>'
            f'<circle cx="72" cy="{y - 4}" r="11" fill="#2563EB"/>'
            f'<text x="72" y="{y}" text-anchor="middle" font-size="12" font-weight="600" fill="#FFFFFF">{idx}</text>'
            f'<text x="96" y="{y + 1}" font-size="14" fill="#0F172A">{safe}</text>'
        )
        y += 58
    height = max(360, y + 42)
    safe_title = html.escape((task_title or '任务交付简图')[:40])
    safe_goal = html.escape((goal_title or '协作目标')[:48])
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="800" height="{height}" viewBox="0 0 800 {height}">'
        f'<rect width="800" height="{height}" rx="16" fill="#FFFFFF" stroke="#E2E8F0" stroke-width="2"/>'
        f'<rect x="0" y="0" width="800" height="92" rx="16" fill="#EFF6FF"/>'
        f'<text x="44" y="42" font-size="20" font-weight="700" fill="#0F172A">{safe_title}</text>'
        f'<text x="44" y="68" font-size="13" fill="#475569">目标：{safe_goal}</text>'
        + ''.join(rows)
        + f'<text x="44" y="{height - 18}" font-size="11" fill="#64748B">自包含矢量交付图 · 生成时间 {_stamp()} UTC</text>'
        + '</svg>'
    )


def _render_lightweight_png(width: int = 320, height: int = 180) -> bytes:
    """Create a valid, lightweight, dependency-free PNG deliverable card using zlib."""
    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack('!I', len(data)) + tag + data + struct.pack('!I', crc)

    raw_rows = bytearray()
    for y in range(height):
        raw_rows.append(0)
        if y < 44:
            rgb = (37, 99, 235)  # brand blue header bar
        elif y == 44 or y in (0, height - 1):
            rgb = (226, 232, 240)
        else:
            rgb = (248, 250, 252)
        raw_rows.extend(bytes(rgb) * width)
    ihdr = struct.pack('!IIBBBBB', width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=6)
    return b'\x89PNG\r\n\x1a\n' + _chunk(b'IHDR', ihdr) + _chunk(b'IDAT', idat) + _chunk(b'IEND', b'')


def _render_task_html(
    *,
    task_title: str,
    goal_title: str,
    summary: str,
    content_text: str,
    acceptance_checks: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
    executor_kind: str,
) -> str:
    assist_banner = (
        '<div class="banner">半成品提示：本任务为「AI 先打底，人来收尾」，请人工审阅、补充后提交最终验收。</div>'
        if executor_kind == 'ai_assist'
        else ''
    )
    check_items = ''.join(
        f'<li><span class="tag {"ok" if c.get("passed") else "warn"}">'
        f'{"通过" if c.get("passed") else "待确认"}</span>'
        f'<strong>{html.escape(str(c.get("label") or ""))}</strong>'
        f'<span>{html.escape(str(c.get("detail") or ""))}</span></li>'
        for c in acceptance_checks
    )
    ev_items = ''.join(
        f'<li>[{html.escape(str(e.get("tier") or "derived"))}] '
        f'{html.escape(str(e.get("source") or ""))}：{html.escape(str(e.get("detail") or ""))}</li>'
        for e in evidence[:12]
    )
    body_html = _render_markdown_body(content_text, summary)
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"/>'
        '<meta name="viewport" content="width=device-width,initial-scale=1"/>'
        f'<title>{html.escape(task_title)}</title>'
        '<style>'
        'body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:#f8fafc;color:#0f172a;margin:0;padding:24px;line-height:1.7;}'
        '.card{max-width:860px;margin:0 auto;background:#fff;border:1px solid #e2e8f0;border-radius:14px;padding:24px 28px;box-shadow:0 1px 2px rgba(15,23,42,.04);}'
        'h1{margin:0 0 6px;font-size:22px;} .meta{color:#475569;font-size:13px;margin-bottom:18px;}'
        '.summary{background:#eff6ff;border-left:4px solid #2563eb;padding:12px 14px;border-radius:8px;margin-bottom:18px;font-size:14px;}'
        '.banner{background:#fffbeb;border:1px solid #fde68a;color:#92400e;padding:10px 14px;border-radius:8px;margin-bottom:16px;font-size:13px;}'
        'h2{font-size:16px;margin:22px 0 8px;border-bottom:1px solid #f1f5f9;padding-bottom:6px;color:#0f172a;}'
        'h3{font-size:14px;margin:16px 0 6px;color:#1e293b;} h4{font-size:13px;margin:12px 0 4px;color:#334155;}'
        'p{margin:8px 0;font-size:14px;} ul,ol{padding-left:20px;margin:8px 0;} li{margin:5px 0;font-size:14px;}'
        'blockquote{margin:10px 0;padding:8px 12px;border-left:3px solid #94a3b8;background:#f8fafc;color:#334155;font-size:13px;}'
        'code{background:#f1f5f9;padding:1px 5px;border-radius:4px;font-size:12px;} pre{background:#0f172a;color:#e2e8f0;padding:12px;border-radius:8px;overflow:auto;font-size:12px;} pre code{background:transparent;padding:0;color:inherit;}'
        '.tbl-wrap{overflow-x:auto;margin:12px 0;} table{width:100%;border-collapse:collapse;font-size:13px;} th,td{border:1px solid #e2e8f0;padding:8px 10px;text-align:left;} th{background:#f8fafc;font-weight:600;}'
        '.tag{display:inline-block;padding:1px 7px;border-radius:999px;font-size:11px;margin-right:8px;}'
        '.tag.ok{background:#dcfce7;color:#166534;} .tag.warn{background:#fef3c7;color:#92400e;}'
        '</style></head><body><main class="card">'
        f'<h1>{html.escape(task_title)}</h1>'
        f'<div class="meta">所属目标：{html.escape(goal_title)} · 生成时间：{_stamp()} UTC</div>'
        f'{assist_banner}'
        f'<section class="summary"><strong>交付摘要：</strong>{html.escape(summary)}</section>'
        f'<section><h2>任务成品正文</h2>{body_html}</section>'
        + (f'<section><h2>验收自检</h2><ul>{check_items}</ul></section>' if check_items else '')
        + (f'<section><h2>参考依据</h2><ul>{ev_items}</ul></section>' if ev_items else '')
        + '</main></body></html>'
    )


from app.office_artifacts import (
    OFFICE_MIME_TYPES,
    build_docx_bytes,
    build_pdf_bytes,
    build_pptx_bytes,
    build_xlsx_bytes,
    build_xmind_bytes,
    visual_self_check_deliverable,
)

SUPPORTED_OUTPUT_FORMATS = ('txt', 'md', 'html', 'svg', 'png', 'docx', 'xlsx', 'pdf', 'xmind', 'pptx')


def _build_artifact_with_meta(
    *,
    task_title: str,
    goal_title: str,
    output_format: str,
    content_text: str,
    summary: str,
    acceptance_checks: list[dict[str, Any]] | None = None,
    evidence: list[dict[str, Any]] | None = None,
    executor_kind: str = 'cloud_ai',
    raw_png_bytes: bytes | None = None,
    max_bullets_per_slide: int = 6,
    max_line_em: float = 34.0,
) -> tuple[str, bytes, str, dict[str, Any]]:
    """Return ``(filename, content_bytes, mime_type, layout_meta)`` for all 10 supported formats."""
    fmt = (output_format or 'html').strip().lower()
    if fmt not in SUPPORTED_OUTPUT_FORMATS:
        fmt = 'html'
    checks = list(acceptance_checks or [])
    ev = list(evidence or [])
    base = f'{_slug(task_title)}-{_stamp()}'

    if fmt == 'docx':
        data, meta = build_docx_bytes(
            task_title=task_title, goal_title=goal_title, summary=summary,
            content_text=content_text, acceptance_checks=checks, evidence=ev, executor_kind=executor_kind,
        )
        return f'{base}.docx', data, OFFICE_MIME_TYPES['docx'], meta

    if fmt == 'xlsx':
        data, meta = build_xlsx_bytes(
            task_title=task_title, goal_title=goal_title, summary=summary,
            content_text=content_text, acceptance_checks=checks, evidence=ev, executor_kind=executor_kind,
        )
        return f'{base}.xlsx', data, OFFICE_MIME_TYPES['xlsx'], meta

    if fmt == 'pptx':
        data, meta = build_pptx_bytes(
            task_title=task_title, goal_title=goal_title, summary=summary,
            content_text=content_text, acceptance_checks=checks, evidence=ev, executor_kind=executor_kind,
            max_bullets_per_slide=max_bullets_per_slide, max_line_em=max_line_em,
        )
        return f'{base}.pptx', data, OFFICE_MIME_TYPES['pptx'], meta

    if fmt == 'xmind':
        data, meta = build_xmind_bytes(
            task_title=task_title, goal_title=goal_title, summary=summary,
            content_text=content_text, acceptance_checks=checks, evidence=ev, executor_kind=executor_kind,
        )
        return f'{base}.xmind', data, OFFICE_MIME_TYPES['xmind'], meta

    if fmt == 'pdf':
        data, meta = build_pdf_bytes(
            task_title=task_title, goal_title=goal_title, summary=summary,
            content_text=content_text, acceptance_checks=checks, evidence=ev, executor_kind=executor_kind,
            max_line_em=max_line_em + 6.0,
        )
        return f'{base}.pdf', data, OFFICE_MIME_TYPES['pdf'], meta

    if fmt == 'txt':
        lines = [
            f'任务：{task_title}',
            f'所属目标：{goal_title}',
            f'交付摘要：{summary}',
        ]
        if executor_kind == 'ai_assist':
            lines.append('提示：本任务为「AI 先打底，人来收尾」，请人工审阅收尾后再提交验收。')
        lines.extend(['', '--- 正文 ---', (content_text or '').strip() or summary])
        if checks:
            lines.extend(['', '--- 验收自检 ---'])
            for c in checks:
                mark = '通过' if c.get('passed') else '待确认'
                lines.append(f'- [{mark}] {c.get("label")}: {c.get("detail")}')
        return f'{base}.txt', '\n'.join(lines).encode('utf-8'), 'text/plain; charset=utf-8', {'sections': 1}

    if fmt == 'md':
        lines = [
            f'# {task_title}',
            '',
            f'> 所属目标：{goal_title}',
            f'> 交付摘要：{summary}',
        ]
        if executor_kind == 'ai_assist':
            lines.append('> 提示：本任务为「AI 先打底，人来收尾」，请人工审阅收尾。')
        lines.extend(['', '## 成品内容', '', (content_text or '').strip() or summary])
        if checks:
            lines.extend(['', '## 验收自检', ''])
            for c in checks:
                box = 'x' if c.get('passed') else ' '
                lines.append(f'- [{box}] **{c.get("label")}**：{c.get("detail")}')
        return f'{base}.md', '\n'.join(lines).encode('utf-8'), 'text/markdown; charset=utf-8', {'sections': 1}

    if fmt == 'svg':
        match = re.search(r'<svg\b[^>]*>.*?</svg>', content_text or '', re.IGNORECASE | re.DOTALL)
        svg_src = sanitize_svg(match.group(0)) if match else ''
        if not svg_src.lower().startswith('<svg'):
            svg_src = _render_vector_svg(
                task_title=task_title, goal_title=goal_title, summary=summary, content_text=content_text,
            )
        return f'{base}.svg', svg_src.encode('utf-8'), 'image/svg+xml', {'sections': 1}

    if fmt == 'png':
        png_bytes = raw_png_bytes if (raw_png_bytes and raw_png_bytes.startswith(b'\x89PNG\r\n\x1a\n')) else _render_lightweight_png()
        return f'{base}.png', png_bytes, 'image/png', {'sections': 1}

    embedded_html = _extract_embedded_html(content_text)
    html_doc = embedded_html or _render_task_html(
        task_title=task_title,
        goal_title=goal_title,
        summary=summary,
        content_text=content_text,
        acceptance_checks=checks,
        evidence=ev,
        executor_kind=executor_kind,
    )
    return f'{base}.html', html_doc.encode('utf-8'), 'text/html; charset=utf-8', {'sections': 1}


def build_task_artifact(
    *,
    task_title: str,
    goal_title: str,
    output_format: str,
    content_text: str,
    summary: str,
    acceptance_checks: list[dict[str, Any]] | None = None,
    evidence: list[dict[str, Any]] | None = None,
    executor_kind: str = 'cloud_ai',
    raw_png_bytes: bytes | None = None,
) -> tuple[str, bytes, str]:
    """Return ``(filename, content_bytes, mime_type)`` for any supported deliverable format."""
    filename, data, mime, _meta = _build_artifact_with_meta(
        task_title=task_title,
        goal_title=goal_title,
        output_format=output_format,
        content_text=content_text,
        summary=summary,
        acceptance_checks=acceptance_checks,
        evidence=evidence,
        executor_kind=executor_kind,
        raw_png_bytes=raw_png_bytes,
    )
    return filename, data, mime


def build_and_verify_task_artifact(
    *,
    task_title: str,
    goal_title: str,
    output_format: str,
    content_text: str,
    summary: str,
    acceptance_checks: list[dict[str, Any]] | None = None,
    evidence: list[dict[str, Any]] | None = None,
    executor_kind: str = 'cloud_ai',
    raw_png_bytes: bytes | None = None,
    initial_max_bullets: int = 6,
    initial_max_line_em: float = 34.0,
) -> tuple[str, bytes, str, dict[str, Any]]:
    """Build deliverable and run visual/layout self-check with up to 1 automatic reflow repair."""
    fmt = (output_format or 'html').strip().lower()
    if fmt not in SUPPORTED_OUTPUT_FORMATS:
        fmt = 'html'
    filename, data, mime, meta = _build_artifact_with_meta(
        task_title=task_title,
        goal_title=goal_title,
        output_format=fmt,
        content_text=content_text,
        summary=summary,
        acceptance_checks=acceptance_checks,
        evidence=evidence,
        executor_kind=executor_kind,
        raw_png_bytes=raw_png_bytes,
        max_bullets_per_slide=initial_max_bullets,
        max_line_em=initial_max_line_em,
    )
    qa = visual_self_check_deliverable(output_format=fmt, content_bytes=data, layout_meta=meta)
    attempts = 1
    auto_repaired = False
    if not qa['passed'] and fmt in ('pptx', 'pdf'):
        # Auto-reflow with tighter line width & fewer bullets per slide
        attempts = 2
        filename, data, mime, meta = _build_artifact_with_meta(
            task_title=task_title,
            goal_title=goal_title,
            output_format=fmt,
            content_text=content_text,
            summary=summary,
            acceptance_checks=acceptance_checks,
            evidence=evidence,
            executor_kind=executor_kind,
            raw_png_bytes=raw_png_bytes,
            max_bullets_per_slide=min(4, max(1, initial_max_bullets - 2)),
            max_line_em=min(28.0, max(18.0, initial_max_line_em - 6.0)),
        )
        qa = visual_self_check_deliverable(output_format=fmt, content_bytes=data, layout_meta=meta)
        auto_repaired = bool(qa['passed'])
    qa['attempts'] = attempts
    qa['auto_repaired'] = auto_repaired
    return filename, data, mime, qa
