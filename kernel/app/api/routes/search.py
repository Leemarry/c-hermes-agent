import uuid
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_current_principal
from app.db.session import get_db
from app.services.audit_service import record_audit
from app.services.permission_service import (
    AuthPrincipal,
    delegation_drawers,
    require_agent_delegation,
)
from app.services.search_service import federated_hybrid_search

router = APIRouter(prefix='/search', tags=['Federated Search'])


class SearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    drawer_id: uuid.UUID | None = None
    limit: int = Field(default=20, ge=1, le=100)


@router.post('')
async def search_knowledge(
    body: SearchRequest,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    ag_grant = await require_agent_delegation(
        db,
        principal,
        scope_key='kb:search',
        action='kb.search',
        target_type='search',
        drawer_id=body.drawer_id,
    )
    hits, expanded_terms = await federated_hybrid_search(
        db,
        user=principal.user,
        query=body.query,
        drawer_id=body.drawer_id,
        limit=body.limit,
        allowed_drawer_ids=delegation_drawers(ag_grant),
        published_only=bool(principal.agent_token),
        agent=bool(principal.agent_token),
    )
    await record_audit(
        db,
        action='kb.search',
        target_type='search',
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=ag_grant.id if ag_grant else None,
        drawer_id=body.drawer_id,
        detail_json={'query': body.query, 'expanded_terms': expanded_terms, 'hit_count': len(hits)},
        ip_address=principal.ip_address,
    )
    await db.commit()
    return {'query': body.query, 'expanded_terms': expanded_terms, 'total': len(hits), 'hits': hits}


@router.get('')
async def search_knowledge_get(
    q: str = Query(..., min_length=1, max_length=500),
    drawer_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    return await search_knowledge(
        SearchRequest(query=q, drawer_id=drawer_id, limit=limit), principal, db
    )


@router.get('/unified')
async def search_unified(
    q: str = Query(..., min_length=1, max_length=200),
    types: str | None = Query(default=None, max_length=120),
    limit_per_group: int = Query(default=6, ge=1, le=20),
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    from app.services.unified_search_service import unified_global_search

    ag_grant = None
    if principal.agent_token is not None:
        ag_grant = await require_agent_delegation(
            db,
            principal,
            scope_key='kb:search',
            action='search.unified',
            target_type='search',
        )
    requested_types = (
        {part.strip().lower() for part in types.split(',') if part.strip()}
        if isinstance(types, str) and types.strip()
        else None
    )
    res = await unified_global_search(
        db,
        principal=principal,
        query=q,
        types=requested_types,
        limit_per_group=limit_per_group,
        allowed_drawer_ids=delegation_drawers(ag_grant),
    )
    await record_audit(
        db,
        action='search.unified',
        target_type='search',
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=ag_grant.id if ag_grant else None,
        detail_json={'query': q[:120], 'total': res['total'], 'counts': res['counts']},
        ip_address=principal.ip_address,
    )
    await db.commit()
    return res
