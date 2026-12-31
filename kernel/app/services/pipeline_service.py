import html as _html
import io, json, re, uuid, openpyxl; from docx import Document as DocxDocument; from PIL import Image; from pypdf import PdfReader

def clean_review_summary(raw: str, max_len: int = 80) -> str:
    """Strip HTML tags, markdown image/link markup, and excess whitespace for clean Feishu cards."""
    text = _html.unescape(str(raw or ''))
    text = re.sub(r'!\[[^\]]*\]\([^)]*\)', '', text)
    text = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', text)
    text = re.sub(r'<[^>]+>', ' ', text)
    text = re.sub(r'[#*_`>|]+', ' ', text)
    text = re.sub(r'\s+', ' ', text).strip()
    if len(text) <= max_len:
        return text
    cut = text[:max_len]
    for sep in ('。', '；', '，', ' '):
        pos = cut.rfind(sep)
        if pos >= max_len // 2:
            return cut[:pos].rstrip('，； ') + '…'
    return cut + '…'
from sqlalchemy import delete, select; from sqlalchemy.ext.asyncio import AsyncSession; from app.core.tenant import get_current_tenant_id
from app.models.asset import AssetNode, AssetVersion, Collection; from app.models.drawer import Drawer; from app.models.org import User
from app.models.wiki_and_ai import DocumentChunk, WikiCitation
from app.services.ai_client import call_embedding, call_text_llm, call_vision_vlm; from app.services.audit_service import record_audit
from app.services.event_service import get_redis_client, publish_event, resolve_drawer_approver_ids, resolve_related_recipients
from app.services.permission_service import resolve_collection_access; from app.services.storage_service import read_object_bytes
from app.services.prompt_registry_service import resolve_prompt
from app.services.review_assessment_service import assess_submission_value, build_approval_card_payload
from app.services.wiki_service import compile_wiki_for_asset; INGEST_QUEUE_KEY = 'drawer:ingest_queue'
VALID_KINDS = {'general', 'gallery', 'customer', 'worklog'}

def _parse_vision_json(raw_text: str) -> tuple[str, str, list[str]]:
    """Parse structured JSON vision/OCR response with plain-text fallback."""
    cleaned = raw_text.strip(); fenced = re.search('```(?:json)?\\s*(\\{.*?\\})\\s*```', cleaned, re.DOTALL)
    candidate = fenced.group(1) if fenced else cleaned
    if candidate.startswith('{'):
        try:
            obj = json.loads(candidate); desc = str(obj.get('description') or '').strip(); ocr = str(obj.get('ocr_text') or '').strip()
            tags = [str(t).strip() for t in obj.get('tags') or [] if str(t).strip()]; return (desc or cleaned, ocr, tags[:12])
        except Exception:
            pass
    return (cleaned, '', [])

def _parse_classification_json(raw_text: str) -> dict | None:
    """Parse strict JSON classification response; return None if model returned non-JSON prose."""
    cleaned = raw_text.strip(); fenced = re.search('```(?:json)?\\s*(\\{.*?\\})\\s*```', cleaned, re.DOTALL)
    candidate = fenced.group(1) if fenced else cleaned
    if not candidate.startswith('{'):
        return None
    try:
        obj = json.loads(candidate)
        if not isinstance(obj, dict):
            return None
        expected_keys = {'matched_collection_name', 'new_collection_name', 'tags'}
        if not expected_keys.intersection(obj.keys()):
            return None
        return obj
    except Exception:
        return None

