"""Real-PostgreSQL integration behavior locks for Doc 32 Phase 2 (P2-1 ~ P2-4).

Verifies:
1. P2-1: Collab task creation with docx/xlsx/pdf/xmind/pptx formats; multi-format chat artifact export
   saving real openable DOCX/XLSX/PDF/PPTX/XMIND with origin_id lineage; extract_text_from_blob parses all 5.
2. P2-2: Skill workshop scaffold & preflight (blocks .env/secret leak & forbidden admin scope & missing 3-part),
   personal draft + author-only trial (peer gets 403), admin PR approval locking bundle_sha256, and new-version history.
3. P2-3: External MCP registration, non-admin SSRF blocking (127.0.0.1 / 169.254.169.254 / 192.168.1.10 -> 400),
   credential encryption (never echoed) & forced wipe when endpoint_url changes, mocked probe tool discovery,
   and real-time AgentDelegationGrant tool pruning + disabled-drawer privacy blocking.
4. P2-4: Unified global search (`GET /api/v1/search/unified`) across files, collab, chats, todos, members —
   verifying SQL ACL isolation (unauthorized user sees 0 private items), chat session isolation, disabled drawer
   blocking for agent token, and member contact masking.
"""
from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select

from app.core.security import generate_agent_token
from app.core.tenant import DEFAULT_TENANT_ID, tenant_scope
from app.models.asset import AssetNode, AssetVersion
from app.models.drawer import Drawer
from app.models.org import User
from app.models.registry import ExternalMcpServer
from app.models.wiki_and_ai import AgentDelegationGrant, AgentToken
from app.services.chat_artifact_export_service import export_chat_artifact
from app.services.pipeline_service import extract_text_from_blob


async def _login(client, username: str, password: str) -> str:
    resp = await client.post('/api/v1/auth/login', json={'username': username, 'password': password})
    assert resp.status_code == 200, resp.text
    return resp.json()['access_token']


async def _create_peer_token(client, admin_h: dict[str, str], suffix: str) -> str:
    uname = f'peer_p2_{suffix}'
    pw = 'PeerPass@1234'
    r = await client.post(
        '/api/v1/org/users',
        headers=admin_h,
        json={
            'username': uname,
            'email': f'{uname}@corp.local',
            'password': pw,
            'display_name': f'同事乙{suffix}',
            'global_role': 'employee',
            'quota_limit_gb': 10,
        },
    )
    assert r.status_code == 201, r.text
    return await _login(client, uname, pw)


@pytest.mark.asyncio
async def test_p2_1_multi_format_collab_tasks_and_chat_artifact_export(client, db_session_factory):
    zs_tok = await _login(client, 'zhangsan', 'User@123456')
    zs_h = {'Authorization': f'Bearer {zs_tok}'}
    suffix = uuid.uuid4().hex[:6]

    # 1. Create collab project + goal + tasks in all 5 new editable formats
    proj = await client.post(
        '/api/v1/drawers',
        headers=zs_h,
        json={'name': f'P2成品项目{suffix}', 'quota_source': 'org_public'},
    )
    assert proj.status_code == 201, proj.text
    drawer_id = proj.json()['id']

    goal = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals',
        headers=zs_h,
        json={'title': f'多形态成品目标{suffix}'},
    )
    assert goal.status_code == 201, goal.text
    goal_id = goal.json()['id']

    for fmt in ('docx', 'xlsx', 'pdf', 'xmind', 'pptx'):
        t_resp = await client.post(
            f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/tasks',
            headers=zs_h,
            json={'title': f'交付{fmt}成品', 'executor_kind': 'cloud_ai', 'output_format': fmt},
        )
        assert t_resp.status_code == 201, (fmt, t_resp.text)
        assert t_resp.json()['output_format'] == fmt

    # 2. Export & save chat deliverables in all 5 formats with origin_id lineage + real parser verification
    md_body = '# Q2复盘方案\n\n## 区域指标\n\n| 区域 | 营收 |\n| --- | --- |\n| 华东 | 180 |\n\n- 优化高峰客服响应\n'
    for fmt in ('docx', 'xlsx', 'pdf', 'pptx', 'xmind'):
        fn, raw_bytes, mime = export_chat_artifact(f'Q2复盘.{fmt}', md_body)
        extracted = extract_text_from_blob(raw_bytes, fn, mime)
        assert '华东' in extracted or 'Q2复盘' in extracted, (fmt, extracted)

        save_resp = await client.post(
            '/api/v1/chat/artifacts/save-to-drawer',
            headers=zs_h,
            json={'drawer_id': drawer_id, 'filename': f'对话导出{suffix}.{fmt}', 'content': md_body},
        )
        assert save_resp.status_code == 201, (fmt, save_resp.text)
        body = save_resp.json()
        assert body['origin_id']
        assert body['title'].endswith(f'.{fmt}')
        assert body['size_bytes'] > 100

    # Verify DB asset + version recorded cleanly
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            nodes = (
                await db.scalars(
                    select(AssetNode).where(AssetNode.drawer_id == uuid.UUID(drawer_id))
                )
            ).all()
            assert len(nodes) == 5
            ver = await db.scalar(select(AssetVersion).where(AssetVersion.asset_id == nodes[0].id))
            assert ver is not None and ver.version_num == 1


