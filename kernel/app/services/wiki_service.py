import difflib
import uuid
from datetime import datetime, timezone
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.auth_modes import AuthMode
from app.models.asset import AssetNode, AssetVersion, Collection
from app.models.drawer import Drawer
from app.models.org import User
from app.models.wiki_and_ai import DocumentChunk, WikiCitation, WikiPage, WikiRevision
from app.services.ai_client import call_embedding, call_text_llm
from app.services.audit_service import record_audit
from app.services.prompt_registry_service import resolve_prompt


def _compute_diff(old_md: str, new_md: str) -> str:
    return '\n'.join(
        difflib.unified_diff(
            old_md.splitlines(),
            new_md.splitlines(),
            fromfile='prev.md',
            tofile='curr.md',
            lineterm='',
        )
    )[:16000]


def _pick_wiki_target(collection: Collection | None, asset: AssetNode) -> tuple[str, str, str]:
    if collection is None:
        return ('general-kb', '通用文档知识索引', 'entity')
    kind = collection.collection_kind
    if kind == 'gallery' and collection.name == '图库':
        return ('gallery-index', '图库视觉索引与素材档案', 'gallery_index')
    if kind == 'customer' and collection.name == '客户资源':
        return ('customer-hub', '客户资源知识档案', 'entity')
    if kind == 'worklog' and collection.name == '工作记录':
        return ('worklog-digest', '工作记录与动态汇总', 'summary')
    if kind == 'general' and collection.name == '通用文档':
        return ('general-kb', '通用文档知识索引', 'entity')
    page_type = (
        'gallery_index' if kind == 'gallery' else 'summary' if kind == 'worklog' else 'entity'
    )
    return (f'col-{str(collection.id)[:8]}', f'{collection.name} · 专题知识页', page_type)


async def _refresh_wiki_chunks(db: AsyncSession, page: WikiPage, ai_privacy_mode: str) -> None:
    await db.execute(
        delete(DocumentChunk).where(
            DocumentChunk.tenant_id == page.tenant_id, DocumentChunk.wiki_page_id == page.id
        )
    )
    text = f'# {page.title}\n\n{page.content_md}'.strip()
    if not text:
        return
    chunks = [text[i : i + 900] for i in range(0, len(text), 800)] or [text]
    embeddings = await call_embedding(db, ai_privacy_mode=ai_privacy_mode, texts=chunks)
    for idx, chunk_text in enumerate(chunks):
        emb = embeddings[idx] if embeddings and idx < len(embeddings) else None
        db.add(
            DocumentChunk(
                drawer_id=page.drawer_id,
                collection_id=page.collection_id,
                wiki_page_id=page.id,
                chunk_index=idx,
                content_text=chunk_text,
                embedding=emb,
                metadata_json={'source': 'wiki_page', 'slug': page.slug, 'title': page.title},
            )
        )
    await db.flush()


