import html as _html
import io
import json
import re
import uuid
import xml.etree.ElementTree as ET
import zipfile
import openpyxl
from docx import Document as DocxDocument
from PIL import Image
from pypdf import PdfReader
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.auth_modes import AuthMode
from app.core.tenant import get_current_tenant_id
from app.models.asset import AssetNode, AssetVersion, Collection
from app.models.drawer import Drawer
from app.models.org import User
from app.models.wiki_and_ai import DocumentChunk, WikiCitation
from app.services.ai_client import call_embedding, call_text_llm, call_vision_vlm
from app.services.audit_service import record_audit
from app.services.event_service import get_redis_client, publish_event, resolve_drawer_approver_ids, resolve_related_recipients
from app.services.permission_service import resolve_collection_access
from app.services.prompt_registry_service import resolve_prompt
from app.services.review_assessment_service import assess_submission_value, build_approval_card_payload
from app.services.storage_service import read_object_bytes
from app.services.wiki_service import compile_wiki_for_asset

INGEST_QUEUE_KEY = 'drawer:ingest_queue'
VALID_KINDS = {'general', 'gallery', 'customer', 'worklog'}


def clean_review_summary(raw: str, max_len: int = 80) -> str:
    """Strip HTML tags, markdown image/link markup, and excess whitespace for clean Feishu cards."""
    text = _html.unescape(str(raw or ''))
    text = re.sub(r'!\[[^\]]*\]\([^)]*\)', '', text)
    text = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', text)
    text = re.sub(r'\s+', ' ', re.sub(r'[#*_`>|]+', ' ', re.sub(r'<[^>]+>', ' ', text))).strip()
    if len(text) <= max_len:
        return text
    cut = text[:max_len]
    for sep in ('。', '；', '，', ' '):
        if (pos := cut.rfind(sep)) >= max_len // 2:
            return cut[:pos].rstrip('，； ') + '…'
    return cut + '…'


def _extract_json_obj(raw_text: str) -> dict | None:
    cleaned = raw_text.strip()
    fenced = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', cleaned, re.DOTALL)
    candidate = fenced.group(1) if fenced else cleaned
    if not candidate.startswith('{'):
        return None
    try:
        obj = json.loads(candidate)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _parse_vision_json(raw_text: str) -> tuple[str, str, list[str]]:
    """Parse structured JSON vision/OCR response with plain-text fallback."""
    if (obj := _extract_json_obj(raw_text)) is not None:
        desc, ocr = str(obj.get('description') or '').strip(), str(obj.get('ocr_text') or '').strip()
        tags = [str(t).strip() for t in obj.get('tags') or [] if str(t).strip()][:12]
        return (desc or raw_text.strip(), ocr, tags)
    return (raw_text.strip(), '', [])


def _parse_classification_json(raw_text: str) -> dict | None:
    """Parse strict JSON classification response; return None if model returned non-JSON prose."""
    obj = _extract_json_obj(raw_text)
    return obj if obj and {'matched_collection_name', 'new_collection_name', 'tags'}.intersection(obj) else None


def _extract_fallback_tags(filename: str, mime_type: str, text: str, col_name: str | None) -> list[str]:
    tags = [col_name] if col_name else []
    lower_name = filename.lower()
    for check, label in ((mime_type.startswith('image/'), '图片素材'), (lower_name.endswith('.pdf') or mime_type == 'application/pdf', 'PDF文档'), (lower_name.endswith(('.docx', '.doc')), 'Word文档'), (lower_name.endswith(('.xlsx', '.csv')), '表格数据'), (lower_name.endswith(('.md', '.txt')), '文本资料')):
        if check:
            tags.append(label)
            break
    combined = f'{filename}\n{text[:1500]}'.lower()
    keyword_map = [(('发票', '报销', '金额', '税', '对账', 'invoice'), '财务单据'), (('合同', '协议', '甲方', '乙方', '签署', 'contract'), '合同法务'), (('客户', '报价', '商机', '线索', '拜访', 'client'), '客户跟进'), (('周报', '日报', '会议', '纪要', '汇报', '待办'), '工作纪要'), (('架构', '接口', 'api', '部署', '方案', '需求', 'prd'), '技术方案'), (('海报', '设计', '封面', '宣传', 'banner', 'logo'), '视觉设计')]
    for kws, tag in keyword_map:
        if any(k in combined for k in kws) and tag not in tags:
            tags.append(tag)
    return tags[:8]