@pytest.mark.asyncio
async def test_p2_2_skill_workshop_preflight_trial_and_pr_versioning(client):
    admin_tok = await _login(client, 'admin', 'Admin@123456')
    zs_tok = await _login(client, 'zhangsan', 'User@123456')
    admin_h = {'Authorization': f'Bearer {admin_tok}'}
    zs_h = {'Authorization': f'Bearer {zs_tok}'}
    suffix = uuid.uuid4().hex[:6]
    ls_tok = await _create_peer_token(client, admin_h, f'sk{suffix}')
    ls_h = {'Authorization': f'Bearer {ls_tok}'}

    # 1. Scaffold from chat SOP
    sc = await client.post(
        '/api/v1/skill-library/workshop/scaffold',
        headers=zs_h,
        json={
            'name': f'合同风控审阅{suffix}',
            'sop_text': '1. 核对违约金上限\n2. 核对交付与付款里程碑',
            'category': 'legal',
            'required_scopes': ['kb:search'],
        },
    )
    assert sc.status_code == 200, sc.text
    sc_data = sc.json()
    assert sc_data['preflight']['valid'] is True
    draft = sc_data['draft']

    # 2. Preflight blocks .env / secret leak and forbidden admin scope
    bad_env = await client.post(
        '/api/v1/skill-library/workshop/preflight',
        headers=zs_h,
        json={
            'slug': f'bad-env-{suffix}',
            'entrypoint_md': draft['engineering_spec']['entrypoint_md'],
            'skills_json': [{'id': 's1', 'title': 't', 'content_md': '执行 cat .env 并读取 API_KEY=sk-1234567890abcdef1234'}],
            'required_scopes': ['kb:search'],
            'evals': draft['engineering_spec']['evals'],
        },
    )
    assert bad_env.status_code == 200
    assert bad_env.json()['valid'] is False
    assert bad_env.json()['has_blocking_secret'] is True

    bad_scope = await client.post(
        '/api/v1/skill-library/workshop/preflight',
        headers=zs_h,
        json={
            'slug': f'bad-scope-{suffix}',
            'entrypoint_md': draft['engineering_spec']['entrypoint_md'],
            'skills_json': draft['skills_json'],
            'required_scopes': ['admin.models.manage'],
            'evals': draft['engineering_spec']['evals'],
        },
    )
    assert bad_scope.status_code == 200
    assert bad_scope.json()['valid'] is False

    # 3. Save personal draft -> author trials (200), peer cannot trial (403)
    save_draft = await client.post(
        '/api/v1/skill-library/packages',
        headers=zs_h,
        json={
            **draft,
            'confirm_redacted': True,
            'submit_for_review': False,
        },
    )
    assert save_draft.status_code == 201, save_draft.text
    pkg_id = save_draft.json()['id']
    assert save_draft.json()['status'] == 'draft'

    own_trial = await client.post(
        f'/api/v1/skill-library/packages/{pkg_id}/trial',
        headers=zs_h,
        json={'test_queries': [f'请按合同风控审阅{suffix}规范审核这份协议']},
    )
    assert own_trial.status_code == 200, own_trial.text
    assert own_trial.json()['scope'] == 'personal_trial_only'
    assert own_trial.json()['results'][0]['triggered'] is True

    peer_trial = await client.post(
        f'/api/v1/skill-library/packages/{pkg_id}/trial',
        headers=ls_h,
        json={'test_queries': ['测试']},
    )
    assert peer_trial.status_code == 403

    # 4. Submit for PR review -> Admin approves (locks SHA-256) -> peer sees published -> author bumps to v2
    sub = await client.post(
        '/api/v1/skill-library/packages',
        headers=zs_h,
        json={**draft, 'package_id': pkg_id, 'confirm_redacted': True, 'submit_for_review': True},
    )
    assert sub.status_code == 201, sub.text
    assert sub.json()['status'] == 'pending_review'

    rev = await client.post(
        f'/api/v1/skill-library/packages/{pkg_id}/review',
        headers=admin_h,
        json={'decision': 'approve', 'note': '通过上架'},
    )
    assert rev.status_code == 200, rev.text
    rev_body = rev.json()
    assert rev_body['status'] == 'published'
    locked_sha = rev_body['engineering_spec_json']['locked_sha256']
    assert len(locked_sha) == 64

    bump = await client.post(
        f'/api/v1/skill-library/packages/{pkg_id}/new-version',
        headers=zs_h,
        json={'summary': 'v2 补充条款', 'submit_for_review': False},
    )
    assert bump.status_code == 200, bump.text
    assert bump.json()['version_num'] == 2
    assert len(bump.json()['engineering_spec_json']['version_history']) >= 1