def _extract_fallback_tags(filename: str, mime_type: str, text: str, col_name: str | None) -> list[str]:
    """Generate clean fallback tags when no LLM response is available or docs lack tags."""
    tags: list[str] = []
    if col_name:
        tags.append(col_name)
    lower_name = filename.lower()
    if mime_type.startswith('image/'):
        tags.append('图片素材')
    elif lower_name.endswith('.pdf') or mime_type == 'application/pdf':
        tags.append('PDF文档')
    elif lower_name.endswith(('.docx', '.doc')):
        tags.append('Word文档')
    elif lower_name.endswith(('.xlsx', '.csv')):
        tags.append('表格数据')
    elif lower_name.endswith(('.md', '.txt')):
        tags.append('文本资料')
    combined = f'{filename}\n{text[:1500]}'.lower()
    keyword_map = [(('发票', '报销', '金额', '税', '对账', 'invoice'), '财务单据'), (('合同', '协议', '甲方', '乙方', '签署', 'contract'), '合同法务'), (('客户', '报价', '商机', '线索', '拜访', 'client'), '客户跟进'), (('周报', '日报', '会议', '纪要', '汇报', '待办'), '工作纪要'), (('架构', '接口', 'api', '部署', '方案', '需求', 'prd'), '技术方案'), (('海报', '设计', '封面', '宣传', 'banner', 'logo'), '视觉设计')]
    for kws, tag in keyword_map:
        if any((k in combined for k in kws)) and tag not in tags:
            tags.append(tag)
    return tags[:8]

def extract_text_from_blob(raw_bytes: bytes, filename: str, mime_type: str) -> str:
    lower = filename.lower()
    try:
        if mime_type.startswith('text/') or mime_type in ('application/json', 'application/xml') or lower.endswith(('.md', '.txt', '.csv', '.json', '.py', '.ts', '.tsx', '.yaml', '.yml', '.log')):
            return raw_bytes.decode('utf-8', errors='ignore')[:100000]
        if mime_type == 'application/pdf' or lower.endswith('.pdf'):
            reader = PdfReader(io.BytesIO(raw_bytes)); pages = [p.extract_text() or '' for p in reader.pages[:40]]
            return '\n\n'.join(pages)[:100000]
        if lower.endswith('.docx') or 'wordprocessingml' in mime_type:
            doc = DocxDocument(io.BytesIO(raw_bytes)); parts = [p.text for p in doc.paragraphs if p.text.strip()]
            for table in doc.tables[:20]:
                for row in table.rows:
                    parts.append(' | '.join((cell.text.strip() for cell in row.cells)))
            return '\n'.join(parts)[:100000]
        if lower.endswith('.xlsx') or 'spreadsheetml' in mime_type:
            wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True); lines: list[str] = []
            for sheet_name in wb.sheetnames[:10]:
                ws = wb[sheet_name]; lines.append(f'## 工作表: {sheet_name}')
                for idx, row in enumerate(ws.iter_rows(values_only=True)):
                    if idx >= 300:
                        break
                    row_vals = [str(c) if c is not None else '' for c in row]
                    if any(row_vals):
                        lines.append(' | '.join(row_vals))
            return '\n'.join(lines)[:100000]
    except Exception:
        return ''
    return ''

def chunk_text(text: str, max_chars: int=900, overlap: int=120) -> list[str]:
    clean = text.strip()
    if not clean:
        return []
    if len(clean) <= max_chars:
        return [clean]
    chunks: list[str] = []; start = 0; step = max(1, max_chars - overlap)
    while start < len(clean):
        chunks.append(clean[start:start + max_chars]); start += step
    return chunks

async def enqueue_ingest_job(asset_id: uuid.UUID, version_id: uuid.UUID) -> None:
    try:
        r = get_redis_client()
        await r.rpush(INGEST_QUEUE_KEY, json.dumps({'tenant_id': str(get_current_tenant_id()), 'asset_id': str(asset_id), 'version_id': str(version_id)}))
        await r.aclose()
    except Exception:
        pass

async def _can_uploader_use_collection(db: AsyncSession, uploader: User | None, drawer: Drawer, col_id: uuid.UUID) -> bool:
    if uploader is None:
        return True
    acc = await resolve_collection_access(db, uploader, drawer, col_id); return acc.allows('upload')

