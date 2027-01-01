"""Multi-mount Feishu bridge. One private Hermes process per organization mount, no Hub DB access.

Each assistant mount owns its own encrypted credential file under ``HERMES_HOME/bots/<mount_id>.enc``
and its own Hermes/Feishu WebSocket connection. The per-mount Agent Token is resolved from the Hub
through an internal service-key protected endpoint (never persisted in HERMES_HOME).
"""
from __future__ import annotations; import asyncio, base64, hashlib, io, json, logging, os, re, secrets
from contextlib import asynccontextmanager; from pathlib import Path; from time import monotonic; from urllib.parse import urlsplit
from uuid import UUID, uuid4; import httpx, qrcode; from cryptography.fernet import Fernet; from event_bridge import EventBridge
from gateway.config import PlatformConfig; from feishu import adapter as hermes; from qrcode.image.pure import PyPNGImage
from starlette.applications import Starlette; from starlette.responses import JSONResponse, Response; from starlette.routing import Route
logger = logging.getLogger(__name__); TOKEN_HASH_RE = re.compile('^[0-9a-f]{64}$'); DEFAULT_HUB_URL = 'http://localhost:8100'; PAIR_RE = re.compile(r'^/bind\s+(\d{6})$'); SHORT_CODE_RE = re.compile(r'^[0-9a-f]{4,8}$')
CARD_CMD_MAP = {'approve': '1', 'reject': '2', 'preview': '3', 'summary': '4', 'relay_adopt': '采纳', 'relay_feedback': '意见', 'relay_preview': '预览'}
RELAY_SHORT_CODE_RE = re.compile('^r[0-9a-f]{5}$')

def _safe_card_text(raw, limit=180) -> str:
    return str(raw or '').replace('<', '＜').replace('>', '＞').replace('@', '＠').strip()[:limit]

def build_approval_card(card: dict) -> dict | None:
    """Build a Feishu Interactive Card JSON with 4 clickable approval buttons."""
    code = str(card.get('short_code') or '').strip().lower()
    if not SHORT_CODE_RE.fullmatch(code):
        return None
    stage = _safe_card_text(card.get('stage_label') or '待审核', 20)
    drawer_name = _safe_card_text(card.get('drawer_name') or '', 80)
    title = _safe_card_text(card.get('title') or '', 100)
    uploader = _safe_card_text(card.get('uploader_name') or '', 40)
    tags = [_safe_card_text(t, 20) for t in (card.get('tags') or [])[:4] if str(t).strip()]
    brief = _safe_card_text(card.get('content_brief') or card.get('summary') or '', 100)
    match_label = _safe_card_text(card.get('kb_match_label') or '', 24)
    refs = [_safe_card_text(r, 24) for r in (card.get('matched_refs') or [])[:3] if str(r).strip()]
    stars_val = card.get('stars')
    stars_int = int(stars_val) if isinstance(stars_val, int) and 1 <= stars_val <= 5 else None
    stars_str = _safe_card_text(card.get('stars_text') or (('★' * stars_int + '☆' * (5 - stars_int)) if stars_int else ''), 10)
    rec_label = _safe_card_text(card.get('recommendation_label') or '', 24)
    reason = _safe_card_text(card.get('reason') or '', 110)
    lines = [
        f'**抽屉**：{drawer_name}',
        f'**文件**：{title}（{uploader}）',
    ]
    if brief:
        lines.append(f'**内容**：{brief}')
    if match_label:
        ref_str = f"（参考：{'、'.join(refs)}）" if refs else ''
        lines.append(f'**与本库匹配**：{match_label}{ref_str}')
    if stars_str and rec_label:
        reason_str = f' — {reason}' if reason else ''
        lines.append(f'**建议**：{stars_str} {rec_label}{reason_str}')
    elif tags:
        lines.append('**标签**：' + ' '.join(f'#{t}' for t in tags))
    header_title = f'{stage} #{code}' + (f' · {stars_str}' if stars_str else '')
    if stars_int is not None and stars_int <= 2:
        template = 'red'
    elif '终审' in stage or stars_int == 3:
        template = 'orange'
    elif stars_int is not None and stars_int >= 4:
        template = 'green'
    else:
        template = 'wathet'
    return {
        'config': {'wide_screen_mode': True},
        'header': {
            'template': template,
            'title': {'tag': 'plain_text', 'content': header_title},
        },
        'elements': [
            {'tag': 'div', 'text': {'tag': 'lark_md', 'content': '\n'.join(lines)}},
            {
                'tag': 'action',
                'actions': [
                    {'tag': 'button', 'text': {'tag': 'plain_text', 'content': '通过'}, 'type': 'primary', 'value': {'cmd': 'approve', 'short_code': code}},
                    {'tag': 'button', 'text': {'tag': 'plain_text', 'content': '驳回'}, 'type': 'danger', 'value': {'cmd': 'reject', 'short_code': code}},
                    {'tag': 'button', 'text': {'tag': 'plain_text', 'content': '看缩略图 / 短链'}, 'type': 'default', 'value': {'cmd': 'preview', 'short_code': code}},
                    {'tag': 'button', 'text': {'tag': 'plain_text', 'content': 'AI 要点'}, 'type': 'default', 'value': {'cmd': 'summary', 'short_code': code}},
                ],
            },
            {'tag': 'note', 'elements': [{'tag': 'plain_text', 'content': f'也可直接回复：1 {code} 通过｜2 {code} 理由 驳回｜3 {code} 详情｜4 {code} 要点'}]},
        ],
    }

