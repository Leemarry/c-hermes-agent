import json
import re
import uuid
from dataclasses import dataclass

from sqlalchemy import Text, and_, cast, false, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import AssetNode, AssetShare, AssetVersion, Collection, OriginRecord
from app.models.drawer import Drawer
from app.models.org import User
from app.models.wiki_and_ai import DocumentChunk, WikiPage
from app.services.ai_client import call_embedding, call_text_llm
from app.services.permission_service import (
    resolve_asset_access,
    resolve_collection_access,
    resolve_drawer_access,
)


@dataclass
class AclDrawerFilter:
    drawer: Drawer
    full_drawer_access: bool
    can_download_default: bool
    can_approve: bool
    allowed_collection_ids: set[uuid.UUID]
    denied_collection_ids: set[uuid.UUID]


def _tokenize_query(q: str) -> list[str]:
    raw_parts = [p.strip() for p in re.split(r"[\s,，、;；/|]+", q) if p.strip()]
    terms: list[str] = []
    for p in raw_parts:
        if p not in terms:
            terms.append(p)
    if q.strip() and q.strip() not in terms:
        terms.insert(0, q.strip())
    return terms[:10]


async def _expand_query_terms_with_llm(
    db: AsyncSession,
    *,
    query: str,
    ai_privacy_mode: str,
) -> list[str]:
    """Use text_llm to generate semantic synonyms & related keywords for cross-word fuzzy search."""
    base_terms = _tokenize_query(query)
    if ai_privacy_mode == "disabled":
        return base_terms

    raw = await call_text_llm(
        db,
        ai_privacy_mode=ai_privacy_mode,
        system_prompt=(
            "你是企业知识检索查询扩展助手。根据用户搜索词，输出 5 到 8 个最相关的中文/英文同义词、近义表达、"
            "行业别名或核心词根（用于文档、客户档案、图库画面与 OCR 检索）。"
            '严格仅输出 JSON 数组，例如：["词1", "词2"]。'
        ),
        user_prompt=f"用户查询：{query}",
        max_tokens=220,
    )
    if not raw:
        return base_terms

    fenced = re.search(r"```(?:json)?\s*(\[.*?\])\s*```", raw.strip(), re.DOTALL)
    candidate = fenced.group(1) if fenced else raw.strip()
    try:
        parsed = json.loads(candidate)
        if isinstance(parsed, list):
            for item in parsed:
                t = str(item).strip()
                if t and t not in base_terms and len(t) <= 32:
                    base_terms.append(t)
    except Exception:
        pass
    return base_terms[:12]


def _score_text_terms(text: str, terms: list[str]) -> float:
    if not text:
        return 0.0
    low = text.lower()
    exact = 1.0 if terms and terms[0].lower() in low else 0.0
    matched = sum(1 for t in terms if t.lower() in low)
    if matched == 0:
        return 0.0
    return min(0.99, 0.65 + 0.2 * exact + 0.06 * matched)


async def compute_user_acl_filters(
    db: AsyncSession,
    user: User,
    target_drawer_id: uuid.UUID | None = None,
    *,
    allowed_drawer_ids: set[uuid.UUID] | None = None,
) -> dict[uuid.UUID, AclDrawerFilter]:
    """Resolve authoritative SQL-layer ACL filters across all Drawers and Collections."""
    tenant_id = user.tenant_id
    stmt = select(Drawer).where(
        Drawer.tenant_id == tenant_id,
        Drawer.status == "active",
    )
    if allowed_drawer_ids is not None:
        stmt = stmt.where(Drawer.id.in_(allowed_drawer_ids))
    if target_drawer_id is not None:
        stmt = stmt.where(Drawer.id == target_drawer_id)
    drawers = (await db.execute(stmt)).scalars().all()

    filters: dict[uuid.UUID, AclDrawerFilter] = {}
    for d in drawers:
        d_acc = await resolve_drawer_access(db, user, d)
        cols = (
            await db.execute(
                select(Collection).where(
                    Collection.tenant_id == tenant_id,
                    Collection.drawer_id == d.id,
                )
            )
        ).scalars().all()
        allowed_cols: set[uuid.UUID] = set()
        denied_cols: set[uuid.UUID] = set()
        for c in cols:
            c_acc = await resolve_collection_access(db, user, d, c.id)
            if c_acc.allows("view_meta") and c_acc.allows("preview"):
                allowed_cols.add(c.id)
            elif d_acc.allows("view_meta"):
                denied_cols.add(c.id)

        full = d_acc.allows("view_meta") and d_acc.allows("preview")
        if full or allowed_cols:
            filters[d.id] = AclDrawerFilter(
                drawer=d,
                full_drawer_access=full,
                can_download_default=d_acc.allows("download"),
                can_approve=d_acc.allows("approve_access"),
                allowed_collection_ids=allowed_cols,
                denied_collection_ids=denied_cols,
            )
    return filters


