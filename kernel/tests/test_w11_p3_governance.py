"""Minimal behavior locks for Round 2 Wave A (W11 — Whitepaper P3 Governance):
- W11-1: Space-level Fork preserving immutable origin_id & parent_asset_id, independent ACL/quota, privacy non-relaxation, audit
- W11-2: External event subscriptions (Webhook HMAC-SHA256 + retry backoff + SSE stream + personal-drawer hard block + disabled body strip)
- W11-3: Employee offboarding atomic revocation (JWT/AgentToken/DelegationGrant/StewardMount/groups/grants) + collab transfer/dissolve + personal handover preserving origin_id + append-only audit
- W11-4: Department transfer + UserGroup CRUD & explicit space DrawerGrant revocation on group delete
"""
from __future__ import annotations

import uuid

import httpx
from sqlalchemy import select

from app.core.tenant import DEFAULT_TENANT_ID, tenant_scope
from app.models.audit import AuditLog
from app.models.drawer import Drawer, DrawerGrant
from app.models.org import UserGroupMember
from app.models.registry import ExternalEventSubscription
from app.models.steward import AgentPersona, StewardMount
from app.models.wiki_and_ai import AgentDelegationGrant, AgentToken, WikiPage
from app.services.external_event_service import (
    deliver_single_external_event,
    publish_external_event,
    verify_external_event_signature,
)


async def _login(client, username: str, password: str) -> dict[str, str]:
    resp = await client.post('/api/v1/auth/login', json={'username': username, 'password': password})
    assert resp.status_code == 200, resp.text
    return {'Authorization': f'Bearer {resp.json()["access_token"]}'}


async def test_w11_1_space_fork_preserves_origin_privacy_and_quota(client, db_session_factory):
    admin_h = await _login(client, 'admin', 'Admin@123456')
    emp_h = await _login(client, 'zhangsan', 'User@123456')

    me_emp = (await client.get('/api/v1/auth/me', headers=emp_h)).json()
    emp_id = me_emp['id']

    # Create source collab drawer with local_only privacy
    src_resp = await client.post(
        '/api/v1/drawers',
        headers=admin_h,
        json={
            'name': 'W11源空间',
            'description': '源空间说明',
            'drawer_type': 'collab',
            'carve_quota_mb': 128,
            'ai_privacy_mode': 'local_only',
            'auto_compile_wiki': False,
        },
    )
    assert src_resp.status_code == 201, src_resp.text
    src_drawer = src_resp.json()
    src_drawer_id = src_drawer['id']

    # Upload an asset into source drawer
    up_resp = await client.post(
        f'/api/v1/drawers/{src_drawer_id}/assets',
        headers=admin_h,
        files={'file': ('q1-report.txt', b'Q1 revenue 100M', 'text/plain')},
        data={'commit_message': 'initial upload'},
    )
    assert up_resp.status_code == 201, up_resp.text
    src_asset = up_resp.json()

    # Add a WikiPage in source drawer
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            db.add(
                WikiPage(
                    tenant_id=DEFAULT_TENANT_ID,
                    drawer_id=uuid.UUID(src_drawer_id),
                    slug='overview',
                    title='空间总览',
                    page_type='topic',
                    content_md='# 源空间总览\n\n内容',
                )
            )
            await db.commit()

    # Grant employee editor role on source drawer
    gr = await client.post(
        f'/api/v1/drawers/{src_drawer_id}/grants',
        headers=admin_h,
        json={'subject_type': 'user', 'subject_id': emp_id, 'role': 'editor'},
    )
    assert gr.status_code in (200, 201), gr.text

    # Non-super_admin CANNOT relax local_only -> cloud_allowed
    relax_resp = await client.post(
        f'/api/v1/drawers/{src_drawer_id}/fork',
        headers=emp_h,
        json={
            'name': '企图放宽隐私的派生空间',
            'carve_quota_mb': 64,
            'ai_privacy_mode': 'cloud_allowed',
            'include_assets': True,
            'include_wiki': True,
        },
    )
    assert relax_resp.status_code == 403, relax_resp.text

    # Fork keeping local_only succeeds
    fork_resp = await client.post(
        f'/api/v1/drawers/{src_drawer_id}/fork',
        headers=emp_h,
        json={
            'name': 'W11派生空间',
            'description': '独立工作分支',
            'carve_quota_mb': 64,
            'ai_privacy_mode': 'local_only',
            'include_assets': True,
            'include_wiki': True,
        },
    )
    assert fork_resp.status_code == 201, fork_resp.text
    fork_data = fork_resp.json()
    forked_drawer = fork_data['drawer']
    assert forked_drawer['forked_from_drawer_id'] == src_drawer_id
    assert forked_drawer['owner_user_id'] == emp_id
    assert forked_drawer['ai_privacy_mode'] == 'local_only'
    assert fork_data['copied_assets'] == 1
    assert fork_data['copied_wikis'] == 1

    # Verify immutable origin_id & parent_asset_id & derivation_type='fork'
    forked_assets = (
        await client.get(f'/api/v1/drawers/{forked_drawer["id"]}/assets', headers=emp_h)
    ).json()
    assert len(forked_assets) == 1
    assert forked_assets[0]['origin_id'] == src_asset['origin_id']
    assert forked_assets[0]['parent_asset_id'] == src_asset['id']
    assert forked_assets[0]['derivation_type'] == 'fork'

    # Non-owner cannot fork another user's personal drawer
    admin_drawers = (await client.get('/api/v1/drawers', headers=admin_h)).json()['accessible']
    admin_personal = next(d for d in admin_drawers if d['drawer_type'] == 'personal')
    deny_personal = await client.post(
        f'/api/v1/drawers/{admin_personal["id"]}/fork',
        headers=emp_h,
        json={'name': '非法派生', 'carve_quota_mb': 32},
    )
    assert deny_personal.status_code == 403, deny_personal.text

    # Audit log recorded
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            audit = await db.scalar(
                select(AuditLog).where(
                    AuditLog.action == 'drawer.fork',
                    AuditLog.drawer_id == uuid.UUID(forked_drawer['id']),
                )
            )
            assert audit is not None


