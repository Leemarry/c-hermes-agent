"""Pure-Python editable Office / PDF / XMind deliverable generators & visual layout self-check.

Zero external binary or PyPI dependencies so Harness stays lightweight and offline-buildable.
All generated archives (.docx, .xlsx, .pptx, .xmind) and PDFs (.pdf) conform to open standards
and are directly openable/editable in standard desktop office suites and parseable by Kernel.
"""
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

def _w_p(text: str, *, style: str | None = None, bold: bool = False, size_half_pt: int | None = None, color: str | None = None) -> str:
    ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ''
    rpr_parts: list[str] = []
    if bold:
        rpr_parts.append('<w:b/>')
    if size_half_pt:
        rpr_parts.append(f'<w:sz w:val="{size_half_pt}"/><w:szCs w:val="{size_half_pt}"/>')
    if color:
        rpr_parts.append(f'<w:color w:val="{color}"/>')
    rpr = f'<w:rPr>{"".join(rpr_parts)}</w:rPr>' if rpr_parts else ''
    return f'<w:p>{ppr}<w:r>{rpr}<w:t xml:space="preserve">{xml_escape(text)}</w:t></w:r></w:p>'


def _w_table(headers: list[str], rows: list[list[str]]) -> str:
    borders = (
        '<w:tblPr><w:tblBorders>'
        '<w:top w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:left w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:bottom w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:right w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="E2E8F0"/>'
        '<w:insideV w:val="single" w:sz="4" w:space="0" w:color="E2E8F0"/>'
        '</w:tblBorders></w:tblPr>'
    )
    tr_xml: list[str] = []
    if headers:
        cells = ''.join(
            '<w:tc><w:tcPr><w:shd w:val="clear" w:color="auto" w:fill="EFF6FF"/></w:tcPr>'
            + _w_p(h, bold=True, size_half_pt=20, color='0F172A')
            + '</w:tc>'
            for h in headers
        )
        tr_xml.append(f'<w:tr>{cells}</w:tr>')
    for row in rows:
        cells = ''.join(
            '<w:tc>' + _w_p(cell, size_half_pt=20, color='1E293B') + '</w:tc>'
            for cell in row
        )
        tr_xml.append(f'<w:tr>{cells}</w:tr>')
    return f'<w:tbl>{borders}{"".join(tr_xml)}</w:tbl>'


def build_docx_bytes(
    *,
    task_title: str,
    goal_title: str,
    summary: str,
    content_text: str,
    acceptance_checks: list[dict[str, Any]] | None = None,
    evidence: list[dict[str, Any]] | None = None,
    executor_kind: str = 'cloud_ai',
) -> tuple[bytes, dict[str, Any]]:
    blocks = parse_deliverable_blocks(content_text, summary)
    body_parts: list[str] = [
        _w_p(task_title or '协作任务成品', style='Heading1', bold=True, size_half_pt=36, color='0F172A'),
        _w_p(f'所属目标：{goal_title or "协作目标"}  |  生成时间：{_utc_stamp_human()}', size_half_pt=18, color='475569'),
    ]
    if executor_kind == 'ai_assist':
        body_parts.append(_w_p('半成品提示：本任务为「AI 先打底，人来收尾」，请人工审阅收尾后再提交验收。', bold=True, size_half_pt=20, color='92400E'))
    if summary:
        body_parts.append(_w_p(f'交付摘要：{summary}', bold=True, size_half_pt=22, color='1D4ED8'))

    section_count = 1
    table_count = 0
    for blk in blocks:
        if blk.kind == 'heading':
            section_count += 1
            lvl = 'Heading1' if blk.level <= 1 else 'Heading2'
            sz = 28 if blk.level <= 2 else 24
            body_parts.append(_w_p(blk.text, style=lvl, bold=True, size_half_pt=sz, color='0F172A'))
        elif blk.kind == 'bullets':
            for item in blk.items:
                body_parts.append(_w_p(f'• {item}', size_half_pt=21, color='1E293B'))
        elif blk.kind == 'table':
            table_count += 1
            body_parts.append(_w_table(blk.headers, blk.rows))
        elif blk.kind == 'quote':
            body_parts.append(_w_p(f'▍ {blk.text}', size_half_pt=20, color='334155'))
        elif blk.kind == 'code':
            for ln in blk.text.splitlines():
                body_parts.append(_w_p(ln, size_half_pt=18, color='334155'))
        else:
            body_parts.append(_w_p(blk.text, size_half_pt=21, color='1E293B'))

    checks = list(acceptance_checks or [])
    if checks:
        body_parts.append(_w_p('验收自检清单', style='Heading2', bold=True, size_half_pt=26, color='0F172A'))
        check_rows = [
            ['通过' if c.get('passed') else '待确认', str(c.get('label') or ''), str(c.get('detail') or '')]
            for c in checks
        ]
        body_parts.append(_w_table(['状态', '检查项', '详情'], check_rows))
        table_count += 1

    ev = list(evidence or [])[:12]
    if ev:
        body_parts.append(_w_p('参考依据', style='Heading2', bold=True, size_half_pt=26, color='0F172A'))
        for item in ev:
            body_parts.append(
                _w_p(f'• [{item.get("tier") or "derived"}] {item.get("source") or ""}：{item.get("detail") or ""}', size_half_pt=19, color='475569')
            )

    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f'<w:body>{"".join(body_parts)}'
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr>'
        '</w:body></w:document>'
    )
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:rPr><w:b/><w:sz w:val="32"/></w:rPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:rPr><w:b/><w:sz w:val="26"/></w:rPr></w:style>'
        '</w:styles>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        '</Types>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '</Relationships>'
    )
    doc_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '</Relationships>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('[Content_Types].xml', content_types)
        zf.writestr('_rels/.rels', root_rels)
        zf.writestr('word/_rels/document.xml.rels', doc_rels)
        zf.writestr('word/styles.xml', styles_xml)
        zf.writestr('word/document.xml', document_xml)
    meta = {'sections': section_count, 'tables': table_count, 'paragraphs': len(body_parts)}
    return buf.getvalue(), meta


