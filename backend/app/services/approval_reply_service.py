"""Deterministic Feishu DM 1/2/3/4 approval replies and card actions (never active in group chat)."""
from __future__ import annotations

import re
import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import AssetNode, AssetVersion, Collection
from app.models.drawer import Drawer
from app.models.org import User
from app.services.governance_service import PENDING_STATUSES, approval_short_code, decide_asset_locked, status_zh
from app.services.permission_service import AuthPrincipal, resolve_drawer_access
from app.services.pipeline_service import clean_review_summary, extract_text_from_blob
from app.services.review_assessment_service import assess_submission_value
from app.services.signed_link_service import make_signed_asset_path, make_signed_asset_url
from app.services.steward_service import StewardAccess
from app.services.storage_service import read_object_bytes

# Anchored strictly so ordinary sentences ("帮我查3个方案") never match.
APPROVAL_CMD_RE = re.compile(r'^([1-4])(?:\s+#?([0-9a-fA-F]{4,8}))?(?:\s+(.+))?$')
BARE_CODE_RE = re.compile(r'^#?([0-9a-fA-F]{6})$')


def parse_approval_command(text: str) -> tuple[str, str | None, str] | None:
    """Parse '1', '1 fe4fd2', '1 fe4fd2 通过', '2 原因', '2 fe4fd2 原因', '3', '4', or bare 'fe4fd2'."""
    cleaned = (text or '').strip()
    bare = BARE_CODE_RE.fullmatch(cleaned)
    if bare:
        return ('3', bare.group(1).lower(), '')
    m = APPROVAL_CMD_RE.fullmatch(cleaned)
    if not m:
        return None
    action = m.group(1)
    maybe_code = m.group(2).lower() if m.group(2) else None
    rest = (m.group(3) or '').strip()
    if action == '2' and maybe_code and not rest and not all(c in '0123456789abcdef' for c in maybe_code):
        return (action, None, maybe_code)
    if action == '1' and rest in ('通过', '同意', '批准'):
        rest = ''
    elif action == '2' and rest == '驳回':
        rest = ''
    return (action, maybe_code, rest)


async def _list_approvable_pending(db: AsyncSession, user: User, allowed_drawer_ids: set[uuid.UUID] | None = None) -> list[tuple[AssetNode, Drawer]]:
    stmt = select(AssetNode).where(
        AssetNode.tenant_id == user.tenant_id,
        AssetNode.publish_status.in_(list(PENDING_STATUSES)),
        AssetNode.is_deleted.is_(False),
    )
    if allowed_drawer_ids is not None:
        if not allowed_drawer_ids:
            return []
        stmt = stmt.where(AssetNode.drawer_id.in_(allowed_drawer_ids))
    assets = (await db.execute(stmt.order_by(AssetNode.created_at.desc()).limit(30))).scalars().all()
    if not assets:
        return []
    drawer_ids = {a.drawer_id for a in assets}
    drawers = {
        d.id: d
        for d in (await db.execute(select(Drawer).where(Drawer.id.in_(drawer_ids)))).scalars().all()
    }
    out: list[tuple[AssetNode, Drawer]] = []
    for a in assets:
        d = drawers.get(a.drawer_id)
        if d is None:
            continue
        acc = await resolve_drawer_access(db, user, d)
        if not acc.allows('approve_access'):
            continue
        is_final = user.global_role == 'super_admin' or d.owner_user_id == user.id
        if a.publish_status == 'pending_stage2' and not is_final:
            continue
        out.append((a, d))
    return out


def _format_pending_choices(items: list[tuple[AssetNode, Drawer]]) -> str:
    lines = [f'当前有 {len(items)} 条待审文件，请带上编号回复：']
    for asset, drawer in items[:6]:
        code = approval_short_code(asset.id)
        lines.append(f'• #{code} [{drawer.name}] 《{asset.title}》（{status_zh(asset.publish_status)}）')
    lines.append('示例：1 #编号｜2 #编号 原因｜3 #编号｜4 #编号')
    return '\n'.join(lines)


