import difflib
import json
import logging
import mimetypes
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath
from urllib.parse import quote
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.auth_modes import AuthMode
from app.api.deps import get_current_principal, require_web_session, resolve_act_as_principal
from app.db.session import get_db
from app.models.asset import AssetNode, AssetShare, AssetVersion, Collection, OriginRecord, PromotionRequest
from app.models.drawer import Drawer
from app.models.org import User
from app.models.wiki_and_ai import DocumentChunk, WikiCitation, WikiPage, WikiRevision
from app.schemas import AssetMoveRequest, AssetOut, AssetPromoteRequest, AssetShareCreate, AssetUpdateRequest, AssetVersionOut, LineageOut
from app.services.audit_service import record_audit
from app.services.event_service import publish_event, resolve_related_recipients
from app.services.permission_service import AuthPrincipal, delegation_drawers, require_agent_delegation, resolve_asset_access, resolve_collection_access, resolve_drawer_access
from app.services.pipeline_service import enqueue_ingest_job
from app.services.quota_service import consume_quota, release_quota
from app.services.search_service import collection_acl_clause, compute_user_acl_filters
from app.services.signed_link_service import make_signed_asset_path, verify_signed_asset_token
from app.core.platform_limits import get_tenant_limit
from app.models.tenant import Tenant
from app.services.storage_service import read_object_bytes, store_asset_blob

_UPLOAD_CHUNK_BYTES = 1024 * 1024


async def _read_upload_with_limit(db: AsyncSession, tenant_id: uuid.UUID, file: UploadFile) -> bytes:
    """Stream upload in 1 MiB chunks and reject with HTTP 413 once tenant max_upload_file_mb is exceeded."""
    tenant = await db.scalar(select(Tenant).where(Tenant.id == tenant_id))
    max_mb = get_tenant_limit(tenant.settings_json if tenant is not None else None, 'max_upload_file_mb')
    max_bytes = max_mb * 1024 * 1024
    buf = bytearray()
    while True:
        chunk = await file.read(_UPLOAD_CHUNK_BYTES)
        if not chunk:
            break
        if len(buf) + len(chunk) > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f'单文件超过系统上传上限（{max_mb} MB），请联系管理员在「配额与同步 → 全局系统参数」调大上限',
            )
        buf.extend(chunk)
    return bytes(buf)

router = APIRouter(tags=['Assets'])
logger = logging.getLogger(__name__)


def _write_scope(drawer: Drawer) -> str:
    return 'file:submit_public' if drawer.drawer_type in ('company_public', 'department') else 'file:upload_personal'


def _can_edit_asset(acc, node: AssetNode, user_id: uuid.UUID) -> bool:
    return acc.allows('edit_any') or (acc.allows('edit_own') and node.created_by == user_id)


async def _audit_asset(db: AsyncSession, principal: AuthPrincipal, action: str, node: AssetNode, *, drawer_id: uuid.UUID | None = None, grant=None, detail_json: dict | None = None) -> None:
    final_detail = detail_json
    triggered_by = getattr(principal, 'triggered_by_user_id', None)
    if triggered_by is not None:
        final_detail = {
            **(detail_json or {}),
            'triggered_by_user_id': str(triggered_by),
            'execution_identity': 'collab_task_assignee',
        }
    await record_audit(
        db, action=action, target_type='asset', actor_user_id=principal.user.id, auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=grant.id if grant else None, target_id=node.id,
        drawer_id=drawer_id or node.drawer_id, origin_id=node.origin_id,
        detail_json=final_detail, ip_address=principal.ip_address,
    )


async def _notify_downstream(db: AsyncSession, node: AssetNode, kind: str, user: User) -> None:
    try:
        from app.services.relay_service import notify_downstream_change
        if await notify_downstream_change(db, node, kind, user):
            await db.commit()
    except Exception:
        pass


async def _current_version(db: AsyncSession, node: AssetNode, *, tenant_id: uuid.UUID | None = None) -> AssetVersion:
    stmt = select(AssetVersion).where(AssetVersion.id == node.current_version_id)
    if tenant_id is not None:
        stmt = stmt.where(AssetVersion.tenant_id == tenant_id, AssetVersion.asset_id == node.id)
    return (await db.execute(stmt)).scalar_one()


async def _get_drawer(db: AsyncSession, drawer_id: uuid.UUID, *, tenant_id: uuid.UUID | None = None, lock: bool = False) -> Drawer:
    stmt = select(Drawer).where(Drawer.id == drawer_id, Drawer.status == 'active')
    if tenant_id is not None:
        stmt = stmt.where(Drawer.tenant_id == tenant_id)
    drawer = (await db.execute(stmt.with_for_update() if lock else stmt)).scalar_one_or_none()
    if drawer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='抽屉不存在')
    return drawer


def _compute_text_diff(old_bytes: bytes | None, new_bytes: bytes, mime_type: str) -> tuple[str, str]:
    if old_bytes is None:
        return ('初始上传版本', '')
    is_text = mime_type.startswith('text/') or mime_type in ('application/json', 'application/xml')
    if not is_text or len(new_bytes) > 512000 or len(old_bytes) > 512000:
        delta = len(new_bytes) - len(old_bytes)
        return (f"二进制/富文档更新（体积变化 {'+' if delta >= 0 else ''}{delta} 字节）", '')
    try:
        diff = '\n'.join(difflib.unified_diff(old_bytes.decode('utf-8').splitlines(), new_bytes.decode('utf-8').splitlines(), fromfile='prev', tofile='curr', lineterm=''))
        added = sum(1 for ln in diff.splitlines() if ln.startswith('+') and not ln.startswith('+++'))
        removed = sum(1 for ln in diff.splitlines() if ln.startswith('-') and not ln.startswith('---'))
        return (f'文本变更：+{added} 行 / -{removed} 行', diff[:16000])
    except Exception:
        return ('内容已更新', '')


async def _serialize_asset(db: AsyncSession, node: AssetNode, version: AssetVersion, can_download: bool, creator_name: str | None = None, related_wiki_refs: list[dict] | None = None, viewer_user_id: uuid.UUID | None = None) -> AssetOut:
    if creator_name is None:
        creator = (await db.execute(select(User).where(User.id == node.created_by))).scalar_one_or_none()
        creator_name = creator.display_name if creator else 'Unknown'
    return AssetOut(
        id=node.id, drawer_id=node.drawer_id, collection_id=node.collection_id, origin_id=node.origin_id,
        parent_asset_id=node.parent_asset_id, derivation_type=node.derivation_type, title=node.title,
        mime_type=node.mime_type, current_version_num=node.current_version_num, size_bytes=version.size_bytes,
        blob_sha256=version.blob_sha256, tags_json=list(node.tags_json or []),
        extracted_metadata_json=dict(node.extracted_metadata_json or {}),
        related_wiki_refs=related_wiki_refs if related_wiki_refs is not None else [],
        publish_status=node.publish_status, has_thumbnail=bool(version.thumbnail_object_key),
        can_download=can_download, created_by=node.created_by, creator_name=creator_name,
        created_at=node.created_at, updated_at=node.updated_at,
        preview_url=make_signed_asset_path(node.id, viewer_user_id, kind='preview', ttl_seconds=3600) if viewer_user_id else None,
        thumbnail_url=make_signed_asset_path(node.id, viewer_user_id, kind='thumbnail', ttl_seconds=3600) if viewer_user_id and version.thumbnail_object_key else None,
        download_url=make_signed_asset_path(node.id, viewer_user_id, kind='download', ttl_seconds=900) if viewer_user_id and can_download else None,
    )


