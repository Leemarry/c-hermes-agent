import asyncio
from uuid import uuid4
import pytest
from pydantic import ValidationError
from app.schemas import DelegationUpdateBatch
from app.schemas.steward import (
    AgentPersonaCreate,
    AgentPersonaOut,
    AgentPersonaUpdate,
    ChannelBindingWrite,
    DrawerRecentDigestIn,
    ExternalIdentityLinkCreate,
    PersonalPersonaCreate,
    PersonalPersonaUpdate,
    StewardMountWrite,
    StewardResolveContextIn,
)
from test_phase1_invariants import auth_headers, login_user


def test_contract_defaults_and_invalid_combinations():
    group = dict(platform='feishu_group', external_chat_id='chat', display_name='群')
    binding = ChannelBindingWrite(**group)
    assert (
        not binding.enabled and (not binding.allow_ingest_files) and (binding.max_agent_hops == 2)
    )
    assert DrawerRecentDigestIn().since_hours == 24
    mount = dict(
        name='PM',
        runtime_type='hermes',
        mount_scope='org_group',
        persona_id=uuid4(),
        service_agent_token_id=uuid4(),
    )
    assert StewardMountWrite(**mount).status == 'disabled'
    for invalid in [
        {'platform': 'feishu_dm'},
        {'max_agent_hops': 0},
        {'max_agent_hops': 9},
        {'external_identity_link_id': uuid4()},
        {'realtime_broadcast_enabled': True},
        {'enabled': True},
        {'enabled': 'true'},
        {'bound_drawer_ids_json': [str(mount['persona_id'])] * 2},
    ]:
        with pytest.raises(ValidationError):
            ChannelBindingWrite(**group | invalid)
    for model, body in [
        (AgentPersonaCreate, dict(owner_scope='user_personal', name='PM')),
        (StewardMountWrite, mount | {'mount_scope': 'user_personal_hosted'}),
        (StewardMountWrite, mount | {'allowed_scopes_json': ['file:delete']}),
        (
            ExternalIdentityLinkCreate,
            dict(user_id=uuid4(), platform='email', external_user_id='a', verified_at=None),
        ),
        (
            StewardResolveContextIn,
            dict(
                platform='email',
                external_chat_id='a',
                target_mount_id=uuid4(),
                sender_external_id=' ',
            ),
        ),
        (DelegationUpdateBatch, {'grants': []}),
        (DelegationUpdateBatch, {'confirmed_in_web': 'true', 'grants': []}),
        (DrawerRecentDigestIn, {'since_hours': -1}),
    ]:
        with pytest.raises(ValidationError):
            model.model_validate(body)
    update = AgentPersonaUpdate(name=' 角色A ', status='disabled')
    assert update.name == '角色A' and update.status == 'disabled'
    personal = PersonalPersonaCreate(name='我的角色', role_preset='custom')
    assert personal.name == '我的角色' and personal.role_preset == 'custom'
    assert PersonalPersonaUpdate(name='我的角色', status='active').status == 'active'
    for model, body in [
        (AgentPersonaUpdate, {'name': '缺状态'}),
        (AgentPersonaUpdate, {'name': '非法状态', 'status': 'deleted'}),
        (
            AgentPersonaUpdate,
            {'name': '伪造属主', 'status': 'active', 'owner_user_id': str(uuid4())},
        ),
        (AgentPersonaUpdate, {'name': '伪造范围', 'status': 'active', 'owner_scope': 'org_shared'}),
        (AgentPersonaUpdate, {'name': '伪造ID', 'status': 'active', 'id': str(uuid4())}),
        (PersonalPersonaCreate, {'name': '伪造属主', 'owner_user_id': str(uuid4())}),
        (PersonalPersonaCreate, {'name': '写入状态', 'status': 'disabled'}),
        (PersonalPersonaUpdate, {'name': '缺状态'}),
        (
            PersonalPersonaUpdate,
            {'name': '非法', 'status': 'active', 'owner_scope': 'user_personal'},
        ),
    ]:
        with pytest.raises(ValidationError):
            model.model_validate(body)
    out = AgentPersonaOut.model_validate(
        {'id': str(uuid4()), 'name': '默认活跃', 'owner_scope': 'org_shared'}
    )
    assert out.status == 'active'
    disabled_out = AgentPersonaOut.model_validate(
        {'id': str(uuid4()), 'name': '停用', 'owner_scope': 'org_shared', 'status': 'disabled'}
    )
    assert disabled_out.status == 'disabled'
    with pytest.raises(ValidationError):
        AgentPersonaOut.model_validate(
            {'id': str(uuid4()), 'name': '坏状态', 'owner_scope': 'org_shared', 'status': 'x'}
        )


async def test_competing_quota_carves_do_not_oversell(client):
    token, _ = await login_user(client, 'zhangsan', 'User@123456')
    headers = auth_headers(token)
    results = await asyncio.gather(
        *(
            client.post(
                '/api/v1/drawers',
                headers=headers,
                json={'name': name, 'drawer_type': 'collab', 'carve_quota_mb': 6144},
            )
            for name in ('A', 'B')
        )
    )
    assert sorted((r.status_code for r in results)) == [201, 400]
    me = (await client.get('/api/v1/auth/me', headers=headers)).json()
    assert me['master_quota']['allocated_to_children_bytes'] == 6 * 1024**3