def build_relay_card(card: dict) -> dict | None:
    """Build a Feishu Interactive Card JSON for cross-department relay (independent card_type)."""
    code = str(card.get('short_code') or '').strip().lower()
    if card.get('card_type', 'relay') != 'relay' or not RELAY_SHORT_CODE_RE.fullmatch(code):
        return None
    sender = _safe_card_text(card.get('sender_name') or '同事', 40)
    source_drawer = _safe_card_text(card.get('source_drawer_name') or '[受隐私保护抽屉]', 80)
    title = _safe_card_text(card.get('title') or '', 100)
    version_num = card.get('version_num')
    version_label = f'v{int(version_num)}' if isinstance(version_num, int) and version_num > 0 else ''
    risk = str(card.get('risk_level') or 'low')
    risk_label = _safe_card_text(card.get('risk_label') or {'high': '高风险', 'medium': '中风险', 'low': '低风险'}.get(risk, '低风险'), 12)
    note = _safe_card_text(card.get('recommendation_note') or '', 160)
    origin_summary = _safe_card_text(card.get('origin_summary') or '', 120)
    lines = [
        f'**发起人**：{sender}',
        f'**来源**：{source_drawer}',
        f'**文件**：{title}{("（" + version_label + "）") if version_label else ""}',
        f'**风险等级**：{risk_label}',
    ]
    if note:
        lines.append(f'**推荐语**：{note}')
    if origin_summary:
        lines.append(f'**来源血缘**：{origin_summary}')
    template = 'red' if risk == 'high' else ('orange' if risk == 'medium' else 'green')
    header_title = f'跨部门接力 #{code} · {risk_label}'
    return {
        'config': {'wide_screen_mode': True},
        'header': {
            'template': template,
            'title': {'tag': 'plain_text', 'content': header_title},
        },
        'elements': [
            {'tag': 'div', 'text': {'tag': 'lark_md', 'content': '\n'.join(lines)}},
            {
                'tag': 'action',
                'actions': [
                    {'tag': 'button', 'text': {'tag': 'plain_text', 'content': '已采纳'}, 'type': 'primary', 'value': {'cmd': 'relay_adopt', 'short_code': code}},
                    {'tag': 'button', 'text': {'tag': 'plain_text', 'content': '提修改意见'}, 'type': 'default', 'value': {'cmd': 'relay_feedback', 'short_code': code}},
                    {'tag': 'button', 'text': {'tag': 'plain_text', 'content': '看预览短链'}, 'type': 'default', 'value': {'cmd': 'relay_preview', 'short_code': code}},
                ],
            },
            {'tag': 'note', 'elements': [{'tag': 'plain_text', 'content': f'回复：采纳 {code}｜意见 {code} 修改意见｜预览 {code}；网页工作台可转发本部门抽屉'}]},
        ],
    }

async def send_interactive_card(credentials: dict, chat_id: str, card_payload: dict) -> bool:
    try:
        async with httpx.AsyncClient(base_url='https://open.feishu.cn/open-apis/', timeout=10) as client:
            auth = await client.post('auth/v3/tenant_access_token/internal', json={key: credentials[key] for key in ('app_id', 'app_secret')})
            token = auth.raise_for_status().json()['tenant_access_token']
            resp = await client.post(
                'im/v1/messages',
                headers={'Authorization': 'Bearer ' + token},
                params={'receive_id_type': 'chat_id'},
                json={'receive_id': chat_id, 'msg_type': 'interactive', 'content': json.dumps(card_payload, ensure_ascii=False)},
            )
            body = resp.json() if resp.content else {}
            if resp.status_code == 200 and body.get('code') == 0:
                return True
            logger.warning('feishu interactive card failed code=%s', body.get('code'))
    except Exception:
        logger.warning('feishu interactive card exception chat=%s', chat_id)
    return False

async def send_idempotent_text(credentials: dict, chat_id: str, text: str, delivery_id: str) -> bool:
    try:
        async with httpx.AsyncClient(base_url='https://open.feishu.cn/open-apis/', timeout=10) as client:
            auth = await client.post('auth/v3/tenant_access_token/internal', json={key: credentials[key] for key in ('app_id', 'app_secret')})
            token = auth.raise_for_status().json()['tenant_access_token']
            response = await client.post(
                'im/v1/messages',
                headers={'Authorization': 'Bearer ' + token},
                params={'receive_id_type': 'chat_id'},
                json={'receive_id': chat_id, 'msg_type': 'text',
                      'content': json.dumps({'text': text}, ensure_ascii=False), 'uuid': delivery_id},
            )
            body = response.json() if response.content else {}
            if response.status_code == 200 and body.get('code') == 0:
                return True
            logger.warning('feishu idempotent push failed code=%s', body.get('code'))
    except Exception:
        logger.warning('feishu idempotent push exception chat=%s', chat_id)
    return False

