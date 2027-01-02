"""Pluggable 10M-doc Kernel SearchBackend protocol + PostgreSQL HNSW/BM25 RRF + Rerank implementation.

Redlines:
- ACL & ai_privacy_mode MUST be enforced as a mandatory pre-filter BEFORE ranking (never post-filtered).
- External backends (Qdrant / OpenSearch / Milvus) share the exact same pre-filter contract.
- Cloud embedding/rerank APIs are strictly blocked for ``local_only`` (unless local_private) and ``disabled``.
"""
from __future__ import annotations

import os
import uuid
from typing import Any, Callable, Protocol

from pgvector.sqlalchemy import Vector
from sqlalchemy import cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.org import User
from app.models.wiki_and_ai import DocumentChunk

HNSW_INDEXED_DIM = 1024
RRF_K = 60


def build_acl_prefilter_payload(
    *,
    user: User,
    acl_map: dict[uuid.UUID, Any],
    max_privacy_mode: str | None = None,
) -> dict[str, Any]:
    """Build mandatory pre-filter conditions pushed down to external vector/BM25 clusters (Qdrant/OpenSearch/Milvus)."""
    allowed_privacy = (
        ['cloud_allowed']
        if max_privacy_mode == 'cloud_allowed'
        else ['cloud_allowed', 'local_only']
        if max_privacy_mode == 'local_only'
        else ['cloud_allowed', 'local_only', 'disabled']
    )
    drawer_filters: list[dict[str, Any]] = []
    for d_id, flt in acl_map.items():
        if flt.drawer.ai_privacy_mode not in allowed_privacy:
            continue
        drawer_filters.append({
            'drawer_id': str(d_id),
            'full_drawer_access': bool(flt.full_drawer_access),
            'allowed_collection_ids': sorted(str(cid) for cid in (flt.allowed_collection_ids or set())),
            'denied_collection_ids': sorted(str(cid) for cid in (flt.denied_collection_ids or set())),
        })
    return {
        'tenant_id': str(user.tenant_id),
        'publish_status': 'published',
        'is_deleted': False,
        'allowed_privacy_modes': allowed_privacy,
        'drawers': drawer_filters,
    }


def fuse_rrf(
    *,
    dense_rows: list[tuple[DocumentChunk, float]],
    sparse_rows: list[tuple[DocumentChunk, float]],
    k: int = RRF_K,
    top_k: int = 30,
) -> list[tuple[DocumentChunk, float]]:
    """Reciprocal Rank Fusion combining dense HNSW recall and sparse BM25/trgm recall."""
    scores: dict[uuid.UUID, float] = {}
    base_scores: dict[uuid.UUID, float] = {}
    chunk_by_id: dict[uuid.UUID, DocumentChunk] = {}

    for rank, (row, raw_score) in enumerate(dense_rows, start=1):
        chunk_by_id[row.id] = row
        scores[row.id] = scores.get(row.id, 0.0) + (1.0 / (k + rank))
        base_scores[row.id] = max(base_scores.get(row.id, 0.0), float(raw_score))

    for rank, (row, raw_score) in enumerate(sparse_rows, start=1):
        chunk_by_id[row.id] = row
        scores[row.id] = scores.get(row.id, 0.0) + (1.0 / (k + rank))
        base_scores[row.id] = max(base_scores.get(row.id, 0.0), float(raw_score))

    if not scores:
        return []
    max_rrf = max(scores.values()) or 1.0
    fused: list[tuple[DocumentChunk, float]] = []
    for cid, rrf_val in sorted(scores.items(), key=lambda kv: (-kv[1], -base_scores.get(kv[0], 0.0)))[:top_k]:
        # Scale smoothly into [0.55, 0.99] preserving original confidence semantics while honoring dual-hit boost.
        blended = min(0.99, round(0.55 * base_scores[cid] + 0.45 * (rrf_val / max_rrf), 4))
        fused.append((chunk_by_id[cid], max(blended, base_scores[cid] if len(dense_rows) == 0 else blended)))
    return fused


class SearchBackend(Protocol):
    name: str

    async def search_chunks(
        self,
        db: AsyncSession,
        *,
        user: User,
        acl_map: dict[uuid.UUID, Any],
        chunk_clause: Any,
        query: str,
        terms: list[str],
        query_ai_mode: str,
        limit: int,
        embed_fn: Callable[..., Any],
        rerank_fn: Callable[..., Any] | None,
        score_text_fn: Callable[[str, list[str]], float],
        sql_hit_score_fn: Callable[[Any, list[str]], Any],
    ) -> list[tuple[DocumentChunk, float]]: ...


