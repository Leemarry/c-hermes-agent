import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from sqlalchemy import Text, and_, case, cast, false, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.asset import AssetNode, AssetShare, AssetVersion, Collection, OriginRecord
from app.models.drawer import CollectionGrant, Drawer, DrawerGrant
from app.models.org import AuditPenetrationTicket, SubAdminScope, User
from app.models.wiki_and_ai import DocumentChunk, WikiPage
from app.services.ai_client import call_embedding, call_text_llm
from app.services.prompt_registry_service import resolve_prompt
from app.services.permission_service import (
    ALL_CAPABILITIES,
    ROLE_CAPABILITIES,
    ROLE_RANK,
    _apply_overrides,
    _subject_filter,
    get_user_subject_pairs,
)
from app.services.signed_link_service import make_signed_asset_path


@dataclass
class AclDrawerFilter:
    drawer: Drawer
    full_drawer_access: bool
    can_download_default: bool
    can_approve: bool
    allowed_collection_ids: set[uuid.UUID]
    denied_collection_ids: set[uuid.UUID]
    download_collection_ids: set[uuid.UUID] | None = None

    def allows_download(self, collection_id: uuid.UUID | None) -> bool:
        if collection_id is None:
            return self.full_drawer_access and self.can_download_default
        return collection_id in (self.download_collection_ids or set())


_QUERY_SPLIT_RE = re.compile(r'[\s,，、;；/|？?！!。：:（）()“”"\'「」【】《》]+')
_ALNUM_TOKEN_RE = re.compile(r'[A-Za-z0-9]+(?:[._-][A-Za-z0-9]+)*')
_METRIC_TOKEN_RE = re.compile(r'\d+(?:\.\d+)?[万亿元%月日年周]')
_CJK_FILLER_RE = re.compile(
    r'(?:请问|根据|帮我|告诉我|查一下|看一下|一下|什么|哪些|多少|一共|怎么|为什么|有没有|是否|出了|这个|那个|以及|或者|怎么看|如何|的|了|吗|呢|啊|吧|和|与|及|里)'
)
_CJK_RUN_RE = re.compile(r'[\u4e00-\u9fff]{2,}')


def _append_unique_term(terms: list[str], value: str) -> None:
    cleaned = value.strip()
    if not cleaned:
        return
    if len(cleaned) == 1 and '\u4e00' <= cleaned <= '\u9fff':
        return
    if cleaned not in terms:
        terms.append(cleaned)


def _tokenize_query(q: str) -> list[str]:
    q_clean = q.strip()
    if not q_clean:
        return []
    primary: list[str] = []
    secondary: list[str] = []
    if len(q_clean) <= 64:
        _append_unique_term(primary, q_clean)
    raw_parts = [p.strip() for p in _QUERY_SPLIT_RE.split(q_clean) if p.strip()]
    for part in raw_parts:
        if len(part) <= 32:
            _append_unique_term(primary, part)
        for tok in _METRIC_TOKEN_RE.findall(part):
            _append_unique_term(primary, tok)
        for tok in _ALNUM_TOKEN_RE.findall(part):
            if len(tok) >= 2:
                _append_unique_term(primary, tok)
        stripped = _CJK_FILLER_RE.sub(' ', part)
        for run in _CJK_RUN_RE.findall(stripped):
            if len(run) <= 8:
                _append_unique_term(primary, run)
            if len(run) > 4:
                _append_unique_term(secondary, run[:3])
                _append_unique_term(secondary, run[-2:])
                for idx in range(0, len(run) - 1, 2):
                    _append_unique_term(secondary, run[idx : idx + 2])
            elif len(run) == 4:
                _append_unique_term(secondary, run[:2])
                _append_unique_term(secondary, run[2:])
            elif len(run) == 3:
                _append_unique_term(secondary, run[:2])
                _append_unique_term(secondary, run[1:])
    terms = list(primary)
    for tok in secondary:
        _append_unique_term(terms, tok)
    return terms[:20]