async def _fetch_related_wiki_refs(db: AsyncSession, *, user: User, current_drawer_id: uuid.UUID, origin_ids: list[uuid.UUID], allowed_drawer_ids: set[uuid.UUID] | None = None, agent: bool = False) -> dict[uuid.UUID, list[dict]]:
    """Batch-resolve ACL-verified Wiki pages across drawers that cite the given origin_ids."""
    if not origin_ids:
        return {}
    acl = await compute_user_acl_filters(db, user, allowed_drawer_ids=allowed_drawer_ids, agent=agent)
    rows = (await db.execute(select(WikiCitation.origin_id, WikiPage, Drawer).join(WikiPage, WikiPage.id == WikiCitation.wiki_page_id).join(WikiRevision, WikiRevision.id == WikiCitation.wiki_revision_id).join(Drawer, Drawer.id == WikiPage.drawer_id).where(WikiCitation.tenant_id == user.tenant_id, WikiPage.tenant_id == user.tenant_id, collection_acl_clause(WikiPage, acl), WikiCitation.origin_id.in_(origin_ids), WikiRevision.status == 'committed', WikiPage.page_type.notin_(['index', 'log']), Drawer.status == 'active'))).all()
    acl_cache: dict[tuple[uuid.UUID, uuid.UUID | None], bool] = {}
    seen_pairs: set[tuple[uuid.UUID, uuid.UUID]] = set()
    refs_map: dict[uuid.UUID, list[dict]] = {}
    for orig_id, w_page, w_drawer in rows:
        pair = (orig_id, w_page.id)
        if pair in seen_pairs:
            continue
        key = (w_drawer.id, w_page.collection_id)
        if key not in acl_cache:
            acl_cache[key] = (await resolve_collection_access(db, user, w_drawer, w_page.collection_id)).allows('view_meta')
        if not acl_cache[key]:
            continue
        seen_pairs.add(pair)
        refs_map.setdefault(orig_id, []).append({'wiki_page_id': str(w_page.id), 'title': w_page.title, 'slug': w_page.slug, 'drawer_id': str(w_drawer.id), 'drawer_name': w_drawer.name, 'is_same_drawer': w_drawer.id == current_drawer_id})
    for items in refs_map.values():
        items.sort(key=lambda x: (0 if x['is_same_drawer'] else 1, x['drawer_name']))
    return refs_map


@router.get('/drawers/{drawer_id}/assets', response_model=list[AssetOut])
async def list_drawer_assets(drawer_id: uuid.UUID, collection_id: uuid.UUID | None = Query(default=None), q: str | None = Query(default=None), scope: str = Query(default='published'), sync: bool = False, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    drawer = await _get_drawer(db, drawer_id)
    grant = await require_agent_delegation(db, principal, scope_key='file:read', action='asset.list', target_type='drawer', drawer_id=drawer_id)
    if sync:
        await require_agent_delegation(db, principal, scope_key='file:download_url', action='asset.sync', target_type='drawer', drawer_id=drawer_id)
    if not (await resolve_drawer_access(db, principal.user, drawer)).allows('view_meta'):
        has_any_col = False
        for c in (await db.execute(select(Collection).where(Collection.drawer_id == drawer_id))).scalars().all():
            if (await resolve_collection_access(db, principal.user, drawer, c.id)).allows('view_meta'):
                has_any_col = True
                break
        if not has_any_col:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权访问此抽屉资产')
    acl = await compute_user_acl_filters(db, principal.user, target_drawer_id=drawer_id, agent=bool(principal.agent_token))
    stmt = select(AssetNode).where(AssetNode.tenant_id == principal.tenant_id, AssetNode.drawer_id == drawer_id, collection_acl_clause(AssetNode, acl, download=sync), AssetNode.is_deleted.is_(False))
    if sync or scope == 'published':
        stmt = stmt.where(AssetNode.publish_status == 'published')
    elif scope == 'submissions':
        stmt = stmt.where(AssetNode.publish_status != 'published')
    if collection_id is not None:
        stmt = stmt.where(AssetNode.collection_id == collection_id)
    if q:
        stmt = stmt.where(AssetNode.title.ilike(f'%{q}%'))
    nodes = (await db.execute(stmt.order_by(AssetNode.updated_at.desc()))).scalars().all()
    visible_nodes: list[tuple[AssetNode, bool]] = []
    for node in nodes:
        acc = await resolve_asset_access(db, principal.user, drawer, node)
        if acc.allows('view_meta'):
            visible_nodes.append((node, acc.allows('download')))
    ver_ids = [n.current_version_id for n, _ in visible_nodes if n.current_version_id is not None]
    creator_ids = list({n.created_by for n, _ in visible_nodes})
    ver_map = {v.id: v for v in (await db.execute(select(AssetVersion).where(AssetVersion.id.in_(ver_ids)))).scalars().all()} if ver_ids else {}
    creator_map = {u.id: u.display_name for u in (await db.execute(select(User).where(User.id.in_(creator_ids)))).scalars().all()} if creator_ids else {}
    wiki_refs_map = await _fetch_related_wiki_refs(db, user=principal.user, current_drawer_id=drawer_id, origin_ids=list({n.origin_id for n, _ in visible_nodes}), allowed_drawer_ids=delegation_drawers(grant), agent=bool(principal.agent_token))
    viewer = None if principal.agent_token else principal.user.id
    return [await _serialize_asset(db, n, ver_map[n.current_version_id], dl, creator_name=creator_map.get(n.created_by, 'Unknown'), related_wiki_refs=wiki_refs_map.get(n.origin_id, []), viewer_user_id=viewer) for n, dl in visible_nodes if n.current_version_id in ver_map]


@router.post('/drawers/{drawer_id}/assets', response_model=AssetOut, status_code=status.HTTP_201_CREATED)
async def upload_asset(drawer_id: uuid.UUID, file: UploadFile = File(...), collection_id: uuid.UUID | None = Form(default=None), tags_json: str = Form(default='[]'), commit_message: str = Form(default='上传新文件'), notify_mode: str = Form(default='members'), principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db), x_service_token: str | None = Header(default=None, alias='X-Service-Token'), x_act_as_user_id: str | None = Header(default=None, alias='X-Act-As-User-Id')):
    principal = await resolve_act_as_principal(
        db, principal=principal, x_service_token=x_service_token, x_act_as_user_id=x_act_as_user_id
    )
    drawer = await _get_drawer(db, drawer_id)
    acc = await resolve_collection_access(db, principal.user, drawer, collection_id)
    if not acc.allows('upload'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权向该抽屉或分类上传文件')
    ag_grant = await require_agent_delegation(db, principal, scope_key=_write_scope(drawer), action='asset.upload', target_type='drawer', drawer_id=drawer_id)
    if collection_id and (await db.execute(select(Collection).where(Collection.id == collection_id, Collection.drawer_id == drawer_id))).scalar_one_or_none() is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='目标子分类不存在')
    raw_bytes = await _read_upload_with_limit(db, principal.tenant_id, file)
    size_bytes, filename = len(raw_bytes), file.filename or 'untitled.bin'
    mime_type = file.content_type or mimetypes.guess_type(filename)[0] or 'application/octet-stream'
    try:
        tags = json.loads(tags_json) if tags_json else []
        tags = tags if isinstance(tags, list) else []
    except Exception:
        tags = []
    await consume_quota(db, quota_pool_id=drawer.quota_pool_id, size_bytes=size_bytes)
    sha256, object_key, thumb_key = await store_asset_blob(raw_bytes, mime_type)
    origin = OriginRecord(origin_uploader_id=principal.user.id, origin_drawer_id=drawer.id, origin_filename=filename, origin_sha256=sha256, origin_channel=principal.auth_mode, origin_agent_id=principal.agent_token.id if principal.agent_token else None)
    db.add(origin)
    await db.flush()
    pub_status = 'pending_stage1' if drawer.publish_policy == 'pre_audit' else 'published'
    safe_notify = notify_mode if notify_mode in ('silent', 'members', 'groups', 'members_and_groups') else 'members'
    if drawer.drawer_type == 'personal' and safe_notify in ('groups', 'members_and_groups'):
        safe_notify = 'members'
    node = AssetNode(drawer_id=drawer.id, collection_id=collection_id, origin_id=origin.id, parent_asset_id=None, derivation_type='original', title=filename, mime_type=mime_type, current_version_num=1, tags_json=[str(t) for t in tags], extracted_metadata_json={'notify_mode': safe_notify}, publish_status=pub_status, created_by=principal.user.id)
    db.add(node)
    await db.flush()
    version = AssetVersion(asset_id=node.id, version_num=1, blob_sha256=sha256, minio_object_key=object_key, thumbnail_object_key=thumb_key, size_bytes=size_bytes, editor_user_id=principal.user.id, via_agent_id=principal.agent_token.id if principal.agent_token else None, commit_message=commit_message, diff_summary='初始上传版本')
    db.add(version)
    await db.flush()
    node.current_version_id = version.id
    await _audit_asset(db, principal, 'asset.upload', node, grant=ag_grant, detail_json={'filename': filename, 'size_bytes': size_bytes, 'publish_status': pub_status})
    await db.commit()
    await enqueue_ingest_job(node.id, version.id)
    return await _serialize_asset(db, node, version, acc.allows('download'), viewer_user_id=None if principal.agent_token else principal.user.id)