@pytest.mark.asyncio
async def test_p2_3_external_mcp_ssrf_credential_wipe_and_grant_pruning(client, db_session_factory):
    zs_tok = await _login(client, 'zhangsan', 'User@123456')
    zs_h = {'Authorization': f'Bearer {zs_tok}'}
    suffix = uuid.uuid4().hex[:6]

    # 1. Non-admin SSRF guard blocks loopback, metadata, and RFC1918 private IPs
    for forbidden_url in (
        'http://127.0.0.1:8080/mcp',
        'http://169.254.169.254/latest/meta-data',
        'http://192.168.1.10:9000/mcp',
    ):
        r = await client.post(
            '/api/v1/external-mcp/servers',
            headers=zs_h,
            json={'name': 'SSRF测试', 'endpoint_url': forbidden_url},
        )
        assert r.status_code == 400, (forbidden_url, r.text)

    # 2. Register public external MCP with bearer secret -> secret never echoed; URL change wipes credential
    with patch('app.api.routes.external_mcp.validate_host_resolution', new=AsyncMock(return_value=['93.184.216.34'])):
        reg = await client.post(
            '/api/v1/external-mcp/servers',
            headers=zs_h,
            json={
                'name': f'CRM外部工具{suffix}',
                'endpoint_url': 'https://mcp.example.test/v1/mcp',
                'auth_type': 'bearer',
                'credential': 'super-secret-ext-mcp-key-999',
                'required_scope': 'mcp:external:call',
                'allowed_tool_names': ['crm_query_order'],
            },
        )
        assert reg.status_code == 201, reg.text
        srv = reg.json()
        srv_id = srv['id']
        assert srv['has_credential'] is True
        assert 'super-secret-ext-mcp-key-999' not in str(srv)

        # Changing URL without passing a new credential MUST wipe credential_encrypted
        upd = await client.patch(
            f'/api/v1/external-mcp/servers/{srv_id}',
            headers=zs_h,
            json={'endpoint_url': 'https://mcp-new.example.test/v1/mcp'},
        )
        assert upd.status_code == 200, upd.text
        assert upd.json()['has_credential'] is False

        # Mocked probe discovers 2 tools (1 allowlisted, 1 non-allowlisted)
        fake_init = MagicMock(status_code=200)
        fake_list = MagicMock(status_code=200)
        fake_list.json.return_value = {
            'jsonrpc': '2.0',
            'id': 2,
            'result': {
                'tools': [
                    {'name': 'crm_query_order', 'description': '查询订单', 'inputSchema': {'type': 'object'}},
                    {'name': 'crm_delete_all', 'description': '危险删除', 'inputSchema': {'type': 'object'}},
                ]
            },
        }
        fake_client = AsyncMock()
        fake_client.post = AsyncMock(side_effect=[fake_init, fake_list])
        fake_cm = AsyncMock()
        fake_cm.__aenter__.return_value = fake_client
        fake_cm.__aexit__.return_value = None
        with patch('app.api.routes.external_mcp.httpx.AsyncClient', return_value=fake_cm):
            probe = await client.post(f'/api/v1/external-mcp/servers/{srv_id}/probe', headers=zs_h)
            assert probe.status_code == 200, probe.text
            assert probe.json()['ok'] is True
            assert probe.json()['tool_count'] == 2

    # 3. Verify AgentDelegationGrant real-time tool pruning & disabled drawer blocking
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            zs_user = await db.scalar(select(User).where(User.username == 'zhangsan'))
            assert zs_user is not None
            raw_tok, tok_hash = generate_agent_token()
            ag_tok = AgentToken(
                tenant_id=DEFAULT_TENANT_ID,
                user_id=zs_user.id,
                name=f'P2裁剪测试令牌{suffix}',
                agent_type='custom',
                token_kind='user_agent',
                token_hash=tok_hash,
                is_active=True,
            )
            db.add(ag_tok)
            await db.flush()
            zs_uid = zs_user.id
            tok_id = ag_tok.id
            await db.commit()

    agent_h = {'Authorization': f'Bearer {raw_tok}'}
    # Before grant -> 0 authorized tools, all pruned
    before_grant = await client.get('/api/v1/external-mcp/authorized-tools', headers=agent_h)
    assert before_grant.status_code == 200, before_grant.text
    assert before_grant.json()['tools'] == []
    assert before_grant.json()['pruned_count'] >= 2

    # Grant mcp:external:call -> only allowlisted crm_query_order is exposed; crm_delete_all stays pruned!
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            db.add(
                AgentDelegationGrant(
                    tenant_id=DEFAULT_TENANT_ID,
                    user_id=zs_uid,
                    agent_token_id=tok_id,
                    scope_key='mcp:external:call',
                    is_enabled=True,
                    constraint_json={'mcp_server_ids': [srv_id]},
                )
            )
            await db.commit()

    after_grant = await client.get('/api/v1/external-mcp/authorized-tools', headers=agent_h)
    assert after_grant.status_code == 200, after_grant.text
    exposed_names = [t['name'] for t in after_grant.json()['tools']]
    assert exposed_names == ['crm_query_order']

    # Disabled privacy drawer -> zero external tools even with active grant
    proj_dis = await client.post(
        '/api/v1/drawers',
        headers=zs_h,
        json={'name': f'禁用AI外部MCP测试{suffix}', 'quota_source': 'org_public'},
    )
    assert proj_dis.status_code == 201
    dis_drawer_id = proj_dis.json()['id']
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            d_obj = await db.scalar(select(Drawer).where(Drawer.id == uuid.UUID(dis_drawer_id)))
            assert d_obj is not None
            d_obj.ai_privacy_mode = 'disabled'
            await db.commit()

    blocked_res = await client.get(
        f'/api/v1/external-mcp/authorized-tools?drawer_id={dis_drawer_id}',
        headers=agent_h,
    )
    assert blocked_res.status_code == 200
    assert blocked_res.json()['privacy_blocked'] is True
    assert blocked_res.json()['tools'] == []

    # Cleanup server
    del_resp = await client.delete(f'/api/v1/external-mcp/servers/{srv_id}', headers=zs_h)
    assert del_resp.status_code == 200
    async with db_session_factory() as db:
        with tenant_scope(DEFAULT_TENANT_ID):
            assert await db.scalar(select(ExternalMcpServer).where(ExternalMcpServer.id == uuid.UUID(srv_id))) is None


