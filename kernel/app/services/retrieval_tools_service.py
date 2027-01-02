"""Privacy-gated, SQL-ACL-enforced read-only knowledge retrieval tools & ref validator.

Shared by Kernel MCP gateway (/api/v1/mcp), Kernel internal Harness bridge
(/api/v1/internal/harness/tools/* & /validate-refs), and Web Fast Ask.
Every query binds real-time SQL ACL + ai_privacy_mode + published_only before
any snippet leaves the database (Fail-Closed).
"""
from __future__ import annotations

import re
import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redaction import redact_text
from app.models.asset import AssetNode, Collection
from app.models.org import User
from app.models.wiki_and_ai import DocumentChunk, WikiPage
from app.services.search_service import (
    collection_acl_clause,
    compute_user_acl_filters,
    federated_hybrid_search,
)

MAX_EXACT_PATTERN_LEN = 120
MAX_SLICE_CHUNKS = 6
MAX_SLICE_CHARS = 12000


def extract_outline_from_text(text: str) -> list[dict[str, Any]]:
    """Build a lightweight heading outline from plain/Markdown text."""
    outline: list[dict[str, Any]] = []
    if not text:
        return outline
    lines = text.splitlines()
    for idx, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line:
            continue
        m_md = re.match(r'^(#{1,4})\s+(.+)$', line)
        if m_md:
            outline.append({
                'heading': m_md.group(2).strip()[:120],
                'level': len(m_md.group(1)),
                'start_line': idx,
            })
            continue
        if re.match(r'^(?:[一二三四五六七八九十]+[、.．]|[0-9]{1,2}[.、)]\s*\S|【[^】]{2,40}】)', line) and len(line) <= 80:
            outline.append({
                'heading': line[:120],
                'level': 2,
                'start_line': idx,
            })
        if len(outline) >= 80:
            break
    return outline