async def _expand_query_terms_with_llm(
    db: AsyncSession, *, query: str, ai_privacy_mode: str
) -> list[str]:
    """Use text_llm to generate semantic synonyms & related keywords for cross-word fuzzy search."""
    base_terms = _tokenize_query(query)
    if ai_privacy_mode == 'disabled':
        return base_terms
    expand_prompt, _, _ = await resolve_prompt(db, 'search_expand', include_constraint=True)
    raw = await call_text_llm(
        db,
        ai_privacy_mode=ai_privacy_mode,
        system_prompt=expand_prompt,
        user_prompt=f'用户查询：{query}',
        max_tokens=220,
    )
    if not raw:
        return base_terms
    fenced = re.search('```(?:json)?\\s*(\\[.*?\\])\\s*```', raw.strip(), re.DOTALL)
    candidate = fenced.group(1) if fenced else raw.strip()
    try:
        parsed = json.loads(candidate)
        if isinstance(parsed, list):
            for item in parsed:
                t = str(item).strip()
                if t and t not in base_terms and (len(t) <= 32):
                    base_terms.append(t)
    except Exception:
        pass
    return base_terms[:24]


def _score_text_terms(text: str, terms: list[str]) -> float:
    if not text or not terms:
        return 0.0
    low = text.lower()
    exact = 1.0 if terms[0].lower() in low else 0.0
    matched = [t for t in terms if t.lower() in low]
    if not matched:
        return 0.0
    weighted_hits = sum(2.0 if len(t) >= 3 else 1.0 for t in matched)
    max_weight = max(1.0, sum(2.0 if len(t) >= 3 else 1.0 for t in terms))
    coverage = min(1.0, weighted_hits / max_weight)
    bonus = min(0.18, 0.025 * len(matched))
    return min(0.99, 0.55 + 0.12 * exact + 0.28 * coverage + bonus)


def _sql_term_hit_score(col, terms: list[str]):
    if not terms:
        return literal(0)
    expr = literal(0)
    for t in terms:
        weight = 2 if len(t) >= 3 else 1
        expr = expr + case((col.ilike(f'%{t}%'), weight), else_=0)
    return expr


def _extract_relevant_excerpt(text: str, terms: list[str], *, max_len: int = 900) -> str:
    if not text or len(text) <= max_len:
        return text or ''
    low = text.lower()
    best_pos: int | None = None
    search_terms = sorted(
        (t for t in terms if t and len(t) <= 32),
        key=lambda item: (-len(item), terms.index(item)),
    )
    for term in search_terms:
        idx = low.find(term.lower())
        if idx >= 0:
            best_pos = idx
            break
    if best_pos is None or best_pos < max_len - 180:
        return text[:max_len]
    start = max(0, best_pos - 200)
    end = min(len(text), start + max_len)
    start = max(0, end - max_len)
    return text[start:end]


