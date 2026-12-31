from uuid import UUID

from sqlalchemy import UUID as SqlUUID
from sqlalchemy import and_, case, cast, false, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import AssetNode
from app.models.audit import EventDelivery
from app.models.drawer import AccessRequest
from app.models.org import User
from app.models.tenant import Tenant
from app.models.wiki_and_ai import WikiPage, WikiRevision
from app.services.search_service import AclDrawerFilter, collection_acl_clause, compute_user_acl_filters


def _uuid_ref(ref):
    return case((ref.op('~')(r'^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'), cast(ref, SqlUUID)))


def inbox_acl_clause(user: User, acl: dict[UUID, AclDrawerFilter]):
    payload = EventDelivery.payload_json
    context = payload['context']
    raw_drawer = payload['drawer_id'].astext
    drawer_ref = _uuid_ref(raw_drawer)
    event_type = EventDelivery.event_type
    full_drawers = [d for d, scope in acl.items() if scope.full_drawer_access]
    approvable = {d for d, scope in acl.items() if scope.can_approve}
    collection_ref = context['collection_id'].astext
    scopes = [and_(drawer_ref == d, _uuid_ref(collection_ref).in_(scope.allowed_collection_ids))
              for d, scope in acl.items() if scope.allowed_collection_ids]
    scope_keys = [collection_ref.is_not(None)]
    checks = [or_(collection_ref.is_(None), or_(*scopes) if scopes else false())]

    for key in ('asset_id', 'downstream_asset_id', 'source_asset_id', 'duplicate_asset_id', 'forwarded_asset_id'):
        ref = context[key].astext
        local = key in ('asset_id', 'downstream_asset_id', 'duplicate_asset_id')
        query = select(AssetNode.id).where(
            AssetNode.id == _uuid_ref(ref),
            AssetNode.tenant_id == user.tenant_id,
            AssetNode.is_deleted.is_(False),
            collection_acl_clause(AssetNode, acl),
            or_(AssetNode.publish_status == 'published', AssetNode.created_by == user.id, AssetNode.drawer_id.in_(approvable)),
        )
        if local:
            query = query.where(AssetNode.drawer_id == drawer_ref)
            scope_keys.append(ref.is_not(None))
        checks.append(or_(ref.is_(None), query.exists()))

    for key in ('wiki_page_id', 'wiki_revision_id'):
        ref = context[key].astext
        query = select(WikiPage.id).where(
            WikiPage.tenant_id == user.tenant_id,
            WikiPage.drawer_id == drawer_ref,
            collection_acl_clause(WikiPage, acl),
        )
        if key == 'wiki_revision_id':
            query = query.join(WikiRevision, WikiRevision.wiki_page_id == WikiPage.id).where(
                WikiRevision.tenant_id == user.tenant_id, WikiRevision.id == _uuid_ref(ref))
        else:
            query = query.where(WikiPage.id == _uuid_ref(ref))
        scope_keys.append(ref.is_not(None))
        checks.append(or_(ref.is_(None), query.exists()))

    approval_only = ('access.request_created', 'governance.candidate_pending')
    scoped = and_(
        event_type != 'access.request_decided',
        or_(drawer_ref.in_(full_drawers), *scope_keys),
        *checks,
        or_(event_type.notin_(approval_only), drawer_ref.in_(approvable)),
    )
    own_result = and_(event_type == 'access.request_decided', select(AccessRequest.id).where(
        AccessRequest.tenant_id == user.tenant_id,
        AccessRequest.applicant_user_id == user.id,
        AccessRequest.id == _uuid_ref(context['request_id'].astext),
        AccessRequest.drawer_id == drawer_ref,
    ).exists())
    personal = and_(raw_drawer.is_(None), event_type.in_(('digest.periodic', 'skill.package_reviewed', 'lineage.source_changed')))
    return and_(
        EventDelivery.tenant_id == user.tenant_id,
        EventDelivery.recipient_user_id == user.id,
        or_(scoped, own_result, personal),
    )


def inbox_payload(delivery: EventDelivery) -> dict:
    payload = delivery.payload_json
    if delivery.event_type != 'digest.periodic':
        return payload
    return {
        'event_id': delivery.event_id,
        'event_type': delivery.event_type,
        'summary': '抽屉动态简报已生成。您可在通知中心按当前权限重新生成。',
        'urgency': payload.get('urgency'),
        'occurred_at': payload.get('occurred_at'),
        'drawer_id': None,
        'context': {},
        'suggested_actions': [],
    }


async def web_event_payload(db: AsyncSession, user_id: UUID, tenant_id: UUID, event_id: object) -> dict | None:
    if not isinstance(event_id, str) or not event_id:
        return None
    user = await db.scalar(select(User).join(Tenant, Tenant.id == User.tenant_id).where(
        User.id == user_id, User.tenant_id == tenant_id, User.status == 'active', Tenant.status == 'active',
    ).execution_options(populate_existing=True))
    if user is None:
        return None
    acl = await compute_user_acl_filters(db, user)
    row = await db.scalar(select(EventDelivery).where(
        inbox_acl_clause(user, acl), EventDelivery.channel == 'sse', EventDelivery.event_id == event_id,
    ).limit(1))
    return inbox_payload(row) if row is not None else None