def _format_image_text(title: str, desc: str, ocr_text: str, tags: list[str] | None) -> str:
    parts = [f'【图片画面理解】{desc}']
    if ocr_text:
        parts.append(f'【图片 OCR 文字】{ocr_text}')
    if tags:
        parts.append(f"【视觉标签】{', '.join(tags)}")
    parts.append(f'文件名: {title}')
    return '\n'.join(parts)


def extract_text_from_blob(raw_bytes: bytes, filename: str, mime_type: str) -> str:
    lower = filename.lower()
    try:
        if mime_type.startswith('text/') or mime_type in ('application/json', 'application/xml') or lower.endswith(('.md', '.txt', '.csv', '.json', '.py', '.ts', '.tsx', '.yaml', '.yml', '.log')):
            return raw_bytes.decode('utf-8', errors='ignore')[:100000]
        if mime_type == 'application/pdf' or lower.endswith('.pdf'):
            return '\n\n'.join(p.extract_text() or '' for p in PdfReader(io.BytesIO(raw_bytes)).pages[:40])[:100000]
        if lower.endswith('.docx') or 'wordprocessingml' in mime_type:
            doc = DocxDocument(io.BytesIO(raw_bytes))
            parts = [p.text for p in doc.paragraphs if p.text.strip()]
            parts.extend(' | '.join(c.text.strip() for c in row.cells) for t in doc.tables[:20] for row in t.rows)
            return '\n'.join(parts)[:100000]
        if lower.endswith('.xlsx') or 'spreadsheetml' in mime_type:
            wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
            lines: list[str] = []
            for sheet_name in wb.sheetnames[:10]:
                lines.append(f'## 工作表: {sheet_name}')
                for idx, row in enumerate(wb[sheet_name].iter_rows(values_only=True)):
                    if idx >= 300:
                        break
                    vals = [str(c) if c is not None else '' for c in row]
                    if any(vals):
                        lines.append(' | '.join(vals))
            return '\n'.join(lines)[:100000]
        if lower.endswith('.pptx') or 'presentationml' in mime_type:
            with zipfile.ZipFile(io.BytesIO(raw_bytes), 'r') as zf:
                slide_names = sorted(
                    n for n in zf.namelist() if n.startswith('ppt/slides/slide') and n.endswith('.xml')
                )
                slide_texts: list[str] = []
                for idx, sname in enumerate(slide_names[:50], start=1):
                    root = ET.fromstring(zf.read(sname))
                    texts = [
                        (el.text or '').strip()
                        for el in root.iter()
                        if el.tag.endswith('}t') and (el.text or '').strip()
                    ]
                    if texts:
                        slide_texts.append(f'## 第 {idx} 页\n' + '\n'.join(texts))
                return '\n\n'.join(slide_texts)[:100000]
        if lower.endswith('.xmind') or 'xmind' in mime_type:
            with zipfile.ZipFile(io.BytesIO(raw_bytes), 'r') as zf:
                if 'content.json' in zf.namelist():
                    sheets = json.loads(zf.read('content.json').decode('utf-8', errors='ignore'))
                    xmind_lines: list[str] = []

                    def _walk(node: dict, depth: int = 0) -> None:
                        title = str(node.get('title') or '').strip()
                        if title:
                            prefix = '#' * min(4, depth + 1) + ' ' if depth <= 1 else ('  ' * (depth - 1) + '- ')
                            xmind_lines.append(f'{prefix}{title}')
                        children = (node.get('children') or {}).get('attached') or []
                        for child in children[:60]:
                            if isinstance(child, dict):
                                _walk(child, depth + 1)

                    for sheet in (sheets if isinstance(sheets, list) else [])[:5]:
                        if isinstance(sheet, dict) and isinstance(sheet.get('rootTopic'), dict):
                            _walk(sheet['rootTopic'], 0)
                    return '\n'.join(xmind_lines)[:100000]
    except Exception:
        return ''
    return ''


def extract_document_outline(text: str) -> list[dict]:
    """Extract lightweight heading skeleton (Markdown #, Chinese numbered sections, Excel sheets)."""
    outline: list[dict] = []
    if not text:
        return outline
    for idx, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        m_md = re.match(r'^(#{1,4})\s+(.+)$', line)
        if m_md:
            outline.append({'heading': m_md.group(2).strip()[:120], 'level': len(m_md.group(1)), 'start_line': idx})
        elif re.match(r'^(?:[一二三四五六七八九十]+[、.．]|[0-9]{1,2}[.、)]\s*\S|【[^】]{2,40}】)', line) and len(line) <= 80:
            outline.append({'heading': line[:120], 'level': 2, 'start_line': idx})
        if len(outline) >= 80:
            break
    return outline


