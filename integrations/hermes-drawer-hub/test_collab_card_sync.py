"""Offline unit tests for optional collab card sync (Feishu/Weixin + HMAC callbacks)."""
from __future__ import annotations

import time

import pytest

from collab_card_sync import (
    build_feishu_collab_card,
    build_weixin_collab_text,
    forward_signed_callback,
    forward_to_external_callback_endpoint,
    sign_callback_token,
    verify_callback_token,
)


def test_signed_callback_token_roundtrip_and_tamper_rejected():
    secret = 'unit-test-hmac-secret'
    tok = sign_callback_token(
        secret=secret, drawer_id='d1', target_id='p1', kind='proposal_card', action='approve',
        expires_at=int(time.time()) + 300,
    )
    verified = verify_callback_token(tok, secret=secret)
    assert verified['drawer_id'] == 'd1'
    assert verified['target_id'] == 'p1'
    assert verified['kind'] == 'proposal_card'
    assert verified['action'] == 'approve'

    # Tampered signature rejected
    with pytest.raises(ValueError, match='校验失败'):
        verify_callback_token(tok[:-1] + ('0' if tok[-1] != '0' else '1'), secret=secret)

    # Expired token rejected
    expired = sign_callback_token(
        secret=secret, drawer_id='d1', target_id='p1', kind='proposal_card', action='approve',
        expires_at=int(time.time()) - 10,
    )
    with pytest.raises(ValueError, match='过期'):
        verify_callback_token(expired, secret=secret)


def test_feishu_card_and_weixin_text_never_leak_secrets():
    secret = 'super-secret-value-never-shown'
    card = build_feishu_collab_card(
        kind='proposal_card', drawer_id='d1', target_id='p1',
        title='计划变更待确认', summary='新增 3 个任务', secret=secret, expires_at='2027-01-02 10:00',
    )
    assert secret not in str(card)
    assert card['msg_type'] == 'interactive'
    actions = card['card']['elements'][-1]['actions']
    assert len(actions) == 2
    assert actions[0]['text']['content'] == '同意'
    assert actions[1]['text']['content'] == '拒绝'

    text = build_weixin_collab_text(kind='task_unlocked', title='上架排期', summary='前置任务已完成')
    assert '任务已解锁' in text and '上架排期' in text


def test_forward_signed_callback_routes_proposal_and_blocks_rejected_action_gate():
    secret = 'test-secret'
    captured = []

    def fake_post(url, body, headers):
        captured.append((url, body, headers))
        return {'ok': True}

    approve_prop = sign_callback_token(
        secret=secret, drawer_id='drw-1', target_id='prop-1', kind='proposal_card', action='approve',
    )
    res = forward_signed_callback(
        hub_url='http://kernel:8000', user_token='jwt-u', service_token='svc-t',
        callback_token=approve_prop, secret=secret, post_json=fake_post,
    )
    assert res == {'ok': True}
    assert captured[0][0] == 'http://kernel:8000/api/v1/drawers/drw-1/collab/proposals/prop-1/decide'
    assert captured[0][1] == {'action': 'approve'}
    assert captured[0][2]['X-Service-Token'] == 'svc-t'

    reject_gate = sign_callback_token(
        secret=secret, drawer_id='drw-1', target_id='gate-1', kind='action_gate_card', action='reject',
    )
    blocked = forward_signed_callback(
        hub_url='http://kernel:8000', user_token='jwt-u', service_token='svc-t',
        callback_token=reject_gate, secret=secret, post_json=fake_post,
    )
    assert blocked['forwarded'] is False
    assert len(captured) == 1  # Zero HTTP write executed on reject!


def test_forward_to_external_callback_endpoint_verifies_and_posts_to_unified_route():
    secret = 'ext-cb-secret'
    captured = []

    def fake_post(url, body, headers):
        captured.append((url, body, headers))
        return {'kind': 'proposal_card', 'applied': True}

    tok = sign_callback_token(
        secret=secret, drawer_id='drw-9', target_id='prop-9', kind='proposal_card', action='approve',
    )
    res = forward_to_external_callback_endpoint(
        hub_url='http://kernel:8000', user_token='jwt-u', service_token='svc-t',
        callback_token=tok, secret=secret, channel='feishu', post_json=fake_post,
    )
    assert res['applied'] is True
    assert captured[0][0] == 'http://kernel:8000/api/v1/drawers/drw-9/collab/external-callback'
    assert captured[0][1]['callback_token'] == tok
    assert captured[0][1]['channel'] == 'feishu'
    assert captured[0][2]['X-Service-Token'] == 'svc-t'

    with pytest.raises(ValueError, match='校验失败'):
        forward_to_external_callback_endpoint(
            hub_url='http://kernel:8000', user_token='jwt-u', service_token='svc-t',
            callback_token=tok[:-1] + ('a' if tok[-1] != 'a' else 'b'), secret=secret, post_json=fake_post,
        )