def collection_acl_clause(model_cls, acl_map: dict[uuid.UUID, AclDrawerFilter]):
    clauses = []
    for d_id, f in acl_map.items():
        allowed = model_cls.collection_id.in_(f.allowed_collection_ids)
        if f.full_drawer_access:
            root = model_cls.collection_id.is_(None)
            # Drawer-wide index/log pages can summarize denied subcollections.
            if model_cls is WikiPage and f.denied_collection_ids:
                root = and_(root, WikiPage.page_type.notin_(("index", "log")))
            allowed = or_(allowed, root)
        clauses.append(and_(model_cls.drawer_id == d_id, allowed))
    return or_(*clauses) if clauses else false()


async def federated_hybrid_search(
    db: AsyncSession,
    *,
    user: User,
    query: str,
    drawer_id: uuid.UUID | None = None,
    limit: int = 20,
    allowed_drawer_ids: set[uuid.UUID] | None = None,
    published_only: bool = False,
) -> tuple[list[dict], list[str]]:
    """Fail-closed federated semantic & fuzzy search across Wiki, pgvector/trgm chunks, and visual/OCR assets."""
    q_clean = query.strip()
    if not q_clean:
        return [], []

    acl_map = await compute_user_acl_filters(
        db, user, target_drawer_id=drawer_id, allowed_drawer_ids=allowed_drawer_ids
    )
    if allowed_drawer_ids is not None and not acl_map:
        return [], []

    modes = {f.drawer.ai_privacy_mode for f in acl_map.values()}
    query_ai_mode = "disabled" if "disabled" in modes else "local_only" if "local_only" in modes else "cloud_allowed"

    terms = await _expand_query_terms_with_llm(db, query=q_clean, ai_privacy_mode=query_ai_mode)
    results: list[dict] = []
    seen_keys: set[str] = set()

    if acl_map:
        # 1. Search Wiki Pages inside SQL ACL filter with expanded terms + trigram similarity
        wiki_clause = collection_acl_clause(WikiPage, acl_map)
        asset_clause = collection_acl_clause(AssetNode, acl_map)
        if published_only:
            asset_clause = and_(asset_clause, AssetNode.publish_status == "published")
            wiki_clause = and_(wiki_clause, WikiPage.content_md != "", WikiPage.page_type.notin_(("index", "log")))
        if wiki_clause is not None:
            term_conds = [
                or_(WikiPage.title.ilike(f"%{t}%"), WikiPage.content_md.ilike(f"%{t}%")) for t in terms
            ]
            term_conds.append(func.similarity(WikiPage.content_md, q_clean) > 0.12)
            wiki_stmt = select(WikiPage).where(
                WikiPage.tenant_id == user.tenant_id,
                wiki_clause,
                or_(*term_conds),
            ).limit(limit)
            for wp in (await db.execute(wiki_stmt)).scalars().all():
                f = acl_map[wp.drawer_id]
                key = f"wiki:{wp.id}"
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                score = max(0.72, _score_text_terms(f"{wp.title}\n{wp.content_md}", terms))
                results.append(
                    {
                        "hit_type": "wiki_page",
                        "score": round(score, 4),
                        "drawer_id": str(wp.drawer_id),
                        "drawer_name": f.drawer.name,
                        "collection_id": str(wp.collection_id) if wp.collection_id else None,
                        "wiki_page_id": str(wp.id),
                        "asset_id": None,
                        "origin_id": None,
                        "title": wp.title,
                        "excerpt": wp.content_md[:360],
                        "can_download": False,
                        "has_thumbnail": False,
                    }
                )

        # 2. Hybrid Chunk Search (pgvector cosine + expanded multi-term ILIKE + pg_trgm fuzzy)
        chunk_clause = and_(
            DocumentChunk.tenant_id == user.tenant_id,
            collection_acl_clause(DocumentChunk, acl_map),
            select(AssetNode.id).where(
                AssetNode.tenant_id == user.tenant_id,
                AssetNode.id == DocumentChunk.asset_id,
                AssetNode.drawer_id == DocumentChunk.drawer_id,
                AssetNode.collection_id.is_not_distinct_from(DocumentChunk.collection_id),
                AssetNode.is_deleted.is_(False), asset_clause,
            ).exists(),
        )
        if chunk_clause is not None:
            query_vecs = await call_embedding(db, ai_privacy_mode=query_ai_mode, texts=[q_clean])
            chunk_rows: list[tuple[DocumentChunk, float]] = []

            if query_vecs and query_vecs[0]:
                q_vec = query_vecs[0]
                vec_stmt = (
                    select(DocumentChunk, (1 - DocumentChunk.embedding.cosine_distance(q_vec)).label("sim"))
                    .where(chunk_clause, DocumentChunk.embedding.is_not(None))
                    .order_by(DocumentChunk.embedding.cosine_distance(q_vec))
                    .limit(limit)
                )
                try:
                    for c_row, sim in (await db.execute(vec_stmt)).all():
                        chunk_rows.append((c_row, float(sim or 0.5)))
                except Exception:
                    pass

            chunk_term_conds = [DocumentChunk.content_text.ilike(f"%{t}%") for t in terms]
            chunk_term_conds.append(func.similarity(DocumentChunk.content_text, q_clean) > 0.12)
            kw_stmt = select(DocumentChunk).where(chunk_clause, or_(*chunk_term_conds)).limit(limit * 2)
            for c_row in (await db.execute(kw_stmt)).scalars().all():
                kw_score = max(0.7, _score_text_terms(c_row.content_text, terms))
                chunk_rows.append((c_row, kw_score))

            for c_row, score in chunk_rows:
                if c_row.asset_id:
                    asset = (
                        await db.execute(
                            select(AssetNode).where(
                                AssetNode.tenant_id == user.tenant_id,
                                AssetNode.id == c_row.asset_id,
                                AssetNode.is_deleted.is_(False),
                                AssetNode.drawer_id == c_row.drawer_id,
                                asset_clause,
                            )
                        )
                    ).scalar_one_or_none()
                    if asset is None:
                        continue
                    f = acl_map[c_row.drawer_id]
                    acc = await resolve_asset_access(db, user, f.drawer, asset)
                    if not acc.allows("view_meta"):
                        continue
                    key = f"asset_chunk:{asset.id}:{c_row.chunk_index}"
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    ver = (
                        await db.execute(
                            select(AssetVersion).where(
                                AssetVersion.tenant_id == user.tenant_id,
                                AssetVersion.id == asset.current_version_id,
                            )
                        )
                    ).scalar_one_or_none()
                    origin = (
                        await db.execute(
                            select(OriginRecord).where(
                                OriginRecord.tenant_id == user.tenant_id,
                                OriginRecord.id == asset.origin_id,
                            )
                        )
                    ).scalar_one_or_none()
                    uploader = (
                        await db.execute(
                            select(User).where(
                                User.tenant_id == user.tenant_id,
                                User.id == origin.origin_uploader_id,
                            )
                        )
                    ).scalar_one_or_none() if origin else None
                    results.append(
                        {
                            "hit_type": "chunk",
                            "score": round(score, 4),
                            "drawer_id": str(asset.drawer_id),
                            "drawer_name": f.drawer.name,
                            "collection_id": str(asset.collection_id) if asset.collection_id else None,
                            "wiki_page_id": None,
                            "asset_id": str(asset.id),
                            "origin_id": str(asset.origin_id),
                            "origin_uploader_name": uploader.display_name if uploader else "Unknown",
                            "title": asset.title,
                            "excerpt": c_row.content_text[:360],
                            "can_download": not published_only and acc.allows("download"),
                            "has_thumbnail": bool(ver and ver.thumbnail_object_key),
                        }
                    )

        # 3. Direct Asset title, tags_json & vision/OCR extracted_metadata_json search
        if asset_clause is not None:
            asset_conds = [
                or_(
                    AssetNode.title.ilike(f"%{t}%"),
                    cast(AssetNode.tags_json, Text).ilike(f"%{t}%"),
                    cast(AssetNode.extracted_metadata_json, Text).ilike(f"%{t}%"),
                )
                for t in terms
            ]
            asset_stmt = (
                select(AssetNode)
                .where(
                    AssetNode.tenant_id == user.tenant_id,
                    asset_clause,
                    AssetNode.is_deleted.is_(False),
                    or_(*asset_conds),
                )
                .limit(limit)
            )
            for asset in (await db.execute(asset_stmt)).scalars().all():
                f = acl_map[asset.drawer_id]
                acc = await resolve_asset_access(db, user, f.drawer, asset)
                if not acc.allows("view_meta"):
                    continue
                if any(r.get("asset_id") == str(asset.id) for r in results):
                    continue
                ver = (
                    await db.execute(
                        select(AssetVersion).where(
                            AssetVersion.tenant_id == user.tenant_id,
                            AssetVersion.id == asset.current_version_id,
                        )
                    )
                ).scalar_one_or_none()
                meta = asset.extracted_metadata_json or {}
                v_desc = meta.get("vision_description") or ""
                v_ocr = meta.get("ocr_text") or ""
                excerpt = f"{v_desc} {v_ocr}".strip()[:300] or f"文件命中（v{asset.current_version_num}, {asset.mime_type}）"
                results.append(
                    {
                        "hit_type": "asset",
                        "score": round(max(0.75, _score_text_terms(f"{asset.title} {excerpt}", terms)), 4),
                        "drawer_id": str(asset.drawer_id),
                        "drawer_name": f.drawer.name,
                        "collection_id": str(asset.collection_id) if asset.collection_id else None,
                        "wiki_page_id": None,
                        "asset_id": str(asset.id),
                        "origin_id": str(asset.origin_id),
                        "title": asset.title,
                        "excerpt": excerpt,
                        "can_download": not published_only and acc.allows("download"),
                        "has_thumbnail": bool(ver and ver.thumbnail_object_key),
                    }
                )

    # 4. Also include single-file AssetShares matching query
    if drawer_id is None and allowed_drawer_ids is None:
        shares = (
            await db.execute(
                select(AssetShare).where(
                    AssetShare.tenant_id == user.tenant_id,
                    AssetShare.target_user_id == user.id,
                )
            )
        ).scalars().all()
        for sh in shares:
            share_conds = [AssetNode.title.ilike(f"%{t}%") for t in terms]
            asset = (
                await db.execute(
                    select(AssetNode).where(
                        AssetNode.tenant_id == user.tenant_id,
                        AssetNode.id == sh.asset_id,
                        AssetNode.is_deleted.is_(False),
                        or_(*share_conds),
                    )
                )
            ).scalar_one_or_none()
            if asset is None or any(r.get("asset_id") == str(asset.id) for r in results):
                continue
            d = (
                await db.execute(
                    select(Drawer).where(
                        Drawer.tenant_id == user.tenant_id,
                        Drawer.id == asset.drawer_id,
                    )
                )
            ).scalar_one()
            acc = await resolve_asset_access(db, user, d, asset)
            if not acc.allows("view_meta"):
                continue
            results.append(
                {
                    "hit_type": "asset_share",
                    "score": 0.85,
                    "drawer_id": str(d.id),
                    "drawer_name": f"[单文件分享] {d.name}",
                    "collection_id": None,
                    "wiki_page_id": None,
                    "asset_id": str(asset.id),
                    "origin_id": str(asset.origin_id),
                    "title": asset.title,
                    "excerpt": "单文件点对点临时分享命中",
                    "can_download": acc.allows("download"),
                    "has_thumbnail": False,
                }
            )

    results.sort(key=lambda x: x["score"], reverse=True)
    return results[:limit], terms
