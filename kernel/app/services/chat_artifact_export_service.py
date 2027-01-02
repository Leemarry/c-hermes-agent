"""Multi-format exporter for chat-to-drawer artifact saving (Doc 32 P2-1).

Uses Kernel's own installed python-docx / openpyxl plus stdlib ZIP/PDF builders so Kernel stays
100% isolated from Harness while producing genuinely openable Office, PDF, and XMind files.
"""
from __future__ import annotations

import io
import json
import re
import uuid
import zipfile
from xml.sax.saxutils import escape as xml_escape

import openpyxl
from docx import Document as DocxDocument

EXPORT_MIME_BY_EXT: dict[str, str] = {
    'md': 'text/markdown; charset=utf-8',
    'txt': 'text/plain; charset=utf-8',
    'html': 'text/html; charset=utf-8',
    'svg': 'image/svg+xml',
    'json': 'application/json; charset=utf-8',
    'csv': 'text/csv; charset=utf-8',
    'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    'pdf': 'application/pdf',
    'xmind': 'application/vnd.xmind.workbook',
}

_NUM_RE = re.compile(r'^-?\d+(?:\.\d+)?$')


def _parse_lines(content: str) -> list[tuple[str, str]]:
    """Return list of (kind, text) items from markdown/plain text."""
    out: list[tuple[str, str]] = []
    for raw in (content or '').splitlines():
        s = raw.strip()
        if not s:
            continue
        m = re.match(r'^#{1,4}\s+(.+)$', s)
        if m:
            out.append(('heading', m.group(1).strip()))
        elif re.match(r'^[\-\*•]\s+', s):
            out.append(('bullet', re.sub(r'^[\-\*•]\s+', '', s)))
        else:
            out.append(('text', s))
    return out or [('text', (content or '').strip() or '对话产物')]


def _parse_md_tables(content: str) -> list[list[list[str]]]:
    lines = (content or '').splitlines()
    tables: list[list[list[str]]] = []
    i = 0
    while i < len(lines):
        s = lines[i].strip()
        if '|' in s and i + 1 < len(lines) and re.match(r'^\|?[\s:\-]+\|[\s:\-\|]+$', lines[i + 1].strip()):
            tbl = [[c.strip() for c in s.strip('|').split('|')]]
            i += 2
            while i < len(lines) and '|' in lines[i] and lines[i].strip():
                tbl.append([c.strip() for c in lines[i].strip().strip('|').split('|')])
                i += 1
            tables.append(tbl)
            continue
        i += 1
    return tables