class TokenMismatch(Exception):
    """Raised when stored credentials belong to a different mount token."""

from gateway.platform_registry import PlatformEntry, platform_registry
from feishu.register import platform_kwargs

platform_registry.register(PlatformEntry(**platform_kwargs()))


class GroupBot(hermes.FeishuAdapter):
    """Reuse Hermes WebSocket, identity, deduplication and send, with only one inbound event."""

    def __init__(self, credentials, *, runtime_token: tuple[str, str] | None):
        super().__init__(PlatformConfig(enabled=True, extra={'app_id': credentials['app_id'], 'app_secret': credentials['app_secret'], 'domain': 'feishu', 'connection_mode': 'websocket'}))
        self.mount = credentials['mount_id']; self.identity = credentials['bot_open_id']; self.credentials = credentials; self._loop = None
        if runtime_token:
            token, tenant_id = runtime_token
            self.bridge = EventBridge(hub_url=_hub_base(), token=token, tenant_id=tenant_id, assistant_id=self.mount)
        else:
            self.bridge = None
        self.enabled = True

    def _build_event_handler(self):
        return (
            hermes.EventDispatcherHandler.builder('', '')
            .register_p2_im_message_receive_v1(self._on_message_event)
            .register_p2_card_action_trigger(self._on_card_action)
            .build()
        )

    def _on_card_action(self, data):
        from lark_oapi.event.callback.model.p2_card_action_trigger import CallBackToast, P2CardActionTriggerResponse
        toast_resp = P2CardActionTriggerResponse({'toast': {'type': 'info', 'content': '已收到，正在处理…'}})
        if not self.enabled or self.bridge is None:
            return P2CardActionTriggerResponse({'toast': {'type': 'warning', 'content': '助手当前离线，请稍后再试'}})
        try:
            event = data.event
            operator_id = event.operator.open_id
            chat_id = event.context.open_chat_id
            val = event.action.value or {}
            cmd = str(val.get('cmd') or '')
            short_code = str(val.get('short_code') or '').lower()
        except Exception:
            return P2CardActionTriggerResponse({'toast': {'type': 'error', 'content': '卡片参数无效'}})
        num = CARD_CMD_MAP.get(cmd)
        code_ok = bool(SHORT_CODE_RE.fullmatch(short_code)) or (cmd.startswith('relay_') and bool(RELAY_SHORT_CODE_RE.fullmatch(short_code)))
        if not num or not code_ok or not operator_id or not chat_id:
            return P2CardActionTriggerResponse({'toast': {'type': 'error', 'content': '按钮指令无效'}})
        prompt = f'{num} {short_code}'
        context = {'platform': 'feishu_dm', 'external_chat_id': chat_id, 'sender_external_id': operator_id, 'target_mount_id': self.mount}
        if self._loop is not None and not self._loop.is_closed():
            asyncio.run_coroutine_threadsafe(self._dispatch_card_command(context, prompt, chat_id, str(data.header.event_id)), self._loop)
        return toast_resp

    async def _dispatch_card_command(self, context: dict, prompt: str, chat_id: str, event_id: str):
        try:
            result = await asyncio.to_thread(self.bridge.ask_runtime, context, prompt, event_id=event_id)
            reply_text = str(result.get('content') or '已处理。').replace('<', '＜').replace('>', '＞').replace('@', '＠')
            await self.send(chat_id, reply_text[:3500])
            media = result.get('media') if isinstance(result, dict) else None
            if isinstance(media, list) and media:
                await send_media_items(self.credentials, chat_id, media)
        except PermissionError:
            await self.send(chat_id, '无权通过卡片操作审批，请先在网页「我的助手」确认授权。')
        except Exception:
            logger.warning('card action dispatch failed mount=%s', self.mount)
            await self.send(chat_id, '卡片指令处理失败，请稍后重试或直接回复编号。')

    async def _handle_message_event_data(self, data):
        if self._loop is None:
            self._loop = asyncio.get_running_loop()
        event = data.event; message, sender = (event.message, event.sender)
        chat_type = getattr(message, 'chat_type', None)
        if not self.enabled or self.bridge is None or (not message) or (not sender) or (sender.sender_type != 'user') or (not sender.sender_id) or (not sender.sender_id.open_id) or (chat_type not in ('group', 'p2p')) or (message.message_type != 'text') or (not message.chat_id) or (not message.message_id):
            return
        is_dm = chat_type == 'p2p'
        keys = [m.key for m in message.mentions or [] if m.id and m.id.open_id == self.identity and m.key]
        if (not is_dm and not keys) or await self._is_duplicate(message.message_id):
            return
        platform = 'feishu_dm' if is_dm else 'feishu_group'
        context = {'platform': platform, 'external_chat_id': message.chat_id, 'sender_external_id': sender.sender_id.open_id, 'target_mount_id': self.mount}
        try:
            query = json.loads(message.content)['text']
            for key in keys:
                query = query.replace(key, '')
            query = query.strip()[:4000]
            if not query:
                return
            if is_dm:
                matched = PAIR_RE.fullmatch(query)
                if matched:
                    ok, pair_msg = await asyncio.to_thread(pair_feishu_dm, self.mount, matched.group(1), sender.sender_id.open_id, message.chat_id)
                    if self.enabled:
                        await self.send(message.chat_id, pair_msg, reply_to=message.message_id)
                    return
            result = await asyncio.to_thread(self.bridge.ask_runtime, context, query, event_id=message.message_id)
            reply_text = str(result.get('content') or '').strip()
        except PermissionError as exc:
            logger.warning('feishu message denied platform=%s mount=%s chat=%s sender=%s err=%s', platform, self.mount, message.chat_id, sender.sender_id.open_id, exc)
            if self.enabled:
                hint = (
                    '已收到消息，但此飞书私聊尚未完成认领授权。\n'
                    '• 如果你是该助手拥有者：打开网页「我的助手 → 飞书机器人」，点「生成 6 位配对码」，再把 /bind 123456 发给我即可直接对话。\n'
                    '• 如果你是其他员工：请管理员在「管理后台 → 通道与日志」授权后再试，或新建你自己的助手。'
                    if is_dm
                    else f'已收到消息，但当前群尚未完成授权绑定（chat_id: {message.chat_id}）。\n'
                    '请管理员在「管理后台 → 通道与日志」绑定该群与允许公开检索的抽屉白名单（群聊绝不会读取任何人的个人私有抽屉）。'
                )
                await self.send(message.chat_id, hint, reply_to=message.message_id)
            return
        except (RuntimeError, ValueError, KeyError, TypeError, OSError) as exc:
            logger.warning('feishu runtime ask failed platform=%s mount=%s err=%s', platform, self.mount, exc)
            if self.enabled:
                await self.send(message.chat_id, '已收到消息，但调用中枢大模型服务暂时失败，请稍后重试或检查模型池配置。', reply_to=message.message_id)
            return
        if self.enabled:
            reply_text = (reply_text or '已收到消息，但当前没有生成可回复内容。').replace('<', '＜').replace('>', '＞').replace('@', '＠')
            await self.send(message.chat_id, reply_text[:3500], reply_to=message.message_id)
            media = result.get('media') if isinstance(result, dict) else None
            if isinstance(media, list) and media:
                await send_media_items(self.credentials, message.chat_id, media)