def chunk_text_structured(text: str, max_chars: int = 900, overlap: int = 120) -> tuple[list[dict], list[dict]]:
    """Structure-aware chunking preserving headings, fenced code blocks, table rows and line numbers."""
    clean = (text or '').strip()
    if not clean:
        return [], []
    lines = clean.splitlines()
    outline = extract_document_outline(clean)
    chunks: list[dict] = []
    heading_stack: list[tuple[int, str]] = []
    buf: list[str] = []
    buf_len = 0
    buf_start_line = 1
    in_code_fence = False

    def _current_section() -> str:
        return ' > '.join(h for _, h in heading_stack[-3:])

    def _flush(end_line: int) -> None:
        nonlocal buf, buf_len
        body = '\n'.join(buf).strip()
        if not body:
            buf, buf_len = [], 0
            return
        chunks.append({
            'content': body,
            'section_path': _current_section(),
            'start_line': buf_start_line,
            'end_line': max(buf_start_line, end_line),
        })
        if overlap > 0 and len(body) > overlap:
            tail_lines: list[str] = []
            tail_len = 0
            for ln in reversed(buf):
                if tail_len + len(ln) > overlap and tail_lines:
                    break
                tail_lines.append(ln)
                tail_len += len(ln) + 1
            tail_lines.reverse()
            buf = tail_lines
            buf_len = sum(len(x) + 1 for x in buf)
        else:
            buf, buf_len = [], 0

    for line_no, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()
        if stripped.startswith('```'):
            in_code_fence = not in_code_fence
        m_md = re.match(r'^(#{1,4})\s+(.+)$', stripped) if not in_code_fence else None
        if m_md:
            if buf:
                _flush(line_no - 1)
                buf, buf_len = [], 0
                buf_start_line = line_no
            lvl = len(m_md.group(1))
            title = m_md.group(2).strip()[:80]
            while heading_stack and heading_stack[-1][0] >= lvl:
                heading_stack.pop()
            heading_stack.append((lvl, title))
        if not buf:
            buf_start_line = line_no
        # Hard split ultra-long single line (e.g., minified text without newlines)
        if len(raw_line) > max_chars and not buf:
            step = max(1, max_chars - overlap)
            for pos in range(0, len(raw_line), step):
                chunks.append({
                    'content': raw_line[pos : pos + max_chars],
                    'section_path': _current_section(),
                    'start_line': line_no,
                    'end_line': line_no,
                })
            buf_start_line = line_no + 1
            continue
        if buf_len + len(raw_line) + 1 > max_chars and buf and not in_code_fence:
            _flush(line_no - 1)
            buf_start_line = max(1, line_no - len(buf))
        buf.append(raw_line)
        buf_len += len(raw_line) + 1
    if buf:
        _flush(len(lines))

    total = len(chunks)
    for idx, ch in enumerate(chunks):
        ch['chunk_index'] = idx
        ch['has_prev'] = idx > 0
        ch['has_next'] = idx < total - 1
    for item in outline:
        ln = int(item.get('start_line') or 1)
        matched = next((c['chunk_index'] for c in chunks if c['start_line'] <= ln <= c['end_line']), 0)
        item['chunk_index'] = matched
    return chunks, outline


def chunk_text(text: str, max_chars: int = 900, overlap: int = 120) -> list[str]:
    structured, _ = chunk_text_structured(text, max_chars=max_chars, overlap=overlap)
    return [c['content'] for c in structured]


async def enqueue_ingest_job(asset_id: uuid.UUID, version_id: uuid.UUID) -> None:
    try:
        r = get_redis_client()
        await r.rpush(INGEST_QUEUE_KEY, json.dumps({'tenant_id': str(get_current_tenant_id()), 'asset_id': str(asset_id), 'version_id': str(version_id)}))
        await r.aclose()
    except Exception:
        pass


async def _can_uploader_use_collection(db: AsyncSession, uploader: User | None, drawer: Drawer, col_id: uuid.UUID) -> bool:
    return uploader is None or (await resolve_collection_access(db, uploader, drawer, col_id)).allows('upload')