class PgHybridSearchBackend:
    """Default Kernel SearchBackend: PostgreSQL pgvector HNSW (1024d) + pg_trgm/ILIKE + RRF + Rerank."""

    name = 'pg_hybrid'

    async def search_chunks(
        self,
        db: AsyncSession,
        *,
        user: User,
        acl_map: dict[uuid.UUID, Any],
        chunk_clause: Any,
        query: str,
        terms: list[str],
        query_ai_mode: str,
        limit: int,
        embed_fn: Callable[..., Any],
        rerank_fn: Callable[..., Any] | None,
        score_text_fn: Callable[[str, list[str]], float],
        sql_hit_score_fn: Callable[[Any, list[str]], Any],
    ) -> list[tuple[DocumentChunk, float]]:
        del user, acl_map  # Already bound authoritatively into SQL ``chunk_clause``.
        dense_rows: list[tuple[DocumentChunk, float]] = []
        sparse_rows: list[tuple[DocumentChunk, float]] = []

        query_vecs = await embed_fn(db, ai_privacy_mode=query_ai_mode, texts=[query])
        if query_vecs and query_vecs[0]:
            q_vec = query_vecs[0]
            q_dim = len(q_vec)
            if q_dim == HNSW_INDEXED_DIM:
                # Uses ix_document_chunks_embedding_hnsw_1024 partial expression HNSW index!
                cast_col = cast(DocumentChunk.embedding, Vector(HNSW_INDEXED_DIM))
                vec_stmt = (
                    select(DocumentChunk, (1 - cast_col.cosine_distance(q_vec)).label('sim'))
                    .where(
                        chunk_clause,
                        DocumentChunk.embedding.is_not(None),
                        func.vector_dims(DocumentChunk.embedding) == HNSW_INDEXED_DIM,
                    )
                    .order_by(cast_col.cosine_distance(q_vec))
                    .limit(max(limit * 3, 50))
                )
            else:
                vec_stmt = (
                    select(DocumentChunk, (1 - DocumentChunk.embedding.cosine_distance(q_vec)).label('sim'))
                    .where(
                        chunk_clause,
                        DocumentChunk.embedding.is_not(None),
                        func.vector_dims(DocumentChunk.embedding) == q_dim,
                    )
                    .order_by(DocumentChunk.embedding.cosine_distance(q_vec))
                    .limit(max(limit * 3, 50))
                )
            try:
                for c_row, sim in (await db.execute(vec_stmt)).all():
                    dense_rows.append((c_row, max(0.0, min(1.0, float(sim or 0.5)))))
            except Exception:
                dense_rows = []

        chunk_term_conds = [DocumentChunk.content_text.ilike(f'%{t}%') for t in terms]
        chunk_term_conds.append(func.similarity(DocumentChunk.content_text, query) > 0.12)
        chunk_hit_score = sql_hit_score_fn(DocumentChunk.content_text, terms)
        kw_stmt = (
            select(DocumentChunk)
            .where(chunk_clause, or_(*chunk_term_conds))
            .order_by(
                chunk_hit_score.desc(),
                func.similarity(DocumentChunk.content_text, query).desc(),
                DocumentChunk.created_at.desc(),
            )
            .limit(max(limit * 4, 50))
        )
        for c_row in (await db.execute(kw_stmt)).scalars().all():
            kw_score = max(0.62, score_text_fn(c_row.content_text, terms))
            sparse_rows.append((c_row, kw_score))

        fused = fuse_rrf(dense_rows=dense_rows, sparse_rows=sparse_rows, top_k=max(limit * 2, 30))

        # Optional Cross-Encoder Rerank (strictly privacy-gated by query_ai_mode inside call_rerank).
        if rerank_fn is not None and len(fused) > 1 and query_ai_mode != 'disabled':
            docs = [row.content_text[:1500] for row, _ in fused]
            reranked = await rerank_fn(
                db, ai_privacy_mode=query_ai_mode, query=query, documents=docs, top_n=min(len(docs), max(limit, 12))
            )
            if reranked:
                reordered: list[tuple[DocumentChunk, float]] = []
                seen_idx: set[int] = set()
                for idx, rel in reranked:
                    if 0 <= idx < len(fused) and idx not in seen_idx:
                        seen_idx.add(idx)
                        c_row, prev_score = fused[idx]
                        reordered.append((c_row, round(max(0.01, min(0.999, 0.7 * float(rel) + 0.3 * prev_score)), 4)))
                for idx, pair in enumerate(fused):
                    if idx not in seen_idx:
                        reordered.append(pair)
                return reordered
        return fused


class ExternalSearchBackendContract:
    """Extension hook for 10M+ doc clusters (Qdrant / OpenSearch / Milvus) enforcing mandatory pre-filter ACL."""

    def __init__(self, driver: str, endpoint: str = '') -> None:
        self.name = driver
        self.endpoint = endpoint

    def prefilter_for(self, *, user: User, acl_map: dict[uuid.UUID, Any], max_privacy_mode: str | None = None) -> dict[str, Any]:
        return build_acl_prefilter_payload(user=user, acl_map=acl_map, max_privacy_mode=max_privacy_mode)

    async def search_chunks(self, *args: Any, **kwargs: Any) -> list[tuple[DocumentChunk, float]]:
        raise RuntimeError(
            f'SearchBackend={self.name} 需配置外部集群连接并启用双写 Worker；当前默认使用 pg_hybrid。'
        )


def get_search_backend(driver: str | None = None) -> SearchBackend:
    selected = (driver or os.getenv('SEARCH_BACKEND', 'pg_hybrid') or 'pg_hybrid').strip().lower()
    if selected in ('', 'pg', 'pg_hybrid', 'postgres'):
        return PgHybridSearchBackend()
    if selected in ('qdrant', 'opensearch', 'milvus'):
        return ExternalSearchBackendContract(selected, os.getenv('SEARCH_BACKEND_URL', ''))
    return PgHybridSearchBackend()