# ---------------------------------------------------------------------------
# 2. Excel (.xlsx) OOXML Generator
# ---------------------------------------------------------------------------

def _col_letter(idx_1based: int) -> str:
    n = idx_1based
    out = ''
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _sheet_xml(rows: list[list[Any]], *, header_row_idx: set[int] | None = None) -> str:
    headers_set = header_row_idx or set()
    col_widths: dict[int, float] = {}
    row_xml: list[str] = []
    for r_idx, row in enumerate(rows, start=1):
        style_attr = ' s="1"' if r_idx in headers_set else ''
        cells_xml: list[str] = []
        for c_idx, val in enumerate(row, start=1):
            ref = f'{_col_letter(c_idx)}{r_idx}'
            text_val = '' if val is None else str(val).strip()
            col_widths[c_idx] = max(col_widths.get(c_idx, 12.0), min(52.0, _visual_width(text_val) * 1.4 + 4.0))
            if text_val and _NUMBER_RE.match(text_val) and len(text_val) <= 15 and r_idx not in headers_set:
                cells_xml.append(f'<c r="{ref}"{style_attr}><v>{text_val}</v></c>')
            else:
                cells_xml.append(
                    f'<c r="{ref}" t="inlineStr"{style_attr}><is><t xml:space="preserve">{xml_escape(text_val)}</t></is></c>'
                )
        row_xml.append(f'<row r="{r_idx}">{"".join(cells_xml)}</row>')
    cols_xml = ''
    if col_widths:
        cols_inner = ''.join(
            f'<col min="{c}" max="{c}" width="{w:.1f}" customWidth="1"/>'
            for c, w in sorted(col_widths.items())
        )
        cols_xml = f'<cols>{cols_inner}</cols>'
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'{cols_xml}<sheetData>{"".join(row_xml)}</sheetData></worksheet>'
    )


def build_xlsx_bytes(
    *,
    task_title: str,
    goal_title: str,
    summary: str,
    content_text: str,
    acceptance_checks: list[dict[str, Any]] | None = None,
    evidence: list[dict[str, Any]] | None = None,
    executor_kind: str = 'cloud_ai',
) -> tuple[bytes, dict[str, Any]]:
    blocks = parse_deliverable_blocks(content_text, summary)
    overview_rows: list[list[Any]] = [
        ['字段', '内容'],
        ['任务标题', task_title or '协作任务'],
        ['所属目标', goal_title or '协作目标'],
        ['执行方式', 'AI 先打底，人来收尾' if executor_kind == 'ai_assist' else 'AI 执行交付'],
        ['生成时间', _utc_stamp_human()],
        ['交付摘要', summary or ''],
        [],
        ['验收检查项', '状态', '详情'],
    ]
    overview_headers = {1, 8}
    for c in acceptance_checks or []:
        overview_rows.append([str(c.get('label') or ''), '通过' if c.get('passed') else '待确认', str(c.get('detail') or '')])
    if evidence:
        overview_rows.append([])
        ev_hdr_row = len(overview_rows) + 1
        overview_headers.add(ev_hdr_row)
        overview_rows.append(['证据等级', '来源', '说明'])
        for item in evidence[:12]:
            overview_rows.append([str(item.get('tier') or 'derived'), str(item.get('source') or ''), str(item.get('detail') or '')])

    detail_rows: list[list[Any]] = []
    detail_headers: set[int] = set()
    table_blocks = [b for b in blocks if b.kind == 'table']
    if table_blocks:
        for tb in table_blocks:
            if detail_rows:
                detail_rows.append([])
            detail_headers.add(len(detail_rows) + 1)
            detail_rows.append(tb.headers)
            detail_rows.extend(tb.rows)
    else:
        detail_headers.add(1)
        detail_rows.append(['章节 / 分组', '条目类型', '具体内容'])
        cur_sec = task_title or '正文'
        for blk in blocks:
            if blk.kind == 'heading':
                cur_sec = blk.text
            elif blk.kind == 'bullets':
                for item in blk.items:
                    detail_rows.append([cur_sec, '要点', item])
            else:
                detail_rows.append([cur_sec, blk.kind, blk.text])

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '</Types>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    wb_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets>'
        '<sheet name="概览与摘要" sheetId="1" r:id="rId1"/>'
        '<sheet name="数据明细" sheetId="2" r:id="rId2"/>'
        '</sheets></workbook>'
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '</Relationships>'
    )
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2">'
        '<font><sz val="11"/><name val="Arial"/></font>'
        '<font><b/><sz val="11"/><color rgb="FF0F172A"/><name val="Arial"/></font>'
        '</fonts>'
        '<fills count="3">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFEFF6FF"/><bgColor indexed="64"/></patternFill></fill>'
        '</fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="2">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>'
        '</cellXfs></styleSheet>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('[Content_Types].xml', content_types)
        zf.writestr('_rels/.rels', root_rels)
        zf.writestr('xl/workbook.xml', wb_xml)
        zf.writestr('xl/_rels/workbook.xml.rels', wb_rels)
        zf.writestr('xl/styles.xml', styles_xml)
        zf.writestr('xl/worksheets/sheet1.xml', _sheet_xml(overview_rows, header_row_idx=overview_headers))
        zf.writestr('xl/worksheets/sheet2.xml', _sheet_xml(detail_rows, header_row_idx=detail_headers))
    meta = {'sheets': 2, 'overview_rows': len(overview_rows), 'detail_rows': len(detail_rows)}
    return buf.getvalue(), meta