async def test_w11_2_external_event_subscriptions_hmac_retry_sse_and_privacy(
    client, db_session_factory
):
    admin_h = await _login(client, 'admin', 'Admin@123456')

    drawers = (await client.get('/api/v1/drawers', headers=admin_h)).json()['accessible']
    personal_drawer = next(d for d in drawers if d['drawer_type'] == 'personal')

    # Hard redline: cannot create subscription targeting a personal drawer
    deny_sub = await client.post(
        '/api/v1/biz-registry/event-subscriptions',
        headers=admin_h,
        json={
            'service_id': 'svc_alpha',
            'name': '非法个人空间订阅',
            'delivery_mode': 'webhook',
            'webhook_url': 'https://hooks.example.test/events',
            'drawer_id': personal_drawer['id'],
        },
    )
    assert deny_sub.status_code == 403, deny_sub.text

    # Create active collab drawer & disabled collab drawer
    c1 = (
        await client.post(
            '/api/v1/drawers',
            headers=admin_h,
            json={
                'name': 'W11事件空间',
                'drawer_type': 'collab',
                'carve_quota_mb': 64,
                'ai_privacy_mode': 'cloud_allowed',
            },
        )
    ).json()
    c_disabled = (
        await client.post(
            '/api/v1/drawers',
            headers=admin_h,
            json={
                'name': 'W11禁AI空间',
                'drawer_type': 'collab',
                'carve_quota_mb': 64,
                'ai_privacy_mode': 'disabled',
            },
        )
    ).json()

    # Create Webhook subscription -> one-time signing_secret returned
    wh_resp = await client.post(
        '/api/v1/biz-registry/event-subscriptions',
        headers=admin_h,
        json={
            'service_id': 'svc_alpha',
            'name': '业务回调Webhook',
            'delivery_mode': 'webhook',
            'webhook_url': 'https://hooks.example.test/callback',
            'event_types': ['asset.published', 'drawer.forked'],
        },
    )
    assert wh_resp.status_code == 201, wh_resp.text
    wh_sub = wh_resp.json()
    secret = wh_sub['signing_secret']
    assert secret.startswith('whsec_')

    # GET list never exposes signing_secret again
    listed = (await client.get('/api/v1/biz-registry/event-subscriptions', headers=admin_h)).json()
    matched = next(s for s in listed['subscriptions'] if s['id'] == wh_sub['id'])
    assert 'signing_secret' not in matched
    assert matched['has_signing_secret'] is True

    # Create SSE subscription
    sse_resp = await client.post(
        '/api/v1/biz-registry/event-subscriptions',
        headers=admin_h,
        json={
            'service_id': 'svc_beta',
            'name': 'SSE事件流',
            'delivery_mode': 'sse',
            'event_types': ['*'],
        },
    )
    assert sse_resp.status_code == 201, sse_resp.text
    sse_sub_id = sse_resp.json()['id']

    # Publish events directly to verify personal-block, disabled-strip, HMAC signing & retry backoff
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            # 1) Personal drawer -> zero deliveries
            d_personal = await publish_external_event(
                db,
                tenant_id=DEFAULT_TENANT_ID,
                event_type='asset.published',
                drawer_id=uuid.UUID(personal_drawer['id']),
                payload={'summary': 'top secret personal note'},
            )
            assert d_personal == []

            # 2) Disabled drawer -> body/summary stripped
            d_disabled = await publish_external_event(
                db,
                tenant_id=DEFAULT_TENANT_ID,
                event_type='asset.published',
                drawer_id=uuid.UUID(c_disabled['id']),
                payload={'summary': 'sensitive body', 'content': 'raw text', 'asset_id': 'a1'},
            )
            assert len(d_disabled) == 2
            for item in d_disabled:
                assert 'summary' not in item.payload_json
                assert 'content' not in item.payload_json
                assert item.payload_json['asset_id'] == 'a1'

            # 3) Normal collab drawer -> deliver with 503 retry then 200 HMAC-verified
            d_normal = await publish_external_event(
                db,
                tenant_id=DEFAULT_TENANT_ID,
                event_type='asset.published',
                drawer_id=uuid.UUID(c1['id']),
                payload={'summary': 'normal collab update', 'asset_id': 'a2'},
            )
            await db.commit()

            wh_delivery = next(d for d in d_normal if str(d.subscription_id) == wh_sub['id'])
            sub_row = await db.scalar(
                select(ExternalEventSubscription).where(
                    ExternalEventSubscription.id == uuid.UUID(wh_sub['id'])
                )
            )
            captured: list[tuple[dict[str, str], bytes]] = []
            statuses = [503, 200]

            def handler(request: httpx.Request) -> httpx.Response:
                captured.append((dict(request.headers), request.content))
                return httpx.Response(statuses.pop(0), text='ok')

            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_http:
                s1 = await deliver_single_external_event(db, wh_delivery, sub_row, http_client=mock_http)
                assert s1 == 'retrying'
                assert wh_delivery.attempt_count == 1
                assert wh_delivery.next_retry_at is not None

                s2 = await deliver_single_external_event(db, wh_delivery, sub_row, http_client=mock_http)
                assert s2 == 'delivered'
                assert wh_delivery.attempt_count == 2
                assert wh_delivery.http_status == 200
            await db.commit()

            # Verify HMAC-SHA256 signature on delivered request
            hdrs, body_bytes = captured[-1]
            sig = hdrs.get('x-drawerhub-signature') or hdrs.get('X-DrawerHub-Signature', '')
            ts = int(hdrs.get('x-drawerhub-timestamp') or hdrs.get('X-DrawerHub-Timestamp', '0'))
            evt_id = hdrs.get('x-drawerhub-event-id') or hdrs.get('X-DrawerHub-Event-Id', '')
            assert verify_external_event_signature(secret, ts, evt_id, body_bytes, sig) is True
            assert verify_external_event_signature('wrong_secret', ts, evt_id, body_bytes, sig) is False

    # Verify SSE stream endpoint returns events cleanly with once=true
    sse_stream = await client.get(
        f'/api/v1/biz-registry/event-subscriptions/{sse_sub_id}/stream?once=true',
        headers=admin_h,
    )
    assert sse_stream.status_code == 200, sse_stream.text
    assert 'text/event-stream' in sse_stream.headers.get('content-type', '')
    assert 'event: asset.published' in sse_stream.text
    assert 'event: end' in sse_stream.text

    # Verify delivery logs endpoint
    logs = (
        await client.get(
            f'/api/v1/biz-registry/event-subscriptions/{wh_sub["id"]}/deliveries',
            headers=admin_h,
        )
    ).json()
    assert any(d['status'] == 'delivered' for d in logs['deliveries'])


