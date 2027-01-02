"""Pure-Python editable DOCX and XLSX deliverable builders."""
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

from app.office_artifacts_base import (
    OFFICE_MIME_TYPES,
    DeliverableBlock,
    _NUMBER_RE,
    _strip_md_inline,
    _utc_stamp_human,
    _visual_width,
    _wrap_visual_lines,
    parse_deliverable_blocks,
)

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

