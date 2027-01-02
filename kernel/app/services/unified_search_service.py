"""Unified cross-resource global search with strict SQL-layer ACL, privacy gate, and contact masking."""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.collab import CollabGoal, CollabTask, PlanChangeProposal
from app.models.drawer import Drawer
from app.models.steward import StewardMount, WebChatMessage, WebChatSession
from app.services.web_chat_gateway import visible_history
from app.services.collab_service import get_task_assignee_map
from app.services.org_lookup_service import lookup_org_members
from app.services.permission_service import AuthPrincipal, resolve_drawer_access
from app.services.search_service import federated_hybrid_search

ALL_SEARCH_GROUPS = frozenset({'files', 'collab', 'chats', 'todos', 'members'})


def _contains_icase(text: str | None, needle: str) -> bool:
    return bool(text and needle in text.lower())


async def _accessible_collab_drawers(
    db: AsyncSession,
    *,
    principal: AuthPrincipal,
    allowed_drawer_ids: set[uuid.UUID] | None,
) -> dict[uuid.UUID, tuple[Drawer, Any]]:
    stmt = select(Drawer).where(
        Drawer.tenant_id == principal.tenant_id,
        Drawer.drawer_type == 'collab',
        Drawer.status == 'active',
    )
    if allowed_drawer_ids is not None:
        stmt = stmt.where(Drawer.id.in_(allowed_drawer_ids or {uuid.UUID(int=0)}))
    drawers = (await db.scalars(stmt)).all()
    is_agent = principal.agent_token is not None
    accessible: dict[uuid.UUID, tuple[Drawer, Any]] = {}
    for d in drawers:
        if is_agent and d.ai_privacy_mode == 'disabled':
            continue
        acc = await resolve_drawer_access(db, principal.user, d)
        if acc.allows('view_meta'):
            accessible[d.id] = (d, acc)
    return accessible


