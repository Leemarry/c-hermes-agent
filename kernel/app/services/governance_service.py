"""Row-locked governance state machine shared by Web, MCP, and Feishu 1/2 replies."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import and_, delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import AssetNode, AssetVersion
from app.models.audit import AuditLog
from app.models.drawer import Drawer
from app.models.org import User
from app.models.wiki_and_ai import DocumentChunk, WikiPage, WikiRevision
from app.services.audit_service import record_audit
from app.services.event_service import publish_event, resolve_drawer_approver_ids, resolve_related_recipients
from app.services.permission_service import AuthPrincipal, require_agent_delegation, resolve_drawer_access
from app.services.review_assessment_service import build_approval_card_payload
from app.services.search_service import collection_acl_clause, compute_user_acl_filters
from app.services.wiki_service import decide_wiki_candidate

SHANGHAI = timezone(timedelta(hours=8))
PENDING_STATUSES = frozenset({'pending_stage1', 'pending_stage2'})
STATUS_ZH: dict[str, str] = {
    'pending_stage1': '待初审',
    'pending_stage2': '待终审',
    'published': '已发布',
    'rejected': '已驳回',
    'retracted': '已撤回',
    'candidate_pending': '待审核',
    'committed': '已合入',
}
AUTH_MODE_ZH: dict[str, str] = {
    'web_session': 'Web 本人',
    'agent_token': '飞书/AI 代理',
    'system_worker': '后台任务',
}


def approval_short_code(asset_id: uuid.UUID) -> str:
    return asset_id.hex[:6].lower()


def status_zh(code: str) -> str:
    return STATUS_ZH.get(code, code)


async def _already_handled_detail(db: AsyncSession, target_id: uuid.UUID, current_status: str) -> str:
    last_log = (
        await db.execute(
            select(AuditLog)
            .where(
                AuditLog.target_id == target_id,
                AuditLog.action.in_([
                    'governance.asset_published',
                    'governance.asset_rejected',
                    'governance.asset_retracted',
                    'wiki.candidate_committed',
                    'wiki.candidate_rejected',
                ]),
            )
            .order_by(AuditLog.occurred_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if last_log is None:
        return f'该条目当前状态为「{status_zh(current_status)}」，无需重复处理'
    actor = await db.scalar(select(User).where(User.id == last_log.actor_user_id)) if last_log.actor_user_id else None
    actor_name = actor.display_name if actor else '管理员'
    when = last_log.occurred_at.astimezone(SHANGHAI).strftime('%m-%d %H:%M')
    return f'该条目已由「{actor_name}」于 {when} 处理为「{status_zh(current_status)}」，无需重复处理'


async def _index_published_asset(db: AsyncSession, drawer: Drawer, asset: AssetNode) -> None:
    """Write DocumentChunk rows only after an asset is published."""
    if asset.current_version_id is None:
        return
    ver = await db.scalar(select(AssetVersion).where(AssetVersion.id == asset.current_version_id))
    if ver is None:
        return
    from app.services.pipeline_service import build_extracted_text_for_asset, chunk_text
    from app.services.ai_client import call_embedding

    extracted_text = await build_extracted_text_for_asset(asset, ver)
    await db.execute(
        delete(DocumentChunk).where(
            DocumentChunk.tenant_id == asset.tenant_id,
            DocumentChunk.asset_id == asset.id,
        )
    )
    chunks = chunk_text(extracted_text)
    embeddings = await call_embedding(db, ai_privacy_mode=drawer.ai_privacy_mode, texts=chunks)
    for idx, c_text in enumerate(chunks):
        emb = embeddings[idx] if embeddings and idx < len(embeddings) else None
        db.add(
            DocumentChunk(
                drawer_id=drawer.id,
                collection_id=asset.collection_id,
                asset_id=asset.id,
                asset_version_id=ver.id,
                chunk_index=idx,
                content_text=c_text,
                embedding=emb,
                metadata_json={'title': asset.title, 'mime_type': asset.mime_type, 'tags': asset.tags_json or []},
            )
        )
    await db.flush()


async def decide_asset_locked(
    db: AsyncSession,
    *,
    asset_id: uuid.UUID,
    decision: str,
    note: str,
    principal: AuthPrincipal,
) -> dict[str, Any]:
    """Atomically lock and advance an asset through approval states (Web, MCP, Feishu)."""
    if decision not in ('approve', 'reject', 'retract'):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='decision 必须为 approve / reject / retract')

    stmt = select(AssetNode).where(AssetNode.id == asset_id, AssetNode.is_deleted.is_(False)).with_for_update()
    if principal.mount_id:
        acl = await compute_user_acl_filters(db, principal.user, agent=True, allowed_drawer_ids=principal.tool_drawer_ids or set())
        stmt = stmt.where(collection_acl_clause(AssetNode, acl))
    asset = await db.scalar(stmt)
    if principal.mount_id and (not asset or decision not in ('approve', 'reject')):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='挂载无权处理该内容')
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='文件不存在或无权审批')

    drawer = await db.scalar(select(Drawer).where(Drawer.id == asset.drawer_id))
    if drawer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='所属抽屉不存在')
    acc = await resolve_drawer_access(db, principal.user, drawer)
    if not acc.allows('approve_access'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权审批该抽屉内容')

    ag_grant = await require_agent_delegation(
        db,
        principal,
        scope_key='governance:approve_content',
        action='governance.decide_asset',
        target_type='asset',
        drawer_id=drawer.id,
        target_id=asset.id,
    )

    prev_status = asset.publish_status
    is_final_approver = principal.user.global_role == 'super_admin' or drawer.owner_user_id == principal.user.id
    skipped_stage1 = False

    if decision in ('approve', 'reject'):
        if prev_status not in PENDING_STATUSES:
            detail_msg = await _already_handled_detail(db, asset.id, prev_status)
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail_msg)
        if prev_status == 'pending_stage2' and not is_final_approver:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='初审已通过，当前等待总监管终审')

    if decision == 'approve':
        if drawer.governance_mode == 'two_tier' and prev_status == 'pending_stage1':
            if is_final_approver:
                asset.publish_status = 'published'
                skipped_stage1 = True
            else:
                asset.publish_status = 'pending_stage2'
        else:
            asset.publish_status = 'published'
    elif decision == 'reject':
        asset.publish_status = 'rejected'
    else:
        if not is_final_approver:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='仅总监管或抽屉主可撤回')
        if prev_status != 'published':
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f'仅已发布文件可撤回（当前：{status_zh(prev_status)}）')
        asset.publish_status = 'retracted'

    clean_note = (note or '').strip()[:500]
    now_iso = datetime.now(timezone.utc).isoformat()
    meta = dict(asset.extracted_metadata_json or {})
    meta['review'] = {
        'status': asset.publish_status,
        'prev_status': prev_status,
        'decider_user_id': str(principal.user.id),
        'decider_name': principal.user.display_name,
        'note': clean_note,
        'skipped_stage1': skipped_stage1,
        'decided_at': now_iso,
    }
    asset.extracted_metadata_json = meta

    if asset.publish_status in ('rejected', 'retracted'):
        await db.execute(
            delete(DocumentChunk).where(
                DocumentChunk.tenant_id == asset.tenant_id,
                DocumentChunk.asset_id == asset.id,
            )
        )
    elif asset.publish_status == 'published':
        await _index_published_asset(db, drawer, asset)

    await record_audit(
        db,
        action=f'governance.asset_{asset.publish_status}',
        target_type='asset',
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=ag_grant.id if ag_grant else None,
        target_id=asset.id,
        drawer_id=drawer.id,
        origin_id=asset.origin_id,
        detail_json={
            'decision': decision,
            'prev_status': prev_status,
            'new_status': asset.publish_status,
            'skipped_stage1': skipped_stage1,
            'note': clean_note,
            'title': asset.title,
        },
        ip_address=principal.ip_address,
    )

    label = status_zh(asset.publish_status)
    note_suffix = f'，备注：{clean_note}' if clean_note else ''
    skip_suffix = '（总监管直接终审）' if skipped_stage1 else ''

    # Notify uploader (always exclude actor if self)
    if asset.created_by != principal.user.id:
        await publish_event(
            db,
            event_type='governance.content_decided',
            summary=f'您提交至【{drawer.name}】的《{asset.title}》已由「{principal.user.display_name}」处理为：{label}{skip_suffix}{note_suffix}',
            recipient_user_ids=[asset.created_by],
            drawer_id=drawer.id,
            context={'asset_id': str(asset.id), 'publish_status': asset.publish_status},
        )

    approvers = await resolve_drawer_approver_ids(db, drawer.id, drawer.owner_user_id, drawer.drawer_type)
    peer_approvers = [uid for uid in approvers if uid != principal.user.id and uid != asset.created_by]

    if asset.publish_status == 'pending_stage2':
        # Stage 2 reviewers receive final-approval prompt
        final_reviewers = (
            await db.execute(
                select(User.id).where(
                    User.tenant_id == drawer.tenant_id,
                    User.status == 'active',
                    (User.global_role == 'super_admin') | (User.id == drawer.owner_user_id),
                )
            )
        ).scalars().all()
        stage2_targets = [uid for uid in set(final_reviewers) if uid != principal.user.id]
        if stage2_targets:
            short_code = approval_short_code(asset.id)
            tags = [str(t) for t in (asset.tags_json or []) if str(t).strip()][:4]
            fallback_summary = (
                f'图片素材（{meta.get("dimensions") or asset.mime_type}），已通过初审等待终审。'
                if asset.mime_type.startswith('image/')
                else f'已由「{principal.user.display_name}」初审通过，等待终审。'
            )
            summary_text, approval_card = build_approval_card_payload(
                stage_label='待终审',
                short_code=short_code,
                drawer_label=drawer.name,
                title=asset.title,
                version_num=asset.current_version_num,
                uploader_name=f'初审：{principal.user.display_name}',
                tags=tags,
                assessment=meta.get('review_assessment') if isinstance(meta.get('review_assessment'), dict) else None,
                fallback_summary=fallback_summary,
            )
            await publish_event(
                db,
                event_type='governance.candidate_pending',
                summary=summary_text,
                recipient_user_ids=stage2_targets,
                drawer_id=drawer.id,
                context={
                    'asset_id': str(asset.id),
                    'short_code': short_code,
                    'stage': 'stage2',
                    'approval_card': approval_card,
                },
                urgency='high',
            )
    elif peer_approvers:
        # Lightweight receipt so peer approvers do not repeat work
        await publish_event(
            db,
            event_type='governance.content_decided',
            summary=f'【无需重复审批】{drawer.name} 的《{asset.title}》已由「{principal.user.display_name}」处理为「{label}」{skip_suffix}{note_suffix}。',
            recipient_user_ids=peer_approvers,
            drawer_id=drawer.id,
            context={'asset_id': str(asset.id), 'publish_status': asset.publish_status},
        )

    # Defer formal publication broadcast until the asset is actually published
    if asset.publish_status == 'published' and drawer.drawer_type != 'personal':
        raw_notify = str(meta.get('notify_mode') or 'members')
        notify_mode = raw_notify if raw_notify in ('silent', 'members', 'groups', 'members_and_groups') else 'members'
        if notify_mode != 'silent' and meta.get('published_notified_version') != asset.current_version_num:
            include_org = (
                drawer.drawer_type == 'company_public'
                and drawer.visibility_mode == 'org_open'
                and notify_mode == 'members_and_groups'
            )
            related_users = await resolve_related_recipients(
                db,
                drawer=drawer,
                actor_user_id=asset.created_by,
                asset=asset,
                extra_user_ids=approvers,
                exclude_actor=True,
                include_org_open_all=include_org,
            )
            if related_users or notify_mode in ('groups', 'members_and_groups'):
                await publish_event(
                    db,
                    event_type='drawer.file_published',
                    summary=f'抽屉【{drawer.name}】已审核发布《{asset.title}》v{asset.current_version_num}，已开放检索。',
                    recipient_user_ids=related_users,
                    drawer_id=drawer.id,
                    context={'asset_id': str(asset.id)},
                    notify_mode=notify_mode,
                )
            meta = dict(asset.extracted_metadata_json or {})
            meta['published_notified_version'] = asset.current_version_num
            asset.extracted_metadata_json = meta

    if asset.publish_status == 'retracted':
        try:
            from app.services.relay_service import notify_downstream_change
            await notify_downstream_change(db, asset, 'retracted', principal.user)
        except Exception:
            pass
    await db.commit()
    return {
        'asset_id': str(asset.id),
        'title': asset.title,
        'drawer_name': drawer.name,
        'publish_status': asset.publish_status,
        'status_label': label,
        'skipped_stage1': skipped_stage1,
        'note': clean_note,
    }


async def decide_wiki_locked(
    db: AsyncSession,
    *,
    revision_id: uuid.UUID,
    decision: str,
    note: str,
    principal: AuthPrincipal,
) -> dict[str, Any]:
    if decision not in ('approve', 'reject'):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='decision 必须为 approve 或 reject')
    allowed_drawers = (principal.tool_drawer_ids or set()) if principal.mount_id else None
    acl = await compute_user_acl_filters(db, principal.user, agent=bool(principal.agent_token), allowed_drawer_ids=allowed_drawers)
    approval_acl = {drawer_id: scope for drawer_id, scope in acl.items() if scope.can_approve}
    rev_peek = await db.scalar(select(WikiRevision).join(WikiPage, WikiPage.id == WikiRevision.wiki_page_id).where(
        WikiRevision.id == revision_id, WikiRevision.tenant_id == principal.tenant_id,
        WikiPage.tenant_id == principal.tenant_id, collection_acl_clause(WikiPage, approval_acl),
    ))
    if rev_peek is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Wiki 候选修订不存在')
    page = await db.scalar(select(WikiPage).where(WikiPage.id == rev_peek.wiki_page_id).with_for_update())
    if page is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Wiki 知识页不存在')
    rev = await db.scalar(select(WikiRevision).where(WikiRevision.id == revision_id).with_for_update().execution_options(populate_existing=True))
    if rev is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Wiki 候选修订不存在')
    drawer = approval_acl[page.drawer_id].drawer
    ag_grant = await require_agent_delegation(
        db,
        principal,
        scope_key='governance:approve_content',
        action='governance.decide_wiki',
        target_type='wiki_revision',
        drawer_id=drawer.id,
        target_id=rev.id,
    )
    if rev.status != 'candidate_pending':
        msg = await _already_handled_detail(db, rev.id, rev.status)
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=msg)
    try:
        updated = await decide_wiki_candidate(
            db,
        revision=rev,
        page=page,
        drawer=drawer,
        decider_user_id=principal.user.id,
        decision=decision,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
            delegation_grant_id=ag_grant.id if ag_grant else None,
        )
    except ValueError as exc:
        detail = ('该候选修订基于旧版内容，已被后续更新覆盖，请重新编译或直接人工编辑'
                  if str(exc) == 'stale_candidate' else '该候选修订状态已变化，请刷新后重试')
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail) from exc
    await db.commit()
    return {'revision_id': str(updated.id), 'status': updated.status, 'status_label': status_zh(updated.status)}


async def list_governance_history(
    db: AsyncSession,
    *,
    principal: AuthPrincipal,
    limit: int = 60,
) -> list[dict[str, Any]]:
    """Return human-readable approved/rejected/retracted governance decisions scoped by approver ACL."""
    actions = [
        'governance.asset_published',
        'governance.asset_pending_stage2',
        'governance.asset_rejected',
        'governance.asset_retracted',
        'wiki.candidate_committed',
        'wiki.candidate_rejected',
    ]
    acl = await compute_user_acl_filters(db, principal.user)
    approval_acl = {drawer_id: scope for drawer_id, scope in acl.items() if scope.can_approve}
    if not approval_acl:
        return []
    visible_asset = select(AssetNode.id).where(
        AssetNode.id == AuditLog.target_id,
        AssetNode.tenant_id == AuditLog.tenant_id,
        AssetNode.drawer_id == AuditLog.drawer_id,
        collection_acl_clause(AssetNode, approval_acl),
    ).exists()
    visible_wiki = select(WikiRevision.id).join(WikiPage, WikiPage.id == WikiRevision.wiki_page_id).where(
        WikiRevision.id == AuditLog.target_id,
        WikiRevision.tenant_id == AuditLog.tenant_id,
        WikiPage.tenant_id == AuditLog.tenant_id,
        WikiPage.drawer_id == AuditLog.drawer_id,
        collection_acl_clause(WikiPage, approval_acl),
    ).exists()
    logs = (
        await db.execute(
            select(AuditLog)
            .where(
                AuditLog.tenant_id == principal.tenant_id,
                AuditLog.action.in_(actions),
                or_(and_(AuditLog.target_type == 'asset', visible_asset),
                    and_(AuditLog.target_type == 'wiki_revision', visible_wiki)),
            )
            .order_by(AuditLog.occurred_at.desc())
            .limit(min(max(limit, 1), 200))
        )
    ).scalars().all()
    if not logs:
        return []

    actor_ids = {log.actor_user_id for log in logs if log.actor_user_id is not None}
    actor_map: dict[uuid.UUID, str] = {}
    if actor_ids:
        actor_map = {
            u.id: u.display_name
            for u in (await db.execute(select(User).where(User.tenant_id == principal.tenant_id, User.id.in_(actor_ids)))).scalars().all()
        }

    asset_ids = {log.target_id for log in logs if log.target_type == 'asset' and log.target_id is not None}
    asset_title_map: dict[uuid.UUID, str] = {}
    if asset_ids:
        asset_title_map = {
            a.id: a.title
            for a in (await db.execute(select(AssetNode).where(
                AssetNode.tenant_id == principal.tenant_id, AssetNode.id.in_(asset_ids),
                collection_acl_clause(AssetNode, approval_acl),
            ))).scalars().all()
        }

    action_status_map = {
        'governance.asset_published': 'published',
        'governance.asset_pending_stage2': 'pending_stage2',
        'governance.asset_rejected': 'rejected',
        'governance.asset_retracted': 'retracted',
        'wiki.candidate_committed': 'committed',
        'wiki.candidate_rejected': 'rejected',
    }
    items: list[dict[str, Any]] = []
    for log in logs:
        detail = dict(log.detail_json or {})
        st = action_status_map.get(log.action, log.action)
        drawer = approval_acl[log.drawer_id].drawer
        title = str(detail.get('title') or (asset_title_map.get(log.target_id) if log.target_id else '') or 'Wiki 候选修订')
        items.append({
            'id': str(log.id),
            'occurred_at': log.occurred_at,
            'actor_name': actor_map.get(log.actor_user_id, '管理员') if log.actor_user_id else '系统',
            'auth_mode': log.auth_mode,
            'auth_mode_label': AUTH_MODE_ZH.get(log.auth_mode, log.auth_mode),
            'target_type': log.target_type,
            'target_id': str(log.target_id) if log.target_id else None,
            'target_title': title,
            'drawer_name': drawer.name,
            'status': st,
            'status_label': status_zh(st),
            'skipped_stage1': bool(detail.get('skipped_stage1')),
            'note': str(detail.get('note') or ''),
        })
    return items