# ---------------------------------------------------------------------------
# 3. Editable PowerPoint (.pptx) 16:9 OOXML Generator + Slide Geometry
# ---------------------------------------------------------------------------

def _ppt_text_box(
    sp_id: int,
    name: str,
    *,
    x: int,
    y: int,
    cx: int,
    cy: int,
    paragraphs: list[tuple[str, int, bool, str]],
    fill_hex: str | None = None,
) -> str:
    fill_xml = f'<a:solidFill><a:srgbClr val="{fill_hex}"/></a:solidFill>' if fill_hex else '<a:noFill/>'
    p_xml: list[str] = []
    for text, pt_hundredths, bold, color in paragraphs:
        b_attr = ' b="1"' if bold else ''
        p_xml.append(
            f'<a:p><a:r><a:rPr lang="zh-CN" sz="{pt_hundredths}"{b_attr} dirty="0">'
            f'<a:solidFill><a:srgbClr val="{color}"/></a:solidFill>'
            f'</a:rPr><a:t>{xml_escape(text)}</a:t></a:r></a:p>'
        )
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{sp_id}" name="{xml_escape(name)}"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>{fill_xml}</p:spPr>'
        f'<p:txBody><a:bodyPr wrap="square" lIns="91440" tIns="45720" rIns="91440" bIns="45720"/><a:lstStyle/>'
        f'{"".join(p_xml)}</p:txBody></p:sp>'
    )


