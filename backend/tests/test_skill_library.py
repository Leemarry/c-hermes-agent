"""Module C integration acceptance tests (require PostgreSQL test database)."""
import pytest
from sqlalchemy import select

from app.models.enterprise import InsightRule, SkillPackage
from app.models.steward import AgentDelegationGrant, AgentPersona, AgentToken, StewardMount
from test_phase1_invariants import auth_headers, login_user


async def _make_user(client, admin_tok, username, role='employee'):
    resp = await client.post('/api/v1/org/users', headers=auth_headers(admin_tok), json={
        'username': username, 'email': f'{username}@company.local', 'password': 'Password123!',
        'display_name': username.title(), 'global_role': role, 'quota_limit_gb': 10,
    })
    assert resp.status_code == 201, resp.text
    tok, user = await login_user(client, username, 'Password123!')
    return tok, user


async def _create_agent(client, token, name='法务助手', system_prompt='条款审查专家'):
    resp = await client.post('/api/v1/agents/hub/wizard', headers=auth_headers(token), json={
        'name': name, 'mount_scope': 'user_personal_hosted', 'persona_name': name,
        'role_preset': 'custom', 'system_prompt': system_prompt,
        'default_drawer_ids_json': [], 'delegation_grants': [], 'confirmed_in_web': False,
    })
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _publish_package(client, admin_tok, owner_tok, mount_id, **overrides):
    payload = {
        'name': '资深法务合同审查模板', 'category': 'legal', 'summary': '合同违约条款核查',
        'source_mount_id': mount_id, 'role_preset': 'custom', 'role_md_template': '你是资深法务',
        'skills_json': [{'id': 'contract_check', 'title': '合同检查', 'content_md': '# 合同检查'}],
        'quick_prompts_json': ['帮我检查违约条款'],
        'patrol_templates_json': [{'name': '每日合同巡检', 'trigger_type': 'cron', 'cron_expr': '0 9 * * *', 'prompt_instruction': '检查超期合同', 'severity_threshold': 'high'}],
        'recommended_model_slot': 'text_llm', 'tags_json': ['legal'], 'confirm_redacted': True, 'submit_for_review': True,
    }
    payload.update(overrides)
    resp = await client.post('/api/v1/skill-library/packages', headers=auth_headers(owner_tok), json=payload)
    assert resp.status_code == 201, resp.text
    pkg = resp.json()
    review = await client.post(f"/api/v1/skill-library/packages/{pkg['id']}/review", headers=auth_headers(admin_tok), json={'decision': 'approve', 'note': '通过'})
    assert review.status_code == 200, review.text
    return review.json()


@pytest.mark.asyncio
async def test_distill_strips_private_fields_and_blocks_secret_submit(client, db_session_factory):
    admin_tok, _ = await login_user(client, 'admin', 'Admin@123456')
    owner_tok, owner = await _make_user(client, admin_tok, 'legal1')
    agent = await _create_agent(client, owner_tok)
    mount_id = agent['mount_id']

    preview = await client.post('/api/v1/skill-library/distill-preview', headers=auth_headers(owner_tok), json={'mount_id': mount_id})
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data['has_blocking_secret'] is False
    assert 'service_agent_token_id' in data['stripped_fields']
    assert 'agent_tokens' in data['stripped_fields']
    assert 'default_drawer_ids_json' in str(data['stripped_fields']) or data['draft']['skills_json'] == []

    blocked = await client.post('/api/v1/skill-library/packages', headers=auth_headers(owner_tok), json={
        'name': '含密钥投稿', 'source_mount_id': mount_id, 'role_md_template': 'key sk-abcdefghijklmnopqrstu',
        'confirm_redacted': True, 'submit_for_review': True,
    })
    assert blocked.status_code == 400
    need_confirm = await client.post('/api/v1/skill-library/packages', headers=auth_headers(owner_tok), json={
        'name': '未确认脱敏', 'source_mount_id': mount_id, 'role_md_template': '联系 13812345678',
        'confirm_redacted': False, 'submit_for_review': True,
    })
    assert need_confirm.status_code == 400

    redacted_preview = await client.post('/api/v1/skill-library/distill-preview', headers=auth_headers(owner_tok), json={'mount_id': mount_id, 'redact': True})
    assert redacted_preview.status_code == 200