async def compute_user_acl_filters(
    db: AsyncSession,
    user: User,
    target_drawer_id: uuid.UUID | None = None,
    *,
    allowed_drawer_ids: set[uuid.UUID] | None = None,
    agent: bool = False,
    max_privacy_mode: str | None = None,
) -> dict[uuid.UUID, AclDrawerFilter]:
    """Resolve authoritative SQL-layer ACL filters using a constant number of batched queries (no per-drawer/collection N+1)."""
    tenant_id = user.tenant_id
    now = datetime.now(timezone.utc)
    stmt = select(Drawer).where(Drawer.tenant_id == tenant_id, Drawer.status == 'active')
    if agent:
        stmt = stmt.where(Drawer.ai_privacy_mode != 'disabled')
    if max_privacy_mode == 'cloud_allowed':
        stmt = stmt.where(Drawer.ai_privacy_mode == 'cloud_allowed')
    elif max_privacy_mode == 'local_only':
        stmt = stmt.where(Drawer.ai_privacy_mode.in_(('cloud_allowed', 'local_only')))
    if allowed_drawer_ids is not None:
        stmt = stmt.where(Drawer.id.in_([d for d in allowed_drawer_ids if d is not None]))
    if target_drawer_id is not None:
        stmt = stmt.where(Drawer.id == target_drawer_id)
    drawers = (await db.execute(stmt)).scalars().all()
    if not drawers:
        return {}
    drawer_ids = [d.id for d in drawers]
    cols = (
        (
            await db.execute(
                select(Collection).where(
                    Collection.tenant_id == tenant_id, Collection.drawer_id.in_(drawer_ids)
                )
            )
        )
        .scalars()
        .all()
    )
    cols_by_drawer: dict[uuid.UUID, list[Collection]] = {}
    for c in cols:
        cols_by_drawer.setdefault(c.drawer_id, []).append(c)
    pairs = await get_user_subject_pairs(db, user)
    active_window = or_(DrawerGrant.expires_at.is_(None), DrawerGrant.expires_at > now)
    grant_rows = (
        (
            await db.execute(
                select(DrawerGrant).where(
                    DrawerGrant.tenant_id == tenant_id,
                    DrawerGrant.drawer_id.in_(drawer_ids),
                    _subject_filter(DrawerGrant, pairs),
                    active_window,
                )
            )
        )
        .scalars()
        .all()
    )
    grants_by_drawer: dict[uuid.UUID, list[DrawerGrant]] = {}
    for g in grant_rows:
        grants_by_drawer.setdefault(g.drawer_id, []).append(g)
    sub_admin_drawers: set[uuid.UUID] = set()
    if user.global_role == 'sub_admin':
        sub_admin_drawers = set(
            (
                await db.execute(
                    select(SubAdminScope.target_id).where(
                        SubAdminScope.tenant_id == tenant_id,
                        SubAdminScope.user_id == user.id,
                        SubAdminScope.scope_type == 'drawer',
                    )
                )
            )
            .scalars()
            .all()
        )
    ticket_drawer_ids: set[uuid.UUID] = set()
    ticket_owner_ids: set[uuid.UUID] = set()
    if not agent and user.global_role == 'super_admin':
        tickets = (
            (
                await db.execute(
                    select(AuditPenetrationTicket).where(
                        AuditPenetrationTicket.tenant_id == tenant_id,
                        AuditPenetrationTicket.requested_by_user_id == user.id,
                        AuditPenetrationTicket.status == 'active',
                        AuditPenetrationTicket.expires_at > now,
                    )
                )
            )
            .scalars()
            .all()
        )
        for t in tickets:
            if t.target_drawer_id:
                ticket_drawer_ids.add(t.target_drawer_id)
            if t.target_user_id:
                ticket_owner_ids.add(t.target_user_id)
    collection_ids = [c.id for c in cols]
    col_grants_by_collection: dict[uuid.UUID, list[CollectionGrant]] = {}
    if collection_ids:
        cg_rows = (
            (
                await db.execute(
                    select(CollectionGrant).where(
                        CollectionGrant.tenant_id == tenant_id,
                        CollectionGrant.collection_id.in_(collection_ids),
                        _subject_filter(CollectionGrant, pairs),
                        or_(CollectionGrant.expires_at.is_(None), CollectionGrant.expires_at > now),
                    )
                )
            )
            .scalars()
            .all()
        )
        for cg in cg_rows:
            col_grants_by_collection.setdefault(cg.collection_id, []).append(cg)
    filters: dict[uuid.UUID, AclDrawerFilter] = {}
    for d in drawers:
        base_caps: set[str] = set()
        base_role: str | None = None
        if d.owner_user_id == user.id:
            base_role, base_caps = 'owner', set(ALL_CAPABILITIES)
        elif (
            d.drawer_type in ('company_public', 'department') and user.global_role == 'super_admin'
        ):
            base_role, base_caps = 'owner', set(ALL_CAPABILITIES)
        elif (
            d.drawer_type in ('company_public', 'department')
            and user.global_role == 'sub_admin'
            and d.id in sub_admin_drawers
        ):
            base_role, base_caps = 'maintainer', set(ROLE_CAPABILITIES['maintainer'])
        else:
            if (
                d.drawer_type != 'personal'
                and d.visibility_mode == 'org_open'
                and d.join_policy == 'auto_join'
            ):
                base_role = 'viewer_download'
                base_caps |= ROLE_CAPABILITIES['viewer_download']
            for g in grants_by_drawer.get(d.id, []):
                if base_role is None or ROLE_RANK.get(g.role, 0) > ROLE_RANK.get(base_role, 0):
                    base_role = g.role
                base_caps |= _apply_overrides(
                    ROLE_CAPABILITIES.get(g.role, set()), g.atomic_overrides_json
                )
            if (
                not base_caps
                and user.global_role == 'super_admin'
                and d.drawer_type in ('personal', 'collab')
                and (d.id in ticket_drawer_ids or d.owner_user_id in ticket_owner_ids)
            ):
                base_role, base_caps = 'viewer_download', set(ROLE_CAPABILITIES['viewer_download'])
        full = bool('view_meta' in base_caps and 'preview' in base_caps)
        allowed_cols: set[uuid.UUID] = set()
        denied_cols: set[uuid.UUID] = set()
        download_cols: set[uuid.UUID] = set()
        for c in cols_by_drawer.get(d.id, []):
            if base_caps and d.owner_user_id == user.id:
                c_role, c_caps = base_role, set(base_caps)
            else:
                c_role, c_caps = base_role, set(base_caps)
                c_grants = col_grants_by_collection.get(c.id, [])
                if c_grants:
                    if any(g.effect == 'deny' for g in c_grants):
                        c_role, c_caps = None, set()
                    else:
                        for g in c_grants:
                            if g.effect == 'allow':
                                role_name = g.role or 'viewer_download'
                                if c_role is None or ROLE_RANK.get(role_name, 0) > ROLE_RANK.get(
                                    c_role, 0
                                ):
                                    c_role = role_name
                                c_caps |= _apply_overrides(
                                    ROLE_CAPABILITIES.get(role_name, set()), g.atomic_overrides_json
                                )
            if 'view_meta' in c_caps and 'preview' in c_caps:
                allowed_cols.add(c.id)
                if 'download' in c_caps:
                    download_cols.add(c.id)
            elif 'view_meta' in base_caps:
                denied_cols.add(c.id)
        if full or allowed_cols:
            filters[d.id] = AclDrawerFilter(
                drawer=d,
                full_drawer_access=full,
                can_download_default=bool('download' in base_caps),
                can_approve=bool('approve_access' in base_caps),
                allowed_collection_ids=allowed_cols,
                denied_collection_ids=denied_cols,
                download_collection_ids=download_cols,
            )
    return filters


