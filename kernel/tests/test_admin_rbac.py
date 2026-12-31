"""Module A acceptance tests: RBAC menu/function templates, red-line locks, and 403 regression fixes."""
import uuid
import pytest
from sqlalchemy import select

from app.models.org import User, UserGroup, UserGroupMember
from app.models.tenant import Tenant
from test_phase1_invariants import auth_headers, login_user


async def _create_user(client, admin_tok, username, role, password="Password123!"):
    resp = await client.post('/api/v1/org/users', headers=auth_headers(admin_tok), json={
        'username': username, 'email': f'{username}@company.local', 'password': password,
        'display_name': username.title(), 'global_role': role, 'quota_limit_gb': 10,
    })
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _login(client, username, password="Password123!"):
    return await login_user(client, username, password)


@pytest.mark.asyncio
async def test_rbac_permissions_and_bugfixes(client, db_session_factory):
    admin_tok, admin_user = await _login(client, 'admin', 'Admin@123456')
    me_admin = (await client.get('/api/v1/auth/me', headers=auth_headers(admin_tok))).json()
    assert set(me_admin['permissions']) >= {'admin.panel.view', 'admin.models.manage', 'admin.rbac.manage'}
    assert len(me_admin['permissions']) == 10

    await _create_user(client, admin_tok, 'tenantadm', 'tenant_admin')
    await _create_user(client, admin_tok, 'auditusr', 'auditor')
    await _create_user(client, admin_tok, 'subusr', 'sub_admin')
    t_tok, t_user = await _login(client, 'tenantadm')
    a_tok, a_user = await _login(client, 'auditusr')
    s_tok, s_user = await _login(client, 'subusr')
    assert {'admin.panel.view', 'admin.org.manage', 'admin.prompts.manage', 'admin.channels.manage', 'admin.audit.view'} <= set(t_user['permissions'])
    assert 'admin.models.manage' not in t_user['permissions'] and 'admin.rbac.manage' not in t_user['permissions']
    assert set(a_user['permissions']) == {'admin.panel.view', 'admin.audit.view'}
    assert 'admin.panel.view' in s_user['permissions'] and 'admin.prompts.manage' not in s_user['permissions']

    # tenant_admin bugfix: prompts/channels/org/audit allowed, model keys & rbac 403
    assert (await client.get('/api/v1/admin/models/prompts', headers=auth_headers(t_tok))).status_code == 200
    assert (await client.get('/api/v1/admin/models', headers=auth_headers(t_tok))).status_code == 403
    assert (await client.post('/api/v1/admin/models', headers=auth_headers(t_tok), json={'provider': 'x', 'base_url': 'https://x.invalid/v1', 'api_key': 'sk-x', 'model_id': 'm', 'model_name': 'M'})).status_code == 403
    assert (await client.get('/api/v1/stewards/bindings', headers=auth_headers(t_tok))).status_code == 200
    assert (await client.get('/api/v1/stewards/deliveries', headers=auth_headers(t_tok))).status_code == 200
    assert (await client.get('/api/v1/org/rbac', headers=auth_headers(t_tok))).status_code == 403
    assert (await client.post('/api/v1/org/departments', headers=auth_headers(t_tok), json={'name': 'TenantDept'})).status_code == 201
    assert (await client.get('/api/v1/audit/logs', headers=auth_headers(t_tok))).status_code == 200

    # auditor: read audit, cannot mutate org/prompts/models
    assert (await client.get('/api/v1/audit/logs', headers=auth_headers(a_tok))).status_code == 200
    assert (await client.post('/api/v1/org/departments', headers=auth_headers(a_tok), json={'name': 'BlockedDept'})).status_code == 403
    assert (await client.put('/api/v1/admin/models/prompts/title', headers=auth_headers(a_tok), json={'text': 'x'})).status_code in (403, 404)
    assert (await client.get('/api/v1/admin/models', headers=auth_headers(a_tok))).status_code == 403

    # sub_admin: global prompt denied until role/group grant, model keys always denied
    assert (await client.get('/api/v1/admin/models/prompts', headers=auth_headers(s_tok))).status_code == 403
    rbac = (await client.get('/api/v1/org/rbac', headers=auth_headers(admin_tok))).json()
    catalog_keys = [c['key'] for c in rbac['catalog']]
    assert 'admin.prompts.manage' in catalog_keys
    grant = await client.put('/api/v1/org/rbac/roles/sub_admin', headers=auth_headers(admin_tok), json={'permissions': ['admin.panel.view', 'skill.library.submit', 'skill.library.review', 'admin.prompts.manage', 'admin.audit.view']})
    assert grant.status_code == 200, grant.text
    assert (await client.get('/api/v1/admin/models/prompts', headers=auth_headers(s_tok))).status_code == 200
    assert (await client.get('/api/v1/admin/models', headers=auth_headers(s_tok))).status_code == 403
    scoped = (await client.get('/api/v1/audit/logs?action=admin.rbac_update', headers=auth_headers(s_tok))).json()
    full = (await client.get('/api/v1/audit/logs?action=admin.rbac_update', headers=auth_headers(admin_tok))).json()
    assert any(log['actor_user_id'] == admin_user['id'] for log in full)
    assert not any(log['actor_user_id'] == admin_user['id'] for log in scoped)
    # revoke role grant and test group-based grant
    await client.put('/api/v1/org/rbac/roles/sub_admin', headers=auth_headers(admin_tok), json={'permissions': ['admin.panel.view', 'skill.library.submit', 'skill.library.review']})
    assert (await client.get('/api/v1/admin/models/prompts', headers=auth_headers(s_tok))).status_code == 403
    grp = await client.post('/api/v1/org/groups', headers=auth_headers(admin_tok), json={'name': 'PromptEditors', 'member_user_ids': [s_user['id']]})
    assert grp.status_code == 201
    gid = grp.json()['id']
    assert (await client.put(f'/api/v1/org/rbac/groups/{gid}', headers=auth_headers(admin_tok), json={'permissions': ['admin.prompts.manage']})).status_code == 200
    assert (await client.get('/api/v1/admin/models/prompts', headers=auth_headers(s_tok))).status_code == 200
    # update group members and verify removed member loses permission
    assert (await client.put(f'/api/v1/org/groups/{gid}/members', headers=auth_headers(admin_tok), json={'member_user_ids': []})).status_code == 200
    assert (await client.get('/api/v1/admin/models/prompts', headers=auth_headers(s_tok))).status_code == 403

    # security redlines: super_admin cannot be modified, non-delegatable keys rejected
    assert (await client.put('/api/v1/org/rbac/roles/super_admin', headers=auth_headers(admin_tok), json={'permissions': []})).status_code == 400
    assert (await client.put('/api/v1/org/rbac/roles/sub_admin', headers=auth_headers(admin_tok), json={'permissions': ['admin.models.manage']})).status_code == 403
    assert (await client.put('/api/v1/org/rbac/roles/employee', headers=auth_headers(admin_tok), json={'permissions': ['admin.rbac.manage']})).status_code == 403
    assert (await client.put('/api/v1/org/rbac/roles/employee', headers=auth_headers(admin_tok), json={'permissions': ['not.a.real.key']})).status_code == 400
    # forged RBAC write by non-super-admin
    assert (await client.put('/api/v1/org/rbac/roles/employee', headers=auth_headers(t_tok), json={'permissions': ['admin.models.manage']})).status_code == 403
    # tenant_admin cannot create a super_admin
    forbidden_create = await client.post('/api/v1/org/users', headers=auth_headers(t_tok), json={'username': 'eviladmin', 'email': 'evil@company.local', 'password': 'Password123!', 'display_name': 'Evil', 'global_role': 'super_admin'})
    assert forbidden_create.status_code == 403
    # super_admin permission never loses all permissions
    super_me = (await client.get('/api/v1/auth/me', headers=auth_headers(admin_tok))).json()
    assert len(super_me['permissions']) == 10

    # agent token cannot modify RBAC / prompts / org / models
    token_resp = await client.post('/api/v1/agents/tokens', headers=auth_headers(admin_tok), json={'name': 'rbac-agent', 'agent_type': 'hermes', 'expires_days': 30})
    assert token_resp.status_code == 201, token_resp.text
    ag_tok = token_resp.json()['raw_token']
    assert (await client.put('/api/v1/org/rbac/roles/employee', headers=auth_headers(ag_tok), json={'permissions': ['admin.panel.view']})).status_code == 403
    assert (await client.put('/api/v1/admin/models/prompts/asset_classify', headers=auth_headers(ag_tok), json={'text': 'x'})).status_code == 403
    assert (await client.post('/api/v1/org/departments', headers=auth_headers(ag_tok), json={'name': 'AgentDept'})).status_code == 403
    assert (await client.get('/api/v1/admin/models', headers=auth_headers(ag_tok))).status_code == 403
    assert (await client.get('/api/v1/audit/logs', headers=auth_headers(ag_tok))).status_code == 403

    # audit trail includes rbac update and permission denied
    logs = (await client.get('/api/v1/audit/logs?limit=200', headers=auth_headers(admin_tok))).json()
    actions = {x['action'] for x in logs}
    assert 'admin.rbac_update' in actions
    assert 'auth.permission_denied' in actions