async def _heuristic_match_or_create_collection(db: AsyncSession, *, drawer: Drawer, uploader: User | None, asset: AssetNode, extracted_text: str, collections: list[Collection]) -> tuple[Collection | None, str, str]:
    """Deterministic content/filename routing into existing or newly created collections."""
    combined = f'{asset.title}\n{extracted_text[:1500]}'.lower()
    domain_specs: list[tuple[tuple[str, ...], str, str, tuple[str, ...]]] = [(('发票', '报销', '税号', '对账', '收据', '付款单', 'invoice', 'receipt'), '财务与发票', 'general', ('财务', '发票', '报销')), (('合同', '协议', '甲方', '乙方', '签署', '保密', '法务', '条款', 'contract'), '合同与法务', 'general', ('合同', '法务', '协议')), (('架构', '接口', 'api', '部署', '需求规格', 'prd', '技术方案', '排查'), '技术与方案', 'general', ('技术', '研发', '方案'))]
    for keywords, target_name, target_kind, existing_hints in domain_specs:
        if any((k in combined for k in keywords)):
            for c in collections:
                if any((h in c.name for h in existing_hints)):
                    if await _can_uploader_use_collection(db, uploader, drawer, c.id):
                        return (c, 'rule_matched', f'文件名/正文命中业务关键词，自动归入已有分类【{c.name}】')
            next_sort = max((c.sort_order for c in collections), default=0) + 1
            new_col = Collection(drawer_id=drawer.id, name=target_name, collection_kind=target_kind, custom_schema_json={'auto_created': True, 'created_for_asset': str(asset.id)}, sort_order=next_sort)
            db.add(new_col); await db.flush(); collections.append(new_col)
            return (new_col, 'rule_created', f'现有分类不匹配，自动新建专用子分类【{target_name}】')
    kind_rules: list[tuple[tuple[str, ...], str]] = [(('客户', '报价', '商机', '拜访', '联系人', '线索', '成交', 'client', 'quote'), 'customer'), (('周报', '日报', '会议', '纪要', '汇报', '工作记录', '待办', 'worklog', 'meeting'), 'worklog')]
    for keywords, desired_kind in kind_rules:
        if any((k in combined for k in keywords)):
            for c in collections:
                if c.collection_kind == desired_kind and await _can_uploader_use_collection(db, uploader, drawer, c.id):
                    return (c, 'rule_matched', f'正文/文件名匹配【{c.name}】特征')
    if asset.mime_type.startswith('image/'):
        for c in collections:
            if c.collection_kind == 'gallery' and await _can_uploader_use_collection(db, uploader, drawer, c.id):
                return (c, 'rule_matched', f'图片类型素材自动归入【{c.name}】')
    for c in collections:
        if c.collection_kind == 'general' and await _can_uploader_use_collection(db, uploader, drawer, c.id):
            return (c, 'rule_matched', f'归入抽屉默认分类【{c.name}】')
    for c in collections:
        if await _can_uploader_use_collection(db, uploader, drawer, c.id):
            return (c, 'rule_matched', f'归入可用分类【{c.name}】')
    return (None, 'unassigned', '暂无可归属的子分类')

