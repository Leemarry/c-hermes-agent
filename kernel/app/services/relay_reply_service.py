"""Feishu DM shortcut handling for cross-department relay cards (never active in group chat)."""
from __future__ import annotations

import re
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import AssetNode
from app.models.drawer import Drawer
from app.models.enterprise import AssetRelay
from app.models.org import User
from app.services.permission_service import AuthPrincipal, resolve_asset_access
from app.services.relay_service import adopt_relay, feedback_relay
from app.services.signed_link_service import make_signed_asset_url

RELAY_ADOPT_RE = re.compile(r'^(?:采纳|已采纳|adopt)\s+(r[0-9a-f]{5})$', re.IGNORECASE)
RELAY_FEEDBACK_RE = re.compile(r'^(?:意见|反馈|feedback)\s+(r[0-9a-f]{5})(?:\s+(.+))?$', re.IGNORECASE)
RELAY_PREVIEW_RE = re.compile(r'^(?:预览|看预览|查看|preview)\s+(r[0-9a-f]{5})$', re.IGNORECASE)
BARE_RELAY_RE = re.compile(r'^(r[0-9a-f]{5})$', re.IGNORECASE)


def parse_relay_command(text: str) -> tuple[str, str, str] | None:
    cleaned = (text or '').strip()
    bare = BARE_RELAY_RE.fullmatch(cleaned)
    if bare:
        return ('preview', bare.group(1).lower(), '')
    m = RELAY_ADOPT_RE.fullmatch(cleaned)
    if m:
        return ('adopt', m.group(1).lower(), '')
    m = RELAY_FEEDBACK_RE.fullmatch(cleaned)
    if m:
        return ('feedback', m.group(1).lower(), (m.group(2) or '').strip()[:500])
    m = RELAY_PREVIEW_RE.fullmatch(cleaned)
    if m:
        return ('preview', m.group(1).lower(), '')
    return None


def _reply(content: str, *, tool: str, extra: dict[str, Any] | None = None, status: str = 'ok') -> dict[str, Any]:
    trace: dict[str, Any] = {'tool': tool}
    if extra:
        trace.update(extra)
    return {
        'content': content,
        'citations': [],
        'tool_calls': [trace],
        'grant_ids': [],
        'model_label': '接力快捷指令',
        'status': status,
    }


async def try_handle_relay_reply(
    db: AsyncSession,
    *,
    prompt: str,
    mode: str,
    principal: AuthPrincipal,
) -> dict[str, Any] | None:
    """Handle DM replies '采纳 rxxxxx' / '意见 rxxxxx 内容' / '预览 rxxxxx'. Group chats are rejected."""
    if mode != 'dm_mode':
        return None
    parsed = parse_relay_command(prompt)
    if parsed is None:
        return None
    action, code, note = parsed
    relay = await db.scalar(select(AssetRelay).where(
        AssetRelay.tenant_id == principal.user.tenant_id, AssetRelay.short_code == code,
    ).with_for_update())
    if relay is None:
        return _reply(f'未找到编号 #{code} 的接力记录（可能已撤回或编号有误）。', tool='relay_reply', extra={'action': action, 'short_code': code, 'found': False})

    if action == 'adopt':
        try:
            await adopt_relay(db, relay, principal.user, note=note)
            return _reply(f'已采纳接力 #{code}，已回传提醒给发起人。', tool='relay_adopt', extra={'short_code': code, 'relay_id': str(relay.id)})
        except HTTPException as exc:
            return _reply(f'无法采纳接力 #{code}：{exc.detail}', tool='relay_adopt', extra={'short_code': code}, status='denied')

    if action == 'feedback':
        if not note:
            return _reply(f'请回复：意见 {code} 您的修改意见', tool='relay_feedback', extra={'short_code': code, 'needs_note': True})
        try:
            await feedback_relay(db, relay, principal.user, note)
            return _reply(f'已提交修改意见（#{code}），已回传提醒给发起人。', tool='relay_feedback', extra={'short_code': code, 'relay_id': str(relay.id)})
        except HTTPException as exc:
            return _reply(f'无法提交修改意见 #{code}：{exc.detail}', tool='relay_feedback', extra={'short_code': code}, status='denied')

    if principal.user.id not in (relay.sender_user_id, relay.recipient_user_id):
        return _reply('仅接力发起人或接收人可查看预览。', tool='relay_preview', extra={'short_code': code}, status='denied')
    if relay.status == 'retracted':
        return _reply(f'接力 #{code} 已被撤回，无法查看预览。', tool='relay_preview', extra={'short_code': code}, status='denied')
    asset = await db.scalar(select(AssetNode).where(AssetNode.tenant_id == relay.tenant_id, AssetNode.id == relay.source_asset_id, AssetNode.is_deleted.is_(False)))
    drawer = await db.scalar(select(Drawer).where(Drawer.tenant_id == relay.tenant_id, Drawer.id == relay.source_drawer_id))
    if asset is None or drawer is None:
        return _reply(f'接力 #{code} 的源文件不存在或已被删除。', tool='relay_preview', extra={'short_code': code}, status='not_found')
    access = await resolve_asset_access(db, principal.user, drawer, asset)
    if not access.allows('preview'):
        return _reply(f'您当前无权预览接力 #{code} 的源文件（临时分享可能已过期或被撤回）。', tool='relay_preview', extra={'short_code': code}, status='denied')
    sender = await db.scalar(select(User).where(User.id == relay.sender_user_id))
    preview_url = make_signed_asset_url(asset.id, principal.user.id, kind='preview', ttl_seconds=600)
    risk_label = {'low': '低风险', 'medium': '中风险', 'high': '高风险'}.get(relay.risk_level, relay.risk_level)
    lines = [
        f'【跨部门接力 #{code}】',
        f'文件：《{asset.title}》v{relay.source_version_num}',
        f'发起人：{sender.display_name if sender else "同事"}｜风险：{risk_label}｜状态：{relay.status}',
    ]
    if relay.recommendation_note:
        lines.append(f'推荐语：{relay.recommendation_note}')
    if relay.feedback_note:
        lines.append(f'备注：{relay.feedback_note}')
    if preview_url:
        lines.append(f'10 分钟内有效预览链接：\n{preview_url}')
    lines.append(f'快捷回复：采纳 {code}｜意见 {code} 您的意见')
    return _reply('\n'.join(lines)[:3400], tool='relay_preview', extra={'short_code': code, 'asset_id': str(asset.id)})