@pytest.mark.asyncio
async def test_review_state_machine_and_clone_zero_inheritance(client, db_session_factory):
    admin_tok, admin = await login_user(client, 'admin', 'Admin@123456')
    owner_tok, owner = await _make_user(client, admin_tok, 'legal2')
    cloner_tok, cloner = await _make_user(client, admin_tok, 'newbie')
    agent = await _create_agent(client, owner_tok)
    pkg = await _publish_package(client, admin_tok, owner_tok, agent['mount_id'])
    assert pkg['status'] == 'published'

    # published package cannot be rejected/rolled back
    reject_pub = await client.post(f"/api/v1/skill-library/packages/{pkg['id']}/review", headers=auth_headers(admin_tok), json={'decision': 'reject', 'note': 'late reject'})
    assert reject_pub.status_code == 409

    # approval requires pending_review
    draft_resp = await client.post('/api/v1/skill-library/packages', headers=auth_headers(owner_tok), json={
        'name': '草稿包', 'source_mount_id': agent['mount_id'], 'role_md_template': '草稿内容', 'submit_for_review': False,
    })
    assert draft_resp.status_code == 201
    draft_id = draft_resp.json()['id']
    approve_draft = await client.post(f'/api/v1/skill-library/packages/{draft_id}/review', headers=auth_headers(admin_tok), json={'decision': 'approve'})
    assert approve_draft.status_code == 409
    # non-reviewer cannot review
    no_review = await client.post(f'/api/v1/skill-library/packages/{draft_id}/review', headers=auth_headers(cloner_tok), json={'decision': 'approve'})
    assert no_review.status_code == 403

    # employee cannot list unpublished
    assert (await client.get('/api/v1/skill-library/packages?status=pending_review', headers=auth_headers(cloner_tok))).status_code == 403
    mine = await client.get('/api/v1/skill-library/packages?mine=true&status=draft', headers=auth_headers(owner_tok))
    assert mine.status_code == 200 and any(x['id'] == draft_id for x in mine.json())

    clone = await client.post(f"/api/v1/skill-library/packages/{pkg['id']}/clone", headers=auth_headers(cloner_tok), json={'assistant_name': '我的法务助手'})
    assert clone.status_code == 201, clone.text
    new_mount_id = clone.json()['mount_id']
    async with db_session_factory() as db:
        new_mount = await db.scalar(select(StewardMount).where(StewardMount.id == new_mount_id))
        new_persona = await db.scalar(select(AgentPersona).where(AgentPersona.id == new_mount.persona_id))
        new_token = await db.scalar(select(AgentToken).where(AgentToken.id == new_mount.service_agent_token_id))
        grants = (await db.execute(select(AgentDelegationGrant).where(AgentDelegationGrant.agent_token_id == new_token.id))).scalars().all()
        draft_rules = (await db.execute(select(InsightRule).where(InsightRule.mount_id == new_mount.id))).scalars().all()
        refreshed = await db.scalar(select(SkillPackage).where(SkillPackage.id == pkg['id']))
        orig_mount = await db.scalar(select(StewardMount).where(StewardMount.id == agent['mount_id']))
    assert new_mount.owner_user_id == cloner['id']
    assert new_persona.owner_scope == 'user_personal' and new_persona.owner_user_id == cloner['id']
    assert list(new_persona.default_drawer_ids_json or []) == []
    assert new_mount.model_override_json == {}
    assert grants == []
    assert len(draft_rules) == 1 and draft_rules[0].is_enabled is False and list(draft_rules[0].drawer_ids_json or []) == []
    assert new_token.id != orig_mount.service_agent_token_id
    assert refreshed.clone_count == pkg['clone_count'] + 1

    # non-published cannot be cloned
    clone_draft = await client.post(f'/api/v1/skill-library/packages/{draft_id}/clone', headers=auth_headers(cloner_tok), json={'assistant_name': 'x'})
    assert clone_draft.status_code == 409


@pytest.mark.asyncio
async def test_cross_tenant_packages_invisible_and_not_cloneable(client, db_session_factory):
    admin_tok, _ = await login_user(client, 'admin', 'Admin@123456')
    owner_tok, owner = await _make_user(client, admin_tok, 'legal3')
    agent = await _create_agent(client, owner_tok)
    pkg = await _publish_package(client, admin_tok, owner_tok, agent['mount_id'])
    other_tok, other_user = await _make_user(client, admin_tok, 'othertenantuser')
    # simulate moving caller's user to another active tenant in DB (tenant isolation check)
    from datetime import datetime, timezone
    from app.models.tenant import Tenant
    async with db_session_factory() as db:
        new_tenant = Tenant(slug='tenant-b', name='Tenant B', status='active')
        db.add(new_tenant); await db.flush()
        from app.models.org import User
        db_user = await db.scalar(select(User).where(User.id == other_user['id']))
        db_user.tenant_id = new_tenant.id
        await db.commit()
    assert (await client.get(f"/api/v1/skill-library/packages/{pkg['id']}", headers=auth_headers(other_tok))).status_code == 404
    assert (await client.post(f"/api/v1/skill-library/packages/{pkg['id']}/clone", headers=auth_headers(other_tok), json={'assistant_name': '越权克隆'})).status_code == 404