async def validate_refs_for_user(
    db: AsyncSession,
    *,
    user: User,
    refs: list[dict[str, Any]],
    agent: bool = True,
    max_privacy_mode: str | None = None,
) -> list[dict[str, Any]]:
    """Real-time ACL, privacy-mode, and version freshness check for compacted context refs."""
    if not refs:
        return []
    drawer_ids: set[uuid.UUID] = set()
    asset_ids: set[uuid.UUID] = set()
    wiki_ids: set[uuid.UUID] = set()
    for ref in refs:
        try:
            if ref.get('drawer_id'):
                drawer_ids.add(uuid.UUID(str(ref['drawer_id'])))
        except ValueError:
            pass
        try:
            if ref.get('asset_id'):
                asset_ids.add(uuid.UUID(str(ref['asset_id'])))
        except ValueError:
            pass
        try:
            if ref.get('wiki_page_id'):
                wiki_ids.add(uuid.UUID(str(ref['wiki_page_id'])))
        except ValueError:
            pass

    acl_map = (
        await compute_user_acl_filters(
            db,
            user,
            allowed_drawer_ids=drawer_ids,
            agent=agent,
            max_privacy_mode=max_privacy_mode,
        )
        if drawer_ids
        else {}
    )

    assets_by_id: dict[uuid.UUID, AssetNode] = {}
    if asset_ids and acl_map:
        rows = (
            await db.execute(
                select(AssetNode).where(
                    AssetNode.tenant_id == user.tenant_id,
                    AssetNode.id.in_(asset_ids),
                    AssetNode.is_deleted.is_(False),
                    AssetNode.publish_status == 'published',
                    collection_acl_clause(AssetNode, acl_map),
                )
            )
        ).scalars().all()
        assets_by_id = {a.id: a for a in rows}

    wikis_by_id: dict[uuid.UUID, WikiPage] = {}
    if wiki_ids and acl_map:
        rows = (
            await db.execute(
                select(WikiPage).where(
                    WikiPage.tenant_id == user.tenant_id,
                    WikiPage.id.in_(wiki_ids),
                    WikiPage.content_md != '',
                    WikiPage.page_type.notin_(('index', 'log')),
                    collection_acl_clause(WikiPage, acl_map),
                )
            )
        ).scalars().all()
        wikis_by_id = {w.id: w for w in rows}

    results: list[dict[str, Any]] = []
    for ref in refs:
        raw_d = str(ref.get('drawer_id') or '')
        raw_a = str(ref.get('asset_id') or '') if ref.get('asset_id') else None
        raw_w = str(ref.get('wiki_page_id') or '') if ref.get('wiki_page_id') else None
        ref_ver = ref.get('version_num')
        try:
            d_uuid = uuid.UUID(raw_d)
        except ValueError:
            results.append({
                'drawer_id': raw_d, 'asset_id': raw_a, 'wiki_page_id': raw_w,
                'status': 'revoked', 'current_version_num': None, 'reason': 'invalid_drawer_id',
            })
            continue
        if d_uuid not in acl_map:
            results.append({
                'drawer_id': raw_d, 'asset_id': raw_a, 'wiki_page_id': raw_w,
                'status': 'revoked', 'current_version_num': None, 'reason': 'acl_or_privacy_denied',
            })
            continue
        if raw_a:
            try:
                a_uuid = uuid.UUID(raw_a)
            except ValueError:
                results.append({
                    'drawer_id': raw_d, 'asset_id': raw_a, 'wiki_page_id': raw_w,
                    'status': 'revoked', 'current_version_num': None, 'reason': 'invalid_asset_id',
                })
                continue
            asset = assets_by_id.get(a_uuid)
            if asset is None or asset.drawer_id != d_uuid:
                results.append({
                    'drawer_id': raw_d, 'asset_id': raw_a, 'wiki_page_id': raw_w,
                    'status': 'revoked', 'current_version_num': None, 'reason': 'asset_unavailable',
                })
                continue
            cur_v = int(asset.current_version_num or 1)
            if isinstance(ref_ver, int) and cur_v > ref_ver:
                results.append({
                    'drawer_id': raw_d, 'asset_id': raw_a, 'wiki_page_id': raw_w,
                    'status': 'stale', 'current_version_num': cur_v,
                    'reason': f'文档已升级至 v{cur_v}，旧摘录已过期',
                })
            else:
                results.append({
                    'drawer_id': raw_d, 'asset_id': raw_a, 'wiki_page_id': raw_w,
                    'status': 'valid', 'current_version_num': cur_v,
                })
        elif raw_w:
            try:
                w_uuid = uuid.UUID(raw_w)
            except ValueError:
                results.append({
                    'drawer_id': raw_d, 'asset_id': raw_a, 'wiki_page_id': raw_w,
                    'status': 'revoked', 'current_version_num': None, 'reason': 'invalid_wiki_id',
                })
                continue
            wiki = wikis_by_id.get(w_uuid)
            if wiki is None or wiki.drawer_id != d_uuid:
                results.append({
                    'drawer_id': raw_d, 'asset_id': raw_a, 'wiki_page_id': raw_w,
                    'status': 'revoked', 'current_version_num': None, 'reason': 'wiki_unavailable',
                })
                continue
            results.append({
                'drawer_id': raw_d, 'asset_id': raw_a, 'wiki_page_id': raw_w,
                'status': 'valid', 'current_version_num': 1,
            })
        else:
            results.append({
                'drawer_id': raw_d, 'asset_id': None, 'wiki_page_id': None,
                'status': 'valid', 'current_version_num': None,
            })
    return results