async def unified_global_search(
    db: AsyncSession,
    *,
    principal: AuthPrincipal,
    query: str,
    types: set[str] | None = None,
    limit_per_group: int = 6,
    allowed_drawer_ids: set[uuid.UUID] | None = None,
) -> dict[str, Any]:
    """Search files, collab projects/tasks, personal chat history, actionable todos, and active members."""
    q = (query or '').strip()[:200]
    needle = q.lower()
    active_groups = (types & ALL_SEARCH_GROUPS) if types else set(ALL_SEARCH_GROUPS)
    lim = max(1, min(20, int(limit_per_group or 6)))
    like = f'%{q}%'
    is_agent = principal.agent_token is not None

    files_hits: list[dict[str, Any]] = []
    collab_hits: list[dict[str, Any]] = []
    chat_hits: list[dict[str, Any]] = []
    todo_hits: list[dict[str, Any]] = []
    member_hits: list[dict[str, Any]] = []

    # 1. Files & Wiki (reuses full SQL ACL + privacy exit gate)
    if 'files' in active_groups and q:
        raw_hits, _ = await federated_hybrid_search(
            db,
            user=principal.user,
            query=q,
            drawer_id=None,
            limit=lim,
            allowed_drawer_ids=allowed_drawer_ids,
            published_only=is_agent,
            agent=is_agent,
        )
        for h in raw_hits[:lim]:
            kind = 'wiki' if h.get('result_type') == 'wiki_page' or h.get('wiki_page_id') else 'asset'
            files_hits.append({
                'kind': kind,
                'id': str(h.get('wiki_page_id') if kind == 'wiki' else (h.get('asset_id') or h.get('id') or '')),
                'drawer_id': str(h.get('drawer_id') or ''),
                'drawer_name': str(h.get('drawer_name') or ''),
                'title': str(h.get('title') or h.get('asset_title') or '文档'),
                'snippet': str(h.get('snippet') or h.get('excerpt') or '')[:180],
            })

    # Shared accessible collab drawers for both collab & todos groups
    collab_drawers: dict[uuid.UUID, tuple[Drawer, Any]] = {}
    if ('collab' in active_groups or 'todos' in active_groups) and q:
        collab_drawers = await _accessible_collab_drawers(
            db, principal=principal, allowed_drawer_ids=allowed_drawer_ids
        )

    # 2. Collab Projects, Goals & Tasks (SQL ACL scoped strictly to accessible collab drawers)
    if 'collab' in active_groups and collab_drawers and q:
        for d, _ in collab_drawers.values():
            if _contains_icase(d.name, needle) or _contains_icase(d.description, needle):
                collab_hits.append({
                    'kind': 'project',
                    'id': str(d.id),
                    'drawer_id': str(d.id),
                    'drawer_name': d.name,
                    'goal_id': None,
                    'task_id': None,
                    'title': d.name,
                    'snippet': (d.description or '协作项目空间')[:160],
                    'status': d.status,
                })
                if len(collab_hits) >= lim:
                    break
        drawer_ids = list(collab_drawers.keys())
        if len(collab_hits) < lim:
            goals = (
                await db.scalars(
                    select(CollabGoal)
                    .where(
                        CollabGoal.tenant_id == principal.tenant_id,
                        CollabGoal.drawer_id.in_(drawer_ids),
                        CollabGoal.status != 'archived',
                        or_(CollabGoal.title.ilike(like), CollabGoal.description.ilike(like)),
                    )
                    .order_by(CollabGoal.updated_at.desc())
                    .limit(lim - len(collab_hits))
                )
            ).all()
            for g in goals:
                collab_hits.append({
                    'kind': 'goal',
                    'id': str(g.id),
                    'drawer_id': str(g.drawer_id),
                    'drawer_name': collab_drawers[g.drawer_id][0].name,
                    'goal_id': str(g.id),
                    'task_id': None,
                    'title': g.title,
                    'snippet': (g.description or '')[:160],
                    'status': g.status,
                })
        if len(collab_hits) < lim:
            tasks = (
                await db.scalars(
                    select(CollabTask)
                    .where(
                        CollabTask.tenant_id == principal.tenant_id,
                        CollabTask.drawer_id.in_(drawer_ids),
                        or_(
                            CollabTask.title.ilike(like),
                            CollabTask.description.ilike(like),
                            CollabTask.step_code.ilike(like),
                        ),
                    )
                    .order_by(CollabTask.updated_at.desc())
                    .limit(lim - len(collab_hits))
                )
            ).all()
            for t in tasks:
                collab_hits.append({
                    'kind': 'task',
                    'id': str(t.id),
                    'drawer_id': str(t.drawer_id),
                    'drawer_name': collab_drawers[t.drawer_id][0].name,
                    'goal_id': str(t.goal_id),
                    'task_id': str(t.id),
                    'title': f'{t.step_code} {t.title}'.strip() if t.step_code else t.title,
                    'snippet': (t.deliverable_note or t.description or '')[:160],
                    'status': t.status,
                })

    # 3. Personal Chat History (STRICTLY own sessions only, never other users; privacy/ACL filtered)
    if 'chats' in active_groups and not is_agent and q:
        sessions = (
            await db.scalars(
                select(WebChatSession)
                .where(
                    WebChatSession.tenant_id == principal.tenant_id,
                    WebChatSession.user_id == principal.user.id,
                    WebChatSession.archived_at.is_(None),
                )
                .order_by(WebChatSession.updated_at.desc())
                .limit(80)
            )
        ).all()
        if sessions:
            mount_ids = {s.mount_id for s in sessions if s.mount_id}
            mount_names = (
                dict(
                    (
                        await db.execute(
                            select(StewardMount.id, StewardMount.name).where(
                                StewardMount.tenant_id == principal.tenant_id,
                                StewardMount.id.in_(list(mount_ids)),
                            )
                        )
                    ).all()
                )
                if mount_ids
                else {}
            )
            sess_ids = [s.id for s in sessions]
            all_msgs = (
                await db.scalars(
                    select(WebChatMessage)
                    .where(
                        WebChatMessage.tenant_id == principal.tenant_id,
                        WebChatMessage.session_id.in_(sess_ids),
                    )
                    .order_by(WebChatMessage.created_at.desc())
                    .limit(400)
                )
            ).all()
            msgs_by_sess: dict[uuid.UUID, list[WebChatMessage]] = {}
            for m in all_msgs:
                msgs_by_sess.setdefault(m.session_id, []).append(m)

            for s in sessions:
                s_msgs = list(reversed(msgs_by_sess.get(s.id, [])))
                s_drawer_ids = list(s.drawer_ids_json or []) if isinstance(s.drawer_ids_json, list) else []
                vis = await visible_history(db, principal.user, s_drawer_ids, s_msgs)
                matched_snippet = ''
                if _contains_icase(s.title, needle):
                    matched_snippet = (vis[-1].content[:140] if vis else '')
                else:
                    for m in reversed(vis):
                        if _contains_icase(m.content, needle):
                            matched_snippet = m.content[:140]
                            break
                    if not matched_snippet:
                        continue
                assistant_name = (
                    mount_names.get(s.mount_id, '我的助手')
                    if s.mount_id
                    else ('业务助手' if s.module_agent_id else '快问')
                )
                chat_hits.append({
                    'session_id': str(s.id),
                    'title': s.title or '新对话',
                    'assistant_name': assistant_name,
                    'snippet': matched_snippet,
                    'updated_at': s.updated_at.isoformat() if s.updated_at else None,
                })
                if len(chat_hits) >= lim:
                    break

    # 4. Personal Actionable Todos (strictly inside accessible collab drawers)
    if 'todos' in active_groups and collab_drawers and q:
        drawer_ids = list(collab_drawers.keys())
        tasks = (
            await db.scalars(
                select(CollabTask)
                .where(
                    CollabTask.tenant_id == principal.tenant_id,
                    CollabTask.drawer_id.in_(drawer_ids),
                    CollabTask.status != 'done',
                    or_(
                        CollabTask.title.ilike(like),
                        CollabTask.description.ilike(like),
                        CollabTask.deliverable_note.ilike(like),
                    ),
                )
                .order_by(CollabTask.updated_at.desc())
                .limit(50)
            )
        ).all()
        assignee_map = await get_task_assignee_map(
            db, tenant_id=principal.tenant_id, task_ids=[t.id for t in tasks]
        )
        for t in tasks:
            assignees = assignee_map.get(t.id) or ([t.assignee_user_id] if t.assignee_user_id else [])
            d, acc = collab_drawers[t.drawer_id]
            if t.status == 'waiting_approval' and (principal.user.id in assignees or acc.allows('edit_own')):
                todo_hits.append({
                    'kind': 'ai_draft_waiting',
                    'id': str(t.id),
                    'drawer_id': str(d.id),
                    'drawer_name': d.name,
                    'goal_id': str(t.goal_id),
                    'title': t.title,
                    'status': t.status,
                    'due_at': t.due_at.isoformat() if t.due_at else None,
                })
            elif principal.user.id in assignees:
                todo_hits.append({
                    'kind': 'task_assigned',
                    'id': str(t.id),
                    'drawer_id': str(d.id),
                    'drawer_name': d.name,
                    'goal_id': str(t.goal_id),
                    'title': t.title,
                    'status': t.status,
                    'due_at': t.due_at.isoformat() if t.due_at else None,
                })
            if len(todo_hits) >= lim:
                break

        if len(todo_hits) < lim:
            proposals = (
                await db.scalars(
                    select(PlanChangeProposal)
                    .where(
                        PlanChangeProposal.tenant_id == principal.tenant_id,
                        PlanChangeProposal.drawer_id.in_(drawer_ids),
                        PlanChangeProposal.status == 'pending',
                        PlanChangeProposal.summary.ilike(like),
                    )
                    .order_by(PlanChangeProposal.created_at.desc())
                    .limit(lim - len(todo_hits))
                )
            ).all()
            for p in proposals:
                d, acc = collab_drawers[p.drawer_id]
                if not acc.allows('edit_own'):
                    continue
                todo_hits.append({
                    'kind': 'plan_proposal',
                    'id': str(p.id),
                    'drawer_id': str(d.id),
                    'drawer_name': d.name,
                    'goal_id': str(p.goal_id),
                    'title': p.summary[:120],
                    'status': p.status,
                    'due_at': p.expires_at.isoformat() if p.expires_at else None,
                })

    # 5. Active Tenant Members (contact-masked via org_lookup_service)
    if 'members' in active_groups and q:
        org_res = await lookup_org_members(
            db, tenant_id=principal.tenant_id, query=q, limit=lim
        )
        for m in org_res.get('matches') or []:
            member_hits.append({
                'user_id': str(m.get('user_id') or ''),
                'username': str(m.get('username') or ''),
                'display_name': str(m.get('display_name') or ''),
                'department_name': m.get('department_name'),
                'global_role': str(m.get('global_role') or 'employee'),
                'contact_masked': True,
            })

    counts = {
        'files': len(files_hits),
        'collab': len(collab_hits),
        'chats': len(chat_hits),
        'todos': len(todo_hits),
        'members': len(member_hits),
    }
    return {
        'query': q,
        'total': sum(counts.values()),
        'groups': {
            'files': files_hits,
            'collab': collab_hits,
            'chats': chat_hits,
            'todos': todo_hits,
            'members': member_hits,
        },
        'counts': counts,
    }
