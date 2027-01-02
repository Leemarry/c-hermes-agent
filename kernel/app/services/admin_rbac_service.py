"""Two-layer RBAC: menu/function permission templates stored in Tenant.settings_json.

Data-layer ACL (DrawerGrant/CollectionGrant/SubAdminScope/AssetShare) remains the sole
data access authority. This module only resolves feature/menu capabilities and enforces
red-line keys that can never be delegated through templates.
"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.org import User, UserGroup, UserGroupMember
from app.models.tenant import Tenant
from app.services.audit_service import record_audit

ROLE_NAMES = ('tenant_admin', 'sub_admin', 'auditor', 'employee')

PERMISSION_CATALOG: list[dict[str, Any]] = [
    {'key': 'admin.panel.view', 'label': '进入管理后台', 'desc': '显示左侧「管理后台」入口并进入管理后台页面', 'group': 'admin', 'redline_locked': False, 'super_admin_only': False},
    {'key': 'admin.org.manage', 'label': '组织与成员管理', 'desc': '新建部门/用户/用户组、分配分监管与维护用户组成员', 'group': 'admin', 'redline_locked': False, 'super_admin_only': False},
    {'key': 'admin.prompts.manage', 'label': '全局提示词模板管理', 'desc': '读写 5 个全局 AI 提示词模板（不涉及模型密钥）', 'group': 'admin', 'redline_locked': False, 'super_admin_only': False},
    {'key': 'admin.models.manage', 'label': '模型池与密钥配置', 'desc': '查看/修改 API Key、BaseURL 与模型槽位（高危，仅总监管）', 'group': 'admin', 'redline_locked': True, 'super_admin_only': True},
    {'key': 'admin.channels.manage', 'label': '通道与群白名单配置', 'desc': '管理群绑定、播报者与通道运行日志', 'group': 'admin', 'redline_locked': False, 'super_admin_only': False},
    {'key': 'admin.audit.view', 'label': '审计与血缘查看', 'desc': '查看租户审计日志与血缘（数据范围仍受 ACL 限制）', 'group': 'admin', 'redline_locked': False, 'super_admin_only': False},
    {'key': 'admin.rbac.manage', 'label': '角色与菜单权限管理', 'desc': '修改角色模板与用户组权限覆盖（红线，仅总监管）', 'group': 'admin', 'redline_locked': True, 'super_admin_only': True},
    {'key': 'skill.library.submit', 'label': '蒸馏并提交技能包', 'desc': '从本人助手蒸馏脱敏技能/角色模板并提交公司技能库审核', 'group': 'skill', 'redline_locked': False, 'super_admin_only': False},
    {'key': 'skill.library.review', 'label': '审核与下架技能包', 'desc': '批准、驳回或归档技能库投稿', 'group': 'skill', 'redline_locked': False, 'super_admin_only': False},
    {'key': 'relay.manage_org', 'label': '管理跨部门接力策略', 'desc': '查看租户接力统计并合规强制撤回（不穿透私有抽屉正文）', 'group': 'relay', 'redline_locked': False, 'super_admin_only': False},
    {'key': 'collab.project.create', 'label': '新建协作项目', 'desc': '允许员工创建协作项目（默认全员拥有，管理员可按角色、小组或个人收回）', 'group': 'collab', 'redline_locked': False, 'super_admin_only': False},
]

PERMISSION_KEYS: tuple[str, ...] = tuple(item['key'] for item in PERMISSION_CATALOG)
PERMISSION_LABELS: dict[str, str] = {item['key']: item['label'] for item in PERMISSION_CATALOG}
NON_DELEGATABLE_KEYS: frozenset[str] = frozenset({'admin.models.manage', 'admin.rbac.manage'})

DEFAULT_ROLE_TEMPLATES: dict[str, list[str]] = {
    'tenant_admin': ['admin.panel.view', 'admin.org.manage', 'admin.prompts.manage', 'admin.channels.manage', 'admin.audit.view', 'skill.library.review', 'relay.manage_org', 'collab.project.create'],
    'sub_admin': ['admin.panel.view', 'skill.library.submit', 'skill.library.review', 'collab.project.create'],
    'auditor': ['admin.panel.view', 'admin.audit.view', 'collab.project.create'],
    'employee': ['skill.library.submit', 'collab.project.create'],
}
ALL_PERMISSIONS: list[str] = list(PERMISSION_KEYS)


def get_permission_catalog(tenant: Tenant | None = None) -> list[dict[str, Any]]:
    from app.biz_registry.loader import all_biz_permissions
    biz_items = [
        {k: v for k, v in item.items() if k != 'default_roles'}
        for item in all_biz_permissions(tenant=tenant)
    ]
    return [dict(item) for item in PERMISSION_CATALOG] + biz_items


def get_permission_keys(tenant: Tenant | None = None) -> tuple[str, ...]:
    return tuple(item['key'] for item in get_permission_catalog(tenant=tenant))


def get_permission_labels(tenant: Tenant | None = None) -> dict[str, str]:
    return {item['key']: item['label'] for item in get_permission_catalog(tenant=tenant)}


def get_default_role_templates(tenant: Tenant | None = None) -> dict[str, list[str]]:
    from app.biz_registry.loader import all_biz_permissions
    merged = {role: list(keys) for role, keys in DEFAULT_ROLE_TEMPLATES.items()}
    for item in all_biz_permissions(tenant=tenant):
        for role in item.get('default_roles') or ():
            if role in merged and item['key'] not in merged[role]:
                merged[role].append(item['key'])
    return merged


def _normalize_keys(raw: Any, tenant: Tenant | None = None) -> list[str]:
    if not isinstance(raw, (list, tuple, set)):
        return []
    valid = get_permission_keys(tenant=tenant)
    seen = {str(k) for k in raw if isinstance(k, str) and str(k) in valid}
    return [k for k in valid if k in seen]


def _templates_from_tenant(tenant: Tenant | None) -> dict[str, dict[str, list[str]]]:
    settings = tenant.settings_json if tenant is not None and isinstance(tenant.settings_json, dict) else {}
    raw = settings.get('rbac_templates') if isinstance(settings.get('rbac_templates'), dict) else {}
    roles_raw = raw.get('roles') if isinstance(raw.get('roles'), dict) else {}
    groups_raw = raw.get('groups') if isinstance(raw.get('groups'), dict) else {}
    defaults = get_default_role_templates(tenant=tenant)
    roles: dict[str, list[str]] = {}
    for role in ROLE_NAMES:
        if role in roles_raw:
            roles[role] = _normalize_keys(roles_raw.get(role), tenant=tenant)
        else:
            roles[role] = list(defaults[role])
    groups: dict[str, list[str]] = {}
    for gid, keys in groups_raw.items():
        groups[str(gid)] = _normalize_keys(keys, tenant=tenant)
    users_raw = raw.get('users') if isinstance(raw.get('users'), dict) else {}
    users: dict[str, list[str]] = {}
    for uid, keys in users_raw.items():
        users[str(uid)] = _normalize_keys(keys, tenant=tenant)
    revoked_users_raw = raw.get('revoked_users') if isinstance(raw.get('revoked_users'), dict) else {}
    revoked_users: dict[str, list[str]] = {}
    for uid, keys in revoked_users_raw.items():
        revoked_users[str(uid)] = _normalize_keys(keys, tenant=tenant)
    revoked_groups_raw = raw.get('revoked_groups') if isinstance(raw.get('revoked_groups'), dict) else {}
    revoked_groups: dict[str, list[str]] = {}
    for gid, keys in revoked_groups_raw.items():
        revoked_groups[str(gid)] = _normalize_keys(keys, tenant=tenant)
    return {
        'roles': roles,
        'groups': groups,
        'users': users,
        'revoked_users': revoked_users,
        'revoked_groups': revoked_groups,
    }


async def _tenant_for_update(db: AsyncSession, tenant_id: uuid.UUID) -> Tenant:
    tenant = await db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
    if tenant is None or tenant.status != 'active':
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='租户不存在或已停用')
    return tenant


async def resolve_user_permissions(db: AsyncSession, user: User) -> list[str]:
    """Compute effective feature permissions: locked defaults ∪ role template ∪ group templates - redlines."""
    tenant = await db.scalar(select(Tenant).where(Tenant.id == user.tenant_id))
    all_keys = get_permission_keys(tenant=tenant)
    if user.global_role == 'super_admin':
        return list(all_keys)
    templates = _templates_from_tenant(tenant)
    defaults = get_default_role_templates(tenant=tenant)
    effective: set[str] = set(templates['roles'].get(user.global_role, defaults.get(user.global_role, [])))
    group_ids = (await db.execute(select(UserGroupMember.group_id).where(UserGroupMember.tenant_id == user.tenant_id, UserGroupMember.user_id == user.id))).scalars().all()
    for gid in group_ids:
        effective.update(templates['groups'].get(str(gid), []))
    effective.update(templates.get('users', {}).get(str(user.id), []))
    for gid in group_ids:
        effective.difference_update(templates.get('revoked_groups', {}).get(str(gid), []))
    effective.difference_update(templates.get('revoked_users', {}).get(str(user.id), []))
    effective -= set(NON_DELEGATABLE_KEYS)
    return [k for k in all_keys if k in effective]


async def get_rbac_config(db: AsyncSession, tenant_id: uuid.UUID) -> dict[str, Any]:
    tenant = await db.scalar(select(Tenant).where(Tenant.id == tenant_id))
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='租户不存在')
    templates = _templates_from_tenant(tenant)
    group_ids = (await db.execute(select(UserGroup.id).where(UserGroup.tenant_id == tenant_id).order_by(UserGroup.created_at))).scalars().all()
    groups = {str(gid): templates['groups'].get(str(gid), []) for gid in group_ids}
    roles = dict(templates['roles'])
    roles['super_admin'] = list(get_permission_keys(tenant=tenant))
    return {
        'catalog': get_permission_catalog(tenant=tenant),
        'roles': roles,
        'groups': groups,
        'non_delegatable_keys': sorted(NON_DELEGATABLE_KEYS),
    }


def _require_rbac_manager(actor: User, tenant_id: uuid.UUID) -> User:
    if actor.tenant_id != tenant_id or actor.global_role != 'super_admin':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='安全红线：仅总监管（SuperAdmin）可修改 RBAC 角色与菜单权限模板')
    return actor


def _validate_delegatable(perm_keys: Any, tenant: Tenant | None = None) -> list[str]:
    if not isinstance(perm_keys, (list, tuple, set)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='permissions 必须为权限 Key 数组')
    valid_keys = set(get_permission_keys(tenant=tenant))
    labels_map = get_permission_labels(tenant=tenant)
    requested = [str(k) for k in perm_keys]
    invalid = [k for k in requested if k not in valid_keys]
    if invalid:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'存在非法权限 Key：{", ".join(invalid)}')
    forbidden = sorted(set(requested) & NON_DELEGATABLE_KEYS)
    if forbidden:
        labels = '、'.join(f'{labels_map.get(k, k)}（{k}）' for k in forbidden)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f'安全红线：{labels} 不可通过 RBAC 模板下放')
    return _normalize_keys(requested, tenant=tenant)


async def _save_templates(db: AsyncSession, tenant: Tenant, templates: dict[str, dict[str, list[str]]]) -> None:
    settings = dict(tenant.settings_json or {})
    settings['rbac_templates'] = {
        'roles': {k: list(v) for k, v in templates['roles'].items()},
        'groups': {k: list(v) for k, v in templates['groups'].items()},
        'users': {k: list(v) for k, v in templates.get('users', {}).items()},
        'revoked_users': {k: list(v) for k, v in templates.get('revoked_users', {}).items() if v},
        'revoked_groups': {k: list(v) for k, v in templates.get('revoked_groups', {}).items() if v},
    }
    tenant.settings_json = settings


async def grant_user_permission(db: AsyncSession, tenant_id: uuid.UUID, target_user_id: uuid.UUID, perm_key: str, actor: Any) -> list[str]:
    """Grant one delegatable permission directly to a user after Web-explicit super_admin approval."""
    actor_user = await _actor_user(actor)
    _require_rbac_manager(actor_user, tenant_id)
    tenant = await _tenant_for_update(db, tenant_id)
    clean_one = _validate_delegatable([perm_key], tenant=tenant)
    templates = _templates_from_tenant(tenant)
    current = set(templates.get('users', {}).get(str(target_user_id), []))
    current.update(clean_one)
    templates['users'][str(target_user_id)] = _normalize_keys(current, tenant=tenant)
    await _save_templates(db, tenant, templates)
    await record_audit(db, action='admin.rbac_user_grant', target_type='user', tenant_id=tenant_id, actor_user_id=actor_user.id, target_id=target_user_id, detail_json={'permission_key': perm_key, 'user_permissions': templates['users'][str(target_user_id)]}, ip_address=getattr(actor, 'ip_address', ''))
    return templates['users'][str(target_user_id)]


async def _actor_user(actor: Any) -> User:
    return getattr(actor, 'user', actor)


async def update_role_template(db: AsyncSession, tenant_id: uuid.UUID, role_name: str, perm_keys: list[str], actor: Any) -> dict[str, Any]:
    actor_user = await _actor_user(actor)
    _require_rbac_manager(actor_user, tenant_id)
    if role_name == 'super_admin':
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='总监管恒拥有全部权限，不可通过模板降权或修改')
    if role_name not in ROLE_NAMES:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='角色不存在')
    tenant = await _tenant_for_update(db, tenant_id)
    clean = _validate_delegatable(perm_keys, tenant=tenant)
    templates = _templates_from_tenant(tenant)
    templates['roles'][role_name] = clean
    await _save_templates(db, tenant, templates)
    await record_audit(db, action='admin.rbac_update', target_type='rbac_role', tenant_id=tenant_id, actor_user_id=actor_user.id, detail_json={'role': role_name, 'permissions': clean}, ip_address=getattr(actor, 'ip_address', ''))
    await db.commit()
    return await get_rbac_config(db, tenant_id)


async def update_group_template(db: AsyncSession, tenant_id: uuid.UUID, group_id: uuid.UUID, perm_keys: list[str], actor: Any) -> dict[str, Any]:
    actor_user = await _actor_user(actor)
    _require_rbac_manager(actor_user, tenant_id)
    group = await db.scalar(select(UserGroup).where(UserGroup.tenant_id == tenant_id, UserGroup.id == group_id))
    if group is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='用户组不存在')
    tenant = await _tenant_for_update(db, tenant_id)
    clean = _validate_delegatable(perm_keys, tenant=tenant)
    templates = _templates_from_tenant(tenant)
    templates['groups'][str(group_id)] = clean
    await _save_templates(db, tenant, templates)
    await record_audit(db, action='admin.rbac_update', target_type='user_group', tenant_id=tenant_id, actor_user_id=actor_user.id, target_id=group_id, detail_json={'group_id': str(group_id), 'permissions': clean}, ip_address=getattr(actor, 'ip_address', ''))
    await db.commit()
    return await get_rbac_config(db, tenant_id)


DEFAULT_COLLAB_PROJECT_LIMIT_MB = 2048


async def get_collab_project_policy(db: AsyncSession, tenant_id: uuid.UUID) -> dict[str, Any]:
    """Return the tenant's 2-switch collab project storage & creation policy."""
    tenant = await db.scalar(select(Tenant).where(Tenant.id == tenant_id))
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='租户不存在')
    settings = tenant.settings_json if isinstance(tenant.settings_json, dict) else {}
    raw_pol = settings.get('collab_project_policy') if isinstance(settings.get('collab_project_policy'), dict) else {}
    try:
        default_limit_mb = max(16, min(1048576, int(raw_pol.get('default_limit_mb', DEFAULT_COLLAB_PROJECT_LIMIT_MB))))
    except (TypeError, ValueError):
        default_limit_mb = DEFAULT_COLLAB_PROJECT_LIMIT_MB
    templates = _templates_from_tenant(tenant)
    revoked_user_ids = sorted(
        uid for uid, keys in templates.get('revoked_users', {}).items() if 'collab.project.create' in keys
    )
    revoked_group_ids = sorted(
        gid for gid, keys in templates.get('revoked_groups', {}).items() if 'collab.project.create' in keys
    )
    return {
        'default_limit_mb': default_limit_mb,
        'revoked_user_ids': revoked_user_ids,
        'revoked_group_ids': revoked_group_ids,
    }