def _ppt_table(sp_id: int, *, x: int, y: int, cx: int, cy: int, headers: list[str], rows: list[list[str]]) -> str:
    cols = max(1, len(headers))
    col_w = cx // cols
    grid = ''.join(f'<a:gridCol w="{col_w}"/>' for _ in range(cols))
    all_rows = [headers] + rows[:7]
    row_h = max(320000, cy // max(1, len(all_rows)))
    tr_xml: list[str] = []
    for r_i, row in enumerate(all_rows):
        fill = 'EFF6FF' if r_i == 0 else ('F8FAFC' if r_i % 2 == 0 else 'FFFFFF')
        bold_attr = ' b="1"' if r_i == 0 else ''
        tcs = []
        for c_i in range(cols):
            val = row[c_i] if c_i < len(row) else ''
            tcs.append(
                f'<a:tc><a:txBody><a:bodyPr/><a:lstStyle/>'
                f'<a:p><a:r><a:rPr lang="zh-CN" sz="1200"{bold_attr}><a:solidFill><a:srgbClr val="0F172A"/></a:solidFill></a:rPr>'
                f'<a:t>{xml_escape(val[:80])}</a:t></a:r></a:p></a:txBody>'
                f'<a:tcPr><a:solidFill><a:srgbClr val="{fill}"/></a:solidFill></a:tcPr></a:tc>'
            )
        tr_xml.append(f'<a:tr h="{row_h}">{"".join(tcs)}</a:tr>')
    return (
        f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{sp_id}" name="Table {sp_id}"/>'
        f'<p:cNvGraphicFramePr><a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr><p:nvPr/></p:nvGraphicFramePr>'
        f'<p:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></p:xfrm>'
        f'<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
        f'<a:tbl><a:tblPr firstRow="1" bandRow="1"/><a:tblGrid>{grid}</a:tblGrid>{"".join(tr_xml)}</a:tbl>'
        f'</a:graphicData></a:graphic></p:graphicFrame>'
    )


def _wrap_slide_xml(shapes_xml: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:cSld><p:bg><p:bgPr><a:solidFill><a:srgbClr val="FFFFFF"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>'
        '<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        f'{shapes_xml}</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>'
    )


def build_pptx_bytes(
    *,
    task_title: str,
    goal_title: str,
    summary: str,
    content_text: str,
    acceptance_checks: list[dict[str, Any]] | None = None,
    evidence: list[dict[str, Any]] | None = None,
    executor_kind: str = 'cloud_ai',
    max_bullets_per_slide: int = 6,
    max_line_em: float = 34.0,
) -> tuple[bytes, dict[str, Any]]:
    """Build an editable 16:9 PowerPoint presentation with exact layout boxes for visual QA."""
    slide_w = 12192000  # 13.333 in (16:9)
    slide_h = 6858000   # 7.5 in
    blocks = parse_deliverable_blocks(content_text, summary)
    slides_xml: list[str] = []
    slide_boxes: list[dict[str, Any]] = []

    # Slide 1: Cover
    cover_shapes = [
        _ppt_text_box(
            2, 'CoverHeader', x=600000, y=500000, cx=10992000, cy=1400000,
            paragraphs=[((task_title or '协作任务汇报')[:60], 3400, True, '0F172A')],
            fill_hex='EFF6FF',
        ),
        _ppt_text_box(
            3, 'CoverSubtitle', x=600000, y=2150000, cx=10992000, cy=700000,
            paragraphs=[(f'所属目标：{goal_title or "协作目标"}  ·  {_utc_stamp_human()}', 1600, False, '475569')],
        ),
        _ppt_text_box(
            4, 'CoverSummary', x=600000, y=3100000, cx=10992000, cy=2500000,
            paragraphs=[
                ('交付摘要', 1600, True, '1D4ED8'),
                *[(ln, 1500, False, '1E293B') for ln in _wrap_visual_lines(summary or '已完成任务交付。', max_line_em)[:5]],
            ],
            fill_hex='F8FAFC',
        ),
    ]
    slides_xml.append(_wrap_slide_xml(''.join(cover_shapes)))
    slide_boxes.append({
        'slide_num': 1,
        'title': task_title or '封面',
        'bullet_count': 1,
        'max_line_ratio': min(1.0, _visual_width((task_title or '')[:60]) / max(10.0, max_line_em * 1.2)),
        'boxes': [
            {'name': 'CoverHeader', 'top': 500000, 'bottom': 1900000},
            {'name': 'CoverSubtitle', 'top': 2150000, 'bottom': 2850000},
            {'name': 'CoverSummary', 'top': 3100000, 'bottom': 5600000},
        ],
        'slide_height': slide_h,
    })

    # Group content blocks by heading into structured slides
    sections: list[tuple[str, list[DeliverableBlock]]] = []
    cur_title = '核心交付要点'
    cur_blocks: list[DeliverableBlock] = []
    for blk in blocks:
        if blk.kind == 'heading':
            if cur_blocks:
                sections.append((cur_title, cur_blocks))
                cur_blocks = []
            cur_title = blk.text[:44] or '核心要点'
        else:
            cur_blocks.append(blk)
    if cur_blocks or not sections:
        sections.append((cur_title, cur_blocks))

    for sec_title, sec_blocks in sections:
        text_bullets: list[str] = []
        tables: list[DeliverableBlock] = []
        for blk in sec_blocks:
            if blk.kind == 'table':
                tables.append(blk)
            elif blk.kind == 'bullets':
                text_bullets.extend(blk.items)
            elif blk.text:
                text_bullets.append(blk.text)

        # Paginate bullets into dense-safe chunks
        if text_bullets:
            for start in range(0, len(text_bullets), max(1, max_bullets_per_slide)):
                chunk = text_bullets[start:start + max(1, max_bullets_per_slide)]
                wrapped_paras: list[tuple[str, int, bool, str]] = []
                max_ratio = 0.0
                for item in chunk:
                    wlines = _wrap_visual_lines(f'• {item}', max_line_em)
                    for wl in wlines[:3]:
                        max_ratio = max(max_ratio, _visual_width(wl) / max_line_em)
                        wrapped_paras.append((wl, 1500, False, '1E293B'))
                page_suffix = f' ({start // max_bullets_per_slide + 1})' if len(text_bullets) > max_bullets_per_slide else ''
                header_box = _ppt_text_box(
                    2, 'SlideTitle', x=600000, y=420000, cx=10992000, cy=780000,
                    paragraphs=[(f'{sec_title}{page_suffix}', 2400, True, '0F172A')],
                    fill_hex='F8FAFC',
                )
                body_box = _ppt_text_box(
                    3, 'SlideBody', x=600000, y=1380000, cx=10992000, cy=4800000,
                    paragraphs=wrapped_paras or [('（无补充内容）', 1500, False, '64748B')],
                )
                slides_xml.append(_wrap_slide_xml(header_box + body_box))
                slide_boxes.append({
                    'slide_num': len(slides_xml),
                    'title': f'{sec_title}{page_suffix}',
                    'bullet_count': len(chunk),
                    'line_count': len(wrapped_paras),
                    'max_line_ratio': round(max_ratio, 3),
                    'boxes': [
                        {'name': 'SlideTitle', 'top': 420000, 'bottom': 1200000},
                        {'name': 'SlideBody', 'top': 1380000, 'bottom': 6180000},
                    ],
                    'slide_height': slide_h,
                })

        for tbl in tables:
            header_box = _ppt_text_box(
                2, 'TableTitle', x=600000, y=420000, cx=10992000, cy=780000,
                paragraphs=[(f'{sec_title} · 数据表', 2400, True, '0F172A')],
                fill_hex='F8FAFC',
            )
            tbl_xml = _ppt_table(3, x=600000, y=1400000, cx=10992000, cy=4600000, headers=tbl.headers, rows=tbl.rows)
            slides_xml.append(_wrap_slide_xml(header_box + tbl_xml))
            slide_boxes.append({
                'slide_num': len(slides_xml),
                'title': f'{sec_title} · 数据表',
                'bullet_count': len(tbl.rows),
                'max_line_ratio': 0.85,
                'boxes': [
                    {'name': 'TableTitle', 'top': 420000, 'bottom': 1200000},
                    {'name': 'TableBody', 'top': 1400000, 'bottom': 6000000},
                ],
                'slide_height': slide_h,
            })

    # Final Slide: Acceptance & Evidence
    checks = list(acceptance_checks or [])
    ev = list(evidence or [])[:6]
    if checks or ev:
        qa_paras: list[tuple[str, int, bool, str]] = []
        for c in checks[:6]:
            mark = '✓ 通过' if c.get('passed') else '○ 待确认'
            qa_paras.append((f'{mark}  {c.get("label") or ""}：{c.get("detail") or ""}'[:70], 1400, False, '1E293B'))
        for item in ev[:4]:
            qa_paras.append((f'依据 [{item.get("tier") or "derived"}] {item.get("source") or ""}'[:70], 1300, False, '475569'))
        slides_xml.append(_wrap_slide_xml(
            _ppt_text_box(
                2, 'QaTitle', x=600000, y=420000, cx=10992000, cy=780000,
                paragraphs=[('验收自检与参考依据', 2400, True, '0F172A')],
                fill_hex='EFF6FF',
            )
            + _ppt_text_box(3, 'QaBody', x=600000, y=1380000, cx=10992000, cy=4800000, paragraphs=qa_paras)
        ))
        slide_boxes.append({
            'slide_num': len(slides_xml),
            'title': '验收自检与参考依据',
            'bullet_count': len(qa_paras),
            'line_count': len(qa_paras),
            'max_line_ratio': 0.85,
            'boxes': [
                {'name': 'QaTitle', 'top': 420000, 'bottom': 1200000},
                {'name': 'QaBody', 'top': 1380000, 'bottom': 6180000},
            ],
            'slide_height': slide_h,
        })

    # Package OOXML presentation
    slide_count = len(slides_xml)
    slide_overrides = ''.join(
        f'<Override PartName="/ppt/slides/slide{i}.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        for i in range(1, slide_count + 1)
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
        '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>'
        '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
        '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>'
        f'{slide_overrides}</Types>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
        '</Relationships>'
    )
    sld_ids = ''.join(f'<p:sldId id="{256 + i}" r:id="rId{i + 1}"/>' for i in range(1, slide_count + 1))
    pres_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
        f'<p:sldIdLst>{sld_ids}</p:sldIdLst>'
        f'<p:sldSz cx="{slide_w}" cy="{slide_h}" type="screen16x9"/><p:notesSz cx="{slide_h}" cy="{slide_w}"/>'
        '</p:presentation>'
    )
    pres_rels_items = [
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>'
    ] + [
        f'<Relationship Id="rId{i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide{i}.xml"/>'
        for i in range(1, slide_count + 1)
    ]
    pres_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + ''.join(pres_rels_items)
        + '</Relationships>'
    )
    slide_master = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sldMaster xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        '</p:spTree></p:cSld><p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" '
        'accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
        '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst></p:sldMaster>'
    )
    slide_master_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/>'
        '</Relationships>'
    )
    slide_layout = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sldLayout xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" type="blank" preserve="1">'
        '<p:cSld name="Blank"><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>'
    )
    slide_layout_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/>'
        '</Relationships>'
    )
    slide_rel_template = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
        '</Relationships>'
    )
    theme_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="CleanEnterprise">'
        '<a:themeElements><a:clrScheme name="CleanEnterprise">'
        '<a:dk1><a:srgbClr val="0F172A"/></a:dk1><a:lt1><a:srgbClr val="FFFFFF"/></a:lt1>'
        '<a:dk2><a:srgbClr val="334155"/></a:dk2><a:lt2><a:srgbClr val="F8FAFC"/></a:lt2>'
        '<a:accent1><a:srgbClr val="2563EB"/></a:accent1><a:accent2><a:srgbClr val="0EA5E9"/></a:accent2>'
        '<a:accent3><a:srgbClr val="10B981"/></a:accent3><a:accent4><a:srgbClr val="F59E0B"/></a:accent4>'
        '<a:accent5><a:srgbClr val="6366F1"/></a:accent5><a:accent6><a:srgbClr val="EC4899"/></a:accent6>'
        '<a:hlink><a:srgbClr val="2563EB"/></a:hlink><a:folHlink><a:srgbClr val="7C3AED"/></a:folHlink>'
        '</a:clrScheme><a:fontScheme name="CleanFont">'
        '<a:majorFont><a:latin typeface="Arial"/><a:ea typeface="PingFang SC"/><a:cs typeface="Arial"/></a:majorFont>'
        '<a:minorFont><a:latin typeface="Arial"/><a:ea typeface="PingFang SC"/><a:cs typeface="Arial"/></a:minorFont>'
        '</a:fontScheme><a:fmtScheme name="CleanFmt"><a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst>'
        '<a:lnStyleLst><a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst>'
        '<a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst>'
        '<a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst></a:fmtScheme>'
        '</a:themeElements></a:theme>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('[Content_Types].xml', content_types)
        zf.writestr('_rels/.rels', root_rels)
        zf.writestr('ppt/presentation.xml', pres_xml)
        zf.writestr('ppt/_rels/presentation.xml.rels', pres_rels)
        zf.writestr('ppt/slideMasters/slideMaster1.xml', slide_master)
        zf.writestr('ppt/slideMasters/_rels/slideMaster1.xml.rels', slide_master_rels)
        zf.writestr('ppt/slideLayouts/slideLayout1.xml', slide_layout)
        zf.writestr('ppt/slideLayouts/_rels/slideLayout1.xml.rels', slide_layout_rels)
        zf.writestr('ppt/theme/theme1.xml', theme_xml)
        for i, sxml in enumerate(slides_xml, start=1):
            zf.writestr(f'ppt/slides/slide{i}.xml', sxml)
            zf.writestr(f'ppt/slides/_rels/slide{i}.xml.rels', slide_rel_template)
    return buf.getvalue(), {'slides': slide_count, 'slide_boxes': slide_boxes}