async def _heuristic_match_or_create_collection(db: AsyncSession, *, drawer: Drawer, uploader: User | None, asset: AssetNode, extracted_text: str, collections: list[Collection]) -> tuple[Collection | None, str, str]:
    combined = f'{asset.title}\n{extracted_text[:1500]}'.lower()
    domain_specs = [(('发票', '报销', '税号', '对账', '收据', '付款单', 'invoice', 'receipt'), '财务与发票', 'general', ('财务', '发票', '报销')), (('合同', '协议', '甲方', '乙方', '签署', '保密', '法务', '条款', 'contract'), '合同与法务', 'general', ('合同', '法务', '协议')), (('架构', '接口', 'api', '部署', '需求规格', 'prd', '技术方案', '排查'), '技术与方案', 'general', ('技术', '研发', '方案'))]
    for keywords, target_name, target_kind, hints in domain_specs:
        if any(k in combined for k in keywords):
            for c in collections:
                if any(h in c.name for h in hints) and await _can_uploader_use_collection(db, uploader, drawer, c.id):
                    return (c, 'rule_matched', f'文件名/正文命中业务关键词，自动归入已有分类【{c.name}】')
            new_col = Collection(drawer_id=drawer.id, name=target_name, collection_kind=target_kind, custom_schema_json={'auto_created': True, 'created_for_asset': str(asset.id)}, sort_order=max((c.sort_order for c in collections), default=0) + 1)
            db.add(new_col)
            await db.flush()
            collections.append(new_col)
            return (new_col, 'rule_created', f'现有分类不匹配，自动新建专用子分类【{target_name}】')
    for keywords, desired_kind in [(('客户', '报价', '商机', '拜访', '联系人', '线索', '成交', 'client', 'quote'), 'customer'), (('周报', '日报', '会议', '纪要', '汇报', '工作记录', '待办', 'worklog', 'meeting'), 'worklog')]:
        if any(k in combined for k in keywords):
            for c in collections:
                if c.collection_kind == desired_kind and await _can_uploader_use_collection(db, uploader, drawer, c.id):
                    return (c, 'rule_matched', f'正文/文件名匹配【{c.name}】特征')
    if asset.mime_type.startswith('image/'):
        for c in collections:
            if c.collection_kind == 'gallery' and await _can_uploader_use_collection(db, uploader, drawer, c.id):
                return (c, 'rule_matched', f'图片类型素材自动归入【{c.name}】')
    for c in [c for c in collections if c.collection_kind == 'general'] + collections:
        if await _can_uploader_use_collection(db, uploader, drawer, c.id):
            label = '归入抽屉默认分类' if c.collection_kind == 'general' else '归入可用分类'
            return (c, 'rule_matched', f'{label}【{c.name}】')
    return (None, 'unassigned', '暂无可归属的子分类')