def _export_docx(title: str, content: str) -> bytes:
    doc = DocxDocument()
    doc.add_heading(title, level=1)
    for kind, text in _parse_lines(content):
        if kind == 'heading':
            doc.add_heading(text, level=2)
        elif kind == 'bullet':
            doc.add_paragraph(f'• {text}')
        else:
            doc.add_paragraph(text)
    for tbl in _parse_md_tables(content):
        if not tbl or not tbl[0]:
            continue
        t = doc.add_table(rows=len(tbl), cols=len(tbl[0]))
        for r_i, row in enumerate(tbl):
            for c_i in range(len(tbl[0])):
                t.cell(r_i, c_i).text = row[c_i] if c_i < len(row) else ''
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _export_xlsx(title: str, content: str) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '对话产物'
    tables = _parse_md_tables(content)
    if tables:
        for tbl in tables:
            for row in tbl:
                ws.append([float(c) if _NUM_RE.match(c) else c for c in row])
            ws.append([])
    else:
        ws.append(['标题', title])
        ws.append(['类型', '内容'])
        for kind, text in _parse_lines(content):
            ws.append([kind, text])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _export_xmind(title: str, content: str) -> bytes:
    branches: list[dict] = []
    cur_title = '要点整理'
    cur_kids: list[dict] = []
    for kind, text in _parse_lines(content):
        if kind == 'heading':
            if cur_kids:
                branches.append({'id': uuid.uuid4().hex[:16], 'title': cur_title[:120], 'children': {'attached': cur_kids}})
                cur_kids = []
            cur_title = text
        else:
            cur_kids.append({'id': uuid.uuid4().hex[:16], 'title': text[:160]})
    if cur_kids or not branches:
        branches.append({'id': uuid.uuid4().hex[:16], 'title': cur_title[:120], 'children': {'attached': cur_kids}})
    sheet = {
        'id': uuid.uuid4().hex[:16],
        'class': 'sheet',
        'title': title[:60],
        'rootTopic': {
            'id': uuid.uuid4().hex[:16],
            'class': 'topic',
            'title': title[:120],
            'structureClass': 'org.xmind.ui.logic.right',
            'children': {'attached': branches},
        },
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('content.json', json.dumps([sheet], ensure_ascii=False, indent=2))
        zf.writestr('metadata.json', json.dumps({'creator': {'name': 'Enterprise Hub', 'version': '2.0'}}, ensure_ascii=False))
        zf.writestr('manifest.json', json.dumps({'file-entries': {'content.json': {}, 'metadata.json': {}}}, ensure_ascii=False))
    return buf.getvalue()


def _export_pptx(title: str, content: str) -> bytes:
    items = _parse_lines(content)
    slides_data: list[tuple[str, list[str]]] = [(title[:60], [t for _, t in items[:5]])]
    rest = [t for _, t in items[5:]]
    for idx in range(0, len(rest), 6):
        slides_data.append((f'{title[:40]} ({idx // 6 + 2})', rest[idx:idx + 6]))
    slides_xml: list[str] = []
    for stitle, bullets in slides_data:
        bp = ''.join(
            f'<a:p><a:r><a:rPr lang="zh-CN" sz="1500"><a:solidFill><a:srgbClr val="1E293B"/></a:solidFill></a:rPr>'
            f'<a:t>{xml_escape(f"• {b[:90]}")}</a:t></a:r></a:p>'
            for b in (bullets or ['内容见正文'])
        )
        slides_xml.append(
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:cSld><p:spTree>'
            '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
            '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
            '<p:spPr><a:xfrm><a:off x="600000" y="420000"/><a:ext cx="10992000" cy="800000"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
            f'<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang="zh-CN" sz="2400" b="1"/><a:t>{xml_escape(stitle)}</a:t></a:r></a:p></p:txBody></p:sp>'
            '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Body"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
            '<p:spPr><a:xfrm><a:off x="600000" y="1400000"/><a:ext cx="10992000" cy="4800000"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
            f'<p:txBody><a:bodyPr wrap="square"/><a:lstStyle/>{bp}</p:txBody></p:sp>'
            '</p:spTree></p:cSld></p:sld>'
        )
    n = len(slides_xml)
    ct = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
        + ''.join(
            f'<Override PartName="/ppt/slides/slide{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
            for i in range(1, n + 1)
        )
        + '</Types>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
        '</Relationships>'
    )
    pres = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:sldIdLst>'
        + ''.join(f'<p:sldId id="{256 + i}" r:id="rId{i}"/>' for i in range(1, n + 1))
        + '</p:sldIdLst><p:sldSz cx="12192000" cy="6858000" type="screen16x9"/></p:presentation>'
    )
    pres_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + ''.join(
            f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide{i}.xml"/>'
            for i in range(1, n + 1)
        )
        + '</Relationships>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('[Content_Types].xml', ct)
        zf.writestr('_rels/.rels', root_rels)
        zf.writestr('ppt/presentation.xml', pres)
        zf.writestr('ppt/_rels/presentation.xml.rels', pres_rels)
        for i, sxml in enumerate(slides_xml, start=1):
            zf.writestr(f'ppt/slides/slide{i}.xml', sxml)
    return buf.getvalue()