async def _auto_classify_and_tag_asset(db: AsyncSession, *, drawer: Drawer, uploader: User | None, asset: AssetNode, extracted_text: str, meta: dict) -> Collection | None:
    """Auto-classify uncategorized uploads (creating a new collection if unmatched) and extract semantic tags."""
    collections = list((await db.execute(select(Collection).where(Collection.drawer_id == drawer.id).order_by(Collection.sort_order, Collection.created_at))).scalars().all())
    col_by_id = {c.id: c for c in collections}; col_by_lower_name = {c.name.strip().lower(): c for c in collections}
    explicit_col = col_by_id.get(asset.collection_id) if asset.collection_id else None; need_collection = explicit_col is None
    need_tags = not bool(asset.tags_json); ai_obj: dict | None = None
    if (need_collection or need_tags) and drawer.ai_privacy_mode != 'disabled':
        existing_desc = ', '.join((f'{c.name}({c.collection_kind})' for c in collections)) or '暂无子分类'
        cls_prompt, _, _ = await resolve_prompt(db, 'asset_classify', drawer=drawer, include_constraint=True)
        raw_cls = await call_text_llm(db, ai_privacy_mode=drawer.ai_privacy_mode, system_prompt=cls_prompt, user_prompt=f'抽屉: {drawer.name}\n已有子分类: {existing_desc}\n文件名: {asset.title}\nMIME: {asset.mime_type}\n内容摘要:\n{extracted_text[:1200]}', max_tokens=280)
        if raw_cls:
            ai_obj = _parse_classification_json(raw_cls)
    chosen_col = explicit_col; cls_mode = 'manual'; cls_reason = f'上传时已手动指定分类【{explicit_col.name}】' if explicit_col else ''
    if need_collection and ai_obj:
        matched_name = str(ai_obj.get('matched_collection_name') or '').strip()
        suggested_new = str(ai_obj.get('new_collection_name') or '').strip(' "\'“”`')
        suggested_kind = str(ai_obj.get('new_collection_kind') or 'general').strip().lower()
        if suggested_kind not in VALID_KINDS:
            suggested_kind = 'gallery' if asset.mime_type.startswith('image/') else 'general'
        ai_reason = str(ai_obj.get('reason') or 'AI 根据文件内容智能归类').strip()
        if matched_name and matched_name.lower() in col_by_lower_name:
            cand = col_by_lower_name[matched_name.lower()]
            if await _can_uploader_use_collection(db, uploader, drawer, cand.id):
                chosen_col = cand
                cls_mode = 'ai_matched'; cls_reason = ai_reason
        elif suggested_new and suggested_new.lower() not in {'null', 'none', '无', '未分类'} and (2 <= len(suggested_new) <= 32):
            if suggested_new.lower() in col_by_lower_name:
                cand = col_by_lower_name[suggested_new.lower()]
                if await _can_uploader_use_collection(db, uploader, drawer, cand.id):
                    chosen_col = cand
                    cls_mode = 'ai_matched'; cls_reason = ai_reason
            else:
                next_sort = max((c.sort_order for c in collections), default=0) + 1
                new_col = Collection(drawer_id=drawer.id, name=suggested_new, collection_kind=suggested_kind, custom_schema_json={'auto_created': True, 'created_for_asset': str(asset.id)}, sort_order=next_sort)
                db.add(new_col); await db.flush(); chosen_col = new_col; cls_mode = 'ai_created'
                cls_reason = ai_reason or f'AI 判断现有子分类不匹配，自动新建【{suggested_new}】'
    if need_collection and chosen_col is None:
        chosen_col, cls_mode, cls_reason = await _heuristic_match_or_create_collection(db, drawer=drawer, uploader=uploader, asset=asset, extracted_text=extracted_text, collections=collections)
    if chosen_col is not None and asset.collection_id != chosen_col.id:
        asset.collection_id = chosen_col.id
    if cls_mode in ('ai_created', 'rule_created') and chosen_col is not None:
        await record_audit(db, action='collection.auto_create', target_type='collection', actor_user_id=asset.created_by, auth_mode='system_worker', target_id=chosen_col.id, drawer_id=drawer.id, origin_id=asset.origin_id, detail_json={'name': chosen_col.name, 'kind': chosen_col.collection_kind, 'reason': cls_reason})
    candidate_tags: list[str] = []
    if ai_obj and isinstance(ai_obj.get('tags'), list):
        candidate_tags = [str(t).strip() for t in ai_obj['tags'] if str(t).strip()][:8]
    if not candidate_tags and (not asset.tags_json):
        candidate_tags = _extract_fallback_tags(asset.title, asset.mime_type, extracted_text, chosen_col.name if chosen_col else None)
    if candidate_tags:
        existing_tags = list(asset.tags_json or []); asset.tags_json = list(dict.fromkeys([*existing_tags, *candidate_tags]))[:12]
    meta['classification'] = {'mode': cls_mode, 'collection_id': str(chosen_col.id) if chosen_col else None, 'collection_name': chosen_col.name if chosen_col else None, 'reason': cls_reason}
    return chosen_col