async def test_w11_3_employee_offboarding_atomic_revocation_and_handover(
    client, db_session_factory
):
    admin_h = await _login(client, 'admin', 'Admin@123456')

    # Create departing employee and successor
    u_dep = (
        await client.post(
            '/api/v1/org/users',
            headers=admin_h,
            json={
                'username': 'w11_departing',
                'email': 'w11_departing@company.local',
                'password': 'User@123456',
                'display_name': '离职测试员',
                'global_role': 'employee',
                'quota_limit_gb': 2,
            },
        )
    ).json()
    u_succ = (
        await client.post(
            '/api/v1/org/users',
            headers=admin_h,
            json={
                'username': 'w11_successor',
                'email': 'w11_successor@company.local',
                'password': 'User@123456',
                'display_name': '接手测试员',
                'global_role': 'employee',
                'quota_limit_gb': 2,
            },
        )
    ).json()

    dep_h = await _login(client, 'w11_departing', 'User@123456')
    succ_h = await _login(client, 'w11_successor', 'User@123456')

    # Departing user creates a collab drawer
    collab = (
        await client.post(
            '/api/v1/drawers',
            headers=dep_h,
            json={'name': '离职人员协同空间', 'drawer_type': 'collab', 'carve_quota_mb': 64},
        )
    ).json()

    # Departing user uploads a file into their personal drawer
    dep_drawers = (await client.get('/api/v1/drawers', headers=dep_h)).json()['accessible']
    dep_personal = next(d for d in dep_drawers if d['drawer_type'] == 'personal')
    personal_asset = (
        await client.post(
            f'/api/v1/drawers/{dep_personal["id"]}/assets',
            headers=dep_h,
            files={'file': ('handover-notes.txt', b'Important client handover', 'text/plain')},
            data={'commit_message': 'personal note'},
        )
    ).json()

    # Create an AgentToken + DelegationGrant + StewardMount + UserGroup membership for departing user
    tok_resp = await client.post(
        '/api/v1/agents/tokens',
        headers=dep_h,
        json={'name': '离职测试Token', 'agent_type': 'mcp_generic'},
    )
    assert tok_resp.status_code == 201, tok_resp.text
    raw_agent_token = tok_resp.json()['raw_token']
    agent_token_id = uuid.UUID(tok_resp.json()['id'])

    mount_tok_resp = await client.post(
        '/api/v1/agents/tokens',
        headers=dep_h,
        json={'name': '离职测试助手Token', 'agent_type': 'mcp_generic'},
    )
    assert mount_tok_resp.status_code == 201, mount_tok_resp.text
    mount_token_id = uuid.UUID(mount_tok_resp.json()['id'])

    grp = (
        await client.post(
            '/api/v1/org/groups',
            headers=admin_h,
            json={'name': '离职测试组', 'member_user_ids': [u_dep['id']]},
        )
    ).json()

    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            persona = AgentPersona(
                tenant_id=DEFAULT_TENANT_ID,
                owner_scope='user_personal',
                owner_user_id=uuid.UUID(u_dep['id']),
                name='离职测试人格',
            )
            db.add(persona)
            await db.flush()
            db.add(
                AgentDelegationGrant(
                    tenant_id=DEFAULT_TENANT_ID,
                    agent_token_id=agent_token_id,
                    user_id=uuid.UUID(u_dep['id']),
                    scope_key='drawer.read',
                    is_enabled=True,
                )
            )
            db.add(
                StewardMount(
                    tenant_id=DEFAULT_TENANT_ID,
                    owner_user_id=uuid.UUID(u_dep['id']),
                    name='离职员工助手',
                    mount_scope='user_personal_hosted',
                    runtime_type='self_runtime',
                    persona_id=persona.id,
                    service_agent_token_id=mount_token_id,
                    status='active',
                )
            )
            await db.commit()

    # Execute offboarding
    off_resp = await client.post(
        f'/api/v1/org/users/{u_dep["id"]}/offboard',
        headers=admin_h,
        json={
            'reason': '正常离职交接',
            'collab_action': 'transfer',
            'collab_target_user_id': u_succ['id'],
            'personal_action': 'transfer',
            'personal_target_user_id': u_succ['id'],
            'remove_from_department': True,
        },
    )
    assert off_resp.status_code == 200, off_resp.text
    summary = off_resp.json()
    assert summary['status'] == 'disabled'
    assert summary['revoked_tokens'] >= 1
    assert summary['revoked_grants'] >= 1
    assert summary['disabled_mounts'] >= 1
    assert summary['handed_over_assets'] == 1

    # Immediate JWT invalidation & AgentToken invalidation
    me_after = await client.get('/api/v1/auth/me', headers=dep_h)
    assert me_after.status_code in (401, 403), me_after.text
    tok_after = await client.get(
        '/api/v1/drawers', headers={'Authorization': f'Bearer {raw_agent_token}'}
    )
    assert tok_after.status_code in (401, 403), tok_after.text

    # Verify collab drawer transferred, personal drawer archived/disabled, successor received asset with immutable origin_id
    succ_drawers = (await client.get('/api/v1/drawers', headers=succ_h)).json()['accessible']
    transferred_collab = next(d for d in succ_drawers if d['id'] == collab['id'])
    assert transferred_collab['owner_user_id'] == u_succ['id']

    succ_personal = next(d for d in succ_drawers if d['drawer_type'] == 'personal')
    succ_assets = (
        await client.get(f'/api/v1/drawers/{succ_personal["id"]}/assets', headers=succ_h)
    ).json()
    handed = [a for a in succ_assets if a['origin_id'] == personal_asset['origin_id']]
    assert len(handed) == 1
    assert handed[0]['parent_asset_id'] == personal_asset['id']
    assert handed[0]['derivation_type'] == 'offboarding_handover'

    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            dep_p = await db.scalar(select(Drawer).where(Drawer.id == uuid.UUID(dep_personal['id'])))
            assert dep_p.status == 'archived'
            assert dep_p.ai_privacy_mode == 'disabled'
            tok_row = await db.scalar(select(AgentToken).where(AgentToken.id == agent_token_id))
            assert tok_row.is_active is False
            gm = await db.scalar(
                select(UserGroupMember).where(
                    UserGroupMember.group_id == uuid.UUID(grp['id']),
                    UserGroupMember.user_id == uuid.UUID(u_dep['id']),
                )
            )
            assert gm is None
            audit = await db.scalar(
                select(AuditLog).where(
                    AuditLog.action == 'org.user_offboard',
                    AuditLog.target_id == uuid.UUID(u_dep['id']),
                )
            )
            assert audit is not None


