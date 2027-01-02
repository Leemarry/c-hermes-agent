"""Pure-Python editable PPTX and XMind deliverable builders."""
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