def _export_pdf(title: str, content: str) -> bytes:
    lines = [title] + [text for _, text in _parse_lines(content)]
    wrapped: list[str] = []
    for ln in lines:
        for i in range(0, max(1, len(ln)), 38):
            wrapped.append(ln[i:i + 38])
    used = sorted({ord(ch) for line in wrapped for ch in line if ord(ch) <= 0xFFFF}) or [0x0020]
    cmap_lines = [
        '/CIDInit /ProcSet findresource begin 12 dict begin begincmap',
        '/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def',
        '/CMapName /Adobe-Identity-UCS def /CMapType 2 def',
        '1 begincodespacerange <0000> <FFFF> endcodespacerange',
    ]
    for s in range(0, len(used), 100):
        batch = used[s:s + 100]
        cmap_lines.append(f'{len(batch)} beginbfchar')
        cmap_lines.extend(f'<{cp:04X}> <{cp:04X}>' for cp in batch)
        cmap_lines.append('endbfchar')
    cmap_lines.append('endcmap CMapName currentdict /CMap defineresource pop end end')
    cmap = '\n'.join(cmap_lines).encode('ascii')

    def _hex(t: str) -> str:
        return '<' + ''.join(f'{(ord(c) if ord(c) <= 0xFFFF else 63):04X}' for c in t) + '>'

    pages: list[list[str]] = []
    cur: list[str] = []
    y = 786
    for idx, ln in enumerate(wrapped):
        sz = 16 if idx == 0 else 11
        lead = 24 if idx == 0 else 17
        if y - lead < 60:
            pages.append(cur)
            cur = []
            y = 786
        cur.append(f'BT /F1 {sz} Tf 48 {y} Td {_hex(ln)} Tj ET')
        y -= lead
    if cur or not pages:
        pages.append(cur)
    kids = ' '.join(f'{7 + i * 2} 0 R' for i in range(len(pages)))
    objs: list[bytes] = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        f'<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>'.encode('ascii'),
        b'<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light /Encoding /UniGB-UTF16-H /DescendantFonts [4 0 R] /ToUnicode 6 0 R >>',
        b'<< /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light /CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 4 >> /FontDescriptor 5 0 R /DW 1000 >>',
        b'<< /Type /FontDescriptor /FontName /STSong-Light /Flags 4 /FontBBox [-250 -143 600 857] /ItalicAngle 0 /Ascent 857 /Descent -143 /CapHeight 857 /StemV 91 >>',
        f'<< /Length {len(cmap)} >>\nstream\n'.encode('ascii') + cmap + b'\nendstream',
    ]
    for i, ops in enumerate(pages):
        stream = '\n'.join(ops).encode('ascii')
        objs.append(f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> /Contents {8 + i * 2} 0 R >>'.encode('ascii'))
        objs.append(f'<< /Length {len(stream)} >>\nstream\n'.encode('ascii') + stream + b'\nendstream')
    out = bytearray(b'%PDF-1.4\n%\xe2\xe3\xcf\xd3\n')
    offs = [0]
    for i, body in enumerate(objs, start=1):
        offs.append(len(out))
        out.extend(f'{i} 0 obj\n'.encode('ascii') + body + b'\nendobj\n')
    xref = len(out)
    out.extend(f'xref\n0 {len(objs) + 1}\n0000000000 65535 f \n'.encode('ascii'))
    for o in offs[1:]:
        out.extend(f'{o:010d} 00000 n \n'.encode('ascii'))
    out.extend(f'trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode('ascii'))
    return bytes(out)


def export_chat_artifact(filename: str, content: str, fallback_mime: str | None = None) -> tuple[str, bytes, str]:
    """Encode chat content into the requested file extension (.md/.txt/.html/.docx/.xlsx/.pdf/.pptx/.xmind)."""
    safe_name = re.sub(r'[\\/:*?"<>|\r\n]+', '_', (filename or '').strip()).strip(' .') or '对话产物.md'
    ext = safe_name.rsplit('.', 1)[-1].lower() if '.' in safe_name else ''
    if ext not in EXPORT_MIME_BY_EXT:
        safe_name = f'{safe_name}.md'
        ext = 'md'
    stem = safe_name.rsplit('.', 1)[0] or '对话产物'
    if ext == 'docx':
        return safe_name, _export_docx(stem, content), EXPORT_MIME_BY_EXT['docx']
    if ext == 'xlsx':
        return safe_name, _export_xlsx(stem, content), EXPORT_MIME_BY_EXT['xlsx']
    if ext == 'pptx':
        return safe_name, _export_pptx(stem, content), EXPORT_MIME_BY_EXT['pptx']
    if ext == 'xmind':
        return safe_name, _export_xmind(stem, content), EXPORT_MIME_BY_EXT['xmind']
    if ext == 'pdf':
        return safe_name, _export_pdf(stem, content), EXPORT_MIME_BY_EXT['pdf']
    text_out = content
    if ext == 'svg':
        text_out = re.sub(r'<script\b[^>]*>.*?</script>', '', text_out, flags=re.I | re.S)
        text_out = re.sub(r'\son[a-z]+\s*=\s*("[^"]*"|\'[^\']*\'|[^\s>]+)', '', text_out, flags=re.I)
    mime = (fallback_mime or '').strip() or EXPORT_MIME_BY_EXT.get(ext, 'text/markdown; charset=utf-8')
    return safe_name, text_out.encode('utf-8'), mime