async def tool_list_catalog(
    db: AsyncSession,
    *,
    user: User,
    drawer_id: uuid.UUID | None = None,
    allowed_drawer_ids: set[uuid.UUID] | None = None,
    query: str | None = None,
    limit: int = 30,
    agent: bool = True,
    max_privacy_mode: str | None = None,
) -> dict[str, Any]:
    """List ACL-filtered drawers, collections, and published assets with summary & version."""
    safe_limit = max(1, min(100, int(limit or 30)))
    acl_map = await compute_user_acl_filters(
        db,
        user,
        target_drawer_id=drawer_id,
        allowed_drawer_ids=allowed_drawer_ids,
        agent=agent,
        max_privacy_mode=max_privacy_mode,
    )
    if not acl_map:
        return {'drawers': [], 'assets': [], 'total': 0}

    col_rows = (
        await db.execute(
            select(Collection).where(
                Collection.tenant_id == user.tenant_id,
                Collection.drawer_id.in_(list(acl_map.keys())),
            )
        )
    ).scalars().all()
    col_name_by_id = {c.id: c.name for c in col_rows}

    asset_stmt = select(AssetNode).where(
        AssetNode.tenant_id == user.tenant_id,
        AssetNode.is_deleted.is_(False),
        AssetNode.publish_status == 'published',
        collection_acl_clause(AssetNode, acl_map),
    )
    q_clean = (query or '').strip()
    if q_clean:
        asset_stmt = asset_stmt.where(
            or_(
                AssetNode.title.ilike(f'%{q_clean}%'),
            )
        )
    assets = (
        await db.execute(asset_stmt.order_by(AssetNode.updated_at.desc()).limit(safe_limit))
    ).scalars().all()

    drawers_out = [
        {
            'drawer_id': str(d_id),
            'name': flt.drawer.name,
            'drawer_type': flt.drawer.drawer_type,
            'ai_privacy_mode': flt.drawer.ai_privacy_mode,
        }
        for d_id, flt in acl_map.items()
    ]
    assets_out = []
    for a in assets:
        flt = acl_map.get(a.drawer_id)
        if flt is None:
            continue
        meta = a.extracted_metadata_json or {}
        summary = redact_text(str(meta.get('text_summary') or meta.get('vision_description') or ''))[:180]
        assets_out.append({
            'asset_id': str(a.id),
            'drawer_id': str(a.drawer_id),
            'drawer_name': flt.drawer.name,
            'collection_name': col_name_by_id.get(a.collection_id) if a.collection_id else None,
            'title': a.title,
            'mime_type': a.mime_type,
            'tags': list(a.tags_json or [])[:8],
            'version_num': int(a.current_version_num or 1),
            'total_chunks': meta.get('total_chunks'),
            'summary': summary,
        })
    return {'drawers': drawers_out, 'assets': assets_out, 'total': len(assets_out)}


async def tool_search_hybrid(
    db: AsyncSession,
    *,
    user: User,
    query: str,
    drawer_id: uuid.UUID | None = None,
    allowed_drawer_ids: set[uuid.UUID] | None = None,
    limit: int = 12,
    agent: bool = True,
    max_privacy_mode: str | None = None,
) -> dict[str, Any]:
    """Run hybrid BM25/trgm + pgvector HNSW + RRF + Rerank search with strict SQL ACL."""
    safe_limit = max(1, min(30, int(limit or 12)))
    hits, expanded = await federated_hybrid_search(
        db,
        user=user,
        query=query,
        drawer_id=drawer_id,
        limit=safe_limit,
        allowed_drawer_ids=allowed_drawer_ids,
        published_only=True,
        agent=agent,
        max_privacy_mode=max_privacy_mode,
    )
    return {'query': query, 'expanded_terms': expanded, 'total': len(hits), 'hits': hits}


