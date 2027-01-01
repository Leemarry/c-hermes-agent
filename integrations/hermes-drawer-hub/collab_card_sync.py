"""Optional external channel adapter helpers for collaborative space cards.

Keeps Kernel as the sole authority: external channels (Feishu / Weixin) only receive
formatted card previews and send HMAC-signed callbacks back to Kernel REST endpoints.
Unplugging this adapter has zero impact on the in-app web console.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any

ALLOWED_CARD_ACTIONS = ('approve', 'counter_propose', 'reject')
ALLOWED_CARD_KINDS = ('proposal_card', 'action_gate_card', 'task_unlocked')
DEFAULT_CALLBACK_TTL_SECONDS = 1800


def sign_callback_token(
    *,
    secret: str,
    drawer_id: str,
    target_id: str,
    kind: str,
    action: str,
    expires_at: int | None = None,
    ttl_seconds: int = DEFAULT_CALLBACK_TTL_SECONDS,
) -> str:
    """Create a compact HMAC-SHA256 signed callback token with expiry."""
    if not secret:
        raise ValueError('callback secret 不能为空')
    if kind not in ALLOWED_CARD_KINDS:
        raise ValueError(f'不支持的卡片类型：{kind}')
    if action not in ALLOWED_CARD_ACTIONS:
        raise ValueError(f'不支持的回调动作：{action}')
    exp = int(expires_at if expires_at is not None else time.time() + max(60, ttl_seconds))
    body = {
        'd': str(drawer_id),
        't': str(target_id),
        'k': kind,
        'a': action,
        'e': exp,
    }
    raw = json.dumps(body, separators=(',', ':'), sort_keys=True).encode('utf-8')
    b64 = base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')
    sig = hmac.new(secret.encode('utf-8'), b64.encode('ascii'), hashlib.sha256).hexdigest()
    return f'{b64}.{sig}'


def verify_callback_token(token: str, *, secret: str, now_ts: int | None = None) -> dict[str, Any]:
    """Verify HMAC signature (constant-time) and expiration; raise ValueError on any failure."""
    if not secret or not token or '.' not in token:
        raise ValueError('无效的回调签名凭证')
    b64, sig = token.split('.', 1)
    expected = hmac.new(secret.encode('utf-8'), b64.encode('ascii'), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        raise ValueError('回调签名校验失败')
    padded = b64 + '=' * (-len(b64) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(padded.encode('ascii')).decode('utf-8'))
    except Exception as exc:
        raise ValueError('回调载荷无法解析') from exc
    if not isinstance(payload, dict):
        raise ValueError('回调载荷格式无效')
    now = int(now_ts if now_ts is not None else time.time())
    if int(payload.get('e') or 0) <= now:
        raise ValueError('回调凭证已过期')
    if payload.get('k') not in ALLOWED_CARD_KINDS or payload.get('a') not in ALLOWED_CARD_ACTIONS:
        raise ValueError('回调类型或动作不在白名单内')
    return {
        'drawer_id': str(payload.get('d') or ''),
        'target_id': str(payload.get('t') or ''),
        'kind': str(payload['k']),
        'action': str(payload['a']),
        'expires_at': int(payload['e']),
    }


def build_feishu_collab_card(
    *,
    kind: str,
    drawer_id: str,
    target_id: str,
    title: str,
    summary: str,
    secret: str,
    expires_at: str | None = None,
) -> dict[str, Any]:
    """Build a Feishu interactive card payload carrying signed approve/reject callbacks."""
    if kind not in ALLOWED_CARD_KINDS:
        raise ValueError(f'不支持的协作卡片类型：{kind}')
    elements: list[dict[str, Any]] = [
        {'tag': 'div', 'text': {'tag': 'plain_text', 'content': summary[:800]}},
    ]
    if expires_at:
        elements.append({'tag': 'note', 'elements': [{'tag': 'plain_text', 'content': f'有效期至：{expires_at}'}]})
    if kind in ('proposal_card', 'action_gate_card'):
        approve_tok = sign_callback_token(secret=secret, drawer_id=drawer_id, target_id=target_id, kind=kind, action='approve')
        reject_tok = sign_callback_token(secret=secret, drawer_id=drawer_id, target_id=target_id, kind=kind, action='reject')
        elements.append({
            'tag': 'action',
            'actions': [
                {
                    'tag': 'button',
                    'type': 'primary',
                    'text': {'tag': 'plain_text', 'content': '同意'},
                    'value': {'callback_token': approve_tok},
                },
                {
                    'tag': 'button',
                    'type': 'default',
                    'text': {'tag': 'plain_text', 'content': '拒绝'},
                    'value': {'callback_token': reject_tok},
                },
            ],
        })
    return {
        'msg_type': 'interactive',
        'card': {
            'header': {
                'title': {'tag': 'plain_text', 'content': title[:100]},
                'template': 'orange' if kind == 'action_gate_card' else 'blue',
            },
            'elements': elements,
        },
    }


def build_weixin_collab_text(*, kind: str, title: str, summary: str, expires_at: str | None = None) -> str:
    """Build a concise Weixin text notification without leaking tokens or secrets."""
    tag = '高危动作待确认' if kind == 'action_gate_card' else ('计划变更待确认' if kind == 'proposal_card' else '任务已解锁')
    lines = [f'[{tag}] {title[:100]}', summary[:400]]
    if expires_at:
        lines.append(f'有效期至：{expires_at}')
    lines.append('请打开协作工作台查看详情并确认。')
    return '\n'.join(lines)


def forward_signed_callback(
    *,
    hub_url: str,
    user_token: str,
    service_token: str,
    callback_token: str,
    secret: str,
    counter_note: str = '',
    post_json: Callable[[str, Mapping[str, Any], Mapping[str, str]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Verify signed external callback and forward decision to Kernel (sole source of truth)."""
    verified = verify_callback_token(callback_token, secret=secret)
    drawer_id = verified['drawer_id']
    target_id = verified['target_id']
    action = verified['action']
    kind = verified['kind']
    base = hub_url.rstrip('/')

    if kind == 'proposal_card':
        url = f'{base}/api/v1/drawers/{drawer_id}/collab/proposals/{target_id}/decide'
        body: dict[str, Any] = {'action': action}
        if action == 'counter_propose' and counter_note:
            body['counter_note'] = counter_note[:2000]
    elif kind == 'action_gate_card':
        if action != 'approve':
            return {'forwarded': False, 'action': action, 'detail': '已拒绝，未向底座发起外部写执行'}
        url = f'{base}/api/v1/drawers/{drawer_id}/collab/action-gates/execute'
        body = {
            'gate_id': target_id,
            'action_type': 'space_chat_broadcast',
            'title': '外部通道已确认执行',
            'summary': counter_note[:500] or '用户通过外部通道签名确认执行',
            'target_label': '当前协作空间',
        }
    else:
        raise ValueError('task_unlocked 仅作通知，不支持回调写操作')

    headers = {
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {user_token}',
        'X-Service-Token': service_token,
    }
    if post_json is not None:
        return post_json(url, body, headers)
    req = urllib.request.Request(
        url, data=json.dumps(body, ensure_ascii=False).encode('utf-8'), headers=headers, method='POST',
    )
    try:
        with urllib.request.urlopen(req, timeout=20.0) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f'底座回调失败：HTTP {exc.code}') from exc


def forward_to_external_callback_endpoint(
    *,
    hub_url: str,
    user_token: str,
    service_token: str,
    callback_token: str,
    secret: str,
    channel: str = 'feishu',
    counter_note: str = '',
    post_json: Callable[[str, Mapping[str, Any], Mapping[str, str]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Verify locally then forward signed token directly to Kernel's unified /external-callback endpoint."""
    verified = verify_callback_token(callback_token, secret=secret)
    drawer_id = verified['drawer_id']
    url = f"{hub_url.rstrip('/')}/api/v1/drawers/{drawer_id}/collab/external-callback"
    body: dict[str, Any] = {
        'callback_token': callback_token,
        'counter_note': counter_note[:2000],
        'channel': channel[:32],
    }
    headers = {
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {user_token}',
        'X-Service-Token': service_token,
    }
    if post_json is not None:
        return post_json(url, body, headers)
    req = urllib.request.Request(
        url, data=json.dumps(body, ensure_ascii=False).encode('utf-8'), headers=headers, method='POST',
    )
    try:
        with urllib.request.urlopen(req, timeout=20.0) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f'底座外部回调接口失败：HTTP {exc.code}') from exc
