"""Minimal behavior locks for Doc 32 Phase 0: Task assignee least-privilege identity & anti-self-review.

Covers (against real PostgreSQL *_test):
1. Boss-triggered search with X-Service-Token + X-Act-As-User-Id=intern.id strictly enforces
   intern's real-time CollectionGrant deny (restricted collection doc is invisible while public doc
   is visible) and records both actor_user_id=intern and triggered_by_user_id=boss in audit_logs.
2. Fail-closed anti-spoofing: X-Act-As-User-Id without valid X-Service-Token returns 403 on
   asset upload and deliverable submit endpoints.
3. Auto-bind + peer-hijack prevention + kicked-assignee block:
   - Creating a cloud_ai task with no assignee auto-binds the creator.
   - An ordinary editor peer cannot trigger ai-run on another member's task (403).
   - Drawer owner (Boss) can trigger Intern's task and Kernel passes assignee_user_id=intern.id.
   - After Intern is kicked from the drawer, Boss triggering Intern's task gets 403 and
     ai-run-ready skips Intern's task (never falling back to Boss's identity).
4. Anti-self-review hard lock: AgentToken or X-Service-Token calling review(action='approve')
   returns 403; human Web session calling review(action='approve') succeeds (200).
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.api.routes import collab as collab_routes
from app.core.config import get_settings
from app.core.security import generate_agent_token
from app.core.tenant import DEFAULT_TENANT_ID, tenant_scope
from app.models.asset import AssetNode, AssetVersion, Collection, OriginRecord
from app.models.audit import AuditLog
from app.models.drawer import CollectionGrant, DrawerGrant
from app.models.org import User
from app.models.wiki_and_ai import AgentDelegationGrant, AgentToken, DocumentChunk


async def _login(client, username: str, password: str) -> str:
    resp = await client.post('/api/v1/auth/login', json={'username': username, 'password': password})
    assert resp.status_code == 200, resp.text
    return resp.json()['access_token']


@pytest.mark.asyncio
async def test_collab_assignee_identity_isolation_and_anti_self_review(
    client, db_session_factory, monkeypatch
):
    boss_tok = await _login(client, 'admin', 'Admin@123456')
    intern_tok = await _login(client, 'zhangsan', 'User@123456')
    boss_headers = {'Authorization': f'Bearer {boss_tok}'}
    intern_headers = {'Authorization': f'Bearer {intern_tok}'}
    svc_token = get_settings().internal_service_token

    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            boss = await db.scalar(select(User).where(User.username == 'admin'))
            intern = await db.scalar(select(User).where(User.username == 'zhangsan'))
            assert boss is not None and intern is not None
            boss_id, intern_id = boss.id, intern.id

    # Create a collab drawer owned by Boss, with Intern invited as editor
    suffix = uuid.uuid4().hex[:6]
    d_resp = await client.post(
        '/api/v1/drawers',
        headers=boss_headers,
        json={
            'name': f'P0负责人权限隔离-{suffix}',
            'drawer_type': 'collab',
            'carve_quota_mb': 64,
            'initial_member_ids': [str(intern_id)],
            'initial_member_role': 'editor',
        },
    )
    assert d_resp.status_code == 201, d_resp.text
    drawer_id = uuid.UUID(d_resp.json()['id'])

    # Seed two collections: one restricted (denied for intern) and one open
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            secret_col = Collection(
                tenant_id=DEFAULT_TENANT_ID,
                drawer_id=drawer_id,
                name='毛利底线机密',
                collection_kind='general',
                sort_order=20,
            )
            open_col = Collection(
                tenant_id=DEFAULT_TENANT_ID,
                drawer_id=drawer_id,
                name='公开渠道资料',
                collection_kind='general',
                sort_order=21,
            )
            db.add_all([secret_col, open_col])
            await db.flush()
            db.add(
                CollectionGrant(
                    tenant_id=DEFAULT_TENANT_ID,
                    collection_id=secret_col.id,
                    subject_type='user',
                    subject_id=intern_id,
                    effect='deny',
                )
            )

            async def _seed_doc(col_id: uuid.UUID, title: str, text: str) -> AssetNode:
                origin = OriginRecord(
                    tenant_id=DEFAULT_TENANT_ID,
                    origin_uploader_id=boss_id,
                    origin_drawer_id=drawer_id,
                    origin_filename=title,
                    origin_sha256=uuid.uuid4().hex + uuid.uuid4().hex,
                )
                db.add(origin)
                await db.flush()
                node = AssetNode(
                    tenant_id=DEFAULT_TENANT_ID,
                    drawer_id=drawer_id,
                    collection_id=col_id,
                    origin_id=origin.id,
                    derivation_type='original',
                    title=title,
                    mime_type='text/markdown',
                    current_version_num=1,
                    tags_json=[],
                    extracted_metadata_json={},
                    publish_status='published',
                    created_by=boss_id,
                )
                db.add(node)
                await db.flush()
                ver = AssetVersion(
                    tenant_id=DEFAULT_TENANT_ID,
                    asset_id=node.id,
                    version_num=1,
                    blob_sha256=origin.origin_sha256,
                    minio_object_key=f'test/{uuid.uuid4().hex}.md',
                    size_bytes=len(text.encode('utf-8')),
                    editor_user_id=boss_id,
                    commit_message='seed',
                    diff_summary='seed',
                )
                db.add(ver)
                await db.flush()
                node.current_version_id = ver.id
                db.add(
                    DocumentChunk(
                        tenant_id=DEFAULT_TENANT_ID,
                        drawer_id=drawer_id,
                        collection_id=col_id,
                        asset_id=node.id,
                        asset_version_id=ver.id,
                        chunk_index=0,
                        content_text=text,
                    )
                )
                return node

            await _seed_doc(secret_col.id, '毛利底线机密表.md', f'P0TOKEN_{suffix} 核心毛利底线为 28.4% 仅老板可见')
            await _seed_doc(open_col.id, '公开渠道简报.md', f'P0TOKEN_{suffix} 公开渠道本月新增 120 单')
            await db.commit()

    # 1a. Boss acting as Boss sees BOTH documents
    boss_search = await client.post(
        '/api/v1/internal/harness/search',
        headers={**boss_headers, 'X-Service-Token': svc_token},
        json={'query': f'P0TOKEN_{suffix}', 'drawer_id': str(drawer_id), 'limit': 10},
    )
    assert boss_search.status_code == 200, boss_search.text
    boss_titles = {h['title'] for h in boss_search.json()['hits']}
    assert '毛利底线机密表.md' in boss_titles and '公开渠道简报.md' in boss_titles

    # 1b. Boss acting as Intern via X-Act-As-User-Id CANNOT see restricted collection doc
    act_as_search = await client.post(
        '/api/v1/internal/harness/search',
        headers={
            **boss_headers,
            'X-Service-Token': svc_token,
            'X-Act-As-User-Id': str(intern_id),
        },
        json={'query': f'P0TOKEN_{suffix}', 'drawer_id': str(drawer_id), 'limit': 10},
    )
    assert act_as_search.status_code == 200, act_as_search.text
    act_as_titles = {h['title'] for h in act_as_search.json()['hits']}
    assert '公开渠道简报.md' in act_as_titles
    assert '毛利底线机密表.md' not in act_as_titles

    # Verify audit recorded actor_user_id=intern and triggered_by_user_id=boss
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            audit_row = await db.scalar(
                select(AuditLog)
                .where(
                    AuditLog.action == 'harness.search',
                    AuditLog.drawer_id == drawer_id,
                    AuditLog.actor_user_id == intern_id,
                )
                .order_by(AuditLog.occurred_at.desc())
                .limit(1)
            )
            assert audit_row is not None
            assert audit_row.detail_json.get('triggered_by_user_id') == str(boss_id)
            assert audit_row.detail_json.get('execution_identity') == 'collab_task_assignee'

    # 2. Fail-closed anti-spoofing: X-Act-As-User-Id without valid X-Service-Token -> 403
    spoof_upload = await client.post(
        f'/api/v1/drawers/{drawer_id}/assets',
        headers={**intern_headers, 'X-Act-As-User-Id': str(boss_id)},
        files={'file': ('spoof.txt', b'hello', 'text/plain')},
    )
    assert spoof_upload.status_code == 403

    # Create goal & tasks
    g_resp = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals',
        headers=boss_headers,
        json={'title': f'P0安全测试目标-{suffix}', 'auto_relay_enabled': True},
    )
    assert g_resp.status_code == 201, g_resp.text
    goal_id = g_resp.json()['id']

    # 3a. Creating a cloud_ai task without assignee auto-binds creator (boss)
    boss_task_resp = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/tasks',
        headers=boss_headers,
        json={'title': '老板自建 AI 任务', 'executor_kind': 'cloud_ai', 'output_format': 'txt'},
    )
    assert boss_task_resp.status_code == 201, boss_task_resp.text
    boss_task_id = boss_task_resp.json()['id']
    assert boss_task_resp.json()['assignee_user_id'] == str(boss_id)

    intern_task_resp = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/tasks',
        headers=boss_headers,
        json={
            'title': '实习生负责的 AI 任务',
            'executor_kind': 'cloud_ai',
            'output_format': 'txt',
            'assignee_user_id': str(intern_id),
        },
    )
    assert intern_task_resp.status_code == 201, intern_task_resp.text
    intern_task_id = intern_task_resp.json()['id']

    # Spoof X-Act-As-User-Id on submit-deliverable without valid X-Service-Token -> 403
    spoof_submit = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{boss_task_id}/submit-deliverable',
        headers={**intern_headers, 'X-Act-As-User-Id': str(boss_id)},
        json={'deliverable_note': '伪造提交'},
    )
    assert spoof_submit.status_code == 403

    triggered: list[dict] = []

    async def fake_trigger_harness(**kwargs):
        triggered.append({
            'task_id': str(kwargs['task'].id),
            'assignee_user_id': str(kwargs.get('assignee_user_id')) if kwargs.get('assignee_user_id') else None,
        })
        return {'run_id': f'run_{uuid.uuid4().hex[:10]}', 'status': 'queued'}

    monkeypatch.setattr(collab_routes, 'trigger_harness_task_run', fake_trigger_harness)

    # 3b. Ordinary editor peer (intern) CANNOT trigger Boss's AI task -> 403
    peer_hijack = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{boss_task_id}/ai-run',
        headers=intern_headers,
        json={},
    )
    assert peer_hijack.status_code == 403

    # 3c. Boss triggering Intern's AI task passes assignee_user_id=intern_id
    boss_triggers_intern = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{intern_task_id}/ai-run',
        headers=boss_headers,
        json={},
    )
    assert boss_triggers_intern.status_code == 200, boss_triggers_intern.text
    assert triggered[-1] == {'task_id': intern_task_id, 'assignee_user_id': str(intern_id)}

    # 4. Anti-self-review hard lock: submit deliverable -> waiting_approval
    sub = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{intern_task_id}/submit-deliverable',
        headers={**boss_headers, 'X-Service-Token': svc_token, 'X-Act-As-User-Id': str(intern_id)},
        json={'deliverable_note': 'AI 按实习生权限起草完毕'},
    )
    assert sub.status_code == 200, sub.text
    assert sub.json()['status'] == 'waiting_approval'

    # 4a. Internal service token calling review(approve) -> 403
    svc_approve = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{intern_task_id}/review',
        headers={**boss_headers, 'X-Service-Token': svc_token},
        json={'action': 'approve'},
    )
    assert svc_approve.status_code == 403

    # 4b. AgentToken (even with collab:write delegation grant!) calling review(approve) -> 403
    raw_ag_token, ag_hash = generate_agent_token()
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            ag = AgentToken(
                tenant_id=DEFAULT_TENANT_ID,
                user_id=boss_id,
                name=f'p0-test-ag-{suffix}',
                agent_type='custom',
                token_kind='user_agent',
                token_hash=ag_hash,
                is_active=True,
            )
            db.add(ag)
            await db.flush()
            db.add(
                AgentDelegationGrant(
                    tenant_id=DEFAULT_TENANT_ID,
                    user_id=boss_id,
                    agent_token_id=ag.id,
                    scope_key='collab:write',
                    constraint_json={'allowed_drawer_ids': [str(drawer_id)]},
                    is_enabled=True,
                )
            )
            await db.commit()

    ag_approve = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{intern_task_id}/review',
        headers={'Authorization': f'Bearer {raw_ag_token}'},
        json={'action': 'approve'},
    )
    assert ag_approve.status_code == 403

    # 4c. Real human Web session calling review(approve) -> 200
    web_approve = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{intern_task_id}/review',
        headers=boss_headers,
        json={'action': 'approve'},
    )
    assert web_approve.status_code == 200, web_approve.text
    assert web_approve.json()['task']['status'] == 'done'

    # 3d. Create another task for Intern, kick Intern from drawer -> Boss triggering fails 403 & ai-run-ready skips it
    intern_task2_resp = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/tasks',
        headers=boss_headers,
        json={
            'title': '离场后任务',
            'executor_kind': 'cloud_ai',
            'output_format': 'txt',
            'assignee_user_id': str(intern_id),
        },
    )
    assert intern_task2_resp.status_code == 201
    intern_task2_id = intern_task2_resp.json()['id']

    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            grant_row = await db.scalar(
                select(DrawerGrant).where(
                    DrawerGrant.drawer_id == drawer_id,
                    DrawerGrant.subject_type == 'user',
                    DrawerGrant.subject_id == intern_id,
                )
            )
            assert grant_row is not None
            await db.delete(grant_row)
            await db.commit()

    kicked_run = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/tasks/{intern_task2_id}/ai-run',
        headers=boss_headers,
        json={},
    )
    assert kicked_run.status_code == 403

    triggered.clear()
    batch_after_kick = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/ai-run-ready',
        headers=boss_headers,
    )
    assert batch_after_kick.status_code == 200, batch_after_kick.text
    skipped_ids = {item['task_id'] for item in batch_after_kick.json()['skipped']}
    started_ids = {item['task_id'] for item in batch_after_kick.json()['started']}
    assert intern_task2_id in skipped_ids
    assert intern_task2_id not in started_ids
    assert all(call['task_id'] != intern_task2_id for call in triggered)