async def tool_search_exact(
    db: AsyncSession,
    *,
    user: User,
    pattern: str,
    is_regex: bool = False,
    drawer_id: uuid.UUID | None = None,
    allowed_drawer_ids: set[uuid.UUID] | None = None,
    limit: int = 20,
    agent: bool = True,
    max_privacy_mode: str | None = None,
) -> dict[str, Any]:
    """Exact substring or bounded regex search on SQL-ACL-filtered document chunks."""
    pat = (pattern or '').strip()
    if not pat or len(pat) > MAX_EXACT_PATTERN_LEN:
        raise HTTPException(status_code=422, detail=f'pattern 长度需在 1–{MAX_EXACT_PATTERN_LEN} 之间')
    compiled: re.Pattern[str] | None = None
    if is_regex:
        try:
            compiled = re.compile(pat, re.IGNORECASE)
        except re.error as exc:
            raise HTTPException(status_code=422, detail=f'正则表达式不合法：{exc}') from exc
    safe_limit = max(1, min(50, int(limit or 20)))
    acl_map = await compute_user_acl_filters(
        db,
        user,
        target_drawer_id=drawer_id,
        allowed_drawer_ids=allowed_drawer_ids,
        agent=agent,
        max_privacy_mode=max_privacy_mode,
    )
    if not acl_map:
        return {'pattern': pat, 'total': 0, 'matches': []}

    asset_clause = and_(
        collection_acl_clause(AssetNode, acl_map),
        AssetNode.publish_status == 'published',
        AssetNode.is_deleted.is_(False),
    )
    match_expr = (
        DocumentChunk.content_text.op('~*')(pat)
        if is_regex
        else DocumentChunk.content_text.ilike(f'%{pat}%')
    )
    stmt = (
        select(DocumentChunk, AssetNode)
        .join(
            AssetNode,
            and_(
                AssetNode.id == DocumentChunk.asset_id,
                AssetNode.tenant_id == user.tenant_id,
                AssetNode.drawer_id == DocumentChunk.drawer_id,
                AssetNode.collection_id.is_not_distinct_from(DocumentChunk.collection_id),
            ),
        )
        .where(
            DocumentChunk.tenant_id == user.tenant_id,
            collection_acl_clause(DocumentChunk, acl_map),
            asset_clause,
            match_expr,
        )
        .order_by(AssetNode.updated_at.desc(), DocumentChunk.chunk_index.asc())
        .limit(safe_limit)
    )
    try:
        rows = (await db.execute(stmt)).all()
    except Exception as exc:
        raise HTTPException(status_code=422, detail='精确检索模式执行失败，请检查表达式') from exc

    matches: list[dict[str, Any]] = []
    for chunk, asset in rows:
        flt = acl_map.get(asset.drawer_id)
        if flt is None:
            continue
        meta = chunk.metadata_json or {}
        text = chunk.content_text or ''
        excerpt = text[:600]
        if compiled is not None:
            m = compiled.search(text)
            if m:
                start = max(0, m.start() - 160)
                excerpt = text[start : start + 600]
        else:
            pos = text.lower().find(pat.lower())
            if pos >= 0:
                start = max(0, pos - 160)
                excerpt = text[start : start + 600]
        matches.append({
            'asset_id': str(asset.id),
            'drawer_id': str(asset.drawer_id),
            'drawer_name': flt.drawer.name,
            'title': asset.title,
            'version_num': int(asset.current_version_num or 1),
            'chunk_index': int(chunk.chunk_index),
            'section_path': meta.get('section_path') or '',
            'start_line': meta.get('start_line'),
            'end_line': meta.get('end_line'),
            'excerpt': redact_text(excerpt),
        })
    return {'pattern': pat, 'total': len(matches), 'matches': matches}


async def _load_authorized_asset(
    db: AsyncSession,
    *,
    user: User,
    asset_id: uuid.UUID,
    allowed_drawer_ids: set[uuid.UUID] | None = None,
    agent: bool = True,
    max_privacy_mode: str | None = None,
) -> tuple[AssetNode, str]:
    acl_map = await compute_user_acl_filters(
        db,
        user,
        allowed_drawer_ids=allowed_drawer_ids,
        agent=agent,
        max_privacy_mode=max_privacy_mode,
    )
    if not acl_map:
        raise HTTPException(status_code=403, detail='无权访问该文档或受隐私策略保护')
    asset = await db.scalar(
        select(AssetNode).where(
            AssetNode.tenant_id == user.tenant_id,
            AssetNode.id == asset_id,
            AssetNode.is_deleted.is_(False),
            AssetNode.publish_status == 'published',
            collection_acl_clause(AssetNode, acl_map),
        )
    )
    if asset is None or asset.drawer_id not in acl_map:
        raise HTTPException(status_code=403, detail='文档不存在、未发布或无权限读取')
    return asset, acl_map[asset.drawer_id].drawer.name


async def tool_get_asset_outline(
    db: AsyncSession,
    *,
    user: User,
    asset_id: uuid.UUID,
    allowed_drawer_ids: set[uuid.UUID] | None = None,
    agent: bool = True,
    max_privacy_mode: str | None = None,
) -> dict[str, Any]:
    """Return document outline tree, total chunks, total lines, and current version."""
    asset, drawer_name = await _load_authorized_asset(
        db,
        user=user,
        asset_id=asset_id,
        allowed_drawer_ids=allowed_drawer_ids,
        agent=agent,
        max_privacy_mode=max_privacy_mode,
    )
    chunks = (
        await db.execute(
            select(DocumentChunk)
            .where(
                DocumentChunk.tenant_id == user.tenant_id,
                DocumentChunk.asset_id == asset.id,
            )
            .order_by(DocumentChunk.chunk_index.asc())
        )
    ).scalars().all()
    meta = asset.extracted_metadata_json or {}
    outline = meta.get('outline')
    if not isinstance(outline, list) or not outline:
        full_text = '\n'.join(c.content_text or '' for c in chunks)
        outline = extract_outline_from_text(full_text)
    total_lines = meta.get('total_lines')
    if not isinstance(total_lines, int):
        total_lines = sum(len((c.content_text or '').splitlines()) for c in chunks)
    chunk_toc = [
        {
            'chunk_index': int(c.chunk_index),
            'section_path': (c.metadata_json or {}).get('section_path') or '',
            'start_line': (c.metadata_json or {}).get('start_line'),
            'end_line': (c.metadata_json or {}).get('end_line'),
            'preview': redact_text((c.content_text or '').strip().replace('\n', ' '))[:90],
        }
        for c in chunks[:60]
    ]
    return {
        'asset_id': str(asset.id),
        'drawer_id': str(asset.drawer_id),
        'drawer_name': drawer_name,
        'title': asset.title,
        'version_num': int(asset.current_version_num or 1),
        'total_chunks': len(chunks),
        'total_lines': total_lines,
        'outline': outline[:80],
        'chunks': chunk_toc,
    }