async def _upsert_wiki_page_revision(
    db: AsyncSession,
    *,
    drawer: Drawer,
    collection_id: uuid.UUID | None,
    slug: str,
    title: str,
    page_type: str,
    new_md: str,
    change_summary: str,
    author_user_id: uuid.UUID | None,
    via_agent_id: uuid.UUID | None,
    is_ai_generated: bool,
    force_candidate: bool = False,
    citation_asset: tuple[AssetNode, AssetVersion] | None = None,
    citation_excerpt: str = '',
) -> tuple[WikiPage, WikiRevision]:
    page = (
        await db.execute(
            select(WikiPage)
            .where(WikiPage.drawer_id == drawer.id, WikiPage.slug == slug)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if page is None:
        try:
            async with db.begin_nested():
                page = WikiPage(
                    drawer_id=drawer.id,
                    collection_id=collection_id,
                    slug=slug,
                    title=title,
                    page_type=page_type,
                    content_md='',
                    locked_by_human=False,
                )
                db.add(page)
                await db.flush()
        except IntegrityError:
            page = (
                await db.execute(
                    select(WikiPage)
                    .where(WikiPage.drawer_id == drawer.id, WikiPage.slug == slug)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalar_one()
    max_rev = (
        await db.execute(
            select(WikiRevision.revision_num)
            .where(WikiRevision.wiki_page_id == page.id)
            .order_by(WikiRevision.revision_num.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    next_rev_num = (max_rev or 0) + 1
    is_candidate = force_candidate or (
        is_ai_generated and (page.locked_by_human or drawer.publish_policy == 'pre_audit')
    )
    status_str = 'candidate_pending' if is_candidate else 'committed'
    diff_patch = _compute_diff(page.content_md, new_md)
    rev = WikiRevision(
        wiki_page_id=page.id,
        revision_num=next_rev_num,
        base_revision_id=page.current_revision_id,
        author_user_id=author_user_id,
        via_agent_id=via_agent_id,
        is_ai_generated=is_ai_generated,
        content_md=new_md,
        diff_patch=diff_patch,
        change_summary=change_summary,
        status=status_str,
    )
    db.add(rev)
    await db.flush()
    if citation_asset is not None:
        asset_node, asset_ver = citation_asset
        db.add(
            WikiCitation(
                wiki_page_id=page.id,
                wiki_revision_id=rev.id,
                asset_id=asset_node.id,
                asset_version_id=asset_ver.id,
                origin_id=asset_node.origin_id,
                excerpt=citation_excerpt[:500],
            )
        )
    if status_str == 'committed':
        page.content_md = new_md
        page.current_revision_id = rev.id
        if collection_id is not None and page.collection_id is None:
            page.collection_id = collection_id
        await _refresh_wiki_chunks(db, page, drawer.ai_privacy_mode)
    await db.flush()
    return (page, rev)


async def compile_wiki_for_asset(
    db: AsyncSession,
    *,
    drawer: Drawer,
    collection: Collection | None,
    asset: AssetNode,
    version: AssetVersion,
    extracted_text: str,
) -> tuple[WikiPage, WikiRevision]:
    """Incrementally compile raw uploaded asset into structured LLM Wiki pages + index + log."""
    uploader = (
        await db.execute(select(User).where(User.id == asset.created_by))
    ).scalar_one_or_none()
    uploader_name = uploader.display_name if uploader else '员工'
    slug, page_title, page_type = _pick_wiki_target(collection, asset)
    existing_page = (
        await db.execute(
            select(WikiPage).where(WikiPage.drawer_id == drawer.id, WikiPage.slug == slug)
        )
    ).scalar_one_or_none()
    existing_md = (
        existing_page.content_md
        if existing_page
        else f'# {page_title}\n\n本页由抽屉知识引擎自动增量维护。\n'
    )
    snippet = (
        extracted_text[:2500].strip() or f'媒体/二进制文件 `{asset.title}` ({asset.mime_type})'
    )
    tags_str = ', '.join(asset.tags_json or [])
    wiki_base_prompt, _, _ = await resolve_prompt(db, 'wiki_compile', drawer=drawer)
    wiki_system_prompt = (
        wiki_base_prompt
        + '\n输出约束：在引用处附上溯源标记 `[[asset:'
        + str(asset.id)
        + '@v'
        + str(version.version_num)
        + ']]`；仅输出最终完整的 Markdown 正文。'
    )
    compiled_md = await call_text_llm(
        db,
        ai_privacy_mode=drawer.ai_privacy_mode,
        system_prompt=wiki_system_prompt,
        user_prompt=f'【抽屉】{drawer.name}\n【知识页标题】{page_title}\n\n【当前已有内容】\n{existing_md[:3500]}\n\n【新上传资料】文件名: {asset.title} (v{version.version_num}), 上传人: {uploader_name}, 标签: {tags_str}\n提取内容:\n{snippet}',
    )
    if not compiled_md:
        now_str = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
        entry = (
            f'\n### {asset.title} (v{version.version_num})\n- **上传人**：{uploader_name} | **更新时间**：{now_str} | **最源头 ID**：`{str(asset.origin_id)[:8]}`\n- **引用锚点**：`[[asset:{asset.id}@v{version.version_num}]]`\n'
            + (f'- **标签**：{tags_str}\n' if tags_str else '')
            + f"- **内容摘要**：\n\n> {snippet[:500].replace(chr(10), ' ')}\n"
        )
        compiled_md = f'{existing_md.rstrip()}\n{entry}'
    page, rev = await _upsert_wiki_page_revision(
        db,
        drawer=drawer,
        collection_id=asset.collection_id,
        slug=slug,
        title=page_title,
        page_type=page_type,
        new_md=compiled_md,
        change_summary=f'增量编译《{asset.title}》v{version.version_num}',
        author_user_id=asset.created_by,
        via_agent_id=version.via_agent_id,
        is_ai_generated=True,
        citation_asset=(asset, version),
        citation_excerpt=snippet[:300],
    )
    if rev.status == 'committed':
        all_pages = (
            (
                await db.execute(
                    select(WikiPage).where(
                        WikiPage.drawer_id == drawer.id,
                        WikiPage.slug.notin_(['index', 'log']),
                        WikiPage.content_md != '',
                    )
                )
            )
            .scalars()
            .all()
        )
        index_lines = [
            f'# {drawer.name} · 知识库目录 (Index)\n',
            '| 专题页 | 标识 | 人工锁定 | 最近更新 |',
            '| :--- | :--- | :---: | :--- |',
        ]
        for p in all_pages:
            lock_mark = '🔒' if p.locked_by_human else '自动'
            index_lines.append(
                f"| [[{p.slug}]] {p.title} | `{p.page_type}` | {lock_mark} | {p.updated_at.strftime('%Y-%m-%d %H:%M')} |"
            )
        await _upsert_wiki_page_revision(
            db,
            drawer=drawer,
            collection_id=None,
            slug='index',
            title='抽屉知识库总目录 (Index)',
            page_type='index',
            new_md='\n'.join(index_lines),
            change_summary=f'更新目录索引（关联《{asset.title}》）',
            author_user_id=asset.created_by,
            via_agent_id=None,
            is_ai_generated=True,
            force_candidate=False,
        )
        log_page = (
            await db.execute(
                select(WikiPage).where(WikiPage.drawer_id == drawer.id, WikiPage.slug == 'log')
            )
        ).scalar_one_or_none()
        prev_log = log_page.content_md if log_page else f'# {drawer.name} · Git 式变更日志 (Log)\n'
        log_line = f"- `{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}` **{uploader_name}** 发布《{asset.title}》v{version.version_num} -> 更新 [[{slug}]] (状态: {rev.status})"
        await _upsert_wiki_page_revision(
            db,
            drawer=drawer,
            collection_id=None,
            slug='log',
            title='知识变更时间线 (Log)',
            page_type='log',
            new_md=f'{prev_log.rstrip()}\n{log_line}',
            change_summary=f'记录《{asset.title}》入库流水',
            author_user_id=asset.created_by,
            via_agent_id=None,
            is_ai_generated=True,
            force_candidate=False,
        )
    await record_audit(
        db,
        action='wiki.ai_compile',
        target_type='wiki_page',
        actor_user_id=asset.created_by,
        auth_mode=AuthMode.SYSTEM_WORKER.value,
        target_id=page.id,
        drawer_id=drawer.id,
        origin_id=asset.origin_id,
        detail_json={'slug': slug, 'revision_num': rev.revision_num, 'status': rev.status},
    )
    return (page, rev)


async def human_edit_wiki_page(
    db: AsyncSession,
    *,
    page: WikiPage,
    drawer: Drawer,
    user_id: uuid.UUID,
    content_md: str,
    locked_by_human: bool | None = None,
    change_summary: str = '人工编辑更新知识页',
    auth_mode: str = AuthMode.WEB_SESSION.value,
    agent_token_id: uuid.UUID | None = None,
    delegation_grant_id: uuid.UUID | None = None,
) -> WikiRevision:
    """Record a Web author's revision after the route has authorized and locked the page."""
    if locked_by_human is not None:
        page.locked_by_human = locked_by_human
        await db.flush()
    _, rev = await _upsert_wiki_page_revision(
        db,
        drawer=drawer,
        collection_id=page.collection_id,
        slug=page.slug,
        title=page.title,
        page_type=page.page_type,
        new_md=content_md,
        change_summary=change_summary,
        author_user_id=user_id,
        via_agent_id=agent_token_id,
        is_ai_generated=False,
        force_candidate=False,
    )
    await record_audit(
        db,
        action='wiki.human_edit',
        target_type='wiki_page',
        actor_user_id=user_id,
        auth_mode=auth_mode,
        agent_token_id=agent_token_id,
        delegation_grant_id=delegation_grant_id,
        target_id=page.id,
        drawer_id=drawer.id,
        detail_json={'revision_num': rev.revision_num, 'locked_by_human': page.locked_by_human},
    )
    return rev


async def decide_wiki_candidate(
    db: AsyncSession,
    *,
    revision: WikiRevision,
    page: WikiPage,
    drawer: Drawer,
    decider_user_id: uuid.UUID,
    decision: str,
    auth_mode: str = AuthMode.WEB_SESSION.value,
    agent_token_id: uuid.UUID | None = None,
    delegation_grant_id: uuid.UUID | None = None,
) -> WikiRevision:
    if revision.status != 'candidate_pending':
        raise ValueError('candidate_not_pending')
    if decision == 'approve':
        if page.current_revision_id != revision.base_revision_id:
            raise ValueError('stale_candidate')
        revision.status = 'committed'
        page.content_md = revision.content_md
        page.current_revision_id = revision.id
        await _refresh_wiki_chunks(db, page, drawer.ai_privacy_mode)
    else:
        revision.status = 'rejected'
    await record_audit(
        db,
        action=f'wiki.candidate_{revision.status}',
        target_type='wiki_revision',
        actor_user_id=decider_user_id,
        auth_mode=auth_mode,
        agent_token_id=agent_token_id,
        delegation_grant_id=delegation_grant_id,
        target_id=revision.id,
        drawer_id=drawer.id,
        detail_json={'wiki_page_id': str(page.id), 'revision_num': revision.revision_num},
    )
    await db.flush()
    return revision