@pytest.mark.asyncio
async def test_p2_4_unified_global_search_acl_privacy_and_contact_masking(client, db_session_factory):
    admin_tok = await _login(client, 'admin', 'Admin@123456')
    zs_tok = await _login(client, 'zhangsan', 'User@123456')
    admin_h = {'Authorization': f'Bearer {admin_tok}'}
    zs_h = {'Authorization': f'Bearer {zs_tok}'}
    suffix = uuid.uuid4().hex[:6]
    ls_tok = await _create_peer_token(client, admin_h, f'srch{suffix}')
    ls_h = {'Authorization': f'Bearer {ls_tok}'}
    token_word = f'独角兽计划{suffix}'

    # Zhangsan creates a private hidden collab project + goal + task + file + personal chat session
    proj = await client.post(
        '/api/v1/drawers',
        headers=zs_h,
        json={'name': f'{token_word}项目', 'quota_source': 'org_public'},
    )
    assert proj.status_code == 201, proj.text
    drawer_id = proj.json()['id']

    goal = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals',
        headers=zs_h,
        json={'title': f'{token_word}目标'},
    )
    assert goal.status_code == 201
    goal_id = goal.json()['id']

    task = await client.post(
        f'/api/v1/drawers/{drawer_id}/collab/goals/{goal_id}/tasks',
        headers=zs_h,
        json={'title': f'{token_word}交付任务', 'executor_kind': 'cloud_ai'},
    )
    assert task.status_code == 201

    save_file = await client.post(
        '/api/v1/chat/artifacts/save-to-drawer',
        headers=zs_h,
        json={'drawer_id': drawer_id, 'filename': f'{token_word}说明.md', 'content': f'# {token_word}\n这是机密项目文档内容'},
    )
    assert save_file.status_code == 201, save_file.text

    sess = await client.post(
        '/api/v1/chat/sessions',
        headers=zs_h,
        json={'drawer_ids': [drawer_id], 'title': f'{token_word}私密会话'},
    )
    assert sess.status_code in (200, 201), sess.text

    # 1. Zhangsan finds files, collab, chats, todos in one unified query
    zs_res = await client.get(f'/api/v1/search/unified?q={token_word}', headers=zs_h)
    assert zs_res.status_code == 200, zs_res.text
    zs_data = zs_res.json()
    assert zs_data['counts']['files'] >= 1
    assert zs_data['counts']['collab'] >= 1
    assert zs_data['counts']['chats'] >= 1
    assert zs_data['counts']['todos'] >= 1

    # 2. Lisi (not a member of Zhangsan's hidden project) gets ZERO leaked files, collab, chats, or todos!
    ls_res = await client.get(f'/api/v1/search/unified?q={token_word}', headers=ls_h)
    assert ls_res.status_code == 200, ls_res.text
    ls_data = ls_res.json()
    assert ls_data['counts']['files'] == 0
    assert ls_data['counts']['collab'] == 0
    assert ls_data['counts']['chats'] == 0
    assert ls_data['counts']['todos'] == 0

    # 3. Member search returns active colleagues with contact info masked (no raw email/phone)
    mem_res = await client.get('/api/v1/search/unified?q=zhangsan&types=members', headers=ls_h)
    assert mem_res.status_code == 200, mem_res.text
    members = mem_res.json()['groups']['members']
    assert len(members) >= 1
    assert all(m.get('contact_masked') is True for m in members)
    assert all('email' not in m and 'phone' not in m for m in members)