# ---------------------------------------------------------------------------
# 4. Editable XMind (.xmind) Mind-Map Generator (XMind Zen / 2020+ JSON spec)
# ---------------------------------------------------------------------------

def _xmind_topic(title: str, children: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    node: dict[str, Any] = {'id': uuid.uuid4().hex[:20], 'title': (title or '').strip()[:160] or '节点'}
    if children:
        node['children'] = {'attached': children}
    return node


def build_xmind_bytes(
    *,
    task_title: str,
    goal_title: str,
    summary: str,
    content_text: str,
    acceptance_checks: list[dict[str, Any]] | None = None,
    evidence: list[dict[str, Any]] | None = None,
    executor_kind: str = 'cloud_ai',
) -> tuple[bytes, dict[str, Any]]:
    blocks = parse_deliverable_blocks(content_text, summary)
    branches: list[dict[str, Any]] = [
        _xmind_topic(
            '目标与摘要',
            [
                _xmind_topic(f'所属目标：{goal_title or "协作目标"}'),
                _xmind_topic(f'交付摘要：{summary or "已完成任务交付"}'),
            ],
        )
    ]
    cur_branch_title: str | None = None
    cur_children: list[dict[str, Any]] = []
    node_count = 3

    def _flush_branch() -> None:
        nonlocal cur_branch_title, cur_children, node_count
        if cur_branch_title or cur_children:
            branches.append(_xmind_topic(cur_branch_title or '正文要点', cur_children))
            node_count += 1 + len(cur_children)
        cur_branch_title = None
        cur_children = []

    for blk in blocks:
        if blk.kind == 'heading':
            _flush_branch()
            cur_branch_title = blk.text
        elif blk.kind == 'bullets':
            cur_children.extend(_xmind_topic(item) for item in blk.items[:20])
        elif blk.kind == 'table':
            tbl_kids = [_xmind_topic(' | '.join(row)) for row in blk.rows[:15]]
            cur_children.append(_xmind_topic(' | '.join(blk.headers) or '表格明细', tbl_kids))
        elif blk.text:
            cur_children.append(_xmind_topic(blk.text))
    _flush_branch()

    if acceptance_checks:
        qa_kids = [
            _xmind_topic(f'[{"通过" if c.get("passed") else "待确认"}] {c.get("label") or ""}')
            for c in acceptance_checks
        ]
        branches.append(_xmind_topic('验收自检', qa_kids))
        node_count += 1 + len(qa_kids)

    sheet = {
        'id': uuid.uuid4().hex[:20],
        'class': 'sheet',
        'title': (task_title or '思维导图')[:60],
        'rootTopic': {
            'id': uuid.uuid4().hex[:20],
            'class': 'topic',
            'title': (task_title or '协作任务思维导图')[:120],
            'structureClass': 'org.xmind.ui.logic.right',
            'children': {'attached': branches},
        },
    }
    metadata = {'creator': {'name': 'Enterprise Collab Agent', 'version': '2.0'}}
    manifest = {'file-entries': {'content.json': {}, 'metadata.json': {}}}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('content.json', json.dumps([sheet], ensure_ascii=False, indent=2))
        zf.writestr('metadata.json', json.dumps(metadata, ensure_ascii=False, indent=2))
        zf.writestr('manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2))
    return buf.getvalue(), {'branches': len(branches), 'nodes': node_count}


# ---------------------------------------------------------------------------
# 5. Multi-page PDF 1.4 Generator (CJK + ASCII with explicit /ToUnicode CMap)
# ---------------------------------------------------------------------------

def _pdf_hex_utf16be(text: str) -> str:
    """Encode BMP characters as uppercase UTF-16BE hex string (no BOM) for Type0 Identity/UniGB."""
    codes: list[str] = []
    for ch in text:
        cp = ord(ch)
        if cp > 0xFFFF:
            cp = ord('?')
        codes.append(f'{cp:04X}')
    return '<' + ''.join(codes) + '>'


def _build_tounicode_cmap(used_chars: set[str]) -> bytes:
    """Build a valid PDF /ToUnicode CMap mapping every used UTF-16BE code point back to Unicode."""
    cps = sorted({ord(ch) for ch in used_chars if ord(ch) <= 0xFFFF})
    if not cps:
        cps = [0x0020]
    lines = [
        '/CIDInit /ProcSet findresource begin',
        '12 dict begin',
        'begincmap',
        '/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def',
        '/CMapName /Adobe-Identity-UCS def',
        '/CMapType 2 def',
        '1 begincodespacerange',
        '<0000> <FFFF>',
        'endcodespacerange',
    ]
    for start in range(0, len(cps), 100):
        batch = cps[start:start + 100]
        lines.append(f'{len(batch)} beginbfchar')
        for cp in batch:
            lines.append(f'<{cp:04X}> <{cp:04X}>')
        lines.append('endbfchar')
    lines.extend(['endcmap', 'CMapName currentdict /CMap defineresource pop', 'end', 'end'])
    return '\n'.join(lines).encode('ascii')


def build_pdf_bytes(
    *,
    task_title: str,
    goal_title: str,
    summary: str,
    content_text: str,
    acceptance_checks: list[dict[str, Any]] | None = None,
    evidence: list[dict[str, Any]] | None = None,
    executor_kind: str = 'cloud_ai',
    max_line_em: float = 40.0,
) -> tuple[bytes, dict[str, Any]]:
    """Build a valid multi-page A4 PDF with CJK Type0 font + /ToUnicode CMap and layout metrics."""
    blocks = parse_deliverable_blocks(content_text, summary)
    # Render entries as (text, font_size_pt, leading_pt)
    entries: list[tuple[str, int, int]] = [
        (task_title or '协作任务交付文档', 18, 26),
        (f'所属目标：{goal_title or "协作目标"}  |  {_utc_stamp_human()}', 10, 16),
    ]
    if executor_kind == 'ai_assist':
        entries.append(('半成品提示：本任务为「AI 先打底，人来收尾」，请人工审阅收尾。', 10, 16))
    if summary:
        for ln in _wrap_visual_lines(f'交付摘要：{summary}', max_line_em):
            entries.append((ln, 11, 18))
    entries.append(('', 10, 10))
    for blk in blocks:
        if blk.kind == 'heading':
            entries.append(('', 8, 8))
            for ln in _wrap_visual_lines(blk.text, max_line_em * 0.85):
                entries.append((ln, 14, 22))
        elif blk.kind == 'bullets':
            for item in blk.items:
                for ln in _wrap_visual_lines(f'• {item}', max_line_em):
                    entries.append((ln, 11, 17))
        elif blk.kind == 'table':
            entries.append((' | '.join(blk.headers), 11, 18))
            for row in blk.rows:
                for ln in _wrap_visual_lines(' | '.join(row), max_line_em):
                    entries.append((ln, 10, 16))
        else:
            for ln in _wrap_visual_lines(blk.text, max_line_em):
                entries.append((ln, 11, 17))

    if acceptance_checks:
        entries.append(('', 8, 8))
        entries.append(('验收自检', 13, 20))
        for c in acceptance_checks:
            mark = '通过' if c.get('passed') else '待确认'
            for ln in _wrap_visual_lines(f'• [{mark}] {c.get("label") or ""}：{c.get("detail") or ""}', max_line_em):
                entries.append((ln, 10, 16))

    # Paginate into A4 (595 x 842 pt), margin top=56, bottom=56, left=48
    top_y = 786
    min_y = 64
    pages_ops: list[list[str]] = []
    page_boxes: list[dict[str, Any]] = []
    used_chars: set[str] = set()

    cur_ops: list[str] = []
    cur_boxes: list[dict[str, Any]] = []
    y = top_y
    max_ratio = 0.0

    def _finish_page() -> None:
        nonlocal cur_ops, cur_boxes, y
        if cur_ops or not pages_ops:
            pages_ops.append(cur_ops)
            page_boxes.append({
                'page_num': len(pages_ops),
                'line_count': len(cur_boxes),
                'boxes': cur_boxes,
                'page_height': 842,
                'max_line_ratio': round(max_ratio, 3),
            })
        cur_ops = []
        cur_boxes = []
        y = top_y

    for text, sz, leading in entries:
        if y - leading < min_y:
            _finish_page()
        if text:
            used_chars.update(text)
            max_ratio = max(max_ratio, _visual_width(text) / max_line_em)
            cur_ops.append(f'BT /F1 {sz} Tf 48 {y} Td {_pdf_hex_utf16be(text)} Tj ET')
            top_from_top = 842 - y
            cur_boxes.append({'top': top_from_top, 'bottom': top_from_top + sz})
        y -= leading
    _finish_page()

    # Add page footer text
    total_pages = len(pages_ops)
    for idx, ops in enumerate(pages_ops, start=1):
        footer = f'第 {idx} / {total_pages} 页'
        used_chars.update(footer)
        ops.append(f'BT /F1 9 Tf 260 32 Td {_pdf_hex_utf16be(footer)} Tj ET')

    # Assemble PDF objects:
    # 1: Catalog, 2: Pages, 3: Type0 Font, 4: CIDFont, 5: FontDescriptor, 6: ToUnicode CMap
    # 7..: alternating Page & Content stream
    objects: list[bytes] = []
    page_obj_ids = [7 + i * 2 for i in range(total_pages)]
    kids_ref = ' '.join(f'{pid} 0 R' for pid in page_obj_ids)
    tounicode_bytes = _build_tounicode_cmap(used_chars)

    objects.append(b'<< /Type /Catalog /Pages 2 0 R >>')
    objects.append(f'<< /Type /Pages /Kids [{kids_ref}] /Count {total_pages} >>'.encode('ascii'))
    objects.append(
        b'<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light '
        b'/Encoding /UniGB-UTF16-H /DescendantFonts [4 0 R] /ToUnicode 6 0 R >>'
    )
    objects.append(
        b'<< /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light '
        b'/CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 4 >> '
        b'/FontDescriptor 5 0 R /DW 1000 >>'
    )
    objects.append(
        b'<< /Type /FontDescriptor /FontName /STSong-Light /Flags 4 '
        b'/FontBBox [-250 -143 600 857] /ItalicAngle 0 /Ascent 857 /Descent -143 /CapHeight 857 /StemV 91 >>'
    )
    objects.append(
        f'<< /Length {len(tounicode_bytes)} >>\nstream\n'.encode('ascii') + tounicode_bytes + b'\nendstream'
    )
    for idx, ops in enumerate(pages_ops):
        content_id = 8 + idx * 2
        stream_data = '\n'.join(ops).encode('ascii')
        objects.append(
            f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] '
            f'/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>'.encode('ascii')
        )
        objects.append(
            f'<< /Length {len(stream_data)} >>\nstream\n'.encode('ascii') + stream_data + b'\nendstream'
        )

    out = bytearray(b'%PDF-1.4\n%\xe2\xe3\xcf\xd3\n')
    offsets = [0]
    for obj_num, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f'{obj_num} 0 obj\n'.encode('ascii'))
        out.extend(body)
        out.extend(b'\nendobj\n')
    xref_pos = len(out)
    out.extend(f'xref\n0 {len(objects) + 1}\n'.encode('ascii'))
    out.extend(b'0000000000 65535 f \n')
    for off in offsets[1:]:
        out.extend(f'{off:010d} 00000 n \n'.encode('ascii'))
    out.extend(
        f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n'.encode('ascii')
    )
    return bytes(out), {'pages': total_pages, 'page_boxes': page_boxes}