@router.post('/assets/{asset_id}/versions', response_model=AssetOut)
async def upload_new_version(asset_id: uuid.UUID, file: UploadFile = File(...), commit_message: str = Form(default='更新文件版本'), base_version_num: int | None = Form(default=None, ge=1), expected_drawer_id: uuid.UUID | None = Form(default=None), principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    node, drawer, acc = await version_target(db, principal, asset_id)
    if (base_version_num is not None and base_version_num != node.current_version_num) or (expected_drawer_id is not None and expected_drawer_id != drawer.id):
        raise HTTPException(409, '文件已移动或有新版本，请重新同步。')
    raw_ver_bytes = await _read_upload_with_limit(db, principal.tenant_id, file)
    version = await append_version(db, principal, node, drawer, acc, raw_ver_bytes, file.content_type or node.mime_type, commit_message)
    return await _serialize_asset(db, node, version, acc.allows('download'), viewer_user_id=None if principal.agent_token else principal.user.id)


async def readable_asset(db, user, asset_id, principal=None):
    allowed = principal.tool_drawer_ids if principal else None
    agent = bool(principal and principal.agent_token)
    acl = await compute_user_acl_filters(db, user, allowed_drawer_ids=allowed, agent=agent)
    access = collection_acl_clause(AssetNode, acl)
    if allowed is None and not agent:
        shared = select(AssetShare.asset_id).where(AssetShare.tenant_id == user.tenant_id, AssetShare.target_user_id == user.id, or_(AssetShare.expires_at.is_(None), AssetShare.expires_at > datetime.now(timezone.utc)))
        access = or_(access, and_(AssetNode.publish_status == 'published', AssetNode.id.in_(shared)))
    row = (await db.execute(select(AssetNode, Drawer).join(Drawer, Drawer.id == AssetNode.drawer_id).where(AssetNode.id == asset_id, AssetNode.tenant_id == user.tenant_id, Drawer.tenant_id == user.tenant_id, Drawer.status == 'active', AssetNode.is_deleted.is_(False), access))).one_or_none()
    if not row:
        raise HTTPException(403, '文件不存在或当前无权访问')
    node, drawer = row
    acc = await resolve_asset_access(db, user, drawer, node)
    if principal and principal.agent_token and (acc.via_audit_ticket or drawer.ai_privacy_mode == 'disabled'):
        raise HTTPException(403, '该文件不允许助手访问')
    return (node, drawer, acc)


async def version_target(db, principal, asset_id, *, published_only=False, lock=True):
    acl = await compute_user_acl_filters(db, principal.user, allowed_drawer_ids=principal.tool_drawer_ids, agent=bool(principal.agent_token))
    stmt = select(AssetNode).where(AssetNode.tenant_id == principal.tenant_id, AssetNode.id == asset_id, AssetNode.is_deleted.is_(False), collection_acl_clause(AssetNode, acl))
    if published_only:
        stmt = stmt.where(AssetNode.publish_status == 'published')
    node = await db.scalar((stmt.with_for_update() if lock else stmt).execution_options(populate_existing=True))
    if not node:
        raise HTTPException(404, '文件不存在或当前无权访问')
    drawer = acl[node.drawer_id].drawer
    acc = await resolve_asset_access(db, principal.user, drawer, node)
    if not acc.allows('preview') or (principal.agent_token and (acc.via_audit_ticket or drawer.ai_privacy_mode == 'disabled')):
        raise HTTPException(403, '无权读取该文件')
    if lock and not _can_edit_asset(acc, node, principal.user.id):
        raise HTTPException(403, '无权更新此文件版本')
    return (node, drawer, acc)


@router.post('/assets/{asset_id}/versions/{version_num}/rollback', response_model=AssetOut)
async def rollback_asset_version(asset_id: uuid.UUID, version_num: int, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    node, drawer, acc = await version_target(db, principal, asset_id)
    old = await db.scalar(select(AssetVersion).where(AssetVersion.tenant_id == principal.tenant_id, AssetVersion.asset_id == node.id, AssetVersion.version_num == version_num))
    if old is None or version_num >= node.current_version_num:
        raise HTTPException(422, '请选择历史版本')
    version = await append_version(db, principal, node, drawer, acc, await read_object_bytes(old.minio_object_key), node.mime_type, f'回滚至 v{version_num}', action='asset.rollback')
    return await _serialize_asset(db, node, version, acc.allows('download'), viewer_user_id=None if principal.agent_token else principal.user.id)


async def append_version(db, principal, node, drawer, acc, raw_bytes, mime_type, commit_message, *, action='asset.new_version'):
    ag_grant = await require_agent_delegation(db, principal, scope_key=_write_scope(drawer), action=action, target_type='asset', drawer_id=drawer.id, target_id=node.id)
    size_bytes = len(raw_bytes)
    await consume_quota(db, quota_pool_id=drawer.quota_pool_id, size_bytes=size_bytes)
    sha256, object_key, thumb_key = await store_asset_blob(raw_bytes, mime_type)
    prev_ver = await _current_version(db, node, tenant_id=principal.tenant_id)
    diff_summary, diff_patch = _compute_text_diff(await read_object_bytes(prev_ver.minio_object_key) if prev_ver else None, raw_bytes, mime_type)
    new_ver_num = node.current_version_num + 1
    new_ver = AssetVersion(asset_id=node.id, version_num=new_ver_num, parent_version_id=prev_ver.id if prev_ver else None, blob_sha256=sha256, minio_object_key=object_key, thumbnail_object_key=thumb_key, size_bytes=size_bytes, editor_user_id=principal.user.id, via_agent_id=principal.agent_token.id if principal.agent_token else None, commit_message=commit_message, diff_summary=diff_summary, diff_patch=diff_patch)
    db.add(new_ver)
    await db.flush()
    node.current_version_id, node.current_version_num, node.mime_type = new_ver.id, new_ver_num, mime_type
    if drawer.publish_policy == 'pre_audit' or node.publish_status != 'published':
        node.publish_status = 'pending_stage1'
    meta = dict(node.extracted_metadata_json or {})
    for k in ('review', 'review_assessment', 'pending_notified_version', 'published_notified_version', 'vision_description', 'ocr_text', 'text_summary'):
        meta.pop(k, None)
    node.extracted_metadata_json = meta
    await db.execute(delete(DocumentChunk).where(DocumentChunk.tenant_id == node.tenant_id, DocumentChunk.drawer_id == node.drawer_id, DocumentChunk.asset_id == node.id))
    await _audit_asset(db, principal, action, node, drawer_id=drawer.id, grant=ag_grant, detail_json={'version_num': new_ver_num, 'commit_message': commit_message, 'diff_summary': diff_summary, 'publish_status': node.publish_status})
    await db.commit()
    await _notify_downstream(db, node, 'new_version', principal.user)
    await enqueue_ingest_job(node.id, new_ver.id)
    return new_ver


@router.delete('/assets/{asset_id}')
async def delete_asset_draft(asset_id: uuid.UUID, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    node = (await db.execute(select(AssetNode).where(AssetNode.id == asset_id, AssetNode.is_deleted.is_(False)).with_for_update())).scalar_one_or_none()
    if node is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='文件不存在')
    drawer = (await db.execute(select(Drawer).where(Drawer.id == node.drawer_id))).scalar_one()
    drawer_acc, asset_acc = await resolve_drawer_access(db, principal.user, drawer), await resolve_asset_access(db, principal.user, drawer, node)
    can_delete_own = node.created_by == principal.user.id and node.publish_status in ('pending_stage1', 'rejected', 'retracted') and asset_acc.has_access
    if not (drawer.owner_user_id == principal.user.id or (principal.user.global_role == 'super_admin' and drawer_acc.has_access) or can_delete_own):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='仅上传人可删除未通过/待初审草稿，或由总监管/抽屉主删除（总监管访问私有抽屉需有效审计穿透票据）')
    ag_grant = await require_agent_delegation(db, principal, scope_key='file:delete', action='asset.delete', target_type='asset', drawer_id=drawer.id, target_id=node.id)
    total_bytes = sum(int(v.size_bytes or 0) for v in (await db.execute(select(AssetVersion).where(AssetVersion.asset_id == node.id))).scalars().all())
    node.is_deleted = True
    await db.execute(delete(DocumentChunk).where(DocumentChunk.tenant_id == node.tenant_id, DocumentChunk.asset_id == node.id))
    if total_bytes > 0:
        await release_quota(db, quota_pool_id=drawer.quota_pool_id, size_bytes=total_bytes)
    await _audit_asset(db, principal, 'asset.delete_draft', node, drawer_id=drawer.id, grant=ag_grant, detail_json={'title': node.title, 'publish_status': node.publish_status, 'released_bytes': total_bytes})
    await db.commit()
    await _notify_downstream(db, node, 'deleted', principal.user)
    return {'status': 'deleted', 'asset_id': str(node.id), 'released_bytes': total_bytes}


async def _serve_signed_asset(db: AsyncSession, *, asset_id: uuid.UUID, uid: uuid.UUID, exp: int, sig: str, kind: str) -> Response:
    if not verify_signed_asset_token(asset_id, uid, kind, exp, sig):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='链接无效或已过期，请在飞书重新回复 3 获取')
    user = (await db.execute(select(User).where(User.id == uid, User.status == 'active'))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='访问主体无效')
    node, drawer, acc = await readable_asset(db, user, asset_id)
    if not acc.allows('download' if kind == 'download' else 'preview'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='您的角色仅支持在线预览，禁止下载原文件' if kind == 'download' else '无权预览该文件')
    version = await _current_version(db, node)
    if kind == 'thumbnail':
        if not version.thumbnail_object_key:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='无可用缩略图')
        return Response(content=await read_object_bytes(version.thumbnail_object_key), media_type='image/webp', headers={'Cache-Control': 'no-store'})
    data = await read_object_bytes(version.minio_object_key)
    await record_audit(db, action='asset.signed_download' if kind == 'download' else 'asset.signed_preview', target_type='asset', actor_user_id=user.id, auth_mode=AuthMode.SIGNED_LINK.value, target_id=node.id, drawer_id=drawer.id, origin_id=node.origin_id, detail_json={'title': node.title})
    await db.commit()
    disposition = 'attachment' if kind == 'download' else 'inline'
    return Response(content=data, media_type=node.mime_type, headers={'Content-Disposition': f"{disposition}; filename*=UTF-8''{quote(node.title)}", 'Cache-Control': 'no-store'})