def collection_acl_clause(
    model_cls, acl_map: dict[uuid.UUID, AclDrawerFilter], *, download: bool = False
):
    clauses = []
    for d_id, f in acl_map.items():
        allowed = model_cls.collection_id.in_(
            (f.download_collection_ids or set()) if download else f.allowed_collection_ids
        )
        if f.full_drawer_access and (not download or f.can_download_default):
            root = model_cls.collection_id.is_(None)
            if model_cls is WikiPage and f.denied_collection_ids:
                root = and_(root, WikiPage.page_type.notin_(('index', 'log')))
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
    agent: bool = False,
    max_privacy_mode: str | None = None,
    _precomputed_terms: list[str] | None = None,
) -> tuple[list[dict], list[str]]:
    """Fail-closed federated semantic & fuzzy search across Wiki, pgvector/trgm chunks, and visual/OCR assets."""
    q_clean = query.strip()
    if not q_clean:
        return ([], [])
    acl_map = await compute_user_acl_filters(
        db,
        user,
        target_drawer_id=drawer_id,
        allowed_drawer_ids=allowed_drawer_ids,
        agent=agent,
        max_privacy_mode=max_privacy_mode,
    )
    if (allowed_drawer_ids is not None or max_privacy_mode is not None) and (not acl_map):
        return ([], [])
    modes = {f.drawer.ai_privacy_mode for f in acl_map.values()}
    query_ai_mode = (
        'disabled'
        if 'disabled' in modes
        else 'local_only'
        if 'local_only' in modes
        else 'cloud_allowed'
    )
    terms = _precomputed_terms if _precomputed_terms is not None else _tokenize_query(q_clean)
    results: list[dict] = []
    seen_keys: set[str] = set()
    now = datetime.now(timezone.utc)

    def _thumb_url(asset_id: uuid.UUID) -> str:
        return make_signed_asset_path(asset_id, user.id, kind='thumbnail', ttl_seconds=3600)

    if acl_map:
        asset_clause = and_(
            collection_acl_clause(AssetNode, acl_map), AssetNode.publish_status == 'published'
        )
        wiki_clause = collection_acl_clause(WikiPage, acl_map)
        if published_only:
            wiki_clause = and_(
                wiki_clause, WikiPage.content_md != '', WikiPage.page_type.notin_(('index', 'log'))
            )
        else:
            wiki_clause = and_(wiki_clause, WikiPage.content_md != '')
        term_conds = [
            or_(WikiPage.title.ilike(f'%{t}%'), WikiPage.content_md.ilike(f'%{t}%')) for t in terms
        ]
        term_conds.append(func.similarity(WikiPage.content_md, q_clean) > 0.12)
        wiki_hit_score = (
            _sql_term_hit_score(WikiPage.title, terms) * 2
            + _sql_term_hit_score(WikiPage.content_md, terms)
        )
        wiki_stmt = (
            select(WikiPage)
            .where(WikiPage.tenant_id == user.tenant_id, wiki_clause, or_(*term_conds))
            .order_by(
                wiki_hit_score.desc(),
                func.similarity(WikiPage.content_md, q_clean).desc(),
                WikiPage.updated_at.desc(),
            )
            .limit(max(limit * 2, 20))
        )
        for wp in (await db.execute(wiki_stmt)).scalars().all():
            f = acl_map[wp.drawer_id]
            key = f'wiki:{wp.id}'
            if key in seen_keys:
                continue
            seen_keys.add(key)
            score = max(0.72, _score_text_terms(f'{wp.title}\n{wp.content_md}', terms))
            results.append(
                {
                    'hit_type': 'wiki_page',
                    'score': round(score, 4),
                    'drawer_id': str(wp.drawer_id),
                    'drawer_name': f.drawer.name,
                    'collection_id': str(wp.collection_id) if wp.collection_id else None,
                    'wiki_page_id': str(wp.id),
                    'asset_id': None,
                    'origin_id': None,
                    'title': wp.title,
                    'excerpt': _extract_relevant_excerpt(wp.content_md, terms, max_len=900),
                    'can_download': False,
                    'has_thumbnail': False,
                }
            )
        chunk_clause = and_(
            DocumentChunk.tenant_id == user.tenant_id,
            collection_acl_clause(DocumentChunk, acl_map),
            select(AssetNode.id)
            .where(
                AssetNode.tenant_id == user.tenant_id,
                AssetNode.id == DocumentChunk.asset_id,
                AssetNode.drawer_id == DocumentChunk.drawer_id,
                AssetNode.collection_id.is_not_distinct_from(DocumentChunk.collection_id),
                AssetNode.is_deleted.is_(False),
                asset_clause,
            )
            .exists(),
        )
        query_vecs = await call_embedding(db, ai_privacy_mode=query_ai_mode, texts=[q_clean])
        chunk_rows: list[tuple[DocumentChunk, float]] = []
        if query_vecs and query_vecs[0]:
            q_vec = query_vecs[0]
            vec_stmt = (
                select(
                    DocumentChunk, (1 - DocumentChunk.embedding.cosine_distance(q_vec)).label('sim')
                )
                .where(chunk_clause, DocumentChunk.embedding.is_not(None))
                .order_by(DocumentChunk.embedding.cosine_distance(q_vec))
                .limit(limit)
            )
            try:
                for c_row, sim in (await db.execute(vec_stmt)).all():
                    chunk_rows.append((c_row, float(sim or 0.5)))
            except Exception:
                pass
        chunk_term_conds = [DocumentChunk.content_text.ilike(f'%{t}%') for t in terms]
        chunk_term_conds.append(func.similarity(DocumentChunk.content_text, q_clean) > 0.12)
        chunk_hit_score = _sql_term_hit_score(DocumentChunk.content_text, terms)
        kw_stmt = (
            select(DocumentChunk)
            .where(chunk_clause, or_(*chunk_term_conds))
            .order_by(
                chunk_hit_score.desc(),
                func.similarity(DocumentChunk.content_text, q_clean).desc(),
                DocumentChunk.created_at.desc(),
            )
            .limit(max(limit * 4, 40))
        )
        for c_row in (await db.execute(kw_stmt)).scalars().all():
            kw_score = max(0.62, _score_text_terms(c_row.content_text, terms))
            chunk_rows.append((c_row, kw_score))
        asset_ids = list({c_row.asset_id for c_row, _ in chunk_rows if c_row.asset_id})
        if asset_ids:
            assets_map = {
                a.id: a
                for a in (
                    await db.execute(
                        select(AssetNode).where(
                            AssetNode.tenant_id == user.tenant_id,
                            AssetNode.id.in_(asset_ids),
                            AssetNode.is_deleted.is_(False),
                            asset_clause,
                        )
                    )
                )
                .scalars()
                .all()
            }
            version_ids = list(
                {a.current_version_id for a in assets_map.values() if a.current_version_id}
            )
            versions_map = (
                {
                    v.id: v
                    for v in (
                        await db.execute(
                            select(AssetVersion).where(
                                AssetVersion.tenant_id == user.tenant_id,
                                AssetVersion.id.in_(version_ids),
                            )
                        )
                    )
                    .scalars()
                    .all()
                }
                if version_ids
                else {}
            )
            origin_ids = list({a.origin_id for a in assets_map.values() if a.origin_id})
            origins_map = (
                {
                    o.id: o
                    for o in (
                        await db.execute(
                            select(OriginRecord).where(
                                OriginRecord.tenant_id == user.tenant_id,
                                OriginRecord.id.in_(origin_ids),
                            )
                        )
                    )
                    .scalars()
                    .all()
                }
                if origin_ids
                else {}
            )
            uploader_ids = list(
                {o.origin_uploader_id for o in origins_map.values() if o.origin_uploader_id}
            )
            uploaders_map = (
                {
                    u.id: u
                    for u in (
                        await db.execute(
                            select(User).where(
                                User.tenant_id == user.tenant_id, User.id.in_(uploader_ids)
                            )
                        )
                    )
                    .scalars()
                    .all()
                }
                if uploader_ids
                else {}
            )
            for c_row, score in chunk_rows:
                if not c_row.asset_id:
                    continue
                asset = assets_map.get(c_row.asset_id)
                f = acl_map.get(c_row.drawer_id)
                if asset is None or f is None:
                    continue
                key = f'asset_chunk:{asset.id}:{c_row.chunk_index}'
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                ver = versions_map.get(asset.current_version_id)
                origin = origins_map.get(asset.origin_id)
                uploader = uploaders_map.get(origin.origin_uploader_id) if origin else None
                has_thumb = bool(ver and ver.thumbnail_object_key)
                results.append(
                    {
                        'hit_type': 'chunk',
                        'score': round(score, 4),
                        'drawer_id': str(asset.drawer_id),
                        'drawer_name': f.drawer.name,
                        'collection_id': str(asset.collection_id) if asset.collection_id else None,
                        'wiki_page_id': None,
                        'asset_id': str(asset.id),
                        'origin_id': str(asset.origin_id),
                        'origin_uploader_name': uploader.display_name if uploader else 'Unknown',
                        'title': asset.title,
                        'excerpt': _extract_relevant_excerpt(c_row.content_text, terms, max_len=900),
                        'can_download': not published_only
                        and f.allows_download(asset.collection_id),
                        'has_thumbnail': has_thumb,
                        'thumbnail_url': _thumb_url(asset.id)
                        if has_thumb and not published_only
                        else None,
                        'preview_url': make_signed_asset_path(
                            asset.id, user.id, kind='preview', ttl_seconds=1800
                        )
                        if not published_only
                        else None,
                        'download_url': make_signed_asset_path(
                            asset.id, user.id, kind='download', ttl_seconds=600
                        )
                        if (not published_only and f.allows_download(asset.collection_id))
                        else None,
                    }
                )
        asset_conds = [
            or_(
                AssetNode.title.ilike(f'%{t}%'),
                cast(AssetNode.tags_json, Text).ilike(f'%{t}%'),
                cast(AssetNode.extracted_metadata_json, Text).ilike(f'%{t}%'),
            )
            for t in terms
        ]
        asset_hit_score = (
            _sql_term_hit_score(AssetNode.title, terms) * 2
            + _sql_term_hit_score(cast(AssetNode.tags_json, Text), terms)
        )
        asset_stmt = (
            select(AssetNode)
            .where(
                AssetNode.tenant_id == user.tenant_id,
                asset_clause,
                AssetNode.is_deleted.is_(False),
                or_(*asset_conds),
            )
            .order_by(asset_hit_score.desc(), AssetNode.created_at.desc())
            .limit(max(limit * 2, 20))
        )
        matched_assets = (await db.execute(asset_stmt)).scalars().all()
        matched_version_ids = list(
            {a.current_version_id for a in matched_assets if a.current_version_id}
        )
        matched_versions = (
            {
                v.id: v
                for v in (
                    await db.execute(
                        select(AssetVersion).where(
                            AssetVersion.tenant_id == user.tenant_id,
                            AssetVersion.id.in_(matched_version_ids),
                        )
                    )
                )
                .scalars()
                .all()
            }
            if matched_version_ids
            else {}
        )
        seen_asset_ids = {r.get('asset_id') for r in results}
        missing_excerpt_asset_ids = [
            asset.id
            for asset in matched_assets
            if str(asset.id) not in seen_asset_ids
        ]
        first_chunk_by_asset: dict[uuid.UUID, str] = {}
        if missing_excerpt_asset_ids:
            first_chunks = (
                (
                    await db.execute(
                        select(DocumentChunk)
                        .where(
                            DocumentChunk.tenant_id == user.tenant_id,
                            DocumentChunk.asset_id.in_(missing_excerpt_asset_ids),
                        )
                        .order_by(DocumentChunk.asset_id.asc(), DocumentChunk.chunk_index.asc())
                    )
                )
                .scalars()
                .all()
            )
            for fc in first_chunks:
                if fc.asset_id and fc.asset_id not in first_chunk_by_asset and (fc.content_text or '').strip():
                    first_chunk_by_asset[fc.asset_id] = fc.content_text
        for asset in matched_assets:
            if str(asset.id) in seen_asset_ids:
                continue
            f = acl_map.get(asset.drawer_id)
            if f is None:
                continue
            seen_asset_ids.add(str(asset.id))
            ver = matched_versions.get(asset.current_version_id)
            meta = asset.extracted_metadata_json or {}
            v_desc = meta.get('vision_description') or ''
            v_ocr = meta.get('ocr_text') or ''
            chunk_preview = first_chunk_by_asset.get(asset.id) or ''
            excerpt = (
                f'{v_desc} {v_ocr}'.strip()[:300]
                or (_extract_relevant_excerpt(chunk_preview, terms, max_len=900) if chunk_preview else '')
                or f'文件命中（v{asset.current_version_num}, {asset.mime_type}）'
            )
            has_thumb = bool(ver and ver.thumbnail_object_key)
            results.append(
                {
                    'hit_type': 'asset',
                    'score': round(
                        max(0.75, _score_text_terms(f'{asset.title} {excerpt}', terms)), 4
                    ),
                    'drawer_id': str(asset.drawer_id),
                    'drawer_name': f.drawer.name,
                    'collection_id': str(asset.collection_id) if asset.collection_id else None,
                    'wiki_page_id': None,
                    'asset_id': str(asset.id),
                    'origin_id': str(asset.origin_id),
                    'title': asset.title,
                    'excerpt': excerpt,
                    'can_download': not published_only and f.allows_download(asset.collection_id),
                    'has_thumbnail': has_thumb,
                    'thumbnail_url': _thumb_url(asset.id)
                    if has_thumb and not published_only
                    else None,
                    'preview_url': make_signed_asset_path(
                        asset.id, user.id, kind='preview', ttl_seconds=1800
                    )
                    if not published_only
                    else None,
                    'download_url': make_signed_asset_path(
                        asset.id, user.id, kind='download', ttl_seconds=600
                    )
                    if (not published_only and f.allows_download(asset.collection_id))
                    else None,
                }
            )
    if not published_only and drawer_id is None and allowed_drawer_ids is None:
        shares = (
            (
                await db.execute(
                    select(AssetShare).where(
                        AssetShare.tenant_id == user.tenant_id,
                        AssetShare.target_user_id == user.id,
                        or_(AssetShare.expires_at.is_(None), AssetShare.expires_at > now),
                    )
                )
            )
            .scalars()
            .all()
        )
        share_asset_ids = [sh.asset_id for sh in shares if sh.asset_id]
        if share_asset_ids:
            share_conds = [AssetNode.title.ilike(f'%{t}%') for t in terms]
            shared_assets = {
                a.id: a
                for a in (
                    await db.execute(
                        select(AssetNode)
                        .where(
                            AssetNode.tenant_id == user.tenant_id,
                            AssetNode.id.in_(share_asset_ids),
                            AssetNode.is_deleted.is_(False),
                            AssetNode.publish_status == 'published',
                            or_(*share_conds),
                        )
                        .limit(limit * 2)
                    )
                )
                .scalars()
                .all()
            }
            drawer_ids_for_share = list({a.drawer_id for a in shared_assets.values()})
            shared_drawers = (
                {
                    d.id: d
                    for d in (
                        await db.execute(
                            select(Drawer).where(
                                Drawer.tenant_id == user.tenant_id,
                                Drawer.id.in_(drawer_ids_for_share),
                            )
                        )
                    )
                    .scalars()
                    .all()
                }
                if drawer_ids_for_share
                else {}
            )
            for sh in shares:
                asset = shared_assets.get(sh.asset_id)
                d = shared_drawers.get(asset.drawer_id) if asset else None
                if (
                    asset is None
                    or d is None
                    or any((r.get('asset_id') == str(asset.id) for r in results))
                ):
                    continue
                results.append(
                    {
                        'hit_type': 'asset_share',
                        'score': 0.85,
                        'drawer_id': str(d.id),
                        'drawer_name': f'[单文件分享] {d.name}',
                        'collection_id': None,
                        'wiki_page_id': None,
                        'asset_id': str(asset.id),
                        'origin_id': str(asset.origin_id),
                        'title': asset.title,
                        'excerpt': '单文件点对点临时分享命中',
                        'can_download': bool(sh.allow_download),
                        'has_thumbnail': False,
                        'preview_url': make_signed_asset_path(
                            asset.id, user.id, kind='preview', ttl_seconds=1800
                        ),
                        'download_url': make_signed_asset_path(
                            asset.id, user.id, kind='download', ttl_seconds=600
                        )
                        if sh.allow_download
                        else None,
                    }
                )
    if not results and _precomputed_terms is None and query_ai_mode != 'disabled':
        expanded = await _expand_query_terms_with_llm(db, query=q_clean, ai_privacy_mode=query_ai_mode)
        if len(expanded) > len(terms):
            return await federated_hybrid_search(
                db,
                user=user,
                query=q_clean,
                drawer_id=drawer_id,
                limit=limit,
                allowed_drawer_ids=allowed_drawer_ids,
                published_only=published_only,
                agent=agent,
                max_privacy_mode=max_privacy_mode,
                _precomputed_terms=expanded,
            )
    results.sort(key=lambda x: x['score'], reverse=True)
    # Prevent a single multi-chunk document from hogging every search slot across drawers
    diversified: list[dict] = []
    overflow: list[dict] = []
    per_asset_counts: dict[str, int] = {}
    for item in results:
        aid = item.get('asset_id')
        if aid:
            count = per_asset_counts.get(aid, 0)
            if count >= 2:
                overflow.append(item)
                continue
            per_asset_counts[aid] = count + 1
        diversified.append(item)
        if len(diversified) >= limit:
            break
    if len(diversified) < limit:
        diversified.extend(overflow[: limit - len(diversified)])
    return (diversified[:limit], terms)


