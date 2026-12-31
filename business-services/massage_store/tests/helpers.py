"""Shared async helpers for massage_store integration tests."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.core.security import generate_agent_token
from app.core.tenant import DEFAULT_TENANT_ID
from app.models import AgentToken, Tenant, User


def auth(token: str) -> dict[str, str]:
    return {'Authorization': f'Bearer {token}'}


async def login(client, username: str, password: str = 'Password123!') -> tuple[str, dict]:
    resp = await client.post('/api/v1/auth/login', json={'username': username, 'password': password})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    return data['access_token'], data['user']


async def set_tenant_settings(db_session_factory, **updates):
    async with db_session_factory() as db:
        tenant = await db.scalar(select(Tenant).where(Tenant.id == DEFAULT_TENANT_ID))
        assert tenant is not None
        settings = dict(tenant.settings_json or {})
        settings.update(updates)
        tenant.settings_json = settings
        await db.commit()


async def ensure_module_enabled(db_session_factory, enabled: bool = True):
    async with db_session_factory() as db:
        tenant = await db.scalar(select(Tenant).where(Tenant.id == DEFAULT_TENANT_ID))
        assert tenant is not None
        settings = dict(tenant.settings_json or {})
        current = list(settings.get('enabled_biz') or [])
        if enabled and 'massage_store' not in current:
            current.append('massage_store')
        if not enabled:
            current = [item for item in current if item != 'massage_store']
        settings['enabled_biz'] = current
        tenant.settings_json = settings
        await db.commit()


async def grant_permissions(db_session_factory, user_id: str, perms: list[str]):
    async with db_session_factory() as db:
        tenant = await db.scalar(select(Tenant).where(Tenant.id == DEFAULT_TENANT_ID))
        assert tenant is not None
        settings = dict(tenant.settings_json or {})
        templates = dict(settings.get('rbac_templates') or {})
        users = dict(templates.get('users') or {})
        users[str(user_id)] = list(perms)
        templates['users'] = users
        settings['rbac_templates'] = templates
        tenant.settings_json = settings
        await db.commit()


async def create_employee(client, admin_token: str, prefix: str = 'staff') -> tuple[str, str]:
    username = f'{prefix}_{uuid.uuid4().hex[:8]}'
    resp = await client.post(
        '/api/v1/org/users',
        headers=auth(admin_token),
        json={
            'username': username,
            'email': f'{username}@company.local',
            'password': 'Password123!',
            'display_name': username,
            'global_role': 'employee',
        },
    )
    assert resp.status_code in (200, 201), resp.text
    user_id = resp.json()['id']
    token, _ = await login(client, username)
    return token, user_id


async def create_store(client, admin_token: str, name: str) -> dict:
    resp = await client.post('/api/v1/biz/massage_store/stores', headers=auth(admin_token), json={'name': name})
    assert resp.status_code == 201, resp.text
    return resp.json()


async def create_device(client, admin_token: str, store_id: str, code: str, model: str = 'M1') -> dict:
    resp = await client.post(
        '/api/v1/biz/massage_store/devices',
        headers=auth(admin_token),
        json={'store_id': store_id, 'code': code, 'model': model},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def grant_store_member(client, admin_token: str, drawer_id: str, user_id: str) -> str:
    resp = await client.post(
        f'/api/v1/drawers/{drawer_id}/grants',
        headers=auth(admin_token),
        json={'subject_type': 'user', 'subject_id': str(user_id), 'role': 'editor'},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()['id']


async def create_agent_token(db_session_factory, user_id: str, name: str = 'MassageAgent') -> tuple[str, str]:
    raw, token_hash = generate_agent_token()
    async with db_session_factory() as db:
        user = await db.scalar(select(User).where(User.id == uuid.UUID(str(user_id))))
        assert user is not None
        token = AgentToken(
            tenant_id=user.tenant_id,
            user_id=user.id,
            name=name,
            agent_type='custom',
            token_hash=token_hash,
            is_active=True,
        )
        db.add(token)
        await db.commit()
        return raw, str(token.id)


async def create_delegation_grant(db_session_factory, *, user_id: str, token_id: str, scope_key: str, confirmed: bool = True):
    from app.models import AgentDelegationGrant

    async with db_session_factory() as db:
        grant = AgentDelegationGrant(
            tenant_id=DEFAULT_TENANT_ID,
            user_id=uuid.UUID(str(user_id)),
            agent_token_id=uuid.UUID(str(token_id)),
            scope_key=scope_key,
            constraint_json={},
            is_enabled=True,
            require_passphrase=False,
            confirmed_in_web_at=datetime.now(timezone.utc) + (timedelta(days=-1) if confirmed else timedelta(days=1)),
        )
        db.add(grant)
        await db.commit()
        return str(grant.id)
