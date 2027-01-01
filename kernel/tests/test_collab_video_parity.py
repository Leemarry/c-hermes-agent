"""Minimal behavior locks for Kernel video-parity collab additions:
- CollabGoal goal_type & acceptance_criteria roundtrip
- CollabTask step_code & published skill_package_id validation (blocks unpublished)
- GET /collab/tools crops tools by live ACL and ai_privacy_mode
- GET /collab/team-progress aggregates collab tasks + upstream blockers, blocks personal drawers
- POST /collab/action-gates/execute posts system_event + audit log, rejects viewers
"""
from __future__ import annotations

import uuid

from sqlalchemy import select

from app.core.tenant import DEFAULT_TENANT_ID
from app.models.audit import AuditLog
from app.models.drawer import Drawer
from app.models.enterprise import SkillPackage
from app.models.org import User


async def _login(client, username: str, password: str) -> dict[str, str]:
    resp = await client.post('/api/v1/auth/login', json={'username': username, 'password': password})
    assert resp.status_code == 200, resp.text
    return {'Authorization': f'Bearer {resp.json()["access_token"]}'}


async def test_goal_criteria_task_step_skill_tools_team_progress_and_action_gate(
    client, db_session_factory
):
    admin_headers = await _login(client, 'admin', 'Admin@123456')
    suffix = uuid.uuid4().hex[:6]

    # Create a dedicated read-only viewer user via org API.
    viewer_username = f'viewer_{suffix}'
    viewer_resp = await client.post(
        '/api/v1/org/users',
        headers=admin_headers,
        json={
            'username': viewer_username,
            'email': f'{viewer_username}@company.local',
            'password': 'Password123!',
            'display_name': '只读成员',
            'global_role': 'employee',
            'quota_limit_gb': 1,
        },
    )
    assert viewer_resp.status_code == 201, viewer_resp.text
    viewer_id = viewer_resp.json()['id']

    # Create a collab drawer (active) with viewer granted viewer_preview.
    create_drawer = await client.post(
        '/api/v1/drawers',
        headers=admin_headers,
        json={
            'name': f'视频对齐协作空间-{suffix}',
            'drawer_type': 'collab',
            'carve_quota_mb': 128,
            'initial_member_ids': [viewer_id],
            'initial_member_role': 'viewer_preview',
        },
    )
    assert create_drawer.status_code in (200, 201), create_drawer.text
    drawer_id = create_drawer.json()['id']

    viewer_headers = await _login(client, viewer_username, 'Password123!')
    async with db_session_factory() as db:
        admin_user = await db.scalar(select(User).where(User.username == 'admin'))
        assert admin_user is not None
        pub_skill = SkillPackage(
            tenant_id=DEFAULT_TENANT_ID,
            slug=f'pub-skill-{suffix}',
            name=f'核对清单技能-{suffix}',
            author_user_id=admin_user.id,
            status='published',
        )
        draft_skill = SkillPackage(
            tenant_id=DEFAULT_TENANT_ID,
            slug=f'draft-skill-{suffix}',
            name=f'草稿技能-{suffix}',
            author_user_id=admin_user.id,
            status='draft',
        )
        db.add_all([pub_skill, draft_skill])
        await db.commit()
        pub_skill_id = str(pub_skill.id)
        draft_skill_id = str(draft_skill.id)
        admin_id = str(admin_user.id)

    # 1) Goal with goal_type and structured acceptance_criteria.
    goal_resp = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals',
        headers=admin_headers,
        json={
            'title': '季度上线目标',
            'goal_type': 'milestone',
            'acceptance_criteria': [{'id': 'ac1', 'text': '核心流程全绿', 'done': False}],
        },
    )
    assert goal_resp.status_code == 201, goal_resp.text
    goal = goal_resp.json()
    assert goal['goal_type'] == 'milestone'
    assert goal['acceptance_criteria'][0]['text'] == '核心流程全绿'

    # 2) Task blocks unpublished skill_package_id, accepts published skill + step_code.
    bad_task = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal["id"]}/tasks',
        headers=admin_headers,
        json={'title': '挂草稿技能应拦截', 'skill_package_id': draft_skill_id},
    )
    assert bad_task.status_code == 400, bad_task.text

    t1 = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal["id"]}/tasks',
        headers=admin_headers,
        json={'title': '梳理发布清单', 'step_code': '2a', 'skill_package_id': pub_skill_id, 'assignee_user_ids': [admin_id]},
    )
    assert t1.status_code == 201, t1.text
    assert t1.json()['step_code'] == '2a'
    assert t1.json()['skill_name'] == f'核对清单技能-{suffix}'

    t2 = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal["id"]}/tasks',
        headers=admin_headers,
        json={'title': '正式灰度发布', 'step_code': '2b', 'assignee_user_ids': [admin_id]},
    )
    assert t2.status_code == 201, t2.text
    edge = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal["id"]}/edges',
        headers=admin_headers,
        json={'from_task_id': t1.json()['id'], 'to_task_id': t2.json()['id']},
    )
    assert edge.status_code == 201, edge.text

    # 3) Authorized tools cropped by live role (editor has more than viewer_preview).
    editor_tools = await client.get(f'/api/v1/drawers/{drawer_id}/collab/tools', headers=admin_headers)
    viewer_tools = await client.get(f'/api/v1/drawers/{drawer_id}/collab/tools', headers=viewer_headers)
    assert editor_tools.status_code == 200 and viewer_tools.status_code == 200
    assert editor_tools.json()['tool_count'] > viewer_tools.json()['tool_count']

    # 4) Privacy disabled blocks AI search/proposal tools truthfully.
    async with db_session_factory() as db:
        drawer_row = await db.scalar(select(Drawer).where(Drawer.id == uuid.UUID(drawer_id)))
        assert drawer_row is not None
        drawer_row.ai_privacy_mode = 'disabled'
        await db.commit()
    disabled_tools = await client.get(f'/api/v1/drawers/{drawer_id}/collab/tools', headers=admin_headers)
    assert disabled_tools.status_code == 200
    search_tool = next(t for t in disabled_tools.json()['tools'] if t['name'] == 'collab.search')
    assert search_tool['allowed'] is False
    async with db_session_factory() as db:
        drawer_row = await db.scalar(select(Drawer).where(Drawer.id == uuid.UUID(drawer_id)))
        assert drawer_row is not None
        drawer_row.ai_privacy_mode = 'cloud_allowed'
        await db.commit()

    # 5) Team progress aggregates member tasks + upstream blockers.
    tp = await client.get(f'/api/v1/drawers/{drawer_id}/collab/team-progress', headers=viewer_headers)
    assert tp.status_code == 200, tp.text
    admin_member = next(m for m in tp.json()['members'] if m['user_id'] == admin_id)
    downstream = next(t for t in admin_member['tasks'] if t['id'] == t2.json()['id'])
    assert '梳理发布清单' in downstream['blocked_by_titles']

    # Personal drawer must stay blocked from team-progress.
    async with db_session_factory() as db:
        personal = await db.scalar(select(Drawer).where(Drawer.drawer_type == 'personal').limit(1))
        if personal is not None:
            p_resp = await client.get(f'/api/v1/drawers/{personal.id}/collab/team-progress', headers=admin_headers)
            assert p_resp.status_code == 403

    # 6) Action gate execute blocks read-only viewer (403) and audits approved broadcast.
    viewer_exec = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/action-gates/execute',
        headers=viewer_headers,
        json={'gate_id': f'gate-{suffix}', 'action_type': 'space_chat_broadcast', 'title': '公告', 'message': '越权尝试'},
    )
    assert viewer_exec.status_code == 403

    ok_exec = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/action-gates/execute',
        headers=admin_headers,
        json={'gate_id': f'gate-{suffix}', 'action_type': 'space_chat_broadcast', 'title': '发布公告', 'message': '已完成验收'},
    )
    assert ok_exec.status_code == 200, ok_exec.text
    assert ok_exec.json()['executed'] is True
    async with db_session_factory() as db:
        audit = await db.scalar(
            select(AuditLog).where(
                AuditLog.drawer_id == uuid.UUID(drawer_id),
                AuditLog.action == 'collab.action_gate.execute',
            )
        )
        assert audit is not None