async def send_media_items(credentials: dict, chat_id: str, media: list) -> int:
    """Fetch Hub-signed media/artifact paths (strictly relative, no SSRF) and send as Feishu image or file messages."""
    sent = 0
    safe_items = []
    allowed_prefixes = ('/api/v1/assets/', '/api/v1/stewards/runtime/artifacts/')
    for item in media[:3]:
        if not isinstance(item, dict):
            continue
        kind = str(item.get('kind') or 'file').strip().lower()
        if kind not in ('image', 'file'):
            kind = 'file'
        path = str(item.get('signed_path') or '').strip()
        if not any(path.startswith(p) for p in allowed_prefixes) or '..' in path or '://' in path or '@' in path or any(c.isspace() for c in path):
            logger.warning('skip unsafe media path in feishu reply')
            continue
        title = str(item.get('title') or ('preview.webp' if kind == 'image' else 'artifact.bin'))[:120]
        mime = str(item.get('mime_type') or ('image/webp' if kind == 'image' else 'application/octet-stream'))[:120]
        safe_items.append((kind, path, title, mime))
    if not safe_items:
        return 0
    try:
        async with httpx.AsyncClient(timeout=25, trust_env=False) as hub_client:
            blobs = []
            for kind, path, title, mime in safe_items:
                resp = await hub_client.get(_hub_base() + path)
                if resp.status_code == 200 and resp.content and len(resp.content) <= 10 * 1024 * 1024:
                    blobs.append((kind, resp.content, title, mime))
        if not blobs:
            return 0
        async with httpx.AsyncClient(base_url='https://open.feishu.cn/open-apis/', timeout=30) as fs_client:
            auth = await fs_client.post('auth/v3/tenant_access_token/internal', json={key: credentials[key] for key in ('app_id', 'app_secret')})
            token = auth.raise_for_status().json()['tenant_access_token']
            headers = {'Authorization': 'Bearer ' + token}
            for kind, data, title, mime in blobs:
                if kind == 'image':
                    up = await fs_client.post(
                        'im/v1/images',
                        headers=headers,
                        data={'image_type': 'message'},
                        files={'image': (title, data, mime)},
                    )
                    up_body = up.raise_for_status().json()
                    image_key = (up_body.get('data') or {}).get('image_key')
                    if up_body.get('code') != 0 or not image_key:
                        continue
                    msg = await fs_client.post(
                        'im/v1/messages',
                        headers=headers,
                        params={'receive_id_type': 'chat_id'},
                        json={'receive_id': chat_id, 'msg_type': 'image', 'content': json.dumps({'image_key': image_key})},
                    )
                else:
                    up = await fs_client.post(
                        'im/v1/files',
                        headers=headers,
                        data={'file_type': 'stream', 'file_name': title},
                        files={'file': (title, data, mime)},
                    )
                    up_body = up.raise_for_status().json()
                    file_key = (up_body.get('data') or {}).get('file_key')
                    if up_body.get('code') != 0 or not file_key:
                        continue
                    msg = await fs_client.post(
                        'im/v1/messages',
                        headers=headers,
                        params={'receive_id_type': 'chat_id'},
                        json={'receive_id': chat_id, 'msg_type': 'file', 'content': json.dumps({'file_key': file_key})},
                    )
                if msg.status_code == 200 and msg.json().get('code') == 0:
                    sent += 1
    except Exception:
        logger.warning('feishu send_media_items failed chat=%s', chat_id)
    return sent

