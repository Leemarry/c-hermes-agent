"""Offline unit tests for upload/approval flowchart invariants (v3)."""
from __future__ import annotations

import asyncio
import types
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from app.services import approval_reply_service as ars
from app.services import governance_service as gs
from app.services import pipeline_service as ps
from app.services import signed_link_service as sls
from app.services.permission_service import AuthPrincipal, ResolvedCapabilities


def test_clean_review_summary_strips_html_and_markdown():
    raw = '<a href="https://example.com"><img src="x" /></a> [![badge](https://img.io/b.svg)](https://ok) # 标题\n这是核心内容说明。'
    cleaned = ps.clean_review_summary(raw, max_len=60)
    assert '<a' not in cleaned and 'href=' not in cleaned and '![' not in cleaned
    assert '标题 这是核心内容说明。' == cleaned


def test_signed_asset_link_roundtrip_expiry_and_tamper():
    aid = uuid.uuid4()
    uid = uuid.uuid4()
    now = 1_700_000_000
    path = sls.make_signed_asset_path(aid, uid, kind='preview', ttl_seconds=600, now_ts=now)
    assert path.startswith(f'/api/v1/assets/{aid}/signed-preview?')
    qs = dict(part.split('=') for part in path.split('?', 1)[1].split('&'))
    assert sls.verify_signed_asset_token(aid, uid, 'preview', int(qs['exp']), qs['sig'], now_ts=now + 599)
    # Expired
    assert not sls.verify_signed_asset_token(aid, uid, 'preview', int(qs['exp']), qs['sig'], now_ts=now + 601)
    # Wrong kind / user / asset / sig
    assert not sls.verify_signed_asset_token(aid, uid, 'thumbnail', int(qs['exp']), qs['sig'], now_ts=now + 10)
    assert not sls.verify_signed_asset_token(aid, uuid.uuid4(), 'preview', int(qs['exp']), qs['sig'], now_ts=now + 10)
    assert not sls.verify_signed_asset_token(uuid.uuid4(), uid, 'preview', int(qs['exp']), qs['sig'], now_ts=now + 10)
    assert not sls.verify_signed_asset_token(aid, uid, 'preview', int(qs['exp']), 'bad' + qs['sig'][3:], now_ts=now + 10)


def test_parse_approval_command_strict():
    assert ars.parse_approval_command('1') == ('1', None, '')
    assert ars.parse_approval_command('1 a1b2c3') == ('1', 'a1b2c3', '')
    assert ars.parse_approval_command('1 #a1b2c3') == ('1', 'a1b2c3', '')
    assert ars.parse_approval_command('1 fe4fd2 通过') == ('1', 'fe4fd2', '')
    assert ars.parse_approval_command('fe4fd2') == ('3', 'fe4fd2', '')
    assert ars.parse_approval_command('#fe4fd2') == ('3', 'fe4fd2', '')
    assert ars.parse_approval_command('2 a1b2c3 图片模糊') == ('2', 'a1b2c3', '图片模糊')
    assert ars.parse_approval_command('2 图片模糊') == ('2', None, '图片模糊')
    assert ars.parse_approval_command('3') == ('3', None, '')
    assert ars.parse_approval_command('4 #deadbe') == ('4', 'deadbe', '')
    # Ordinary questions must NOT match
    assert ars.parse_approval_command('1+1等于几') is None
    assert ars.parse_approval_command('帮我查3个方案') is None
    assert ars.parse_approval_command('5') is None


class _FakeResult:
    def __init__(self, row=None, rows=None):
        self._row = row
        self._rows = rows if rows is not None else ([] if row is None else [row])

    def scalar_one_or_none(self):
        return self._row

    def scalars(self):
        return self

    def all(self):
        return self._rows


class _FakeDB:
    def __init__(self, asset, drawer, actor_user=None):
        self.asset = asset
        self.drawer = drawer
        self.actor_user = actor_user
        self.committed = False
        self.deleted = False

    async def scalar(self, stmt):
        txt = str(stmt)
        if 'FROM asset_nodes' in txt:
            return self.asset
        if 'FROM drawers' in txt:
            return self.drawer
        if 'FROM users' in txt:
            return self.actor_user
        return None

    async def execute(self, stmt):
        txt = str(stmt)
        if txt.lstrip().upper().startswith('DELETE'):
            self.deleted = True
            return _FakeResult()
        if 'FROM audit_logs' in txt:
            log = types.SimpleNamespace(
                actor_user_id=uuid.uuid4(),
                occurred_at=datetime(2026, 12, 19, 14, 0, tzinfo=timezone.utc),
            )
            return _FakeResult(row=log)
        return _FakeResult()

    async def commit(self):
        self.committed = True

    async def flush(self):
        pass


def _make_asset_drawer(status='pending_stage1', governance_mode='two_tier'):
    tid = uuid.uuid4()
    owner_id = uuid.uuid4()
    uploader_id = uuid.uuid4()
    drawer = types.SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=tid,
        name='核心客户资源大抽屉',
        drawer_type='company_public',
        visibility_mode='discoverable',
        governance_mode=governance_mode,
        ai_privacy_mode='cloud_allowed',
        owner_user_id=owner_id,
    )
    asset = types.SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=tid,
        drawer_id=drawer.id,
        origin_id=uuid.uuid4(),
        created_by=uploader_id,
        current_version_id=None,
        current_version_num=1,
        title='test.png',
        mime_type='image/png',
        tags_json=[],
        publish_status=status,
        extracted_metadata_json={'notify_mode': 'members'},
    )
    return asset, drawer


