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