async def _auto_classify_and_tag_asset(db: AsyncSession, *, drawer: Drawer, uploader: User | None, asset: AssetNode, extracted_text: str, meta: dict) -> Collection | None:
    collections = list((await db.execute(select(Collection).where(Collection.drawer_id == drawer.id).order_by(Collection.sort_order, Collection.created_at))).scalars().all())
    col_by_id = {c.id: c for c in collections}
    col_by_name = {c.name.strip().lower(): c for c in collections}
    explicit_col = col_by_id.get(asset.collection_id) if asset.collection_id else None
    need_col, need_tags, ai_obj = explicit_col is None, not bool(asset.tags_json), None
    if (need_col or need_tags) and drawer.ai_privacy_mode != 'disabled':
        existing_desc = ', '.join(f'{c.name}({c.collection_kind})' for c in collections) or '暂无子分类'
        cls_prompt, _, _ = await resolve_prompt(db, 'asset_classify', drawer=drawer, include_constraint=True)
        raw_cls = await call_text_llm(db, ai_privacy_mode=drawer.ai_privacy_mode, system_prompt=cls_prompt, user_prompt=f'抽屉: {drawer.name}\n已有子分类: {existing_desc}\n文件名: {asset.title}\nMIME: {asset.mime_type}\n内容摘要:\n{extracted_text[:1200]}', max_tokens=280)
        ai_obj = _parse_classification_json(raw_cls) if raw_cls else None
    chosen_col, cls_mode, cls_reason = explicit_col, 'manual', f'上传时已手动指定分类【{explicit_col.name}】' if explicit_col else ''
    if need_col and ai_obj:
        matched_name = str(ai_obj.get('matched_collection_name') or '').strip()
        suggested_new = str(ai_obj.get('new_collection_name') or '').strip(' "\'“”`')
        suggested_kind = str(ai_obj.get('new_collection_kind') or 'general').strip().lower()
        suggested_kind = suggested_kind if suggested_kind in VALID_KINDS else ('gallery' if asset.mime_type.startswith('image/') else 'general')
        ai_reason = str(ai_obj.get('reason') or 'AI 根据文件内容智能归类').strip()
        if matched_name and matched_name.lower() in col_by_name:
            cand = col_by_name[matched_name.lower()]
            if await _can_uploader_use_collection(db, uploader, drawer, cand.id):
                chosen_col, cls_mode, cls_reason = cand, 'ai_matched', ai_reason
        elif suggested_new and suggested_new.lower() not in {'null', 'none', '无', '未分类'} and 2 <= len(suggested_new) <= 32:
            if suggested_new.lower() in col_by_name:
                cand = col_by_name[suggested_new.lower()]
                if await _can_uploader_use_collection(db, uploader, drawer, cand.id):
                    chosen_col, cls_mode, cls_reason = cand, 'ai_matched', ai_reason
            else:
                new_col = Collection(drawer_id=drawer.id, name=suggested_new, collection_kind=suggested_kind, custom_schema_json={'auto_created': True, 'created_for_asset': str(asset.id)}, sort_order=max((c.sort_order for c in collections), default=0) + 1)
                db.add(new_col)
                await db.flush()
                chosen_col, cls_mode, cls_reason = new_col, 'ai_created', ai_reason or f'AI 判断现有子分类不匹配，自动新建【{suggested_new}】'
    if need_col and chosen_col is None:
        chosen_col, cls_mode, cls_reason = await _heuristic_match_or_create_collection(db, drawer=drawer, uploader=uploader, asset=asset, extracted_text=extracted_text, collections=collections)
    if chosen_col is not None and asset.collection_id != chosen_col.id:
        asset.collection_id = chosen_col.id
    if cls_mode in ('ai_created', 'rule_created') and chosen_col is not None:
        await record_audit(db, action='collection.auto_create', target_type='collection', actor_user_id=asset.created_by, auth_mode=AuthMode.SYSTEM_WORKER.value, target_id=chosen_col.id, drawer_id=drawer.id, origin_id=asset.origin_id, detail_json={'name': chosen_col.name, 'kind': chosen_col.collection_kind, 'reason': cls_reason})
    cand_tags = [str(t).strip() for t in ai_obj['tags'] if str(t).strip()][:8] if ai_obj and isinstance(ai_obj.get('tags'), list) else []
    if not cand_tags and not asset.tags_json:
        cand_tags = _extract_fallback_tags(asset.title, asset.mime_type, extracted_text, chosen_col.name if chosen_col else None)
    if cand_tags:
        asset.tags_json = list(dict.fromkeys([*(asset.tags_json or []), *cand_tags]))[:12]
    meta['classification'] = {'mode': cls_mode, 'collection_id': str(chosen_col.id) if chosen_col else None, 'collection_name': chosen_col.name if chosen_col else None, 'reason': cls_reason}
    return chosen_col


async def build_extracted_text_for_asset(asset: AssetNode, version: AssetVersion) -> str:
    """Build searchable text for a published asset using cached vision/OCR metadata or file text."""
    meta = asset.extracted_metadata_json or {}
    if asset.mime_type.startswith('image/') and meta.get('vision_description'):
        return _format_image_text(asset.title, str(meta['vision_description']), str(meta.get('ocr_text') or ''), asset.tags_json)
    try:
        if (extracted := extract_text_from_blob(await read_object_bytes(version.minio_object_key), asset.title, asset.mime_type)):
            return extracted
    except Exception:
        pass
    return str(meta['text_summary']) if meta.get('text_summary') else f"文件名称: {asset.title} | 类型: {asset.mime_type} | 标签: {', '.join(asset.tags_json or [])}"


