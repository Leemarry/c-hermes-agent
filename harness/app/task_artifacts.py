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
    paragraphs = ''.join(
        f'<p>{html.escape(line)}</p>' for line in (content_text or '').splitlines() if line.strip()
    ) or f'<p>{html.escape(summary or "已完成任务交付。")}</p>'
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"/>'
        '<meta name="viewport" content="width=device-width,initial-scale=1"/>'
        f'<title>{html.escape(task_title)}</title>'
        '<style>'
        'body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:#f8fafc;color:#0f172a;margin:0;padding:24px;line-height:1.65;}'
        '.card{max-width:860px;margin:0 auto;background:#fff;border:1px solid #e2e8f0;border-radius:14px;padding:24px 28px;}'
        'h1{margin:0 0 6px;font-size:22px;} .meta{color:#475569;font-size:13px;margin-bottom:18px;}'
        '.summary{background:#eff6ff;border-left:4px solid #2563eb;padding:12px 14px;border-radius:8px;margin-bottom:18px;font-size:14px;}'
        '.banner{background:#fffbeb;border:1px solid #fde68a;color:#92400e;padding:10px 14px;border-radius:8px;margin-bottom:16px;font-size:13px;}'
        'h2{font-size:15px;margin:20px 0 8px;border-bottom:1px solid #f1f5f9;padding-bottom:6px;}'
        'p{margin:8px 0;font-size:14px;white-space:pre-wrap;} ul{padding-left:18px;margin:6px 0;} li{margin:6px 0;font-size:13px;}'
        '.tag{display:inline-block;padding:1px 7px;border-radius:999px;font-size:11px;margin-right:8px;}'
        '.tag.ok{background:#dcfce7;color:#166534;} .tag.warn{background:#fef3c7;color:#92400e;}'
        '</style></head><body><main class="card">'
        f'<h1>{html.escape(task_title)}</h1>'
        f'<div class="meta">所属目标：{html.escape(goal_title)} · 生成时间：{_stamp()} UTC</div>'
        f'{assist_banner}'
        f'<section class="summary"><strong>交付摘要：</strong>{html.escape(summary)}</section>'
        f'<section><h2>任务成品正文</h2>{paragraphs}</section>'
        + (f'<section><h2>验收自检</h2><ul>{check_items}</ul></section>' if check_items else '')
        + (f'<section><h2>参考依据</h2><ul>{ev_items}</ul></section>' if ev_items else '')
        + '</main></body></html>'
    )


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
    """Return ``(filename, content_bytes, mime_type)`` for the requested lightweight deliverable format."""
    fmt = (output_format or 'html').strip().lower()
    if fmt not in ('txt', 'md', 'html', 'svg', 'png'):
        fmt = 'html'
    checks = list(acceptance_checks or [])
    ev = list(evidence or [])
    base = f'{_slug(task_title)}-{_stamp()}'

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
        return f'{base}.txt', '\n'.join(lines).encode('utf-8'), 'text/plain; charset=utf-8'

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
        return f'{base}.md', '\n'.join(lines).encode('utf-8'), 'text/markdown; charset=utf-8'

    if fmt == 'svg':
        match = re.search(r'<svg\b[^>]*>.*?</svg>', content_text or '', re.IGNORECASE | re.DOTALL)
        svg_src = sanitize_svg(match.group(0)) if match else ''
        if not svg_src.lower().startswith('<svg'):
            svg_src = _render_vector_svg(
                task_title=task_title, goal_title=goal_title, summary=summary, content_text=content_text,
            )
        return f'{base}.svg', svg_src.encode('utf-8'), 'image/svg+xml'

    if fmt == 'png':
        png_bytes = raw_png_bytes if (raw_png_bytes and raw_png_bytes.startswith(b'\x89PNG\r\n\x1a\n')) else _render_lightweight_png()
        return f'{base}.png', png_bytes, 'image/png'

    html_doc = _render_task_html(
        task_title=task_title,
        goal_title=goal_title,
        summary=summary,
        content_text=content_text,
        acceptance_checks=checks,
        evidence=ev,
        executor_kind=executor_kind,
    )
    return f'{base}.html', html_doc.encode('utf-8'), 'text/html; charset=utf-8'