@router.get('/assets/{asset_id}/signed-preview')
async def get_signed_asset_preview(asset_id: uuid.UUID, uid: uuid.UUID = Query(...), exp: int = Query(...), sig: str = Query(...), db: AsyncSession = Depends(get_db)):
    return await _serve_signed_asset(db, asset_id=asset_id, uid=uid, exp=exp, sig=sig, kind='preview')


@router.get('/assets/{asset_id}/signed-thumbnail')
async def get_signed_asset_thumbnail(asset_id: uuid.UUID, uid: uuid.UUID = Query(...), exp: int = Query(...), sig: str = Query(...), db: AsyncSession = Depends(get_db)):
    return await _serve_signed_asset(db, asset_id=asset_id, uid=uid, exp=exp, sig=sig, kind='thumbnail')


@router.get('/assets/{asset_id}/signed-download')
async def get_signed_asset_download(asset_id: uuid.UUID, uid: uuid.UUID = Query(...), exp: int = Query(...), sig: str = Query(...), db: AsyncSession = Depends(get_db)):
    return await _serve_signed_asset(db, asset_id=asset_id, uid=uid, exp=exp, sig=sig, kind='download')


@router.patch('/assets/{asset_id}', response_model=AssetOut)
async def update_asset_metadata(asset_id: uuid.UUID, body: AssetUpdateRequest, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    """Manually adjust an asset's sub-collection classification, tags, or title while keeping DocumentChunk ACL synced."""
    node = (await db.execute(select(AssetNode).where(AssetNode.id == asset_id, AssetNode.is_deleted.is_(False)))).scalar_one_or_none()
    if node is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='文件不存在')
    drawer = (await db.execute(select(Drawer).where(Drawer.id == node.drawer_id))).scalar_one()
    acc = await resolve_asset_access(db, principal.user, drawer, node)
    if not _can_edit_asset(acc, node, principal.user.id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权调整该文件分类或标签')
    ag_grant = await require_agent_delegation(db, principal, scope_key=_write_scope(drawer), action='asset.reclassify', target_type='asset', drawer_id=drawer.id, target_id=node.id)
    fields = body.model_fields_set
    if 'collection_id' in fields:
        new_col_name = None
        if body.collection_id is not None:
            col = (await db.execute(select(Collection).where(Collection.id == body.collection_id, Collection.drawer_id == drawer.id))).scalar_one_or_none()
            if col is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='目标子分类不存在')
            if not (await resolve_collection_access(db, principal.user, drawer, col.id)).allows('upload'):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权将文件归入该子分类')
            new_col_name = col.name
        node.collection_id = body.collection_id
        for ch in (await db.execute(select(DocumentChunk).where(DocumentChunk.asset_id == node.id))).scalars().all():
            ch.collection_id = body.collection_id
        meta = dict(node.extracted_metadata_json or {})
        meta['classification'] = {'mode': 'manual', 'collection_id': str(body.collection_id) if body.collection_id else None, 'collection_name': new_col_name, 'reason': f'人工调整分类至【{new_col_name}】' if new_col_name else '人工取消子分类归属'}
        node.extracted_metadata_json = meta
    if 'tags_json' in fields and body.tags_json is not None:
        node.tags_json = list(dict.fromkeys([t.strip() for t in body.tags_json if t.strip()]))[:12]
    if 'title' in fields and body.title and body.title.strip():
        node.title = body.title.strip()[:255]
    await _audit_asset(db, principal, 'asset.reclassify', node, drawer_id=drawer.id, grant=ag_grant, detail_json=body.model_dump(exclude_unset=True, mode='json'))
    related_users = await resolve_related_recipients(db, drawer=drawer, actor_user_id=principal.user.id, asset=node, exclude_actor=True)
    if related_users:
        await publish_event(db, event_type='asset.updated', summary=f'【{principal.user.display_name}】更新了抽屉【{drawer.name}】中《{node.title}》的分类/标签信息。', recipient_user_ids=related_users, drawer_id=drawer.id, context={'asset_id': str(node.id), 'origin_id': str(node.origin_id)})
    await db.commit()
    return await _serialize_asset(db, node, await _current_version(db, node), acc.allows('download'), viewer_user_id=None if principal.agent_token else principal.user.id)