async def tool_read_asset_slice(
    db: AsyncSession,
    *,
    user: User,
    asset_id: uuid.UUID,
    chunk_start: int = 0,
    chunk_end: int = 2,
    line_start: int | None = None,
    line_end: int | None = None,
    allowed_drawer_ids: set[uuid.UUID] | None = None,
    agent: bool = True,
    max_privacy_mode: str | None = None,
) -> dict[str, Any]:
    """Read bounded chunk or line slices from an authorized published asset."""
    asset, drawer_name = await _load_authorized_asset(
        db,
        user=user,
        asset_id=asset_id,
        allowed_drawer_ids=allowed_drawer_ids,
        agent=agent,
        max_privacy_mode=max_privacy_mode,
    )
    chunks = (
        await db.execute(
            select(DocumentChunk)
            .where(
                DocumentChunk.tenant_id == user.tenant_id,
                DocumentChunk.asset_id == asset.id,
            )
            .order_by(DocumentChunk.chunk_index.asc())
        )
    ).scalars().all()
    total_chunks = len(chunks)
    if total_chunks == 0:
        return {
            'asset_id': str(asset.id),
            'drawer_id': str(asset.drawer_id),
            'drawer_name': drawer_name,
            'title': asset.title,
            'version_num': int(asset.current_version_num or 1),
            'total_chunks': 0,
            'slices': [],
            'has_prev': False,
            'has_next': False,
        }

    if line_start is not None and line_end is not None:
        s_line = max(1, int(line_start))
        e_line = max(s_line, min(s_line + 300, int(line_end)))
        selected = [
            c for c in chunks
            if (
                ((c.metadata_json or {}).get('end_line') or 10**9) >= s_line
                and ((c.metadata_json or {}).get('start_line') or 1) <= e_line
            )
        ][:MAX_SLICE_CHUNKS]
        if not selected:
            selected = chunks[:MAX_SLICE_CHUNKS]
    else:
        c_start = max(0, int(chunk_start or 0))
        c_end = max(c_start, min(c_start + MAX_SLICE_CHUNKS - 1, int(chunk_end if chunk_end is not None else c_start + 2)))
        selected = [c for c in chunks if c_start <= int(c.chunk_index) <= c_end][:MAX_SLICE_CHUNKS]

    slices_out: list[dict[str, Any]] = []
    remaining_chars = MAX_SLICE_CHARS
    for c in selected:
        if remaining_chars <= 0:
            break
        meta = c.metadata_json or {}
        text = redact_text(c.content_text or '')[:remaining_chars]
        remaining_chars -= len(text)
        slices_out.append({
            'chunk_index': int(c.chunk_index),
            'section_path': meta.get('section_path') or '',
            'start_line': meta.get('start_line'),
            'end_line': meta.get('end_line'),
            'content': text,
        })

    first_idx = slices_out[0]['chunk_index'] if slices_out else 0
    last_idx = slices_out[-1]['chunk_index'] if slices_out else 0
    return {
        'asset_id': str(asset.id),
        'drawer_id': str(asset.drawer_id),
        'drawer_name': drawer_name,
        'title': asset.title,
        'version_num': int(asset.current_version_num or 1),
        'total_chunks': total_chunks,
        'slices': slices_out,
        'has_prev': first_idx > 0,
        'has_next': last_idx < total_chunks - 1,
    }
