"""Cross-department controlled relay: create, adopt/feedback/forward/retract, downstream alerts, lineage view."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import AssetNode, AssetShare, AssetVersion, Collection, OriginRecord, PromotionRequest
from app.models.drawer import Drawer
from app.models.enterprise import AssetRelay
from app.models.org import User
from app.services.audit_service import record_audit
from app.services.event_service import publish_event, resolve_related_recipients
from app.services.permission_service import resolve_asset_access, resolve_collection_access, resolve_drawer_access
from app.services.quota_service import consume_quota
from app.services.search_service import collection_acl_clause, compute_user_acl_filters
from app.services.signed_link_service import make_signed_asset_url
from app.services.storage_service import read_object_bytes

RELAY_MODES = ('temp_share', 'public_promote', 'dept_handoff')
MAX_RECIPIENTS = 20
RISK_LABELS = {'low': '低风险', 'medium': '中风险', 'high': '高风险'}


def compute_relay_risk(drawer: Drawer) -> str:
    if drawer.drawer_type == 'personal':
        return 'high'
    if drawer.drawer_type in ('collab', 'department'):
        return 'medium'
    return 'low'


async def generate_short_code(db: AsyncSession, tenant_id: uuid.UUID) -> str:
    for _ in range(30):
        code = 'r' + uuid.uuid4().hex[:5]
        exists = await db.scalar(select(AssetRelay.id).where(AssetRelay.tenant_id == tenant_id, AssetRelay.short_code == code))
        if exists is None:
            return code
    raise HTTPException(status_code=500, detail='无法生成唯一接力短码，请重试')


def _masked_drawer_name(drawer: Drawer, access) -> str:
    return drawer.name if access.allows('view_meta') else '[受隐私保护抽屉]'


async def _source_label_for(db: AsyncSession, user: User, drawer: Drawer) -> str:
    access = await resolve_drawer_access(db, user, drawer)
    return _masked_drawer_name(drawer, access)


async def create_relays(
    db: AsyncSession,
    *,
    sender: User,
    asset_id: uuid.UUID,
    recipient_user_ids: list[uuid.UUID],
    relay_mode: str = 'dept_handoff',
    recommendation_note: str = '',
    expires_days: int = 7,
    risk_confirmed: bool = False,
) -> list[AssetRelay]:
    if relay_mode not in RELAY_MODES:
        raise HTTPException(status_code=400, detail='接力方式仅支持 temp_share / dept_handoff / public_promote')
    asset = await db.scalar(select(AssetNode).where(
        AssetNode.tenant_id == sender.tenant_id, AssetNode.id == asset_id, AssetNode.is_deleted.is_(False),
    ))
    if asset is None:
        raise HTTPException(status_code=404, detail='源文件不存在')
    drawer = await db.scalar(select(Drawer).where(Drawer.tenant_id == sender.tenant_id, Drawer.id == asset.drawer_id))
    if drawer is None:
        raise HTTPException(status_code=404, detail='来源抽屉不存在')
    access = await resolve_asset_access(db, sender, drawer, asset)
    if not (access.allows('download') or access.allows('invite_member') or asset.created_by == sender.id):
        raise HTTPException(status_code=403, detail='无权对外发起接力（需要下载/邀请或创建者权限）')

    unique_recipients: list[uuid.UUID] = []
    for rid in recipient_user_ids or []:
        if rid == sender.id:
            continue
        if rid not in unique_recipients:
            unique_recipients.append(rid)
    if not unique_recipients:
        raise HTTPException(status_code=400, detail='请至少选择一位接收人')
    if len(unique_recipients) > MAX_RECIPIENTS:
        raise HTTPException(status_code=400, detail=f'单次接力接收人最多 {MAX_RECIPIENTS} 人')
    recipients = (await db.execute(select(User).where(
        User.tenant_id == sender.tenant_id, User.id.in_(unique_recipients), User.status == 'active',
    ))).scalars().all()
    recipient_map = {u.id: u for u in recipients}
    if len(recipient_map) != len(unique_recipients):
        raise HTTPException(status_code=404, detail='包含不存在或已停用的接收人')

    risk = compute_relay_risk(drawer)
    if drawer.drawer_type == 'personal' and not risk_confirmed:
        raise HTTPException(status_code=400, detail='从个人私有抽屉发起跨部门接力风险较高，请显式确认风险提示后再发送')
    note = (recommendation_note or '').strip()[:500]
    days = max(1, min(int(expires_days or 7), 90))
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(days=days)
    relays: list[AssetRelay] = []
    for rid in unique_recipients:
        code = await generate_short_code(db, sender.tenant_id)
        relay = AssetRelay(
            tenant_id=sender.tenant_id,
            short_code=code,
            source_asset_id=asset.id,
            source_version_num=asset.current_version_num,
            origin_id=asset.origin_id,
            source_drawer_id=drawer.id,
            sender_user_id=sender.id,
            recipient_user_id=rid,
            relay_mode=relay_mode,
            risk_level=risk,
            recommendation_note=note,
            status='sent',
            share_id=None,
            created_at=now,
        )
        db.add(relay)
        await db.flush()
        share = AssetShare(
            tenant_id=sender.tenant_id, asset_id=asset.id, relay_id=relay.id, target_user_id=rid,
            allow_download=relay_mode == 'dept_handoff', expires_at=expires_at, shared_by=sender.id,
        )
        db.add(share)
        await db.flush()
        relay.share_id = share.id
        relays.append(relay)
        await record_audit(
            db, action='relay.sent', target_type='asset_relay', tenant_id=sender.tenant_id,
            actor_user_id=sender.id, target_id=relay.id, drawer_id=drawer.id, origin_id=asset.origin_id,
            detail_json={'recipient_user_id': str(rid), 'relay_mode': relay_mode, 'risk_level': risk, 'short_code': code, 'expires_days': days},
        )
        recipient = recipient_map[rid]
        drawer_label = await _source_label_for(db, recipient, drawer)
        preview_url = make_signed_asset_url(asset.id, recipient.id, kind='preview', ttl_seconds=3600)
        card = {
            'card_type': 'relay', 'short_code': code, 'sender_name': sender.display_name,
            'source_drawer_name': drawer_label, 'title': asset.title, 'version_num': asset.current_version_num,
            'risk_level': risk, 'risk_label': RISK_LABELS.get(risk, risk),
            'recommendation_note': note, 'relay_mode': relay_mode, 'preview_url': preview_url,
            'origin_summary': f'最源头上传人：{sender.display_name} · v{asset.current_version_num}',
        }
        summary = f'【跨部门接力·{RISK_LABELS.get(risk, risk)} #{code}】{sender.display_name} 向您推荐《{asset.title}》' + (f'：{note}' if note else '，请查收。')
        await publish_event(
            db, event_type='relay.sent', summary=summary[:500], recipient_user_ids=[rid],
            drawer_id=drawer.id,
            context={'asset_id': str(asset.id), 'relay_id': str(relay.id), 'short_code': code, 'relay_card': card},
            urgency='high', notify_mode='members',
        )
    await db.flush()
    return relays


async def lock_relay(db: AsyncSession, *, tenant_id: uuid.UUID, relay_id: uuid.UUID) -> AssetRelay:
    relay = await db.scalar(select(AssetRelay).where(
        AssetRelay.tenant_id == tenant_id, AssetRelay.id == relay_id,
    ).with_for_update())
    if relay is None:
        raise HTTPException(status_code=404, detail='接力记录不存在')
    return relay


async def adopt_relay(db: AsyncSession, relay: AssetRelay, recipient: User, note: str = '') -> AssetRelay:
    if relay.recipient_user_id != recipient.id:
        raise HTTPException(status_code=403, detail='仅接力接收人可采纳')
    if relay.status == 'retracted':
        raise HTTPException(status_code=409, detail='该接力已被发起人撤回，无法采纳')
    if relay.status not in ('sent', 'changes_requested'):
        raise HTTPException(status_code=409, detail=f'当前接力状态（{relay.status}）不可采纳')
    asset = await db.scalar(select(AssetNode).where(AssetNode.tenant_id == relay.tenant_id, AssetNode.id == relay.source_asset_id))
    if asset is None or asset.is_deleted or asset.publish_status != 'published':
        raise HTTPException(status_code=409, detail='源文件不存在、已删除或未发布，无法采纳')
    now = datetime.now(timezone.utc)
    relay.status = 'adopted'
    relay.responded_at = now
    relay.feedback_note = (note or '').strip()[:500]
    await record_audit(
        db, action='relay.adopted', target_type='asset_relay', tenant_id=relay.tenant_id,
        actor_user_id=recipient.id, target_id=relay.id, drawer_id=relay.source_drawer_id, origin_id=relay.origin_id,
        detail_json={'short_code': relay.short_code, 'note': relay.feedback_note},
    )
    await publish_event(
        db, event_type='relay.adopted',
        summary=f'【接力已采纳 #{relay.short_code}】{recipient.display_name} 已采纳您推荐的《{asset.title}》' + (f'，备注：{relay.feedback_note}' if relay.feedback_note else '。'),
        recipient_user_ids=[relay.sender_user_id], drawer_id=relay.source_drawer_id,
        context={'relay_id': str(relay.id), 'short_code': relay.short_code, 'asset_id': str(asset.id), 'status': 'adopted'},
        urgency='normal', notify_mode='members',
    )
    await db.flush()
    return relay


async def feedback_relay(db: AsyncSession, relay: AssetRelay, recipient: User, note: str) -> AssetRelay:
    if relay.recipient_user_id != recipient.id:
        raise HTTPException(status_code=403, detail='仅接力接收人可提出修改意见')
    if relay.status == 'retracted':
        raise HTTPException(status_code=409, detail='该接力已被发起人撤回，无法反馈')
    if relay.status not in ('sent', 'changes_requested'):
        raise HTTPException(status_code=409, detail=f'当前接力状态（{relay.status}）不可提交修改意见')
    clean = (note or '').strip()[:500]
    if not clean:
        raise HTTPException(status_code=400, detail='请填写修改意见（最多 500 字）')
    asset = await db.scalar(select(AssetNode).where(AssetNode.tenant_id == relay.tenant_id, AssetNode.id == relay.source_asset_id))
    if asset is None or asset.is_deleted or asset.publish_status != 'published':
        raise HTTPException(status_code=409, detail='源文件不存在、已删除或未发布，无法反馈')
    relay.status = 'changes_requested'
    relay.feedback_note = clean
    relay.responded_at = datetime.now(timezone.utc)
    await record_audit(
        db, action='relay.feedback', target_type='asset_relay', tenant_id=relay.tenant_id,
        actor_user_id=recipient.id, target_id=relay.id, drawer_id=relay.source_drawer_id, origin_id=relay.origin_id,
        detail_json={'short_code': relay.short_code, 'note': clean},
    )
    title = asset.title if asset is not None else '文件'
    await publish_event(
        db, event_type='relay.feedback',
        summary=f'【接力修改意见 #{relay.short_code}】{recipient.display_name} 对《{title}》提出：{clean}',
        recipient_user_ids=[relay.sender_user_id], drawer_id=relay.source_drawer_id,
        context={'relay_id': str(relay.id), 'short_code': relay.short_code, 'asset_id': str(asset.id) if asset else None, 'status': 'changes_requested', 'feedback_note': clean},
        urgency='normal', notify_mode='members',
    )
    await db.flush()
    return relay


async def retract_relay(db: AsyncSession, relay: AssetRelay, actor: User, *, can_manage_org: bool = False) -> AssetRelay:
    if relay.sender_user_id != actor.id and not can_manage_org:
        raise HTTPException(status_code=403, detail='仅发起人或具备跨部门接力管理权限的管理员可撤回')
    if relay.status != 'retracted':
        relay.status = 'retracted'
        relay.retracted_at = datetime.now(timezone.utc)
        if relay.share_id is not None:
            share = await db.scalar(select(AssetShare).where(
                AssetShare.tenant_id == relay.tenant_id, AssetShare.id == relay.share_id, AssetShare.relay_id == relay.id,
            ))
            if share is not None:
                await db.delete(share)
            relay.share_id = None
        await record_audit(
            db, action='relay.retracted', target_type='asset_relay', tenant_id=relay.tenant_id,
            actor_user_id=actor.id, target_id=relay.id, drawer_id=relay.source_drawer_id, origin_id=relay.origin_id,
            detail_json={'short_code': relay.short_code, 'by_admin': relay.sender_user_id != actor.id},
        )
        if relay.forwarded_asset_id is not None:
            await publish_event(
                db, event_type='relay.source_retracted',
                summary=f'【源头已撤回 #{relay.short_code}】接力源头文件已撤回，请核查本部门副本。',
                recipient_user_ids=[relay.recipient_user_id], drawer_id=relay.target_drawer_id,
                context={'relay_id': str(relay.id), 'short_code': relay.short_code, 'forwarded_asset_id': str(relay.forwarded_asset_id), 'kind': 'retracted'},
                urgency='high', notify_mode='members',
            )
        await db.flush()
    return relay


async def forward_relay(
    db: AsyncSession,
    relay: AssetRelay,
    recipient: User,
    *,
    target_drawer_id: uuid.UUID,
    target_collection_id: uuid.UUID | None = None,
    commit_message: str = '跨部门接力转发至本部门抽屉',
) -> tuple[AssetRelay, AssetNode, AssetVersion]:
    from app.api.routes.assets import _build_inherited_metadata, _compute_text_diff, _find_promote_target_match

    if relay.recipient_user_id != recipient.id:
        raise HTTPException(status_code=403, detail='仅接力接收人可转发到本部门抽屉')
    if relay.status == 'retracted':
        raise HTTPException(status_code=409, detail='该接力已被发起人撤回，无法转发')
    if relay.status == 'forwarded' or relay.forwarded_asset_id is not None:
        raise HTTPException(status_code=409, detail='该接力已转发过，请直接在目标抽屉查看副本')

    src_node = await db.scalar(select(AssetNode).where(
        AssetNode.tenant_id == relay.tenant_id, AssetNode.id == relay.source_asset_id, AssetNode.is_deleted.is_(False),
    ))
    if src_node is None or src_node.publish_status != 'published':
        raise HTTPException(status_code=409, detail='源文件不存在、已删除或未发布，无法转发')
    src_drawer = await db.scalar(select(Drawer).where(Drawer.tenant_id == relay.tenant_id, Drawer.id == src_node.drawer_id))
    if src_drawer is None:
        raise HTTPException(status_code=404, detail='来源抽屉不存在')
    src_acc = await resolve_asset_access(db, recipient, src_drawer, src_node)
    if not src_acc.allows('download'):
        raise HTTPException(status_code=403, detail='您没有下载源文件的权限，无法转发（临时分享可能已过期或被撤回）')
    tgt_drawer = await db.scalar(select(Drawer).where(
        Drawer.tenant_id == relay.tenant_id, Drawer.id == target_drawer_id, Drawer.status == 'active',
    ).with_for_update())
    if tgt_drawer is None:
        raise HTTPException(status_code=404, detail='目标抽屉不存在')
    tgt_acc = await resolve_collection_access(db, recipient, tgt_drawer, target_collection_id)
    if not tgt_acc.allows('upload'):
        raise HTTPException(status_code=403, detail='无权向目标抽屉投递文件')
    tgt_col_name: str | None = None
    if target_collection_id is not None:
        col = await db.scalar(select(Collection).where(Collection.id == target_collection_id, Collection.drawer_id == tgt_drawer.id))
        if col is None:
            raise HTTPException(status_code=404, detail='目标子分类不存在')
        tgt_col_name = col.name
    if src_node.current_version_id is None:
        raise HTTPException(status_code=409, detail='源文件暂无可用版本')
    src_ver = await db.scalar(select(AssetVersion).where(
        AssetVersion.tenant_id == relay.tenant_id,
        AssetVersion.asset_id == src_node.id,
        AssetVersion.id == src_node.current_version_id,
    ))
    if src_ver is None:
        raise HTTPException(status_code=409, detail='源文件版本不存在，无法转发')
    match = await _find_promote_target_match(
        db, tenant_id=relay.tenant_id, src_node=src_node, src_ver=src_ver,
        target_drawer_id=tgt_drawer.id, viewer_user=recipient,
    )
    if match['status'] == 'identical_exists':
        raise HTTPException(status_code=409, detail='目标抽屉已存在相同内容的文件，已拦截重复转发')
    pub_status = 'pending_stage1' if tgt_drawer.publish_policy == 'pre_audit' else 'published'
    inherited_meta = _build_inherited_metadata(src_node.extracted_metadata_json, target_collection_id=target_collection_id, target_col_name=tgt_col_name, source_drawer_name=src_drawer.name)
    now = datetime.now(timezone.utc)
    if match['status'] == 'origin_upgradeable':
        target_node: AssetNode = (await db.execute(select(AssetNode).where(
            AssetNode.tenant_id == relay.tenant_id,
            AssetNode.id == match['node'].id,
            AssetNode.drawer_id == tgt_drawer.id,
            AssetNode.is_deleted.is_(False),
        ).with_for_update().execution_options(populate_existing=True))).scalar_one()
        target_access = await resolve_asset_access(db, recipient, tgt_drawer, target_node)
        if not (target_access.allows('edit_any') or
                (target_access.allows('edit_own') and target_node.created_by == recipient.id)):
            raise HTTPException(status_code=403, detail='无权合并为目标文件的新版本')
        prev_ver: AssetVersion | None = match['version']
        await consume_quota(db, quota_pool_id=tgt_drawer.quota_pool_id, size_bytes=src_ver.size_bytes)
        prev_bytes = await read_object_bytes(prev_ver.minio_object_key) if prev_ver else None
        src_bytes = await read_object_bytes(src_ver.minio_object_key)
        diff_summary, diff_patch = _compute_text_diff(prev_bytes, src_bytes, src_node.mime_type)
        new_ver_num = target_node.current_version_num + 1
        new_ver = AssetVersion(
            tenant_id=relay.tenant_id, asset_id=target_node.id, version_num=new_ver_num,
            parent_version_id=prev_ver.id if prev_ver else None, blob_sha256=src_ver.blob_sha256,
            minio_object_key=src_ver.minio_object_key, thumbnail_object_key=src_ver.thumbnail_object_key,
            size_bytes=src_ver.size_bytes, editor_user_id=recipient.id, commit_message=(commit_message or '')[:500],
            diff_summary=f'跨部门接力同源升版（来自 v{src_ver.version_num}）：{diff_summary}', diff_patch=diff_patch,
        )
        db.add(new_ver)
        await db.flush()
        target_node.current_version_id = new_ver.id
        target_node.current_version_num = new_ver_num
        if target_collection_id is not None:
            target_node.collection_id = target_collection_id
        target_node.tags_json = list(dict.fromkeys([*(target_node.tags_json or []), *(src_node.tags_json or [])]))[:12]
        target_node.extracted_metadata_json = inherited_meta
        target_node.publish_status = pub_status
        db.add(PromotionRequest(
            tenant_id=relay.tenant_id, source_asset_id=src_node.id, source_version_num=src_ver.version_num,
            target_drawer_id=tgt_drawer.id, target_collection_id=target_collection_id,
            target_existing_asset_id=target_node.id, submitted_by=recipient.id,
            status='approved' if pub_status == 'published' else 'pending_stage1', review_note='跨部门接力转发',
        ))
    else:
        await consume_quota(db, quota_pool_id=tgt_drawer.quota_pool_id, size_bytes=src_ver.size_bytes)
        derivation = 'promoted_to_public' if tgt_drawer.drawer_type in ('company_public', 'department') else 'shared_copy'
        target_node = AssetNode(
            tenant_id=relay.tenant_id, drawer_id=tgt_drawer.id, collection_id=target_collection_id,
            origin_id=src_node.origin_id, parent_asset_id=src_node.id, derivation_type=derivation,
            title=src_node.title, mime_type=src_node.mime_type, current_version_num=1,
            tags_json=list(src_node.tags_json or []), extracted_metadata_json=inherited_meta,
            publish_status=pub_status, created_by=recipient.id,
        )
        db.add(target_node)
        await db.flush()
        new_ver = AssetVersion(
            tenant_id=relay.tenant_id, asset_id=target_node.id, version_num=1, parent_version_id=src_ver.id,
            blob_sha256=src_ver.blob_sha256, minio_object_key=src_ver.minio_object_key,
            thumbnail_object_key=src_ver.thumbnail_object_key, size_bytes=src_ver.size_bytes,
            editor_user_id=recipient.id, commit_message=(commit_message or '')[:500],
            diff_summary=f'跨部门接力转发自 v{src_ver.version_num}',
        )
        db.add(new_ver)
        await db.flush()
        target_node.current_version_id = new_ver.id
        db.add(PromotionRequest(
            tenant_id=relay.tenant_id, source_asset_id=src_node.id, source_version_num=src_ver.version_num,
            target_drawer_id=tgt_drawer.id, target_collection_id=target_collection_id,
            target_existing_asset_id=target_node.id, submitted_by=recipient.id,
            status='approved' if pub_status == 'published' else 'pending_stage1', review_note='跨部门接力转发',
        ))
    relay.status = 'forwarded'
    relay.target_drawer_id = tgt_drawer.id
    relay.forwarded_asset_id = target_node.id
    relay.responded_at = now
    relay.feedback_note = (commit_message or '').strip()[:500] or relay.feedback_note
    await record_audit(
        db, action='relay.forwarded', target_type='asset_relay', tenant_id=relay.tenant_id,
        actor_user_id=recipient.id, target_id=relay.id, drawer_id=tgt_drawer.id, origin_id=relay.origin_id,
        detail_json={'short_code': relay.short_code, 'forwarded_asset_id': str(target_node.id), 'target_drawer_id': str(tgt_drawer.id)},
    )
    sender = await db.scalar(select(User).where(User.tenant_id == relay.tenant_id, User.id == relay.sender_user_id))
    sender_access = await resolve_drawer_access(db, sender, tgt_drawer) if sender is not None else None
    tgt_label = tgt_drawer.name if sender_access is not None and sender_access.allows('view_meta') else '[受隐私保护抽屉]'
    await publish_event(
        db, event_type='relay.forwarded',
        summary=f'【接力已转发 #{relay.short_code}】{recipient.display_name} 已将《{src_node.title}》转发至【{tgt_label}】。',
        recipient_user_ids=[relay.sender_user_id], drawer_id=relay.source_drawer_id,
        context={'relay_id': str(relay.id), 'short_code': relay.short_code, 'forwarded_asset_id': str(target_node.id), 'status': 'forwarded'},
        urgency='normal', notify_mode='members',
    )
    await db.flush()
    return (relay, target_node, new_ver)


async def notify_downstream_change(db: AsyncSession, source_node: AssetNode, change_kind: str, actor: User | None = None) -> int:
    """Notify same-origin downstream branches and active relay recipients without leaking private names/content."""
    labels = {
        'new_version': '同源文件的源头已更新至 v{version}，请核查您抽屉中的副本是否需要同步。',
        'retracted': '同源文件的源头已撤回，请核查您抽屉中的副本。',
        'deleted': '同源文件的源头已被删除，请核查您抽屉中的副本。',
    }
    if change_kind not in labels:
        return 0
    notified = 0
    downstream = (await db.execute(select(AssetNode).where(
        AssetNode.tenant_id == source_node.tenant_id,
        AssetNode.origin_id == source_node.origin_id,
        AssetNode.id != source_node.id,
        AssetNode.is_deleted.is_(False),
    ).limit(100))).scalars().all()
    summary = labels[change_kind].format(version=source_node.current_version_num)
    for node in downstream:
        drawer = await db.scalar(select(Drawer).where(Drawer.tenant_id == node.tenant_id, Drawer.id == node.drawer_id, Drawer.status == 'active'))
        if drawer is None:
            continue
        recipients = await resolve_related_recipients(db, drawer=drawer, actor_user_id=None, asset=node, exclude_actor=False)
        if actor is not None:
            recipients = [uid for uid in recipients if uid != actor.id]
        if not recipients:
            continue
        await publish_event(
            db, event_type='lineage.source_changed', summary=summary, recipient_user_ids=recipients,
            drawer_id=drawer.id,
            context={'origin_id': str(source_node.origin_id), 'downstream_asset_id': str(node.id), 'change_kind': change_kind, 'source_version_num': source_node.current_version_num},
            urgency='high' if change_kind in ('retracted', 'deleted') else 'normal', notify_mode='members',
        )
        notified += len(recipients)
    relays = (await db.execute(select(AssetRelay).where(
        AssetRelay.tenant_id == source_node.tenant_id,
        AssetRelay.origin_id == source_node.origin_id,
        AssetRelay.status != 'retracted',
    ).limit(100))).scalars().all()
    relay_recipients: list[uuid.UUID] = []
    for relay in relays:
        if relay.recipient_user_id not in relay_recipients and (actor is None or relay.recipient_user_id != actor.id):
            relay_recipients.append(relay.recipient_user_id)
    if relay_recipients:
        await publish_event(
            db, event_type='lineage.source_changed', summary=summary, recipient_user_ids=relay_recipients,
            drawer_id=None,
            context={'origin_id': str(source_node.origin_id), 'change_kind': change_kind, 'source_version_num': source_node.current_version_num},
            urgency='high' if change_kind in ('retracted', 'deleted') else 'normal', notify_mode='members',
        )
        notified += len(relay_recipients)
    return notified


async def serialize_relay(db: AsyncSession, relay: AssetRelay, viewer: User) -> dict[str, Any]:
    asset = await db.scalar(select(AssetNode).where(AssetNode.tenant_id == relay.tenant_id, AssetNode.id == relay.source_asset_id))
    source_drawer = await db.scalar(select(Drawer).where(Drawer.tenant_id == relay.tenant_id, Drawer.id == relay.source_drawer_id))
    sender = await db.scalar(select(User).where(User.id == relay.sender_user_id))
    recipient = await db.scalar(select(User).where(User.id == relay.recipient_user_id))
    source_label = '[受隐私保护抽屉]'
    title = '[受隐私保护文件]'
    can_view_source = False
    if asset is not None and source_drawer is not None:
        access = await resolve_asset_access(db, viewer, source_drawer, asset)
        can_view_source = access.allows('view_meta')
        if can_view_source:
            title = asset.title
            d_acc = await resolve_drawer_access(db, viewer, source_drawer)
            if d_acc.allows('view_meta'):
                source_label = source_drawer.name
    return {
        'id': str(relay.id),
        'short_code': relay.short_code,
        'source_asset_id': str(relay.source_asset_id),
        'source_version_num': relay.source_version_num,
        'origin_id': str(relay.origin_id),
        'source_drawer_id': str(relay.source_drawer_id),
        'source_drawer_name': source_label,
        'source_asset_title': title,
        'can_view_source': can_view_source,
        'sender_user_id': str(relay.sender_user_id),
        'sender_name': sender.display_name if sender else 'Unknown',
        'recipient_user_id': str(relay.recipient_user_id),
        'recipient_name': recipient.display_name if recipient else 'Unknown',
        'target_drawer_id': str(relay.target_drawer_id) if relay.target_drawer_id else None,
        'forwarded_asset_id': str(relay.forwarded_asset_id) if relay.forwarded_asset_id else None,
        'relay_mode': relay.relay_mode,
        'risk_level': relay.risk_level,
        'recommendation_note': relay.recommendation_note,
        'status': relay.status,
        'feedback_note': relay.feedback_note,
        'share_id': str(relay.share_id) if relay.share_id else None,
        'created_at': relay.created_at,
        'responded_at': relay.responded_at,
        'retracted_at': relay.retracted_at,
    }


async def get_downstream_lineage(
    db: AsyncSession,
    user: User,
    asset: AssetNode,
    *,
    can_manage_org: bool = False,
    agent: bool = False,
    allowed_drawer_ids: set[uuid.UUID] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    acl = await compute_user_acl_filters(
        db, user, allowed_drawer_ids=allowed_drawer_ids, agent=agent,
    ) if agent else None
    stmt = select(AssetNode).where(
        AssetNode.tenant_id == asset.tenant_id,
        AssetNode.origin_id == asset.origin_id,
        AssetNode.id != asset.id,
        AssetNode.is_deleted.is_(False),
    )
    if acl is not None:
        stmt = stmt.where(collection_acl_clause(AssetNode, acl))
    nodes = (await db.execute(stmt.order_by(AssetNode.updated_at.desc()).limit(50))).scalars().all()
    downstream_nodes: list[dict[str, Any]] = []
    for node in nodes:
        drawer = await db.scalar(select(Drawer).where(Drawer.tenant_id == node.tenant_id, Drawer.id == node.drawer_id))
        d_acc = await resolve_drawer_access(db, user, drawer) if drawer is not None else None
        visible = bool(d_acc is not None and d_acc.allows('view_meta'))
        if visible and drawer is not None:
            a_acc = await resolve_asset_access(db, user, drawer, node)
            visible = a_acc.allows('view_meta')
        creator = await db.scalar(select(User).where(User.id == node.created_by))
        if agent and not visible:
            continue
        downstream_nodes.append({
            'asset_id': str(node.id),
            'title': node.title if visible else '[受隐私保护文件]',
            'drawer_id': str(node.drawer_id),
            'drawer_name': drawer.name if visible and drawer is not None else '[受隐私保护抽屉]',
            'derivation_type': node.derivation_type,
            'version_num': node.current_version_num,
            'publish_status': node.publish_status if visible else None,
            'actor_name': (creator.display_name if creator else 'Unknown') if visible else '[受保护]',
            'created_at': node.created_at.isoformat() if node.created_at else None,
            'can_view': visible,
        })
    if agent:
        return downstream_nodes, []
    stmt = select(AssetRelay).where(AssetRelay.tenant_id == asset.tenant_id, AssetRelay.origin_id == asset.origin_id)
    if not can_manage_org:
        stmt = stmt.where((AssetRelay.sender_user_id == user.id) | (AssetRelay.recipient_user_id == user.id))
    relays_rows = (await db.execute(stmt.order_by(AssetRelay.created_at.desc()).limit(100))).scalars().all()
    relays: list[dict[str, Any]] = []
    for relay in relays_rows:
        relays.append(await serialize_relay(db, relay, user))
    return (downstream_nodes, relays)
