"""Pure read-only organization member, department, and group lookup (anti-hallucination pillar).

Never returns inactive users, never crosses tenant boundaries, masks/omits email & phone
by default, and explicitly flags multi-match disambiguation so AI assistants never guess UUIDs.
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.org import Department, User, UserGroup, UserGroupMember

DISAMBIGUATION_HINT = (
    '匹配到多位同名或相似同事，请先向用户确认具体人选（姓名+部门），严禁猜测或编造 user_id。'
)


async def _load_dept_and_group_maps(
    db: AsyncSession, tenant_id: uuid.UUID, user_ids: list[uuid.UUID]
) -> tuple[dict[uuid.UUID, str], dict[uuid.UUID, list[dict[str, str]]]]:
    dept_rows = (
        await db.execute(
            select(Department.id, Department.name).where(Department.tenant_id == tenant_id)
        )
    ).all()
    dept_map = {did: dname for did, dname in dept_rows}
    groups_by_user: dict[uuid.UUID, list[dict[str, str]]] = {}
    if user_ids:
        g_rows = (
            await db.execute(
                select(UserGroupMember.user_id, UserGroup.id, UserGroup.name)
                .join(UserGroup, UserGroup.id == UserGroupMember.group_id)
                .where(
                    UserGroupMember.tenant_id == tenant_id,
                    UserGroup.tenant_id == tenant_id,
                    UserGroupMember.user_id.in_(user_ids),
                )
                .order_by(UserGroup.name)
            )
        ).all()
        for uid, gid, gname in g_rows:
            groups_by_user.setdefault(uid, []).append({'id': str(gid), 'name': gname})
    return dept_map, groups_by_user


def _serialize_member(
    user: User,
    dept_map: dict[uuid.UUID, str],
    groups_by_user: dict[uuid.UUID, list[dict[str, str]]],
) -> dict[str, Any]:
    return {
        'user_id': str(user.id),
        'display_name': user.display_name,
        'username': user.username,
        'department_id': str(user.department_id) if user.department_id else None,
        'department_name': dept_map.get(user.department_id, '') if user.department_id else '',
        'groups': groups_by_user.get(user.id, []),
        'global_role': user.global_role,
        'contact_masked': True,
    }


async def lookup_org_members(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    query: str,
    department_id: uuid.UUID | None = None,
    group_id: uuid.UUID | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    """Search active same-tenant members by display_name or username (contact masked)."""
    cleaned = (query or '').strip()
    if not cleaned:
        return {
            'query': '',
            'total': 0,
            'matches': [],
            'needs_disambiguation': False,
            'disambiguation_hint': '',
            'contact_masked': True,
        }
    safe_limit = max(1, min(30, int(limit or 10)))
    pattern = f'%{cleaned}%'
    stmt = select(User).where(
        User.tenant_id == tenant_id,
        User.status == 'active',
        or_(
            func.lower(User.display_name).like(func.lower(pattern)),
            func.lower(User.username).like(func.lower(pattern)),
        ),
    )
    if department_id is not None:
        stmt = stmt.where(User.department_id == department_id)
    if group_id is not None:
        member_sq = select(UserGroupMember.user_id).where(
            UserGroupMember.tenant_id == tenant_id,
            UserGroupMember.group_id == group_id,
        )
        stmt = stmt.where(User.id.in_(member_sq))
    users = (
        await db.execute(stmt.order_by(User.display_name, User.username).limit(safe_limit))
    ).scalars().all()
    dept_map, groups_by_user = await _load_dept_and_group_maps(
        db, tenant_id, [u.id for u in users]
    )
    matches = [_serialize_member(u, dept_map, groups_by_user) for u in users]
    needs_disambiguation = len(matches) > 1
    return {
        'query': cleaned,
        'total': len(matches),
        'matches': matches,
        'needs_disambiguation': needs_disambiguation,
        'disambiguation_hint': DISAMBIGUATION_HINT if needs_disambiguation else '',
        'contact_masked': True,
    }


async def list_org_dept_members(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID | None = None,
    department_name: str | None = None,
    group_id: uuid.UUID | None = None,
    group_name: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """List active members of a department or user group (contact masked)."""
    safe_limit = max(1, min(100, int(limit or 50)))
    resolved_dept: Department | None = None
    resolved_group: UserGroup | None = None
    if department_id is not None:
        resolved_dept = await db.scalar(
            select(Department).where(
                Department.tenant_id == tenant_id, Department.id == department_id
            )
        )
    elif department_name and department_name.strip():
        resolved_dept = await db.scalar(
            select(Department)
            .where(
                Department.tenant_id == tenant_id,
                func.lower(Department.name).like(func.lower(f'%{department_name.strip()}%')),
            )
            .order_by(Department.sort_order, Department.name)
            .limit(1)
        )
    if group_id is not None:
        resolved_group = await db.scalar(
            select(UserGroup).where(UserGroup.tenant_id == tenant_id, UserGroup.id == group_id)
        )
    elif group_name and group_name.strip():
        resolved_group = await db.scalar(
            select(UserGroup)
            .where(
                UserGroup.tenant_id == tenant_id,
                func.lower(UserGroup.name).like(func.lower(f'%{group_name.strip()}%')),
            )
            .order_by(UserGroup.name)
            .limit(1)
        )
    if (
        (department_id or (department_name and department_name.strip()))
        and resolved_dept is None
    ) or ((group_id or (group_name and group_name.strip())) and resolved_group is None):
        return {
            'department': None,
            'group': None,
            'total': 0,
            'members': [],
            'contact_masked': True,
        }
    stmt = select(User).where(User.tenant_id == tenant_id, User.status == 'active')
    if resolved_dept is not None:
        stmt = stmt.where(User.department_id == resolved_dept.id)
    if resolved_group is not None:
        member_sq = select(UserGroupMember.user_id).where(
            UserGroupMember.tenant_id == tenant_id,
            UserGroupMember.group_id == resolved_group.id,
        )
        stmt = stmt.where(User.id.in_(member_sq))
    users = (
        await db.execute(stmt.order_by(User.display_name, User.username).limit(safe_limit))
    ).scalars().all()
    dept_map, groups_by_user = await _load_dept_and_group_maps(
        db, tenant_id, [u.id for u in users]
    )
    return {
        'department': (
            {'id': str(resolved_dept.id), 'name': resolved_dept.name} if resolved_dept else None
        ),
        'group': (
            {'id': str(resolved_group.id), 'name': resolved_group.name}
            if resolved_group
            else None
        ),
        'total': len(users),
        'members': [_serialize_member(u, dept_map, groups_by_user) for u in users],
        'contact_masked': True,
    }