async def fetch_recent_drawer_chunks(
    db: AsyncSession,
    *,
    user: User,
    drawer_id: uuid.UUID,
    limit: int = 6,
    exclude_asset_ids: set[str] | None = None,
    max_privacy_mode: str | None = None,
    agent: bool = True,
) -> list[dict]:
    """Privacy-gated fallback: return representative published chunks from a single drawer.

    Enforces the exact same SQL-layer ACL, published_only, and privacy exit gate as
    ``federated_hybrid_search``. Used when a collaboration task searches its own space
    with a generic template title that does not share an exact substring with uploaded docs.
    """
    if limit <= 0:
        return []
    acl_map = await compute_user_acl_filters(
        db,
        user,
        target_drawer_id=drawer_id,
        agent=agent,
        max_privacy_mode=max_privacy_mode,
    )
    drawer_filter = acl_map.get(drawer_id)
    if drawer_filter is None:
        return []
    asset_clause = and_(
        collection_acl_clause(AssetNode, acl_map),
        AssetNode.publish_status == 'published',
        AssetNode.is_deleted.is_(False),
    )
    stmt = (
        select(DocumentChunk, AssetNode)
        .join(
            AssetNode,
            and_(
                AssetNode.id == DocumentChunk.asset_id,
                AssetNode.tenant_id == user.tenant_id,
                AssetNode.drawer_id == drawer_id,
                AssetNode.collection_id.is_not_distinct_from(DocumentChunk.collection_id),
            ),
        )
        .where(
            DocumentChunk.tenant_id == user.tenant_id,
            DocumentChunk.drawer_id == drawer_id,
            collection_acl_clause(DocumentChunk, acl_map),
            asset_clause,
        )
        .order_by(
            case((func.length(DocumentChunk.content_text) >= 60, 1), else_=0).desc(),
            AssetNode.created_at.desc(),
            DocumentChunk.chunk_index.asc(),
        )
        .limit(max(limit * 6, 24))
    )
    excluded = {str(aid) for aid in (exclude_asset_ids or set()) if aid}
    fallback_hits: list[dict] = []
    for c_row, asset in (await db.execute(stmt)).all():
        aid = str(asset.id)
        if aid in excluded:
            continue
        excluded.add(aid)
        fallback_hits.append(
            {
                'hit_type': 'chunk',
                'score': 0.62,
                'drawer_id': str(asset.drawer_id),
                'drawer_name': drawer_filter.drawer.name,
                'collection_id': str(asset.collection_id) if asset.collection_id else None,
                'wiki_page_id': None,
                'asset_id': aid,
                'origin_id': str(asset.origin_id),
                'title': asset.title,
                'excerpt': (c_row.content_text or '')[:900],
                'can_download': False,
                'has_thumbnail': False,
                'thumbnail_url': None,
                'preview_url': None,
                'download_url': None,
            }
        )
        if len(fallback_hits) >= limit:
            break
    return fallback_hits