async def list_chats(credentials):
    async with httpx.AsyncClient(base_url='https://open.feishu.cn/open-apis/', timeout=10) as client:
        auth = await client.post('auth/v3/tenant_access_token/internal', json={key: credentials[key] for key in ('app_id', 'app_secret')})
        headers = {'Authorization': 'Bearer ' + auth.raise_for_status().json()['tenant_access_token']}; params = {'page_size': 100}
        chats = {}; seen = set()
        while True:
            page = await client.get('im/v1/chats', headers=headers, params=params); body = page.raise_for_status().json()
            if body['code'] != 0:
                raise ValueError
            data = body['data']
            for chat in data.get('items') or []:
                if chat.get('chat_mode') == 'p2p' or chat.get('chat_status') in ('dissolved', 'closed'):
                    continue
                cid = chat['chat_id']; chats[cid] = {'chat_id': cid, 'name': chat.get('name') or cid}
            if not data.get('has_more'):
                return list(chats.values())
            cursor = data['page_token']
            if not cursor or cursor in seen:
                raise ValueError
            seen.add(cursor)
            params['page_token'] = cursor

def begin_scan():
    hermes._init_registration('feishu'); info = hermes._begin_registration('feishu'); url = urlsplit(info['qr_url'])
    if url.scheme != 'https' or url.hostname not in {'open.feishu.cn', 'accounts.feishu.cn'}:
        raise ValueError
    image = io.BytesIO(); qrcode.make(info['qr_url'], image_factory=PyPNGImage).save(image)
    return (info, base64.b64encode(image.getvalue()).decode('ascii'))

def reply(status=200, **body):
    return JSONResponse(body, status_code=status, headers={'Cache-Control': 'no-store'})

def _hub_base() -> str:
    return (os.getenv('DRAWER_HUB_URL') or DEFAULT_HUB_URL).strip().rstrip('/') or DEFAULT_HUB_URL

def _service_headers() -> dict[str, str]:
    return {'X-FEISHU-SERVICE-KEY': os.getenv('HERMES_AGENT_KEY') or os.getenv('HERMES_FEISHU_KEY', '')}

def resolve_runtime_token(mount_id: str, token_hash: str | None) -> tuple[str, str] | None:
    if not token_hash or not TOKEN_HASH_RE.fullmatch(token_hash):
        return None
    try:
        mount_id = str(UUID(mount_id))
        with httpx.Client(timeout=10, trust_env=False, follow_redirects=False) as client:
            resp = client.get(f'{_hub_base()}/api/v1/agents/hub/internal/runtime-token/{mount_id}', headers=_service_headers())
        if resp.status_code != 200:
            return None
        data = resp.json()
        if not isinstance(data, dict) or data.get('mount_id') != mount_id or data.get('token_hash') != token_hash:
            return None
        value = data.get('runtime_token')
        if isinstance(value, str) and value and secrets.compare_digest(hashlib.sha256(value.encode()).hexdigest(), token_hash):
            return value, str(UUID(str(data.get('tenant_id'))))
    except (httpx.HTTPError, ValueError):
        return None
    return None


def pair_feishu_dm(mount_id: str, code: str, external_user_id: str, external_chat_id: str) -> tuple[bool, str]:
    """Consume a 6-digit pairing code through the Hub internal endpoint."""
    try:
        with httpx.Client(timeout=10, trust_env=False) as client:
            resp = client.post(
                f'{_hub_base()}/api/v1/agents/hub/internal/feishu-pair',
                headers=_service_headers(),
                json={'mount_id': mount_id, 'code': code, 'external_user_id': external_user_id, 'external_chat_id': external_chat_id},
            )
        data = resp.json() if resp.content else {}
        if resp.status_code == 200:
            return (True, f"配对成功！已将当前飞书私聊绑定给「{data.get('user_name') or '本人'}」的助手「{data.get('mount_name') or ''}」（当前可访问 {data.get('drawers_count', 0)} 个授权抽屉）。\n现在直接发消息就可以开始对话了。")
        detail = data.get('detail') if isinstance(data, dict) else ''
        return (False, str(detail or f'配对失败（HTTP {resp.status_code}），请在网页重新生成配对码后再试。'))
    except (httpx.HTTPError, ValueError):
        return (False, '配对请求暂时无法连接中枢，请稍后再试。')