async def test_w11_4_department_transfer_and_group_grant_lifecycle(client, db_session_factory):
    admin_h = await _login(client, 'admin', 'Admin@123456')

    d1 = (await client.post('/api/v1/org/departments', headers=admin_h, json={'name': 'W11甲部'})).json()
    d2 = (await client.post('/api/v1/org/departments', headers=admin_h, json={'name': 'W11乙部'})).json()

    emp = (
        await client.post(
            '/api/v1/org/users',
            headers=admin_h,
            json={
                'username': 'w11_grp_emp',
                'email': 'w11_grp_emp@company.local',
                'password': 'User@123456',
                'display_name': '小组测试员',
                'department_id': d1['id'],
                'global_role': 'employee',
                'quota_limit_gb': 1,
            },
        )
    ).json()
    emp_h = await _login(client, 'w11_grp_emp', 'User@123456')

    # Transfer department d1 -> d2
    tr = await client.patch(
        f'/api/v1/org/users/{emp["id"]}/department',
        headers=admin_h,
        json={'department_id': d2['id']},
    )
    assert tr.status_code == 200, tr.text
    assert tr.json()['department_id'] == d2['id']

    # Create group, add member, grant group on collab drawer
    grp = (
        await client.post(
            '/api/v1/org/groups',
            headers=admin_h,
            json={'name': 'W11专项小组', 'description': '跨部门专项', 'member_user_ids': [emp['id']]},
        )
    ).json()
    collab = (
        await client.post(
            '/api/v1/drawers',
            headers=admin_h,
            json={'name': 'W11小组授权空间', 'drawer_type': 'collab', 'carve_quota_mb': 64},
        )
    ).json()
    g_resp = await client.post(
        f'/api/v1/drawers/{collab["id"]}/grants',
        headers=admin_h,
        json={'subject_type': 'group', 'subject_id': grp['id'], 'role': 'editor'},
    )
    assert g_resp.status_code in (200, 201), g_resp.text

    # Employee sees the drawer via group grant
    before_ids = {d['id'] for d in (await client.get('/api/v1/drawers', headers=emp_h)).json()['accessible']}
    assert collab['id'] in before_ids

    # Delete group -> cleans up DrawerGrant & immediately revokes access
    del_resp = await client.delete(f'/api/v1/org/groups/{grp["id"]}', headers=admin_h)
    assert del_resp.status_code == 204, del_resp.text

    after_ids = {d['id'] for d in (await client.get('/api/v1/drawers', headers=emp_h)).json()['accessible']}
    assert collab['id'] not in after_ids

    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            leftover = await db.scalar(
                select(DrawerGrant).where(
                    DrawerGrant.subject_type == 'group',
                    DrawerGrant.subject_id == uuid.UUID(grp['id']),
                )
            )
            assert leftover is None
            del_audit = await db.scalar(
                select(AuditLog).where(
                    AuditLog.action == 'org.group_delete',
                    AuditLog.target_id == uuid.UUID(grp['id']),
                )
            )
            assert del_audit is not None
            tr_audit = await db.scalar(
                select(AuditLog).where(
                    AuditLog.action == 'org.user_department_transfer',
                    AuditLog.target_id == uuid.UUID(emp['id']),
                )
            )
            assert tr_audit is not None
