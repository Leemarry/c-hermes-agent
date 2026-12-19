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
from app.services import prompt_registry_service as prs
from app.services import review_assessment_service as ras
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
        if 'FROM drawers' in txt:
            return _FakeResult(row=self.drawer)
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


def test_parse_assessment_json_clamps_and_rejects_bad():
    assert ras.parse_assessment_json('普通文字无JSON') is None
    parsed = ras.parse_assessment_json(
        '```json\n{"content_brief":"<b>客户报价表</b>","kb_match_level":"unknown","matched_refs":["报价规范","  ","A","B"],"recommendation":"reject","stars":9,"reason":"与抽屉不符"}\n```'
    )
    assert parsed is not None
    assert parsed['content_brief'] == '客户报价表'
    assert parsed['kb_match_level'] == 'medium'
    assert parsed['stars'] == 5 and parsed['stars_text'] == '★★★★★'
    assert parsed['recommendation_label'] == '建议驳回'
    assert len(parsed['matched_refs']) == 3
    low = ras.parse_assessment_json('{"stars": -2, "kb_match_level": "irrelevant", "recommendation": "reject"}')
    assert low is not None and low['stars'] == 1 and low['stars_text'] == '★☆☆☆☆'


def test_assess_submission_custom_prompt_cache_invalidation_and_fallback():
    asset, drawer = _make_asset_drawer(status='pending_stage1')
    drawer.wiki_schema_json = {'review_prompt': '只收录与客户签约相关的材料，无关人物图给1星。'}
    drawer.description = '存放核心客户签约资料与案例'
    version = types.SimpleNamespace(version_num=1)
    kb_ctx = {
        'wiki_pages': [{'title': '华东客户签约手册', 'excerpt': '签约流程与报价红线'}],
        'existing_assets': [{'title': 'demo_contract.pdf', 'tags': ['合同'], 'mime_type': 'application/pdf'}],
    }
    prompts_seen = []

    async def fake_llm(db, *, ai_privacy_mode, system_prompt, user_prompt, max_tokens=420):
        prompts_seen.append(user_prompt)
        return '{"content_brief":"无关测试人像图","kb_match_level":"irrelevant","matched_refs":["华东客户签约手册"],"recommendation":"reject","stars":1,"reason":"与签约资料主题无关"}'

    db = _FakeDB(asset, drawer)
    with (
        patch.object(ras, 'load_drawer_kb_context', new=AsyncMock(return_value=kb_ctx)),
        patch.object(ras, 'call_text_llm', side_effect=fake_llm),
    ):
        r1 = asyncio.run(ras.assess_submission_value(db, drawer=drawer, asset=asset, version=version, extracted_text='人像图片', collection_name='图库'))
        assert r1['criteria_source'] == 'drawer' and r1['stars'] == 1 and r1['kb_match_level'] == 'irrelevant'
        assert '只收录与客户签约相关的材料' in prompts_seen[0]
        assert '华东客户签约手册' in prompts_seen[0]
        # Same prompt & version -> hits cache
        r2 = asyncio.run(ras.assess_submission_value(db, drawer=drawer, asset=asset, version=version, extracted_text='人像图片', collection_name='图库'))
        assert r2['criteria_hash'] == r1['criteria_hash'] and len(prompts_seen) == 1
        # Reviewer edits prompt -> automatically re-evaluates
        drawer.wiki_schema_json = {'review_prompt': '品牌宣传配图也可以接收。'}
        r3 = asyncio.run(ras.assess_submission_value(db, drawer=drawer, asset=asset, version=version, extracted_text='人像图片', collection_name='图库'))
        assert len(prompts_seen) == 2 and r3['criteria_hash'] != r1['criteria_hash']

    # ai_privacy_mode='disabled' -> deterministic duplicate detection fallback
    drawer.ai_privacy_mode = 'disabled'
    asset.extracted_metadata_json = {}
    asset.title = 'demo_contract.pdf'
    with patch.object(ras, 'load_drawer_kb_context', new=AsyncMock(return_value=kb_ctx)):
        rf = asyncio.run(ras.assess_submission_value(db, drawer=drawer, asset=asset, version=version, extracted_text='', collection_name='通用文档'))
    assert rf['source'] == 'rule_fallback' and rf['kb_match_level'] == 'duplicate' and rf['stars'] == 2