async def _load_asset_review_text(asset: AssetNode, version: AssetVersion | None) -> tuple[str, str]:
    meta = asset.extracted_metadata_json or {}
    summary_parts: list[str] = []
    if meta.get('vision_description'):
        summary_parts.append(f"画面理解：{clean_review_summary(str(meta['vision_description']), max_len=240)}")
    if meta.get('ocr_text'):
        summary_parts.append(f"OCR 文字：{clean_review_summary(str(meta['ocr_text']), max_len=240)}")
    if meta.get('text_summary'):
        summary_parts.append(clean_review_summary(str(meta['text_summary']), max_len=240))
    ai_summary = '\n'.join([p for p in summary_parts if p]).strip()
    doc_text = ''
    if version is not None and not asset.mime_type.startswith('image/'):
        try:
            raw = await read_object_bytes(version.minio_object_key)
            doc_text = clean_review_summary(extract_text_from_blob(raw, asset.title, asset.mime_type), max_len=2000)
        except Exception:
            doc_text = ''
    return (ai_summary, doc_text)


async def try_handle_approval_reply(
    db: AsyncSession,
    *,
    prompt: str,
    mode: str,
    principal: AuthPrincipal,
    steward_access: StewardAccess,
) -> dict[str, Any] | None:
    """Handle Feishu DM 1/2/3/4 shortcuts; return None if not an approval command."""
    if mode != 'dm_mode':
        return None
    parsed = parse_approval_command(prompt)
    if parsed is None:
        return None
    action, short_code, note = parsed
    if 'governance:approve_content' not in steward_access.scopes:
        return {
            'content': '当前助手尚未开放「代我审批公共抽屉投稿」权限，所以无法通过飞书处理审批。\n请打开网页「我的助手 → 它能做什么」勾选并保存授权后再试。',
            'citations': [],
            'tool_calls': [{'tool': 'approval_reply', 'denied': 'missing_scope'}],
            'grant_ids': list(steward_access.grant_ids.values()),
            'model_label': '审批快捷指令',
            'status': 'denied_consent',
        }
    scoped_drawers = set(steward_access.scopes.get('governance:approve_content') or set())
    pending = await _list_approvable_pending(db, principal.user, allowed_drawer_ids=scoped_drawers)
    if not pending:
        return {
            'content': '当前没有需要您审批的待审文件。',
            'citations': [],
            'tool_calls': [{'tool': 'approval_reply', 'action': action, 'count': 0}],
            'grant_ids': list(steward_access.grant_ids.values()),
            'model_label': '审批快捷指令',
            'status': 'ok',
        }

    chosen: tuple[AssetNode, Drawer] | None = None
    if short_code:
        matches = [(a, d) for a, d in pending if approval_short_code(a.id).startswith(short_code)]
        if len(matches) == 1:
            chosen = matches[0]
        elif len(matches) > 1:
            return {
                'content': _format_pending_choices(matches),
                'citations': [],
                'tool_calls': [],
                'grant_ids': list(steward_access.grant_ids.values()),
                'model_label': '审批快捷指令',
                'status': 'ok',
            }
        else:
            return {
                'content': f'未找到编号为 #{short_code} 的待审文件（可能已被其他人处理或编号有误）。',
                'citations': [],
                'tool_calls': [],
                'grant_ids': list(steward_access.grant_ids.values()),
                'model_label': '审批快捷指令',
                'status': 'ok',
            }
    elif len(pending) == 1:
        chosen = pending[0]
    else:
        return {
            'content': _format_pending_choices(pending),
            'citations': [],
            'tool_calls': [],
            'grant_ids': list(steward_access.grant_ids.values()),
            'model_label': '审批快捷指令',
            'status': 'ok',
        }

    asset, drawer = chosen
    code = approval_short_code(asset.id)
    if action in ('1', '2'):
        decision = 'approve' if action == '1' else 'reject'
        try:
            res = await decide_asset_locked(
                db,
                asset_id=asset.id,
                decision=decision,
                note=note or ('飞书私聊审批通过' if decision == 'approve' else '飞书私聊审批驳回'),
                principal=principal,
            )
            skip_hint = '（总监管直接跳过初审完成终审）' if res.get('skipped_stage1') else ''
            reply_text = f"已处理《{res['title']}》（#{code}）：{res['status_label']}{skip_hint}。"
            if res.get('note'):
                reply_text += f"\n备注：{res['note']}"
        except HTTPException as exc:
            reply_text = f'无法处理《{asset.title}》（#{code}）：{exc.detail}'
        return {
            'content': reply_text,
            'citations': [],
            'tool_calls': [{'tool': 'governance_decide_content', 'decision': decision, 'asset_id': str(asset.id)}],
            'grant_ids': list(steward_access.grant_ids.values()),
            'model_label': '审批快捷指令',
            'status': 'ok',
        }

    version = (
        await db.scalar(select(AssetVersion).where(AssetVersion.id == asset.current_version_id))
        if asset.current_version_id
        else None
    )
    uploader = await db.scalar(select(User).where(User.id == asset.created_by))
    ai_summary, doc_text = await _load_asset_review_text(asset, version)
    preview_url = make_signed_asset_url(asset.id, principal.user.id, kind='preview', ttl_seconds=600)
    media: list[dict[str, str]] = []
    if version is not None and version.thumbnail_object_key:
        media.append({
            'kind': 'image',
            'signed_path': make_signed_asset_path(asset.id, principal.user.id, kind='thumbnail', ttl_seconds=600),
            'title': asset.title,
        })

    if action == '3':
        meta = asset.extracted_metadata_json or {}
        assessment = meta.get('review_assessment') if isinstance(meta.get('review_assessment'), dict) else None
        lines = [
            f'【待审详情 #{code}】',
            f'抽屉：{drawer.name}',
            f'文件：《{asset.title}》（v{asset.current_version_num}，{status_zh(asset.publish_status)}）',
            f"上传人：{uploader.display_name if uploader else '员工'}",
        ]
        if asset.tags_json:
            lines.append('标签：' + ' '.join(f'#{t}' for t in asset.tags_json[:5]))
        if assessment:
            lines.append(f"内容：{assessment.get('content_brief') or ''}")
            lines.append(f"与本库匹配：{assessment.get('kb_match_label') or ''}")
            if assessment.get('stars_text'):
                lines.append(f"建议：{assessment['stars_text']} {assessment.get('recommendation_label') or ''} — {assessment.get('reason') or ''}")
        elif ai_summary and not asset.mime_type.startswith('image/'):
            lines.append(ai_summary[:320])
        if doc_text:
            lines.append(f'正文预览（前 2000 字）：\n{doc_text[:1800]}')
        if preview_url:
            lines.append(f'10 分钟内有效预览链接：\n{preview_url}')
        if media:
            lines.append('（缩略图已同步发送至当前对话）')
        lines.append(f'\n快捷回复：1 {code}｜2 {code} 原因｜4 {code}')
        return {
            'content': '\n'.join(lines)[:3400],
            'media': media,
            'citations': [],
            'tool_calls': [{'tool': 'approval_preview', 'asset_id': str(asset.id)}],
            'grant_ids': list(steward_access.grant_ids.values()),
            'model_label': '审批详情',
            'status': 'ok',
        }

    # action == '4': KB-grounded value assessment using dynamic drawer review prompt
    col_name = ''
    if asset.collection_id:
        col = await db.scalar(select(Collection).where(Collection.id == asset.collection_id))
        col_name = col.name if col else ''
    source_text = '\n\n'.join([p for p in [ai_summary, doc_text[:6000]] if p]).strip()
    if not source_text:
        source_text = f'文件名：{asset.title}，类型：{asset.mime_type}，暂无可提取正文。'
    assessment = await assess_submission_value(
        db,
        drawer=drawer,
        asset=asset,
        version=version,
        extracted_text=source_text,
        collection_name=col_name,
    )
    await db.commit()
    refs = assessment.get('matched_refs') or []
    rule_label = {
        'drawer': '本抽屉自定义规则',
        'tenant': '全局自定义模板',
    }.get(str(assessment.get('criteria_source') or ''), '系统默认规则')
    lines = [
        f'【入库价值评估 #{code}】《{asset.title}》',
        f"内容：{assessment.get('content_brief') or '暂无'}",
        f"与本库匹配：{assessment.get('kb_match_label') or '未知'}" + (f"（参考：{'、'.join(refs)}）" if refs else ''),
        f"建议星级：{assessment.get('stars_text') or ''} {assessment.get('recommendation_label') or ''}",
        f"评估理由：{assessment.get('reason') or ''}",
        f'评估依据：{rule_label}',
    ]
    if preview_url:
        lines.append(f'10 分钟内有效预览链接：{preview_url}')
    lines.append(f'\n快捷回复：1 {code} 通过｜2 {code} 原因 驳回')
    return {
        'content': '\n'.join(lines),
        'citations': [],
        'tool_calls': [{'tool': 'approval_ai_summary', 'asset_id': str(asset.id)}],
        'grant_ids': list(steward_access.grant_ids.values()),
        'model_label': 'AI 价值评估',
        'status': 'ok',
    }