class Connector:
    """Per-mount Feishu bot state: one pending QR session and one linked bot at most."""

    def __init__(self, mount_id: str, path: Path, key: str, token_hash: str | None=None):
        self.mount_id = mount_id; self.path = path; self.cipher = Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest()))
        self.saved = json.loads(self.cipher.decrypt(path.read_bytes())) if path.exists() else None
        if self.saved is not None:
            saved_mount = str(self.saved.get('mount_id') or ''); saved_hash = str(self.saved.get('token_hash') or '')
            if saved_mount != mount_id:
                raise TokenMismatch('Stored Feishu connection belongs to another mount')
            if token_hash is not None and (not secrets.compare_digest(saved_hash, token_hash)):
                raise TokenMismatch('Stored Feishu connection belongs to another mount token')
            self.token_hash = saved_hash
        else:
            self.token_hash = token_hash or ''
        self.bot = self.pending = None; self.lock = asyncio.Lock()

    def matches(self, token_hash: str) -> bool:
        return bool(self.token_hash) and secrets.compare_digest(self.token_hash, token_hash)

    def expire(self, sid):
        if self.pending and self.pending['id'] == sid and (self.pending['expires'] <= monotonic()):
            self.pending = None

    async def start(self):
        if not self.saved:
            return
        runtime_token = await asyncio.to_thread(resolve_runtime_token, self.mount_id, self.saved.get('token_hash'))
        if runtime_token is None:
            logger.warning('no runtime token resolved for mount=%s; bot stays silent', self.mount_id)
        self.bot = GroupBot(self.saved, runtime_token=runtime_token)
        if not await self.bot.connect():
            await self.stop()

    async def stop(self):
        if self.bot:
            self.bot.enabled = False; await self.bot.disconnect(); self.bot = None

    def status(self, **extra):
        if not self.saved:
            return reply(state='idle')
        ws = getattr(self.bot, '_ws_client', None)
        return reply(state='linked', app_id=self.saved['app_id'], bot_name=self.saved['bot_name'], online=getattr(ws, '_conn', None) is not None, **extra)

    async def manage(self, mount, command):
        action = command['action']
        if self.saved and self.saved['mount_id'] != mount:
            return reply(403)
        if action == 'status':
            return self.status()
        if action == 'unlink':
            await self.stop(); self.path.unlink(missing_ok=True); self.saved = self.pending = None; return self.status()
        if self.saved:
            if action != 'chats':
                return reply(409)
            try:
                chats = await asyncio.wait_for(list_chats(self.saved), timeout=25)
            except (TimeoutError, httpx.HTTPError, KeyError, ValueError, TypeError):
                return reply(424)
            return self.status(chats=chats)
        if action in ('scan', 'verify'):
            self.pending = None; sid = str(uuid4())
            if action == 'scan':
                info, png = await asyncio.to_thread(begin_scan); ttl = min(int(info['expire_in']), 600)
                interval = max(2, int(info['interval'])); asyncio.get_running_loop().call_later(ttl + 1, self.expire, sid)
                self.pending = {'id': sid, 'mount': mount, 'expires': monotonic() + ttl, 'next_poll': monotonic() + interval, 'interval': interval, 'device_code': info['device_code']}
                return reply(state='waiting', session_id=sid, qr_png=png, expires_in=ttl, interval=interval)
            return await self.verify(sid, mount, command['app_id'], command['app_secret'])
        session = self.pending
        if not session or session['id'] != command.get('session_id') or session['mount'] != mount:
            return reply(410)
        if monotonic() >= session['expires']:
            self.pending = None; return reply(410)
        if action == 'cancel':
            self.pending = None; return self.status()
        if action == 'confirm' and 'credentials' in session:
            credentials = session['credentials']; self.path.parent.mkdir(mode=448, parents=True, exist_ok=True)
            tmp = self.path.with_suffix('.tmp'); tmp.write_bytes(self.cipher.encrypt(json.dumps(credentials).encode()))
            tmp.replace(self.path); self.saved, self.pending = (credentials, None); await self.start(); return self.status()
        if action != 'poll' or 'device_code' not in session:
            return reply(409)
        if monotonic() >= session['next_poll']:
            result = await asyncio.to_thread(hermes._post_registration, hermes._accounts_base_url('feishu'), {'action': 'poll', 'device_code': session['device_code'], 'tp': 'ob_app'})
            if monotonic() >= session['expires'] or result.get('error') in ('expired_token', 'access_denied'):
                self.pending = None; return reply(410)
            if result.get('client_id') and result.get('client_secret'):
                self.pending = None; return await self.verify(session['id'], mount, result['client_id'], result['client_secret'])
            if result.get('error') == 'slow_down':
                session['interval'] += 5
            session['next_poll'] = monotonic() + session['interval']
        return reply(state='waiting', session_id=session['id'], interval=session['interval'], expires_in=max(0, int(session['expires'] - monotonic())))

    async def verify(self, sid, mount, app_id, secret):
        info = await asyncio.to_thread(hermes._probe_bot_http, app_id, secret, 'feishu')
        if not info or not info.get('bot_open_id'):
            return reply(422)
        name = info.get('bot_name') or app_id; asyncio.get_running_loop().call_later(301, self.expire, sid)
        self.pending = {'id': sid, 'mount': mount, 'expires': monotonic() + 300, 'credentials': {'app_id': app_id, 'app_secret': secret, 'mount_id': mount, 'bot_name': name, 'bot_open_id': info['bot_open_id'], 'token_hash': self.token_hash}}
        return reply(state='ready', session_id=sid, bot_name=name, app_id=app_id, expires_in=300)