@router.post('/assets/{asset_id}/move', response_model=AssetOut)
async def move_asset(asset_id: uuid.UUID, body: AssetMoveRequest, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    source_acl = await compute_user_acl_filters(db, principal.user, agent=bool(principal.agent_token), allowed_drawer_ids=principal.tool_drawer_ids if principal.mount_id else None)
    if not source_acl:
        raise HTTPException(status_code=404, detail='文件不存在')
    node = (await db.execute(select(AssetNode).where(AssetNode.tenant_id == principal.tenant_id, AssetNode.id == asset_id, AssetNode.drawer_id.in_(set(source_acl)), AssetNode.is_deleted.is_(False), collection_acl_clause(AssetNode, source_acl)).with_for_update())).scalar_one_or_none()
    if node is None:
        raise HTTPException(status_code=404, detail='文件不存在')
    if node.drawer_id != body.expected_source_drawer_id:
        raise HTTPException(status_code=409, detail='文件已移动，请刷新后重试')
    if node.publish_status in ('pending_stage1', 'pending_stage2'):
        raise HTTPException(status_code=409, detail='待审核文件不能移动')
    source = await db.scalar(select(Drawer).where(Drawer.tenant_id == principal.tenant_id, Drawer.id == node.drawer_id, Drawer.status == 'active'))
    target = await db.scalar(select(Drawer).where(Drawer.tenant_id == principal.tenant_id, Drawer.id == body.target_drawer_id, Drawer.status == 'active'))
    if source is None or target is None:
        raise HTTPException(status_code=404, detail='源或目标抽屉不存在')
    source_acc = await resolve_asset_access(db, principal.user, source, node)
    if not _can_edit_asset(source_acc, node, principal.user.id):
        raise HTTPException(status_code=403, detail='无权移动此文件')
    target_acc = await resolve_collection_access(db, principal.user, target, body.target_collection_id)
    if not target_acc.allows('upload'):
        raise HTTPException(status_code=403, detail='无权写入目标抽屉或分类')
    source_grant = await require_agent_delegation(db, principal, scope_key=_write_scope(source), action='asset.move', target_type='asset', drawer_id=source.id, target_id=node.id)
    grant = await require_agent_delegation(db, principal, scope_key=_write_scope(target), action='asset.move', target_type='asset', drawer_id=target.id, target_id=node.id)
    if body.target_collection_id is not None and await db.scalar(select(Collection).where(Collection.tenant_id == principal.tenant_id, Collection.id == body.target_collection_id, Collection.drawer_id == target.id)) is None:
        raise HTTPException(status_code=404, detail='目标子分类不存在')
    if source.id == target.id and node.collection_id == body.target_collection_id:
        ver = await _current_version(db, node)
        return await _serialize_asset(db, node, ver, source_acc.allows('download'), viewer_user_id=None if principal.agent_token else principal.user.id)
    versions = (await db.scalars(select(AssetVersion).where(AssetVersion.tenant_id == principal.tenant_id, AssetVersion.asset_id == node.id).order_by(AssetVersion.version_num))).all()
    version = next((i for i in versions if i.id == node.current_version_id), None)
    if version is None:
        raise HTTPException(status_code=409, detail='文件版本不存在')
    if source.id != target.id:
        target_acl = await compute_user_acl_filters(db, principal.user, target_drawer_id=target.id, agent=bool(principal.agent_token))
        if await db.scalar(select(AssetNode.id).join(AssetVersion, AssetNode.current_version_id == AssetVersion.id).where(AssetNode.tenant_id == principal.tenant_id, AssetNode.drawer_id == target.id, collection_acl_clause(AssetNode, target_acl), AssetNode.is_deleted.is_(False), AssetNode.publish_status == 'published', AssetVersion.blob_sha256 == version.blob_sha256).limit(1)):
            raise HTTPException(409, '目标抽屉已有相同内容，请先核对并合并版本')
    moved_bytes = sum(int(i.size_bytes) for i in versions)
    if source.quota_pool_id != target.quota_pool_id:
        from app.services.quota_service import transfer_quota
        await transfer_quota(db, source_pool_id=source.quota_pool_id, target_pool_id=target.quota_pool_id, size_bytes=moved_bytes)
    old_drawer_id = node.drawer_id
    node.drawer_id, node.collection_id = target.id, body.target_collection_id
    if source.id != target.id:
        moved_meta = dict(node.extracted_metadata_json or {})
        moved_meta.pop('pending_notified_version', None)
        moved_meta.pop('published_notified_version', None)
        node.extracted_metadata_json = moved_meta
    chunks = (DocumentChunk.tenant_id == node.tenant_id, DocumentChunk.asset_id == node.id)
    if target.publish_policy == 'pre_audit':
        node.publish_status = 'pending_stage1'
        await db.execute(delete(DocumentChunk).where(*chunks))
    else:
        node.publish_status = 'published'
        await db.execute(delete(DocumentChunk).where(*chunks, DocumentChunk.asset_version_id.is_distinct_from(version.id)))
        await db.execute(update(DocumentChunk).where(*chunks, DocumentChunk.asset_version_id == version.id).values(drawer_id=target.id, collection_id=node.collection_id))
    await db.execute(delete(AssetShare).where(AssetShare.tenant_id == node.tenant_id, AssetShare.asset_id == node.id))
    await _audit_asset(db, principal, 'asset.move', node, drawer_id=target.id, grant=grant, detail_json={'source_grant_id': str(source_grant.id) if source_grant else None, 'from_drawer_id': str(old_drawer_id), 'to_drawer_id': str(target.id), 'collection_id': str(body.target_collection_id) if body.target_collection_id else None, 'publish_status': node.publish_status, 'version_count': len(versions), 'moved_bytes': moved_bytes})
    await db.commit()
    try:
        await enqueue_ingest_job(node.id, version.id)
    except Exception:
        logger.exception('移动已提交，后续处理入队失败 asset=%s', node.id)
    return await _serialize_asset(db, node, version, target_acc.allows('download'), viewer_user_id=None if principal.agent_token else principal.user.id)


@router.get('/assets/{asset_id}/content')
async def get_asset_content(asset_id: uuid.UUID, download: bool = Query(default=False), principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    node, drawer, acc = await readable_asset(db, principal.user, asset_id, principal)
    if not acc.allows('preview'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权访问此文件')
    if download and not acc.allows('download'):
        await record_audit(db, action='asset.download', target_type='asset', actor_user_id=principal.user.id, target_id=node.id, drawer_id=drawer.id, origin_id=node.origin_id, result='denied_rbac', ip_address=principal.ip_address)
        await db.commit()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='您的角色仅支持在线预览，禁止下载原文件')
    ag_grant = await require_agent_delegation(db, principal, scope_key='file:download_url' if download else 'file:read', action='asset.download' if download else 'asset.preview', target_type='asset', drawer_id=drawer.id, target_id=node.id)
    content = await read_object_bytes((await _current_version(db, node)).minio_object_key)
    await _audit_asset(db, principal, 'asset.download' if download else 'asset.preview', node, drawer_id=drawer.id, grant=ag_grant)
    await db.commit()
    tags = node.tags_json or []
    headers = {'Content-Disposition': f"{'attachment' if download else 'inline'}; filename*=UTF-8''{quote(node.title)}"}
    if 'visual-qa:pass' in tags:
        headers['X-Visual-Qa'] = 'pass'
    elif 'visual-qa:warn' in tags:
        headers['X-Visual-Qa'] = 'warn'
    return Response(content=content, media_type=node.mime_type, headers=headers)


@router.get('/assets/{asset_id}/thumbnail')
async def get_asset_thumbnail(asset_id: uuid.UUID, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    node, drawer, acc = await readable_asset(db, principal.user, asset_id, principal)
    if not acc.allows('preview'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权查看缩略图')
    ag_grant = await require_agent_delegation(db, principal, scope_key='file:read', action='asset.thumbnail', target_type='asset', drawer_id=drawer.id, target_id=node.id)
    version = await _current_version(db, node)
    if not version.thumbnail_object_key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='无可用缩略图')
    thumb = await read_object_bytes(version.thumbnail_object_key)
    await _audit_asset(db, principal, 'asset.thumbnail', node, drawer_id=drawer.id, grant=ag_grant)
    await db.commit()
    return Response(content=thumb, media_type='image/webp')


@router.post('/assets/{asset_id}/shares', status_code=status.HTTP_201_CREATED)
async def share_single_asset(asset_id: uuid.UUID, body: AssetShareCreate, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    node = (await db.execute(select(AssetNode).where(AssetNode.id == asset_id, AssetNode.is_deleted.is_(False)))).scalar_one_or_none()
    if node is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='文件不存在')
    drawer = (await db.execute(select(Drawer).where(Drawer.id == node.drawer_id))).scalar_one()
    acc = await resolve_asset_access(db, principal.user, drawer, node)
    if not acc.allows('invite_member') and node.created_by != principal.user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权对外分享该文件')
    ag_grant = await require_agent_delegation(db, principal, scope_key='file:share', action='asset.share', target_type='asset', drawer_id=drawer.id, target_id=node.id)
    target_user = await db.scalar(select(User).where(User.tenant_id == node.tenant_id, User.id == body.target_user_id, User.status == 'active'))
    if target_user is None or target_user.id == principal.user.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='分享目标必须为同租户的其他有效成员')
    expires_at = datetime.now(timezone.utc) + timedelta(days=body.expires_days) if body.expires_days else None
    existing = (await db.execute(select(AssetShare).where(AssetShare.asset_id == asset_id, AssetShare.target_user_id == body.target_user_id, AssetShare.relay_id.is_(None)))).scalar_one_or_none()
    if existing:
        existing.allow_download, existing.expires_at = body.allow_download, expires_at
    else:
        db.add(AssetShare(asset_id=asset_id, target_user_id=body.target_user_id, allow_download=body.allow_download, expires_at=expires_at, shared_by=principal.user.id))
    await _audit_asset(db, principal, 'asset.share_single', node, drawer_id=drawer.id, grant=ag_grant, detail_json={'target_user_id': str(body.target_user_id), 'allow_download': body.allow_download})
    await db.commit()
    return {'status': 'shared'}


@router.delete('/assets/{asset_id}/shares/{share_id}')
async def revoke_asset_share(asset_id: uuid.UUID, share_id: uuid.UUID, principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    share = (await db.execute(select(AssetShare).where(AssetShare.id == share_id, AssetShare.asset_id == asset_id, AssetShare.relay_id.is_(None)))).scalar_one_or_none()
    if share is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='分享记录不存在')
    node = (await db.execute(select(AssetNode).where(AssetNode.id == asset_id, AssetNode.is_deleted.is_(False)))).scalar_one_or_none()
    if node is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='文件不存在')
    drawer = (await db.execute(select(Drawer).where(Drawer.id == node.drawer_id))).scalar_one()
    acc = await resolve_asset_access(db, principal.user, drawer, node)
    if not (share.shared_by == principal.user.id or node.created_by == principal.user.id or acc.allows('invite_member') or principal.user.global_role == 'super_admin'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权撤回该单文件分享')
    target_uid = share.target_user_id
    await db.delete(share)
    await _audit_asset(db, principal, 'asset.share_revoked', node, drawer_id=drawer.id, detail_json={'share_id': str(share_id), 'target_user_id': str(target_uid)})
    await db.commit()
    return {'status': 'revoked', 'share_id': str(share_id), 'asset_id': str(node.id)}


@router.get('/assets/shared-with-me', response_model=list[AssetOut])
async def list_shared_with_me(principal: AuthPrincipal = Depends(require_web_session), db: AsyncSession = Depends(get_db)):
    now, tid = datetime.now(timezone.utc), principal.user.tenant_id
    shares = (await db.execute(select(AssetShare).where(AssetShare.tenant_id == tid, AssetShare.target_user_id == principal.user.id, AssetShare.expires_at.is_(None) | (AssetShare.expires_at > now)))).scalars().all()
    out: list[AssetOut] = []
    seen: set[uuid.UUID] = set()
    for sh in shares:
        if sh.asset_id in seen:
            continue
        seen.add(sh.asset_id)
        node = (await db.execute(select(AssetNode).where(AssetNode.tenant_id == tid, AssetNode.id == sh.asset_id, AssetNode.is_deleted.is_(False)))).scalar_one_or_none()
        drawer = await db.scalar(select(Drawer).where(Drawer.tenant_id == tid, Drawer.id == node.drawer_id, Drawer.status == 'active')) if node else None
        if node is None or drawer is None:
            continue
        acc = await resolve_asset_access(db, principal.user, drawer, node)
        ver = (await db.execute(select(AssetVersion).where(AssetVersion.id == node.current_version_id))).scalar_one_or_none() if acc.allows('view_meta') else None
        if ver is not None:
            out.append(await _serialize_asset(db, node, ver, acc.allows('download'), viewer_user_id=None if principal.agent_token else principal.user.id))
    return out


def _build_inherited_metadata(src_meta: dict | None, *, target_collection_id: uuid.UUID | None, target_col_name: str | None, source_drawer_name: str) -> dict:
    """Inherit AI vision/OCR/compression metadata without re-running VLM on identical content."""
    inherited = {k: src_meta[k] for k in ('vision_description', 'ocr_text', 'dimensions', 'image_format', 'vision_compression') if src_meta and k in src_meta}
    if inherited:
        inherited['inherited_ai_cache'] = True
    inherited['classification'] = {'mode': 'inherited', 'collection_id': str(target_collection_id) if target_collection_id else None, 'collection_name': target_col_name, 'reason': f'流转自【{source_drawer_name}】并零成本复用已有提取缓存'}
    return inherited


async def _find_promote_target_match(db: AsyncSession, *, tenant_id: uuid.UUID, src_node: AssetNode, src_ver: AssetVersion, target_drawer_id: uuid.UUID, viewer_user: User, allowed_drawer_ids: set[uuid.UUID] | None = None, agent: bool = False) -> dict:
    """Find duplicate candidates in SQL after applying the viewer's drawer and collection ACL."""
    acl = await compute_user_acl_filters(db, viewer_user, target_drawer_id=target_drawer_id, allowed_drawer_ids=allowed_drawer_ids, agent=agent)
    visible_status = (AssetNode.publish_status == 'published') if agent else or_(AssetNode.publish_status == 'published', AssetNode.created_by == viewer_user.id)
    visible_target = (AssetNode.tenant_id == tenant_id, AssetNode.drawer_id == target_drawer_id, collection_acl_clause(AssetNode, acl), AssetNode.is_deleted.is_(False), visible_status)
    for kind, pred in (('origin', AssetNode.origin_id == src_node.origin_id), ('title', AssetNode.title == src_node.title)):
        hit = (await db.execute(select(AssetNode).where(*visible_target, pred).order_by(AssetNode.updated_at.desc()).limit(1))).scalar_one_or_none()
        if hit is not None:
            tgt_ver = (await db.execute(select(AssetVersion).where(AssetVersion.tenant_id == tenant_id, AssetVersion.asset_id == hit.id, AssetVersion.id == hit.current_version_id))).scalar_one_or_none()
            col = (await db.execute(select(Collection).where(Collection.tenant_id == tenant_id, Collection.id == hit.collection_id))).scalar_one_or_none() if hit.collection_id else None
            same_content = bool(tgt_ver and tgt_ver.blob_sha256 == src_ver.blob_sha256)
            st = ('identical_exists' if same_content else 'origin_upgradeable') if kind == 'origin' else 'title_conflict'
            return {'status': st, 'node': hit, 'version': tgt_ver, 'collection_name': col.name if col else None, 'same_content': same_content}
    return {'status': 'clear', 'node': None, 'version': None, 'collection_name': None, 'same_content': False}


async def _prepare_promote(db: AsyncSession, principal: AuthPrincipal, asset_id: uuid.UUID, target_drawer_id: uuid.UUID, target_collection_id: uuid.UUID | None, *, action: str, lock_target: bool = False):
    src_node, src_drawer, src_acc = await readable_asset(db, principal.user, asset_id, principal)
    if not src_acc.allows('download'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权流转此文件' if not lock_target else '无权将此文件流转复制至其他抽屉')
    src_read = await require_agent_delegation(db, principal, scope_key='file:read', action=action, target_type='asset', drawer_id=src_drawer.id, target_id=src_node.id)
    src_dl = await require_agent_delegation(db, principal, scope_key='file:download_url', action=action, target_type='asset', drawer_id=src_drawer.id, target_id=src_node.id)
    tgt_drawer = await _get_drawer(db, target_drawer_id, tenant_id=principal.tenant_id, lock=lock_target) if lock_target else (await db.execute(select(Drawer).where(Drawer.tenant_id == principal.tenant_id, Drawer.id == target_drawer_id, Drawer.status == 'active'))).scalar_one_or_none()
    if tgt_drawer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='目标抽屉不存在')
    tgt_acc = await resolve_collection_access(db, principal.user, tgt_drawer, target_collection_id)
    if not tgt_acc.allows('upload'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权向目标抽屉投递文件')
    tgt_read = await require_agent_delegation(db, principal, scope_key='file:read', action=action, target_type='asset', drawer_id=tgt_drawer.id, target_id=src_node.id)
    tgt_write = await require_agent_delegation(db, principal, scope_key=_write_scope(tgt_drawer), action=action, target_type='asset', drawer_id=tgt_drawer.id, target_id=src_node.id)
    src_ver = await _current_version(db, src_node, tenant_id=principal.tenant_id)
    allowlist = principal.tool_drawer_ids if principal.mount_id else None
    g_allow = delegation_drawers(tgt_read)
    if g_allow is not None:
        allowlist = g_allow if allowlist is None else allowlist & g_allow
    match = await _find_promote_target_match(db, tenant_id=principal.tenant_id, src_node=src_node, src_ver=src_ver, target_drawer_id=tgt_drawer.id, viewer_user=principal.user, allowed_drawer_ids=allowlist, agent=bool(principal.agent_token))
    return (src_node, src_drawer, src_ver, tgt_drawer, tgt_acc, match, src_read, src_dl, tgt_read, tgt_write)


@router.get('/assets/{asset_id}/promote-check')
async def check_promote_conflict(asset_id: uuid.UUID, target_drawer_id: uuid.UUID = Query(...), principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    """Pre-flight check before cross-drawer promotion so UI can warn duplicates or offer same-origin upgrade."""
    _, _, _, _, _, match, *_ = await _prepare_promote(db, principal, asset_id, target_drawer_id, None, action='asset.promote_check')
    existing: AssetNode | None = match['node']
    return {'status': match['status'], 'same_content': match['same_content'], 'existing_asset_id': str(existing.id) if existing else None, 'existing_title': existing.title if existing else None, 'existing_collection_id': str(existing.collection_id) if existing and existing.collection_id else None, 'existing_collection_name': match['collection_name'], 'existing_version_num': existing.current_version_num if existing else None}


@router.post('/assets/{asset_id}/promote', response_model=AssetOut, status_code=status.HTTP_201_CREATED)
async def promote_asset_branch(asset_id: uuid.UUID, body: AssetPromoteRequest, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    """Git PR-style duplicate-safe branch promotion: blocks identical duplicates, upgrades same-origin changes, inherits AI cache."""
    src_node, src_drawer, src_ver, tgt_drawer, tgt_acc, match, src_read, src_dl, tgt_read, ag_grant = await _prepare_promote(db, principal, asset_id, body.target_drawer_id, body.target_collection_id, action='asset.promote', lock_target=True)
    tgt_col_name = None
    if body.target_collection_id:
        tgt_col = (await db.execute(select(Collection).where(Collection.tenant_id == principal.tenant_id, Collection.id == body.target_collection_id, Collection.drawer_id == tgt_drawer.id))).scalar_one_or_none()
        if tgt_col is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='目标子分类不存在')
        tgt_col_name = tgt_col.name
    pub_status = 'pending_stage1' if tgt_drawer.publish_policy == 'pre_audit' else 'published'
    inherited_meta = _build_inherited_metadata(src_node.extracted_metadata_json, target_collection_id=body.target_collection_id, target_col_name=tgt_col_name, source_drawer_name=src_drawer.name)
    viewer = None if principal.agent_token else principal.user.id
    if match['status'] == 'identical_exists':
        existing_node: AssetNode = match['node']
        if body.conflict_strategy == 'reclassify_if_identical' and body.target_collection_id != existing_node.collection_id:
            if not _can_edit_asset(await resolve_asset_access(db, principal.user, tgt_drawer, existing_node), existing_node, principal.user.id):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权调整目标文件分类')
            existing_node.collection_id = body.target_collection_id
            for ch in (await db.execute(select(DocumentChunk).where(DocumentChunk.asset_id == existing_node.id))).scalars().all():
                ch.collection_id = body.target_collection_id
            meta = dict(existing_node.extracted_metadata_json or {})
            meta['classification'] = {'mode': 'manual', 'collection_id': str(body.target_collection_id) if body.target_collection_id else None, 'collection_name': tgt_col_name, 'reason': f"同内容重复投递已自动转为调整分类至【{tgt_col_name or '未分类'}】"}
            existing_node.extracted_metadata_json = meta
            await _audit_asset(db, principal, 'asset.reclassify_on_promote', existing_node, drawer_id=tgt_drawer.id, grant=ag_grant, detail_json={'target_collection_id': str(body.target_collection_id) if body.target_collection_id else None, 'source_read_grant_id': str(src_read.id) if src_read else None, 'source_download_grant_id': str(src_dl.id) if src_dl else None, 'target_read_grant_id': str(tgt_read.id) if tgt_read else None})
            await db.commit()
            return await _serialize_asset(db, existing_node, match['version'], tgt_acc.allows('download'), viewer_user_id=viewer)
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"目标抽屉【{tgt_drawer.name}】已存在相同内容的文件《{existing_node.title}》v{existing_node.current_version_num}（位于【{match['collection_name'] or '未分类'}】），已拦截重复投递。")
    if match['status'] == 'title_conflict' and body.conflict_strategy == 'smart':
        existing_node = match['node']
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f'目标抽屉【{tgt_drawer.name}】已存在同名文件《{existing_node.title}》v{existing_node.current_version_num}，请选择“合并为新版”或“保留独立副本”。')
    via_agent = principal.agent_token.id if principal.agent_token else None
    if match['status'] == 'origin_upgradeable' or (match['status'] == 'title_conflict' and body.conflict_strategy == 'merge_version'):
        target_node: AssetNode = match['node']
        prev_ver: AssetVersion | None = match['version']
        if not _can_edit_asset(await resolve_asset_access(db, principal.user, tgt_drawer, target_node), target_node, principal.user.id):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权合并为目标文件的新版本')
        await consume_quota(db, quota_pool_id=tgt_drawer.quota_pool_id, size_bytes=src_ver.size_bytes)
        diff_summary, diff_patch = _compute_text_diff(await read_object_bytes(prev_ver.minio_object_key) if prev_ver else None, await read_object_bytes(src_ver.minio_object_key), src_node.mime_type)
        new_ver_num = target_node.current_version_num + 1
        out_ver = AssetVersion(asset_id=target_node.id, version_num=new_ver_num, parent_version_id=prev_ver.id if prev_ver else None, blob_sha256=src_ver.blob_sha256, minio_object_key=src_ver.minio_object_key, thumbnail_object_key=src_ver.thumbnail_object_key, size_bytes=src_ver.size_bytes, editor_user_id=principal.user.id, via_agent_id=via_agent, commit_message=body.commit_message, diff_summary=f'同源推送升版（来自【{src_drawer.name}】v{src_ver.version_num}）：{diff_summary}', diff_patch=diff_patch)
        db.add(out_ver)
        await db.flush()
        target_node.current_version_id, target_node.current_version_num = out_ver.id, new_ver_num
        if body.target_collection_id is not None:
            target_node.collection_id = body.target_collection_id
        target_node.tags_json = list(dict.fromkeys([*(target_node.tags_json or []), *(src_node.tags_json or [])]))[:12]
        target_node.extracted_metadata_json, target_node.publish_status = inherited_meta, pub_status
        audit_action, audit_detail = 'asset.promote_upgrade', {'new_version_num': new_ver_num, 'source_asset_id': str(src_node.id)}
        event_summary, event_ctx = f'【{principal.user.display_name}】将《{target_node.title}》合并升版至 v{new_ver_num}（抽屉【{tgt_drawer.name}】）。', {'asset_id': str(target_node.id), 'version_num': new_ver_num, 'publish_status': pub_status}
    else:
        await consume_quota(db, quota_pool_id=tgt_drawer.quota_pool_id, size_bytes=src_ver.size_bytes)
        final_title = src_node.title
        if match['status'] == 'title_conflict' and body.conflict_strategy == 'keep_both':
            p = PurePosixPath(src_node.title)
            final_title = f'{p.stem}_来自{src_drawer.name}{p.suffix}'[:255]
        target_node = AssetNode(drawer_id=tgt_drawer.id, collection_id=body.target_collection_id, origin_id=src_node.origin_id, parent_asset_id=src_node.id, derivation_type='promoted_to_public' if tgt_drawer.drawer_type in ('company_public', 'department') else 'shared_copy', title=final_title, mime_type=src_node.mime_type, current_version_num=1, tags_json=list(src_node.tags_json or []), extracted_metadata_json=inherited_meta, publish_status=pub_status, created_by=principal.user.id)
        db.add(target_node)
        await db.flush()
        out_ver = AssetVersion(asset_id=target_node.id, version_num=1, parent_version_id=src_ver.id, blob_sha256=src_ver.blob_sha256, minio_object_key=src_ver.minio_object_key, thumbnail_object_key=src_ver.thumbnail_object_key, size_bytes=src_ver.size_bytes, editor_user_id=principal.user.id, via_agent_id=via_agent, commit_message=body.commit_message, diff_summary=f'分支流转自抽屉【{src_drawer.name}】v{src_ver.version_num}')
        db.add(out_ver)
        await db.flush()
        target_node.current_version_id = out_ver.id
        audit_action, audit_detail = 'asset.promote_branch', {'source_asset_id': str(src_node.id), 'source_drawer_id': str(src_drawer.id), 'publish_status': pub_status}
        event_summary, event_ctx = f'【{principal.user.display_name}】将文件《{target_node.title}》跨抽屉投递至【{tgt_drawer.name}】（{pub_status}）。', {'asset_id': str(target_node.id), 'source_asset_id': str(src_node.id), 'publish_status': pub_status}
    db.add(PromotionRequest(source_asset_id=src_node.id, source_version_num=src_ver.version_num, target_drawer_id=tgt_drawer.id, target_collection_id=target_node.collection_id, target_existing_asset_id=target_node.id, submitted_by=principal.user.id, via_agent_id=via_agent, status='approved' if pub_status == 'published' else 'pending_stage1', review_note=body.commit_message))
    await _audit_asset(db, principal, audit_action, target_node, drawer_id=tgt_drawer.id, grant=ag_grant, detail_json=audit_detail)
    related_users = await resolve_related_recipients(db, drawer=tgt_drawer, actor_user_id=principal.user.id, asset=target_node, extra_user_ids=[src_node.created_by], exclude_actor=True)
    if related_users:
        await publish_event(db, event_type='asset.promoted', summary=event_summary, recipient_user_ids=related_users, drawer_id=tgt_drawer.id, context=event_ctx, urgency='high' if pub_status != 'published' else 'normal')
    await db.commit()
    await enqueue_ingest_job(target_node.id, out_ver.id)
    return await _serialize_asset(db, target_node, out_ver, tgt_acc.allows('download'), viewer_user_id=viewer)


@router.get('/assets/{asset_id}/lineage', response_model=LineageOut)
async def trace_asset_lineage(asset_id: uuid.UUID, principal: AuthPrincipal = Depends(get_current_principal), db: AsyncSession = Depends(get_db)):
    node, drawer, acc = await readable_asset(db, principal.user, asset_id, principal)
    if not acc.allows('view_meta'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权查看该文件血缘')
    lineage_grant = await require_agent_delegation(db, principal, scope_key='file:read', action='asset.lineage', target_type='asset', drawer_id=drawer.id, target_id=node.id)
    agent_mode = bool(principal.agent_token)
    allowed_drawer_ids = delegation_drawers(lineage_grant) if agent_mode else None
    if agent_mode and principal.tool_drawer_ids is not None:
        allowed_drawer_ids = principal.tool_drawer_ids if allowed_drawer_ids is None else allowed_drawer_ids & principal.tool_drawer_ids
    lineage_acl = await compute_user_acl_filters(db, principal.user, allowed_drawer_ids=allowed_drawer_ids, agent=agent_mode) if agent_mode else None
    origin = (await db.execute(select(OriginRecord).where(OriginRecord.tenant_id == principal.tenant_id, OriginRecord.id == node.origin_id))).scalar_one()
    origin_user = (await db.execute(select(User).where(User.id == origin.origin_uploader_id))).scalar_one_or_none()
    origin_drawer = (await db.execute(select(Drawer).where(Drawer.tenant_id == principal.tenant_id, Drawer.id == origin.origin_drawer_id))).scalar_one()
    origin_visible = (await resolve_drawer_access(db, principal.user, origin_drawer)).allows('view_meta')
    if agent_mode:
        origin_visible = origin_drawer.id in lineage_acl and await db.scalar(select(AssetNode.id).where(AssetNode.tenant_id == principal.tenant_id, AssetNode.origin_id == origin.id, AssetNode.drawer_id == origin_drawer.id, AssetNode.is_deleted.is_(False), collection_acl_clause(AssetNode, lineage_acl)).limit(1)) is not None
    chain: list[dict] = []
    cursor: AssetNode | None = node
    visited: set[uuid.UUID] = set()
    while cursor is not None and cursor.id not in visited:
        visited.add(cursor.id)
        d = (await db.execute(select(Drawer).where(Drawer.id == cursor.drawer_id))).scalar_one()
        vis = (await resolve_drawer_access(db, principal.user, d)).allows('view_meta')
        creator = (await db.execute(select(User).where(User.id == cursor.created_by))).scalar_one_or_none()
        chain.append({'asset_id': str(cursor.id), 'title': cursor.title if vis else '[受隐私保护文件]', 'drawer_id': str(d.id), 'drawer_name': d.name if vis else '[受隐私保护抽屉]', 'derivation_type': cursor.derivation_type, 'version_num': cursor.current_version_num, 'actor_name': (creator.display_name if creator else 'Unknown') if vis else '[受保护]', 'created_at': cursor.created_at.isoformat()})
        if cursor.parent_asset_id:
            p_stmt = select(AssetNode).where(AssetNode.tenant_id == principal.tenant_id, AssetNode.id == cursor.parent_asset_id, AssetNode.is_deleted.is_(False))
            cursor = (await db.execute(p_stmt.where(collection_acl_clause(AssetNode, lineage_acl)) if agent_mode else p_stmt)).scalar_one_or_none()
        else:
            cursor = None
    chain.reverse()
    versions_rows = (await db.execute(select(AssetVersion).where(AssetVersion.tenant_id == principal.tenant_id, AssetVersion.asset_id == node.id).order_by(AssetVersion.version_num.desc()))).scalars().all()
    versions = []
    for v in versions_rows:
        ed = (await db.execute(select(User).where(User.id == v.editor_user_id))).scalar_one_or_none()
        versions.append(AssetVersionOut(id=v.id, version_num=v.version_num, blob_sha256=v.blob_sha256, size_bytes=v.size_bytes, editor_user_id=v.editor_user_id, editor_name=ed.display_name if ed else 'Unknown', via_agent_id=v.via_agent_id, commit_message=v.commit_message, diff_summary=v.diff_summary, diff_patch=v.diff_patch, created_at=v.created_at))
    downstream_nodes: list[dict] = []
    relays: list[dict] = []
    try:
        from app.services.admin_rbac_service import resolve_user_permissions
        from app.services.relay_service import get_downstream_lineage
        can_manage_org = principal.user.global_role == 'super_admin' or 'relay.manage_org' in await resolve_user_permissions(db, principal.user)
        downstream_nodes, relays = await get_downstream_lineage(db, principal.user, node, can_manage_org=can_manage_org and not agent_mode, agent=agent_mode, allowed_drawer_ids=allowed_drawer_ids)
    except Exception:
        pass
    return LineageOut(
        asset_id=node.id, can_rollback=principal.agent_token is None and _can_edit_asset(acc, node, principal.user.id),
        origin_id=origin.id, origin_filename=origin.origin_filename if origin_visible else '[受隐私保护]',
        origin_uploader_id=origin.origin_uploader_id if origin_visible else None,
        origin_uploader_name=origin_user.display_name if origin_user and (origin_visible or not agent_mode) else '[受保护]',
        origin_drawer_id=origin.origin_drawer_id if origin_visible else None,
        origin_drawer_name=origin_drawer.name if origin_visible else '[私有空间-受隐私保护]',
        origin_channel=origin.origin_channel if origin_visible else 'protected',
        origin_sha256=origin.origin_sha256 if origin_visible else '', origin_created_at=origin.created_at,
        ancestry_chain=chain, versions=versions, downstream_nodes=downstream_nodes, relays=relays,
    )
