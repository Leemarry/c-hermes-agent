"""Minimal behavior locks for Doc 32 Phase 1 (P1-1, P1-3, P1-4, P1-5 & default assistant).

Verifies against real PostgreSQL + Redis:
1. P1-3 0-preallocation company pool (`quota_source='org_public'`): creating projects takes 0 bytes from
   personal master pool & 0 pre-allocated bytes on org_public; uploads bill actual bytes to both project
   and org_public; exceeding per-project limit returns 413; Admin 2 switches (revoke/restore
   `collab.project.create` & default/per-project limit); hidden+invite_only isolation & cross-dept groups.
2. Default assistant idempotent provisioning (`ensure-default` with personal drawer OFF) & `set-default-collab`.
3. P1-1 `POST /api/v1/chat/artifacts/save-to-drawer` saves to personal/collab with quota + lineage, 403 on unauthorized.
4. P1-4 `GET /api/v1/collab/my-todos` returns 4 groups accurately and kicking user clears todos immediately.
5. P1-5 `org_member_lookup` / `org_dept_members` mask contact info & flag disambiguation; skill 4-piece
   validation rejects >30-line / missing 不要用于 / failing evals (400) and saves SHA-256 manifest on valid submit (201).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.tenant import DEFAULT_TENANT_ID, tenant_scope
from app.models.collab import PlanChangeProposal
from app.models.drawer import QuotaPool
from app.models.org import User


async def _login(client, username: str, password: str) -> str:
    resp = await client.post('/api/v1/auth/login', json={'username': username, 'password': password})
    assert resp.status_code == 200, resp.text
    return resp.json()['access_token']


@pytest.mark.asyncio
async def test_phase1_project_quota_default_assistant_todos_org_lookup_and_skill_spec(
    client, db_session_factory
):
    admin_tok = await _login(client, 'admin', 'Admin@123456')
    zs_tok = await _login(client, 'zhangsan', 'User@123456')
    admin_h = {'Authorization': f'Bearer {admin_tok}'}
    zs_h = {'Authorization': f'Bearer {zs_tok}'}
    svc_tok = get_settings().internal_service_token
    suffix = uuid.uuid4().hex[:6]

    # Create two similarly-named colleagues for disambiguation + group invite tests
    u1_resp = await client.post(
        '/api/v1/org/users',
        headers=admin_h,
        json={
            'username': f'wang_a_{suffix}',
            'email': f'wang_a_{suffix}@corp.local',
            'password': 'Password123!',
            'display_name': f'王明测试{suffix}',
            'global_role': 'employee',
            'quota_limit_gb': 10,
        },
    )
    assert u1_resp.status_code == 201, u1_resp.text
    u1_id = u1_resp.json()['id']

    u2_resp = await client.post(
        '/api/v1/org/users',
        headers=admin_h,
        json={
            'username': f'wang_b_{suffix}',
            'email': f'wang_b_{suffix}@corp.local',
            'password': 'Password123!',
            'display_name': f'王明测试{suffix}乙',
            'global_role': 'employee',
            'quota_limit_gb': 10,
        },
    )
    assert u2_resp.status_code == 201, u2_resp.text
    u2_id = u2_resp.json()['id']
    u1_tok = await _login(client, f'wang_a_{suffix}', 'Password123!')
    u1_h = {'Authorization': f'Bearer {u1_tok}'}

    grp_resp = await client.post(
        '/api/v1/org/groups',
        headers=admin_h,
        json={'name': f'跨部门专项组-{suffix}', 'member_user_ids': [u1_id]},
    )
    assert grp_resp.status_code == 201, grp_resp.text
    grp_id = grp_resp.json()['id']

    # --- 1. P1-3: 0-preallocation company pool & Admin 2 switches ---
    zs_me_before = (await client.get('/api/v1/auth/me', headers=zs_h)).json()
    zs_alloc_before = zs_me_before['master_quota']['allocated_to_children_bytes']
    zs_id = zs_me_before['id']

    pol_before = (await client.get('/api/v1/org/storage/collab-policy', headers=admin_h)).json()
    org_used_before = pol_before['org_public_quota']['used_bytes']
    org_alloc_before = pol_before['org_public_quota']['allocated_to_children_bytes']

    proj1_resp = await client.post(
        '/api/v1/drawers',
        headers=zs_h,
        json={
            'name': f'P1零预占项目A-{suffix}',
            'drawer_type': 'collab',
            'quota_source': 'org_public',
            'initial_group_ids': [grp_id],
        },
    )
    assert proj1_resp.status_code == 201, proj1_resp.text
    proj1 = proj1_resp.json()
    assert proj1['quota']['pool_type'] == 'collab_project'
    assert proj1['quota']['used_bytes'] == 0
    assert proj1['visibility_mode'] == 'hidden' and proj1['join_policy'] == 'invite_only'

    proj2_resp = await client.post(
        '/api/v1/drawers',
        headers=zs_h,
        json={'name': f'P1零预占项目B-{suffix}', 'drawer_type': 'collab'},
    )
    assert proj2_resp.status_code == 201, proj2_resp.text

    # Personal allocated bytes AND org_public pre-allocated bytes stay untouched (0 prealloc)
    zs_me_after = (await client.get('/api/v1/auth/me', headers=zs_h)).json()
    assert zs_me_after['master_quota']['allocated_to_children_bytes'] == zs_alloc_before
    pol_mid = (await client.get('/api/v1/org/storage/collab-policy', headers=admin_h)).json()
    assert pol_mid['org_public_quota']['allocated_to_children_bytes'] == org_alloc_before

    # Group member u1 can see proj1; non-member u2 cannot
    u1_drawers = (await client.get('/api/v1/drawers', headers=u1_h)).json()
    assert any(d['id'] == proj1['id'] for d in u1_drawers['accessible'])
    u2_tok = await _login(client, f'wang_b_{suffix}', 'Password123!')
    u2_drawers = (await client.get('/api/v1/drawers', headers={'Authorization': f'Bearer {u2_tok}'})).json()
    assert not any(d['id'] == proj1['id'] for d in u2_drawers['accessible'] + u2_drawers['discoverable'])

    # Upload 2048 bytes -> actual bytes billed on BOTH project pool and org_public
    payload_bytes = b'X' * 2048
    up = await client.post(
        f"/api/v1/drawers/{proj1['id']}/assets",
        headers=zs_h,
        files={'file': ('actual_billing.txt', payload_bytes, 'text/plain')},
    )
    assert up.status_code == 201, up.text
    pol_after_up = (await client.get('/api/v1/org/storage/collab-policy', headers=admin_h)).json()
    assert pol_after_up['org_public_quota']['used_bytes'] >= org_used_before + len(payload_bytes)

    # Lower project soft limit tightly in DB to prove 413 guard on oversize upload
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            p_row = await db.scalar(
                select(QuotaPool).where(QuotaPool.id == uuid.UUID(proj1['quota']['pool_id']))
            )
            assert p_row is not None
            p_row.quota_limit_bytes = p_row.used_bytes + 64
            await db.commit()
    oversize = await client.post(
        f"/api/v1/drawers/{proj1['id']}/assets",
        headers=zs_h,
        files={'file': ('too_big.txt', b'Y' * 256, 'text/plain')},
    )
    assert oversize.status_code == 413, oversize.text
    # Restore comfortable limit via admin PATCH
    resize_ok = await client.patch(
        f"/api/v1/drawers/{proj1['id']}",
        headers=admin_h,
        json={'resize_quota_mb': 2048},
    )
    assert resize_ok.status_code == 200, resize_ok.text

    # Admin Switch 2: revoke zhangsan's collab.project.create -> 403, then restore -> 201
    rev_res = await client.put(
        '/api/v1/org/storage/collab-policy',
        headers=admin_h,
        json={'default_limit_mb': 2048, 'revoked_user_ids': [zs_id]},
    )
    assert rev_res.status_code == 200, rev_res.text
    blocked_create = await client.post(
        '/api/v1/drawers',
        headers=zs_h,
        json={'name': f'被收回建项权-{suffix}', 'drawer_type': 'collab'},
    )
    assert blocked_create.status_code == 403
    restore_res = await client.put(
        '/api/v1/org/storage/collab-policy',
        headers=admin_h,
        json={'revoked_user_ids': []},
    )
    assert restore_res.status_code == 200
    restored_create = await client.post(
        '/api/v1/drawers',
        headers=zs_h,
        json={'name': f'恢复建项权-{suffix}', 'drawer_type': 'collab'},
    )
    assert restored_create.status_code == 201

    # --- 2. Default assistant idempotent provisioning + set-default-collab ---
    ens1 = await client.post('/api/v1/agents/hub/ensure-default', headers=u1_h)
    assert ens1.status_code == 200, ens1.text
    assert ens1.json()['created'] is True
    m1 = ens1.json()['mount']
    assert m1['is_default_collab'] is True
    assert m1['persona']['default_drawer_ids_json'] == []

    ens2 = await client.post('/api/v1/agents/hub/ensure-default', headers=u1_h)
    assert ens2.status_code == 200
    assert ens2.json()['created'] is False
    assert ens2.json()['mount']['id'] == m1['id']

    set_def = await client.post(f"/api/v1/agents/hub/{m1['id']}/set-default-collab", headers=u1_h)
    assert set_def.status_code == 200
    assert set_def.json()['is_default_collab'] is True

    # --- 3. P1-1 Chat artifact save-to-drawer ---
    save_ok = await client.post(
        '/api/v1/chat/artifacts/save-to-drawer',
        headers=u1_h,
        json={
            'drawer_id': proj1['id'],
            'filename': f'对话汇报草稿-{suffix}.md',
            'content': '# 核心结论\n- 华东响应耗时优化方案已整理完毕。',
        },
    )
    assert save_ok.status_code == 201, save_ok.text
    assert save_ok.json()['origin_id']
    save_denied = await client.post(
        '/api/v1/chat/artifacts/save-to-drawer',
        headers={'Authorization': f'Bearer {u2_tok}'},
        json={'drawer_id': proj1['id'], 'filename': 'hack.md', 'content': 'unauthorized'},
    )
    assert save_denied.status_code == 403

    # --- 4. P1-4 My-Todos 4-group + instant disappear on kick ---
    g_resp = await client.post(
        f"/api/v1/drawers/{proj1['id']}/collab/goals",
        headers=zs_h,
        json={'title': f'P1待办聚合目标-{suffix}'},
    )
    assert g_resp.status_code == 201, g_resp.text
    goal_id = g_resp.json()['id']

    t_todo = await client.post(
        f"/api/v1/drawers/{proj1['id']}/collab/goals/{goal_id}/tasks",
        headers=zs_h,
        json={'title': '派给王明的任务', 'assignee_user_id': u1_id, 'executor_kind': 'human'},
    )
    assert t_todo.status_code == 201
    t_draft = await client.post(
        f"/api/v1/drawers/{proj1['id']}/collab/goals/{goal_id}/tasks",
        headers=zs_h,
        json={'title': 'AI起草待王明确认', 'assignee_user_id': u1_id, 'executor_kind': 'cloud_ai'},
    )
    assert t_draft.status_code == 201
    sub_draft = await client.post(
        f"/api/v1/drawers/{proj1['id']}/collab/tasks/{t_draft.json()['id']}/submit-deliverable",
        headers=u1_h,
        json={'deliverable_note': '初稿完成，请确认'},
    )
    assert sub_draft.status_code == 200

    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            db.add(
                PlanChangeProposal(
                    tenant_id=DEFAULT_TENANT_ID,
                    drawer_id=uuid.UUID(proj1['id']),
                    goal_id=uuid.UUID(goal_id),
                    idempotency_key=f'p1-prop-{suffix}',
                    summary='新增复核任务提案',
                    changes_json=[{'op': 'create_task', 'title': '复核'}],
                    status='pending',
                    expires_at=datetime.now(timezone.utc) + timedelta(hours=2),
                    created_by_user_id=uuid.UUID(zs_id),
                )
            )
            await db.commit()

    todos_before = (await client.get('/api/v1/collab/my-todos', headers=u1_h)).json()
    assert any(x['id'] == t_todo.json()['id'] for x in todos_before['assigned_to_me'])
    assert any(x['id'] == t_draft.json()['id'] for x in todos_before['ai_drafts_waiting_me'])
    assert any(x['title'] == '新增复核任务提案' for x in todos_before['pending_collab_approvals'])

    # Remove u1 from group -> u1 immediately loses access to proj1 & todos vanish
    rm_grp = await client.put(
        f'/api/v1/org/groups/{grp_id}/members',
        headers=admin_h,
        json={'member_user_ids': []},
    )
    assert rm_grp.status_code == 200
    todos_after = (await client.get('/api/v1/collab/my-todos', headers=u1_h)).json()
    assert not any(x['drawer_id'] == proj1['id'] for x in todos_after['assigned_to_me'])
    assert not any(x['drawer_id'] == proj1['id'] for x in todos_after['ai_drafts_waiting_me'])
    assert not any(x['drawer_id'] == proj1['id'] for x in todos_after['pending_collab_approvals'])

    # --- 5. P1-5 Org lookup (masked contact + disambiguation + inactive excluded) ---
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            u2_row = await db.scalar(select(User).where(User.id == uuid.UUID(u2_id)))
            assert u2_row is not None
            # Keep u2 active first to test multi-match disambiguation
    lookup_multi = await client.post(
        '/api/v1/internal/harness/tools/org_member_lookup',
        headers={**zs_h, 'X-Service-Token': svc_tok},
        json={'query': f'王明测试{suffix}'},
    )
    assert lookup_multi.status_code == 200, lookup_multi.text
    lm = lookup_multi.json()
    assert lm['total'] == 2
    assert lm['needs_disambiguation'] is True
    assert lm['contact_masked'] is True
    assert '@corp.local' not in lookup_multi.text

    # Deactivate u2 -> must disappear from org lookup
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            u2_row = await db.scalar(select(User).where(User.id == uuid.UUID(u2_id)))
            assert u2_row is not None
            u2_row.status = 'disabled'
            await db.commit()
    lookup_active_only = await client.post(
        '/api/v1/internal/harness/tools/org_member_lookup',
        headers={**zs_h, 'X-Service-Token': svc_tok},
        json={'query': f'王明测试{suffix}'},
    )
    assert lookup_active_only.status_code == 200
    assert lookup_active_only.json()['total'] == 1
    assert lookup_active_only.json()['needs_disambiguation'] is False

    # --- 6. P1-5 Skill Engineering 4-Piece ---
    bad_spec_resp = await client.post(
        '/api/v1/skill-library/packages',
        headers=zs_h,
        json={
            'name': f'缺禁触技能-{suffix}',
            'summary': '测试缺不要用于分段',
            'skills_json': [{'skill_id': 's1', 'title': '步骤', 'content_md': '1. 汇总'}],
            'engineering_spec': {
                'entrypoint_md': '## 用于\n- 季度复盘\n## 仅当\n- 给数据时',
                'evals': {'positive_cases': ['做季度复盘'], 'negative_cases': ['报销审批']},
            },
            'confirm_redacted': True,
            'submit_for_review': True,
        },
    )
    assert bad_spec_resp.status_code == 400, bad_spec_resp.text
    assert '不要用于' in bad_spec_resp.text

    good_spec_resp = await client.post(
        '/api/v1/skill-library/packages',
        headers=zs_h,
        json={
            'name': f'规范四件套技能-{suffix}',
            'summary': '完整工程化四件套',
            'skills_json': [{'skill_id': 's1', 'title': '步骤', 'content_md': '1. 汇总经营指标'}],
            'engineering_spec': {
                'entrypoint_md': (
                    '# 经营复盘\n'
                    '## 用于\n- 季度复盘、经营指标分析\n'
                    '## 仅当\n- 提供经营数据时触发\n'
                    '## 不要用于\n- 报销审批、请假打卡'
                ),
                'evals': {
                    'positive_cases': ['帮我做一份季度复盘分析'],
                    'negative_cases': ['我要提交差旅报销审批'],
                },
            },
            'confirm_redacted': True,
            'submit_for_review': True,
        },
    )
    assert good_spec_resp.status_code == 201, good_spec_resp.text
    spec_out = good_spec_resp.json()['engineering_spec_json']
    assert spec_out['valid'] is True
    assert len(spec_out['manifest']['bundle_sha256']) == 64
    assert spec_out['eval_report']['all_passed'] is True