class FeishuBots:
    """Registry of per-mount connectors backed by ``HERMES_HOME/bots/<mount_id>.enc``."""

    def __init__(self, home: Path, key: str):
        self.home = home; self.key = key; self.bots_dir = home / 'bots'; self.connectors: dict[str, Connector] = {}
        self._locks: dict[str, asyncio.Lock] = {}; self._load_existing()

    def _load_existing(self):
        self.bots_dir.mkdir(mode=448, parents=True, exist_ok=True)
        for path in sorted(self.bots_dir.glob('*.enc')):
            mount = path.stem
            try:
                UUID(mount)
            except ValueError:
                continue
            try:
                connector = Connector(mount, path, self.key)
            except Exception:
                logger.warning('skip unreadable Feishu credential file for mount=%s', mount); continue
            self.connectors[mount] = connector

    def _lock_for(self, mount: str) -> asyncio.Lock:
        lock = self._locks.get(mount)
        if lock is None:
            lock = asyncio.Lock(); self._locks[mount] = lock
        return lock

    async def start(self):
        for connector in list(self.connectors.values()):
            async with self._lock_for(connector.mount_id):
                await connector.start()

    async def stop_all(self):
        for connector in list(self.connectors.values()):
            async with self._lock_for(connector.mount_id):
                await connector.stop()

    async def manage(self, mount: str, token_hash: str, command: dict):
        async with self._lock_for(mount):
            connector = self.connectors.get(mount)
            if connector is None:
                try:
                    connector = Connector(mount, self.bots_dir / f'{mount}.enc', self.key, token_hash)
                except TokenMismatch:
                    return reply(403)
                self.connectors[mount] = connector
            if not connector.matches(token_hash):
                return reply(403)
            return await connector.manage(mount, command)

    async def push_message(self, mount: str, chat_id: str, text: str, approval_card: dict | None = None, relay_card: dict | None = None, idempotency_key: str | None = None):
        async with self._lock_for(mount):
            connector = self.connectors.get(mount)
            if connector is None or connector.bot is None or not connector.bot.enabled:
                return reply(404, error='mount_bot_offline')
            try:
                if connector.bot._loop is None:
                    connector.bot._loop = asyncio.get_running_loop()
                if idempotency_key is not None:
                    if approval_card or relay_card:
                        return reply(400, error='idempotency_not_supported_for_cards')
                    if await send_idempotent_text(connector.bot.credentials, chat_id, text, idempotency_key):
                        return reply(200, result='sent')
                    return reply(502, error='send_failed')
                card_payload = None
                if isinstance(approval_card, dict):
                    card_payload = build_approval_card(approval_card)
                elif isinstance(relay_card, dict):
                    card_payload = build_relay_card(relay_card)
                if card_payload is not None and await send_interactive_card(connector.bot.credentials, chat_id, card_payload):
                    return reply(200, result='sent_card')
                safe_text = text.replace('<', '＜').replace('>', '＞').replace('@', '＠')
                await connector.bot.send(chat_id, safe_text)
                return reply(200, result='sent')
            except Exception:
                logger.warning('feishu proactive push failed mount=%s', mount)
                return reply(502, error='send_failed')