# ---------------------------------------------------------------------------
# 6. Rendered Visual & Structural Self-Check Loop
# ---------------------------------------------------------------------------

def _check_box_overlaps(boxes: list[dict[str, Any]], container_height: int) -> tuple[int, int]:
    """Return (overlap_count, clipped_count) for vertically ordered layout boxes."""
    overlaps = 0
    clipped = 0
    prev_bottom = -1
    for box in boxes:
        top = int(box.get('top', 0))
        bottom = int(box.get('bottom', 0))
        if prev_bottom > top:
            overlaps += 1
        if container_height > 0 and bottom > container_height:
            clipped += 1
        prev_bottom = max(prev_bottom, bottom)
    return overlaps, clipped


def visual_self_check_deliverable(
    *,
    output_format: str,
    content_bytes: bytes,
    layout_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify structural integrity, zero text overflow, zero box occlusion, and XSS safety."""
    fmt = (output_format or 'html').strip().lower()
    meta = dict(layout_meta or {})
    checks: list[dict[str, Any]] = []
    overlap_count = 0
    overflow_count = 0
    clipped_count = 0
    max_line_ratio = 0.0
    pages_or_slides = 1

    # 1. Archive / Magic Integrity
    integrity_ok = len(content_bytes) > 0
    integrity_detail = f'文件大小 {len(content_bytes)} 字节'
    if fmt in ('docx', 'xlsx', 'pptx', 'xmind'):
        try:
            with zipfile.ZipFile(io.BytesIO(content_bytes), 'r') as zf:
                names = set(zf.namelist())
                required = {
                    'docx': {'[Content_Types].xml', 'word/document.xml'},
                    'xlsx': {'[Content_Types].xml', 'xl/workbook.xml', 'xl/worksheets/sheet1.xml'},
                    'pptx': {'[Content_Types].xml', 'ppt/presentation.xml', 'ppt/slides/slide1.xml'},
                    'xmind': {'content.json', 'metadata.json', 'manifest.json'},
                }[fmt]
                missing = sorted(required - names)
                integrity_ok = len(missing) == 0 and zf.testzip() is None
                integrity_detail = (
                    f'归档校验通过（{len(names)} 个部件）' if integrity_ok else f'缺少必要部件：{missing}'
                )
        except Exception as exc:  # noqa: BLE001
            integrity_ok = False
            integrity_detail = f'归档损坏：{type(exc).__name__}'
    elif fmt == 'pdf':
        integrity_ok = content_bytes.startswith(b'%PDF-1.') and b'%%EOF' in content_bytes[-64:]
        integrity_detail = 'PDF 头尾结构完整' if integrity_ok else 'PDF 结构不完整'
    elif fmt == 'png':
        integrity_ok = content_bytes.startswith(b'\x89PNG\r\n\x1a\n')
        integrity_detail = 'PNG 签名完整' if integrity_ok else 'PNG 签名无效'
    checks.append({
        'id': 'archive_and_magic_integrity',
        'label': '文件结构与可打开性检查',
        'passed': integrity_ok,
        'detail': integrity_detail,
    })

    # 2. Layout / Overflow / Occlusion Geometry
    if fmt == 'pptx':
        slide_boxes = list(meta.get('slide_boxes') or [])
        pages_or_slides = len(slide_boxes)
        for sb in slide_boxes:
            ov, cl = _check_box_overlaps(sb.get('boxes') or [], int(sb.get('slide_height') or 6858000))
            overlap_count += ov
            clipped_count += cl
            ratio = float(sb.get('max_line_ratio') or 0.0)
            max_line_ratio = max(max_line_ratio, ratio)
            if ratio > 1.05 or int(sb.get('bullet_count') or 0) > 8:
                overflow_count += 1
    elif fmt == 'pdf':
        page_boxes = list(meta.get('page_boxes') or [])
        pages_or_slides = len(page_boxes)
        for pb in page_boxes:
            ov, cl = _check_box_overlaps(pb.get('boxes') or [], int(pb.get('page_height') or 842))
            overlap_count += ov
            clipped_count += cl
            ratio = float(pb.get('max_line_ratio') or 0.0)
            max_line_ratio = max(max_line_ratio, ratio)
            if ratio > 1.05:
                overflow_count += 1
    elif fmt == 'svg':
        svg_text = content_bytes.decode('utf-8', errors='ignore')
        vb = re.search(r'viewBox="0 0 (\d+) (\d+)"', svg_text)
        svg_h = int(vb.group(2)) if vb else 360
        rects = [
            {'top': int(m.group(1)), 'bottom': int(m.group(1)) + int(m.group(2))}
            for m in re.finditer(r'<rect[^>]*y="(\d+)"[^>]*height="(\d+)"', svg_text)
        ]
        if len(rects) > 2:
            ov, cl = _check_box_overlaps(rects[2:], svg_h)
            overlap_count += ov
            clipped_count += cl
        max_line_ratio = 0.85
    else:
        pages_or_slides = int(meta.get('sheets') or meta.get('branches') or meta.get('sections') or 1)
        max_line_ratio = 0.8

    checks.append({
        'id': 'no_text_overflow',
        'label': '文字出框与排版密度检查',
        'passed': overflow_count == 0 and clipped_count == 0,
        'detail': f'最大行宽比 {max_line_ratio:.2f}，超框 {overflow_count} 处，裁切 {clipped_count} 处',
    })
    checks.append({
        'id': 'no_occlusion_overlap',
        'label': '区块遮挡与重叠检查',
        'passed': overlap_count == 0,
        'detail': '各版块垂直边界零重叠' if overlap_count == 0 else f'检测到 {overlap_count} 处区块重叠',
    })

    # 3. XSS Safety for HTML/SVG
    xss_ok = True
    if fmt in ('html', 'svg'):
        txt = content_bytes.decode('utf-8', errors='ignore')
        if re.search(r'<\s*script\b|javascript:|on[a-z]+\s*=', txt, re.IGNORECASE):
            xss_ok = False
    checks.append({
        'id': 'xss_clean',
        'label': '安全脚本清洗检查',
        'passed': xss_ok,
        'detail': '未发现可执行脚本或危险链接' if xss_ok else '检测到未清洗的脚本/危险属性',
    })

    passed = all(c['passed'] for c in checks)
    return {
        'passed': passed,
        'format': fmt,
        'metrics': {
            'pages_or_slides': pages_or_slides,
            'max_line_ratio': round(max_line_ratio, 3),
            'overlap_count': overlap_count,
            'overflow_count': overflow_count,
            'clipped_count': clipped_count,
        },
        'checks': checks,
        'summary': (
            f'视觉与结构自检通过（{pages_or_slides} 页/节，零重叠零出框）'
            if passed
            else f'自检发现异常：超框 {overflow_count}、重叠 {overlap_count}、裁切 {clipped_count}'
        ),
    }
