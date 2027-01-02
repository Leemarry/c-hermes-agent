"""Shared DeliverableBlock model, MIME map, visual wrapping, and markdown parser for Office artifacts."""
from __future__ import annotations

import io
import json
import re
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from xml.sax.saxutils import escape as xml_escape


OFFICE_MIME_TYPES: dict[str, str] = {
    'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    'pdf': 'application/pdf',
    'xmind': 'application/vnd.xmind.workbook',
}

_NUMBER_RE = re.compile(r'^-?\d+(?:\.\d+)?$')


@dataclass
class DeliverableBlock:
    kind: str  # 'heading' | 'paragraph' | 'bullets' | 'table' | 'code' | 'quote'
    level: int = 2
    text: str = ''
    items: list[str] = field(default_factory=list)
    headers: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)


def _utc_stamp_human() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')


def _strip_md_inline(text: str) -> str:
    cleaned = re.sub(r'\*\*([^*]+)\*\*', r'\1', text or '')
    cleaned = re.sub(r'`([^`]+)`', r'\1', cleaned)
    cleaned = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', cleaned)
    return cleaned.strip()


def _visual_width(text: str) -> float:
    """Estimate line display width in CJK em units (CJK=1.0, ASCII=0.55)."""
    w = 0.0
    for ch in text or '':
        w += 1.0 if ord(ch) > 0x7F else 0.55
    return w


def _wrap_visual_lines(text: str, max_em: float) -> list[str]:
    """Wrap text deterministically so no line exceeds max_em display units."""
    limit = max(8.0, float(max_em))
    result: list[str] = []
    for raw_para in (text or '').splitlines():
        para = raw_para.strip()
        if not para:
            continue
        buf: list[str] = []
        width = 0.0
        for ch in para:
            cw = 1.0 if ord(ch) > 0x7F else 0.55
            if buf and width + cw > limit:
                result.append(''.join(buf).rstrip())
                buf = [ch]
                width = cw
            else:
                buf.append(ch)
                width += cw
        if buf:
            result.append(''.join(buf).rstrip())
    return result or ['']


def parse_deliverable_blocks(content_text: str, fallback: str = '') -> list[DeliverableBlock]:
    """Parse Markdown deliverable content into structured blocks for multi-format export."""
    lines = (content_text or '').splitlines()
    blocks: list[DeliverableBlock] = []
    idx = 0
    while idx < len(lines):
        raw = lines[idx]
        s = raw.strip()
        if not s:
            idx += 1
            continue
        if s.startswith('```'):
            code_lines: list[str] = []
            idx += 1
            while idx < len(lines) and not lines[idx].strip().startswith('```'):
                code_lines.append(lines[idx])
                idx += 1
            idx += 1
            blocks.append(DeliverableBlock(kind='code', text='\n'.join(code_lines)))
            continue
        if '|' in s and idx + 1 < len(lines) and re.match(r'^\|?[\s:\-]+\|[\s:\-\|]+$', lines[idx + 1].strip()):
            headers = [_strip_md_inline(c) for c in s.strip('|').split('|')]
            idx += 2
            rows: list[list[str]] = []
            while idx < len(lines) and '|' in lines[idx] and lines[idx].strip():
                row = [_strip_md_inline(c) for c in lines[idx].strip().strip('|').split('|')]
                if len(row) < len(headers):
                    row.extend([''] * (len(headers) - len(row)))
                rows.append(row[:len(headers)])
                idx += 1
            blocks.append(DeliverableBlock(kind='table', headers=headers, rows=rows))
            continue
        heading = re.match(r'^(#{1,4})\s+(.+)$', s)
        if heading:
            blocks.append(
                DeliverableBlock(kind='heading', level=len(heading.group(1)), text=_strip_md_inline(heading.group(2)))
            )
            idx += 1
            continue
        if re.match(r'^(?:[\-\*•]|\d+[\.\)、])\s+', s):
            items: list[str] = []
            while idx < len(lines):
                cur = lines[idx].strip()
                if not cur or not re.match(r'^(?:[\-\*•]|\d+[\.\)、])\s+', cur):
                    break
                items.append(_strip_md_inline(re.sub(r'^(?:[\-\*•]|\d+[\.\)、])\s+', '', cur)))
                idx += 1
            blocks.append(DeliverableBlock(kind='bullets', items=items))
            continue
        if s.startswith('>'):
            quote_lines: list[str] = []
            while idx < len(lines) and lines[idx].strip().startswith('>'):
                quote_lines.append(_strip_md_inline(lines[idx].strip().lstrip('> ')))
                idx += 1
            blocks.append(DeliverableBlock(kind='quote', text=' '.join(quote_lines)))
            continue
        blocks.append(DeliverableBlock(kind='paragraph', text=_strip_md_inline(s)))
        idx += 1
    if not blocks:
        blocks.append(DeliverableBlock(kind='paragraph', text=_strip_md_inline(fallback or '已完成任务交付。')))
    return blocks


# ---------------------------------------------------------------------------
# 1. Word (.docx) OOXML Generator
# ---------------------------------------------------------------------------