async def build_extracted_text_for_asset(asset: AssetNode, version: AssetVersion) -> str:
    """Build searchable text for a published asset using cached vision/OCR metadata or file text."""
    meta = asset.extracted_metadata_json or {}
    parts: list[str] = []
    if asset.mime_type.startswith('image/') and meta.get('vision_description'):
        parts.append(f"【图片画面理解】{meta['vision_description']}")
        if meta.get('ocr_text'):
            parts.append(f"【图片 OCR 文字】{meta['ocr_text']}")
        if asset.tags_json:
            parts.append(f"【视觉标签】{', '.join(asset.tags_json)}")
        parts.append(f'文件名: {asset.title}')
        return '\n'.join(parts)
    try:
        raw_bytes = await read_object_bytes(version.minio_object_key)
        extracted = extract_text_from_blob(raw_bytes, asset.title, asset.mime_type)
        if extracted:
            return extracted
    except Exception:
        pass
    if meta.get('text_summary'):
        return str(meta['text_summary'])
    return f"文件名称: {asset.title} | 类型: {asset.mime_type} | 标签: {', '.join(asset.tags_json or [])}"

async def process_asset_ingest(db: AsyncSession, *, asset_id: uuid.UUID, version_id: uuid.UUID, compile_wiki: bool | None=None) -> dict:
    """Git-watcher ingest pipeline: vision compression + VLM OCR, AI auto-classify/tag, chunks, optional LLM Wiki."""
    asset = (await db.execute(select(AssetNode).where(AssetNode.id == asset_id))).scalar_one_or_none()
    version = (await db.execute(select(AssetVersion).where(AssetVersion.id == version_id))).scalar_one_or_none()
    if asset is None or version is None:
        return {'status': 'missing'}
    source_drawer_id = asset.drawer_id
    drawer = (await db.execute(select(Drawer).where(Drawer.id == source_drawer_id))).scalar_one()
    uploader = (await db.execute(select(User).where(User.id == asset.created_by))).scalar_one_or_none()
    raw_bytes = await read_object_bytes(version.minio_object_key)
    extracted_text = extract_text_from_blob(raw_bytes, asset.title, asset.mime_type); meta = dict(asset.extracted_metadata_json or {})
    vlm_tags_out: list[str] = []
    if asset.mime_type.startswith('image/'):
        try:
            with Image.open(io.BytesIO(raw_bytes)) as img:
                meta['dimensions'] = f'{img.width}x{img.height}'; meta['image_format'] = img.format
        except Exception:
            pass
        if meta.get('vision_description'):
            parts = [f"【图片画面理解】{meta['vision_description']}"]
            if meta.get('ocr_text'):
                parts.append(f"【图片 OCR 文字】{meta['ocr_text']}")
            if asset.tags_json:
                parts.append(f"【视觉标签】{', '.join(asset.tags_json)}")
            parts.append(f'文件名: {asset.title}'); extracted_text = '\n'.join(parts)
        else:
            vision_stats: dict = {}
            vision_prompt, _, _ = await resolve_prompt(db, 'image_vision', drawer=drawer, include_constraint=True)
            vlm_raw = await call_vision_vlm(db, ai_privacy_mode=drawer.ai_privacy_mode, image_bytes=raw_bytes, mime_type=asset.mime_type, prompt=vision_prompt, compression_stats_out=vision_stats)
            if vision_stats:
                meta['vision_compression'] = vision_stats
            if vlm_raw:
                desc, ocr_text, vlm_tags = _parse_vision_json(vlm_raw); meta['vision_description'] = desc; meta['ocr_text'] = ocr_text
                if vlm_tags:
                    vlm_tags_out = [str(t).strip() for t in vlm_tags if str(t).strip()]
                merged_tags = list(dict.fromkeys([*(asset.tags_json or []), *vlm_tags_out]))[:12]
                parts = [f'【图片画面理解】{desc}']
                if ocr_text:
                    parts.append(f'【图片 OCR 文字】{ocr_text}')
                if merged_tags:
                    parts.append(f"【视觉标签】{', '.join(merged_tags)}")
                parts.append(f'文件名: {asset.title}'); extracted_text = '\n'.join(parts)
            elif not extracted_text:
                extracted_text = f"图片素材: {asset.title} 尺寸: {meta.get('dimensions', 'unknown')}"
    if not extracted_text:
        extracted_text = f"文件名称: {asset.title} | 类型: {asset.mime_type} | 标签: {', '.join(asset.tags_json or [])}"
    if not asset.mime_type.startswith('image/') and extracted_text and not meta.get('text_summary'):
        meta['text_summary'] = clean_review_summary(extracted_text, max_len=240)
    computed_meta = meta
    asset = await db.scalar(select(AssetNode).where(AssetNode.id == asset_id).with_for_update().execution_options(populate_existing=True))
    if (asset is None or asset.is_deleted or asset.current_version_id != version_id
            or asset.tenant_id != version.tenant_id or asset.drawer_id != source_drawer_id):
        return {'status': 'stale_skipped'}
    # A worker may have waited behind a move or another worker. Re-read the
    # drawer policy and merge only extraction results into the locked metadata
    # so an old task cannot overwrite current notification deduplication state.
    drawer = await db.scalar(select(Drawer).where(Drawer.tenant_id == asset.tenant_id, Drawer.id == asset.drawer_id))
    if drawer is None or drawer.status != 'active':
        return {'status': 'stale_skipped'}
    version = await db.scalar(select(AssetVersion).where(AssetVersion.id == version_id))
    if version is None:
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
        chunks = chunk_text(extracted_text); embeddings = await call_embedding(db, ai_privacy_mode=drawer.ai_privacy_mode, texts=chunks)
        for idx, c_text in enumerate(chunks):
            emb = embeddings[idx] if embeddings and idx < len(embeddings) else None
            db.add(DocumentChunk(drawer_id=drawer.id, collection_id=asset.collection_id, asset_id=asset.id, asset_version_id=version.id, chunk_index=idx, content_text=c_text, embedding=emb, metadata_json={'title': asset.title, 'mime_type': asset.mime_type, 'tags': asset.tags_json or []}))
    dup_peers = (await db.execute(select(AssetNode).where(AssetNode.drawer_id == drawer.id, AssetNode.id != asset.id, AssetNode.is_deleted.is_(False), AssetNode.title == asset.title))).scalars().all()
    should_compile_wiki = (drawer.auto_compile_wiki if compile_wiki is None else compile_wiki) and asset.publish_status == 'published'
    wiki_page = None; wiki_rev = None
    if should_compile_wiki:
        from app.models.wiki_and_ai import WikiRevision
        already_cited = (await db.execute(select(WikiCitation.id).join(WikiRevision, WikiRevision.id == WikiCitation.wiki_revision_id).where(WikiCitation.asset_id == asset.id, WikiCitation.asset_version_id == version.id, WikiRevision.status.in_(['committed', 'candidate_pending'])).limit(1))).scalar_one_or_none()
        if already_cited is None:
            wiki_page, wiki_rev = await compile_wiki_for_asset(db, drawer=drawer, collection=collection, asset=asset, version=version, extracted_text=extracted_text)
    approvers = await resolve_drawer_approver_ids(db, drawer.id, drawer.owner_user_id, drawer.drawer_type)
    if dup_peers and asset.publish_status == 'published':
        await publish_event(db, event_type='alert.conflict_detected', summary=f'抽屉【{drawer.name}】检测到同名/冲突资料《{asset.title}》，请确认是否合并版本。', recipient_user_ids=approvers + [asset.created_by], drawer_id=drawer.id, context={'asset_id': str(asset.id), 'duplicate_asset_id': str(dup_peers[0].id)}, urgency='high')
    col_label = collection.name if collection else '未分类'
    if asset.publish_status in ('pending_stage1', 'pending_stage2'):
        if meta.get('pending_notified_version') != version.version_num:
            short_code = asset.id.hex[:6].lower()
            uploader_name = uploader.display_name if uploader else '员工'
            stage_label = '待初审' if asset.publish_status == 'pending_stage1' else '待终审'
            tags = [str(t) for t in (asset.tags_json or []) if str(t).strip()][:4]
            assessment = await assess_submission_value(
                db,
                drawer=drawer,
                asset=asset,
                version=version,
                extracted_text=extracted_text,
                collection_name=col_label,
            )
            fallback_summary = (
                f'图片素材（{meta.get("dimensions") or asset.mime_type}），点「看缩略图 / 短链」查看原图。'
                if asset.mime_type.startswith('image/')
                else (clean_review_summary(str(meta.get('text_summary') or ''), max_len=64) or '点击「看缩略图 / 短链」或「AI 要点」查阅内容。')
            )
            summary_text, approval_card = build_approval_card_payload(
                stage_label=stage_label,
                short_code=short_code,
                drawer_label=f'{drawer.name} / {col_label}',
                title=asset.title,
                version_num=version.version_num,
                uploader_name=uploader_name,
                tags=tags,
                assessment=assessment,
                fallback_summary=fallback_summary,
            )
            await publish_event(
                db,
                event_type='governance.candidate_pending',
                summary=summary_text,
                recipient_user_ids=approvers,
                drawer_id=drawer.id,
                context={
                    'asset_id': str(asset.id),
                    'short_code': short_code,
                    'approval_card': approval_card,
                    'wiki_revision_id': str(wiki_rev.id) if wiki_rev else None,
                },
                suggested_actions=[{'action': 'approve', 'mcp_tool': 'governance_decide_content', 'required_scope': 'governance:approve_content'}, {'action': 'reject', 'mcp_tool': 'governance_decide_content', 'required_scope': 'governance:approve_content'}],
                urgency='high',
            )
            meta = dict(asset.extracted_metadata_json or {})
            meta['pending_notified_version'] = version.version_num
            asset.extracted_metadata_json = meta
    elif asset.publish_status == 'published' and drawer.drawer_type != 'personal':
        if meta.get('published_notified_version') != version.version_num:
            raw_notify = str(meta.get('notify_mode') or 'members')
            notify_mode = raw_notify if raw_notify in ('silent', 'members', 'groups', 'members_and_groups') else 'members'
            if notify_mode != 'silent':
                include_org = drawer.drawer_type == 'company_public' and drawer.visibility_mode == 'org_open' and notify_mode == 'members_and_groups'
                related_users = await resolve_related_recipients(db, drawer=drawer, actor_user_id=version.editor_user_id, asset=asset, extra_user_ids=approvers, exclude_actor=True, include_org_open_all=include_org)
                if related_users or notify_mode in ('groups', 'members_and_groups'):
                    wiki_note = f'，Wiki《{wiki_page.title}》已同步' if wiki_page else '，已完成自动归类与索引'
                    await publish_event(db, event_type='drawer.file_published', summary=f'抽屉【{drawer.name} / {col_label}】更新了《{asset.title}》v{version.version_num}{wiki_note}。', recipient_user_ids=related_users, drawer_id=drawer.id, context={'asset_id': str(asset.id), 'wiki_page_id': str(wiki_page.id) if wiki_page else None}, notify_mode=notify_mode)
            meta = dict(asset.extracted_metadata_json or {})
            meta['published_notified_version'] = version.version_num
            asset.extracted_metadata_json = meta
    await db.commit()
    try:
        from app.services.insight_service import enqueue_insight_event
        insight_events: list[str] = []
        if asset.publish_status == 'published':
            insight_events.append('asset.new_version' if version.version_num > 1 else 'asset.uploaded')
            if wiki_page is not None:
                insight_events.append('drawer.file_published')
        if dup_peers and asset.publish_status == 'published':
            insight_events.append('alert.conflict_detected')
        for ev_type in list(dict.fromkeys(insight_events)):
            await enqueue_insight_event({'tenant_id': str(asset.tenant_id), 'event_type': ev_type, 'drawer_id': str(drawer.id), 'asset_id': str(asset.id)})
    except Exception:
        pass
    return {'status': 'processed', 'chunks_created': len(chunks), 'collection_id': str(asset.collection_id) if asset.collection_id else None, 'collection_name': collection.name if collection else None, 'classification_mode': meta['classification']['mode'], 'auto_created_collection': meta['classification']['mode'] in ('ai_created', 'rule_created'), 'tags': list(asset.tags_json or []), 'vision_compression': meta.get('vision_compression'), 'wiki_compiled': bool(wiki_page), 'wiki_page_id': str(wiki_page.id) if wiki_page else None, 'wiki_revision_status': wiki_rev.status if wiki_rev else None}