async def process_asset_ingest(db: AsyncSession, *, asset_id: uuid.UUID, version_id: uuid.UUID, compile_wiki: bool | None = None) -> dict:
    """Git-watcher ingest pipeline: vision compression + VLM OCR, AI auto-classify/tag, chunks, optional LLM Wiki."""
    asset = (await db.execute(select(AssetNode).where(AssetNode.id == asset_id))).scalar_one_or_none()
    version = (await db.execute(select(AssetVersion).where(AssetVersion.id == version_id))).scalar_one_or_none()
    if asset is None or version is None:
        return {'status': 'missing'}
    source_drawer_id = asset.drawer_id
    drawer = (await db.execute(select(Drawer).where(Drawer.id == source_drawer_id))).scalar_one()
    uploader = (await db.execute(select(User).where(User.id == asset.created_by))).scalar_one_or_none()
    raw_bytes = await read_object_bytes(version.minio_object_key)
    extracted_text, meta, vlm_tags_out = extract_text_from_blob(raw_bytes, asset.title, asset.mime_type), dict(asset.extracted_metadata_json or {}), []
    if asset.mime_type.startswith('image/'):
        try:
            with Image.open(io.BytesIO(raw_bytes)) as img:
                meta['dimensions'], meta['image_format'] = f'{img.width}x{img.height}', img.format
        except Exception:
            pass
        if meta.get('vision_description'):
            extracted_text = _format_image_text(asset.title, str(meta['vision_description']), str(meta.get('ocr_text') or ''), asset.tags_json)
        else:
            vision_stats: dict = {}
            vision_prompt, _, _ = await resolve_prompt(db, 'image_vision', drawer=drawer, include_constraint=True)
            vlm_raw = await call_vision_vlm(db, ai_privacy_mode=drawer.ai_privacy_mode, image_bytes=raw_bytes, mime_type=asset.mime_type, prompt=vision_prompt, compression_stats_out=vision_stats)
            if vision_stats:
                meta['vision_compression'] = vision_stats
            if vlm_raw:
                desc, ocr_text, vlm_tags = _parse_vision_json(vlm_raw)
                meta['vision_description'], meta['ocr_text'] = desc, ocr_text
                vlm_tags_out = [str(t).strip() for t in vlm_tags if str(t).strip()]
                extracted_text = _format_image_text(asset.title, desc, ocr_text, list(dict.fromkeys([*(asset.tags_json or []), *vlm_tags_out]))[:12])
            elif not extracted_text:
                extracted_text = f"图片素材: {asset.title} 尺寸: {meta.get('dimensions', 'unknown')}"
    if not extracted_text:
        extracted_text = f"文件名称: {asset.title} | 类型: {asset.mime_type} | 标签: {', '.join(asset.tags_json or [])}"
    if not asset.mime_type.startswith('image/') and extracted_text and not meta.get('text_summary'):
        meta['text_summary'] = clean_review_summary(extracted_text, max_len=240)
    computed_meta = meta
    asset = await db.scalar(select(AssetNode).where(AssetNode.id == asset_id).with_for_update().execution_options(populate_existing=True))
    if asset is None or asset.is_deleted or asset.current_version_id != version_id or asset.tenant_id != version.tenant_id or asset.drawer_id != source_drawer_id:
        return {'status': 'stale_skipped'}
    drawer = await db.scalar(select(Drawer).where(Drawer.tenant_id == asset.tenant_id, Drawer.id == asset.drawer_id))
    version = await db.scalar(select(AssetVersion).where(AssetVersion.id == version_id))
    if drawer is None or drawer.status != 'active' or version is None:
        return {'status': 'stale_skipped'}
    meta = dict(asset.extracted_metadata_json or {})
    for key in ('dimensions', 'image_format', 'vision_compression', 'vision_description', 'ocr_text', 'text_summary'):
        if key in computed_meta:
            meta[key] = computed_meta[key]
    if vlm_tags_out:
        asset.tags_json = list(dict.fromkeys([*(asset.tags_json or []), *vlm_tags_out]))[:12]
    collection = await _auto_classify_and_tag_asset(db, drawer=drawer, uploader=uploader, asset=asset, extracted_text=extracted_text, meta=meta)
    asset.extracted_metadata_json = meta
    await db.execute(delete(DocumentChunk).where(DocumentChunk.tenant_id == asset.tenant_id, DocumentChunk.asset_id == asset.id))
    chunks: list[str] = []
    if asset.publish_status == 'published':
        structured_chunks, doc_outline = chunk_text_structured(extracted_text)
        chunks = [c['content'] for c in structured_chunks]
        meta = dict(asset.extracted_metadata_json or {})
        meta['outline'] = doc_outline[:80]
        meta['total_chunks'] = len(structured_chunks)
        meta['total_lines'] = len(extracted_text.splitlines())
        asset.extracted_metadata_json = meta
        embeddings = await call_embedding(db, ai_privacy_mode=drawer.ai_privacy_mode, texts=chunks)
        db.add_all([
            DocumentChunk(
                drawer_id=drawer.id,
                collection_id=asset.collection_id,
                asset_id=asset.id,
                asset_version_id=version.id,
                chunk_index=i,
                content_text=sc['content'],
                embedding=embeddings[i] if embeddings and i < len(embeddings) else None,
                metadata_json={
                    'title': asset.title,
                    'mime_type': asset.mime_type,
                    'tags': asset.tags_json or [],
                    'section_path': sc.get('section_path') or '',
                    'start_line': sc.get('start_line'),
                    'end_line': sc.get('end_line'),
                    'has_prev': bool(sc.get('has_prev', False)),
                    'has_next': bool(sc.get('has_next', False)),
                },
            )
            for i, sc in enumerate(structured_chunks)
        ])
    dup_peers = (await db.execute(select(AssetNode).where(AssetNode.drawer_id == drawer.id, AssetNode.id != asset.id, AssetNode.is_deleted.is_(False), AssetNode.title == asset.title))).scalars().all()
    wiki_page = wiki_rev = None
    if (drawer.auto_compile_wiki if compile_wiki is None else compile_wiki) and asset.publish_status == 'published':
        from app.models.wiki_and_ai import WikiRevision
        if (await db.execute(select(WikiCitation.id).join(WikiRevision, WikiRevision.id == WikiCitation.wiki_revision_id).where(WikiCitation.asset_id == asset.id, WikiCitation.asset_version_id == version.id, WikiRevision.status.in_(['committed', 'candidate_pending'])).limit(1))).scalar_one_or_none() is None:
            wiki_page, wiki_rev = await compile_wiki_for_asset(db, drawer=drawer, collection=collection, asset=asset, version=version, extracted_text=extracted_text)
    approvers = await resolve_drawer_approver_ids(db, drawer.id, drawer.owner_user_id, drawer.drawer_type)
    if dup_peers and asset.publish_status == 'published':
        await publish_event(db, event_type='alert.conflict_detected', summary=f'抽屉【{drawer.name}】检测到同名/冲突资料《{asset.title}》，请确认是否合并版本。', recipient_user_ids=approvers + [asset.created_by], drawer_id=drawer.id, context={'asset_id': str(asset.id), 'duplicate_asset_id': str(dup_peers[0].id)}, urgency='high')
    col_label = collection.name if collection else '未分类'
    if asset.publish_status in ('pending_stage1', 'pending_stage2') and meta.get('pending_notified_version') != version.version_num:
        short_code = asset.id.hex[:6].lower()
        assessment = await assess_submission_value(db, drawer=drawer, asset=asset, version=version, extracted_text=extracted_text, collection_name=col_label)
        fallback = f'图片素材（{meta.get("dimensions") or asset.mime_type}），点「看缩略图 / 短链」查看原图。' if asset.mime_type.startswith('image/') else (clean_review_summary(str(meta.get('text_summary') or ''), max_len=64) or '点击「看缩略图 / 短链」或「AI 要点」查阅内容。')
        summary_text, card = build_approval_card_payload(stage_label='待初审' if asset.publish_status == 'pending_stage1' else '待终审', short_code=short_code, drawer_label=f'{drawer.name} / {col_label}', title=asset.title, version_num=version.version_num, uploader_name=uploader.display_name if uploader else '员工', tags=[str(t) for t in (asset.tags_json or []) if str(t).strip()][:4], assessment=assessment, fallback_summary=fallback)
        await publish_event(db, event_type='governance.candidate_pending', summary=summary_text, recipient_user_ids=approvers, drawer_id=drawer.id, context={'asset_id': str(asset.id), 'short_code': short_code, 'approval_card': card, 'wiki_revision_id': str(wiki_rev.id) if wiki_rev else None}, suggested_actions=[{'action': 'approve', 'mcp_tool': 'governance_decide_content', 'required_scope': 'governance:approve_content'}, {'action': 'reject', 'mcp_tool': 'governance_decide_content', 'required_scope': 'governance:approve_content'}], urgency='high')
        meta = dict(asset.extracted_metadata_json or {})
        meta['pending_notified_version'] = version.version_num
        asset.extracted_metadata_json = meta
    elif asset.publish_status == 'published' and drawer.drawer_type != 'personal' and meta.get('published_notified_version') != version.version_num:
        raw_notify = str(meta.get('notify_mode') or 'members')
        notify_mode = raw_notify if raw_notify in ('silent', 'members', 'groups', 'members_and_groups') else 'members'
        if notify_mode != 'silent':
            include_org = drawer.drawer_type == 'company_public' and drawer.visibility_mode == 'org_open' and notify_mode == 'members_and_groups'
            related = await resolve_related_recipients(db, drawer=drawer, actor_user_id=version.editor_user_id, asset=asset, extra_user_ids=approvers, exclude_actor=True, include_org_open_all=include_org)
            if related or notify_mode in ('groups', 'members_and_groups'):
                wiki_note = f'，Wiki《{wiki_page.title}》已同步' if wiki_page else '，已完成自动归类与索引'
                await publish_event(db, event_type='drawer.file_published', summary=f'抽屉【{drawer.name} / {col_label}】更新了《{asset.title}》v{version.version_num}{wiki_note}。', recipient_user_ids=related, drawer_id=drawer.id, context={'asset_id': str(asset.id), 'wiki_page_id': str(wiki_page.id) if wiki_page else None}, notify_mode=notify_mode)
        meta = dict(asset.extracted_metadata_json or {})
        meta['published_notified_version'] = version.version_num
        asset.extracted_metadata_json = meta
    await db.commit()
    try:
        from app.services.insight_service import enqueue_insight_event
        events = (['asset.new_version' if version.version_num > 1 else 'asset.uploaded'] + (['drawer.file_published'] if wiki_page is not None else []) + (['alert.conflict_detected'] if dup_peers else [])) if asset.publish_status == 'published' else []
        for ev_type in dict.fromkeys(events):
            await enqueue_insight_event({'tenant_id': str(asset.tenant_id), 'event_type': ev_type, 'drawer_id': str(drawer.id), 'asset_id': str(asset.id)})
    except Exception:
        pass
    return {'status': 'processed', 'chunks_created': len(chunks), 'collection_id': str(asset.collection_id) if asset.collection_id else None, 'collection_name': collection.name if collection else None, 'classification_mode': meta['classification']['mode'], 'auto_created_collection': meta['classification']['mode'] in ('ai_created', 'rule_created'), 'tags': list(asset.tags_json or []), 'vision_compression': meta.get('vision_compression'), 'wiki_compiled': bool(wiki_page), 'wiki_page_id': str(wiki_page.id) if wiki_page else None, 'wiki_revision_status': wiki_rev.status if wiki_rev else None}