async def update_collab_project_policy(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    default_limit_mb: int | None = None,
    revoked_user_ids: list[str] | None = None,
    revoked_group_ids: list[str] | None = None,
    actor: Any,
) -> dict[str, Any]:
    """Update the tenant's 2-switch collab project policy (default soft limit + revoke lists)."""
    actor_user = await _actor_user(actor)
    if actor_user.tenant_id != tenant_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='跨租户操作被拒绝')
    tenant = await _tenant_for_update(db, tenant_id)
    settings = dict(tenant.settings_json or {})
    pol = dict(settings.get('collab_project_policy') or {})
    if default_limit_mb is not None:
        if default_limit_mb < 16 or default_limit_mb > 1048576:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='默认单项目空间上限需在 16 MB 至 1 TB 之间')
        pol['default_limit_mb'] = int(default_limit_mb)
    settings['collab_project_policy'] = pol
    tenant.settings_json = settings

    templates = _templates_from_tenant(tenant)
    if revoked_user_ids is not None:
        target_set = {str(uuid.UUID(str(uid))) for uid in revoked_user_ids}
        rev_users = dict(templates.get('revoked_users', {}))
        for uid in list(rev_users.keys()):
            cleaned = [k for k in rev_users[uid] if k != 'collab.project.create']
            if cleaned:
                rev_users[uid] = cleaned
            else:
                rev_users.pop(uid, None)
        for uid in target_set:
            existing = list(rev_users.get(uid, []))
            if 'collab.project.create' not in existing:
                existing.append('collab.project.create')
            rev_users[uid] = existing
        templates['revoked_users'] = rev_users
    if revoked_group_ids is not None:
        target_gset = {str(uuid.UUID(str(gid))) for gid in revoked_group_ids}
        rev_groups = dict(templates.get('revoked_groups', {}))
        for gid in list(rev_groups.keys()):
            cleaned = [k for k in rev_groups[gid] if k != 'collab.project.create']
            if cleaned:
                rev_groups[gid] = cleaned
            else:
                rev_groups.pop(gid, None)
        for gid in target_gset:
            existing = list(rev_groups.get(gid, []))
            if 'collab.project.create' not in existing:
                existing.append('collab.project.create')
            rev_groups[gid] = existing
        templates['revoked_groups'] = rev_groups
    await _save_templates(db, tenant, templates)
    await record_audit(
        db,
        action='admin.collab_project_policy_update',
        target_type='tenant',
        tenant_id=tenant_id,
        actor_user_id=actor_user.id,
        target_id=tenant_id,
        detail_json={
            'default_limit_mb': pol.get('default_limit_mb', DEFAULT_COLLAB_PROJECT_LIMIT_MB),
            'revoked_user_count': len(revoked_user_ids) if revoked_user_ids is not None else None,
            'revoked_group_count': len(revoked_group_ids) if revoked_group_ids is not None else None,
        },
        ip_address=getattr(actor, 'ip_address', ''),
    )
    await db.commit()
    return await get_collab_project_policy(db, tenant_id)