def create_app(home=None):
    key = os.getenv('HERMES_AGENT_KEY') or os.getenv('HERMES_FEISHU_KEY', '')
    if len(key) < 32:
        raise RuntimeError('Configure HERMES_AGENT_KEY or HERMES_FEISHU_KEY (at least 32 characters)')
    root = Path(home) if home is not None else Path(os.environ['HERMES_HOME']); bots = FeishuBots(root, key)
    from weixin_service import WeixinBots
    wx_bots = WeixinBots(root, key, resolve_runtime_token=resolve_runtime_token)

    from hermes_runtime import HermesRuntime
    runtime = HermesRuntime(root.parent / 'assistants', int(os.getenv('ASSISTANT_TIMEOUT_SECONDS', '900')))
    features = {}

    @asynccontextmanager
    async def lifespan(app):
        features.update(await runtime.capabilities())
        await bots.start()
        await wx_bots.start()
        try:
            yield
        finally:
            await wx_bots.stop_all()
            await bots.stop_all()

    async def healthz(request):
        return JSONResponse({'status': 'ok', 'service': 'hermes-agent', 'channels': ['feishu', 'weixin']}, headers={'Cache-Control': 'no-store'})

    async def manage(request):
        headers = request.headers
        if not secrets.compare_digest(headers.get('authorization', ''), 'Bearer ' + key):
            return reply(401)
        token_hash = headers.get('x-token-hash', '')
        if not TOKEN_HASH_RE.match(token_hash):
            return reply(403)
        try:
            mount = str(UUID(headers['x-mount-id'])); body = await request.json()
            if not isinstance(body, dict):
                return reply(403)
            return await bots.manage(mount, token_hash, body)
        except Exception:
            return reply(502)

    async def manage_weixin(request):
        headers = request.headers
        if not secrets.compare_digest(headers.get('authorization', ''), 'Bearer ' + key):
            return reply(401)
        token_hash = headers.get('x-token-hash', '')
        if not TOKEN_HASH_RE.match(token_hash):
            return reply(403)
        try:
            mount = str(UUID(headers['x-mount-id'])); body = await request.json()
            if not isinstance(body, dict):
                return reply(403)
            return await wx_bots.manage(mount, token_hash, body)
        except Exception:
            logger.warning('weixin manage failed', exc_info=True)
            return reply(502)

    async def push(request):
        headers = request.headers
        if not secrets.compare_digest(headers.get('authorization', ''), 'Bearer ' + key):
            return reply(401)
        try:
            body = await request.json()
            if not isinstance(body, dict):
                return reply(400)
            mount = str(UUID(str(body.get('mount_id') or '')))
            chat_id = str(body.get('chat_id') or '').strip()
            text = str(body.get('text') or '').strip()
            approval_card = body.get('approval_card') if isinstance(body.get('approval_card'), dict) else None
            relay_card = body.get('relay_card') if isinstance(body.get('relay_card'), dict) else None
            raw_delivery_id = body.get('idempotency_key')
            delivery_id = str(UUID(str(raw_delivery_id))) if raw_delivery_id is not None else None
            push_platform = str(body.get('platform') or 'feishu').strip().lower()
        except Exception:
            return reply(400)
        if not chat_id or len(chat_id) > 255 or any(ch.isspace() for ch in chat_id) or not text:
            return reply(400)
        if push_platform in ('weixin', 'weixin_dm'):
            return await wx_bots.push_message(mount, chat_id, text[:3500])
        return await bots.push_message(mount, chat_id, text[:3500], approval_card=approval_card,
                                       relay_card=relay_card, idempotency_key=delivery_id)

    async def capabilities(request):
        if not secrets.compare_digest(request.headers.get('authorization', ''), 'Bearer ' + key):
            return reply(401)
        return reply(features=features)

    async def workspace(request):
        if not secrets.compare_digest(request.headers.get('authorization', ''), 'Bearer ' + key):
            return reply(401)
        if not features:
            return reply(503)
        try:
            body = await request.json()
            result = await runtime.manage(body['tenant_id'], body['mount_id'], body['action'], body['value'])
            return reply(**result)
        except Exception:
            return reply(422)

    async def artifact(request):
        if not secrets.compare_digest(request.headers.get('authorization', ''), 'Bearer ' + key):
            return reply(401)
        if not features:
            return reply(503)
        try:
            tenant = str(UUID(request.query_params['tenant_id']))
            mount = str(UUID(request.query_params['mount_id']))
            rel_path = request.query_params['path']
            token = await asyncio.to_thread(resolve_runtime_token, mount, request.headers.get('x-token-hash'))
            if not token or token[1] != tenant:
                return reply(403)
            raw_bytes, mime, _name = await asyncio.to_thread(runtime.read_artifact, tenant, mount, rel_path)
            return Response(content=raw_bytes, media_type=mime)
        except FileNotFoundError:
            return reply(404)
        except Exception:
            return reply(422)

    async def turn(request):
        if not secrets.compare_digest(request.headers.get('authorization', ''), 'Bearer ' + key):
            return reply(401)
        if not features:
            return reply(503)
        try:
            body = await request.json()
            ctx = body['context']
            mount = str(UUID(ctx['target_mount_id']))
            token = await asyncio.to_thread(resolve_runtime_token, mount, request.headers.get('x-token-hash'))
            if not token or token[1] != body['tenant_id']:
                return reply(403)
            res = await runtime.run_detailed(tenant_id=token[1], context=ctx, prompt=body['prompt'],
                hub_url=_hub_base(), token=token[0], reminder=body['reminder'] is True)
            return reply(content=res['content'], artifacts=res.get('artifacts') or [])
        except PermissionError:
            return reply(403)
        except Exception as exc:
            logger.warning('assistant execution failed: %s', type(exc).__name__)
            return reply(502)

    return Starlette(routes=[Route('/healthz', healthz),
                             Route('/internal/artifact', artifact),
                             Route('/internal/workspace', workspace, methods=['POST']), Route('/internal/turn', turn, methods=['POST']),
                             Route('/internal/capabilities', capabilities), Route('/manage', manage, methods=['POST']),
                             Route('/manage/weixin', manage_weixin, methods=['POST']), Route('/internal/push', push, methods=['POST'])], lifespan=lifespan)
