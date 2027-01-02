"""Real-PostgreSQL integration & multi-account E2E behavior locks for Doc 32 Phase 3 (P3-2 ~ P3-4).

Verifies:
1. P3-2 & P3-3: Desktop outbound worker device pairing, security-exceeding redlines (forbids full_disk and
   auto-allow for write/exec), one-time device token never echoed, multi-device binding, instant revocation,
   atomic offboarding revocation, and double-signature append-only audit.
2. P3-4: Multi-account end-to-end closure (Admin + Editor + Outsider):
   chat artifact save with origin_id -> 0-preallocation collab project -> goal/task breakdown ->
   assignee least-privilege AI execution (X-Act-As-User-Id respects restricted sub-collection) ->
   4-group Todo Center & anti-self-review human approval -> drive origin_id archive -> business boundary check.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.tenant import DEFAULT_TENANT_ID, tenant_scope
from app.models.asset import AssetNode, Collection
from app.models.audit import AuditLog
from app.models.drawer import CollectionGrant
from app.models.registry import DesktopWorkerDevice


async def _login(client, username: str, password: str) -> str:
    resp = await client.post('/api/v1/auth/login', json={'username': username, 'password': password})
    assert resp.status_code == 200, resp.text
    return resp.json()['access_token']


async def _create_user_and_login(client, admin_h: dict[str, str], username: str, display_name: str) -> tuple[str, str]:
    pw = 'Phase3Pass@1234'
    resp = await client.post(
        '/api/v1/org/users',
        headers=admin_h,
        json={
            'username': username,
            'display_name': display_name,
            'email': f'{username}@example.com',
            'password': pw,
            'global_role': 'employee',
        },
    )
    assert resp.status_code in (200, 201), resp.text
    user_id = resp.json()['id']
    token = await _login(client, username, pw)
    return user_id, token


@pytest.mark.asyncio
async def test_p3_2_3_desktop_device_pairing_redlines_offboarding_and_double_audit(client, db_session_factory):
    settings = get_settings()
    admin_tok = await _login(client, 'admin', 'Admin@123456')
    admin_h = {'Authorization': f'Bearer {admin_tok}'}
    svc_h = {'X-Service-Token': settings.internal_service_token}

    suffix = uuid.uuid4().hex[:6]
    emp_id, emp_tok = await _create_user_and_login(client, admin_h, f'p3_emp_{suffix}', '桌面桥接员工')
    emp_h = {'Authorization': f'Bearer {emp_tok}'}

    # 1. Security-exceeding redlines: forbid full_disk and auto-approve write/exec
    for bad_payload in (
        {'device_name': 'BadDisk', 'workspace_mode': 'full_disk'},
        {'device_name': 'BadWrite', 'require_confirm_write': False},
        {'device_name': 'BadExec', 'require_confirm_exec': False},
    ):
        bad_resp = await client.post('/api/v1/desktop-bridge/devices/pair', headers=emp_h, json=bad_payload)
        assert bad_resp.status_code == 400, (bad_payload, bad_resp.text)

    # 2. Multi-device pairing: 2 active devices for the same employee, one-time token never echoed
    pair1 = await client.post(
        '/api/v1/desktop-bridge/devices/pair',
        headers=emp_h,
        json={
            'device_name': '办公室 Windows 主力机',
            'platform': 'windows',
            'allowed_root_label': 'Q2复盘工作目录',
            'workspace_mode': 'single_dir_whitelist',
            'require_confirm_write': True,
            'require_confirm_exec': True,
        },
    )
    assert pair1.status_code == 201, pair1.text
    p1 = pair1.json()
    dev1_id = p1['device']['id']
    dev1_token = p1['device_token']
    assert dev1_token.startswith('dh_desk_')

    pair2 = await client.post(
        '/api/v1/desktop-bridge/devices/pair',
        headers=emp_h,
        json={
            'device_name': '出差笔记本',
            'platform': 'macos',
            'allowed_root_label': '客户汇报单目录',
        },
    )
    assert pair2.status_code == 201, pair2.text
    dev2_id = pair2.json()['device']['id']
    dev2_token = pair2.json()['device_token']

    listed = await client.get('/api/v1/desktop-bridge/devices', headers=emp_h)
    assert listed.status_code == 200
    body_text = listed.text
    assert dev1_token not in body_text and dev2_token not in body_text
    assert len(listed.json()['devices']) == 2

    # Policy update still enforces security redlines
    bad_patch = await client.patch(
        f'/api/v1/desktop-bridge/devices/{dev1_id}/policy',
        headers=emp_h,
        json={'workspace_mode': 'full_disk', 'require_confirm_write': True, 'require_confirm_exec': True},
    )
    assert bad_patch.status_code == 400

    # 3. Internal Harness device verification & double-signature append-only audit
    ver1 = await client.post(
        '/api/v1/internal/harness/desktop/verify-device',
        headers=svc_h,
        json={'device_token': dev1_token},
    )
    assert ver1.status_code == 200, ver1.text
    assert ver1.json()['user_id'] == emp_id
    assert ver1.json()['device']['policy']['workspace_mode'] == 'single_dir_whitelist'

    audit_resp = await client.post(
        '/api/v1/internal/harness/desktop/audit',
        headers=svc_h,
        json={
            'device_id': dev1_id,
            'user_id': emp_id,
            'tool_name': 'write_file',
            'decision': 'allow',
            'result': 'success',
            'target_path': 'reports/summary.md',
            'working_dir_label': 'Q2复盘工作目录',
            'approval_confirmed': True,
            'triggered_by_user_id': emp_id,
        },
    )
    assert audit_resp.status_code == 200, audit_resp.text

    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            row = await db.scalar(
                select(AuditLog)
                .where(AuditLog.action == 'desktop_bridge.write_file', AuditLog.actor_user_id == uuid.UUID(emp_id))
                .order_by(AuditLog.occurred_at.desc())
            )
            assert row is not None
            assert row.detail_json.get('desktop_device_id') == dev1_id
            assert row.detail_json.get('approval_confirmed') is True

    # 4. Revoking device 1 fails closed immediately while device 2 stays active
    rev1 = await client.post(f'/api/v1/desktop-bridge/devices/{dev1_id}/revoke', headers=emp_h)
    assert rev1.status_code == 200
    assert rev1.json()['device']['status'] == 'revoked'

    ver1_after = await client.post(
        '/api/v1/internal/harness/desktop/verify-device',
        headers=svc_h,
        json={'device_token': dev1_token},
    )
    assert ver1_after.status_code == 403

    ver2_still_ok = await client.post(
        '/api/v1/internal/harness/desktop/verify-device',
        headers=svc_h,
        json={'device_token': dev2_token},
    )
    assert ver2_still_ok.status_code == 200

    # 5. Employee offboarding atomically revokes remaining active desktop devices
    admin_me = (await client.get('/api/v1/auth/me', headers=admin_h)).json()
    offboard = await client.post(
        f'/api/v1/org/users/{emp_id}/offboard',
        headers=admin_h,
        json={'successor_user_id': admin_me['id'], 'personal_drawer_action': 'archive', 'reason': '测试离职原子回收桌面设备'},
    )
    assert offboard.status_code == 200, offboard.text

    ver2_after_offboard = await client.post(
        '/api/v1/internal/harness/desktop/verify-device',
        headers=svc_h,
        json={'device_token': dev2_token},
    )
    assert ver2_after_offboard.status_code == 403

    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            d2 = await db.scalar(select(DesktopWorkerDevice).where(DesktopWorkerDevice.id == uuid.UUID(dev2_id)))
            assert d2 is not None and d2.status == 'revoked'


@pytest.mark.asyncio
async def test_p3_4_multi_account_full_chain_e2e_closure(client, db_session_factory):
    """Multi-account E2E: Chat -> 0-prealloc Collab -> Assignee ACL AI Exec -> Todo Approve -> Drive Origin -> Biz Boundary."""
    settings = get_settings()
    admin_tok = await _login(client, 'admin', 'Admin@123456')
    admin_h = {'Authorization': f'Bearer {admin_tok}'}

    suffix = uuid.uuid4().hex[:6]
    editor_id, editor_tok = await _create_user_and_login(client, admin_h, f'e2e_ed_{suffix}', '协作负责人乙')
    outsider_id, outsider_tok = await _create_user_and_login(client, admin_h, f'e2e_out_{suffix}', '无关人员丙')
    editor_h = {'Authorization': f'Bearer {editor_tok}'}
    outsider_h = {'Authorization': f'Bearer {outsider_tok}'}
    assert editor_id != outsider_id

    # Step 1: Editor saves chat artifact to personal drawer with origin_id lineage
    ed_drawers = (await client.get('/api/v1/drawers', headers=editor_h)).json()['accessible']
    personal_drawer = next(d for d in ed_drawers if d['drawer_type'] == 'personal')
    chat_export = await client.post(
        '/api/v1/chat/artifacts/save-to-drawer',
        headers=editor_h,
        json={
            'drawer_id': personal_drawer['id'],
            'filename': f'E2E对话草案-{suffix}.docx',
            'content': '# 季度复盘要点\n- 交付质量闭环\n- 权限隔离实证',
            'mime_type': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        },
    )
    assert chat_export.status_code == 201, chat_export.text
    chat_asset_id = chat_export.json()['asset_id']
    assert chat_export.json()['origin_id']

    # Step 2: Admin creates 0-preallocation hidden collab project with Editor only (Outsider excluded)
    proj_resp = await client.post(
        '/api/v1/drawers',
        headers=admin_h,
        json={
            'name': f'P3端到端项目-{suffix}',
            'description': '多账号全链路验收项目',
            'drawer_type': 'collab',
            'quota_source': 'org_public',
        },
    )
    assert proj_resp.status_code in (200, 201), proj_resp.text
    proj = proj_resp.json()
    drawer_id = proj['id']
    assert proj['quota']['pool_type'] == 'collab_project'
    assert proj['quota']['used_bytes'] == 0

    grant_ed = await client.post(
        f'/api/v1/drawers/{drawer_id}/grants',
        headers=admin_h,
        json={'subject_type': 'user', 'subject_id': editor_id, 'role': 'editor'},
    )
    assert grant_ed.status_code in (200, 201), grant_ed.text

    # Outsider cannot see project in unified search
    out_search = await client.get(f'/api/v1/search/unified?q=P3端到端项目-{suffix}', headers=outsider_h)
    assert out_search.status_code == 200
    assert out_search.json()['counts']['collab'] == 0

    # Step 3: Upload a secret asset inside a restricted sub-collection denied to Editor
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            secret_col = Collection(
                tenant_id=DEFAULT_TENANT_ID,
                drawer_id=uuid.UUID(drawer_id),
                name='高管机密目录',
                collection_kind='general',
                sort_order=2,
            )
            db.add(secret_col)
            await db.flush()
            db.add(
                CollectionGrant(
                    tenant_id=DEFAULT_TENANT_ID,
                    collection_id=secret_col.id,
                    subject_type='user',
                    subject_id=uuid.UUID(editor_id),
                    effect='deny',
                )
            )
            await db.commit()
            secret_col_id = str(secret_col.id)

    secret_marker = f'TOPSECRET_P3_{suffix}'
    up_secret = await client.post(
        f'/api/v1/drawers/{drawer_id}/assets',
        headers=admin_h,
        data={'title': '机密财务底稿.txt', 'collection_id': secret_col_id},
        files={'file': ('secret.txt', f'机密内容 {secret_marker}'.encode('utf-8'), 'text/plain')},
    )
    assert up_secret.status_code in (200, 201), up_secret.text

    # Step 4: Goal & Task breakdown assigned to Editor; verify Harness X-Act-As-User-Id obeys Editor's ACL
    goal_resp = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals',
        headers=admin_h,
        json={'title': f'P3端到端目标-{suffix}', 'description': '验证全链路闭环'},
    )
    assert goal_resp.status_code in (200, 201), goal_resp.text
    goal_id = goal_resp.json()['id']

    task_resp = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/tasks',
        headers=admin_h,
        json={
            'title': '输出可编辑复盘方案',
            'assignee_user_id': editor_id,
            'executor_kind': 'cloud_ai',
            'output_format': 'docx',
        },
    )
    assert task_resp.status_code in (200, 201), task_resp.text
    task_id = task_resp.json()['id']

    # Even with Admin bearer + X-Service-Token, X-Act-As-User-Id=editor_id MUST NOT read secret_marker
    act_as_search = await client.post(
        '/api/v1/internal/harness/tools/search_exact',
        headers={
            'Authorization': f'Bearer {admin_tok}',
            'X-Service-Token': settings.internal_service_token,
            'X-Act-As-User-Id': editor_id,
        },
        json={'pattern': secret_marker, 'drawer_id': drawer_id},
    )
    assert act_as_search.status_code == 200, act_as_search.text
    assert act_as_search.json()['total'] == 0 and act_as_search.json()['matches'] == []

    # Step 5: Upload task deliverable as Editor (preserving origin_id), submit for approval, check Todo Center
    deliv_up = await client.post(
        f'/api/v1/drawers/{drawer_id}/assets',
        headers=editor_h,
        data={'title': f'复盘终稿-{suffix}.docx'},
        files={'file': (f'final-{suffix}.docx', b'PK\x03\x04e2e-docx', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document')},
    )
    assert deliv_up.status_code in (200, 201), deliv_up.text
    deliv_asset_id = deliv_up.json()['id']

    sub = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{task_id}/submit-deliverable',
        headers={
            'Authorization': f'Bearer {admin_tok}',
            'X-Service-Token': settings.internal_service_token,
            'X-Act-As-User-Id': editor_id,
        },
        json={'deliverable_asset_id': deliv_asset_id, 'deliverable_note': 'AI 已按负责人权限生成初稿'},
    )
    assert sub.status_code == 200, sub.text
    assert sub.json()['status'] == 'waiting_approval'

    # Anti-self-review: internal service / act-as MUST be rejected 403
    ai_self_approve = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{task_id}/review',
        headers={
            'Authorization': f'Bearer {admin_tok}',
            'X-Service-Token': settings.internal_service_token,
            'X-Act-As-User-Id': editor_id,
        },
        json={'action': 'approve', 'note': 'AI attempting self-approve'},
    )
    assert ai_self_approve.status_code == 403

    # Editor sees AI draft waiting in 4-group Todo Center
    todos = await client.get('/api/v1/collab/my-todos', headers=editor_h)
    assert todos.status_code == 200, todos.text
    assert any(it['id'] == task_id for it in todos.json()['ai_drafts_waiting_me'])

    # Human Web session approves -> task becomes done, drive asset retains immutable origin_id
    human_approve = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{task_id}/review',
        headers=admin_h,
        json={'action': 'approve', 'note': '人工验收通过'},
    )
    assert human_approve.status_code == 200, human_approve.text
    assert human_approve.json()['task']['status'] == 'done'

    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            a1 = await db.scalar(select(AssetNode).where(AssetNode.id == uuid.UUID(chat_asset_id)))
            a2 = await db.scalar(select(AssetNode).where(AssetNode.id == uuid.UUID(deliv_asset_id)))
            assert a1 is not None and a1.origin_id is not None
            assert a2 is not None and a2.origin_id is not None

    # Step 6: Independent business service boundary check via system capabilities
    caps = await client.get('/api/v1/system/capabilities', headers=admin_h)
    assert caps.status_code == 200
    assert 'biz_modules' in caps.json()

    # Step 7: Security lock - FastAPI 422 validation errors MUST redact api_key/secrets
    fake_secret = 'sk-never-echo-in-422-payload-999999'
    bad_model = await client.post(
        '/api/v1/admin/models',
        headers=admin_h,
        json={
            'provider': 'custom_test_redact',
            'display_name': 'test',
            'base_url': 'https://api.example.com/v1',
            'api_key': fake_secret,
            'model_id': 'test-model',
            'capability_slot': 'text_llm',
        },
    )
    assert bad_model.status_code == 422
    assert fake_secret not in bad_model.text

    # Step 8: Immediate zero-wait upload-to-search lock (reads current blob on-the-fly before worker embeds)
    instant_marker = f'INSTANT_FACT_{suffix}_8899'
    up_inst = await client.post(
        f'/api/v1/drawers/{drawer_id}/assets',
        headers=editor_h,
        data={'title': f'即时检索文档-{suffix}.txt'},
        files={'file': (f'instant-{suffix}.txt', f'华东区即时核心指标 {instant_marker}'.encode('utf-8'), 'text/plain')},
    )
    assert up_inst.status_code in (200, 201), up_inst.text
    inst_search = await client.post(
        '/api/v1/internal/harness/search',
        headers={
            'Authorization': f'Bearer {editor_tok}',
            'X-Service-Token': settings.internal_service_token,
        },
        json={'query': f'instant-{suffix}', 'drawer_id': drawer_id, 'limit': 5},
    )
    assert inst_search.status_code == 200, inst_search.text
    hits = inst_search.json().get('hits') or []
    assert any(instant_marker in str(h.get('excerpt') or '') for h in hits), hits