async def compile_drawer_pending_wiki(db: AsyncSession, *, drawer: Drawer, user: User, force_all: bool = False, max_assets: int = 25) -> dict:
    """Batch-compile published assets in a drawer into LLM Wiki on demand, skipping already-cited versions by default."""
    assets = (await db.execute(select(AssetNode).where(AssetNode.drawer_id == drawer.id, AssetNode.is_deleted.is_(False), AssetNode.publish_status == 'published').order_by(AssetNode.created_at.asc()))).scalars().all()
    compiled_count, skipped_count, pages_touched = 0, 0, {}
    for asset in assets:
        if compiled_count >= max_assets:
            break
        if asset.current_version_id is None or not (await resolve_collection_access(db, user, drawer, asset.collection_id)).allows('view_meta'):
            continue
        if not force_all and (await db.execute(select(WikiCitation.id).where(WikiCitation.asset_id == asset.id, WikiCitation.asset_version_id == asset.current_version_id).limit(1))).scalar_one_or_none() is not None:
            skipped_count += 1
            continue
        ver = (await db.execute(select(AssetVersion).where(AssetVersion.id == asset.current_version_id))).scalar_one_or_none()
        if ver is None:
            continue
        col = (await db.execute(select(Collection).where(Collection.id == asset.collection_id))).scalar_one_or_none() if asset.collection_id else None
        existing_chunks = (await db.execute(select(DocumentChunk).where(DocumentChunk.asset_id == asset.id).order_by(DocumentChunk.chunk_index.asc()))).scalars().all()
        extracted_text = '\n'.join(c.content_text for c in existing_chunks) if existing_chunks else (extract_text_from_blob(await read_object_bytes(ver.minio_object_key), asset.title, asset.mime_type) or (asset.extracted_metadata_json or {}).get('vision_description') or f'文件: {asset.title}')
        page, _ = await compile_wiki_for_asset(db, drawer=drawer, collection=col, asset=asset, version=ver, extracted_text=extracted_text)
        compiled_count += 1
        pages_touched[str(page.id)] = page.title
    await db.commit()
    return {'status': 'compiled', 'compiled_count': compiled_count, 'skipped_count': skipped_count, 'pages_touched': [{'id': pid, 'title': title} for pid, title in pages_touched.items()]}