async def compile_drawer_pending_wiki(db: AsyncSession, *, drawer: Drawer, user: User, force_all: bool=False, max_assets: int=25) -> dict:
    """Batch-compile published assets in a drawer into LLM Wiki on demand, skipping already-cited versions by default."""
    assets = (await db.execute(select(AssetNode).where(AssetNode.drawer_id == drawer.id, AssetNode.is_deleted.is_(False), AssetNode.publish_status == 'published').order_by(AssetNode.created_at.asc()))).scalars().all()
    compiled_count = 0; skipped_count = 0; pages_touched: dict[str, str] = {}
    for asset in assets:
        if compiled_count >= max_assets:
            break
        if asset.current_version_id is None:
            continue
        acc = await resolve_collection_access(db, user, drawer, asset.collection_id)
        if not acc.allows('view_meta'):
            continue
        if not force_all:
            already = (await db.execute(select(WikiCitation.id).where(WikiCitation.asset_id == asset.id, WikiCitation.asset_version_id == asset.current_version_id).limit(1))).scalar_one_or_none()
            if already is not None:
                skipped_count += 1; continue
        ver = (await db.execute(select(AssetVersion).where(AssetVersion.id == asset.current_version_id))).scalar_one_or_none()
        if ver is None:
            continue
        col = (await db.execute(select(Collection).where(Collection.id == asset.collection_id))).scalar_one_or_none() if asset.collection_id else None
        existing_chunks = (await db.execute(select(DocumentChunk).where(DocumentChunk.asset_id == asset.id).order_by(DocumentChunk.chunk_index.asc()))).scalars().all()
        if existing_chunks:
            extracted_text = '\n'.join((c.content_text for c in existing_chunks))
        else:
            raw_bytes = await read_object_bytes(ver.minio_object_key)
            extracted_text = extract_text_from_blob(raw_bytes, asset.title, asset.mime_type)
            if not extracted_text:
                meta = asset.extracted_metadata_json or {}; extracted_text = meta.get('vision_description') or f'文件: {asset.title}'
        page, _ = await compile_wiki_for_asset(db, drawer=drawer, collection=col, asset=asset, version=ver, extracted_text=extracted_text)
        compiled_count += 1; pages_touched[str(page.id)] = page.title
    await db.commit()
    return {'status': 'compiled', 'compiled_count': compiled_count, 'skipped_count': skipped_count, 'pages_touched': [{'id': pid, 'title': title} for pid, title in pages_touched.items()]}
