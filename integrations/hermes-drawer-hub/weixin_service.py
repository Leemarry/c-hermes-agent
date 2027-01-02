"""Multi-mount personal WeChat (weixin) bridge reusing upstream official iLink Bot API plugin.

Each assistant mount stores its own Fernet-encrypted credentials under
``HERMES_HOME/weixin_bots/<mount_id>.enc`` and runs an independent long-poll task.
All Hub access goes exclusively through ``EventBridge`` using the mount's resolved Agent Token.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import io
import json
import logging
import os
import secrets
import tempfile
from pathlib import Path
from time import monotonic
from urllib.parse import quote, urlsplit
from uuid import uuid4

import httpx
import qrcode
from cryptography.fernet import Fernet
from event_bridge import EventBridge
from qrcode.image.pure import PyPNGImage
from starlette.responses import JSONResponse
from weixin import adapter as wx

logger = logging.getLogger(__name__)

_DEFAULT_HUB_URL = 'http://localhost:8100'
_QR_TTL_SECONDS = 300
_POLL_INTERVAL_SECONDS = 2
from platform_limits import default_limit

_MAX_MEDIA_BYTES = default_limit('max_runtime_artifact_mb', 10) * 1024 * 1024
_IMAGE_EXTS = frozenset({'.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp'})
_VIDEO_EXTS = frozenset({'.mp4', '.mov', '.webm'})


async def send_weixin_media_items(
    send_session,
    *,
    base_url: str,
    bot_token: str,
    to_user: str,
    context_token: str | None,
    media: list,
) -> int:
    """Fetch Hub-signed images/files (strictly relative, <=10 MiB) and send via official WeChat iLink CDN upload."""
    sent = 0
    allowed_prefixes = ('/api/v1/assets/', '/api/v1/stewards/runtime/artifacts/')
    safe_items = []
    for item in media[:3]:
        if not isinstance(item, dict):
            continue
        path = str(item.get('signed_path') or '').strip()
        if not any(path.startswith(p) for p in allowed_prefixes) or '..' in path or '://' in path or '@' in path or any(c.isspace() for c in path):
            logger.warning('weixin: skip unsafe media path')
            continue
        title = str(item.get('title') or 'artifact.bin')[:120]
        kind = str(item.get('kind') or 'file').strip().lower()
        safe_items.append((kind, path, title))
    if not safe_items:
        return 0
    cdn_base = getattr(wx, 'WEIXIN_CDN_BASE_URL', 'https://novac2c.cdn.weixin.qq.com/c2c').rstrip('/')
    try:
        async with httpx.AsyncClient(timeout=25, trust_env=False) as hub_client:
            blobs = []
            for kind, path, title in safe_items:
                resp = await hub_client.get(_hub_base() + path)
                if resp.status_code == 200 and resp.content and len(resp.content) <= _MAX_MEDIA_BYTES:
                    blobs.append((kind, resp.content, title))
        if not blobs:
            return 0
        for kind, data, title in blobs:
            ext = Path(title).suffix.lower()
            if kind == 'image' or ext in _IMAGE_EXTS:
                media_type, builder = wx.MEDIA_IMAGE, wx._image_item
            elif ext in _VIDEO_EXTS:
                media_type, builder = wx.MEDIA_VIDEO, wx._video_item
            else:
                media_type, builder = wx.MEDIA_FILE, wx._file_item
            filekey, aes_key = secrets.token_hex(16), secrets.token_bytes(16)
            src_fd, src_path = tempfile.mkstemp(prefix='cp-wx-src-')
            enc_fd, enc_path = tempfile.mkstemp(prefix='cp-wx-enc-', suffix='.bin')
            try:
                os.close(src_fd)
                os.close(enc_fd)
                Path(src_path).write_bytes(data)
                with open(enc_path, 'wb') as enc_file:
                    rawsize, rawfilemd5, ciphertext_size = await asyncio.to_thread(
                        wx._encrypt_file_to_fd, src_path, enc_file, aes_key,
                    )

                async def _grant_upload_url() -> str:
                    up_resp = await wx._get_upload_url(
                        send_session, base_url=base_url, token=bot_token,
                        to_user_id=to_user, media_type=media_type, filekey=filekey,
                        rawsize=rawsize, rawfilemd5=rawfilemd5, filesize=ciphertext_size,
                        aeskey_hex=aes_key.hex(),
                    )
                    upload_param = str(up_resp.get('upload_param') or '')
                    url = str(up_resp.get('upload_full_url') or '') or (
                        f"{cdn_base}/upload?encrypted_query_param={quote(upload_param, safe='')}&filekey={quote(filekey, safe='')}"
                        if upload_param else ''
                    )
                    if not url:
                        raise RuntimeError('weixin getUploadUrl returned no upload URL')
                    return url

                enc_query_param = await wx._upload_ciphertext(
                    send_session, ciphertext_path=enc_path,
                    upload_url=await _grant_upload_url(),
                    refresh_upload_url=_grant_upload_url,
                )
                item_payload = builder(
                    encrypt_query_param=enc_query_param,
                    aes_key_for_api=base64.b64encode(aes_key.hex().encode('ascii')).decode('ascii'),
                    ciphertext_size=ciphertext_size,
                    plaintext_size=rawsize,
                    filename=title,
                    rawfilemd5=rawfilemd5,
                )
                cur_ctx = context_token
                for attempt in range(2):
                    resp = await wx._send_items(
                        send_session, base_url=base_url, token=bot_token, to=to_user,
                        item_list=[item_payload], context_token=cur_ctx,
                        client_id=f'cp-m-{uuid4().hex[:16]}',
                    )
                    ret, errcode = (resp.get('ret'), resp.get('errcode')) if isinstance(resp, dict) else (None, None)
                    if (ret is None or ret == 0) and (errcode is None or errcode == 0):
                        sent += 1
                        break
                    if attempt == 0 and cur_ctx and wx._is_session_expired(resp, ret, errcode):
                        cur_ctx = None
                        continue
                    break
            finally:
                with contextlib.suppress(OSError):
                    os.unlink(src_path)
                with contextlib.suppress(OSError):
                    os.unlink(enc_path)
    except Exception as exc:
        logger.warning('weixin send_media_items failed err=%s', type(exc).__name__)
    return sent


def _reply(status: int = 200, **body):
    return JSONResponse(body, status_code=status, headers={'Cache-Control': 'no-store'})


def _hub_base() -> str:
    return (os.getenv('DRAWER_HUB_URL') or _DEFAULT_HUB_URL).strip().rstrip('/') or _DEFAULT_HUB_URL


def _safe_weixin_base_url(raw: str) -> str:
    candidate = (raw or wx.ILINK_BASE_URL).strip().rstrip('/')
    if '://' not in candidate:
        candidate = 'https://' + candidate
    parsed = urlsplit(candidate)
    host = (parsed.hostname or '').lower()
    if parsed.scheme != 'https' or not host:
        raise ValueError('Invalid Weixin base URL')
    if host != 'ilinkai.weixin.qq.com' and not host.endswith('.weixin.qq.com'):
        raise ValueError(f'Disallowed Weixin host: {host}')
    return f'https://{host}'


def _bot_label(account_id: str) -> str:
    tail = account_id[-8:] if len(account_id) > 8 else account_id
    return f'微信 {tail}'


class WeixinTokenMismatch(Exception):
    """Raised when stored Weixin credentials belong to a different mount token."""


class WeixinConnector:
    """Per-mount personal WeChat connector backed by the official NousResearch weixin plugin."""

    def __init__(
        self,
        mount_id: str,
        path: Path,
        key: str,
        *,
        resolve_runtime_token,
        token_hash: str | None = None,
    ):
        self.mount_id = mount_id
        self.path = path
        self._resolve_runtime_token = resolve_runtime_token
        self.cipher = Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest()))
        self.saved = json.loads(self.cipher.decrypt(path.read_bytes())) if path.exists() else None
        if self.saved is not None:
            saved_mount = str(self.saved.get('mount_id') or '')
            saved_hash = str(self.saved.get('token_hash') or '')
            if saved_mount != mount_id:
                raise WeixinTokenMismatch('Stored Weixin connection belongs to another mount')
            if token_hash is not None and not secrets.compare_digest(saved_hash, token_hash):
                raise WeixinTokenMismatch('Stored Weixin connection belongs to another mount token')
            self.token_hash = saved_hash
        else:
            self.token_hash = token_hash or ''
        self.pending: dict | None = None
        self.lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._running = False
        self._connected = False
        self._bridge: EventBridge | None = None
        self._seen_ids: dict[str, float] = {}
        self._context_tokens: dict[str, str] = {}

    def matches(self, token_hash: str) -> bool:
        return bool(self.token_hash) and secrets.compare_digest(self.token_hash, token_hash)

    def _expire(self, sid: str) -> None:
        if self.pending and self.pending['id'] == sid and self.pending['expires'] <= monotonic():
            self.pending = None

    async def start(self) -> None:
        if not self.saved or self._running:
            return
        runtime_token = await asyncio.to_thread(
            self._resolve_runtime_token, self.mount_id, self.saved.get('token_hash'),
        )
        if runtime_token is None:
            logger.warning('weixin: no runtime token resolved for mount=%s; bot stays silent', self.mount_id)
            self._bridge = None
            return
        token, tenant_id = runtime_token
        self._bridge = EventBridge(
            hub_url=_hub_base(), token=token, tenant_id=tenant_id, assistant_id=self.mount_id,
        )
        self._running = True
        self._task = asyncio.create_task(self._poll_loop(), name=f'weixin-bot-{self.mount_id[:8]}')

    async def stop(self) -> None:
        self._running = False
        self._connected = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    async def _poll_loop(self) -> None:
        creds = self.saved
        if not creds or self._bridge is None:
            return
        account_id = str(creds['account_id'])
        bot_token = str(creds['token'])
        base_url = _safe_weixin_base_url(str(creds.get('base_url') or wx.ILINK_BASE_URL))
        sync_home = str(self.path.parent / self.mount_id)
        sync_buf = wx._load_sync_buf(sync_home, account_id)
        timeout_ms = wx.LONG_POLL_TIMEOUT_MS
        self._connected = True
        failures = 0
        async with wx._new_session() as poll_session, wx._new_session() as send_session:
            while self._running:
                try:
                    resp = await wx._get_updates(
                        poll_session, base_url=base_url, token=bot_token,
                        sync_buf=sync_buf, timeout_ms=timeout_ms,
                    )
                    suggested = resp.get('longpolling_timeout_ms')
                    if isinstance(suggested, int) and suggested > 0:
                        timeout_ms = suggested
                    ret, errcode = resp.get('ret', 0), resp.get('errcode', 0)
                    if ret not in {0, None} or errcode not in {0, None}:
                        if wx._is_session_expired(resp, ret, errcode):
                            logger.warning('weixin session expired mount=%s', self.mount_id)
                            self._connected = False
                            break
                        failures += 1
                        await asyncio.sleep(min(30, 2 * failures))
                        continue
                    failures = 0
                    self._connected = True
                    for message in resp.get('msgs') or []:
                        await self._handle_message(send_session, base_url, bot_token, account_id, message)
                    new_buf = resp.get('get_updates_buf')
                    if new_buf and str(new_buf) != sync_buf:
                        sync_buf = str(new_buf)
                        await asyncio.to_thread(wx._save_sync_buf, sync_home, account_id, sync_buf)
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    failures += 1
                    logger.warning('weixin poll error mount=%s err=%s', self.mount_id, type(exc).__name__)
                    await asyncio.sleep(min(30, 2 * failures))
        self._connected = False

    def _is_dup(self, msg_id: str) -> bool:
        if not msg_id:
            return False
        now = monotonic()
        if msg_id in self._seen_ids and now - self._seen_ids[msg_id] < 3600:
            return True
        self._seen_ids[msg_id] = now
        if len(self._seen_ids) > 500:
            oldest = next(iter(self._seen_ids))
            self._seen_ids.pop(oldest, None)
        return False

    async def _handle_message(self, send_session, base_url: str, bot_token: str, account_id: str, message: dict) -> None:
        if not self._running or self._bridge is None:
            return
        sender = str(message.get('from_user_id') or '').strip()
        msg_id = str(message.get('message_id') or '').strip()
        if not sender or sender == account_id or self._is_dup(msg_id):
            return
        text = str(wx._extract_text(message.get('item_list') or []) or '').strip()[:4000]
        if not text:
            return
        context_token = str(message.get('context_token') or '').strip() or None
        if context_token:
            self._context_tokens[sender] = context_token
        context = {
            'platform': 'weixin_dm',
            'external_chat_id': sender,
            'sender_external_id': sender,
            'target_mount_id': self.mount_id,
        }
        media: list = []
        try:
            result = await asyncio.to_thread(self._bridge.ask_runtime, context, text, event_id=msg_id or uuid4().hex)
            reply_text = str(result.get('content') or '已收到消息，但暂无可回复内容。')[:1800]
            if isinstance(result.get('media'), list):
                media = result['media']
        except PermissionError:
            reply_text = '此微信尚未绑定授权，请在网页「我的助手 → 个人微信」重新扫码绑定后再试。'
        except Exception as exc:
            logger.warning('weixin runtime ask failed mount=%s err=%s', self.mount_id, type(exc).__name__)
            reply_text = '已收到消息，但调用助手服务暂时失败，请稍后重试。'
        try:
            await wx._send_message(
                send_session, base_url=base_url, token=bot_token,
                to=sender, text=reply_text, context_token=context_token,
                client_id=f'cp-{uuid4().hex[:16]}',
            )
            if media:
                await send_weixin_media_items(
                    send_session, base_url=base_url, bot_token=bot_token,
                    to_user=sender, context_token=context_token, media=media,
                )
        except Exception as exc:
            logger.warning('weixin send failed mount=%s err=%s', self.mount_id, type(exc).__name__)

    async def push_message(self, chat_id: str, text: str):
        if not self.saved:
            return _reply(404, error='weixin_not_linked')
        bot_token = str(self.saved['token'])
        base_url = _safe_weixin_base_url(str(self.saved.get('base_url') or wx.ILINK_BASE_URL))
        ctx_token = self._context_tokens.get(chat_id)
        try:
            async with wx._new_session() as send_session:
                await wx._send_message(
                    send_session, base_url=base_url, token=bot_token,
                    to=chat_id, text=text[:1800], context_token=ctx_token,
                    client_id=f'cp-p-{uuid4().hex[:16]}',
                )
            return _reply(status='sent')
        except Exception as exc:
            logger.warning('weixin push failed mount=%s err=%s', self.mount_id, type(exc).__name__)
            return _reply(502, error='weixin_push_failed')

    def status(self, **extra):
        if not self.saved:
            return _reply(state='idle')
        account_id = str(self.saved['account_id'])
        return _reply(
            state='linked',
            app_id=account_id,
            bot_name=_bot_label(account_id),
            online=self._connected,
            **extra,
        )

    async def manage(self, mount: str, command: dict):
        action = command['action']
        if self.saved and self.saved['mount_id'] != mount:
            return _reply(403)
        if action == 'status':
            return self.status()
        if action == 'unlink':
            await self.stop()
            self.path.unlink(missing_ok=True)
            self.saved = self.pending = None
            return self.status()
        if self.saved:
            return _reply(409)
        if action == 'scan':
            self.pending = None
            sid = str(uuid4())
            async with wx._new_session() as session:
                qrcode_value, qrcode_url = await wx._fetch_qr(session, '3')
            if not qrcode_value:
                return _reply(502, error='missing_qrcode')
            image = io.BytesIO()
            qrcode.make(qrcode_url or qrcode_value, image_factory=PyPNGImage).save(image)
            png = base64.b64encode(image.getvalue()).decode('ascii')
            asyncio.get_running_loop().call_later(_QR_TTL_SECONDS + 1, self._expire, sid)
            self.pending = {
                'id': sid, 'mount': mount, 'expires': monotonic() + _QR_TTL_SECONDS,
                'qrcode': qrcode_value, 'base_url': wx.ILINK_BASE_URL,
            }
            return _reply(
                state='waiting', session_id=sid, qr_png=png,
                expires_in=_QR_TTL_SECONDS, interval=_POLL_INTERVAL_SECONDS,
            )
        session = self.pending
        if not session or session['id'] != command.get('session_id') or session['mount'] != mount:
            return _reply(410)
        if monotonic() >= session['expires']:
            self.pending = None
            return _reply(410)
        if action == 'cancel':
            self.pending = None
            return self.status()
        if action == 'confirm' and 'credentials' in session:
            credentials = session['credentials']
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            tmp = self.path.with_suffix('.tmp')
            tmp.write_bytes(self.cipher.encrypt(json.dumps(credentials).encode()))
            tmp.replace(self.path)
            self.saved, self.pending = credentials, None
            await self.start()
            return self.status(external_user_id=credentials.get('user_id') or None)
        if action != 'poll' or 'qrcode' not in session:
            return _reply(409)
        try:
            async with wx._new_session() as http_session:
                status_resp = await wx._api_get(
                    http_session, base_url=session['base_url'],
                    endpoint=f"{wx.EP_GET_QR_STATUS}?qrcode={session['qrcode']}",
                    timeout_ms=12000,
                )
        except TimeoutError:
            return _reply(
                state='waiting', session_id=session['id'],
                interval=_POLL_INTERVAL_SECONDS, expires_in=max(0, int(session['expires'] - monotonic())),
            )
        status = str(status_resp.get('status') or 'wait')
        if status == 'scaned_but_redirect' and status_resp.get('redirect_host'):
            session['base_url'] = _safe_weixin_base_url(str(status_resp['redirect_host']))
            return _reply(
                state='waiting', session_id=session['id'],
                interval=_POLL_INTERVAL_SECONDS, expires_in=max(0, int(session['expires'] - monotonic())),
            )
        if status == 'expired':
            self.pending = None
            return _reply(410)
        if status == 'confirmed':
            account_id = str(status_resp.get('ilink_bot_id') or '').strip()
            bot_token = str(status_resp.get('bot_token') or '').strip()
            user_id = str(status_resp.get('ilink_user_id') or '').strip()
            if not account_id or not bot_token:
                return _reply(502, error='incomplete_weixin_credentials')
            base_url = _safe_weixin_base_url(str(status_resp.get('baseurl') or wx.ILINK_BASE_URL))
            credentials = {
                'account_id': account_id, 'token': bot_token, 'base_url': base_url,
                'user_id': user_id, 'mount_id': mount, 'token_hash': self.token_hash,
            }
            self.pending = {'id': session['id'], 'mount': mount, 'expires': monotonic() + 300, 'credentials': credentials}
            return _reply(
                state='ready', session_id=session['id'],
                app_id=account_id, bot_name=_bot_label(account_id), expires_in=300,
            )
        return _reply(
            state='waiting', session_id=session['id'],
            interval=_POLL_INTERVAL_SECONDS, expires_in=max(0, int(session['expires'] - monotonic())),
        )


class WeixinBots:
    """Registry of per-mount Weixin connectors backed by ``HERMES_HOME/weixin_bots/<mount_id>.enc``."""

    def __init__(self, home: Path, key: str, *, resolve_runtime_token):
        self.home = home
        self.key = key
        self._resolve_runtime_token = resolve_runtime_token
        self.bots_dir = home / 'weixin_bots'
        self.connectors: dict[str, WeixinConnector] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._load_existing()

    def _load_existing(self) -> None:
        if not self.bots_dir.exists():
            return
        for path in sorted(self.bots_dir.glob('*.enc')):
            mount_id = path.stem
            try:
                self.connectors[mount_id] = WeixinConnector(
                    mount_id, path, self.key, resolve_runtime_token=self._resolve_runtime_token,
                )
            except Exception as exc:
                logger.warning('weixin: skip unreadable bot file %s: %s', path.name, type(exc).__name__)

    async def start(self) -> None:
        for connector in list(self.connectors.values()):
            try:
                await connector.start()
            except Exception as exc:
                logger.warning('weixin: failed to start mount=%s err=%s', connector.mount_id, type(exc).__name__)

    async def stop_all(self) -> None:
        for connector in list(self.connectors.values()):
            await connector.stop()

    async def manage(self, mount_id: str, token_hash: str, command: dict):
        lock = self._locks.setdefault(mount_id, asyncio.Lock())
        async with lock:
            connector = self.connectors.get(mount_id)
            if connector is None:
                path = self.bots_dir / f'{mount_id}.enc'
                connector = WeixinConnector(
                    mount_id, path, self.key,
                    resolve_runtime_token=self._resolve_runtime_token,
                    token_hash=token_hash,
                )
                self.connectors[mount_id] = connector
            elif not connector.matches(token_hash):
                return _reply(403)
            result = await connector.manage(mount_id, command)
            if command.get('action') == 'unlink' and connector.saved is None:
                self.connectors.pop(mount_id, None)
            return result

    async def push_message(self, mount_id: str, chat_id: str, text: str):
        connector = self.connectors.get(mount_id)
        if connector is None:
            return _reply(404, error='weixin_not_linked')
        return await connector.push_message(chat_id, text)