def test_build_approval_card_payload_and_reviewer_narrow_update():
    summary, card = ras.build_approval_card_payload(
        stage_label='待初审',
        short_code='fe4fd2',
        drawer_label='核心客户资源大抽屉 / 图库',
        title='test.png',
        version_num=1,
        uploader_name='张三',
        tags=['图片'],
        assessment={
            'content_brief': '无关测试图',
            'kb_match_label': '主题无关',
            'matched_refs': ['华东客户签约手册'],
            'stars': 1,
            'stars_text': '★☆☆☆☆',
            'recommendation_label': '建议驳回',
            'reason': '与客户签约库无业务关联',
        },
    )
    assert '★☆☆☆☆ 建议驳回' in summary and '主题无关' in summary and '华东客户签约手册' in summary
    assert card['stars'] == 1 and card['kb_match_label'] == '主题无关'

    # Narrow permission check on PATCH /drawers/{id}: approve_access may ONLY edit review_prompt
    from app.api.routes import drawers as drawers_route
    from app.schemas import DrawerUpdate

    asset, drawer = _make_asset_drawer()
    drawer.wiki_schema_json = {'keep_me': True}
    subadmin = types.SimpleNamespace(id=uuid.uuid4(), tenant_id=drawer.tenant_id, global_role='sub_admin', display_name='李分管')
    db = _FakeDB(asset, drawer)
    principal = AuthPrincipal(user=subadmin)

    with patch.object(drawers_route, 'resolve_drawer_access', new=AsyncMock(return_value=ResolvedCapabilities(has_access=True, effective_role='maintainer', capabilities={'approve_access'}))):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(drawers_route.update_drawer(drawer.id, DrawerUpdate(visibility_mode='org_open'), principal=principal, db=db))
        assert exc.value.status_code == 403

    drawer.acl_version = 1
    fake_out = {'id': drawer.id}
    with (
        patch.object(drawers_route, 'resolve_drawer_access', new=AsyncMock(return_value=ResolvedCapabilities(has_access=True, effective_role='maintainer', capabilities={'approve_access'}))),
        patch.object(drawers_route, 'record_audit', new=AsyncMock()),
        patch.object(drawers_route, '_serialize_drawer', new=AsyncMock(return_value=(fake_out, True))),
    ):
        res = asyncio.run(drawers_route.update_drawer(drawer.id, DrawerUpdate(review_prompt='  优先收录客户签约资料  '), principal=principal, db=db))
    assert res is fake_out
    assert drawer.wiki_schema_json == {'keep_me': True, 'review_prompt': '优先收录客户签约资料'}


def test_prompt_registry_three_tier_precedence_and_tenant_update():
    tid = uuid.uuid4()
    tenant = types.SimpleNamespace(id=tid, settings_json={'other': 1})
    drawer = types.SimpleNamespace(tenant_id=tid, wiki_schema_json={})

    class _TenantDB:
        async def execute(self, stmt):
            return _FakeResult(row=tenant)

        async def flush(self):
            pass

    tdb = _TenantDB()
    # 1) Default fallback
    txt, src, _ = asyncio.run(prs.resolve_prompt(tdb, 'review_assessment', drawer=drawer))
    assert src == 'default' and '不要描写人物外貌' in txt
    # 2) Tenant-level override via unified updater
    item = asyncio.run(prs.update_tenant_prompt(tdb, tid, 'review_assessment', '全局审核规范：仅收录业务资料。'))
    assert item['source'] == 'tenant' and tenant.settings_json['other'] == 1
    txt2, src2, _ = asyncio.run(prs.resolve_prompt(tdb, 'review_assessment', drawer=drawer))
    assert src2 == 'tenant' and txt2 == '全局审核规范：仅收录业务资料。'
    # 3) Drawer-level override beats tenant template
    drawer.wiki_schema_json = {'review_prompt': '本抽屉专属规则：只收合同。'}
    txt3, src3, _ = asyncio.run(prs.resolve_prompt(tdb, 'review_assessment', drawer=drawer))
    assert src3 == 'drawer' and txt3 == '本抽屉专属规则：只收合同。'
    # 4) Constraint wrapping stays enforced in code for JSON prompts
    cls_txt, cls_src, _ = asyncio.run(prs.resolve_prompt(tdb, 'asset_classify', drawer=drawer, include_constraint=True))
    assert cls_src == 'default' and 'matched_collection_name' in cls_txt
    # 5) Resetting tenant prompt clears key cleanly while preserving unrelated settings
    reset_item = asyncio.run(prs.update_tenant_prompt(tdb, tid, 'review_assessment', '   '))
    assert reset_item['source'] == 'default' and 'prompt_templates' not in tenant.settings_json
    assert tenant.settings_json == {'other': 1}
    # 6) Unknown key fails fast
    with pytest.raises(KeyError):
        asyncio.run(prs.resolve_prompt(tdb, 'nonexistent_key'))
    # 7) image_vision default explicitly avoids verbose appearance descriptions
    vis_spec = prs.get_prompt_spec('image_vision')
    assert '不要冗长描写人物外貌' in vis_spec.default_text