def test_concurrent_approve_after_reject_returns_409():
    asset, drawer = _make_asset_drawer(status='rejected')
    admin = types.SimpleNamespace(id=uuid.uuid4(), tenant_id=drawer.tenant_id, global_role='super_admin', display_name='总监管')
    subadmin = types.SimpleNamespace(id=uuid.uuid4(), tenant_id=drawer.tenant_id, global_role='sub_admin', display_name='李分管')
    db = _FakeDB(asset, drawer, actor_user=admin)
    principal = AuthPrincipal(user=subadmin)

    with (
        patch.object(gs, 'resolve_drawer_access', new=AsyncMock(return_value=ResolvedCapabilities(has_access=True, effective_role='maintainer', capabilities={'approve_access'}))),
        patch.object(gs, 'require_agent_delegation', new=AsyncMock(return_value=None)),
    ):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(gs.decide_asset_locked(db, asset_id=asset.id, decision='approve', note='', principal=principal))
    assert exc.value.status_code == 409
    assert '已驳回' in exc.value.detail
    assert asset.publish_status == 'rejected'


def test_super_admin_can_skip_stage1_and_sub_admin_cannot_approve_stage2():
    asset, drawer = _make_asset_drawer(status='pending_stage1', governance_mode='two_tier')
    admin = types.SimpleNamespace(id=uuid.uuid4(), tenant_id=drawer.tenant_id, global_role='super_admin', display_name='总监管')
    db = _FakeDB(asset, drawer)
    audits = []
    events = []

    async def fake_audit(*args, **kwargs):
        audits.append(kwargs)

    async def fake_event(*args, **kwargs):
        events.append(kwargs)

    with (
        patch.object(gs, 'resolve_drawer_access', new=AsyncMock(return_value=ResolvedCapabilities(has_access=True, effective_role='owner', capabilities={'approve_access'}))),
        patch.object(gs, 'require_agent_delegation', new=AsyncMock(return_value=None)),
        patch.object(gs, '_index_published_asset', new=AsyncMock()),
        patch.object(gs, 'record_audit', side_effect=fake_audit),
        patch.object(gs, 'publish_event', side_effect=fake_event),
        patch.object(gs, 'resolve_drawer_approver_ids', new=AsyncMock(return_value=[admin.id, uuid.uuid4()])),
        patch.object(gs, 'resolve_related_recipients', new=AsyncMock(return_value=[uuid.uuid4()])),
    ):
        res = asyncio.run(gs.decide_asset_locked(db, asset_id=asset.id, decision='approve', note='直接终审', principal=AuthPrincipal(user=admin)))
    assert res['publish_status'] == 'published'
    assert res['skipped_stage1'] is True
    assert audits[0]['detail_json']['skipped_stage1'] is True
    assert any('无需重复审批' in e['summary'] for e in events)
    assert any(e['event_type'] == 'drawer.file_published' for e in events)

    # Sub-admin trying to approve stage2 must receive 403
    asset2, drawer2 = _make_asset_drawer(status='pending_stage2', governance_mode='two_tier')
    subadmin = types.SimpleNamespace(id=uuid.uuid4(), tenant_id=drawer2.tenant_id, global_role='sub_admin', display_name='李分管')
    db2 = _FakeDB(asset2, drawer2)
    with (
        patch.object(gs, 'resolve_drawer_access', new=AsyncMock(return_value=ResolvedCapabilities(has_access=True, effective_role='maintainer', capabilities={'approve_access'}))),
        patch.object(gs, 'require_agent_delegation', new=AsyncMock(return_value=None)),
    ):
        with pytest.raises(HTTPException) as exc2:
            asyncio.run(gs.decide_asset_locked(db2, asset_id=asset2.id, decision='approve', note='', principal=AuthPrincipal(user=subadmin)))
    assert exc2.value.status_code == 403
    assert asset2.publish_status == 'pending_stage2'


def test_sub_admin_stage1_approve_moves_to_stage2_and_group_reply_ignored():
    asset, drawer = _make_asset_drawer(status='pending_stage1', governance_mode='two_tier')
    subadmin = types.SimpleNamespace(id=uuid.uuid4(), tenant_id=drawer.tenant_id, global_role='sub_admin', display_name='李分管')
    db = _FakeDB(asset, drawer)
    with (
        patch.object(gs, 'resolve_drawer_access', new=AsyncMock(return_value=ResolvedCapabilities(has_access=True, effective_role='maintainer', capabilities={'approve_access'}))),
        patch.object(gs, 'require_agent_delegation', new=AsyncMock(return_value=None)),
        patch.object(gs, 'record_audit', new=AsyncMock()),
        patch.object(gs, 'publish_event', new=AsyncMock()),
        patch.object(gs, 'resolve_drawer_approver_ids', new=AsyncMock(return_value=[subadmin.id])),
    ):
        res = asyncio.run(gs.decide_asset_locked(db, asset_id=asset.id, decision='approve', note='', principal=AuthPrincipal(user=subadmin)))
    assert res['publish_status'] == 'pending_stage2'
    assert res['skipped_stage1'] is False

    # Group chat must NEVER execute 1/2/3/4 approvals
    fake_access = types.SimpleNamespace(scopes={'governance:approve_content': {drawer.id}}, grant_ids={})
    out = asyncio.run(ars.try_handle_approval_reply(db, prompt='1', mode='group_mode', principal=AuthPrincipal(user=subadmin), steward_access=fake_access))
    assert out is None

    # DM without governance:approve_content scope must return clear Chinese hint (NOT None/LLM fallback)
    no_scope = types.SimpleNamespace(scopes={'kb:search': {drawer.id}}, grant_ids={})
    out2 = asyncio.run(ars.try_handle_approval_reply(db, prompt='1 fe4fd2', mode='dm_mode', principal=AuthPrincipal(user=subadmin), steward_access=no_scope))
    assert out2 is not None
    assert out2['status'] == 'denied_consent'
    assert '尚未开放' in out2['content']
